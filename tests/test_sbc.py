"""SBC を戻す部品（06 の 3.2）の単体テスト。テスト用の SBC は PyAV の符号化でその場で作る。"""

import av
import numpy as np

from bt_game_audio_receiver.platform.audio.sbc import SbcDecoder

RATE = 48000


def encode_sbc(left: np.ndarray, right: np.ndarray) -> bytes:
    enc = av.CodecContext.create("sbc", "w")
    enc.sample_rate = RATE
    enc.layout = "stereo"
    enc.format = "s16"
    enc.open()
    data = np.stack([left, right], axis=1).astype(np.int16).reshape(1, -1)
    frame = av.AudioFrame.from_ndarray(data, format="s16", layout="stereo")
    frame.sample_rate = RATE
    packets = list(enc.encode(frame)) + list(enc.encode(None))
    return b"".join(bytes(p) for p in packets)


def decode_all(sbc: bytes, with_header: bool) -> np.ndarray:
    dec = SbcDecoder()
    chunks = dec.decode_media_payload(b"\x08" + sbc) if with_header else dec.decode(sbc)
    chunks += dec.decode(b"")  # 残りを出し切る
    assert dec.sample_rate == RATE
    assert dec.channels == 2
    return np.concatenate(chunks)


def test_decodes_to_float_stereo() -> None:
    n = 128 * 16
    t = np.arange(n) / RATE
    tone = np.sin(2 * np.pi * 440 * t) * 16000
    out = decode_all(encode_sbc(tone, tone * 0), with_header=False)
    assert out.dtype == np.float32
    assert out.shape[1] == 2
    assert np.abs(out).max() <= 1.0  # 32768 で割ってある（割り忘れの検出）
    assert np.abs(out[:, 0]).max() > 0.3  # 左は鳴っている
    assert np.abs(out[:, 1]).max() < 0.05  # 右は無音（左右が入れ替わっていない）


def test_media_payload_header_is_skipped() -> None:
    """RTP の中身の先頭の1バイト（見出し）を飛ばして戻す。"""
    n = 128 * 8
    tone = np.full(n, 8000)
    sbc = encode_sbc(tone, tone)
    a = decode_all(sbc, with_header=True)
    b = decode_all(sbc, with_header=False)
    assert a.shape == b.shape
    assert np.allclose(a, b)
