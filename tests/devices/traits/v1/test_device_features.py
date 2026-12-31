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


async def test_discover_features_uses_warm_cache_without_rpc(
    device: RoborockDevice,
    discover_features_fixture: None,
    dock_type_code: RoborockDockTypeCode,
    device_cache: DeviceCache,
    mock_rpc_channel: AsyncMock,
) -> None:
    """Warm cache with dock_type and dock_has_am skips status refresh completely."""
    assert device.v1_properties is not None
    cache_data = await device_cache.get()
    assert cache_data.trait_data is not None
    assert "dock_has_am" in cache_data.trait_data

    # Simulate restart while offline: warm cache must complete without issuing any RPC.
    device.v1_properties.device_features.dock_features = RoborockDockFeatures.from_dock_type(
        RoborockDockTypeCode.o0_dock
    )
    mock_rpc_channel.send_command.side_effect = RoborockException("Device offline")

    await device.v1_properties.discover_features()

    mock_rpc_channel.send_command.assert_not_called()
    assert device.v1_properties.device_features.dock_features.dock_type == dock_type_code


async def test_discover_features_legacy_cache_falls_back_when_offline(
    device: RoborockDevice,
    discover_features_fixture: None,
    dock_type_code: RoborockDockTypeCode,
    device_cache: DeviceCache,
    mock_rpc_channel: AsyncMock,
) -> None:
    """Legacy cache without dock_has_am attempts a backfill and falls back when offline."""
    assert device.v1_properties is not None
    cache_data = await device_cache.get()
    cache_data.trait_data = {"dock_type": dock_type_code}
    await device_cache.set(cache_data)

    device.v1_properties.device_features.dock_features = RoborockDockFeatures.from_dock_type(
        RoborockDockTypeCode.o0_dock
    )
    mock_rpc_channel.send_command.side_effect = RoborockException("Device offline")

    await device.v1_properties.discover_features()

    mock_rpc_channel.send_command.assert_awaited_once()
    dock_features = device.v1_properties.device_features.dock_features
    assert dock_features.dock_type == dock_type_code
    assert dock_features.has_am is None
    assert "dock_has_am" not in ((await device_cache.get()).trait_data or {})


@pytest.mark.parametrize("dock_type_code", [RoborockDockTypeCode.shell_3_dock])
async def test_discover_features_backfills_and_reuses_cached_has_am_offline(
    device: RoborockDevice,
    discover_features_fixture: None,
    dock_type_code: RoborockDockTypeCode,
    device_cache: DeviceCache,
    mock_rpc_channel: AsyncMock,
) -> None:
    """Legacy cache backfills AM flag once online, then warm cache reuses it with zero RPCs."""
    assert device.v1_properties is not None
    # Simulate legacy cache missing dock_has_am; online refresh with AM bits caches has_am=True.
    cache_data = await device_cache.get()
    cache_data.trait_data = {"dock_type": dock_type_code}
    await device_cache.set(cache_data)
    mock_rpc_channel.send_command.return_value = {
        **mock_data.STATUS,
        "dock_type": dock_type_code,
        "dss": 2,
    }
    await device.v1_properties.discover_features()
    assert device.v1_properties.device_features.dock_features.has_am is True

    # Simulate restart while offline: warm cache must preserve AM features with zero RPC calls.
    mock_rpc_channel.send_command.reset_mock()
    mock_rpc_channel.send_command.side_effect = RoborockException("Device offline")
    device.v1_properties.status.dss = None
    device.v1_properties.device_features.dock_features = RoborockDockFeatures.from_dock_type(
        RoborockDockTypeCode.o0_dock
    )

    await device.v1_properties.discover_features()

    mock_rpc_channel.send_command.assert_not_called()
    dock_features = device.v1_properties.device_features.dock_features
    assert dock_features.has_am is True
    assert dock_features.is_clean_fluid_auto_delivery_supported is True
