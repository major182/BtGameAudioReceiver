"""イヤホンとのつなぎと送り口（06 の 3.5）。

S-6 の試作（scripts/s6_relay.py）で確かめた手順を、本体の部品にしたもの。
PC から（親として）つなぎ、Windows の鍵で認証・暗号化し、AVDTP の受け口（SBC）を探す。
送り始めの合図（START）は、ゲーム機の音が来てから出す（EarphoneRelay が start を呼ぶ）。
"""

import logging
from collections.abc import Callable

from bumble import hci
from bumble.a2dp import A2DP_SBC_CODEC_TYPE, SbcMediaCodecInformation
from bumble.avdtp import (
    AVDTP_AUDIO_MEDIA_TYPE,
    MediaCodecCapabilities,
    Stream,
    find_avdtp_service_with_connection,
)
from bumble.avdtp import Protocol as AvdtpProtocol
from bumble.core import PhysicalTransport
from bumble.device import Connection, Device

from bt_game_audio_receiver.core.relay import SbcCapability, SbcFormat
from bt_game_audio_receiver.platform.bluetooth.sbc_info import (
    capability_from_info,
    info_from_format,
)

logger = logging.getLogger(__name__)


class EarphoneError(Exception):
    """イヤホンにつなげない・受け口がない。"""


class EarphoneNotAnswering(EarphoneError):
    """イヤホンが呼びかけ（ページング）に応えない（HCI の PAGE_TIMEOUT）。

    Windows の Bluetooth をオフにした直後は、イヤホンが前のつながりが切れたことに
    まだ気づかず、応えないことがある（実機で、開始から 3.7 秒の呼びかけが応えられなかった。
    7 秒・10 秒では応えた）。時間をおけばつながるので、呼びかけ直してよい失敗として分ける。
    """


def is_page_timeout(error: BaseException) -> bool:
    """Bumble の接続の失敗が「呼びかけに応えない」か。"""
    return getattr(error, "error_code", None) == hci.HCI_PAGE_TIMEOUT_ERROR


def bumble_address(address: str) -> hci.Address:
    """「AA:BB:...」を Bumble のアドレスにする。

    末尾の /P は「公開アドレス」（Bluetooth Classic はこの種類だけ）。
    """
    return hci.Address(address + "/P")


class EarphoneLink:  # pragma: no cover  イヤホンが要るので、実機で確かめる（IT-11-01）
    def __init__(
        self,
        connection: Connection,
        protocol: AvdtpProtocol,
        sink: object,
        capability: SbcCapability,
    ) -> None:
        self.connection = connection
        self.protocol = protocol
        self._sink = sink
        self.capability = capability
        self._stream: Stream | None = None
        self._config: tuple[SbcFormat, int, int] | None = None

    @classmethod
    async def connect(
        cls, device: Device, address: str, on_lost: Callable[[int], None]
    ) -> EarphoneLink:
        """つないで受け口を探す。鍵は呼ぶ前に device の鍵の置き場へ入れておくこと。

        つながらないとき（イヤホンが応えない など）は EarphoneError を出す。
        呼ぶ側は、中継をやめて既定の PC の出力で鳴らし、理由をお知らせに出す（#59）。
        """
        try:
            conn = await device.connect(bumble_address(address), transport=PhysicalTransport.BR_EDR)
        except Exception as e:  # noqa: BLE001  Bumble の接続の失敗はいろいろな形で来る
            if is_page_timeout(e):
                raise EarphoneNotAnswering(f"応えない：{e!r}") from e
            raise EarphoneError(f"つながらない：{e!r}") from e
        conn.on("disconnection", on_lost)
        try:
            await conn.authenticate()
            await conn.encrypt()
            version = await find_avdtp_service_with_connection(conn)
            if not version:
                raise EarphoneError("A2DP の受け口がない")
            protocol = await AvdtpProtocol.connect(conn, version)
            await protocol.discover_remote_endpoints()
            sink = protocol.find_remote_sink_by_codec(AVDTP_AUDIO_MEDIA_TYPE, A2DP_SBC_CODEC_TYPE)
            if sink is None:
                raise EarphoneError("SBC の受け口がない")
            info = next(
                c.media_codec_information
                for c in sink.capabilities
                if isinstance(c, MediaCodecCapabilities)
                and isinstance(c.media_codec_information, SbcMediaCodecInformation)
            )
        except EarphoneError:
            await conn.disconnect()
            raise
        except Exception as e:  # noqa: BLE001  認証の失敗（鍵が合わない）なども含む
            await conn.disconnect()
            raise EarphoneError(f"つないだ後の手順に失敗：{e!r}") from e
        cap = capability_from_info(info)
        logger.info("イヤホンにつないだ：受けられる bitpool の上限 %d", cap.max_bitpool)
        return cls(conn, protocol, sink, cap)

    async def start(
        self, fmt: SbcFormat, min_bitpool: int, max_bitpool: int
    ) -> tuple[Callable[[bytes], None], int]:
        """形式を伝えて送り始めの合図を出す。(送る関数, 包みの上限のバイト数) を返す。"""
        config = (fmt, min_bitpool, max_bitpool)
        if self._stream is not None and self._config != config:
            await self._stream.close()  # 形式が変わったら、通り道を作り直す
            self._stream = None
        if self._stream is None:
            caps = MediaCodecCapabilities(
                media_type=AVDTP_AUDIO_MEDIA_TYPE,
                media_codec_type=A2DP_SBC_CODEC_TYPE,
                media_codec_information=info_from_format(fmt, min_bitpool, max_bitpool),
            )
            # 送り出しは自前の RelaySender で行うので、Bumble の送り出しの部品は渡さない
            source = self.protocol.add_source(caps, None)  # type: ignore[arg-type]
            self._stream = await self.protocol.create_stream(source, self._sink)  # type: ignore[arg-type]
            self._config = config
        await self._stream.start()
        channel = self._stream.rtp_channel
        assert channel is not None  # START の後は必ずある
        return channel.write, channel.peer_mtu

    async def suspend(self) -> None:
        """送るのを止める（ゲーム機が切れたとき）。イヤホンとはつないだまま。"""
        if self._stream is not None:
            try:
                await self._stream.stop()
            except Exception as e:  # noqa: BLE001  送っていない状態など
                logger.info("イヤホンへの送りを止められませんでした：%r", e)

    async def close(self) -> None:
        """イヤホンとの接続を切る。"""
        try:
            await self.connection.disconnect()
        except Exception as e:  # noqa: BLE001  もう切れている
            logger.info("イヤホンとの接続を切れませんでした：%r", e)
