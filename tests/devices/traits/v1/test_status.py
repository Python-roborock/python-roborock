"""Tests for the StatusTrait class."""

import asyncio
import warnings
from collections.abc import Iterator, Mapping
from typing import cast
from unittest.mock import AsyncMock, Mock, call

import pytest

from roborock import (
    CleaningMode,
    CleanRoutes,
    VacuumModes,
    WaterModes,
    get_clean_sequence_parameters,
    get_cleaning_mode_parameters,
    get_current_cleaning_mode,
    get_water_slide_mode_name,
    resolve_cleaning_mode,
)
from roborock.data import SHORT_MODEL_TO_ENUM, HomeDataDevice, RoborockProductNickname
from roborock.data.v1 import (
    RoborockChargeStatus,
    RoborockDockErrorCode,
    RoborockDockState,
    RoborockDockTypeCode,
    RoborockErrorCode,
    RoborockStateCode,
    StatusV2,
)
from roborock.device_features import DeviceFeatures
from roborock.devices.device import RoborockDevice
from roborock.devices.traits.v1 import status as status_module
from roborock.devices.traits.v1.device_features import DeviceFeaturesTrait
from roborock.devices.traits.v1.status import StatusTrait
from roborock.exceptions import RoborockException, RoborockParsingException, RoborockUnsupportedFeature
from roborock.roborock_message import RoborockDataProtocol
from roborock.roborock_typing import RoborockCommand
from tests import mock_data
from tests.mock_data import STATUS


@pytest.fixture
def status_trait(device: RoborockDevice) -> StatusTrait:
    """Create a StatusTrait instance with mocked dependencies."""
    assert device.v1_properties
    return device.v1_properties.status


def _create_cleaning_mode_status_trait(**feature_overrides: bool) -> StatusTrait:
    """Create a status trait with mop-capable V1 features for cleaning mode tests."""
    short_model = mock_data.A27_PRODUCT_DATA["model"].split(".")[-1]
    features = DeviceFeatures.from_feature_flags(
        new_feature_info=0,
        new_feature_info_str="",
        feature_info=[],
        product_nickname=SHORT_MODEL_TO_ENUM[short_model],
    )
    features.is_support_water_mode = True
    features.is_pure_clean_mop_supported = True
    features.is_customized_clean_supported = True
    features.is_clean_route_setting_supported = True
    for feature_name, value in feature_overrides.items():
        if not hasattr(features, feature_name):
            raise AttributeError(f"Unknown DeviceFeatures override: {feature_name}")
        setattr(features, feature_name, value)
    return StatusTrait(cast(DeviceFeaturesTrait, features), region="us")


async def test_refresh_status(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test successfully refreshing status."""
    mock_rpc_channel.send_command.return_value = [STATUS]

    await status_trait.refresh()

    assert status_trait.battery == 100
    assert status_trait.state == RoborockStateCode.charging
    assert status_trait.fan_power == 102
    assert status_trait.fan_speed_name == "balanced"
    assert status_trait.fan_speed_name in status_trait.fan_speed_options
    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.GET_STATUS)


async def test_refresh_status_dict_response(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test refreshing status when response is a dict instead of list."""
    mock_rpc_channel.send_command.return_value = STATUS

    await status_trait.refresh()

    assert status_trait.battery == 100
    assert status_trait.state == RoborockStateCode.charging
    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.GET_STATUS)


@pytest.mark.parametrize("device_info", [HomeDataDevice.from_dict(mock_data.P30_PRO_DEVICE_DATA)])
@pytest.mark.parametrize(
    ("water_box_mode", "expected_name"),
    [(210, "smart_water"), (230, "gentle")],
)
async def test_refresh_status_p30_pro(
    device_info: HomeDataDevice,
    discover_features_fixture: None,
    status_trait: StatusTrait,
    mock_rpc_channel: AsyncMock,
    water_box_mode: int,
    expected_name: str,
) -> None:
    """Test refreshing P30 Pro status with smart water or a manual slider value."""
    mock_rpc_channel.send_command.return_value = [
        {**STATUS, "fan_power": 103, "water_box_mode": water_box_mode, "mop_mode": 300, "dock_type": 49}
    ]

    await status_trait.refresh()

    assert status_trait.fan_speed_name == "turbo"
    assert status_trait.water_box_mode == water_box_mode
    assert status_trait.water_mode_name == expected_name
    assert status_trait.mop_route_name == "standard"
    assert status_trait.current_cleaning_mode == CleaningMode.VAC_AND_MOP
    assert status_trait.dock_type == RoborockDockTypeCode.type_49_dock
    mock_rpc_channel.send_command.assert_awaited_once_with(RoborockCommand.GET_STATUS)


@pytest.mark.parametrize(
    "device_info",
    [mock_data.DEVICE_PRODUCT_PAIRS["home_data_device_qrevo_2_pro.json"][0]],
)
@pytest.mark.parametrize(
    ("fan_power", "water_box_mode", "mop_mode", "expected_water_mode", "expected_mop_route"),
    [
        (102, 235, 300, "medium", "standard"),
        (104, 243, 303, "high", "deep_plus"),
    ],
)
async def test_refresh_status_qrevo_2_pro(
    device_info: HomeDataDevice,
    discover_features_fixture: None,
    status_trait: StatusTrait,
    mock_rpc_channel: AsyncMock,
    fan_power: int,
    water_box_mode: int,
    mop_mode: int,
    expected_water_mode: str,
    expected_mop_route: str,
) -> None:
    """Test captured Qrevo 2 Pro water levels and mop routes after discovery."""
    mock_rpc_channel.send_command.return_value = [
        {
            **STATUS,
            "fan_power": fan_power,
            "water_box_mode": water_box_mode,
            "mop_mode": mop_mode,
            "dock_type": RoborockDockTypeCode.f1_dock,
        }
    ]

    await status_trait.refresh()

    assert status_trait.water_mode_name == expected_water_mode
    assert status_trait.mop_route_name == expected_mop_route
    mock_rpc_channel.send_command.assert_awaited_once_with(RoborockCommand.GET_STATUS)


