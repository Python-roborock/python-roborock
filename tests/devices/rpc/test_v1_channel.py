"""Tests for the V1Channel class.

This test simulates communication across both the MQTT and local connections
and failure modes, ensuring the V1Channel behaves correctly in various scenarios.
"""

import asyncio
import datetime
import gzip
import json
import logging
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from roborock.data import NetworkInfo, RoborockStateCode, StatusV2, UserData
from roborock.devices.cache import DeviceCache, DeviceCacheData, InMemoryCache
from roborock.devices.rpc.v1_channel import V1Channel
from roborock.devices.transport.local_channel import LocalSession
from roborock.exceptions import RoborockException
from roborock.protocol import (
    create_local_decoder,
    create_local_encoder,
    create_mqtt_decoder,
    create_mqtt_encoder,
)
from roborock.protocols.v1_protocol import MapResponse, SecurityData, V1RpcChannel
from roborock.roborock_message import RoborockDataProtocol, RoborockMessage, RoborockMessageProtocol
from roborock.roborock_typing import RoborockCommand
from tests import mock_data
from tests.fixtures.channel_fixtures import FakeChannel

USER_DATA = UserData.from_dict(mock_data.USER_DATA)
TEST_DEVICE_UID = "abc123"
TEST_LOCAL_KEY = "local_key"
TEST_SECURITY_DATA = SecurityData(endpoint="test_endpoint", nonce=b"test_nonce_16byt")
TEST_HOST = mock_data.TEST_LOCAL_API_HOST


# Test messages for V1 protocol
TEST_REQUEST = RoborockMessage(
    protocol=RoborockMessageProtocol.RPC_REQUEST,
    payload=json.dumps({"dps": {"101": json.dumps({"id": 12346, "method": "get_status"})}}).encode(),
)
TEST_RESPONSE = RoborockMessage(
    protocol=RoborockMessageProtocol.RPC_RESPONSE,
    payload=json.dumps(
        {"dps": {"102": json.dumps({"id": 12346, "result": {"state": RoborockStateCode.cleaning}})}}
    ).encode(),
)
TEST_RESPONSE_2 = RoborockMessage(
    protocol=RoborockMessageProtocol.RPC_RESPONSE,
    payload=json.dumps(
        {"dps": {"102": json.dumps({"id": 12347, "result": {"state": RoborockStateCode.cleaning}})}}
    ).encode(),
)
TEST_NETWORK_INFO_RESPONSE = RoborockMessage(
    protocol=RoborockMessageProtocol.RPC_RESPONSE,
    payload=json.dumps({"dps": {"102": json.dumps({"id": 12345, "result": mock_data.NETWORK_INFO})}}).encode(),
)

TEST_NETWORKING_INFO = NetworkInfo.from_dict(mock_data.NETWORK_INFO)

# Encoders/Decoders
MQTT_ENCODER = create_mqtt_encoder(TEST_LOCAL_KEY)
MQTT_DECODER = create_mqtt_decoder(TEST_LOCAL_KEY)
LOCAL_ENCODER = create_local_encoder(TEST_LOCAL_KEY)
LOCAL_DECODER = create_local_decoder(TEST_LOCAL_KEY)


@pytest.fixture(name="mock_mqtt_channel")
async def setup_mock_mqtt_channel() -> FakeChannel:
    """Mock MQTT channel for testing."""
    channel = FakeChannel()
    await channel.connect()
    return channel


@pytest.fixture(name="mock_local_channel")
async def setup_mock_local_channel() -> FakeChannel:
    """Mock Local channel for testing."""
    return FakeChannel()


@pytest.fixture(name="mock_local_session")
def setup_mock_local_session(mock_local_channel: Mock) -> Mock:
    """Mock Local session factory for testing."""
    mock_session = Mock(spec=LocalSession)
    mock_session.return_value = mock_local_channel
    return mock_session


@pytest.fixture(name="mock_request_id", autouse=True)
def setup_mock_request_id() -> Iterator[None]:
    """Assign sequential request ids for testing."""

    next_id = 12345

    def fake_next_int(*args) -> int:
        nonlocal next_id
        id_to_return = next_id
        next_id += 1
        return id_to_return

    with patch("roborock.protocols.v1_protocol.get_next_int", side_effect=fake_next_int):
        yield


@pytest.fixture(name="mock_create_map_response_decoder")
def setup_mock_map_decoder() -> Iterator[Mock]:
    """Mock the map response decoder to control its behavior in tests."""
    with patch("roborock.devices.rpc.v1_channel.create_map_response_decoder") as mock_create_decoder:
        yield mock_create_decoder


@pytest.fixture(name="cache")
def cache_fixtures() -> InMemoryCache:
    """Mock cache for testing."""
    return InMemoryCache()


@pytest.fixture(name="device_cache")
def device_cache_fixtures() -> DeviceCache:
    """Mock device cache for testing."""
    return DeviceCache(TEST_DEVICE_UID, InMemoryCache())


