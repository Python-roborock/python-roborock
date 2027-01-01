"""Camera control and WebRTC signaling through the existing V1 RPC channel."""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import suppress
from types import TracebackType
from typing import Self, TypeVar

from roborock.data.camera import CameraIceCandidate, CameraQuality, CameraSdpDescription, CameraTurnServer
from roborock.exceptions import RoborockException, RoborockParsingException, RoborockTimeout
from roborock.protocols.camera_signaling import (
    decode_ice_candidates,
    decode_sdp_answer,
    encode_ice_candidate,
    encode_sdp_offer,
    hash_camera_password,
)
from roborock.protocols.v1_protocol import ParamsType, V1RpcChannel
from roborock.roborock_typing import RoborockCommand

_T = TypeVar("_T")


def _positive_seconds(value: float) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Camera timing values must be finite and positive")


class CameraTrait:
    """Control a camera session without owning a WebRTC connection.

    Use ``start_session`` for managed offer/answer negotiation and ICE exchange.
    The low-level methods remain available for callers that own the lifecycle.
    Only one viewer can use the robot's camera at a time; neither API owns media.
    """

    requires_feature = "is_video_monitor_supported"
    # Use one existing channel strategy so a rejected PIN is not retried via
    # local/cloud fallback. Local camera signaling can be exposed separately.
    mqtt_rpc_channel = True

    def __init__(self) -> None:
        """Initialize the trait; device discovery supplies its RPC channel."""
        self._rpc_channel: V1RpcChannel | None = None
        self._session: CameraSession | None = None
        self._closed = False

    @property
    def rpc_channel(self) -> V1RpcChannel:
        """Return the channel supplied by the device."""
        if self._rpc_channel is None:
            raise RoborockException("Camera trait has no RPC channel")
        return self._rpc_channel

    async def check_password(self, password: str) -> None:
        """Check PIN/pattern digits, raising if rejected; never retry a bad PIN."""
        await self._send_ack(RoborockCommand.CHECK_HOMESEC_PASSWORD, {"password": hash_camera_password(password)})

    async def start_preview(self, client_id: str, password: str, quality: CameraQuality = CameraQuality.HD) -> None:
        """Start preview using PIN/pattern digits and a caller-owned session ID."""
        if not client_id.strip():
            raise ValueError("Camera client ID cannot be empty")
        await self._send_ack(
            RoborockCommand.START_CAMERA_PREVIEW,
            {"client_id": client_id, "quality": quality.value, "password": hash_camera_password(password)},
        )

    async def stop_preview(self) -> None:
        """Stop the active preview; the command is not scoped to a client ID."""
        await self._send_ack(RoborockCommand.STOP_CAMERA_PREVIEW)

    async def set_quality(self, quality: CameraQuality) -> None:
        """Switch the active preview's video quality."""
        await self._send_ack(RoborockCommand.SWITCH_VIDEO_QUALITY, {"quality": quality.value})

    async def get_turn_server(self) -> CameraTurnServer:
        """Fetch ephemeral TURN credentials without retaining them on the trait."""
        response = await self.rpc_channel.send_command(RoborockCommand.GET_TURN_SERVER)
        try:
            if not isinstance(response, dict | list):
                raise TypeError("Expected a TURN response object or list")
            return CameraTurnServer.from_dict(response)
        except (TypeError, ValueError):
            # TURN parser errors may include credentials or URLs supplied by firmware.
            raise RoborockParsingException(
                trait_name=type(self).__name__,
                command=RoborockCommand.GET_TURN_SERVER,
                payload={"type": type(response).__name__},
                inner_error="Invalid TURN server response",
            ) from None

    async def send_sdp_offer(self, sdp: str) -> None:
        """Send an SDP offer, preserving its line endings."""
        await self._send_ack(RoborockCommand.SEND_SDP_TO_ROBOT, {"app_sdp": encode_sdp_offer(sdp)})

    async def get_sdp_answer(self) -> CameraSdpDescription | None:
        """Fetch once; return None while the robot reports ``retry``."""
        response = await self.rpc_channel.send_command(RoborockCommand.GET_DEVICE_SDP)
        if not isinstance(response, str | dict | list):
            raise RoborockParsingException(
                trait_name=type(self).__name__,
                command=RoborockCommand.GET_DEVICE_SDP,
                payload={"type": type(response).__name__},
                inner_error="Expected an SDP response object, list or string",
            )
        return decode_sdp_answer(response)

    async def send_ice_candidate(self, candidate: CameraIceCandidate) -> None:
        """Send one local ICE candidate, including its media identifiers."""
        await self._send_ack(RoborockCommand.SEND_ICE_TO_ROBOT, {"app_ice": encode_ice_candidate(candidate)})

    async def get_ice_candidates(self) -> list[CameraIceCandidate]:
        """Fetch remote ICE candidates once; the caller handles deduplication."""
        response = await self.rpc_channel.send_command(RoborockCommand.GET_DEVICE_ICE)
        if not isinstance(response, str | dict | list):
            raise RoborockParsingException(
                trait_name=type(self).__name__,
                command=RoborockCommand.GET_DEVICE_ICE,
                payload={"type": type(response).__name__},
                inner_error="Expected an ICE response object, list or string",
            )
        return decode_ice_candidates(response)

    async def start_voice_chat(self) -> None:
        """Enable the robot's microphone for the active WebRTC session."""
        await self._send_ack(RoborockCommand.START_VOICE_CHAT)

    async def stop_voice_chat(self) -> None:
        """Stop voice chat for the active session."""
        await self._send_ack(RoborockCommand.STOP_VOICE_CHAT)

    async def _send_ack(self, command: RoborockCommand, params: ParamsType = None) -> None:
        response = await self.rpc_channel.send_command(command, params=params)
        # decode_rpc_response normalizes a bare "ok" to {}; other firmware
        # sends ["ok"]. Do not treat arbitrary result dictionaries as success.
        if response not in ({}, ["ok"]):
            raise RoborockException(f"Camera command {command.value} was not accepted")

    async def start_session(
        self,
        client_id: str,
        password: str,
        quality: CameraQuality = CameraQuality.HD,
        *,
        timeout: float = 15,
        poll_interval: float = 0.5,
    ) -> CameraSession:
        """Start one managed preview; the caller supplies the WebRTC peer.

        A rejected, cancelled or timed-out start is never retried or followed by
        a global stop. A timed-out start may have activated preview on the robot.
        """
        _positive_seconds(timeout)
        _positive_seconds(poll_interval)
        if self._closed:
            raise RoborockException("Camera trait is closed")
        if self._session is not None:
            raise RoborockException("A managed camera session is already active")
        session = CameraSession(self, timeout, poll_interval)
        self._session = session

        async def start() -> None:
            await self.start_preview(client_id, password, quality)
            session._preview_started = True

        started = False
        try:
            await session._run(start)
            started = True
            return session
        finally:
            if not started:
                with suppress(RoborockException):
                    await session.close()

    async def close(self) -> None:
        """Cancel managed signaling and stop its preview before channel teardown."""
        self._closed = True
        if self._session is not None:
            await self._session.close()