async def test_refresh_status_propagates_exception(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test that exceptions from RPC channel are propagated."""
    mock_rpc_channel.send_command.side_effect = RoborockException("Communication error")

    with pytest.raises(RoborockException, match="Communication error"):
        await status_trait.refresh()


async def test_resolve_error_explicit_code(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test resolving an explicitly given error code."""
    mock_rpc_channel.send_command.side_effect = ["ok", STATUS]

    await status_trait.resolve_error(38)

    assert mock_rpc_channel.send_command.mock_calls == [
        call(RoborockCommand.RESOLVE_ERROR, params={"error_code": 38}),
        call(RoborockCommand.GET_STATUS),
    ]
    assert status_trait.dock_error_status == RoborockDockErrorCode.ok


async def test_resolve_error_defaults_to_dock_error(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test that the current dock error is resolved when no code is given."""
    mock_rpc_channel.send_command.side_effect = [
        {**STATUS, "dock_error_status": RoborockDockErrorCode.water_empty.value, "error_code": 38},
        "ok",
        STATUS,
    ]
    await status_trait.refresh()
    assert status_trait.dock_error_status == RoborockDockErrorCode.water_empty

    await status_trait.resolve_error()

    assert mock_rpc_channel.send_command.mock_calls[1:] == [
        call(RoborockCommand.RESOLVE_ERROR, params={"error_code": 38}),
        call(RoborockCommand.GET_STATUS),
    ]
    assert status_trait.dock_error_status == RoborockDockErrorCode.ok


async def test_resolve_error_defaults_to_robot_error(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test that the robot error is resolved when there is no dock error."""
    mock_rpc_channel.send_command.side_effect = [
        {**STATUS, "error_code": RoborockErrorCode.clear_water_box_exception.value},
        "ok",
        STATUS,
    ]
    await status_trait.refresh()

    await status_trait.resolve_error()

    assert mock_rpc_channel.send_command.mock_calls[1:] == [
        call(RoborockCommand.RESOLVE_ERROR, params={"error_code": RoborockErrorCode.clear_water_box_exception.value}),
        call(RoborockCommand.GET_STATUS),
    ]


async def test_resolve_error_skips_unknown_dock_error(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test that an unrecognized dock error falls through to the robot error."""
    mock_rpc_channel.send_command.side_effect = [
        {**STATUS, "dock_error_status": 9, "error_code": RoborockErrorCode.bumper_stuck.value},
        "ok",
        STATUS,
    ]
    await status_trait.refresh()

    await status_trait.resolve_error()

    assert mock_rpc_channel.send_command.mock_calls[1:] == [
        call(RoborockCommand.RESOLVE_ERROR, params={"error_code": RoborockErrorCode.bumper_stuck.value}),
        call(RoborockCommand.GET_STATUS),
    ]


@pytest.mark.parametrize(
    ("dock_error_status", "error_code"),
    [
        (RoborockDockErrorCode.ok.value, RoborockErrorCode.none.value),
        (9, RoborockErrorCode.none.value),
        (RoborockDockErrorCode.ok.value, 57),
    ],
    ids=["no-error", "unknown-dock-error", "unknown-robot-error"],
)
async def test_resolve_error_no_known_error(
    status_trait: StatusTrait,
    mock_rpc_channel: AsyncMock,
    dock_error_status: int,
    error_code: int,
) -> None:
    """Test that nothing is sent when there is no known error to resolve."""
    mock_rpc_channel.send_command.return_value = {
        **STATUS,
        "dock_error_status": dock_error_status,
        "error_code": error_code,
    }
    await status_trait.refresh()

    await status_trait.resolve_error()

    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.GET_STATUS)


async def test_resolve_error_propagates_exception(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test that exceptions from the RPC channel are propagated."""
    mock_rpc_channel.send_command.side_effect = RoborockException("invalid params")

    with pytest.raises(RoborockException, match="invalid params"):
        await status_trait.resolve_error(38)


async def test_refresh_status_invalid_format(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test that invalid response format raises RoborockParsingException."""
    mock_rpc_channel.send_command.return_value = "invalid"

    with pytest.raises(RoborockParsingException, match="Unexpected StatusV2 response format"):
        await status_trait.refresh()


def test_none_values(status_trait: StatusTrait) -> None:
    """Test that none values are returned correctly."""
    status_trait.fan_power = None
    status_trait.water_box_mode = None
    status_trait.mop_mode = None
    assert status_trait.fan_speed_name is None
    assert status_trait.water_mode_name is None
    assert status_trait.mop_route_name is None


@pytest.mark.parametrize(
    (
        "is_supported_valley_electricity",
        "charge_status",
        "battery",
        "expected_dock_state",
        "expected_is_battery_charging",
    ),
    [
        (False, RoborockChargeStatus.charge_waiting, 50, RoborockDockState.charging, True),
        (False, None, 50, RoborockDockState.charging, True),
        (True, RoborockChargeStatus.charge_waiting, 50, RoborockDockState.off_peak_waiting, False),
        (True, RoborockChargeStatus.charging, 50, RoborockDockState.charging, True),
        (True, RoborockChargeStatus.charging, 100, RoborockDockState.full, False),
    ],
)
def test_feature_aware_dock_and_charging_state(
    is_supported_valley_electricity: bool,
    charge_status: RoborockChargeStatus | None,
    battery: int,
    expected_dock_state: RoborockDockState,
    expected_is_battery_charging: bool,
) -> None:
    """Test dock and charging state against the V1 app's feature-gated logic."""
    status_trait = _create_cleaning_mode_status_trait(is_supported_valley_electricity=is_supported_valley_electricity)
    status_trait.state = RoborockStateCode.charging
    status_trait.charge_status = charge_status
    status_trait.battery = battery

    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        assert status_trait.dock_state == expected_dock_state
        assert status_trait.is_battery_charging is expected_is_battery_charging


def test_options(status_trait: StatusTrait) -> None:
    """Test that fan_speed_options returns a list of options."""
    status_trait._device_features_trait.is_clean_route_setting_supported = True
    assert isinstance(status_trait.fan_speed_options, list)
    assert len(status_trait.fan_speed_options) > 0
    assert isinstance(status_trait.water_mode_options, list)
    assert len(status_trait.water_mode_options) > 0
    assert isinstance(status_trait.mop_route_options, list)
    assert len(status_trait.mop_route_options) > 0


def test_s6_maxv_has_no_mop_route_options() -> None:
    """Test S6 MaxV does not expose the unsupported mop-route selector."""
    features = DeviceFeatures.from_feature_flags(
        new_feature_info=10738169343,
        new_feature_info_str="",
        feature_info=[],
        product_nickname=SHORT_MODEL_TO_ENUM["a10"],
    )
    status_trait = StatusTrait(cast(DeviceFeaturesTrait, features), region="us")

    assert not features.is_shake_mop_set_supported
    assert status_trait.mop_route_options == []
    assert status_trait.mop_route_mapping == {}
    assert get_cleaning_mode_parameters(CleaningMode.VAC_AND_MOP, features) == [
        {
            "fan_power": VacuumModes.BALANCED.code,
            "water_box_mode": WaterModes.STANDARD.code,
        }
    ]


def test_s7_has_mop_route_options() -> None:
    """Test S7 exposes its supported mop routes."""
    features = DeviceFeatures.from_feature_flags(
        new_feature_info=636084721975295,
        new_feature_info_str="0000000000002000",
        feature_info=[111, 112, 113, 114, 115, 116, 117, 118, 119, 120, 122, 123, 124, 125],
        product_nickname=SHORT_MODEL_TO_ENUM["a15"],
    )
    status_trait = StatusTrait(cast(DeviceFeaturesTrait, features), region="us")

    assert features.is_shake_mop_set_supported
    assert CleanRoutes.STANDARD in status_trait.mop_route_options
    assert CleanRoutes.DEEP in status_trait.mop_route_options
    assert get_cleaning_mode_parameters(CleaningMode.VAC_AND_MOP, features) == [
        {
            "fan_power": VacuumModes.BALANCED.code,
            "water_box_mode": WaterModes.STANDARD.code,
            "mop_mode": CleanRoutes.STANDARD.code,
        }
    ]


def test_spin_mop_without_runtime_shake_has_mop_route_options() -> None:
    """Test spin-mop models retain routes without the runtime shake bit."""
    features = DeviceFeatures.from_feature_flags(
        new_feature_info=0,
        new_feature_info_str="42BA8D587EDAFFFE",
        feature_info=[],
        product_nickname=SHORT_MODEL_TO_ENUM["a123"],
    )
    status_trait = StatusTrait(cast(DeviceFeaturesTrait, features), region="us")

    assert not features.is_shake_mop_set_supported
    assert features.is_clean_route_setting_supported
    assert CleanRoutes.STANDARD in status_trait.mop_route_options
    assert CleanRoutes.DEEP in status_trait.mop_route_options
    assert get_cleaning_mode_parameters(CleaningMode.VAC_AND_MOP, features)[0]["mop_mode"] == 300


def test_clean_efficiency_device_omits_deep_route() -> None:
    """Test Saros 20-style clean-efficiency devices do not expose route 301."""
    features = DeviceFeatures.from_feature_flags(
        new_feature_info=4499197267967999,
        new_feature_info_str="0000000000099518CCFF7EFDA8E93EDDDBFF8F7F7EFEFFFF",
        feature_info=[111, 112, 113, 114, 115, 116, 117, 118, 119, 120, 121, 122, 123, 124, 125],
        product_nickname=RoborockProductNickname.PEARLPLUS,
    )
    status_trait = StatusTrait(cast(DeviceFeaturesTrait, features), region="us")

    assert features.is_clean_efficiency_supported
    assert features.is_clean_route_setting_supported
    assert CleanRoutes.STANDARD in status_trait.mop_route_options
    assert CleanRoutes.DEEP not in status_trait.mop_route_options
    assert CleanRoutes.DEEP_PLUS in status_trait.mop_route_options
    assert CleanRoutes.FAST in status_trait.mop_route_options


@pytest.mark.parametrize(
    ("is_corner_clean_mode_supported", "is_clean_route_deep_slow_plus_supported", "region", "expected_code"),
    [
        (False, False, "us", 303),
        (False, True, "us", 303),
        (True, True, "us", 303),
        (False, False, "cn", 303),
        (True, True, "cn", 303),
        (False, True, "cn", 305),
    ],
)
def test_deep_plus_route_matches_rr_api(
    is_corner_clean_mode_supported: bool,
    is_clean_route_deep_slow_plus_supported: bool,
    region: str,
    expected_code: int,
) -> None:
    """Test route 305 is limited to its RR_API China-only feature combination."""
    status_trait = _create_cleaning_mode_status_trait(
        is_careful_slow_mop_supported=True,
        is_corner_clean_mode_supported=is_corner_clean_mode_supported,
        is_clean_route_deep_slow_plus_supported=is_clean_route_deep_slow_plus_supported,
    )
    status_trait._region = region

    route_codes = [route.code for route in status_trait.mop_route_options]
    assert expected_code in route_codes
    assert ({303, 305} - {expected_code}).isdisjoint(route_codes)
    assert status_trait.mop_route_mapping[expected_code] == "deep_plus"


def test_cleaning_mode_options() -> None:
    """Test the high-level cleaning mode options for the device."""
    status_trait = _create_cleaning_mode_status_trait()
    assert status_trait.cleaning_mode_options == [
        CleaningMode.VACUUM,
        CleaningMode.VAC_AND_MOP,
        CleaningMode.MOP,
        CleaningMode.CUSTOM,
    ]


@pytest.mark.parametrize(
    ("fan_power", "water_box_mode", "mop_mode", "expected_mode"),
    [
        (
            VacuumModes.BALANCED.code,
            WaterModes.STANDARD.code,
            CleanRoutes.STANDARD.code,
            CleaningMode.VAC_AND_MOP,
        ),
        (
            VacuumModes.BALANCED.code,
            WaterModes.OFF.code,
            CleanRoutes.STANDARD.code,
            CleaningMode.VACUUM,
        ),
        (
            VacuumModes.OFF.code,
            WaterModes.STANDARD.code,
            CleanRoutes.STANDARD.code,
            CleaningMode.MOP,
        ),
        (
            VacuumModes.CUSTOMIZED.code,
            WaterModes.STANDARD.code,
            CleanRoutes.STANDARD.code,
            CleaningMode.CUSTOM,
        ),
        (
            VacuumModes.BALANCED.code,
            WaterModes.SMART_MODE.code,
            CleanRoutes.STANDARD.code,
            CleaningMode.SMART_MODE,
        ),
    ],
)
def test_current_cleaning_mode(
    fan_power: int,
    water_box_mode: int,
    mop_mode: int,
    expected_mode: CleaningMode,
) -> None:
    """Test the current high-level cleaning mode classification."""
    status_trait = _create_cleaning_mode_status_trait(is_smart_clean_mode_set_supported=True)
    status_trait.fan_power = fan_power
    status_trait.water_box_mode = water_box_mode
    status_trait.mop_mode = mop_mode

    assert status_trait.current_cleaning_mode == expected_mode
    assert status_trait.current_cleaning_mode_name == expected_mode.value


def test_current_cleaning_mode_with_main_brush_lift() -> None:
    """Test mop-only classification on a device with main-brush lift."""
    status_trait = _create_cleaning_mode_status_trait(
        is_support_main_brush_up_down_supported=True,
        is_water_slide_mode_supported=True,
    )
    status_trait.fan_power = VacuumModes.OFF.code
    status_trait.water_box_mode = 235
    status_trait.mop_mode = CleanRoutes.STANDARD.code

    assert status_trait.current_cleaning_mode == CleaningMode.MOP


def test_current_cleaning_mode_accepts_enums() -> None:
    """Test direct enum inputs are resolved before classification."""
    status_trait = _create_cleaning_mode_status_trait(is_smart_clean_mode_set_supported=True)

    assert (
        get_current_cleaning_mode(
            clean_mode=VacuumModes.BALANCED,
            water_mode=WaterModes.SMART_MODE,
            mop_mode=CleanRoutes.STANDARD,
            features=status_trait._device_features_trait,
        )
        == CleaningMode.SMART_MODE
    )


def test_current_cleaning_mode_none() -> None:
    """Test that incomplete status values do not classify a cleaning mode."""
    status_trait = _create_cleaning_mode_status_trait()
    status_trait.fan_power = None
    assert status_trait.current_cleaning_mode is None
    assert status_trait.current_cleaning_mode_name is None


def test_current_cleaning_mode_without_mop_route_status() -> None:
    """Test older V1 devices can classify cleaning mode without mop route status."""
    status_trait = _create_cleaning_mode_status_trait(
        is_clean_route_setting_supported=False,
        is_customized_clean_supported=False,
    )
    status_trait.fan_power = VacuumModes.BALANCED.code
    status_trait.water_box_mode = WaterModes.OFF.code
    status_trait.mop_mode = None

    assert status_trait.current_cleaning_mode == CleaningMode.VACUUM


def test_get_cleaning_mode_parameters() -> None:
    """Test payload generation for supported high-level cleaning modes."""
    status_trait = _create_cleaning_mode_status_trait()
    assert get_cleaning_mode_parameters(CleaningMode.VACUUM, status_trait._device_features_trait) == [
        {
            "fan_power": VacuumModes.BALANCED.code,
            "water_box_mode": WaterModes.OFF.code,
            "mop_mode": CleanRoutes.STANDARD.code,
        }
    ]
    assert get_cleaning_mode_parameters(resolve_cleaning_mode("custom"), status_trait._device_features_trait) == [
        {
            "fan_power": VacuumModes.CUSTOMIZED.code,
            "water_box_mode": WaterModes.CUSTOMIZED.code,
            "mop_mode": CleanRoutes.CUSTOMIZED.code,
        }
    ]


def test_get_cleaning_mode_parameters_unsupported() -> None:
    """Test unsupported cleaning modes raise a clear error."""
    status_trait = _create_cleaning_mode_status_trait()
    with pytest.raises(RoborockUnsupportedFeature, match="not supported"):
        get_cleaning_mode_parameters(CleaningMode.SMART_MODE, status_trait._device_features_trait)


def test_get_cleaning_mode_parameters_invalid_name() -> None:
    """Test invalid cleaning mode names raise RoborockUnsupportedFeature."""
    with pytest.raises(RoborockUnsupportedFeature, match="not supported"):
        resolve_cleaning_mode("invalid_mode")


async def test_set_cleaning_mode(
    mock_rpc_channel: AsyncMock,
) -> None:
    """Test setting the high-level cleaning mode."""
    status_trait = _create_cleaning_mode_status_trait()
    status_trait._rpc_channel = mock_rpc_channel  # type: ignore[assignment]
    await status_trait.set_cleaning_mode(CleaningMode.CUSTOM)

    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.SET_CLEAN_MOTOR_MODE,
        params=[
            {
                "fan_power": VacuumModes.CUSTOMIZED.code,
                "water_box_mode": WaterModes.CUSTOMIZED.code,
                "mop_mode": CleanRoutes.CUSTOMIZED.code,
            }
        ],
    )


def test_cleaning_mode_options_with_smart_mode() -> None:
    """Test SmartPlan support is reflected in the available options."""
    status_trait = _create_cleaning_mode_status_trait(is_smart_clean_mode_set_supported=True)

    assert status_trait.cleaning_mode_options == [
        CleaningMode.VACUUM,
        CleaningMode.VAC_AND_MOP,
        CleaningMode.MOP,
        CleaningMode.CUSTOM,
        CleaningMode.SMART_MODE,
    ]


def test_get_cleaning_mode_parameters_qrevo_edge_2() -> None:
    """Test the app-compatible Qrevo Edge 2 mop-only payload."""
    status_trait = _create_cleaning_mode_status_trait(
        is_support_main_brush_up_down_supported=True,
        is_water_slide_mode_supported=True,
    )

    assert get_cleaning_mode_parameters(CleaningMode.MOP, status_trait._device_features_trait) == [
        {
            "fan_power": VacuumModes.OFF.code,
            "water_box_mode": 235,
            "mop_mode": CleanRoutes.STANDARD.code,
        }
    ]
    assert 105 not in {mode.code for mode in status_trait.fan_speed_options}
    assert VacuumModes.OFF_RAISE_MAIN_BRUSH not in status_trait.fan_speed_options


def test_get_cleaning_mode_parameters_without_clean_route_setting() -> None:
    """Test older V1 devices use the 2-field clean motor payload."""
    status_trait = _create_cleaning_mode_status_trait(
        is_clean_route_setting_supported=False,
        is_customized_clean_supported=False,
    )

    assert get_cleaning_mode_parameters(CleaningMode.VACUUM, status_trait._device_features_trait) == [
        {
            "fan_power": VacuumModes.BALANCED.code,
            "water_box_mode": WaterModes.OFF.code,
        }
    ]
    assert get_cleaning_mode_parameters(CleaningMode.VAC_AND_MOP, status_trait._device_features_trait) == [
        {
            "fan_power": VacuumModes.BALANCED.code,
            "water_box_mode": WaterModes.STANDARD.code,
        }
    ]
    assert get_cleaning_mode_parameters(CleaningMode.MOP, status_trait._device_features_trait) == [
        {
            "fan_power": VacuumModes.OFF.code,
            "water_box_mode": WaterModes.STANDARD.code,
        }
    ]


def test_get_cleaning_mode_parameters_water_slide_device() -> None:
    """Water-slide devices should use a slide-compatible water code, not 202."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)

    assert get_cleaning_mode_parameters(CleaningMode.VACUUM, status_trait._device_features_trait) == [
        {
            "fan_power": VacuumModes.BALANCED.code,
            "water_box_mode": WaterModes.OFF.code,
            "mop_mode": CleanRoutes.STANDARD.code,
        }
    ]
    assert get_cleaning_mode_parameters(CleaningMode.VAC_AND_MOP, status_trait._device_features_trait) == [
        {
            "fan_power": VacuumModes.BALANCED.code,
            "water_box_mode": 235,
            "mop_mode": CleanRoutes.STANDARD.code,
        }
    ]
    assert get_cleaning_mode_parameters(CleaningMode.MOP, status_trait._device_features_trait) == [
        {
            "fan_power": VacuumModes.OFF.code,
            "water_box_mode": 235,
            "mop_mode": CleanRoutes.STANDARD.code,
        }
    ]


@pytest.mark.parametrize("water_box_mode", range(221, 251))
@pytest.mark.parametrize(
    ("fan_power", "expected_mode"),
    [(102, CleaningMode.VAC_AND_MOP), (104, CleaningMode.VAC_AND_MOP), (105, CleaningMode.MOP)],
)
def test_current_cleaning_mode_water_slide_codes(
    water_box_mode: int, fan_power: int, expected_mode: CleaningMode
) -> None:
    """Classify every raw slider position without changing the reported water code."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    status_trait.fan_power = fan_power
    status_trait.water_box_mode = water_box_mode
    status_trait.mop_mode = 303

    assert status_trait.current_cleaning_mode == expected_mode
    assert status_trait.current_cleaning_mode_name == expected_mode.value
    assert status_trait.water_box_mode == water_box_mode


@pytest.mark.parametrize(
    ("water_box_mode", "expected_mode"),
    [
        (200, CleaningMode.VACUUM),
        (204, CleaningMode.CUSTOM),
        (209, CleaningMode.SMART_MODE),
        (220, None),
        (251, None),
        (999, None),
        (None, None),
    ],
)
def test_current_cleaning_mode_water_slide_legacy_codes(
    water_box_mode: int | None, expected_mode: CleaningMode | None
) -> None:
    """Keep legacy and unknown status decoding on water-slide devices."""
    status_trait = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=True, is_smart_clean_mode_set_supported=True
    )
    status_trait.fan_power = 102
    status_trait.water_box_mode = water_box_mode
    status_trait.mop_mode = 300

    assert status_trait.current_cleaning_mode == expected_mode
    assert status_trait.current_cleaning_mode_name == (expected_mode.value if expected_mode is not None else None)
    assert status_trait.water_box_mode == water_box_mode


@pytest.mark.parametrize("water_box_mode", [222, 223, 248])
def test_current_cleaning_mode_without_water_slide_support(water_box_mode: int) -> None:
    """Do not interpret slider positions without the water-slide capability."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=False)
    status_trait.fan_power = 102
    status_trait.water_box_mode = water_box_mode
    status_trait.mop_mode = 300

    assert status_trait.current_cleaning_mode is None
    assert status_trait.current_cleaning_mode_name is None
    assert status_trait.water_box_mode == water_box_mode


@pytest.mark.parametrize("is_water_slide_mode_supported", [False, True])
@pytest.mark.parametrize(
    ("water_box_mode", "expected_mode"),
    [
        (200, CleaningMode.VACUUM),
        (201, CleaningMode.VAC_AND_MOP),
        (202, CleaningMode.VAC_AND_MOP),
        (203, CleaningMode.VAC_AND_MOP),
        (None, None),
        (999, None),
    ],
)
def test_current_cleaning_mode_water_code_fallback(
    is_water_slide_mode_supported: bool, water_box_mode: int | None, expected_mode: CleaningMode | None
) -> None:
    """Preserve legacy water status codes and unknown-code fallback for both device types."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=is_water_slide_mode_supported)
    status_trait.fan_power = 102
    status_trait.water_box_mode = water_box_mode
    status_trait.mop_mode = 300

    assert status_trait.current_cleaning_mode == expected_mode


@pytest.mark.parametrize(
    ("code", "expected_mode", "display_name"),
    [
        (225, WaterModes.PURE_WATER_FLOW_SMALL, "low"),
        (235, WaterModes.PURE_WATER_FLOW_MIDDLE, "medium"),
        (245, WaterModes.PURE_WATER_SUPER_BEGIN, "high"),
        (250, WaterModes.PURE_WATER_FLOW_END, "extreme"),
    ],
)
def test_water_slide_modes_keep_their_own_codes(code: int, expected_mode: WaterModes, display_name: str) -> None:
    """Water slide modes are distinct from the legacy modes that share their names."""
    assert WaterModes.from_code_optional(code) is expected_mode
    assert expected_mode.code == code
    assert expected_mode.display_name == display_name


@pytest.mark.parametrize("water_mode", [WaterModes.MEDIUM, WaterModes.PURE_WATER_FLOW_MIDDLE])
def test_current_cleaning_mode_water_slide_accepts_enums(water_mode: WaterModes) -> None:
    """Enum inputs remain valid even when they alias a legacy water mode."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    assert (
        get_current_cleaning_mode(102, water_mode, 303, status_trait._device_features_trait) == CleaningMode.VAC_AND_MOP
    )


@pytest.mark.parametrize("is_clean_route_setting_supported", [False, True])
@pytest.mark.parametrize(
    ("cleaning_mode", "fan_power", "water_box_mode"),
    [("vacuum", 102, 200), ("vac_and_mop", 102, 235), ("mop", 105, 235)],
)
async def test_set_cleaning_mode_water_slide_wire_payload(
    mock_rpc_channel: AsyncMock,
    is_clean_route_setting_supported: bool,
    cleaning_mode: str,
    fan_power: int,
    water_box_mode: int,
) -> None:
    """Assert the public trait emits valid slide RPC integers, with optional mop route."""
    status_trait = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=True,
        is_clean_route_setting_supported=is_clean_route_setting_supported,
    )
    status_trait._rpc_channel = mock_rpc_channel  # type: ignore[assignment]

    await status_trait.set_cleaning_mode(cleaning_mode)

    expected = {"fan_power": fan_power, "water_box_mode": water_box_mode}
    if is_clean_route_setting_supported:
        expected["mop_mode"] = 300
    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.SET_CLEAN_MOTOR_MODE, params=[expected])


@pytest.mark.parametrize("water_slide", [False, True])
@pytest.mark.parametrize(
    ("custom", "smart", "extra"),
    [
        (True, True, [CleaningMode.CUSTOM, CleaningMode.SMART_MODE]),
        (False, True, [CleaningMode.SMART_MODE]),
        (True, False, [CleaningMode.CUSTOM]),
        (False, False, []),
    ],
)
def test_cleaning_mode_options_follow_app_flags(
    water_slide: bool, custom: bool, smart: bool, extra: list[CleaningMode]
) -> None:
    """Custom and SmartPlan options depend only on their feature flags, also on water-slide devices."""
    status_trait = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=water_slide,
        is_custom_mode_supported=custom,
        is_smart_clean_mode_set_supported=smart,
    )

    assert status_trait.cleaning_mode_options == [
        CleaningMode.VACUUM,
        CleaningMode.VAC_AND_MOP,
        CleaningMode.MOP,
        *extra,
    ]


@pytest.mark.parametrize(
    ("fan_power", "water_box_mode", "mop_mode", "expected_mode"),
    [
        # Readback from a Qrevo Edge 3 Pro (a296) after writing each mode.
        (106, 204, 300, CleaningMode.CUSTOM),
        (110, 209, 306, CleaningMode.SMART_MODE),
        # Qrevo Edge 2 Flow (a328) in custom mode, from #977.
        (106, 204, 302, CleaningMode.CUSTOM),
    ],
)
def test_current_cleaning_mode_water_slide_special_modes(
    fan_power: int,
    water_box_mode: int,
    mop_mode: int,
    expected_mode: CleaningMode,
) -> None:
    """The current custom/SmartPlan mode on a water-slide device is one of its options."""
    status_trait = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=True,
        is_customized_clean_supported=True,
        is_smart_clean_mode_set_supported=True,
    )
    status_trait.fan_power = fan_power
    status_trait.water_box_mode = water_box_mode
    status_trait.mop_mode = mop_mode

    assert status_trait.current_cleaning_mode == expected_mode
    assert status_trait.current_cleaning_mode in status_trait.cleaning_mode_options


@pytest.mark.parametrize(
    ("cleaning_mode", "expected_params"),
    [
        (CleaningMode.CUSTOM, {"fan_power": 106, "water_box_mode": 204, "mop_mode": 302}),
        (CleaningMode.SMART_MODE, {"fan_power": 110, "water_box_mode": 209, "mop_mode": 306}),
    ],
)
async def test_set_cleaning_mode_water_slide_special_modes(
    mock_rpc_channel: AsyncMock,
    cleaning_mode: CleaningMode,
    expected_params: dict[str, int],
) -> None:
    """Custom and SmartPlan use the same special codes on water-slide devices."""
    status_trait = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=True,
        is_customized_clean_supported=True,
        is_smart_clean_mode_set_supported=True,
    )
    status_trait._rpc_channel = mock_rpc_channel  # type: ignore[assignment]

    await status_trait.set_cleaning_mode(cleaning_mode)

    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.SET_CLEAN_MOTOR_MODE, params=[expected_params]
    )


def test_custom_mode_does_not_need_customized_clean() -> None:
    """Custom is offered and recognized on models without a shake or spin mop module."""
    status_trait = _create_cleaning_mode_status_trait(is_customized_clean_supported=False)
    status_trait.fan_power, status_trait.water_box_mode, status_trait.mop_mode = 106, 204, 302

    assert CleaningMode.CUSTOM in status_trait.cleaning_mode_options
    assert status_trait.current_cleaning_mode == CleaningMode.CUSTOM


def test_mixed_custom_and_smart_codes_are_custom() -> None:
    """Custom wins over SmartPlan when the codes mix both."""
    trait = _create_cleaning_mode_status_trait(is_custom_mode_supported=True, is_smart_clean_mode_set_supported=True)
    trait.fan_power, trait.water_box_mode, trait.mop_mode = 106, 209, 300

    assert trait.current_cleaning_mode == CleaningMode.CUSTOM


@pytest.mark.parametrize(
    ("features", "codes"),
    [
        ({"is_custom_mode_supported": False}, (106, 204, 302)),
        ({"is_smart_clean_mode_set_supported": False}, (110, 209, 306)),
    ],
)
def test_current_mode_outside_options_is_none(features: dict[str, bool], codes: tuple[int, int, int]) -> None:
    """A mode that the device does not offer is not reported as the current mode."""
    trait = _create_cleaning_mode_status_trait(**features)
    trait.fan_power, trait.water_box_mode, trait.mop_mode = codes

    assert trait.current_cleaning_mode is None


def test_saros_10r_smartplan_is_listed() -> None:
    """The Saros 10R SmartPlan codes classify as SmartPlan, which is among the options."""
    trait = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=True,
        is_custom_mode_supported=True,
        is_smart_clean_mode_set_supported=True,
    )
    trait.fan_power, trait.water_box_mode, trait.mop_mode = 110, 209, 306

    assert trait.current_cleaning_mode == CleaningMode.SMART_MODE
    assert trait.current_cleaning_mode in trait.cleaning_mode_options


def test_current_cleaning_mode_gentle_not_mop_without_pure_mop() -> None:
    """Test code 105 is not treated as mop-only on devices without pure mop."""
    status_trait = _create_cleaning_mode_status_trait(is_pure_clean_mop_supported=False)
    status_trait.fan_power = VacuumModes.GENTLE.code
    status_trait.water_box_mode = WaterModes.STANDARD.code
    status_trait.mop_mode = CleanRoutes.STANDARD.code

    assert status_trait.current_cleaning_mode == CleaningMode.VAC_AND_MOP


def test_water_slide_mode_mapping() -> None:
    """Test feature-aware water mode mapping for water slide mode devices."""
    short_model = mock_data.A114_PRODUCT_DATA["model"].split(".")[-1]
    features = DeviceFeatures.from_feature_flags(
        new_feature_info=int(mock_data.SAROS_10R_DEVICE_DATA["featureSet"]),
        new_feature_info_str=mock_data.SAROS_10R_DEVICE_DATA["newFeatureSet"],
        feature_info=[],
        product_nickname=SHORT_MODEL_TO_ENUM[short_model],
    )
    status_trait = StatusTrait(cast(DeviceFeaturesTrait, features), region="eu")

    assert features.is_water_slide_mode_supported
    assert status_trait.water_mode_mapping == {
        200: "off",
        221: "slight",
        225: "low",
        230: "gentle",
        235: "medium",
        240: "moderate",
        245: "high",
        250: "extreme",
    }
    assert [mode.display_name for mode in status_trait.water_mode_options] == [
        "off",
        "slight",
        "low",
        "gentle",
        "medium",
        "moderate",
        "high",
        "extreme",
    ]

    status_trait.water_box_mode = 225
    assert status_trait.water_mode_name == "low"
    status_trait.water_box_mode = 200
    assert status_trait.water_mode_name == "off"


@pytest.mark.parametrize(
    ("water_box_mode", "expected_name"),
    [
        (200, "off"),
        (210, "smart_water"),
        (221, "slight"),
        (223, "slight"),
        (224, "low"),
        (227, "low"),
        (228, "gentle"),
        (232, "gentle"),
        (233, "medium"),
        (236, "medium"),
        (237, "medium"),
        (238, "moderate"),
        (242, "moderate"),
        (243, "high"),
        (247, "high"),
        (248, "extreme"),
        (250, "extreme"),
        (220, None),
        (251, None),
        (999, None),
    ],
)
def test_water_slide_mode_name_covers_slider_positions(water_box_mode: int, expected_name: str | None) -> None:
    """Every slider position resolves to the label of its range in the Roborock app."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    status_trait.water_box_mode = water_box_mode

    assert status_trait.water_mode_name == expected_name


def test_option_lists_exclude_special_codes() -> None:
    """SmartPlan and custom codes are never offered as fan, water or mop route choices."""
    trait = _create_cleaning_mode_status_trait(is_smart_clean_mode_set_supported=True)
    special = {106, 110, 204, 209, 302, 306}
    assert special.isdisjoint(m.code for m in trait.fan_speed_options)
    assert special.isdisjoint(m.code for m in trait.water_mode_options)
    assert special.isdisjoint(m.code for m in trait.mop_route_options)
    assert special.isdisjoint(trait.fan_speed_mapping)
    assert special.isdisjoint(trait.water_mode_mapping)
    assert special.isdisjoint(trait.mop_route_mapping)


@pytest.mark.parametrize("water_slide", [False, True])
@pytest.mark.parametrize(
    ("fan", "water", "mop", "names"),
    [
        (110, 209, 306, ("smart_mode", "smart_mode", "smart_mode")),
        (106, 204, 302, ("custom", "custom", "custom")),
    ],
)
def test_special_code_names(water_slide: bool, fan: int, water: int, mop: int, names: tuple[str, str, str]) -> None:
    """Special codes are still named even though they are not selectable."""
    trait = _create_cleaning_mode_status_trait(
        is_smart_clean_mode_set_supported=True, is_water_slide_mode_supported=water_slide
    )
    trait.fan_power, trait.water_box_mode, trait.mop_mode = fan, water, mop
    assert (trait.fan_speed_name, trait.water_mode_name, trait.mop_route_name) == names


def test_water_slide_raw_position_name_unchanged() -> None:
    """Raw slider positions keep resolving to their app range name."""
    trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    trait.water_box_mode = 227
    assert trait.water_mode_name == "low"


@pytest.mark.parametrize(
    ("soft", "pure_mop", "in_list", "name"),
    [
        (True, False, True, "gentle"),
        (True, True, False, "off"),
        (False, True, False, "off"),
        (False, False, False, "gentle"),
    ],
)
def test_fan_code_105(soft: bool, pure_mop: bool, in_list: bool, name: str) -> None:
    """Code 105 is selectable as gentle only on soft-clean devices without pure mop, but is always named."""
    trait = _create_cleaning_mode_status_trait(is_soft_clean_mode_supported=soft, is_pure_clean_mop_supported=pure_mop)
    trait.fan_power = 105
    assert (105 in {m.code for m in trait.fan_speed_options}) is in_list
    assert trait.fan_speed_name == name


def test_ordinary_water_code_name_without_water_slide() -> None:
    """Selectable water codes keep their name on devices without a water slide."""
    trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=False)
    trait.water_box_mode = 202
    assert trait.water_mode_name in {"medium", "standard"}


def test_unknown_codes_have_no_name() -> None:
    """Codes that are neither selectable nor special have no name."""
    trait = _create_cleaning_mode_status_trait()
    trait.fan_power, trait.water_box_mode, trait.mop_mode = 999, 999, 999
    assert (trait.fan_speed_name, trait.water_mode_name, trait.mop_route_name) == (None, None, None)


async def test_update_from_dps(status_trait: StatusTrait) -> None:
    """Test updating status from data protocol push message."""
    assert status_trait.battery is None
    assert status_trait.state is None

    status_trait.update_from_dps(
        {
            RoborockDataProtocol.STATE: 5,
            RoborockDataProtocol.BATTERY: 85,
            RoborockDataProtocol.FAN_POWER: 102,
        }
    )

    assert status_trait.state == 5
    assert status_trait.battery == 85
    assert status_trait.fan_power == 102


def test_update_from_dps_applies_values_even_if_read_back_cannot_be_scheduled(status_trait: StatusTrait) -> None:
    """Without a running event loop the read-back cannot be scheduled, but the push is still applied."""
    with pytest.raises(RuntimeError):
        status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 102})

    assert status_trait.fan_power == 102


