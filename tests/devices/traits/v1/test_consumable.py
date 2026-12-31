"""Tests for the ConsumableTrait class."""

from unittest.mock import AsyncMock, Mock, call

import pytest

from roborock.const import FILTER_REPLACE_TIME, MAIN_BRUSH_REPLACE_TIME, SIDE_BRUSH_REPLACE_TIME
from roborock.devices.device import RoborockDevice
from roborock.devices.traits.v1.consumeable import ConsumableAttribute, ConsumableTrait
from roborock.roborock_message import RoborockDataProtocol
from roborock.roborock_typing import RoborockCommand

CONSUMABLE_DATA = [
    {
        "main_brush_work_time": 879348,
        "side_brush_work_time": 707618,
        "filter_work_time": 738722,
        "filter_element_work_time": 0,
        "sensor_dirty_time": 455517,
    }
]

SAROS_Z70_CONSUMABLE_DATA = [
    {
        "main_brush_work_time": 717768,
        "side_brush_work_time": 258513,
        "filter_work_time": 138327,
        "filter_element_work_time": 0,
        "sensor_dirty_time": 0,
    }
]


@pytest.fixture
def consumable_trait(device: RoborockDevice) -> ConsumableTrait:
    """Create a ConsumableTrait instance with mocked dependencies."""
    assert device.v1_properties
    return device.v1_properties.consumables


async def test_get_consumable_data_success(consumable_trait: ConsumableTrait, mock_rpc_channel: AsyncMock) -> None:
    """Test successfully getting consumable data."""
    # Setup mock to return the sample consumable data
    mock_rpc_channel.send_command.return_value = CONSUMABLE_DATA

    # Call the method
    await consumable_trait.refresh()
    # Verify the result
    assert consumable_trait.main_brush_work_time == 879348
    assert consumable_trait.side_brush_work_time == 707618
    assert consumable_trait.filter_work_time == 738722
    assert consumable_trait.filter_element_work_time == 0
    assert consumable_trait.sensor_dirty_time == 455517

    # Verify the RPC call was made correctly
    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.GET_CONSUMABLE)


@pytest.mark.parametrize(
    ("consumable", "reset_param"),
    [
        (ConsumableAttribute.MAIN_BRUSH_WORK_TIME, "main_brush_work_time"),
        (ConsumableAttribute.SIDE_BRUSH_WORK_TIME, "side_brush_work_time"),
        (ConsumableAttribute.FILTER_WORK_TIME, "filter_work_time"),
        (ConsumableAttribute.SENSOR_DIRTY_TIME, "sensor_dirty_time"),
        (ConsumableAttribute.STRAINER_WORK_TIME, "strainer_work_times"),
        (ConsumableAttribute.CLEANING_BRUSH_WORK_TIME, "cleaning_brush_work_times"),
    ],
)
async def test_reset_consumable_data(
    consumable_trait: ConsumableTrait,
    mock_rpc_channel: AsyncMock,
    consumable: ConsumableAttribute,
    reset_param: str,
) -> None:
    """Test successfully resetting consumable data."""
    mock_rpc_channel.send_command.side_effect = [
        {},  # Response for RESET_CONSUMABLE
        # Response for GET_CONSUMABLE after reset
        {
            "main_brush_work_time": 5555,
            "side_brush_work_time": 6666,
            "filter_work_time": 7777,
            "filter_element_work_time": 8888,
            "sensor_dirty_time": 9999,
        },
    ]

    # Call the method
    await consumable_trait.reset_consumable(consumable)

    # Verify the RPC call was made correctly with expected parameters
    assert mock_rpc_channel.send_command.mock_calls == [
        call(RoborockCommand.RESET_CONSUMABLE, params=[reset_param]),
        call(RoborockCommand.GET_CONSUMABLE),
    ]
    # Verify the consumable data was refreshed correctly
    assert consumable_trait.main_brush_work_time == 5555
    assert consumable_trait.side_brush_work_time == 6666
    assert consumable_trait.filter_work_time == 7777
    assert consumable_trait.filter_element_work_time == 8888
    assert consumable_trait.sensor_dirty_time == 9999


