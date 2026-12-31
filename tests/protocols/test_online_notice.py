"""Tests for the online notice decoder."""

import pytest

from roborock.exceptions import RoborockException
from roborock.protocol import create_mqtt_decoder, create_mqtt_encoder
from roborock.protocols.online_notice import decode_online_notice
from roborock.roborock_message import RoborockMessage, RoborockMessageProtocol


def _notice(payload: bytes | None) -> RoborockMessage:
    return RoborockMessage(protocol=RoborockMessageProtocol.DEVICE_ONLINE, version=b"1.0", payload=payload)


@pytest.mark.parametrize(("payload", "online"), [(b'{"online":true}', True), (b'{"online":false}', False)])
def test_decode_online_notice(payload: bytes, online: bool) -> None:
    assert decode_online_notice(_notice(payload)) is online


@pytest.mark.parametrize("payload", [None, b"", b"not json", b"[true]", b"{}", b'{"online":1}', b"\xff\xfe"])
def test_decode_online_notice_invalid(payload: bytes | None) -> None:
    with pytest.raises(RoborockException):
        decode_online_notice(_notice(payload))


def test_decode_online_notice_mqtt_round_trip() -> None:
    """The notice keeps its protocol number through the MQTT encoder and decoder.

    Real notices on both A01 (Dyad) and V1 topics were framed as 1.0, not A01.
    """
    local_key = "0123456789abcdef"
    data = create_mqtt_encoder(local_key)(_notice(b'{"online":false}'))

    messages = create_mqtt_decoder(local_key)(data)

    assert len(messages) == 1
    assert messages[0].protocol == RoborockMessageProtocol.DEVICE_ONLINE
    assert decode_online_notice(messages[0]) is False
