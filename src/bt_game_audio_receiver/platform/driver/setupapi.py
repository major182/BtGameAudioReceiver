"""Windows の SetupAPI を呼んで、部品のドライバーを切り替える・戻す（06 の 3.1・Q-07）。

Windows に最初から入っている Microsoft の署名つきの WinUSB（winusb.inf）を、
デバイス マネージャーの「一覧から選ぶ」と同じ仕組みで部品に割り当てる。
自前の証明書を PC に入れずに済む（04 の8章：切り替え 0.60 秒・戻し 2.89 秒）。

Windows の関数を直接呼ぶ薄い層なので、単体テストでは差し替え、実機で確かめる
（03 の IT。カバレッジの対象から外す理由は pyproject.toml）。
"""

import ctypes
import logging
import time
from ctypes import wintypes as wt

# 部品の VID・PID（開発の PC の Realtek RTL8822C）。
# インスタンス ID の末尾（シリアル番号）は実行時に探す
DEVICE_PREFIX = "USB\\VID_0BDA&PID_B00C\\"
WINUSB_INF = r"C:\Windows\INF\winusb.inf"
USBDEVICE_CLASS = "{88bae032-5a81-49f0-bc3d-a4ff138216d6}"  # 「USB デバイス」の種類

_SPDIT_CLASSDRIVER = 1
_DI_ENUMSINGLEINF = 0x00010000
_DI_FLAGSEX_ALLOWEXCLUDEDDRVS = 0x00000800
_SPDRP_SERVICE = 0x04
_SPDRP_CLASSGUID = 0x08
_CM_GETIDLIST_FILTER_ENUMERATOR = 0x1
_CM_REENUMERATE_SYNCHRONOUS = 0x1
_INVALID_HANDLE = ctypes.c_void_p(-1).value

logger = logging.getLogger(__name__)


class DeviceNotFoundError(OSError):
    """部品が見つからない。"""


class DeviceInUseError(OSError):
    """WinUSB を入れたが、元のドライバーが外れきらなかった（Windows が部品を使っている。#53）。"""


class _GUID(ctypes.Structure):
    _fields_ = [
        ("d1", wt.DWORD),
        ("d2", wt.WORD),
        ("d3", wt.WORD),
        ("d4", ctypes.c_ubyte * 8),
    ]


class _DevInfoData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("ClassGuid", _GUID),
        ("DevInst", wt.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class _DevInstallParams(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("Flags", wt.DWORD),
        ("FlagsEx", wt.DWORD),
        ("hwndParent", wt.HWND),
        ("InstallMsgHandler", ctypes.c_void_p),
        ("InstallMsgHandlerContext", ctypes.c_void_p),
        ("FileQueue", ctypes.c_void_p),
        ("ClassInstallReserved", ctypes.c_void_p),
        ("Reserved", wt.DWORD),
        ("DriverPath", wt.WCHAR * 260),
    ]


class _DrvInfoData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("DriverType", wt.DWORD),
        ("Reserved", ctypes.c_void_p),
        ("Description", wt.WCHAR * 256),
        ("MfgName", wt.WCHAR * 256),
        ("ProviderName", wt.WCHAR * 256),
        ("DriverDate", wt.FILETIME),
        ("DriverVersion", ctypes.c_ulonglong),
    ]


def _load() -> tuple[ctypes.WinDLL, ctypes.WinDLL, ctypes.WinDLL]:
    """DLL を読み、関数の引数の型を決める（型を決めないと 64 ビットのハンドルが壊れる）。"""
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    newdev = ctypes.WinDLL("newdev", use_last_error=True)
    cfgmgr = ctypes.WinDLL("cfgmgr32")
    p = ctypes.c_void_p
    setupapi.SetupDiCreateDeviceInfoList.restype = p
    setupapi.SetupDiCreateDeviceInfoList.argtypes = [p, wt.HWND]
    for name, args in {
        "SetupDiOpenDeviceInfoW": [p, wt.LPCWSTR, wt.HWND, wt.DWORD, p],
        "SetupDiGetDeviceInstallParamsW": [p, p, p],
        "SetupDiSetDeviceInstallParamsW": [p, p, p],
        "SetupDiBuildDriverInfoList": [p, p, wt.DWORD],
        "SetupDiEnumDriverInfoW": [p, p, wt.DWORD, wt.DWORD, p],
        "SetupDiSetDeviceRegistryPropertyW": [p, p, wt.DWORD, p, wt.DWORD],
        "SetupDiGetDeviceRegistryPropertyW": [p, p, wt.DWORD, p, p, wt.DWORD, p],
        "SetupDiDestroyDeviceInfoList": [p],
    }.items():
        f = getattr(setupapi, name)
        f.argtypes = args
        f.restype = wt.BOOL
    newdev.DiInstallDevice.argtypes = [wt.HWND, p, p, p, wt.DWORD, ctypes.POINTER(wt.BOOL)]
    newdev.DiInstallDevice.restype = wt.BOOL
    newdev.DiUninstallDevice.argtypes = [wt.HWND, p, p, wt.DWORD, ctypes.POINTER(wt.BOOL)]
    newdev.DiUninstallDevice.restype = wt.BOOL
    return setupapi, newdev, cfgmgr