async def test_update_from_dps_preserves_polled_work_time_for_matching_life_percent(
    consumable_trait: ConsumableTrait,
    mock_rpc_channel: AsyncMock,
) -> None:
    """Matching DPS 125-127 remaining-life pushes keep exact polled work times."""
    mock_rpc_channel.send_command.return_value = SAROS_Z70_CONSUMABLE_DATA
    await consumable_trait.refresh()

    listener = Mock()
    consumable_trait.add_update_listener(listener)

    consumable_trait.update_from_dps(
        {
            RoborockDataProtocol.STATE: 5,
            RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: 34,
            RoborockDataProtocol.SIDE_BRUSH_WORK_TIME: 65,
            RoborockDataProtocol.FILTER_WORK_TIME: 75,
        }
    )

    assert consumable_trait.main_brush_work_time == 717768
    assert consumable_trait.main_brush_time_left == 362232
    assert consumable_trait.side_brush_work_time == 258513
    assert consumable_trait.side_brush_time_left == 461487
    assert consumable_trait.filter_work_time == 138327
    assert consumable_trait.filter_time_left == 401673
    listener.assert_not_called()


def test_update_from_dps_standalone_trait_preserves_remaining_time() -> None:
    """Offline ConsumableTrait preserves work time when pushed life percentage matches."""
    consumables = ConsumableTrait()
    consumables.main_brush_work_time = 717768
    assert consumables.main_brush_time_left == 362232

    consumables.update_from_dps({RoborockDataProtocol(125): 34})

    assert consumables.main_brush_work_time == 717768
    assert consumables.main_brush_time_left == 362232


@pytest.mark.parametrize(
    ("protocol", "work_time_attr", "time_left_attr", "life_percent", "expected_work_time", "expected_time_left"),
    [
        (
            RoborockDataProtocol.MAIN_BRUSH_WORK_TIME,
            "main_brush_work_time",
            "main_brush_time_left",
            34,
            712800,
            367200,
        ),
        (
            RoborockDataProtocol.MAIN_BRUSH_WORK_TIME,
            "main_brush_work_time",
            "main_brush_time_left",
            100,
            0,
            MAIN_BRUSH_REPLACE_TIME,
        ),
        (
            RoborockDataProtocol.MAIN_BRUSH_WORK_TIME,
            "main_brush_work_time",
            "main_brush_time_left",
            0,
            MAIN_BRUSH_REPLACE_TIME,
            0,
        ),
        (
            RoborockDataProtocol.SIDE_BRUSH_WORK_TIME,
            "side_brush_work_time",
            "side_brush_time_left",
            65,
            252000,
            468000,
        ),
        (
            RoborockDataProtocol.FILTER_WORK_TIME,
            "filter_work_time",
            "filter_time_left",
            75,
            135000,
            405000,
        ),
    ],
)
def test_update_from_dps_converts_life_percent_when_unset(
    consumable_trait: ConsumableTrait,
    protocol: RoborockDataProtocol,
    work_time_attr: str,
    time_left_attr: str,
    life_percent: int,
    expected_work_time: int,
    expected_time_left: int,
) -> None:
    """When work time has not been polled yet, DPS 125-127 life percentages convert to elapsed seconds."""
    listener = Mock()
    consumable_trait.add_update_listener(listener)

    consumable_trait.update_from_dps({protocol: life_percent})

    assert getattr(consumable_trait, work_time_attr) == expected_work_time
    assert getattr(consumable_trait, time_left_attr) == expected_time_left
    listener.assert_called_once()

    # Repeating the same percentage push is idempotent.
    consumable_trait.update_from_dps({protocol: life_percent})
    listener.assert_called_once()


