"""Safe Windows OS action executor implementing AeroMind's canonical cross-platform tools."""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import logging
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import pyautogui
import pyperclip

from config import AeroConfig
from core.cursor_physics import (
    MonitorRect,
    generate_bezier_path,
    iter_typing_delays,
    norm_to_screen,
    should_use_clipboard_paste,
)
from core.safety_guard import SafetyGuard
from core.security_sanitizer import redact_secrets, validate_safe_url
from core.window_focus import ensure_external_focus


logger = logging.getLogger(__name__)

# Always keep PyAutoGUI corner failsafe active for emergency physical intervention.
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.0


WINDOWS_APP_MAP: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "this pc": ["explorer.exe shell:MyComputerFolder"],
    "my computer": ["explorer.exe shell:MyComputerFolder"],
    "computer": ["explorer.exe shell:MyComputerFolder"],
    "paint": ["mspaint.exe"],
    "mspaint": ["mspaint.exe"],
    "terminal": ["wt.exe", "powershell.exe"],
    "windows terminal": ["wt.exe", "powershell.exe"],
    "powershell": ["powershell.exe"],
    "cmd": ["cmd.exe"],
    "command prompt": ["cmd.exe"],
    "task manager": ["taskmgr.exe"],
    "snipping tool": ["SnippingTool.exe"],
    "settings": ["ms-settings:"],
    "chrome": ["chrome.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"],
    "google chrome": ["chrome.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"],
    "edge": ["msedge.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"],
    "microsoft edge": ["msedge.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"],
    "vscode": ["code.cmd", "Code.exe", os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe")],
    "vs code": ["code.cmd", "Code.exe", os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe")],
    "visual studio code": ["code.cmd", "Code.exe", os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe")],
    "excel": ["excel.exe", r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE", r"C:\Program Files (x86)\Microsoft Office\root\Office16\EXCEL.EXE"],
    "word": ["winword.exe", r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE", r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE"],
    "powerpoint": ["powerpnt.exe", r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE", r"C:\Program Files (x86)\Microsoft Office\root\Office16\POWERPNT.EXE"],
    "ppt": ["powerpnt.exe", r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE", r"C:\Program Files (x86)\Microsoft Office\root\Office16\POWERPNT.EXE"],
    "notes": ["notepad.exe"],
    "docs": ["https://docs.new"],
    "google docs": ["https://docs.new"],
    "browser": ["https://www.google.com"],
    "myntra": ["https://www.myntra.com"],
    "amazon": ["https://www.amazon.in"],
    "flipkart": ["https://www.flipkart.com"],
    "youtube": ["https://www.youtube.com"],
    "google": ["https://www.google.com"],
    "gmail": ["https://mail.google.com"],
    "github": ["https://github.com"],
    "whatsapp": ["https://web.whatsapp.com"],
    "chatgpt": ["https://chatgpt.com"],
    "gemini": ["https://gemini.google.com"],
}

_BARE_DOMAIN_RE = re.compile(
    r"^[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.(?:com|in|org|net|io|ai|dev|co|app|edu|gov)(?:/[^\s]*)?$"
)


def normalize_app_or_url_target(raw: str) -> tuple[str, bool]:
    """Resolve explicit URLs, bare domains (e.g. 'myntra.com'), or bare app tokens."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return "", False
    parsed = urlparse(cleaned)
    if parsed.scheme in ("http", "https"):
        return cleaned, True
    if " " not in cleaned and _BARE_DOMAIN_RE.match(cleaned):
        return f"https://{cleaned}", True
    return cleaned, False


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


def _send_unicode_char(ch: str) -> bool:
    """Inject a single character via Win32 SendInput KEYEVENTF_UNICODE (CapsLock/IME-safe)."""
    if sys.platform != "win32" or not ch:
        return False
    encoded = ch.encode("utf-16-le")
    units = [int.from_bytes(encoded[i : i + 2], "little") for i in range(0, len(encoded), 2)]
    events = (_INPUT * (len(units) * 2))()
    idx = 0
    for code_unit in units:
        events[idx].type = 1  # INPUT_KEYBOARD
        events[idx].union.ki = _KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=0x0004, time=0, dwExtraInfo=0)
        idx += 1
        events[idx].type = 1
        events[idx].union.ki = _KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=0x0004 | 0x0002, time=0, dwExtraInfo=0)
        idx += 1
    sent = ctypes.windll.user32.SendInput(len(events), ctypes.byref(events), ctypes.sizeof(_INPUT))
    return sent == len(events)

KEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "windows": "win",
    "super": "win",
    "meta": "win",
    "escape": "esc",
    "return": "enter",
    "alt_l": "alt",
    "shift_l": "shift",
    "pageup": "pageup",
    "pagedown": "pagedown",
    "pgup": "pageup",
    "pgdn": "pagedown",
}


_BLOCKED_LAUNCH_EXTENSIONS = {
    ".bat",
    ".cmd",
    ".ps1",
    ".psm1",
    ".psd1",
    ".vbs",
    ".vbe",
    ".js",
    ".jse",
    ".wsf",
    ".wsh",
    ".hta",
    ".msi",
    ".msp",
    ".scr",
    ".pif",
    ".reg",
    ".inf",
    ".cpl",
    ".msc",
}

_BLOCKED_BINARIES = {
    "mshta",
    "rundll32",
    "regsvr32",
    "certutil",
    "bitsadmin",
    "wscript",
    "cscript",
    "wmic",
    "schtasks",
    "reg",
    "regedit",
    "sc",
    "net",
    "net1",
    "msiexec",
    "forfiles",
    "pcalua",
    "ftp",
    "curl",
    "wget",
}

ALWAYS_CONFIRM_APPS = {
    "powershell",
    "powershell.exe",
    "pwsh",
    "pwsh.exe",
    "cmd",
    "cmd.exe",
    "command prompt",
    "terminal",
    "windows terminal",
    "wt",
    "wt.exe",
    "task manager",
    "taskmgr",
    "taskmgr.exe",
}

ALWAYS_CONFIRM_HOTKEYS: set[tuple[str, ...]] = {
    ("win", "r"),
    ("win", "x"),
    ("ctrl", "shift", "esc"),
    ("ctrl", "alt", "del"),
    ("ctrl", "alt", "delete"),
}


def assess_app_launch_safety(raw: str) -> tuple[bool, bool, str]:
    """Validate an `open_app` argument against URL/binary/script execution threats.

    Returns `(allowed, requires_confirmation, message_or_normalized_target)`.
    """
    cleaned = (raw or "").strip()
    if not cleaned:
        return False, False, "Empty app_name."
    if any(ch in cleaned for ch in ("\r", "\n", "\x00", "|", "&", ";", ">", "<")):
        return False, False, "Blocked unsafe control or shell metacharacters in target."
    if cleaned.startswith(("\\\\", "//")) or ".." in cleaned:
        return False, False, "Blocked network UNC or path-traversal target."

    normalized, is_url = normalize_app_or_url_target(cleaned)
    if is_url:
        ok, msg = validate_safe_url(normalized)
        if not ok:
            return False, False, msg
        return True, False, normalized

    if ":" in cleaned:
        return False, False, "Blocked custom URI scheme or direct drive/script path."

    key = cleaned.lower()
    if "/" in cleaned or "\\" in cleaned:
        return False, False, "Blocked arbitrary file path launch; pass app name or HTTPS URL."

    ext = Path(key).suffix.lower()
    if ext in _BLOCKED_LAUNCH_EXTENSIONS:
        return False, False, f"Blocked dangerous script/installer extension '{ext}'."

    stem = Path(key).stem.lower()
    if stem in _BLOCKED_BINARIES or key in _BLOCKED_BINARIES:
        return False, False, f"Blocked high-risk system utility '{cleaned}'."

    if key in WINDOWS_APP_MAP:
        return True, (key in ALWAYS_CONFIRM_APPS), cleaned

    if ext and ext != ".exe":
        return False, False, f"Blocked non-executable target '{cleaned}'."

    return True, (key in ALWAYS_CONFIRM_APPS or f"{stem}.exe" in ALWAYS_CONFIRM_APPS), cleaned


CLOSE_OR_SYSTEM_HOTKEYS: set[tuple[str, ...]] = {
    ("alt", "f4"),
    ("ctrl", "w"),
    ("ctrl", "shift", "w"),
    ("ctrl", "q"),
    ("win", "d"),
    ("win", "m"),
    ("win", "l"),
    ("win", "down"),
    ("win", "r"),
    ("win", "x"),
    ("ctrl", "shift", "esc"),
    ("ctrl", "alt", "del"),
    ("ctrl", "alt", "delete"),
    ("alt", "space"),
}


class OSActionExecutor:
    """Executes tool calls on Windows with Bezier cursor physics, dry-run support, and SafetyGuard checks."""

    def __init__(
        self,
        config: AeroConfig,
        safety_guard: SafetyGuard,
        *,
        monitor_provider: Callable[[], MonitorRect] | None = None,
        on_dry_run_event: Callable[[str], None] | None = None,
        on_pointer_visual: Callable[[float, float, str], None] | None = None,
    ) -> None:
        self.config = config
        self.safety_guard = safety_guard
        self.monitor_provider = monitor_provider or self._default_monitor_rect
        self.on_dry_run_event = on_dry_run_event
        self.on_pointer_visual = on_pointer_visual

    @staticmethod
    def _default_monitor_rect() -> MonitorRect:
        w, h = pyautogui.size()
        return MonitorRect(left=0, top=0, width=int(w), height=int(h))

    def set_speed_preset(self, speed_name: str) -> None:
        if speed_name in ("slow", "balanced", "fast"):
            self.config.speed_preset = speed_name

    def _emit_dry_run(self, msg: str) -> None:
        logger.info("[DRY-RUN] %s", msg)
        if self.on_dry_run_event:
            self.on_dry_run_event(msg)

    async def _guard_check(self) -> dict[str, Any] | None:
        if self.safety_guard.is_aborted:
            return {"ok": False, "aborted": True, "error": "Execution halted by emergency stop."}
        if self.safety_guard.is_paused:
            return {"ok": False, "paused": True, "error": "Paused by human mouse override."}
        return None

    async def open_app(self, app_name: str) -> dict[str, Any]:
        """Launch a known Windows application or URL cleanly."""
        blocked = await self._guard_check()
        if blocked:
            return blocked

        allowed, always_confirm, detail = assess_app_launch_safety(app_name)
        if not allowed:
            logger.warning("[SECURITY] Blocked open_app(%r): %s", app_name, detail)
            return {"ok": False, "blocked": True, "error": detail}

        cleaned = (app_name or "").strip()
        if (always_confirm or self.config.require_open_close_permission) and not self.config.dry_run:
            prompt = (
                f"Open sensitive system/shell utility '{cleaned}'?"
                if always_confirm
                else f"Open '{cleaned}'?"
            )
            approved = await self.safety_guard.request_confirmation(prompt)
            if not approved:
                logger.info("[PERMISSION] Denied open_app(%s)", cleaned)
                return {
                    "ok": False,
                    "approved": False,
                    "error": f"User denied opening '{cleaned}'. Do not retry.",
                }

        resolved_target, is_url = normalize_app_or_url_target(cleaned)
        if is_url:
            if self.config.dry_run:
                self._emit_dry_run(f"open_app(url={resolved_target})")
                return {"ok": True, "dry_run": True, "launched": resolved_target}
            webbrowser.open(resolved_target)
            return {"ok": True, "launched": resolved_target}

        key = cleaned.lower()
        candidates = WINDOWS_APP_MAP.get(key, [cleaned])

        if self.config.dry_run:
            self._emit_dry_run(f"open_app(app_name={cleaned}, candidates={candidates})")
            return {"ok": True, "dry_run": True, "launched": cleaned}

        for candidate in candidates:
            if " " in candidate and candidate.startswith("explorer.exe "):
                _, arg = candidate.split(" ", 1)
                subprocess.Popen(["explorer.exe", arg], close_fds=True)
                logger.info("[OS] Launched explorer %s", arg)
                return {"ok": True, "launched": candidate}
            if candidate.startswith(("http://", "https://")):
                webbrowser.open(candidate)
                return {"ok": True, "launched": candidate}
            if key in WINDOWS_APP_MAP and candidate.endswith(":"):
                os.startfile(candidate)  # explicit allowlisted Windows URI (ms-settings:)
                return {"ok": True, "launched": candidate}

            resolved = shutil.which(candidate) or (candidate if Path(candidate).exists() else None)
            if resolved:
                try:
                    subprocess.Popen([resolved], close_fds=True)
                    return {"ok": True, "launched": resolved}
                except OSError as exc:
                    logger.warning("Failed launching %s: %s", resolved, exc)

        return {"ok": False, "error": f"Application '{cleaned}' was not found on allowlist or PATH."}

    async def tap_or_click(
        self,
        x_norm: float,
        y_norm: float,
        action_type: str = "single",
    ) -> dict[str, Any]:
        """Move cursor via cubic Bezier physics to normalized [0, 1000] target and click."""
        blocked = await self._guard_check()
        if blocked:
            return blocked

        monitor = self.monitor_provider()
        tx, ty = norm_to_screen(x_norm, y_norm, monitor, safe_margin_px=2)
        action = (action_type or "single").strip().lower()
        if action == "left":
            action = "single"

        if self.on_pointer_visual:
            self.on_pointer_visual(float(x_norm), float(y_norm), action)

        cur_x, cur_y = pyautogui.position()
        traj = generate_bezier_path(
            (cur_x, cur_y),
            (tx, ty),
            preset=self.config.get_speed_preset(),
            monitor=monitor,
            safe_margin_px=2,
        )

        if self.config.dry_run:
            self._emit_dry_run(
                f"tap_or_click(norm=({x_norm:.1f}, {y_norm:.1f}) -> px=({tx}, {ty}), "
                f"type={action}, steps={len(traj.points)}, duration={traj.total_duration:.2f}s)"
            )
            return {
                "ok": True,
                "dry_run": True,
                "pixel": [tx, ty],
                "action_type": action,
                "trajectory_steps": len(traj.points),
            }

        async with self.safety_guard.action_lock:
            self.safety_guard.begin_agent_motion((cur_x, cur_y))
            try:
                for pt, delay in zip(traj.points, traj.step_delays):
                    if self.safety_guard.should_abort_or_pause():
                        return {
                            "ok": False,
                            "interrupted": True,
                            "reason": "Aborted or paused mid-trajectory.",
                        }

                    actual = pyautogui.position()
                    if self.safety_guard.check_mouse_override((int(actual.x), int(actual.y))):
                        return {
                            "ok": False,
                            "paused": True,
                            "reason": "Human mouse override detected.",
                        }

                    self.safety_guard.record_agent_step(pt)
                    pyautogui.moveTo(pt[0], pt[1], _pause=False)
                    if delay > 0:
                        await asyncio.sleep(delay)

                if self.safety_guard.should_abort_or_pause():
                    return {"ok": False, "interrupted": True}

                await asyncio.sleep(0.025)
                if action == "double":
                    pyautogui.doubleClick(x=tx, y=ty, interval=0.08, _pause=False)
                elif action == "right":
                    pyautogui.rightClick(x=tx, y=ty, _pause=False)
                elif action == "long_press":
                    pyautogui.mouseDown(x=tx, y=ty, _pause=False)
                    await asyncio.sleep(0.55)
                    pyautogui.mouseUp(x=tx, y=ty, _pause=False)
                else:
                    pyautogui.click(x=tx, y=ty, _pause=False)

                logger.info("[OS] %s click at (%d, %d) [norm=(%.1f, %.1f)]", action, tx, ty, x_norm, y_norm)
                return {"ok": True, "pixel": [tx, ty], "action_type": action}
            except pyautogui.FailSafeException:
                self.safety_guard.trigger_emergency_stop("PyAutoGUI corner failsafe triggered")
                return {"ok": False, "aborted": True, "error": "PyAutoGUI corner failsafe triggered."}
            finally:
                self.safety_guard.end_agent_motion()

    async def move_and_click(
        self,
        x_norm: float,
        y_norm: float,
        click_type: str = "left",
    ) -> dict[str, Any]:
        """Desktop-friendly alias delegating to `tap_or_click`."""
        return await self.tap_or_click(x_norm=x_norm, y_norm=y_norm, action_type=click_type)

    async def swipe_or_scroll(
        self,
        start_x: float,
        start_y: float,
        end_x: float,
        end_y: float,
        duration_ms: int = 350,
    ) -> dict[str, Any]:
        """Move to start point and smoothly scroll vertically/horizontally according to delta."""
        blocked = await self._guard_check()
        if blocked:
            return blocked

        monitor = self.monitor_provider()
        sx, sy = norm_to_screen(start_x, start_y, monitor, safe_margin_px=2)
        dy_norm = float(end_y) - float(start_y)
        dx_norm = float(end_x) - float(start_x)

        # Convert normalized delta to wheel ticks (Windows wheel clicks; positive scrolls up).
        vertical_clicks = round((dy_norm / 100.0) * 4.0)
        horizontal_clicks = round((-dx_norm / 100.0) * 3.0)

        if self.config.dry_run:
            self._emit_dry_run(
                f"swipe_or_scroll(({start_x:.0f},{start_y:.0f})->({end_x:.0f},{end_y:.0f}), "
                f"px=({sx},{sy}), v_clicks={vertical_clicks}, h_clicks={horizontal_clicks})"
            )
            return {
                "ok": True,
                "dry_run": True,
                "v_clicks": vertical_clicks,
                "h_clicks": horizontal_clicks,
            }

        async with self.safety_guard.action_lock:
            cur = pyautogui.position()
            traj = generate_bezier_path(
                (cur.x, cur.y),
                (sx, sy),
                preset=self.config.get_speed_preset(),
                monitor=monitor,
                safe_margin_px=2,
            )
            self.safety_guard.begin_agent_motion((cur.x, cur.y))
            try:
                for pt, delay in zip(traj.points, traj.step_delays):
                    if self.safety_guard.should_abort_or_pause():
                        return {"ok": False, "interrupted": True}
                    self.safety_guard.record_agent_step(pt)
                    pyautogui.moveTo(pt[0], pt[1], _pause=False)
                    if delay > 0:
                        await asyncio.sleep(delay)

                steps = max(3, min(12, abs(vertical_clicks) or 4))
                step_sleep = max(0.01, (duration_ms / 1000.0) / steps)
                if vertical_clicks != 0:
                    per_step = max(1, abs(vertical_clicks) // steps) * (1 if vertical_clicks > 0 else -1)
                    remaining = vertical_clicks
                    for _ in range(steps):
                        if self.safety_guard.should_abort_or_pause():
                            return {"ok": False, "interrupted": True}
                        tick = per_step if abs(remaining) >= abs(per_step) else remaining
                        if tick != 0:
                            pyautogui.scroll(int(tick * 120 // 3 or tick), x=sx, y=sy, _pause=False)
                            remaining -= tick
                        await asyncio.sleep(step_sleep)

                if horizontal_clicks != 0 and hasattr(pyautogui, "hscroll"):
                    pyautogui.hscroll(int(horizontal_clicks), x=sx, y=sy, _pause=False)

                return {"ok": True, "v_clicks": vertical_clicks, "h_clicks": horizontal_clicks}
            finally:
                self.safety_guard.end_agent_motion()

    async def scroll(self, direction: str, amount: int = 3) -> dict[str, Any]:
        """Desktop-friendly alias delegating to `swipe_or_scroll`."""
        dir_low = (direction or "down").strip().lower()
        amt = max(1, min(20, int(amount)))
        dy = amt * 60 if dir_low == "up" else -amt * 60
        return await self.swipe_or_scroll(500.0, 500.0, 500.0, 500.0 + dy, duration_ms=320)

    async def type_text(
        self,
        text: str,
        press_enter: bool = False,
        x_norm: float | None = None,
        y_norm: float | None = None,
        clear_first: bool = False,
    ) -> dict[str, Any]:
        """Type short text cleanly via Unicode SendInput or paste long/Unicode blocks via pyperclip."""
        blocked = await self._guard_check()
        if blocked:
            return blocked

        content = "" if text is None else str(text)
        preset = self.config.get_speed_preset()
        use_paste = should_use_clipboard_paste(content, preset=preset)

        if x_norm is not None and y_norm is not None:
            click_res = await self.tap_or_click(x_norm, y_norm, "single")
            if not click_res.get("ok"):
                return click_res
            if not self.config.dry_run:
                await asyncio.sleep(0.09)
        elif not self.config.dry_run:
            if ensure_external_focus():
                await asyncio.sleep(0.05)

        if self.config.dry_run:
            preview = redact_secrets(content[:80]).replace("\n", "\\n")
            self._emit_dry_run(
                f"type_text(len={len(content)}, mode={'paste' if use_paste else 'keys'}, "
                f"clear_first={clear_first}, press_enter={press_enter}, preview={preview!r})"
            )
            return {
                "ok": True,
                "dry_run": True,
                "chars": len(content),
                "mode": "paste" if use_paste else "keys",
                "clear_first": clear_first,
            }

        async with self.safety_guard.action_lock:
            if clear_first and not self.safety_guard.should_abort_or_pause():
                pyautogui.hotkey("ctrl", "a", _pause=False)
                await asyncio.sleep(0.035)
                pyautogui.press("backspace", _pause=False)
                await asyncio.sleep(0.035)

            if use_paste:
                previous_clip = None
                try:
                    previous_clip = pyperclip.paste()
                except Exception:
                    previous_clip = None
                pyperclip.copy(content)
                await asyncio.sleep(0.06)
                pyautogui.hotkey("ctrl", "v", _pause=False)
                # Give Chrome/Electron enough IPC time to read clipboard before restoring previous content.
                await asyncio.sleep(0.22)
                if previous_clip is not None and previous_clip != content:
                    try:
                        pyperclip.copy(previous_clip)
                    except Exception:
                        pass
            else:
                for ch, delay in iter_typing_delays(content, preset=preset):
                    if self.safety_guard.should_abort_or_pause():
                        return {"ok": False, "interrupted": True}
                    if not _send_unicode_char(ch):
                        pyautogui.write(ch, interval=0.0, _pause=False)
                    if delay > 0:
                        await asyncio.sleep(delay)

            if press_enter and not self.safety_guard.should_abort_or_pause():
                await asyncio.sleep(0.08)
                pyautogui.press("enter", _pause=False)

            logger.info(
                "[OS] type_text chars=%d mode=%s clear=%s enter=%s",
                len(content),
                "paste" if use_paste else "keys",
                clear_first,
                press_enter,
            )
            return {
                "ok": True,
                "chars": len(content),
                "mode": "paste" if use_paste else "keys",
                "clear_first": clear_first,
            }

    async def system_nav(self, action: str | list[str]) -> dict[str, Any]:
        """Execute Windows keyboard shortcuts (e.g., 'ctrl+s', 'alt+tab', ['win', 'r'])."""
        blocked = await self._guard_check()
        if blocked:
            return blocked

        if isinstance(action, list):
            raw_keys = [str(k).strip().lower() for k in action if str(k).strip()]
        else:
            raw_str = str(action or "").strip().lower()
            # Map mobile-style nav tokens if Gemini emits them on Windows.
            mobile_to_win = {
                "back": ["alt", "left"],
                "home": ["win", "d"],
                "recents": ["win", "tab"],
            }
            if raw_str in mobile_to_win:
                raw_keys = mobile_to_win[raw_str]
            else:
                raw_keys = [part.strip() for part in raw_str.replace("-", "+").split("+") if part.strip()]

        keys = [KEY_ALIASES.get(k, k) for k in raw_keys]
        if not keys:
            return {"ok": False, "error": "No keys specified."}

        if self.config.dry_run:
            self._emit_dry_run(f"system_nav(keys={keys})")
            return {"ok": True, "dry_run": True, "keys": keys}

        key_tuple = tuple(keys)
        needs_confirm = (key_tuple in ALWAYS_CONFIRM_HOTKEYS) or (
            self.config.require_open_close_permission and key_tuple in CLOSE_OR_SYSTEM_HOTKEYS
        )
        if needs_confirm:
            combo = "+".join(keys)
            approved = await self.safety_guard.request_confirmation(
                f"System shell/window action: {combo}?"
                if key_tuple in ALWAYS_CONFIRM_HOTKEYS
                else f"Window/system action: {combo}?"
            )
            if not approved:
                logger.info("[PERMISSION] Denied system_nav(%s)", combo)
                return {
                    "ok": False,
                    "approved": False,
                    "error": f"User denied '{combo}'. Do not retry.",
                }

        async with self.safety_guard.action_lock:
            if ensure_external_focus():
                await asyncio.sleep(0.04)
            if len(keys) == 1:
                pyautogui.press(keys[0], _pause=False)
            else:
                pyautogui.hotkey(*keys, _pause=False)
            await asyncio.sleep(0.05)
            return {"ok": True, "keys": keys}

    async def press_hotkey(self, keys: list[str]) -> dict[str, Any]:
        """Desktop-friendly alias delegating to `system_nav`."""
        return await self.system_nav(keys)
