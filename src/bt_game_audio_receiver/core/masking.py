"""記録に書く前に、機器の Bluetooth のアドレスを伏せる（C-06・F-ST-06）。

公開の場（Issue など）に記録を貼っても、機器を特定されないようにするため。
"""

import re

# 「AA:BB:CC:DD:EE:FF」の形（区切りは : か -、大文字・小文字とも。Bumble は末尾に /P などを付ける）
_ADDRESS = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")
MASK = "**:**:**:**:**:**"


def mask_addresses(text: str) -> str:
    return _ADDRESS.sub(MASK, text)
