"""開始から停止までの流れ（06 の 2.2・3.1）の単体テスト。下の部品はすべて偽物に差し替える。"""

import asyncio
from collections.abc import Callable, Coroutine

import pytest

from bt_game_audio_receiver.app.pipeline import AudioPipeline
from bt_game_audio_receiver.app.session import Session, SessionThread, Snapshot
from bt_game_audio_receiver.core.failures import Failure, RelayNotice
from bt_game_audio_receiver.core.state import Event, State
from bt_game_audio_receiver.platform.bluetooth.earphone import EarphoneNotAnswering
from bt_game_audio_receiver.platform.bluetooth.firmware import FirmwareNotFoundError
from bt_game_audio_receiver.platform.bluetooth.receiver import ReceiverEvents
from bt_game_audio_receiver.platform.driver.client import DriverError

from .test_pipeline import FakeDecoder, FakeOutput


class FakeSwitcher:
    def __init__(self) -> None:
        self.started = False
        self.calls: list[str] = []
        self.errors: dict[str, Failure] = {}  # 命令 → 起こす失敗（1回だけ）

    def _do(self, name: str) -> None:
        self.calls.append(name)
        failure = self.errors.pop(name, None)
        if failure is not None:
            raise DriverError(failure)

    def start(self) -> None:
        self._do("start")
        self.started = True

    def switch(self) -> float:
        self._do("switch")
        return 0.5

    def revert(self) -> float:
        self._do("revert")
        return 3.0

    def read_earphone_key(self, address: str) -> bytes:
        self._do("key")
        return KEY

    def close(self) -> None:
        self.calls.append("close")
        self.started = False


class FakeRecord:
    def __init__(self, exists: bool = False) -> None:
        self.present = exists

    def mark(self) -> None:
        self.present = True

    def clear(self) -> None:
        self.present = False

    def exists(self) -> bool:
        return self.present


KEY = bytes(range(16))  # テスト用の鍵（本物ではない）
EARPHONE = "11:22:33:44:55:66"  # テスト用のアドレス（本物ではない）


class FakeReceiver:
    def __init__(self, events: ReceiverEvents, error: Exception | None = None) -> None:
        self.events = events
        self.error = error
        self._stopped = asyncio.Event()
        self.calls: list[str] = []
        self.connect_error: Exception | None = None
        self.connect_failures: list[Exception] = []  # 先頭から1回ずつ失敗させる
        self.connect_gate = asyncio.Event()  # イヤホンへのつなぎを待たせる
        self.connect_gate.set()
        self.on_lost: Callable[[int], None] | None = None

    async def connect_earphone(
        self, address: str, link_key: bytes, on_lost: Callable[[int], None]
    ) -> object:
        self.calls.append(f"connect {address}")
        await self.connect_gate.wait()
        if self.connect_failures:
            raise self.connect_failures.pop(0)
        if self.connect_error is not None:
            raise self.connect_error
        self.on_lost = on_lost
        return "link"

    def forget_earphone(self, address: str) -> None:
        self.calls.append(f"forget {address}")

    async def run(self) -> None:
        await asyncio.sleep(0)
        if self.error is not None:
            raise self.error
        self.events.on_ready()
        await self._stopped.wait()

    def stop(self) -> None:
        self.calls.append("stop")
        self._stopped.set()


class FakeRelay:
    def __init__(self, link: object, on_error: Callable[[Exception], None]) -> None:
        self.link = link
        self.on_error = on_error
        self.closed = False
        self.media: list[bytes] = []

    def set_source_format(self, fmt: object, max_bitpool: int) -> None:
        pass

    def on_media(self, payload: bytes) -> None:
        self.media.append(payload)

    def set_gain(self, gain: float) -> None:
        self.gain = gain  # 送った順の記録には入れない（ほかのテストの期待を変えないため）

    def reset(self) -> None:
        pass

    @property
    def latency_ms(self) -> float | None:
        return None

    async def close(self) -> None:
        self.closed = True


class FakeRadio:
    """Windows の Bluetooth のオン・オフの偽物（#53）。"""

    def __init__(self, on: bool | None = True) -> None:
        self.on = on
        self.calls: list[str] = []
        self.read_error: Exception | None = None
        self.set_error: Exception | None = None
        self.set_result = True

    async def is_on(self) -> bool | None:
        self.calls.append("read")
        if self.read_error is not None:
            raise self.read_error
        return self.on

    async def set_on(self, on: bool) -> bool:
        self.calls.append("on" if on else "off")
        if self.set_error is not None:
            raise self.set_error
        if self.set_result:
            self.on = on
        return self.set_result


