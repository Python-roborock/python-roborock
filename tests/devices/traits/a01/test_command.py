"""Tests for ZeoCommandTrait payloads, QoS, and custom-programme queries."""

import json
from typing import Any

import pytest
from Crypto.Util.Padding import unpad

from roborock.data.zeo.zeo_code_mappings import (
    ZeoDryAndCare,
    ZeoDryingMethod,
    ZeoDryingMode,
    ZeoMode,
    ZeoProgram,
    ZeoRinse,
    ZeoSoak,
    ZeoSpin,
    ZeoSteamVolume,
    ZeoTemperature,
)
from roborock.data.zeo.zeo_containers import (
    ZeoCustomMode,
    ZeoDryerCustomMode,
    ZeoStartParams,
)
from roborock.devices.traits.a01 import ZeoApi
from roborock.devices.traits.a01.command import (
    ZeoCommandTrait,
    _custom_mode_to_start_params,
)
from roborock.devices.traits.a01.device_feature import ZeoFeatures, is_dryer
from roborock.devices.traits.a01.settings import ZeoSettingTrait, build_param_dps
from roborock.mqtt.session import MqttQos
from roborock.roborock_message import RoborockZeoProtocol
from roborock.testing import FakeChannel
from tests.protocols.common import build_a01_message

_WASHER_MODEL = "roborock.wm.a63"
_SMART_CLEAN_WASHER_MODEL = "roborock.wm.a92"
_DRYER_MODEL = "roborock.cd.a188"


def _published_dps(channel: FakeChannel) -> dict[int, Any]:
    message = channel.published_messages[-1]
    assert message.payload is not None
    payload = json.loads(unpad(message.payload, 16))
    return {int(key): value for key, value in payload["dps"].items()}


def _published_query_protocols(channel: FakeChannel) -> list[int]:
    message = channel.published_messages[-1]
    assert message.payload is not None
    payload = json.loads(unpad(message.payload, 16))
    raw = payload["dps"][str(int(RoborockZeoProtocol.ID_QUERY))]
    if isinstance(raw, str):
        raw = json.loads(raw)
    return [int(protocol) for protocol in raw]


def _make_command(
    channel: FakeChannel,
    *,
    model: str = _WASHER_MODEL,
    features: ZeoFeatures | None = None,
    custom_mode: Any = None,
) -> tuple[ZeoCommandTrait, ZeoSettingTrait]:
    settings = ZeoSettingTrait(
        channel,  # type: ignore[arg-type]
        model=model,
        is_dryer=is_dryer(model),
        features=lambda: features,
    )

    async def default_custom_mode() -> None:
        return None

    command = ZeoCommandTrait(
        channel=channel,  # type: ignore[arg-type]
        settings=settings,
        features=lambda: features,
        custom_mode=custom_mode or default_custom_mode,
    )
    return command, settings


def _custom_mode_raw(
    *,
    program: ZeoProgram,
    mode: ZeoMode,
    temperature: ZeoTemperature,
    rinse: ZeoRinse,
    spin: ZeoSpin,
    drying_mode: ZeoDryingMode,
    soak: ZeoSoak,
    dry_and_care: Any,
    steam_volume: ZeoSteamVolume,
) -> int:
    return (
        int(program)
        | int(mode) << 8
        | int(temperature) << 10
        | int(rinse) << 13
        | int(spin) << 16
        | int(drying_mode) << 19
        | int(soak) << 22
        | int(dry_and_care) << 25
        | int(steam_volume) << 28
    )


def _washer_custom_raw() -> int:
    return _custom_mode_raw(
        program=ZeoProgram.silk,
        mode=ZeoMode.wash,
        temperature=ZeoTemperature.low,
        rinse=ZeoRinse.high,
        spin=ZeoSpin.mid,
        drying_mode=ZeoDryingMode.quick,
        soak=ZeoSoak.normal,
        dry_and_care=ZeoDryAndCare.normal,
        steam_volume=ZeoSteamVolume.low,
    )


