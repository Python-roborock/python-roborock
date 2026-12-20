"""Tests for A01 protocol encoding and decoding."""

import json
from typing import Any

import pytest
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

from roborock.exceptions import RoborockException
from roborock.protocols.a01_protocol import decode_rpc_response, encode_mqtt_payload
from roborock.roborock_message import (
    RoborockDyadDataProtocol,
    RoborockMessage,
    RoborockMessageProtocol,
    RoborockZeoProtocol,
)


def test_encode_mqtt_payload_basic():
    """Test basic MQTT payload encoding."""
    # Test data with proper protocol keys
    data: dict[RoborockDyadDataProtocol | RoborockZeoProtocol, Any] = {
        RoborockDyadDataProtocol.START: {"test": "data", "number": 42}
    }

    result = encode_mqtt_payload(data)

    # Verify result is a RoborockMessage
    assert isinstance(result, RoborockMessage)
    assert result.protocol == RoborockMessageProtocol.RPC_REQUEST
    assert result.version == b"A01"
    assert result.payload is not None
    assert isinstance(result.payload, bytes)
    assert len(result.payload) % 16 == 0  # Should be padded to AES block size

    # Decode the payload to verify structure
    decoded_data = decode_rpc_response(result)
    assert decoded_data == {200: {"test": "data", "number": 42}}


def test_encode_mqtt_payload_empty_data():
    """Test encoding with empty data."""
    data: dict[RoborockDyadDataProtocol | RoborockZeoProtocol, Any] = {}

    result = encode_mqtt_payload(data)

    assert isinstance(result, RoborockMessage)
    assert result.protocol == RoborockMessageProtocol.RPC_REQUEST
    assert result.payload is not None

    # Decode the payload to verify structure
    decoded_data = decode_rpc_response(result)
    assert decoded_data == {}


def test_value_encoder():
    """Test that value_encoder is applied to all values."""
    data: dict[RoborockDyadDataProtocol | RoborockZeoProtocol, Any] = {RoborockDyadDataProtocol.ID_QUERY: [101, 102]}

    result = encode_mqtt_payload(data, value_encoder=json.dumps)

    # Decode manually to check the raw JSON structure
    assert result.payload is not None
    decoded_json = json.loads(unpad(result.payload, AES.block_size).decode())

    # ID_QUERY (10000) should be a string "[101, 102]", not a list [101, 102]
    assert decoded_json["dps"]["10000"] == "[101, 102]"
    assert isinstance(decoded_json["dps"]["10000"], str)


def test_encode_mqtt_payload_complex_data():
    """Test encoding with complex nested data."""
    data: dict[RoborockDyadDataProtocol | RoborockZeoProtocol, Any] = {
        RoborockDyadDataProtocol.STATUS: {
            "nested": {"deep": {"value": 123}},
            "list": [1, 2, 3, "test"],
            "boolean": True,
            "null": None,
        },
        RoborockZeoProtocol.MODE: "simple_value",
    }

    result = encode_mqtt_payload(data)

    assert isinstance(result, RoborockMessage)
    assert result.protocol == RoborockMessageProtocol.RPC_REQUEST
    assert result.payload is not None
    assert isinstance(result.payload, bytes)

    # Decode the payload to verify structure
    decoded_data = decode_rpc_response(result)
    assert decoded_data == {
        201: {
            "nested": {"deep": {"value": 123}},
            # Note: The list inside the dictionary is NOT converted because
            # our fix only targets top-level list values in the dps map
            "list": [1, 2, 3, "test"],
            "boolean": True,
            "null": None,
        },
        204: "simple_value",
    }


def test_decode_rpc_response_valid_message():
    """Test decoding a valid RPC response."""
    # Create a valid padded JSON payload
    payload_data = {"dps": {"1": {"key": "value"}, "2": 42, "10": ["list", "data"]}}
    json_payload = json.dumps(payload_data).encode("utf-8")

    # Pad to AES block size (16 bytes)
    padding_length = 16 - (len(json_payload) % 16)
    padded_payload = json_payload + bytes([padding_length] * padding_length)

    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=padded_payload)

    result = decode_rpc_response(message)

    assert isinstance(result, dict)
    assert 1 in result
    assert 2 in result
    assert 10 in result
    assert result[1] == {"key": "value"}
    assert result[2] == 42
    assert result[10] == ["list", "data"]


def test_decode_rpc_response_string_keys():
    """Test decoding with string keys that can be converted to integers."""
    payload_data = {"dps": {"1": "first", "100": "hundred", "999": {"nested": "data"}}}
    json_payload = json.dumps(payload_data).encode("utf-8")

    # Pad to AES block size
    padding_length = 16 - (len(json_payload) % 16)
    padded_payload = json_payload + bytes([padding_length] * padding_length)

    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=padded_payload)

    result = decode_rpc_response(message)

    assert result[1] == "first"
    assert result[100] == "hundred"
    assert result[999] == {"nested": "data"}


