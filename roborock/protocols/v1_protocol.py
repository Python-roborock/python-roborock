"""Roborock V1 Protocol Encoder."""

from __future__ import annotations

import base64
import gzip
import itertools
import json
import logging
import secrets
import struct
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, TypeVar, overload

from roborock.data import RoborockBase, RRiot
from roborock.exceptions import RoborockException, RoborockInvalidStatus, RoborockUnsupportedFeature
from roborock.protocol import Utils
from roborock.roborock_message import RoborockDataProtocol, RoborockMessage, RoborockMessageProtocol
from roborock.roborock_typing import RoborockCommand
from roborock.util import get_next_int, get_timestamp

_LOGGER = logging.getLogger(__name__)

__all__ = [
    "SecurityData",
    "create_security_data",
    "create_blob_response_decoder",
    "decode_data_protocol_message",
    "decode_rpc_response",
    "V1RpcChannel",
]

CommandType = RoborockCommand | str
ParamsType = list | dict | int | None


class LocalProtocolVersion(StrEnum):
    """Supported local protocol versions. Different from vacuum protocol versions."""

    L01 = "L01"
    V1 = "1.0"


@dataclass(frozen=True, kw_only=True)
class SecurityData:
    """Security data included in the request for some V1 commands."""

    endpoint: str
    nonce: bytes

    def to_dict(self) -> dict[str, Any]:
        """Convert security data to a dictionary for sending in the payload."""
        return {"security": {"endpoint": self.endpoint, "nonce": self.nonce.hex().lower()}}

    def to_diagnostic_data(self) -> dict[str, Any]:
        """Convert security data to a dictionary for debugging purposes."""
        return {"nonce": self.nonce.hex().lower()}


def create_security_data(rriot: RRiot) -> SecurityData:
    """Create a SecurityData instance for the given endpoint and nonce."""
    nonce = secrets.token_bytes(16)
    endpoint = base64.b64encode(Utils.md5(rriot.k.encode())[8:14]).decode()
    return SecurityData(endpoint=endpoint, nonce=nonce)


@dataclass
class RequestMessage:
    """Data structure for v1 RoborockMessage payloads."""

    method: RoborockCommand | str
    params: ParamsType
    timestamp: int = field(default_factory=lambda: get_timestamp())
    request_id: int = field(default_factory=lambda: get_next_int(10000, 32767))

    def encode_message(
        self,
        protocol: RoborockMessageProtocol,
        security_data: SecurityData | None = None,
        version: LocalProtocolVersion = LocalProtocolVersion.V1,
    ) -> RoborockMessage:
        """Convert the request message to a RoborockMessage."""
        return RoborockMessage(
            timestamp=self.timestamp,
            protocol=protocol,
            payload=self._as_payload(security_data=security_data),
            version=version.value.encode(),
        )

    def _as_payload(self, security_data: SecurityData | None) -> bytes:
        """Convert the request arguments to a dictionary."""
        inner = {
            "id": self.request_id,
            "method": self.method,
            "params": self.params or [],
            **(security_data.to_dict() if security_data else {}),
        }
        return bytes(
            json.dumps(
                {
                    "dps": {"101": json.dumps(inner, separators=(",", ":"))},
                    "t": self.timestamp,
                },
                separators=(",", ":"),
            ).encode()
        )


ResponseData = dict[str, Any] | list | int

# V1 RPC error code mappings to specific exception types
_V1_ERROR_CODE_EXCEPTIONS: dict[int, type[RoborockException]] = {
    -10007: RoborockInvalidStatus,  # "invalid status" - device action locked
}


def _create_api_error(error: Any) -> RoborockException:
    """Create an appropriate exception for a V1 RPC error response.

    Maps known error codes to specific exception types for easier handling
    at higher levels.
    """
    if isinstance(error, dict):
        code = error.get("code")
        if isinstance(code, int) and (exc_type := _V1_ERROR_CODE_EXCEPTIONS.get(code)):
            return exc_type(error)
    return RoborockException(error)


@dataclass(kw_only=True, frozen=True)
class ResponseMessage:
    """Data structure for v1 RoborockMessage responses."""

    request_id: int | None
    """The request ID of the response."""

    data: ResponseData
    """The data of the response, where the type depends on the command."""

    api_error: RoborockException | None = None
    """The API error message of the response if any."""


