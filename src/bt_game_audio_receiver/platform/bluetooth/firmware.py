"""部品のファームウェアを用意する（06 の 3.3・C-04）。

Realtek の部品は起動のたびにファームウェアの読み込みが要る。Linux で公開されている最新の版は
Bumble 0.0.236 で読めないため、PC にある Windows の Realtek のドライバーに同梱のファイルを
ドライバーの保管場所（DriverStore）から探して使う。ツールにはファームウェアを同梱しない。
"""

import shutil
from pathlib import Path

DRIVER_STORE = Path(r"C:\Windows\System32\DriverStore\FileRepository")
# Windows のドライバーの中のファイル名と、Bumble が探す名前
SOURCE_PATTERN = "rtkbtfilter.inf_*/rtl8822c_mp_chip_new.dat"
BUMBLE_NAME = "rtl8822cu_fw.bin"


class FirmwareNotFoundError(FileNotFoundError):
    """ファームウェアが見つからない。"""


def find_firmware(driver_store: Path = DRIVER_STORE) -> Path:
    """DriverStore からファームウェアを探す。複数あれば、一番新しいものを使う。"""
    found = sorted(driver_store.glob(SOURCE_PATTERN), key=lambda p: p.stat().st_mtime)
    if not found:
        raise FirmwareNotFoundError("Realtek の Bluetooth のファームウェアが見つかりません")
    return found[-1]


def prepare_firmware(dest_dir: Path, driver_store: Path = DRIVER_STORE) -> Path:
    """ファームウェアを、Bumble が探す名前で作業用のフォルダーに写し、そのフォルダーを返す。

    中身が同じなら写し直さない（起動のたびの書き込みを減らすため）。
    """
    source = find_firmware(driver_store)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / BUMBLE_NAME
    if not dest.exists() or dest.read_bytes() != source.read_bytes():
        shutil.copyfile(source, dest)
    return dest_dir
