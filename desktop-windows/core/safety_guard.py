"""Global safety controls: Double-Esc kill switch, mouse-override detector, action lock, and confirmation gate."""

from __future__ import annotations

import asyncio
import enum
import logging
import math
import threading
import time
from dataclasses import dataclass
from typing import Callable

try:
    from pynput import keyboard as pynput_keyboard
    from pynput import mouse as pynput_mouse
except Exception:  # pragma: no cover - headless fallback when display server unavailable
    pynput_keyboard = None
    pynput_mouse = None


logger = logging.getLogger(__name__)


class AgentSafetyState(str, enum.Enum):
    IDLE = "idle"
    LISTENING = "listening"
    ACTING = "acting"
    PAUSED = "paused"
    CONFIRMING = "confirming"
    KILLED = "killed"


@dataclass(frozen=True)
class OverrideEvent:
    distance_px: float
    expected_pos: tuple[int, int]
    actual_pos: tuple[int, int]


class SafetyGuard:
    """Coordinates Double-Esc kill switch, mouse override detection, hotkeys, and risky-action confirmation."""

    def __init__(
        self,
        *,
        double_esc_window_sec: float = 0.8,
        mouse_override_px: float = 40.0,
        toggle_hotkey: str = "<ctrl>+<shift>+<space>",
        on_emergency_stop: Callable[[str], None] | None = None,
        on_human_override: Callable[[OverrideEvent], None] | None = None,
        on_toggle_hotkey: Callable[[], None] | None = None,
        on_state_changed: Callable[[AgentSafetyState], None] | None = None,
        on_confirmation_requested: Callable[[str], None] | None = None,
    ) -> None:
        self.double_esc_window_sec = double_esc_window_sec
        self.mouse_override_px = mouse_override_px
        self.toggle_hotkey = toggle_hotkey

        self.on_emergency_stop = on_emergency_stop
        self.on_human_override = on_human_override
        self.on_toggle_hotkey = on_toggle_hotkey
        self.on_state_changed = on_state_changed
        self.on_confirmation_requested = on_confirmation_requested

        self._lock = threading.RLock()
        self._state = AgentSafetyState.IDLE
        self._last_esc_ts: float | None = None
        self._is_agent_moving = False
        self._expected_mouse_pos: tuple[int, int] | None = None

        self._action_async_lock: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending_confirmation: asyncio.Future[bool] | None = None
        self._pending_summary: str | None = None

        self._abort_flag = threading.Event()
        self._pause_flag = threading.Event()

        self._kb_listener = None
        self._hotkey_listener = None
        self._mouse_listener = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Bind the asyncio event loop used for async locks and confirmation futures."""
        with self._lock:
            self._loop = loop
            if self._action_async_lock is None:
                self._action_async_lock = asyncio.Lock()

    @property
    def action_lock(self) -> asyncio.Lock:
        if self._action_async_lock is None:
            self._action_async_lock = asyncio.Lock()
        return self._action_async_lock

    @property
    def state(self) -> AgentSafetyState:
        with self._lock:
            return self._state

    def _set_state(self, new_state: AgentSafetyState) -> None:
        with self._lock:
            changed = self._state != new_state
            self._state = new_state
        if changed and self.on_state_changed:
            self.on_state_changed(new_state)

    @property
    def is_aborted(self) -> bool:
        return self._abort_flag.is_set()

    @property
    def is_paused(self) -> bool:
        return self._pause_flag.is_set()

    def should_abort_or_pause(self) -> bool:
        return self._abort_flag.is_set() or self._pause_flag.is_set()

    def reset_for_session(self) -> None:
        """Reset abort and pause flags when starting a fresh listening session."""
        with self._lock:
            self._abort_flag.clear()
            self._pause_flag.clear()
            self._last_esc_ts = None
            self._is_agent_moving = False
            self._expected_mouse_pos = None
        self._set_state(AgentSafetyState.LISTENING)

    def resume_from_pause(self) -> None:
        """Clear a human-override pause and allow execution to continue."""
        with self._lock:
            self._pause_flag.clear()
            self._is_agent_moving = False
            self._expected_mouse_pos = None
            if self._state == AgentSafetyState.PAUSED:
                target = AgentSafetyState.LISTENING
            else:
                target = self._state
        self._set_state(target)

    # --- Global listener lifecycle ---

    def start(self) -> None:
        """Start global pynput keyboard, hotkey, and mouse listeners."""
        if pynput_keyboard is None or pynput_mouse is None:
            logger.warning("pynput unavailable; global hotkeys disabled.")
            return

        if self._kb_listener is None:
            self._kb_listener = pynput_keyboard.Listener(on_press=self._handle_key_press)
            self._kb_listener.daemon = True
            self._kb_listener.start()

        if self._hotkey_listener is None:
            try:
                self._hotkey_listener = pynput_keyboard.GlobalHotKeys(
                    {self.toggle_hotkey: self._handle_toggle_hotkey}
                )
                self._hotkey_listener.daemon = True
                self._hotkey_listener.start()
            except Exception as exc:
                logger.warning("Failed to register global hotkey %s: %s", self.toggle_hotkey, exc)

        if self._mouse_listener is None:
            self._mouse_listener = pynput_mouse.Listener(on_move=self._handle_mouse_move)
            self._mouse_listener.daemon = True
            self._mouse_listener.start()

    def stop(self) -> None:
        """Stop all pynput global listeners cleanly."""
        for listener_attr in ("_kb_listener", "_hotkey_listener", "_mouse_listener"):
            listener = getattr(self, listener_attr, None)
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
                setattr(self, listener_attr, None)

    # --- Deterministic safety triggers (directly unit-testable) ---

    def register_esc_press(self, timestamp: float | None = None) -> bool:
        """Record an Escape key press; returns True if Double-Esc kill switch fired."""
        now = time.monotonic() if timestamp is None else float(timestamp)
        triggered = False
        with self._lock:
            if self._abort_flag.is_set():
                return False
            if self._last_esc_ts is not None and (now - self._last_esc_ts) <= self.double_esc_window_sec:
                triggered = True
                self._last_esc_ts = None
            else:
                self._last_esc_ts = now

        if triggered:
            self.trigger_emergency_stop("Double-Esc kill switch activated")
        return triggered

    def trigger_emergency_stop(self, reason: str = "User pressed STOP") -> None:
        """Immediately halt all agent actions, abort active trajectories, and reject confirmations."""
        with self._lock:
            if self._abort_flag.is_set() and self._state == AgentSafetyState.KILLED:
                return
            self._abort_flag.set()
            self._pause_flag.clear()
            self._is_agent_moving = False
            self._expected_mouse_pos = None
            pending = self._pending_confirmation
            self._pending_confirmation = None
            self._pending_summary = None
            loop = self._loop

        self._set_state(AgentSafetyState.KILLED)

        if pending is not None and not pending.done():
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(lambda: not pending.done() and pending.set_result(False))
            else:
                pending.set_result(False)

        if self.on_emergency_stop:
            self.on_emergency_stop(reason)

    def begin_agent_motion(self, start_pos: tuple[int, int]) -> None:
        """Mark the start of an automated cursor motion at `start_pos`."""
        with self._lock:
            self._is_agent_moving = True
            self._expected_mouse_pos = (int(start_pos[0]), int(start_pos[1]))
            if not self._abort_flag.is_set() and not self._pause_flag.is_set():
                self._state = AgentSafetyState.ACTING
        if self.on_state_changed and not self.should_abort_or_pause():
            self.on_state_changed(AgentSafetyState.ACTING)

    def record_agent_step(self, pos: tuple[int, int]) -> None:
        """Update expected cursor coordinates immediately before issuing a PyAutoGUI move step."""
        with self._lock:
            self._expected_mouse_pos = (int(pos[0]), int(pos[1]))

    def end_agent_motion(self) -> None:
        """Clear active motion tracking after a cursor trajectory completes."""
        with self._lock:
            self._is_agent_moving = False
            self._expected_mouse_pos = None
            if self._state == AgentSafetyState.ACTING and not self._abort_flag.is_set():
                target = AgentSafetyState.PAUSED if self._pause_flag.is_set() else AgentSafetyState.LISTENING
            else:
                target = self._state
        self._set_state(target)

    def check_mouse_override(self, actual_pos: tuple[int, int]) -> bool:
        """Check whether the physical cursor diverged > `mouse_override_px` from expected agent motion.

        Returns True and pauses execution if a human override was detected.
        """
        override_event: OverrideEvent | None = None
        with self._lock:
            if not self._is_agent_moving or self._expected_mouse_pos is None:
                return False
            if self._abort_flag.is_set() or self._pause_flag.is_set():
                return False

            dx = float(actual_pos[0] - self._expected_mouse_pos[0])
            dy = float(actual_pos[1] - self._expected_mouse_pos[1])
            dist = math.hypot(dx, dy)
            if dist > self.mouse_override_px:
                self._pause_flag.set()
                self._is_agent_moving = False
                override_event = OverrideEvent(
                    distance_px=dist,
                    expected_pos=self._expected_mouse_pos,
                    actual_pos=(int(actual_pos[0]), int(actual_pos[1])),
                )

        if override_event is not None:
            self._set_state(AgentSafetyState.PAUSED)
            if self.on_human_override:
                self.on_human_override(override_event)
            return True
        return False

    # --- Confirmation gate ---

    async def request_confirmation(
        self,
        action_summary: str,
        *,
        timeout_sec: float = 60.0,
    ) -> bool:
        """Pause and await explicit user Approve/Cancel confirmation before sensitive actions."""
        if self._abort_flag.is_set():
            return False

        loop = asyncio.get_running_loop()
        with self._lock:
            self._loop = loop
            if self._pending_confirmation is not None and not self._pending_confirmation.done():
                self._pending_confirmation.set_result(False)
            fut: asyncio.Future[bool] = loop.create_future()
            self._pending_confirmation = fut
            self._pending_summary = action_summary

        self._set_state(AgentSafetyState.CONFIRMING)
        if self.on_confirmation_requested:
            self.on_confirmation_requested(action_summary)

        try:
            approved = await asyncio.wait_for(fut, timeout=timeout_sec)
            return bool(approved) and not self._abort_flag.is_set()
        except asyncio.TimeoutError:
            return False
        finally:
            with self._lock:
                if self._pending_confirmation is fut:
                    self._pending_confirmation = None
                    self._pending_summary = None
            if not self._abort_flag.is_set() and not self._pause_flag.is_set():
                self._set_state(AgentSafetyState.LISTENING)

    def resolve_confirmation(self, approved: bool) -> bool:
        """Resolve an active confirmation gate from the UI thread or test harness."""
        with self._lock:
            fut = self._pending_confirmation
            loop = self._loop
            self._pending_confirmation = None
            self._pending_summary = None

        if fut is None or fut.done():
            return False

        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(lambda: not fut.done() and fut.set_result(bool(approved)))
        else:
            fut.set_result(bool(approved))
        return True

    # --- pynput callbacks ---

    def _handle_key_press(self, key) -> None:
        if pynput_keyboard is not None and key == pynput_keyboard.Key.esc:
            self.register_esc_press()

    def _handle_toggle_hotkey(self) -> None:
        if self.on_toggle_hotkey:
            self.on_toggle_hotkey()

    def _handle_mouse_move(self, x: int, y: int) -> None:
        self.check_mouse_override((int(x), int(y)))
