"""窓（06 の 5章・F-UI-01・02）。

表示は app の presenter が決めた View を部品に当てはめるだけ。操作は Session に頼むだけ。
Session は別のスレッドで動くので、状態の知らせは Qt の Signal で窓のスレッドへ渡す。
"""

import logging
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from bt_game_audio_receiver.app.presenter import View, format_text, present
from bt_game_audio_receiver.app.session import Session, SessionThread, Snapshot
from bt_game_audio_receiver.core.audio import MAX_VOLUME, MIN_VOLUME, volume_gain
from bt_game_audio_receiver.core.state import State
from bt_game_audio_receiver.platform.audio.output import OutputDevice
from bt_game_audio_receiver.platform.store.settings import SettingsStore

logger = logging.getLogger(__name__)

CONSENT_TEXT = (
    "使っている間だけ、PC に内蔵の Bluetooth のドライバーを切り替えます。\n\n"
    "・その間、ほかの Bluetooth 機器（マウス・キーボード・イヤホンなど）は Windows で使えません\n"
    "・「停止」を押すか窓を閉じると、元のドライバーに戻します\n"
    "・切り替えと戻しのとき、管理者の確認の画面が出ます\n\n"
    "切り替えてよいですか？（この確認は初回だけです）"
)

ERROR_STYLE = "color: #b00020; font-weight: bold;"
NORMAL_STYLE = "font-weight: bold;"


class Bridge(QObject):
    """別のスレッドからの知らせを、窓のスレッドへ渡す。"""

    snapshot = Signal(object)
    log_line = Signal(str)


class QtLogHandler(logging.Handler):
    """記録を窓の中の記録の欄へ流す（F-ST-05）。"""

    def __init__(self, bridge: Bridge) -> None:
        super().__init__()
        self._bridge = bridge

    def emit(self, record: logging.LogRecord) -> None:
        self._bridge.log_line.emit(self.format(record))


class OutputComboBox(QComboBox):
    """出し先の選択欄。一覧を開く直前に、読み直しの合図を出す（#62）。"""

    about_to_open = Signal()

    def showPopup(self) -> None:  # noqa: N802  Qt の名前
        self.about_to_open.emit()
        super().showPopup()


