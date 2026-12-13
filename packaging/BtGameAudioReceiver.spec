# PyInstaller の設定（配布版。06 基本設計書の4.1）。tools/build.ps1 から使う。
# フォルダー形式（onedir）にする。1ファイル形式は起動のたびに中身を展開するため、
# 管理者で動く切り替え係（同じ実行ファイルを --driver-helper つきで起動する）の分まで遅くなる。
from pathlib import Path

root = Path(SPECPATH).parent

a = Analysis(
    [str(root / "packaging" / "launch.py")],
    pathex=[str(root / "src")],
    # Bumble は USB の受け口・Realtek の部品を、使うときに関数の中で読み込む
    hiddenimports=["bumble.transport.usb", "bumble.drivers.rtk"],
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BtGameAudioReceiver",
    console=False,  # 窓のアプリなので、黒い画面を出さない
    # Windows の管理者の確認の画面・タスク マネージャーに出る名前と版
    version=str(root / "packaging" / "version_info.txt"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="BtGameAudioReceiver")
