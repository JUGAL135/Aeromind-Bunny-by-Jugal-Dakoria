"""Async Windows audio capture (16kHz PCM16) and barge-in speaker playback (24kHz PCM16) via sounddevice."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Callable

import numpy as np
import sounddevice as sd


logger = logging.getLogger(__name__)


class AudioIOManager:
    """Manages non-blocking microphone input and interruptible speaker output without C++ build deps."""

    def __init__(
        self,
        *,
        input_rate: int = 16000,
        output_rate: int = 24000,
        channels: int = 1,
        chunk_ms: int = 100,
        on_level: Callable[[float, str], None] | None = None,
    ) -> None:
        self.input_rate = int(input_rate)
        self.output_rate = int(output_rate)
        self.channels = int(channels)
        self._chunk_ms = int(chunk_ms)
        self.chunk_frames = max(160, int(self.input_rate * (chunk_ms / 1000.0)))
        self._capture_rate: int = self.input_rate
        self.on_level = on_level

        self._loop: asyncio.AbstractEventLoop | None = None
        self._mic_queue: asyncio.Queue[bytes] | None = None
        self._muted = False
        self._running = False

        self._play_lock = threading.Lock()
        self._play_buffer = bytearray()
        self._last_speaker_ts: float = 0.0
        self._echo_gate_rms: float = 0.015

        self._in_stream: sd.InputStream | None = None
        self._out_stream: sd.OutputStream | None = None

    @property
    def is_muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if self._muted and self.on_level:
            self.on_level(0.0, "mic")

    def bind(self, loop: asyncio.AbstractEventLoop, mic_queue: asyncio.Queue[bytes]) -> None:
        self._loop = loop
        self._mic_queue = mic_queue

    @staticmethod
    def _pick_wasapi_input() -> tuple[int | None, int | None]:
        """Prefer Windows WASAPI native mic sample rate (48kHz) to avoid MME aliasing."""
        try:
            for api in sd.query_hostapis():
                if "wasapi" in str(api.get("name", "")).lower():
                    idx = int(api.get("default_input_device", -1))
                    if idx >= 0:
                        dev = sd.query_devices(idx)
                        rate = int(round(float(dev.get("default_samplerate", 0))))
                        if rate >= 16000:
                            return idx, rate
        except Exception:
            pass
        return None, None

    @staticmethod
    def _resample_mono_int16(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
        """Cleanly downsample float32 mono samples from native mic rate to 16kHz int16."""
        if src_rate == dst_rate or samples.size == 0:
            return np.clip(samples, -32768.0, 32767.0).astype(np.int16)

        # Exact integer ratio (e.g. 48000 -> 16000 = 3:1): anti-aliased block average.
        if src_rate % dst_rate == 0:
            factor = src_rate // dst_rate
            usable = (samples.size // factor) * factor
            if usable > 0:
                averaged = samples[:usable].reshape(-1, factor).mean(axis=1)
                return np.clip(averaged, -32768.0, 32767.0).astype(np.int16)

        # General ratio (e.g. 44100 -> 16000): light 3-tap prefilter + linear interpolation.
        kernel = np.array([0.25, 0.5, 0.25], dtype=np.float32)
        smoothed = np.convolve(samples, kernel, mode="same")
        out_len = max(1, round(samples.size * (dst_rate / float(src_rate))))
        x_old = np.linspace(0.0, 1.0, num=samples.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=out_len, endpoint=False)
        resampled = np.interp(x_new, x_old, smoothed)
        return np.clip(resampled, -32768.0, 32767.0).astype(np.int16)

    def start(self) -> bool:
        """Open input (native WASAPI -> 16kHz PCM) and output (24kHz PCM) streams."""
        if self._running:
            return True

        try:
            dev_idx, native_rate = self._pick_wasapi_input()
            if dev_idx is not None and native_rate is not None:
                try:
                    self._capture_rate = native_rate
                    block = max(160, int(native_rate * (self._chunk_ms / 1000.0)))
                    self._in_stream = sd.InputStream(
                        device=dev_idx,
                        samplerate=native_rate,
                        channels=self.channels,
                        dtype="int16",
                        blocksize=block,
                        callback=self._on_mic_data,
                    )
                    logger.info("Opened WASAPI mic stream at %d Hz -> %d Hz", native_rate, self.input_rate)
                except Exception as wasapi_exc:
                    logger.debug("WASAPI mic fallback to default 16kHz: %s", wasapi_exc)
                    self._in_stream = None

            if self._in_stream is None:
                self._capture_rate = self.input_rate
                self._in_stream = sd.InputStream(
                    samplerate=self.input_rate,
                    channels=self.channels,
                    dtype="int16",
                    blocksize=self.chunk_frames,
                    callback=self._on_mic_data,
                )

            self._out_stream = sd.OutputStream(
                samplerate=self.output_rate,
                channels=self.channels,
                dtype="int16",
                blocksize=int(self.output_rate * 0.04),
                callback=self._on_speaker_request,
            )
            self._in_stream.start()
            self._out_stream.start()
            self._running = True
            return True
        except Exception as exc:
            logger.warning("Failed to open sounddevice audio streams: %s", exc)
            self.stop()
            return False

    def stop(self) -> None:
        """Close audio streams and discard buffered playback audio."""
        self._running = False
        self.clear_playback()
        for attr in ("_in_stream", "_out_stream"):
            stream = getattr(self, attr, None)
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
                setattr(self, attr, None)

    def enqueue_playback(self, pcm_bytes: bytes) -> None:
        """Append 24kHz mono PCM16 bytes from Gemini Live for speaker playback."""
        if not pcm_bytes:
            return
        with self._play_lock:
            self._play_buffer.extend(pcm_bytes)

        if self.on_level and len(pcm_bytes) >= 2:
            samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(samples * samples)) / 32768.0) if samples.size else 0.0
            self.on_level(min(1.0, rms * 3.2), "speaker")

    def clear_playback(self) -> None:
        """Immediately flush queued output audio on barge-in or emergency stop."""
        with self._play_lock:
            self._play_buffer.clear()
            self._last_speaker_ts = 0.0
        if self.on_level:
            self.on_level(0.0, "speaker")

    def is_playing(self) -> bool:
        with self._play_lock:
            return len(self._play_buffer) > 0

    def _on_mic_data(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            logger.debug("Audio input status: %s", status)
        if not self._running or self._muted:
            return

        mono = indata[:, 0] if indata.ndim > 1 else indata
        f32 = mono.astype(np.float32) if mono.size else np.zeros(0, dtype=np.float32)
        rms = float(np.sqrt(np.mean(f32 * f32)) / 32768.0) if f32.size else 0.0
        pcm_16k = self._resample_mono_int16(f32, self._capture_rate, self.input_rate)

        # Suppress laptop speaker-to-mic echo bleed while Gemini is speaking (allow direct human voice).
        speaker_active = self.is_playing() or (time.monotonic() - self._last_speaker_ts) < 0.08
        if speaker_active and rms < self._echo_gate_rms:
            raw_bytes = b"\x00" * (pcm_16k.size * 2)
            display_level = 0.0
        else:
            raw_bytes = pcm_16k.tobytes()
            display_level = min(1.0, rms * 4.5)

        if self.on_level:
            self.on_level(display_level, "mic")

        if self._loop is not None and self._mic_queue is not None and not self._loop.is_closed():
            def _push() -> None:
                if self._mic_queue is None:
                    return
                if self._mic_queue.full():
                    try:
                        self._mic_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    self._mic_queue.put_nowait(raw_bytes)
                except asyncio.QueueFull:
                    pass

            self._loop.call_soon_threadsafe(_push)

    def _on_speaker_request(self, outdata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            logger.debug("Audio output status: %s", status)

        needed_bytes = frames * self.channels * 2
        with self._play_lock:
            avail = len(self._play_buffer)
            if avail == 0:
                outdata.fill(0)
                return
            self._last_speaker_ts = time.monotonic()
            take = min(avail, needed_bytes)
            chunk = bytes(self._play_buffer[:take])
            del self._play_buffer[:take]

        arr = np.frombuffer(chunk, dtype=np.int16)
        flat_out = outdata.reshape(-1)
        flat_out[: arr.size] = arr
        if arr.size < flat_out.size:
            flat_out[arr.size :] = 0
