import asyncio
from base64 import b64decode
from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest

from roborock.data.b01_q10.b01_q10_code_mappings import (
    B01_Q10_DP,
    Q10CleanCount,
    Q10RoomCleanType,
    Q10RoomFanLevel,
    YXCleanLine,
    YXCleanType,
    YXDeviceCleanTask,
    YXDeviceState,
    YXFanLevel,
    YXWaterLevel,
)
from roborock.data.b01_q10.b01_q10_containers import Q10RoborockPoint, Q10RoomCleanSettings
from roborock.devices.traits.b01.q10 import Q10PropertiesApi
from roborock.devices.traits.b01.q10 import vacuum as vacuum_module
from roborock.devices.traits.b01.q10.vacuum import VacuumTrait
from roborock.exceptions import RoborockException
from roborock.map.b01_q10_map_parser import Q10Point, Q10TracePacket

from .conftest import FakeB01Q10Channel


@pytest.fixture(name="vacuum")
def vacuum_fixture(q10_api: Q10PropertiesApi) -> VacuumTrait:
    return q10_api.vacuum


@pytest.mark.parametrize(
    ("command_fn", "expected_payload"),
    [
        # Payloads verified live against ss07 hardware.
        (lambda x: x.start_clean(), {"201": 1}),
        (lambda x: x.clean_segments([9]), {"201": {"cmd": 2, "clean_paramters": [9]}}),
        (lambda x: x.clean_segments([1, 2]), {"201": {"cmd": 2, "clean_paramters": [1, 2]}}),
        (lambda x: x.spot_clean(), {"201": 5}),
        (lambda x: x.pause_clean(), {"204": 0}),
        (lambda x: x.resume_clean(), {"205": 0}),
        (lambda x: x.stop_clean(), {"206": 0}),
        (lambda x: x.return_to_dock(), {"202": 5}),
        (lambda x: x.empty_dustbin(), {"203": 2}),
        (lambda x: x.set_clean_mode(YXCleanType.VAC_AND_MOP), {"137": 1}),
        (lambda x: x.set_clean_mode(YXCleanType.VAC_THEN_MOP), {"137": 6}),
        (lambda x: x.set_fan_level(YXFanLevel.BALANCED), {"123": 2}),
    ],
)
async def test_vacuum_commands(
    vacuum: VacuumTrait,
    fake_channel: FakeB01Q10Channel,
    command_fn: Callable[[VacuumTrait], Awaitable[None]],
    expected_payload: dict[str, Any],
) -> None:
    """Test sending a vacuum start command."""
    await command_fn(vacuum)

    assert len(fake_channel.published_commands) == 1
    command, params = fake_channel.published_commands[0]

    dp_code = int(list(expected_payload.keys())[0])
    expected_params = list(expected_payload.values())[0]

    assert command.code == dp_code
    assert params == expected_params


async def test_clean_zone(
    vacuum: VacuumTrait,
    fake_channel: FakeB01Q10Channel,
) -> None:
    """Test the source-verified Q10 zone payload."""
    await vacuum.clean_zone(
        Q10RoborockPoint(25550, 25600),
        Q10RoborockPoint(25650, 25700),
        clean_count=2,
    )

    command, params = fake_channel.published_commands[0]
    assert command.code == 201
    assert params["cmd"] == 3
    assert b64decode(params["clean_paramters"]) == bytes(
        (
            1,
            2,
            1,
            4,
            0,
            10,
            0,
            20,
            0,
            30,
            0,
            20,
            0,
            30,
            0,
            40,
            0,
            10,
            0,
            40,
            0,
            *([0] * 19),
        )
    )


@pytest.mark.parametrize("clean_count", [0, 4])
async def test_clean_zone_rejects_invalid_clean_count(
    vacuum: VacuumTrait,
    clean_count: int,
) -> None:
    """Test that the device clean-count range is validated."""
    with pytest.raises(ValueError, match="clean_count must be between 1 and 3"):
        await vacuum.clean_zone(
            Q10RoborockPoint(25550, 25600),
            Q10RoborockPoint(25650, 25700),
            clean_count=clean_count,
        )


async def test_goto_position_pauses_owned_zone_at_target(
    q10_api: Q10PropertiesApi,
    fake_channel: FakeB01Q10Channel,
) -> None:
    """A goto pauses after its own trace session reaches the target."""
    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(0, 0)], sequence=1))
    q10_api.status.clean_task_type = YXDeviceCleanTask.DIVIDE_AREAS
    q10_api.status.status = YXDeviceState.CLEANING

    await q10_api.vacuum.goto_position(Q10RoborockPoint(29900, 28650))
    assert q10_api.vacuum._goto_action is not None

    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(1760, 1260)], sequence=2))
    command_task = q10_api.vacuum._goto_command_task
    assert command_task is not None
    await command_task

    assert [command for command, _ in fake_channel.published_commands] == [
        B01_Q10_DP.START_CLEAN,
        B01_Q10_DP.PAUSE,
    ]


