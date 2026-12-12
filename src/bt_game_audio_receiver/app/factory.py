"""本物の部品を組み合わせて Session を作る（画面・結合テストから使う）。

部品の組み合わせ方をここに集め、画面には組み立ての手順を書かない（CLAUDE.md 3章）。
"""

from collections.abc import Callable
from pathlib import Path
from typing import cast

from bt_game_audio_receiver.app.pipeline import AudioPipeline
from bt_game_audio_receiver.app.relay import EarphoneRelay, Link
from bt_game_audio_receiver.app.session import Listener, Session
from bt_game_audio_receiver.core.audio import JitterBuffer
from bt_game_audio_receiver.platform.audio.output import AudioOutput, refresh_devices
from bt_game_audio_receiver.platform.audio.sbc import SbcDecoder
from bt_game_audio_receiver.platform.audio.sbc_encoder import SbcEncoder
from bt_game_audio_receiver.platform.bluetooth.firmware import prepare_firmware
from bt_game_audio_receiver.platform.bluetooth.receiver import (
    GameAudioReceiver,
    ReceiverConfig,
    ReceiverEvents,
)
from bt_game_audio_receiver.platform.driver.bt_outputs import find_bluetooth_output
from bt_game_audio_receiver.platform.driver.bt_radio import WinRadio
from bt_game_audio_receiver.platform.driver.client import DriverSwitcher
from bt_game_audio_receiver.platform.store import paths
from bt_game_audio_receiver.platform.store.switch_record import SwitchRecord


def device_name(dev: bool) -> str:
    """ゲーム機の一覧に出る名前。開発版だけ -dev を足す（配布版と見分けるため）。"""
    return paths.APP_NAME + ("-dev" if dev else "")


def build_session(
    listener: Listener,
    output_device: int | None = None,
    root: Path | None = None,
    dev: bool | None = None,
) -> Session:
    use_dev = paths.is_dev() if dev is None else dev
    base = root if root is not None else paths.app_dir(dev=use_dev)
    config = ReceiverConfig(
        name=device_name(use_dev),
        keys_file=paths.keys_file(base),
        firmware_dir=paths.firmware_dir(base),
    )

    def make_receiver(events: ReceiverEvents) -> GameAudioReceiver:
        return GameAudioReceiver(config, events)

    def make_relay(link: object, on_error: Callable[[Exception], None]) -> EarphoneRelay:
        # link は受け取りの部品がつないだ EarphoneLink（Session は中身を知らずに渡すだけ）
        return EarphoneRelay(cast(Link, link), SbcDecoder, SbcEncoder, on_error)

    def make_output(buffer: JitterBuffer, rate: int, device: int | None) -> AudioOutput:
        return AudioOutput(buffer, rate, device)

    return Session(
        switcher=DriverSwitcher(),
        record=SwitchRecord(paths.switch_record_file(base)),
        prepare_firmware=lambda: prepare_firmware(config.firmware_dir),
        receiver_factory=make_receiver,
        pipeline=AudioPipeline(SbcDecoder, make_output, output_device),
        listener=listener,
        radio=WinRadio(),
        find_bt_output=find_bluetooth_output,
        relay_factory=make_relay,
        refresh_outputs=refresh_devices,
    )
