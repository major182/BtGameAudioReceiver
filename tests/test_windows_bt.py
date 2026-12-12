"""Windows の Bluetooth の登録を読む部品（06 の 3.5）の単体テスト。レジストリは偽物を使う。"""

import pytest

from bt_game_audio_receiver.platform.driver.windows_bt import (
    KEYS,
    EarphoneKeyNotFound,
    read_link_key,
    to_addr12,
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


def test_address_forms() -> None:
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
