"""Centralized enterprise design tokens and crisp monochrome vector icons for AeroMind."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap


# Matte obsidian workstation palette (Linear / Raycast inspired — zero neon/purple clichés)
BG_BASE = "#0D1117"
BG_ELEVATED = "#161B22"
BG_INPUT = "#0A0E14"
BG_HOVER = "#21262D"
BG_ACTIVE = "#262C36"
BORDER_SUBTLE = "#2B3340"
BORDER_STRONG = "#3C4656"

TEXT_PRIMARY = "#E6EDF3"
TEXT_SECONDARY = "#9BA6B2"
TEXT_MUTED = "#6E7681"

ACCENT_BLUE = "#3B82F6"
ACCENT_BLUE_HOVER = "#2563EB"
ACCENT_TEAL = "#0D9488"
ACCENT_AMBER = "#D97706"
ACCENT_RED = "#DC2626"
ACCENT_GREEN = "#16A34A"
ACCENT_YELLOW = "#CA8A04"

FONT_UI = "Segoe UI"


def icon_button_qss(
    *,
    active: bool = False,
    accent: str = ACCENT_TEAL,
    danger: bool = False,
) -> str:
    if danger:
        return (
            f"QPushButton {{ background: transparent; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 7px; padding: 0px; }}"
            f"QPushButton:hover {{ background: {ACCENT_RED}; border-color: {ACCENT_RED}; }}"
        )
    if active:
        return (
            f"QPushButton {{ background: rgba(13, 148, 136, 0.16); border: 1px solid {accent}; "
            f"border-radius: 7px; padding: 0px; }}"
            f"QPushButton:hover {{ background: rgba(13, 148, 136, 0.26); }}"
        )
    return (
        f"QPushButton {{ background: transparent; border: 1px solid transparent; "
        f"border-radius: 7px; padding: 0px; }}"
        f"QPushButton:hover {{ background: {BG_HOVER}; border-color: {BORDER_SUBTLE}; }}"
    )


def action_button_qss(bg: str, hover: str, fg: str = TEXT_PRIMARY, border: str = "none") -> str:
    return (
        f"QPushButton {{ color: {fg}; background: {bg}; border: {border}; "
        f"border-radius: 6px; padding: 6px 12px; font-family: '{FONT_UI}'; "
        f"font-size: 11px; font-weight: 600; }}"
        f"QPushButton:hover {{ background: {hover}; }}"
    )


def make_vector_icon(kind: str, color_hex: str = TEXT_PRIMARY, size: int = 16) -> QIcon:
    """Paint a crisp 1.5px stroke Lucide-style monochrome icon with zero external assets."""
    scale = 2  # HiDPI supersampling
    dim = size * scale
    pm = QPixmap(dim, dim)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(scale, scale)

    pen = QPen(QColor(color_hex), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "mic":
        p.drawRoundedRect(QRectF(6.0, 2.2, 4.0, 7.2), 2.0, 2.0)
        p.drawArc(QRectF(3.8, 5.2, 8.4, 6.2), 180 * 16, 180 * 16)
        p.drawLine(QPointF(8.0, 11.4), QPointF(8.0, 13.8))
        p.drawLine(QPointF(5.8, 13.8), QPointF(10.2, 13.8))
    elif kind == "mic_off":
        p.drawLine(QPointF(2.8, 2.8), QPointF(13.2, 13.2))
        p.drawRoundedRect(QRectF(6.0, 2.2, 4.0, 7.2), 2.0, 2.0)
        p.drawArc(QRectF(3.8, 5.2, 8.4, 6.2), 210 * 16, 120 * 16)
        p.drawLine(QPointF(8.0, 11.4), QPointF(8.0, 13.8))
    elif kind == "command":
        p.drawRoundedRect(QRectF(2.2, 3.0, 11.6, 10.0), 2.0, 2.0)
        p.drawLine(QPointF(5.0, 6.2), QPointF(7.2, 8.0))
        p.drawLine(QPointF(7.2, 8.0), QPointF(5.0, 9.8))
        p.drawLine(QPointF(8.6, 10.0), QPointF(11.0, 10.0))
    elif kind == "shield":
        from PyQt6.QtGui import QPainterPath

        path = QPainterPath()
        path.moveTo(8.0, 2.0)
        path.lineTo(13.0, 4.0)
        path.lineTo(13.0, 8.0)
        path.quadTo(13.0, 12.0, 8.0, 14.0)
        path.quadTo(3.0, 12.0, 3.0, 8.0)
        path.lineTo(3.0, 4.0)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(6.0, 8.1), QPointF(7.4, 9.6))
        p.drawLine(QPointF(7.4, 9.6), QPointF(10.3, 6.5))
    elif kind == "shield_off":
        from PyQt6.QtGui import QPainterPath

        path = QPainterPath()
        path.moveTo(8.0, 2.0)
        path.lineTo(13.0, 4.0)
        path.lineTo(13.0, 8.0)
        path.quadTo(13.0, 12.0, 8.0, 14.0)
        path.quadTo(3.0, 12.0, 3.0, 8.0)
        path.lineTo(3.0, 4.0)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(3.2, 3.2), QPointF(12.8, 12.8))
    elif kind == "stop":
        p.setBrush(QColor(color_hex))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(4.4, 4.4, 7.2, 7.2), 1.4, 1.4)
    elif kind == "close":
        p.drawLine(QPointF(4.2, 4.2), QPointF(11.8, 11.8))
        p.drawLine(QPointF(11.8, 4.2), QPointF(4.2, 11.8))
    elif kind == "brand":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(color_hex), 1.6))
        p.drawEllipse(QRectF(2.5, 2.5, 11.0, 11.0))
        p.setBrush(QColor(color_hex))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(6.1, 6.1, 3.8, 3.8))

    p.end()
    pm.setDevicePixelRatio(scale)
    return QIcon(pm)
