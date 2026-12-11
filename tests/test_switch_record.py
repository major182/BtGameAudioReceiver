"""「切り替えたまま」の記録（06 の 3.1）の単体テスト。"""

from pathlib import Path

from bt_game_audio_receiver.platform.store.paths import switch_record_file
from bt_game_audio_receiver.platform.store.switch_record import SwitchRecord


def test_mark_and_clear(tmp_path: Path) -> None:
    rec = SwitchRecord(switch_record_file(tmp_path / "new"))  # フォルダーがまだない
    assert not rec.exists()
    rec.mark()
    assert rec.exists()
    rec.clear()
    assert not rec.exists()
    rec.clear()  # 2回消しても失敗しない
