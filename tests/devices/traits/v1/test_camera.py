"""Tests for camera commands through the V1 trait channel."""

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from contextlib import suppress
from unittest.mock import AsyncMock, patch

import pytest

from roborock.data import HomeDataDevice
from roborock.data.camera import CameraQuality, CameraSdpDescription, CameraTurnServer
from roborock.devices.device import RoborockDevice
from roborock.devices.traits.v1.camera import CameraSession, CameraTrait
from roborock.exceptions import RoborockException, RoborockParsingException, RoborockTimeout
from roborock.protocols.camera_signaling import parse_ice_candidate
from roborock.roborock_typing import RoborockCommand
from tests import mock_data


@pytest.fixture
def camera(mock_rpc_channel: AsyncMock) -> CameraTrait:
    """Use the shared mocked V1 channel."""
    trait = CameraTrait()
    trait._rpc_channel = mock_rpc_channel
    mock_rpc_channel.send_command.return_value = ["ok"]
    return trait


@pytest.mark.parametrize(
    ("device_info", "supported"),
    [
        (mock_data.DEVICE_PRODUCT_PAIRS["home_data_device_s5e.json"][0], False),
        (mock_data.DEVICE_PRODUCT_PAIRS["home_data_device_saros_10r.json"][0], True),
    ],
)
async def test_camera_discovery(
    device: RoborockDevice,
    mock_mqtt_rpc_channel: AsyncMock,
    device_info: HomeDataDevice,
    supported: bool,
    discover_features_fixture: None,
) -> None:
    """Feature discovery exposes camera commands only when video is supported."""
    assert device.v1_properties is not None
    assert (device.v1_properties.camera is not None) is supported
    if supported:
        assert device.v1_properties.camera is not None
        mock_mqtt_rpc_channel.send_command.return_value = ["ok"]
        await device.v1_properties.camera.stop_preview()
        mock_mqtt_rpc_channel.send_command.assert_called_once_with(RoborockCommand.STOP_CAMERA_PREVIEW, params=None)


async def test_start_preview(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    await camera.start_preview("viewer-id", "1234", CameraQuality.SD)
    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.START_CAMERA_PREVIEW,
        params={"client_id": "viewer-id", "password": "81dc9bdb52d04dc20036dbd8313ed055", "quality": "SD"},
    )


async def test_check_password(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    await camera.check_password("1234")
    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.CHECK_HOMESEC_PASSWORD, params={"password": "81dc9bdb52d04dc20036dbd8313ed055"}
    )


@pytest.mark.parametrize(("client_id", "password"), [(" ", "1234"), ("viewer", "abc"), ("viewer", "")])
async def test_invalid_preview_inputs(
    camera: CameraTrait, mock_rpc_channel: AsyncMock, client_id: str, password: str
) -> None:
    with pytest.raises(ValueError):
        await camera.start_preview(client_id, password)
    mock_rpc_channel.send_command.assert_not_called()


@pytest.mark.parametrize("quality", list(CameraQuality))
async def test_set_quality(camera: CameraTrait, mock_rpc_channel: AsyncMock, quality: CameraQuality) -> None:
    await camera.set_quality(quality)
    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.SWITCH_VIDEO_QUALITY, params={"quality": quality.value}
    )


@pytest.mark.parametrize(
    ("method", "command"),
    [
        ("stop_preview", RoborockCommand.STOP_CAMERA_PREVIEW),
        ("start_voice_chat", RoborockCommand.START_VOICE_CHAT),
        ("stop_voice_chat", RoborockCommand.STOP_VOICE_CHAT),
    ],
)
@pytest.mark.parametrize("response", [["ok"], {}])
async def test_control_commands(
    camera: CameraTrait, mock_rpc_channel: AsyncMock, method: str, command: RoborockCommand, response: object
) -> None:
    mock_rpc_channel.send_command.return_value = response
    await getattr(camera, method)()
    mock_rpc_channel.send_command.assert_called_once_with(command, params=None)


@pytest.mark.parametrize("wrapped", [False, True])
async def test_turn_server(camera: CameraTrait, mock_rpc_channel: AsyncMock, wrapped: bool) -> None:
    data = {"url": "turn:relay.example:3478", "user": "viewer", "pwd": "secret"}
    mock_rpc_channel.send_command.return_value = [data] if wrapped else data
    server = await camera.get_turn_server()
    assert server == CameraTurnServer(urls=["turn:relay.example:3478"], username="viewer", credential="secret")
    assert "secret" not in repr(server)
    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.GET_TURN_SERVER)


