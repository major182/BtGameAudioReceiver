"""記録（ログ）の設定（F-ST-05・06・C-06）。

- ファイル（logs\app.log）に残す。大きくなったら古いものから消す（1 MB × 3 世代）
- 機器のアドレスは伏せる。鍵（リンクキー）を書く Bumble の細かな記録は残さない
"""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from bt_game_audio_receiver.core.masking import mask_addresses

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class MaskingFormatter(logging.Formatter):
    """整形した結果の全体から、機器のアドレスを伏せる。

    本文だけでなく、例外の追跡（exc_info）にもアドレスが出ることがあるため、
    最後にできあがった文字列にかける。
    """

    def format(self, record: logging.LogRecord) -> str:
        return mask_addresses(super().format(record))


def setup_logging(log_dir: Path, extra: list[logging.Handler] | None = None) -> logging.Logger:
    """ツールの記録の出し先を決める。extra は窓の中の記録など。"""
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            log_dir / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        ),
        *(extra or []),
    ]
    for h in handlers:
        h.setFormatter(MaskingFormatter(FORMAT))
        root.addHandler(h)
    # Bumble の細かな記録（DEBUG・INFO）には鍵や通信の中身が出るので、警告以上だけにする
    logging.getLogger("bumble").setLevel(logging.WARNING)
    return root
