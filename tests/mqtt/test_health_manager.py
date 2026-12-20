"""Tests for the health manager."""

import asyncio
import datetime
import logging
from collections.abc import Generator
from unittest.mock import AsyncMock, Mock, patch

import pytest

from roborock.mqtt.health_manager import (
    DEVICE_RESTART_COOLDOWN,
    MAX_DEVICE_RESTART_COOLDOWN,
    DeviceHealthManager,
    HealthManager,
)

DEVICE_ID = "device-1"
START = datetime.datetime(2023, 1, 1, 12, 0, 0, tzinfo=datetime.UTC)


@pytest.fixture(name="mock_datetime")
def mock_datetime_fixture() -> Generator[Mock, None, None]:
    """Freeze the health manager's clock at START."""
    with patch("roborock.mqtt.health_manager.datetime") as mock_datetime:
        mock_datetime.timedelta = datetime.timedelta
        mock_datetime.UTC = datetime.UTC
        mock_datetime.datetime.now.return_value = START
        yield mock_datetime


async def time_out(device: DeviceHealthManager, times: int = 3) -> None:
    """Report several timeouts in a row for a device."""
    for _ in range(times):
        await device.on_timeout()


async def test_health_manager_restart_called_after_timeouts() -> None:
    """Test that the health manager calls restart after consecutive timeouts."""
    restart = AsyncMock()
    health_manager = DeviceHealthManager(HealthManager(restart=restart), DEVICE_ID)

    await time_out(health_manager, 2)
    restart.assert_not_called()

    await health_manager.on_timeout()
    restart.assert_called_once()


async def test_scattered_timeouts_do_not_restart() -> None:
    """Test that timeouts interleaved with the device's own responses don't restart the session."""
    restart = AsyncMock()
    health_manager = DeviceHealthManager(HealthManager(restart=restart), DEVICE_ID)

    for _ in range(5):
        await time_out(health_manager, 2)
        await health_manager.on_success()

    restart.assert_not_called()


async def test_other_device_success_does_not_hide_failing_device() -> None:
    """Test that one device's timeouts restart the session while another device works."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)
    failing = DeviceHealthManager(health_manager, "failing")
    working = DeviceHealthManager(health_manager, "working")

    for _ in range(2):
        await failing.on_timeout()
        await working.on_success()
    restart.assert_not_called()

    await failing.on_timeout()
    restart.assert_called_once()


async def test_device_needs_timeouts_of_its_own() -> None:
    """Test that timeouts of other devices don't count towards a device's restart."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)
    device = DeviceHealthManager(health_manager, DEVICE_ID)
    other = DeviceHealthManager(health_manager, "other")

    await device.on_timeout()
    await other.on_success()
    await other.on_timeout()
    await other.on_success()
    await device.on_timeout()
    restart.assert_not_called()


async def test_timeouts_across_devices_restart_session() -> None:
    """Test that timeouts spread across devices still count towards the session."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)

    await DeviceHealthManager(health_manager, "device-1").on_timeout()
    await DeviceHealthManager(health_manager, "device-2").on_timeout()
    restart.assert_not_called()

    await DeviceHealthManager(health_manager, "device-3").on_timeout()
    restart.assert_called_once()


async def test_timeouts_before_a_reconnect_do_not_count() -> None:
    """Test that a new connection is not restarted because of the old connection's timeouts."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)
    device = DeviceHealthManager(health_manager, DEVICE_ID)

    await time_out(device, 2)
    health_manager.on_connected()

    await time_out(device, 2)
    restart.assert_not_called()

    await device.on_timeout()
    restart.assert_called_once()


