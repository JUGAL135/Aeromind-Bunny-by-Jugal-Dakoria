"""Unit tests for URL normalization, in-page search UI ranking, focus protection, and typing schema."""

from __future__ import annotations

import asyncio

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from config import AeroConfig
from core.cursor_physics import MonitorRect
from core.os_actions import WINDOWS_APP_MAP, OSActionExecutor, normalize_app_or_url_target
from core.safety_guard import SafetyGuard
from core.ui_inspector import score_ui_candidate
from core.window_focus import resolve_target_hwnd
from ui.floating_bar import FloatingPillBar


def test_normalize_app_or_url_target_and_site_shortcuts() -> None:
    assert normalize_app_or_url_target("myntra.com") == ("https://myntra.com", True)
    assert normalize_app_or_url_target("www.myntra.com/men-polo") == ("https://www.myntra.com/men-polo", True)
    assert normalize_app_or_url_target("https://www.myntra.com") == ("https://www.myntra.com", True)
    assert normalize_app_or_url_target("Notepad") == ("Notepad", False)
    assert WINDOWS_APP_MAP["myntra"] == ["https://www.myntra.com"]
    assert WINDOWS_APP_MAP["amazon"] == ["https://www.amazon.in"]


def test_type_text_clear_first_schema_and_brotherly_prompt() -> None:
    async def _run() -> None:
        cfg = AeroConfig.load(dry_run=True, no_audio=True)
        prompt = cfg.system_prompt
        assert "Bunny" in prompt
        assert "Jugal Dakoria" in prompt
        assert "Sir" in prompt
        assert "bhai" in prompt.lower()

        tools_by_name = {t["name"]: t for t in cfg.protocol["tools"]}
        type_props = tools_by_name["type_text"]["parameters"]["properties"]
        assert "clear_first" in type_props

        guard = SafetyGuard()
        guard.reset_for_session()
        executor = OSActionExecutor(
            config=cfg,
            safety_guard=guard,
            monitor_provider=lambda: MonitorRect(0, 0, 1920, 1080),
        )
        res = await executor.type_text(
            "men shirt of polo",
            press_enter=True,
            clear_first=True,
        )
        assert res["ok"] is True
        assert res["clear_first"] is True
        assert res["chars"] == len("men shirt of polo")

    asyncio.run(_run())


def test_ui_candidate_scoring_prefers_inpage_search_over_chrome_omnibox() -> None:
    omnibox_score = score_ui_candidate(
        "search",
        name="Address and search bar",
        ctype_id=50004,
        y_norm=56.0,
    )
    myntra_score = score_ui_candidate(
        "search",
        name="Search for products, brands and more",
        aria_role="searchbox",
        ctype_id=50004,
        y_norm=132.0,
    )
    placeholder_only_score = score_ui_candidate(
        "search",
        name="",
        help_text="Search for products, brands and more",
        ctype_id=50004,
        y_norm=132.0,
    )

    assert myntra_score > omnibox_score
    assert placeholder_only_score > omnibox_score


def test_window_focus_distinguishes_own_pid_vs_external() -> None:
    class _FakeUser32:
        def __init__(self, fg_hwnd: int, pid_map: dict[int, int]) -> None:
            self._fg = fg_hwnd
            self._pid_map = pid_map

        def GetForegroundWindow(self) -> int:
            return self._fg

        def GetWindowThreadProcessId(self, hwnd: int, pid_ref) -> int:
            # ctypes.byref(DWORD) wraps ._obj on CPython ctypes
            target = getattr(pid_ref, "_obj", None)
            if target is not None:
                target.value = self._pid_map.get(hwnd, 0)
            return 1

    ext_u32 = _FakeUser32(fg_hwnd=101, pid_map={101: 4242})
    assert resolve_target_hwnd(own_pid=9999, user32_mod=ext_u32) == (101, False)

    self_u32 = _FakeUser32(fg_hwnd=202, pid_map={202: 9999})
    assert resolve_target_hwnd(own_pid=9999, user32_mod=self_u32) == (0, True)


def test_floating_bar_does_not_steal_focus_on_action_buttons() -> None:
    app = QApplication.instance() or QApplication([])
    cfg = AeroConfig.load(dry_run=True, no_audio=True)
    bar = FloatingPillBar(cfg.tone_palette, dry_run=True, ask_open_close=False)
    assert bar.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating) is True
    assert bar.listen_btn.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert bar.stop_btn.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert bar.mute_btn.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert isinstance(app, QApplication)
    bar.close()
