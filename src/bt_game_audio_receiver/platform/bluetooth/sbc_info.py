"""Bumble の SBC の形式（ビットの組み合わせ）と、core の形式とを相互に直す（06 の 3.5）。

Bumble は A2DP の決まりどおり、受けられる形式を「ビットの印の組み合わせ」で持つ
（例：48 kHz と 44.1 kHz の両方なら 2 つの印が立つ）。core は数の集まりで扱う。
"""

from bumble.a2dp import SbcMediaCodecInformation as Info

from bt_game_audio_receiver.core.relay import (
    DUAL_CHANNEL,
    JOINT_STEREO,
    LOUDNESS,
    MONO,
    SNR,
    STEREO,
    SbcCapability,
    SbcFormat,
)

_FREQ = {
    Info.SamplingFrequency.SF_16000: 16000,
    Info.SamplingFrequency.SF_32000: 32000,
    Info.SamplingFrequency.SF_44100: 44100,
    Info.SamplingFrequency.SF_48000: 48000,
}
_MODE = {
    Info.ChannelMode.MONO: MONO,
    Info.ChannelMode.DUAL_CHANNEL: DUAL_CHANNEL,
    Info.ChannelMode.STEREO: STEREO,
    Info.ChannelMode.JOINT_STEREO: JOINT_STEREO,
}
_BLOCKS = {
    Info.BlockLength.BL_4: 4,
    Info.BlockLength.BL_8: 8,
    Info.BlockLength.BL_12: 12,
    Info.BlockLength.BL_16: 16,
}
_SUBBANDS = {Info.Subbands.S_4: 4, Info.Subbands.S_8: 8}
_ALLOC = {Info.AllocationMethod.LOUDNESS: LOUDNESS, Info.AllocationMethod.SNR: SNR}


def _values[F: int](flags: int, table: dict[F, int]) -> frozenset[int]:
    return frozenset(v for flag, v in table.items() if flags & flag)


def _one[F: int](flags: int, table: dict[F, int]) -> int:
    values = _values(flags, table)
    if len(values) != 1:
        raise ValueError("決めた形式なのに、印が1つでない")
    return next(iter(values))


def _flag[F: int](value: int, table: dict[F, int]) -> F:
    return next(flag for flag, v in table.items() if v == value)


def capability_from_info(info: Info) -> SbcCapability:
    """イヤホンの受け口が知らせた範囲を、core の形にする。"""
    return SbcCapability(
        frequencies=_values(info.sampling_frequency, _FREQ),
        channel_modes=_values(info.channel_mode, _MODE),
        blocks=_values(info.block_length, _BLOCKS),
        subbands=_values(info.subbands, _SUBBANDS),
        allocations=_values(info.allocation_method, _ALLOC),
        min_bitpool=info.minimum_bitpool_value,
        max_bitpool=info.maximum_bitpool_value,
    )


def format_from_info(info: Info) -> tuple[SbcFormat, int]:
    """ゲーム機と決めた形式（印は1つずつ）を、(形式, bitpool の上限) にする。"""
    fmt = SbcFormat(
        frequency=_one(info.sampling_frequency, _FREQ),
        channel_mode=_one(info.channel_mode, _MODE),
        blocks=_one(info.block_length, _BLOCKS),
        subbands=_one(info.subbands, _SUBBANDS),
        allocation=_one(info.allocation_method, _ALLOC),
    )
    return fmt, info.maximum_bitpool_value


def info_from_format(fmt: SbcFormat, min_bitpool: int, max_bitpool: int) -> Info:
    """イヤホンへ伝える形式（印は1つずつ）を作る。"""
    return Info(
        sampling_frequency=_flag(fmt.frequency, _FREQ),
        channel_mode=_flag(fmt.channel_mode, _MODE),
        block_length=_flag(fmt.blocks, _BLOCKS),
        subbands=_flag(fmt.subbands, _SUBBANDS),
        allocation_method=_flag(fmt.allocation, _ALLOC),
        minimum_bitpool_value=min_bitpool,
        maximum_bitpool_value=max_bitpool,
    )