def test_update_from_dps_partial(status_trait: StatusTrait) -> None:
    """Test that partial updates only modify the specified fields."""
    status_trait.battery = 100
    status_trait.state = RoborockStateCode.charging

    status_trait.update_from_dps(
        {
            RoborockDataProtocol.BATTERY: 90,
        }
    )

    assert status_trait.battery == 90
    assert status_trait.state == RoborockStateCode.charging  # Unchanged


@pytest.mark.parametrize("pushed", [201, 202, 203, 208, 251, 999])
async def test_update_from_dps_water_slide_ignores_unresolvable_water_codes(pushed: int) -> None:
    """Water codes the slider cannot name do not overwrite the slider value."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    status_trait.water_box_mode = 235
    listener = Mock()
    status_trait.add_update_listener(listener)

    status_trait.update_from_dps({RoborockDataProtocol.WATER_BOX_MODE: pushed})

    assert status_trait.water_box_mode == 235
    assert status_trait.water_mode_name == get_water_slide_mode_name(235)
    listener.assert_not_called()


@pytest.mark.parametrize("pushed", [200, WaterModes.CUSTOMIZED.code, 209, 221, 225, 245, 250])
async def test_update_from_dps_water_slide_keeps_other_water_codes(pushed: int) -> None:
    """Slider codes pushed to a water-slide device are applied."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    status_trait.water_box_mode = 235

    status_trait.update_from_dps({RoborockDataProtocol.WATER_BOX_MODE: pushed})

    assert status_trait.water_box_mode == pushed


