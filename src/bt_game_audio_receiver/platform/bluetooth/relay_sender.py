"""一定の間隔でイヤホンへ送る（06 の 3.5「送る」）。

PC の時計で、包み1つ分（例：SBC 8 枠＝約 21 ms）ごとに送り待ちから取り出し、
RTP の包みにして送る。決まった時刻を基準に次の時刻を決めるので、待ちの誤差が積み重ならない。
Bumble の MediaPacketPump は、たまった分を取り戻さず、足りないときに無音を足せないため、自前で持つ。
"""

import asyncio
import time
from collections.abc import Awaitable, Callable

from bumble.rtp import MediaPacket

from bt_game_audio_receiver.core.relay import FrameQueue

PAYLOAD_TYPE = 96  # A2DP の音の包みでよく使われる番号（動的に決める範囲の最初）
MAX_FRAMES_PER_PACKET = 15  # 包みの見出しの「枠の数」は 4 ビット


def frames_per_packet(mtu: int, frame_bytes: int, wanted: int = 8) -> int:
    """1つの包みに入れる枠の数。包みの上限（MTU）から RTP の見出し 12＋1 バイトを引いて決める。"""
    fit = (mtu - 13) // frame_bytes
    return max(1, min(wanted, fit, MAX_FRAMES_PER_PACKET))


class RelaySender:
    def __init__(
        self,
        queue: FrameQueue,
        write: Callable[[bytes], None],
        frames_per_packet: int,
        samples_per_frame: int,
        silence: bytes | None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.queue = queue
        self.write = write
        self.frames_per_packet = frames_per_packet
        self.samples_per_frame = samples_per_frame
        self.silence = silence  # None なら、足りない分は埋めない（そのまま送るとき）
        self.clock = clock
        self.sleep = sleep
        self.sequence = 0
        self.timestamp = 0  # サンプルの数で数える（RTP の決まり）
        self.packets = 0
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def send_once(self) -> None:
        """1回分を取り出して送る。何もなければ送らない。"""
        frames, missing = self.queue.take(self.frames_per_packet)
        if missing and self.silence is not None and self.queue.started:
            frames = frames + [self.silence] * missing
        if not frames:
            return
        payload = bytes([len(frames)]) + b"".join(frames)
        packet = MediaPacket(
            2, 0, 0, 0, self.sequence, self.timestamp, 0, [], PAYLOAD_TYPE, payload
        )
        self.write(bytes(packet))
        self.sequence = (self.sequence + 1) & 0xFFFF
        self.timestamp = (self.timestamp + len(frames) * self.samples_per_frame) & 0xFFFFFFFF
        self.packets += 1

    async def run(self) -> None:
        """stop() が呼ばれるまで、一定の間隔で送る。"""
        interval = self.frames_per_packet * self.queue.frame_seconds
        start = self.clock()
        ticks = 0
        while not self._stop:
            self.send_once()
            ticks += 1
            await self.sleep(max(0.0, start + ticks * interval - self.clock()))
