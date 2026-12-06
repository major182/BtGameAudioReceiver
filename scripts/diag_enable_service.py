"""調査用（T-10）：ペアリング済みの機器の、音を送る機能（A2DP ソース）を有効にする。

T-9 で、PC から申し込んだペアリングは成功したが、Windows は相手の機能（サービス）を
読み取る前に切断され、機能が1つも登録されなかった。BluetoothSetServiceState で
A2DP ソースを有効にすると、Windows がその機能の部品を作り、
「音を送れる機器」（AudioPlaybackConnection の対象）として現れるかを確かめる。

使い方：uv run python scripts/diag_enable_service.py <機器の名前>
機器のアドレスは画面に出さない（公開リポジトリのため）。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

bthprops = ctypes.WinDLL("bthprops.cpl")


class SYSTEMTIME(ctypes.Structure):
    _fields_ = [(n, wintypes.WORD) for n in ("y", "mo", "dw", "d", "h", "mi", "s", "ms")]


class BLUETOOTH_DEVICE_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("Address", ctypes.c_ulonglong),
        ("ulClassofDevice", wintypes.ULONG),
        ("fConnected", wintypes.BOOL),
        ("fRemembered", wintypes.BOOL),
        ("fAuthenticated", wintypes.BOOL),
        ("stLastSeen", SYSTEMTIME),
        ("stLastUsed", SYSTEMTIME),
        ("szName", wintypes.WCHAR * 248),
    ]


class BLUETOOTH_DEVICE_SEARCH_PARAMS(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("fReturnAuthenticated", wintypes.BOOL),
        ("fReturnRemembered", wintypes.BOOL),
        ("fReturnUnknown", wintypes.BOOL),
        ("fReturnConnected", wintypes.BOOL),
        ("fIssueInquiry", wintypes.BOOL),
        ("cTimeoutMultiplier", ctypes.c_ubyte),
        ("hRadio", wintypes.HANDLE),
    ]


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def bt_uuid(short: int) -> GUID:
    """16 ビットの Bluetooth の UUID を、128 ビットの GUID にする。"""
    base = (0x80, 0x00, 0x00, 0x80, 0x5F, 0x9B, 0x34, 0xFB)
    return GUID(short, 0x0000, 0x1000, (ctypes.c_ubyte * 8)(*base))


AUDIO_SOURCE = 0x110A
BLUETOOTH_SERVICE_ENABLE = 0x01

bthprops.BluetoothFindFirstDevice.restype = wintypes.HANDLE


def find_device(name: str) -> BLUETOOTH_DEVICE_INFO | None:
    params = BLUETOOTH_DEVICE_SEARCH_PARAMS()
    params.dwSize = ctypes.sizeof(params)
    params.fReturnAuthenticated = params.fReturnRemembered = True
    params.fReturnConnected = params.fReturnUnknown = True
    info = BLUETOOTH_DEVICE_INFO()
    info.dwSize = ctypes.sizeof(info)
    handle = bthprops.BluetoothFindFirstDevice(ctypes.byref(params), ctypes.byref(info))
    if not handle:
        return None
    try:
        while True:
            if info.szName == name:
                found = BLUETOOTH_DEVICE_INFO()
                ctypes.pointer(found)[0] = info
                return found
            if not bthprops.BluetoothFindNextDevice(wintypes.HANDLE(handle), ctypes.byref(info)):
                return None
    finally:
        bthprops.BluetoothFindDeviceClose(wintypes.HANDLE(handle))


def main() -> int:
    name = sys.argv[1]
    info = find_device(name)
    if info is None:
        print(f"見つからない：{name}")
        return 1
    print(
        f"見つけた：{info.szName} 記憶={bool(info.fRemembered)} "
        f"認証={bool(info.fAuthenticated)} 機器の種類=0x{info.ulClassofDevice:06X}"
    )
    guid = bt_uuid(AUDIO_SOURCE)
    error = bthprops.BluetoothSetServiceState(
        None, ctypes.byref(info), ctypes.byref(guid), BLUETOOTH_SERVICE_ENABLE
    )
    print(f"A2DP ソースの有効化の結果：{error}（0 なら成功）")
    return 0 if error == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