def test_build_param_dps_outputs_plain_integers() -> None:
    """Every enum member in ZeoStartParams is converted to a plain wire int."""
    params = ZeoStartParams(
        mode=ZeoMode.wash_and_dry,
        program=ZeoProgram.silk,
        temperature=ZeoTemperature.low,
        rinse=ZeoRinse.high,
        spin=ZeoSpin.mid,
        drying_mode=ZeoDryingMode.quick,
        soak=ZeoSoak.medium,
        dry_and_care=2,  # type: ignore[arg-type]
        drying_method=ZeoDryingMethod.l2,
        steam_volume=ZeoSteamVolume.low,
        total_time=60,
    )

    dps = build_param_dps(params)

    assert all(type(value) is int for value in dps.values())
    assert dps == {
        RoborockZeoProtocol.MODE: int(ZeoMode.wash_and_dry),
        RoborockZeoProtocol.PROGRAM: int(ZeoProgram.silk),
        RoborockZeoProtocol.TEMP: int(ZeoTemperature.low),
        RoborockZeoProtocol.RINSE_TIMES: int(ZeoRinse.high),
        RoborockZeoProtocol.SPIN_LEVEL: int(ZeoSpin.mid),
        RoborockZeoProtocol.DRYING_MODE: int(ZeoDryingMode.quick),
        RoborockZeoProtocol.SOAK: int(ZeoSoak.medium),
        RoborockZeoProtocol.DRY_CARE_MODE: 2,
        RoborockZeoProtocol.DRYING_METHOD: int(ZeoDryingMethod.l2),
        RoborockZeoProtocol.STEAM_VOLUME: int(ZeoSteamVolume.low),
        RoborockZeoProtocol.TOTAL_TIME: 60,
    }


def test_build_param_dps_keeps_zero_values_and_drops_none() -> None:
    """0 is a real level, while None and non-positive total_time are omitted."""
    params = ZeoStartParams(
        mode=ZeoMode.wash,
        program=ZeoProgram.standard,
        rinse=ZeoRinse.none,
        soak=ZeoSoak.normal,
        steam_volume=ZeoSteamVolume.none,
        total_time=0,
    )

    dps = build_param_dps(params)

    assert dps[RoborockZeoProtocol.RINSE_TIMES] == 0
    assert dps[RoborockZeoProtocol.SOAK] == 0
    assert dps[RoborockZeoProtocol.STEAM_VOLUME] == 0
    assert RoborockZeoProtocol.TEMP not in dps
    assert RoborockZeoProtocol.TOTAL_TIME not in dps
    assert dps[RoborockZeoProtocol.MODE] == int(ZeoMode.wash)
    assert dps[RoborockZeoProtocol.PROGRAM] == int(ZeoProgram.standard)


async def test_start_with_washer_payload() -> None:
    """The washer START frame contains supplied params, auto-dosing and gated options."""
    channel = FakeChannel()
    features = ZeoFeatures(ion_deodorization=True, wash_dry_linkage=True)
    command, settings = _make_command(channel, model=_WASHER_MODEL, features=features)
    settings.update_from_dps(
        {
            int(RoborockZeoProtocol.DETERGENT_SET): 1,
            int(RoborockZeoProtocol.SOFTENER_SET): 0,
        }
    )
    params = ZeoStartParams(
        mode=ZeoMode.wash_and_dry,
        program=ZeoProgram.silk,
        temperature=ZeoTemperature.low,
        rinse=ZeoRinse.high,
        spin=ZeoSpin.mid,
        drying_mode=ZeoDryingMode.quick,
        soak=ZeoSoak.normal,
        dry_and_care=2,  # type: ignore[arg-type]
        total_time=60,
        ion_deodorization=True,
        wash_dry_linked=True,
    )

    await command.start_with(params)

    assert _published_dps(channel) == {
        int(RoborockZeoProtocol.START): 1,
        int(RoborockZeoProtocol.MODE): int(ZeoMode.wash_and_dry),
        int(RoborockZeoProtocol.PROGRAM): int(ZeoProgram.silk),
        int(RoborockZeoProtocol.TEMP): int(ZeoTemperature.low),
        int(RoborockZeoProtocol.RINSE_TIMES): int(ZeoRinse.high),
        int(RoborockZeoProtocol.SPIN_LEVEL): int(ZeoSpin.mid),
        int(RoborockZeoProtocol.DRYING_MODE): int(ZeoDryingMode.quick),
        int(RoborockZeoProtocol.SOAK): int(ZeoSoak.normal),
        int(RoborockZeoProtocol.DRY_CARE_MODE): 2,
        int(RoborockZeoProtocol.TOTAL_TIME): 60,
        int(RoborockZeoProtocol.DETERGENT_SET): 1,
        int(RoborockZeoProtocol.SOFTENER_SET): 0,
        int(RoborockZeoProtocol.ION_DEODORIZATION): 1,
        int(RoborockZeoProtocol.WASH_DRY_LINKED): 1,
    }
    assert channel.publish.call_args.kwargs["qos"] == MqttQos.AT_LEAST_ONCE


