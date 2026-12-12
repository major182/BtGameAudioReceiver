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


@dataclass(frozen=True)
class DeviceInfo:
    """出力機器の情報（sounddevice の一覧から、使う分だけを取り出したもの）。"""

    index: int
    name: str
    host_api: str


# 出力の仕組み。WASAPI は機器の側の遅れが小さい（実機で 22 ms）が、機器の速さと違う音
# （48 kHz の機器に 44.1 kHz など）を受け付けない。そのときだけ、同じ名前の機器を DirectSound
# （120 ms。Windows が速さを変換する）で開く。MME は 91 ms と大きいので使わない
PRIMARY_API = "Windows WASAPI"
FALLBACK_API = "Windows DirectSound"

# 機器がその速さの音を受け付けるか：(機器の番号, 速さ) → 受け付けるか
Supports = Callable[[int, int], bool]


def pick_device(devices: list[DeviceInfo], wanted: int, rate: int, supports: Supports) -> int:
    """実際に開く機器の番号を決める。

    wanted（WASAPI の機器）が rate を受け付ければ、そのまま使う。受け付けなければ、
    同じ名前の DirectSound の機器を使う。どちらもだめなら OSError。
    """
    if supports(wanted, rate):
        return wanted
    name = next((d.name for d in devices if d.index == wanted), None)
    for d in devices:
        if d.host_api == FALLBACK_API and d.name == name and supports(d.index, rate):
            return d.index
    raise OSError(f"出力機器が {rate} Hz の音を受け付けません")


def _query_devices() -> list[DeviceInfo]:  # pragma: no cover  実際の出力機器が要る
    import sounddevice as sd  # noqa: PLC0415

    apis = [str(a["name"]) for a in sd.query_hostapis()]
    return [
        DeviceInfo(i, str(d["name"]), apis[int(d["hostapi"])])
        for i, d in enumerate(sd.query_devices())
        if d["max_output_channels"] > 0
    ]


def _supports(index: int, rate: int) -> bool:  # pragma: no cover  実際の出力機器が要る
    import sounddevice as sd  # noqa: PLC0415

    try:
        sd.check_output_settings(device=index, samplerate=rate, channels=2, dtype="float32")
    except sd.PortAudioError:
        return False
    return True


def _sounddevice_stream(
    device: int | None, rate: int, channels: int, callback: Callable[..., None]
) -> Stream:  # pragma: no cover  実際の出力機器が要る
    import sounddevice as sd  # noqa: PLC0415

    wanted = device if device is not None else default_output_device()
    stream: Stream = sd.OutputStream(
        samplerate=rate,
        channels=channels,
        dtype="float32",
        device=pick_device(_query_devices(), wanted, rate, _supports),
        latency="low",  # 機器の側のため込みを小さくして、遅れを減らす
        callback=callback,
    )
    return stream


def list_output_devices() -> list[OutputDevice]:  # pragma: no cover  実際の出力機器が要る
    """出し先の一覧（WASAPI の分だけ。同じ機器が仕組みの数だけ並ぶのを避けるため）。"""
    return [OutputDevice(d.index, d.name) for d in _query_devices() if d.host_api == PRIMARY_API]


def refresh_devices() -> None:  # pragma: no cover  実際の出力機器が要る
    """出し先の一覧を読み直す。

    PortAudio は起動したときの一覧と既定を覚えたままなので、作り直して読み直させる。
    開いている出力がないときに呼ぶ（中継をやめたとき。06 の 3.5・#59）。
    """
    import sounddevice as sd  # noqa: PLC0415

    sd._terminate()  # noqa: SLF001  sounddevice に公開の読み直しの方法がないため
    sd._initialize()  # noqa: SLF001


def default_output_device() -> int:  # pragma: no cover  実際の出力機器が要る
    """WASAPI の既定の出力機器の番号。"""
    import sounddevice as sd  # noqa: PLC0415

    for api in sd.query_hostapis():
        if api["name"] == PRIMARY_API:
            return int(api["default_output_device"])
    raise OSError(f"{PRIMARY_API} が見つかりません")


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
