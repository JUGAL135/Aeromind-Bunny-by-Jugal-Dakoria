"""Security hardening unit tests covering prompt-injection defenses, allowlists, and secret redaction."""

from __future__ import annotations

import asyncio
import logging

from config import AeroConfig
from core.agent_tools import is_sensitive_path, read_local_file_sync
from core.cursor_physics import MonitorRect
from core.os_actions import OSActionExecutor, assess_app_launch_safety
from core.safety_guard import SafetyGuard
from core.security_sanitizer import SecretRedactingFilter, redact_secrets, validate_safe_url


def test_open_app_blocks_scripts_lolbins_schemes_and_metadata() -> None:
    blocked_cases = [
        "payload.bat",
        "evil.ps1",
        "dropper.vbs",
        "mshta.exe",
        "rundll32",
        "regsvr32",
        "certutil",
        "javascript:alert(1)",
        "file:///C:/Windows/System32/cmd.exe",
        "ms-msdt:id",
        "http://169.254.169.254/latest/meta-data",
        r"\\attacker-smb\share\evil.exe",
        "notepad & calc.exe",
        r"C:\Temp\unknown_binary.exe",
    ]
    for target in blocked_cases:
        allowed, _confirm, _msg = assess_app_launch_safety(target)
        assert allowed is False, f"Expected blocked for {target!r}"

    allowed_ok, confirm_ok, url_norm = assess_app_launch_safety("https://www.myntra.com")
    assert allowed_ok is True and confirm_ok is False and url_norm == "https://www.myntra.com"

    allowed_ps, confirm_ps, _ = assess_app_launch_safety("powershell")
    assert allowed_ps is True and confirm_ps is True


def test_validate_safe_url_blocks_restricted_schemes_and_hosts() -> None:
    assert validate_safe_url("https://github.com")[0] is True
    assert validate_safe_url("http://169.254.169.254/")[0] is False
    assert validate_safe_url("http://metadata.google.internal/")[0] is False
    assert validate_safe_url("javascript:alert(1)")[0] is False
    assert validate_safe_url("https://example.com\r\nInjected")[0] is False


def test_sensitive_shells_and_win_r_always_require_confirmation() -> None:
    async def _run() -> None:
        cfg = AeroConfig.load(dry_run=False, no_audio=True)
        cfg.require_open_close_permission = False

        prompts: list[str] = []
        guard = SafetyGuard(on_confirmation_requested=prompts.append)
        guard.reset_for_session()
        executor = OSActionExecutor(
            config=cfg,
            safety_guard=guard,
            monitor_provider=lambda: MonitorRect(0, 0, 1920, 1080),
        )

        # Blocked LOLBin fails before prompting
        lol_res = await executor.open_app("mshta.exe")
        assert lol_res["ok"] is False and lol_res["blocked"] is True
        assert prompts == []

        # Interactive shell triggers confirmation even when open/close gate is False
        ps_task = asyncio.create_task(executor.open_app("powershell"))
        await asyncio.sleep(0.02)
        assert any("powershell" in p.lower() for p in prompts)
        guard.resolve_confirmation(False)
        ps_res = await ps_task
        assert ps_res["ok"] is False and ps_res["approved"] is False

        # Win+R Run dialog always triggers confirmation even when open/close gate is False
        winr_task = asyncio.create_task(executor.system_nav("win+r"))
        await asyncio.sleep(0.02)
        assert any("win+r" in p.lower() for p in prompts)
        guard.resolve_confirmation(False)
        winr_res = await winr_task
        assert winr_res["ok"] is False and winr_res["approved"] is False

    asyncio.run(_run())


def test_file_reader_blocks_credential_stores_large_files_and_redacts_keys(tmp_path) -> None:
    from pathlib import Path

    assert is_sensitive_path(Path(r"C:\Users\demo\AppData\Roaming\GitHub CLI\hosts.yml")) is True
    assert is_sensitive_path(Path(r"C:\Users\demo\AppData\Local\Google\Chrome\User Data\Default\Preferences")) is True
    assert is_sensitive_path(Path(r"C:\Users\demo\.npmrc")) is True
    assert is_sensitive_path(Path(r"C:\Users\demo\project\.git\config")) is True
    assert is_sensitive_path(Path(r"C:\Users\demo\aeromind.log")) is True

    # Redact accidental secrets inside otherwise safe readable files
    leaked_txt = tmp_path / "notes.txt"
    leaked_txt.write_text(
        "My key is AIzaSyDummyGoogleKey1234567890abcdef and ghp_DummyGitHubToken1234567890abcd",
        encoding="utf-8",
    )
    res = read_local_file_sync(str(leaked_txt))
    assert res["ok"] is True
    assert res["untrusted_data"] is True
    assert "AIzaSyDummy" not in res["content"]
    assert "ghp_Dummy" not in res["content"]
    assert "[REDACTED_GOOGLE_KEY]" in res["content"]
    assert "[REDACTED_GITHUB_TOKEN]" in res["content"]

    # Reject files exceeding 256 KB read cap
    huge_txt = tmp_path / "huge.txt"
    huge_txt.write_text("a" * (270 * 1024), encoding="utf-8")
    huge_res = read_local_file_sync(str(huge_txt))
    assert huge_res["ok"] is False and huge_res["blocked"] is True


def test_secret_redaction_and_log_filter() -> None:
    sample = "url=wss://host?key=AIzaSySecret1234567890abcdefghij&x=1 bearer sk-proj-SecretOpenAIKey1234567890"
    scrubbed = redact_secrets(sample)
    assert "AIzaSy" not in scrubbed
    assert "sk-proj-" not in scrubbed

    filt = SecretRedactingFilter()
    rec = logging.LogRecord(
        name="aeromind",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Token leaked: %s",
        args=("ghp_TestSecretToken1234567890abcdef",),
        exc_info=None,
    )
    assert filt.filter(rec) is True
    assert "ghp_TestSecretToken" not in rec.getMessage()
    assert "[REDACTED_GITHUB_TOKEN]" in rec.getMessage()