class Env:
    """Session と偽物の部品の組。"""

    def __init__(
        self,
        record_exists: bool = False,
        radio: FakeRadio | None = None,
        bt_outputs: dict[str, str] | None = None,
    ) -> None:
        self.radio = radio
        self.relays: list[FakeRelay] = []
        self.find_error: Exception | None = None
        self.refreshes = 0  # 出し先の一覧を読み直した回数
        self.refresh_error: Exception | None = None
        self.switcher = FakeSwitcher()
        self.record = FakeRecord(record_exists)
        self.firmware_error: Exception | None = None
        self.receiver_error: Exception | None = None
        self.receivers: list[FakeReceiver] = []
        self.snapshots: list[Snapshot] = []
        self.outputs: list[FakeOutput] = []

        def output_factory(buf: object, rate: int, device: int | None) -> FakeOutput:
            o = FakeOutput(buf, rate, device)  # type: ignore[arg-type]
            self.outputs.append(o)
            return o

        self.session = Session(
            switcher=self.switcher,
            record=self.record,
            prepare_firmware=self._firmware,
            receiver_factory=self._receiver,
            pipeline=AudioPipeline(FakeDecoder, output_factory),
            listener=self.snapshots.append,
            radio=radio,
            release_wait=0,
            find_bt_output=self._find if bt_outputs is not None else None,
            relay_factory=self._relay,
            refresh_outputs=self._refresh,
        )
        self.bt_outputs = bt_outputs or {}

    def _refresh(self) -> None:
        self.refreshes += 1
        if self.refresh_error is not None:
            raise self.refresh_error

    def _find(self, name: str) -> str | None:
        if self.find_error is not None:
            raise self.find_error
        return self.bt_outputs.get(name)

    def _relay(self, link: object, on_error: Callable[[Exception], None]) -> FakeRelay:
        r = FakeRelay(link, on_error)
        self.relays.append(r)
        return r

    def _firmware(self) -> None:
        if self.firmware_error is not None:
            raise self.firmware_error

    def _receiver(self, events: ReceiverEvents) -> FakeReceiver:
        r = FakeReceiver(events, self.receiver_error)
        self.receivers.append(r)
        return r

    @property
    def state(self) -> State:
        return self.session.machine.state

    @property
    def states(self) -> list[State]:
        return [s.state for s in self.snapshots]


async def settle() -> None:
    """受け取りの部品のタスクを1回まわす。"""
    for _ in range(3):
        await asyncio.sleep(0)


def run(coro_fn: Callable[[], Coroutine[object, object, None]]) -> None:
    asyncio.run(coro_fn())


def test_full_flow_start_play_disconnect_stop() -> None:
    env = Env()

    async def flow() -> None:
        s = env.session
        await s.start()
        await settle()
        assert env.state is State.WAITING
        assert env.record.present  # 切り替えたままの記録
        s.on_media(b"ab")  # 再生中でない音は流さない
        assert env.outputs == []
        s.on_connected("Nintendo Switch 2")
        s.on_stream_opened()
        s.on_media(b"abcd")
        assert env.outputs[0].events == ["start"]
        assert env.snapshots[-1].peer_name == "Nintendo Switch 2"
        s.on_disconnected()  # ゲーム機が切れたら待機中へ（F-CN-05）
        assert env.state is State.WAITING
        assert env.outputs[0].events == ["start", "stop"]
        await s.stop()

    run(flow)
    assert env.states == [
        State.SWITCHING,
        State.STARTING,
        State.WAITING,
        State.CONNECTING,
        State.PLAYING,
        State.WAITING,
        State.REVERTING,
        State.STOPPED,
    ]
    assert env.switcher.calls == ["start", "switch", "revert"]
    assert not env.record.present
    assert env.receivers[0]._stopped.is_set()


def test_start_twice_is_ignored() -> None:
    env = Env()

    async def flow() -> None:
        await env.session.start()
        await env.session.start()
        await env.session.stop()

    run(flow)
    assert env.switcher.calls.count("switch") == 1


