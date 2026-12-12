"""切り替え係：管理者の権限で動き、本体の命令でドライバーを切り替える・戻す（06 の 3.1）。

本体は普通の権限で動き、この係とだけ名前付きパイプでやり取りする（権限を持つ部分を小さくする）。
命令は4つだけ：switch（切り替える）・revert（戻す）・quit（終わる）・
("key", アドレス)（イヤホンの鍵を読む。3.5）。
鍵は返事で返すだけで、係も記録に出さない（NF-SC-02・03）。
本体とのつながりが切れたら（本体が落ちたなど）、切り替えたままなら戻してから終わる（NF-RL-01）。
"""

import sys
import time
from collections.abc import Callable
from multiprocessing.connection import Client
from typing import Protocol

from bt_game_audio_receiver.core.failures import Failure
from bt_game_audio_receiver.platform.driver.windows_bt import EarphoneKeyNotFound


class DeviceInUse(Exception):
    """Windows が部品を使っていて、切り替えが終わらない（setupapi の DeviceInUseError）。"""


class DeviceNotFound(Exception):
    """部品が見つからない（SetupApiDriver の DeviceNotFoundError を、この層の言葉に直したもの）。"""


class Conn(Protocol):
    """本体と係のつながり。Windows の名前付きパイプ（PipeConnection）も、テストの Pipe も満たす。"""

    def send(self, obj: object) -> None: ...

    def recv(self) -> object: ...

    def poll(self, timeout: float) -> bool: ...

    def close(self) -> None: ...


class DriverBackend(Protocol):
    """ドライバーを実際に動かす部分（本番は SetupApiDriver、テストでは差し替え）。"""

    def switch_to_winusb(self) -> None: ...

    def revert(self) -> None: ...

    def read_link_key(self, address: str) -> bytes: ...


# 返事の形：("ok", かかった秒 または 鍵のバイト列) または ("error", Failure の名前)
Reply = tuple[str, float | str | bytes]


def _timed(action: Callable[[], None]) -> float:
    t0 = time.perf_counter()
    action()
    return time.perf_counter() - t0


class Helper:
    """命令を受けて切り替え・戻しを行う。切り替えたままかを覚えておく。"""

    def __init__(self, backend: DriverBackend) -> None:
        self.backend = backend
        self.switched = False

    def handle(self, command: object) -> Reply:
        if command == "switch":
            return self._switch()
        if command == "revert":
            return self._revert()
        if isinstance(command, tuple) and len(command) == 2 and command[0] == "key":
            return self._read_key(str(command[1]))
        return ("error", f"知らない命令：{command}")

    def _read_key(self, address: str) -> Reply:
        try:
            return ("ok", self.backend.read_link_key(address))
        except EarphoneKeyNotFound, OSError:
            return ("error", Failure.EARPHONE_NO_KEY.name)

    def _switch(self) -> Reply:
        try:
            seconds = _timed(self.backend.switch_to_winusb)
        except DeviceNotFound:
            return ("error", Failure.NO_DEVICE.name)
        except DeviceInUse:
            # 中途半端に WinUSB が入っているので、戻してから知らせる
            self._revert_after_failure()
            return ("error", Failure.BT_IN_USE.name)
        except OSError:
            # 部品の種類を書き換えた後で失敗すると、種類が残る。戻しと同じ手順で元に戻す
            # （06 の 3.1「切り替えの途中で失敗したとき」）。戻しも失敗したら、本体の
            # 「切り替えたまま」の記録が残るので、次の起動で戻す
            self._revert_after_failure()
            return ("error", Failure.SWITCH_FAILED.name)
        self.switched = True
        return ("ok", seconds)

    def _revert_after_failure(self) -> None:
        try:
            self.backend.revert()
        except OSError:
            self.switched = True

    def _revert(self) -> Reply:
        try:
            seconds = _timed(self.backend.revert)
        except OSError:
            return ("error", Failure.REVERT_FAILED.name)
        self.switched = False
        return ("ok", seconds)

    def finish(self) -> None:
        """終わるとき：切り替えたままなら戻す（失敗しても、本体の記録で次の起動で戻す）。"""
        if self.switched:
            try:
                self.backend.revert()
                self.switched = False
            except OSError:
                pass


def serve(conn: Conn, helper: Helper) -> None:
    """本体の命令を受け続ける。quit か、つながりが切れたら終わる。"""
    try:
        while True:
            try:
                command = conn.recv()
            except EOFError, OSError:
                return  # 本体が落ちた・閉じた
            if command == "quit":
                return
            conn.send(helper.handle(command))
    finally:
        helper.finish()
        conn.close()


def main(argv: list[str]) -> int:
    """切り替え係の入口。引数：<パイプの名前> <合言葉（16進）>。"""
    address, authkey_hex = argv
    # 本番の部品は、ここで初めて読む（Windows 以外・テストでは読まない）
    from bt_game_audio_receiver.platform.driver.setupapi import (  # noqa: PLC0415
        DeviceInUseError,
        DeviceNotFoundError,
        SetupApiDriver,
    )
    from bt_game_audio_receiver.platform.driver.windows_bt import (  # noqa: PLC0415
        WinRegistry,
        enable_backup_privilege,
        read_link_key,
    )

    real = SetupApiDriver()

    class _Backend:
        privileged = False

        def switch_to_winusb(self) -> None:
            try:
                real.switch_to_winusb()
            except DeviceNotFoundError as e:
                raise DeviceNotFound from e
            except DeviceInUseError as e:
                raise DeviceInUse from e

        def revert(self) -> None:
            real.revert()

        def read_link_key(self, address: str) -> bytes:
            # 鍵の置き場は SYSTEM だけが読める。最初に読むときに、バックアップの権限を有効にする
            if not self.privileged:
                enable_backup_privilege()
                self.privileged = True
            return read_link_key(WinRegistry(backup=True), address)

    conn = Client(address, authkey=bytes.fromhex(authkey_hex))
    serve(conn, Helper(_Backend()))
    return 0


if __name__ == "__main__":  # pragma: no cover  管理者の権限で起動される入口
    sys.exit(main(sys.argv[1:]))