@pytest.mark.parametrize("response", [[], 1, {"url": "secret-invalid-url", "pwd": "secret-password"}])
async def test_turn_parse_error_is_redacted(camera: CameraTrait, mock_rpc_channel: AsyncMock, response: object) -> None:
    mock_rpc_channel.send_command.return_value = response
    with pytest.raises(RoborockParsingException) as error:
        await camera.get_turn_server()
    assert "secret" not in str(error.value)


async def test_sdp_offer(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    await camera.send_sdp_offer("v=0\r\ns=offer\r\n")
    command = mock_rpc_channel.send_command.call_args
    assert command.args == (RoborockCommand.SEND_SDP_TO_ROBOT,)
    assert json.loads(base64.b64decode(command.kwargs["params"]["app_sdp"])) == {
        "sdp": "v=0\r\ns=offer\r\n",
        "type": "offer",
    }


@pytest.mark.parametrize("wrapped", [False, True])
async def test_sdp_answer(camera: CameraTrait, mock_rpc_channel: AsyncMock, wrapped: bool) -> None:
    answer = {"dev_sdp": base64.b64encode(b'{"sdp":"v=0\\r\\n", "type":"answer"}').decode()}
    mock_rpc_channel.send_command.return_value = [answer] if wrapped else answer
    assert await camera.get_sdp_answer() == CameraSdpDescription(sdp="v=0\r\n", type="answer")


async def test_sdp_pending_does_not_poll(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    mock_rpc_channel.send_command.return_value = [{"dev_sdp": "retry"}]
    assert await camera.get_sdp_answer() is None
    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.GET_DEVICE_SDP)


async def test_ice_exchange(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    candidate = parse_ice_candidate("candidate:1 1 udp 123 192.0.2.1 1234 typ host", "video", 1)
    await camera.send_ice_candidate(candidate)
    call = mock_rpc_channel.send_command.call_args
    assert call.args == (RoborockCommand.SEND_ICE_TO_ROBOT,)
    encoded = call.kwargs["params"]["app_ice"]
    assert json.loads(base64.b64decode(encoded)) == {
        "candidate": candidate.to_sdp(),
        "sdpMid": "video",
        "sdpMLineIndex": 1,
    }
    mock_rpc_channel.send_command.return_value = [{"dev_ice": [encoded]}]
    assert await camera.get_ice_candidates() == [candidate]


async def test_empty_remote_ice(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    mock_rpc_channel.send_command.return_value = {"dev_ice": []}
    assert await camera.get_ice_candidates() == []


@pytest.mark.parametrize("method", ["get_sdp_answer", "get_ice_candidates"])
@pytest.mark.parametrize("response", [123, {}, ["not-base64"]])
async def test_malformed_signaling_response(
    camera: CameraTrait, mock_rpc_channel: AsyncMock, method: str, response: object
) -> None:
    mock_rpc_channel.send_command.return_value = response
    with pytest.raises(RoborockParsingException):
        await getattr(camera, method)()


@pytest.mark.parametrize("response", [["error"], {"code": -1, "message": "secret"}, [], 0])
async def test_command_rejection(camera: CameraTrait, mock_rpc_channel: AsyncMock, response: object) -> None:
    mock_rpc_channel.send_command.return_value = response
    with pytest.raises(RoborockException, match="was not accepted") as error:
        await camera.check_password("1234")
    assert "secret" not in str(error.value)
    mock_rpc_channel.send_command.assert_called_once()


async def test_timeout_propagates_without_retry(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    mock_rpc_channel.send_command.side_effect = RoborockTimeout("timeout")
    with pytest.raises(RoborockTimeout):
        await camera.check_password("1234")
    mock_rpc_channel.send_command.assert_called_once()


@pytest.fixture
async def session(camera: CameraTrait) -> AsyncIterator[CameraSession]:
    """Start a preview through the shared RPC channel and always release it."""
    value = await camera.start_session("viewer", "1234", timeout=0.1, poll_interval=0.001)
    try:
        yield value
    finally:
        with suppress(RoborockException):
            await value.close()


def _answer_response() -> dict[str, str]:
    return {"dev_sdp": base64.b64encode(b'{"sdp":"v=0\\r\\ns=answer\\r\\n","type":"answer"}').decode()}


async def test_managed_session_start_and_context(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    async with await camera.start_session("viewer", "1234", CameraQuality.SD) as session:
        assert not session.closed
        mock_rpc_channel.send_command.assert_called_once_with(
            RoborockCommand.START_CAMERA_PREVIEW,
            params={"client_id": "viewer", "password": "81dc9bdb52d04dc20036dbd8313ed055", "quality": "SD"},
        )
        with pytest.raises(RoborockException, match="already active"):
            await camera.start_session("second-viewer", "1234")
    assert session.closed
    mock_rpc_channel.send_command.assert_called_with(RoborockCommand.STOP_CAMERA_PREVIEW, params=None)
    await session.close()
    assert mock_rpc_channel.send_command.call_count == 2
    async with await camera.start_session("next-viewer", "1234"):
        pass


@pytest.mark.parametrize("field", ["timeout", "poll_interval"])
@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf")])
async def test_invalid_session_timing(
    camera: CameraTrait, mock_rpc_channel: AsyncMock, field: str, value: float
) -> None:
    with pytest.raises(ValueError, match="finite and positive"):
        if field == "timeout":
            await camera.start_session("viewer", "1234", timeout=value)
        else:
            await camera.start_session("viewer", "1234", poll_interval=value)
    mock_rpc_channel.send_command.assert_not_called()


@pytest.mark.parametrize("response", [["error"], {"code": -1, "message": "secret-password"}])
async def test_rejected_session_does_not_stop_other_viewer(
    camera: CameraTrait, mock_rpc_channel: AsyncMock, response: object
) -> None:
    mock_rpc_channel.send_command.return_value = response
    with pytest.raises(RoborockException, match="not accepted"):
        await camera.start_session("viewer", "1234")
    mock_rpc_channel.send_command.assert_called_once()
    mock_rpc_channel.send_command.return_value = ["ok"]
    async with await camera.start_session("viewer", "1234"):
        pass


async def test_start_timeout_is_not_retried_or_stopped(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    entered = asyncio.Event()

    async def hang(*args: object, **kwargs: object) -> None:
        entered.set()
        await asyncio.Event().wait()

    mock_rpc_channel.send_command.side_effect = hang
    with pytest.raises(RoborockTimeout, match="Camera signaling timed out"):
        await camera.start_session("viewer", "1234", timeout=0.01)
    assert entered.is_set()
    mock_rpc_channel.send_command.assert_called_once()


async def test_cancel_start_is_not_retried_or_stopped(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    entered = asyncio.Event()

    async def hang(*args: object, **kwargs: object) -> None:
        entered.set()
        await asyncio.Event().wait()

    mock_rpc_channel.send_command.side_effect = hang
    task = asyncio.create_task(camera.start_session("viewer", "1234"))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    mock_rpc_channel.send_command.assert_called_once()


async def test_session_turn_config(session: CameraSession, mock_rpc_channel: AsyncMock) -> None:
    mock_rpc_channel.send_command.return_value = {"url": "turn:relay.example:3478", "user": "viewer", "pwd": "secret"}
    assert (await session.get_turn_server()).credential == "secret"
    mock_rpc_channel.send_command.return_value = ["ok"]


async def test_session_negotiates_pending_answer(session: CameraSession, mock_rpc_channel: AsyncMock) -> None:
    mock_rpc_channel.send_command.reset_mock()
    mock_rpc_channel.send_command.side_effect = [["ok"], {"dev_sdp": "retry"}, _answer_response()]
    assert await session.negotiate("v=0\r\ns=offer\r\n") == CameraSdpDescription(
        sdp="v=0\r\ns=answer\r\n", type="answer"
    )
    assert [call.args[0] for call in mock_rpc_channel.send_command.call_args_list] == [
        RoborockCommand.SEND_SDP_TO_ROBOT,
        RoborockCommand.GET_DEVICE_SDP,
        RoborockCommand.GET_DEVICE_SDP,
    ]
    with pytest.raises(RoborockException, match="already has an offer"):
        await session.negotiate("new-offer")
    mock_rpc_channel.send_command.side_effect = None


async def test_negotiate_timeout_closes_preview(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    session = await camera.start_session("viewer", "1234", timeout=0.01, poll_interval=0.001)
    with patch.object(camera, "get_sdp_answer", new=AsyncMock(return_value=None)) as read_answer:
        with pytest.raises(RoborockTimeout):
            await session.negotiate("offer")
        assert read_answer.call_count > 0
    assert session.closed
    assert [call.args[0] for call in mock_rpc_channel.send_command.call_args_list] == [
        RoborockCommand.START_CAMERA_PREVIEW,
        RoborockCommand.SEND_SDP_TO_ROBOT,
        RoborockCommand.STOP_CAMERA_PREVIEW,
    ]


async def test_malformed_answer_closes_preview(session: CameraSession, mock_rpc_channel: AsyncMock) -> None:
    mock_rpc_channel.send_command.side_effect = [["ok"], {"dev_sdp": "not-base64"}, ["ok"]]
    with pytest.raises(RoborockParsingException):
        await session.negotiate("offer")
    assert session.closed
    mock_rpc_channel.send_command.assert_called_with(RoborockCommand.STOP_CAMERA_PREVIEW, params=None)


async def test_cancel_negotiation_closes_preview(
    camera: CameraTrait, session: CameraSession, mock_rpc_channel: AsyncMock
) -> None:
    entered = asyncio.Event()

    async def hang() -> None:
        entered.set()
        await asyncio.Event().wait()

    with patch.object(camera, "get_sdp_answer", new=hang):
        task = asyncio.create_task(session.negotiate("offer"))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert session.closed
    mock_rpc_channel.send_command.assert_called_with(RoborockCommand.STOP_CAMERA_PREVIEW, params=None)


async def test_session_ice_deduplication(session: CameraSession, mock_rpc_channel: AsyncMock) -> None:
    candidate = parse_ice_candidate("candidate:1 1 udp 123 192.0.2.1 1234 typ host", "video", 1)
    encoded = base64.b64encode(json.dumps(candidate.to_signaling_dict()).encode()).decode()
    mock_rpc_channel.send_command.side_effect = [["ok"], _answer_response(), {"dev_ice": [encoded, encoded]}]
    await session.negotiate("offer")
    assert await session.get_ice_candidates() == [candidate]
    mock_rpc_channel.send_command.side_effect = None
    mock_rpc_channel.send_command.return_value = {"dev_ice": [encoded]}
    assert await session.get_ice_candidates() == []
    mock_rpc_channel.send_command.return_value = ["ok"]
    await session.send_ice_candidate(candidate)
    call = mock_rpc_channel.send_command.call_args
    assert call.args == (RoborockCommand.SEND_ICE_TO_ROBOT,)
    assert json.loads(base64.b64decode(call.kwargs["params"]["app_ice"])) == candidate.to_signaling_dict()


async def test_session_ice_polling_window(
    camera: CameraTrait, session: CameraSession, mock_rpc_channel: AsyncMock
) -> None:
    with patch.object(camera, "get_sdp_answer", new=AsyncMock(return_value=CameraSdpDescription("answer", "answer"))):
        await session.negotiate("offer")
    candidate = parse_ice_candidate("candidate:1 1 udp 123 192.0.2.1 1234 typ host")
    with patch.object(camera, "get_ice_candidates", new=AsyncMock(side_effect=[[], [candidate]])) as read_ice:
        iterator = session.ice_candidates(timeout=1)
        assert await anext(iterator) == candidate
        assert read_ice.call_count == 2
        await iterator.aclose()


@pytest.mark.parametrize("method", ["get_ice_candidates", "send_ice_candidate"])
async def test_session_requires_offer(session: CameraSession, mock_rpc_channel: AsyncMock, method: str) -> None:
    mock_rpc_channel.send_command.reset_mock()
    with pytest.raises(RoborockException, match="before"):
        if method == "get_ice_candidates":
            await session.get_ice_candidates()
        else:
            await session.send_ice_candidate(parse_ice_candidate("candidate:1 1 udp 123 192.0.2.1 1234 typ host"))
    mock_rpc_channel.send_command.assert_not_called()


async def test_close_cancels_signaling(camera: CameraTrait, session: CameraSession) -> None:
    entered = asyncio.Event()

    async def hang() -> None:
        entered.set()
        await asyncio.Event().wait()

    with patch.object(camera, "get_turn_server", new=hang):
        task = asyncio.create_task(session.get_turn_server())
        await entered.wait()
        await camera.close()
        with pytest.raises(RoborockException, match="closed"):
            await task
    assert not task.cancelled()
    assert session.closed
    with pytest.raises(RoborockException, match="closed"):
        await camera.start_session("viewer", "1234")
    with pytest.raises(RoborockException, match="closed"):
        await session.get_turn_server()


async def test_context_preserves_original_error(camera: CameraTrait, mock_rpc_channel: AsyncMock) -> None:
    with pytest.raises(ValueError, match="caller failure"):
        async with await camera.start_session("viewer", "1234"):
            mock_rpc_channel.send_command.side_effect = RoborockTimeout("cleanup failed")
            raise ValueError("caller failure")
    mock_rpc_channel.send_command.side_effect = None
    async with await camera.start_session("next-viewer", "1234"):
        pass


async def test_empty_offer_does_not_consume_negotiation(session: CameraSession, mock_rpc_channel: AsyncMock) -> None:
    mock_rpc_channel.send_command.reset_mock()
    with pytest.raises(ValueError, match="cannot be empty"):
        await session.negotiate(" ")
    mock_rpc_channel.send_command.assert_not_called()
    mock_rpc_channel.send_command.side_effect = [["ok"], _answer_response()]
    await session.negotiate("offer")
    mock_rpc_channel.send_command.side_effect = None


async def test_provisional_answer_does_not_finish_negotiation(camera: CameraTrait, session: CameraSession) -> None:
    final = CameraSdpDescription("final-answer", "answer")
    with patch.object(
        camera,
        "get_sdp_answer",
        new=AsyncMock(side_effect=[CameraSdpDescription("provisional-answer", "pranswer"), final]),
    ):
        assert await session.negotiate("offer") == final


async def test_trickle_ice_while_answer_pending(camera: CameraTrait, session: CameraSession) -> None:
    entered = asyncio.Event()
    answer_ready = asyncio.Event()
    candidate = parse_ice_candidate("candidate:1 1 udp 123 192.0.2.1 1234 typ host")

    async def read_answer() -> CameraSdpDescription:
        entered.set()
        await answer_ready.wait()
        return CameraSdpDescription("answer", "answer")

    with (
        patch.object(camera, "get_sdp_answer", new=read_answer),
        patch.object(camera, "send_ice_candidate", new=AsyncMock()) as send_ice,
    ):
        negotiation = asyncio.create_task(session.negotiate("offer"))
        await entered.wait()
        await session.send_ice_candidate(candidate)
        send_ice.assert_awaited_once_with(candidate)
        answer_ready.set()
        await negotiation


async def test_ice_gathering_deadline_cancels_hung_read(camera: CameraTrait, session: CameraSession) -> None:
    with patch.object(camera, "get_sdp_answer", new=AsyncMock(return_value=CameraSdpDescription("answer", "answer"))):
        await session.negotiate("offer")
    cancelled = asyncio.Event()

    async def hang() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    with patch.object(camera, "get_ice_candidates", new=hang):
        assert [item async for item in session.ice_candidates(timeout=0.01)] == []
    assert cancelled.is_set()
    assert not session.closed


async def test_empty_ice_gathering_expires(camera: CameraTrait, session: CameraSession) -> None:
    with patch.object(camera, "get_sdp_answer", new=AsyncMock(return_value=CameraSdpDescription("answer", "answer"))):
        await session.negotiate("offer")
    with patch.object(camera, "get_ice_candidates", new=AsyncMock(return_value=[])) as read_ice:
        assert [item async for item in session.ice_candidates(timeout=0.005)] == []
        assert read_ice.await_count > 0
    await session.close()
    assert [item async for item in session.ice_candidates()] == []


async def test_ice_limit_preserves_unseen_batch(camera: CameraTrait, session: CameraSession) -> None:
    with patch.object(camera, "get_sdp_answer", new=AsyncMock(return_value=CameraSdpDescription("answer", "answer"))):
        await session.negotiate("offer")
    candidates = [parse_ice_candidate(f"candidate:1 1 udp 123 192.0.2.1 {port} typ host") for port in range(1, 258)]
    with patch.object(camera, "get_ice_candidates", new=AsyncMock(return_value=candidates)):
        with pytest.raises(RoborockException, match="candidate limit"):
            await session.get_ice_candidates()
    with patch.object(camera, "get_ice_candidates", new=AsyncMock(return_value=candidates[:256])):
        assert await session.get_ice_candidates() == candidates[:256]


async def test_cleanup_timeout_is_bounded(camera: CameraTrait) -> None:
    session = await camera.start_session("viewer", "1234", timeout=0.01)

    async def hang() -> None:
        await asyncio.Event().wait()

    with patch.object(camera, "stop_preview", new=hang):
        with pytest.raises(RoborockTimeout, match="cleanup timed out"):
            await session.close()
    async with await camera.start_session("next-viewer", "1234"):
        pass


async def test_concurrent_close_stops_once(camera: CameraTrait, session: CameraSession) -> None:
    with patch.object(camera, "stop_preview", new=AsyncMock()) as stop:
        await asyncio.gather(session.close(), session.close())
        stop.assert_awaited_once()


@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_cancel_close_waits_for_cleanup(camera: CameraTrait, session: CameraSession, cleanup_fails: bool) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    async def stop() -> None:
        entered.set()
        await release.wait()
        if cleanup_fails:
            raise RoborockException("Cleanup failed")

    with patch.object(camera, "stop_preview", new=stop):
        task = asyncio.create_task(session.close())
        await entered.wait()
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    async with await camera.start_session("next-viewer", "1234"):
        pass
