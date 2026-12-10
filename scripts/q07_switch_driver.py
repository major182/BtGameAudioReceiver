"""Q-07 の試験：Windows に入っている WinUSB（winusb.inf）を部品に割り当てる・戻す。

Windows に最初から入っている Microsoft の署名つきの WinUSB を、SetupAPI（デバイス マネージャーと同じ仕組み）で
部品に割り当てる。自前の証明書を入れずに済む。結果は docs/04_investigation-plan.md の8章。

使い方（結果は同じフォルダーの result.txt にも追記する。.gitignore 済み）:
  python switch_driver.py list      … 候補の一覧だけ（権限不要。ドライバーは変えない）
  python switch_driver.py winusb    … WinUSB に切り替える（管理者）
  python switch_driver.py revert    … 部品を外して探し直させ、Windows の元のドライバーに戻す（管理者）
"""

import ctypes
import sys
import time
from ctypes import wintypes as wt
from pathlib import Path

# 部品の VID・PID（開発の PC の Realtek RTL8822C）。インスタンス ID の末尾（シリアル番号）は公開しないため、実行時に探す
DEVICE_PREFIX = "USB\\VID_0BDA&PID_B00C\\"
WINUSB_INF = r"C:\Windows\INF\winusb.inf"
USBDEVICE_CLASS = "{88bae032-5a81-49f0-bc3d-a4ff138216d6}"
LOG = Path(__file__).with_name("result.txt")

setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
newdev = ctypes.WinDLL("newdev", use_last_error=True)
cfgmgr = ctypes.WinDLL("cfgmgr32")


class GUID(ctypes.Structure):
    _fields_ = [("d1", wt.DWORD), ("d2", wt.WORD), ("d3", wt.WORD), ("d4", ctypes.c_ubyte * 8)]


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("ClassGuid", GUID), ("DevInst", wt.DWORD),
                ("Reserved", ctypes.c_void_p)]


class SP_DEVINSTALL_PARAMS_W(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("Flags", wt.DWORD), ("FlagsEx", wt.DWORD),
                ("hwndParent", wt.HWND), ("InstallMsgHandler", ctypes.c_void_p),
                ("InstallMsgHandlerContext", ctypes.c_void_p), ("FileQueue", ctypes.c_void_p),
                ("ClassInstallReserved", ctypes.c_void_p), ("Reserved", wt.DWORD),
                ("DriverPath", wt.WCHAR * 260)]


class SP_DRVINFO_DATA_V2_W(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("DriverType", wt.DWORD), ("Reserved", ctypes.c_void_p),
                ("Description", wt.WCHAR * 256), ("MfgName", wt.WCHAR * 256),
                ("ProviderName", wt.WCHAR * 256), ("DriverDate", wt.FILETIME),
                ("DriverVersion", ctypes.c_ulonglong)]


SPDIT_CLASSDRIVER = 1
DI_ENUMSINGLEINF = 0x00010000
DI_FLAGSEX_ALLOWEXCLUDEDDRVS = 0x00000800
SPDRP_CLASSGUID = 0x08
INVALID = ctypes.c_void_p(-1).value

setupapi.SetupDiCreateDeviceInfoList.restype = ctypes.c_void_p
setupapi.SetupDiCreateDeviceInfoList.argtypes = [ctypes.c_void_p, wt.HWND]
for name, args in {
    "SetupDiOpenDeviceInfoW": [ctypes.c_void_p, wt.LPCWSTR, wt.HWND, wt.DWORD, ctypes.c_void_p],
    "SetupDiGetDeviceInstallParamsW": [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
    "SetupDiSetDeviceInstallParamsW": [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
    "SetupDiBuildDriverInfoList": [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD],
    "SetupDiEnumDriverInfoW": [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p],
    "SetupDiSetDeviceRegistryPropertyW": [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD],
    "SetupDiDestroyDeviceInfoList": [ctypes.c_void_p],
}.items():
    f = getattr(setupapi, name)
    f.argtypes = args
    f.restype = wt.BOOL
newdev.DiInstallDevice.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.BOOL)]
newdev.DiInstallDevice.restype = wt.BOOL
newdev.DiUninstallDevice.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.BOOL)]
newdev.DiUninstallDevice.restype = wt.BOOL


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def check(ok: int, what: str) -> None:
    if not ok:
        raise OSError(f"{what} が失敗：エラー {ctypes.get_last_error():#x}")


def find_instance_id() -> str:
    """いまつながっている部品のインスタンス ID を、VID・PID で探す。"""
    size = wt.ULONG()
    cfgmgr.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), "USB", 0x1)  # CM_GETIDLIST_FILTER_ENUMERATOR
    buf = ctypes.create_unicode_buffer(size.value)
    if cfgmgr.CM_Get_Device_ID_ListW("USB", buf, size.value, 0x1) != 0:
        raise OSError("CM_Get_Device_ID_ListW が失敗")
    ids = [i for i in buf[:].split("\0") if i.upper().startswith(DEVICE_PREFIX)]
    if not ids:
        raise OSError("部品が見つからない")
    return ids[0]


