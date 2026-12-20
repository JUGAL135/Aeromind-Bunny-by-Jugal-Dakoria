"""Central secret redaction, URL validation, and log sanitization utilities for AeroMind."""

from __future__ import annotations

import ipaddress
import logging
import re
from urllib.parse import urlparse


_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"sk-(?:proj-|live-|test-)?[0-9A-Za-z\-_]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?:ghp|gho|ghu|ghs|ghr)_[0-9A-Za-z]{20,}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"github_pat_[0-9A-Za-z_]{20,}"), "[REDACTED_GITHUB_PAT]"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(?i)(bearer\s+)[0-9A-Za-z\-._~+/]{16,}=*"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"([?&](?:key|api_key|token|access_token)=)[^&\s]+", re.IGNORECASE), r"\1[REDACTED]"),
    (
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY]",
    ),
]


def contains_secret(text: str) -> bool:
    """Return True if `text` matches a known API key, token, or private key pattern."""
    if not text:
        return False
    return any(pat.search(text) for pat, _ in _SECRET_PATTERNS)


def redact_secrets(text: str) -> str:
    """Scrub secret API keys, bearer tokens, URL key params, and PEM blocks from `text`."""
    if not text:
        return ""
    cleaned = text
    for pat, replacement in _SECRET_PATTERNS:
        cleaned = pat.sub(replacement, cleaned)
    return cleaned


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips credential patterns before writing logs to console or disk."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            scrubbed = redact_secrets(rendered)
            if scrubbed != rendered:
                record.msg = scrubbed
                record.args = ()
        except Exception:
            pass
        return True


def validate_safe_url(raw_url: str) -> tuple[bool, str]:
    """Allow strictly http/https URLs and block dangerous schemes or cloud metadata endpoints."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return False, "Empty URL."
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        return False, "Rejected URL containing control characters."

    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"Blocked non-HTTP(S) URL scheme '{scheme or 'none'}'."

    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "URL missing valid hostname."

    # Block cloud metadata / link-local ranges (e.g. 169.254.169.254).
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
            return False, f"Blocked restricted IP destination '{host}'."
    except ValueError:
        if host in ("metadata.google.internal", "metadata"):
            return False, f"Blocked metadata host '{host}'."

    return True, cleaned
