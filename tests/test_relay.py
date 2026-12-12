"""イヤホンへの中継の判断（06 の 3.5）の単体テスト。"""

import pytest

from bt_game_audio_receiver.core.relay import (
    DUAL_CHANNEL,
    JOINT_STEREO,
    LOUDNESS,
    MONO,
    SNR,
    STEREO,
    FrameQueue,
    SbcCapability,
    SbcFormat,
    can_pass_through,
    frame_length,
    parse_header,
    split_frames,
    split_media_payload,
    target_bitpool,
)

SWITCH = SbcFormat(48000, JOINT_STEREO, 16, 8, LOUDNESS)


def header(fmt: SbcFormat, bitpool: int) -> bytes:
    freq = {16000: 0, 32000: 1, 44100: 2, 48000: 3}[fmt.frequency]
    blocks = {4: 0, 8: 1, 12: 2, 16: 3}[fmt.blocks]
    b1 = freq << 6 | blocks << 4 | fmt.channel_mode << 2 | fmt.allocation << 1 | (fmt.subbands == 8)
    return bytes([0x9C, b1, bitpool, 0])


def frame(fmt: SbcFormat, bitpool: int, fill: int = 0) -> bytes:
    h = header(fmt, bitpool)
    return h + bytes([fill]) * (frame_length(fmt, bitpool) - len(h))


# ---- 枠の頭・長さ ----
@pytest.mark.parametrize(
    "fmt",
    [
        SbcFormat(16000, MONO, 4, 4, SNR),
        SbcFormat(32000, DUAL_CHANNEL, 8, 8, LOUDNESS),
        SbcFormat(44100, STEREO, 12, 4, SNR),
        SWITCH,
    ],
)
def test_parse_header_round_trip(fmt: SbcFormat) -> None:
    assert parse_header(header(fmt, 31)) == (fmt, 31)


@pytest.mark.parametrize("data", [b"", b"\x9c\x00\x00", b"\x00\xff\x20\x00"])
def test_parse_header_rejects_non_sbc(data: bytes) -> None:
    with pytest.raises(ValueError):
        parse_header(data)


@pytest.mark.parametrize(
    ("fmt", "bitpool", "length"),
    [
        (SbcFormat(48000, STEREO, 16, 8, LOUDNESS), 52, 116),  # PyAV の出力で確かめた値
        (SbcFormat(48000, STEREO, 16, 8, LOUDNESS), 38, 88),
        (SbcFormat(48000, JOINT_STEREO, 16, 8, LOUDNESS), 19, 51),
        (SbcFormat(48000, MONO, 16, 8, LOUDNESS), 31, 4 + 4 + 62),
        (SbcFormat(48000, DUAL_CHANNEL, 16, 4, LOUDNESS), 31, 4 + 4 + 124),
    ],
)
def test_frame_length(fmt: SbcFormat, bitpool: int, length: int) -> None:
    assert frame_length(fmt, bitpool) == length


def test_format_properties() -> None:
    assert SWITCH.channels == 2
    assert SbcFormat(48000, MONO, 16, 8, 0).channels == 1
    assert SWITCH.samples_per_frame == 128
    assert SWITCH.frame_seconds == pytest.approx(128 / 48000)


# ---- 枠に分ける ----
def test_split_frames_and_media_payload() -> None:
    a, b, c = frame(SWITCH, 53, 1), frame(SWITCH, 53, 2), frame(SWITCH, 30, 3)
    assert split_frames(a + b + c) == [a, b, c]
    assert split_media_payload(bytes([3]) + a + b + c) == [a, b, c]
    assert split_media_payload(bytes([2]) + a + b + c) == [a, b]  # 見出しの数まで


@pytest.mark.parametrize("tail", [b"\x9c\xff", b"\x00\x00\x00\x00"])
def test_split_frames_stops_at_broken_data(tail: bytes) -> None:
    a = frame(SWITCH, 53)
    assert split_frames(a + tail) == [a]
    assert split_frames(a + a[:-1]) == [a]  # 枠の途中で終わる


def test_split_media_payload_empty() -> None:
    assert split_media_payload(b"") == []


# ---- そのまま送れるか ----
ALL = SbcCapability(
    frequencies=frozenset({44100, 48000}),
    channel_modes=frozenset({MONO, DUAL_CHANNEL, STEREO, JOINT_STEREO}),
    blocks=frozenset({4, 8, 12, 16}),
    subbands=frozenset({4, 8}),
    allocations=frozenset({LOUDNESS, SNR}),
    min_bitpool=2,
    max_bitpool=53,
)


