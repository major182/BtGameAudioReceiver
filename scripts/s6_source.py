"""試作 S-6a・S-6b：Windows の鍵でイヤホンへつなぎ、試験の音（正弦波）を送る（04 の S-6、Q-08）。

管理者として動かす（レジストリの鍵を読むのと、ドライバーの切り替えのため）。
- イヤホンとの鍵は、Windows が SYSTEM だけ読める場所に置いている。バックアップの権限で読む
- 鍵はメモリーの中だけに置き、表示もしない（有無と長さだけを記録する）
- ツールでペアリングし直すと、イヤホンが覚えている鍵が上書きされ、Windows とのペアリングが
  使えなくなるおそれがある。そのため、この試作ではペアリングをせず、Windows の鍵だけで試す
- 終わったら（失敗しても）必ずドライバーを戻す

使い方（管理者）：python -X utf8 scripts/s6_source.py <イヤホンの名前の一部> <記録のファイル> [秒] [--reverse]
--reverse は、鍵のバイトの並びを逆にして試す（Windows の並びが HCI と逆だったときのため）。
--clicks は、正弦波の代わりに1秒ごとの「ピッ」を送り、同時に PC の既定のスピーカーからも鳴らす。
  --ref N で比べる相手の出力機器の番号を指定する。スピーカーとイヤホンの「ピッ」のずれで、イヤホンの遅れを耳で比べる（Issue #44）。
"""

import asyncio
import ctypes
import math
import sys
import time
import traceback
import winreg
from ctypes import wintypes
from pathlib import Path

import av
import numpy as np
from bumble import hci
from bumble.a2dp import (
    A2DP_SBC_CODEC_TYPE,
    SbcMediaCodecInformation,
    SbcPacketSource,
    make_audio_source_service_sdp_records,
)
from bumble.avdtp import (
    AVDTP_AUDIO_MEDIA_TYPE,
    MediaCodecCapabilities,
    Listener,
    MediaPacketPump,
    find_avdtp_service_with_connection,
)
from bumble.avdtp import Protocol as AvdtpProtocol
from bumble.core import PhysicalTransport
from bumble.device import Connection, Device, DeviceConfiguration
from bumble.keys import MemoryKeyStore, PairingKeys
from bumble.pairing import PairingConfig
from bumble.transport import open_transport

from bt_game_audio_receiver.core.masking import mask_addresses
from bt_game_audio_receiver.platform.bluetooth.firmware import prepare_firmware
from bt_game_audio_receiver.platform.bluetooth.receiver import TRANSPORT
from bt_game_audio_receiver.platform.driver.setupapi import SetupApiDriver
from bt_game_audio_receiver.platform.store.paths import app_dir, firmware_dir

BTHPORT = r"SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters"
RATE = 48000
LOG: Path
CLICKS = "--clicks" in sys.argv


def click_pcm(seconds: float, rate: int) -> np.ndarray:
    """1秒ごとに 30 ms の「ピッ」（1 kHz）。左右とも同じ。形は (サンプル数, 2) の小数。"""
    n = int(seconds * rate)
    t = np.arange(n) / rate
    on = (t % 1.0) < 0.03
    x = (0.3 * np.sin(2 * math.pi * 1000 * t) * on).astype(np.float32)
    return np.stack([x, x], axis=1)


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {mask_addresses(msg)}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


# ---- Q-08：Windows の鍵を読む -------------------------------------------------
def enable_backup_privilege() -> None:
    """SeBackupPrivilege を有効にする。管理者でも、使うときに有効にする必要がある。"""

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class TOKEN_PRIVILEGES(ctypes.Structure):  # noqa: N801  Windows の名前
        _fields_ = [("Count", wintypes.DWORD), ("Luid", LUID), ("Attr", wintypes.DWORD)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    # 型を決めておく（決めないと、64 ビットのハンドルが int に収まらず失敗する）
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    adv.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
    adv.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE, wintypes.BOOL, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p
    ]
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x20 | 0x8, ctypes.byref(token)):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken")
    luid = LUID()
    if not adv.LookupPrivilegeValueW(None, "SeBackupPrivilege", ctypes.byref(luid)):
        raise OSError(ctypes.get_last_error(), "LookupPrivilegeValueW")
    tp = TOKEN_PRIVILEGES(1, luid, 0x2)
    adv.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
    err = ctypes.get_last_error()
    if err:
        raise OSError(err, "AdjustTokenPrivileges（管理者として動いていない？）")


