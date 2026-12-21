"""Tests for ZeoSettingTrait state decoding and runtime setters."""

import datetime
import json
from typing import Any

import pytest
from Crypto.Util.Padding import unpad

from roborock.data.zeo.zeo_code_mappings import (
    ZeoDetergentExpansionType,
    ZeoDetergentType,
    ZeoSoftenerExpansionType,
    ZeoSoftenerType,
)
from roborock.data.zeo.zeo_containers import ZeoSoundPackageInfo, ZeoStartParams
from roborock.devices.traits.a01.device_feature import ZeoFeatures, is_dryer
from roborock.devices.traits.a01.settings import ZeoSettingTrait
from roborock.roborock_message import RoborockZeoProtocol
from roborock.testing import FakeChannel

_WASHER_MODEL = "roborock.wm.a92"
_HYPERION_MODEL = "roborock.wm.a141"
_H1_MODEL = "roborock.wm.a63"
_DRYER_MODEL = "roborock.cd.a188"


def _make_settings(
    channel: FakeChannel,
    *,
    model: str = _WASHER_MODEL,
    features: ZeoFeatures | None = None,
) -> ZeoSettingTrait:
    return ZeoSettingTrait(
        channel,  # type: ignore[arg-type]
        model=model,
        is_dryer=is_dryer(model),
        features=lambda: features,
    )


def _published_dps(channel: FakeChannel) -> dict[int, Any]:
    message = channel.published_messages[-1]
    assert message.payload is not None
    payload = json.loads(unpad(message.payload, 16))
    return {int(key): value for key, value in payload["dps"].items()}


@pytest.mark.parametrize(
    "setter_name",
    [
        "set_mode",
        "set_program",
        "set_temperature",
        "set_rinse",
        "set_spin",
        "set_drying_mode",
        "set_soak",
        "set_dry_and_care",
        "set_drying_method",
        "set_steam_volume",
        "set_ion_deodorization",
        "set_wash_dry_linked",
    ],
)
def test_start_parameter_setters_removed(setter_name: str) -> None:
    """TEST-ONLY single-DP start-parameter setters are not part of the public API."""
    settings = _make_settings(FakeChannel())

    assert not hasattr(settings, setter_name)


async def test_set_mode_is_not_lost_because_api_set_value_exists() -> None:
    """Raw single-DP debugging remains available through ZeoApi.set_value."""
    channel = FakeChannel()
    from roborock.devices.traits.a01 import ZeoApi

    api = ZeoApi(channel, model=_H1_MODEL)  # type: ignore[arg-type]
    await api.set_value(RoborockZeoProtocol.MODE, 1)

    assert _published_dps(channel) == {int(RoborockZeoProtocol.MODE): 1}


@pytest.mark.parametrize(
    ("model", "value", "expected"),
    [
        (_WASHER_MODEL, ZeoDetergentType.medium, {RoborockZeoProtocol.DETERGENT_TYPE: 2}),
        (_HYPERION_MODEL, ZeoDetergentType.empty, {RoborockZeoProtocol.DETERGENT_SET: 0}),
        (
            _HYPERION_MODEL,
            ZeoDetergentType.high,
            {RoborockZeoProtocol.DETERGENT_SET: 1, RoborockZeoProtocol.DETERGENT_TYPE: 3},
        ),
        (
            _H1_MODEL,
            ZeoDetergentType.empty,
            {RoborockZeoProtocol.DETERGENT_SET: 0, RoborockZeoProtocol.DETERGENT_TYPE: 0},
        ),
        (
            _H1_MODEL,
            ZeoDetergentType.low,
            {RoborockZeoProtocol.DETERGENT_SET: 1, RoborockZeoProtocol.DETERGENT_TYPE: 1},
        ),
    ],
)
async def test_set_detergent_type_model_matrix(
    model: str, value: ZeoDetergentType, expected: dict[RoborockZeoProtocol, int]
) -> None:
    """Detergent type payload differs between addition-control, Hyperion and legacy models."""
    channel = FakeChannel()
    settings = _make_settings(channel, model=model)

    await settings.set_detergent_type(value)

    assert _published_dps(channel) == {int(k): v for k, v in expected.items()}


