"""イヤホンへの中継の取りまとめ（06 の 3.5・F-AU-04・Q-09）。

ゲーム機の音を受けるたびに on_media が呼ばれる。
- 最初の音で、送り方を決める：形式がイヤホンに収まれば SBC のまま、収まらなければ変換し直す
- 送り始めの合図（START）は、この最初の音の後に出す（合図を早く出すと遅れが増えた。04 の8章）
- 合図が通るまで（0.1〜1 秒）にたまった分は捨て、クッションをためてから一定の間隔で送る
- ゲーム機が切れたら（reset）、送るのを止めて捨てる。イヤホンとはつないだまま

asyncio の流れの中で呼ばれる前提で、待ちのある処理はタスクとして走らせる。
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Coroutine
from typing import Protocol

import numpy as np

from bt_game_audio_receiver.core.audio import FloatFrames
from bt_game_audio_receiver.core.relay import (
    FrameQueue,
    SbcCapability,
    SbcFormat,
    can_pass_through,
    frame_length,
    parse_header,
    split_media_payload,
    target_bitpool,
)
from bt_game_audio_receiver.platform.bluetooth.relay_sender import RelaySender, frames_per_packet

logger = logging.getLogger(__name__)


class Link(Protocol):
    """イヤホンとのつなぎ（本番は EarphoneLink）。"""

    capability: SbcCapability

    async def start(
        self, fmt: SbcFormat, min_bitpool: int, max_bitpool: int
    ) -> tuple[Callable[[bytes], None], int]: ...

    async def suspend(self) -> None: ...

    async def close(self) -> None: ...


class Decoder(Protocol):
    def decode_media_payload(self, payload: bytes) -> list[FloatFrames]: ...


class Encoder(Protocol):
    format: SbcFormat
    bitpool: int
    silence_frame: bytes

    def encode(self, frames: FloatFrames) -> list[bytes]: ...


# (速さ, bitpool の上限) → 変換の部品
EncoderFactory = Callable[[int, int], Encoder]
SenderFactory = Callable[..., RelaySender]


class RelayError(Exception):
    """この形式ではイヤホンへ送れない（周波数が合わないなど）。"""


class EarphoneRelay:
    def __init__(
        self,
        link: Link,
        decoder_factory: Callable[[], Decoder],
        encoder_factory: EncoderFactory,
        on_error: Callable[[Exception], None],
        sender_factory: SenderFactory = RelaySender,
    ) -> None:
        self.link = link
        self._decoder_factory = decoder_factory
        self._encoder_factory = encoder_factory
        self._on_error = on_error
        self._sender_factory = sender_factory
        self.source: tuple[SbcFormat, int] | None = None  # ゲーム機と決めた形式と bitpool の上限
        self.pass_through: bool | None = None  # 送り方。決まる前は None
        self.queue: FrameQueue | None = None
        self.sender: RelaySender | None = None
        self._decoder: Decoder | None = None
        self._encoder: Encoder | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        # 何回目の送り始めか。合図を待つ間に止められ、また始まったとき、古い待ちを無視するため
        self._generation = 0
        # 閉じ始めたら、届き続けるゲーム機の音で送り始めをやり直さない（閉じていく通り道に
        # 送り始めの合図を出すと「OPEN でない」で失敗する。実機の結合テストで起きた）
        self._closed = False
        # 止める（SUSPEND）の途中。次の送り始めは、これが終わってから合図を出す（順番を守る）
        self._suspending: asyncio.Task[None] | None = None
        # 音に掛ける倍率（音量。F-AU-05）。SBC のまま送るときは掛けられない
        self._gain = 1.0

    def set_gain(self, gain: float) -> None:
        """音量を変える（F-AU-05）。

        変換し直して送っているときは、次の音から掛ける。SBC のまま送っているときは掛けられない
        ので、100% でなくなったら送り始めからやり直し、変換し直す送り方に替える（約 0.1〜1 秒
        途切れる）。100% に戻したときは、途切れさせないよう変換し直すまま続ける。
        """
        self._gain = gain
        if self.pass_through and gain != 1.0 and not self._closed:
            logger.info("音量を変えたので、イヤホンへの送り方を変換し直しに替えます")
            self.reset()

    def set_source_format(self, fmt: SbcFormat, max_bitpool: int) -> None:
        """ゲーム機と決めた形式を受け取る（受け取りの部品が、音の通り道ができたときに知らせる）。"""
        self.source = (fmt, max_bitpool)

    # ---- 音を受けたとき ----
    def on_media(self, payload: bytes) -> None:
        if self._closed:
            return
        frames = split_media_payload(payload)
        if not frames:
            return
        if self.queue is None:
            try:
                self._begin(frames[0])
            except Exception as e:  # noqa: BLE001  送れない形式・変換の部品が作れない
                self._on_error(e)
                return
        assert self.queue is not None
        if self.pass_through:
            self.queue.push(frames)
            return
        assert self._decoder is not None and self._encoder is not None
        for pcm in self._decoder.decode_media_payload(payload):
            if self._gain != 1.0:
                pcm = pcm * np.float32(self._gain)
            self.queue.push(self._encoder.encode(pcm))

    def _begin(self, first_frame: bytes) -> None:
        """最初の音で送り方を決め、送り始めの合図を出すタスクを走らせる。"""
        cap = self.link.capability
        if self.source is not None:
            fmt, max_bitpool = self.source
        else:  # 形式の知らせが来ていなければ、枠の頭から読む（そのまま送るかは決められない）
            fmt, max_bitpool = parse_header(first_frame)[0], 0
        # 音量が 100% でなければ、音に倍率を掛けるため変換し直す（SBC のままでは掛けられない）
        self.pass_through = (
            self.source is not None
            and self._gain == 1.0
            and can_pass_through(fmt, max_bitpool, cap)
        )
        if self.pass_through:
            send_fmt, lo, hi = fmt, cap.min_bitpool, max_bitpool
            silence = None  # そのまま送るときは無音の枠を作れないので、足りない回は送らない
            frame_bytes = frame_length(fmt, max_bitpool)
        else:
            if fmt.frequency not in cap.frequencies:
                raise RelayError(f"イヤホンが {fmt.frequency} Hz を受けられない")
            self._decoder = self._decoder_factory()
            self._encoder = self._encoder_factory(fmt.frequency, target_bitpool(cap))
            enc = self._encoder
            if not can_pass_through(enc.format, enc.bitpool, cap):
                raise RelayError("変換し直した形式をイヤホンが受けられない")
            send_fmt, lo, hi = enc.format, cap.min_bitpool, enc.bitpool
            silence = enc.silence_frame
            frame_bytes = len(enc.silence_frame)
        logger.info(
            "イヤホンへの送り方：%s（bitpool の上限 %d）",
            "そのまま" if self.pass_through else "変換し直し",
            hi,
        )
        self.queue = FrameQueue(send_fmt.frame_seconds)
        self._generation += 1
        self._spawn(self._start(self._generation, send_fmt, lo, hi, silence, frame_bytes))

    async def _start(
        self,
        generation: int,
        fmt: SbcFormat,
        lo: int,
        hi: int,
        silence: bytes | None,
        frame_bytes: int,
    ) -> None:
        if self._suspending is not None:
            # 止めた直後につなぎ直したとき、止めると送り始めが入り混じらないよう、止め終わるのを待つ
            with contextlib.suppress(Exception):
                await self._suspending
            if generation != self._generation:
                return
        try:
            write, mtu = await self.link.start(fmt, lo, hi)
        except Exception as e:  # noqa: BLE001
            if generation == self._generation:
                self._on_error(e)
            return
        queue = self.queue
        if queue is None or generation != self._generation:  # 合図を待つ間に止められた
            return
        queue.clear()  # 合図が通るまでにたまった分は、遅れになるので捨てる
        self.sender = self._sender_factory(
            queue, write, frames_per_packet(mtu, frame_bytes), fmt.samples_per_frame, silence
        )
        try:
            await self.sender.run()
        except Exception as e:  # noqa: BLE001  送る途中でイヤホンへの通り道が閉じたなど
            # タスクの中で止めると、音が黙って止まり、画面は送っているままになる
            if generation == self._generation:
                self._on_error(e)

    # ---- 止める ----
    def reset(self) -> None:
        """ゲーム機が切れたとき：送るのを止めて捨てる。次の音で送り始めからやり直す。"""
        self._stop_sending()
        self._suspending = self._spawn(self.link.suspend())

    async def close(self) -> None:
        """出し先を PC に戻すとき・止めるとき：送るのを止め、イヤホンとの接続を切る。"""
        self._closed = True
        self._stop_sending()
        for task in list(self._tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self.link.close()

    def _stop_sending(self) -> None:
        self._generation += 1
        if self.sender is not None:
            self.sender.stop()
        self.sender = None
        self.queue = None
        self.pass_through = None
        self._decoder = None
        self._encoder = None

    # ---- 様子 ----
    @property
    def latency_ms(self) -> float | None:
        """ツールの中の遅れ（送り待ち）。イヤホン自身の遅れ（約 0.3 秒）は含まない。"""
        return None if self.queue is None else self.queue.queued_seconds * 1000

    def _spawn(self, coro: Coroutine[object, object, None]) -> asyncio.Task[None]:
        # asyncio は走らせたタスクを弱い参照でしか持たないので、終わるまで持っておく
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task
