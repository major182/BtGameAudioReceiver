"""結合テスト（手）：Session（本体の取りまとめ）で、ゲーム機の音を受けて鳴らす（03 の IT-06・IT-07）。

画面の代わりに、このスクリプトが「開始」を押し、決めた秒がたったら「停止」を押す。
起動したとき「切り替えたまま」の記録があれば、先に戻す。管理者の確認が1回出る。

使い方：uv run python -X utf8 scripts/it_receive.py [待つ秒（既定 180）] [出力機器の番号]
出力機器の番号を省くと WASAPI の既定の機器。ゲーム機の一覧には「BtGameAudioReceiver-dev」と出る。
"""

import sys
import time

from bt_game_audio_receiver.app.factory import build_session
from bt_game_audio_receiver.app.session import SessionThread, Snapshot
from bt_game_audio_receiver.core.failures import message_for
from bt_game_audio_receiver.platform.audio.output import list_output_devices


def show(snap: Snapshot) -> None:
    line = f"[状態] {snap.state.name}"
    if snap.peer_name:
        line += f"・相手：{snap.peer_name}"
    if snap.failure is not None:
        msg = message_for(snap.failure)
        line += f"・{msg.what}（{msg.next_step}）"
    print(line, flush=True)


def main() -> None:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 180.0
    device = int(sys.argv[2]) if len(sys.argv) > 2 else None
    names = {d.index: d.name for d in list_output_devices()}
    print(f"[出力機器] {device}：{names.get(device, '既定')}" if device else "[出力機器] 既定", flush=True)

    thread = SessionThread()
    session = build_session(show, output_device=device)
    try:
        thread.submit(session.recover()).result()
        thread.submit(session.start()).result()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(1)
            p = session.pipeline
            if p.latency_ms is not None and p.buffer is not None:
                print(f"[音] 遅れの目安 {p.latency_ms:.0f} ms・途切れ {p.buffer.underruns} 回", flush=True)
    finally:
        thread.submit(session.close()).result()
        thread.shutdown()


if __name__ == "__main__":
    main()
