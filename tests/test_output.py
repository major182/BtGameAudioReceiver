"""音の出力（06 の 3.2・F-AU-03）の単体テスト。sounddevice は偽物に差し替える。"""

from collections.abc import Callable

import numpy as np
import pytest

from bt_game_audio_receiver.core.audio import JitterBuffer
from bt_game_audio_receiver.platform.audio.output import AudioOutput, DeviceInfo, pick_device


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


class FailingStopStream(FakeStream):
    def stop(self) -> None:
        self.events.append("stop")
        raise OSError("機器が抜かれた")


def test_stop_failure_still_closes_and_allows_restart() -> None:
    """stop() が失敗しても閉じ、次の start() で開き直せる。"""
    streams: list[FakeStream] = []

    def factory(
        device: int | None, rate: int, channels: int, callback: Callable[..., None]
    ) -> FakeStream:
        s = (FailingStopStream if not streams else FakeStream)(device, callback)
        streams.append(s)
        return s

    out = AudioOutput(JitterBuffer(2, 0), 48000, factory=factory)
    out.start()
    with pytest.raises(OSError):
        out.stop()
    assert streams[0].events == ["start", "stop", "close"]
    out.start()
    assert len(streams) == 2


def test_change_device_failure_leaves_closed_with_new_device() -> None:
    calls: list[int | None] = []

    def factory(
        device: int | None, rate: int, channels: int, callback: Callable[..., None]
    ) -> FakeStream:
        calls.append(device)
        if device == 9:
            raise OSError("開けない")
        return FakeStream(device, callback)

    out = AudioOutput(JitterBuffer(2, 0), 48000, device=1, factory=factory)
    out.start()
    with pytest.raises(OSError):
        out.change_device(9)
    assert out.device == 9
    assert out.device_latency == 0.0  # 閉じたまま


class FailingStartStream(FakeStream):
    def start(self) -> None:
        self.events.append("start")
        raise OSError("機器が使用中")


def test_start_failure_closes_and_allows_retry() -> None:
    streams: list[FakeStream] = []

    def factory(
        device: int | None, rate: int, channels: int, callback: Callable[..., None]
    ) -> FakeStream:
        s = (FailingStartStream if not streams else FakeStream)(device, callback)
        streams.append(s)
        return s

    out = AudioOutput(JitterBuffer(2, 0), 48000, factory=factory)
    with pytest.raises(OSError):
        out.start()
    assert streams[0].events == ["start", "close"]
    assert out.device_latency == 0.0
    out.start()  # もう一度開ける
    assert len(streams) == 2


# --- pick_device（WASAPI を優先し、受け付けなければ同じ名前の DirectSound） ---

DEVICES = [
    DeviceInfo(13, "G435", "Windows DirectSound"),
    DeviceInfo(15, "G435", "Windows WASAPI"),
    DeviceInfo(12, "400-SP088", "Windows DirectSound"),
    DeviceInfo(14, "400-SP088", "Windows WASAPI"),
]


def supports_only(allowed: set[tuple[int, int]]) -> Callable[[int, int], bool]:
    return lambda index, rate: (index, rate) in allowed


def test_pick_wasapi_when_supported() -> None:
    assert pick_device(DEVICES, 15, 48000, supports_only({(15, 48000), (13, 48000)})) == 15


def test_pick_same_name_directsound_when_rate_rejected() -> None:
    """44.1 kHz を WASAPI が受け付けないとき、同じ名前の DirectSound に替える。

    別の機器（400-SP088）にはしない。
    """
    assert pick_device(DEVICES, 15, 44100, supports_only({(13, 44100), (12, 44100)})) == 13


def test_pick_fails_when_nothing_supports() -> None:
    with pytest.raises(OSError):
        pick_device(DEVICES, 15, 44100, supports_only({(12, 44100)}))


def test_pick_unknown_device_fails() -> None:
    with pytest.raises(OSError):
        pick_device(DEVICES, 99, 48000, supports_only(set()))
