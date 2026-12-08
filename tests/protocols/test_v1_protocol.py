"""Tests for the v1 protocol message encoding and decoding."""

import gzip
import itertools
import json
import logging
import pathlib
import random
from collections.abc import Generator
from unittest.mock import patch

import pytest
from freezegun import freeze_time
from syrupy import SnapshotAssertion

from roborock.data.containers import RoborockBase, UserData
from roborock.exceptions import RoborockException
from roborock.protocol import Utils
from roborock.protocols.v1_protocol import (
    RequestMessage,
    SecurityData,
    create_blob_response_decoder,
    create_map_response_decoder,
    decode_data_protocol_message,
    decode_rpc_response,
)
from roborock.roborock_message import RoborockDataProtocol, RoborockMessage, RoborockMessageProtocol
from roborock.roborock_typing import RoborockCommand
from tests import mock_data

USER_DATA = UserData.from_dict(mock_data.USER_DATA)
TEST_REQUEST_ID = 44444
TEST_ENDPOINT = "87ItGWdb"
TEST_ENDPOINT_BYTES = TEST_ENDPOINT.encode()
SECURITY_DATA = SecurityData(
    endpoint=TEST_ENDPOINT,
    nonce=b"\x91\xbe\x10\xc9b+\x9d\x8a\xcdH*\x19\xf6\xfe\x81h",
)


TESTDATA_PATH = pathlib.Path("tests/protocols/testdata/v1_protocol/")
TESTDATA_FILES = list(TESTDATA_PATH.glob("*.json"))
TESTDATA_IDS = [x.stem for x in TESTDATA_FILES]


@pytest.fixture(autouse=True)
def fixed_time_fixture() -> Generator[None, None, None]:
    """Fixture to freeze time for predictable request IDs."""
    # Freeze time to a specific point so request IDs are predictable
    with freeze_time("2025-01-20T12:00:00"):
        yield


@pytest.fixture(name="test_request_id", autouse=True)
def request_id_fixture() -> Generator[int, None, None]:
    """Fixture to provide a fixed request ID."""
    with patch("roborock.protocols.v1_protocol.get_next_int", return_value=TEST_REQUEST_ID):
        yield TEST_REQUEST_ID


@pytest.mark.parametrize(
    ("command", "params", "expected"),
    [
        (
            RoborockCommand.GET_STATUS,
            None,
            b'{"dps":{"101":"{\\"id\\":44444,\\"method\\":\\"get_status\\",\\"params\\":[]}"},"t":1737374400}',
        )
    ],
)
def test_encode_local_payload(command, params, expected):
    """Test encoding of local payload for V1 commands."""
    message = RequestMessage(command, params).encode_message(RoborockMessageProtocol.GENERAL_REQUEST)
    assert isinstance(message, RoborockMessage)
    assert message.protocol == RoborockMessageProtocol.GENERAL_REQUEST
    assert message.payload == expected


