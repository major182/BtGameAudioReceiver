"""状態の移り変わり（06 の 2.2）の単体テスト。表の行ごとに確かめる。"""

import pytest

from bt_game_audio_receiver.core.failures import Failure
from bt_game_audio_receiver.core.state import Event, State, StateMachine

S = State
E = Event


def machine_at(state: State) -> StateMachine:
    """指定の状態のステートマシンを、正しい出来事の順で作る（内部を直接書き換えない）。"""
    path = {
        S.STOPPED: [],
        S.SWITCHING: [E.START],
        S.STARTING: [E.START, E.SWITCH_OK],
        S.WAITING: [E.START, E.SWITCH_OK, E.INIT_OK],
        S.CONNECTING: [E.START, E.SWITCH_OK, E.INIT_OK, E.PEER_CONNECTED],
        S.PLAYING: [E.START, E.SWITCH_OK, E.INIT_OK, E.PEER_CONNECTED, E.STREAM_OPENED],
        S.REVERTING: [E.START, E.SWITCH_OK, E.INIT_OK, E.STOP],
    }[state]
    m = StateMachine()
    for ev in path:
        assert m.handle(ev)
    assert m.state is state
    return m


def state_of(m: StateMachine) -> State:
    return m.state


def failed_at(state: State) -> StateMachine:
    m = machine_at(state)
    m.fail(Failure.NO_DEVICE)
    return m


# 06 の 2.2 の表の、出来事だけで決まる行
@pytest.mark.parametrize(
    ("before", "event", "after"),
    [
        (S.STOPPED, E.START, S.SWITCHING),
        (S.SWITCHING, E.SWITCH_OK, S.STARTING),
        (S.STARTING, E.INIT_OK, S.WAITING),
        (S.WAITING, E.PEER_CONNECTED, S.CONNECTING),
        (S.CONNECTING, E.STREAM_OPENED, S.PLAYING),
        (S.PLAYING, E.PEER_DISCONNECTED, S.WAITING),
        (S.CONNECTING, E.PEER_DISCONNECTED, S.WAITING),
        (S.WAITING, E.STOP, S.REVERTING),
        (S.CONNECTING, E.STOP, S.REVERTING),
        (S.PLAYING, E.STOP, S.REVERTING),
        (S.WAITING, E.CLOSE, S.REVERTING),
        (S.CONNECTING, E.CLOSE, S.REVERTING),
        (S.PLAYING, E.CLOSE, S.REVERTING),
        (S.STARTING, E.CLOSE, S.REVERTING),
        (S.REVERTING, E.REVERT_OK, S.STOPPED),
    ],
)
def test_transition_table(before: State, event: Event, after: State) -> None:
    m = machine_at(before)
    assert m.handle(event) is True
    assert m.state is after


def test_close_while_switching_waits_then_reverts() -> None:
    """切り替え中に窓を閉じたら、切り替えが終わるのを待ってから戻す（BR-02）。"""
    m = machine_at(S.SWITCHING)
    assert m.handle(E.CLOSE) is True
    assert m.state is S.SWITCHING  # 途中で止めない
    assert m.handle(E.SWITCH_OK) is True
    # mypy は直前の assert で状態を SWITCHING に決め打ちするため、読み直してから比べる
    assert state_of(m) is S.REVERTING
    assert m.close_requested is False


def test_close_request_is_cleared_by_failure() -> None:
    """切り替え中に閉じた後に失敗し、「もう一度」で成功したら、起動中へ進む（戻し中へ進まない）。"""
    m = machine_at(S.SWITCHING)
    m.handle(E.CLOSE)
    m.fail(Failure.NO_PERMISSION)
    assert m.close_requested is False
    assert m.handle(E.RETRY) is True
    assert m.handle(E.SWITCH_OK) is True
    assert state_of(m) is S.STARTING


def test_ignored_event_while_switching() -> None:
    m = machine_at(S.SWITCHING)
    assert m.handle(E.STOP) is False
    assert m.state is S.SWITCHING


@pytest.mark.parametrize("state", [s for s in S if s is not S.FAILED])
def test_fail_from_any_state_remembers_stage(state: State) -> None:
    m = machine_at(state)
    m.fail(Failure.NO_FIRMWARE)
    assert m.state is S.FAILED
    assert m.failed_from is state
    assert m.failure is Failure.NO_FIRMWARE


def test_fail_twice_keeps_first_stage() -> None:
    m = failed_at(S.STARTING)
    m.fail(Failure.REVERT_FAILED)
    assert m.failed_from is S.STARTING
    assert m.failure is Failure.REVERT_FAILED


# 失敗した段階ごとの「もう一度」のやり直し先
@pytest.mark.parametrize(
    ("stage", "after"),
    [
        (S.SWITCHING, S.SWITCHING),
        (S.STARTING, S.STARTING),
        (S.WAITING, S.STARTING),
        (S.CONNECTING, S.STARTING),
        (S.PLAYING, S.STARTING),
        (S.REVERTING, S.REVERTING),
        (S.STOPPED, S.SWITCHING),  # 表にない段階は最初からやり直す
    ],
)
def test_retry_target(stage: State, after: State) -> None:
    m = failed_at(stage)
    assert m.handle(E.RETRY) is True
    assert m.state is after
    assert m.failed_from is None
    assert m.failure is None


@pytest.mark.parametrize("stage", [S.STARTING, S.WAITING, S.PLAYING, S.REVERTING])
def test_failed_after_switch_reverts_on_request_or_close(stage: State) -> None:
    """切り替えたままの失敗は、「Windows に戻す」・窓を閉じるで戻し中へ。"""
    for ev in (E.REVERT_REQUEST, E.CLOSE):
        m = failed_at(stage)
        assert m.driver_switched is True
        assert m.handle(ev) is True
        assert m.state is S.REVERTING


def test_failed_before_switch_close_goes_stopped() -> None:
    """切り替える前の失敗は、窓を閉じると停止中へ（戻すものがない）。"""
    m = failed_at(S.SWITCHING)
    assert m.driver_switched is False
    assert m.handle(E.CLOSE) is True
    assert m.state is S.STOPPED


def test_failed_before_switch_ignores_revert_request() -> None:
    m = failed_at(S.SWITCHING)
    assert m.handle(E.REVERT_REQUEST) is False
    assert m.state is S.FAILED


def test_failed_ignores_unrelated_event() -> None:
    m = failed_at(S.PLAYING)
    assert m.handle(E.PEER_DISCONNECTED) is False
    assert m.state is S.FAILED


def test_driver_switched_false_when_not_failed() -> None:
    assert StateMachine().driver_switched is False


@pytest.mark.parametrize(
    ("state", "event"),
    [
        (S.STOPPED, E.STOP),
        (S.REVERTING, E.PEER_DISCONNECTED),  # 停止の後に遅れて届いた知らせ
        (S.WAITING, E.REVERT_OK),
    ],
)
def test_meaningless_event_is_ignored(state: State, event: Event) -> None:
    m = machine_at(state)
    assert m.handle(event) is False
    assert m.state is state
