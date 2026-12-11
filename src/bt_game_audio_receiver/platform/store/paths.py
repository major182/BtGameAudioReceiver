"""保存先のフォルダーの決め方（06 の 4章・NF-OP-02）。

開発版と配布版でデータが混ざらないよう、フォルダーの名前を分ける。
名前を足すのは開発版だけ（-dev）。開発版かどうかは起動の仕方で自動で決め、
指定の付け忘れが起きないようにする。
"""

import os
import sys
from pathlib import Path

APP_NAME = "BtGameAudioReceiver"


def is_dev() -> bool:
    """開発版か。

    PyInstaller で作った実行ファイルは sys.frozen が真になるので、それ以外を開発版とする。
    """
    return not getattr(sys, "frozen", False)


def app_dir(appdata: str | None = None, dev: bool | None = None) -> Path:
    """設定・同意・鍵・ログを置くフォルダー（%APPDATA%\\BtGameAudioReceiver[-dev]）。

    引数を省くと、環境変数 APPDATA と起動の仕方から決める。テストでは引数で渡す。
    """
    base = appdata if appdata is not None else os.environ.get("APPDATA")
    if not base:
        raise RuntimeError("APPDATA が設定されていません")
    use_dev = is_dev() if dev is None else dev
    return Path(base) / (APP_NAME + ("-dev" if use_dev else ""))


def keys_file(root: Path) -> Path:
    """ペアリングの鍵の保存先。"""
    return root / "keys.json"


def logs_dir(root: Path) -> Path:
    """ログの保存先。"""
    return root / "logs"


def settings_file(root: Path) -> Path:
    """設定（同意・出し先）の保存先。"""
    return root / "settings.json"


def switch_record_file(root: Path) -> Path:
    """「切り替えたまま」の記録の置き場所。"""
    return root / "switched.txt"


def firmware_dir(root: Path) -> Path:
    """ファームウェアの写しの置き場所。"""
    return root / "firmware"