def _decode_dps_message(message: RoborockMessage) -> dict[int, Any] | None:
    """Decode a V1 push message containing data protocol updates."""
    if not message.payload or message.protocol in (
        RoborockMessageProtocol.MAP_RESPONSE_PART,
        RoborockMessageProtocol.MAP_RESPONSE,
    ):
        return None
    try:
        payload = json.loads(message.payload.decode())
    except (json.JSONDecodeError, TypeError, UnicodeDecodeError) as e:
        raise RoborockException(f"Invalid V1 message payload: {e} for {message.payload!r}") from e

    datapoints = payload.get("dps")
    if not isinstance(datapoints, dict):
        return None
    result: dict[int, Any] = {}
    for key, value in datapoints.items():
        try:
            code = int(key)
        except (ValueError, TypeError):
            continue
        result[code] = value
    return result if result else None


def decode_rpc_response(message: RoborockMessage) -> ResponseMessage:
    """Decode a V1 RPC_RESPONSE message.

    This will raise a RoborockException if the message cannot be parsed. A
    response object will be returned even if there is an error in the
    response, as long as we can extract the request ID. This is so we can
    associate an API response with a request even if there was an error.
    """
    if not message.payload:
        return ResponseMessage(request_id=message.seq, data={})

    if (datapoints := _decode_dps_message(message)) is None:
        raise RoborockException(
            f"Invalid V1 message format: missing or invalid 'dps' in payload for {message.payload!r}"
        )

    if not (data_point := datapoints.get(RoborockMessageProtocol.RPC_RESPONSE)):
        raise RoborockException(
            f"Invalid V1 message format: missing '{RoborockMessageProtocol.RPC_RESPONSE}' data point"
        )

    try:
        data_point_response = json.loads(data_point)
    except (json.JSONDecodeError, TypeError) as e:
        raise RoborockException(
            f"Invalid V1 message data point '{RoborockMessageProtocol.RPC_RESPONSE}': {e} for {message.payload!r}"
        ) from e

    request_id: int | None = data_point_response.get("id")
    api_error: RoborockException | None = None
    if error := data_point_response.get("error"):
        api_error = _create_api_error(error)

    if (result := data_point_response.get("result")) is None:
        # Some firmware versions return an error-only response (no "result" key).
        # Preserve that error instead of overwriting it with a parsing exception.
        if api_error is None:
            api_error = RoborockException(
                f"Invalid V1 message format: missing 'result' in data point for {message.payload!r}"
            )
        result = {}
    else:
        # Camera results may contain TURN passwords or SDP/ICE credentials.
        _LOGGER.debug("Decoded V1 message result type: %s", type(result).__name__)
        if isinstance(result, str):
            if result == "unknown_method":
                api_error = RoborockUnsupportedFeature("The method called is not recognized by the device.")
            elif result != "ok":
                api_error = RoborockException(f"Unexpected API Result: {result}")
            result = {}
        if not isinstance(result, dict | list | int):
            # If we already have an API error, prefer returning a response object
            # rather than failing to decode the message entirely.
            if api_error is None:
                raise RoborockException(
                    f"Invalid V1 message format: 'result' was unexpected type {type(result)}. {message.payload!r}"
                )
            result = {}

    if not request_id and api_error:
        raise api_error
    return ResponseMessage(request_id=request_id, data=result, api_error=api_error)


def decode_data_protocol_message(message: RoborockMessage) -> dict[RoborockDataProtocol, Any] | None:
    """Decode a V1 push message containing data protocol updates.

    V1 devices push unsolicited status updates containing data points keyed
    by RoborockDataProtocol codes (e.g., 121=STATE, 122=BATTERY). This function
    extracts those data points from the message payload.

    Returns a dict mapping RoborockDataProtocol to values, or None if the
    message does not contain any recognized data protocol updates.
    """
    if (datapoints := _decode_dps_message(message)) is None:
        return None

    result: dict[RoborockDataProtocol, Any] = {}
    for code, value in datapoints.items():
        try:
            protocol = RoborockDataProtocol(code)
        except ValueError:
            _LOGGER.debug("Ignoring unknown V1 data protocol code: %s", code)
            continue
        result[protocol] = value

    return result if result else None


@dataclass
class MapResponse:
    """Data structure for the V1 Map response."""

    request_id: int
    """The request ID of the map response."""

    data: bytes
    """The map data, decrypted and decompressed."""


