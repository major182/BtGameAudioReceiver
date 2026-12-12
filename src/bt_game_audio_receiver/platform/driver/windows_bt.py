"""Windows に登録された Bluetooth の機器を読む（06 の 3.5・F-AU-02・NF-SC-03）。

- 候補の一覧：BTHPORT の Devices から、名前と機器の種類を読む（普通の権限で読める）
- 鍵：BTHPORT の Keys は SYSTEM だけが読める。切り替え係（管理者）がバックアップの権限で開いて読む
  鍵は返すだけで、ここでは書き出さない・記録に出さない（NF-SC-02・03）

レジストリの読み方は Registry として差し替えられるようにし、単体テストでは偽物を使う。
"""

import re
from dataclasses import dataclass
from typing import Protocol

from bt_game_audio_receiver.core.bt_class import is_audio_renderer

BTHPORT = r"SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters"
DEVICES = BTHPORT + r"\Devices"
KEYS = BTHPORT + r"\Keys"
LINK_KEY_BYTES = 16
_ADDRESS = re.compile(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}")


class Registry(Protocol):
    """HKEY_LOCAL_MACHINE の下を読む窓口。"""

    def subkeys(self, path: str) -> list[str]:
        """下のキーの名前の一覧。キーがなければ空。"""
        ...

    def value(self, path: str, name: str) -> object | None:
        """値。キー・値がなければ None。"""
        ...


class EarphoneKeyNotFound(Exception):
    """Windows にイヤホンの鍵がない（ペアリングされていない・形が違う）。"""


@dataclass(frozen=True)
class Earphone:
    """出し先の候補のイヤホン。address は「AA:BB:CC:DD:EE:FF」の形。"""

    address: str
    name: str


def to_colon(addr12: str) -> str:
    """登録のキーの名前（12 桁の16進）を「AA:BB:...」の形にする。"""
    return ":".join(addr12[i : i + 2] for i in range(0, 12, 2)).upper()


def to_addr12(address: str) -> str:
    """「AA:BB:...」を登録のキーの名前の形（小文字12桁）にする。"""
    return address.replace(":", "").lower()


def _decode_name(raw: object) -> str:
    # 名前は UTF-8 のバイト列で、後ろに 0 が付いている
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw).split(b"\0")[0].decode("utf-8", "replace")
    return str(raw) if raw is not None else ""


def list_earphones(reg: Registry) -> list[Earphone]:
    """音を鳴らす機器だけを、名前の順に返す。名前のないものは出さない。"""
    found: list[Earphone] = []
    for addr12 in reg.subkeys(DEVICES):
        path = DEVICES + "\\" + addr12
        cod = reg.value(path, "COD")
        name = _decode_name(reg.value(path, "Name"))
        if isinstance(cod, int) and is_audio_renderer(cod) and name and len(addr12) == 12:
            found.append(Earphone(to_colon(addr12), name))
    return sorted(found, key=lambda e: e.name.lower())


def read_link_key(reg: Registry, address: str) -> bytes:
    """イヤホンの鍵（16 バイト）を読む。部品（アダプター）ごとのキーの下を順に探す。

    管理者の権限の係が、本体から来たアドレスで呼ぶので、形（AA:BB:CC:DD:EE:FF）を先に確かめる。
    """
    if not _ADDRESS.fullmatch(address):
        raise EarphoneKeyNotFound
    addr12 = to_addr12(address)
    for adapter in reg.subkeys(KEYS):
        key = reg.value(KEYS + "\\" + adapter, addr12)
        if isinstance(key, (bytes, bytearray)) and len(key) == LINK_KEY_BYTES:
            return bytes(key)
    raise EarphoneKeyNotFound


class WinRegistry:  # pragma: no cover  Windows のレジストリそのもの。実機で確かめる
    """本物のレジストリ。backup=True なら、バックアップの権限で開く（Keys を読むため）。"""

    def __init__(self, backup: bool = False) -> None:
        # REG_OPTION_BACKUP_RESTORE（4）：権限の確認を飛ばして開く。SeBackupPrivilege が要る
        self._options = 4 if backup else 0

    def _open(self, path: str):  # type: ignore[no-untyped-def]
        import winreg  # noqa: PLC0415  Windows でだけ読む

        return winreg.OpenKeyEx(winreg.HKEY_LOCAL_MACHINE, path, self._options, winreg.KEY_READ)

    def subkeys(self, path: str) -> list[str]:
        import winreg  # noqa: PLC0415

        try:
            with self._open(path) as k:
                return [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
        except OSError:
            return []

    def value(self, path: str, name: str) -> object | None:
        import winreg  # noqa: PLC0415

        try:
            with self._open(path) as k:
                result: object = winreg.QueryValueEx(k, name)[0]
                return result
        except OSError:
            return None


def enable_backup_privilege() -> None:  # pragma: no cover  管理者の権限が要る。実機で確かめる
    """この係のプロセスで SeBackupPrivilege を有効にする（管理者でも、使う前に有効にする）。"""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    class Luid(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class TokenPrivileges(ctypes.Structure):
        _fields_ = [("Count", wintypes.DWORD), ("Luid", Luid), ("Attributes", wintypes.DWORD)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    # 型を決めておく（決めないと、64 ビットのハンドルが int に収まらず失敗する）
    adv.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    adv.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
    adv.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    token = wintypes.HANDLE()
    token_adjust_privileges, token_query = 0x20, 0x8
    if not adv.OpenProcessToken(
        k32.GetCurrentProcess(), token_adjust_privileges | token_query, ctypes.byref(token)
    ):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken")
    luid = Luid()
    if not adv.LookupPrivilegeValueW(None, "SeBackupPrivilege", ctypes.byref(luid)):
        raise OSError(ctypes.get_last_error(), "LookupPrivilegeValueW")
    se_privilege_enabled = 0x2
    privileges = TokenPrivileges(1, luid, se_privilege_enabled)
    adv.AdjustTokenPrivileges(token, False, ctypes.byref(privileges), 0, None, None)
    err = ctypes.get_last_error()  # 成功しても、権限を持っていなければ 1300 が入る
    k32.CloseHandle(token)
    if err:
        raise OSError(err, "AdjustTokenPrivileges")
