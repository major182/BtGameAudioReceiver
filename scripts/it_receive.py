"""結合テスト（手）：本体の部品だけで、ゲーム機の音を受けて鳴らす（03 の IT-06-01）。

切り替え係の起動（管理者の確認1回）→ WinUSB に切り替え → ファームウェアの用意 → 待ち受け
→ 受けた音を戻して既定の出力機器で鳴らす → 決めた秒がたったら Windows のドライバーに戻す。

使い方：uv run python -X utf8 scripts/it_receive.py [待つ秒（既定 180）] [出力機器の番号]
出力機器の番号を省くと DirectSound の既定の機器。番号は list_output_devices() で分かる。
ゲーム機の一覧には「BtGameAudioReceiver-dev」と出る（開発版の名前）。
"""

import asyncio
import sys
import time

from bt_game_audio_receiver.core.audio import JitterBuffer, frames_for
from bt_game_audio_receiver.core.state import Event, StateMachine
from bt_game_audio_receiver.platform.audio.output import (
    AudioOutput,
    default_output_device,
    list_output_devices,
)
from bt_game_audio_receiver.platform.audio.sbc import SbcDecoder
from bt_game_audio_receiver.platform.bluetooth.firmware import prepare_firmware
from bt_game_audio_receiver.platform.bluetooth.receiver import GameAudioReceiver, ReceiverConfig
from bt_game_audio_receiver.platform.driver.client import DriverSwitcher
from bt_game_audio_receiver.platform.store import paths
from bt_game_audio_receiver.platform.store.switch_record import SwitchRecord

PREBUFFER = 0.05  # 鳴らし始める前にためる秒（06 の 3.2 の初期値）


class Events:
    """受け取りの部品の知らせを、状態・音の流れにつなぐ。"""

    def __init__(self, machine: StateMachine, device: int) -> None:
        self.machine = machine
        self.device = device
        self.decoder = SbcDecoder()
        self.buffer: JitterBuffer | None = None
        self.output: AudioOutput | None = None
        self.packets = 0
        self.last_report = time.monotonic()

    def _event(self, event: Event) -> None:
        self.machine.handle(event)
        print(f"[状態] {self.machine.state.name}", flush=True)

    def on_ready(self) -> None:
        self._event(Event.INIT_OK)

    def on_connected(self, peer_name: str) -> None:
        print(f"[接続] 相手：{peer_name or '（名前なし）'}", flush=True)
        self._event(Event.PEER_CONNECTED)

    def on_stream_opened(self) -> None:
        self._event(Event.STREAM_OPENED)

    def on_media(self, payload: bytes) -> None:
        self.packets += 1
        for frames in self.decoder.decode_media_payload(payload):
            if self.buffer is None:
                # 最初の音で形式が分かったら、その形式で出力を開く
                rate = self.decoder.sample_rate or 48000
                self.buffer = JitterBuffer(frames.shape[1], frames_for(PREBUFFER, rate))
                self.output = AudioOutput(self.buffer, rate, self.device)
                self.output.start()
                print(f"[出力] {rate} Hz・{frames.shape[1]} ch", flush=True)
            self.buffer.push(frames)
        self._report()

    def on_disconnected(self) -> None:
        if self.output is not None:
            self.output.stop()
        self.buffer = None
        self.output = None
        self._event(Event.PEER_DISCONNECTED)

    def _report(self) -> None:
        now = time.monotonic()
        if now - self.last_report < 1 or self.buffer is None or self.output is None:
            return
        self.last_report = now
        rate = self.decoder.sample_rate or 48000
        queued = self.buffer.queued_frames / rate * 1000
        device = self.output.device_latency * 1000
        print(
            f"[{self.packets} 塊] ため込み {queued:.0f} ms・機器 {device:.0f} ms・"
            f"途切れ {self.buffer.underruns} 回",
            flush=True,
        )


async def receive(seconds: float, machine: StateMachine, device: int) -> None:
    root = paths.app_dir()
    config = ReceiverConfig(
        name="BtGameAudioReceiver" + ("-dev" if paths.is_dev() else ""),
        keys_file=paths.keys_file(root),
        firmware_dir=prepare_firmware(paths.firmware_dir(root)),
    )
    events = Events(machine, device)
    receiver = GameAudioReceiver(config, events)
    asyncio.get_running_loop().call_later(seconds, receiver.stop)
    await receiver.run()
    if events.output is not None:
        events.output.stop()


def main() -> None:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 180.0
    device = int(sys.argv[2]) if len(sys.argv) > 2 else default_output_device()
    name = next((d.name for d in list_output_devices() if d.index == device), '?')
    print(f"[出力機器] {device}：{name}", flush=True)
    machine = StateMachine()
    record = SwitchRecord(paths.switch_record_file(paths.app_dir()))
    switcher = DriverSwitcher()
    machine.handle(Event.START)
    switcher.start()
    try:
        record.mark()
        print(f"[切り替え] {switcher.switch():.2f} 秒", flush=True)
        machine.handle(Event.SWITCH_OK)
        asyncio.run(receive(seconds, machine, device))
    finally:
        machine.handle(Event.STOP)
        print(f"[戻し] {switcher.revert():.2f} 秒", flush=True)
        record.clear()
        switcher.close()


if __name__ == "__main__":
    main()
