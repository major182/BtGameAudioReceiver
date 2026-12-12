"""本体の側の窓口（06 の 3.1）の単体テスト。

管理者の権限での起動の代わりに、同じプロセスの別のスレッドで切り替え係を動かし、
名前付きパイプと合言葉のやり取りは本物で確かめる。
"""

import contextlib
import sys
import threading
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client

import pytest

from bt_game_audio_receiver.core.failures import Failure
from bt_game_audio_receiver.platform.driver import client
from bt_game_audio_receiver.platform.driver.client import (
    DriverError,
    DriverSwitcher,
    helper_command,
)
from bt_game_audio_receiver.platform.driver.helper import Helper, serve

from .test_driver_helper import KEY, FakeBackend


def thread_launcher(backend: FakeBackend, threads: list[threading.Thread]) -> client.Launcher:
    """切り替え係を別のスレッドで起動する偽物（引数の最後の2つがパイプの名前と合言葉）。"""

    def launch(_exe: str, args: list[str]) -> bool:
        address, key = args[-2], args[-1]

        def run() -> None:
            serve(Client(address, authkey=bytes.fromhex(key)), Helper(backend))

        t = threading.Thread(target=run)
        t.start()
        threads.append(t)
        return True

    return launch


def test_switch_and_revert_through_pipe() -> None:
    backend = FakeBackend()
    threads: list[threading.Thread] = []
    sw = DriverSwitcher(thread_launcher(backend, threads))
    sw.start()
    assert sw.started
    assert sw.switch() >= 0
    assert sw.revert() >= 0
    sw.close()
    threads[0].join(5)
    assert backend.calls == ["switch", "revert"]
    assert not sw.started


def test_read_earphone_key_through_pipe() -> None:
    """鍵は名前付きパイプ（合言葉つき）で受け取る。見つからなければ失敗（NF-SC-03）。"""
    backend = FakeBackend()
    threads: list[threading.Thread] = []
    sw = DriverSwitcher(thread_launcher(backend, threads))
    sw.start()
    assert sw.read_earphone_key("11:22:33:44:55:66") == KEY
    with pytest.raises(DriverError) as e:
        sw.read_earphone_key("AA:AA:AA:AA:AA:AA")
    assert e.value.failure is Failure.EARPHONE_NO_KEY
    assert sw.started  # 鍵がないだけなら、係はそのまま使える
    sw.close()
    threads[0].join(5)


def test_close_reverts_if_still_switched() -> None:
    backend = FakeBackend()
    threads: list[threading.Thread] = []
    sw = DriverSwitcher(thread_launcher(backend, threads))
    sw.start()
    sw.switch()
    sw.close()
    threads[0].join(5)
    assert backend.calls == ["switch", "revert"]


def test_helper_error_becomes_driver_error() -> None:
    threads: list[threading.Thread] = []
    sw = DriverSwitcher(thread_launcher(FakeBackend(revert_error=OSError()), threads))
    sw.start()
    with pytest.raises(DriverError) as e:
        sw.revert()
    assert e.value.failure is Failure.REVERT_FAILED
    sw.close()
    threads[0].join(5)


def test_permission_denied() -> None:
    """管理者の確認で「いいえ」を押した。"""
    sw = DriverSwitcher(lambda _e, _a: False)
    with pytest.raises(DriverError) as e:
        sw.start()
    assert e.value.failure is Failure.NO_PERMISSION
    assert not sw.started


def test_helper_never_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client, "_CONNECT_TIMEOUT", 0.3)
    sw = DriverSwitcher(lambda _e, _a: True)
    with pytest.raises(DriverError) as e:
        sw.start()
    assert e.value.failure is Failure.SWITCH_FAILED


@pytest.mark.parametrize(
    ("command", "failure"), [("switch", Failure.SWITCH_FAILED), ("revert", Failure.REVERT_FAILED)]
)
def test_helper_crash(command: str, failure: Failure) -> None:
    """切り替え係が落ちた（つないだ直後に切れる）。"""

    def launch(_exe: str, args: list[str]) -> bool:
        def run() -> None:
            Client(args[-2], authkey=bytes.fromhex(args[-1])).close()

        threading.Thread(target=run).start()
        return True

    sw = DriverSwitcher(launch)
    sw.start()
    with pytest.raises(DriverError) as e:
        getattr(sw, command)()
    assert e.value.failure is failure
    assert not sw.started


