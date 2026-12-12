"""起動の入口：`python -m bt_game_audio_receiver`（配布版は実行ファイル）。

配布版では、管理者の権限で動く切り替え係も同じ実行ファイルを --driver-helper つきで起動する
（platform/driver/client.py の helper_command）。
"""

import sys


def main(argv: list[str]) -> int:  # pragma: no cover  窓と部品を実際に動かす入口
    if argv[:1] == ["--driver-helper"]:
        from bt_game_audio_receiver.platform.driver import helper  # noqa: PLC0415

        return helper.main(argv[1:])

    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    from bt_game_audio_receiver.app.factory import build_session  # noqa: PLC0415
    from bt_game_audio_receiver.app.logs import setup_logging  # noqa: PLC0415
    from bt_game_audio_receiver.app.session import SessionThread  # noqa: PLC0415
    from bt_game_audio_receiver.platform.audio.output import (  # noqa: PLC0415
        list_output_devices,
        refresh_devices,
    )
    from bt_game_audio_receiver.platform.store import paths  # noqa: PLC0415
    from bt_game_audio_receiver.platform.store.settings import SettingsStore  # noqa: PLC0415
    from bt_game_audio_receiver.ui.main_window import Bridge, MainWindow, QtLogHandler  # noqa: PLC0415

    app = QApplication(sys.argv)
    root = paths.app_dir()
    bridge = Bridge()
    setup_logging(paths.logs_dir(root), [QtLogHandler(bridge)])
    thread = SessionThread()
    session = build_session(bridge.snapshot.emit)
    window = MainWindow(
        session,
        thread,
        SettingsStore(paths.settings_file(root)),
        bridge,
        list_output_devices,
        refresh_devices,
    )
    window.show()
    thread.submit(session.recover())  # 前回、切り替えたまま終わっていたら先に戻す
    code = app.exec()
    thread.shutdown()
    return code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
