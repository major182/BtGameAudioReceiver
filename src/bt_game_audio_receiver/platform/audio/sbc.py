"""SBC の音を PCM に戻す（06 の 3.2・F-AU-01）。

A2DP の音の塊（RTP の中身）は、先頭の1バイトが見出し（SBC の数など）で、その後に SBC が続く。
SBC を PyAV（FFmpeg）で戻し、core の to_float_frames で -1.0〜1.0 の小数にそろえる。
"""

import av

from bt_game_audio_receiver.core.audio import FloatFrames, to_float_frames


class SbcDecoder:
    def __init__(self) -> None:
        self._codec = av.CodecContext.create("sbc", "r")
        self.sample_rate: int | None = None  # 最初の音を戻したときに分かる
        self.channels: int | None = None

    def decode_media_payload(self, payload: bytes) -> list[FloatFrames]:
        """RTP の中身（見出し1バイト＋SBC）を戻す。

        見出しの「分割」（1つの SBC が複数の塊に分かれる）は、
        Switch 2・スマホとも使っていないので扱わない。
        """
        return self.decode(payload[1:])

    def decode(self, sbc: bytes) -> list[FloatFrames]:
        """SBC のバイト列を戻す。戻せた分だけを返す（足りない分は次の呼び出しで戻る）。"""
        out: list[FloatFrames] = []
        for packet in self._codec.parse(sbc):
            for frame in self._codec.decode(packet):
                channels = frame.layout.nb_channels
                self.sample_rate = frame.sample_rate
                self.channels = channels
                out.append(to_float_frames(frame.to_ndarray(), frame.format.is_planar, channels))
        return out
