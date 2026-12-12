"""イヤホンへの中継の判断（06 の 3.5・F-AU-04・Q-09）。

Bluetooth に触れないので、単体テストで確かめる。

- SBC の枠の頭を読む：形式と枠の長さが分かる。包み（RTP の中身）を枠ごとに分けるのに使う
- そのまま送れるか：ゲーム機と決めた形式が、イヤホンの受けられる形式に収まるか
- 送り待ち：送る前の枠の列。最初にクッション（80 ms）をため、
  たまりすぎたら（200 ms）古い枠から捨てる。
  足りないときは、足りない枠の数を返す（変換し直すときは無音の枠で埋める。そのまま送るときは埋めない）

SBC の枠の頭（4 バイト）：
  0：同期の印 0x9C
  1：上から サンプリング周波数（2 ビット）・ブロック数（2）・チャンネルの形（2）・
     割り当て方（1）・サブバンド数（1）
  2：bitpool（音の細かさ。大きいほど音が良く、枠が長い）
  3：誤りの検査の値
"""

import math
from dataclasses import dataclass

SYNC = 0x9C
HEADER_BYTES = 4

MONO, DUAL_CHANNEL, STEREO, JOINT_STEREO = 0, 1, 2, 3
LOUDNESS, SNR = 0, 1
_FREQUENCIES = (16000, 32000, 44100, 48000)
_BLOCKS = (4, 8, 12, 16)
_SUBBANDS = (4, 8)


@dataclass(frozen=True)
class SbcFormat:
    """SBC の形式（bitpool を除く）。チャンネルの形・割り当て方は上の定数の値。"""

    frequency: int
    channel_mode: int
    blocks: int
    subbands: int
    allocation: int

    @property
    def channels(self) -> int:
        return 1 if self.channel_mode == MONO else 2

    @property
    def samples_per_frame(self) -> int:
        """1枠に入るサンプルの数（チャンネルごと）。"""
        return self.blocks * self.subbands

    @property
    def frame_seconds(self) -> float:
        return self.samples_per_frame / self.frequency


@dataclass(frozen=True)
class SbcCapability:
    """イヤホンが受けられる SBC の範囲（AVDTP の受け口が知らせる値）。"""

    frequencies: frozenset[int]
    channel_modes: frozenset[int]
    blocks: frozenset[int]
    subbands: frozenset[int]
    allocations: frozenset[int]
    min_bitpool: int
    max_bitpool: int


def parse_header(frame: bytes) -> tuple[SbcFormat, int]:
    """枠の頭から、形式と bitpool を読む。SBC の枠でなければ ValueError。"""
    if len(frame) < HEADER_BYTES or frame[0] != SYNC:
        raise ValueError("SBC の枠ではない")
    b = frame[1]
    fmt = SbcFormat(
        frequency=_FREQUENCIES[(b >> 6) & 0x3],
        blocks=_BLOCKS[(b >> 4) & 0x3],
        channel_mode=(b >> 2) & 0x3,
        allocation=(b >> 1) & 0x1,
        subbands=_SUBBANDS[b & 0x1],
    )
    return fmt, frame[2]


def frame_length(fmt: SbcFormat, bitpool: int) -> int:
    """枠の長さ（バイト）。A2DP の仕様書の SBC の付録の式。"""
    length = HEADER_BYTES + (4 * fmt.subbands * fmt.channels) // 8
    if fmt.channel_mode in (MONO, DUAL_CHANNEL):
        bits = fmt.blocks * fmt.channels * bitpool
    elif fmt.channel_mode == STEREO:
        bits = fmt.blocks * bitpool
    else:  # ジョイントステレオは、サブバンドごとの「まとめたか」の印の分が増える
        bits = fmt.subbands + fmt.blocks * bitpool
    return length + math.ceil(bits / 8)