@pytest.mark.parametrize(
    ("command", "failure"),
    [
        ("start", Failure.NO_PERMISSION),  # 管理者の確認で「いいえ」
        ("switch", Failure.SWITCH_FAILED),
    ],
)
def test_switch_failures_then_retry(command: str, failure: Failure) -> None:
    env = Env()
    env.switcher.errors[command] = failure

    async def flow() -> None:
        await env.session.start()
        assert env.state is State.FAILED
        assert env.session.machine.failure is failure
        await env.session.retry()  # やり直し先は切り替え中
        await settle()
        # mypy は直前の assert で状態を FAILED に決め打ちするため、Session から読み直して比べる
        assert env.session.machine.state is State.WAITING
        await env.session.stop()

    run(flow)


def test_firmware_missing_then_retry_reopens() -> None:
    env = Env()
    env.firmware_error = FirmwareNotFoundError()

    async def flow() -> None:
        await env.session.start()
        assert env.session.machine.failure is Failure.NO_FIRMWARE
        env.firmware_error = None
        await env.session.retry()  # 起動中からやり直す（切り替え直さない）
        await settle()
        assert env.state is State.WAITING
        await env.session.stop()

    run(flow)
    assert env.switcher.calls.count("switch") == 1


def test_receiver_failure_then_revert_request() -> None:
    env = Env()
    env.receiver_error = OSError("部品を開けない")

    async def flow() -> None:
        await env.session.start()
        await settle()
        assert env.session.machine.failure is Failure.NO_DEVICE
        await env.session.revert_request()  # 「Windows に戻す」

    run(flow)
    assert env.state is State.STOPPED
    assert env.switcher.calls[-1] == "revert"
    assert not env.record.present


def test_receiver_failure_while_playing_resets_audio() -> None:
    """再生中に部品が抜けたら、出力を閉じて失敗にする。"""
    env = Env()

    async def flow() -> None:
        await env.session.start()
        await settle()
        env.session.on_connected("x")
        env.session.on_stream_opened()
        env.session.on_media(b"ab")
        env.receivers[0].error = OSError("抜けた")
        await env.session._run_receiver(env.receivers[0])  # 部品が抜けて run() が失敗した
        assert env.session.machine.failure is Failure.NO_DEVICE
        await env.session.revert_request()

    run(flow)
    assert env.outputs[0].events == ["start", "stop"]
    assert env.state is State.STOPPED


def test_revert_failure_then_retry() -> None:
    env = Env()

    async def flow() -> None:
        await env.session.start()
        await settle()
        env.switcher.errors["revert"] = Failure.REVERT_FAILED
        await env.session.stop()
        assert env.session.machine.failure is Failure.REVERT_FAILED
        assert env.record.present  # 戻せていないので記録は残す
        await env.session.retry()  # 戻し中からやり直す

    run(flow)
    assert env.state is State.STOPPED
    assert not env.record.present


def test_close_while_running_reverts_and_closes_switcher() -> None:
    env = Env()

    async def flow() -> None:
        await env.session.start()
        await settle()
        await env.session.close()

    run(flow)
    assert env.state is State.STOPPED
    assert env.switcher.calls[-2:] == ["revert", "close"]


def test_close_during_switch_reverts_after_switch() -> None:
    """切り替え中に窓を閉じたら、切り替えが終わってから戻す（BR-02）。"""
    env = Env()

    async def flow() -> None:
        s = env.session
        original = env.switcher.switch

        def switch_and_close() -> float:
            result = original()
            # 切り替えの途中で、画面のスレッドから「閉じる」が届いたことにする
            s.machine.handle(Event.CLOSE)
            return result

        env.switcher.switch = switch_and_close  # type: ignore[method-assign]
        await s.start()

    run(flow)
    assert env.state is State.STOPPED
    assert env.receivers == []  # 待ち受けは始めない
    assert env.switcher.calls == ["start", "switch", "revert", "close"]


def test_close_when_stopped_only_closes_switcher() -> None:
    env = Env()
    run(env.session.close)
    assert env.switcher.calls == ["close"]


@pytest.mark.parametrize("exists", [True, False])
def test_recover_reverts_only_when_record_exists(exists: bool) -> None:
    env = Env(record_exists=exists)
    run(env.session.recover)
    assert env.switcher.calls == (["start", "revert"] if exists else [])
    assert not env.record.present


@pytest.mark.parametrize(
    ("command", "failure", "expected"),
    [
        ("start", Failure.NO_PERMISSION, Failure.NO_PERMISSION),
        ("revert", Failure.REVERT_FAILED, Failure.REVERT_FAILED),
        ("revert", Failure.SWITCH_FAILED, Failure.REVERT_FAILED),
    ],
)
def test_recover_failure(command: str, failure: Failure, expected: Failure) -> None:
    env = Env(record_exists=True)
    env.switcher.errors[command] = failure
    run(env.session.recover)
    assert env.session.machine.failure is expected
    assert env.record.present
    assert env.session.machine.driver_switched  # 「Windows に戻す」を押せる


