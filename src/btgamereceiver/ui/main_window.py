"""メインの画面。状態のカード・検出可能の切り替え・機器の一覧・ログを縦に並べる。"""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from btgamereceiver.core.model import OverallStatus, ReceiverModel
from btgamereceiver.platform import discovery
from btgamereceiver.platform.receiver import AudioReceiverService, ReceiverEvent
from btgamereceiver.ui import theme
from btgamereceiver.ui.widgets import DeviceCard, StatusDot, ToggleSwitch


class _Bridge(QObject):
    """見張りのスレッドの出来事を、画面のスレッドへ渡す（Qt の Signal はスレッドをまたげる）。"""

    event = Signal(object)


class MainWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Game Audio Receiver")
        self.setMinimumSize(420, 600)
        self.resize(440, 680)
        self.setStyleSheet(theme.STYLE_SHEET)

        self.model = ReceiverModel()
        self.model.subscribe(self._render)
        self._bridge = _Bridge()
        self._bridge.event.connect(self._on_event)
        self._service = AudioReceiverService(self._bridge.event.emit)
        self._cards: dict[str, DeviceCard] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)
        root.addLayout(self._build_header())
        root.addWidget(self._build_hero())
        root.addWidget(self._build_discovery_row())
        root.addWidget(QLabel("機器", objectName="section"))
        root.addWidget(self._build_device_list(), 1)
        root.addLayout(self._build_log_header())
        root.addWidget(self._build_log())

        self._render()

    # --- 組み立て ---

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(QLabel("Game Audio Receiver", objectName="appTitle"))
        texts.addWidget(QLabel("Bluetooth の音をこの PC で再生", objectName="appSub"))
        row.addLayout(texts, 1)
        return row

    def _build_hero(self) -> QFrame:
        card = QFrame(objectName="card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(16)
        top = QHBoxLayout()
        top.setSpacing(16)
        self.dot = StatusDot(56)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.hero_title = QLabel(objectName="heroTitle")
        self.hero_sub = QLabel(objectName="heroSub")
        self.hero_sub.setWordWrap(True)
        texts.addWidget(self.hero_title)
        texts.addWidget(self.hero_sub)
        top.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(texts, 1)
        self.primary = QPushButton(objectName="primary")
        self.primary.setCursor(Qt.CursorShape.PointingHandCursor)
        self.primary.clicked.connect(self._toggle_running)
        layout.addLayout(top)
        layout.addWidget(self.primary, 0, Qt.AlignmentFlag.AlignLeft)
        return card

    def _build_discovery_row(self) -> QFrame:
        card = QFrame(objectName="card")
        row = QHBoxLayout(card)
        row.setContentsMargins(18, 14, 18, 14)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(QLabel("この PC を見つけられるようにする", objectName="deviceName"))
        texts.addWidget(
            QLabel("ゲーム機の一覧にこの PC を出します（探索はしません）", objectName="deviceMsg")
        )
        self.discovery_switch = ToggleSwitch()
        self.discovery_switch.setChecked(discovery.is_discoverable())
        self.discovery_switch.toggled.connect(self._set_discoverable)
        row.addLayout(texts, 1)
        row.addWidget(self.discovery_switch)
        return card

    def _build_device_list(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        holder = QWidget()
        self.device_layout = QVBoxLayout(holder)
        self.device_layout.setContentsMargins(0, 0, 0, 0)
        self.device_layout.setSpacing(8)
        self.empty_label = QLabel("まだ機器はありません", objectName="empty")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.device_layout.addWidget(self.empty_label)
        self.device_layout.addStretch(1)
        scroll.setWidget(holder)
        return scroll

    def _build_log_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("ログ", objectName="section"), 1)
        self.log_button = QPushButton("表示", objectName="ghost")
        self.log_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.log_button.clicked.connect(self._toggle_log)
        row.addWidget(self.log_button)
        return row

    def _build_log(self) -> QPlainTextEdit:
        self.log = QPlainTextEdit(objectName="log")
        self.log.setReadOnly(True)
        self.log.setFixedHeight(130)
        self.log.setVisible(False)
        return self.log

    # --- 操作 ---

    def _toggle_running(self) -> None:
        if self.model.running:
            self._service.stop()
            self.model.set_running(False)
            self._write_log("受信を停止しました")
        else:
            self.model.set_running(True)
            self._service.start()
            self._write_log("受信を開始しました")

    def _set_discoverable(self, enabled: bool) -> None:
        ok = discovery.set_discoverable(enabled)
        state = "オン" if enabled else "オフ"
        self._write_log(f"見つけられる状態を{state}にしました" if ok else "切り替えに失敗しました")

    def _toggle_log(self) -> None:
        visible = not self.log.isVisible()
        self.log.setVisible(visible)
        self.log_button.setText("隠す" if visible else "表示")

    def _write_log(self, text: str) -> None:
        self.log.appendPlainText(f"{time.strftime('%H:%M:%S')}  {text}")

    # --- 出来事の受け取り（画面のスレッド） ---

    def _on_event(self, event: ReceiverEvent) -> None:
        name = self.model.devices.get(event.device_id)
        label = name.name if name else event.name or event.device_id[-12:]
        match event.kind:
            case "added":
                self.model.on_device_added(event.device_id, event.name, event.at_ms)
                self._write_log(f"機器を検出：{label}")
            case "enabled":
                self.model.on_enabled(event.device_id, event.at_ms)
                entry = self.model.devices.get(event.device_id)
                elapsed = entry.enable_elapsed_ms if entry else None
                self._write_log(f"受け取りを有効化：{label}（{elapsed:.0f} ms）")
            case "open_result":
                self.model.on_open_result(event.device_id, event.value)
                self._write_log(f"接続の結果：{label} → {event.value}")
            case "state":
                self.model.on_connection_state(event.device_id, event.value == "True")
                self._write_log(
                    f"状態の変化：{label} → {'受信中' if event.value == 'True' else '切断'}"
                )
            case "error":
                self.model.on_error(event.device_id, event.value)
                self._write_log(f"エラー：{label} {event.value}")
            case "removed":
                self.model.on_device_removed(event.device_id)
                self._write_log(f"一覧から消えた：{label}")
            case _:
                self._write_log(event.value)

    # --- 表示の更新 ---

    def _render(self) -> None:
        overall = self.model.overall
        title, sub = self.model.overall_text
        self.hero_title.setText(title)
        self.hero_sub.setText(sub)
        pulsing = overall in (OverallStatus.WAITING, OverallStatus.READY, OverallStatus.STREAMING)
        self.dot.set_state(theme.STATUS_COLOR[overall], pulsing)
        self.primary.setText("停止" if self.model.running else "受信を開始")
        self.primary.setProperty("running", "true" if self.model.running else "false")
        self.primary.style().unpolish(self.primary)
        self.primary.style().polish(self.primary)
        self._render_devices()

    def _render_devices(self) -> None:
        entries = self.model.visible_devices()
        ids = {e.device_id for e in entries}
        for device_id in list(self._cards):
            if device_id not in ids:
                self._cards.pop(device_id).deleteLater()
        for index, entry in enumerate(entries):
            card = self._cards.get(entry.device_id)
            if card is None:
                card = DeviceCard()
                self._cards[entry.device_id] = card
            card.update_from(entry)
            self.device_layout.insertWidget(index, card)
        self.empty_label.setVisible(not entries)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.model.running:
            self._service.stop()
        event.accept()
