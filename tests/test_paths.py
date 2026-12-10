"""保存先の決め方（06 の 4章・NF-OP-02）の単体テスト。"""

import sys
from pathlib import Path

import pytest

from bt_game_audio_receiver.platform.store import paths


def test_release_dir_has_plain_name() -> None:
    assert paths.app_dir("C:/AppData", dev=False) == Path("C:/AppData/BtGameAudioReceiver")


def test_dev_dir_has_dev_suffix() -> None:
    assert paths.app_dir("C:/AppData", dev=True) == Path("C:/AppData/BtGameAudioReceiver-dev")


def test_reads_appdata_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", "D:/x")
    assert paths.app_dir(dev=False) == Path("D:/x/BtGameAudioReceiver")


def test_missing_appdata_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APPDATA", raising=False)
    with pytest.raises(RuntimeError):
        paths.app_dir(dev=False)


def test_is_dev_when_not_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert paths.is_dev() is True
    assert paths.app_dir("C:/a").name.endswith("-dev")


def test_is_release_when_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    """PyInstaller の実行ファイルは sys.frozen が真になる。"""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert paths.is_dev() is False


def test_sub_paths() -> None:
    root = Path("C:/r")
    assert paths.keys_file(root) == root / "keys.json"
    assert paths.logs_dir(root) == root / "logs"
    assert paths.firmware_dir(root) == root / "firmware"
