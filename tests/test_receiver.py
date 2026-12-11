"""受け取りの設定（06 の 3.2）の単体テスト。部品なしで確かめられる値だけ。"""

from pathlib import Path

from bumble.a2dp import A2DP_SBC_CODEC_TYPE, SbcMediaCodecInformation

from bt_game_audio_receiver.platform.bluetooth.receiver import (
    CLASS_OF_DEVICE,
    TRANSPORT,
    ReceiverConfig,
    sbc_capabilities,
)

INFO = SbcMediaCodecInformation


def test_sbc_capabilities_cover_switch2() -> None:
    """Switch 2 の形式（48 kHz・ジョイントステレオ・bitpool 最大 53）を受けられる。"""
    caps = sbc_capabilities()
    assert caps.media_codec_type == A2DP_SBC_CODEC_TYPE
    info = caps.media_codec_information
    assert isinstance(info, INFO)
    assert info.sampling_frequency & INFO.SamplingFrequency.SF_48000
    assert info.sampling_frequency & INFO.SamplingFrequency.SF_44100
    assert info.channel_mode & INFO.ChannelMode.JOINT_STEREO
    assert info.minimum_bitpool_value == 2
    assert info.maximum_bitpool_value == 53


def test_config_defaults() -> None:
    cfg = ReceiverConfig("n", Path("k.json"), Path("fw"))
    assert cfg.transport == TRANSPORT == "usb:0BDA:B00C"
    assert CLASS_OF_DEVICE == 0x240414  # 音の機器・ヘッドホン
