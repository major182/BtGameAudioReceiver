"""Bumble でゲーム機を待ち受け、A2DP の音を受ける（06 の 3.2・3.4・F-CN-01・05）。

Bumble の見本のアプリ（speaker）が中で使う部品（A2DP・AVDTP）を直接使う。試作 S-5 で、
この組み合わせで Switch 2 と1回でつながることを確かめた。

イヤホンへの中継（3.5）のため、同じ部品でイヤホンへもつなぐ（connect_earphone）。
イヤホンとの接続は、ゲーム機の出来事として知らせない。

起きたこと（つながった・音の通り道が開いた・切れた）は ReceiverEvents で知らせるだけにし、
状態の判断は core の StateMachine に任せる。部品と相手が要るので、実機で確かめる（03 の IT）。
"""

import asyncio
import logging
import os
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from bumble.a2dp import (
    A2DP_SBC_CODEC_TYPE,
    SbcMediaCodecInformation,
    make_audio_sink_service_sdp_records,
    make_audio_source_service_sdp_records,
)
from bumble.avdtp import AVDTP_AUDIO_MEDIA_TYPE, Listener, MediaCodecCapabilities
from bumble.device import Connection, Device, DeviceConfiguration
from bumble.keys import JsonKeyStore
from bumble.pairing import PairingConfig
from bumble.rtp import MediaPacket
from bumble.transport import open_transport

from bt_game_audio_receiver.core.relay import SbcFormat
from bt_game_audio_receiver.platform.bluetooth.earphone import (
    EarphoneError,
    EarphoneLink,
    bumble_address,
)
from bt_game_audio_receiver.platform.bluetooth.keys import CombinedKeyStore
from bt_game_audio_receiver.platform.bluetooth.sbc_info import format_from_info

# 開発の PC の部品（Realtek RTL8822C）
TRANSPORT = "usb:0BDA:B00C"
# 機器の種類（Class of Device）：音の機器・ヘッドホン。ゲーム機の一覧に音の出し先として出るため
CLASS_OF_DEVICE = 0x240414
_RTK_FIRMWARE_ENV = "BUMBLE_RTK_FIRMWARE_DIR"
logger = logging.getLogger(__name__)


class ReceiverEvents(Protocol):
    """受け取りの部品が知らせる出来事。Bumble の流れ（asyncio）の中から呼ばれる。"""

    def on_ready(self) -> None: ...

    def on_connected(self, peer_name: str) -> None: ...

    def on_peer_name(self, peer_name: str) -> None: ...

    def on_stream_opened(self) -> None: ...

    def on_stream_format(self, fmt: SbcFormat, max_bitpool: int) -> None: ...

    def on_media(self, payload: bytes) -> None: ...

    def on_disconnected(self) -> None: ...


@dataclass(frozen=True)
class ReceiverConfig:
    name: str  # ゲーム機の一覧に出る名前
    keys_file: Path  # ペアリングの鍵の保存先（06 の 4章）
    firmware_dir: Path  # ファームウェアの写しの置き場所（3.3）
    transport: str = TRANSPORT


def sbc_capabilities() -> MediaCodecCapabilities:
    """受けられる SBC の形式。Switch 2 は 48 kHz・ジョイントステレオ・bitpool 最大 53 を使う。"""
    info = SbcMediaCodecInformation
    return MediaCodecCapabilities(
        media_type=AVDTP_AUDIO_MEDIA_TYPE,
        media_codec_type=A2DP_SBC_CODEC_TYPE,
        media_codec_information=info(
            sampling_frequency=info.SamplingFrequency.SF_44100 | info.SamplingFrequency.SF_48000,
            channel_mode=info.ChannelMode.MONO
            | info.ChannelMode.DUAL_CHANNEL
            | info.ChannelMode.STEREO
            | info.ChannelMode.JOINT_STEREO,
            block_length=info.BlockLength.BL_4
            | info.BlockLength.BL_8
            | info.BlockLength.BL_12
            | info.BlockLength.BL_16,
            subbands=info.Subbands.S_4 | info.Subbands.S_8,
            allocation_method=info.AllocationMethod.LOUDNESS | info.AllocationMethod.SNR,
            minimum_bitpool_value=2,
            maximum_bitpool_value=53,
        ),
    )