def with_(**changes: object) -> SbcCapability:
    values = {**ALL.__dict__, **changes}
    return SbcCapability(**values)


@pytest.mark.parametrize(
    ("cap", "max_bitpool", "expected"),
    [
        (ALL, 53, True),  # 上限ちょうど
        (with_(max_bitpool=52), 53, False),  # 上限を1つ超える
        (with_(max_bitpool=38), 53, False),  # JVC HA-A5T と Switch 2
        (with_(min_bitpool=54), 53, False),  # 下限より小さい（異常な受け口）
        (with_(frequencies=frozenset({44100})), 53, False),
        (with_(channel_modes=frozenset({STEREO})), 53, False),
        (with_(blocks=frozenset({8})), 53, False),
        (with_(subbands=frozenset({4})), 53, False),
        (with_(allocations=frozenset({SNR})), 53, False),
    ],
)
def test_can_pass_through(cap: SbcCapability, max_bitpool: int, expected: bool) -> None:
    assert can_pass_through(SWITCH, max_bitpool, cap) is expected


@pytest.mark.parametrize(
    ("lo", "hi", "target"), [(2, 38, 34), (2, 53, 47), (30, 31, 30), (2, 2, 2)]
)
def test_target_bitpool(lo: int, hi: int, target: int) -> None:
    assert target_bitpool(with_(min_bitpool=lo, max_bitpool=hi)) == target


# ---- 送り待ち ----
FRAME = 0.01  # 1枠 10 ms として数えやすくする


def frames(n: int, start: int = 0) -> list[bytes]:
    return [bytes([i % 256]) for i in range(start, start + n)]


def test_queue_waits_for_cushion_then_sends() -> None:
    q = FrameQueue(FRAME, prebuffer_seconds=0.08, max_seconds=0.2)  # クッション 8 枠・上限 20 枠
    q.push(frames(7))
    assert q.take(2) == ([], 0)  # 1つ足りない：送り始めない（足りないとは数えない）
    assert not q.started and q.underruns == 0
    q.push(frames(1, 7))
    got, missing = q.take(2)  # ちょうどたまった
    assert got == frames(2) and missing == 0 and q.started
    assert q.queued_frames == 6
    assert q.queued_seconds == pytest.approx(0.06)


def test_queue_reports_missing_after_start() -> None:
    q = FrameQueue(FRAME, prebuffer_seconds=0.02, max_seconds=0.2)
    q.push(frames(3))
    assert q.take(2) == (frames(2), 0)
    assert q.take(2) == (frames(1, 2), 1)  # 1つ足りない
    assert q.take(2) == ([], 2)  # 空：全部足りない
    assert q.underruns == 2
    q.push(frames(1, 9))
    assert q.take(1) == (frames(1, 9), 0)  # 送り始めた後は、クッションを待たずに続ける


def test_queue_waits_for_count_when_larger_than_cushion() -> None:
    q = FrameQueue(FRAME, prebuffer_seconds=0.0, max_seconds=0.2)
    q.push(frames(1))
    assert q.take(2) == ([], 0)


def test_queue_trims_to_cushion_when_over_limit() -> None:
    q = FrameQueue(FRAME, prebuffer_seconds=0.08, max_seconds=0.2)
    q.push(frames(20))
    assert q.queued_frames == 20 and q.trimmed_frames == 0  # 上限ちょうどは捨てない
    q.push(frames(1, 20))
    assert q.queued_frames == 8 and q.trimmed_frames == 13  # 古い枠から捨てて 8 枠に
    assert q.take(1) == (frames(1, 13), 0)


def test_queue_clear_returns_to_waiting() -> None:
    q = FrameQueue(FRAME, prebuffer_seconds=0.02)
    q.push(frames(5))
    q.take(1)
    q.clear()
    assert q.queued_frames == 0 and not q.started
    q.push(frames(1))
    assert q.take(1) == ([], 0)  # またクッションを待つ


def test_queue_take_zero() -> None:
    q = FrameQueue(FRAME)
    assert q.take(0) == ([], 0)


@pytest.mark.parametrize(
    ("frame_s", "pre", "max_s"), [(0.0, 0.08, 0.2), (0.01, -0.1, 0.2), (0.01, 0.3, 0.2)]
)
def test_queue_rejects_bad_settings(frame_s: float, pre: float, max_s: float) -> None:
    with pytest.raises(ValueError):
        FrameQueue(frame_s, pre, max_s)