def find_device(name_part: str) -> tuple[str, str]:
    """Windows に登録された機器から、名前で探す。(アドレス12桁, 名前) を返す。"""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, BTHPORT + r"\Devices") as devs:
        i = 0
        while True:
            try:
                addr = winreg.EnumKey(devs, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(devs, addr) as d:
                    raw, _ = winreg.QueryValueEx(d, "Name")
            except OSError:
                continue
            name = bytes(raw).split(b"\0")[0].decode("utf-8", "replace")
            if name_part.lower() in name.lower():
                return addr, name
    raise LookupError(f"Windows に「{name_part}」を含む名前の機器が登録されていない")


def read_link_key(addr12: str) -> bytes:
    """Keys\\<部品のアドレス>\\<相手のアドレス> を読む。バックアップの権限で開く（options=4）。"""
    path = BTHPORT + r"\Keys"
    with winreg.OpenKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 4, winreg.KEY_READ) as keys:
        n = winreg.QueryInfoKey(keys)[0]
        log(f"[Q-08] 鍵の置き場を開けた（部品の数 {n}）")
        for i in range(n):
            adapter = winreg.EnumKey(keys, i)
            with winreg.OpenKeyEx(keys, adapter, 4, winreg.KEY_READ) as a:
                try:
                    value, kind = winreg.QueryValueEx(a, addr12)
                except OSError:
                    continue
                key = bytes(value)
                log(f"[Q-08] イヤホンの鍵が見つかった（種類 {kind}・長さ {len(key)} バイト）")
                return key
    raise LookupError("イヤホンの鍵が見つからない（Windows でペアリングされていない？）")


def colon(addr12: str) -> str:
    return ":".join(addr12[i : i + 2] for i in range(0, 12, 2)).upper()


# ---- 試験の音を SBC にする ----------------------------------------------------
def tone_sbc(seconds: float, rate: int, bit_rate: int) -> bytes:
    """440 Hz（左）と 660 Hz（右）の音を SBC にする。左右の取り違えも耳で分かるように変える。"""
    n = int(seconds * rate)
    t = np.arange(n) / rate
    fade = np.minimum(1.0, np.minimum(t, seconds - t) / 0.05)  # 始まりと終わりのプツッを防ぐ
    if CLICKS:
        pcm = click_pcm(seconds, rate)
    else:
        left = 0.2 * np.sin(2 * math.pi * 440 * t) * fade
        right = 0.2 * np.sin(2 * math.pi * 660 * t) * fade
        pcm = np.stack([left, right], axis=1)
    data = (pcm * 32767).astype(np.int16).reshape(1, -1)
    enc = av.CodecContext.create("sbc", "w")
    enc.sample_rate = rate
    enc.layout = "stereo"
    enc.format = "s16"
    enc.bit_rate = bit_rate
    enc.open()
    frame = av.AudioFrame.from_ndarray(data, format="s16", layout="stereo")
    frame.sample_rate = rate
    return b"".join(bytes(p) for p in [*enc.encode(frame), *enc.encode(None)])


def reader(data: bytes):  # type: ignore[no-untyped-def]
    pos = 0

    async def read(count: int) -> bytes:
        nonlocal pos
        chunk = data[pos : pos + count]
        pos += len(chunk)
        return chunk

    return read