@pytest.mark.parametrize(
    ("protocol", "work_time_attr", "time_left_attr", "initial_work_time", "pushed_life", "expected_work_time"),
    [
        (
            RoborockDataProtocol.MAIN_BRUSH_WORK_TIME,
            "main_brush_work_time",
            "main_brush_time_left",
            717768,
            33,
            723600,
        ),
        (
            RoborockDataProtocol.SIDE_BRUSH_WORK_TIME,
            "side_brush_work_time",
            "side_brush_time_left",
            258513,
            64,
            259200,
        ),
        (
            RoborockDataProtocol.FILTER_WORK_TIME,
            "filter_work_time",
            "filter_time_left",
            138327,
            74,
            140400,
        ),
        (
            RoborockDataProtocol.MAIN_BRUSH_WORK_TIME,
            "main_brush_work_time",
            "main_brush_time_left",
            1075000,
            0,
            MAIN_BRUSH_REPLACE_TIME,
        ),
    ],
)
def test_update_from_dps_updates_when_life_percent_drops(
    consumable_trait: ConsumableTrait,
    protocol: RoborockDataProtocol,
    work_time_attr: str,
    time_left_attr: str,
    initial_work_time: int,
    pushed_life: int,
    expected_work_time: int,
) -> None:
    """A push crossing into a lower life percentage advances work time and notifies listeners."""
    setattr(consumable_trait, work_time_attr, initial_work_time)
    listener = Mock()
    consumable_trait.add_update_listener(listener)

    consumable_trait.update_from_dps({protocol: pushed_life})

    assert getattr(consumable_trait, work_time_attr) == expected_work_time
    assert getattr(consumable_trait, time_left_attr) >= 0
    listener.assert_called_once()


async def test_update_from_dps_ignores_stale_higher_life_below_full_reset(
    consumable_trait: ConsumableTrait,
    mock_rpc_channel: AsyncMock,
) -> None:
    """A delayed MQTT push below 100% cannot roll back a newer polled work time."""
    mock_rpc_channel.send_command.return_value = [{"main_brush_work_time": 723600}]
    await consumable_trait.refresh()
    assert consumable_trait.main_brush_work_time == 723600

    listener = Mock()
    consumable_trait.add_update_listener(listener)

    # Stale 34% push arrives after a local poll already reported 33% (723,600 s).
    consumable_trait.update_from_dps({RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: 34})
    assert consumable_trait.main_brush_work_time == 723600
    assert consumable_trait.main_brush_time_left == MAIN_BRUSH_REPLACE_TIME - 723600
    listener.assert_not_called()

    # Further wear to 32% advances work time, and 100% still applies an external reset.
    consumable_trait.update_from_dps({RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: 32})
    assert consumable_trait.main_brush_work_time == 734400
    listener.assert_called_once()

    consumable_trait.update_from_dps({RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: 100})
    assert consumable_trait.main_brush_work_time == 0
    assert consumable_trait.main_brush_time_left == MAIN_BRUSH_REPLACE_TIME
    assert listener.call_count == 2


async def test_update_from_dps_applies_external_reset_and_keeps_small_polled_work_time(
    consumable_trait: ConsumableTrait,
    mock_rpc_channel: AsyncMock,
) -> None:
    """A 100% push resets worn consumables, while polled seconds under 1% wear stay intact."""
    mock_rpc_channel.send_command.return_value = SAROS_Z70_CONSUMABLE_DATA
    await consumable_trait.refresh()

    listener = Mock()
    consumable_trait.add_update_listener(listener)

    # Resetting only the main brush externally pushes 100% for DPS 125.
    consumable_trait.update_from_dps(
        {
            RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: 100,
            RoborockDataProtocol.SIDE_BRUSH_WORK_TIME: 65,
            RoborockDataProtocol.FILTER_WORK_TIME: 75,
        }
    )

    assert consumable_trait.main_brush_work_time == 0
    assert consumable_trait.main_brush_time_left == MAIN_BRUSH_REPLACE_TIME
    assert consumable_trait.side_brush_work_time == 258513
    assert consumable_trait.filter_work_time == 138327
    listener.assert_called_once()

    # A full read after 34 seconds of actual runtime keeps exact seconds even after a 100% push.
    listener.reset_mock()
    mock_rpc_channel.send_command.return_value = [{"main_brush_work_time": 34}]
    await consumable_trait.refresh()
    assert consumable_trait.main_brush_work_time == 34

    consumable_trait.update_from_dps({RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: 100})
    assert consumable_trait.main_brush_work_time == 34
    listener.assert_not_called()


