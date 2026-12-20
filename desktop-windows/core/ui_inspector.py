"""Ultra-fast Windows UI Automation locator using native COM FindAllBuildCache."""

from __future__ import annotations

import ctypes
import logging
import time
from typing import Any

import uiautomation as auto
from uiautomation import uiautomation as uia

from core.cursor_physics import MonitorRect, clamp
from core.window_focus import resolve_target_hwnd


logger = logging.getLogger(__name__)

_CONTROL_TYPE_LABELS: dict[int, str] = {
    50000: "button",
    50002: "checkbox",
    50003: "combobox",
    50004: "edit",
    50005: "link",
    50007: "listitem",
    50011: "menu_item",
    50013: "radio",
    50019: "tab",
    50020: "text",
    50024: "tree_item",
    50030: "document",
    50032: "window",
}

_INTERACTIVE_CONTROL_TYPES = {
    50000,  # Button
    50002,  # CheckBox
    50003,  # ComboBox
    50004,  # Edit (search boxes, text inputs)
    50005,  # Hyperlink
    50007,  # ListItem
    50011,  # MenuItem
    50013,  # RadioButton
    50019,  # TabItem
    50024,  # TreeItem
}


def _score_match(query_low: str, candidate_low: str) -> int:
    if not candidate_low:
        return 0
    if candidate_low == query_low:
        return 100
    if candidate_low.startswith(query_low):
        return 85
    if query_low in candidate_low:
        return 70
    tokens = [t for t in query_low.split() if t]
    if tokens and all(t in candidate_low for t in tokens):
        return 55
    return 0


def score_ui_candidate(
    query_low: str,
    *,
    name: str,
    help_text: str = "",
    aria_role: str = "",
    ctype_id: int = 0,
    y_norm: float = 500.0,
) -> int:
    """Score a UI element match, prioritizing interactive controls and in-page search boxes."""
    name_low = (name or "").strip().lower()
    help_low = (help_text or "").strip().lower()
    role_low = (aria_role or "").strip().lower()

    base = max(
        _score_match(query_low, name_low),
        int(_score_match(query_low, help_low) * 0.9),
    )
    if base == 0:
        return 0

    bonus = 15 if ctype_id in _INTERACTIVE_CONTROL_TYPES else 0
    wants_search = any(tok in query_low for tok in ("search", "find", "product", "query", "input"))
    wants_address = any(tok in query_low for tok in ("address", "url", "omnibox"))

    if ctype_id in (50003, 50004):  # Edit / ComboBox input controls
        bonus += 10
        if role_low == "searchbox":
            bonus += 10
        if wants_search and not wants_address:
            if "address and search" in name_low or ("address" in name_low and y_norm < 85.0):
                bonus -= 28
            elif y_norm > 85.0:
                bonus += 12

    return base + bonus


def _collect_cached_matches(
    hwnd: int,
    query_low: str,
    monitor: MonitorRect,
    client,
    cond,
    cache_req,
) -> tuple[list[tuple[int, dict[str, Any]]], list[dict[str, Any]]]:
    if not hwnd:
        return [], []

    matches: list[tuple[int, dict[str, Any]]] = []
    fallback_inputs: list[dict[str, Any]] = []
    try:
        ctrl = auto.ControlFromHandle(hwnd)
        if ctrl is None:
            return [], []
        arr = ctrl.Element.FindAllBuildCache(4, cond, cache_req)  # 4 = TreeScope_Descendants
        length = arr.Length
        for i in range(length):
            el = arr.GetElement(i)
            if el.CachedIsOffscreen or getattr(el, "CachedIsPassword", False):
                continue

            rect = el.CachedBoundingRectangle
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w <= 0 or h <= 0:
                continue

            cx = (rect.left + rect.right) / 2.0
            cy = (rect.top + rect.bottom) / 2.0
            if not (monitor.left <= cx <= monitor.right and monitor.top <= cy <= monitor.bottom):
                continue

            x_norm = round(clamp(((cx - monitor.left) / max(1, monitor.width - 1)) * 1000.0, 0.0, 1000.0), 1)
            y_norm = round(clamp(((cy - monitor.top) / max(1, monitor.height - 1)) * 1000.0, 0.0, 1000.0), 1)
            w_norm = round(clamp((w / max(1, monitor.width)) * 1000.0, 1.0, 1000.0), 1)
            h_norm = round(clamp((h / max(1, monitor.height)) * 1000.0, 1.0, 1000.0), 1)

            ctype_id = int(el.CachedControlType or 0)
            name = (el.CachedName or "").strip()
            help_text = (getattr(el, "CachedHelpText", None) or "").strip()
            aria_role = (getattr(el, "CachedAriaRole", None) or "").strip()

            entry = {
                "name": name or help_text or "(unnamed input)",
                "control_type": _CONTROL_TYPE_LABELS.get(ctype_id, f"type_{ctype_id}"),
                "control_type_id": ctype_id,
                "x_norm": x_norm,
                "y_norm": y_norm,
                "w_norm": w_norm,
                "h_norm": h_norm,
            }

            if ctype_id in (50003, 50004) and 85.0 <= y_norm <= 420.0 and w_norm >= 40.0:
                fallback_inputs.append(entry)

            if not name and not help_text:
                continue

            total = score_ui_candidate(
                query_low,
                name=name,
                help_text=help_text,
                aria_role=aria_role,
                ctype_id=ctype_id,
                y_norm=y_norm,
            )
            if total > 0:
                matches.append((total, entry))
    except Exception as exc:
        logger.debug("UIAutomation scan failed for hwnd=%s: %s", hwnd, exc)
    return matches, fallback_inputs