def test_meaningless_commands_are_ignored() -> None:
    env = Env()

    async def flow() -> None:
        await env.session.stop()
        await env.session.retry()
        await env.session.revert_request()

    run(flow)
    assert env.switcher.calls == []
    assert env.snapshots == []


def test_session_thread_runs_coroutines() -> None:
    thread = SessionThread()
    try:
        result: list[str] = []

        async def job() -> None:
            result.append("done")

        thread.submit(job()).result(5)
        assert result == ["done"]
    finally:
        thread.shutdown()


def test_output_failure_on_first_media_becomes_failure() -> None:
    """最初の音で出力機器を開けなければ、受信の流れへ例外を返さず失敗にする。"""
    env = Env()

    def broken(buf: object, rate: int, device: int | None) -> FakeOutput:
        raise OSError("出力機器が使えない")

    env.session.pipeline = AudioPipeline(FakeDecoder, broken)

    async def flow() -> None:
        await env.session.start()
        await settle()
        env.session.on_connected("x")
        env.session.on_stream_opened()
        env.session.on_media(b"ab")  # 例外が出ない
        assert env.session.machine.failure is Failure.NO_OUTPUT
        await env.session.revert_request()

    run(flow)
    assert env.state is State.STOPPED


def test_unexpected_error_while_switching_becomes_failure() -> None:
    env = Env()

    def broken_mark() -> None:
        raise PermissionError("記録を書けない")

    env.record.mark = broken_mark  # type: ignore[method-assign]
    run(env.session.start)
    assert env.session.machine.failure is Failure.SWITCH_FAILED


@pytest.mark.parametrize(
    ("where", "failure"),
    [("firmware", Failure.NO_FIRMWARE), ("receiver", Failure.NO_DEVICE)],
)
def test_unexpected_error_while_starting_becomes_failure(where: str, failure: Failure) -> None:
    env = Env()
    if where == "firmware":
        env.firmware_error = PermissionError("書けない")
    else:

        def broken(events: ReceiverEvents) -> FakeReceiver:
            raise ValueError("設定を作れない")

        env.session._receiver_factory = broken

    async def flow() -> None:
        await env.session.start()
        assert env.session.machine.failure is failure
        await env.session.revert_request()

    run(flow)
    assert env.state is State.STOPPED


def test_record_clear_failure_while_reverting_becomes_failure() -> None:
    """戻した後に記録を消せなくても、戻し中のまま固まらない。"""
    env = Env()

    def broken_clear() -> None:
        raise PermissionError("消せない")

    async def flow() -> None:
        await env.session.start()
        await settle()
        env.record.clear = broken_clear  # type: ignore[method-assign]
        await env.session.stop()

    run(flow)
    assert env.session.machine.failure is Failure.REVERT_FAILED


def test_recover_unexpected_error_becomes_failure() -> None:
    env = Env(record_exists=True)

    def broken_clear() -> None:
        raise PermissionError("消せない")

    env.record.clear = broken_clear  # type: ignore[method-assign]
    run(env.session.recover)
    assert env.session.machine.failure is Failure.REVERT_FAILED


def test_peer_name_arrives_later() -> None:
    """名前は後から届く。接続中・再生中だけ表示を更新し、状態は変えない。"""
    env = Env()

    async def flow() -> None:
        await env.session.start()
        await settle()
        env.session.on_peer_name("早すぎる")  # 待機中は無視
        assert env.session.peer_name == ""
        env.session.on_connected("")
        env.session.on_peer_name("Nintendo Switch 2")
        await env.session.stop()

    run(flow)
    named = [s for s in env.snapshots if s.peer_name == "Nintendo Switch 2"]
    assert named[0].state is State.CONNECTING


def test_change_output_and_failure() -> None:
    env = Env()

    async def flow() -> None:
        await env.session.change_output(5)  # 鳴っていないときは覚えるだけ
        assert env.session.pipeline.device == 5
        await env.session.start()
        await settle()
        env.session.on_connected("x")
        env.session.on_stream_opened()
        env.session.on_media(b"ab")
        await env.session.change_output(6)
        assert env.outputs[0].device == 6

        def broken(device: int | None) -> None:
            raise OSError("開けない")

        env.outputs[0].change_device = broken  # type: ignore[method-assign]
        await env.session.change_output(7)
        assert env.session.machine.failure is Failure.NO_OUTPUT
        await env.session.revert_request()

    run(flow)


