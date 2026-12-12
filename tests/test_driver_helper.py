"""切り替え係（06 の 3.1）の単体テスト。SetupAPI は偽物に差し替える。"""

import threading
from multiprocessing import Pipe

import pytest

from bt_game_audio_receiver.core.failures import Failure
from bt_game_audio_receiver.platform.driver.helper import (
    DeviceInUse,
    DeviceNotFound,
    Helper,
    serve,
)
from bt_game_audio_receiver.platform.driver.windows_bt import EarphoneKeyNotFound

KEY = bytes(range(16))  # テスト用の鍵（本物ではない）


class FakeBackend:
    def __init__(
        self, switch_error: Exception | None = None, revert_error: Exception | None = None
    ) -> None:
        self.switch_error = switch_error
        self.revert_error = revert_error
        self.calls: list[str] = []

    def switch_to_winusb(self) -> None:
        self.calls.append("switch")
        if self.switch_error:
            raise self.switch_error

    def revert(self) -> None:
        self.calls.append("revert")
        if self.revert_error:
            raise self.revert_error

    def read_link_key(self, address: str) -> bytes:
        self.calls.append(f"key {address}")
        if address == "11:22:33:44:55:66":
            return KEY
        if address == "OS:ER:RO:R0:00:00":
            raise OSError("読めない")
        raise EarphoneKeyNotFound


def test_read_key_ok() -> None:
    assert Helper(FakeBackend()).handle(("key", "11:22:33:44:55:66")) == ("ok", KEY)


@pytest.mark.parametrize("address", ["AA:AA:AA:AA:AA:AA", "OS:ER:RO:R0:00:00"])
def test_read_key_missing_or_unreadable(address: str) -> None:
    assert Helper(FakeBackend()).handle(("key", address)) == ("error", "EARPHONE_NO_KEY")


@pytest.mark.parametrize("command", [("key",), ("other", "x"), ("key", "a", "b"), 3])
def test_malformed_commands_are_unknown(command: object) -> None:
    status, value = Helper(FakeBackend()).handle(command)
    assert status == "error"
    assert str(value).startswith("知らない命令")


def test_switch_ok() -> None:
    h = Helper(FakeBackend())
    status, seconds = h.handle("switch")
    assert status == "ok"
    assert isinstance(seconds, float)
    assert h.switched


def test_switch_no_device() -> None:
    h = Helper(FakeBackend(switch_error=DeviceNotFound()))
    assert h.handle("switch") == ("error", "NO_DEVICE")
    assert not h.switched


@pytest.mark.parametrize("revert_error", [None, OSError()])
def test_switch_in_use_reverts_and_reports(revert_error: Exception | None) -> None:
    """Windows が部品を使っていて切り替えが終わらない（#53）：戻してから BT_IN_USE を返す。

    戻しも失敗したら、切り替えたままとして覚える（終わるときにもう一度戻す）。
    """
    backend = FakeBackend(switch_error=DeviceInUse(), revert_error=revert_error)
    h = Helper(backend)
    assert h.handle("switch") == ("error", "BT_IN_USE")
    assert backend.calls == ["switch", "revert"]
    assert h.switched is (revert_error is not None)


def test_switch_failure_reverts() -> None:
    """切り替えの途中で失敗したら、戻しと同じ手順で元に戻す（06 の 3.1）。"""
    backend = FakeBackend(switch_error=OSError())
    h = Helper(backend)
    assert h.handle("switch") == ("error", "SWITCH_FAILED")
    assert backend.calls == ["switch", "revert"]
    assert not h.switched


def test_switch_failure_and_revert_failure_keeps_switched() -> None:
    """戻しも失敗したら、切り替えたままとして覚える（終わるときにもう一度戻す）。"""
    h = Helper(FakeBackend(switch_error=OSError(), revert_error=OSError()))
    assert h.handle("switch") == ("error", "SWITCH_FAILED")
    assert h.switched


def test_revert_ok_and_failure() -> None:
    h = Helper(FakeBackend())
    h.handle("switch")
    assert h.handle("revert")[0] == "ok"
    assert not h.switched
    bad = Helper(FakeBackend(revert_error=OSError()))
    bad.switched = True
    assert bad.handle("revert") == ("error", Failure.REVERT_FAILED.name)
    assert bad.switched


def test_unknown_command() -> None:
    assert Helper(FakeBackend()).handle("format c:")[0] == "error"


@pytest.mark.parametrize(("switched", "expected"), [(True, ["revert"]), (False, [])])
def test_finish_reverts_only_when_switched(switched: bool, expected: list[str]) -> None:
    backend = FakeBackend()
    h = Helper(backend)
    h.switched = switched
    h.finish()
    assert backend.calls == expected


def test_finish_ignores_revert_failure() -> None:
    h = Helper(FakeBackend(revert_error=OSError()))
    h.switched = True
    h.finish()  # 例外を出さない
    assert h.switched


def run_serve(helper: Helper) -> tuple[object, threading.Thread]:
    main_end, helper_end = Pipe()
    t = threading.Thread(target=serve, args=(helper_end, helper))
    t.start()
    return main_end, t


def test_serve_quit_reverts_when_switched() -> None:
    backend = FakeBackend()
    conn, t = run_serve(Helper(backend))
    conn.send("switch")  # type: ignore[attr-defined]
    assert conn.recv()[0] == "ok"  # type: ignore[attr-defined]
    conn.send("quit")  # type: ignore[attr-defined]
    t.join(5)
    assert backend.calls == ["switch", "revert"]


def test_serve_reverts_when_main_disappears() -> None:
    """本体が落ちてつながりが切れたら、切り替えたままなら戻して終わる（NF-RL-01）。"""
    backend = FakeBackend()
    conn, t = run_serve(Helper(backend))
    conn.send("switch")  # type: ignore[attr-defined]
    conn.recv()  # type: ignore[attr-defined]
    conn.close()  # type: ignore[attr-defined]
    t.join(5)
    assert not t.is_alive()
    assert backend.calls == ["switch", "revert"]
