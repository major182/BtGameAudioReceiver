"""出力機器へ音を流す（06 の 3.2・F-AU-02・03）。

sounddevice は自分のスレッドで、一定の間隔で「次の音をちょうだい」と呼びに来る（callback）。
そのたびに core のため込み（JitterBuffer）から取り出して渡す。
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from bt_game_audio_receiver.core.audio import FloatFrames, JitterBuffer


class Stream(Protocol):
    latency: float

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def close(self) -> None: ...


# 出力を作る関数：(機器の番号, サンプルの速さ, 左右の数, 呼び出し) → Stream。テストでは差し替える
StreamFactory = Callable[[int | None, int, int, Callable[..., None]], Stream]


@dataclass(frozen=True)
class OutputDevice:
    index: int
    name: str


def _sounddevice_stream(
    device: int | None, rate: int, channels: int, callback: Callable[..., None]
) -> Stream:  # pragma: no cover  実際の出力機器が要る
    import sounddevice as sd  # noqa: PLC0415

    stream: Stream = sd.OutputStream(
        samplerate=rate,
        channels=channels,
        dtype="float32",
        device=device,
        latency="low",  # 機器の側のため込みを小さくして、遅れを減らす
        callback=callback,
    )
    return stream


# 出力の仕組み。DirectSound は機器の側の遅れが約 22 ms と小さく、44.1 kHz の機器にも 48 kHz の音を
# 渡せる（Windows が変換する）。MME は約 91 ms。WASAPI は機器の速さと違う音を受け付けない
HOST_API = "Windows DirectSound"


def _host_api_index() -> int:  # pragma: no cover  実際の出力機器が要る
    import sounddevice as sd  # noqa: PLC0415

    for i, api in enumerate(sd.query_hostapis()):
        if api["name"] == HOST_API:
            return i
    raise OSError(f"{HOST_API} が見つかりません")


def list_output_devices() -> list[OutputDevice]:  # pragma: no cover  実際の出力機器が要る
    """出力機器の一覧（DirectSound の分だけ。同じ機器が仕組みの数だけ並ぶのを避けるため）。"""
    import sounddevice as sd  # noqa: PLC0415

    api = _host_api_index()
    return [
        OutputDevice(i, str(d["name"]))
        for i, d in enumerate(sd.query_devices())
        if d["max_output_channels"] > 0 and d["hostapi"] == api
    ]


def default_output_device() -> int:  # pragma: no cover  実際の出力機器が要る
    """DirectSound の既定の出力機器の番号。"""
    import sounddevice as sd  # noqa: PLC0415

    return int(sd.query_hostapis(_host_api_index())["default_output_device"])


class AudioOutput:
    """ため込みから音を取り出して、出力機器へ流す。"""

    def __init__(
        self,
        buffer: JitterBuffer,
        rate: int,
        device: int | None = None,
        factory: StreamFactory = _sounddevice_stream,
    ) -> None:
        self.buffer = buffer
        self.rate = rate
        self.device = device
        self._factory = factory
        self._stream: Stream | None = None

    @property
    def device_latency(self) -> float:
        """出力機器の側の遅れ（秒）。開いていなければ 0。"""
        return self._stream.latency if self._stream is not None else 0.0

    def _callback(self, outdata: FloatFrames, frames: int, _time: Any, _status: Any) -> None:
        self.buffer.pull(outdata)

    def start(self) -> None:
        if self._stream is not None:
            return
        stream = self._factory(self.device, self.rate, self.buffer.channels, self._callback)
        try:
            stream.start()
        except BaseException:
            # 開始に失敗したら閉じる。開いたまま残すと、次の start() が何もしなくなる
            stream.close()
            raise
        self._stream = stream

    def stop(self) -> None:
        if self._stream is None:
            return
        stream, self._stream = self._stream, None
        # 機器を抜いたときなどに stop() が失敗しても、閉じて「開いていない」状態にそろえる。
        # そうしないと次の start() が「開いている」と判断して何もしなくなる
        try:
            stream.stop()
        finally:
            stream.close()

    def change_device(self, device: int | None) -> None:
        """出し先を替える（F-AU-03）。出力だけを開き直し、ため込みと接続はそのまま。

        開き直しに失敗したときは、出力は閉じたまま、出し先は新しい値になる（例外は呼び出し元へ）。
        次の start() は新しい出し先で開く。
        """
        running = self._stream is not None
        self.stop()
        self.device = device
        if running:
            self.start()
