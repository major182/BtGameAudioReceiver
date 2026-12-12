"""イヤホンとのつなぎ（06 の 3.5）の、イヤホンなしで確かめられる部分の単体テスト。"""

import pytest
from bumble import hci

from bt_game_audio_receiver.platform.bluetooth.earphone import (
    EarphoneError,
    EarphoneNotAnswering,
    bumble_address,
    is_page_timeout,
)


class FakeConnectionError(Exception):
    def __init__(self, error_code: int) -> None:
        super().__init__()
        self.error_code = error_code


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (FakeConnectionError(hci.HCI_PAGE_TIMEOUT_ERROR), True),  # 応えない
        (FakeConnectionError(hci.HCI_CONNECTION_TIMEOUT_ERROR), False),  # ほかの理由
        (OSError("理由のコードなし"), False),
    ],
)
def test_is_page_timeout(error: Exception, expected: bool) -> None:
    assert is_page_timeout(error) is expected


def test_not_answering_is_a_kind_of_earphone_error() -> None:
    """呼びかけ直さないところでは、ほかのつながらない失敗と同じに扱える。"""
    assert issubclass(EarphoneNotAnswering, EarphoneError)


def test_bumble_address_is_public() -> None:
    assert str(bumble_address("00:11:22:33:44:55")).endswith("/P")
