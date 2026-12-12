"""開始から停止までの流れ（06 の 1章の app・2.2・3.1）。

画面の操作（開始・停止・もう一度・Windows に戻す・閉じる）を受け、core の StateMachine に
出来事を渡しながら、下の部品（切り替え係・受け取り・音の流れ）を順に動かす。
状態が変わるたびに listener へ知らせる（画面はそれを表示するだけ）。

Bluetooth の部品は asyncio で動くので、この Session も asyncio の流れの中で動かす。
画面とは別のスレッドで動かす仕組みは SessionThread。
"""

import asyncio
import contextlib
import logging
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Protocol

from bt_game_audio_receiver.app.pipeline import AudioPipeline, Relay
from bt_game_audio_receiver.core.failures import Failure, RelayNotice
from bt_game_audio_receiver.core.relay import SbcFormat
from bt_game_audio_receiver.core.state import Event, State, StateMachine
from bt_game_audio_receiver.platform.bluetooth.earphone import EarphoneNotAnswering
from bt_game_audio_receiver.platform.bluetooth.receiver import ReceiverEvents
from bt_game_audio_receiver.platform.driver.client import DriverError


class Switcher(Protocol):
    @property
    def started(self) -> bool: ...

    def start(self) -> None: ...

    def switch(self) -> float: ...

    def revert(self) -> float: ...

    def read_earphone_key(self, address: str) -> bytes: ...

    def close(self) -> None: ...


class Radio(Protocol):
    """Windows の Bluetooth のオン・オフ（3.1・#53）。"""

    async def is_on(self) -> bool | None: ...

    async def set_on(self, on: bool) -> bool: ...


class Record(Protocol):
    def mark(self) -> None: ...

    def clear(self) -> None: ...

    def exists(self) -> bool: ...


class Receiver(Protocol):
    async def run(self) -> None: ...

    def stop(self) -> None: ...

    async def connect_earphone(
        self, address: str, link_key: bytes, on_lost: Callable[[int], None]
    ) -> object: ...

    def forget_earphone(self, address: str) -> None: ...


class EarphoneRelay(Relay, Protocol):
    """イヤホンへの中継（本番は app.relay.EarphoneRelay）。閉じるとイヤホンとの接続も切る。"""

    async def close(self) -> None: ...


# (イヤホンとのつながり, 送る途中の失敗の知らせ先) → 中継
RelayFactory = Callable[[object, Callable[[Exception], None]], EarphoneRelay]
# 出し先の名前 → Bluetooth の機器ならアドレス（違えば None）
FindBluetoothOutput = Callable[[str], str | None]


@dataclass(frozen=True)
class Snapshot:
    """画面に出すための、いまの様子。"""

    state: State
    failure: Failure | None
    peer_name: str
    driver_switched: bool = (
        False  # 失敗のとき、ドライバーが切り替わったままか（「Windows に戻す」を出すか）
    )
    notice: RelayNotice | None = None  # 中継をやめて PC の出し先で鳴らしている理由（#59）


ReceiverFactory = Callable[[ReceiverEvents], Receiver]
Listener = Callable[[Snapshot], None]

_RUNNING = {State.WAITING, State.CONNECTING, State.PLAYING}

logger = logging.getLogger(__name__)


