"""音の流れ（06 の 3.2）の単体テスト。出力は偽物に差し替える。"""

import numpy as np

from bt_game_audio_receiver.app.pipeline import AudioPipeline
from bt_game_audio_receiver.core.audio import FloatFrames, JitterBuffer


class FakeDecoder:
    def __init__(self, rate: int | None = 48000) -> None:
        self.sample_rate = rate

    def decode_media_payload(self, payload: bytes) -> list[FloatFrames]:
        if payload == b"":
            return []
        return [np.full((len(payload), 2), 0.1, dtype=np.float32)]


class FakeOutput:
    def __init__(self, buffer: JitterBuffer, rate: int, device: int | None) -> None:
        self.buffer, self.rate, self.device = buffer, rate, device
        self.events: list[str] = []

    @property
    def device_latency(self) -> float:
        return 0.02

    def start(self) -> None:
        self.events.append("start")

    def stop(self) -> None:
        self.events.append("stop")

    def change_device(self, device: int | None) -> None:
        self.device = device
        self.events.append(f"device:{device}")


def make(rate: int | None = 48000) -> tuple[AudioPipeline, list[FakeOutput]]:
    outputs: list[FakeOutput] = []

    def factory(buf: JitterBuffer, r: int, device: int | None) -> FakeOutput:
        o = FakeOutput(buf, r, device)
        outputs.append(o)
        return o

    return AudioPipeline(lambda: FakeDecoder(rate), factory, device=7), outputs


def test_first_media_opens_output_once() -> None:
    p, outs = make()
    assert p.latency_ms is None
    p.on_media(b"")  # 戻せる音がまだない
    assert outs == []
    p.on_media(b"abcd")
    p.on_media(b"ef")
    assert len(outs) == 1
    assert (outs[0].rate, outs[0].device) == (48000, 7)
    assert p.buffer is not None
    assert p.buffer.prebuffer_frames == 2400  # 0.05 秒 × 48000
    assert p.buffer.queued_frames == 6
    assert p.latency_ms == (6 / 48000 + 0.02) * 1000


def test_unknown_rate_falls_back_to_48k() -> None:
    p, outs = make(rate=None)
    p.on_media(b"ab")
    assert outs[0].rate == 48000


def test_reset_closes_and_reopens_on_next_media() -> None:
    p, outs = make()
    p.on_media(b"ab")
    p.reset()
    assert outs[0].events == ["start", "stop"]
    assert p.buffer is None
    p.reset()  # 2回目は何もしない
    p.on_media(b"ab")
    assert len(outs) == 2


def test_change_device() -> None:
    p, outs = make()
    p.change_device(3)  # 鳴っていないときは覚えるだけ
    p.on_media(b"ab")
    assert outs[0].device == 3
    p.change_device(4)
    assert outs[0].events[-1] == "device:4"


def test_sample_rate_only_while_playing() -> None:
    p, _ = make()
    assert p.sample_rate is None
    p.on_media(b"ab")
    assert p.sample_rate == 48000
    p.reset()
    assert p.sample_rate is None