@pytest.mark.parametrize(
    ("command", "params", "expected"),
    [
        (
            RoborockCommand.GET_STATUS,
            None,
            b'{"dps":{"101":"{\\"id\\":44444,\\"method\\":\\"get_status\\",\\"params\\":[],\\"security\\":{\\"endpoint\\":\\"87ItGWdb\\",\\"nonce\\":\\"91be10c9622b9d8acd482a19f6fe8168\\"}}"},"t":1737374400}',
        )
    ],
)
def test_encode_mqtt_payload(command, params, expected):
    """Test encoding of local payload for V1 commands."""
    request_message = RequestMessage(command, params=params)
    message = request_message.encode_message(RoborockMessageProtocol.RPC_REQUEST, SECURITY_DATA)
    assert isinstance(message, RoborockMessage)
    assert message.protocol == RoborockMessageProtocol.RPC_REQUEST
    assert message.payload == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            b'{"t":1652547161,"dps":{"102":"{\\"id\\":20005,\\"result\\":[{\\"msg_ver\\":2,\\"msg_seq\\":1072,\\"state\\":8,\\"battery\\":100,\\"clean_time\\":1041,\\"clean_area\\":37080000,\\"error_code\\":0,\\"map_present\\":1,\\"in_cleaning\\":0,\\"in_returning\\":0,\\"in_fresh_state\\":1,\\"lab_status\\":1,\\"water_box_status\\":0,\\"fan_power\\":103,\\"dnd_enabled\\":0,\\"map_status\\":3,\\"is_locating\\":0,\\"lock_status\\":0,\\"water_box_mode\\":202,\\"distance_off\\":0,\\"water_box_carriage_status\\":0,\\"mop_forbidden_enable\\":0,\\"unsave_map_reason\\":0,\\"unsave_map_flag\\":0}]}"}}',
            [
                {
                    "msg_ver": 2,
                    "msg_seq": 1072,
                    "state": 8,
                    "battery": 100,
                    "clean_time": 1041,
                    "clean_area": 37080000,
                    "error_code": 0,
                    "map_present": 1,
                    "in_cleaning": 0,
                    "in_returning": 0,
                    "in_fresh_state": 1,
                    "lab_status": 1,
                    "water_box_status": 0,
                    "fan_power": 103,
                    "dnd_enabled": 0,
                    "map_status": 3,
                    "is_locating": 0,
                    "lock_status": 0,
                    "water_box_mode": 202,
                    "distance_off": 0,
                    "water_box_carriage_status": 0,
                    "mop_forbidden_enable": 0,
                    "unsave_map_reason": 0,
                    "unsave_map_flag": 0,
                }
            ],
        ),
    ],
)
def test_decode_rpc_response(payload: bytes, expected: RoborockBase) -> None:
    """Test decoding a v1 RPC response protocol message."""
    # The values other than the payload are arbitrary
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=payload,
        seq=12750,
        version=b"1.0",
        random=97431,
        timestamp=1652547161,
    )
    decoded_message = decode_rpc_response(message)
    assert decoded_message.request_id == 20005
    assert decoded_message.data == expected


@pytest.mark.parametrize("filename", TESTDATA_FILES, ids=TESTDATA_IDS)
def test_decode_rpc_payload(filename: str, snapshot: SnapshotAssertion) -> None:
    """Test decoding a v1 RPC response protocol message."""
    with open(filename, "rb") as f:
        payload = f.read()
    # The values other than the payload are arbitrary
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=payload,
        seq=12750,
        version=b"1.0",
        random=97431,
        timestamp=1652547161,
    )
    decoded_message = decode_rpc_response(message)
    assert decoded_message.request_id == snapshot
    assert json.dumps(decoded_message.data, indent=2) == snapshot


def test_create_map_response_decoder():
    """Test creating and using a map response decoder."""
    test_data = b"some map\n"
    compressed_data = (
        b"\x1f\x8b\x08\x08\xf9\x13\x99h\x00\x03foo\x00+\xce\xcfMU\xc8M,\xe0\x02\x00@\xdb\xc6\x1a\t\x00\x00\x00"
    )

    # Create header: endpoint(8) + padding(8) + request_id(2) + padding(6)
    # request_id = 44508 (0xaddc in little endian)
    header = TEST_ENDPOINT_BYTES + b"\x00" * 8 + b"\xdc\xad" + b"\x00" * 6
    encrypted_data = Utils.encrypt_cbc(compressed_data, SECURITY_DATA.nonce)
    payload = header + encrypted_data

    message = RoborockMessage(
        protocol=RoborockMessageProtocol.MAP_RESPONSE,
        payload=payload,
        seq=12750,
        version=b"1.0",
        random=97431,
        timestamp=1652547161,
    )

    decoder = create_map_response_decoder(SECURITY_DATA)
    result = decoder(message)
    assert result is not None
    assert result.request_id == 44508
    assert result.data == test_data


def test_create_map_response_decoder_invalid_endpoint(caplog: pytest.LogCaptureFixture):
    """Test map response decoder with invalid endpoint."""
    caplog.set_level(logging.DEBUG)
    # Create header with wrong endpoint
    header = b"wrongend" + b"\x00" * 8 + b"\xdc\xad" + b"\x00" * 6
    payload = header + b"encrypted_data"

    message = RoborockMessage(
        protocol=RoborockMessageProtocol.MAP_RESPONSE,
        payload=payload,
        seq=12750,
        version=b"1.0",
        random=97431,
        timestamp=1652547161,
    )

    decoder = create_map_response_decoder(SECURITY_DATA)
    assert decoder(message) is None
    assert "Received map response not requested by this device, ignoring." in caplog.text