def test_change_output_failure_when_not_playing_is_quiet() -> None:
    env = Env()

    def broken(device: int | None) -> None:
        raise OSError("開けない")

    env.session.pipeline.change_device = broken  # type: ignore[method-assign]
    run(lambda: env.session.change_output(1))
    assert env.snapshots == []


def test_snapshot_tells_driver_switched() -> None:
    env = Env()
    env.switcher.errors["switch"] = Failure.SWITCH_FAILED
    run(env.session.start)
    assert env.snapshots[-1].driver_switched is False  # 切り替える前の失敗


# --- Windows の Bluetooth を手放させる（06 の 3.1・#53） ---


async def start_and_stop(env: Env) -> None:
    await env.session.start()
    await settle()
    await env.session.stop()


def test_radio_turned_off_before_switch_and_back_on_after_revert() -> None:
    """オンだった：切り替える前にオフにし、戻した後にオンへ戻す。"""
    env = Env(radio=FakeRadio(on=True))
    order: list[str] = []
    env.switcher.calls = order
    radio = env.radio
    assert radio is not None
    radio.calls = order
    run(lambda: start_and_stop(env))
    assert order == ["start", "read", "off", "switch", "revert", "on"]
    assert env.state is State.STOPPED


def test_radio_kept_off_when_it_was_off() -> None:
    """元からオフ：オフにはせず、戻した後に（Windows が勝手にオンにした分を）オフへ戻す。"""
    radio = FakeRadio(on=False)
    env = Env(radio=radio)
    run(lambda: start_and_stop(env))
    assert radio.calls == ["read", "off"]


def test_radio_not_found_does_nothing() -> None:
    """無線が見つからない PC：何もせずに切り替える。"""
    radio = FakeRadio(on=None)
    env = Env(radio=radio)
    run(lambda: start_and_stop(env))
    assert radio.calls == ["read"]
    assert env.state is State.STOPPED


def test_radio_read_error_still_switches() -> None:
    """無線の API が使えなくても、切り替えは続ける（係が使っている機器を見分ける）。"""
    radio = FakeRadio()
    radio.read_error = OSError("使えない")
    env = Env(radio=radio)
    run(lambda: start_and_stop(env))
    assert env.switcher.calls == ["start", "switch", "revert"]
    assert env.state is State.STOPPED


@pytest.mark.parametrize("problem", ["refused", "error"])
def test_radio_restore_problem_does_not_block_stop(problem: str) -> None:
    """戻した後に元の状態へ戻せなくても、停止は終える。"""
    radio = FakeRadio(on=True)
    env = Env(radio=radio)

    async def flow() -> None:
        await env.session.start()
        await settle()
        if problem == "refused":
            radio.set_result = False
        else:
            radio.set_error = OSError("戻せない")
        await env.session.stop()

    run(flow)
    assert radio.calls[-1] == "on"
    assert env.state is State.STOPPED


def test_radio_off_refused_skips_wait_and_still_switches() -> None:
    """オフにできなかった：待たずに切り替える。戻した後は元（オン）へ戻すよう頼む。"""
    radio = FakeRadio(on=True)
    radio.set_result = False
    env = Env(radio=radio)
    run(lambda: start_and_stop(env))
    assert radio.calls == ["read", "off", "on"]
    assert env.switcher.calls == ["start", "switch", "revert"]


def test_bt_in_use_then_retry_keeps_first_radio_state_and_close_restores() -> None:
    """Windows が使っていて切り替えられない → もう一度 → 閉じる。

    もう一度のときは、最初（開始の前）の状態を覚えたままにする。係が戻して終わったので、
    閉じるときに Bluetooth を元へ戻す。
    """
    radio = FakeRadio(on=True)
    env = Env(radio=radio)

    async def flow() -> None:
        env.switcher.errors["switch"] = Failure.BT_IN_USE
        await env.session.start()
        assert env.session.machine.failure is Failure.BT_IN_USE
        env.switcher.errors["switch"] = Failure.BT_IN_USE
        await env.session.retry()
        await env.session.close()

    run(flow)
    assert radio.calls == ["read", "off", "read", "on"]
    assert "revert" not in env.switcher.calls


