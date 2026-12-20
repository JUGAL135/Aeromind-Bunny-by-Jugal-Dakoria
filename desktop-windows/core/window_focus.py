"""Windows foreground resolution helpers that avoid self-targeting AeroMind's own UI."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from typing import Any


WS_EX_TOOLWINDOW = 0x00000080
GWL_EXSTYLE = -20
_IGNORED_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def get_window_pid(hwnd: int, user32_mod: Any = None) -> int:
    """Return the owning process ID for a Windows HWND, or 0 if unavailable."""
    if not hwnd:
        return 0
    u32 = user32_mod or ctypes.windll.user32
    pid = wintypes.DWORD(0)
    u32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
    return int(pid.value)


def is_own_window(hwnd: int, *, own_pid: int | None = None, user32_mod: Any = None) -> bool:
    """Return True when `hwnd` belongs to the current AeroMind process."""
    if not hwnd:
        return False
    target_pid = os.getpid() if own_pid is None else own_pid
    return get_window_pid(hwnd, user32_mod=user32_mod) == target_pid


def _enum_external_windows(own_pid: int) -> tuple[list[int], list[int]]:
    """Collect visible non-minimized non-AeroMind windows in top-to-bottom z-order."""
    u32 = ctypes.windll.user32
    primary: list[int] = []
    fallback: list[int] = []
    rect = wintypes.RECT()
    cls_buf = ctypes.create_unicode_buffer(64)

    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not hwnd or not u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd):
            return True
        if get_window_pid(hwnd, user32_mod=u32) == own_pid:
            return True
        if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        w = int(rect.right - rect.left)
        h = int(rect.bottom - rect.top)
        if w < 120 or h < 120:
            return True

        u32.GetClassNameW(hwnd, cls_buf, len(cls_buf))
        if cls_buf.value in _IGNORED_SHELL_CLASSES:
            fallback.append(int(hwnd))
            return True

        ex_style = int(u32.GetWindowLongW(hwnd, GWL_EXSTYLE))
        if ex_style & WS_EX_TOOLWINDOW:
            fallback.append(int(hwnd))
            return True

        primary.append(int(hwnd))
        return True

    proc = enum_proc_type(_callback)
    u32.EnumWindows(proc, 0)
    return primary, fallback


def resolve_target_hwnd(
    *,
    own_pid: int | None = None,
    user32_mod: Any = None,
) -> tuple[int, bool]:
    """Return `(hwnd, was_self_focused)` picking the real external app window underneath AeroMind."""
    pid_self = os.getpid() if own_pid is None else own_pid
    u32 = user32_mod or ctypes.windll.user32

    fg = int(u32.GetForegroundWindow() or 0)
    if fg and not is_own_window(fg, own_pid=pid_self, user32_mod=u32):
        return fg, False

    if user32_mod is not None:
        # Mocked/headless test mode: avoid invoking real OS EnumWindows when user32 is injected.
        return 0, True

    primary, fallback = _enum_external_windows(pid_self)
    if primary:
        return primary[0], True
    if fallback:
        return fallback[0], True
    return 0, True


def ensure_external_focus() -> int | None:
    """Restore keyboard focus to the external target window if AeroMind currently holds focus."""
    target_hwnd, was_self = resolve_target_hwnd()
    if not target_hwnd:
        return None
    if not was_self:
        return target_hwnd

    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    fg = int(u32.GetForegroundWindow() or 0)
    fg_tid = int(u32.GetWindowThreadProcessId(fg, None)) if fg else 0
    cur_tid = int(k32.GetCurrentThreadId())
    attached = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached = bool(u32.AttachThreadInput(cur_tid, fg_tid, True))
        u32.BringWindowToTop(target_hwnd)
        u32.SetForegroundWindow(target_hwnd)
    except Exception:
        pass
    finally:
        if attached and fg_tid:
            u32.AttachThreadInput(cur_tid, fg_tid, False)
    return target_hwnd