@pytest.mark.parametrize(
    ("model", "value", "expected"),
    [
        (_WASHER_MODEL, ZeoSoftenerType.medium, {RoborockZeoProtocol.SOFTENER_TYPE: 2}),
        (_HYPERION_MODEL, ZeoSoftenerType.empty, {RoborockZeoProtocol.SOFTENER_SET: 0}),
        (
            _HYPERION_MODEL,
            ZeoSoftenerType.high,
            {RoborockZeoProtocol.SOFTENER_SET: 1, RoborockZeoProtocol.SOFTENER_TYPE: 3},
        ),
        (
            _H1_MODEL,
            ZeoSoftenerType.empty,
            {RoborockZeoProtocol.SOFTENER_SET: 0, RoborockZeoProtocol.SOFTENER_TYPE: 0},
        ),
        (
            _H1_MODEL,
            ZeoSoftenerType.low,
            {RoborockZeoProtocol.SOFTENER_SET: 1, RoborockZeoProtocol.SOFTENER_TYPE: 1},
        ),
    ],
)
async def test_set_softener_type_model_matrix(
    model: str, value: ZeoSoftenerType, expected: dict[RoborockZeoProtocol, int]
) -> None:
    """Softener type payload follows the same model-specific rules as detergent."""
    channel = FakeChannel()
    settings = _make_settings(channel, model=model)

    await settings.set_softener_type(value)

    assert _published_dps(channel) == {int(k): v for k, v in expected.items()}


async def test_auto_dosing_derived_for_addition_models() -> None:
    """On addition-control models the type DP itself determines auto-dosing state."""
    settings = _make_settings(FakeChannel(), model=_WASHER_MODEL)

    settings.update_from_dps(
        {
            int(RoborockZeoProtocol.DETERGENT_TYPE): int(ZeoDetergentType.medium),
            int(RoborockZeoProtocol.SOFTENER_TYPE): int(ZeoSoftenerType.empty),
        }
    )
    assert settings.auto_detergent is True
    assert settings.auto_softener is False

    settings.update_from_dps(
        {
            int(RoborockZeoProtocol.DETERGENT_TYPE): int(ZeoDetergentType.empty),
            int(RoborockZeoProtocol.SOFTENER_TYPE): int(ZeoSoftenerType.low),
        }
    )
    assert settings.auto_detergent is False
    assert settings.auto_softener is True


async def test_auto_dosing_derived_for_local_switch_models() -> None:
    """On other models the dedicated switch DP controls auto-dosing."""
    settings = _make_settings(FakeChannel(), model=_H1_MODEL)

    settings.update_from_dps(
        {
            int(RoborockZeoProtocol.DETERGENT_SET): 1,
            int(RoborockZeoProtocol.SOFTENER_SET): 0,
        }
    )
    assert settings.auto_detergent is True
    assert settings.auto_softener is False

    settings.update_from_dps({int(RoborockZeoProtocol.DETERGENT_SET): 0})
    assert settings.auto_detergent is False


async def test_auto_dosing_none_for_dryers() -> None:
    """Dryers never report auto-dosing state."""
    settings = _make_settings(FakeChannel(), model=_DRYER_MODEL)

    assert settings.auto_detergent is None
    assert settings.auto_softener is None


async def test_set_cleanser_config_payload() -> None:
    """The combined cleanser config sends four integer DPs."""
    channel = FakeChannel()
    settings = _make_settings(channel)

    await settings.set_cleanser_config(
        True,
        False,
        ZeoDetergentType.medium,
        ZeoSoftenerType.low,
    )

    assert _published_dps(channel) == {
        int(RoborockZeoProtocol.DETERGENT_SET): 1,
        int(RoborockZeoProtocol.SOFTENER_SET): 0,
        int(RoborockZeoProtocol.DETERGENT_TYPE): 2,
        int(RoborockZeoProtocol.SOFTENER_TYPE): 1,
    }


async def test_box_type_setters_payload() -> None:
    """Detergent/softener expansion box setters send plain integers."""
    channel = FakeChannel()
    settings = _make_settings(channel)

    await settings.set_detergent_box_type(ZeoDetergentExpansionType.detergent)
    assert _published_dps(channel) == {
        int(RoborockZeoProtocol.DETERGENT_EXPANSION_TYPE): int(ZeoDetergentExpansionType.detergent)
    }

    await settings.set_softener_box_type(ZeoSoftenerExpansionType.wool_detergent)
    assert _published_dps(channel) == {
        int(RoborockZeoProtocol.SOFTENER_EXPANSION_TYPE): int(ZeoSoftenerExpansionType.wool_detergent)
    }