@pytest.fixture(name="v1_channel")
def setup_v1_channel(
    mock_mqtt_channel: Mock,
    mock_local_session: Mock,
    mock_create_map_response_decoder: Mock,
    device_cache: DeviceCache,
) -> V1Channel:
    """Fixture to set up the V1 channel for tests."""
    return V1Channel(
        device_uid=TEST_DEVICE_UID,
        security_data=TEST_SECURITY_DATA,
        mqtt_channel=mock_mqtt_channel,
        local_session=mock_local_session,
        device_cache=device_cache,
    )


@pytest.fixture(name="rpc_channel")
def setup_rpc_channel(v1_channel: V1Channel) -> V1RpcChannel:
    """Fixture to set up the RPC channel for tests.

    We expect tests to use this to send commands via the V1Channel since we
    want to exercise the behavior that the V1RpcChannel is long lived and
    respects the current state of the underlying channels.
    """
    return v1_channel.rpc_channel


@pytest.fixture(name="mqtt_rpc_channel")
def setup_mqtt_rpc_channel(v1_channel: V1Channel) -> V1RpcChannel:
    """Fixture to set up the MQTT RPC channel for tests."""
    return v1_channel.mqtt_rpc_channel


@pytest.fixture(name="map_rpc_channel")
def setup_map_rpc_channel(v1_channel: V1Channel) -> V1RpcChannel:
    """Fixture to set up the Map RPC channel for tests."""
    return v1_channel.map_rpc_channel


@pytest.fixture(name="blob_rpc_channel")
def setup_blob_rpc_channel(v1_channel: V1Channel) -> V1RpcChannel:
    """Fixture to set up the Blob RPC channel for tests."""
    return v1_channel.blob_rpc_channel


@pytest.fixture(name="warning_caplog")
def setup_warning_caplog(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    """Fixture to capture warning messages."""
    caplog.set_level(logging.WARNING)
    return caplog


async def test_v1_channel_subscribe_mqtt_only_success(
    v1_channel: V1Channel,
    mock_mqtt_channel: FakeChannel,
    mock_local_session: Mock,
    mock_local_channel: FakeChannel,
) -> None:
    """Test successful subscription with MQTT only (local connection fails)."""
    # Setup: MQTT succeeds, local fails
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    mock_local_channel.connect.side_effect = RoborockException("Connection failed")

    callback = Mock()
    unsub = await v1_channel.subscribe(callback)

    # Verify MQTT connection was established
    assert mock_mqtt_channel.subscribers

    # Verify local connection was attempted but failed
    mock_local_session.assert_called_once_with(TEST_HOST)
    mock_local_channel.connect.assert_called_once()

    # Verify properties
    assert v1_channel.is_mqtt_connected
    assert not v1_channel.is_local_connected

    # Test unsubscribe
    unsub()
    assert not mock_mqtt_channel.subscribers


async def test_v1_channel_mqtt_disconnected(
    v1_channel: V1Channel,
    mock_mqtt_channel: FakeChannel,
    mock_local_session: Mock,
    mock_local_channel: FakeChannel,
) -> None:
    """Test successful subscription with MQTT only (local connection fails)."""
    # Setup: MQTT succeeds, local fails
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    mock_local_channel.connect.side_effect = RoborockException("Connection failed")

    callback = Mock()
    unsub = await v1_channel.subscribe(callback)

    # Verify MQTT connection was established
    assert mock_mqtt_channel.subscribers

    # Verify local connection was attempted but failed
    mock_local_session.assert_called_once_with(TEST_HOST)
    mock_local_channel.connect.assert_called_once()

    # Simulate an MQTT disconnection where the channel is not healthy
    mock_mqtt_channel.close()

    # Verify properties
    assert not v1_channel.is_mqtt_connected
    assert not v1_channel.is_local_connected

    # Test unsubscribe
    unsub()
    assert not mock_mqtt_channel.subscribers


async def test_v1_channel_mqtt_subscription_fails_local_succeeds(
    v1_channel: V1Channel,
    mock_mqtt_channel: FakeChannel,
    device_cache: DeviceCache,
) -> None:
    """Test MQTT subscription failure while local connection succeeds."""
    # Pre-populate cache so we don't query network info via MQTT
    device_cache_data = await device_cache.get()
    device_cache_data.network_info = TEST_NETWORKING_INFO
    await device_cache.set(device_cache_data)

    # Simulate MQTT subscription failing
    mock_mqtt_channel.subscribe.side_effect = RoborockException("MQTT subscription failed")

    # Subscribe should succeed via local fallback
    callback = Mock()
    unsub = await v1_channel.subscribe(callback)

    # Verify MQTT is not reported as connected, but local is
    assert not v1_channel.is_mqtt_connected
    assert v1_channel.is_local_connected
    assert v1_channel.is_connected

    unsub()


async def test_v1_channel_all_connection_attempts_fail(
    v1_channel: V1Channel,
    mock_mqtt_channel: FakeChannel,
    mock_local_channel: FakeChannel,
    device_cache: DeviceCache,
) -> None:
    """Test when both local connect and MQTT subscribe fail."""
    # Pre-populate cache so we don't query network info via MQTT
    device_cache_data = await device_cache.get()
    device_cache_data.network_info = TEST_NETWORKING_INFO
    await device_cache.set(device_cache_data)

    mock_local_channel.connect.side_effect = RoborockException("local down")
    mock_mqtt_channel.subscribe.side_effect = RoborockException("MQTT subscription failed")

    with pytest.raises(RoborockException):
        await v1_channel.subscribe(Mock())

    # After a failed subscription, properties should reflect no active connection
    assert not v1_channel.is_mqtt_connected
    assert not v1_channel.is_local_connected
    assert not v1_channel.is_connected


async def test_v1_channel_subscribe_local_success(
    v1_channel: V1Channel,
    mock_mqtt_channel: Mock,
    mock_local_channel: Mock,
    mock_local_session: Mock,
) -> None:
    """Test successful subscription with local connections."""
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)

    # Mock network info retrieval
    callback = Mock()
    unsub = await v1_channel.subscribe(callback)

    # Verify local connection was attempted and succeeded
    mock_local_session.assert_called_once_with(TEST_HOST)
    mock_local_channel.connect.assert_called_once()

    # Verify mqtt is also established
    assert mock_mqtt_channel.subscribers
    assert mock_local_channel.subscribers

    # Verify properties
    assert v1_channel.is_mqtt_connected
    assert v1_channel.is_local_connected

    # Test unsubscribe cleans up both
    unsub()
    assert not mock_mqtt_channel.subscribers
    assert not mock_local_channel.subscribers