def test_create_map_response_decoder_invalid_payload():
    """Test map response decoder with invalid payload."""
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.MAP_RESPONSE,
        payload=b"short",  # Too short payload
        seq=12750,
        version=b"1.0",
        random=97431,
        timestamp=1652547161,
    )

    decoder = create_map_response_decoder(SECURITY_DATA)

    with pytest.raises(RoborockException, match="Invalid V1 map response format: missing payload"):
        decoder(message)


def _multipart_map_messages(test_data: bytes, split_at: int) -> tuple[RoborockMessage, RoborockMessage]:
    """Build a map response split into two messages like large maps sent over MQTT."""
    header = TEST_ENDPOINT_BYTES + b"\x00" * 8 + b"\xdc\xad" + b"\x00" * 6
    payload = header + Utils.encrypt_cbc(gzip.compress(test_data), SECURITY_DATA.nonce)
    first = RoborockMessage(
        protocol=RoborockMessageProtocol.MAP_RESPONSE_PART,
        payload=payload[:split_at],
        seq=1,
        version=b"1.0",
        random=1248,
        timestamp=1792857010,
    )
    last = RoborockMessage(
        protocol=RoborockMessageProtocol.MAP_RESPONSE,
        payload=payload[split_at:],
        seq=2,
        version=b"1.0",
        random=1248,
        timestamp=1792857010,
    )
    return first, last


@pytest.mark.parametrize("last_first", [False, True], ids=["in_order", "out_of_order"])
def test_create_map_response_decoder_multipart(last_first: bool):
    """Test that a map response split into multiple messages is reassembled."""
    test_data = random.Random(0).randbytes(4000)  # incompressible, so both parts carry data
    first, last = _multipart_map_messages(test_data, split_at=1000)
    messages = [last, first] if last_first else [first, last]

    decoder = create_map_response_decoder(SECURITY_DATA)
    assert decoder(messages[0]) is None
    result = decoder(messages[1])
    assert result is not None
    assert result.request_id == 44508
    assert result.data == test_data


def test_create_map_response_decoder_multipart_incomplete():
    """Test that a lone first part of a multi-part map response is buffered, not decoded."""
    first, _ = _multipart_map_messages(b"some map\n" * 100, split_at=100)

    decoder = create_map_response_decoder(SECURITY_DATA)
    assert decoder(first) is None


def test_create_map_response_decoder_non_utf8_header():
    """Test that a map response part without header does not raise on non UTF-8 bytes."""
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.MAP_RESPONSE,
        payload=b'\x9bv9\x15\x8e;"R' + b"\xff" * 40,
        seq=2,
        version=b"1.0",
        random=1248,
        timestamp=1792857010,
    )

    decoder = create_map_response_decoder(SECURITY_DATA)
    assert decoder(message) is None


BLOB_REQUEST_ID = 20008
BLOB_DATA = random.Random(1).randbytes(6000)  # incompressible, so every part carries data


def _blob_payload(data: bytes = BLOB_DATA, declared_size: int | None = None) -> bytes:
    """Build a blob response payload: a 56 byte ROBOROCK header followed by gzip data."""
    compressed = gzip.compress(data)
    header = bytearray(56)
    header[:8] = b"ROBOROCK"
    header[8:12] = BLOB_REQUEST_ID.to_bytes(4, "little")
    header[16:18] = len(header).to_bytes(2, "little")
    header[20:24] = (len(compressed) if declared_size is None else declared_size).to_bytes(4, "little")
    return bytes(header) + compressed


