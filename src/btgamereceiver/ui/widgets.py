"""画面の部品（状態の点・切り替えスイッチ・機器のカード）。"""

from __future__ import annotations

import math

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from btgamereceiver.core.model import DeviceEntry
from btgamereceiver.ui import theme


class StatusDot(QWidget):
    """状態の色の点。動作中は外側の輪がゆっくり脈打つ。"""

    def __init__(self, size: int = 56, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._color = QColor(theme.TEXT_MUTED)
        self._phase = 0.0
        self._pulsing = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)  # 約 30 コマ／秒

    def set_state(self, color: str, pulsing: bool) -> None:
        self._color = QColor(color)
        self._pulsing = pulsing
        self.update()

    def _tick(self) -> None:
        if self._pulsing:
            self._phase = (self._phase + 0.035) % 1.0
            self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        center = self.rect().center().toPointF()
        core = self.width() * 0.18
        if self._pulsing:
            # 輪が広がりながら薄くなる
            ease = 1 - math.pow(1 - self._phase, 3)
            radius = core + (self.width() / 2 - core) * ease
            halo = QColor(self._color)
            halo.setAlphaF(0.45 * (1 - self._phase))
            painter.setBrush(halo)
            painter.drawEllipse(center, radius, radius)
        glow = QColor(self._color)
        glow.setAlphaF(0.18)
        painter.setBrush(glow)
        painter.drawEllipse(center, core * 1.9, core * 1.9)
        painter.setBrush(self._color)
        painter.drawEllipse(center, core, core)


class ToggleSwitch(QAbstractButton):
    """今風の切り替えスイッチ。つまみが滑らかに動く。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._offset = 0.0
        self._anim = QPropertyAnimation(self, b"offset", self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def sizeHint(self) -> QSize:
        return QSize(44, 24)

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float) -> None:
        self._offset = value
        self.update()

    offset = Property(float, _get_offset, _set_offset)

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def setChecked(self, checked: bool) -> None:
        super().setChecked(checked)
        self._offset = 1.0 if checked else 0.0
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        track = QColor(theme.ACCENT) if self.isChecked() else QColor(theme.BORDER)
        painter.setBrush(track)
        rect = QRectF(0, 0, self.width(), self.height())
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        knob = rect.height() - 6
        x = 3 + (rect.width() - knob - 6) * self._offset
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(QRectF(x, 3, knob, knob))


class Chip(QLabel):
    """状態を表す小さな札。"""

    def set_status(self, text: str, color: str) -> None:
        self.setText(text)
        self.setStyleSheet(
            f"background: {color}22; color: {color}; border-radius: 9px;"
            "padding: 2px 10px; font-size: 11px; font-weight: 600;"
        )


class DeviceCard(QFrame):
    """1台の機器のカード。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("deviceCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)
        top = QHBoxLayout()
        self.name = QLabel(objectName="deviceName")
        self.chip = Chip()
        top.addWidget(self.name, 1)
        top.addWidget(self.chip)
        self.message = QLabel(objectName="deviceMsg")
        self.message.setWordWrap(True)
        layout.addLayout(top)
        layout.addWidget(self.message)

    def update_from(self, entry: DeviceEntry) -> None:
        self.name.setText(entry.name)
        self.chip.set_status(entry.status_label, theme.DEVICE_COLOR[entry.status])
        self.message.setText(entry.message)