@dataclass
class BlobResponse:
    """Data structure for V1 blob responses."""

    request_id: int
    """The request ID of the blob response."""

    data: bytes
    """The blob data, decompressed."""


_BLOB_MAGIC = b"ROBOROCK"
_BLOB_MIN_HEADER_SIZE = 24
# Limits for data buffered while waiting for the parts of a split blob response.
_MAX_BLOB_SIZE = 4 * 1024 * 1024
_MAX_BLOB_PARTS = 64
_MAX_PENDING_BLOB_RESPONSES = 4


def _blob_bounds(payload: bytes) -> tuple[int, int]:
    """Return the start and end offset of the gzip data declared by a blob header."""
    header_size = int.from_bytes(payload[16:18], "little")
    return header_size, header_size + int.from_bytes(payload[20:24], "little")


def _decode_blob_payload(payload: bytes) -> BlobResponse:
    """Decode a complete blob response, starting with its header."""
    header_size, end_offset = _blob_bounds(payload)
    if header_size < _BLOB_MIN_HEADER_SIZE or end_offset > len(payload):
        raise RoborockException("Invalid V1 blob response format")
    try:
        data = Utils.decompress(payload[header_size:end_offset])
    except (gzip.BadGzipFile, EOFError, zlib.error) as err:
        raise RoborockException("Failed to decode blob message payload") from err
    return BlobResponse(request_id=int.from_bytes(payload[8:12], "little"), data=data)


def create_blob_response_decoder() -> Callable[[RoborockMessage], BlobResponse | None]:
    """Create a decoder for V1 blob response messages.

    Obstacle photos are acknowledged through the normal RPC response with
    ``["ok"]`` and delivered later as a blob. It starts with ``ROBOROCK``,
    stores the RPC request id at bytes 8-11, the header size at bytes 16-17,
    and the gzip payload length at bytes 20-23.

    A small blob is a single ``MAP_RESPONSE`` (301) message. A large one is
    split like a map: ``MAP_RESPONSE_PART`` (300) messages and a final 301,
    sharing ``random`` and ``timestamp`` and numbered by ``seq``. The decoder
    keeps the parts it has seen, so use one per request.
    """
    # (random, timestamp) -> (seq of the header part, seq -> payload)
    pending: dict[tuple[int, int], tuple[int, dict[int, bytes]]] = {}
    # (random, timestamp, seq) -> payload of parts seen before their header. Map parts
    # look the same, so they land here too and cannot push out a blob whose header arrived.
    unmatched: dict[tuple[int, int, int], bytes] = {}

    def _add_unmatched(key: tuple[int, int], seq: int, payload: bytes) -> None:
        unmatched[(*key, seq)] = payload
        while len(unmatched) > _MAX_BLOB_PARTS or sum(map(len, unmatched.values())) > _MAX_BLOB_SIZE:
            del unmatched[next(iter(unmatched))]

    def _assemble(key: tuple[int, int], first_seq: int, parts: dict[int, bytes]) -> BlobResponse | None:
        pending.pop(key, None)  # re-added below as the most recently active one
        contiguous = list(itertools.takewhile(parts.__contains__, itertools.count(first_seq)))
        if sum(len(parts[seq]) for seq in contiguous) >= _blob_bounds(parts[first_seq])[1]:
            return _decode_blob_payload(b"".join(parts[seq] for seq in contiguous))
        if len(parts) < _MAX_BLOB_PARTS and sum(map(len, parts.values())) <= _MAX_BLOB_SIZE:
            pending[key] = (first_seq, parts)
            if len(pending) > _MAX_PENDING_BLOB_RESPONSES:
                del pending[next(iter(pending))]
        return None

    def _decode_blob_response(message: RoborockMessage) -> BlobResponse | None:
        """Decode a V1 blob response message."""
        if message.protocol not in (RoborockMessageProtocol.MAP_RESPONSE_PART, RoborockMessageProtocol.MAP_RESPONSE):
            return None
        if not (payload := message.payload):
            return None
        key = (message.random, message.timestamp)

        if not payload.startswith(_BLOB_MAGIC):
            if key not in pending:
                _add_unmatched(key, message.seq, payload)
                return None
            first_seq, parts = pending[key]
            parts[message.seq] = payload
            return _assemble(key, first_seq, parts)

        if len(payload) < _BLOB_MIN_HEADER_SIZE:
            return None
        if message.protocol == RoborockMessageProtocol.MAP_RESPONSE:
            return _decode_blob_payload(payload)
        header_size, end_offset = _blob_bounds(payload)
        if header_size < _BLOB_MIN_HEADER_SIZE or end_offset > _MAX_BLOB_SIZE:
            raise RoborockException("Invalid V1 blob response format")
        parts = pending[key][1] if key in pending else {}
        parts.update({part[2]: unmatched.pop(part) for part in list(unmatched) if part[:2] == key})
        parts[message.seq] = payload
        return _assemble(key, message.seq, parts)

    return _decode_blob_response