def test_close_while_running_restores_radio_once() -> None:
    """動いている間に閉じる：戻した後に1回だけ元へ戻す。"""
    radio = FakeRadio(on=True)
    env = Env(radio=radio)

    async def flow() -> None:
        await env.session.start()
        await settle()
        await env.session.close()

    run(flow)
    assert radio.calls == ["read", "off", "on"]


def test_stream_format_goes_to_pipeline() -> None:
    from bt_game_audio_receiver.core.relay import SbcFormat

    env = Env()
    fmt = SbcFormat(48000, 3, 16, 8, 0)
    env.session.on_stream_format(fmt, 53)
    assert env.session.pipeline._source_format == (fmt, 53)


# --- Bluetooth の出し先なら、開始と同時に中継へ（06 の 3.5・#58） ---

BT_NAME = "ヘッドホン (テストのイヤホン)"


def bt_env() -> Env:
    env = Env(bt_outputs={BT_NAME: EARPHONE})
    env.session.output_name = BT_NAME
    return env


def test_bt_output_switches_to_relay_on_start_and_closes_before_revert() -> None:
    env = bt_env()

    async def flow() -> None:
        s = env.session
        await s.start()
        assert s.pipeline.holding  # つながるまでは PC の出力を開かない
        await settle()
        assert env.state is State.WAITING
        r = env.receivers[0]
        assert r.calls == [f"connect {EARPHONE}"]  # 待ち受けになったらすぐつなぐ
        assert s.pipeline.relay is env.relays[0]
        assert not s.pipeline.holding
        s.on_connected("Switch 2")
        s.on_stream_opened()
        s.on_media(b"\x01")
        assert env.relays[0].media == [b"\x01"]
        await s.stop()
        # イヤホンを切ってから部品を閉じ、戻す
        assert env.relays[0].closed
        assert r.calls[-2:] == [f"forget {EARPHONE}", "stop"]

    run(flow)
    assert env.switcher.calls == ["start", "key", "switch", "revert"]  # 鍵は切り替えの前
    assert env.state is State.STOPPED


def test_pc_output_does_not_read_key_or_relay() -> None:
    env = Env(bt_outputs={BT_NAME: EARPHONE})
    env.session.output_name = "スピーカー"
    run(lambda: start_and_stop(env))
    assert "key" not in env.switcher.calls
    assert env.relays == []
    assert env.receivers[0].calls == ["stop"]


@pytest.mark.parametrize("name", ["", BT_NAME])
def test_without_name_or_finder_nothing_is_planned(name: str) -> None:
    """出し先の名前がない・調べる部品がない：中継しない。"""
    env = Env()  # find_bt_output なし
    env.session.output_name = name
    run(lambda: start_and_stop(env))
    assert "key" not in env.switcher.calls


def test_find_error_keeps_pc_output() -> None:
    env = bt_env()
    env.find_error = OSError("調べられない")
    run(lambda: start_and_stop(env))
    assert "key" not in env.switcher.calls
    assert not env.session.pipeline.holding


def test_key_error_gives_up_relay_but_switches() -> None:
    env = bt_env()
    env.switcher.errors["key"] = Failure.EARPHONE_NO_KEY

    async def flow() -> None:
        await env.session.start()
        await settle()
        assert env.state is State.WAITING  # 失敗の状態にはしない
        assert not env.session.pipeline.holding
        assert env.session.pipeline.device is None  # 既定の PC の出力で鳴らす
        assert env.receivers[0].calls == []  # つながない
        await env.session.stop()

    run(flow)


def test_connect_error_gives_up_and_forgets_key() -> None:
    env = bt_env()

    async def flow() -> None:
        await env.session.start()
        await settle()

    # 受け取りの部品は start の中で作られるので、作る前に失敗を仕込む
    orig = env._receiver

    def make(events: ReceiverEvents) -> FakeReceiver:
        r = orig(events)
        r.connect_error = OSError("応えない")
        return r

    env.session._receiver_factory = make
    run(flow)
    r = env.receivers[0]
    assert r.calls == [f"connect {EARPHONE}", f"forget {EARPHONE}"]
    assert env.relays == []
    assert not env.session.pipeline.holding


