"""Tests for the online state of a RoborockDevice."""

from collections.abc import AsyncGenerator
from unittest.mock import Mock

import pytest

from roborock.data import HomeData
from roborock.devices.device import RoborockDevice
from roborock.roborock_message import RoborockMessage, RoborockMessageProtocol
from tests import mock_data
from tests.fixtures.channel_fixtures import FakeChannel

HOME_DATA = HomeData.from_dict(mock_data.HOME_DATA_RAW)


def _notice(payload: bytes) -> RoborockMessage:
    return RoborockMessage(protocol=RoborockMessageProtocol.DEVICE_ONLINE, version=b"1.0", payload=payload)


@pytest.fixture(name="channel")
def channel_fixture() -> FakeChannel:
    return FakeChannel()


@pytest.fixture(name="device")
async def device_fixture(channel: FakeChannel) -> AsyncGenerator[RoborockDevice, None]:
    device = RoborockDevice(HOME_DATA.devices[0], HOME_DATA.products[0], channel, Mock())
    await device.connect()
    yield device
    await device.close()


async def test_online_notice(device: RoborockDevice, channel: FakeChannel) -> None:
    seen: list[bool | None] = []
    remove = device.add_online_listener(lambda: seen.append(device.is_online))
    assert device.is_online is None

    for payload in (b'{"online":false}', b'{"online":false}', b'{"online":true}'):
        channel.notify_subscribers(_notice(payload))
    remove()
    channel.notify_subscribers(_notice(b'{"online":false}'))

    assert seen == [False, True]
    assert device.is_online is False


@pytest.mark.parametrize(
    "protocol",
    [
        RoborockMessageProtocol.RPC_RESPONSE,
        RoborockMessageProtocol.MAP_RESPONSE,
        RoborockMessageProtocol.PING_RESPONSE,
    ],
)
async def test_any_other_message_means_online(
    device: RoborockDevice, channel: FakeChannel, protocol: RoborockMessageProtocol
) -> None:
    channel.notify_subscribers(_notice(b'{"online":false}'))

    channel.notify_subscribers(RoborockMessage(protocol=protocol, payload=b"not decodable"))

    assert device.is_online is True


async def test_invalid_online_notice_ignored(device: RoborockDevice, channel: FakeChannel) -> None:
    seen: list[None] = []
    device.add_online_listener(lambda: seen.append(None))

    channel.notify_subscribers(_notice(b"{}"))

    assert device.is_online is None
    assert seen == []


async def test_closed_device_keeps_last_state(device: RoborockDevice, channel: FakeChannel) -> None:
    channel.notify_subscribers(_notice(b'{"online":true}'))

    await device.close()
    channel.notify_subscribers(_notice(b'{"online":false}'))

    assert device.is_online is True
