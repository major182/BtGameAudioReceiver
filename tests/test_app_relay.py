"""イヤホンへの中継の取りまとめ（06 の 3.5）の単体テスト。イヤホン・変換・送る部品は偽物にする。"""

import asyncio
from collections.abc import Callable

import numpy as np
import pytest

from bt_game_audio_receiver.app.relay import EarphoneRelay, RelayError
from bt_game_audio_receiver.core.audio import FloatFrames
from bt_game_audio_receiver.core.relay import (
    JOINT_STEREO,
    LOUDNESS,
    MONO,
    STEREO,
    FrameQueue,
    SbcCapability,
    SbcFormat,
    frame_length,
)

SWITCH = SbcFormat(48000, JOINT_STEREO, 16, 8, LOUDNESS)
OUT = SbcFormat(48000, STEREO, 16, 8, LOUDNESS)


def cap(
    max_bitpool: int = 38, frequencies: frozenset[int] = frozenset({44100, 48000})
) -> SbcCapability:
    return SbcCapability(
        frequencies=frequencies,
        channel_modes=frozenset({STEREO, JOINT_STEREO}),
        blocks=frozenset({16}),
        subbands=frozenset({8}),
        allocations=frozenset({LOUDNESS}),
        min_bitpool=2,
        max_bitpool=max_bitpool,
    )


def header(fmt: SbcFormat, bitpool: int) -> bytes:
    freq = {44100: 2, 48000: 3}[fmt.frequency]
    b1 = freq << 6 | 3 << 4 | fmt.channel_mode << 2 | fmt.allocation << 1 | 1
    return bytes([0x9C, b1, bitpool, 0])


def sbc(fmt: SbcFormat, bitpool: int) -> bytes:
    h = header(fmt, bitpool)
    return h + bytes(frame_length(fmt, bitpool) - 4)


def payload(n: int = 2, fmt: SbcFormat = SWITCH, bitpool: int = 53) -> bytes:
    return bytes([n]) + sbc(fmt, bitpool) * n


class FakeLink:
    def __init__(self, capability: SbcCapability, start_error: Exception | None = None) -> None:
        self.capability = capability
        self.start_error = start_error
        self.calls: list[object] = []
        self.gate = asyncio.Event()  # 送り始めの合図が通るのを待たせる
        self.gate.set()
        self.suspend_gate = asyncio.Event()  # 止める（SUSPEND）が終わるのを待たせる
        self.suspend_gate.set()

    async def start(self, fmt: SbcFormat, lo: int, hi: int) -> tuple[Callable[[bytes], None], int]:
        self.calls.append(("start", fmt, lo, hi))
        await self.gate.wait()
        if self.start_error:
            raise self.start_error
        return (lambda _b: None), 895

    async def suspend(self) -> None:
        self.calls.append("suspend")
        await self.suspend_gate.wait()
        self.calls.append("suspended")

    async def close(self) -> None:
        self.calls.append("close")


class FakeDecoder:
    def decode_media_payload(self, payload: bytes) -> list[FloatFrames]:
        return [np.zeros((128 * (payload[0] & 0x0F), 2), np.float32)]


class FakeEncoder:
    def __init__(self, rate: int, max_bitpool: int, fmt: SbcFormat = OUT) -> None:
        self.rate, self.max_bitpool = rate, max_bitpool
        self.format = fmt
        self.bitpool = max_bitpool
        self.silence_frame = sbc(fmt, max_bitpool)

    def encode(self, frames: FloatFrames) -> list[bytes]:
        return [self.silence_frame] * (len(frames) // 128)


class FakeSender:
    def __init__(
        self, queue: FrameQueue, write: object, fpp: int, spf: int, silence: object
    ) -> None:
        self.queue, self.fpp, self.spf, self.silence = queue, fpp, spf, silence
        self.stopped = asyncio.Event()
        self.run_error: Exception | None = None

    def stop(self) -> None:
        self.stopped.set()

    async def run(self) -> None:
        await self.stopped.wait()
        if self.run_error is not None:
            raise self.run_error


class Env:
    def __init__(
        self, capability: SbcCapability, encoder_fmt: SbcFormat = OUT, **link_kw: object
    ) -> None:
        self.link = FakeLink(capability, **link_kw)  # type: ignore[arg-type]
        self.errors: list[Exception] = []
        self.senders: list[FakeSender] = []
        self.encoders: list[FakeEncoder] = []

        def encoder(rate: int, max_bitpool: int) -> FakeEncoder:
            e = FakeEncoder(rate, max_bitpool, encoder_fmt)
            self.encoders.append(e)
            return e

        def sender(*args: object) -> FakeSender:
            s = FakeSender(*args)  # type: ignore[arg-type]
            self.senders.append(s)
            return s

        self.relay = EarphoneRelay(self.link, FakeDecoder, encoder, self.errors.append, sender)  # type: ignore[arg-type]


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def test_pass_through_when_format_fits() -> None:
    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(2))
        await settle()
        assert env.relay.pass_through is True
        assert env.link.calls == [("start", SWITCH, 2, 53)]
        s = env.senders[0]
        assert s.silence is None  # そのまま送るときは無音で埋めない
        assert s.spf == 128
        assert s.fpp == 7  # Switch 2 の枠は 119 バイト。包みの上限 895 から見出しを引くと 7 枠
        env.relay.on_media(payload(3))
        assert s.queue.queued_frames == 3  # 合図の前の 2 枠は捨て、後の 3 枠が残る
        await env.relay.close()
        assert env.link.calls[-1] == "close"

    asyncio.run(main())