def test_decode_rpc_response_decodes_json_string_values():
    """Values that hold a JSON object or array as a string are decoded, other values are kept."""
    payload_data = {
        "dps": {
            "10005": '{"sn": "TESTSERIAL", "rssi": -53}',
            "10002": '[{"id": 1, "on": false}]',
            "229": "",
            "1": "plain",
            "2": "{not json",
            "209": 100,
        }
    }
    padded_payload = pad(json.dumps(payload_data).encode("utf-8"), AES.block_size)
    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=padded_payload)

    assert decode_rpc_response(message) == {
        10005: {"sn": "TESTSERIAL", "rssi": -53},
        10002: [{"id": 1, "on": False}],
        229: "",
        1: "plain",
        2: "{not json",
        209: 100,
    }


def test_decode_rpc_response_missing_payload():
    """Test decoding fails when payload is missing."""
    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=None)

    with pytest.raises(RoborockException, match="Invalid A01 message format: missing payload"):
        decode_rpc_response(message)


def test_decode_rpc_response_invalid_padding():
    """Test decoding fails with invalid padding."""
    # Create invalid padded data
    invalid_payload = b"invalid padding data"

    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=invalid_payload)

    with pytest.raises(RoborockException, match="Unable to unpad A01 payload"):
        decode_rpc_response(message)


def test_decode_rpc_response_invalid_json():
    """Test decoding fails with invalid JSON after unpadding."""
    # Create properly padded but invalid JSON
    invalid_json = b"invalid json data"
    padding_length = 16 - (len(invalid_json) % 16)
    padded_payload = invalid_json + bytes([padding_length] * padding_length)

    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=padded_payload)

    with pytest.raises(RoborockException, match="Invalid A01 message payload"):
        decode_rpc_response(message)


def test_decode_rpc_response_invalid_utf8():
    """Test decoding fails cleanly when the payload is not valid UTF-8.

    A corrupt or mis-keyed payload decrypts to arbitrary bytes. Those bytes
    must surface as a RoborockException like any other malformed payload,
    not as a bare UnicodeDecodeError that callers do not expect.
    """
    # Properly padded, but the content is not decodable as UTF-8.
    invalid_utf8 = b"\x8b\xff\xfe"
    padding_length = 16 - (len(invalid_utf8) % 16)
    padded_payload = invalid_utf8 + bytes([padding_length] * padding_length)

    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=padded_payload)

    with pytest.raises(RoborockException, match="Invalid A01 message payload"):
        decode_rpc_response(message)


def test_decode_rpc_response_missing_dps():
    """Test decoding with missing 'dps' key returns empty dict."""
    payload_data = {"other_key": "value"}
    json_payload = json.dumps(payload_data).encode("utf-8")

    # Pad to AES block size
    padding_length = 16 - (len(json_payload) % 16)
    padded_payload = json_payload + bytes([padding_length] * padding_length)

    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=padded_payload)

    result = decode_rpc_response(message)
    assert result == {}


def test_decode_rpc_response_dps_not_dict():
    """Test decoding fails when 'dps' is not a dictionary."""
    payload_data = {"dps": "not_a_dict"}
    json_payload = json.dumps(payload_data).encode("utf-8")

    # Pad to AES block size
    padding_length = 16 - (len(json_payload) % 16)
    padded_payload = json_payload + bytes([padding_length] * padding_length)

    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=padded_payload)

    with pytest.raises(RoborockException, match=r"Invalid A01 message format.*'dps' should be a dictionary"):
        decode_rpc_response(message)


def test_decode_rpc_response_invalid_key():
    """Test decoding fails when dps contains non-integer keys."""
    payload_data = {"dps": {"1": "valid", "not_a_number": "invalid"}}
    json_payload = json.dumps(payload_data).encode("utf-8")

    # Pad to AES block size
    padding_length = 16 - (len(json_payload) % 16)
    padded_payload = json_payload + bytes([padding_length] * padding_length)

    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=padded_payload)

    with pytest.raises(RoborockException, match=r"Invalid A01 message format:.*'dps' key should be an integer"):
        decode_rpc_response(message)


def test_decode_rpc_response_empty_dps():
    """Test decoding with empty dps dictionary."""
    payload_data: dict[str, Any] = {"dps": {}}
    json_payload = json.dumps(payload_data).encode("utf-8")

    # Pad to AES block size
    padding_length = 16 - (len(json_payload) % 16)
    padded_payload = json_payload + bytes([padding_length] * padding_length)

    message = RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=padded_payload)

    result = decode_rpc_response(message)

    assert result == {}


@pytest.mark.parametrize(
    "json_payload",
    [b"[]", b"null", b"1"],
    ids=["list", "null", "number"],
)
def test_decode_rpc_response_non_object_json(json_payload: bytes):
    """Test decoding fails cleanly when the payload is valid JSON but not an object.

    json.loads accepts a list, null or a bare number. Reading 'dps' off such a
    value raised a bare AttributeError, which callers catching RoborockException
    do not handle.
    """
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.RPC_RESPONSE,
        payload=pad(json_payload, AES.block_size),
    )

    with pytest.raises(RoborockException, match="Invalid A01 message format: expected a JSON object"):
        decode_rpc_response(message)
