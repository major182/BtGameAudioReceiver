"""試作（S-5 の2・3）：受けた SBC を、その場で PCM に戻して流す。

Bumble の見本のアプリ（speaker）の出力先を、ファイルの代わりに「すぐ鳴らす」出力に差し替える。
使い方：python s5_live_speaker.py <出力機器の番号> [<接続先のアドレスのファイル>]
相手のファイルを省くと、見つけられる状態で待つ（Switch 2 から選ぶとき）。
環境変数 TRIM=off で「余りを詰める」処理を止める（Switch 2 では止めるほうが音が正しい）
"""

from __future__ import annotations

import collections
import os
import sys
import threading
import time
from pathlib import Path

import av
import numpy as np
import sounddevice as sd
from bumble.apps.speaker import speaker as sp

DEVICE = int(sys.argv[1])
# 相手のアドレスのファイルを渡せば PC からつなぎにいく。渡さなければ見つけられる状態で待つ
ADDRESS = Path(sys.argv[2]).read_text().strip() if len(sys.argv) > 2 else None

# 鳴らし始める前にためる量（秒）。少ないほど遅れは小さく、多いほど途切れにくい
PREBUFFER = 0.05
# 1秒の中で一番少なかったときのため込み量から、この安全分を引いた分を「余り」として詰める
SAFETY = 0.015
# 環境変数 TRIM=off で詰める処理を止める。詰める間は音の高さが 2% 上がり、音楽では不協和音に聞こえる
TRIM = os.environ.get("TRIM", "on") != "off"
DROP_EVERY = 50  # 詰める間は、このサンプル数ごとに1つ抜く（音の高さは 2% 上がる）


class LiveOutput(sp.Output):
    def __init__(self, _name: str, _codec: str) -> None:
        self.decoder = av.CodecContext.create("sbc", "r")
        self.queue: collections.deque[np.ndarray] = collections.deque()
        self.queued = 0  # ためているサンプル数
        self.lock = threading.Lock()
        self.stream: sd.OutputStream | None = None
        self.playing = False
        self.underflows = 0
        self.dropped = 0  # 詰めたサンプル数
        self.to_drop = 0  # これから詰めるサンプル数
        self.min_queued: int | None = None  # 直近1秒で、ため込み量が一番少なかったとき
        self.last_arrival: float | None = None
        self.max_gap = 0.0  # 直近1秒で、塊が届く間隔の最大
        self.frames_per_packet = 0
        self.peak = 0.0  # 直近1秒の音の大きさの最大（0〜1）
        self.packets = 0
        self.last_report = time.monotonic()

    # --- 受け取り側（Bumble のループ） ---
    def on_rtp_packet(self, packet) -> None:
        self.packets += 1
        now = time.monotonic()
        if self.last_arrival is not None:
            self.max_gap = max(self.max_gap, now - self.last_arrival)
        self.last_arrival = now
        self.frames_per_packet = (
            packet.payload[0] & 0x0F
        )  # 1つの塊に入っている SBC の数
        payload = packet.payload[1:]  # 先頭の1バイトは SBC の塊の数などの見出し
        for pkt in self.decoder.parse(payload):
            for frame in self.decoder.decode(pkt):
                pcm = frame.to_ndarray()
                pcm = (
                    pcm.T
                    if frame.format.is_planar
                    else pcm.reshape(-1, frame.layout.nb_channels)
                )
                # PyAV の SBC は 16 ビットの整数（s16p）で出る。再生は -1.0〜1.0 の小数で渡すので割る
                if pcm.dtype == np.int16:
                    pcm = pcm.astype(np.float32) / 32768.0
                else:
                    pcm = pcm.astype(np.float32)
                self.peak = max(self.peak, float(np.abs(pcm).max()))
                self._push(pcm, frame.sample_rate)
        self._report()

    def _push(self, pcm: np.ndarray, rate: int) -> None:
        if self.stream is None:
            # 最初の音が届いたら、その形式で出力を開く（遅れを小さくする設定）
            self.rate = rate
            self.stream = sd.OutputStream(
                samplerate=rate,
                channels=pcm.shape[1],
                dtype="float32",
                device=DEVICE,
                latency="low",
                callback=self._callback,
            )
            self.stream.start()
            print(
                f"出力を開きました：{rate} Hz・{pcm.shape[1]} ch・機器の遅れ {self.stream.latency * 1000:.0f} ms"
            )
        with self.lock:
            if self.to_drop > 0 and len(pcm) >= DROP_EVERY:
                k = min(self.to_drop, len(pcm) // DROP_EVERY)
                pcm = np.delete(pcm, np.arange(k) * DROP_EVERY, axis=0)
                self.to_drop -= k
                self.dropped += k
            self.queue.append(pcm)
            self.queued += len(pcm)
            if not self.playing and self.queued >= PREBUFFER * self.rate:
                self.playing = True

    # --- 再生側（sounddevice のスレッド） ---
    def _callback(self, out, frames, _time, _status) -> None:
        out.fill(0)
        with self.lock:
            if not self.playing:
                return
            filled = 0
            while filled < frames and self.queue:
                head = self.queue[0]
                take = min(frames - filled, len(head))
                out[filled : filled + take] = head[:take]
                filled += take
                if take == len(head):
                    self.queue.popleft()
                else:
                    self.queue[0] = head[take:]
            self.queued -= filled
            if self.min_queued is None or self.queued < self.min_queued:
                self.min_queued = self.queued
            if filled < frames:
                # 足りなくなった：もう一度ためてから鳴らす
                self.underflows += 1
                self.playing = False

    def _report(self) -> None:
        now = time.monotonic()
        if now - self.last_report >= 1 and self.stream is not None:
            self.last_report = now
            peak = self.peak
            with self.lock:
                low = self.min_queued if self.min_queued is not None else 0
                self.min_queued = None
                surplus = low - int(SAFETY * self.rate)
                if TRIM and surplus > 0 and self.to_drop == 0:
                    self.to_drop = surplus
            buffered = self.queued / self.rate * 1000
            device = self.stream.latency * 1000
            print(
                f"[{self.packets} 塊] ためている量 {buffered:.0f} ms・機器 {device:.0f} ms・"
                f"中の遅れの目安 {buffered + device:.0f} ms・途切れ {self.underflows} 回・音の大きさ {peak:.2f}・"
                f"最大の間隔 {self.max_gap * 1000:.0f} ms・塊の中身 {self.frames_per_packet} 個・一番少ないとき {low / self.rate * 1000:.0f} ms・詰めた量 {self.dropped / self.rate * 1000:.0f} ms",
                flush=True,
            )
            self.max_gap = 0.0
            self.peak = 0.0

    async def stop(self) -> None:
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()


# 見本のアプリはファイル名を渡すと FileOutput を作るので、それを差し替える
sp.FileOutput = LiveOutput
connect = ["--connect", ADDRESS] if ADDRESS else []
sys.argv = ["speaker", "--codec", "sbc", *connect, "--output", "live", "usb:0BDA:B00C"]
sp.main()
