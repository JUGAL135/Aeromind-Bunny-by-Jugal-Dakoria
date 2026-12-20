"""AeroMind Windows desktop application entry point with qasync Qt + asyncio bridge."""

from __future__ import annotations

import argparse
import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys

from PyQt6.QtCore import QObject, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
from qasync import QEventLoop

from config import AeroConfig
from core.audio_io import AudioIOManager
from core.gemini_live import AnnotationEvent, GeminiLiveRunner, ToneUpdateEvent
from core.os_actions import OSActionExecutor
from core.safety_guard import AgentSafetyState, OverrideEvent, SafetyGuard
from core.screen_capture import ScreenCapturer
from core.security_sanitizer import SecretRedactingFilter
from ui import theme
from ui.floating_bar import FloatingPillBar
from ui.overlay_canvas import OverlayCanvas


_LOG_PATH = Path(__file__).resolve().parent / "aeromind.log"
_secret_filter = SecretRedactingFilter()
_stream_handler = logging.StreamHandler()
_stream_handler.addFilter(_secret_filter)
_file_handler = RotatingFileHandler(_LOG_PATH, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
_file_handler.addFilter(_secret_filter)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[_stream_handler, _file_handler],
)
logger = logging.getLogger("aeromind")


class AgentBridge(QObject):
    """Thread-safe Qt signal relay from pynput / sounddevice / asyncio to UI widgets."""

    tone_updated = pyqtSignal(str, str)
    annotation_requested = pyqtSignal(object)
    pointer_visual = pyqtSignal(float, float, str)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    session_state_changed = pyqtSignal(bool)
    audio_level = pyqtSignal(float, str)
    emergency_stopped = pyqtSignal(str)
    human_override = pyqtSignal(float)
    hotkey_toggled = pyqtSignal()
    confirmation_requested = pyqtSignal(str)
    safety_state_changed = pyqtSignal(str)
    transcript_received = pyqtSignal(str, str)
    activity_logged = pyqtSignal(str, str)