@pytest.mark.parametrize(
    ("method_name", "dp"),
    [
        ("set_child_lock", RoborockZeoProtocol.CHILD_LOCK),
        ("set_sound", RoborockZeoProtocol.SOUND_SET),
        ("set_default_setting", RoborockZeoProtocol.DEFAULT_SETTING),
    ],
)
async def test_plain_boolean_setters(method_name: str, dp: RoborockZeoProtocol) -> None:
    """Runtime boolean setters send integer 1/0 values."""
    channel = FakeChannel()
    settings = _make_settings(channel)

    await getattr(settings, method_name)(True)
    assert _published_dps(channel) == {int(dp): 1}

    await getattr(settings, method_name)(False)
    assert _published_dps(channel) == {int(dp): 0}


def _feature(**flags: bool) -> ZeoFeatures:
    return ZeoFeatures(**flags)


_FEATURE_GATED_SETTERS = [
    ("set_dirt_detection", "dirt_detection", RoborockZeoProtocol.DIRT_DETECTION_SWITCH),
    ("set_smart_hosting", "smart_hosting", RoborockZeoProtocol.SMART_HOSTING),
    ("set_smile_light", "smile_light", RoborockZeoProtocol.SMILE_LIGHT_STATUS),
    ("set_fluff_cleaned", "fluff_clean_notification", RoborockZeoProtocol.FLUFF_CLEANED),
    ("set_power_light", "power_button_indicator_light", RoborockZeoProtocol.POWER_LIGHT),
]


@pytest.mark.parametrize(("method_name", "feature_name", "dp"), _FEATURE_GATED_SETTERS)
async def test_feature_gated_setter_rejects_when_features_unknown(
    method_name: str, feature_name: str, dp: RoborockZeoProtocol
) -> None:
    """features is None must never silently bypass the capability check."""
    channel = FakeChannel()
    settings = _make_settings(channel, features=None)

    with pytest.raises(ValueError, match="not loaded yet"):
        await getattr(settings, method_name)(True)

    assert channel.published_messages == []


@pytest.mark.parametrize(("method_name", "feature_name", "dp"), _FEATURE_GATED_SETTERS)
async def test_feature_gated_setter_rejects_when_feature_absent(
    method_name: str, feature_name: str, dp: RoborockZeoProtocol
) -> None:
    """An unsupported feature bit raises without publishing."""
    channel = FakeChannel()
    settings = _make_settings(channel, features=_feature())

    with pytest.raises(ValueError, match="does not support"):
        await getattr(settings, method_name)(True)

    assert channel.published_messages == []


@pytest.mark.parametrize(("method_name", "feature_name", "dp"), _FEATURE_GATED_SETTERS)
async def test_feature_gated_setter_sends_when_supported(
    method_name: str, feature_name: str, dp: RoborockZeoProtocol
) -> None:
    """A supported feature bit allows the command with integer encoding."""
    channel = FakeChannel()
    settings = _make_settings(channel, features=_feature(**{feature_name: True}))

    await getattr(settings, method_name)(True)
    assert _published_dps(channel) == {int(dp): 1}


@pytest.mark.parametrize("features", [None, _feature(silent_mode=False)])
async def test_set_silent_mode_rejects_unsupported(features: ZeoFeatures | None) -> None:
    """Silent mode requires loaded capabilities with the silent_mode bit."""
    channel = FakeChannel()
    settings = _make_settings(channel, features=features)

    with pytest.raises(ValueError):
        await settings.set_silent_mode(True, datetime.time(22, 0), datetime.time(6, 30))

    assert channel.published_messages == []


async def test_set_silent_mode_payload() -> None:
    """Silent mode sends the switch and both minute-of-day boundaries together."""
    channel = FakeChannel()
    settings = _make_settings(channel, features=_feature(silent_mode=True))

    await settings.set_silent_mode(True, datetime.time(22, 0), datetime.time(6, 30))

    assert _published_dps(channel) == {
        int(RoborockZeoProtocol.SILENT_MODE_ON): 1,
        int(RoborockZeoProtocol.SILENT_MODE_START_TIME): 22 * 60,
        int(RoborockZeoProtocol.SILENT_MODE_END_TIME): 6 * 60 + 30,
    }


async def test_set_uv_light_model_gating() -> None:
    """UV light is gated by the model series whitelist, not a feature bit."""
    unsupported_channel = FakeChannel()
    unsupported = _make_settings(unsupported_channel, model=_H1_MODEL)
    with pytest.raises(ValueError, match="UV light"):
        await unsupported.set_uv_light(True)
    assert unsupported_channel.published_messages == []

    channel = FakeChannel()
    supported = _make_settings(channel, model=_WASHER_MODEL)
    await supported.set_uv_light(True)
    assert _published_dps(channel) == {int(RoborockZeoProtocol.UV_LIGHT): 1}


