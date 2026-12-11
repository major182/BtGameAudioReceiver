"""本物の部品の組み合わせ（app/factory.py）の単体テスト。組み立てだけで、部品は動かさない。"""

from pathlib import Path

import pytest

from bt_game_audio_receiver.app.factory import build_session, device_name
from bt_game_audio_receiver.core.state import State
from bt_game_audio_receiver.platform.bluetooth.receiver import GameAudioReceiver


@pytest.mark.parametrize(
    ("dev", "name"), [(True, "BtGameAudioReceiver-dev"), (False, "BtGameAudioReceiver")]
)
def test_device_name(dev: bool, name: str) -> None:
    assert device_name(dev) == name


def test_build_session_uses_given_folder(tmp_path: Path) -> None:
    s = build_session(lambda _s: None, output_device=15, root=tmp_path, dev=True)
    assert s.machine.state is State.STOPPED
    assert s.pipeline.device == 15
    assert not s._record.exists()
    s._record.mark()
    assert (tmp_path / "switched.txt").exists()
    receiver = s._receiver_factory(s)
    assert isinstance(receiver, GameAudioReceiver)
    assert receiver.config.name == "BtGameAudioReceiver-dev"
    assert receiver.config.keys_file == tmp_path / "keys.json"
