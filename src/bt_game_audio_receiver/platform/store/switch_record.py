"""「切り替えたまま」の記録（06 の 3.1・BR-02・NF-RL-01）。

切り替える前に書き、戻せたら消す。ツールが途中で落ちても記録が残るので、
次に起動したとき、先に戻せる。
"""

from pathlib import Path


class SwitchRecord:
    def __init__(self, path: Path) -> None:
        self.path = path

    def mark(self) -> None:
        """切り替える前に書く（切り替えの途中で落ちても戻せるように、先に書く）。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("switched\n", encoding="utf-8")

    def clear(self) -> None:
        """戻せたら消す。"""
        self.path.unlink(missing_ok=True)

    def exists(self) -> bool:
        return self.path.exists()
