"""開始から停止までの流れ（06 の 1章の app・2.2・3.1）。

画面の操作（開始・停止・もう一度・Windows に戻す・閉じる）を受け、core の StateMachine に
出来事を渡しながら、下の部品（切り替え係・受け取り・音の流れ）を順に動かす。
状態が変わるたびに listener へ知らせる（画面はそれを表示するだけ）。

Bluetooth の部品は asyncio で動くので、この Session も asyncio の流れの中で動かす。
画面とは別のスレッドで動かす仕組みは SessionThread。
"""

import asyncio
import contextlib
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Protocol

from bt_game_audio_receiver.app.pipeline import AudioPipeline
from bt_game_audio_receiver.core.failures import Failure
from bt_game_audio_receiver.core.state import Event, State, StateMachine
from bt_game_audio_receiver.platform.bluetooth.receiver import ReceiverEvents
from bt_game_audio_receiver.platform.driver.client import DriverError


class Switcher(Protocol):
    @property
    def started(self) -> bool: ...

    def start(self) -> None: ...

    def switch(self) -> float: ...

    def revert(self) -> float: ...

    def close(self) -> None: ...


class Record(Protocol):
    def mark(self) -> None: ...

    def clear(self) -> None: ...

    def exists(self) -> bool: ...


class Receiver(Protocol):
    async def run(self) -> None: ...

    def stop(self) -> None: ...


@dataclass(frozen=True)
class Snapshot:
    """画面に出すための、いまの様子。"""

    state: State
    failure: Failure | None
    peer_name: str
    driver_switched: bool = (
        False  # 失敗のとき、ドライバーが切り替わったままか（「Windows に戻す」を出すか）
    )


ReceiverFactory = Callable[[ReceiverEvents], Receiver]
Listener = Callable[[Snapshot], None]

_RUNNING = {State.WAITING, State.CONNECTING, State.PLAYING}


