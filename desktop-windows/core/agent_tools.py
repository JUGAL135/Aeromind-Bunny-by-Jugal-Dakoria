"""Safe, read-only agentic inspection tools: screen text reader, clipboard reader, and local file viewer."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pyperclip
import uiautomation as auto
from uiautomation import uiautomation as uia

from core.cursor_physics import MonitorRect
from core.security_sanitizer import redact_secrets
from core.window_focus import resolve_target_hwnd


logger = logging.getLogger(__name__)

_MAX_READ_BYTES = 256 * 1024  # 256 KB strict cap to avoid memory exhaustion on large files

_ALLOWED_READ_EXTENSIONS = {
    ".txt",
    ".md",
    ".csv",
    ".tsv",
    ".json",
    ".yaml",
    ".yml",
    ".xml",
    ".html",
    ".htm",
    ".log",
    ".py",
    ".js",
    ".ts",
    ".kt",
    ".java",
    ".css",
    ".sql",
    ".ini",
    ".toml",
}

_BLOCKED_NAME_SUBSTRINGS = (
    ".env",
    "secret",
    "credential",
    "password",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    ".pem",
    ".pfx",
    ".p12",
    ".jks",
    ".kdbx",
    ".key",
    "token",
    "keystore",
    "hosts.yml",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "aeromind.log",
    "login data",
    "cookies",
    "authorized_keys",
    "known_hosts",
    "kubeconfig",
    "serviceaccount",
    "appsettings.production",
    "launchsettings",
)

_BLOCKED_DIRS = (
    "\\windows\\",
    "\\programdata\\",
    "\\appdata\\roaming\\",
    "\\appdata\\locallow\\",
    "\\appdata\\local\\google\\",
    "\\appdata\\local\\microsoft\\",
    "\\appdata\\local\\brave",
    "\\appdata\\local\\github",
    "\\appdata\\local\\packages\\",
    "\\.ssh",
    "\\.aws",
    "\\.gnupg",
    "\\.kube",
    "\\.docker",
    "\\.azure",
    "\\.git\\",
    "\\.config\\gh",
)


def is_sensitive_path(path: Path) -> bool:
    """Return True if a file path appears to hold secrets, keys, browser profiles, or OS/config stores."""
    low_name = path.name.lower()
    low_full = str(path).lower().replace("/", "\\")
    if any(tok in low_name for tok in _BLOCKED_NAME_SUBSTRINGS):
        return True
    if any(d in low_full for d in _BLOCKED_DIRS):
        return True
    return False


def read_clipboard_sync(*, max_chars: int = 8000) -> dict[str, Any]:
    """Read current clipboard text cleanly without modifying it, scrubbing any accidental secret."""
    try:
        content = pyperclip.paste() or ""
    except Exception as exc:
        return {"ok": False, "error": f"Could not read clipboard: {exc}"}

    scrubbed = redact_secrets(content)
    trimmed = scrubbed[:max_chars]
    return {
        "ok": True,
        "untrusted_data": True,
        "chars": len(scrubbed),
        "truncated": len(scrubbed) > max_chars,
        "text": trimmed,
    }


def read_local_file_sync(file_path: str, *, max_chars: int = 16000) -> dict[str, Any]:
    """Read a non-secret local text/code/data file strictly read-only."""
    raw = (file_path or "").strip().strip('"').strip("'")
    if not raw:
        return {"ok": False, "error": "Empty file_path."}
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        return {"ok": False, "blocked": True, "error": "Invalid characters in file path."}

    try:
        candidate = Path(raw).expanduser()
        if candidate.is_symlink():
            return {"ok": False, "blocked": True, "error": "Blocked: symbolic links cannot be read."}
        path = candidate.resolve()
        if path.is_symlink():
            return {"ok": False, "blocked": True, "error": "Blocked: symbolic links cannot be read."}
    except Exception as exc:
        return {"ok": False, "error": f"Invalid file path: {exc}"}

    if not path.exists() or not path.is_file():
        return {"ok": False, "error": f"File not found: {path}"}

    if is_sensitive_path(candidate) or is_sensitive_path(path):
        return {
            "ok": False,
            "blocked": True,
            "error": "Blocked: reading secret, credential, appdata, key, or system files is not allowed.",
        }

    if path.suffix.lower() not in _ALLOWED_READ_EXTENSIONS:
        return {
            "ok": False,
            "error": f"Unsupported file type '{path.suffix}'. Allowed: text/code/data files only.",
        }

    try:
        size_bytes = path.stat().st_size
        if size_bytes > _MAX_READ_BYTES:
            return {
                "ok": False,
                "blocked": True,
                "error": f"File exceeds safe read limit ({size_bytes} > {_MAX_READ_BYTES} bytes).",
            }
        content = path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return {"ok": False, "error": f"Failed reading file: {exc}"}

    scrubbed = redact_secrets(content)
    return {
        "ok": True,
        "untrusted_data": True,
        "path": str(path),
        "chars": len(scrubbed),
        "truncated": len(scrubbed) > max_chars,
        "content": scrubbed[:max_chars],
    }


def read_screen_text_sync(
    monitor: MonitorRect,
    *,
    max_items: int = 100,
) -> dict[str, Any]:
    """Extract verbatim visible labels/text from the active foreground window in reading order."""
    cap = max(10, min(250, int(max_items)))
    items: list[tuple[float, float, str]] = []
    seen: set[str] = set()
    window_title = ""

    with auto.UIAutomationInitializerInThread():
        fg_hwnd, _ = resolve_target_hwnd()
        if not fg_hwnd:
            return {"ok": False, "error": "No foreground window detected."}

        client = uia._AutomationClient.instance().IUIAutomation
        cond = client.CreateTrueCondition()
        cr = client.CreateCacheRequest()
        cr.AddProperty(uia.PropertyId.NameProperty)
        cr.AddProperty(uia.PropertyId.BoundingRectangleProperty)
        cr.AddProperty(uia.PropertyId.IsOffscreenProperty)
        cr.AddProperty(uia.PropertyId.IsPasswordProperty)

        try:
            ctrl = auto.ControlFromHandle(fg_hwnd)
            window_title = redact_secrets((ctrl.Name or "").strip())
            arr = ctrl.Element.FindAllBuildCache(4, cond, cr)  # 4 = TreeScope_Descendants
            for i in range(arr.Length):
                el = arr.GetElement(i)
                if el.CachedIsOffscreen or getattr(el, "CachedIsPassword", False):
                    continue
                name = redact_secrets((el.CachedName or "").strip())
                if not name or len(name) > 220 or name in seen:
                    continue
                rect = el.CachedBoundingRectangle
                if (rect.right - rect.left) <= 0 or (rect.bottom - rect.top) <= 0:
                    continue
                cx = (rect.left + rect.right) / 2.0
                cy = (rect.top + rect.bottom) / 2.0
                if not (monitor.left <= cx <= monitor.right and monitor.top <= cy <= monitor.bottom):
                    continue
                seen.add(name)
                items.append((float(rect.top), float(rect.left), name))
        except Exception as exc:
            logger.debug("read_screen_text failed: %s", exc)
            return {"ok": False, "error": f"UI text read failed: {exc}"}

    items.sort(key=lambda t: (round(t[0] / 12.0), t[1]))
    lines = [entry[2] for entry in items[:cap]]
    return {
        "ok": True,
        "untrusted_data": True,
        "window_title": window_title,
        "count": len(lines),
        "truncated": len(items) > cap,
        "items": lines,
    }