# ---- イヤホンへつないで送る ---------------------------------------------------
async def play(addr12: str, key: bytes, seconds: float) -> None:
    # 末尾の /P で「公開アドレス」と伝える（Bluetooth Classic はこの種類だけ）
    address = hci.Address(colon(addr12) + "/P")
    store = MemoryKeyStore()
    await store.update(str(address), PairingKeys(link_key=PairingKeys.Key(value=key)))

    async with await open_transport(TRANSPORT) as (src, sink):
        cfg = DeviceConfiguration()
        cfg.name = "BtGameAudioReceiver-dev"
        cfg.classic_enabled = True
        cfg.le_enabled = False
        device = Device.from_config_with_hci(cfg, src, sink)
        device.keystore = store
        device.pairing_config_factory = lambda _c: PairingConfig(mitm=False)
        # イヤホンから A2DP の送り手として見つけてもらえるよう、機能の一覧（SDP）を出す
        handle = 0x00010001
        device.sdp_service_records = {handle: make_audio_source_service_sdp_records(handle)}
        # イヤホンの側から音の通り道（AVDTP）を開いてくることがあるので、受けられるようにする
        incoming_avdtp: asyncio.Future[AvdtpProtocol] = asyncio.get_running_loop().create_future()
        listener = Listener.for_device(device)
        listener.on(
            "connection",
            lambda p: incoming_avdtp.done() or incoming_avdtp.set_result(p),
        )
        incoming: asyncio.Future[Connection] = asyncio.get_running_loop().create_future()
        device.on("connection", lambda c: incoming.done() or incoming.set_result(c))
        device.on("link_key", lambda *a: log("[接続] 新しい鍵ができた（ペアリングが起きた！）"))

        await device.power_on()
        log(f"[部品] 開いた（自分のアドレス {device.public_address}）")
        await device.set_connectable(True)

        t0 = time.monotonic()
        try:
            conn = await device.connect(address, transport=PhysicalTransport.BR_EDR)
            log(f"[接続] PC からつないだ（{time.monotonic() - t0:.2f} 秒）・役割 {conn.role}")
        except Exception as e:  # noqa: BLE001
            log(f"[接続] PC からはつながらない：{e!r}")
            log("[接続] イヤホンからつないでくるのを 40 秒待つ（ケースに入れて取り出してください）")
            conn = await asyncio.wait_for(asyncio.shield(incoming), 40)
            log(f"[接続] イヤホンからつないできた（{time.monotonic() - t0:.2f} 秒）・役割 {conn.role}")
        if conn.peer_address != address:
            raise RuntimeError(f"別の機器がつないできた：{conn.peer_address}")
        if not conn.authenticated:
            await conn.authenticate()
        log("[接続] 認証できた（Windows の鍵が通じた → Q-08 は使える）")
        if not conn.is_encrypted:
            await conn.encrypt()
        log("[接続] 暗号化できた")

        # イヤホンが通り道を開くのを少し待ち、開かなければこちらから開く
        try:
            protocol = await asyncio.wait_for(asyncio.shield(incoming_avdtp), 3)
            log("[音] イヤホンが通り道（AVDTP）を開いた")
        except TimeoutError:
            version = await find_avdtp_service_with_connection(conn)
            if not version:
                raise RuntimeError("イヤホンに A2DP の受け口がない") from None
            protocol = await AvdtpProtocol.connect(conn, version)
            log("[音] こちらから通り道（AVDTP）を開いた")
        for ep in await protocol.discover_remote_endpoints():
            log(f"[受け口] {ep}")
        remote = protocol.find_remote_sink_by_codec(AVDTP_AUDIO_MEDIA_TYPE, A2DP_SBC_CODEC_TYPE)
        if remote is None:
            raise RuntimeError("イヤホンに SBC の受け口がない")

        # 相手が受けられる範囲から、送り方を決める（Bumble の見本 apps/player と同じ考え方）
        info = SbcMediaCodecInformation
        rate, sf = RATE, info.SamplingFrequency.SF_48000
        max_bp = 53
        for cap in remote.capabilities:
            if isinstance(cap, MediaCodecCapabilities) and isinstance(
                cap.media_codec_information, info
            ):
                ci = cap.media_codec_information
                if not ci.sampling_frequency & info.SamplingFrequency.SF_48000:
                    rate, sf = 44100, info.SamplingFrequency.SF_44100
                max_bp = min(max_bp, ci.maximum_bitpool_value)
        # 48 kHz・ジョイントステレオで bitpool 53 ≒ 345 kbps。上限に合わせて少し下げる
        bit_rate = int(345_000 * max_bp / 53 * 0.9)
        sbc = tone_sbc(seconds, rate, bit_rate)
        log(f"[音] {rate} Hz・相手の bitpool の上限 {max_bp}・{bit_rate} bps・{len(sbc)} バイト")

        # ffmpeg が作った SBC の枠の頭から、実際の形式を読んで伝える
        hdr = sbc[1:3]
        bitpool = sbc[2]
        mode = (hdr[0] >> 2) & 0x3
        blocks = [4, 8, 12, 16][(hdr[0] >> 4) & 0x3]
        subbands = [4, 8][hdr[0] & 0x1]
        alloc = (hdr[0] >> 1) & 0x1
        log(f"[音] SBC の枠：mode {mode}・blocks {blocks}・subbands {subbands}・bitpool {bitpool}")
        caps = MediaCodecCapabilities(
            media_type=AVDTP_AUDIO_MEDIA_TYPE,
            media_codec_type=A2DP_SBC_CODEC_TYPE,
            media_codec_information=info(
                sampling_frequency=sf,
                channel_mode=[
                    info.ChannelMode.MONO,
                    info.ChannelMode.DUAL_CHANNEL,
                    info.ChannelMode.STEREO,
                    info.ChannelMode.JOINT_STEREO,
                ][mode],
                block_length={
                    4: info.BlockLength.BL_4,
                    8: info.BlockLength.BL_8,
                    12: info.BlockLength.BL_12,
                    16: info.BlockLength.BL_16,
                }[blocks],
                subbands={4: info.Subbands.S_4, 8: info.Subbands.S_8}[subbands],
                allocation_method=[info.AllocationMethod.LOUDNESS, info.AllocationMethod.SNR][
                    alloc
                ],
                minimum_bitpool_value=2,
                maximum_bitpool_value=max(bitpool, 2),
            ),
        )
        source = SbcPacketSource(reader(sbc), protocol.l2cap_channel.peer_mtu)
        pump = MediaPacketPump(source.packets)
        local = protocol.add_source(caps, pump)
        stream = await protocol.create_stream(local, remote)
        await stream.start()
        if CLICKS:
            import sounddevice as sd  # noqa: PLC0415  クリックの比較のときだけ使う

            # 比べる相手の機器（--ref N。省くと既定の出力機器）からも同時に鳴らす
            ref = int(sys.argv[sys.argv.index("--ref") + 1]) if "--ref" in sys.argv else None
            sd.play(click_pcm(seconds, 48000), 48000, device=ref)
            log("[音] スピーカーからも同じ「ピッ」を鳴らし始めた")
        log(f"[音] 送り始めた（{seconds:.0f} 秒。左 440 Hz・右 660 Hz）")
        await pump.wait_for_completion()
        log("[音] 送り終えた")
        await stream.stop()
        await conn.disconnect()


