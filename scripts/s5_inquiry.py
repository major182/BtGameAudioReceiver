"""試作（S-5 の2）：Bumble で周りの Classic の機器を探し、名前と CoD だけを出す（アドレスは出さない）。

使い方：python s5_inquiry.py <つなぎにいく相手の名前>
"""

import asyncio
import sys
from pathlib import Path

# 名前が一致した機器のアドレスを phone_addr.txt に書く（画面には出さない。ファイルはコミットしない）
TARGET = sys.argv[1] if len(sys.argv) > 1 else ""

from bumble.device import Device
from bumble.transport import open_transport


async def main() -> None:
    async with await open_transport("usb:0BDA:B00C") as (source, sink):
        # アドレスは架空のもの（Classic では部品の本当のアドレスが使われる）
        device = Device.with_hci("probe", "F0:F1:F2:F3:F4:F5", source, sink)
        device.classic_enabled = True
        found: dict[str, str] = {}

        def on_inquiry_result(address, class_of_device, data, rssi):
            name = data.get(0x09) if hasattr(data, "get") else None
            if name in (TARGET, TARGET.encode()):
                Path("phone_addr.txt").write_text(str(address).replace("/P", ""))
            found[str(address)] = (
                f"CoD=0x{class_of_device:06X} RSSI={rssi} 名前={name!r}"
            )

        device.on("inquiry_result", on_inquiry_result)
        await device.power_on()
        await device.start_discovery()
        await asyncio.sleep(15)
        await device.stop_discovery()
        print(f"見つかった機器：{len(found)} 台")
        for info in found.values():
            print("  " + info)


asyncio.run(main())
