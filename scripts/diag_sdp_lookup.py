"""調査用（T-12）：Winsock の Bluetooth の問い合わせで、相手の機能の一覧（SDP）を取り直す。

T-11 の GetRfcommServicesAsync は RFCOMM の機能だけを保存するため、
L2CAP の音の機能（A2DP ソース）は Windows に保存されなかった。
WSALookupService（NS_BTH）を、キャッシュを捨てる指定（LUP_FLUSHCACHE）で使い、
種類を限らずに問い合わせて、Windows に保存させる。

機器のアドレスは画面に出さない（公開リポジトリのため）。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

ws2 = ctypes.WinDLL("ws2_32")

NS_BTH = 16
LUP_CONTAINERS = 0x0002
LUP_RETURN_NAME = 0x0010
LUP_RETURN_TYPE = 0x0020
LUP_RETURN_BLOB = 0x0200
LUP_FLUSHCACHE = 0x1000
WSA_E_NO_MORE = 10110
WSAENOMORE = 10102


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class BLOB(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.ULONG), ("pBlobData", ctypes.POINTER(ctypes.c_ubyte))]


class WSAQUERYSETW(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("lpszServiceInstanceName", wintypes.LPWSTR),
        ("lpServiceClassId", ctypes.POINTER(GUID)),
        ("lpVersion", ctypes.c_void_p),
        ("lpszComment", wintypes.LPWSTR),
        ("dwNameSpace", wintypes.DWORD),
        ("lpNSProviderId", ctypes.c_void_p),
        ("lpszContext", wintypes.LPWSTR),
        ("dwNumberOfProtocols", wintypes.DWORD),
        ("lpafpProtocols", ctypes.c_void_p),
        ("lpszQueryString", wintypes.LPWSTR),
        ("dwNumberOfCsAddrs", wintypes.DWORD),
        ("lpcsaBuffer", ctypes.c_void_p),
        ("dwOutputFlags", wintypes.DWORD),
        ("lpBlob", ctypes.POINTER(BLOB)),
    ]


def bt_uuid(short: int) -> GUID:
    base = (0x80, 0x00, 0x00, 0x80, 0x5F, 0x9B, 0x34, 0xFB)
    return GUID(short, 0x0000, 0x1000, (ctypes.c_ubyte * 8)(*base))


L2CAP_PROTOCOL = 0x0100  # すべての機能は L2CAP の上にあるので、これで種類を限らず問い合わせられる


def address_text(address: int) -> str:
    """BLUETOOTH_ADDRESS（数値）を "(XX:XX:XX:XX:XX:XX)" の形にする。"""
    parts = [f"{(address >> (8 * i)) & 0xFF:02X}" for i in reversed(range(6))]
    return "(" + ":".join(parts) + ")"


def lookup(
    address: int, uuid_short: int = L2CAP_PROTOCOL, blobs: list[bytes] | None = None
) -> list[str]:
    """機能の一覧を問い合わせ直し、見つかった機能の名前を返す。

    blobs を渡すと、記録の生のバイト（SDP の記録そのもの）を入れて返す（T-13）。
    """
    data = ctypes.create_string_buffer(512)
    ws2.WSAStartup(0x0202, data)
    context = address_text(address)
    service = bt_uuid(uuid_short)
    query = WSAQUERYSETW()
    query.dwSize = ctypes.sizeof(query)
    query.dwNameSpace = NS_BTH
    query.lpszContext = context
    query.lpServiceClassId = ctypes.pointer(service)
    handle = wintypes.HANDLE()
    flags = LUP_FLUSHCACHE | LUP_RETURN_NAME | LUP_RETURN_TYPE | LUP_RETURN_BLOB
    if ws2.WSALookupServiceBeginW(ctypes.byref(query), flags, ctypes.byref(handle)) != 0:
        return [f"開始に失敗：{ws2.WSAGetLastError()}"]
    found: list[str] = []
    try:
        while True:
            size = wintypes.DWORD(8192)
            buffer = ctypes.create_string_buffer(size.value)
            result = ws2.WSALookupServiceNextW(handle, flags, ctypes.byref(size), buffer)
            if result != 0:
                error = ws2.WSAGetLastError()
                if error not in (WSA_E_NO_MORE, WSAENOMORE):
                    found.append(f"途中で失敗：{error}")
                break
            item = ctypes.cast(buffer, ctypes.POINTER(WSAQUERYSETW)).contents
            blob = item.lpBlob.contents.cbSize if item.lpBlob else 0
            if blobs is not None and blob:
                blobs.append(bytes(item.lpBlob.contents.pBlobData[:blob]))
            found.append(f"{item.lpszServiceInstanceName or '(名前なし)'}（記録 {blob} バイト）")
    finally:
        ws2.WSALookupServiceEnd(handle)
    return found


def record_handle(record: bytes) -> int | None:
    """記録の中から、記録の番号（属性 0x0000）を取り出す。

    Windows は CachedServices に、この番号を 8 桁の 16 進の名前として記録を保存する。
    形は「09 00 00（属性の番号 0x0000）0A（4 バイトの数）xx xx xx xx」。
    """
    mark = bytes([0x09, 0x00, 0x00, 0x0A])
    at = record.find(mark)
    if at < 0:
        return None
    return int.from_bytes(record[at + 4 : at + 8], "big")


def attributes(record: bytes) -> bytes:
    """記録（属性の並び）から、並びの印と長さを外した中身を取り出す。

    並びの印は 0x35（長さ 1 バイト）・0x36（2 バイト）・0x37（4 バイト）の3通り。
    """
    size = {0x35: 1, 0x36: 2, 0x37: 4}[record[0]]
    return record[1 + size :]


def normalize(record: bytes, handle: int) -> bytes:
    """Windows が CachedServices に保存する形（ヘッドホンの記録と同じ形）に組み直す（T-13）。

    Winsock の答えには記録の番号（属性 0x0000）が入らないため、先頭に足す。
    並びの長さは、短ければ 1 バイト（0x35）で表す。
    """
    body = attributes(record)
    if record_handle(record) is None:
        body = bytes([0x09, 0x00, 0x00, 0x0A]) + handle.to_bytes(4, "big") + body
    if len(body) < 0x100:
        return bytes([0x35, len(body)]) + body
    return bytes([0x36]) + len(body).to_bytes(2, "big") + body


def reg_text(address: int, records: list[bytes]) -> str:
    """CachedServices に記録を書き込む .reg ファイルの中身を作る（T-13）。"""
    key = (
        r"HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters"
        rf"\Devices\{address:012x}\CachedServices"
    )
    lines = ["Windows Registry Editor Version 5.00", "", f"[{key}]"]
    for number, record in enumerate(records, start=1):
        handle = record_handle(record) or (0x00010000 + number)
        data = ",".join(f"{b:02x}" for b in normalize(record, handle))
        lines.append(f'"{handle:08x}"=hex:{data}')
    return "\r\n".join(lines) + "\r\n"
