"""記録の設定（F-ST-06・C-06）の単体テスト。"""

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from bt_game_audio_receiver.app.logs import setup_logging


@pytest.fixture
def clean_root() -> Iterator[None]:
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for h in list(root.handlers):
        if h not in before:
            root.removeHandler(h)
            h.close()


class ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.mark.usefixtures("clean_root")
def test_file_and_extra_handlers_mask_addresses(tmp_path: Path) -> None:
    extra = ListHandler()
    setup_logging(tmp_path / "logs", [extra])
    logging.getLogger("bt_game_audio_receiver.test").info(
        "相手 %s とつながった", "AA:BB:CC:DD:EE:FF"
    )
    for h in logging.getLogger().handlers:
        h.flush()
    text = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    assert "AA:BB" not in text
    assert "**:**:**:**:**:**" in text
    assert "AA:BB" not in extra.lines[-1]


@pytest.mark.usefixtures("clean_root")
def test_exception_trace_is_masked(tmp_path: Path) -> None:
    """例外の追跡に出るアドレスも伏せる（C-06）。"""
    extra = ListHandler()
    setup_logging(tmp_path / "logs", [extra])
    try:
        raise RuntimeError("AA:BB:CC:DD:EE:FF に届かない")
    except RuntimeError:
        logging.getLogger("bt_game_audio_receiver.test").exception("失敗")
    for h in logging.getLogger().handlers:
        h.flush()
    text = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    assert "RuntimeError" in text
    assert "AA:BB" not in text
    assert "AA:BB" not in extra.lines[-1]


@pytest.mark.usefixtures("clean_root")
def test_bumble_details_are_not_logged(tmp_path: Path) -> None:
    """Bumble の細かな記録（鍵が出ることがある）は残さない（F-ST-06）。"""
    setup_logging(tmp_path / "logs")
    assert not logging.getLogger("bumble.keys").isEnabledFor(logging.INFO)
    assert logging.getLogger("bumble").isEnabledFor(logging.WARNING)