async def test_goto_position_does_not_pause_replacement_session(
    q10_api: Q10PropertiesApi,
    fake_channel: FakeB01Q10Channel,
) -> None:
    """A newer trace session is not controlled by an older goto monitor."""
    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(0, 0)], sequence=1))
    q10_api.status.clean_task_type = YXDeviceCleanTask.DIVIDE_AREAS
    q10_api.status.status = YXDeviceState.CLEANING

    await q10_api.vacuum.goto_position(Q10RoborockPoint(29900, 28650))
    assert q10_api.vacuum._goto_action is not None

    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(100, 100)], sequence=2))
    await asyncio.sleep(0)
    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(1760, 1260)], sequence=3))
    await asyncio.sleep(0)

    assert [command for command, _ in fake_channel.published_commands] == [B01_Q10_DP.START_CLEAN]
    assert q10_api.vacuum._goto_action is None


async def test_goto_position_retries_pause(
    q10_api: Q10PropertiesApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A transient pause failure is retried while the goto is still owned."""
    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(0, 0)], sequence=1))
    q10_api.status.clean_task_type = YXDeviceCleanTask.DIVIDE_AREAS
    q10_api.status.status = YXDeviceState.CLEANING
    send = AsyncMock(side_effect=[None, RoborockException("pause failed"), None])
    monkeypatch.setattr(q10_api.vacuum._command, "send", send)
    monkeypatch.setattr(vacuum_module, "_GOTO_RETRY_INTERVAL", 0)

    await q10_api.vacuum.goto_position(Q10RoborockPoint(29900, 28650))
    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(1760, 1260)], sequence=2))
    async with asyncio.timeout(1):
        while send.await_count < 3:
            await asyncio.sleep(0)

    assert [call.kwargs["command"] for call in send.await_args_list] == [
        B01_Q10_DP.START_CLEAN,
        B01_Q10_DP.PAUSE,
        B01_Q10_DP.PAUSE,
    ]


async def test_goto_position_stops_owned_zone_after_timeout(
    q10_api: Q10PropertiesApi,
    fake_channel: FakeB01Q10Channel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The safety timeout stops only the zone session owned by the goto."""
    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(0, 0)], sequence=1))
    q10_api.status.clean_task_type = YXDeviceCleanTask.DIVIDE_AREAS
    q10_api.status.status = YXDeviceState.CLEANING
    monkeypatch.setattr(vacuum_module, "_GOTO_TIMEOUT", 0.01)
    monkeypatch.setattr(vacuum_module, "_GOTO_RETRY_INTERVAL", 0)

    await q10_api.vacuum.goto_position(Q10RoborockPoint(29900, 28650))
    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(100, 100)], sequence=2))
    async with asyncio.timeout(1):
        while len(fake_channel.published_commands) < 2:
            await asyncio.sleep(0)

    assert [command for command, _ in fake_channel.published_commands] == [
        B01_Q10_DP.START_CLEAN,
        B01_Q10_DP.STOP,
    ]


async def test_goto_position_at_current_position_pauses_owned_zone(
    q10_api: Q10PropertiesApi,
    fake_channel: FakeB01Q10Channel,
) -> None:
    """An early return pauses an active goto zone instead of orphaning it."""
    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(0, 0)], sequence=1))
    q10_api.status.clean_task_type = YXDeviceCleanTask.DIVIDE_AREAS
    q10_api.status.status = YXDeviceState.CLEANING
    await q10_api.vacuum.goto_position(Q10RoborockPoint(29900, 28650))
    timeout_task = q10_api.vacuum._goto_timeout_task
    assert timeout_task is not None

    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(100, 100)], sequence=2))
    await asyncio.sleep(0)
    await q10_api.vacuum.goto_position(Q10RoborockPoint(25750, 25750))
    await asyncio.sleep(0)

    assert q10_api.vacuum._goto_action is None
    assert timeout_task.done()
    assert [command for command, _ in fake_channel.published_commands] == [
        B01_Q10_DP.START_CLEAN,
        B01_Q10_DP.PAUSE,
    ]