def test_request_before_start() -> None:
    with pytest.raises(RuntimeError):
        DriverSwitcher().switch()


def test_close_before_start_is_noop() -> None:
    DriverSwitcher().close()


def test_wrong_authkey_is_rejected_then_real_helper_connects() -> None:
    """合言葉の違うプログラムは断られ、そのあと本物の係がつながる。"""
    backend = FakeBackend()
    threads: list[threading.Thread] = []
    real = thread_launcher(backend, threads)

    def launch(exe: str, args: list[str]) -> bool:
        def fake() -> None:
            with contextlib.suppress(AuthenticationError, OSError):
                Client(args[-2], authkey=b"wrong")

        t = threading.Thread(target=fake)
        t.start()
        t.join(5)  # 偽物が先につなぐ
        return real(exe, args)

    sw = DriverSwitcher(launch)
    sw.start()
    assert sw.switch() >= 0
    sw.close()
    threads[0].join(5)


@pytest.mark.parametrize(("dev", "first_arg"), [(True, "-m"), (False, "--driver-helper")])
def test_helper_command(dev: bool, first_arg: str) -> None:
    exe, args = helper_command(r"\\.\pipe\x", "ab", dev=dev)
    assert exe == sys.executable
    assert args[0] == first_arg
    assert args[-2:] == [r"\\.\pipe\x", "ab"]


class OddReplyConn:
    """Failure の名前でない返事をする係の偽物。"""

    def send(self, obj: object) -> None:
        pass

    def recv(self) -> object:
        return ("error", "知らない命令：x")

    def poll(self, _timeout: float) -> bool:
        return True

    def close(self) -> None:
        pass


class SilentConn(OddReplyConn):
    """返事をしない係の偽物（PnP が詰まって止まった係）。"""

    def __init__(self) -> None:
        self.waited: list[float] = []
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def poll(self, timeout: float) -> bool:
        self.waited.append(timeout)
        return False


class NonBytesKeyConn(OddReplyConn):
    def recv(self) -> object:
        return ("ok", 1.5)


@pytest.mark.parametrize(
    ("call", "timeout", "failure"),
    [
        (lambda sw: sw.switch(), client.SWITCH_TIMEOUT, Failure.SWITCH_FAILED),
        (lambda sw: sw.revert(), client.REVERT_TIMEOUT, Failure.REVERT_FAILED),
        (lambda sw: sw.read_earphone_key("x"), client.KEY_TIMEOUT, Failure.EARPHONE_NO_KEY),
    ],
)
def test_no_reply_within_timeout(call, timeout: float, failure: Failure) -> None:  # type: ignore[no-untyped-def]
    """返事が上限の秒までに来なければ失敗にし、その係は手放す（06 の 3.5）。"""
    sw = DriverSwitcher()
    conn = SilentConn()
    sw._conn = conn
    with pytest.raises(DriverError) as e:
        call(sw)
    assert e.value.failure is failure
    assert conn.waited == [timeout]
    assert conn.closed  # 閉じれば、係はつながりが切れたと分かって戻す
    assert not sw.started


def test_key_reply_that_is_not_bytes() -> None:
    sw = DriverSwitcher()
    sw._conn = NonBytesKeyConn()
    with pytest.raises(DriverError) as e:
        sw.read_earphone_key("x")
    assert e.value.failure is Failure.EARPHONE_NO_KEY


@pytest.mark.parametrize(
    ("command", "failure"), [("switch", Failure.SWITCH_FAILED), ("revert", Failure.REVERT_FAILED)]
)
def test_unknown_error_name_becomes_driver_error(command: str, failure: Failure) -> None:
    sw = DriverSwitcher()
    sw._conn = OddReplyConn()
    with pytest.raises(DriverError) as e:
        getattr(sw, command)()
    assert e.value.failure is failure
