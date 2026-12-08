"""調査用（T-9・T-11）：ゲーム機がつないできた間に、PC の側からペアリングと機能の登録を進める。

T-9：ゲーム機からのペアリングは鍵の交換まで成功するが、Windows は「ペアリング済み」として
登録しない。接続している約 15 秒の間に、PC から正式にペアリングを申し込む。
T-11：ペアリングの後、機能の一覧（SDP）を問い合わせ直させ、A2DP ソースを有効にする。
音を送れる機器として現れたら、すぐに音の受け取りを有効にする。

使い方：uv run python scripts/diag_pair.py <秒数> <出力のファイル> [<.reg の保存先>]
出力は1行ずつ書くので、途中でも読める。
"""

from __future__ import annotations

import asyncio
import ctypes
import sys
import time
from pathlib import Path
from typing import Any, TextIO

from winrt.system import unbox_boolean
from winrt.windows.devices.bluetooth import BluetoothDevice
from winrt.windows.devices.enumeration import (
    DeviceInformation,
    DeviceInformationKind,
    DevicePairingKinds,
)
from winrt.windows.media.audio import AudioPlaybackConnection

sys.path.insert(0, str(Path(__file__).parent))
import diag_enable_service as svc
import diag_sdp_lookup as sdp

BT_AQS = 'System.Devices.Aep.ProtocolId:="{E0CBF06C-CD8B-4647-BB8A-263B43F0F974}"'
KEYS = ["System.Devices.Aep.IsPaired", "System.Devices.Aep.IsConnected"]

start = time.perf_counter()
out: TextIO | None = None
tried: set[str] = set()
names: dict[str, str] = {}
connections: dict[str, Any] = {}
tasks: set[asyncio.Task[None]] = set()


def log(text: str) -> None:
    line = f"{time.perf_counter() - start:8.3f}  {text}"
    print(line, flush=True)
    if out is not None:
        out.write(line + "\n")
        out.flush()


def flag(props: Any, key: str) -> bool | None:
    if props is None or not props.has_key(key):
        return None
    value = props.lookup(key)
    return None if value is None else bool(unbox_boolean(value))


async def pair(device_id: str) -> None:
    """PC から正式にペアリングを申し込む。確認の問い合わせには自動で「はい」と答える。"""
    log("ペアリングを申し込む")
    info = await DeviceInformation.create_from_id_async(device_id)
    custom = info.pairing.custom

    def on_requested(_sender: Any, args: Any) -> None:
        log(f"ペアリングの確認：種類={args.pairing_kind.name} → はい")
        args.accept()

    custom.add_pairing_requested(on_requested)
    kinds = (
        DevicePairingKinds.CONFIRM_ONLY
        | DevicePairingKinds.CONFIRM_PIN_MATCH
        | DevicePairingKinds.DISPLAY_PIN
    )
    result = await custom.pair_async(kinds)
    log(f"ペアリングの結果：{result.status.name}")


async def refresh_services(device_id: str, name: str) -> None:
    """機能の一覧を問い合わせ直させ、A2DP ソースを有効にする（T-11・T-12）。"""
    device = await BluetoothDevice.from_id_async(device_id)
    log(f"SDP の記録（前）：{len(device.sdp_records)} 件")
    info = svc.find_device(name)
    if info is None:
        log("Win32 で機器が見つからない")
        return
    # T-12：種類を限らない問い合わせ。待つ間に止まらないよう、別のスレッドで行う
    loop = asyncio.get_running_loop()
    blobs: list[bytes] = []
    found = await loop.run_in_executor(None, sdp.lookup, info.Address, sdp.L2CAP_PROTOCOL, blobs)
    log(f"Winsock の問い合わせ：{len(found)} 件 {found}")
    if blobs and len(sys.argv) > 3:
        # T-13：受け取った記録を、レジストリに取り込める形で保存する（アドレスは画面に出さない）
        Path(sys.argv[3]).write_text(
            sdp.reg_text(info.Address, blobs), encoding="utf-16", newline=""
        )
        Path(sys.argv[3] + ".hex").write_text(
            "\n".join(b.hex(" ") for b in blobs) + "\n", encoding="utf-8"
        )
        log(f"記録を保存：{len(blobs)} 件")
    log(f"SDP の記録（後）：{len(device.sdp_records)} 件")
    guid = svc.bt_uuid(svc.AUDIO_SOURCE)
    error = svc.bthprops.BluetoothSetServiceState(
        None, ctypes.byref(info), ctypes.byref(guid), svc.BLUETOOTH_SERVICE_ENABLE
    )
    log(f"A2DP ソースの有効化：{error}（0 なら成功）")


async def pair_and_refresh(device_id: str, paired: bool | None, name: str) -> None:
    try:
        if not paired:
            await pair(device_id)
        await refresh_services(device_id, name)
    except OSError as error:
        log(f"エラー：{error}")


async def enable_audio(device_id: str) -> None:
    """音を送れる機器として現れたら、すぐに受け取りを有効にして開く。"""
    connection = AudioPlaybackConnection.try_create_from_id(device_id)
    if connection is None:
        log("受け取りの部品を作れない")
        return
    connections[device_id] = connection
    connection.add_state_changed(lambda s, _a: log(f"音の接続の状態：{s.state.name}"))
    await connection.start_async()
    log("受け取りを有効にした（StartAsync）")
    result = await connection.open_async()
    log(f"音の通り道を開く結果：{result.status.name}")


def spawn(coro: Any) -> None:
    task = asyncio.ensure_future(coro)
    tasks.add(task)
    task.add_done_callback(tasks.discard)


async def main() -> None:
    global out
    seconds = float(sys.argv[1])
    out = open(sys.argv[2], "w", encoding="utf-8")  # noqa: SIM115 （最後に閉じる）
    loop = asyncio.get_running_loop()
    ready = asyncio.Event()

    def on_bt(info_id: str, name: str, props: Any) -> None:
        connected = flag(props, KEYS[1])
        paired = flag(props, KEYS[0])
        if name:
            names[info_id] = name
        log(f"[BT機器] {names.get(info_id, '')!r} 接続={connected} ペア={paired}")
        if connected and info_id not in tried and ready.is_set():
            tried.add(info_id)
            spawn(pair_and_refresh(info_id, paired, names.get(info_id, "")))
        if connected is False:
            tried.discard(info_id)  # 次の接続でもう一度試す

    bt = DeviceInformation.create_watcher_with_kind_aqs_filter_and_additional_properties(
        BT_AQS, KEYS, DeviceInformationKind.ASSOCIATION_ENDPOINT
    )
    bt.add_added(lambda _s, i: loop.call_soon_threadsafe(on_bt, i.id, i.name, i.properties))
    bt.add_updated(lambda _s, u: loop.call_soon_threadsafe(on_bt, u.id, "", u.properties))
    bt.add_enumeration_completed(lambda _s, _a: loop.call_soon_threadsafe(ready.set))

    audio = DeviceInformation.create_watcher_aqs_filter(
        AudioPlaybackConnection.get_device_selector()
    )

    def on_audio(info_id: str, name: str) -> None:
        log(f"[音源] 追加 {name!r}")
        spawn(enable_audio(info_id))

    audio.add_added(lambda _s, i: loop.call_soon_threadsafe(on_audio, i.id, i.name))

    bt.start()
    audio.start()
    log("見張りを開始")
    await asyncio.sleep(seconds)
    bt.stop()
    audio.stop()
    log("見張りを終了")
    out.close()


if __name__ == "__main__":
    asyncio.run(main())