class Session:
    def __init__(
        self,
        switcher: Switcher,
        record: Record,
        prepare_firmware: Callable[[], object],
        receiver_factory: ReceiverFactory,
        pipeline: AudioPipeline,
        listener: Listener,
        radio: Radio | None = None,
        release_wait: float = 1.0,
        find_bt_output: FindBluetoothOutput | None = None,
        relay_factory: RelayFactory | None = None,
        refresh_outputs: Callable[[], None] | None = None,
        earphone_retry_limit: float = 20.0,
    ) -> None:
        self.machine = StateMachine()
        self._radio = radio
        # オフにした後、Windows がスピーカーなどを切り、音のエンジンが部品を手放すまでの待ち
        self._release_wait = release_wait
        # 開始の前の Bluetooth の状態。戻した後にこの状態へ戻す（None：戻すものがない）
        self._radio_before: bool | None = None
        self._find_bt_output = find_bt_output
        self._relay_factory = relay_factory
        self.output_name = ""  # 画面で選ばれている出し先の名前（中継の相手を探すのに使う）
        # 中継の相手（3.5・#58）。開始のときに決め、戻した後に消す
        self._earphone: str | None = None
        self._earphone_key: bytes | None = None
        self._earphone_task: asyncio.Task[None] | None = None
        self._relay: EarphoneRelay | None = None
        self._planned_name = ""  # 中継の予定を立てたときの出し先の名前
        # 出し先の一覧を読み直す。Bluetooth をオフにすると出し先が変わるので、中継をやめて
        # PC の出力を開く前に呼ぶ（古い一覧の既定は、消えたイヤホンを指していることがある）
        self._refresh_outputs = refresh_outputs
        # イヤホンが呼びかけに応えないとき、呼びかけ直す時間の上限（秒）。1回の呼びかけは約 5 秒
        self._earphone_retry_limit = earphone_retry_limit
        self.notice: RelayNotice | None = None
        self._switcher = switcher
        self._record = record
        self._prepare_firmware = prepare_firmware
        self._receiver_factory = receiver_factory
        self.pipeline = pipeline
        self._listener = listener
        self.peer_name = ""
        self._receiver: Receiver | None = None
        self._receiver_task: asyncio.Task[None] | None = None
        # 中継の後片付けのタスク。asyncio はタスクを弱い参照でしか持たないので、終わるまで
        # ここで持つ（持たないと途中で消え、イヤホンとの接続が残ることがある。#64 A-2）
        self._cleanup_tasks: set[asyncio.Task[None]] = set()

    # --- 画面の操作 ---

    async def start(self) -> None:
        """「開始」：切り替えてから待ち受ける。"""
        if self._event(Event.START):
            self._plan_relay()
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
            # 失敗の間に出し先を選び直したときだけ、中継の予定を立て直す。同じ出し先なら
            # 立て直さない（Bluetooth がもうオフで、出し先が消えていて調べ直せないことがある）
            if self.output_name != self._planned_name:
                self._plan_relay()
            await self._switch_then_open()
        elif self.machine.state is State.STARTING:
            await self._close_receiver()
            if self._earphone_key is not None:
                # 新しい受け口でつなぎ直すまで、中継を待つ（消えた出し先を PC の出力として
                # 開かない）。
                # 前の回のお知らせを消す：残っていると、つなぎ直しに失敗したとき中継をやめる
                # 処理が「もうやめている」と早く戻り、待つ印が外れず音が出ない（#64 A-1）
                self.notice = None
                self.pipeline.hold()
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
            # 切り替えに失敗して（係が戻して）終わったときも、Bluetooth を元に戻す
            if not self.machine.driver_switched:
                await self._restore_bluetooth()

    async def change_output(self, device: int | None) -> None:
        """出し先を替える（F-AU-03）。接続とため込みはそのまま。音の流れと同じスレッドで行う。"""
        try:
            self.pipeline.change_device(device)
        except Exception:  # noqa: BLE001  新しい出し先を開けない
            self.pipeline.reset()
            if self.machine.state is State.PLAYING:
                self._fail(Failure.NO_OUTPUT)

    async def set_volume(self, gain: float) -> None:
        """音量を変える（F-AU-05）。音の流れと同じスレッドで行う。止まっている間も覚えておく。"""
        self.pipeline.set_gain(gain)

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
        if self.machine.state is State.WAITING and self._earphone_key is not None:
            # 部品が使えるようになったらすぐ、ゲーム機を待つ間にイヤホンへつなぐ（時間を隠す）
            self._earphone_task = asyncio.ensure_future(self._connect_earphone())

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

    def on_stream_format(self, fmt: SbcFormat, max_bitpool: int) -> None:
        """ゲーム機と決めた形式（イヤホンへそのまま送れるかの判断に使う。3.5）。"""
        self.pipeline.set_source_format(fmt, max_bitpool)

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
        self._listener(Snapshot(m.state, m.failure, self.peer_name, m.driver_switched, self.notice))

    async def _ensure_switcher(self) -> None:
        if not self._switcher.started:
            # 管理者の確認の画面が出る。押すまで戻らないので、別のスレッドで待つ
            await asyncio.to_thread(self._switcher.start)

    async def _switch_then_open(self) -> None:
        try:
            await self._ensure_switcher()
            await self._read_earphone_key()
            await self._release_bluetooth()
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
        await self._close_relay()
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
        await self._restore_bluetooth()
        self._earphone = self._earphone_key = None
        self._event(Event.REVERT_OK)

    # --- イヤホンへの中継（3.5・#58） ---

    def _plan_relay(self) -> None:
        """開始のとき：出し先が Bluetooth の機器なら、その機器への中継を予定する。

        Bluetooth をオフにすると出し先は消えるので、オフにする前に調べる。
        前回の開始の値（相手・鍵・中継を待つ印）は、止め方や失敗の仕方によって残ることがあるので、
        毎回ここで初めの状態に戻す（別のイヤホンへ前回の鍵でつながない・
        PC の出力が無音にならない）。
        """
        self._earphone = self._earphone_key = None
        self.notice = None
        self._planned_name = self.output_name
        self.pipeline.release_hold(self.pipeline.device)
        if self._find_bt_output is None or self._relay_factory is None or not self.output_name:
            return
        try:
            self._earphone = self._find_bt_output(self.output_name)
        except Exception:  # noqa: BLE001  調べられなければ、PC の出力のまま
            logger.warning("出し先が Bluetooth の機器かを調べられませんでした", exc_info=True)
            self._earphone = None
        if self._earphone is not None:
            logger.info("出し先は Bluetooth の機器：開始と同時に中継へ切り替えます")
            self.pipeline.hold()

    async def _read_earphone_key(self) -> None:
        """切り替え係が起動したら、切り替えの前に鍵を読む（係とのやり取りは1本なので順に）。"""
        if self._earphone is None or self._earphone_key is not None:
            return
        try:
            self._earphone_key = await asyncio.to_thread(
                self._switcher.read_earphone_key, self._earphone
            )
        except Exception:  # noqa: BLE001  鍵がない・読めない（DriverError など）
            logger.warning("イヤホンの鍵を読めませんでした。PC の出力で鳴らします", exc_info=True)
            self._give_up_relay(RelayNotice.NO_KEY)

    async def _connect_earphone(self) -> None:
        address, key, receiver = self._earphone, self._earphone_key, self._receiver
        if address is None or key is None or receiver is None or self._relay_factory is None:
            return
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._earphone_retry_limit
        try:
            while True:
                try:
                    link = await receiver.connect_earphone(address, key, self._on_earphone_lost)
                    break
                except EarphoneNotAnswering:
                    # 切り替えの直後は、イヤホンが前のつながりの切れに気づかず応えないことがある
                    if loop.time() >= deadline:
                        raise
                    logger.info("イヤホンが応えません。呼びかけ直します")
                    await asyncio.sleep(0)  # 止める処理（取り消し）を受け付ける
        except Exception:  # noqa: BLE001  つながらない・受け口がない（EarphoneError など）
            logger.warning("イヤホンにつなげませんでした。PC の出力で鳴らします", exc_info=True)
            receiver.forget_earphone(address)
            self._give_up_relay(RelayNotice.CONNECT_FAILED)
            return
        self._relay = self._relay_factory(link, self._on_relay_error)
        self.pipeline.use_relay(self._relay)
        logger.info("出し先をイヤホンへの中継にしました")

    def _on_earphone_lost(self, reason: int) -> None:
        logger.warning("イヤホンが切れました（0x%02X）。PC の出力で鳴らします", reason)
        self._give_up_relay(RelayNotice.LOST)

    def _on_relay_error(self, error: Exception) -> None:
        logger.warning("イヤホンへ送れませんでした（%r）。PC の出力で鳴らします", error)
        self._give_up_relay(RelayNotice.SEND_FAILED)

    def _give_up_relay(self, notice: RelayNotice) -> None:
        """中継をやめて、既定の PC の出力で鳴らし、理由を画面に出す（失敗にしない。#59）。"""
        if self.notice is not None:
            # もうやめている。ただし、イヤホンをケースに入れると、先に音の通り道が閉じて
            # 「送れない」が来て、約 0.1 秒後に「切れた」が来る（実機）。本当の理由は「切れた」
            # なので、そのときだけ書き換える
            if notice is RelayNotice.LOST and self.notice is RelayNotice.SEND_FAILED:
                self.notice = notice
                self._notify()
            return
        relay, self._relay = self._relay, None
        self.pipeline.drop_relay()
        if self._refresh_outputs is not None:
            try:
                self._refresh_outputs()
            except Exception:  # noqa: BLE001  読み直せなくても、今の一覧で開いてみる
                logger.warning("出し先の一覧を読み直せませんでした", exc_info=True)
        self.pipeline.release_hold(None)
        self.notice = notice
        self._notify()
        if relay is not None:
            # 後で動く処理なので、相手のアドレスは今の値を渡す（止める処理と重なると消えているため）
            task = asyncio.ensure_future(self._finish_relay(relay, self._earphone))
            self._cleanup_tasks.add(task)
            task.add_done_callback(self._cleanup_tasks.discard)

    async def _finish_relay(self, relay: EarphoneRelay, address: str | None) -> None:
        with contextlib.suppress(Exception):
            await relay.close()
        if address is not None and self._receiver is not None:
            self._receiver.forget_earphone(address)

    async def _close_relay(self) -> None:
        """止めるとき：イヤホンとの接続を切ってから、部品を閉じる（3.5）。"""
        if self._earphone_task is not None:
            self._earphone_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._earphone_task
            self._earphone_task = None
        relay, self._relay = self._relay, None
        self.pipeline.drop_relay()
        # つながる前に止めたときも、中継を待つ印を残さない
        self.pipeline.release_hold(self.pipeline.device)
        if relay is not None:
            await self._finish_relay(relay, self._earphone)

    async def _release_bluetooth(self) -> None:
        """切り替える前：Windows の Bluetooth をオフにして、使っている機器を手放させる（#53）。

        Windows がスピーカーなどで Bluetooth を使ったまま切り替えると、音のエンジンが
        部品の取り外しを止め、WinUSB で部品を開けない。オフにできなくても先へ進む
        （そのときは、係が「Windows が使っている」と見分けて知らせる）。
        """
        if self._radio is None:
            return
        try:
            on = await self._radio.is_on()
            if self._radio_before is None:  # 「もう一度」では、最初の状態を覚えたままにする
                self._radio_before = on
            if on and await self._radio.set_on(False):
                await asyncio.sleep(self._release_wait)
        except Exception:  # noqa: BLE001  無線の API が使えない PC など。切り替えは続ける
            logger.warning("Bluetooth をオフにできませんでした", exc_info=True)

    async def _restore_bluetooth(self) -> None:
        """戻した後：開始の前の状態へ戻す。

        Windows に戻すと Bluetooth は自動でオンになるので、元がオフの人はオフに戻す。
        """
        before, self._radio_before = self._radio_before, None
        if self._radio is None or before is None:
            return
        try:
            if not await self._radio.set_on(before):
                logger.warning("Bluetooth を元の状態に戻せませんでした")
        except Exception:  # noqa: BLE001  戻せなくても、Windows の設定から直せる
            logger.warning("Bluetooth を元の状態に戻せませんでした", exc_info=True)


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
