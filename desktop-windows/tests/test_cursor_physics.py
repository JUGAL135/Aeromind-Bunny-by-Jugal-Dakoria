"""Unit tests for normalized coordinate mapping and cubic Bezier cursor physics."""

from __future__ import annotations

import math
import random

from core.cursor_physics import (
    MonitorRect,
    ease_in_out_quintic,
    generate_bezier_path,
    norm_to_screen,
    rect_norm_to_screen,
    should_use_clipboard_paste,
)


def test_norm_to_screen_primary_monitor_and_clamping() -> None:
    mon = MonitorRect(left=0, top=0, width=1920, height=1080)

    assert norm_to_screen(0, 0, mon) == (0, 0)
    assert norm_to_screen(1000, 1000, mon) == (1919, 1079)

    cx, cy = norm_to_screen(500, 500, mon)
    assert abs(cx - 960) <= 1
    assert abs(cy - 540) <= 1

    # Out-of-bounds normalized coordinates must clamp cleanly inside monitor bounds.
    assert norm_to_screen(-120, 2500, mon) == (0, 1079)

    # Safe margin protects against accidental PyAutoGUI (0, 0) failsafe corner.
    assert norm_to_screen(0, 0, mon, safe_margin_px=2) == (2, 2)
    assert norm_to_screen(1000, 1000, mon, safe_margin_px=2) == (1917, 1077)


def test_norm_to_screen_offset_secondary_monitor() -> None:
    mon = MonitorRect(left=-1920, top=120, width=1920, height=1080)
    assert norm_to_screen(0, 0, mon) == (-1920, 120)
    assert norm_to_screen(1000, 1000, mon) == (-1, 1199)


def test_rect_norm_to_screen() -> None:
    mon = MonitorRect(left=0, top=0, width=2001, height=1001)
    x, y, w, h = rect_norm_to_screen(250, 100, 500, 200, mon)
    assert (x, y, w, h) == (500, 100, 1000, 200)


def test_bezier_path_stays_strictly_within_monitor_bounds() -> None:
    mon = MonitorRect(left=0, top=0, width=1920, height=1080)
    rng = random.Random(42)

    # Edge-skimming trajectory where an unclamped perpendicular arc would go negative.
    traj = generate_bezier_path(
        (5, 4),
        (1915, 4),
        preset="balanced",
        monitor=mon,
        safe_margin_px=2,
        rng=rng,
    )

    assert len(traj.points) >= 18
    assert traj.points[0] == (5, 4)
    assert traj.points[-1] == (1915, 4)
    for px, py in traj.points:
        assert 2 <= px <= 1917
        assert 2 <= py <= 1077


def test_bezier_path_has_natural_arc_and_preset_speed_ordering() -> None:
    mon = MonitorRect(left=0, top=0, width=1920, height=1080)
    start = (120, 900)
    end = (1680, 180)

    slow_traj = generate_bezier_path(start, end, preset="slow", monitor=mon, rng=random.Random(7))
    bal_traj = generate_bezier_path(start, end, preset="balanced", monitor=mon, rng=random.Random(7))
    fast_traj = generate_bezier_path(start, end, preset="fast", monitor=mon, rng=random.Random(7))

    assert fast_traj.total_duration < bal_traj.total_duration < slow_traj.total_duration
    assert len(fast_traj.points) < len(bal_traj.points) < len(slow_traj.points)

    # Verify non-zero perpendicular arc deviation from straight segment.
    dx, dy = end[0] - start[0], end[1] - start[1]
    seg_len = math.hypot(dx, dy)
    max_perp_dist = max(
        abs(dy * (px - start[0]) - dx * (py - start[1])) / seg_len
        for px, py in bal_traj.points
    )
    assert max_perp_dist > 5.0


def test_bezier_short_distance_and_easing_curve() -> None:
    mon = MonitorRect(left=0, top=0, width=1920, height=1080)
    tiny = generate_bezier_path((500, 500), (500.4, 500.2), monitor=mon)
    assert tiny.points == [(500, 500)]
    assert tiny.total_duration == 0.0

    vals = [ease_in_out_quintic(i / 20.0) for i in range(21)]
    assert vals[0] == 0.0
    assert vals[10] == 0.5
    assert vals[-1] == 1.0
    assert all(vals[i] <= vals[i + 1] for i in range(len(vals) - 1))


def test_clipboard_paste_detection_for_multilingual_and_long_text() -> None:
    assert should_use_clipboard_paste("hello world") is False
    assert should_use_clipboard_paste("line 1\nline 2") is True
    assert should_use_clipboard_paste("मेरे दिमाग में एक आइडिया है") is True
    assert should_use_clipboard_paste("મારા મનમાં એક સરસ વિચાર છે") is True
    assert should_use_clipboard_paste("x" * 100) is True
