"""失敗の文言（06 の 2.3・BR-05）の単体テスト。"""

import pytest

from bt_game_audio_receiver.core.failures import (
    MESSAGES,
    NOTICES,
    Failure,
    RelayNotice,
    message_for,
    notice_for,
)


@pytest.mark.parametrize("failure", list(Failure))
def test_every_failure_has_what_and_next_step(failure: Failure) -> None:
    """どの失敗にも「何が起きたか」と「次にやること」の両方がある。"""
    msg = message_for(failure)
    assert msg.what.strip()
    assert msg.next_step.strip()


def test_no_extra_messages() -> None:
    assert set(MESSAGES) == set(Failure)


@pytest.mark.parametrize("notice", list(RelayNotice))
def test_every_relay_notice_has_what_and_next_step(notice: RelayNotice) -> None:
    """中継をやめた理由（#59）にも、何が起きたか・PC で鳴らしていること・次にやることがある。"""
    msg = notice_for(notice)
    assert "PC の既定の出し先で鳴らしています" in msg.what
    assert msg.next_step.strip()


def test_no_extra_notices() -> None:
    assert set(NOTICES) == set(RelayNotice)
