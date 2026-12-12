"""窓（06 の 5章）の単体テスト。画面に出さない形（offscreen）で、表示と操作の受け渡しを確かめる。

Session と SessionThread は偽物にし、窓が「何を頼んだか」だけを見る。
"""

import contextlib
import logging
import os
from collections.abc import Coroutine, Iterator
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from bt_game_audio_receiver.app.session import Snapshot  # noqa: E402
from bt_game_audio_receiver.core.failures import Failure, RelayNotice, notice_for  # noqa: E402
from bt_game_audio_receiver.core.state import Event, State, StateMachine  # noqa: E402
from bt_game_audio_receiver.platform.audio.output import OutputDevice  # noqa: E402
from bt_game_audio_receiver.platform.store.settings import Settings, SettingsStore  # noqa: E402
from bt_game_audio_receiver.ui.main_window import Bridge, MainWindow, QtLogHandler  # noqa: E402


class FakePipeline:
    device: int | None = None
    sample_rate: int | None = 48000
    latency_ms: float | None = 80.0
    gain: float = 1.0

    def set_gain(self, gain: float) -> None:
        self.gain = gain


class FakeSession:
    def __init__(self) -> None:
        self.machine = StateMachine()
        self.pipeline = FakePipeline()
        self.calls: list[str] = []
        self.output_name = ""
        # 音量の頼みは、ほかの操作の順の記録（calls）と分けて残す
        self.gains: list[float] = []

    async def _record(self, name: str) -> None:
        self.calls.append(name)

    def start(self) -> Coroutine[object, object, None]:
        return self._record("start")

    def stop(self) -> Coroutine[object, object, None]:
        return self._record("stop")

    def retry(self) -> Coroutine[object, object, None]:
        return self._record("retry")

    def revert_request(self) -> Coroutine[object, object, None]:
        return self._record("revert")

    def close(self) -> Coroutine[object, object, None]:
        return self._record("close")

    def change_output(self, device: int | None) -> Coroutine[object, object, None]:
        return self._record(f"output:{device}")

    async def set_volume(self, gain: float) -> None:
        self.gains.append(gain)


class FakeThread:
    """頼まれたものを、その場で最後まで動かす。"""

    def submit(self, coro: Coroutine[object, object, None]) -> None:
        with contextlib.suppress(StopIteration):
            coro.send(None)


DEVICES = [OutputDevice(15, "G435"), OutputDevice(14, "スピーカー")]


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


@pytest.fixture
def env(
    app: QApplication, tmp_path: Path
) -> Iterator[tuple[MainWindow, FakeSession, SettingsStore, Bridge]]:
    session = FakeSession()
    store = SettingsStore(tmp_path / "settings.json")
    store.save(Settings(output_device_name="スピーカー"))
    bridge = Bridge()
    w = MainWindow(session, FakeThread(), store, bridge, lambda: DEVICES)  # type: ignore[arg-type]
    yield w, session, store, bridge
    w._timer.stop()
    w.deleteLater()


def test_initial_view_and_saved_output(
    env: tuple[MainWindow, FakeSession, SettingsStore, Bridge],
) -> None:
    w, session, _, _ = env
    assert w.width() == 360  # F-UI-01
    assert w.status.text() == "● 停止中"
    assert w.start_button.isEnabled()
    assert not w.stop_button.isEnabled()
    assert w.output.currentText() == "スピーカー"  # 前回の出し先を名前で選び直す
    assert session.pipeline.device == 14
    assert session.output_name == "スピーカー"  # 中継の相手を探すのに使う（#58）


def test_consent_is_asked_once(
    env: tuple[MainWindow, FakeSession, SettingsStore, Bridge], monkeypatch: pytest.MonkeyPatch
) -> None:
    w, session, store, _ = env
    asked: list[str] = []

    def answer(button: QMessageBox.StandardButton):  # type: ignore[no-untyped-def]
        def ask(*_a: object) -> QMessageBox.StandardButton:
            asked.append("asked")
            return button

        return ask

    monkeypatch.setattr(QMessageBox, "question", answer(QMessageBox.StandardButton.No))
    w.on_start()
    assert session.calls == []  # 同意しなければ始めない
    monkeypatch.setattr(QMessageBox, "question", answer(QMessageBox.StandardButton.Yes))
    w.on_start()
    w.on_start()  # 2回目からは聞かない（BR-03）
    assert asked == ["asked", "asked"]
    assert session.calls == ["start", "start"]
    assert store.load().consented


