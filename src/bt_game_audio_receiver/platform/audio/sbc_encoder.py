"""イヤホン向けに、PCM を SBC に変換する（06 の 3.5・F-AU-04）。

PyAV（FFmpeg）の SBC の変換は、bitpool を直接は決められず、速さ（bit_rate）から決まる。
そのため、bitpool が目標（イヤホンの上限の9割）以下になるまで速さを下げて選ぶ。
1つの包みに1枠（128 サンプル）を出すので、枠ごとのバイト列のまま返す。
"""

import av
import numpy as np

from bt_game_audio_receiver.core.audio import FloatFrames
from bt_game_audio_receiver.core.relay import SbcFormat, parse_header

_START_BIT_RATE = 345_000  # 48 kHz・ステレオで bitpool 52 前後
_MIN_BIT_RATE = 40_000
_STEP = 0.95
MIN_BITPOOL = 2  # A2DP で決まっている bitpool の下限


def _open(rate: int, bit_rate: int) -> av.AudioCodecContext:
    codec = av.CodecContext.create("sbc", "w")
    assert isinstance(codec, av.AudioCodecContext)
    codec.sample_rate = rate
    codec.layout = "stereo"
    codec.format = "s16"
    codec.bit_rate = bit_rate
    codec.open()
    return codec


def _encode(codec: av.AudioCodecContext, pcm: np.ndarray, rate: int) -> list[bytes]:
    frame = av.AudioFrame.from_ndarray(pcm.reshape(1, -1), format="s16", layout="stereo")
    frame.sample_rate = rate
    return [bytes(p) for p in codec.encode(frame)]


class SbcEncoder:
    """ステレオの PCM（-1.0〜1.0 の小数）を、決まった bitpool 以下の SBC の枠にする。"""

    def __init__(self, rate: int, max_bitpool: int) -> None:
        if max_bitpool < MIN_BITPOOL:
            raise ValueError(f"bitpool の上限 {max_bitpool} は A2DP の下限より小さい")
        self.rate = rate
        bit_rate = _START_BIT_RATE * rate // 48000
        while True:
            probe = _open(rate, bit_rate)
            silence = _encode(probe, np.zeros((probe.frame_size, 2), np.int16), rate)[0]
            fmt, bitpool = parse_header(silence)
            if bitpool <= max_bitpool:
                break
            bit_rate = int(bit_rate * _STEP)
            if bit_rate < _MIN_BIT_RATE:  # 速さを下げきっても届かない
                raise ValueError(f"bitpool {max_bitpool} 以下にできない")
        self.bit_rate = bit_rate
        self.format: SbcFormat = fmt
        self.bitpool = bitpool
        self.silence_frame = silence  # 足りないときに送る無音の枠（同じ形式・同じ長さ）
        self._codec = _open(rate, bit_rate)
        self._frame_size = self._codec.frame_size
        self._pending = np.zeros((0, 2), np.int16)  # 1枠に満たない端数

    def encode(self, frames: FloatFrames) -> list[bytes]:
        """PCM を足し、できた枠を返す。端数は次の呼び出しに持ち越す。"""
        pcm = (np.clip(frames, -1.0, 1.0) * 32767).astype(np.int16).reshape(-1, 2)
        self._pending = np.concatenate([self._pending, pcm])
        n = len(self._pending) // self._frame_size * self._frame_size
        if n == 0:
            return []
        chunk, self._pending = self._pending[:n], self._pending[n:]
        return _encode(self._codec, chunk, self.rate)

    def reset(self) -> None:
        """端数を捨てる（ゲーム機が切れたとき）。"""
        self._pending = np.zeros((0, 2), np.int16)
