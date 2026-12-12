"""Windows の音の出し先が Bluetooth の機器かを調べ、その機器のアドレスを返す（06 の 3.5・#58）。

出し先の一覧は Windows の音の出し先のまま出す（利用者の決定）。Bluetooth の機器の出し先
（例：「ヘッドホン（イヤホンの名前）」）が選ばれていたら、開始と同時にその機器への中継へ切り替える。

音の出し先と Bluetooth の機器は、Windows の機器の管理（PnP）で同じコンテナー ID
（1台の機器を表す番号）を持つ。名前の文字で探すより確か（名前は言語や役割で変わる）。
Bluetooth をオフにすると出し先は消えるので、オフにする前に調べる。

判断の部分（match_outputs・address_from_instance_id）は単体テストで確かめる。
Windows の関数を呼ぶ部分（_list_present）は実機で確かめる（pragma: no cover）。
"""

import ctypes
import re
from ctypes import wintypes as wt

# 機器の種類（デバイス セットアップ クラス）
AUDIO_ENDPOINT_CLASS = "{c166523c-fe0c-4a94-a586-f1a80cfbbf3e}"
BLUETOOTH_CLASS = "{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}"

# Bluetooth の機器の本体のインスタンス ID：BTHENUM\DEV_<12 桁のアドレス>\...
_BT_DEVICE = re.compile(r"^BTHENUM\\DEV_([0-9A-F]{12})\\", re.IGNORECASE)


def address_from_instance_id(instance_id: str) -> str | None:
    """Bluetooth の機器の本体なら、アドレスを「AA:BB:CC:DD:EE:FF」の形で返す。違えば None。"""
    m = _BT_DEVICE.match(instance_id)
    if m is None:
        return None
    hex12 = m.group(1).upper()
    return ":".join(hex12[i : i + 2] for i in range(0, 12, 2))


def match_outputs(
    endpoints: list[tuple[str, str]], bt_devices: list[tuple[str, str]]
) -> dict[str, str]:
    """出し先の名前 → アドレス。

    endpoints は (出し先の名前, コンテナー ID)、bt_devices は (インスタンス ID, コンテナー ID)。

    Bluetooth の機器の本体と同じコンテナー ID を持つ出し先だけを返す。
    """
    by_container: dict[str, str] = {}
    for instance_id, container in bt_devices:
        address = address_from_instance_id(instance_id)
        if address is not None and container:
            by_container[container.lower()] = address
    return {
        name: by_container[container.lower()]
        for name, container in endpoints
        if container and container.lower() in by_container
    }


def find_bluetooth_output(name: str) -> str | None:  # pragma: no cover  実際の機器が要る
    """出し先の名前が Bluetooth の機器なら、そのアドレスを返す。違う・調べられなければ None。"""
    try:
        endpoints = _list_present(AUDIO_ENDPOINT_CLASS, want_name=True)
        bt_devices = _list_present(BLUETOOTH_CLASS, want_name=False)
    except OSError:
        return None
    return match_outputs(endpoints, bt_devices).get(name)


# ---- ここから下は Windows の SetupAPI を呼ぶ薄い層 ----


class _GUID(ctypes.Structure):
    _fields_ = [
        ("d1", wt.DWORD),
        ("d2", wt.WORD),
        ("d3", wt.WORD),
        ("d4", ctypes.c_ubyte * 8),
    ]


class _DevPropKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wt.ULONG)]


class _DevInfoData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("ClassGuid", _GUID),
        ("DevInst", wt.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


def _guid(text: str) -> _GUID:  # pragma: no cover  実際の機器が要る
    g = _GUID()
    ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
    return g


def _guid_text(g: _GUID) -> str:  # pragma: no cover  実際の機器が要る
    d4 = bytes(g.d4)
    return f"{{{g.d1:08x}-{g.d2:04x}-{g.d3:04x}-{d4[:2].hex()}-{d4[2:].hex()}}}"


# DEVPKEY_Device_ContainerId・DEVPKEY_Device_FriendlyName
_CONTAINER_ID = ("{8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c}", 2)
_FRIENDLY_NAME = ("{a45c254e-df1c-4efd-8020-67d146a850e0}", 14)
_DIGCF_PRESENT = 0x2


def _list_present(
    class_guid: str, want_name: bool
) -> list[tuple[str, str]]:  # pragma: no cover  実際の機器が要る
    """つながっている機器の (名前かインスタンス ID, コンテナー ID) の一覧。"""
    api = ctypes.WinDLL("setupapi", use_last_error=True)
    p = ctypes.c_void_p
    api.SetupDiGetClassDevsW.restype = p
    api.SetupDiGetClassDevsW.argtypes = [p, wt.LPCWSTR, wt.HWND, wt.DWORD]
    api.SetupDiEnumDeviceInfo.argtypes = [p, wt.DWORD, p]
    api.SetupDiEnumDeviceInfo.restype = wt.BOOL
    api.SetupDiGetDevicePropertyW.argtypes = [p, p, p, p, p, wt.DWORD, p, wt.DWORD]
    api.SetupDiGetDevicePropertyW.restype = wt.BOOL
    api.SetupDiGetDeviceInstanceIdW.argtypes = [p, p, p, wt.DWORD, p]
    api.SetupDiGetDeviceInstanceIdW.restype = wt.BOOL
    api.SetupDiDestroyDeviceInfoList.argtypes = [p]

    cls = _guid(class_guid)
    hdi = api.SetupDiGetClassDevsW(ctypes.byref(cls), None, None, _DIGCF_PRESENT)
    if hdi in (None, ctypes.c_void_p(-1).value):
        raise OSError("機器の一覧を読めませんでした")

    def prop(dev: _DevInfoData, key: tuple[str, int]) -> bytes | None:
        k = _DevPropKey(_guid(key[0]), key[1])
        kind = wt.ULONG()
        buf = ctypes.create_string_buffer(1024)
        if not api.SetupDiGetDevicePropertyW(
            hdi, ctypes.byref(dev), ctypes.byref(k), ctypes.byref(kind), buf, 1024, None, 0
        ):
            return None
        return buf.raw

    out: list[tuple[str, str]] = []
    try:
        i = 0
        while True:
            dev = _DevInfoData()
            dev.cbSize = ctypes.sizeof(_DevInfoData)
            if not api.SetupDiEnumDeviceInfo(hdi, i, ctypes.byref(dev)):
                break
            i += 1
            raw = prop(dev, _CONTAINER_ID)
            if raw is None:
                continue
            container = _guid_text(_GUID.from_buffer_copy(raw[: ctypes.sizeof(_GUID)]))
            if want_name:
                name_raw = prop(dev, _FRIENDLY_NAME)
                if name_raw is None:
                    continue
                label = name_raw.decode("utf-16-le").split("\0", 1)[0]
            else:
                ibuf = ctypes.create_unicode_buffer(512)
                if not api.SetupDiGetDeviceInstanceIdW(hdi, ctypes.byref(dev), ibuf, 512, None):
                    continue
                label = ibuf.value
            out.append((label, container))
    finally:
        api.SetupDiDestroyDeviceInfoList(hdi)
    return out
