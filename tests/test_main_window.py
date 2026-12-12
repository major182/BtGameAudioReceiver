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

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from bt_game_audio_receiver.app.session import Snapshot  # noqa: E402
from bt_game_audio_receiver.core.failures import Failure, RelayNotice, notice_for  # noqa: E402
from bt_game_audio_receiver.core.state import State, StateMachine  # noqa: E402
from bt_game_audio_receiver.platform.audio.output import OutputDevice  # noqa: E402
from bt_game_audio_receiver.platform.store.settings import Settings, SettingsStore  # noqa: E402
from bt_game_audio_receiver.ui.main_window import Bridge, MainWindow, QtLogHandler  # noqa: E402


class FakePipeline:
    device: int | None = None
    sample_rate: int | None = 48000
    latency_ms: float | None = 80.0


class FakeSession:
    def __init__(self) -> None:
        self.machine = StateMachine()
        self.pipeline = FakePipeline()
        self.calls: list[str] = []
        self.output_name = ""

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
