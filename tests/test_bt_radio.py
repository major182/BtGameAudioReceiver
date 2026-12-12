"""Windows の Bluetooth のオン・オフ（06 の 3.1・#55）の COM の初期化の単体テスト。

Windows の初期化の関数は差し替え、スレッドごとに1回だけ呼ぶこと、すでに別の部屋で
初期化済みのスレッドでも止まらないことを確かめる。
"""

import threading

import pytest
from winrt.runtime import ApartmentType

from bt_game_audio_receiver.platform.driver import bt_radio


def run_in_new_thread(fn: object) -> None:
    t = threading.Thread(target=fn)  # type: ignore[arg-type]
    t.start()
    t.join()


def test_apartment_is_initialized_once_per_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(bt_radio, "init_apartment", lambda kind: calls.append(kind))

    def twice() -> None:
        bt_radio.ensure_apartment()
        bt_radio.ensure_apartment()

    run_in_new_thread(twice)
    run_in_new_thread(twice)
    assert calls == [ApartmentType.MULTI_THREADED] * 2  # スレッドごとに1回、MTA で


def test_already_sta_thread_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    """画面のスレッドなど、すでに STA で初期化済み：例外を出さず、2回目からは呼ばない。"""
    calls: list[int] = []

    def refuse(kind: int) -> None:
        calls.append(kind)
        raise OSError("スレッド モードを設定してから変更することはできません")

    monkeypatch.setattr(bt_radio, "init_apartment", refuse)

    def twice() -> None:
        bt_radio.ensure_apartment()
        bt_radio.ensure_apartment()

    run_in_new_thread(twice)
    assert len(calls) == 1