def test_failure_view_and_buttons(
    env: tuple[MainWindow, FakeSession, SettingsStore, Bridge],
) -> None:
    w, session, _, bridge = env
    bridge.snapshot.emit(Snapshot(State.FAILED, Failure.REVERT_FAILED, "", True))
    assert "Windows に戻せませんでした" in w.status.text()
    assert "b00020" in w.status.styleSheet()  # 失敗の色（F-ST-02）
    assert not w.retry_button.isHidden()
    assert not w.revert_button.isHidden()
    w.retry_button.click()
    w.revert_button.click()
    assert session.calls == ["retry", "revert"]


def test_playing_shows_peer_and_format(
    env: tuple[MainWindow, FakeSession, SettingsStore, Bridge],
) -> None:
    w, session, _, _ = env
    w.apply_snapshot(Snapshot(State.PLAYING, None, "Nintendo Switch 2"))
    assert w.status.text() == "● 再生中：Nintendo Switch 2"
    assert not w.peer.isHidden()
    assert w.format.text() == "形式：SBC 48 kHz・遅れ 約 80 ms"
    w.stop_button.click()
    assert session.calls == ["stop"]


def test_output_change_is_saved_and_sent(
    env: tuple[MainWindow, FakeSession, SettingsStore, Bridge],
) -> None:
    w, session, store, _ = env
    w.output.setCurrentIndex(0)
    assert store.load().output_device_name == "G435"
    assert session.output_name == "G435"
    assert session.calls == ["output:15"]


def test_log_toggle_and_handler(env: tuple[MainWindow, FakeSession, SettingsStore, Bridge]) -> None:
    w, _, _, bridge = env
    w.log_toggle.setChecked(True)
    assert not w.log.isHidden()
    assert w.log_toggle.text() == "記録を閉じる"
    QtLogHandler(bridge).emit(logging.makeLogRecord({"msg": "記録の一行"}))
    assert "記録の一行" in w.log.toPlainText()
    w.log_toggle.setChecked(False)
    assert w.log.isHidden()


def test_close_reverts_first_then_closes(
    env: tuple[MainWindow, FakeSession, SettingsStore, Bridge],
) -> None:
    """窓を閉じる：動いている間は戻しを頼み、停止中になったら閉じる（BR-02）。"""
    w, session, _, _ = env
    w.show()
    session.machine.handle(
        __import__("bt_game_audio_receiver.core.state", fromlist=["Event"]).Event.START
    )
    w.close()
    assert session.calls == ["close"]
    assert w.isVisible()  # まだ閉じない
    session.machine = StateMachine()  # 戻し終わった
    w.apply_snapshot(Snapshot(State.STOPPED, None, ""))
    assert not w.isVisible()


def test_relay_notice_shows_and_reloads_outputs(
    env: tuple[MainWindow, FakeSession, SettingsStore, Bridge],
) -> None:
    """中継をやめた：お知らせを出し、出し先の一覧を読み直す。選んでいた名前は残す（#59）。"""
    w, session, store, _ = env
    w.output.setCurrentIndex(w.output.findText("G435"))
    saved = store.load().output_device_name
    calls = list(session.calls)
    w._list_devices = lambda: [OutputDevice(3, "スピーカー")]  # G435 は消え、番号も変わった
    w.show()  # 実際の窓と同じく、表示した状態で大きさを確かめる
    w.apply_snapshot(Snapshot(State.WAITING, None, "", notice=RelayNotice.LOST))
    assert w.notice.isVisibleTo(w)
    assert notice_for(RelayNotice.LOST).what in w.notice.text()
    # 折り返した行がすべて入る高さに合わせる（切れていた。実機）
    assert w.notice.height() >= w.notice.heightForWidth(w.notice.width())
    assert w.output.currentText() == "G435"  # 消えた出し先も名前だけ残す
    assert w.output.currentData() is None
    assert w.output.itemData(w.output.findText("スピーカー")) == 3
    assert store.load().output_device_name == saved  # 読み直しは選び直しと扱わない
    assert session.calls == calls  # 出し先の変更を Session へ送らない
    # 同じお知らせの間は読み直さない。消えたら隠す
    w._list_devices = lambda: []
    w.apply_snapshot(Snapshot(State.PLAYING, None, "", notice=RelayNotice.LOST))
    assert w.output.count() == 2
    w.apply_snapshot(Snapshot(State.STOPPED, None, ""))
    assert not w.notice.isVisibleTo(w)
    # 選んでいた名前が新しい一覧にもあれば、それを選ぶ
    w.output.setCurrentIndex(w.output.findText("スピーカー"))
    w._list_devices = lambda: [OutputDevice(7, "スピーカー")]
    w.apply_snapshot(Snapshot(State.WAITING, None, "", notice=RelayNotice.NO_KEY))
    assert w.output.currentData() == 7


