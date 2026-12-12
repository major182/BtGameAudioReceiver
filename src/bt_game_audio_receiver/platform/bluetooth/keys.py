"""鍵の置き場（06 の 3.4・3.5・NF-SC-03）。

ゲーム機の鍵はツールのファイル（keys.json）に、イヤホンの鍵（Windows から読んだもの）は
メモリーの中だけに置く。Bumble には1つの置き場として見せる。
"""

from bumble.keys import KeyStore, PairingKeys


class CombinedKeyStore(KeyStore):
    def __init__(self, file_store: KeyStore) -> None:
        self.file_store = file_store
        self._memory: dict[str, PairingKeys] = {}

    def add_memory_key(self, name: str, link_key: bytes) -> None:
        """イヤホンの鍵を置く（ファイルには書かない）。name は Bumble のアドレスの文字列。"""
        self._memory[name] = PairingKeys(link_key=PairingKeys.Key(value=link_key))

    def remove_memory_key(self, name: str) -> None:
        self._memory.pop(name, None)

    async def delete(self, name: str) -> None:
        self._memory.pop(name, None)
        await self.file_store.delete(name)

    async def update(self, name: str, keys: PairingKeys) -> None:
        # イヤホンの鍵が変わった（ペアリングが起きた）ときも、ファイルには書かない
        if name in self._memory:
            self._memory[name] = keys
            return
        await self.file_store.update(name, keys)

    async def get(self, name: str) -> PairingKeys | None:
        if name in self._memory:
            return self._memory[name]
        return await self.file_store.get(name)

    async def get_all(self) -> list[tuple[str, PairingKeys]]:
        return [*self._memory.items(), *await self.file_store.get_all()]