async def test_restart_clears_counters_of_all_devices(mock_datetime: Mock) -> None:
    """Test that every device starts counting again after a session restart."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)
    first = DeviceHealthManager(health_manager, "first")
    second = DeviceHealthManager(health_manager, "second")

    await time_out(second, 2)
    await time_out(first)
    restart.assert_called_once()
    restart.reset_mock()

    # The restart gave "second" a new connection, so its earlier timeouts no longer count.
    mock_datetime.datetime.now.return_value = START + datetime.timedelta(minutes=31)
    await first.on_success()
    await second.on_timeout()
    restart.assert_not_called()


async def test_cooldown(mock_datetime: Mock) -> None:
    """Test that the session is not restarted more often than the restart cooldown."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)
    first = DeviceHealthManager(health_manager, "first")
    second = DeviceHealthManager(health_manager, "second")

    await time_out(first)
    restart.assert_called_once()
    restart.reset_mock()

    mock_datetime.datetime.now.return_value = START + datetime.timedelta(minutes=10)
    await time_out(second)
    restart.assert_not_called()

    mock_datetime.datetime.now.return_value = START + datetime.timedelta(minutes=31)
    await second.on_timeout()
    restart.assert_called_once()


async def test_devices_failing_together_back_off(mock_datetime: Mock) -> None:
    """Test that devices that keep failing together restart the session less and less often."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)
    first = DeviceHealthManager(health_manager, "first")
    second = DeviceHealthManager(health_manager, "second")

    async def time_out_both() -> None:
        for device in (first, second, first):
            await device.on_timeout()

    await time_out_both()
    restart.assert_called_once()
    restart.reset_mock()

    mock_datetime.datetime.now.return_value = START + datetime.timedelta(minutes=31)
    await time_out_both()
    restart.assert_not_called()

    second_restart = START + DEVICE_RESTART_COOLDOWN + datetime.timedelta(minutes=1)
    mock_datetime.datetime.now.return_value = second_restart
    await time_out_both()
    restart.assert_called_once()
    restart.reset_mock()

    # The interval doubled for both devices.
    mock_datetime.datetime.now.return_value = (
        second_restart + 2 * DEVICE_RESTART_COOLDOWN - datetime.timedelta(minutes=1)
    )
    await time_out_both()
    restart.assert_not_called()

    mock_datetime.datetime.now.return_value = second_restart + 2 * DEVICE_RESTART_COOLDOWN
    await time_out_both()
    restart.assert_called_once()


async def test_single_failing_device_cooldown_grows(mock_datetime: Mock) -> None:
    """Test that a device that stays unreachable restarts a working session less and less often."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)
    failing = DeviceHealthManager(health_manager, "failing")
    working = DeviceHealthManager(health_manager, "working")

    async def time_out_while_session_works() -> None:
        for _ in range(3):
            await working.on_success()
            await failing.on_timeout()

    now = START
    await time_out_while_session_works()
    restart.assert_called_once()

    # After the first restart the interval doubles from an hour up to the maximum.
    for cooldown in (
        DEVICE_RESTART_COOLDOWN,
        2 * DEVICE_RESTART_COOLDOWN,
        4 * DEVICE_RESTART_COOLDOWN,
        MAX_DEVICE_RESTART_COOLDOWN,
        MAX_DEVICE_RESTART_COOLDOWN,
    ):
        restart.reset_mock()
        mock_datetime.datetime.now.return_value = now + cooldown - datetime.timedelta(minutes=1)
        await time_out_while_session_works()
        restart.assert_not_called()

        now += cooldown
        mock_datetime.datetime.now.return_value = now
        await time_out_while_session_works()
        restart.assert_called_once()


async def test_response_resets_device_cooldown(mock_datetime: Mock) -> None:
    """Test that a device answering for an hour without timeouts starts over at the shortest cooldown."""
    restart = AsyncMock()
    device = DeviceHealthManager(HealthManager(restart=restart), DEVICE_ID)

    # An offline device backs off to a 4-hour cooldown.
    now = START
    for cooldown in (DEVICE_RESTART_COOLDOWN, 2 * DEVICE_RESTART_COOLDOWN):
        await time_out(device)
        restart.assert_called_once()
        restart.reset_mock()
        now += cooldown
        mock_datetime.datetime.now.return_value = now
    await time_out(device)
    restart.assert_called_once()
    restart.reset_mock()

    # Once back, one clean hour is enough, even though the cooldown is longer.
    now += DEVICE_RESTART_COOLDOWN
    mock_datetime.datetime.now.return_value = now
    await device.on_success()
    await time_out(device)
    restart.assert_called_once()
    restart.reset_mock()

    # The interval is an hour again rather than doubled.
    mock_datetime.datetime.now.return_value = now + DEVICE_RESTART_COOLDOWN
    await time_out(device)
    restart.assert_called_once()


