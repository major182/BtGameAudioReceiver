"""配布版の入口。

PyInstaller はパッケージの __main__.py を直接は入口にできないため、ここから呼ぶ。
"""

import sys

from bt_game_audio_receiver.__main__ import main

sys.exit(main(sys.argv[1:]))