def _split_messages(payload: bytes, parts: int, random_id: int = 1248) -> list[RoborockMessage]:
    """Split a response into MAP_RESPONSE_PART frames closed by a MAP_RESPONSE frame."""
    size = -(-len(payload) // parts)
    return [
        RoborockMessage(
            protocol=RoborockMessageProtocol.MAP_RESPONSE
            if index == parts - 1
            else RoborockMessageProtocol.MAP_RESPONSE_PART,
            payload=payload[index * size : (index + 1) * size],
            seq=index + 1,
            random=random_id,
            timestamp=1792857010,
        )
        for index in range(parts)
    ]


@pytest.mark.parametrize(
    ("parts", "order"),
    [(parts, order) for parts in (2, 3) for order in itertools.permutations(range(parts))] + [(5, (3, 4, 1, 0, 2))],
)
def test_create_blob_response_decoder_multipart(parts: int, order: tuple[int, ...]) -> None:
    """Test that a split blob response is reassembled in any arrival order."""
    messages = _split_messages(_blob_payload(), parts)
    decoder = create_blob_response_decoder()

    for index in order[:-1]:
        assert decoder(messages[index]) is None
    result = decoder(messages[order[-1]])

    assert result is not None
    assert result.request_id == BLOB_REQUEST_ID
    assert result.data == BLOB_DATA


@pytest.mark.parametrize(
    ("protocol", "payload"),
    [
        (RoborockMessageProtocol.GENERAL_REQUEST, _blob_payload()),
        (RoborockMessageProtocol.MAP_RESPONSE, b""),
        (RoborockMessageProtocol.MAP_RESPONSE, b"ROBOROCK"),
    ],
    ids=["other_protocol", "empty", "short_header"],
)
def test_create_blob_response_decoder_ignores_unrelated_messages(
    protocol: RoborockMessageProtocol, payload: bytes
) -> None:
    """Test that messages that cannot belong to a blob response are ignored."""
    assert create_blob_response_decoder()(RoborockMessage(protocol=protocol, payload=payload)) is None


def test_create_blob_response_decoder_rejects_truncated_frame() -> None:
    """Test that a single frame shorter than its header declares is rejected."""
    message = RoborockMessage(protocol=RoborockMessageProtocol.MAP_RESPONSE, payload=_blob_payload()[:-1])

    with pytest.raises(RoborockException, match="Invalid V1 blob response format"):
        create_blob_response_decoder()(message)


@pytest.mark.parametrize("repeated", [0, 1], ids=["header", "middle"])
def test_create_blob_response_decoder_repeated_part(repeated: int) -> None:
    """Test that a redelivered part does not corrupt or reset the response."""
    first, middle, last = _split_messages(_blob_payload(), 3)
    decoder = create_blob_response_decoder()

    for message in (first, middle, (first, middle)[repeated]):
        assert decoder(message) is None
    result = decoder(last)

    assert result is not None
    assert result.data == BLOB_DATA


@pytest.mark.parametrize("last_first", [False, True], ids=["in_order", "out_of_order"])
def test_create_blob_response_decoder_ignores_map_responses(last_first: bool) -> None:
    """Test that concurrent map frames neither join nor push out a split blob response."""
    first, last = _split_messages(_blob_payload(), 2)
    if last_first:
        first, last = last, first
    decoder = create_blob_response_decoder()

    assert decoder(first) is None
    for random_id in range(20):
        for message in _multipart_map_messages(BLOB_DATA, split_at=1000):
            message.random = random_id
            assert decoder(message) is None
    result = decoder(last)

    assert result is not None
    assert result.data == BLOB_DATA


@pytest.mark.parametrize(
    "declared_size",
    [5 * 1024 * 1024, 0xFFFFFFFF],
)
def test_create_blob_response_decoder_rejects_oversized_response(declared_size: int) -> None:
    """Test that a split response declaring an excessive size is not buffered."""
    first, _ = _split_messages(_blob_payload(declared_size=declared_size), 2)

    with pytest.raises(RoborockException, match="Invalid V1 blob response format"):
        create_blob_response_decoder()(first)


@pytest.mark.parametrize(
    ("other_responses", "completes"),
    [(3, True), (4, False)],
)
def test_create_blob_response_decoder_limits_pending_responses(other_responses: int, completes: bool) -> None:
    """Test that only a few incomplete responses are buffered, dropping the oldest."""
    first, last = _split_messages(_blob_payload(), 2)
    decoder = create_blob_response_decoder()

    assert decoder(first) is None
    for random_id in range(other_responses):
        assert decoder(_split_messages(_blob_payload(), 2, random_id=random_id)[0]) is None

    assert (decoder(last) is not None) is completes


@pytest.mark.parametrize(
    ("parts", "completes"),
    [(64, True), (65, False)],
)
def test_create_blob_response_decoder_limits_parts(parts: int, completes: bool) -> None:
    """Test that a response split into too many parts is dropped."""
    messages = _split_messages(_blob_payload(), parts)
    decoder = create_blob_response_decoder()

    results = [decoder(message) for message in messages]

    assert (results[-1] is not None) is completes


def test_create_blob_response_decoder_keeps_active_response() -> None:
    """Test that a response still receiving parts is not the one dropped."""
    first, middle, last = _split_messages(_blob_payload(), 3)
    others = [_split_messages(_blob_payload(), 2, random_id=random_id)[0] for random_id in range(4)]
    decoder = create_blob_response_decoder()

    for message in (first, *others[:3], middle, others[3]):
        assert decoder(message) is None
    result = decoder(last)

    assert result is not None
    assert result.data == BLOB_DATA


def test_create_blob_response_decoder_limits_pending_bytes() -> None:
    """Test that a pending response buffering too much data is dropped."""
    first, middle, last = _split_messages(_blob_payload(), 3)
    stray = RoborockMessage(
        protocol=RoborockMessageProtocol.MAP_RESPONSE_PART,
        payload=b"x" * (5 * 1024 * 1024),
        seq=10,
        random=first.random,
        timestamp=first.timestamp,
    )
    decoder = create_blob_response_decoder()

    for message in (first, stray, middle):
        assert decoder(message) is None
    assert decoder(last) is None


@pytest.mark.parametrize(
    ("payload", "count"),
    [(b"x" * (1024 * 1024), 5), (b"x", 64)],
    ids=["too_many_bytes", "too_many_parts"],
)
def test_create_blob_response_decoder_limits_unmatched_parts(payload: bytes, count: int) -> None:
    """Test that parts waiting for their header are bounded, dropping the oldest."""
    first, last = _split_messages(_blob_payload(), 2)
    decoder = create_blob_response_decoder()

    assert decoder(last) is None
    for seq in range(count):
        last_part = RoborockMessage(protocol=RoborockMessageProtocol.MAP_RESPONSE, payload=payload, seq=seq)
        assert decoder(last_part) is None

    assert decoder(first) is None


@pytest.mark.parametrize(
    ("payload", "expected_data", "expected_error"),
    [
        (
            b'{"t":1757883536,"dps":{"102":"{\\"id\\":20001,\\"result\\":\\"unknown_method\\"}"}}',
            {},
            "The method called is not recognized by the device.",
        ),
        (
            b'{"t":1757883536,"dps":{"102":"{\\"id\\":20001,\\"result\\":\\"other\\"}"}}',
            {},
            "Unexpected API Result",
        ),
    ],
)
def test_decode_result_with_error(payload: bytes, expected_data: dict[str, str], expected_error: str) -> None:
    """Test decoding a v1 RPC response protocol message."""
    # The values other than the payload are arbitrary
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=payload,
        seq=12750,
        version=b"1.0",
        random=97431,
        timestamp=1652547161,
    )
    decoded_message = decode_rpc_response(message)
    assert decoded_message.request_id == 20001
    assert decoded_message.data == expected_data
    assert decoded_message.api_error
    assert expected_error in str(decoded_message.api_error)


