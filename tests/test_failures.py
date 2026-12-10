"""失敗の文言（06 の 2.3・BR-05）の単体テスト。"""

import pytest

from bt_game_audio_receiver.core.failures import MESSAGES, Failure, message_for


@pytest.mark.parametrize("failure", list(Failure))
def test_every_failure_has_what_and_next_step(failure: Failure) -> None:
    """どの失敗にも「何が起きたか」と「次にやること」の両方がある。"""
    msg = message_for(failure)
    assert msg.what.strip()
    assert msg.next_step.strip()


def test_no_extra_messages() -> None:
    assert set(MESSAGES) == set(Failure)
