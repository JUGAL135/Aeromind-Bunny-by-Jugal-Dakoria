"""Low-overhead Windows screen capture, resize, JPEG encoding, and frame-change detector."""

from __future__ import annotations

import io
import threading
import time
from dataclasses import dataclass

import mss
import numpy as np
from PIL import Image

from core.cursor_physics import MonitorRect


@dataclass(frozen=True)
class CapturedFrame:
    """Encoded JPEG screenshot plus metadata and change score."""

    jpeg_bytes: bytes
    monitor: MonitorRect
    encoded_size: tuple[int, int]
    change_score: float
    timestamp: float


class ScreenCapturer:
    """Captures the primary monitor with mss, resizes to <= max_width, and detects screen changes."""

    def __init__(
        self,
        *,
        max_width: int = 1920,
        jpeg_quality: int = 82,
        change_threshold: float = 2.5,
    ) -> None:
        self.max_width = max(320, int(max_width))
        self.jpeg_quality = max(20, min(95, int(jpeg_quality)))
        self.change_threshold = float(change_threshold)

        self._thread_local = threading.local()
        self._prev_thumb: np.ndarray | None = None
        self._last_sent_ts: float = 0.0

    def _get_sct(self):
        sct = getattr(self._thread_local, "sct", None)
        if sct is None:
            factory = getattr(mss, "MSS", mss.mss)
            sct = factory()
            self._thread_local.sct = sct
        return sct

    def get_primary_monitor(self) -> MonitorRect:
        """Return the physical pixel rectangle of the primary monitor."""
        sct = self._get_sct()
        monitors = sct.monitors
        mon = monitors[1] if len(monitors) > 1 else monitors[0]
        return MonitorRect(
            left=int(mon["left"]),
            top=int(mon["top"]),
            width=int(mon["width"]),
            height=int(mon["height"]),
        )

    def capture_frame(self) -> CapturedFrame:
        """Capture and encode one JPEG frame of the primary monitor."""
        sct = self._get_sct()
        monitors = sct.monitors
        mon_dict = monitors[1] if len(monitors) > 1 else monitors[0]
        raw = sct.grab(mon_dict)

        monitor = MonitorRect(
            left=int(mon_dict["left"]),
            top=int(mon_dict["top"]),
            width=int(mon_dict["width"]),
            height=int(mon_dict["height"]),
        )

        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        if img.width > self.max_width:
            scale = self.max_width / float(img.width)
            target_h = max(1, round(img.height * scale))
            img = img.resize((self.max_width, target_h), Image.Resampling.LANCZOS)

        # Lightweight 32x18 grayscale thumbnail diff for on-change streaming.
        thumb = np.asarray(
            img.resize((32, 18), Image.Resampling.BILINEAR).convert("L"),
            dtype=np.float32,
        )
        if self._prev_thumb is None or self._prev_thumb.shape != thumb.shape:
            change_score = 100.0
        else:
            change_score = float(np.mean(np.abs(thumb - self._prev_thumb)))
        self._prev_thumb = thumb

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=False)
        return CapturedFrame(
            jpeg_bytes=buf.getvalue(),
            monitor=monitor,
            encoded_size=(img.width, img.height),
            change_score=change_score,
            timestamp=time.monotonic(),
        )

    def should_emit(
        self,
        frame: CapturedFrame,
        *,
        fps: float = 1.5,
        min_burst_interval_sec: float = 0.25,
    ) -> bool:
        """Decide whether to send `frame` based on steady FPS cadence or significant visual change."""
        elapsed = frame.timestamp - self._last_sent_ts
        steady_interval = 1.0 / max(0.1, fps)
        if elapsed >= steady_interval:
            self._last_sent_ts = frame.timestamp
            return True
        if frame.change_score >= self.change_threshold and elapsed >= min_burst_interval_sec:
            self._last_sent_ts = frame.timestamp
            return True
        return False

    def close(self) -> None:
        sct = getattr(self._thread_local, "sct", None)
        if sct is not None:
            try:
                sct.close()
            except Exception:
                pass
            self._thread_local.sct = None
