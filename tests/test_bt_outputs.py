"""音の出し先と Bluetooth の機器の対応づけ（06 の 3.5・#58）の単体テスト。

アドレスとコンテナー ID はテスト用の値（本物の機器のものではない）。
"""

import pytest

from bt_game_audio_receiver.platform.driver.bt_outputs import (
    address_from_instance_id,
    match_outputs,
)

ADDR12 = "112233445566"
ADDRESS = "11:22:33:44:55:66"
EARPHONE = "{00000000-0000-0000-0000-00000000000a}"
SPEAKER = "{00000000-0000-0000-0000-00000000000b}"


@pytest.mark.parametrize(
    ("instance_id", "expected"),
    [
        (f"BTHENUM\\DEV_{ADDR12}\\7&ABC&0&BLUETOOTHDEVICE_{ADDR12}", ADDRESS),
        (f"bthenum\\dev_{ADDR12.lower()}\\x", ADDRESS),  # 大文字・小文字を問わない
        # 機器の本体ではない（サービスごとの子）・ほかの種類・桁が足りない
        (f"BTHENUM\\{{0000110b-0000-1000-8000-00805f9b34fb}}_LOCALMFG&0002\\7&X&0&{ADDR12}", None),
        ("USB\\VID_0BDA&PID_B00C\\00E04C000001", None),
        ("BTHENUM\\DEV_1122334455\\x", None),
    ],
)
def test_address_from_instance_id(instance_id: str, expected: str | None) -> None:
    assert address_from_instance_id(instance_id) == expected


def test_match_outputs_by_container_id() -> None:
    endpoints = [
        ("ヘッドホン (テストのイヤホン)", EARPHONE.upper()),  # 大文字・小文字を問わない
        ("ヘッドセット (テストのイヤホン Hands-Free)", EARPHONE),
        ("スピーカー (内蔵)", SPEAKER),
        ("名前だけ", ""),
    ]
    bt_devices = [
        (f"BTHENUM\\DEV_{ADDR12}\\7&ABC&0&BLUETOOTHDEVICE_{ADDR12}", EARPHONE),
        ("BTHENUM\\{0000110b-0000-1000-8000-00805f9b34fb}_LOCALMFG&0002\\x", SPEAKER),  # 本体でない
        (f"BTHENUM\\DEV_{ADDR12}\\y", ""),  # コンテナー ID がない
    ]
    assert match_outputs(endpoints, bt_devices) == {
        "ヘッドホン (テストのイヤホン)": ADDRESS,
        "ヘッドセット (テストのイヤホン Hands-Free)": ADDRESS,
    }


def test_match_outputs_without_bluetooth() -> None:
    assert match_outputs([("スピーカー (内蔵)", SPEAKER)], []) == {}
