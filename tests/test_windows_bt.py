"""Windows の Bluetooth の登録を読む部品（06 の 3.5）の単体テスト。レジストリは偽物を使う。"""

import pytest

from bt_game_audio_receiver.platform.driver.windows_bt import (
    DEVICES,
    KEYS,
    Earphone,
    EarphoneKeyNotFound,
    list_earphones,
    read_link_key,
    to_addr12,
    to_colon,
)

KEY = bytes(range(16))  # テスト用の鍵（本物ではない）


class FakeRegistry:
    def __init__(self, tree: dict[str, dict[str, object]]) -> None:
        self.tree = tree

    def subkeys(self, path: str) -> list[str]:
        prefix = path + "\\"
        return sorted({p[len(prefix) :].split("\\")[0] for p in self.tree if p.startswith(prefix)})

    def value(self, path: str, name: str) -> object | None:
        return self.tree.get(path, {}).get(name)


def dev(addr12: str, **values: object) -> tuple[str, dict[str, object]]:
    return DEVICES + "\\" + addr12, values


def test_list_earphones_filters_and_sorts() -> None:
    reg = FakeRegistry(
        dict(
            [
                dev("aaaaaaaaaa01", COD=0x240404, Name=b"Zeta Buds\0"),
                dev("aaaaaaaaaa02", COD=0x08043C, Name=b"Nintendo Switch 2\0"),  # ゲーム機
                dev("aaaaaaaaaa03", COD=0x260404, Name=b"alpha phones\0\0"),
                dev("aaaaaaaaaa04", COD=0x240404),  # 名前なし
                dev("aaaaaaaaaa05", Name=b"No Class\0"),  # 種類なし
                dev("aaaaaaaaaa06", COD="0x240404", Name=b"Wrong Type\0"),  # 数でない
                dev("short", COD=0x240404, Name=b"Bad Address\0"),  # アドレスの形が違う
                dev("aaaaaaaaaa07", COD=0x240404, Name="文字列の名前"),
            ]
        )
    )
    assert list_earphones(reg) == [
        Earphone("AA:AA:AA:AA:AA:03", "alpha phones"),
        Earphone("AA:AA:AA:AA:AA:01", "Zeta Buds"),
        Earphone("AA:AA:AA:AA:AA:07", "文字列の名前"),
    ]


def test_list_earphones_empty_when_no_devices() -> None:
    assert list_earphones(FakeRegistry({})) == []


def test_address_forms() -> None:
    assert to_colon("a1b2c3d4e5f6") == "A1:B2:C3:D4:E5:F6"
    assert to_addr12("A1:B2:C3:D4:E5:F6") == "a1b2c3d4e5f6"


def test_read_link_key_searches_adapters() -> None:
    reg = FakeRegistry(
        {
            KEYS + "\\adapter1": {"bbbbbbbbbbbb": KEY},
            KEYS + "\\adapter2": {"a1b2c3d4e5f6": bytearray(KEY)},
        }
    )
    assert read_link_key(reg, "A1:B2:C3:D4:E5:F6") == KEY


@pytest.mark.parametrize(
    "address",
    ["", "A1B2C3D4E5F6", "A1:B2:C3:D4:E5", "A1:B2:C3:D4:E5:F6:00", "G1:B2:C3:D4:E5:F6", "..\\x"],
)
def test_read_link_key_rejects_malformed_address(address: str) -> None:
    """形の違うアドレスでは、レジストリを探さずに断る。"""
    reg = FakeRegistry({KEYS + "\\adapter1": {"a1b2c3d4e5f6": KEY}})
    with pytest.raises(EarphoneKeyNotFound):
        read_link_key(reg, address)


@pytest.mark.parametrize("stored", [None, KEY[:15], KEY + b"\0", "文字列"])
def test_read_link_key_missing_or_malformed(stored: object) -> None:
    values = {} if stored is None else {"a1b2c3d4e5f6": stored}
    reg = FakeRegistry({KEYS + "\\adapter1": values})
    with pytest.raises(EarphoneKeyNotFound):
        read_link_key(reg, "A1:B2:C3:D4:E5:F6")