async def test_reset_consumable_followed_by_full_life_push_keeps_zero(
    consumable_trait: ConsumableTrait,
    mock_rpc_channel: AsyncMock,
) -> None:
    """Resetting via RPC followed by a 100% life push keeps work time at zero."""
    consumable_trait.main_brush_work_time = 717768
    mock_rpc_channel.send_command.side_effect = [
        {},
        [{"main_brush_work_time": 0}],
    ]

    await consumable_trait.reset_consumable(ConsumableAttribute.MAIN_BRUSH_WORK_TIME)
    assert consumable_trait.main_brush_work_time == 0
    assert consumable_trait.main_brush_time_left == MAIN_BRUSH_REPLACE_TIME

    listener = Mock()
    consumable_trait.add_update_listener(listener)
    consumable_trait.update_from_dps({RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: 100})

    assert consumable_trait.main_brush_work_time == 0
    listener.assert_not_called()


async def test_update_from_dps_preserves_overdue_consumable_and_allows_reset(
    consumable_trait: ConsumableTrait,
    mock_rpc_channel: AsyncMock,
) -> None:
    """An overdue consumable keeps its negative remaining time on 0% pushes and resets on 100%."""
    mock_rpc_channel.send_command.return_value = CONSUMABLE_DATA
    await consumable_trait.refresh()
    assert consumable_trait.filter_work_time == 738722
    assert consumable_trait.filter_time_left == FILTER_REPLACE_TIME - 738722

    listener = Mock()
    consumable_trait.add_update_listener(listener)

    consumable_trait.update_from_dps({RoborockDataProtocol.FILTER_WORK_TIME: 0})
    assert consumable_trait.filter_work_time == 738722
    assert consumable_trait.filter_time_left == FILTER_REPLACE_TIME - 738722
    listener.assert_not_called()

    consumable_trait.update_from_dps({RoborockDataProtocol.FILTER_WORK_TIME: 100})
    assert consumable_trait.filter_work_time == 0
    assert consumable_trait.filter_time_left == FILTER_REPLACE_TIME
    listener.assert_called_once()


def test_update_from_dps_accepts_numeric_string_life_percent(consumable_trait: ConsumableTrait) -> None:
    """Stringified integer life percentages are converted like integers."""
    consumable_trait.update_from_dps({RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: "34"})
    assert consumable_trait.main_brush_work_time == 712800

    consumable_trait.update_from_dps({RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: "100"})
    assert consumable_trait.main_brush_work_time == 0


@pytest.mark.parametrize(
    "invalid_value",
    [-1, 101, 4294965348, "abc", "", True, False, 1.5, None, [34], {"life": 34}],
)
def test_update_from_dps_ignores_invalid_life_values(
    consumable_trait: ConsumableTrait,
    invalid_value: object,
) -> None:
    """Out-of-range or malformed life values are dropped without affecting valid sibling updates."""
    consumable_trait.main_brush_work_time = 717768
    consumable_trait.side_brush_work_time = 258513
    listener = Mock()
    consumable_trait.add_update_listener(listener)

    consumable_trait.update_from_dps({RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: invalid_value})
    assert consumable_trait.main_brush_work_time == 717768
    listener.assert_not_called()

    consumable_trait.update_from_dps(
        {
            RoborockDataProtocol.MAIN_BRUSH_WORK_TIME: invalid_value,
            RoborockDataProtocol.SIDE_BRUSH_WORK_TIME: 100,
        }
    )
    assert consumable_trait.main_brush_work_time == 717768
    assert consumable_trait.side_brush_work_time == 0
    assert consumable_trait.side_brush_time_left == SIDE_BRUSH_REPLACE_TIME
    listener.assert_called_once()


def test_update_from_dps_ignores_unrelated_protocols(consumable_trait: ConsumableTrait) -> None:
    """Non-consumable DPS updates do not modify consumables or notify listeners."""
    consumable_trait.main_brush_work_time = 717768
    listener = Mock()
    consumable_trait.add_update_listener(listener)

    consumable_trait.update_from_dps(
        {
            RoborockDataProtocol.STATE: 5,
            RoborockDataProtocol.BATTERY: 80,
            RoborockDataProtocol.TASK_COMPLETE: 1,
        }
    )

    assert consumable_trait.main_brush_work_time == 717768
    listener.assert_not_called()