def open_device() -> tuple[int, SP_DEVINFO_DATA]:
    hdi = setupapi.SetupDiCreateDeviceInfoList(None, None)
    if hdi == INVALID:
        raise OSError("SetupDiCreateDeviceInfoList が失敗")
    dev = SP_DEVINFO_DATA(cbSize=ctypes.sizeof(SP_DEVINFO_DATA))
    check(setupapi.SetupDiOpenDeviceInfoW(hdi, find_instance_id(), None, 0, ctypes.byref(dev)), "部品を開く")
    return hdi, dev


def winusb_nodes(hdi: int, dev: SP_DEVINFO_DATA) -> list[SP_DRVINFO_DATA_V2_W]:
    """winusb.inf だけを読ませて、部品に入れられるドライバーの候補を作る。"""
    p = SP_DEVINSTALL_PARAMS_W(cbSize=ctypes.sizeof(SP_DEVINSTALL_PARAMS_W))
    check(setupapi.SetupDiGetDeviceInstallParamsW(hdi, ctypes.byref(dev), ctypes.byref(p)), "設定を読む")
    p.Flags |= DI_ENUMSINGLEINF
    p.FlagsEx |= DI_FLAGSEX_ALLOWEXCLUDEDDRVS
    p.DriverPath = WINUSB_INF
    check(setupapi.SetupDiSetDeviceInstallParamsW(hdi, ctypes.byref(dev), ctypes.byref(p)), "設定を書く")
    check(setupapi.SetupDiBuildDriverInfoList(hdi, ctypes.byref(dev), SPDIT_CLASSDRIVER), "候補を作る")
    nodes = []
    i = 0
    while True:
        d = SP_DRVINFO_DATA_V2_W(cbSize=ctypes.sizeof(SP_DRVINFO_DATA_V2_W))
        if not setupapi.SetupDiEnumDriverInfoW(hdi, ctypes.byref(dev), SPDIT_CLASSDRIVER, i, ctypes.byref(d)):
            break
        nodes.append(d)
        i += 1
    return nodes


def set_class_usbdevice(hdi: int, dev: SP_DEVINFO_DATA) -> None:
    """部品の種類を「USB デバイス」にする（winusb.inf はこの種類のドライバーなので、候補に出すため）。"""
    buf = ctypes.create_unicode_buffer(USBDEVICE_CLASS)
    check(setupapi.SetupDiSetDeviceRegistryPropertyW(hdi, ctypes.byref(dev), SPDRP_CLASSGUID,
                                                     buf, ctypes.sizeof(buf)), "種類を変える")


def cmd_list(change_class: bool) -> None:
    hdi, dev = open_device()
    try:
        if change_class:
            set_class_usbdevice(hdi, dev)
        nodes = winusb_nodes(hdi, dev)
        log(f"候補 {len(nodes)} 件：" + "、".join(f"{n.Description}（{n.ProviderName}）" for n in nodes))
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdi)


def cmd_winusb() -> None:
    t0 = time.perf_counter()
    hdi, dev = open_device()
    try:
        nodes = winusb_nodes(hdi, dev)
        if not nodes:
            log("候補なし。部品の種類を USB デバイスに変えてから探し直す")
            set_class_usbdevice(hdi, dev)
            setupapi.SetupDiDestroyDeviceInfoList(hdi)
            hdi, dev = open_device()
            nodes = winusb_nodes(hdi, dev)
        node = next(n for n in nodes if "WinUsb" in n.Description)
        log(f"入れる：{node.Description}（{node.ProviderName}）")
        reboot = wt.BOOL(0)
        check(newdev.DiInstallDevice(None, hdi, ctypes.byref(dev), ctypes.byref(node), 0, ctypes.byref(reboot)), "入れる")
        log(f"WinUSB への切り替え：{time.perf_counter() - t0:.2f} 秒（再起動が要る：{bool(reboot.value)}）")
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdi)


def cmd_revert() -> None:
    t0 = time.perf_counter()
    hdi, dev = open_device()
    try:
        reboot = wt.BOOL(0)
        check(newdev.DiUninstallDevice(None, hdi, ctypes.byref(dev), 0, ctypes.byref(reboot)), "外す")
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdi)
    root = wt.DWORD()
    if cfgmgr.CM_Locate_DevNodeW(ctypes.byref(root), None, 0) != 0:
        raise OSError("CM_Locate_DevNodeW が失敗")
    cfgmgr.CM_Reenumerate_DevNode(root, 0x1)  # CM_REENUMERATE_SYNCHRONOUS：探し終わるまで待つ
    log(f"戻し：{time.perf_counter() - t0:.2f} 秒")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "list"
    try:
        {"list": lambda: cmd_list(False), "winusb": cmd_winusb, "revert": cmd_revert}[mode]()
    except Exception as e:  # noqa: BLE001 試験の道具なので、何が起きたかを記録して終える
        log(f"{mode}：失敗 {e!r}")
        sys.exit(1)
