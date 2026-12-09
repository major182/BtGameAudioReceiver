"""試作：見つけられる状態にした後、部品の設定を読み返し、そのまま待つ（スマホから探させる）。アドレスは出さない。"""

import asyncio
import sys

from bumble import hci
from bumble.device import Device, DeviceConfiguration
from bumble.transport import open_transport

WAIT = int(sys.argv[1]) if len(sys.argv) > 1 else 60


async def read(device, op_code, label):
    """命令の番号を直接指定して送り、返ってきた値（先頭の結果の1バイトを除く）を16進で出す。"""
    try:
        response = await device.host.send_command(
            hci.HCI_Command(op_code=op_code), check_result=False
        )
        params = response.return_parameters
        raw = (
            bytes(params)
            if isinstance(params, (bytes, bytearray))
            else getattr(params, "__dict__", params)
        )
        print(f"{label}：{raw.hex(' ') if isinstance(raw, bytes) else raw}")
    except Exception as error:
        print(f"{label}：読めない（{type(error).__name__}: {error}）")


async def main() -> None:
    async with await open_transport("usb:0BDA:B00C") as (source, sink):
        config = DeviceConfiguration()
        config.name = "BtProbe"
        config.class_of_device = 0x240414
        config.classic_enabled = True
        config.le_enabled = False
        device = Device.from_config_with_hci(config, source, sink)
        await device.power_on()
        if len(sys.argv) > 2 and sys.argv[2] == "dense":
            # 探索に応える窓を間隔いっぱいにする（ずっと耳を傾ける）
            await device.host.send_command(
                hci.HCI_Write_Inquiry_Scan_Activity_Command(
                    inquiry_scan_interval=0x0012, inquiry_scan_window=0x0012
                ),
                check_result=True,
            )
            print("探索に応える窓を、間隔いっぱいにしました")
        await device.set_discoverable(True)
        await device.set_connectable(True)

        await read(device, 0x0C19, "見つけられる・つなげられる状態（3 なら両方）")
        await read(device, 0x0C1D, "探索に応える間隔（間隔・窓。0.625ms 単位）")
        await read(device, 0x0C42, "探索に応える方式（1 なら交互）")
        await read(device, 0x0C39, "応える探索の種類（0x9E8B33 が一般）")
        await read(device, 0x0C1B, "接続に応える間隔")
        await read(device, 0x0C23, "機器の種類（CoD）")
        await read(device, 0x0C14, "名前（先頭だけ）")
        print(f"このまま {WAIT} 秒待ちます。スマホから探してください", flush=True)
        await asyncio.sleep(WAIT)


asyncio.run(main())
