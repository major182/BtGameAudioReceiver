"""機器の種類の読み方（06 の 3.5）の単体テスト。"""

import pytest

from bt_game_audio_receiver.core.bt_class import is_audio_renderer, major_class


@pytest.mark.parametrize(
    ("cod", "expected"),
    [
        (0x240404, True),  # イヤホン（音＋Rendering、ヘッドセット）
        (0x260404, True),  # イヤホン（別の印つき）
        (0x240414, True),  # このツール自身（ヘッドホン）
        (0x040400, True),  # Rendering だけ・大分類が音（最小の組み合わせ）
        (0x08043C, False),  # Switch 2（音の大分類だが Rendering なし）
        (0x5A020C, False),  # スマートフォン（大分類が電話）
        (0x040500, False),  # Rendering ありでも大分類が周辺機器
        (0x000000, False),
    ],
)
def test_is_audio_renderer(cod: int, expected: bool) -> None:
    assert is_audio_renderer(cod) is expected


def test_major_class_bits() -> None:
    assert major_class(0x1F00) == 0x1F
    assert major_class(0x2000) == 0  # ビット 13 は大分類に入らない