async def test_start_with_dryer_payload_excludes_washer_fields() -> None:
    """Dryer frames omit washer-only and auto-dosing DPs."""
    channel = FakeChannel()
    command, _settings = _make_command(channel, model=_DRYER_MODEL)
    params = ZeoStartParams(
        mode=ZeoMode.dry,
        program=ZeoProgram.quick,
        drying_mode=ZeoDryingMode.iron,
        drying_method=ZeoDryingMethod.l2,
        steam_volume=ZeoSteamVolume.low,
    )

    await command.start_with(params)

    dps = _published_dps(channel)
    assert dps == {
        int(RoborockZeoProtocol.START): 1,
        int(RoborockZeoProtocol.MODE): int(ZeoMode.dry),
        int(RoborockZeoProtocol.PROGRAM): int(ZeoProgram.quick),
        int(RoborockZeoProtocol.DRYING_MODE): int(ZeoDryingMode.iron),
        int(RoborockZeoProtocol.DRYING_METHOD): int(ZeoDryingMethod.l2),
        int(RoborockZeoProtocol.STEAM_VOLUME): int(ZeoSteamVolume.low),
    }
    for absent in (
        RoborockZeoProtocol.DETERGENT_SET,
        RoborockZeoProtocol.SOFTENER_SET,
        RoborockZeoProtocol.TEMP,
        RoborockZeoProtocol.RINSE_TIMES,
        RoborockZeoProtocol.SPIN_LEVEL,
    ):
        assert int(absent) not in dps


async def test_start_with_minimal_params() -> None:
    """Only mode/program plus START are sent for a minimal washer frame."""
    channel = FakeChannel()
    command, _settings = _make_command(channel, model=_WASHER_MODEL)

    await command.start_with(ZeoStartParams(mode=ZeoMode.wash, program=ZeoProgram.standard))

    assert _published_dps(channel) == {
        int(RoborockZeoProtocol.START): 1,
        int(RoborockZeoProtocol.MODE): int(ZeoMode.wash),
        int(RoborockZeoProtocol.PROGRAM): int(ZeoProgram.standard),
    }


async def test_start_with_feature_gated_requires_loaded_features() -> None:
    """Requesting a feature-gated option before capabilities load must not drop it silently."""
    channel = FakeChannel()
    command, _settings = _make_command(channel, model=_WASHER_MODEL, features=None)
    params = ZeoStartParams(
        mode=ZeoMode.wash,
        program=ZeoProgram.standard,
        ion_deodorization=True,
    )

    with pytest.raises(ValueError, match="not loaded yet"):
        await command.start_with(params)

    assert channel.published_messages == []


async def test_start_with_feature_gated_honours_feature_bits() -> None:
    """Gated DPs are emitted only when the matching feature bit is enabled."""
    params = ZeoStartParams(
        mode=ZeoMode.wash,
        program=ZeoProgram.standard,
        ion_deodorization=False,
        wash_dry_linked=True,
    )

    channel = FakeChannel()
    command, _settings = _make_command(channel, features=ZeoFeatures())
    await command.start_with(params)
    dps = _published_dps(channel)
    assert int(RoborockZeoProtocol.ION_DEODORIZATION) not in dps
    assert int(RoborockZeoProtocol.WASH_DRY_LINKED) not in dps

    channel = FakeChannel()
    command, _settings = _make_command(
        channel,
        features=ZeoFeatures(ion_deodorization=True, wash_dry_linkage=True),
    )
    await command.start_with(params)
    dps = _published_dps(channel)
    assert dps[int(RoborockZeoProtocol.ION_DEODORIZATION)] == 0
    assert dps[int(RoborockZeoProtocol.WASH_DRY_LINKED)] == 1