@pytest.mark.parametrize(
    ("method", "value", "command", "payload"),
    [
        ("set_water_level", YXWaterLevel.HIGH, B01_Q10_DP.WATER_LEVEL, 3),
        ("set_clean_count", Q10CleanCount.THREE_TIMES, B01_Q10_DP.CLEAN_COUNT, 3),
        ("set_clean_line", YXCleanLine.FINE, B01_Q10_DP.COMMON, {"78": 2}),
    ],
)
async def test_advanced_cleaning_controls(q10_api, fake_channel, method, value, command, payload) -> None:
    await getattr(q10_api.vacuum, method)(value)
    assert fake_channel.published_commands == [(command, payload)]


@pytest.mark.parametrize(
    ("method", "value"),
    [
        ("set_clean_mode", YXCleanType.UNKNOWN),
        ("set_fan_level", YXFanLevel.UNKNOWN),
        ("set_water_level", YXWaterLevel.UNKNOWN),
        ("set_clean_count", Q10CleanCount.UNKNOWN),
        ("set_clean_line", YXCleanLine.UNKNOWN),
    ],
)
async def test_unknown_cleaning_modes_are_not_published(q10_api, fake_channel, method, value) -> None:
    with pytest.raises(ValueError, match="supported"):
        await getattr(q10_api.vacuum, method)(value)
    assert fake_channel.published_commands == []


def _room_settings(room_id: int = 3) -> Q10RoomCleanSettings:
    return Q10RoomCleanSettings(
        room_id,
        Q10RoomFanLevel.TURBO,
        YXWaterLevel.HIGH,
        Q10RoomCleanType.VAC_AND_MOP,
        Q10CleanCount.TWICE,
        YXCleanLine.FINE,
    )


async def test_clean_rooms_sends_settings_mode_and_start_in_order(
    q10_api: Q10PropertiesApi, fake_channel: FakeB01Q10Channel
) -> None:
    settings = (_room_settings(3), _room_settings(9))
    await q10_api.vacuum.clean_rooms(settings)
    assert fake_channel.published_commands == [
        (B01_Q10_DP.COMMON, {"62": "AgMDAwECAgkDAwECAg=="}),
        (B01_Q10_DP.CLEAN_MODE, 4),
        (B01_Q10_DP.START_CLEAN, {"cmd": 2, "clean_paramters": [3, 9]}),
    ]


@pytest.mark.parametrize("fail_on", [1, 2, 3])
async def test_publish_failure_stops_remaining_clean_commands(
    q10_api: Q10PropertiesApi, fake_channel: FakeB01Q10Channel, fail_on: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = fake_channel.send_command
    calls = 0

    async def send(command, params=None):
        nonlocal calls
        calls += 1
        if calls == fail_on:
            raise RoborockException("publish failed")
        await original(command, params)

    monkeypatch.setattr(fake_channel, "send_command", send)
    with pytest.raises(RoborockException, match="publish failed"):
        await q10_api.vacuum.clean_rooms((_room_settings(),))
    assert calls == fail_on
    assert (
        fake_channel.published_commands
        == [
            (B01_Q10_DP.COMMON, {"62": "AQMDAwECAg=="}),
            (B01_Q10_DP.CLEAN_MODE, 4),
            (B01_Q10_DP.START_CLEAN, {"cmd": 2, "clean_paramters": [3]}),
        ][: fail_on - 1]
    )


async def test_clean_rooms_cancels_active_goto(
    q10_api: Q10PropertiesApi,
    fake_channel: FakeB01Q10Channel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An old goto cannot pause or stop a successful customized room clean."""
    monkeypatch.setattr(vacuum_module, "_GOTO_TIMEOUT", 0.01)
    q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(0, 0)], sequence=1))
    q10_api.status.update_from_dps(
        {
            B01_Q10_DP.CLEAN_TASK_TYPE: YXDeviceCleanTask.DIVIDE_AREAS.code,
            B01_Q10_DP.STATUS: YXDeviceState.CLEANING.code,
        }
    )
    try:
        await q10_api.vacuum.goto_position(Q10RoborockPoint(29900, 28650))
        await q10_api.vacuum.clean_rooms((_room_settings(),))
        # Keep the old zone status while its trace reaches the goto target.
        q10_api.map.update_from_trace_packet(Q10TracePacket(points=[Q10Point(1760, 1260)], sequence=2))
        await asyncio.sleep(0.03)
        assert [command for command, _ in fake_channel.published_commands] == [
            B01_Q10_DP.START_CLEAN,
            B01_Q10_DP.COMMON,
            B01_Q10_DP.CLEAN_MODE,
            B01_Q10_DP.START_CLEAN,
        ]
    finally:
        await q10_api.close()