class CameraSession:
    """One managed preview, usable as an async context manager.

    Obtain instances from ``CameraTrait.start_session``. Fetch TURN settings
    before creating the caller's peer, then pass its offer to ``negotiate``.
    Media flows directly between that peer and the robot (or TURN relay).
    """

    def __init__(self, camera: CameraTrait, timeout: float, poll_interval: float) -> None:
        self._camera = camera
        self._timeout = timeout
        self._poll_interval = poll_interval
        self._preview_started = False
        self._offer_started = False
        self._offer_sent = False
        self._negotiated = False
        self._closed = False
        self._operations: set[asyncio.Task[object]] = set()
        self._close_task: asyncio.Task[None] | None = None
        self._seen_ice: set[tuple[str, str, int]] = set()

    @property
    def closed(self) -> bool:
        """Return whether this session is closing or closed."""
        return self._closed

    async def __aenter__(self) -> Self:
        self._check_open()
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        if exc_type is None:
            await self.close()
        else:
            with suppress(RoborockException):
                await self.close()

    async def get_turn_server(self) -> CameraTurnServer:
        """Fetch ephemeral ICE configuration for the caller's WebRTC peer."""
        return await self._run(self._camera.get_turn_server)

    async def negotiate(self, sdp_offer: str) -> CameraSdpDescription:
        """Send one offer and poll for its answer within the session timeout.

        No offer or authentication retries are performed. Failure or cancellation
        after preview starts closes the session before propagating the error.
        """
        self._check_open()
        if not sdp_offer.strip():
            raise ValueError("Camera SDP offer cannot be empty")
        if self._offer_started:
            raise RoborockException("Camera session already has an offer")
        self._offer_started = True
        negotiated = False
        try:
            answer = await self._run(lambda: self._negotiate(sdp_offer))
            self._negotiated = True
            negotiated = True
            return answer
        finally:
            if not negotiated:
                with suppress(RoborockException):
                    await self.close()

    async def _negotiate(self, sdp_offer: str) -> CameraSdpDescription:
        await self._camera.send_sdp_offer(sdp_offer)
        self._offer_sent = True
        while True:
            if (answer := await self._camera.get_sdp_answer()) is not None and answer.type == "answer":
                return answer
            await asyncio.sleep(self._poll_interval)

    async def send_ice_candidate(self, candidate: CameraIceCandidate) -> None:
        """Forward a local candidate, including while the answer is pending."""
        self._check_open()
        if not self._offer_sent:
            raise RoborockException("Send a camera SDP offer before ICE candidates")
        await self._run(lambda: self._camera.send_ice_candidate(candidate))

    async def get_ice_candidates(self) -> list[CameraIceCandidate]:
        """Fetch once and return previously unseen remote candidates."""
        self._check_open()
        if not self._negotiated:
            raise RoborockException("Negotiate the camera session before reading ICE candidates")
        candidates = await self._run(self._camera.get_ice_candidates)
        unseen: dict[tuple[str, str, int], CameraIceCandidate] = {}
        for candidate in candidates:
            key = (
                candidate.to_sdp(),
                candidate.sdp_mid if candidate.sdp_mid is not None else "0",
                candidate.sdp_mline_index if candidate.sdp_mline_index is not None else 0,
            )
            if key not in self._seen_ice:
                unseen[key] = candidate
        # Reject oversized batches atomically so no unseen candidates are lost.
        if len(self._seen_ice) + len(unseen) > 256:
            raise RoborockException("Camera session exceeded the remote ICE candidate limit")
        self._seen_ice.update(unseen)
        return list(unseen.values())

    async def ice_candidates(self, *, timeout: float = 30) -> AsyncGenerator[CameraIceCandidate]:
        """Poll unique remote candidates for a bounded gathering window.

        The caller owns iteration; this creates no background polling task.
        An empty poll is not an end-of-candidates signal.
        """
        _positive_seconds(timeout)
        deadline = asyncio.get_running_loop().time() + timeout
        while not self.closed:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return
            try:
                async with asyncio.timeout(remaining):
                    candidates = await self.get_ice_candidates()
            except TimeoutError:
                return
            for candidate in candidates:
                yield candidate
            await asyncio.sleep(min(self._poll_interval, max(0, deadline - asyncio.get_running_loop().time())))

    def _check_open(self) -> None:
        if self._closed:
            raise RoborockException("Camera session is closed")

    async def _run(self, operation: Callable[[], Awaitable[_T]]) -> _T:
        self._check_open()

        async def bounded() -> _T:
            try:
                async with asyncio.timeout(self._timeout):
                    return await operation()
            except TimeoutError:
                raise RoborockTimeout("Camera signaling timed out") from None

        task = asyncio.create_task(bounded())
        self._operations.add(task)
        try:
            result = await task
            self._check_open()
            return result
        except asyncio.CancelledError:
            # close() cancels the operation, not its caller; only propagate the caller's own cancellation.
            caller = asyncio.current_task()
            if self._closed and caller is not None and not caller.cancelling():
                raise RoborockException("Camera session is closed") from None
            raise
        finally:
            self._operations.discard(task)

    async def close(self) -> None:
        """Cancel in-flight operations and stop this preview exactly once."""
        if self._close_task is None:
            self._closed = True
            self._close_task = asyncio.create_task(self._close())
        try:
            await asyncio.shield(self._close_task)
        except asyncio.CancelledError:
            with suppress(RoborockException):
                await self._close_task
            raise

    async def _close(self) -> None:
        try:
            operations = tuple(self._operations)
            for task in operations:
                task.cancel()
            await asyncio.gather(*operations, return_exceptions=True)
            if self._preview_started:
                try:
                    async with asyncio.timeout(self._timeout):
                        await self._camera.stop_preview()
                except TimeoutError:
                    raise RoborockTimeout("Camera preview cleanup timed out") from None
        finally:
            self._seen_ice.clear()
            if self._camera._session is self:
                self._camera._session = None