class GameAudioReceiver:  # pragma: no cover  部品と相手が要るので、実機で確かめる（IT-06-01）
    """部品を開き、ゲーム機から見つけられる状態で待ち、音を受ける。"""

    def __init__(self, config: ReceiverConfig, events: ReceiverEvents) -> None:
        self.config = config
        self.events = events
        self._device: Device | None = None
        self._stop = asyncio.Event()
        # 走らせたタスクを持っておく。asyncio は弱い参照しか持たず、途中で回収されることがあるため
        self._tasks: set[asyncio.Task[None]] = set()
        self._keys: CombinedKeyStore | None = None
        self._earphones: set[str] = (
            set()
        )  # つないでいる・つなごうとしているイヤホン（Bumble の表記）

    async def run(self) -> None:
        """部品を開いて待ち受ける。stop() が呼ばれるか、部品が切れるまで戻らない。"""
        os.environ[_RTK_FIRMWARE_ENV] = str(self.config.firmware_dir)
        async with await open_transport(self.config.transport) as (hci_source, hci_sink):
            cfg = DeviceConfiguration()
            cfg.name = self.config.name
            cfg.class_of_device = CLASS_OF_DEVICE
            cfg.classic_enabled = True
            cfg.le_enabled = False
            device = Device.from_config_with_hci(cfg, hci_source, hci_sink)
            self._device = device
            # 鍵はツールのフォルダーに保存する（Bumble の既定の場所に置かない。06 の 3.4）
            # イヤホンの鍵はメモリーだけに置く（NF-SC-03）
            self._keys = CombinedKeyStore(JsonKeyStore(filename=str(self.config.keys_file)))
            device.keystore = self._keys
            # 機能の一覧（SDP）は {記録の番号: 記録} の形で渡す。
            # Bumble 0.0.236 のこの関数は型の注釈がないため、行だけ検査を外す
            # ゲーム機には「受け手」、イヤホンには「送り手」として見えるよう、両方を出す（3.5）
            sink_handle, source_handle = 0x00010001, 0x00010002
            device.sdp_service_records = {
                sink_handle: make_audio_sink_service_sdp_records(sink_handle),  # type: ignore[no-untyped-call]
                source_handle: make_audio_source_service_sdp_records(source_handle),  # type: ignore[no-untyped-call]
            }
            # ゲーム機には画面での確認の手段がないので、確認なしのペアリングを受ける
            device.pairing_config_factory = lambda _c: PairingConfig(mitm=False)
            device.on("connection", self._on_connection)
            listener = Listener.for_device(device)
            listener.on("connection", self._on_avdtp_connection)

            await device.power_on()
            await self._advertise()
            self.events.on_ready()

            terminated = asyncio.ensure_future(hci_source.terminated)
            stopped = asyncio.ensure_future(self._stop.wait())
            await asyncio.wait({terminated, stopped}, return_when=asyncio.FIRST_COMPLETED)
            for f in (terminated, stopped):
                f.cancel()

    def stop(self) -> None:
        """待ち受けを終える（run() から戻る）。"""
        self._stop.set()

    async def _advertise(self) -> None:
        assert self._device is not None
        await self._device.set_discoverable(True)
        await self._device.set_connectable(True)

    async def connect_earphone(
        self, address: str, link_key: bytes, on_lost: Callable[[int], None]
    ) -> EarphoneLink:
        """イヤホンへつなぐ（3.5）。鍵はメモリーだけに置き、つなげなければ消す。"""
        if self._device is None or self._keys is None:
            raise EarphoneError("部品が開いていない")
        name = str(bumble_address(address))
        self._earphones.add(name)
        self._keys.add_memory_key(name, link_key)
        try:
            return await EarphoneLink.connect(self._device, address, on_lost)
        except BaseException:
            self.forget_earphone(address)
            raise

    def forget_earphone(self, address: str) -> None:
        """イヤホンを切った後：鍵をメモリーから消す。"""
        name = str(bumble_address(address))
        self._earphones.discard(name)
        if self._keys is not None:
            self._keys.remove_memory_key(name)

    def _is_earphone(self, connection: Connection) -> bool:
        return str(connection.peer_address) in self._earphones

    def _on_connection(self, connection: Connection) -> None:
        if self._is_earphone(connection):
            return  # イヤホンとの接続は EarphoneLink が扱う
        connection.on("disconnection", self._on_disconnection)
        # 調べるときのために残す（アドレスは記録の設定で伏せる。C-06）
        logger.info("ゲーム機がつないできました：%s", connection.peer_address)
        self.events.on_connected(connection.peer_name or "")
        # つながった直後は名前がまだ届いていないので、問い合わせて後から知らせる（F-ST-04）
        self._spawn(self._ask_name(connection))

    async def _ask_name(self, connection: Connection) -> None:
        try:
            assert self._device is not None
            name = await asyncio.wait_for(self._device.request_remote_name(connection), timeout=5)
        except Exception as e:  # noqa: BLE001  名前は表示のためだけ。取れなくても続ける
            logger.info("相手の名前を取れませんでした：%r", e)
            return
        if name:
            self.events.on_peer_name(str(name))

    def _spawn(self, coro: Coroutine[object, object, None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _on_disconnection(self, reason: int) -> None:
        logger.info("ゲーム機が切れました（理由のコード 0x%02X）", reason)
        self.events.on_disconnected()
        # 切れたら、また見つけられる状態に戻る（F-CN-05）
        self._spawn(self._advertise())

    def _task_done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("裏の処理に失敗しました：%r", task.exception())

    def _on_avdtp_connection(self, protocol: object) -> None:
        peer = protocol.l2cap_channel.connection  # type: ignore[attr-defined]
        if self._is_earphone(peer):
            return  # イヤホンが向こうから開いてきた通り道は使わない（こちらから開く）
        sink = protocol.add_sink(sbc_capabilities())  # type: ignore[attr-defined]
        logger.info("音の通り道（AVDTP）がつながりました")
        sink.on("start", lambda: self._on_stream_start(sink))
        sink.on("rtp_packet", self._on_rtp_packet)

    def _on_stream_start(self, sink: object) -> None:
        # ゲーム機と決めた形式を知らせる（イヤホンへそのまま送れるかの判断に使う。3.5）
        for cap in sink.configuration:  # type: ignore[attr-defined]
            info = getattr(cap, "media_codec_information", None)
            if isinstance(info, SbcMediaCodecInformation):
                try:
                    fmt, max_bitpool = format_from_info(info)
                except ValueError:
                    break
                logger.info("ゲーム機の音の形式：%s・bitpool の上限 %d", fmt, max_bitpool)
                self.events.on_stream_format(fmt, max_bitpool)
                break
        self.events.on_stream_opened()

    def _on_rtp_packet(self, packet: MediaPacket) -> None:
        self.events.on_media(bytes(packet.payload))