async def test_v1_channel_subscribe_already_connected_error(v1_channel: V1Channel, mock_mqtt_channel: Mock) -> None:
    """Test error when trying to subscribe when already connected."""
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)

    # First subscription succeeds
    await v1_channel.subscribe(Mock())

    # Second subscription should fail
    with pytest.raises(ValueError, match="Only one subscription allowed at a time"):
        await v1_channel.subscribe(Mock())


async def test_v1_channel_send_command_local_preferred(
    v1_channel: V1Channel,
    mock_mqtt_channel: Mock,
    mock_local_channel: Mock,
    rpc_channel: V1RpcChannel,
) -> None:
    """Test command sending prefers local connection when available."""
    # Establish connections
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    await v1_channel.subscribe(Mock())

    # Send command
    mock_local_channel.response_queue.append(TEST_RESPONSE)
    result = await rpc_channel.send_command(
        RoborockCommand.GET_STATUS,
        response_type=StatusV2,
    )

    # Verify local response was parsed
    assert result.state == RoborockStateCode.cleaning


async def test_v1_channel_send_command_local_fails(
    v1_channel: V1Channel,
    mock_mqtt_channel: Mock,
    mock_local_channel: Mock,
    rpc_channel: V1RpcChannel,
) -> None:
    """Test case where sending with local connection fails, falling back to MQTT."""

    # Establish connections
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    await v1_channel.subscribe(Mock())

    # Local command fails
    mock_local_channel.publish = Mock()
    mock_local_channel.publish.side_effect = RoborockException("Local failed")

    # MQTT command succeeds
    mock_mqtt_channel.response_queue.append(TEST_RESPONSE)

    # Send command
    result = await rpc_channel.send_command(
        RoborockCommand.GET_STATUS,
        response_type=StatusV2,
    )

    # Verify result
    assert result.state == RoborockStateCode.cleaning

    # Verify local was attempted
    mock_local_channel.publish.assert_called_once()

    # Verify MQTT was used
    assert mock_mqtt_channel.published_messages
    # The last message should be the command we sent
    assert mock_mqtt_channel.published_messages[-1].protocol == RoborockMessageProtocol.RPC_REQUEST


@pytest.mark.parametrize(
    ("local_channel_side_effect", "local_channel_responses", "mock_mqtt_channel_responses"),
    [
        (RoborockException("Local failed"), [], [TEST_RESPONSE]),
        (None, [], [TEST_RESPONSE]),
        (None, [RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=b"invalid")], [TEST_RESPONSE]),
    ],
    ids=[
        "local-fails-mqtt-succeeds",
        "local-no-response-mqtt-succeeds",
        "local-invalid-response-mqtt-succeeds",
    ],
)
async def test_v1_channel_send_pick_first_available(
    v1_channel: V1Channel,
    rpc_channel: V1RpcChannel,
    mock_mqtt_channel: Mock,
    mock_local_channel: Mock,
    local_channel_side_effect: Exception | None,
    local_channel_responses: list[RoborockMessage],
    mock_mqtt_channel_responses: list[RoborockMessage],
) -> None:
    """Test command sending works with MQTT only."""
    # Setup: only MQTT connection
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    mock_local_channel.connect.side_effect = local_channel_side_effect

    await v1_channel.subscribe(Mock())

    # Send command
    mock_mqtt_channel.response_queue.extend(mock_mqtt_channel_responses)
    mock_local_channel.response_queue.extend(local_channel_responses)
    result = await rpc_channel.send_command(
        RoborockCommand.GET_STATUS,
        response_type=StatusV2,
    )

    # Verify only MQTT was used
    assert result.state == RoborockStateCode.cleaning


