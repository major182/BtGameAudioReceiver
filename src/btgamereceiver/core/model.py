"""受信の状態の判断（Bluetooth・画面に依存しない部分）。

Windows の機能（WinRT）から届いた出来事を受け取り、機器ごとの状態と、
画面に出す全体の状態を決める。外の機能に依存しないので、単体テストで確かめられる。

参照：docs/05_investigation-report.md 7.1（対策の方針）
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum


class DeviceStatus(Enum):
    """機器ごとの状態。"""

    DETECTED = "detected"  # 音を送れる機器として見つかった
    ENABLING = "enabling"  # 音の受け取りを有効にしている（StartAsync の途中）
    READY = "ready"  # 受け取りを有効にした。相手からの接続を待っている
    STREAMING = "streaming"  # 音の通り道が開いた（受信中）
    FAILED = "failed"  # 有効にできなかった・開けなかった
    GONE = "gone"  # 一覧から消えた（登録の削除など）


class OverallStatus(Enum):
    """画面の一番上に出す全体の状態。"""

    STOPPED = "stopped"
    WAITING = "waiting"
    READY = "ready"
    STREAMING = "streaming"


# 画面に出す言葉。状態と言葉の対応をここに集め、画面の部品に業務の判断を持ち込まない
DEVICE_STATUS_LABEL: dict[DeviceStatus, str] = {
    DeviceStatus.DETECTED: "検出",
    DeviceStatus.ENABLING: "準備中",
    DeviceStatus.READY: "待機中",
    DeviceStatus.STREAMING: "受信中",
    DeviceStatus.FAILED: "失敗",
    DeviceStatus.GONE: "切断",
}

OVERALL_TEXT: dict[OverallStatus, tuple[str, str]] = {
    OverallStatus.STOPPED: ("停止中", "受信を開始してください"),
    OverallStatus.WAITING: (
        "ペアリング待ち",
        "ゲーム機の Bluetooth オーディオの画面からこの PC を選んでください",
    ),
    OverallStatus.READY: ("接続待ち", "ゲーム機からの音の接続を待っています"),
    OverallStatus.STREAMING: ("受信中", "ゲーム機の音を PC で再生しています"),
}

# Windows の AudioPlaybackConnectionOpenResultStatus の名前と、画面に出す説明
OPEN_RESULT_TEXT: dict[str, str] = {
    "SUCCESS": "音の通り道を開きました",
    "REQUEST_TIMED_OUT": "相手が応答しませんでした（ゲーム機の画面からつないでください）",
    "DENIED_BY_SYSTEM": "Windows に断られました",
    "UNKNOWN_FAILURE": "原因の分からない失敗です",
}

# Windows が保留の接続を断るまでの時間（調査報告書 5章：保留から 15 秒で拒否）
PENDING_LIMIT_MS = 15_000


@dataclass
class DeviceEntry:
    """1台の機器の情報。"""

    device_id: str
    name: str
    status: DeviceStatus
    detected_at_ms: float
    enabled_at_ms: float | None = None
    message: str = ""

    @property
    def status_label(self) -> str:
        return DEVICE_STATUS_LABEL[self.status]

    @property
    def enable_elapsed_ms(self) -> float | None:
        """見つけてから受け取りを有効にするまでの時間。15 秒に収まるかの確認に使う。"""
        if self.enabled_at_ms is None:
            return None
        return self.enabled_at_ms - self.detected_at_ms

    @property
    def enabled_in_time(self) -> bool | None:
        elapsed = self.enable_elapsed_ms
        if elapsed is None:
            return None
        return elapsed < PENDING_LIMIT_MS


Listener = Callable[[], None]


@dataclass
class ReceiverModel:
    """機器の一覧と全体の状態を持つ。変わったら登録された関数を呼ぶ。"""

    running: bool = False
    devices: dict[str, DeviceEntry] = field(default_factory=dict)
    _listeners: list[Listener] = field(default_factory=list)

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def _notify(self) -> None:
        for listener in self._listeners:
            listener()

    # --- 全体 ---

    def set_running(self, running: bool) -> None:
        self.running = running
        if not running:
            self.devices.clear()
        self._notify()

    @property
    def overall(self) -> OverallStatus:
        if not self.running:
            return OverallStatus.STOPPED
        statuses = {d.status for d in self.devices.values()}
        if DeviceStatus.STREAMING in statuses:
            return OverallStatus.STREAMING
        if DeviceStatus.READY in statuses:
            return OverallStatus.READY
        return OverallStatus.WAITING

    @property
    def overall_text(self) -> tuple[str, str]:
        return OVERALL_TEXT[self.overall]

    def visible_devices(self) -> list[DeviceEntry]:
        """画面に出す機器。受信中を先に、次に見つけた順に並べる。"""
        live = [d for d in self.devices.values() if d.status is not DeviceStatus.GONE]
        return sorted(
            live, key=lambda d: (d.status is not DeviceStatus.STREAMING, d.detected_at_ms)
        )

    # --- 機器の出来事 ---

    def on_device_added(self, device_id: str, name: str, now_ms: float) -> bool:
        """機器が見つかった。受け取りを有効にすべきなら True を返す。

        同じ機器がすでに有効か途中なら、二重に有効にしない。
        """
        current = self.devices.get(device_id)
        if current is not None and current.status in (
            DeviceStatus.ENABLING,
            DeviceStatus.READY,
            DeviceStatus.STREAMING,
        ):
            return False
        self.devices[device_id] = DeviceEntry(
            device_id=device_id,
            name=name or "名前のない機器",
            status=DeviceStatus.ENABLING,
            detected_at_ms=now_ms,
        )
        self._notify()
        return True

    def on_enabled(self, device_id: str, now_ms: float) -> None:
        """受け取りを有効にした（StartAsync が終わった）。"""
        entry = self.devices.get(device_id)
        if entry is None:
            return
        entry.enabled_at_ms = now_ms
        if entry.status is not DeviceStatus.STREAMING:
            entry.status = DeviceStatus.READY
        elapsed = entry.enable_elapsed_ms
        entry.message = f"受け取りを有効にしました（{elapsed:.0f} ms）"
        self._notify()

    def on_open_result(self, device_id: str, result: str) -> None:
        """音の通り道を開く操作（OpenAsync）の結果。"""
        entry = self.devices.get(device_id)
        if entry is None:
            return
        entry.message = OPEN_RESULT_TEXT.get(result, f"不明な結果（{result}）")
        if result == "SUCCESS":
            entry.status = DeviceStatus.STREAMING
        elif result == "DENIED_BY_SYSTEM":
            entry.status = DeviceStatus.FAILED
        # 時間切れなどは、相手からの接続を待ち続ける（READY のまま）
        self._notify()

    def on_connection_state(self, device_id: str, opened: bool) -> None:
        """接続の状態が変わった（StateChanged）。"""
        entry = self.devices.get(device_id)
        if entry is None:
            return
        if opened:
            entry.status = DeviceStatus.STREAMING
            entry.message = "受信しています"
        elif entry.status is DeviceStatus.STREAMING:
            entry.status = DeviceStatus.READY
            entry.message = "接続が切れました。再接続を待っています"
        self._notify()

    def on_error(self, device_id: str, message: str) -> None:
        entry = self.devices.get(device_id)
        if entry is None:
            return
        entry.status = DeviceStatus.FAILED
        entry.message = message
        self._notify()

    def on_device_removed(self, device_id: str) -> None:
        entry = self.devices.get(device_id)
        if entry is None:
            return
        entry.status = DeviceStatus.GONE
        self._notify()