def _check(ok: int, what: str) -> None:
    if not ok:
        raise OSError(f"{what}に失敗しました（エラー {ctypes.get_last_error():#x}）")


class SetupApiDriver:
    """部品のドライバーを WinUSB に切り替える・戻す。管理者の権限で使う。"""

    def __init__(self) -> None:
        self._setupapi, self._newdev, self._cfgmgr = _load()

    def find_instance_id(self) -> str:
        """いまつながっている部品のインスタンス ID を、VID・PID で探す。"""
        size = wt.ULONG()
        self._cfgmgr.CM_Get_Device_ID_List_SizeW(
            ctypes.byref(size), "USB", _CM_GETIDLIST_FILTER_ENUMERATOR
        )
        buf = ctypes.create_unicode_buffer(size.value)
        if self._cfgmgr.CM_Get_Device_ID_ListW(
            "USB", buf, size.value, _CM_GETIDLIST_FILTER_ENUMERATOR
        ):
            raise OSError("部品の一覧を読めませんでした")
        for instance_id in ctypes.wstring_at(buf, size.value).split("\0"):
            if instance_id.upper().startswith(DEVICE_PREFIX):
                return instance_id
        raise DeviceNotFoundError("内蔵の Bluetooth が見つかりません")

    def _open(self) -> tuple[int, _DevInfoData]:
        hdi = self._setupapi.SetupDiCreateDeviceInfoList(None, None)
        if hdi == _INVALID_HANDLE:
            raise OSError("部品の情報の入れ物を作れませんでした")
        dev = _DevInfoData(cbSize=ctypes.sizeof(_DevInfoData))
        ok = self._setupapi.SetupDiOpenDeviceInfoW(
            hdi, self.find_instance_id(), None, 0, ctypes.byref(dev)
        )
        if not ok:
            self._setupapi.SetupDiDestroyDeviceInfoList(hdi)
            _check(ok, "部品を開くの")
        return hdi, dev

    def _winusb_node(self, hdi: int, dev: _DevInfoData) -> _DrvInfoData | None:
        """winusb.inf だけを読ませて、WinUSB の候補を探す。"""
        params = _DevInstallParams(cbSize=ctypes.sizeof(_DevInstallParams))
        api = self._setupapi
        _check(
            api.SetupDiGetDeviceInstallParamsW(hdi, ctypes.byref(dev), ctypes.byref(params)),
            "設定の読み取り",
        )
        params.Flags |= _DI_ENUMSINGLEINF
        params.FlagsEx |= _DI_FLAGSEX_ALLOWEXCLUDEDDRVS
        params.DriverPath = WINUSB_INF
        _check(
            api.SetupDiSetDeviceInstallParamsW(hdi, ctypes.byref(dev), ctypes.byref(params)),
            "設定の書き込み",
        )
        _check(
            api.SetupDiBuildDriverInfoList(hdi, ctypes.byref(dev), _SPDIT_CLASSDRIVER),
            "候補の作成",
        )
        i = 0
        while True:
            node = _DrvInfoData(cbSize=ctypes.sizeof(_DrvInfoData))
            if not api.SetupDiEnumDriverInfoW(
                hdi, ctypes.byref(dev), _SPDIT_CLASSDRIVER, i, ctypes.byref(node)
            ):
                return None
            if "WinUsb" in node.Description:
                return node
            i += 1

    def switch_to_winusb(self) -> None:
        """WinUSB に切り替える。

        WinUSB は「USB デバイス」の種類のドライバーなので、部品の種類（Bluetooth）のままでは
        候補に出ない。種類を書き換えてから候補を作る（デバイス マネージャーで
        「互換性のあるハードウェアを表示」を外すのと同じ）。
        """
        hdi, dev = self._open()
        try:
            node = self._winusb_node(hdi, dev)
            if node is None:
                buf = ctypes.create_unicode_buffer(USBDEVICE_CLASS)
                _check(
                    self._setupapi.SetupDiSetDeviceRegistryPropertyW(
                        hdi, ctypes.byref(dev), _SPDRP_CLASSGUID, buf, ctypes.sizeof(buf)
                    ),
                    "部品の種類の書き換え",
                )
                self._setupapi.SetupDiDestroyDeviceInfoList(hdi)
                hdi, dev = self._open()
                node = self._winusb_node(hdi, dev)
            if node is None:
                raise OSError("WinUSB の候補が見つかりませんでした")
            reboot = wt.BOOL(0)
            _check(
                self._newdev.DiInstallDevice(
                    None, hdi, ctypes.byref(dev), ctypes.byref(node), 0, ctypes.byref(reboot)
                ),
                "WinUSB の割り当て",
            )
            # Windows がスピーカーなどで Bluetooth を使っていると、音のエンジンが部品の取り外しを
            # 止め、「再起動が要る」と返る。このままでは WinUSB で開けない（LIBUSB_ERROR_ACCESS）
            if reboot.value:
                raise DeviceInUseError("Windows が部品を使っていて、切り替えが終わりませんでした")
        finally:
            self._setupapi.SetupDiDestroyDeviceInfoList(hdi)

    def service(self) -> str:
        """部品にいま入っているドライバーのサービスの名前（WinUSB なら「WinUSB」）。"""
        hdi, dev = self._open()
        try:
            buf = ctypes.create_unicode_buffer(256)
            ok = self._setupapi.SetupDiGetDeviceRegistryPropertyW(
                hdi, ctypes.byref(dev), _SPDRP_SERVICE, None, buf, ctypes.sizeof(buf), None
            )
            return buf.value if ok else ""
        finally:
            self._setupapi.SetupDiDestroyDeviceInfoList(hdi)

    def revert(self) -> None:
        """Windows のドライバーに戻す（#70）。

        まず、部品はそのままにして、Windows に一番合うドライバー（Realtek）を入れ直させる。
        部品を取り外すと、その下のペアリング済みの機器の登録（音楽・リモコン・通話・音の出し先）
        まで消え、次にイヤホンをつないだとき Windows が「セットアップ」し直すため。
        入れ直せない・WinUSB のまま残るときだけ、部品を外して探し直させる（必ず戻すため）。
        """
        try:
            self._reinstall_best_driver()
            service = self.service().lower()
            # 名前を読めない（""）ときは、ドライバーが入っていない恐れがあるので戻せたとみなさない
            if service and service != "winusb":
                return
            logger.warning("入れ直した後のドライバーが %r でした。部品を外して戻します", service)
        except OSError:
            logger.warning("ドライバーを入れ直せませんでした。部品を外して戻します", exc_info=True)
        self._uninstall_and_rescan()

    def _reinstall_best_driver(self) -> None:
        hdi, dev = self._open()
        try:
            reboot = wt.BOOL(0)
            # 入れるドライバーを渡さないと、Windows が持っている中から一番合うものを選ぶ
            # （WinUSB は、部品の ID に合う候補ではないので選ばれない）
            _check(
                self._newdev.DiInstallDevice(
                    None, hdi, ctypes.byref(dev), None, 0, ctypes.byref(reboot)
                ),
                "元のドライバーの入れ直し",
            )
            # 「再起動が要る」は、Windows が部品を使っていて入れ直しが終わっていない印。
            # 外して探し直すほうへ回す（切り替えの DeviceInUseError と同じ見分け方）
            if reboot.value:
                raise OSError("元のドライバーの入れ直しに再起動が要ると返りました")
        finally:
            self._setupapi.SetupDiDestroyDeviceInfoList(hdi)
        self._wait_present()

    def _uninstall_and_rescan(self) -> None:
        """部品を外して Windows に探し直させる。順位の高い Realtek のドライバーが自動で入る。"""
        hdi, dev = self._open()
        try:
            reboot = wt.BOOL(0)
            _check(
                self._newdev.DiUninstallDevice(
                    None, hdi, ctypes.byref(dev), 0, ctypes.byref(reboot)
                ),
                "部品の取り外し",
            )
        finally:
            self._setupapi.SetupDiDestroyDeviceInfoList(hdi)
        root = wt.DWORD()
        if self._cfgmgr.CM_Locate_DevNodeW(ctypes.byref(root), None, 0):
            raise OSError("部品の探し直しを始められませんでした")
        self._cfgmgr.CM_Reenumerate_DevNode(root, _CM_REENUMERATE_SYNCHRONOUS)
        self._wait_present()

    def _wait_present(self) -> None:
        # 入れ直し・探し直しの直後は部品がまだ見えないことがあるので、少し待って確かめる
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                self.find_instance_id()
                return
            except DeviceNotFoundError:
                time.sleep(0.2)
        raise DeviceNotFoundError("戻した後、部品が見つかりません")
