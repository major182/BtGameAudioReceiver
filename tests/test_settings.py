"""設定の保存（BR-03・F-AU-03）の単体テスト。"""

from pathlib import Path

import pytest

from bt_game_audio_receiver.platform.store.settings import Settings, SettingsStore


def test_defaults_when_missing(tmp_path: Path) -> None:
    assert SettingsStore(tmp_path / "none.json").load() == Settings()


def test_save_and_load(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "new" / "settings.json")
    store.save(Settings(consented=True, output_device_name="ヘッドホン"))
    assert store.load() == Settings(True, "ヘッドホン")


@pytest.mark.parametrize("content", ["{壊れた", "[]", '{"consented": "yes"}'])
def test_broken_file_asks_consent_again(tmp_path: Path, content: str) -> None:
    """壊れている・形が違うときは、同意を取り直す（勝手に同意したことにしない）。"""
    p = tmp_path / "settings.json"
    p.write_text(content, encoding="utf-8")
    assert SettingsStore(p).load().consented is False