async def test_v1_channel_send_decoded_command_with_params(
    v1_channel: V1Channel,
    rpc_channel: V1RpcChannel,
    mock_mqtt_channel: Mock,
    mock_local_channel: Mock,
) -> None:
    """Test command sending with parameters."""

    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    await v1_channel.subscribe(Mock())

    # Send command with params
    mock_local_channel.response_queue.append(TEST_RESPONSE)
    test_params = {"volume": 80}
    await rpc_channel.send_command(
        RoborockCommand.CHANGE_SOUND_VOLUME,
        response_type=StatusV2,
        params=test_params,
    )

    # Verify command was sent with correct params
    assert mock_local_channel.published_messages
    sent_message = mock_local_channel.published_messages[0]
    assert sent_message
    assert isinstance(sent_message, RoborockMessage)
    assert sent_message.payload
    payload = sent_message.payload.decode()
    json_data = json.loads(payload)
    assert "dps" in json_data
    assert "101" in json_data["dps"]
    decoded_payload = json.loads(json_data["dps"]["101"])
    assert decoded_payload["method"] == "change_sound_volume"
    assert decoded_payload["params"] == {"volume": 80}


async def test_v1_channel_networking_info_retrieved_during_connection(
    v1_channel: V1Channel,
    mock_mqtt_channel: Mock,
    mock_local_channel: Mock,
    mock_local_session: Mock,
) -> None:
    """Test that networking information is retrieved during local connection setup."""
    # Setup: MQTT returns network info when requested
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)

    # Subscribe - this should trigger network info retrieval for local connection
    await v1_channel.subscribe(Mock())

    # Verify local connection was esablished
    assert v1_channel.is_local_connected

    # Verify network info was requested via MQTT
    assert mock_mqtt_channel.published_messages

    # Verify local session was created with the correct IP
    mock_local_session.assert_called_once_with(mock_data.NETWORK_INFO["ip"])


async def test_v1_channel_networking_info_cached_during_connection(
    mock_mqtt_channel: Mock,
    mock_local_channel: Mock,
    mock_local_session: Mock,
) -> None:
    """Test that networking information is cached and reused on subsequent connections."""

    # Create a cache with pre-populated network info
    device_cache_data = DeviceCacheData()
    device_cache_data.network_info = TEST_NETWORKING_INFO

    mock_device_cache = AsyncMock()
    mock_device_cache.get.return_value = device_cache_data
    mock_device_cache.set = AsyncMock()

    # Create V1Channel with the mock cache
    v1_channel = V1Channel(
        device_uid=TEST_DEVICE_UID,
        security_data=TEST_SECURITY_DATA,
        mqtt_channel=mock_mqtt_channel,
        local_session=mock_local_session,
        device_cache=mock_device_cache,
    )

    # Subscribe - should use cached network info
    await v1_channel.subscribe(Mock())

    # Verify local connections are established
    assert v1_channel.is_local_connected

    # Verify network info was NOT requested via MQTT (cache hit)
    assert not mock_mqtt_channel.published_messages
    assert not mock_local_channel.published_messages

    # Verify local session was created with the correct IP from cache
    mock_local_session.assert_called_once_with(mock_data.NETWORK_INFO["ip"])

    # Verify cache was accessed but not updated (cache hit)
    mock_device_cache.get.assert_called_once()
    mock_device_cache.set.assert_not_called()


# V1Channel edge cases tests


async def test_v1_channel_local_connect_network_info_failure(
    v1_channel: V1Channel,
    mock_mqtt_channel: Mock,
) -> None:
    """Test local connection when network info retrieval fails."""
    mock_mqtt_channel.publish_side_effect = RoborockException("Network info failed")

    with pytest.raises(RoborockException):
        await v1_channel._local_connect()


async def test_v1_channel_local_connect_network_info_failure_fallback_to_cache(
    mock_mqtt_channel: FakeChannel,
    mock_local_session: Mock,
    v1_channel: V1Channel,
    device_cache: DeviceCache,
) -> None:
    """Test local connection falls back to cache when network info retrieval fails."""
    # Create a cache with pre-populated network info
    await device_cache.set(DeviceCacheData(network_info=TEST_NETWORKING_INFO))

    # Setup: MQTT fails to publish
    mock_mqtt_channel.publish_side_effect = RoborockException("Network info failed")

    # Attempt local connect, forcing a refresh (prefer_cache=False)
    # This should try MQTT, fail, and then fall back to cache
    await v1_channel._local_connect(prefer_cache=False)

    # Verify local connection was established
    assert v1_channel.is_local_connected

    # Verify MQTT was attempted (published message)
    assert mock_mqtt_channel.published_messages

    # Verify local session was created with the correct IP from cache
    mock_local_session.assert_called_once_with(TEST_HOST)


