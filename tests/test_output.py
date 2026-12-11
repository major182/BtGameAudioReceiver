"""音の出力（06 の 3.2・F-AU-03）の単体テスト。sounddevice は偽物に差し替える。"""

from collections.abc import Callable

import numpy as np

from bt_game_audio_receiver.core.audio import JitterBuffer
from bt_game_audio_receiver.platform.audio.output import AudioOutput


class FakeStream:
    def __init__(self, device: int | None, callback: Callable[..., None]) -> None:
        self.device = device
        self.callback = callback
        self.latency = 0.022
        self.events: list[str] = []

    def start(self) -> None:
        self.events.append("start")

    def stop(self) -> None:
        self.events.append("stop")

    def close(self) -> None:
        self.events.append("close")


class Factory:
    def __init__(self) -> None:
        self.streams: list[FakeStream] = []
        self.args: list[tuple[int | None, int, int]] = []

    def __call__(
        self, device: int | None, rate: int, channels: int, callback: Callable[..., None]
    ) -> FakeStream:
        s = FakeStream(device, callback)
        self.streams.append(s)
        self.args.append((device, rate, channels))
        return s


def test_start_opens_stream_and_callback_pulls_buffer() -> None:
    buf = JitterBuffer(channels=2, prebuffer_frames=0)
    buf.push(np.full((4, 2), 0.5, dtype=np.float32))
    f = Factory()
    out = AudioOutput(buf, 48000, device=3, factory=f)
    assert out.device_latency == 0.0
    out.start()
    out.start()  # 2回目は何もしない
    assert f.args == [(3, 48000, 2)]
    assert out.device_latency == 0.022
    data = np.zeros((4, 2), dtype=np.float32)
    f.streams[0].callback(data, 4, None, None)
    assert data[:, 0].tolist() == [0.5] * 4


def test_stop_closes() -> None:
    f = Factory()
    out = AudioOutput(JitterBuffer(2, 0), 48000, factory=f)
    out.stop()  # 開く前は何もしない
    out.start()
    out.stop()
    assert f.streams[0].events == ["start", "stop", "close"]


def test_change_device_reopens_only_output() -> None:
    """出し先を替えても、ため込みはそのまま（F-AU-03）。"""
    buf = JitterBuffer(channels=2, prebuffer_frames=0)
    buf.push(np.zeros((10, 2), dtype=np.float32))
    f = Factory()
    out = AudioOutput(buf, 48000, device=1, factory=f)
    out.start()
    out.change_device(2)
    assert [a[0] for a in f.args] == [1, 2]
    assert f.streams[0].events == ["start", "stop", "close"]
    assert buf.queued_frames == 10


def test_change_device_when_stopped_does_not_open() -> None:
    f = Factory()
    out = AudioOutput(JitterBuffer(2, 0), 48000, device=1, factory=f)
    out.change_device(5)
    assert out.device == 5
    assert f.streams == []
