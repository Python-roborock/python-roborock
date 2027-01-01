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
def test_decoder_corrupt_oversized_length_prefix_does_not_stall(version: bytes, nonces: dict[str, int]):
    """A corrupt oversized 4-byte length prefix must not permanently stall the stream decoder."""
    encoder = create_local_encoder(TEST_LOCAL_KEY, **nonces)
    decoder = create_local_decoder(TEST_LOCAL_KEY, **nonces)
    first = encoder(
        RoborockMessage(
            protocol=RoborockMessageProtocol.RPC_RESPONSE,
            payload=b"first",
            version=version,
            seq=1,
            random=123,
        )
    )
    second = encoder(
        RoborockMessage(
            protocol=RoborockMessageProtocol.RPC_RESPONSE,
            payload=b"second",
            version=version,
            seq=2,
            random=124,
        )
    )

    corrupt_first = b"\xff\xff\xff\xff" + first[4:]
    decoded1 = decoder(corrupt_first)
    decoded2 = decoder(second)
    assert [m.payload for m in decoded1 + decoded2] == [b"first", b"second"]
