"""音の流れ（06 の 3.2）の単体テスト。出力は偽物に差し替える。"""

import numpy as np
import pytest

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


class FakeRelay:
    def __init__(self) -> None:
        self.events: list[object] = []
        self.latency_ms: float | None = 12.5

    def set_source_format(self, fmt: object, max_bitpool: int) -> None:
        self.events.append(("format", max_bitpool))

    def on_media(self, payload: bytes) -> None:
        self.events.append(("media", payload))

    def set_gain(self, gain: float) -> None:
        self.gain = gain  # 送った順の記録には入れない（ほかのテストの期待を変えないため）

    def reset(self) -> None:
        self.events.append("reset")


def test_relay_takes_over_output() -> None:
    """出し先をイヤホンにすると、PC の出力を閉じて中継に渡す（3.5）。"""
    from bt_game_audio_receiver.core.relay import SbcFormat

    p, outputs = make()
    p.set_source_format(SbcFormat(48000, 3, 16, 8, 0), 53)
    p.on_media(b"ab")
    relay = FakeRelay()
    p.use_relay(relay)
    assert outputs[0].events == ["start", "stop"]  # PC の出力を閉じた
    assert relay.events == [("format", 53)]  # 覚えていた形式を伝えた
    p.on_media(b"cd")
    assert relay.events[-1] == ("media", b"cd")
    assert len(outputs) == 1  # PC の出力は開かない
    assert p.latency_ms == 12.5
    p.set_source_format(SbcFormat(48000, 3, 16, 8, 0), 40)
    assert relay.events[-2:] == [("media", b"cd"), ("format", 40)]
    p.reset()
    assert relay.events[-1:] == ["reset"]
    assert p.drop_relay() is relay
    assert p.drop_relay() is None
    p.on_media(b"ef")
    assert len(outputs) == 2  # PC に戻ると、次の音で出力を開く


def test_use_relay_without_known_format() -> None:
    p, _ = make()
    relay = FakeRelay()
    p.use_relay(relay)
    assert relay.events == []


def test_hold_drops_media_until_relay_or_release() -> None:
    """中継を待つ間の音は捨てる。PC に戻したら、次の音で既定の出力を開く（#58）。"""
    p, outs = make()
    p.hold()
    p.on_media(b"abcd")
    assert outs == [] and p.holding
    p.release_hold(None)
    p.on_media(b"abcd")
    assert len(outs) == 1 and outs[0].device is None


def test_use_relay_ends_hold() -> None:
    p, _ = make()
    p.hold()
    relay = FakeRelay()
    p.use_relay(relay)
    assert not p.holding and p.relay is relay


def test_gain_is_applied_before_buffering() -> None:
    """音量の倍率を、ため込む前に掛ける。1.0 のときは受けたまま（F-AU-05）。"""
    p, _ = make()
    n = 2400  # ため込みの量（0.05 秒）。これだけたまると鳴らし始める
    p.on_media(b"a" * n)
    p.set_gain(0.25)
    p.on_media(b"b" * n)
    assert p.buffer is not None
    out = np.zeros((2 * n, 2), np.float32)
    p.buffer.pull(out)
    assert out[:n] == pytest.approx(0.1)  # 変える前に届いた音
    assert out[n:] == pytest.approx(0.025)


def test_gain_is_passed_to_relay() -> None:
    """中継に替えたとき・中継の間に変えたとき、中継にも倍率を伝える。"""
    p, _ = make()
    p.set_gain(0.5)
    relay = FakeRelay()
    p.use_relay(relay)
    assert relay.gain == 0.5
    p.set_gain(0.81)
    assert relay.gain == 0.81
