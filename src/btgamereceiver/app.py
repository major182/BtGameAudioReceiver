"""ツールの入口。"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtWidgets import QApplication

from btgamereceiver.ui.main_window import MainWindow


def _use_dark_title_bar(window_id: int) -> None:
    """タイトルバーを暗い色で描くよう Windows に伝える（画面の配色に合わせるため）。"""
    dark = ctypes.c_int(1)
    # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE（Windows 10 20H1 以降）
    ctypes.windll.dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(window_id), 20, ctypes.byref(dark), ctypes.sizeof(dark)
    )


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Game Audio Receiver")
    window = MainWindow()
    window.show()
    _use_dark_title_bar(int(window.winId()))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
