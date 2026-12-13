"""試験（#70）：戻すときに、ペアリング済みの機器の登録が消えないかを確かめる。

管理者で動かす。WinUSB に切り替えてから、新しい戻し方（元のドライバーの入れ直し）で戻し、
Windows の機器の取り付けの記録（setupapi.dev.log）に、子の機器の取り外し・取り付けが
出たかを数える。アドレスは書き出さない。

使い方（管理者の PowerShell）：
  uv run python -X utf8 scripts/q10_revert_keep_children.py <結果のファイル>
"""

import sys
import time
from pathlib import Path

from bt_game_audio_receiver.platform.driver.setupapi import SetupApiDriver

LOG = Path(r"C:\Windows\INF\setupapi.dev.log")


def main() -> None:
    out = Path(sys.argv[1])
    lines: list[str] = []

    def say(text: str) -> None:
        lines.append(text)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    driver = SetupApiDriver()
    say(f"切り替える前のドライバー：{driver.service()}")
    start = LOG.stat().st_size
    t = time.monotonic()
    driver.switch_to_winusb()
    say(f"切り替え：{time.monotonic() - t:.2f} 秒・ドライバー：{driver.service()}")
    time.sleep(3)
    mid = LOG.stat().st_size
    t = time.monotonic()
    driver.revert()
    say(f"戻し：{time.monotonic() - t:.2f} 秒・ドライバー：{driver.service()}")
    time.sleep(5)  # 子の機器が現れ直すのを待つ
    with LOG.open("rb") as f:
        f.seek(start)
        switched = f.read(mid - start).decode("utf-8", "replace")
        reverted = f.read().decode("utf-8", "replace")
    for name, text in (("切り替え", switched), ("戻し", reverted)):
        say(
            f"{name}の記録：部品ごとの取り外し {text.count('Uninstall device subtree')} 回・"
            f"子の機器の削除 {text.count('Delete Device - BTH')} 件・"
            f"音の出し先の削除 {text.count('Delete Device - SWD')} 件・"
            f"子の機器の取り付け {text.count('Device Install (Hardware initiated) - BTH')} 件"
        )
    say("終わり")


if __name__ == "__main__":
    main()
