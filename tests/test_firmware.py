"""ファームウェアの用意（06 の 3.3）の単体テスト。DriverStore は一時フォルダーで作る。"""

import os
from pathlib import Path

import pytest

from bt_game_audio_receiver.platform.bluetooth.firmware import (
    BUMBLE_NAME,
    FirmwareNotFoundError,
    find_firmware,
    prepare_firmware,
)


def make_store(root: Path, versions: dict[str, bytes]) -> Path:
    for i, (folder, data) in enumerate(versions.items()):
        d = root / f"rtkbtfilter.inf_amd64_{folder}"
        d.mkdir(parents=True)
        f = d / "rtl8822c_mp_chip_new.dat"
        f.write_bytes(data)
        os.utime(f, (1_000_000 + i, 1_000_000 + i))  # 後ろほど新しい
    return root


def test_not_found(tmp_path: Path) -> None:
    with pytest.raises(FirmwareNotFoundError):
        find_firmware(tmp_path)


def test_picks_newest(tmp_path: Path) -> None:
    store = make_store(tmp_path / "store", {"old": b"old", "new": b"new"})
    assert find_firmware(store).read_bytes() == b"new"


def test_prepare_copies_with_bumble_name(tmp_path: Path) -> None:
    store = make_store(tmp_path / "store", {"a": b"fw1"})
    dest = prepare_firmware(tmp_path / "work", store)
    assert (dest / BUMBLE_NAME).read_bytes() == b"fw1"


def test_prepare_skips_same_and_updates_changed(tmp_path: Path) -> None:
    store = make_store(tmp_path / "store", {"a": b"fw1"})
    dest = prepare_firmware(tmp_path / "work", store)
    target = dest / BUMBLE_NAME
    os.utime(target, (1, 1))
    prepare_firmware(tmp_path / "work", store)
    assert target.stat().st_mtime == 1  # 同じ中身なら写し直さない
    (store / "rtkbtfilter.inf_amd64_a" / "rtl8822c_mp_chip_new.dat").write_bytes(b"fw2")
    prepare_firmware(tmp_path / "work", store)
    assert target.read_bytes() == b"fw2"  # 中身が変われば写し直す
