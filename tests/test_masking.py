"""機器のアドレスを伏せる（C-06）の単体テスト。"""

import pytest

from bt_game_audio_receiver.core.masking import MASK, mask_addresses


@pytest.mark.parametrize(
    "text",
    ["接続：AA:BB:CC:DD:EE:FF", "接続：aa-bb-cc-dd-ee-ff", "相手 01:23:45:67:89:AB/P と"],
)
def test_addresses_are_masked(text: str) -> None:
    out = mask_addresses(text)
    assert MASK in out
    assert "EE:FF" not in out.upper().replace("-", ":")
    assert "89:AB" not in out


@pytest.mark.parametrize("text", ["12:34:56", "時刻 10:20:30.123", "0x8822", "AA:BB:CC:DD:EE"])
def test_other_text_is_kept(text: str) -> None:
    assert mask_addresses(text) == text