def test_settings_read_fields_decoded_from_dps() -> None:
    """All runtime switch DPs have corresponding readable dataclass fields."""
    settings = _make_settings(FakeChannel())
    datapoints: dict[int, Any] = {
        int(RoborockZeoProtocol.CHILD_LOCK): 1,
        int(RoborockZeoProtocol.SOUND_SET): 0,
        int(RoborockZeoProtocol.DIRT_DETECTION_SWITCH): 1,
        int(RoborockZeoProtocol.UV_LIGHT): 1,
        int(RoborockZeoProtocol.SMART_HOSTING): 1,
        int(RoborockZeoProtocol.SILENT_MODE_ON): 1,
        int(RoborockZeoProtocol.SILENT_MODE_START_TIME): 1320,
        int(RoborockZeoProtocol.SILENT_MODE_END_TIME): 390,
        int(RoborockZeoProtocol.SMILE_LIGHT_STATUS): 0,
        int(RoborockZeoProtocol.FLUFF_CLEANED): 1,
        int(RoborockZeoProtocol.POWER_LIGHT): 1,
        int(RoborockZeoProtocol.DEFAULT_SETTING): 0,
        int(RoborockZeoProtocol.DETERGENT_EXPANSION_TYPE): int(ZeoDetergentExpansionType.concentrated_detergent),
        int(RoborockZeoProtocol.SOFTENER_EXPANSION_TYPE): int(ZeoSoftenerExpansionType.softener_expansion),
        int(RoborockZeoProtocol.VOICE_VOLUME): '{"snd_volume": 15}',
        int(RoborockZeoProtocol.VOICE_SWITCH): '{"speech_switch": 1}',
    }
    original = dict(datapoints)

    assert settings.update_from_dps(datapoints) is True

    assert settings.child_lock is True
    assert settings.sound is False
    assert settings.dirt_detection is True
    assert settings.uv_light is True
    assert settings.smart_hosting is True
    assert settings.silent_mode is True
    assert settings.silent_mode_start_time == 1320
    assert settings.silent_mode_end_time == 390
    assert settings.smile_light is False
    assert settings.fluff_cleaned is True
    assert settings.power_light is True
    assert settings.default_setting is False
    assert settings.detergent_expansion_type == ZeoDetergentExpansionType.concentrated_detergent
    assert settings.softener_expansion_type == ZeoSoftenerExpansionType.softener_expansion
    assert settings.voice_volume == 15
    assert settings.voice_switch is True
    assert datapoints == original


async def test_set_sound_package_accepts_dataclass() -> None:
    """Public sound-package boundary uses a RoborockBase dataclass, not a raw dict."""
    channel = FakeChannel()
    settings = _make_settings(channel)
    package = ZeoSoundPackageInfo(
        sid_in_use=21,
        sid_version=3,
        location="de",
        bom="A.01",
        language="en",
    )

    await settings.set_sound_package(package)

    dps = _published_dps(channel)
    assert set(dps) == {int(RoborockZeoProtocol.SET_SOUND_PACKAGE)}
    assert json.loads(dps[int(RoborockZeoProtocol.SET_SOUND_PACKAGE)]) == package.as_dict()


async def test_save_cloud_program_requires_loaded_features() -> None:
    """Cannot choose between adapted and legacy save without loaded capabilities."""
    channel = FakeChannel()
    settings = _make_settings(channel, features=None)
    params = ZeoStartParams(mode=1, program=1)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="not loaded yet"):
        await settings.save_cloud_program(params)
    assert channel.published_messages == []


async def test_save_cloud_program_trigger_selection() -> None:
    """Adapted-programmable devices use DP 254; others fall back to DP 221."""
    params = ZeoStartParams(mode=1, program=1)  # type: ignore[arg-type]

    channel = FakeChannel()
    settings = _make_settings(channel, features=_feature(adapted_custom_program=True))
    await settings.save_cloud_program(params)
    assert _published_dps(channel)[int(RoborockZeoProtocol.SAVE_ADAPTED_CLOUD_PROGRAM)] == 1

    channel = FakeChannel()
    settings = _make_settings(channel, features=_feature(adapted_custom_program=False))
    await settings.save_cloud_program(params)
    assert _published_dps(channel)[int(RoborockZeoProtocol.CUSTOM_PARAM_SAVE)] == 1