def test_decode_no_request_id():
    """Test map response decoder without a request id is raised as an exception."""
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=b'{"t":1757883536,"dps":{"102":"{\\"result\\":\\"unknown_method\\"}"}}',
        seq=12750,
        version=b"1.0",
        random=97431,
        timestamp=1652547161,
    )
    with pytest.raises(RoborockException, match="The method called is not recognized by the device"):
        decode_rpc_response(message)


def test_decode_error_without_result() -> None:
    """Test decoding an error-only V1 RPC response (no 'result' key)."""
    payload = (
        b'{"t":1768419740,"dps":{"102":"{\\"id\\":20062,\\"error\\":{\\"code\\":-10007,'
        b'\\"message\\":\\"invalid status\\"}}"}}'
    )
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=payload,
        seq=12750,
        version=b"1.0",
        random=97431,
        timestamp=1768419740,
    )
    decoded_message = decode_rpc_response(message)
    assert decoded_message.request_id == 20062
    assert decoded_message.data == {}
    assert decoded_message.api_error
    assert isinstance(decoded_message.api_error.args[0], dict)
    assert decoded_message.api_error.args[0]["code"] == -10007


def test_invalid_unicode() -> None:
    """Test an error while decoding unicode bytes"""
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=b"hello\xff\xfe",  # Invalid UTF-8 bytes
        seq=12750,
        version=b"1.0",
        random=97431,
        timestamp=1652547161,
    )
    with pytest.raises(RoborockException, match="Invalid V1 message payload"):
        decode_rpc_response(message)