class MainWindow(QWidget):
    def __init__(
        self,
        session: Session,
        thread: SessionThread,
        settings: SettingsStore,
        bridge: Bridge,
        list_devices: Callable[[], list[OutputDevice]],
        refresh_devices: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._session = session
        self._thread = thread
        self._settings = settings
        self._closing = False
        self.view: View | None = None
        bridge.snapshot.connect(self.apply_snapshot)
        bridge.log_line.connect(self._append_log)

        self.setWindowTitle("BtGameAudioReceiver")
        self.setFixedWidth(360)

        self.status = QLabel("停止中")
        self.status.setStyleSheet(NORMAL_STYLE)
        self.status.setWordWrap(True)
        self.next_step = QLabel()
        self.next_step.setWordWrap(True)
        self.notice = QLabel()  # 中継をやめたときのお知らせ（#59）
        self.notice.setWordWrap(True)
        self._list_devices = list_devices
        self._refresh_devices = refresh_devices
        self._notice_shown = False

        self.start_button = QPushButton("開始")
        self.stop_button = QPushButton("停止")
        self.retry_button = QPushButton("もう一度")
        self.revert_button = QPushButton("Windows に戻す")
        self.start_button.clicked.connect(self.on_start)
        self.stop_button.clicked.connect(lambda: self._submit(self._session.stop()))
        self.retry_button.clicked.connect(lambda: self._submit(self._session.retry()))
        self.revert_button.clicked.connect(lambda: self._submit(self._session.revert_request()))

        self.output = OutputComboBox()
        # 停止中に一覧を開いたら、読み直す（アプリを開いた後につないだイヤホンも出す。#62）
        self.output.about_to_open.connect(self.refresh_outputs_when_stopped)
        for d in list_devices():
            self.output.addItem(d.name, d.index)
        saved = settings.load().output_device_name
        if saved and (i := self.output.findText(saved)) >= 0:
            self.output.setCurrentIndex(i)
        self.output.currentIndexChanged.connect(self.on_output_changed)
        session.pipeline.device = self.output.currentData()
        session.output_name = self.output.currentText()  # Bluetooth の機器なら、開始と同時に中継へ

        # 音量（F-AU-05）。出し先ごとに覚え、出し先を替えたらその出し先の音量にする
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(MIN_VOLUME, MAX_VOLUME)
        self.volume_label = QLabel()
        self.volume_label.setMinimumWidth(40)  # 「100%」で幅が変わって、つまみが動かないように
        self.volume.valueChanged.connect(self.on_volume_changed)
        # つまみを引いている間は保存しない（1目盛りごとにファイルを書かない）。離したら保存する
        self.volume.sliderReleased.connect(lambda: self._save_volume(self.volume.value()))
        self._show_saved_volume()
        session.pipeline.set_gain(volume_gain(self.volume.value()))  # まだ動いていないので直接

        self.peer = QLabel()
        self.format = QLabel()

        self.log_toggle = QToolButton()
        self.log_toggle.setText("記録を開く")
        self.log_toggle.setCheckable(True)
        self.log_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.log_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.log_toggle.toggled.connect(self.on_log_toggled)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setVisible(False)

        buttons = QHBoxLayout()
        for b in (self.start_button, self.stop_button):
            buttons.addWidget(b)
        failure_buttons = QHBoxLayout()
        for b in (self.retry_button, self.revert_button):
            failure_buttons.addWidget(b)
        out_row = QHBoxLayout()
        out_row.addWidget(QLabel("出し先："))
        out_row.addWidget(self.output, 1)
        volume_row = QHBoxLayout()
        volume_row.addWidget(QLabel("音量："))
        volume_row.addWidget(self.volume, 1)
        volume_row.addWidget(self.volume_label)

        layout = QVBoxLayout(self)
        layout.addWidget(self.status)
        layout.addWidget(self.next_step)
        layout.addWidget(self.notice)
        layout.addLayout(failure_buttons)
        layout.addLayout(buttons)
        layout.addLayout(out_row)
        layout.addLayout(volume_row)
        layout.addWidget(self.peer)
        layout.addWidget(self.format)
        layout.addWidget(self.log_toggle)
        layout.addWidget(self.log, 1)

        # 遅れの目安は毎秒更新する（F-ST-04）
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_format)
        self._timer.start(1000)

        self.apply_snapshot(Snapshot(State.STOPPED, None, ""))
        self.adjustSize()

    # --- 表示 ---

    def apply_snapshot(self, snap: Snapshot) -> None:
        view = present(snap)
        self.view = view
        self.status.setText(f"● {view.status}")
        self.status.setStyleSheet(ERROR_STYLE if view.is_error else NORMAL_STYLE)
        self.next_step.setText(view.next_step)
        self.next_step.setVisible(view.is_error)
        shown = bool(view.what) and not view.is_error
        self.notice.setText(f"{view.what}\n{view.next_step}" if shown else "")
        self.notice.setVisible(shown)
        if shown != self._notice_shown:
            if shown:
                self.reload_outputs()  # Session が一覧を読み直したので、番号を合わせる
            # 折り返した行の分だけ窓の高さを合わせる（合わせないと 2 行目が切れる。実機）
            self.adjustSize()
        self._notice_shown = shown
        self.start_button.setEnabled(view.start_enabled)
        self.stop_button.setEnabled(view.stop_enabled)
        self.retry_button.setVisible(view.retry_visible)
        self.revert_button.setVisible(view.revert_visible)
        self.peer.setText(view.peer_text)
        self.peer.setVisible(view.peer_visible)
        self.format.setVisible(view.peer_visible)
        self._refresh_format()
        logger.info("状態：%s", view.status)
        if self._closing and snap.state is State.STOPPED:
            self.close()

    def refresh_outputs_when_stopped(self) -> None:
        """停止中なら、出し先の一覧を新しくする（一覧を開いたとき・窓に戻ってきたとき。#62）。

        音の部品の一覧は起動したときのままなので、作り直して読み直させる。作り直すと開いている
        出力が使えなくなるため、出力を開いていない停止中だけ行う（動いている間は、中継をやめた
        ときに Session が読み直す）。前回選んだ出し先が現れていたら、それを選ぶ。
        """
        if self._session.machine.state is not State.STOPPED:
            return
        if self._refresh_devices is not None:
            try:
                self._refresh_devices()
            except Exception:  # noqa: BLE001  読み直せなくても、今の一覧のまま使える
                logger.warning("出し先の一覧を読み直せませんでした", exc_info=True)
                return
        # 停止中は、消えた出し先を残さない（切断したイヤホンを選べてしまうため。実機）。
        # 前回の出し先の名前は設定に残るので、また現れれば選び直す
        self.reload_outputs(prefer=self._settings.load().output_device_name, keep_missing=False)
        self._session.pipeline.device = self.output.currentData()
        self._session.output_name = self.output.currentText()

    def reload_outputs(self, prefer: str = "", keep_missing: bool = True) -> None:
        """出し先の一覧を読み直す。選んでいた名前は残す（設定と中継の相手を変えないため）。

        prefer（前回選んだ出し先）が一覧にあれば、それを選ぶ。
        keep_missing なら、いまは消えている出し先（中継の間にオフにした Bluetooth のイヤホン）も、
        名前だけ残す。番号は持たない（None：既定の出し先）。残さないときは、一覧の先頭を選ぶ。
        """
        name = self.output.currentText()
        self.output.blockSignals(True)  # 読み直しを「選び直した」と扱わない
        self.output.clear()
        for d in self._list_devices():
            self.output.addItem(d.name, d.index)
        found = self.output.findText(prefer) if prefer else -1
        if found < 0:
            found = self.output.findText(name)
        if found >= 0:
            self.output.setCurrentIndex(found)
        elif name and keep_missing:
            self.output.addItem(name, None)
            self.output.setCurrentIndex(self.output.count() - 1)
        self.output.blockSignals(False)
        if self.output.currentText() != name:  # 選ばれた出し先が替わったら、その音量にする
            self._show_saved_volume()
            self._submit(self._session.set_volume(volume_gain(self.volume.value())))

    def _refresh_format(self) -> None:
        p = self._session.pipeline
        self.format.setText(format_text(p.sample_rate, p.latency_ms))

    def _append_log(self, line: str) -> None:
        self.log.appendPlainText(line)

    # --- 操作 ---

    def _submit(self, coro: object) -> None:
        self._thread.submit(coro)  # type: ignore[arg-type]

    def on_start(self) -> None:
        """「開始」。初回だけ、何が変わるかを示して同意を得る（BR-03）。"""
        settings = self._settings.load()
        if not settings.consented:
            answer = QMessageBox.question(self, "確認", CONSENT_TEXT)
            if answer != QMessageBox.StandardButton.Yes:
                return
            settings.consented = True
            self._settings.save(settings)
        self._submit(self._session.start())

    def on_output_changed(self, _index: int) -> None:
        settings = self._settings.load()
        settings.output_device_name = self.output.currentText()
        self._session.output_name = self.output.currentText()
        self._settings.save(settings)
        self._submit(self._session.change_output(self.output.currentData()))
        self._show_saved_volume()
        self._submit(self._session.set_volume(volume_gain(self.volume.value())))

    def on_volume_changed(self, value: int) -> None:
        """音量のつまみが動いた（F-AU-05）。すぐ音に効かせ、引いている途中でなければ保存する。"""
        self.volume_label.setText(f"{value}%")
        self._submit(self._session.set_volume(volume_gain(value)))
        if not self.volume.isSliderDown():  # キー・ホイールで変えたとき
            self._save_volume(value)

    def _save_volume(self, value: int) -> None:
        settings = self._settings.load()
        settings.volumes[self.output.currentText()] = value
        self._settings.save(settings)

    def _show_saved_volume(self) -> None:
        """選んでいる出し先で前に使った音量を、つまみに出す（音へは呼んだ側が伝える）。"""
        value = self._settings.load().volume_for(self.output.currentText())
        self.volume.blockSignals(True)  # 出しただけで保存・送信しない
        self.volume.setValue(value)
        self.volume.blockSignals(False)
        self.volume_label.setText(f"{value}%")

    def on_log_toggled(self, opened: bool) -> None:
        """記録の欄の開閉（F-ST-05・F-UI-01：開いたときだけ窓が伸びる）。"""
        self.log.setVisible(opened)
        self.log_toggle.setText("記録を閉じる" if opened else "記録を開く")
        self.log_toggle.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
        self.adjustSize()

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802  Qt の名前
        """窓に戻ってきたら（前面になったら）、出し先の一覧を新しくする（#62）。"""
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.refresh_outputs_when_stopped()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802  Qt の名前
        """窓を閉じる：Windows に戻してから閉じる（BR-02）。

        1回目は戻しを頼んで待つ（戻せたら自動で閉じる）。戻せずに失敗の表示になった後や、
        2回目の「閉じる」では、そのまま閉じる（記録が残るので、次の起動で戻す）。
        """
        state = self._session.machine.state
        if state is State.STOPPED or self._closing:
            self._timer.stop()
            event.accept()
            return
        self._closing = True
        self._submit(self._session.close())
        event.ignore()
