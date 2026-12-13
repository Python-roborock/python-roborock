"""A health manager for monitoring MQTT connections to Roborock devices.

We observe a problem where sometimes the MQTT connection appears to be alive but
no messages are being received. To mitigate this, we track consecutive timeouts
and restart the connection if too many timeouts occur in succession.

The broker can also stop delivering a single device's messages while other devices
on the same connection keep working, so consecutive timeouts are also counted per
device. Only a new connection brings the messages back.
"""

import datetime
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from roborock.diagnostics import redact_device_uid

_LOGGER = logging.getLogger(__name__)

# Number of consecutive timeouts before considering the connection unhealthy.
TIMEOUT_THRESHOLD = 3

# We won't restart the session more often than this interval.
RESTART_COOLDOWN = datetime.timedelta(minutes=30)

# A single failing device may simply be offline, which a restart can't fix. After it
# restarts the session, it may restart it again only after this interval, which doubles
# with each restart up to MAX_DEVICE_RESTART_COOLDOWN until the device answers without a
# timeout for a whole interval.
DEVICE_RESTART_COOLDOWN = datetime.timedelta(hours=1)
MAX_DEVICE_RESTART_COOLDOWN = datetime.timedelta(hours=6)


@dataclass
class _DeviceHealth:
    """The MQTT request state of a single device."""

    consecutive_timeouts: int = 0
    last_timeout: datetime.datetime | None = None
    restart_cooldown_start: datetime.datetime | None = None
    restart_cooldown: datetime.timedelta | None = None


def _duration(value: datetime.timedelta) -> datetime.timedelta:
    """Round a duration to whole seconds for logs."""
    return datetime.timedelta(seconds=round(value.total_seconds()))


def _next_restart_cooldown(cooldown: datetime.timedelta | None) -> datetime.timedelta:
    """Return a device's restart cooldown after another restart caused by it."""
    return min(cooldown * 2, MAX_DEVICE_RESTART_COOLDOWN) if cooldown is not None else DEVICE_RESTART_COOLDOWN


class HealthManager:
    """Manager for monitoring the health of MQTT connections.

    This tracks communication timeouts and can trigger restarts of the MQTT
    session if too many timeouts occur in succession, either for a single
    device or across several devices.
    """

    def __init__(
        self,
        restart: Callable[[], Awaitable[None]],
        is_connected: Callable[[], bool] = lambda: True,
    ) -> None:
        """Initialize the health manager.

        Args:
            restart: A callable to restart the MQTT session.
            is_connected: A callable returning whether the session is connected. While it
                isn't, the session is already reconnecting, so timeouts don't restart it.
        """
        self._consecutive_timeouts = 0
        self._timed_out_devices: set[str] = set()
        self._devices: dict[str, _DeviceHealth] = {}
        self._restart = restart
        self._is_connected = is_connected
        self._last_restart: datetime.datetime | None = None

    def _device(self, device_id: str) -> _DeviceHealth:
        """Return the state of a device, creating it on first use."""
        return self._devices.setdefault(device_id, _DeviceHealth())

    def _reset_timeouts(self) -> None:
        """Forget the timeouts counted so far."""
        self._consecutive_timeouts = 0
        self._timed_out_devices.clear()
        for device in self._devices.values():
            device.consecutive_timeouts = 0

    def on_connected(self) -> None:
        """Forget the timeouts counted on a previous connection."""
        self._reset_timeouts()

    async def on_success(self, device_id: str) -> None:
        """Record a successful communication event for a device."""
        self._consecutive_timeouts = 0
        self._timed_out_devices.clear()
        device = self._device(device_id)
        device.consecutive_timeouts = 0
        # A device answering only some requests keeps its cooldown, so it can't restart the session every 30 minutes.
        last_timeout, cooldown = device.last_timeout, device.restart_cooldown
        if cooldown is None or last_timeout is None:
            return
        if datetime.datetime.now(datetime.UTC) - last_timeout >= cooldown:
            device.restart_cooldown_start = None
            device.restart_cooldown = None

    async def on_timeout(self, device_id: str) -> None:
        """Record a timeout event for a device.

        This may trigger a restart of the MQTT session if too many timeouts
        have occurred in succession.
        """
        now = datetime.datetime.now(datetime.UTC)
        device = self._device(device_id)
        device.consecutive_timeouts += 1
        device.last_timeout = now
        cooldown_start, cooldown = device.restart_cooldown_start, device.restart_cooldown
        in_cooldown = cooldown_start is not None and cooldown is not None and now - cooldown_start < cooldown
        # A device in its restart cooldown may be offline, so its timeouts don't implicate the session.
        if not in_cooldown:
            self._consecutive_timeouts += 1
            self._timed_out_devices.add(device_id)

        # Only timeouts from several devices implicate the session itself.
        session_unhealthy = self._consecutive_timeouts >= TIMEOUT_THRESHOLD and len(self._timed_out_devices) > 1
        if not session_unhealthy and device.consecutive_timeouts < TIMEOUT_THRESHOLD:
            return

        device_name = redact_device_uid(device_id)
        if not self._is_connected():
            _LOGGER.debug("Not restarting MQTT session for device %s, it is already reconnecting", device_name)
            return

        since_last = (now - self._last_restart) if self._last_restart else None
        if since_last is not None and since_last < RESTART_COOLDOWN:
            _LOGGER.debug(
                "Not restarting MQTT session for device %s, last restart was %s ago", device_name, _duration(since_last)
            )
            return

        if session_unhealthy:
            reason = f"{self._consecutive_timeouts} timeouts in a row across {len(self._timed_out_devices)} devices"
            # Devices in cooldown didn't count here. The rest may all be offline, so each one backs off
            # as a single failing device would.
            for timed_out in (self._devices[timed_out_id] for timed_out_id in self._timed_out_devices):
                timed_out.restart_cooldown_start = now
                timed_out.restart_cooldown = _next_restart_cooldown(timed_out.restart_cooldown)
        else:
            if in_cooldown and cooldown_start is not None and cooldown is not None:
                _LOGGER.debug(
                    "Not restarting MQTT session for device %s, it may restart it again in %s",
                    device_name,
                    _duration(cooldown_start + cooldown - now),
                )
                return
            device.restart_cooldown_start = now
            device.restart_cooldown = _next_restart_cooldown(cooldown)
            reason = (
                f"device {device_name} timed out {device.consecutive_timeouts} times in a row; "
                f"it may restart the session again in {device.restart_cooldown} if it keeps failing"
            )

        _LOGGER.info(
            "Restarting MQTT session: %s (last restart: %s)",
            reason,
            f"{_duration(since_last)} ago" if since_last is not None else "never",
        )
        # Update the state before awaiting, so timeouts arriving meanwhile don't restart again.
        self._last_restart = now
        self._reset_timeouts()
        await self._restart()


class DeviceHealthManager:
    """Reports the outcome of a single device's MQTT requests to the session's health manager."""

    def __init__(self, health_manager: HealthManager, device_id: str) -> None:
        """Initialize the device health manager."""
        self._health_manager = health_manager
        self._device_id = device_id

    async def on_success(self) -> None:
        """Record a successful communication event."""
        await self._health_manager.on_success(self._device_id)

    async def on_timeout(self) -> None:
        """Record a timeout event."""
        await self._health_manager.on_timeout(self._device_id)