async def test_update_from_dps_water_slide_applies_numeric_string_code() -> None:
    """A stringified slider code is resolved like the integer."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    status_trait.water_box_mode = 225

    status_trait.update_from_dps({RoborockDataProtocol.WATER_BOX_MODE: "235"})

    assert status_trait.water_box_mode == 235


@pytest.mark.parametrize("pushed", ["abc", "", True, 1.5, None, [235], {"code": 235}])
async def test_update_from_dps_water_slide_ignores_non_integer_codes(pushed: object) -> None:
    """Malformed water codes are dropped without raising and other fields still apply."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    status_trait.water_box_mode = 235

    status_trait.update_from_dps({RoborockDataProtocol.WATER_BOX_MODE: pushed, RoborockDataProtocol.FAN_POWER: 101})

    assert status_trait.water_box_mode == 235
    assert status_trait.fan_power == 101


async def test_update_from_dps_water_slide_still_applies_other_fields() -> None:
    """Ignoring a legacy water level does not drop other fields in the same push."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    status_trait.water_box_mode = 235

    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 101, RoborockDataProtocol.WATER_BOX_MODE: 202})

    assert status_trait.fan_power == 101
    assert status_trait.water_box_mode == 235


@pytest.mark.parametrize("pushed", [201, 202, 203, 208])
async def test_update_from_dps_without_water_slide_keeps_legacy_levels(pushed: int) -> None:
    """Devices without the water slider use the legacy level codes."""
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=False)

    status_trait.update_from_dps({RoborockDataProtocol.WATER_BOX_MODE: pushed})

    assert status_trait.water_box_mode == pushed


def test_update_listener(status_trait: StatusTrait) -> None:
    """Test that update listeners receive notifications."""
    event = asyncio.Event()
    unsubscribe = status_trait.add_update_listener(event.set)

    status_trait.update_from_dps(
        {
            RoborockDataProtocol.BATTERY: 88,
        }
    )

    assert event.is_set()
    event.clear()

    unsubscribe()

    status_trait.update_from_dps(
        {
            RoborockDataProtocol.BATTERY: 87,
        }
    )

    assert not event.is_set()


def test_update_listener_ignores_unrelated(status_trait: StatusTrait) -> None:
    """Test that update listeners are not notified for unrecognized data points."""
    event = asyncio.Event()
    unsubscribe = status_trait.add_update_listener(event.set)

    # TASK_COMPLETE is not annotated with dps metadata on StatusV2
    status_trait.update_from_dps(
        {
            RoborockDataProtocol.TASK_COMPLETE: 1,
        }
    )

    assert not event.is_set()
    unsubscribe()


async def test_refresh_and_notify_notifies_when_values_changed(
    status_trait: StatusTrait, mock_rpc_channel: AsyncMock
) -> None:
    """Listeners hear about water and mop route values that changed in the read-back."""
    status_trait.water_box_mode = 202
    status_trait.mop_mode = 300
    listener = Mock()
    status_trait.add_update_listener(listener)
    mock_rpc_channel.send_command.return_value = [{**STATUS, "water_box_mode": 203, "mop_mode": 301}]

    await status_trait.refresh_and_notify()

    assert status_trait.water_box_mode == 203
    assert status_trait.mop_mode == 301
    listener.assert_called_once_with()


async def test_refresh_and_notify_silent_when_nothing_changed(
    status_trait: StatusTrait, mock_rpc_channel: AsyncMock
) -> None:
    """Listeners are not called when the read-back matches the current state."""
    mock_rpc_channel.send_command.return_value = [STATUS]
    await status_trait.refresh()
    listener = Mock()
    status_trait.add_update_listener(listener)

    await status_trait.refresh_and_notify()

    listener.assert_not_called()


async def test_refresh_and_notify_propagates_exception(status_trait: StatusTrait, mock_rpc_channel: AsyncMock) -> None:
    """Errors from the read-back reach the caller and do not notify."""
    listener = Mock()
    status_trait.add_update_listener(listener)
    mock_rpc_channel.send_command.side_effect = RoborockException("boom")

    with pytest.raises(RoborockException):
        await status_trait.refresh_and_notify()

    listener.assert_not_called()


READ_BACK_DELAY = 0.01
# Long enough for a read-back that should not happen to have run.
READ_BACK_SETTLE = READ_BACK_DELAY * 8
READ_BACK_TIMEOUT = 1


@pytest.fixture(autouse=True)
def close_scheduled_read_backs(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Close every trait that scheduled a read-back so no task is left pending after a test."""
    scheduled: list[StatusTrait] = []
    schedule = StatusTrait._schedule_status_refresh

    def recording_schedule(self: StatusTrait) -> None:
        scheduled.append(self)
        schedule(self)

    monkeypatch.setattr(StatusTrait, "_schedule_status_refresh", recording_schedule)
    yield
    for trait in scheduled:
        trait.close()