class AeroMindApp:
    """Coordinates PyQt6 overlay/pill bar, safety guard, OS executor, and Gemini Live."""

    def __init__(self, config: AeroConfig, loop: asyncio.AbstractEventLoop | None = None) -> None:
        self.config = config
        self._loop = loop
        self.bridge = AgentBridge()

        self.overlay = OverlayCanvas()
        self.bar = FloatingPillBar(
            config.tone_palette,
            dry_run=config.dry_run,
            ask_open_close=config.require_open_close_permission,
        )
        self.tray_icon = self._create_tray_icon()

        self.safety_guard = SafetyGuard(
            double_esc_window_sec=config.double_esc_window_sec,
            mouse_override_px=config.mouse_override_px,
            toggle_hotkey=config.toggle_hotkey,
            on_emergency_stop=lambda reason: self.bridge.emergency_stopped.emit(reason),
            on_human_override=lambda ev: self.bridge.human_override.emit(ev.distance_px),
            on_toggle_hotkey=lambda: self.bridge.hotkey_toggled.emit(),
            on_state_changed=lambda st: self.bridge.safety_state_changed.emit(st.value),
            on_confirmation_requested=lambda s: self.bridge.confirmation_requested.emit(s),
        )

        self.screen_capturer = ScreenCapturer(
            max_width=config.max_frame_width,
            jpeg_quality=config.jpeg_quality,
        )
        self.audio_io = AudioIOManager(
            input_rate=config.input_sample_rate,
            output_rate=config.output_sample_rate,
            channels=config.audio_channels,
            chunk_ms=config.audio_chunk_ms,
            on_level=lambda lvl, src: self.bridge.audio_level.emit(lvl, src),
        )
        self.os_actions = OSActionExecutor(
            config=config,
            safety_guard=self.safety_guard,
            monitor_provider=self.screen_capturer.get_primary_monitor,
            on_dry_run_event=lambda msg: self.bridge.status_changed.emit(f"Dry-run: {msg[:44]}"),
            on_pointer_visual=lambda x, y, act: self.bridge.pointer_visual.emit(x, y, act),
        )
        self.live_runner = GeminiLiveRunner(
            config=config,
            audio_io=self.audio_io,
            screen_capturer=self.screen_capturer,
            os_actions=self.os_actions,
            safety_guard=self.safety_guard,
            on_tone_update=lambda ev: self.bridge.tone_updated.emit(ev.tone, ev.status_text),
            on_annotation=lambda ev: self.bridge.annotation_requested.emit(ev),
            on_transcript=lambda role, txt: self.bridge.transcript_received.emit(role, txt),
            on_status=lambda msg: self.bridge.status_changed.emit(msg),
            on_error=lambda err: self.bridge.error_occurred.emit(err),
            on_session_state=lambda active: self.bridge.session_state_changed.emit(active),
            on_activity=lambda cat, msg: self.bridge.activity_logged.emit(cat, msg),
        )

        self._wire_signals()

    def _wire_signals(self) -> None:
        # Bridge -> UI widgets (runs strictly on Qt main thread)
        self.bridge.tone_updated.connect(self._on_tone_updated)
        self.bridge.annotation_requested.connect(self._on_annotation)
        self.bridge.pointer_visual.connect(self._on_pointer_visual)
        self.bridge.status_changed.connect(self.bar.set_status_text)
        self.bridge.error_occurred.connect(self._on_error)
        self.bridge.session_state_changed.connect(self.bar.set_listening_state)
        self.bridge.audio_level.connect(self.bar.set_audio_level)
        self.bridge.emergency_stopped.connect(self._on_emergency_stopped)
        self.bridge.human_override.connect(self._on_human_override)
        self.bridge.hotkey_toggled.connect(self._on_hotkey_toggled)
        self.bridge.confirmation_requested.connect(self.bar.show_confirmation_prompt)
        self.bridge.transcript_received.connect(self._on_transcript)
        self.bridge.activity_logged.connect(self.bar.set_activity_line)

        # UI widgets -> Async / Safety actions
        self.bar.listen_toggled.connect(self._handle_listen_toggled)
        self.bar.mute_toggled.connect(self.audio_io.set_muted)
        self.bar.mode_toggled.connect(self._handle_mode_toggled)
        self.bar.ask_gate_toggled.connect(self._handle_ask_gate_toggled)
        self.bar.stop_clicked.connect(
            lambda: self.safety_guard.trigger_emergency_stop("STOP button clicked")
        )
        self.bar.exit_clicked.connect(self.request_quit)
        self.bar.resume_clicked.connect(self._handle_resume)
        self.bar.text_submitted.connect(self._handle_text_submitted)
        self.bar.confirmation_decided.connect(self.safety_guard.resolve_confirmation)

    def _create_tray_icon(self) -> QSystemTrayIcon | None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None

        tray = QSystemTrayIcon(theme.make_vector_icon("brand", theme.ACCENT_TEAL, 32), self.bar)
        tray.setToolTip("AeroMind")

        menu = QMenu()
        show_act = QAction("Show / Hide Command Bar", menu)
        show_act.triggered.connect(self.bar.toggle_visibility_hotkey)
        menu.addAction(show_act)

        listen_act = QAction("Start / End Session", menu)
        listen_act.triggered.connect(lambda: self._handle_listen_toggled(not self.live_runner.is_running))
        menu.addAction(listen_act)

        gate_act = QAction("Ask Permission (Open / Close)", menu)
        gate_act.triggered.connect(
            lambda: self._handle_ask_gate_toggled(not self.config.require_open_close_permission)
        )
        menu.addAction(gate_act)

        mode_act = QAction("Switch LIVE / SIM Mode", menu)
        mode_act.triggered.connect(lambda: self._handle_mode_toggled(not self.config.dry_run))
        menu.addAction(mode_act)

        menu.addSeparator()
        quit_act = QAction("Exit AeroMind", menu)
        quit_act.triggered.connect(self.request_quit)
        menu.addAction(quit_act)

        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self.bar.show() or self.bar.raise_()
            if reason == QSystemTrayIcon.ActivationReason.Trigger
            else None
        )
        return tray

    def start_ui(self, *, demo_overlay: bool = False) -> None:
        self.safety_guard.start()
        if self.tray_icon is not None:
            self.tray_icon.show()
        self.overlay.show()
        self.bar.show()
        if demo_overlay:
            self.trigger_demo_overlay()

    def trigger_demo_overlay(self) -> None:
        """Render a brief non-blocking visual demo of tone glow and overlay annotations."""
        self.bar.apply_tone("guiding", "Overlay preview (dry-run)")
        self.overlay.add_annotation(
            shape="circle",
            x_norm=500,
            y_norm=500,
            w_norm=120,
            h_norm=120,
            label="AeroMind Overlay Active",
            duration_sec=4,
            color_hex="#14B8A6",
        )
        self.overlay.add_pointer_ripple(500, 500, "single", "#60A5FA")

    def shutdown(self) -> None:
        self.safety_guard.stop()
        self.screen_capturer.close()
        self.audio_io.stop()
        if self.tray_icon is not None:
            self.tray_icon.hide()
        self.overlay.close()
        self.bar.close()

    def request_quit(self) -> None:
        """Completely terminate the AeroMind application cleanly."""
        async def _quit_async() -> None:
            self.safety_guard.trigger_emergency_stop("Application exit")
            await self.live_runner.stop()
            self.shutdown()
            if self._loop is not None and self._loop.is_running():
                self._loop.stop()
            app = QApplication.instance()
            if app is not None:
                app.quit()

        self._spawn(_quit_async())

    # --- UI thread slot handlers ---

    def _on_tone_updated(self, tone: str, status_text: str) -> None:
        self.bar.apply_tone(tone, status_text)
        tones = self.config.tone_palette.get("tones", {})
        if tone in tones:
            self.overlay.set_accent_color(tones[tone].get("primary_hex", "#14B8A6"))

    def _on_annotation(self, ev: AnnotationEvent) -> None:
        self.overlay.add_annotation(
            shape=ev.shape,
            x_norm=ev.x_norm,
            y_norm=ev.y_norm,
            w_norm=ev.w_norm,
            h_norm=ev.h_norm,
            label=ev.label,
            duration_sec=ev.duration_sec,
        )

    def _on_pointer_visual(self, x_norm: float, y_norm: float, action_type: str) -> None:
        self.overlay.add_pointer_ripple(x_norm, y_norm, action_type)

    def _on_error(self, msg: str) -> None:
        logger.error(msg)
        self.bar.apply_tone("rushed", msg)

    def _spawn(self, coro) -> None:
        loop = self._loop or asyncio.get_event_loop()
        loop.create_task(coro)

    def _on_emergency_stopped(self, reason: str) -> None:
        logger.warning("EMERGENCY STOP: %s", reason)
        self.overlay.clear_all()
        self.bar.hide_confirmation_prompt()
        self.bar.set_paused_state(False)
        self.bar.apply_tone("rushed", f"STOPPED: {reason}")
        self._spawn(self.live_runner.stop())

    def _on_human_override(self, dist_px: float) -> None:
        logger.warning("Human mouse override detected (%.1f px)", dist_px)
        self.live_runner.cancel_pending_tools()
        self.bar.set_paused_state(True, f"Mouse moved ({dist_px:.0f}px) — paused")

    def _on_hotkey_toggled(self) -> None:
        # Strictly toggles bar visibility only — never starts listening or acts without user click.
        self.bar.toggle_visibility_hotkey()

    def _handle_ask_gate_toggled(self, enabled: bool) -> None:
        self.config.require_open_close_permission = bool(enabled)
        self.bar.set_ask_gate_enabled(self.config.require_open_close_permission)

    def _on_transcript(self, role: str, text: str) -> None:
        logger.info("[%s] %s", role.upper(), text)
        if role == "user":
            self.bar.set_status_text(f"You: {text}")

    def _handle_listen_toggled(self, should_start: bool) -> None:
        if should_start:
            self.bar.set_paused_state(False)
            self._spawn(self.live_runner.start())
        else:
            self._spawn(self.live_runner.stop())
            self.bar.apply_tone("calm", "Paused — press Start to listen")

    def _handle_mode_toggled(self, dry_run: bool) -> None:
        self.config.dry_run = bool(dry_run)
        self.bar.set_dry_run_mode(self.config.dry_run)
        if self.config.dry_run:
            self.bar.apply_tone("calm", "SIM mode (no OS clicks)")
        else:
            self.bar.apply_tone("calm", "LIVE mode ready")

    def _handle_resume(self) -> None:
        self.safety_guard.resume_from_pause()
        self.bar.set_paused_state(False)
        self.bar.apply_tone("calm", "Resumed — listening")

    def _handle_text_submitted(self, text: str) -> None:
        async def _send() -> None:
            if not self.live_runner.is_running:
                await self.live_runner.start()
            await self.live_runner.send_text_command(text)

        self._spawn(_send())


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="aeromind",
        description="AeroMind BYOK real-time voice & screen Windows agent",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run UI, overlay, and Gemini Live voice/tone detection without moving OS mouse or typing.",
    )
    parser.add_argument(
        "--no-audio",
        action="store_true",
        help="Disable sounddevice mic/speaker streams (text-input fallback mode).",
    )
    parser.add_argument(
        "--speed",
        choices=["slow", "balanced", "fast"],
        default=None,
        help="Initial cursor movement speed preset.",
    )
    parser.add_argument(
        "--demo-overlay",
        action="store_true",
        help="Render a sample annotation ripple on startup to verify overlay rendering.",
    )
    parser.add_argument(
        "--auto-start",
        action="store_true",
        help="Connect to Gemini Live immediately on startup.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = AeroConfig.load(
        dry_run=args.dry_run,
        no_audio=args.no_audio,
        speed=args.speed,
    )

    qt_app = QApplication(sys.argv[:1])
    qt_app.setQuitOnLastWindowClosed(False)

    loop = QEventLoop(qt_app)
    asyncio.set_event_loop(loop)

    aero = AeroMindApp(config, loop=loop)
    aero.start_ui(demo_overlay=args.demo_overlay)

    if args.auto_start:
        loop.create_task(aero.live_runner.start())

    try:
        with loop:
            return loop.run_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        aero.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
