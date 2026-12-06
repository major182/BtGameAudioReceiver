"""PC を、ほかの Bluetooth 機器から見つけられる状態（検出可能）にする。

Windows 11 の新しい設定の画面は「デバイスを追加する」を開いている間だけ検出可能になり、
同時に PC 自身の探索も行う。探索と重なるとゲーム機の呼び出しが届かないため、
探索をせずに検出可能にだけする昔からの機能（bthprops の Win32 API）を使う。

参照：docs/05_investigation-report.md 4章 T-6・T-7、7.1 No.1
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

# bthprops.cpl に Bluetooth の Win32 API が入っている
_bthprops = ctypes.WinDLL("bthprops.cpl")

_enable_discovery = _bthprops.BluetoothEnableDiscovery
_enable_discovery.argtypes = [wintypes.HANDLE, wintypes.BOOL]
_enable_discovery.restype = wintypes.BOOL

_enable_incoming = _bthprops.BluetoothEnableIncomingConnections
_enable_incoming.argtypes = [wintypes.HANDLE, wintypes.BOOL]
_enable_incoming.restype = wintypes.BOOL

_is_discoverable = _bthprops.BluetoothIsDiscoverable
_is_discoverable.argtypes = [wintypes.HANDLE]
_is_discoverable.restype = wintypes.BOOL

_is_connectable = _bthprops.BluetoothIsConnectable
_is_connectable.argtypes = [wintypes.HANDLE]
_is_connectable.restype = wintypes.BOOL


def set_discoverable(enabled: bool) -> bool:
    """検出可能を切り替える。成功したら True。

    検出可能にするには、接続の受け付けも有効である必要がある（Win32 API の決まり）。
    hRadio に None を渡すと、すべての Bluetooth の部品が対象になる。
    """
    if enabled:
        _enable_incoming(None, True)
    return bool(_enable_discovery(None, enabled))


def is_discoverable() -> bool:
    return bool(_is_discoverable(None))


def is_connectable() -> bool:
    return bool(_is_connectable(None))