def main() -> None:
    global LOG
    name_part, LOG = sys.argv[1], Path(sys.argv[2])
    args = [a for i, a in enumerate(sys.argv[3:], 3) if not a.startswith("--") and sys.argv[i - 1] != "--ref"]
    seconds = float(args[0]) if args else 15.0
    reverse = "--reverse" in sys.argv
    LOG.write_text("", encoding="utf-8")

    driver = None
    try:
        enable_backup_privilege()
        addr12, name = find_device(name_part)
        log(f"[Q-08] Windows に登録されたイヤホン：{name}（{colon(addr12)}）")
        key = read_link_key(addr12)
        if reverse:
            key = key[::-1]
            log("[Q-08] 鍵のバイトの並びを逆にして試す")

        fw = prepare_firmware(firmware_dir(app_dir()))
        log(f"[部品] ファームウェア：{fw.name}")
        driver = SetupApiDriver()
        t = time.monotonic()
        driver.switch_to_winusb()
        log(f"[部品] WinUSB に切り替えた（{time.monotonic() - t:.2f} 秒）")
        import os

        os.environ["BUMBLE_RTK_FIRMWARE_DIR"] = str(fw)
        asyncio.run(play(addr12, key, seconds))
    except BaseException:  # noqa: BLE001  試作なので、何が起きても記録して戻す
        log("[失敗] " + traceback.format_exc())
    finally:
        if driver is not None:
            t = time.monotonic()
            try:
                driver.revert()
                log(f"[部品] Windows に戻した（{time.monotonic() - t:.2f} 秒）")
            except BaseException:  # noqa: BLE001
                log("[失敗] 戻せなかった：" + traceback.format_exc())
        log("[終了]")


if __name__ == "__main__":
    main()
