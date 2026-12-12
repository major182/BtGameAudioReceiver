"""状態から、画面に出すもの（文言・色・押せるボタン）を決める（06 の 2.1・5章、F-ST-01〜03）。

画面（ui）はこの結果をそのまま部品に当てはめるだけにする。判断をここに集めると、
Qt なしで単体テストできる（CLAUDE.md 3章：入口に業務ルールを書かない）。
"""

from dataclasses import dataclass

from bt_game_audio_receiver.app.session import Snapshot
from bt_game_audio_receiver.core.failures import message_for, notice_for
from bt_game_audio_receiver.core.state import State

# 窓の1行目（06 の 2.1）
STATUS_TEXT: dict[State, str] = {
    State.STOPPED: "停止中",
    State.SWITCHING: "準備しています…",
    State.STARTING: "準備しています…",
    State.WAITING: "ゲーム機を待っています",
    State.CONNECTING: "接続しています…",
    State.PLAYING: "再生中",
    State.REVERTING: "Windows に戻しています…",
}

_RUNNING = {State.WAITING, State.CONNECTING, State.PLAYING}


@dataclass(frozen=True)
class View:
    status: str  # 窓の1行目
    is_error: bool  # 失敗の色にするか（F-ST-02）
    what: str  # 何が起きたか（失敗のとき・中継をやめたとき）
    next_step: str  # 次にやること（失敗のとき・中継をやめたとき）
    start_enabled: bool
    stop_enabled: bool
    retry_visible: bool  # 「もう一度」（F-ST-03）
    revert_visible: bool  # 「Windows に戻す」（切り替えたままの失敗のときだけ）
    peer_visible: bool  # 相手・形式・遅れ（再生中だけ。F-ST-04）
    peer_text: str


def present(snap: Snapshot) -> View:
    if snap.state is State.FAILED and snap.failure is not None:
        msg = message_for(snap.failure)
        return View(
            status=msg.what,
            is_error=True,
            what=msg.what,
            next_step=msg.next_step,
            start_enabled=False,
            stop_enabled=False,
            retry_visible=True,
            revert_visible=snap.driver_switched,
            peer_visible=False,
            peer_text="",
        )
    status = STATUS_TEXT.get(snap.state, "")
    if snap.state is State.PLAYING and snap.peer_name:
        status = f"再生中：{snap.peer_name}"
    what = next_step = ""
    if snap.notice is not None and snap.state in _RUNNING:
        # 中継をやめた：失敗ではないので色は変えず、理由と次にやることを添える（#59）
        msg = notice_for(snap.notice)
        what, next_step = msg.what, msg.next_step
    return View(
        status=status,
        is_error=False,
        what=what,
        next_step=next_step,
        start_enabled=snap.state is State.STOPPED,
        stop_enabled=snap.state in _RUNNING,
        retry_visible=False,
        revert_visible=False,
        peer_visible=snap.state is State.PLAYING,
        peer_text=f"相手：{snap.peer_name or '（名前を確認中）'}",
    )


def format_text(sample_rate: int | None, latency_ms: float | None) -> str:
    """「形式：SBC 48 kHz・遅れ 約 80 ms」（F-ST-04）。まだ分からない値は出さない。"""
    if sample_rate is None:
        return "形式：SBC"
    text = f"形式：SBC {sample_rate / 1000:g} kHz"
    if latency_ms is not None:
        text += f"・遅れ 約 {latency_ms:.0f} ms"
    return text
