"""音の流れ（06 の 3.2）：SBC を戻す → ため込み → 出力。

最初の音で形式（速さ・左右の数）が分かってから、ため込みと出力を作る。
接続が切れたら出力を閉じ、ためた音を捨てる。
"""

from collections.abc import Callable
from typing import Protocol

from bt_game_audio_receiver.core.audio import FloatFrames, JitterBuffer, frames_for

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

    def on_media(self, payload: bytes) -> None:
        """受けた塊を戻してためる。最初の音で出力を開く。"""
        for frames in self._decoder.decode_media_payload(payload):
            if self.buffer is None:
                rate = self._decoder.sample_rate or 48000
                self.buffer = JitterBuffer(frames.shape[1], frames_for(PREBUFFER_SECONDS, rate))
                self.output = self._output_factory(self.buffer, rate, self.device)
                self.output.start()
            self.buffer.push(frames)

    def reset(self) -> None:
        """接続が切れた・止めるとき：出力を閉じ、ためた音を捨てる。次の音でまた作り直す。"""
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
        """いまの遅れの目安（ため込み＋出力機器、ミリ秒）。鳴っていなければ None。"""
        if self.buffer is None or self.output is None:
            return None
        rate = self._decoder.sample_rate or 48000
        return (self.buffer.queued_frames / rate + self.output.device_latency) * 1000