def test_decode_data_protocol_message() -> None:
    """Test decoding a V1 push message with data protocol updates."""
    payload = json.dumps({"t": 1652547161, "dps": {"121": 8, "122": 95}}).encode()
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=payload,
    )
    result = decode_data_protocol_message(message)
    assert result == {RoborockDataProtocol.STATE: 8, RoborockDataProtocol.BATTERY: 95}


def test_decode_data_protocol_message_all_status_fields() -> None:
    """Test decoding a push message with all known status data protocol fields."""
    payload = json.dumps(
        {
            "t": 1652547161,
            "dps": {"120": 0, "121": 5, "122": 100, "123": 102, "124": 204, "133": 1},
        }
    ).encode()
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=payload,
    )
    result = decode_data_protocol_message(message)
    assert result == {
        RoborockDataProtocol.ERROR_CODE: 0,
        RoborockDataProtocol.STATE: 5,
        RoborockDataProtocol.BATTERY: 100,
        RoborockDataProtocol.FAN_POWER: 102,
        RoborockDataProtocol.WATER_BOX_MODE: 204,
        RoborockDataProtocol.CHARGE_STATUS: 1,
    }


def test_decode_data_protocol_message_unknown_codes() -> None:
    """Test that unknown data protocol codes are ignored."""
    payload = json.dumps({"t": 1652547161, "dps": {"121": 8, "999": 42}}).encode()
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=payload,
    )
    result = decode_data_protocol_message(message)
    assert result == {RoborockDataProtocol.STATE: 8}


def test_decode_data_protocol_message_empty_payload() -> None:
    """Test decoding with empty payload returns None."""
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=None,
    )
    assert decode_data_protocol_message(message) is None


def test_decode_data_protocol_message_rpc_response() -> None:
    """Test that an RPC response (code 102) produces None since the value is not a data protocol."""
    # This contains an RPC response (102) which has a JSON string value, not a data protocol code
    payload = json.dumps(
        {
            "t": 1652547161,
            "dps": {"102": '{"id":20001,"result":[{"state":8}]}'},
        }
    ).encode()
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=payload,
    )
    # Code 102 is not in RoborockDataProtocol enum, so it should be ignored.
    # The result should be None (no recognized data protocol codes).
    assert decode_data_protocol_message(message) is None


def test_decode_data_protocol_message_no_dps() -> None:
    """Test decoding message without dps returns None."""
    payload = json.dumps({"t": 1652547161}).encode()
    message = RoborockMessage(
        protocol=RoborockMessageProtocol.GENERAL_RESPONSE,
        payload=payload,
    )
    assert decode_data_protocol_message(message) is None


@pytest.mark.parametrize(
    "protocol",
    [
        RoborockMessageProtocol.MAP_RESPONSE_PART,
        RoborockMessageProtocol.MAP_RESPONSE,
    ],
)
def test_decode_data_protocol_message_ignores_binary_map_frames(protocol: RoborockMessageProtocol) -> None:
    """Binary map/blob frames return None instead of failing JSON decoding."""
    message = RoborockMessage(
        protocol=protocol,
        payload=b"\x80\x81\x82binary-map-payload",
    )
    assert decode_data_protocol_message(message) is None
