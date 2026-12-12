"""Windows の Bluetooth のオン・オフ（無線の API：Windows.Devices.Radios。06 の 3.1・#53）。

設定画面の「Bluetooth」のスイッチと同じ仕組み。管理者の権限は要らない。
切り替える前にオフにすると、Windows がつないでいたスピーカーやイヤホンを正規の手順で切り、
音のエンジン（audiodg.exe）が部品を手放す。手放さないまま切り替えると、元のドライバーが
外れきらず、WinUSB で部品を開けない（LIBUSB_ERROR_ACCESS）。

**COM の部屋（アパートメント）**：WinRT を使うスレッドは、使う前に自分で COM を初期化する
（Microsoft の決まり）。初期化しないと、ほかのスレッドが作ったマルチスレッドの部屋（MTA）に
暗黙に乗るだけになる。そのスレッドが終わって MTA が消えると、PyWinRT が取っておいた窓口が
壊れ、次に使ったときにプロセスが落ちる（access violation。#55：中継の後の停止で起きた）。

Windows の関数を呼ぶ薄い層なので、単体テストでは Session に差し替えを渡し、実機で確かめる
（カバレッジの対象から外す理由は pyproject.toml）。
"""

import asyncio
import contextlib
import threading
import time

from winrt.runtime import ApartmentType, init_apartment
from winrt.windows.devices.radios import Radio, RadioAccessStatus, RadioKind, RadioState

# スレッドごとに、COM を初期化したかを覚える（初期化はスレッドが続く間、解かない）
_apartment = threading.local()


def ensure_apartment() -> None:
    """呼んだスレッドで COM を初期化する（まだなら MTA に入る）。2回目からは何もしない。"""
    if getattr(_apartment, "ready", False):
        return
    # すでに別の部屋（STA。画面のスレッドなど）で初期化済みなら断られる。その部屋が続く間は使える
    with contextlib.suppress(OSError):
        init_apartment(ApartmentType.MULTI_THREADED)
    _apartment.ready = True


class WinRadio:
    """Bluetooth の無線を読む・切り替える。部品が見つからないときは None・False を返す。"""

    async def _find(self, wait: float) -> Radio | None:
        # Windows に戻した直後は、部品がまだ探し直しの途中で無線が見えないことがあるので待つ
        ensure_apartment()
        deadline = time.monotonic() + wait
        while True:
            if await Radio.request_access_async() == RadioAccessStatus.ALLOWED:
                for radio in await Radio.get_radios_async():
                    if radio.kind == RadioKind.BLUETOOTH:
                        return radio
            if time.monotonic() >= deadline:
                return None
            await asyncio.sleep(0.5)

    async def is_on(self) -> bool | None:
        """オンなら True、オフなら False、無線が見つからなければ None。

        「もう一度」は係が戻した直後に呼ばれ、無線がまだ見えないことがあるので、少し待つ。
        """
        radio = await self._find(3)
        return None if radio is None else radio.state == RadioState.ON

    async def set_on(self, on: bool) -> bool:
        """オン・オフにする。できたら True。"""
        radio = await self._find(10)
        if radio is None:
            return False
        status = await radio.set_state_async(RadioState.ON if on else RadioState.OFF)
        return status == RadioAccessStatus.ALLOWED
