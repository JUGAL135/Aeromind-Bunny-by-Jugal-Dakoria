"""Transparent click-through full-screen PyQt6 annotation overlay canvas."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget


@dataclass
class ActiveAnnotation:
    shape: str
    x_norm: float
    y_norm: float
    w_norm: float
    h_norm: float
    label: str
    color: QColor
    created_at: float
    duration_sec: float


@dataclass
class ActiveRipple:
    x_norm: float
    y_norm: float
    action_type: str
    color: QColor
    created_at: float
    duration_sec: float = 1.1


class OverlayCanvas(QWidget):
    """Full-screen, always-on-top, click-through transparent annotation window."""

    def __init__(self) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        transparent_input = getattr(Qt.WindowType, "WindowTransparentForInput", None)
        if transparent_input is not None:
            flags |= transparent_input

        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

        self._annotations: list[ActiveAnnotation] = []
        self._ripples: list[ActiveRipple] = []
        self._accent_color = QColor("#14B8A6")

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 FPS only while items are active
        self._timer.timeout.connect(self._tick)

        self._sync_to_primary_screen()

    def _sync_to_primary_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())

    def set_accent_color(self, hex_color: str) -> None:
        color = QColor(hex_color)
        if color.isValid():
            self._accent_color = color

    def add_annotation(
        self,
        *,
        shape: str,
        x_norm: float,
        y_norm: float,
        w_norm: float,
        h_norm: float,
        label: str,
        duration_sec: int = 5,
        color_hex: str | None = None,
    ) -> None:
        self._sync_to_primary_screen()
        color = QColor(color_hex) if color_hex else QColor(self._accent_color)
        if not color.isValid():
            color = QColor("#14B8A6")

        self._annotations.append(
            ActiveAnnotation(
                shape=shape.lower().strip(),
                x_norm=max(0.0, min(1000.0, float(x_norm))),
                y_norm=max(0.0, min(1000.0, float(y_norm))),
                w_norm=max(16.0, min(1000.0, float(w_norm))),
                h_norm=max(16.0, min(1000.0, float(h_norm))),
                label=label.strip(),
                color=color,
                created_at=time.monotonic(),
                duration_sec=max(1.0, float(duration_sec)),
            )
        )
        if not self.isVisible():
            self.show()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def add_pointer_ripple(
        self,
        x_norm: float,
        y_norm: float,
        action_type: str = "single",
        color_hex: str | None = None,
    ) -> None:
        self._sync_to_primary_screen()
        color = QColor(color_hex) if color_hex else QColor("#60A5FA")
        self._ripples.append(
            ActiveRipple(
                x_norm=max(0.0, min(1000.0, float(x_norm))),
                y_norm=max(0.0, min(1000.0, float(y_norm))),
                action_type=action_type,
                color=color,
                created_at=time.monotonic(),
            )
        )
        if not self.isVisible():
            self.show()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def clear_all(self) -> None:
        self._annotations.clear()
        self._ripples.clear()
        self._timer.stop()
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        self._annotations = [
            ann for ann in self._annotations if (now - ann.created_at) < ann.duration_sec
        ]
        self._ripples = [
            rip for rip in self._ripples if (now - rip.created_at) < rip.duration_sec
        ]
        if not self._annotations and not self._ripples:
            self._timer.stop()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._annotations and not self._ripples:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        now = time.monotonic()
        w = max(1, self.width())
        h = max(1, self.height())

        for ann in self._annotations:
            self._draw_annotation_item(painter, ann, now, w, h)

        for rip in self._ripples:
            self._draw_ripple_item(painter, rip, now, w, h)

    def _draw_annotation_item(
        self,
        painter: QPainter,
        ann: ActiveAnnotation,
        now: float,
        w: int,
        h: int,
    ) -> None:
        elapsed = now - ann.created_at
        remaining = ann.duration_sec - elapsed
        fade_in = min(1.0, elapsed / 0.22)
        fade_out = min(1.0, remaining / 0.45)
        alpha = max(0.0, min(1.0, min(fade_in, fade_out)))
        pulse = 1.0 + 0.04 * math.sin(elapsed * 5.2)

        px = (ann.x_norm / 1000.0) * w
        py = (ann.y_norm / 1000.0) * h
        pw = max(24.0, (ann.w_norm / 1000.0) * w) * pulse
        ph = max(24.0, (ann.h_norm / 1000.0) * h) * pulse

        stroke_color = QColor(ann.color)
        stroke_color.setAlphaF(0.92 * alpha)
        fill_color = QColor(ann.color)
        fill_color.setAlphaF(0.06 * alpha)

        if ann.shape == "circle":
            rect = QRectF(px - pw / 2.0, py - ph / 2.0, pw, ph)
            painter.setPen(QPen(stroke_color, 2.0))
            painter.setBrush(fill_color)
            painter.drawEllipse(rect)
            label_anchor = QPointF(rect.center().x(), rect.top() - 8.0)

        elif ann.shape == "arrow":
            start = QPointF(px - pw * 0.65, py - ph * 0.65)
            tip = QPointF(px, py)
            painter.setPen(QPen(stroke_color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(start, tip)

            angle = math.atan2(tip.y() - start.y(), tip.x() - start.x())
            head_len = 13.0
            p_left = QPointF(
                tip.x() - head_len * math.cos(angle - 0.42),
                tip.y() - head_len * math.sin(angle - 0.42),
            )
            p_right = QPointF(
                tip.x() - head_len * math.cos(angle + 0.42),
                tip.y() - head_len * math.sin(angle + 0.42),
            )
            head = QPainterPath()
            head.moveTo(tip)
            head.lineTo(p_left)
            head.lineTo(p_right)
            head.closeSubpath()
            painter.setBrush(stroke_color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPath(head)
            label_anchor = QPointF(start.x(), start.y() - 8.0)

        elif ann.shape == "label":
            label_anchor = QPointF(px, py)

        else:  # "box"
            rect = QRectF(px, py, pw, ph)
            painter.setPen(QPen(stroke_color, 2.0))
            painter.setBrush(fill_color)
            painter.drawRoundedRect(rect, 6.0, 6.0)
            label_anchor = QPointF(rect.left(), rect.top() - 8.0)

        if ann.label:
            font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = QFontMetrics(font)
            text_w = fm.horizontalAdvance(ann.label)
            text_h = fm.height()
            pad_x, pad_y = 9.0, 4.0
            pill_w = text_w + pad_x * 2
            pill_h = text_h + pad_y * 2

            lx = max(12.0, min(w - pill_w - 12.0, label_anchor.x()))
            ly = max(12.0, min(h - pill_h - 12.0, label_anchor.y() - pill_h))
            pill_rect = QRectF(lx, ly, pill_w, pill_h)

            bg = QColor("#0D1117")
            bg.setAlphaF(0.94 * alpha)
            painter.setPen(QPen(stroke_color, 1.0))
            painter.setBrush(bg)
            painter.drawRoundedRect(pill_rect, 6.0, 6.0)

            txt_color = QColor("#E6EDF3")
            txt_color.setAlphaF(alpha)
            painter.setPen(txt_color)
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, ann.label)

    def _draw_ripple_item(
        self,
        painter: QPainter,
        rip: ActiveRipple,
        now: float,
        w: int,
        h: int,
    ) -> None:
        progress = min(1.0, (now - rip.created_at) / rip.duration_sec)
        alpha = max(0.0, 1.0 - progress)
        radius = 8.0 + 36.0 * (1.0 - (1.0 - progress) ** 3)
        cx = (rip.x_norm / 1000.0) * w
        cy = (rip.y_norm / 1000.0) * h

        ring = QColor(rip.color)
        ring.setAlphaF(0.85 * alpha)
        painter.setPen(QPen(ring, 2.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), radius, radius)

        core = QColor(rip.color)
        core.setAlphaF(0.65 * alpha)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(core)
        painter.drawEllipse(QPointF(cx, cy), 4.5, 4.5)
