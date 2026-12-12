"""試作 S-6c：Switch 2 から受けながら、イヤホンへ送る（04 の S-6、Q-09）。

1つの部品で、イヤホン（こちらからつなぐ）と Switch 2（向こうからつないでくる）の2台と同時につなぐ。
Switch 2 の SBC（bitpool 53）はイヤホンの上限（38 など）を超えるので、
いったん音に戻し、イヤホンに合う形の SBC に変換し直して送る。

管理者として動かす（イヤホンの鍵を Windows から読むのと、ドライバーの切り替えのため）。
Switch 2 の鍵はツールの keys.json を使う（本体と同じ）。イヤホンの鍵はメモリーの中だけに置く。

使い方（管理者）：python -X utf8 scripts/s6_relay.py <イヤホンの名前の一部> <記録のファイル> [秒] [--frames N]
--frames N は、1つの包みに入れる SBC の数（省くと、包みの大きさの上限まで詰める）。
--late-start は、イヤホンへの送り始めの合図（AVDTP の START）を、Switch 2 の最初の音が来てから出す。
--prebuffer MS は、送り始める前に MS ミリ秒分ためる（揺れを吸うクッション。省くと 0）。
--max MS は、送り待ちが MS ミリ秒を超えたら、古い分を捨ててクッションの量まで詰める（省くと詰めない）。
"""

import asyncio
import os
import sys
import time
import traceback
from pathlib import Path

import av
import numpy as np
from bumble import hci
from bumble.a2dp import (
    A2DP_SBC_CODEC_TYPE,
    SbcMediaCodecInformation,
    SbcPacketSource,
    make_audio_sink_service_sdp_records,
    make_audio_source_service_sdp_records,
)
from bumble.avdtp import (
    AVDTP_AUDIO_MEDIA_TYPE,
    AVDTP_DELAY_REPORTING_SERVICE_CATEGORY,
    Listener,
    MediaCodecCapabilities,
    MediaPacketPump,
    find_avdtp_service_with_connection,
)
from bumble.avdtp import Protocol as AvdtpProtocol
from bumble.core import PhysicalTransport
from bumble.device import Device, DeviceConfiguration
from bumble.keys import JsonKeyStore, KeyStore, PairingKeys
from bumble.pairing import PairingConfig
from bumble.rtp import MediaPacket
from bumble.transport import open_transport

sys.path.insert(0, str(Path(__file__).parent))
import s6_source as base  # noqa: E402  鍵の読み方・記録の書き方を使い回す

from bt_game_audio_receiver.platform.audio.sbc import SbcDecoder  # noqa: E402
from bt_game_audio_receiver.platform.bluetooth.firmware import prepare_firmware  # noqa: E402
from bt_game_audio_receiver.platform.bluetooth.receiver import (  # noqa: E402
    CLASS_OF_DEVICE,
    TRANSPORT,
    sbc_capabilities,
)
from bt_game_audio_receiver.platform.driver.setupapi import SetupApiDriver  # noqa: E402
from bt_game_audio_receiver.platform.store.paths import (  # noqa: E402
    app_dir,
    firmware_dir,
    keys_file,
)

RATE = 48000
log = base.log


class CombinedKeyStore(KeyStore):
    """イヤホンの鍵（メモリーだけ）と、ツールの鍵のファイル（Switch 2）を合わせて引く。"""

    def __init__(self, file_store: JsonKeyStore, extra: dict[str, PairingKeys]) -> None:
        self.file_store = file_store
        self.extra = extra

    async def delete(self, name: str) -> None:
        await self.file_store.delete(name)

    async def update(self, name: str, keys: PairingKeys) -> None:
        if name in self.extra:  # イヤホンの鍵はファイルに書かない
            self.extra[name] = keys
            log("[鍵] イヤホンとの鍵が変わった（ペアリングが起きた！）")
            return
        await self.file_store.update(name, keys)

    async def get(self, name: str) -> PairingKeys | None:
        if name in self.extra:
            return self.extra[name]
        return await self.file_store.get(name)

    async def get_all(self) -> list[tuple[str, PairingKeys]]:
        return [*self.extra.items(), *await self.file_store.get_all()]