# --- 停止中に出し先の一覧を新しくする（#62） ---


def make_window(
    tmp_path: Path, devices: list[list[OutputDevice]], saved: str, refresh_error: bool = False
) -> tuple[MainWindow, FakeSession, list[str]]:
    """devices は、一覧を読むたびに先頭から1つずつ返す（最後の1つは繰り返す）。"""
    session = FakeSession()
    store = SettingsStore(tmp_path / "settings.json")
    store.save(Settings(output_device_name=saved))
    events: list[str] = []

    def list_devices() -> list[OutputDevice]:
        return devices.pop(0) if len(devices) > 1 else devices[0]

    def refresh() -> None:
        events.append("refresh")
        if refresh_error:
            raise OSError("読み直せない")

    w = MainWindow(session, FakeThread(), store, Bridge(), list_devices, refresh)  # type: ignore[arg-type]
    w._timer.stop()
    return w, session, events


JVC = OutputDevice(20, "ヘッドホン (JVC)")


def test_saved_output_that_appears_later_is_selected(app: QApplication, tmp_path: Path) -> None:
    """起動のときになかった前回の出し先（後からつないだイヤホン）が現れたら、それを選ぶ。"""
    w, session, events = make_window(tmp_path, [DEVICES, [*DEVICES, JVC]], saved=JVC.name)
    assert w.output.currentText() == "G435"  # 起動のときはない
    w.refresh_outputs_when_stopped()
    assert events == ["refresh"]
    assert w.output.currentText() == JVC.name
    assert session.pipeline.device == 20
    assert session.output_name == JVC.name
    assert session.calls == []  # 読み直しは選び直しと扱わない
    w.deleteLater()


def test_refresh_keeps_current_when_saved_is_absent(app: QApplication, tmp_path: Path) -> None:
    """前回の出し先がまだない：いま選んでいる出し先のまま、番号だけ新しくする。"""
    w, session, _ = make_window(tmp_path, [DEVICES, [OutputDevice(9, "G435")]], saved=JVC.name)
    w.refresh_outputs_when_stopped()
    assert w.output.currentText() == "G435"
    assert session.pipeline.device == 9
    w.deleteLater()


def test_no_refresh_while_running_or_on_error(app: QApplication, tmp_path: Path) -> None:
    """動いている間は作り直さない（開いている出力が使えなくなる）。読み直せなければ今の一覧のまま。"""
    w, session, events = make_window(tmp_path, [DEVICES, [*DEVICES, JVC]], saved=JVC.name)
    session.machine.handle(Event.START)  # 停止中でない
    w.refresh_outputs_when_stopped()
    assert events == []
    w.deleteLater()
    w, session, events = make_window(
        tmp_path, [DEVICES, [*DEVICES, JVC]], saved=JVC.name, refresh_error=True
    )
    w.refresh_outputs_when_stopped()
    assert events == ["refresh"]
    assert w.output.count() == 2
    w.deleteLater()