@pytest.fixture(name="read_back")
def read_back_fixture(status_trait: StatusTrait, monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Shorten the read-back delay, mock the read-back and return an event set each time it runs."""
    monkeypatch.setattr(status_module, "_STATUS_REFRESH_DELAY", READ_BACK_DELAY)
    ran = asyncio.Event()

    async def refresh() -> None:
        ran.set()

    status_trait.refresh_and_notify = AsyncMock(side_effect=refresh)  # type: ignore[method-assign]
    return ran


async def test_fan_and_water_push_reads_status_back(status_trait: StatusTrait, read_back: asyncio.Event) -> None:
    """A fan power and water mode push triggers one status read-back."""
    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 101, RoborockDataProtocol.WATER_BOX_MODE: 202})
    status_trait.refresh_and_notify.assert_not_awaited()  # type: ignore[attr-defined]

    await asyncio.wait_for(read_back.wait(), timeout=READ_BACK_TIMEOUT)
    await asyncio.sleep(READ_BACK_SETTLE)
    status_trait.refresh_and_notify.assert_awaited_once()  # type: ignore[attr-defined]


async def test_repeated_pushes_are_debounced(status_trait: StatusTrait, read_back: asyncio.Event) -> None:
    """Several pushes before the delay elapses cause a single read-back."""
    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 101})
    status_trait.update_from_dps({RoborockDataProtocol.WATER_BOX_MODE: 202})
    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 102})

    await asyncio.wait_for(read_back.wait(), timeout=READ_BACK_TIMEOUT)
    await asyncio.sleep(READ_BACK_SETTLE)
    status_trait.refresh_and_notify.assert_awaited_once()  # type: ignore[attr-defined]


async def test_unrelated_push_does_not_read_back(status_trait: StatusTrait, read_back: asyncio.Event) -> None:
    """Pushes without fan power or water mode do not refresh status."""
    status_trait.update_from_dps({RoborockDataProtocol.BATTERY: 80})

    await asyncio.sleep(READ_BACK_SETTLE)
    status_trait.refresh_and_notify.assert_not_awaited()  # type: ignore[attr-defined]


async def test_read_back_failure_is_contained(status_trait: StatusTrait, read_back: asyncio.Event) -> None:
    """A failing read-back does not raise and later pushes still read back."""
    ran = asyncio.Event()

    async def failing_refresh() -> None:
        ran.set()
        raise RoborockException("boom")

    status_trait.refresh_and_notify.side_effect = failing_refresh  # type: ignore[attr-defined]
    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 101})
    await asyncio.wait_for(ran.wait(), timeout=READ_BACK_TIMEOUT)

    ran.clear()
    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 102})
    await asyncio.wait_for(ran.wait(), timeout=READ_BACK_TIMEOUT)
    assert status_trait.refresh_and_notify.await_count == 2  # type: ignore[attr-defined]


async def test_close_cancels_pending_read_back(status_trait: StatusTrait, read_back: asyncio.Event) -> None:
    """Closing while a read-back is pending prevents it from running."""
    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 101})
    status_trait.close()

    await asyncio.sleep(READ_BACK_SETTLE)
    status_trait.refresh_and_notify.assert_not_awaited()  # type: ignore[attr-defined]


async def test_properties_api_close_cancels_pending_read_back(
    device: RoborockDevice, status_trait: StatusTrait, read_back: asyncio.Event
) -> None:
    """Closing the properties API stops a read-back that a push scheduled."""
    assert device.v1_properties
    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 101})
    device.v1_properties.close()

    await asyncio.sleep(READ_BACK_SETTLE)
    status_trait.refresh_and_notify.assert_not_awaited()  # type: ignore[attr-defined]


async def test_close_cancels_in_flight_read_back(status_trait: StatusTrait, read_back: asyncio.Event) -> None:
    """Closing while a read-back is running cancels it."""
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def hanging_refresh() -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    status_trait.refresh_and_notify.side_effect = hanging_refresh  # type: ignore[attr-defined]
    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 101})
    await asyncio.wait_for(started.wait(), timeout=READ_BACK_TIMEOUT)

    status_trait.close()
    await asyncio.wait_for(cancelled.wait(), timeout=READ_BACK_TIMEOUT)
    status_trait.refresh_and_notify.assert_awaited_once()  # type: ignore[attr-defined]


async def test_push_during_read_back_schedules_another_after_it(
    status_trait: StatusTrait, read_back: asyncio.Event
) -> None:
    """A push arriving while a read-back runs is followed by another one, never concurrently."""
    started = asyncio.Event()
    release = asyncio.Event()
    second_ran = asyncio.Event()
    calls = 0
    running = 0
    max_running = 0

    async def slow_refresh() -> None:
        nonlocal calls, running, max_running
        calls += 1
        call = calls
        running += 1
        max_running = max(max_running, running)
        try:
            if call == 1:
                started.set()
                await release.wait()
            # Each response is applied when its call finishes.
            status_trait.mop_mode = call
        finally:
            running -= 1
        if call == 2:
            second_ran.set()

    status_trait.refresh_and_notify.side_effect = slow_refresh  # type: ignore[attr-defined]
    status_trait.update_from_dps({RoborockDataProtocol.FAN_POWER: 101})
    await asyncio.wait_for(started.wait(), timeout=READ_BACK_TIMEOUT)

    status_trait.update_from_dps({RoborockDataProtocol.WATER_BOX_MODE: 202})
    # Give a (wrongly) concurrent second read-back the chance to start.
    await asyncio.sleep(READ_BACK_SETTLE)
    assert calls == 1
    release.set()

    await asyncio.wait_for(second_ran.wait(), timeout=READ_BACK_TIMEOUT)
    assert calls == 2
    assert max_running == 1
    assert status_trait.mop_mode == 2


async def test_malformed_water_code_still_applies_other_fields_and_reads_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed water code on a slide device does not stop the other fields or the read-back."""
    monkeypatch.setattr(status_module, "_STATUS_REFRESH_DELAY", READ_BACK_DELAY)
    status_trait = _create_cleaning_mode_status_trait(is_water_slide_mode_supported=True)
    ran = asyncio.Event()

    async def refresh() -> None:
        ran.set()

    status_trait.refresh_and_notify = AsyncMock(side_effect=refresh)  # type: ignore[method-assign]
    status_trait.update_from_dps({RoborockDataProtocol.WATER_BOX_MODE: "abc", RoborockDataProtocol.FAN_POWER: 101})

    assert status_trait.fan_power == 101
    await asyncio.wait_for(ran.wait(), timeout=READ_BACK_TIMEOUT)
    status_trait.close()


async def test_read_back_notifies_status_listeners(status_trait: StatusTrait, monkeypatch: pytest.MonkeyPatch) -> None:
    """Status listeners hear about values changed by the read-back."""
    monkeypatch.setattr(status_module, "_STATUS_REFRESH_DELAY", READ_BACK_DELAY)
    changed = asyncio.Event()
    listener = Mock(side_effect=lambda: changed.set())
    status_trait.add_update_listener(listener)

    async def refresh() -> None:
        status_trait.mop_mode = 301

    status_trait.refresh = AsyncMock(side_effect=refresh)  # type: ignore[method-assign]
    status_trait.update_from_dps({RoborockDataProtocol.WATER_BOX_MODE: 202})
    # The push itself notifies once; the read-back's change is the second call.
    changed.clear()

    await asyncio.wait_for(changed.wait(), timeout=READ_BACK_TIMEOUT)
    assert status_trait.mop_mode == 301
    assert listener.call_count == 2


def test_status_parses_seq_type() -> None:
    """seq_type is read from the device status payload.

    The device reports it in get_status; before it was modelled here it was
    silently dropped along with every other unmatched key.
    """
    status = StatusV2.from_dict({**STATUS, "seq_type": 1})

    assert status.seq_type == 1


def test_cleaning_mode_options_with_clean_then_mop() -> None:
    """Clean then mop is offered next to vacuum and mop, like the app's mode picker."""
    status_trait = _create_cleaning_mode_status_trait(is_clean_then_mop_mode_supported=True)

    assert status_trait.cleaning_mode_options == [
        CleaningMode.VACUUM,
        CleaningMode.VAC_AND_MOP,
        CleaningMode.VAC_THEN_MOP,
        CleaningMode.MOP,
        CleaningMode.CUSTOM,
    ]


@pytest.mark.parametrize(
    ("fan_power", "water_box_mode", "seq_type", "clean_then_mop_supported", "expected_mode"),
    [
        # Qrevo Edge 3 Pro (a296, water slide) after picking "Vacuum then mop" in the app.
        (102, 248, 1, True, CleaningMode.VAC_THEN_MOP),
        (101, 236, 1, True, CleaningMode.VAC_THEN_MOP),
        (102, 248, 0, True, CleaningMode.VAC_AND_MOP),
        (102, 248, None, True, CleaningMode.VAC_AND_MOP),
        # The order only matters when both vacuuming and mopping.
        (102, 200, 1, True, CleaningMode.VACUUM),
        (105, 248, 1, True, CleaningMode.MOP),
        # Ignored on devices without the feature.
        (102, 248, 1, False, CleaningMode.VAC_AND_MOP),
    ],
)
def test_current_cleaning_mode_clean_then_mop(
    fan_power: int,
    water_box_mode: int,
    seq_type: int | None,
    clean_then_mop_supported: bool,
    expected_mode: CleaningMode,
) -> None:
    """VAC_THEN_MOP is reported when the device runs vacuum-and-mop settings in sequence."""
    status_trait = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=True,
        is_clean_then_mop_mode_supported=clean_then_mop_supported,
    )
    status_trait.fan_power = fan_power
    status_trait.water_box_mode = water_box_mode
    status_trait.mop_mode = CleanRoutes.STANDARD.code
    status_trait.seq_type = seq_type

    assert status_trait.current_cleaning_mode == expected_mode