async def test_preset_with_sends_countdown_last_and_omits_wash_dry_linked() -> None:
    """Delayed start appends COUNTDOWN last and does not carry wash-dry linkage."""
    channel = FakeChannel()
    features = ZeoFeatures(ion_deodorization=True, wash_dry_linkage=True)
    command, settings = _make_command(channel, features=features)
    settings.update_from_dps({int(RoborockZeoProtocol.DETERGENT_SET): 1})
    params = ZeoStartParams(
        mode=ZeoMode.wash_and_dry,
        program=ZeoProgram.silk,
        ion_deodorization=True,
        wash_dry_linked=True,
    )

    await command.preset_with(params, minutes=120)

    dps = _published_dps(channel)
    assert list(dps.keys())[-1] == int(RoborockZeoProtocol.COUNTDOWN)
    assert dps[int(RoborockZeoProtocol.COUNTDOWN)] == 120
    assert dps[int(RoborockZeoProtocol.START)] == 1
    assert dps[int(RoborockZeoProtocol.ION_DEODORIZATION)] == 1
    assert int(RoborockZeoProtocol.WASH_DRY_LINKED) not in dps
    assert dps[int(RoborockZeoProtocol.DETERGENT_SET)] == 1
    assert channel.publish.call_args.kwargs["qos"] == MqttQos.AT_LEAST_ONCE


async def test_preset_with_cancel_sends_only_countdown_zero() -> None:
    """A non-positive delay cancels the schedule with a single QoS 1 DP."""
    channel = FakeChannel()
    command, _settings = _make_command(channel)
    params = ZeoStartParams(mode=ZeoMode.wash, program=ZeoProgram.standard)

    await command.preset_with(params, minutes=0)

    assert _published_dps(channel) == {int(RoborockZeoProtocol.COUNTDOWN): 0}
    assert channel.publish.call_args.kwargs["qos"] == MqttQos.AT_LEAST_ONCE


@pytest.mark.parametrize(
    ("method_name", "dp", "value"),
    [
        ("pause", RoborockZeoProtocol.PAUSE, 1),
        ("resume", RoborockZeoProtocol.START, 1),
        ("stop", RoborockZeoProtocol.START, 0),
        ("shutdown", RoborockZeoProtocol.SHUTDOWN, 1),
    ],
)
async def test_control_commands_use_qos_one(method_name: str, dp: RoborockZeoProtocol, value: int) -> None:
    """Single-DP control commands publish with at-least-once delivery."""
    channel = FakeChannel()
    command, _settings = _make_command(channel)

    await getattr(command, method_name)()

    assert _published_dps(channel) == {int(dp): value}
    assert channel.publish.call_args.kwargs["qos"] == MqttQos.AT_LEAST_ONCE


async def test_start_with_custom_mode_uses_decoded_programme() -> None:
    """start_with_custom_mode() turns the decoded DP 222 programme into START params."""
    raw = _washer_custom_raw()

    async def custom_mode() -> ZeoCustomMode:
        return ZeoCustomMode.from_raw(raw, total_time_min=45)

    channel = FakeChannel()
    command, _settings = _make_command(channel, custom_mode=custom_mode)

    await command.start_with_custom_mode()

    dps = _published_dps(channel)
    assert dps[int(RoborockZeoProtocol.START)] == 1
    assert dps[int(RoborockZeoProtocol.MODE)] == int(ZeoMode.wash)
    assert dps[int(RoborockZeoProtocol.PROGRAM)] == int(ZeoProgram.silk)
    assert dps[int(RoborockZeoProtocol.TEMP)] == int(ZeoTemperature.low)
    assert dps[int(RoborockZeoProtocol.RINSE_TIMES)] == int(ZeoRinse.high)
    assert dps[int(RoborockZeoProtocol.SPIN_LEVEL)] == int(ZeoSpin.mid)
    assert dps[int(RoborockZeoProtocol.TOTAL_TIME)] == 45


async def test_start_with_custom_mode_raises_when_no_saved_programme() -> None:
    """No saved custom programme raises instead of sending an empty START."""
    channel = FakeChannel()
    command, _settings = _make_command(channel, custom_mode=None)

    with pytest.raises(ValueError, match="no saved custom programme"):
        await command.start_with_custom_mode()

    assert channel.published_messages == []


