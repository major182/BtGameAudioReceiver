"""設定の保存（06 の 4章）：初回の同意（BR-03）、選んだ出し先（F-AU-03）、
出し先ごとの音量（F-AU-05）。

出し先は番号ではなく名前で覚える。番号は機器の抜き差しで変わるため。
"""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from bt_game_audio_receiver.core.audio import DEFAULT_VOLUME, MAX_VOLUME, MIN_VOLUME


@dataclass
class Settings:
    consented: bool = False  # ドライバーを切り替えることへの同意（BR-03）
    output_device_name: str = ""  # 空なら既定の出し先
    # 出し先の名前 → 音量（0〜100）。ない出し先は既定の 100（F-AU-05）
    volumes: dict[str, int] = field(default_factory=dict)

    def volume_for(self, name: str) -> int:
        return self.volumes.get(name, DEFAULT_VOLUME)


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
            volumes=_read_volumes(data.get("volumes")),
        )

    def save(self, settings: Settings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(asdict(settings), ensure_ascii=False), encoding="utf-8")


def _read_volumes(raw: object) -> dict[str, int]:
    """出し先ごとの音量を読む。形の違うもの・範囲の外の値は捨てる（その出し先は既定の音量）。"""
    if not isinstance(raw, dict):
        return {}
    return {
        str(name): v
        for name, v in raw.items()
        # True も int の仲間なので外す（手で書き換えた設定で、音量が 1 になるのを防ぐ）
        if isinstance(v, int) and not isinstance(v, bool) and MIN_VOLUME <= v <= MAX_VOLUME
    }
