"""本体の側の窓口：切り替え係を管理者の権限で起動し、命令を送る（06 の 3.1）。

- 「開始」で切り替え係を1回だけ起動する（管理者の確認は1回。NF-SC-01）
- 切り替え係とは、毎回ちがう名前の名前付きパイプと、毎回ちがう合言葉でつなぐ。
  ほかのプログラムが紛れ込んで命令を送れないようにするため
- 失敗は DriverError（Failure つき）で知らせる。画面の文言は core の failures が持つ
"""

import contextlib
import secrets
import sys
import threading
from collections.abc import Callable
from multiprocessing import AuthenticationError
from multiprocessing.connection import Listener

from bt_game_audio_receiver.core.failures import Failure
from bt_game_audio_receiver.platform.driver.helper import Conn
from bt_game_audio_receiver.platform.store.paths import is_dev

# 起動の仕方：(実行するファイル, 引数) を受け取り、起動できたかを返す
Launcher = Callable[[str, list[str]], bool]

_HELPER_MODULE = "bt_game_audio_receiver.platform.driver.helper"
_CONNECT_TIMEOUT = 30.0  # 切り替え係がつないでくるまで待つ秒
# 係の返事を待つ秒の上限。Windows の機器の管理（PnP）が詰まると、係が返事をしないまま止まるため
# （06 の 3.5。実機で、切り替えはふだん 0.6 秒・戻しは 3 秒前後）。
# Windows が Bluetooth の機器で音を流していて取り外しを止められると、切り替えに 6〜20 秒超、
# 戻しに約 19 秒かかった（#53）。そのときも係の「Windows が使っている」の返事を
# 受けられるよう、長めにとる
SWITCH_TIMEOUT = 60.0
REVERT_TIMEOUT = 60.0
KEY_TIMEOUT = 10.0


class DriverError(Exception):
    """切り替え・戻しの失敗。failure で種類を持つ。"""

    def __init__(self, failure: Failure) -> None:
        super().__init__(failure.name)
        self.failure = failure


def helper_command(
    address: str, authkey_hex: str, dev: bool | None = None
) -> tuple[str, list[str]]:
    """切り替え係を起動するコマンド。

    開発版は Python で helper のモジュールを動かす。配布版（PyInstaller の実行ファイル）は
    同じ実行ファイルを --driver-helper つきで起動する（入口は配布の作りで用意する）。
    """
    use_dev = is_dev() if dev is None else dev
    if use_dev:
        return sys.executable, ["-m", _HELPER_MODULE, address, authkey_hex]
    return sys.executable, ["--driver-helper", address, authkey_hex]


def shell_runas(executable: str, args: list[str]) -> bool:  # pragma: no cover  実機で確かめる
    """管理者の権限で起動する（管理者の確認の画面が出る）。「いいえ」なら False。"""
    import ctypes  # noqa: PLC0415  Windows でだけ使う

    params = " ".join(f'"{a}"' for a in args)
    result = ctypes.windll.shell32.ShellExecuteW(None, "runas", executable, params, None, 0)
    return int(result) > 32  # 32 以下は失敗（「いいえ」を押すと 5：アクセス拒否）


class DriverSwitcher:
    """切り替え係を起動し、切り替え・戻しを頼む。"""

    def __init__(self, launcher: Launcher = shell_runas) -> None:
        self._launcher = launcher
        self._conn: Conn | None = None

    @property
    def started(self) -> bool:
        return self._conn is not None

    def start(self) -> None:
        """切り替え係を起動し、つながるのを待つ。"""
        address = rf"\\.\pipe\BtGameAudioReceiver-{secrets.token_hex(8)}"
        authkey = secrets.token_bytes(32)
        listener = Listener(address, authkey=authkey)
        # 待ち受けを先に始めてから起動する。係が早くつないできても、合言葉の確認を待たせないため
        waiting = _Acceptor(listener)
        try:
            executable, args = helper_command(address, authkey.hex())
            if not self._launcher(executable, args):
                raise DriverError(Failure.NO_PERMISSION)
            self._conn = waiting.wait(_CONNECT_TIMEOUT)
        finally:
            listener.close()  # 待ち受けのスレッドも、これで終わる

    def switch(self) -> float:
        """WinUSB に切り替える。かかった秒を返す。"""
        return float(self._request("switch", SWITCH_TIMEOUT, Failure.SWITCH_FAILED))  # type: ignore[arg-type]

    def revert(self) -> float:
        """Windows のドライバーに戻す。かかった秒を返す。"""
        return float(self._request("revert", REVERT_TIMEOUT, Failure.REVERT_FAILED))  # type: ignore[arg-type]

    def read_earphone_key(self, address: str) -> bytes:
        """Windows がイヤホンと結んだ鍵を、係に読んでもらう（NF-SC-03）。記録に出さないこと。"""
        value = self._request(("key", address), KEY_TIMEOUT, Failure.EARPHONE_NO_KEY)
        if not isinstance(value, bytes):
            raise DriverError(Failure.EARPHONE_NO_KEY)
        return value

    def close(self) -> None:
        """切り替え係を終わらせる（切り替えたままなら、係が戻してから終わる）。"""
        if self._conn is None:
            return
        with contextlib.suppress(OSError):
            self._conn.send("quit")
        self._conn.close()
        self._conn = None

    def _request(self, command: object, timeout: float, fallback: Failure) -> object:
        """命令を送り、返事の値を返す。

        失敗は fallback（係の返事に Failure の名前があれば、その名前）で知らせる。
        """
        if self._conn is None:
            raise RuntimeError("start() の前に呼ばれた")
        try:
            self._conn.send(command)
            if not self._conn.poll(timeout):
                # 係が返事をしない（PnP が詰まったなど）。この係にはもう頼めないので閉じて手放す。
                # 閉じると係はつながりが切れたと分かり、動けるようになれば戻してから終わる
                with contextlib.suppress(OSError):
                    self._conn.close()
                self._conn = None
                raise DriverError(fallback)
            reply = self._conn.recv()
            assert isinstance(reply, tuple)  # 係の返事はいつも (状態, 値) の組
            status, value = reply
        except (EOFError, OSError) as e:
            # 切り替え係が落ちた。戻しの途中なら「戻せない」として扱う
            self._conn = None
            raise DriverError(fallback) from e
        if status == "ok":
            return value
        # 係の返事が Failure の名前でない（知らない命令への返事など）ときも、DriverError にそろえる
        raise DriverError(Failure.__members__.get(str(value), fallback))


class _Acceptor:
    """別のスレッドで、係がつないでくるのを待つ（Listener.accept は待ち時間を指定できないため）。"""

    def __init__(self, listener: Listener) -> None:
        self._listener = listener
        self._result: list[Conn] = []
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                self._result.append(self._listener.accept())
                return
            except AuthenticationError:
                # 合言葉の違う相手（紛れ込んだプログラム）は断り、本物の係を待ち続ける
                continue
            except OSError:
                return  # listener を閉じたとき

    def wait(self, timeout: float) -> Conn:
        """決まった秒まで待つ。つながらなければ失敗。"""
        self._thread.join(timeout)
        if not self._result:
            raise DriverError(Failure.SWITCH_FAILED)
        return self._result[0]
