"""Smooth cubic Bezier cursor physics and normalized coordinate mapping for AeroMind."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Iterable

from config import SPEED_PRESETS, SpeedPreset


@dataclass(frozen=True)
class MonitorRect:
    """Physical screen rectangle in pixels."""

    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width - 1

    @property
    def bottom(self) -> int:
        return self.top + self.height - 1


@dataclass(frozen=True)
class CursorTrajectory:
    """Generated path of integer screen points and per-step sleep intervals."""

    points: list[tuple[int, int]]
    step_delays: list[float]
    total_duration: float


def clamp(value: float, low: float, high: float) -> float:
    """Clamp a numeric value strictly inside [low, high]."""
    return max(low, min(high, value))


def ease_in_out_quintic(t: float) -> float:
    """Quintic smootherstep ease-in-out curve in [0, 1] with zero endpoint velocity."""
    t_c = clamp(t, 0.0, 1.0)
    return t_c * t_c * t_c * (t_c * (6.0 * t_c - 15.0) + 10.0)


def norm_to_screen(
    x_norm: float,
    y_norm: float,
    monitor: MonitorRect,
    *,
    safe_margin_px: int = 0,
) -> tuple[int, int]:
    """Convert normalized [0, 1000] coordinates into bounded physical monitor pixels.

    Args:
        x_norm: Normalized horizontal position in [0, 1000].
        y_norm: Normalized vertical position in [0, 1000].
        monitor: Target MonitorRect dimensions and origin.
        safe_margin_px: Optional inset margin from edges (e.g. 2px to avoid PyAutoGUI corner failsafe).
    """
    nx = clamp(float(x_norm), 0.0, 1000.0) / 1000.0
    ny = clamp(float(y_norm), 0.0, 1000.0) / 1000.0

    min_x = monitor.left + safe_margin_px
    max_x = max(min_x, monitor.right - safe_margin_px)
    min_y = monitor.top + safe_margin_px
    max_y = max(min_y, monitor.bottom - safe_margin_px)

    px = round(monitor.left + nx * max(1, monitor.width - 1))
    py = round(monitor.top + ny * max(1, monitor.height - 1))
    return int(clamp(px, min_x, max_x)), int(clamp(py, min_y, max_y))


def rect_norm_to_screen(
    x_norm: float,
    y_norm: float,
    w_norm: float,
    h_norm: float,
    monitor: MonitorRect,
) -> tuple[int, int, int, int]:
    """Convert normalized [0, 1000] box coordinates into pixel (x, y, w, h)."""
    x1, y1 = norm_to_screen(x_norm, y_norm, monitor)
    x2, y2 = norm_to_screen(x_norm + max(0.0, w_norm), y_norm + max(0.0, h_norm), monitor)
    return x1, y1, max(1, x2 - x1), max(1, y2 - y1)


def _resolve_preset(preset: SpeedPreset | str) -> SpeedPreset:
    if isinstance(preset, SpeedPreset):
        return preset
    return SPEED_PRESETS.get(str(preset).lower(), SPEED_PRESETS["balanced"])


def _cubic_bezier_point(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    u: float,
) -> tuple[float, float]:
    """Evaluate a 2D cubic Bezier curve at parameter u in [0, 1]."""
    inv = 1.0 - u
    inv2 = inv * inv
    u2 = u * u
    b0 = inv2 * inv
    b1 = 3.0 * inv2 * u
    b2 = 3.0 * inv * u2
    b3 = u2 * u
    x = b0 * p0[0] + b1 * p1[0] + b2 * p2[0] + b3 * p3[0]
    y = b0 * p0[1] + b1 * p1[1] + b2 * p2[1] + b3 * p3[1]
    return x, y


def generate_bezier_path(
    start: tuple[float, float],
    end: tuple[float, float],
    preset: SpeedPreset | str = "balanced",
    *,
    monitor: MonitorRect | None = None,
    safe_margin_px: int = 2,
    rng: random.Random | None = None,
) -> CursorTrajectory:
    """Build a human-like cubic Bezier path with ease-in-out timing and micro-arc.

    All generated points are strictly bounded inside `monitor` (respecting `safe_margin_px`
    when a monitor rect is given) and end exactly on the clamped `end` point.
    """
    resolved = _resolve_preset(preset)
    rand = rng or random.Random()

    if monitor is not None:
        min_x = monitor.left + safe_margin_px
        max_x = max(min_x, monitor.right - safe_margin_px)
        min_y = monitor.top + safe_margin_px
        max_y = max(min_y, monitor.bottom - safe_margin_px)
    else:
        min_x = -10_000_000
        max_x = 10_000_000
        min_y = -10_000_000
        max_y = 10_000_000

    sx = int(clamp(round(start[0]), min_x, max_x))
    sy = int(clamp(round(start[1]), min_y, max_y))
    ex = int(clamp(round(end[0]), min_x, max_x))
    ey = int(clamp(round(end[1]), min_y, max_y))

    dx = float(ex - sx)
    dy = float(ey - sy)
    dist = math.hypot(dx, dy)

    if dist < 2.0:
        return CursorTrajectory(points=[(ex, ey)], step_delays=[0.0], total_duration=0.0)

    # Scale duration smoothly with distance inside the preset's min/max envelope.
    dist_factor = clamp(dist / 1200.0, 0.0, 1.0)
    duration = (
        resolved.min_duration_sec
        + dist_factor * (resolved.max_duration_sec - resolved.min_duration_sec)
    ) * rand.uniform(0.92, 1.08)

    steps = round(
        resolved.min_steps + dist_factor * (resolved.max_steps - resolved.min_steps)
    )
    steps = max(4, steps)

    # Perpendicular unit normal for slight natural hand arc.
    ux = dx / dist
    uy = dy / dist
    nx = -uy
    ny = ux

    arc_sign = rand.choice((-1.0, 1.0))
    arc_mag = min(140.0, dist * resolved.arc_ratio * rand.uniform(0.65, 1.25)) * arc_sign

    t1 = rand.uniform(0.24, 0.36)
    t2 = rand.uniform(0.64, 0.78)
    p1 = (
        clamp(sx + dx * t1 + nx * arc_mag, min_x, max_x),
        clamp(sy + dy * t1 + ny * arc_mag, min_y, max_y),
    )
    p2 = (
        clamp(sx + dx * t2 + nx * (arc_mag * rand.uniform(0.35, 0.75)), min_x, max_x),
        clamp(sy + dy * t2 + ny * (arc_mag * rand.uniform(0.35, 0.75)), min_y, max_y),
    )

    points: list[tuple[int, int]] = []
    delays: list[float] = []
    base_delay = duration / steps

    for i in range(steps + 1):
        t = i / steps
        u = ease_in_out_quintic(t)
        bx, by = _cubic_bezier_point((sx, sy), p1, p2, (ex, ey), u)
        px = int(clamp(round(bx), min_x, max_x))
        py = int(clamp(round(by), min_y, max_y))
        points.append((px, py))
        if i == 0:
            delays.append(0.0)
        else:
            # Slight organic timing variation around uniform step interval.
            delays.append(max(0.001, base_delay * rand.uniform(0.85, 1.15)))

    points[0] = (sx, sy)
    points[-1] = (ex, ey)
    return CursorTrajectory(
        points=points,
        step_delays=delays,
        total_duration=sum(delays),
    )


def should_use_clipboard_paste(text: str, preset: SpeedPreset | str = "balanced") -> bool:
    """Return True when text contains non-ASCII, newlines, or exceeds direct-typing threshold."""
    if not text:
        return False
    resolved = _resolve_preset(preset)
    if "\n" in text or "\r" in text or "\t" in text:
        return True
    if len(text) > resolved.paste_threshold:
        return True
    # Any non-ASCII character (Hindi, Gujarati, emoji, smart quotes) requires clipboard paste.
    return any(ord(ch) > 127 or ord(ch) < 32 for ch in text)


def iter_typing_delays(
    text: str,
    preset: SpeedPreset | str = "balanced",
    *,
    rng: random.Random | None = None,
) -> Iterable[tuple[str, float]]:
    """Yield (character, delay_sec) pairs for natural keystroke cadence."""
    resolved = _resolve_preset(preset)
    rand = rng or random.Random()
    for ch in text:
        multiplier = 1.8 if ch in " .,!?;:" else rand.uniform(0.75, 1.35)
        yield ch, resolved.char_delay_sec * multiplier