# Number of incomplete multi-part map responses kept while waiting for missing parts.
_MAX_PENDING_MAP_RESPONSES = 4


def create_map_response_decoder(security_data: SecurityData) -> Callable[[RoborockMessage], MapResponse | None]:
    """Create a decoder for V1 map response messages.

    Large maps are split into multiple messages that share the same ``random``
    and ``timestamp`` and are numbered by ``seq``. All parts except the last
    one use protocol ``MAP_RESPONSE_PART`` (300), the last one uses
    ``MAP_RESPONSE`` (301). Only the first part starts with the map header.
    Parts may arrive out of order, so they are buffered until complete.
    """
    endpoint_bytes = security_data.endpoint.encode()
    # (random, timestamp) -> seq -> (is last part, payload)
    pending: dict[tuple[int, int], dict[int, tuple[bool, bytes]]] = {}

    def _decode_payload(payload: bytes) -> MapResponse | None:
        if len(payload) < 24:
            raise RoborockException("Invalid V1 map response format: missing payload")
        header, body = payload[:24], payload[24:]
        [endpoint, _, request_id, _] = struct.unpack("<8s8sH6s", header)
        if not endpoint.startswith(endpoint_bytes):
            _LOGGER.debug("Received map response not requested by this device, ignoring.")
            return None
        try:
            decrypted = Utils.decrypt_cbc(body, security_data.nonce)
        except ValueError as err:
            raise RoborockException("Failed to decode map message payload") from err
        decompressed = Utils.decompress(decrypted)
        return MapResponse(request_id=request_id, data=decompressed)

    def _remember(key: tuple[int, int], parts: dict[int, tuple[bool, bytes]]) -> None:
        pending[key] = parts
        while len(pending) > _MAX_PENDING_MAP_RESPONSES:
            del pending[next(iter(pending))]

    def _add_part(key: tuple[int, int], seq: int, is_last: bool, payload: bytes) -> MapResponse | None:
        parts = pending.pop(key, {})
        parts[seq] = (is_last, payload)
        seqs = sorted(parts)
        complete = (
            parts[seqs[-1]][0]
            and seqs == list(range(seqs[0], seqs[-1] + 1))
            and parts[seqs[0]][1].startswith(endpoint_bytes)
        )
        if not complete:
            _remember(key, parts)
            return None
        return _decode_payload(b"".join(parts[s][1] for s in seqs))

    def _decode_map_response(message: RoborockMessage) -> MapResponse | None:
        """Decode a V1 map response message."""
        if not message.payload:
            raise RoborockException("Invalid V1 map response format: missing payload")
        payload = message.payload
        key = (message.random, message.timestamp)
        is_last = message.protocol == RoborockMessageProtocol.MAP_RESPONSE
        if message.protocol == RoborockMessageProtocol.MAP_RESPONSE_PART or (is_last and key in pending):
            return _add_part(key, message.seq, is_last, payload)
        if is_last and not payload.startswith(endpoint_bytes):
            # Possibly the last part of a multi-part response that arrived first.
            _remember(key, {message.seq: (True, payload)})
        return _decode_payload(payload)

    return _decode_map_response


_T = TypeVar("_T", bound=RoborockBase)


class V1RpcChannel(Protocol):
    """Protocol for V1 RPC channels.

    This is a wrapper around a raw channel that provides a high-level interface
    for sending commands and receiving responses.
    """

    @overload
    async def send_command(
        self,
        method: CommandType,
        *,
        params: ParamsType = None,
    ) -> Any:
        """Send a command and return a decoded response."""
        ...

    @overload
    async def send_command(
        self,
        method: CommandType,
        *,
        response_type: type[_T],
        params: ParamsType = None,
    ) -> _T:
        """Send a command and return a parsed response RoborockBase type."""
        ...