async def test_partly_answering_device_keeps_its_cooldown(mock_datetime: Mock) -> None:
    """Test that a device answering only some requests keeps backing off instead of restarting every 30 minutes."""
    restart = AsyncMock()
    device = DeviceHealthManager(HealthManager(restart=restart), DEVICE_ID)

    await time_out(device)
    restart.assert_called_once()
    restart.reset_mock()

    mock_datetime.datetime.now.return_value = START + datetime.timedelta(minutes=31)
    await device.on_success()
    await time_out(device)
    restart.assert_not_called()

    # Once the cooldown is over the device restarts the session again, and its cooldown doubles.
    now = START + DEVICE_RESTART_COOLDOWN
    mock_datetime.datetime.now.return_value = now
    await device.on_success()
    await time_out(device)
    restart.assert_called_once()
    restart.reset_mock()

    mock_datetime.datetime.now.return_value = now + datetime.timedelta(minutes=30)
    await device.on_timeout()
    mock_datetime.datetime.now.return_value = now + DEVICE_RESTART_COOLDOWN
    await device.on_success()
    await time_out(device)
    restart.assert_not_called()


async def test_device_in_cooldown_does_not_count_towards_session(mock_datetime: Mock) -> None:
    """Test that an offline device in its cooldown and a stray timeout elsewhere don't restart the session."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)
    offline = DeviceHealthManager(health_manager, "offline")
    flaky = DeviceHealthManager(health_manager, "flaky")

    await time_out(offline)
    restart.assert_called_once()
    restart.reset_mock()

    mock_datetime.datetime.now.return_value = START + datetime.timedelta(minutes=31)
    await time_out(offline, 2)
    await flaky.on_timeout()
    restart.assert_not_called()


async def test_timeouts_from_several_devices_bypass_device_cooldown(mock_datetime: Mock) -> None:
    """Test that a session failing for other devices restarts during one device's cooldown."""
    restart = AsyncMock()
    health_manager = HealthManager(restart=restart)
    offline = DeviceHealthManager(health_manager, "offline")
    first = DeviceHealthManager(health_manager, "first")
    second = DeviceHealthManager(health_manager, "second")

    await time_out(offline)
    restart.assert_called_once()
    restart.reset_mock()

    mock_datetime.datetime.now.return_value = START + datetime.timedelta(minutes=31)
    for device in (first, offline, second):
        await device.on_timeout()
    restart.assert_not_called()

    await first.on_timeout()
    restart.assert_called_once()


async def test_no_restart_while_session_reconnects() -> None:
    """Test that timeouts while the session is already reconnecting don't restart it."""
    restart = AsyncMock()
    connected = False
    device = DeviceHealthManager(HealthManager(restart=restart, is_connected=lambda: connected), DEVICE_ID)

    await time_out(device)
    restart.assert_not_called()

    connected = True
    await device.on_timeout()
    restart.assert_called_once()


async def test_concurrent_timeouts_restart_once() -> None:
    """Test that timeouts arriving while the session is restarting don't restart it again."""
    restarted = asyncio.Event()
    calls = 0

    async def slow_restart() -> None:
        nonlocal calls
        calls += 1
        await restarted.wait()

    device = DeviceHealthManager(HealthManager(restart=slow_restart), DEVICE_ID)

    await time_out(device, 2)
    pending = [asyncio.create_task(device.on_timeout()) for _ in range(5)]
    await asyncio.sleep(0)
    restarted.set()
    await asyncio.gather(*pending)

    assert calls == 1


async def test_restart_is_logged(caplog: pytest.LogCaptureFixture, mock_datetime: Mock) -> None:
    """Test that a restart caused by one device is logged with its pacing."""
    caplog.set_level(logging.INFO, logger="roborock.mqtt.health_manager")
    device = DeviceHealthManager(HealthManager(restart=AsyncMock()), DEVICE_ID)

    await time_out(device)

    assert [record.getMessage() for record in caplog.records] == [
        "Restarting MQTT session: device ******ice-1 timed out 3 times in a row; "
        "it may restart the session again in 1:00:00 if it keeps failing (last restart: never)"
    ]