def test_reencode_when_bitpool_is_over() -> None:
    """JVC HA-A5T（上限 38）と Switch 2（上限 53）：変換し直す。目標は上限の9割。"""

    async def main() -> None:
        env = Env(cap(max_bitpool=38))
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(2))
        await settle()
        assert env.relay.pass_through is False
        assert (env.encoders[0].rate, env.encoders[0].max_bitpool) == (48000, 34)
        assert env.link.calls == [("start", OUT, 2, 34)]
        assert env.senders[0].silence == env.encoders[0].silence_frame
        env.relay.on_media(payload(4))
        assert env.senders[0].queue.queued_frames == 4  # 戻して変換し直した枠
        assert env.relay.latency_ms == pytest.approx(4 * 128 / 48000 * 1000)
        await env.relay.close()

    asyncio.run(main())


def test_without_source_format_reencodes() -> None:
    """形式の知らせがないときは、そのまま送れるか決められないので変換し直す。"""

    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.on_media(payload(1))
        await settle()
        assert env.relay.pass_through is False
        await env.relay.close()

    asyncio.run(main())


def test_frames_queued_while_starting_are_dropped() -> None:
    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.set_source_format(SWITCH, 53)
        env.link.gate.clear()
        env.relay.on_media(payload(2))
        env.relay.on_media(payload(5))  # 合図を待つ間に届いた
        await settle()
        assert env.relay.queue is not None and env.relay.queue.queued_frames == 7
        env.link.gate.set()
        await settle()
        assert env.relay.queue.queued_frames == 0  # 合図が通ったら捨てる
        await env.relay.close()

    asyncio.run(main())


def test_reset_while_starting_ignores_old_start() -> None:
    """合図を待つ間にゲーム機が切れ、また音が来た：古い待ちからは送り始めない。"""

    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.set_source_format(SWITCH, 53)
        env.link.gate.clear()
        env.relay.on_media(payload(1))
        await settle()
        env.relay.reset()
        env.relay.on_media(payload(1))
        env.link.gate.set()
        await settle()
        assert len(env.senders) == 1  # 新しい待ちの分だけ
        assert "suspend" in env.link.calls
        await env.relay.close()

    asyncio.run(main())


def test_reset_stops_sender_and_next_media_restarts() -> None:
    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(1))
        await settle()
        env.relay.reset()
        await settle()
        assert env.senders[0].stopped.is_set()
        assert env.relay.latency_ms is None and env.relay.pass_through is None
        env.relay.on_media(payload(1))
        await settle()
        assert len(env.senders) == 2
        await env.relay.close()

    asyncio.run(main())


def test_media_while_closing_does_not_restart() -> None:
    """閉じている途中に届いた音で、送り始めをやり直さない（実機の結合テストで起きた）。"""

    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(1))
        await settle()
        closing = asyncio.create_task(env.relay.close())
        await asyncio.sleep(0)  # close が送るのを止めて、タスクの終わりを待ち始める
        env.relay.on_media(payload(1))
        await closing
        env.relay.on_media(payload(1))  # 閉じた後も同じ
        await settle()
        starts = [c for c in env.link.calls if isinstance(c, tuple) and c[0] == "start"]
        assert len(starts) == 1
        assert len(env.senders) == 1
        assert env.errors == []

    asyncio.run(main())


@pytest.mark.parametrize("stopped_by_us", [False, True])
def test_send_error_is_reported_unless_stopped(stopped_by_us: bool) -> None:
    """送る途中の失敗（通り道が閉じたなど）を知らせる。自分で止めた後の失敗は知らせない。"""

    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(1))
        await settle()
        sender = env.senders[0]
        boom = OSError("通り道が閉じた")
        sender.run_error = boom
        if stopped_by_us:
            env.relay.reset()
        else:
            sender.stopped.set()
        await settle()
        assert env.errors == ([] if stopped_by_us else [boom])

    asyncio.run(main())


def test_restart_waits_for_suspend_to_finish() -> None:
    """止めた直後に音が来ても、止め終わってから送り始めの合図を出す。"""

    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(1))
        await settle()
        env.link.suspend_gate.clear()
        env.relay.reset()
        env.relay.on_media(payload(1))
        await settle()
        assert env.link.calls[-1] == "suspend"  # まだ送り始めない
        env.link.suspend_gate.set()
        await settle()
        names = [c[0] if isinstance(c, tuple) else c for c in env.link.calls]
        assert names == ["start", "suspend", "suspended", "start"]
        await env.relay.close()

    asyncio.run(main())


