"""設定の保存（06 の 4章）：初回の同意（BR-03）と、選んだ出し先（F-AU-03）。

出し先は番号ではなく名前で覚える。番号は機器の抜き差しで変わるため。
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class Settings:
    consented: bool = False  # ドライバーを切り替えることへの同意（BR-03）
    output_device_name: str = ""  # 空なら既定の出し先


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> Settings:
        """読む。ない・壊れているときは既定の値（同意は取り直す）。"""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return Settings()
        if not isinstance(data, dict):
            return Settings()
        return Settings(
            consented=data.get("consented") is True,
            output_device_name=str(data.get("output_device_name", "")),
        )

    def save(self, settings: Settings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(asdict(settings), ensure_ascii=False), encoding="utf-8")