def test_opening_list_or_activating_window_refreshes(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一覧を開いたとき・窓に戻ってきたときに読み直す。前面でない変化では読み直さない。"""
    w, _, events = make_window(tmp_path, [DEVICES], saved="")
    w.output.showPopup()
    w.output.hidePopup()
    assert events == ["refresh"]
    monkeypatch.setattr(w, "isActiveWindow", lambda: False)
    w.changeEvent(QEvent(QEvent.Type.ActivationChange))
    assert events == ["refresh"]
    monkeypatch.setattr(w, "isActiveWindow", lambda: True)
    w.changeEvent(QEvent(QEvent.Type.ActivationChange))
    assert events == ["refresh", "refresh"]
    w.deleteLater()


def test_disconnected_output_is_removed_when_stopped(app: QApplication, tmp_path: Path) -> None:
    """停止中に切断した出し先は一覧から消し、先頭を選ぶ。保存した名前は残し、また現れたら選ぶ（実機）。"""
    w, session, _ = make_window(
        tmp_path, [[*DEVICES, JVC], DEVICES, [*DEVICES, JVC]], saved=JVC.name
    )
    assert w.output.currentText() == JVC.name
    w.refresh_outputs_when_stopped()  # 切断した
    assert w.output.findText(JVC.name) < 0
    assert w.output.currentText() == "G435"
    assert session.pipeline.device == 15
    assert w._settings.load().output_device_name == JVC.name
    w.refresh_outputs_when_stopped()  # またつながった
    assert w.output.currentText() == JVC.name
    w.deleteLater()


def test_saved_volume_follows_selected_output(app: QApplication, tmp_path: Path) -> None:
    """起動時・出し先を替えたとき・読み直しで選ぶ出し先が替わったとき、その出し先の音量にする。

    覚えていない出し先は 100%。音の流れへは倍率（2乗）で伝える（F-AU-05）。
    """
    session = FakeSession()
    store = SettingsStore(tmp_path / "settings.json")
    store.save(Settings(output_device_name="スピーカー", volumes={"スピーカー": 50, JVC.name: 20}))
    lists = [DEVICES, [*DEVICES, JVC]]

    def list_devices() -> list[OutputDevice]:
        return lists.pop(0) if len(lists) > 1 else lists[0]

    w = MainWindow(session, FakeThread(), store, Bridge(), list_devices, lambda: None)  # type: ignore[arg-type]
    w._timer.stop()
    assert w.volume.value() == 50 and w.volume_label.text() == "50%"
    assert session.pipeline.gain == pytest.approx(0.25)
    assert session.gains == []  # 起動時は直接伝える
    w.output.setCurrentIndex(0)  # G435：覚えていない
    assert w.volume.value() == 100
    assert session.gains == [pytest.approx(1.0)]
    assert store.load().volumes == {"スピーカー": 50, JVC.name: 20}  # 出しただけで保存しない
    store.save(Settings(output_device_name=JVC.name, volumes=store.load().volumes))
    w.refresh_outputs_when_stopped()  # JVC が現れて選ばれる
    assert w.output.currentText() == JVC.name
    assert w.volume.value() == 20
    assert session.gains[-1] == pytest.approx(0.04)
    count = len(session.gains)
    w.refresh_outputs_when_stopped()  # 選ぶ出し先が替わらなければ伝え直さない
    assert len(session.gains) == count
    w.deleteLater()


def test_volume_change_is_sent_and_saved_per_output(
    env: tuple[MainWindow, FakeSession, SettingsStore, Bridge],
) -> None:
    """つまみを動かすとすぐ伝える。キーで変えたら保存し、引いている間は離すまで保存しない。"""
    w, session, store, _ = env
    w.volume.setValue(80)  # キー・ホイールと同じ（引いていない）
    assert session.gains[-1] == pytest.approx(0.64)
    assert w.volume_label.text() == "80%"
    assert store.load().volumes == {"スピーカー": 80}
    w.volume.setSliderDown(True)
    w.volume.setValue(30)
    assert session.gains[-1] == pytest.approx(0.09)
    assert store.load().volumes == {"スピーカー": 80}  # 引いている間は保存しない
    w.volume.setSliderDown(False)  # 離す（sliderReleased）
    assert store.load().volumes == {"スピーカー": 30}
    assert session.calls == []  # ほかの操作は頼まない