def _find_desktop_hwnd() -> int:
    user32 = ctypes.windll.user32
    progman = user32.FindWindowW("Progman", None)
    if progman and user32.FindWindowExW(progman, 0, "SHELLDLL_DefView", None):
        return progman
    worker = 0
    while True:
        worker = user32.FindWindowExW(0, worker, "WorkerW", None)
        if not worker:
            break
        if user32.FindWindowExW(worker, 0, "SHELLDLL_DefView", None):
            return worker
    return progman


def locate_ui_element_sync(
    query: str,
    monitor: MonitorRect,
) -> dict[str, Any]:
    """Locate a visible UI element by name in foreground window, taskbar, or desktop."""
    cleaned = (query or "").strip()
    if not cleaned:
        return {"found": False, "error": "Empty query."}

    query_low = cleaned.lower()
    user32 = ctypes.windll.user32
    t0 = time.perf_counter()

    with auto.UIAutomationInitializerInThread():
        client = uia._AutomationClient.instance().IUIAutomation
        cond = client.CreateTrueCondition()
        cr = client.CreateCacheRequest()
        cr.AddProperty(uia.PropertyId.NameProperty)
        cr.AddProperty(uia.PropertyId.BoundingRectangleProperty)
        cr.AddProperty(uia.PropertyId.ControlTypeProperty)
        cr.AddProperty(uia.PropertyId.IsOffscreenProperty)
        cr.AddProperty(uia.PropertyId.IsPasswordProperty)
        cr.AddProperty(uia.PropertyId.HelpTextProperty)
        cr.AddProperty(uia.PropertyId.AriaRoleProperty)

        fg_hwnd, _ = resolve_target_hwnd()
        all_matches, fallback_inputs = _collect_cached_matches(fg_hwnd, query_low, monitor, client, cond, cr)

        if not any(score >= 110 for score, _ in all_matches):
            tray_hwnd = int(user32.FindWindowW("Shell_TrayWnd", None) or 0)
            if tray_hwnd and tray_hwnd != fg_hwnd:
                tray_matches, _ = _collect_cached_matches(tray_hwnd, query_low, monitor, client, cond, cr)
                all_matches.extend(tray_matches)

        if not any(score >= 110 for score, _ in all_matches):
            desk_hwnd = int(_find_desktop_hwnd() or 0)
            if desk_hwnd and desk_hwnd != fg_hwnd:
                desk_matches, _ = _collect_cached_matches(desk_hwnd, query_low, monitor, client, cond, cr)
                all_matches.extend(desk_matches)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    if not all_matches:
        wants_search = any(tok in query_low for tok in ("search", "input", "box", "textbox", "type"))
        if wants_search and fallback_inputs:
            best_input = fallback_inputs[0]
            return {
                "found": True,
                "score": 60,
                "elapsed_ms": elapsed_ms,
                "fallback_edit": True,
                **best_input,
                "alternatives": fallback_inputs[1:6],
            }
        return {"found": False, "query": cleaned, "elapsed_ms": elapsed_ms}

    all_matches.sort(key=lambda item: item[0], reverse=True)
    best_score, best = all_matches[0]
    alternatives = [item for _, item in all_matches[1:6]]
    return {
        "found": True,
        "score": best_score,
        "elapsed_ms": elapsed_ms,
        **best,
        "alternatives": alternatives,
    }