class Session:
    def __init__(
        self,
        switcher: Switcher,
        record: Record,
        prepare_firmware: Callable[[], object],
        receiver_factory: ReceiverFactory,
        pipeline: AudioPipeline,
        listener: Listener,
    ) -> None:
        self.machine = StateMachine()
        self._switcher = switcher
        self._record = record
        self._prepare_firmware = prepare_firmware
        self._receiver_factory = receiver_factory
        self.pipeline = pipeline
        self._listener = listener
        self.peer_name = ""
        self._receiver: Receiver | None = None
        self._receiver_task: asyncio.Task[None] | None = None

    # --- 画面の操作 ---

    async def start(self) -> None:
        """「開始」：切り替えてから待ち受ける。"""
        if self._event(Event.START):
            await self._switch_then_open()

    async def stop(self) -> None:
        """「停止」：待ち受けを止めて、Windows に戻す（F-CN-04）。"""
        if self._event(Event.STOP):
            await self._close_receiver()
            await self._revert()

    async def retry(self) -> None:
        """「もう一度」：失敗した段階ごとのやり直し先から（06 の 2.2）。"""
        if not self._event(Event.RETRY):
            return
        if self.machine.state is State.SWITCHING:
            await self._switch_then_open()
        elif self.machine.state is State.STARTING:
            await self._close_receiver()
            await self._open_receiver()
        elif self.machine.state is State.REVERTING:
            await self._revert()

    async def revert_request(self) -> None:
        """「Windows に戻す」。"""
        if self._event(Event.REVERT_REQUEST):
            await self._close_receiver()
            await self._revert()

    async def close(self) -> None:
        """窓を閉じる：戻してから終わる。切り替え中なら、切り替えの後で戻す（BR-02）。"""
        if self._event(Event.CLOSE) and self.machine.state is State.REVERTING:
            await self._close_receiver()
            await self._revert()
        if self.machine.state is not State.SWITCHING:
            self._switcher.close()

    async def change_output(self, device: int | None) -> None:
        """出し先を替える（F-AU-03）。接続とため込みはそのまま。音の流れと同じスレッドで行う。"""
        try:
            self.pipeline.change_device(device)
        except Exception:  # noqa: BLE001  新しい出し先を開けない
            self.pipeline.reset()
            if self.machine.state is State.PLAYING:
                self._fail(Failure.NO_OUTPUT)

    async def recover(self) -> None:
        """起動したとき：「切り替えたまま」の記録があれば、先に戻す（BR-02・NF-RL-01）。"""
        if not self._record.exists():
            return
        try:
            await self._ensure_switcher()
            await asyncio.to_thread(self._switcher.revert)
            self._record.clear()
        except DriverError as e:
            self._fail(e.failure if e.failure is Failure.NO_PERMISSION else Failure.REVERT_FAILED)
        except Exception:  # noqa: BLE001  記録を消せないなど想定外。状態を固まらせない
            self._fail(Failure.REVERT_FAILED)

    # --- 受け取りの部品からの知らせ（ReceiverEvents） ---

    def on_ready(self) -> None:
        self._event(Event.INIT_OK)

    def on_connected(self, peer_name: str) -> None:
        self.peer_name = peer_name
        self._event(Event.PEER_CONNECTED)

    def on_peer_name(self, peer_name: str) -> None:
        """名前が後から届いた（F-ST-04）。状態は変えず、画面の表示だけ更新する。"""
        if self.machine.state in (State.CONNECTING, State.PLAYING):
            self.peer_name = peer_name
            self._notify()

    def on_stream_opened(self) -> None:
        self._event(Event.STREAM_OPENED)

    def on_media(self, payload: bytes) -> None:
        if self.machine.state is not State.PLAYING:
            return
        try:
            self.pipeline.on_media(payload)
        except Exception:  # noqa: BLE001  出力機器が使えない・音が壊れているなど
            # Bumble の受信の流れへ例外を返さず、画面に失敗を出す
            self.pipeline.reset()
            self._fail(Failure.NO_OUTPUT)

    def on_disconnected(self) -> None:
        self.pipeline.reset()
        self.peer_name = ""
        self._event(Event.PEER_DISCONNECTED)

    # --- 中の流れ ---

    def _event(self, event: Event) -> bool:
        changed = self.machine.handle(event)
        if changed:
            self._notify()
        return changed

    def _fail(self, failure: Failure) -> None:
        self.machine.fail(failure)
        self._notify()

    def _notify(self) -> None:
        m = self.machine
        self._listener(Snapshot(m.state, m.failure, self.peer_name, m.driver_switched))

    async def _ensure_switcher(self) -> None:
        if not self._switcher.started:
            # 管理者の確認の画面が出る。押すまで戻らないので、別のスレッドで待つ
            await asyncio.to_thread(self._switcher.start)

    async def _switch_then_open(self) -> None:
        try:
            await self._ensure_switcher()
            # 切り替えの途中で落ちても次の起動で戻せるよう、先に記録を書く
            self._record.mark()
            await asyncio.to_thread(self._switcher.switch)
        except DriverError as e:
            self._fail(e.failure)
            return
        except Exception:  # noqa: BLE001  記録を書けないなど想定外。状態を固まらせない
            self._fail(Failure.SWITCH_FAILED)
            return
        self._event(Event.SWITCH_OK)
        if self.machine.state is State.REVERTING:  # 切り替え中に窓が閉じられた
            await self._revert()
            self._switcher.close()
            return
        await self._open_receiver()

    async def _open_receiver(self) -> None:
        try:
            await asyncio.to_thread(self._prepare_firmware)
        except Exception:  # noqa: BLE001  見つからない（FirmwareNotFoundError）・写せないなど
            self._fail(Failure.NO_FIRMWARE)
            return
        try:
            receiver = self._receiver_factory(self)
        except Exception:  # noqa: BLE001  部品の設定を作れないなど想定外。状態を固まらせない
            self._fail(Failure.NO_DEVICE)
            return
        self._receiver = receiver
        self._receiver_task = asyncio.create_task(self._run_receiver(receiver))

    async def _run_receiver(self, receiver: Receiver) -> None:
        try:
            await receiver.run()
        except Exception:  # noqa: BLE001  部品を開けない・途中で抜けたなど。どれも「部品が見つからない」として知らせる
            if self.machine.state in _RUNNING or self.machine.state is State.STARTING:
                self.pipeline.reset()
                self._fail(Failure.NO_DEVICE)

    async def _close_receiver(self) -> None:
        self.pipeline.reset()
        if self._receiver is not None:
            self._receiver.stop()
        if self._receiver_task is not None:
            with contextlib.suppress(Exception):
                await self._receiver_task
        self._receiver = None
        self._receiver_task = None

    async def _revert(self) -> None:
        try:
            await asyncio.to_thread(self._switcher.revert)
            self._record.clear()
        except Exception:  # noqa: BLE001  DriverError も、記録を消せないなど想定外も、戻せないとして扱う
            self._fail(Failure.REVERT_FAILED)
            return
        self._event(Event.REVERT_OK)


class SessionThread:
    """Session を動かす asyncio の流れを、画面とは別のスレッドで回す。

    画面（Qt）は自分のスレッドで動き続ける必要があるため、Bluetooth の処理を同じスレッドで
    待つと窓が固まる。画面からは submit() で頼み、結果は listener で受ける。
    """

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self._thread.start()

    def submit(self, coro: Coroutine[object, object, None]) -> Future[None]:
        """別のスレッドで動かすよう頼む。終わりを待ちたいときは返り値の result() を使う。"""
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def shutdown(self, timeout: float = 10.0) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout)