def test_restart_after_suspend_ignored_when_stopped_again() -> None:
    """止め終わるのを待つ間に、また止められたら、古い送り始めはしない。"""

    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(1))
        await settle()
        env.link.suspend_gate.clear()
        env.relay.reset()
        env.relay.on_media(payload(1))
        await settle()
        env.relay.reset()
        env.link.suspend_gate.set()
        await settle()
        starts = [c for c in env.link.calls if isinstance(c, tuple)]
        assert len(starts) == 1

    asyncio.run(main())


def test_start_error_is_reported() -> None:
    async def main() -> None:
        boom = RuntimeError("受け口に断られた")
        env = Env(cap(max_bitpool=53), start_error=boom)
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(1))
        await settle()
        assert env.errors == [boom]
        assert env.senders == []

    asyncio.run(main())


def test_start_error_after_reset_is_not_reported() -> None:
    async def main() -> None:
        env = Env(cap(max_bitpool=53), start_error=RuntimeError("x"))
        env.relay.set_source_format(SWITCH, 53)
        env.link.gate.clear()
        env.relay.on_media(payload(1))
        await settle()
        env.relay.reset()
        env.link.gate.set()
        await settle()
        assert env.errors == []  # もう使わない待ちの失敗は知らせない

    asyncio.run(main())


@pytest.mark.parametrize(
    ("capability", "encoder_fmt"),
    [
        (cap(frequencies=frozenset({44100})), OUT),  # イヤホンが 48 kHz を受けない
        (cap(), SbcFormat(48000, MONO, 16, 8, LOUDNESS)),  # 変換した形式を受けない
    ],
)
def test_unsupported_formats_are_errors(capability: SbcCapability, encoder_fmt: SbcFormat) -> None:
    async def main() -> None:
        env = Env(capability, encoder_fmt)
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(1))
        await settle()
        assert len(env.errors) == 1 and isinstance(env.errors[0], RelayError)
        assert env.relay.queue is None
        assert env.link.calls == []

    asyncio.run(main())


def test_empty_payload_is_ignored() -> None:
    async def main() -> None:
        env = Env(cap())
        env.relay.on_media(b"")
        env.relay.on_media(b"\x00")
        assert env.relay.queue is None

    asyncio.run(main())


class LoudDecoder:
    """大きさ 0.8 の音を返す（倍率が掛かったかを見るため）。"""

    def decode_media_payload(self, payload: bytes) -> list[FloatFrames]:
        return [np.full((128 * (payload[0] & 0x0F), 2), 0.8, np.float32)]


def test_gain_is_applied_when_reencoding() -> None:
    """変換し直して送るときは、戻した音に倍率を掛けてから変換する（F-AU-05）。"""

    async def main() -> None:
        env = Env(cap(max_bitpool=38))
        seen: list[float] = []
        env.relay._decoder_factory = LoudDecoder
        env.relay.set_source_format(SWITCH, 53)
        env.relay.set_gain(0.25)
        env.relay.on_media(payload(1))
        await settle()
        encoder = env.encoders[0]
        orig = encoder.encode

        def encode(frames: FloatFrames) -> list[bytes]:
            seen.append(float(frames.max()))
            return orig(frames)

        encoder.encode = encode  # type: ignore[method-assign]
        env.relay.on_media(payload(1))
        assert seen == [pytest.approx(0.2)]
        assert "suspend" not in env.link.calls  # 変換し直す間は、送り直さない
        await env.relay.close()

    asyncio.run(main())


def test_gain_below_full_switches_pass_through_to_reencode() -> None:
    """SBC のまま送っている間に 100% 未満にした：送り直して、変換し直す送り方に替える。

    初めから 100% 未満なら、形式が収まっても変換し直す。100% に戻しても送り直さない。
    """

    async def main() -> None:
        env = Env(cap(max_bitpool=53))
        env.relay.set_source_format(SWITCH, 53)
        env.relay.on_media(payload(1))
        await settle()
        assert env.relay.pass_through is True
        env.relay.set_gain(1.0)  # 100% のままなら何もしない
        assert "suspend" not in env.link.calls
        env.relay.set_gain(0.5)
        await settle()
        assert "suspend" in env.link.calls
        assert env.senders[0].stopped.is_set()
        env.relay.on_media(payload(1))
        await settle()
        assert env.relay.pass_through is False
        suspends = env.link.calls.count("suspend")
        env.relay.set_gain(1.0)
        await settle()
        assert env.link.calls.count("suspend") == suspends  # 途切れさせない
        assert env.relay.pass_through is False
        await env.relay.close()
        env.relay.set_gain(0.5)  # 閉じた後は送り直さない
        assert env.link.calls.count("suspend") == suspends

    asyncio.run(main())
