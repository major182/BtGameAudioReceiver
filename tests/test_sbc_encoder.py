"""イヤホン向けの SBC の変換（06 の 3.5）の単体テスト。"""

import numpy as np
import pytest

from bt_game_audio_receiver.core.relay import frame_length, parse_header, split_frames
from bt_game_audio_receiver.platform.audio import sbc_encoder
from bt_game_audio_receiver.platform.audio.sbc import SbcDecoder
from bt_game_audio_receiver.platform.audio.sbc_encoder import SbcEncoder

RATE = 48000


@pytest.mark.parametrize("max_bitpool", [53, 38, 20])
def test_bitpool_stays_within_limit(max_bitpool: int) -> None:
    enc = SbcEncoder(RATE, max_bitpool)
    assert enc.bitpool <= max_bitpool
    assert enc.bitpool >= max_bitpool - 3  # 下げすぎない（音を悪くしすぎない）
    fmt, bitpool = parse_header(enc.silence_frame)
    assert (fmt, bitpool) == (enc.format, enc.bitpool)
    assert len(enc.silence_frame) == frame_length(fmt, bitpool)


@pytest.mark.parametrize("max_bitpool", [1, 0])
def test_limit_below_a2dp_minimum_is_rejected(max_bitpool: int) -> None:
    with pytest.raises(ValueError):
        SbcEncoder(RATE, max_bitpool)


def test_unreachable_limit_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """速さを下限まで下げても bitpool が上限を超えるとき（下限の速さを高くして再現する）。"""
    monkeypatch.setattr(sbc_encoder, "_MIN_BIT_RATE", 300_000)
    with pytest.raises(ValueError):
        SbcEncoder(RATE, 20)


def test_encode_keeps_remainder_and_round_trips() -> None:
    enc = SbcEncoder(RATE, 38)
    t = np.arange(1000) / RATE
    tone = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    pcm = np.stack([tone, -tone], axis=1)
    out = enc.encode(pcm[:100])
    assert out == []  # 1枠（128）に満たない
    out = enc.encode(pcm[100:])
    assert len(out) == 1000 // 128  # 7 枠、端数 104 は持ち越し
    assert all(parse_header(f)[1] == enc.bitpool for f in out)
    assert split_frames(b"".join(out)) == out
    # 戻すと、左右が入れ替わらず音の大きさもおよそ同じ
    decoded = np.concatenate(SbcDecoder().decode(b"".join(out)))
    assert decoded.shape[1] == 2
    assert np.max(np.abs(decoded[:, 0])) == pytest.approx(0.3, abs=0.05)
    assert np.corrcoef(decoded[200:800, 0], decoded[200:800, 1])[0, 1] < -0.9


def test_encode_clips_and_reset_drops_remainder() -> None:
    enc = SbcEncoder(RATE, 38)
    loud = np.full((100, 2), 2.0, np.float32)  # 範囲外は -1.0〜1.0 に収める
    assert enc.encode(loud) == []
    enc.reset()
    assert enc.encode(np.zeros((128, 2), np.float32)) != []  # 端数を捨てたので、ちょうど1枠
    assert len(enc.encode(np.zeros((127, 2), np.float32))) == 0
