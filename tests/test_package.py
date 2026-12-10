"""パッケージが読み込めることの確認（CI の土台の確認用）。"""

import bt_game_audio_receiver


def test_version_is_defined() -> None:
    assert bt_game_audio_receiver.__version__ == "0.1.0"
