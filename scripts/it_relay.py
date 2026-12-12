"""結合テスト（手）：本体の部品で、ゲーム機から受けながらイヤホンへ中継する（03 の IT-11-01）。

画面の代わりに、このスクリプトが「開始」を押し、待ち受けになったらイヤホンを出し先にする
（R-3b で Session と画面に入れる前に、部品のつながりを確かめるため）。
管理者の確認が1回出る。決めた秒がたったら、イヤホンを切ってから Windows に戻す。

使い方：uv run python -X utf8 scripts/it_relay.py <イヤホンの出し先の名前の一部> [秒（既定 90）]
相手は、Windows の音の出し先の名前から探す（#58 から本体と同じ方法。
#64 で登録から読む部品を消した）。
始める前に、Windows の設定でイヤホンを切断しておく（つながり直した直後に切り替えると、
Windows の機器の管理が詰まることがあった。06 の 3.5）。
"""

import asyncio
import sys
import time

from bt_game_audio_receiver.app.factory import build_session
from bt_game_audio_receiver.app.logs import setup_logging
from bt_game_audio_receiver.app.relay import EarphoneRelay
from bt_game_audio_receiver.app.session import SessionThread, Snapshot
from bt_game_audio_receiver.core.failures import message_for
from bt_game_audio_receiver.core.state import State
from bt_game_audio_receiver.platform.audio.sbc import SbcDecoder
from bt_game_audio_receiver.platform.audio.sbc_encoder import SbcEncoder
from bt_game_audio_receiver.platform.driver.bt_outputs import find_bluetooth_output


def show(snap: Snapshot) -> None:
    line = f"{time.strftime('%H:%M:%S')} [状態] {snap.state.name}"
    if snap.peer_name:
        line += f"・相手：{snap.peer_name}"
    if snap.failure is not None:
        line += f"・{message_for(snap.failure).what}"
    print(line, flush=True)


def main() -> None:
    name_part = sys.argv[1]
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 90.0
    import sounddevice as sd  # noqa: PLC0415

    names = [d["name"] for d in sd.query_devices() if d["max_output_channels"] > 0]
    matched = [n for n in dict.fromkeys(names) if name_part.lower() in n.lower()]
    found = ((n, find_bluetooth_output(n)) for n in matched)
    output_name, address = next((n, a) for n, a in found if a is not None)
    print(f"[イヤホン] {output_name}", flush=True)

    # 本体と同じ記録（ファイルはツールのフォルダーの logs、アドレスは伏せる）
    from bt_game_audio_receiver.platform.store import paths  # noqa: PLC0415

    setup_logging(paths.logs_dir(paths.app_dir()))
    thread = SessionThread()
    session = build_session(show)
    relay: EarphoneRelay | None = None

    async def use_earphone() -> None:
        nonlocal relay
        receiver = session._receiver  # noqa: SLF001  試験のため中の部品を直接使う
        switcher = session._switcher  # noqa: SLF001
        t0 = time.monotonic()
        key = await asyncio.to_thread(switcher.read_earphone_key, address)  # type: ignore[attr-defined]
        link = await receiver.connect_earphone(  # type: ignore[union-attr]
            address,
            key,
            lambda r: print(f"[イヤホン] 切れた（0x{r:02X}）", flush=True),
        )
        print(f"[イヤホン] つないだ（{time.monotonic() - t0:.2f} 秒）", flush=True)
        relay = EarphoneRelay(link, SbcDecoder, SbcEncoder, lambda e: print(f"[中継] 失敗：{e!r}"))
        session.pipeline.use_relay(relay)
        print("[中継] 出し先をイヤホンにした。Switch 2 からつないでください", flush=True)

    async def stop_earphone() -> None:
        if relay is not None:
            await relay.close()
            session._receiver.forget_earphone(address)  # type: ignore[union-attr]  # noqa: SLF001
            session.pipeline.drop_relay()

    try:
        thread.submit(session.recover()).result()
        thread.submit(session.start()).result()
        while session.machine.state not in (State.WAITING, State.FAILED):
            time.sleep(0.2)
        if session.machine.state is State.FAILED:
            return
        thread.submit(use_earphone()).result()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(5)
            if relay is not None and relay.queue is not None:
                q = relay.queue
                mode = "そのまま" if relay.pass_through else "変換し直し"
                print(
                    f"[中継] {mode}・送り待ち {q.queued_seconds * 1000:.0f} ms・"
                    f"足りなかった回数 {q.underruns}・捨てた {q.trimmed_frames} 枠",
                    flush=True,
                )
    finally:
        thread.submit(stop_earphone()).result()
        thread.submit(session.close()).result()
        thread.shutdown()


if __name__ == "__main__":
    main()
