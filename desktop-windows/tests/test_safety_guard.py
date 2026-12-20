"""Unit tests for SafetyGuard Double-Esc kill switch, mouse override, and confirmation gate."""

from __future__ import annotations

import asyncio

from config import AeroConfig
from core.cursor_physics import MonitorRect
from core.os_actions import OSActionExecutor
from core.safety_guard import AgentSafetyState, OverrideEvent, SafetyGuard


def test_double_esc_kill_switch_timing_window() -> None:
    stops: list[str] = []
    guard = SafetyGuard(
        double_esc_window_sec=0.8,
        on_emergency_stop=stops.append,
    )
    guard.reset_for_session()

    # Single Esc does not stop
    assert guard.register_esc_press(10.0) is False
    assert guard.is_aborted is False

    # Second Esc outside 0.8s window resets timer instead of firing
    assert guard.register_esc_press(10.95) is False
    assert guard.is_aborted is False

    # Second Esc within 0.8s window triggers immediate kill switch
    assert guard.register_esc_press(11.45) is True
    assert guard.is_aborted is True
    assert guard.state == AgentSafetyState.KILLED
    assert len(stops) == 1

    # Held-key Esc auto-repeats after kill must not re-fire emergency stop
    assert guard.register_esc_press(11.50) is False
    assert guard.register_esc_press(11.55) is False
    assert len(stops) == 1


def test_mouse_override_threshold_and_resume() -> None:
    overrides: list[OverrideEvent] = []
    guard = SafetyGuard(
        mouse_override_px=40.0,
        on_human_override=overrides.append,
    )
    guard.reset_for_session()

    # Moving mouse while idle does not pause anything
    assert guard.check_mouse_override((500, 500)) is False
    assert guard.is_paused is False

    guard.begin_agent_motion((100, 100))
    guard.record_agent_step((120, 120))

    # Small sub-40px jitter (~38.4px) is tolerated
    assert guard.check_mouse_override((144, 150)) is False
    assert guard.is_paused is False

    # >40px divergence (~42.4px) triggers immediate human override pause
    assert guard.check_mouse_override((150, 150)) is True
    assert guard.is_paused is True
    assert guard.state == AgentSafetyState.PAUSED
    assert len(overrides) == 1
    assert overrides[0].distance_px > 40.0

    guard.resume_from_pause()
    assert guard.is_paused is False
    assert guard.state == AgentSafetyState.LISTENING


def test_confirmation_gate_approve_cancel_and_abort() -> None:
    async def _run() -> None:
        prompts: list[str] = []
        guard = SafetyGuard(on_confirmation_requested=prompts.append)
        guard.reset_for_session()

        # Approve flow
        task_ok = asyncio.create_task(guard.request_confirmation("Send email to team", timeout_sec=5.0))
        await asyncio.sleep(0.02)
        assert guard.state == AgentSafetyState.CONFIRMING
        assert prompts == ["Send email to team"]
        assert guard.resolve_confirmation(True) is True
        assert await task_ok is True

        # Cancel flow
        task_no = asyncio.create_task(guard.request_confirmation("Delete draft.txt", timeout_sec=5.0))
        await asyncio.sleep(0.02)
        assert guard.resolve_confirmation(False) is True
        assert await task_no is False

        # Emergency Double-Esc while confirmation is pending must immediately return False
        task_kill = asyncio.create_task(guard.request_confirmation("Submit payment", timeout_sec=5.0))
        await asyncio.sleep(0.02)
        assert guard.register_esc_press(1.0) is False
        assert guard.register_esc_press(1.2) is True
        assert await task_kill is False
        assert guard.is_aborted is True

    asyncio.run(_run())


def test_dry_run_os_actions_and_shared_protocol_loaded() -> None:
    async def _run() -> None:
        cfg = AeroConfig.load(dry_run=True, no_audio=True)
        assert len(cfg.protocol["tools"]) == 12
        assert "gemini-4-live" in cfg.model

        guard = SafetyGuard()
        guard.reset_for_session()
        events: list[str] = []
        executor = OSActionExecutor(
            config=cfg,
            safety_guard=guard,
            monitor_provider=lambda: MonitorRect(0, 0, 1920, 1080),
            on_dry_run_event=events.append,
        )

        r1 = await executor.open_app("Notepad")
        r2 = await executor.tap_or_click(500, 500, "single")
        r3 = await executor.type_text("नमस्ते AeroMind", press_enter=True)
        r4 = await executor.system_nav("ctrl+s")
        r5 = await executor.swipe_or_scroll(500, 500, 500, 200)

        assert all(r.get("ok") and r.get("dry_run") for r in (r1, r2, r3, r4, r5))
        assert len(events) == 5

    asyncio.run(_run())


def test_open_and_close_require_permission_when_gate_enabled() -> None:
    async def _run() -> None:
        cfg = AeroConfig.load(dry_run=False, no_audio=True)
        cfg.require_open_close_permission = True

        requested: list[str] = []
        guard = SafetyGuard(on_confirmation_requested=requested.append)
        guard.reset_for_session()
        executor = OSActionExecutor(
            config=cfg,
            safety_guard=guard,
            monitor_provider=lambda: MonitorRect(0, 0, 1920, 1080),
        )

        # Denying open_app blocks launch cleanly
        open_task = asyncio.create_task(executor.open_app("Notepad"))
        await asyncio.sleep(0.02)
        assert any("Open 'Notepad'" in msg for msg in requested)
        guard.resolve_confirmation(False)
        open_res = await open_task
        assert open_res["ok"] is False
        assert open_res["approved"] is False

        # Denying alt+f4 blocks closing window cleanly
        close_task = asyncio.create_task(executor.system_nav("alt+f4"))
        await asyncio.sleep(0.02)
        assert any("alt+f4" in msg for msg in requested)
        guard.resolve_confirmation(False)
        close_res = await close_task
        assert close_res["ok"] is False
        assert close_res["approved"] is False

    asyncio.run(_run())


def test_read_local_file_blocks_secrets_and_reads_safe_text(tmp_path) -> None:
    from core.agent_tools import read_local_file_sync

    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=secret_value", encoding="utf-8")
    blocked = read_local_file_sync(str(env_file))
    assert blocked["ok"] is False
    assert blocked["blocked"] is True

    notes = tmp_path / "comparison.txt"
    notes.write_text("Option A: $20/mo\nOption B: Free", encoding="utf-8")
    ok = read_local_file_sync(str(notes))
    assert ok["ok"] is True
    assert "Option B: Free" in ok["content"]


def test_default_open_close_runs_without_popup_and_wasapi_resampler() -> None:
    import numpy as np
    from core.audio_io import AudioIOManager

    cfg = AeroConfig.load(dry_run=True, no_audio=True)
    assert cfg.require_open_close_permission is False

    samples_48k = np.ones(4800, dtype=np.float32) * 1000.0
    out_16k = AudioIOManager._resample_mono_int16(samples_48k, 48000, 16000)
    assert out_16k.shape == (1600,)
    assert int(out_16k[0]) == 1000

    samples_44k = np.ones(4410, dtype=np.float32) * 500.0
    out_44_to_16 = AudioIOManager._resample_mono_int16(samples_44k, 44100, 16000)
    assert out_44_to_16.shape == (1600,)
