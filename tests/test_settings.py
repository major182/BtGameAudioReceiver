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


def test_volumes_are_saved_per_output(tmp_path: Path) -> None:
    """出し先ごとの音量を保存して読み直す。覚えていない出し先は 100（F-AU-05）。"""
    store = SettingsStore(tmp_path / "settings.json")
    store.save(Settings(volumes={"G435": 30, "ヘッドホン (JVC)": 0}))
    loaded = store.load()
    assert loaded.volume_for("G435") == 30
    assert loaded.volume_for("ヘッドホン (JVC)") == 0
    assert loaded.volume_for("スピーカー") == 100


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        ('"30"', {}),
        ('{"a": 0, "b": 100}', {"a": 0, "b": 100}),
        ('{"a": -1, "b": 101}', {}),
        ('{"a": true, "b": "50", "c": 50.0, "d": null}', {}),
    ],
)
def test_broken_volumes_are_dropped(tmp_path: Path, raw: str, kept: dict[str, int]) -> None:
    """形の違う音量・範囲の外の値は捨てる（境界値 0・100 は残す）。ほかの設定は読める。"""
    p = tmp_path / "settings.json"
    p.write_text(f'{{"consented": true, "volumes": {raw}}}', encoding="utf-8")
    loaded = SettingsStore(p).load()
    assert loaded.consented is True
    assert loaded.volumes == kept
