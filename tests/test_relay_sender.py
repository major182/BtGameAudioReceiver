"""一定の間隔でイヤホンへ送る部品（06 の 3.5）の単体テスト。時計は偽物にする。"""

import asyncio

import pytest
from bumble.rtp import MediaPacket

from bt_game_audio_receiver.core.relay import FrameQueue
from bt_game_audio_receiver.platform.bluetooth.relay_sender import RelaySender, frames_per_packet

SILENCE = b"S"


@pytest.mark.parametrize(
    ("mtu", "frame_bytes", "wanted", "expected"),
    [
        (895, 88, 8, 8),  # 余裕がある：望んだ数
        (13 + 88 * 3, 88, 8, 3),  # MTU に3枠だけ入る（ちょうど）
        (13 + 88 * 3 - 1, 88, 8, 2),  # 1バイト足りない
        (20, 88, 8, 1),  # 1枠も入らなくても1枠は送る
        (5000, 10, 20, 15),  # 見出しの4ビットの上限
    ],
)
def test_frames_per_packet(mtu: int, frame_bytes: int, wanted: int, expected: int) -> None:
    assert frames_per_packet(mtu, frame_bytes, wanted) == expected


def make(silence: bytes | None = SILENCE, frames: int = 0) -> tuple[RelaySender, list[bytes]]:
    q = FrameQueue(0.01, prebuffer_seconds=0.02, max_seconds=1.0)  # クッション 2 枠
    q.push([bytes([i]) for i in range(frames)])
    sent: list[bytes] = []
    return RelaySender(q, sent.append, 2, 128, silence), sent


def test_nothing_is_sent_before_cushion() -> None:
    sender, sent = make(frames=1)
    sender.send_once()
    assert sent == []


def test_packets_carry_frames_sequence_and_timestamp() -> None:
    sender, sent = make(frames=4)
    sender.send_once()
    sender.send_once()
    p1, p2 = (MediaPacket.from_bytes(b) for b in sent)
    assert (p1.sequence_number, p1.timestamp, p1.payload_type) == (0, 0, 96)
    assert bytes(p1.payload) == bytes([2, 0, 1])  # 見出し（枠の数）＋枠
    assert (p2.sequence_number, p2.timestamp) == (1, 256)  # 2 枠 × 128 サンプル


def test_missing_frames_are_filled_with_silence() -> None:
    sender, sent = make(frames=3)
    sender.send_once()
    sender.send_once()  # 1 枠しかない
    assert bytes(MediaPacket.from_bytes(sent[1]).payload) == bytes([2, 2]) + SILENCE
    sender.send_once()  # 空：全部無音
    assert bytes(MediaPacket.from_bytes(sent[2]).payload) == bytes([2]) + SILENCE * 2


def test_pass_through_does_not_fill() -> None:
    sender, sent = make(silence=None, frames=3)
    sender.send_once()
    sender.send_once()
    sender.send_once()
    assert len(sent) == 2  # 3 回目は送るものがない
    assert bytes(MediaPacket.from_bytes(sent[1]).payload) == bytes([1, 2])


def test_sequence_and_timestamp_wrap() -> None:
    sender, sent = make(frames=4)
    sender.sequence, sender.timestamp = 0xFFFF, 0xFFFFFFFF - 100
    sender.send_once()
    sender.send_once()
    p = MediaPacket.from_bytes(sent[1])
    assert p.sequence_number == 0
    assert p.timestamp == 155  # 0xFFFFFFFF - 100 + 256 を 32 ビットで回す


def test_run_keeps_absolute_schedule() -> None:
    """待ちが遅れても、次の時刻は最初の時刻から決める（誤差が積み重ならない）。"""
    now = [100.0]
    slept: list[float] = []
    sender: RelaySender

    async def sleep(seconds: float) -> None:
        slept.append(round(seconds, 6))
        now[0] += seconds + 0.005  # 毎回 5 ms 寝過ごす
        if len(slept) == 3:
            sender.stop()

    q = FrameQueue(0.01, prebuffer_seconds=0.0)
    sender = RelaySender(q, lambda _b: None, 2, 128, SILENCE, clock=lambda: now[0], sleep=sleep)
    asyncio.run(sender.run())
    assert slept == [0.02, 0.015, 0.015]  # 寝過ごした分だけ、次の待ちを短くする
