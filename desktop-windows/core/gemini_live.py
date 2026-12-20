"""Async Gemini Multimodal Live API WebSocket client bridging audio, screen, and tool calls."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from typing import Any, Callable

from google import genai
from google.genai import types

from config import AeroConfig
from core.agent_tools import read_clipboard_sync, read_local_file_sync, read_screen_text_sync
from core.audio_io import AudioIOManager
from core.os_actions import OSActionExecutor
from core.safety_guard import SafetyGuard
from core.screen_capture import ScreenCapturer
from core.security_sanitizer import redact_secrets
from core.ui_inspector import locate_ui_element_sync


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AnnotationEvent:
    shape: str
    x_norm: float
    y_norm: float
    w_norm: float
    h_norm: float
    label: str
    duration_sec: int


@dataclass(frozen=True)
class ToneUpdateEvent:
    tone: str
    status_text: str


class GeminiLiveRunner:
    """Streams mic audio + screen frames to Gemini 4 Live and dispatches tool calls safely."""

    def __init__(
        self,
        config: AeroConfig,
        audio_io: AudioIOManager,
        screen_capturer: ScreenCapturer,
        os_actions: OSActionExecutor,
        safety_guard: SafetyGuard,
        *,
        on_tone_update: Callable[[ToneUpdateEvent], None] | None = None,
        on_annotation: Callable[[AnnotationEvent], None] | None = None,
        on_transcript: Callable[[str, str], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_session_state: Callable[[bool], None] | None = None,
        on_activity: Callable[[str, str], None] | None = None,
    ) -> None:
        self.config = config
        self.audio_io = audio_io
        self.screen_capturer = screen_capturer
        self.os_actions = os_actions
        self.safety_guard = safety_guard

        self.on_tone_update = on_tone_update
        self.on_annotation = on_annotation
        self.on_transcript = on_transcript
        self.on_status = on_status
        self.on_error = on_error
        self.on_session_state = on_session_state
        self.on_activity = on_activity

        self._running = False
        self._session = None
        self._session_task: asyncio.Task | None = None
        self._tool_queue: asyncio.Queue[Any] | None = None
        self._active_tool_task: asyncio.Task | None = None
        self._mic_queue: asyncio.Queue[bytes] | None = None
        self._text_outbox: asyncio.Queue[str] | None = None
        self._resumption_handle: str | None = None

    @property
    def is_running(self) -> bool:
        return self._running

    def build_function_declarations(self) -> list[types.FunctionDeclaration]:
        """Build SDK FunctionDeclaration objects directly from shared/protocol.json."""
        decls: list[types.FunctionDeclaration] = []
        non_blocking_tools = {"update_tone_state", "draw_annotation"}
        for tool in self.config.protocol.get("tools", []):
            name = tool["name"]
            behavior = (
                types.Behavior.NON_BLOCKING
                if name in non_blocking_tools
                else types.Behavior.BLOCKING
            )
            decls.append(
                types.FunctionDeclaration(
                    name=name,
                    description=tool["description"],
                    parameters=tool["parameters"],
                    behavior=behavior,
                )
            )
        return decls

    def build_live_config(self, *, include_web_search: bool | None = None) -> types.LiveConnectConfig:
        """Create Gemini 4 Live v1beta configuration tuned for precision, grounding, and low latency."""
        decls = self.build_function_declarations()
        use_search = self.config.enable_web_search if include_web_search is None else include_web_search
        tools_list: list[types.Tool] = []
        if use_search:
            tools_list.append(types.Tool(google_search=types.GoogleSearch()))
        tools_list.append(types.Tool(function_declarations=decls))

        resumption = (
            types.SessionResumptionConfig(handle=self._resumption_handle)
            if self._resumption_handle
            else types.SessionResumptionConfig()
        )
        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self.config.voice_name
                    )
                )
            ),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                    prefix_padding_ms=200,
                    silence_duration_ms=650,
                )
            ),
            system_instruction=types.Content(
                parts=[types.Part(text=self.config.system_prompt)]
            ),
            tools=tools_list,
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow()
            ),
            session_resumption=resumption,
        )

    async def start(self) -> None:
        """Start streaming microphone, screen frames, and Live API session."""
        if self._running:
            return

        if not self.config.api_key or self.config.api_key == "your_key_here":
            msg = "Missing GEMINI_API_KEY in .env — add your own Gemini API key to connect."
            if self.on_error:
                self.on_error(msg)
            return

        loop = asyncio.get_running_loop()
        self.safety_guard.bind_loop(loop)
        self.safety_guard.reset_for_session()

        self._mic_queue = asyncio.Queue(maxsize=48)
        self._tool_queue = asyncio.Queue()
        self._text_outbox = asyncio.Queue()
        self.audio_io.bind(loop, self._mic_queue)

        if not self.config.no_audio:
            audio_ok = self.audio_io.start()
            if not audio_ok and self.on_status:
                self.on_status("Mic unavailable — text mode active")

        self._running = True
        if self.on_session_state:
            self.on_session_state(True)

        self._session_task = asyncio.create_task(self._run_session_loop(), name="gemini-live-session")

    async def stop(self) -> None:
        """Stop session, audio streams, and pending tool tasks cleanly."""
        self._running = False
        self.cancel_pending_tools()
        self.audio_io.stop()

        if self._session_task is not None and not self._session_task.done():
            self._session_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._session_task
        self._session_task = None
        self._session = None

        if self.on_session_state:
            self.on_session_state(False)

    def drain_queued_tools(self) -> None:
        """Discard unstarted queued tool calls without cancelling an atomic running step."""
        if self._tool_queue is not None:
            while not self._tool_queue.empty():
                try:
                    self._tool_queue.get_nowait()
                    self._tool_queue.task_done()
                except asyncio.QueueEmpty:
                    break

    def cancel_pending_tools(self) -> None:
        """Immediately drain queued tool calls and cancel any in-flight tool execution."""
        self.audio_io.clear_playback()
        self.drain_queued_tools()
        if self._active_tool_task is not None and not self._active_tool_task.done():
            self._active_tool_task.cancel()

    async def send_text_command(self, text: str) -> None:
        """Send a user text fallback command into the live session (or log in dry mode)."""
        cleaned = (text or "").strip()
        if not cleaned:
            return
        if self.on_transcript:
            self.on_transcript("user", cleaned)
        if self._text_outbox is not None and self._running:
            await self._text_outbox.put(cleaned)

    async def _run_session_loop(self) -> None:
        client = genai.Client(
            api_key=self.config.api_key,
            http_options={"api_version": self.config.api_version},
        )

        use_web_search = self.config.enable_web_search
        while self._running and not self.safety_guard.is_aborted:
            reconnect_requested = False
            tasks: list[asyncio.Task] = []
            try:
                if self.on_status:
                    mode_tag = " [SIM]" if self.config.dry_run else ""
                    self.on_status(f"Connecting{mode_tag}...")

                live_cfg = self.build_live_config(include_web_search=use_web_search)
                async with client.aio.live.connect(
                    model=self.config.model,
                    config=live_cfg,
                ) as session:
                    self._session = session
                    if self.on_status:
                        prefix = "Simulation active" if self.config.dry_run else "Listening"
                        search_tag = " · Web" if use_web_search else ""
                        self.on_status(f"{prefix}{search_tag}")

                    tasks = [
                        asyncio.create_task(self._audio_sender(session), name="audio-sender"),
                        asyncio.create_task(self._video_sender(session), name="video-sender"),
                        asyncio.create_task(self._text_sender(session), name="text-sender"),
                        asyncio.create_task(self._tool_worker(session), name="tool-worker"),
                        asyncio.create_task(self._receiver(session), name="live-receiver"),
                    ]
                    done, pending = await asyncio.wait(
                        tasks,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for t in pending:
                        t.cancel()
                    for t in pending:
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await t

                    for t in done:
                        if t.cancelled():
                            continue
                        exc = t.exception()
                        if exc is not None:
                            if not self._running or self.safety_guard.is_aborted:
                                logger.debug("Ignoring %s during stop: %s", type(exc).__name__, exc)
                                continue
                            raise exc
                        if t.get_name() == "live-receiver" and self._running:
                            reconnect_requested = True
            except asyncio.CancelledError:
                break
            except Exception as exc:
                err_low = str(exc).lower()
                if use_web_search and any(
                    tok in err_low for tok in ("search", "1007", "1011", "quota", "unsupported", "billing")
                ):
                    logger.warning("Retrying Live connect without google_search: %s", exc)
                    use_web_search = False
                    if self.on_activity:
                        self.on_activity("info", "Web search quota unavailable; using screen + local tools.")
                    continue
                logger.exception("Gemini Live session error: %s", exc)
                if self.on_error:
                    self.on_error(f"Connection error: {exc}")
                break
            finally:
                for t in tasks:
                    if not t.done():
                        t.cancel()
                    elif not t.cancelled():
                        with contextlib.suppress(Exception):
                            t.exception()
                self._session = None

            if not reconnect_requested or not self._running or self.safety_guard.is_aborted:
                break
            await asyncio.sleep(0.5)

        self._running = False
        self.audio_io.stop()
        if self.on_session_state:
            self.on_session_state(False)

    async def _audio_sender(self, session) -> None:
        assert self._mic_queue is not None
        while self._running and not self.safety_guard.is_aborted:
            chunk = await self._mic_queue.get()
            if not self._running:
                break
            await session.send_realtime_input(
                audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
            )

    async def _video_sender(self, session) -> None:
        poll_interval = min(0.25, 1.0 / max(1.0, self.config.capture_fps * 3.0))
        while self._running and not self.safety_guard.is_aborted:
            frame = await asyncio.to_thread(self.screen_capturer.capture_frame)
            if self.screen_capturer.should_emit(frame, fps=self.config.capture_fps):
                await session.send_realtime_input(
                    video=types.Blob(data=frame.jpeg_bytes, mime_type="image/jpeg")
                )
            await asyncio.sleep(poll_interval)

    async def _text_sender(self, session) -> None:
        assert self._text_outbox is not None
        while self._running and not self.safety_guard.is_aborted:
            text = await self._text_outbox.get()
            await session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=text)]),
                turn_complete=True,
            )

    async def _receiver(self, session) -> None:
        while self._running and not self.safety_guard.is_aborted:
            async for msg in session.receive():
                if not self._running:
                    return

                if getattr(msg, "session_resumption_update", None):
                    upd = msg.session_resumption_update
                    if getattr(upd, "resumable", False) and getattr(upd, "new_handle", None):
                        self._resumption_handle = upd.new_handle

                if getattr(msg, "go_away", None):
                    logger.info("Gemini Live GoAway received; reconnecting gracefully.")
                    return

                sc = getattr(msg, "server_content", None)
                if sc is not None:
                    if sc.interrupted:
                        # Stop spoken playback and discard queued future actions without killing an atomic click;
                        # user Double-Esc / STOP / mouse override explicitly halts running tool execution.
                        self.audio_io.clear_playback()
                        self.drain_queued_tools()
                        if self.on_status:
                            self.on_status("Interrupted — listening")

                    if sc.input_transcription and sc.input_transcription.text:
                        if self.on_transcript:
                            self.on_transcript("user", sc.input_transcription.text)

                    if sc.output_transcription and sc.output_transcription.text:
                        if self.on_transcript:
                            self.on_transcript("model", sc.output_transcription.text)

                    if sc.model_turn and sc.model_turn.parts:
                        for part in sc.model_turn.parts:
                            if part.inline_data and part.inline_data.data:
                                self.audio_io.enqueue_playback(part.inline_data.data)

                tool_call = getattr(msg, "tool_call", None)
                if tool_call and tool_call.function_calls and self._tool_queue is not None:
                    for fc in tool_call.function_calls:
                        await self._tool_queue.put(fc)

    async def _tool_worker(self, session) -> None:
        assert self._tool_queue is not None
        os_sync_tools = {
            "open_app",
            "tap_or_click",
            "move_and_click",
            "swipe_or_scroll",
            "scroll",
            "type_text",
            "system_nav",
            "press_hotkey",
        }
        while self._running:
            fc = await self._tool_queue.get()
            try:
                fc_args = dict(fc.args or {})
                logger.info("[TOOL CALL] %s(%s)", fc.name, redact_secrets(str(fc_args)))
                if self.safety_guard.is_aborted:
                    result = {"ok": False, "aborted": True}
                else:
                    task = asyncio.create_task(self.dispatch_tool_call(fc.name, fc_args))
                    self._active_tool_task = task
                    try:
                        result = await task
                    except asyncio.CancelledError:
                        result = {"ok": False, "interrupted": True}
                    finally:
                        self._active_tool_task = None

                safe_result_str = redact_secrets(str(result))
                logger.info("[TOOL RESULT] %s -> %s", fc.name, safe_result_str)
                if result.get("approved") is False:
                    # Cancel duplicate or queued follow-ups after an explicit user Deny.
                    self.drain_queued_tools()
                if self.on_activity:
                    tag = "denied" if result.get("approved") is False else ("error" if result.get("ok") is False else "action")
                    self.on_activity(tag, f"{fc.name}: {safe_result_str[:96]}")

                # Let Windows UI settle briefly and push a fresh screen frame before returning tool_response
                if fc.name in os_sync_tools and result.get("ok") and not self.config.dry_run:
                    await asyncio.sleep(0.12)
                    fresh = await asyncio.to_thread(self.screen_capturer.capture_frame)
                    await session.send_realtime_input(
                        video=types.Blob(data=fresh.jpeg_bytes, mime_type="image/jpeg")
                    )

                await session.send_tool_response(
                    function_responses=[
                        types.FunctionResponse(
                            id=fc.id,
                            name=fc.name,
                            response=result,
                        )
                    ]
                )
            except Exception as exc:
                logger.exception("Error dispatching tool %s: %s", getattr(fc, "name", "?"), exc)
            finally:
                self._tool_queue.task_done()

    async def dispatch_tool_call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a single canonical tool call (and legacy desktop aliases) locally."""
        if name == "open_app":
            return await self.os_actions.open_app(str(args.get("app_name", "")))

        if name == "tap_or_click":
            return await self.os_actions.tap_or_click(
                x_norm=float(args.get("x_norm", 500)),
                y_norm=float(args.get("y_norm", 500)),
                action_type=str(args.get("action_type", "single")),
            )

        if name == "move_and_click":
            return await self.os_actions.move_and_click(
                x_norm=float(args.get("x_norm", 500)),
                y_norm=float(args.get("y_norm", 500)),
                click_type=str(args.get("click_type", "left")),
            )

        if name == "swipe_or_scroll":
            return await self.os_actions.swipe_or_scroll(
                start_x=float(args.get("start_x", 500)),
                start_y=float(args.get("start_y", 500)),
                end_x=float(args.get("end_x", 500)),
                end_y=float(args.get("end_y", 350)),
                duration_ms=int(args.get("duration_ms", 350)),
            )

        if name == "scroll":
            return await self.os_actions.scroll(
                direction=str(args.get("direction", "down")),
                amount=int(args.get("amount", 3)),
            )

        if name == "type_text":
            x_val = args.get("x_norm")
            y_val = args.get("y_norm")
            return await self.os_actions.type_text(
                text=str(args.get("text", "")),
                press_enter=bool(args.get("press_enter", False)),
                x_norm=float(x_val) if x_val is not None else None,
                y_norm=float(y_val) if y_val is not None else None,
                clear_first=bool(args.get("clear_first", False)),
            )

        if name == "system_nav":
            return await self.os_actions.system_nav(args.get("action", ""))

        if name == "press_hotkey":
            return await self.os_actions.press_hotkey(list(args.get("keys", [])))

        if name == "draw_annotation":
            event = AnnotationEvent(
                shape=str(args.get("shape", "circle")).lower(),
                x_norm=float(args.get("x_norm", 500)),
                y_norm=float(args.get("y_norm", 500)),
                w_norm=float(args.get("w_norm", 120)),
                h_norm=float(args.get("h_norm", 120)),
                label=str(args.get("label", "")),
                duration_sec=max(1, min(30, int(args.get("duration_sec", 5)))),
            )
            if self.on_annotation:
                self.on_annotation(event)
            return {"ok": True, "drawn": event.shape, "label": event.label}

        if name == "update_tone_state":
            tone = str(args.get("tone", "calm")).lower()
            status_text = str(args.get("status_text", ""))[:64]
            tones = self.config.tone_palette.get("tones", {})
            if tone in tones:
                self.os_actions.set_speed_preset(tones[tone].get("cursor_speed", "balanced"))
            if self.on_tone_update:
                self.on_tone_update(ToneUpdateEvent(tone=tone, status_text=status_text))
            return {"ok": True, "tone": tone, "status_text": status_text}

        if name == "request_confirmation":
            summary = str(args.get("action_summary", "Confirm sensitive action?"))
            approved = await self.safety_guard.request_confirmation(summary)
            return {"approved": approved, "action_summary": summary}

        if name == "locate_ui_element":
            query = str(args.get("query", ""))
            monitor = self.screen_capturer.get_primary_monitor()
            return await asyncio.to_thread(locate_ui_element_sync, query, monitor)

        if name == "read_screen_text":
            max_items = int(args.get("max_items", 100))
            monitor = self.screen_capturer.get_primary_monitor()
            return await asyncio.to_thread(read_screen_text_sync, monitor, max_items=max_items)

        if name == "read_clipboard":
            max_chars = int(args.get("max_chars", 8000))
            return await asyncio.to_thread(read_clipboard_sync, max_chars=max_chars)

        if name == "read_local_file":
            file_path = str(args.get("file_path", ""))
            return await asyncio.to_thread(read_local_file_sync, file_path)

        return {"ok": False, "error": f"Unknown tool: {name}"}