VACUUM_STATE = {"fan_power": 102, "water_box_mode": 200, "mop_mode": 300, "seq_type": 0}
VAC_THEN_MOP_STATE = {"fan_power": 102, "water_box_mode": 235, "mop_mode": 300, "seq_type": 1}


def _create_clean_then_mop_status_trait(
    mock_rpc_channel: AsyncMock, state: Mapping[str, int | None], **feature_overrides: bool
) -> StatusTrait:
    """Create a water-slide status trait with clean then mop, loaded with ``state``."""
    status_trait = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=True,
        is_clean_then_mop_mode_supported=True,
        **feature_overrides,
    )
    status_trait._rpc_channel = mock_rpc_channel  # type: ignore[assignment]
    for key, value in state.items():
        setattr(status_trait, key, value)
    return status_trait


@pytest.mark.parametrize(
    ("ctm_with_repeat", "expected_sequence"),
    [
        (True, {"type": 1, "fan_power": 102, "water_box_mode": 235, "mop_mode": 300, "repeat": 1}),
        (False, {"type": 1, "fan_power": 102, "water_box_mode": 235, "mop_mode": 300}),
    ],
)
async def test_set_cleaning_mode_vac_then_mop(
    mock_rpc_channel: AsyncMock,
    ctm_with_repeat: bool,
    expected_sequence: dict[str, int],
) -> None:
    """VAC_THEN_MOP is sent as one sequence request that carries the motor settings, like the app."""
    status_trait = _create_clean_then_mop_status_trait(
        mock_rpc_channel, VACUUM_STATE, is_ctm_with_repeat_supported=ctm_with_repeat
    )
    seen: list[CleaningMode | None] = []
    unsubscribe = status_trait.add_update_listener(lambda: seen.append(status_trait.current_cleaning_mode))

    await status_trait.set_cleaning_mode(CleaningMode.VAC_THEN_MOP)

    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.APP_SET_CLEAN_SEQUENCE_TYPE, params=expected_sequence
    )
    # Listeners see the whole new state, not seq_type alone on top of the old water mode.
    assert seen == [CleaningMode.VAC_THEN_MOP]
    assert status_trait.current_cleaning_mode == CleaningMode.VAC_THEN_MOP
    unsubscribe()


