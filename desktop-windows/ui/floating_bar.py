"""Enterprise-grade frameless floating command bar for AeroMind (no neon/vibe-coded clutter)."""

from __future__ import annotations

import math
import time
from typing import Any

from PyQt6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui import theme


class CompactLevelMeter(QWidget):
    """Minimal 5-bar vertical audio meter matching workstation command bars."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(26, 18)
        self._color = QColor(theme.ACCENT_BLUE)
        self._level = 0.05
        self._active = False
        self._phase = 0.0

    def set_tone(self, hex_color: str) -> None:
        c = QColor(hex_color)
        if c.isValid():
            self._color = c
        self.update()

    def set_level(self, level: float, active: bool) -> None:
        self._active = active
        target = max(0.05, min(1.0, float(level)))
        self._level = self._level * 0.55 + target * 0.45
        self.update()

    def tick(self) -> None:
        self._phase += 0.16
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bars = 5
        bar_w = 2.5
        gap = (self.width() - bars * bar_w) / (bars - 1)
        mid_y = self.height() / 2.0

        for i in range(bars):
            if self._active:
                w = 0.45 + 0.55 * math.sin(self._phase + i * 0.9)
                amp = max(0.20, min(1.0, (0.22 + 0.78 * self._level) * w))
                alpha = 0.95
            else:
                amp = 0.18
                alpha = 0.35

            bh = max(3.0, amp * (self.height() - 2.0))
            c = QColor(self._color)
            c.setAlphaF(alpha)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(i * (bar_w + gap), mid_y - bh / 2.0, bar_w, bh), 1.2, 1.2)


def _divider() -> QFrame:
    line = QFrame()
    line.setFixedWidth(1)
    line.setFixedHeight(20)
    line.setStyleSheet(f"background: {theme.BORDER_SUBTLE}; border: none;")
    return line


def _h_divider() -> QFrame:
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet(f"background: {theme.BORDER_SUBTLE}; border: none;")
    return line


class FloatingPillBar(QWidget):
    """Matte obsidian always-on-top command bar with strict inline permission approvals."""

    listen_toggled = pyqtSignal(bool)
    mute_toggled = pyqtSignal(bool)
    mode_toggled = pyqtSignal(bool)
    ask_gate_toggled = pyqtSignal(bool)
    stop_clicked = pyqtSignal()
    exit_clicked = pyqtSignal()
    resume_clicked = pyqtSignal()
    text_submitted = pyqtSignal(str)
    confirmation_decided = pyqtSignal(bool)

    def __init__(
        self,
        tone_palette: dict[str, Any],
        *,
        dry_run: bool = False,
        ask_open_close: bool = True,
    ) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._palette = tone_palette
        self._dry_run = dry_run
        self._ask_gate = ask_open_close
        self._is_listening = False
        self._is_muted = False
        self._drag_offset: QPoint | None = None
        self._accent = QColor(theme.ACCENT_BLUE)
        self._confirm_active = False

        self._build_ui()
        self.apply_tone("calm", "Idle — click Start")
        self._center_on_screen()

        self._meter_timer = QTimer(self)
        self._meter_timer.setInterval(45)
        self._meter_timer.timeout.connect(self.meter.tick)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Primary single-row toolbar (8px grid)
        row_host = QWidget(self)
        row = QHBoxLayout(row_host)
        row.setContentsMargins(14, 10, 10, 9)
        row.setSpacing(8)

        # Brand dot + name + meter
        self.status_dot = QLabel()
        self.status_dot.setFixedSize(8, 8)
        self._update_dot(theme.TEXT_MUTED)
        row.addWidget(self.status_dot)

        self.brand_label = QLabel("AeroMind")
        self.brand_label.setStyleSheet(
            f"color: {theme.TEXT_PRIMARY}; font-family: '{theme.FONT_UI}'; "
            "font-size: 12px; font-weight: 700; letter-spacing: 0.2px;"
        )
        row.addWidget(self.brand_label)

        self.meter = CompactLevelMeter(self)
        row.addWidget(self.meter)

        row.addWidget(_divider())

        # Status readout
        status_col = QVBoxLayout()
        status_col.setContentsMargins(0, 0, 0, 0)
        status_col.setSpacing(0)

        self.tone_label = QLabel("IDLE")
        self.tone_label.setStyleSheet(
            f"color: {theme.TEXT_MUTED}; font-family: '{theme.FONT_UI}'; "
            "font-size: 9px; font-weight: 700; letter-spacing: 0.8px;"
        )
        status_col.addWidget(self.tone_label)

        self.status_label = QLabel("Idle — click Start")
        self.status_label.setMinimumWidth(180)
        self.status_label.setMaximumWidth(290)
        self.status_label.setStyleSheet(
            f"color: {theme.TEXT_SECONDARY}; font-family: '{theme.FONT_UI}'; font-size: 11px;"
        )
        status_col.addWidget(self.status_label)
        row.addLayout(status_col)

        row.addWidget(_divider())

        # Start / End primary control
        self.listen_btn = QPushButton("Start")
        self.listen_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.listen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.listen_btn.setStyleSheet(
            theme.action_button_qss(theme.ACCENT_BLUE_HOVER, theme.ACCENT_BLUE)
        )
        self.listen_btn.clicked.connect(lambda: self.listen_toggled.emit(not self._is_listening))
        row.addWidget(self.listen_btn)

        # Resume (hidden unless mouse override paused)
        self.resume_btn = QPushButton("Resume")
        self.resume_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.resume_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.resume_btn.setStyleSheet(
            theme.action_button_qss(theme.ACCENT_AMBER, "#B45309")
        )
        self.resume_btn.clicked.connect(self.resume_clicked.emit)
        self.resume_btn.setVisible(False)
        row.addWidget(self.resume_btn)

        # Crisp icon buttons
        self.mute_btn = self._icon_btn("mic", "Mute / Unmute microphone")
        self.mute_btn.clicked.connect(self._on_mute_clicked)
        row.addWidget(self.mute_btn)

        self.cmd_btn = self._icon_btn("command", "Open command & verdict drawer")
        self.cmd_btn.clicked.connect(self._toggle_drawer)
        row.addWidget(self.cmd_btn)

        self.gate_btn = self._icon_btn(
            "shield" if self._ask_gate else "shield_off",
            "Ask permission before opening or closing any app/window",
        )
        self.gate_btn.setStyleSheet(theme.icon_button_qss(active=self._ask_gate))
        self.gate_btn.clicked.connect(self._on_gate_clicked)
        row.addWidget(self.gate_btn)

        # Compact LIVE / SIM switch
        self.mode_btn = QPushButton("SIM" if self._dry_run else "LIVE")
        self.mode_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_btn.setToolTip("Toggle LIVE PC control vs SIM (safe dry-run)")
        self.mode_btn.clicked.connect(self._on_mode_clicked)
        self._refresh_mode_style()
        row.addWidget(self.mode_btn)

        row.addWidget(_divider())

        # Emergency Stop & Complete Exit
        self.stop_btn = self._icon_btn("stop", "Emergency stop active task (Double-Esc)", color=theme.ACCENT_RED, danger=True)
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        row.addWidget(self.stop_btn)

        self.exit_btn = self._icon_btn("close", "Quit AeroMind completely", color=theme.TEXT_SECONDARY)
        self.exit_btn.clicked.connect(self.exit_clicked.emit)
        row.addWidget(self.exit_btn)

        root.addWidget(row_host)

        # Collapsible Command & Activity Drawer
        self.drawer = QWidget(self)
        drawer_layout = QVBoxLayout(self.drawer)
        drawer_layout.setContentsMargins(14, 0, 14, 10)
        drawer_layout.setSpacing(6)
        drawer_layout.addWidget(_h_divider())

        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self.text_input = QLineEdit(self.drawer)
        self.text_input.setPlaceholderText("Ask which option is better, compare on screen, or issue a command...")
        self.text_input.setStyleSheet(
            f"QLineEdit {{ color: {theme.TEXT_PRIMARY}; background: {theme.BG_INPUT}; "
            f"border: 1px solid {theme.BORDER_SUBTLE}; border-radius: 7px; "
            f"padding: 6px 10px; font-family: '{theme.FONT_UI}'; font-size: 12px; }}"
            f"QLineEdit:focus {{ border-color: {theme.ACCENT_BLUE}; }}"
        )
        self.text_input.returnPressed.connect(self._submit_text)
        input_row.addWidget(self.text_input, 1)

        send_btn = QPushButton("Send", self.drawer)
        send_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        send_btn.setStyleSheet(theme.action_button_qss(theme.BG_HOVER, theme.BG_ACTIVE, border=f"1px solid {theme.BORDER_STRONG}"))
        send_btn.clicked.connect(self._submit_text)
        input_row.addWidget(send_btn)
        drawer_layout.addLayout(input_row)

        self.activity_label = QLabel("Ready. Destructive/external actions ask confirmation; click Shield for open/close lock.")
        self.activity_label.setWordWrap(True)
        self.activity_label.setStyleSheet(
            f"color: {theme.TEXT_MUTED}; font-family: '{theme.FONT_UI}'; font-size: 11px;"
        )
        drawer_layout.addWidget(self.activity_label)

        self.drawer.setVisible(False)
        root.addWidget(self.drawer)

        # Inline Permission Gate Bar
        self.confirm_panel = QWidget(self)
        c_outer = QVBoxLayout(self.confirm_panel)
        c_outer.setContentsMargins(0, 0, 0, 0)
        c_outer.setSpacing(0)
        c_outer.addWidget(_h_divider())

        c_row = QHBoxLayout()
        c_row.setContentsMargins(14, 9, 12, 9)
        c_row.setSpacing(10)

        c_text_col = QVBoxLayout()
        c_text_col.setSpacing(1)
        c_kicker = QLabel("PERMISSION REQUIRED")
        c_kicker.setStyleSheet(
            f"color: #EAB308; font-family: '{theme.FONT_UI}'; font-size: 9px; "
            "font-weight: 700; letter-spacing: 0.9px;"
        )
        c_text_col.addWidget(c_kicker)

        self.confirm_label = QLabel("Approve action?")
        self.confirm_label.setWordWrap(True)
        self.confirm_label.setStyleSheet(
            f"color: {theme.TEXT_PRIMARY}; font-family: '{theme.FONT_UI}'; font-size: 12px; font-weight: 500;"
        )
        c_text_col.addWidget(self.confirm_label)
        c_row.addLayout(c_text_col, 1)

        approve_btn = QPushButton("Approve")
        approve_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        approve_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        approve_btn.setStyleSheet(theme.action_button_qss(theme.ACCENT_GREEN, "#15803D"))
        approve_btn.clicked.connect(lambda: self._resolve_confirm(True))
        c_row.addWidget(approve_btn)

        deny_btn = QPushButton("Deny")
        deny_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        deny_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        deny_btn.setStyleSheet(
            theme.action_button_qss(theme.BG_HOVER, theme.BG_ACTIVE, border=f"1px solid {theme.BORDER_STRONG}")
        )
        deny_btn.clicked.connect(lambda: self._resolve_confirm(False))
        c_row.addWidget(deny_btn)

        c_outer.addLayout(c_row)
        self.confirm_panel.setVisible(False)
        root.addWidget(self.confirm_panel)

        self.adjustSize()

    def _icon_btn(
        self,
        icon_kind: str,
        tooltip: str,
        *,
        color: str = theme.TEXT_SECONDARY,
        danger: bool = False,
    ) -> QPushButton:
        btn = QPushButton()
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setFixedSize(28, 28)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tooltip)
        btn.setIcon(theme.make_vector_icon(icon_kind, color, 15))
        btn.setIconSize(QSize(15, 15))
        btn.setStyleSheet(theme.icon_button_qss(danger=danger))
        return btn

    def _update_dot(self, hex_color: str) -> None:
        self.status_dot.setStyleSheet(
            f"background: {hex_color}; border-radius: 4px; border: none;"
        )

    def _center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        self.move(geo.left() + (geo.width() - self.width()) // 2, geo.top() + 14)

    # --- Public state API (Qt main thread) ---

    def apply_tone(self, tone: str, status_text: str | None = None) -> None:
        tones = self._palette.get("tones", {})
        info = tones.get(tone.lower(), tones.get("calm", {}))
        primary = info.get("primary_hex", theme.ACCENT_BLUE)
        label = str(info.get("label", tone.title())).upper()
        self._accent = QColor(primary)
        self.tone_label.setText(label if self._is_listening else "IDLE")
        self.tone_label.setStyleSheet(
            f"color: {primary if self._is_listening else theme.TEXT_MUTED}; "
            f"font-family: '{theme.FONT_UI}'; font-size: 9px; font-weight: 700; letter-spacing: 0.8px;"
        )
        self._update_dot(primary if self._is_listening else theme.TEXT_MUTED)
        self.meter.set_tone(primary)
        if status_text is not None:
            self.set_status_text(status_text)
        self.update()

    def set_status_text(self, text: str) -> None:
        clean = text.strip()
        self.status_label.setText(clean[:50] + "..." if len(clean) > 53 else clean)

    def set_activity_line(self, category: str, text: str) -> None:
        prefix = category.upper()
        color = {
            "DENIED": "#EAB308",
            "ERROR": "#EF4444",
            "ACTION": "#9BA6B2",
        }.get(prefix, theme.TEXT_MUTED)
        self.activity_label.setStyleSheet(
            f"color: {color}; font-family: '{theme.FONT_UI}'; font-size: 11px;"
        )
        self.activity_label.setText(f"[{prefix}] {text[:140]}")

    def set_listening_state(self, active: bool) -> None:
        self._is_listening = active
        if active:
            self.listen_btn.setText("End")
            self.listen_btn.setStyleSheet(
                theme.action_button_qss(theme.BG_HOVER, theme.BG_ACTIVE, border=f"1px solid {theme.BORDER_STRONG}")
            )
            self._meter_timer.start()
        else:
            self.listen_btn.setText("Start")
            self.listen_btn.setStyleSheet(
                theme.action_button_qss(theme.ACCENT_BLUE_HOVER, theme.ACCENT_BLUE)
            )
            self._meter_timer.stop()
        self.meter.set_level(0.18 if active else 0.05, active)
        self.apply_tone("calm" if not active else self.tone_label.text().lower())

    def set_paused_state(self, paused: bool, reason: str = "") -> None:
        self.resume_btn.setVisible(paused)
        if paused:
            self._accent = QColor(theme.ACCENT_AMBER)
            self._update_dot(theme.ACCENT_AMBER)
            self.tone_label.setText("PAUSED")
            self.set_status_text(reason or "Mouse override — paused")
        self.adjustSize()

    def set_audio_level(self, level: float, source: str) -> None:
        if source == "mic" and self._is_muted:
            return
        self.meter.set_level(level, self._is_listening)

    def set_dry_run_mode(self, dry_run: bool) -> None:
        self._dry_run = bool(dry_run)
        self.mode_btn.setText("SIM" if self._dry_run else "LIVE")
        self._refresh_mode_style()

    def set_ask_gate_enabled(self, enabled: bool) -> None:
        self._ask_gate = bool(enabled)
        self.gate_btn.setIcon(
            theme.make_vector_icon(
                "shield" if self._ask_gate else "shield_off",
                theme.ACCENT_TEAL if self._ask_gate else theme.TEXT_MUTED,
                15,
            )
        )
        self.gate_btn.setStyleSheet(theme.icon_button_qss(active=self._ask_gate))
        self.set_activity_line(
            "info",
            "Permission gate ON (asks before open/close)."
            if self._ask_gate
            else "Permission gate OFF for open/close (destructive actions still ask).",
        )

    def show_confirmation_prompt(self, summary: str) -> None:
        self._confirm_active = True
        self.confirm_label.setText(summary)
        self.confirm_panel.setVisible(True)
        self._accent = QColor(theme.ACCENT_YELLOW)
        self._update_dot(theme.ACCENT_YELLOW)
        self.adjustSize()
        self.update()

    def hide_confirmation_prompt(self) -> None:
        if self.confirm_panel.isVisible():
            self._confirm_active = False
            self.confirm_panel.setVisible(False)
            self.adjustSize()
            self.update()

    def toggle_visibility_hotkey(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()

    # --- Internal UI callbacks ---

    def _refresh_mode_style(self) -> None:
        if self._dry_run:
            self.mode_btn.setStyleSheet(
                f"QPushButton {{ color: #F59E0B; background: rgba(217,119,6,0.12); "
                f"border: 1px solid rgba(217,119,6,0.45); border-radius: 5px; "
                f"padding: 3px 6px; font-family: '{theme.FONT_UI}'; font-size: 9px; font-weight: 700; }}"
            )
        else:
            self.mode_btn.setStyleSheet(
                f"QPushButton {{ color: #34D399; background: rgba(16,185,129,0.11); "
                f"border: 1px solid rgba(16,185,129,0.42); border-radius: 5px; "
                f"padding: 3px 6px; font-family: '{theme.FONT_UI}'; font-size: 9px; font-weight: 700; }}"
            )

    def _on_mode_clicked(self) -> None:
        self.set_dry_run_mode(not self._dry_run)
        self.mode_toggled.emit(self._dry_run)

    def _on_gate_clicked(self) -> None:
        self.set_ask_gate_enabled(not self._ask_gate)
        self.ask_gate_toggled.emit(self._ask_gate)

    def _on_mute_clicked(self) -> None:
        self._is_muted = not self._is_muted
        self.mute_btn.setIcon(
            theme.make_vector_icon(
                "mic_off" if self._is_muted else "mic",
                theme.ACCENT_AMBER if self._is_muted else theme.TEXT_SECONDARY,
                15,
            )
        )
        self.mute_toggled.emit(self._is_muted)

    def _toggle_drawer(self) -> None:
        show = not self.drawer.isVisible()
        self.drawer.setVisible(show)
        self.adjustSize()
        if show:
            self.text_input.setFocus()

    def _submit_text(self) -> None:
        txt = self.text_input.text().strip()
        if not txt:
            return
        self.text_input.clear()
        self.text_submitted.emit(txt)

    def _resolve_confirm(self, approved: bool) -> None:
        self.hide_confirmation_prompt()
        self.confirmation_decided.emit(approved)

    # --- Matte obsidian painting & clean dragging ---

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 11.0, 11.0)

        bg = QColor(theme.BG_BASE)
        bg.setAlpha(246)
        p.fillPath(path, bg)

        # Crisp 2px accent indicator clipped to top edge (single purposeful visual cue)
        p.save()
        p.setClipPath(path)
        accent_color = QColor(self._accent)
        accent_color.setAlpha(225 if (self._is_listening or self._confirm_active) else 110)
        p.fillRect(QRectF(0.0, 0.0, float(self.width()), 2.0), accent_color)
        p.restore()

        # Hairline 1px architectural border
        border_col = QColor(theme.ACCENT_YELLOW if self._confirm_active else theme.BORDER_SUBTLE)
        p.setPen(QPen(border_col, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)
