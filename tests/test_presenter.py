"""状態から表示を決める部分（06 の 2.1・5章、F-ST-01〜04）の単体テスト。"""

import pytest

from bt_game_audio_receiver.app.presenter import STATUS_TEXT, format_text, present
from bt_game_audio_receiver.app.session import Snapshot
from bt_game_audio_receiver.core.failures import Failure, RelayNotice, message_for, notice_for
from bt_game_audio_receiver.core.state import State


def test_every_normal_state_has_status_text() -> None:
    assert set(STATUS_TEXT) == set(State) - {State.FAILED}


@pytest.mark.parametrize(
    ("state", "start", "stop"),
    [
        (State.STOPPED, True, False),
        (State.SWITCHING, False, False),
        (State.STARTING, False, False),
        (State.WAITING, False, True),
        (State.CONNECTING, False, True),
        (State.PLAYING, False, True),
        (State.REVERTING, False, False),
    ],
)
def test_buttons_by_state(state: State, start: bool, stop: bool) -> None:
    v = present(Snapshot(state, None, ""))
    assert (v.start_enabled, v.stop_enabled) == (start, stop)
    assert not v.is_error
    assert not v.retry_visible
    assert not v.revert_visible
    assert v.status == STATUS_TEXT[state]


def test_playing_shows_peer() -> None:
    v = present(Snapshot(State.PLAYING, None, "Nintendo Switch 2"))
    assert v.status == "再生中：Nintendo Switch 2"
    assert v.peer_visible
    assert v.peer_text == "相手：Nintendo Switch 2"


def test_playing_without_name_yet() -> None:
    v = present(Snapshot(State.PLAYING, None, ""))
    assert v.status == "再生中"
    assert "確認中" in v.peer_text


@pytest.mark.parametrize("switched", [True, False])
def test_failure_shows_message_and_retry(switched: bool) -> None:
    v = present(Snapshot(State.FAILED, Failure.NO_DEVICE, "", switched))
    msg = message_for(Failure.NO_DEVICE)
    assert v.is_error
    assert (v.status, v.what, v.next_step) == (msg.what, msg.what, msg.next_step)
    assert v.retry_visible
    assert v.revert_visible is switched  # 切り替えたままのときだけ「Windows に戻す」
    assert not v.start_enabled
    assert not v.stop_enabled


@pytest.mark.parametrize(
    ("rate", "latency", "text"),
    [
        (None, None, "形式：SBC"),
        (48000, None, "形式：SBC 48 kHz"),
        (44100, 82.4, "形式：SBC 44.1 kHz・遅れ 約 82 ms"),
    ],
)
def test_format_text(rate: int | None, latency: float | None, text: str) -> None:
    assert format_text(rate, latency) == text


@pytest.mark.parametrize(
    ("state", "shown"),
    [(State.WAITING, True), (State.PLAYING, True), (State.STOPPED, False)],
)
def test_relay_notice_is_shown_while_running(state: State, shown: bool) -> None:
    """中継をやめた理由は、動いている間だけ出す。失敗の色にはしない（#59）。"""
    view = present(Snapshot(state, None, "Switch 2", notice=RelayNotice.LOST))
    msg = notice_for(RelayNotice.LOST)
    assert not view.is_error
    assert view.what == (msg.what if shown else "")
    assert view.next_step == (msg.next_step if shown else "")