@pytest.mark.parametrize(
    ("cleaning_mode", "motor_params"),
    [
        (CleaningMode.VAC_AND_MOP, {"fan_power": 102, "water_box_mode": 235, "mop_mode": 300}),
        (CleaningMode.VACUUM, {"fan_power": 102, "water_box_mode": 200, "mop_mode": 300}),
        (CleaningMode.MOP, {"fan_power": 105, "water_box_mode": 235, "mop_mode": 300}),
    ],
)
async def test_set_cleaning_mode_clears_clean_then_mop(
    mock_rpc_channel: AsyncMock,
    cleaning_mode: CleaningMode,
    motor_params: dict[str, int],
) -> None:
    """Switching away from VAC_THEN_MOP turns the sequence off in the same request, like the app."""
    status_trait = _create_clean_then_mop_status_trait(
        mock_rpc_channel, VAC_THEN_MOP_STATE, is_ctm_with_repeat_supported=True
    )
    seen: list[CleaningMode | None] = []
    unsubscribe = status_trait.add_update_listener(lambda: seen.append(status_trait.current_cleaning_mode))

    await status_trait.set_cleaning_mode(cleaning_mode)

    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.APP_SET_CLEAN_SEQUENCE_TYPE, params={**motor_params, "type": 0}
    )
    assert seen == [cleaning_mode]
    assert status_trait.current_cleaning_mode == cleaning_mode
    assert status_trait.seq_type == 0
    unsubscribe()


