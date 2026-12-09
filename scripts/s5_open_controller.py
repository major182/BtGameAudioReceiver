"""試作（S-5-1・Q-07）：WinUSB に切り替えた内蔵の Bluetooth の部品を Bumble で開き、情報を読む。

部品を開けて、初期化（Realtek のファームウェアの読み込み）が終わり、部品の版が読めれば、
「Windows の上で Bumble が部品を直接動かせる」ことの最初の確認になる（docs/02 の 7章の2）。

使い方：scripts/README.md の「S-5 の試作」を参照
機器のアドレスは画面に出さない（CLAUDE.md 1.5）。
"""

from __future__ import annotations

import asyncio
import sys
import time

from bumble.host import Host
from bumble.transport import open_transport

# 内蔵の部品の USB の番号（ベンダー:製品）。docs/05 の Q-02 で調べたもの
DEFAULT_SPEC = "usb:0BDA:B00C"


async def run(spec: str) -> int:
    started = time.perf_counter()
    try:
        transport = await open_transport(spec)
    except Exception as error:  # 開けない理由（ドライバー・libusb）をそのまま見せる
        print(f"[失敗] 部品を開けません：{type(error).__name__}: {error}")
        print(
            "  ドライバーが WinUSB になっているかを、デバイス マネージャーで確かめてください"
        )
        return 1
    opened = time.perf_counter()
    print(f"[成功] 部品を開きました（{opened - started:.2f} 秒）")

    async with transport:
        host = Host(transport.source, transport.sink)
        try:
            # reset の中で、部品に合うドライバー（Realtek）がファームウェアを読み込む
            await asyncio.wait_for(host.reset(), timeout=30)
        except Exception as error:
            print(f"[失敗] 初期化できません：{type(error).__name__}: {error}")
            return 2
        ready = time.perf_counter()
        print(f"[成功] 初期化しました（{ready - opened:.2f} 秒）")

        version = host.local_version
        if version is not None:
            print(f"  HCI の版：{version.hci_version}")
            print(
                f"  LMP の版：{version.lmp_version}・副番号 0x{version.lmp_subversion:04X}"
            )
            print(f"  製造元の番号：0x{version.company_identifier:04X}")
    return 0


def main() -> None:
    spec = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SPEC
    sys.exit(asyncio.run(run(spec)))


if __name__ == "__main__":
    main()
