"""Tests for the DeviceFeaturesTrait related functionality."""

from unittest.mock import AsyncMock

import pytest
from syrupy import SnapshotAssertion

from roborock.data import HomeDataDevice, RoborockDockTypeCode
from roborock.data.v1.v1_containers import ConsumableField, StatusField
from roborock.device_features import RoborockDockFeatures
from roborock.devices.cache import DeviceCache
from roborock.devices.device import RoborockDevice
from roborock.devices.traits.v1.consumeable import ConsumableTrait
from roborock.devices.traits.v1.status import StatusTrait
from roborock.exceptions import RoborockException, RoborockParsingException
from tests import mock_data

V1_DEVICES = {
    k: HomeDataDevice.from_dict(device) for k, device in mock_data.DEVICES.items() if device.get("pv") == "1.0"
}


@pytest.mark.parametrize(
    ("device_info"),
    V1_DEVICES.values(),
    ids=list(V1_DEVICES.keys()),
)
async def test_is_attribute_supported(
    device_info: HomeDataDevice,
    device: RoborockDevice,
    discover_features_fixture: None,
    snapshot: SnapshotAssertion,
) -> None:
    """Test if a field is supported."""
    assert device.v1_properties is not None
    assert device.v1_properties.device_features is not None
    device_features_trait = device.v1_properties.device_features

    is_v1_supported = {
        field.value: device_features_trait.is_field_supported(StatusTrait, field) for field in StatusField
    }
    assert is_v1_supported == snapshot


@pytest.mark.parametrize(
    ("device_info"),
    V1_DEVICES.values(),
    ids=list(V1_DEVICES.keys()),
)
async def test_is_consumable_field_supported(
    device_info: HomeDataDevice,
    device: RoborockDevice,
    discover_features_fixture: None,
    snapshot: SnapshotAssertion,
) -> None:
    """Test if a field is supported."""
    assert device.v1_properties is not None
    assert device.v1_properties.device_features is not None
    device_features_trait = device.v1_properties.device_features

    is_v1_supported = {
        field.value: device_features_trait.is_field_supported(ConsumableTrait, field) for field in ConsumableField
    }
    assert is_v1_supported == snapshot


@pytest.mark.parametrize(
    ("dock_type_code", "field", "expected"),
    [
        (RoborockDockTypeCode.shell_4r_dock, ConsumableField.STRAINER_WORK_TIME, False),
        (RoborockDockTypeCode.shell_4s_dock, ConsumableField.STRAINER_WORK_TIME, True),
        (RoborockDockTypeCode.o4_dock, ConsumableField.STRAINER_WORK_TIME, True),
        (RoborockDockTypeCode.o1_dock, ConsumableField.STRAINER_WORK_TIME, False),
        (RoborockDockTypeCode.o4_dock, ConsumableField.CLEANING_BRUSH_WORK_TIME, True),
        (RoborockDockTypeCode.shell_4r_dock, ConsumableField.CLEANING_BRUSH_WORK_TIME, False),
    ],
)
async def test_is_dock_consumable_field_supported(
    device: RoborockDevice,
    discover_features_fixture: None,
    dock_type_code: RoborockDockTypeCode,
    field: ConsumableField,
    expected: bool,
) -> None:
    """Test dock consumable support follows the dock type."""
    assert device.v1_properties is not None
    assert device.v1_properties.device_features.is_field_supported(ConsumableTrait, field) is expected


@pytest.mark.parametrize("payload", [[], ["ok"]], ids=["empty", "non-dict"])
async def test_refresh_unexpected_list_keeps_state(
    device: RoborockDevice,
    device_cache: DeviceCache,
    mock_rpc_channel: AsyncMock,
    payload: list,
) -> None:
    """An empty or non-dict init status reply raises a parsing error and keeps the previous features."""
    assert device.v1_properties is not None
    device_features_trait = device.v1_properties.device_features
    previous = device_features_trait.as_dict()
    # Force a device read instead of the cached features from discovery.
    cache_data = await device_cache.get()
    cache_data.device_features = None
    await device_cache.set(cache_data)
    mock_rpc_channel.send_command.return_value = payload

    with pytest.raises(
        RoborockParsingException,
        match=r"Failed to parse APP_GET_INIT_STATUS response for DeviceFeaturesTrait.*ValueError.*",
    ):
        await device_features_trait.refresh()

    assert device_features_trait.as_dict() == previous


async def test_discover_features_uses_cached_dock_type_when_offline(
    device: RoborockDevice,
    discover_features_fixture: None,
    dock_type_code: RoborockDockTypeCode,
    mock_rpc_channel: AsyncMock,
) -> None:
    """Feature discovery succeeds offline when device_features and dock_type are cached."""
    assert device.v1_properties is not None
    # Simulate restart with cached features/dock_type while device is offline.
    device.v1_properties.status.dss = None
    device.v1_properties.device_features.dock_features = RoborockDockFeatures.from_dock_type(
        RoborockDockTypeCode.o0_dock
    )
    mock_rpc_channel.send_command.side_effect = RoborockException("Device offline")

    await device.v1_properties.discover_features()
    assert device.v1_properties.device_features.dock_features.dock_type == dock_type_code


@pytest.mark.parametrize("dock_type_code", [RoborockDockTypeCode.shell_3_dock])
async def test_discover_features_preserves_cached_has_am_when_offline(
    device: RoborockDevice,
    discover_features_fixture: None,
    dock_type_code: RoborockDockTypeCode,
    mock_rpc_channel: AsyncMock,
) -> None:
    """Offline feature discovery preserves cached AM dock features."""
    assert device.v1_properties is not None
    # Online status refresh with AM bits set (dss & 3 == 2) caches has_am=True.
    device.v1_properties.status.dss = None
    mock_rpc_channel.send_command.return_value = {
        **mock_data.STATUS,
        "dock_type": dock_type_code,
        "dss": 2,
    }
    await device.v1_properties.discover_features()

    # Simulate restart while offline: status cannot be refreshed, cached has_am must still apply.
    device.v1_properties.status.dss = None
    device.v1_properties.device_features.dock_features = RoborockDockFeatures.from_dock_type(
        RoborockDockTypeCode.o0_dock
    )
    mock_rpc_channel.send_command.side_effect = RoborockException("Device offline")

    await device.v1_properties.discover_features()
    dock_features = device.v1_properties.device_features.dock_features
    assert dock_features.has_am is True
    assert dock_features.is_clean_fluid_auto_delivery_supported is True