def split_frames(sbc: bytes) -> list[bytes]:
    """SBC のバイト列を枠に分ける。途中で形が崩れたら、そこまでの枠を返す。"""
    frames: list[bytes] = []
    pos = 0
    while pos + HEADER_BYTES <= len(sbc):
        try:
            fmt, bitpool = parse_header(sbc[pos : pos + HEADER_BYTES])
        except ValueError:
            break
        n = frame_length(fmt, bitpool)
        if pos + n > len(sbc):
            break  # 枠の途中で終わっている
        frames.append(sbc[pos : pos + n])
        pos += n
    return frames


def split_media_payload(payload: bytes) -> list[bytes]:
    """A2DP の包みの中身（先頭の1バイトが見出し。下位4ビットが枠の数）を枠に分ける。"""
    if not payload:
        return []
    return split_frames(payload[1:])[: payload[0] & 0x0F]


def can_pass_through(fmt: SbcFormat, max_bitpool: int, cap: SbcCapability) -> bool:
    """ゲーム機と決めた形式（と bitpool の上限）のまま、イヤホンへ送れるか（F-AU-04）。"""
    return (
        fmt.frequency in cap.frequencies
        and fmt.channel_mode in cap.channel_modes
        and fmt.blocks in cap.blocks
        and fmt.subbands in cap.subbands
        and fmt.allocation in cap.allocations
        and cap.min_bitpool <= max_bitpool <= cap.max_bitpool
    )


def target_bitpool(cap: SbcCapability) -> int:
    """変換し直すときに目指す bitpool：イヤホンの上限の9割（下限は下回らない）。"""
    return max(cap.min_bitpool, int(cap.max_bitpool * 0.9))


class FrameQueue:
    """送り待ちの枠の列（06 の 3.5）。

    S-6 の試作で、クッション 80 ms・上限 200 ms で、遅れ 0.2〜0.3 秒・途切れなしだった（04 の8章）。
    """

    def __init__(
        self, frame_seconds: float, prebuffer_seconds: float = 0.08, max_seconds: float = 0.2
    ) -> None:
        if frame_seconds <= 0 or prebuffer_seconds < 0 or max_seconds < prebuffer_seconds:
            raise ValueError("送り待ちの長さの指定が正しくない")
        self.frame_seconds = frame_seconds
        self.prebuffer_frames = math.ceil(prebuffer_seconds / frame_seconds)
        self.max_frames = math.ceil(max_seconds / frame_seconds)
        self._frames: list[bytes] = []
        self.started = False  # クッションがたまり、送り始めたか
        self.underruns = 0  # 足りなかった回数
        self.trimmed_frames = 0  # 捨てた枠の数

    @property
    def queued_frames(self) -> int:
        return len(self._frames)

    @property
    def queued_seconds(self) -> float:
        return len(self._frames) * self.frame_seconds

    def push(self, frames: list[bytes]) -> None:
        """枠を足す。上限を超えたら、古い枠から捨ててクッションの量に戻す（遅れを持ち込まない）。"""
        self._frames.extend(frames)
        if len(self._frames) > self.max_frames:
            drop = len(self._frames) - self.prebuffer_frames
            del self._frames[:drop]
            self.trimmed_frames += drop

    def take(self, count: int) -> tuple[list[bytes], int]:
        """送る枠を count 個まで取り出す。(取り出した枠, 足りない数) を返す。

        送り始める前は、クッションがたまるまで何も返さない（足りないとは数えない）。
        """
        if count <= 0:
            return [], 0
        if not self.started:
            if len(self._frames) < max(count, self.prebuffer_frames):
                return [], 0
            self.started = True
        got = self._frames[:count]
        del self._frames[:count]
        missing = count - len(got)
        if missing:
            self.underruns += 1
        return got, missing

    def clear(self) -> None:
        """捨てて、送り始める前に戻す（ゲーム機が切れたとき・送り始めの合図のとき）。"""
        self._frames.clear()
        self.started = False
