"""音の形式の変換と、ため込み（06 の 3.2・F-AU-01・NF-PF-01・03）。

Bluetooth から届く音は、届く間隔にむらがある（Switch 2 で最大約 38 ms）。
一方、音の出力（sounddevice）は一定の間隔で「次の音をちょうだい」と呼びに来る。
その間に「ため込み」を置いて、むらを吸収する。

数の計算は numpy でまとめて行う。1秒に約10万個の数を扱うため、
Python で1個ずつ回すと、出力の呼び出し（約 10 ms ごと）に間に合わないおそれがある。
"""

import threading
from collections import deque

import numpy as np
import numpy.typing as npt

FloatFrames = npt.NDArray[np.float32]

# 16 ビットの整数の音の最大の大きさ。これで割ると -1.0〜1.0 の小数になる
_INT16_SCALE = 32768.0


def to_float_frames(pcm: npt.NDArray[np.generic], planar: bool, channels: int) -> FloatFrames:
    """PyAV が出した音を、出力に渡す形（行＝時間、列＝左右、-1.0〜1.0 の小数）に直す。

    - planar（左右が別々の並び。PyAV の SBC は s16p）なら、形が (左右, 時間) なので入れ替える
    - そうでなければ、左右が交互に並んだ1列なので、(時間, 左右) に組み直す
    - 16 ビットの整数なら 32768 で割る。試作で割り忘れて大きなノイズを出したため、必ずここを通す
    """
    frames = pcm.T if planar else pcm.reshape(-1, channels)
    if frames.dtype == np.int16:
        return (frames.astype(np.float32) / _INT16_SCALE).astype(np.float32)
    return frames.astype(np.float32)


class JitterBuffer:
    """届いた音をためておき、出力の呼び出しに一定の量ずつ渡す。

    - 鳴らし始める前に prebuffer_frames だけためる
    - 足りなくなったら、無音を渡して、もう一度ためてから鳴らす（途切れとして数える）
    - 音の高さを変えて詰めることはしない（試作で不協和音とジー音の原因になった：04 の8章）

    届く側（Bluetooth のスレッド）と出す側（sounddevice のスレッド）から同時に呼ばれるので、
    中身はロックで守る。
    """

    def __init__(self, channels: int, prebuffer_frames: int) -> None:
        if channels < 1:
            raise ValueError("channels は 1 以上")
        if prebuffer_frames < 0:
            raise ValueError("prebuffer_frames は 0 以上")
        self.channels = channels
        self.prebuffer_frames = prebuffer_frames
        self._queue: deque[FloatFrames] = deque()
        self._queued = 0
        self._playing = False
        self._lock = threading.Lock()
        self.underruns = 0  # 足りなくなった回数（途切れ）

    @property
    def queued_frames(self) -> int:
        """いまためている量（フレームの数。1フレーム＝左右1組の音）。"""
        with self._lock:
            return self._queued

    @property
    def playing(self) -> bool:
        """ため終わって鳴らしているか。"""
        with self._lock:
            return self._playing

    def push(self, frames: FloatFrames) -> None:
        """届いた音をためる。"""
        if frames.ndim != 2 or frames.shape[1] != self.channels:
            raise ValueError(f"形が (時間, {self.channels}) ではない：{frames.shape}")
        if len(frames) == 0:
            return
        with self._lock:
            self._queue.append(frames)
            self._queued += len(frames)
            if not self._playing and self._queued >= self.prebuffer_frames:
                self._playing = True

    def pull(self, out: FloatFrames) -> None:
        """出力の呼び出しで、out をためた音で埋める。足りない分は無音にする。"""
        out.fill(0)
        needed = len(out)
        with self._lock:
            if not self._playing:
                return
            filled = 0
            while filled < needed and self._queue:
                head = self._queue[0]
                take = min(needed - filled, len(head))
                out[filled : filled + take] = head[:take]
                filled += take
                if take == len(head):
                    self._queue.popleft()
                else:
                    self._queue[0] = head[take:]
            self._queued -= filled
            if filled < needed:
                # 足りなくなった：もう一度ためてから鳴らす
                self.underruns += 1
                self._playing = False

    def clear(self) -> None:
        """ためた音を捨てて、鳴らし始める前に戻す（接続が切れたときなど）。"""
        with self._lock:
            self._queue.clear()
            self._queued = 0
            self._playing = False


# 音量の目盛り（F-AU-05）。0〜100 で、既定は 100（受けたままの大きさ）
MIN_VOLUME = 0
MAX_VOLUME = 100
DEFAULT_VOLUME = MAX_VOLUME


def volume_gain(volume: int) -> float:
    """音量の目盛り（0〜100）を、音に掛ける倍率（0.0〜1.0）に直す（06 の 3.2）。

    人の耳は大きさを比で感じるので、目盛りに比例させると、上の方では変わった気がせず、
    下の方で急に小さくなる。2乗にして、目盛りの動きと聞こえ方を近づける。
    範囲の外の値は端に寄せる（壊れた設定を読んでも大きくしすぎないため）。
    """
    v = min(max(volume, MIN_VOLUME), MAX_VOLUME)
    return (v / MAX_VOLUME) ** 2


def frames_for(seconds: float, rate: int) -> int:
    """秒をフレームの数に直す（ため込みの量の指定に使う）。端数は切り上げる。"""
    if seconds < 0 or rate <= 0:
        raise ValueError("seconds は 0 以上、rate は 1 以上")
    return int(np.ceil(seconds * rate))
