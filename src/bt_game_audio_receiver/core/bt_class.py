"""Bluetooth の機器の種類（Class of Device）の読み方（06 の 3.5・F-AU-02）。

Class of Device は 24 ビットの値で、上から「サービスの印」「大分類」「小分類」が並ぶ。
イヤホン・ヘッドホンは、大分類が「音・映像」（0x04）で、サービスの印に
「音を鳴らす機器」（Rendering、ビット 18）が立っている。
Switch 2 も大分類は「音・映像」だが、Rendering の印がないので候補に出さない。
"""

MAJOR_AUDIO_VIDEO = 0x04
SERVICE_RENDERING = 1 << 18


def major_class(cod: int) -> int:
    """大分類（ビット 8〜12）。"""
    return (cod >> 8) & 0x1F


def is_audio_renderer(cod: int) -> bool:
    """音を鳴らす機器（イヤホン・ヘッドホン・スピーカー）か。"""
    return major_class(cod) == MAJOR_AUDIO_VIDEO and bool(cod & SERVICE_RENDERING)