def test_custom_mode_to_start_params_for_dryer() -> None:
    """Dryer custom bitfields map onto the shared ZeoStartParams."""
    raw = (
        int(ZeoProgram.quick)
        | int(ZeoMode.dry) << 8
        | int(ZeoDryingMode.iron) << 11
        | int(ZeoDryingMethod.l2) << 14
        | int(ZeoSteamVolume.low) << 17
    )
    custom = ZeoDryerCustomMode.from_raw(raw, total_time_min=30)

    params = _custom_mode_to_start_params(custom)

    assert params.mode == ZeoMode.dry
    assert params.program == ZeoProgram.quick
    assert params.drying_mode == ZeoDryingMode.iron
    assert params.drying_method == ZeoDryingMethod.l2
    assert params.steam_volume == ZeoSteamVolume.low
    assert params.temperature is None
    assert params.total_time == 30


async def test_get_custom_mode_washer_smart_clean_queries_dp239() -> None:
    """Smart-clean washers query DP 239 rather than the dryer-only DP 234."""
    channel = FakeChannel()
    api = ZeoApi(channel, model=_SMART_CLEAN_WASHER_MODEL)  # type: ignore[arg-type]
    raw = _washer_custom_raw()
    channel.response_queue.append(
        build_a01_message(
            {
                int(RoborockZeoProtocol.CUSTOM_PARAM_GET): raw,
                int(RoborockZeoProtocol.CUSTOM_PROGRAM_CLEANING_TIME): 45,
            }
        )
    )

    custom = await api.get_custom_mode()

    assert isinstance(custom, ZeoCustomMode)
    assert custom.program == ZeoProgram.silk
    assert custom.total_time_min == 45
    assert _published_query_protocols(channel) == [
        int(RoborockZeoProtocol.CUSTOM_PARAM_GET),
        int(RoborockZeoProtocol.CUSTOM_PROGRAM_CLEANING_TIME),
    ]


async def test_get_custom_mode_washer_without_smart_clean_queries_only_dp222() -> None:
    """Non-smart-clean washers must not wait for an unanswered 234/239 DP."""
    channel = FakeChannel()
    api = ZeoApi(channel, model=_WASHER_MODEL)  # type: ignore[arg-type]
    raw = _washer_custom_raw()
    channel.response_queue.append(build_a01_message({int(RoborockZeoProtocol.CUSTOM_PARAM_GET): raw}))

    custom = await api.get_custom_mode()

    assert isinstance(custom, ZeoCustomMode)
    assert custom.total_time_min == 0
    assert _published_query_protocols(channel) == [int(RoborockZeoProtocol.CUSTOM_PARAM_GET)]


async def test_get_custom_mode_dryer_queries_dp239() -> None:
    """Dryers also read the custom-programme duration from DP 239."""
    channel = FakeChannel()
    api = ZeoApi(channel, model=_DRYER_MODEL)  # type: ignore[arg-type]
    raw = (
        int(ZeoProgram.quick)
        | int(ZeoMode.dry) << 8
        | int(ZeoDryingMode.iron) << 11
        | int(ZeoDryingMethod.l2) << 14
        | int(ZeoSteamVolume.low) << 17
    )
    channel.response_queue.append(
        build_a01_message(
            {
                int(RoborockZeoProtocol.CUSTOM_PARAM_GET): raw,
                int(RoborockZeoProtocol.CUSTOM_PROGRAM_CLEANING_TIME): 50,
            }
        )
    )

    custom = await api.get_custom_mode()

    assert isinstance(custom, ZeoDryerCustomMode)
    assert custom.total_time_min == 50
    assert _published_query_protocols(channel) == [
        int(RoborockZeoProtocol.CUSTOM_PARAM_GET),
        int(RoborockZeoProtocol.CUSTOM_PROGRAM_CLEANING_TIME),
    ]


@pytest.mark.parametrize("raw", [None, "not-an-int"])
async def test_get_custom_mode_unusable_value_returns_none(raw: Any) -> None:
    """Missing or invalid DP 222 values decode to None instead of raising."""
    channel = FakeChannel()
    api = ZeoApi(channel, model=_WASHER_MODEL)  # type: ignore[arg-type]
    channel.response_queue.append(build_a01_message({int(RoborockZeoProtocol.CUSTOM_PARAM_GET): raw}))

    assert await api.get_custom_mode() is None