async def test_v1_channel_reconnect_retries_network_info_refresh(
    mock_mqtt_channel: FakeChannel,
    mock_local_channel: FakeChannel,
    mock_local_session: Mock,
    v1_channel: V1Channel,
    device_cache: DeviceCache,
) -> None:
    """Test that a failed network info refresh is retried instead of keeping a stale ip."""
    stale_host = "192.0.2.55"
    await device_cache.set(DeviceCacheData(network_info=NetworkInfo(ip=stale_host)))

    # The device is no longer reachable at the cached ip
    stale_local_channel = FakeChannel()
    stale_local_channel.connect.side_effect = RoborockException("Connection failed")
    mock_local_session.side_effect = lambda host: stale_local_channel if host == stale_host else mock_local_channel

    # The first refresh (request id 12345) fails, the next one works
    network_info_response = RoborockMessage(
        protocol=RoborockMessageProtocol.RPC_RESPONSE,
        payload=json.dumps({"dps": {"102": json.dumps({"id": 12346, "result": mock_data.NETWORK_INFO})}}).encode(),
    )
    publish = mock_mqtt_channel.publish.side_effect

    async def fail_first_publish(message: RoborockMessage) -> None:
        mock_mqtt_channel.publish.side_effect = publish
        mock_mqtt_channel.response_queue.append(network_info_response)
        raise RoborockException("Network info failed")

    mock_mqtt_channel.publish.side_effect = fail_first_publish

    with patch("roborock.devices.rpc.v1_channel.MIN_RECONNECT_INTERVAL", datetime.timedelta(milliseconds=1)):
        unsub = await v1_channel.subscribe(Mock())
        for _ in range(100):
            if v1_channel.is_local_connected:
                break
            await asyncio.sleep(0.01)

    assert v1_channel.is_local_connected
    assert [call.args[0] for call in mock_local_session.call_args_list] == [stale_host, stale_host, TEST_HOST]
    network_info = (await device_cache.get()).network_info
    assert network_info
    assert network_info.ip == TEST_HOST
    unsub()


async def test_v1_channel_command_encoding_validation(
    v1_channel: V1Channel,
    mqtt_rpc_channel: V1RpcChannel,
    rpc_channel: V1RpcChannel,
    mock_mqtt_channel: Mock,
    mock_local_channel: Mock,
) -> None:
    """Test that command encoding works for different protocols."""
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    await v1_channel.subscribe(Mock())

    # Send mqtt command and capture the request
    mock_mqtt_channel.response_queue.append(TEST_RESPONSE)
    await mqtt_rpc_channel.send_command(RoborockCommand.CHANGE_SOUND_VOLUME, params={"volume": 50})
    assert mock_mqtt_channel.published_messages
    mqtt_message = mock_mqtt_channel.published_messages[0]

    # Send local command and capture the request
    mock_local_channel.response_queue.append(TEST_RESPONSE_2)
    await rpc_channel.send_command(RoborockCommand.CHANGE_SOUND_VOLUME, params={"volume": 50})
    assert mock_local_channel.published_messages
    local_message = mock_local_channel.published_messages[0]

    # Verify both are RoborockMessage instances
    assert isinstance(mqtt_message, RoborockMessage)
    assert isinstance(local_message, RoborockMessage)

    # But they should have different protocols
    assert mqtt_message.protocol == RoborockMessageProtocol.RPC_REQUEST
    assert local_message.protocol == RoborockMessageProtocol.GENERAL_REQUEST


async def test_v1_channel_send_map_command(
    v1_channel: V1Channel,
    map_rpc_channel: V1RpcChannel,
    mock_mqtt_channel: Mock,
    mock_create_map_response_decoder: Mock,
) -> None:
    """Test that the map channel can correctly decode a map response."""
    # Establish connections
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    await v1_channel.subscribe(Mock())

    # Prepare a mock map response
    decompressed_map_data = b"this is the decompressed map data"
    request_id = 12346  # from the mock_request_id fixture

    # Mock the decoder to return a known response
    map_response = MapResponse(request_id=request_id, data=decompressed_map_data)
    mock_create_map_response_decoder.return_value.return_value = map_response

    # The actual message content doesn't matter as much since the decoder is mocked
    map_response_message = RoborockMessage(
        protocol=RoborockMessageProtocol.MAP_RESPONSE,
        payload=b"dummy_payload",
    )
    mock_mqtt_channel.response_queue.append(map_response_message)

    # Send the command and get the result
    result = await map_rpc_channel.send_command(RoborockCommand.GET_MAP_V1)

    # Verify the result is the data from our mocked decoder
    assert result == decompressed_map_data


