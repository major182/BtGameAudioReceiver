"""音の変換とため込み（06 の 3.2）の単体テスト。"""

import numpy as np
import pytest

from bt_game_audio_receiver.core.audio import (
    JitterBuffer,
    frames_for,
    to_float_frames,
    volume_gain,
)


def stereo(n: int, value: float = 0.5) -> np.ndarray:
    return np.full((n, 2), value, dtype=np.float32)


# --- to_float_frames ---


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (-32768, -1.0),  # 一番小さい値（境界）
        (0, 0.0),
        (16384, 0.5),
        (32767, 32767 / 32768),  # 一番大きい値（境界）。1.0 を超えない
    ],
)
def test_int16_is_scaled(raw: int, expected: float) -> None:
    pcm = np.array([[raw], [raw]], dtype=np.int16)  # planar：(左右, 時間)
    out = to_float_frames(pcm, planar=True, channels=2)
    assert out.dtype == np.float32
    assert out.shape == (1, 2)
    assert out[0, 0] == pytest.approx(expected)


def test_planar_is_transposed() -> None:
    """左右が別々の並び (2, 時間) を (時間, 2) に直す。左右が入れ替わらない。"""
    left = [1000, 2000, 3000]
    right = [-1000, -2000, -3000]
    out = to_float_frames(np.array([left, right], dtype=np.int16), planar=True, channels=2)
    assert out.shape == (3, 2)
    assert out[2, 0] == pytest.approx(3000 / 32768)
    assert out[2, 1] == pytest.approx(-3000 / 32768)


def test_interleaved_is_reshaped() -> None:
    """左右が交互の1列を (時間, 2) に組み直す。"""
    out = to_float_frames(np.array([[1, 2, 3, 4]], dtype=np.int16), planar=False, channels=2)
    assert out.shape == (2, 2)
    assert out[1, 1] == pytest.approx(4 / 32768)


def test_float_input_is_not_scaled() -> None:
    """もとから小数の音は割らない（二重に小さくしない）。"""
    out = to_float_frames(np.array([[0.25], [0.5]], dtype=np.float64), planar=True, channels=2)
    assert out.dtype == np.float32
    assert out[0, 1] == pytest.approx(0.5)


# --- JitterBuffer ---


def test_silent_until_prebuffer_reached() -> None:
    buf = JitterBuffer(channels=2, prebuffer_frames=10)
    buf.push(stereo(9))  # 1つ足りない（境界）
    out = np.ones((4, 2), dtype=np.float32)
    buf.pull(out)
    assert not buf.playing
    assert np.all(out == 0)
    assert buf.queued_frames == 9
    assert buf.underruns == 0  # 鳴らす前の無音は途切れに数えない


def test_starts_playing_at_exact_prebuffer() -> None:
    buf = JitterBuffer(channels=2, prebuffer_frames=10)
    buf.push(stereo(10))
    assert buf.playing


def test_pull_across_chunks_keeps_order() -> None:
    """塊をまたいで取り出しても、順番どおりに出る。"""
    buf = JitterBuffer(channels=2, prebuffer_frames=0)
    buf.push(stereo(3, 0.1))
    buf.push(stereo(3, 0.2))
    out = np.zeros((4, 2), dtype=np.float32)
    buf.pull(out)
    assert out[:, 0].tolist() == pytest.approx([0.1, 0.1, 0.1, 0.2])
    assert buf.queued_frames == 2
    buf.pull(np.zeros((2, 2), dtype=np.float32))
    assert buf.queued_frames == 0
    assert buf.underruns == 0  # ちょうど使い切ったときは途切れではない（境界）


def test_underrun_fills_silence_and_rebuffers() -> None:
    buf = JitterBuffer(channels=2, prebuffer_frames=4)
    buf.push(stereo(4))
    out = np.ones((6, 2), dtype=np.float32)
    buf.pull(out)
    assert out[:4, 0].tolist() == pytest.approx([0.5] * 4)
    assert np.all(out[4:] == 0)  # 足りない分は無音
    assert buf.underruns == 1
    assert not buf.playing  # もう一度ためてから鳴らす
    buf.push(stereo(3))
    assert not buf.playing
    buf.push(stereo(1))
    assert buf.playing


def test_clear_resets() -> None:
    buf = JitterBuffer(channels=2, prebuffer_frames=0)
    buf.push(stereo(5))
    buf.clear()
    assert buf.queued_frames == 0
    assert not buf.playing


def test_empty_push_is_ignored() -> None:
    buf = JitterBuffer(channels=2, prebuffer_frames=0)
    buf.push(stereo(0))
    assert not buf.playing


@pytest.mark.parametrize("shape", [(4,), (4, 1), (4, 3)])
def test_wrong_shape_is_rejected(shape: tuple[int, ...]) -> None:
    buf = JitterBuffer(channels=2, prebuffer_frames=0)
    with pytest.raises(ValueError):
        buf.push(np.zeros(shape, dtype=np.float32))


@pytest.mark.parametrize(("channels", "prebuffer"), [(0, 0), (2, -1)])
def test_invalid_arguments(channels: int, prebuffer: int) -> None:
    with pytest.raises(ValueError):
        JitterBuffer(channels=channels, prebuffer_frames=prebuffer)


# --- frames_for ---


@pytest.mark.parametrize(
    ("seconds", "rate", "expected"),
    [
        (0.05, 48000, 2400),
        (0.0, 48000, 0),
        (0.00001, 48000, 1),  # 端数は切り上げる
    ],
)
def test_frames_for(seconds: float, rate: int, expected: int) -> None:
    assert frames_for(seconds, rate) == expected


@pytest.mark.parametrize(("seconds", "rate"), [(-0.01, 48000), (0.05, 0)])
def test_frames_for_invalid(seconds: float, rate: int) -> None:
    with pytest.raises(ValueError):
        frames_for(seconds, rate)


@pytest.mark.parametrize(
    ("volume", "gain"),
    [(-1, 0.0), (0, 0.0), (1, 0.0001), (50, 0.25), (99, 0.9801), (100, 1.0), (101, 1.0)],
)
def test_volume_gain_is_squared_and_clamped(volume: int, gain: float) -> None:
    """音量の目盛りを倍率に直す：2乗にする。範囲の外は端に寄せる（F-AU-05・境界値）。"""
    assert volume_gain(volume) == pytest.approx(gain)
