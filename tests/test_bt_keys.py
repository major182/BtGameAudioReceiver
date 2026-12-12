"""鍵の置き場（06 の 3.5・NF-SC-03）の単体テスト。"""

import asyncio

from bumble.keys import MemoryKeyStore, PairingKeys

from bt_game_audio_receiver.platform.bluetooth.keys import CombinedKeyStore

KEY = bytes(range(16))  # テスト用の鍵（本物ではない）


def keys(value: bytes) -> PairingKeys:
    return PairingKeys(link_key=PairingKeys.Key(value=value))


def test_memory_keys_are_not_written_to_file() -> None:
    async def main() -> None:
        file_store = MemoryKeyStore()  # ファイルの代わり
        store = CombinedKeyStore(file_store)
        store.add_memory_key("EAR", KEY)
        await store.update("EAR", keys(b"\x01" * 16))  # イヤホンの鍵が変わっても
        assert await file_store.get("EAR") is None  # ファイルには書かない
        got = await store.get("EAR")
        assert got is not None and got.link_key is not None
        assert got.link_key.value == b"\x01" * 16

        await store.update("CONSOLE", keys(KEY))  # ゲーム機の鍵はファイルへ
        assert await file_store.get("CONSOLE") is not None
        assert {name for name, _ in await store.get_all()} == {"EAR", "CONSOLE"}

        store.remove_memory_key("EAR")
        store.remove_memory_key("EAR")  # 2回消しても失敗しない
        assert await store.get("EAR") is None

        store.add_memory_key("EAR2", KEY)
        await store.delete("EAR2")
        await store.delete("CONSOLE")
        assert await store.get_all() == []

    asyncio.run(main())