async def test_v1_channel_send_blob_command(
    blob_rpc_channel: V1RpcChannel,
    mock_mqtt_channel: FakeChannel,
) -> None:
    """Test that the blob channel adds security parameters and decodes the response."""
    public_key = {"n": "abc", "e": "010001"}
    mock_mqtt_channel.response_queue.append(
        RoborockMessage(
            protocol=RoborockMessageProtocol.RPC_RESPONSE,
            payload=json.dumps({"dps": {"102": json.dumps({"id": 12345, "result": {"pub_key": public_key}})}}).encode(),
        )
    )

    blob_data = b"blob response"
    compressed = gzip.compress(blob_data)
    header_size = 24
    payload = bytearray(header_size + len(compressed))
    payload[:8] = b"ROBOROCK"
    payload[8:12] = (12346).to_bytes(4, "little")
    payload[16:18] = header_size.to_bytes(2, "little")
    payload[20:24] = len(compressed).to_bytes(4, "little")
    payload[header_size:] = compressed
    mock_mqtt_channel.response_queue.append(
        RoborockMessage(protocol=RoborockMessageProtocol.MAP_RESPONSE, payload=bytes(payload))
    )

    result = await blob_rpc_channel.send_command(
        RoborockCommand.GET_PHOTO,
        params={"img_id": "photo-id", "type": 1},
    )

    assert result == blob_data
    sent_payload = mock_mqtt_channel.published_messages[-1].payload
    assert sent_payload is not None
    request_payload = json.loads(sent_payload)
    request = json.loads(request_payload["dps"]["101"])
    assert request["method"] == RoborockCommand.GET_PHOTO
    assert request["params"] == {
        "security": {
            "pub_key": public_key,
            "cipher_suite": 0,
        },
        "endpoint": TEST_SECURITY_DATA.endpoint,
        "nonce": TEST_SECURITY_DATA.nonce.hex(),
        "data_filter": {"img_id": "photo-id", "type": 1},
    }


async def test_v1_channel_concurrent_split_blob_responses(
    blob_rpc_channel: V1RpcChannel,
    mock_mqtt_channel: FakeChannel,
) -> None:
    """Test that concurrent blob requests each receive their own split response."""
    request_ids: dict[str, int] = {}

    def split_response(photo_id: str) -> list[RoborockMessage]:
        compressed = gzip.compress(photo_id.encode())
        header = bytearray(24)
        header[:8] = b"ROBOROCK"
        header[8:12] = request_ids[photo_id].to_bytes(4, "little")
        header[16:18] = len(header).to_bytes(2, "little")
        header[20:24] = len(compressed).to_bytes(4, "little")
        payload = bytes(header) + compressed
        return [
            RoborockMessage(
                protocol=protocol, payload=part, seq=seq, random=request_ids[photo_id], timestamp=1792857010
            )
            for seq, (protocol, part) in enumerate(
                [
                    (RoborockMessageProtocol.MAP_RESPONSE_PART, payload[:30]),
                    (RoborockMessageProtocol.MAP_RESPONSE, payload[30:]),
                ],
                start=1,
            )
        ]

    def reply(request_id: int, result: Any) -> None:
        response = {"id": request_id, "result": result}
        mock_mqtt_channel.notify_subscribers(
            RoborockMessage(
                protocol=RoborockMessageProtocol.RPC_RESPONSE,
                payload=json.dumps({"dps": {"102": json.dumps(response)}}).encode(),
            )
        )

    async def respond(message: RoborockMessage) -> None:
        assert message.payload is not None
        request = json.loads(json.loads(message.payload)["dps"]["101"])
        if request["method"] == RoborockCommand.GET_RANDOM_PKEY:
            reply(request["id"], {"pub_key": {}})
            return
        reply(request["id"], ["ok"])  # the acknowledgement sent before the blob
        request_ids[request["params"]["data_filter"]["img_id"]] = request["id"]
        if len(request_ids) == 2:
            # The robot answers both requests, with the second one finishing first
            first, second = split_response("first"), split_response("second")
            for frame in (first[0], second[0], second[1], first[1]):
                mock_mqtt_channel.notify_subscribers(frame)

    mock_mqtt_channel.publish_handler = respond

    results = await asyncio.gather(
        *(
            blob_rpc_channel.send_command(RoborockCommand.GET_PHOTO, params={"img_id": photo_id, "type": 0})
            for photo_id in ("first", "second")
        )
    )

    assert results == [b"first", b"second"]


async def test_v1_channel_send_blob_command_rejected_by_device(
    blob_rpc_channel: V1RpcChannel,
    mock_mqtt_channel: FakeChannel,
) -> None:
    """Test that an RPC error for a blob request is raised instead of timing out."""
    for response in (
        {"id": 12345, "result": {"pub_key": {}}},
        {"id": 12346, "error": {"code": -10005, "message": "type is incorrect"}},
    ):
        mock_mqtt_channel.response_queue.append(
            RoborockMessage(
                protocol=RoborockMessageProtocol.RPC_RESPONSE,
                payload=json.dumps({"dps": {"102": json.dumps(response)}}).encode(),
            )
        )

    with pytest.raises(RoborockException, match="type is incorrect"):
        await blob_rpc_channel.send_command(RoborockCommand.GET_PHOTO, params={"img_id": "photo-id", "type": 3})


