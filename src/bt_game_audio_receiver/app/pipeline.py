"""音の流れ（06 の 3.2・3.5）：SBC を戻す → ため込み → 出力。

最初の音で形式（速さ・左右の数）が分かってから、ため込みと出力を作る。
接続が切れたら出力を閉じ、ためた音を捨てる。
出し先がイヤホンのときは、受けた塊をそのまま中継の部品（Relay）に渡す。
"""

from collections.abc import Callable
from typing import Protocol

import numpy as np

from bt_game_audio_receiver.core.audio import FloatFrames, JitterBuffer, frames_for
from bt_game_audio_receiver.core.relay import SbcFormat

# 鳴らし始める前にためる秒（06 の 3.2 の初期値。実機で途切れ 0 回を確かめた値）
PREBUFFER_SECONDS = 0.05


class Decoder(Protocol):
    sample_rate: int | None

    def decode_media_payload(self, payload: bytes) -> list[FloatFrames]: ...


class Output(Protocol):
    @property
    def device_latency(self) -> float: ...

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def change_device(self, device: int | None) -> None: ...


class Relay(Protocol):
    """イヤホンへの中継（本番は app.relay.EarphoneRelay）。"""

    def set_source_format(self, fmt: SbcFormat, max_bitpool: int) -> None: ...

    def on_media(self, payload: bytes) -> None: ...

    def reset(self) -> None: ...

    def set_gain(self, gain: float) -> None: ...

    @property
    def latency_ms(self) -> float | None: ...


# (ため込み, 速さ, 出し先) → 出力。テストでは差し替える
OutputFactory = Callable[[JitterBuffer, int, int | None], Output]
DecoderFactory = Callable[[], Decoder]


class AudioPipeline:
    def __init__(
        self,
        decoder_factory: DecoderFactory,
        output_factory: OutputFactory,
        device: int | None = None,
    ) -> None:
        self._decoder_factory = decoder_factory
        self._output_factory = output_factory
        self.device = device
        self._decoder = decoder_factory()
        self.buffer: JitterBuffer | None = None
        self.output: Output | None = None
        self.relay: Relay | None = None
        self._source_format: tuple[SbcFormat, int] | None = None
        # 中継を待っている（出し先が Bluetooth の機器で、イヤホンにつながる前）。待つ間の音は
        # 捨てる。その出し先は Bluetooth をオフにすると消えるので、PC の出力として開かない（#58）
        self.holding = False
        # 音に掛ける倍率（音量。F-AU-05）。1.0 は受けたままの大きさ
        self.gain = 1.0

    def set_gain(self, gain: float) -> None:
        """音量を変える（F-AU-05）。次に届く音から効く。中継していれば中継にも伝える。"""
        self.gain = gain
        if self.relay is not None:
            self.relay.set_gain(gain)

    def set_source_format(self, fmt: SbcFormat, max_bitpool: int) -> None:
        """ゲーム機と決めた形式を覚え、中継していれば伝える。"""
        self._source_format = (fmt, max_bitpool)
        if self.relay is not None:
            self.relay.set_source_format(fmt, max_bitpool)

    def hold(self) -> None:
        """中継を待つ：つながるまでの音は捨てる（PC の出力を開かない）。"""
        self._close_output()
        self.holding = True

    def release_hold(self, device: int | None) -> None:
        """中継をやめて PC の出力に戻す（つながらなかった・切れたとき）。次の音で開く。"""
        self.holding = False
        self.device = device

    def use_relay(self, relay: Relay) -> None:
        """出し先をイヤホンにする：PC の出力を閉じ、次の音から中継に渡す（F-AU-03）。"""
        self._close_output()
        self.holding = False
        self.relay = relay
        relay.set_gain(self.gain)
        if self._source_format is not None:
            relay.set_source_format(*self._source_format)

    def drop_relay(self) -> Relay | None:
        """出し先を PC に戻す：中継をやめる。中継の部品を返す（閉じるのは呼んだ側）。"""
        relay, self.relay = self.relay, None
        return relay

    def on_media(self, payload: bytes) -> None:
        """受けた塊を戻してためる。最初の音で出力を開く。イヤホンなら中継に渡す。"""
        if self.relay is not None:
            self.relay.on_media(payload)
            return
        if self.holding:
            return
        for frames in self._decoder.decode_media_payload(payload):
            if self.buffer is None:
                rate = self._decoder.sample_rate or 48000
                self.buffer = JitterBuffer(frames.shape[1], frames_for(PREBUFFER_SECONDS, rate))
                self.output = self._output_factory(self.buffer, rate, self.device)
                self.output.start()
            # ため込む前に掛ける（出力の呼び出しの中は時間が厳しいので、計算を持ち込まない）。
            # 変わるまでの遅れは、ため込みの分（約 50 ms）で、聞いて気にならない
            self.buffer.push(frames if self.gain == 1.0 else frames * np.float32(self.gain))

    def reset(self) -> None:
        """接続が切れた・止めるとき：出力を閉じ、ためた音を捨てる。次の音でまた作り直す。"""
        if self.relay is not None:
            self.relay.reset()
        self._source_format = None  # 次の相手とは形式を決め直す
        self._close_output()

    def _close_output(self) -> None:
        if self.output is not None:
            self.output.stop()
        self.output = None
        self.buffer = None
        self._decoder = self._decoder_factory()  # 次の相手の形式が違ってもよいように作り直す

    def change_device(self, device: int | None) -> None:
        """出し先を替える（F-AU-03）。鳴っていれば出力だけを開き直す。"""
        self.device = device
        if self.output is not None:
            self.output.change_device(device)

    @property
    def sample_rate(self) -> int | None:
        """いま鳴らしている音の速さ（Hz）。鳴っていなければ None。"""
        return self._decoder.sample_rate if self.buffer is not None else None

    @property
    def latency_ms(self) -> float | None:
        """いまの遅れの目安（ため込み＋出力機器、ミリ秒）。鳴っていなければ None。

        イヤホンのときは、ツールの中の送り待ちだけ（イヤホン自身の遅れは分からない）。
        """
        if self.relay is not None:
            return self.relay.latency_ms
        if self.buffer is None or self.output is None:
            return None
        rate = self._decoder.sample_rate or 48000
        return (self.buffer.queued_frames / rate + self.output.device_latency) * 1000
