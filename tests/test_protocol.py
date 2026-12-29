import pytest

from roborock.protocol import create_local_decoder, create_local_encoder
from roborock.roborock_message import RoborockMessage, RoborockMessageProtocol

TEST_LOCAL_KEY = "local_key"


@pytest.mark.parametrize(
    ("garbage"),
    [
        b"",
        b"\x00\x00\x05\xa1",
        b"\x00\x00\x05\xa1\xff\xff",
    ],
)
def test_decoder_clean_message(garbage: bytes):
    encoder = create_local_encoder(TEST_LOCAL_KEY)
    decoder = create_local_decoder(TEST_LOCAL_KEY)
    msg = RoborockMessage(
        protocol=RoborockMessageProtocol.RPC_REQUEST,
        payload=b"test_payload",
        version=b"1.0",
        seq=1,
        random=123,
    )
    encoded = encoder(msg)
    decoded = decoder(garbage + encoded)
    assert len(decoded) == 1
    assert decoded[0].payload == b"test_payload"


def test_decoder_split_padding_variable():
    """Test variable padding split across chunks."""
    encoder = create_local_encoder(TEST_LOCAL_KEY, connect_nonce=123, ack_nonce=456)
    decoder = create_local_decoder(TEST_LOCAL_KEY, connect_nonce=123, ack_nonce=456)

    msg = RoborockMessage(
        protocol=RoborockMessageProtocol.RPC_REQUEST,
        payload=b"test_payload",
        version=b"L01",
    )
    encoded = encoder(msg)

    garbage = b"\x00\x00\x05\xa1\xff\xff"  # 6 bytes

    # Send garbage
    decoded1 = decoder(garbage)
    assert len(decoded1) == 0

    # Send message
    decoded2 = decoder(encoded)

    assert len(decoded2) == 1
    assert decoded2[0].payload == b"test_payload"


@pytest.mark.parametrize(
    ("version", "nonces"),
    [
        (b"1.0", {}),
        (b"L01", {"connect_nonce": 123, "ack_nonce": 456}),
    ],
)
def test_decoder_message_split_at_any_offset(version: bytes, nonces: dict[str, int]):
    """A message that arrives in two chunks is decoded once, with its payload."""
    encoder = create_local_encoder(TEST_LOCAL_KEY, **nonces)
    msg = RoborockMessage(
        protocol=RoborockMessageProtocol.RPC_RESPONSE,
        payload=b"test_payload",
        version=version,
        seq=1,
        random=123,
    )
    encoded = encoder(msg)

    for split in range(1, len(encoded)):
        decoder = create_local_decoder(TEST_LOCAL_KEY, **nonces)
        decoded = decoder(encoded[:split]) + decoder(encoded[split:])
        assert [message.payload for message in decoded] == [b"test_payload"], f"split at {split}"


def test_decoder_second_message_split_after_header():
    """The first message is decoded while the second one waits for its payload."""
    encoder = create_local_encoder(TEST_LOCAL_KEY)
    decoder = create_local_decoder(TEST_LOCAL_KEY)
    first = encoder(RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=b"first"))
    second = encoder(RoborockMessage(protocol=RoborockMessageProtocol.RPC_RESPONSE, payload=b"second"))
    # 4 bytes of length prefix and the 17-byte header of the second message
    split = len(first) + 21

    decoded = decoder((first + second)[:split])
    assert [message.payload for message in decoded] == [b"first"]

    decoded = decoder((first + second)[split:])
    assert [message.payload for message in decoded] == [b"second"]