async def test_v1_channel_send_blob_command_rejects_invalid_public_key(
    blob_rpc_channel: V1RpcChannel,
    mock_mqtt_channel: FakeChannel,
) -> None:
    """Test that the blob channel rejects an invalid public key response."""
    mock_mqtt_channel.response_queue.append(
        RoborockMessage(
            protocol=RoborockMessageProtocol.RPC_RESPONSE,
            payload=json.dumps({"dps": {"102": json.dumps({"id": 12345, "result": {}})}}).encode(),
        )
    )

    with pytest.raises(RoborockException, match="did not contain a public key"):
        await blob_rpc_channel.send_command(
            RoborockCommand.GET_PHOTO,
            params={"img_id": "photo-id", "type": 1},
        )

    assert len(mock_mqtt_channel.published_messages) == 1


async def test_v1_channel_add_dps_listener(
    v1_channel: V1Channel,
    mock_mqtt_channel: FakeChannel,
) -> None:
    """Test that DPS listeners receive decoded protocol updates from MQTT."""
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    await v1_channel.subscribe(Mock())

    # Create a mock listener for DPS updates
    dps_listener = Mock()
    unsub_dps = v1_channel.add_dps_listener(dps_listener)

    # Simulate an incoming MQTT message with data protocol payload.
    dps_payload = json.dumps({"dps": {"121": 5}}).encode()
    push_message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_REQUEST,
        payload=dps_payload,
    )
    mock_mqtt_channel.notify_subscribers(push_message)

    dps_listener.assert_called_once()
    called_args = dps_listener.call_args[0][0]
    assert called_args[RoborockDataProtocol.STATE] == 5

    unsub_dps()

    # Verify unsubscribe works
    dps_listener.reset_mock()
    v1_channel._on_mqtt_message(push_message)
    dps_listener.assert_not_called()


async def test_v1_channel_dps_listener_raises_exception(
    v1_channel: V1Channel,
    mock_mqtt_channel: FakeChannel,
) -> None:
    """Test that DPS listener that raises exceptions is ignored."""
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    await v1_channel.subscribe(Mock())

    # Create a mock listener for DPS updates
    dps_listener1 = Mock()
    dps_listener1.side_effect = Exception("DPS listener failed")
    dps_listener2 = Mock()
    unsub_dps1 = v1_channel.add_dps_listener(dps_listener1)
    unsub_dps2 = v1_channel.add_dps_listener(dps_listener2)

    # Simulate an incoming MQTT message with data protocol payload.
    dps_payload = json.dumps({"dps": {"121": 5}}).encode()
    push_message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_REQUEST,
        payload=dps_payload,
    )
    mock_mqtt_channel.notify_subscribers(push_message)

    dps_listener1.assert_called_once()
    dps_listener2.assert_called_once()

    unsub_dps1()
    unsub_dps2()


async def test_v1_channel_resubscribe_after_unsub(
    v1_channel: V1Channel,
    mock_mqtt_channel: FakeChannel,
) -> None:
    """A subscribe -> unsub -> subscribe cycle must not raise, and the new callback works.

    Regression: unsub() previously failed to reset the subscription, so the second
    subscribe() tripped the "Only one subscription allowed at a time" guard.
    This is the exact failure that bricked a second vacuum sharing an account.
    """
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    callback = Mock()
    unsub = await v1_channel.subscribe(callback)

    # The subscribed callback receives messages arriving on the channel.
    mock_mqtt_channel.notify_subscribers(TEST_RESPONSE)
    callback.assert_called_once_with(TEST_RESPONSE)

    # After unsub, the old callback no longer receives messages.
    unsub()
    callback.reset_mock()
    mock_mqtt_channel.notify_subscribers(TEST_RESPONSE)
    callback.assert_not_called()

    # Re-subscribing must succeed (network info is now cached, no MQTT needed) and
    # the new callback then receives messages.
    new_callback = Mock()
    unsub2 = await v1_channel.subscribe(new_callback)
    mock_mqtt_channel.notify_subscribers(TEST_RESPONSE)
    new_callback.assert_called_once_with(TEST_RESPONSE)
    unsub2()


async def test_v1_channel_subscribe_failure_is_atomic(
    v1_channel: V1Channel,
    mock_mqtt_channel: FakeChannel,
    mock_local_channel: FakeChannel,
    device_cache: DeviceCache,
) -> None:
    """A failure partway through subscribe() leaves the channel re-subscribable.

    Regression: a failed subscribe() previously leaked the background reconnect
    task and a partial subscription, so the next attempt could neither reuse nor
    cleanly recreate the channel.
    """
    # Pre-populate device cache with network info so local connect is attempted immediately
    device_cache_data = await device_cache.get()
    device_cache_data.network_info = TEST_NETWORKING_INFO
    await device_cache.set(device_cache_data)

    # Both transports down: local connect fails and the MQTT subscribe fails.
    mock_local_channel.connect.side_effect = RoborockException("local down")
    mock_mqtt_channel.subscribe.side_effect = RoborockException("mqtt down")

    with pytest.raises(RoborockException):
        await v1_channel.subscribe(Mock())

    # The failed subscribe left no dangling subscription on the channel.
    assert not mock_mqtt_channel.subscribers

    # And the channel is re-subscribable once the transports recover: the new
    # subscription succeeds and its callback receives messages.
    mock_local_channel.connect.side_effect = None
    mock_mqtt_channel.subscribe.side_effect = mock_mqtt_channel._subscribe
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    callback = Mock()
    unsub = await v1_channel.subscribe(callback)
    mock_mqtt_channel.notify_subscribers(TEST_RESPONSE)
    callback.assert_called_once_with(TEST_RESPONSE)
    unsub()