@pytest.mark.parametrize("how", ["lost", "send_error"])
def test_earphone_lost_or_send_error_falls_back_to_pc(how: str) -> None:
    env = bt_env()

    async def flow() -> None:
        s = env.session
        await s.start()
        await settle()
        r, relay = env.receivers[0], env.relays[0]
        if how == "lost":
            assert r.on_lost is not None
            r.on_lost(0x08)
        else:
            relay.on_error(OSError("送れない"))
        await settle()
        assert s.pipeline.relay is None
        assert not s.pipeline.holding
        assert relay.closed
        assert r.calls[-1] == f"forget {EARPHONE}"
        assert env.refreshes == 1  # 一覧を読み直してから PC の出力を開く
        assert s.notice is (RelayNotice.LOST if how == "lost" else RelayNotice.SEND_FAILED)
        assert env.snapshots[-1].notice is s.notice
        assert env.snapshots[-1].state is State.WAITING  # 失敗にはしない
        # 続けて知らせが来ても、やめる処理は1回だけ
        relay.on_error(OSError("続けて送れない"))
        assert env.refreshes == 1
        assert s.notice is (RelayNotice.LOST if how == "lost" else RelayNotice.SEND_FAILED)
        # 送れない → 切れた（ケースに入れたとき、実機の順）：理由は「切れた」に書き換える
        assert r.on_lost is not None
        r.on_lost(0x16)
        assert env.refreshes == 1
        assert s.notice is RelayNotice.LOST
        assert env.snapshots[-1].notice is RelayNotice.LOST
        await s.stop()

    run(flow)
    assert env.state is State.STOPPED


def test_stop_while_connecting_cancels() -> None:
    env = bt_env()

    async def flow() -> None:
        orig = env._receiver

        def make(events: ReceiverEvents) -> FakeReceiver:
            r = orig(events)
            r.connect_gate.clear()  # つなぎが終わらない
            return r

        env.session._receiver_factory = make
        await env.session.start()
        await settle()
        await env.session.stop()

    run(flow)
    assert env.relays == []
    assert env.state is State.STOPPED


def test_failed_start_does_not_leave_hold_or_key_for_next_start() -> None:
    """切り替えに失敗して前回の値が残っても、次の開始で初めの状態に戻す（#58 のレビュー）。

    PC の出し先を選び直せば音を捨てない。別のイヤホンを選び直せば、そのイヤホンの鍵を読み直す。
    """
    env = Env(bt_outputs={BT_NAME: EARPHONE, "ヘッドホン (別のイヤホン)": "AABBCCDDEEFF"})
    env.session.output_name = BT_NAME
    env.switcher.errors["switch"] = Failure.SWITCH_FAILED

    async def flow() -> None:
        s = env.session
        await s.start()
        await settle()
        assert s.machine.failure is Failure.SWITCH_FAILED
        assert s.pipeline.holding  # 失敗のままでは残っている
        s.output_name = "スピーカー"
        await s.retry()
        assert not s.pipeline.holding
        await settle()
        await s.stop()
        await settle()
        s.output_name = "ヘッドホン (別のイヤホン)"
        await s.start()
        await settle()
        assert env.receivers[-1].calls == ["connect AABBCCDDEEFF"]
        await s.stop()

    run(flow)
    assert env.switcher.calls.count("key") == 2  # 別のイヤホンでは読み直す


def test_retry_with_same_output_keeps_planned_relay() -> None:
    """同じ出し先で「もう一度」：予定を立て直さず、読んだ鍵のまま中継する（#58 のレビュー）。

    Bluetooth がもうオフで出し先が消えていても、中継の予定が消えない。
    """
    env = bt_env()
    env.switcher.errors["switch"] = Failure.SWITCH_FAILED

    async def flow() -> None:
        s = env.session
        await s.start()
        await settle()
        env.bt_outputs.clear()  # 出し先は消えている
        await s.retry()
        await settle()
        assert env.receivers[-1].calls == [f"connect {EARPHONE}"]
        await s.stop()

    run(flow)
    assert env.switcher.calls.count("key") == 1


def test_retry_after_start_failure_keeps_waiting_for_relay() -> None:
    """起動中の失敗から「もう一度」：つなぎ直すまで中継を待ち、つながったら中継する。"""
    env = bt_env()
    env.firmware_error = FirmwareNotFoundError()

    async def flow() -> None:
        s = env.session
        await s.start()
        await settle()
        assert s.machine.failure is Failure.NO_FIRMWARE
        env.firmware_error = None
        gate = asyncio.Event()
        orig = env._receiver

        def make(events: ReceiverEvents) -> FakeReceiver:
            r = orig(events)
            r.connect_gate = gate
            return r

        s._receiver_factory = make
        await s.retry()
        await settle()
        assert s.pipeline.holding  # つながるまでは待つ
        gate.set()
        await settle()
        assert s.pipeline.relay is env.relays[-1]
        await s.stop()

    run(flow)


