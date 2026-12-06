"""音を送る機器を見張り、見つけたらすぐに音の受け取りを有効にする（方式1）。

Windows は、アプリが機器を名指しして AudioPlaybackConnection を開始しているときだけ、
その機器からの音の通り道（AVDTP）を受け付ける。Switch 2 はペアリングの直後に
音の通り道を開こうとし、Windows は 15 秒保留した後に断る。
そこで、新しい機器が見つかったらすぐに開始し、保留の間に間に合わせる。

参照：docs/05_investigation-report.md 6.1・7.1
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from winrt.windows.devices.enumeration import DeviceInformation
from winrt.windows.media.audio import (
    AudioPlaybackConnection,
    AudioPlaybackConnectionState,
)


@dataclass(frozen=True)
class ReceiverEvent:
    """見張りの処理から画面へ渡す出来事。kind で種類を表す。"""

    kind: str  # added / enabled / open_result / state / error / removed / log
    device_id: str = ""
    name: str = ""
    value: str = ""
    at_ms: float = 0.0


EventSink = Callable[[ReceiverEvent], None]


def _now_ms() -> float:
    return time.perf_counter() * 1000


class AudioReceiverService:
    """WinRT の処理を、専用のスレッドの asyncio のループで動かす。

    画面（Qt）のスレッドを止めないため、別のスレッドで動かす。
    出来事は sink に渡す。sink はどのスレッドから呼ばれてもよい作りにすること。
    """

    def __init__(self, sink: EventSink) -> None:
        self._sink = sink
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._watcher: Any = None
        # 接続の部品は、参照を持ち続けないと Windows 側で閉じられる
        self._connections: dict[str, Any] = {}
        # 実行中の処理の参照。持っていないと途中で片付けられることがある
        self._tasks: set[asyncio.Task[None]] = set()

    # --- 開始・停止（画面のスレッドから呼ぶ） ---

    def start(self) -> None:
        if self._thread is not None:
            return
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        asyncio.run_coroutine_threadsafe(self._start_watcher(), self._loop)

    def stop(self) -> None:
        if self._loop is None:
            return
        future = asyncio.run_coroutine_threadsafe(self._stop_all(), self._loop)
        future.result(timeout=5)
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._loop = None
        self._thread = None

    def reconnect(self, device_id: str) -> None:
        """画面の操作で、PC 側から音の通り道を開き直す。"""
        if self._loop is not None:
            asyncio.run_coroutine_threadsafe(self._open(device_id), self._loop)

    # --- ここから下は見張りのスレッドで動く ---

    def _emit(self, kind: str, device_id: str = "", name: str = "", value: str = "") -> None:
        self._sink(ReceiverEvent(kind, device_id, name, value, _now_ms()))

    async def _start_watcher(self) -> None:
        selector = AudioPlaybackConnection.get_device_selector()
        watcher = DeviceInformation.create_watcher_aqs_filter(selector)
        loop = asyncio.get_running_loop()

        # WinRT の出来事は別のスレッドから届くので、ループに渡し直す
        def on_added(_sender: Any, info: Any) -> None:
            loop.call_soon_threadsafe(self._handle_added, info.id, info.name)

        def on_removed(_sender: Any, update: Any) -> None:
            loop.call_soon_threadsafe(self._handle_removed, update.id)

        def on_completed(_sender: Any, _args: Any) -> None:
            loop.call_soon_threadsafe(
                self._emit, "log", "", "", "登録済みの機器の確認が終わりました"
            )

        watcher.add_added(on_added)
        watcher.add_removed(on_removed)
        watcher.add_enumeration_completed(on_completed)
        watcher.start()
        self._watcher = watcher
        self._emit("log", value="音を送る機器の見張りを始めました")

    def _handle_added(self, device_id: str, name: str) -> None:
        # 見つけた時刻を先に記録する（15 秒に間に合ったかを測るため）
        self._emit("added", device_id, name)
        task = asyncio.ensure_future(self._enable(device_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _handle_removed(self, device_id: str) -> None:
        connection = self._connections.pop(device_id, None)
        if connection is not None:
            connection.close()
        self._emit("removed", device_id)

    async def _enable(self, device_id: str) -> None:
        if device_id in self._connections:
            return
        try:
            connection = AudioPlaybackConnection.try_create_from_id(device_id)
            if connection is None:
                self._emit("error", device_id, value="受け取りの部品を作れませんでした")
                return
            loop = asyncio.get_running_loop()

            def on_state(sender: Any, _args: Any) -> None:
                opened = sender.state == AudioPlaybackConnectionState.OPENED
                loop.call_soon_threadsafe(self._emit, "state", device_id, "", str(opened))

            connection.add_state_changed(on_state)
            self._connections[device_id] = connection
            # StartAsync：この機器からの音の受け取りを有効にする（ここが 15 秒に間に合うかの要）
            await connection.start_async()
            self._emit("enabled", device_id)
        except OSError as error:
            self._emit("error", device_id, value=f"有効にできませんでした：{error}")
            return
        await self._open(device_id)

    async def _open(self, device_id: str) -> None:
        connection = self._connections.get(device_id)
        if connection is None:
            return
        try:
            # OpenAsync：音の通り道を開く。相手が来ていなければ時間切れになる
            result = await connection.open_async()
            self._emit("open_result", device_id, value=result.status.name)
        except OSError as error:
            self._emit("error", device_id, value=f"開けませんでした：{error}")

    async def _stop_all(self) -> None:
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None
        for connection in self._connections.values():
            connection.close()
        self._connections.clear()
