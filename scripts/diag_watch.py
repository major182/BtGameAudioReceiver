"""調査用：ペアリングの間に、Windows が機器をどう登録していくかを時刻つきで記録する。

試作の見張り（音を送れる機器の一覧）に Switch 2 が現れなかったため、
より広い一覧（Bluetooth の機器・機器の機能）も同時に見張り、
15 秒の保留の間に使える手がかりがあるかを調べる。

使い方：uv run python scripts/diag_watch.py <秒数> <出力のファイル>
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Any

from winrt.system import unbox_boolean, unbox_guid, unbox_string
from winrt.windows.devices.enumeration import DeviceInformation, DeviceInformationKind
from winrt.windows.media.audio import AudioPlaybackConnection

BT_PROTOCOL = "{E0CBF06C-CD8B-4647-BB8A-263B43F0F974}"  # Bluetooth（Classic）の印

WATCHES: list[tuple[str, str, DeviceInformationKind, list[str]]] = [
    (
        "BT機器",
        f'System.Devices.Aep.ProtocolId:="{BT_PROTOCOL}"',
        DeviceInformationKind.ASSOCIATION_ENDPOINT,
        ["System.Devices.Aep.IsPaired", "System.Devices.Aep.IsConnected"],
    ),
    (
        "BT機能",
        f'System.Devices.AepService.ProtocolId:="{BT_PROTOCOL}"',
        DeviceInformationKind.ASSOCIATION_ENDPOINT_SERVICE,
        ["System.Devices.AepService.ServiceClassId", "System.Devices.AepService.AepId"],
    ),
    (
        "音源",
        AudioPlaybackConnection.get_device_selector(),
        DeviceInformationKind.DEVICE_INTERFACE,
        [],
    ),
]

start = time.perf_counter()
lock = threading.Lock()
lines: list[str] = []


def log(text: str) -> None:
    stamp = f"{time.perf_counter() - start:8.3f}"
    with lock:
        lines.append(f"{stamp}  {text}")
        print(f"{stamp}  {text}", flush=True)


def _unbox(value: Any) -> Any:
    """WinRT の箱に入った値を、Python の値に取り出す。"""
    if value is None:
        return None
    for unbox in (unbox_boolean, unbox_guid, unbox_string):
        try:
            return unbox(value)
        except TypeError, OSError:
            continue
    return value


def props_text(props: Any, keys: list[str]) -> str:
    parts = []
    for key in keys:
        value: Any = props.lookup(key) if props is not None and props.has_key(key) else None
        value = _unbox(value)
        parts.append(f"{key.rsplit('.', 1)[-1]}={value}")
    return " ".join(parts)


def make_watcher(label: str, aqs: str, kind: DeviceInformationKind, keys: list[str]) -> Any:
    watcher = DeviceInformation.create_watcher_with_kind_aqs_filter_and_additional_properties(
        aqs, keys, kind
    )
    watcher.add_added(
        lambda _s, i: log(
            f"[{label}] 追加 name={i.name!r} id={i.id} {props_text(i.properties, keys)}"
        )
    )
    watcher.add_updated(
        lambda _s, u: log(f"[{label}] 更新 id={u.id} {props_text(u.properties, keys)}")
    )
    watcher.add_removed(lambda _s, u: log(f"[{label}] 削除 id={u.id}"))
    watcher.add_enumeration_completed(lambda _s, _a: log(f"[{label}] 既存の確認が完了"))
    return watcher


def main() -> None:
    seconds = float(sys.argv[1])
    out = sys.argv[2]
    watchers = [make_watcher(*w) for w in WATCHES]
    for w in watchers:
        w.start()
    log("見張りを開始")
    time.sleep(seconds)
    for w in watchers:
        w.stop()
    log("見張りを終了")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