@pytest.mark.parametrize(
    ("method", "params", "result", "secret"),
    [
        (RoborockCommand.CHECK_HOMESEC_PASSWORD, {"password": "secret-pin-hash"}, ["ok"], "secret-pin-hash"),
        (
            RoborockCommand.START_CAMERA_PREVIEW,
            {"password": "secret-preview-hash", "quality": "HD", "client_id": "viewer"},
            ["ok"],
            "secret-preview-hash",
        ),
        (RoborockCommand.SEND_SDP_TO_ROBOT, {"app_sdp": "secret-encoded-sdp"}, ["ok"], "secret-encoded-sdp"),
        (RoborockCommand.SEND_ICE_TO_ROBOT, {"app_ice": "secret-encoded-ice"}, ["ok"], "secret-encoded-ice"),
        (RoborockCommand.GET_TURN_SERVER, None, [{"url": "turn:example", "pwd": "secret-turn"}], "secret-turn"),
    ],
)
async def test_camera_rpc_debug_logs_do_not_expose_secrets(
    v1_channel: V1Channel,
    mqtt_rpc_channel: V1RpcChannel,
    mock_mqtt_channel: FakeChannel,
    caplog: pytest.LogCaptureFixture,
    method: RoborockCommand,
    params: dict[str, str] | None,
    result: list,
    secret: str,
) -> None:
    """Actual channel routing preserves wire values while excluding them from debug output."""
    caplog.set_level(logging.DEBUG)
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    unsubscribe = await v1_channel.subscribe(Mock())
    try:
        caplog.clear()
        mock_mqtt_channel.response_queue.append(
            RoborockMessage(
                protocol=RoborockMessageProtocol.RPC_RESPONSE,
                payload=json.dumps({"dps": {"102": json.dumps({"id": 12346, "result": result})}}).encode(),
            )
        )
        assert await mqtt_rpc_channel.send_command(method, params=params) == result
        assert secret not in caplog.text
        assert "request_id=12346" in caplog.text
        request = mock_mqtt_channel.published_messages[-1]
        assert request.payload is not None
        encoded = json.loads(json.loads(request.payload)["dps"]["101"])
        assert encoded["params"] == (params if params is not None else [])
    finally:
        unsubscribe()


async def test_camera_decode_failure_does_not_log_payload(
    v1_channel: V1Channel,
    mqtt_rpc_channel: V1RpcChannel,
    mock_mqtt_channel: FakeChannel,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A decoder exception containing raw JSON must not expose it through channel logs."""
    caplog.set_level(logging.DEBUG)
    mock_mqtt_channel.response_queue.append(TEST_NETWORK_INFO_RESPONSE)
    unsubscribe = await v1_channel.subscribe(Mock())
    secret = "secret-malformed-camera-response"

    async def reply(message: RoborockMessage) -> None:
        malformed = {"id": 12346, "result": 1.5, "extra": secret}
        mock_mqtt_channel.notify_subscribers(
            RoborockMessage(
                protocol=RoborockMessageProtocol.RPC_RESPONSE,
                payload=json.dumps({"dps": {"102": json.dumps(malformed)}}).encode(),
            )
        )
        mock_mqtt_channel.notify_subscribers(TEST_RESPONSE)

    mock_mqtt_channel.publish_handler = reply
    try:
        caplog.clear()
        assert await mqtt_rpc_channel.send_command(RoborockCommand.GET_TURN_SERVER) == {
            "state": RoborockStateCode.cleaning
        }
        assert "Exception while decoding message" in caplog.text
        assert secret not in caplog.text
    finally:
        unsubscribe()


async def test_v1_channel_cancelled_subscribe_releases_resources(
    v1_channel: V1Channel,
    mock_mqtt_channel: FakeChannel,
    mock_local_channel: FakeChannel,
    device_cache: DeviceCache,
) -> None:
    """A subscribe cancelled part way leaves no local connection behind and can be repeated."""
    device_cache_data = await device_cache.get()
    device_cache_data.network_info = TEST_NETWORKING_INFO
    await device_cache.set(device_cache_data)
    subscribing = asyncio.Event()
    mqtt_subscribe = mock_mqtt_channel.subscribe

    async def hang(callback: Callable[[RoborockMessage], None]) -> None:
        subscribing.set()
        await asyncio.Event().wait()

    mock_mqtt_channel.subscribe = hang  # type: ignore[assignment]
    task = asyncio.create_task(v1_channel.subscribe(Mock()))
    await subscribing.wait()
    assert v1_channel.is_local_connected
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    mock_local_channel.close.assert_called_once()
    assert not v1_channel.is_local_connected

    mock_mqtt_channel.subscribe = mqtt_subscribe  # type: ignore[method-assign]
    unsub = await v1_channel.subscribe(Mock())
    unsub()