async def test_set_cleaning_mode_vac_then_mop_without_route_setting(mock_rpc_channel: AsyncMock) -> None:
    """Devices without a mop route setting send no mop_mode, and the local route is left alone."""
    status_trait = _create_clean_then_mop_status_trait(
        mock_rpc_channel, VACUUM_STATE, is_clean_route_setting_supported=False
    )

    await status_trait.set_cleaning_mode(CleaningMode.VAC_THEN_MOP)

    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.APP_SET_CLEAN_SEQUENCE_TYPE,
        params={"fan_power": 102, "water_box_mode": 235, "type": 1},
    )
    assert status_trait.mop_mode == VACUUM_STATE["mop_mode"]
    assert status_trait.current_cleaning_mode == CleaningMode.VAC_THEN_MOP


async def test_set_cleaning_mode_clears_unloaded_sequence(mock_rpc_channel: AsyncMock) -> None:
    """Before the first refresh the sequence may be on, so it is cleared rather than assumed off."""
    status_trait = _create_clean_then_mop_status_trait(
        mock_rpc_channel, {"fan_power": None, "water_box_mode": None, "mop_mode": None, "seq_type": None}
    )

    await status_trait.set_cleaning_mode(CleaningMode.VAC_AND_MOP)

    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.APP_SET_CLEAN_SEQUENCE_TYPE,
        params={"fan_power": 102, "water_box_mode": 235, "mop_mode": 300, "type": 0},
    )
    assert status_trait.current_cleaning_mode == CleaningMode.VAC_AND_MOP


@pytest.mark.parametrize("clean_then_mop_supported", [True, False])
async def test_set_cleaning_mode_leaves_sequence_alone(
    mock_rpc_channel: AsyncMock,
    clean_then_mop_supported: bool,
) -> None:
    """Only the motor modes are written when the sequence is known to be off or is unsupported."""
    status_trait = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=True,
        is_clean_then_mop_mode_supported=clean_then_mop_supported,
    )
    status_trait._rpc_channel = mock_rpc_channel  # type: ignore[assignment]
    status_trait.seq_type = 0 if clean_then_mop_supported else None

    await status_trait.set_cleaning_mode(CleaningMode.VAC_AND_MOP)

    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.SET_CLEAN_MOTOR_MODE,
        params=[{"fan_power": 102, "water_box_mode": 235, "mop_mode": 300}],
    )


@pytest.mark.parametrize(
    ("cleaning_mode", "motor_params"),
    [
        (CleaningMode.CUSTOM, {"fan_power": 106, "water_box_mode": 204, "mop_mode": 302}),
        (CleaningMode.SMART_MODE, {"fan_power": 110, "water_box_mode": 209, "mop_mode": 306}),
    ],
)
async def test_set_cleaning_mode_custom_and_smart_skip_sequence(
    mock_rpc_channel: AsyncMock,
    cleaning_mode: CleaningMode,
    motor_params: dict[str, int],
) -> None:
    """CUSTOM and SMART_MODE never send their placeholder codes in a sequence request.

    They take priority over the cleaning order when the mode is read back, so the
    order can stay as it is.
    """
    status_trait = _create_cleaning_mode_status_trait(
        is_clean_then_mop_mode_supported=True,
        is_smart_clean_mode_set_supported=True,
    )
    status_trait._rpc_channel = mock_rpc_channel  # type: ignore[assignment]
    status_trait.seq_type = 1

    await status_trait.set_cleaning_mode(cleaning_mode)

    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.SET_CLEAN_MOTOR_MODE, params=[motor_params])
    assert (
        get_current_cleaning_mode(
            motor_params["fan_power"],
            motor_params["water_box_mode"],
            motor_params["mop_mode"],
            status_trait._device_features_trait,
            seq_type=1,
        )
        == cleaning_mode
    )


@pytest.mark.parametrize(
    ("cleaning_mode", "expected"),
    [
        (CleaningMode.VAC_THEN_MOP, {"fan_power": 102, "water_box_mode": 235, "mop_mode": 300, "type": 1, "repeat": 1}),
        (CleaningMode.VAC_AND_MOP, {"fan_power": 102, "water_box_mode": 235, "mop_mode": 300, "type": 0}),
        (CleaningMode.VACUUM, {"fan_power": 102, "water_box_mode": 200, "mop_mode": 300, "type": 0}),
    ],
)
def test_get_clean_sequence_parameters(cleaning_mode: CleaningMode, expected: dict[str, int]) -> None:
    """The sequence payload derives the motor settings from the mode itself."""
    features = _create_cleaning_mode_status_trait(
        is_water_slide_mode_supported=True,
        is_clean_then_mop_mode_supported=True,
        is_ctm_with_repeat_supported=True,
    )._device_features_trait

    assert get_clean_sequence_parameters(cleaning_mode, features) == expected


@pytest.mark.parametrize(
    ("cleaning_mode", "feature_overrides"),
    [
        (CleaningMode.VAC_THEN_MOP, {"is_clean_then_mop_mode_supported": False}),
        (CleaningMode.CUSTOM, {"is_clean_then_mop_mode_supported": True}),
        (
            CleaningMode.SMART_MODE,
            {"is_clean_then_mop_mode_supported": True, "is_smart_clean_mode_set_supported": True},
        ),
    ],
)
def test_get_clean_sequence_parameters_rejects(cleaning_mode: CleaningMode, feature_overrides: dict[str, bool]) -> None:
    """Unsupported devices, and modes made of placeholder codes, have no sequence payload."""
    features = _create_cleaning_mode_status_trait(**feature_overrides)._device_features_trait

    with pytest.raises(RoborockUnsupportedFeature):
        get_clean_sequence_parameters(cleaning_mode, features)


async def test_set_cleaning_mode_vac_then_mop_unsupported(mock_rpc_channel: AsyncMock) -> None:
    """Devices without the feature reject VAC_THEN_MOP before sending anything."""
    status_trait = _create_cleaning_mode_status_trait(is_clean_then_mop_mode_supported=False)
    status_trait._rpc_channel = mock_rpc_channel  # type: ignore[assignment]

    with pytest.raises(RoborockUnsupportedFeature):
        await status_trait.set_cleaning_mode(CleaningMode.VAC_THEN_MOP)

    mock_rpc_channel.send_command.assert_not_called()