class Reencoder:
    """Switch 2 の SBC を戻し、イヤホン向けの SBC に変換し直して、送り待ちのバイト列にためる。"""

    def __init__(self, bit_rate: int) -> None:
        self.decoder = SbcDecoder()
        self.enc = av.CodecContext.create("sbc", "w")
        self.enc.sample_rate = RATE
        self.enc.layout = "stereo"
        self.enc.format = "s16"
        self.enc.bit_rate = bit_rate
        self.enc.open()
        self.frame_size = self.enc.frame_size or 128
        self.pending = np.zeros((0, 2), dtype=np.int16)  # 変換し直す前の端数
        self.out = bytearray()  # 送り待ちの SBC
        self.ready = asyncio.Event()
        self.in_packets = 0
        self.in_samples = 0
        self.read_bytes = 0
        self.wait_count = 0  # 送り手が音を待った回数（受けが遅れた）
        self.got_first = asyncio.Event()  # Switch 2 の最初の音が来た
        self.frame_bytes = 0  # イヤホン向けの SBC 1枠のバイト数（bitpool が一定なので同じ）
        self.prebuffer_bytes = 0
        self.max_bytes = 0  # 0 なら詰めない
        self.started = False
        self.clear_on_first_read = False  # 送り始めた瞬間に、それまでたまった分を捨てる
        self.trimmed_ms = 0.0  # 詰めた（捨てた）音の長さの合計

    def first_frame(self) -> bytes:
        """無音を1枠ぶん変換して、作られる SBC の形式を調べる。"""
        enc = av.CodecContext.create("sbc", "w")
        enc.sample_rate, enc.layout, enc.format = RATE, "stereo", "s16"
        enc.bit_rate = self.enc.bit_rate
        enc.open()
        data = np.zeros((1, self.frame_size * 2), dtype=np.int16)
        frame = av.AudioFrame.from_ndarray(data, format="s16", layout="stereo")
        frame.sample_rate = RATE
        return b"".join(bytes(p) for p in [*enc.encode(frame), *enc.encode(None)])

    def on_rtp(self, packet: MediaPacket) -> None:
        self.in_packets += 1
        self.got_first.set()
        for floats in self.decoder.decode_media_payload(bytes(packet.payload)):
            pcm = (np.clip(floats, -1.0, 1.0) * 32767).astype(np.int16).reshape(-1, 2)
            self.in_samples += len(pcm)
            self.pending = np.concatenate([self.pending, pcm])
        n = (len(self.pending) // self.frame_size) * self.frame_size
        if n == 0:
            return
        chunk, self.pending = self.pending[:n], self.pending[n:]
        frame = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="stereo")
        frame.sample_rate = RATE
        for p in self.enc.encode(frame):
            self.out += bytes(p)
        if self.max_bytes and len(self.out) > self.max_bytes:
            # たまりすぎたら、古い分を枠の単位で捨てて、クッションの量まで戻す
            drop = (len(self.out) - self.prebuffer_bytes) // self.frame_bytes * self.frame_bytes
            del self.out[:drop]
            self.trimmed_ms += drop / self.frame_bytes * self.frame_size / RATE * 1000
        self.ready.set()

    async def read(self, count: int) -> bytes:
        if not self.started:
            if self.clear_on_first_read:
                # 送り始めの合図が通るまでにたまった分は、遅れになるので捨てる
                del self.out[: len(self.out) // self.frame_bytes * self.frame_bytes]
            # 最初だけ、クッションの量がたまるまで待つ。以後は送り手が時刻どおりに取り出す
            while len(self.out) < max(count, self.prebuffer_bytes):
                self.ready.clear()
                await self.ready.wait()
            self.started = True
        while len(self.out) < count:
            self.wait_count += 1
            self.ready.clear()
            await self.ready.wait()
        data = bytes(self.out[:count])
        del self.out[:count]
        self.read_bytes += count
        return data


def codec_caps(sbc: bytes) -> MediaCodecCapabilities:
    """SBC の枠の頭から、イヤホンに伝える形式を作る。"""
    info = SbcMediaCodecInformation
    h, bitpool = sbc[1], sbc[2]
    return MediaCodecCapabilities(
        media_type=AVDTP_AUDIO_MEDIA_TYPE,
        media_codec_type=A2DP_SBC_CODEC_TYPE,
        media_codec_information=info(
            sampling_frequency=info.SamplingFrequency.SF_48000,
            channel_mode=[
                info.ChannelMode.MONO,
                info.ChannelMode.DUAL_CHANNEL,
                info.ChannelMode.STEREO,
                info.ChannelMode.JOINT_STEREO,
            ][(h >> 2) & 3],
            block_length=[
                info.BlockLength.BL_4,
                info.BlockLength.BL_8,
                info.BlockLength.BL_12,
                info.BlockLength.BL_16,
            ][(h >> 4) & 3],
            subbands=[info.Subbands.S_4, info.Subbands.S_8][h & 1],
            allocation_method=[info.AllocationMethod.LOUDNESS, info.AllocationMethod.SNR][
                (h >> 1) & 1
            ],
            minimum_bitpool_value=2,
            maximum_bitpool_value=max(bitpool, 2),
        ),
    )


async def relay(addr12: str, key: bytes, seconds: float, frames: int | None) -> None:
    earphone = hci.Address(base.colon(addr12) + "/P")
    store = CombinedKeyStore(
        JsonKeyStore(filename=str(keys_file(app_dir()))),
        {str(earphone): PairingKeys(link_key=PairingKeys.Key(value=key))},
    )
    switch_protocols: list[AvdtpProtocol] = []
    rec: Reencoder | None = None

    async with await open_transport(TRANSPORT) as (src, sink):
        cfg = DeviceConfiguration()
        cfg.name = "BtGameAudioReceiver-dev"  # Switch 2 に登録済みの名前と同じにする
        cfg.class_of_device = CLASS_OF_DEVICE
        cfg.classic_enabled = True
        cfg.le_enabled = False
        device = Device.from_config_with_hci(cfg, src, sink)
        device.keystore = store
        device.pairing_config_factory = lambda _c: PairingConfig(mitm=False)
        # Switch 2 には「受け手」、イヤホンには「送り手」として見えるよう、両方の機能の一覧を出す
        device.sdp_service_records = {
            0x00010001: make_audio_sink_service_sdp_records(0x00010001),
            0x00010002: make_audio_source_service_sdp_records(0x00010002),
        }

        def on_connection(c):  # type: ignore[no-untyped-def]
            who = "イヤホン" if c.peer_address == earphone else "ゲーム機"
            log(f"[接続] {who}とつながった：{c.peer_address}・役割 {c.role_name}")
            c.on(
                "disconnection",
                lambda r: log(f"[接続] {who}が切れた（理由のコード 0x{r:02X}）"),
            )

        device.on("connection", on_connection)

        def on_avdtp(protocol: AvdtpProtocol) -> None:
            peer = protocol.l2cap_channel.connection.peer_address
            if peer == earphone:
                log("[音] イヤホンが通り道を開いてきた（使わない）")
                return
            log("[音] ゲーム機が通り道（AVDTP）を開いた")
            switch_protocols.append(protocol)
            s = protocol.add_sink(sbc_capabilities())
            s.on("start", lambda: log("[音] ゲーム機が音を送り始めた"))
            s.on("rtp_packet", lambda p: rec.on_rtp(p) if rec else None)

        Listener.for_device(device).on("connection", on_avdtp)

        await device.power_on()
        log(f"[部品] 開いた（自分のアドレス {device.public_address}）")

        # ---- 1. 先にイヤホンへつなぐ ----
        t0 = time.monotonic()
        conn = await device.connect(earphone, transport=PhysicalTransport.BR_EDR)
        log(f"[接続] イヤホンへつないだ（{time.monotonic() - t0:.2f} 秒）")
        await conn.authenticate()
        await conn.encrypt()
        log("[接続] イヤホン：認証・暗号化できた")
        version = await find_avdtp_service_with_connection(conn)
        ear = await AvdtpProtocol.connect(conn, version)
        await ear.discover_remote_endpoints()
        remote = ear.find_remote_sink_by_codec(AVDTP_AUDIO_MEDIA_TYPE, A2DP_SBC_CODEC_TYPE)
        if remote is None:
            raise RuntimeError("イヤホンに SBC の受け口がない")
        max_bp = 53
        for cap in remote.capabilities:
            if isinstance(cap, MediaCodecCapabilities) and isinstance(
                cap.media_codec_information, SbcMediaCodecInformation
            ):
                max_bp = min(max_bp, cap.media_codec_information.maximum_bitpool_value)
        rec = Reencoder(int(345_000 * max_bp / 53 * 0.9))
        first = rec.first_frame()
        rec.frame_bytes = len(first)

        def ms_arg(name: str) -> float:
            return float(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else 0.0

        bytes_per_ms_ = len(first) / (rec.frame_size / RATE * 1000)
        rec.prebuffer_bytes = int(ms_arg("--prebuffer") * bytes_per_ms_)
        rec.max_bytes = int(ms_arg("--max") * bytes_per_ms_)
        log(f"[音] クッション {ms_arg('--prebuffer'):.0f} ms・詰める上限 {ms_arg('--max'):.0f} ms（0 は詰めない）")
        log(f"[音] イヤホン向け：bitpool の上限 {max_bp}・作る SBC の bitpool {first[2]}")
        # 包みの大きさ：見出し（RTP 12＋SBC の数 1 バイト）＋ SBC の枠 × 数
        mtu = ear.l2cap_channel.peer_mtu
        if frames:
            mtu = min(mtu, 13 + frames * len(first))
        per_packet = (mtu - 13) // len(first)
        log(f"[音] 1つの包みに SBC {per_packet} 枠（{per_packet * rec.frame_size / RATE * 1000:.1f} ms 分）")
        pump = MediaPacketPump(SbcPacketSource(rec.read, mtu).packets)
        # イヤホンが「遅れの知らせ」（delay report）に対応していれば受け取る
        delay_ok = any(
            c.service_category == AVDTP_DELAY_REPORTING_SERVICE_CATEGORY for c in remote.capabilities
        )
        log(f"[音] イヤホンの遅れの知らせ：{'対応' if delay_ok else '非対応'}")
        local = ear.add_source(codec_caps(first), pump, delay_ok)
        local.on("delay_report", lambda d: log(f"[遅れ] イヤホンが知らせた再生の遅れ {d / 10:.1f} ms"))
        stream = await ear.create_stream(local, remote)
        late = "--late-start" in sys.argv
        rec.clear_on_first_read = late
        if not late:
            await stream.start()
            log("[音] イヤホンへの通り道を開いた（音が来るまで待つ）")

        # ---- 2. Switch 2 を待つ ----
        await device.set_discoverable(True)
        await device.set_connectable(True)
        log("[接続] Switch 2 から「BtGameAudioReceiver-dev」につないでください")
        if late:
            await rec.got_first.wait()
            await stream.start()
            log("[音] Switch 2 の音が来たので、イヤホンへの送り始めの合図を出した")

        bytes_per_ms = None
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            await asyncio.sleep(2)
            if rec.in_packets == 0:
                continue
            if bytes_per_ms is None and rec.read_bytes:
                # SBC 1枠＝128 サンプル。1枠の長さとバイト数から、たまり具合を時間に直す
                bytes_per_ms = len(first) / (rec.frame_size / RATE * 1000)
            backlog = len(rec.out) / bytes_per_ms if bytes_per_ms else 0
            log(
                f"[状況] 受けた {rec.in_packets} 塊（{rec.in_samples / RATE:.1f} 秒分）・"
                f"送り待ち {backlog:.0f} ms・送り手が待った回数 {rec.wait_count}・詰めた {rec.trimmed_ms:.0f} ms"
            )
        log("[終了] 時間になった")
        await pump.stop()


def main() -> None:
    name_part, base.LOG = sys.argv[1], Path(sys.argv[2])
    rest = sys.argv[3:]
    frames = int(rest[rest.index("--frames") + 1]) if "--frames" in rest else None
    valued = {"--frames", "--prebuffer", "--max"}
    nums = [a for i, a in enumerate(rest) if not a.startswith("--") and (i == 0 or rest[i - 1] not in valued)]
    seconds = float(nums[0]) if nums else 180.0
    base.LOG.write_text("", encoding="utf-8")
    driver = None
    try:
        base.enable_backup_privilege()
        addr12, name = base.find_device(name_part)
        log(f"[Q-08] イヤホン：{name}")
        key = base.read_link_key(addr12)
        fw = prepare_firmware(firmware_dir(app_dir()))
        driver = SetupApiDriver()
        driver.switch_to_winusb()
        log("[部品] WinUSB に切り替えた")
        os.environ["BUMBLE_RTK_FIRMWARE_DIR"] = str(fw)
        asyncio.run(relay(addr12, key, seconds, frames))
    except BaseException:  # noqa: BLE001  試作なので、何が起きても記録して戻す
        log("[失敗] " + traceback.format_exc())
    finally:
        if driver is not None:
            try:
                driver.revert()
                log("[部品] Windows に戻した")
            except BaseException:  # noqa: BLE001
                log("[失敗] 戻せなかった：" + traceback.format_exc())
        log("[終了]")


if __name__ == "__main__":
    main()