@pytest.mark.parametrize("reconnect_fails", [False, True])
def test_retry_after_start_failure_clears_old_notice(reconnect_fails: bool) -> None:
    """前の回のお知らせが残ったまま、起動中の失敗から「もう一度」（#64 A-1）。

    つながれば古いお知らせは消える。つながらなければ待つ印を外し、PC の出力で鳴らす
    （外さないと音が出ないまま）。
    """
    env = bt_env()
    env.firmware_error = FirmwareNotFoundError()

    async def flow() -> None:
        s = env.session
        await s.start()
        await settle()
        s.notice = RelayNotice.LOST  # 前の回のお知らせ
        env.firmware_error = None
        orig = env._receiver

        def make(events: ReceiverEvents) -> FakeReceiver:
            r = orig(events)
            if reconnect_fails:
                r.connect_error = OSError("応えない")
            return r

        s._receiver_factory = make
        await s.retry()
        await settle()
        assert not s.pipeline.holding
        if reconnect_fails:
            assert s.notice is RelayNotice.CONNECT_FAILED
        else:
            assert s.notice is None
            assert s.pipeline.relay is env.relays[-1]
        await s.stop()

    run(flow)


def test_relay_cleanup_task_is_kept_until_done() -> None:
    """中継をやめた後片付けのタスクを、終わるまで手元に持つ（#64 A-2）。"""
    env = bt_env()

    async def flow() -> None:
        s = env.session
        await s.start()
        await settle()
        relay = env.relays[-1]
        s._on_relay_error(OSError("送れない"))
        assert len(s._cleanup_tasks) == 1  # 終わるまで持つ
        await settle()
        assert relay.closed
        assert not s._cleanup_tasks  # 終わったら手放す
        await s.stop()

    run(flow)


def test_key_or_connect_error_sets_notice_and_next_start_clears_it() -> None:
    """鍵がない・つながらない：理由を出す。次の開始では消える（#59）。"""
    env = bt_env()
    env.switcher.errors["key"] = Failure.EARPHONE_NO_KEY
    env.refresh_error = OSError("読み直せない")  # 読み直せなくても今の一覧で開く

    async def flow() -> None:
        s = env.session
        await s.start()
        await settle()
        assert s.notice is RelayNotice.NO_KEY
        assert not s.pipeline.holding
        await s.stop()
        await settle()
        orig = env._receiver

        def make(events: ReceiverEvents) -> FakeReceiver:
            r = orig(events)
            r.connect_error = OSError("応えない")
            return r

        s._receiver_factory = make
        await s.start()
        assert s.notice is None  # 開始で消える
        await settle()
        assert s.notice is RelayNotice.CONNECT_FAILED
        await s.stop()

    run(flow)


@pytest.mark.parametrize(("limit", "relayed"), [(20.0, True), (0.0, False)])
def test_earphone_not_answering_is_retried_until_limit(limit: float, relayed: bool) -> None:
    """切り替えの直後にイヤホンが応えない：上限まで呼びかけ直す（実機の PAGE_TIMEOUT）。

    上限の内ならつながって中継する。上限を過ぎたら PC の出力に戻し、理由を出す。
    """
    env = bt_env()
    env.session._earphone_retry_limit = limit
    orig = env._receiver

    def make(events: ReceiverEvents) -> FakeReceiver:
        r = orig(events)
        r.connect_failures = [EarphoneNotAnswering("応えない"), EarphoneNotAnswering("応えない")]
        return r

    env.session._receiver_factory = make

    async def flow() -> None:
        s = env.session
        await s.start()
        for _ in range(5):  # 呼びかけ直すたびに、タスクが何回か回る
            await settle()
        if relayed:
            assert env.receivers[0].calls == [f"connect {EARPHONE}"] * 3
            assert s.pipeline.relay is env.relays[0]
            assert s.notice is None
        else:
            assert env.receivers[0].calls == [f"connect {EARPHONE}", f"forget {EARPHONE}"]
            assert s.notice is RelayNotice.CONNECT_FAILED
        await s.stop()

    run(flow)


def test_set_volume_reaches_pipeline() -> None:
    """音量は、止まっている間も音の流れに覚えさせる（F-AU-05）。"""
    env = Env()

    async def flow() -> None:
        await env.session.set_volume(0.36)
        assert env.session.pipeline.gain == 0.36

    run(flow)
