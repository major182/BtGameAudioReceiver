"""Bumble と core の SBC の形式の相互の変換（06 の 3.5）の単体テスト。"""

import pytest
from bumble.a2dp import SbcMediaCodecInformation as Info

from bt_game_audio_receiver.core.relay import JOINT_STEREO, LOUDNESS, SNR, STEREO, SbcFormat
from bt_game_audio_receiver.platform.bluetooth.sbc_info import (
    capability_from_info,
    format_from_info,
    info_from_format,
)

ALL = Info(
    sampling_frequency=Info.SamplingFrequency.SF_44100 | Info.SamplingFrequency.SF_48000,
    channel_mode=Info.ChannelMode.STEREO | Info.ChannelMode.JOINT_STEREO,
    block_length=Info.BlockLength.BL_16 | Info.BlockLength.BL_8,
    subbands=Info.Subbands.S_8,
    allocation_method=Info.AllocationMethod.LOUDNESS | Info.AllocationMethod.SNR,
    minimum_bitpool_value=2,
    maximum_bitpool_value=38,
)


def test_capability_from_info() -> None:
    cap = capability_from_info(ALL)
    assert cap.frequencies == {44100, 48000}
    assert cap.channel_modes == {STEREO, JOINT_STEREO}
    assert cap.blocks == {8, 16}
    assert cap.subbands == {8}
    assert cap.allocations == {LOUDNESS, SNR}
    assert (cap.min_bitpool, cap.max_bitpool) == (2, 38)


def test_format_round_trip() -> None:
    fmt = SbcFormat(48000, JOINT_STEREO, 16, 8, LOUDNESS)
    info = info_from_format(fmt, 2, 53)
    assert format_from_info(info) == (fmt, 53)
    assert info.minimum_bitpool_value == 2


def test_format_with_several_flags_is_rejected() -> None:
    """決めた形式なのに印が2つある（受けられる範囲を渡し間違えた）とき。"""
    with pytest.raises(ValueError):
        format_from_info(ALL)
