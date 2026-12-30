"""Zeo command trait"""

from collections.abc import Awaitable, Callable
from typing import Any

from roborock.data.zeo.zeo_containers import (
    ZeoCustomMode,
    ZeoDryerCustomMode,
    ZeoStartParams,
)
from roborock.devices.rpc.a01_channel import send_decoded_command
from roborock.devices.traits.a01.settings import FeaturesFn, ZeoSettingTrait, build_param_dps
from roborock.devices.transport.mqtt_channel import MqttChannel
from roborock.mqtt.session import MqttQos
from roborock.roborock_message import RoborockZeoProtocol

CustomModeFn = Callable[[], Awaitable[ZeoCustomMode | ZeoDryerCustomMode | None]]

_FEATURE_GATED_DPS: dict[RoborockZeoProtocol, tuple[str, str]] = {
    RoborockZeoProtocol.ION_DEODORIZATION: ("ion_deodorization", "ion_deodorization"),
    RoborockZeoProtocol.WASH_DRY_LINKED: ("wash_dry_linkage", "wash_dry_linked"),
}


class ZeoCommandTrait:
    """Trait for sending commands to Zeo devices."""

    def __init__(
        self,
        *,
        channel: MqttChannel,
        settings: ZeoSettingTrait,
        features: FeaturesFn,
        custom_mode: CustomModeFn,
    ) -> None:
        """Initialize the command trait.

        ``settings`` is the shared :class:`ZeoSettingTrait` holding typed
        device state (the single source of truth for auto-dosing and
        feature-gated values). ``features`` returns the (lazily loaded) feature
        bits. ``custom_mode`` reads and decodes the device's saved custom
        programme (DP 222) for :meth:`start_with_custom_mode`.
        """

        self._channel = channel
        self._settings = settings
        self._features = features
        self._custom_mode = custom_mode

    async def start_with(self, params: ZeoStartParams) -> None:
        """Start the device with the given programme parameters.

        This is the primary start API: the caller needs to provide the
        parameters like mode/program/options/etc.
        """
        dps: dict[RoborockZeoProtocol, Any] = {RoborockZeoProtocol.START: 1}
        dps.update(build_param_dps(params))
        dps.update(self._build_auto_dosing_dps())
        dps.update(self._build_feature_gated_dps(params))
        await send_decoded_command(
            self._channel,
            dps,
            qos=MqttQos.AT_LEAST_ONCE,
            value_encoder=lambda x: x,
        )

    def _build_auto_dosing_dps(self) -> dict[RoborockZeoProtocol, Any]:
        """Map the settings' auto-dosing toggles to wire DPs (211/212).

        Both values are integers 1/0;
        ``None`` (e.g. dryers) is omitted.
        """
        settings = self._settings
        dps: dict[RoborockZeoProtocol, Any] = {}
        if settings.auto_detergent is not None:
            dps[RoborockZeoProtocol.DETERGENT_SET] = 1 if settings.auto_detergent else 0
        if settings.auto_softener is not None:
            dps[RoborockZeoProtocol.SOFTENER_SET] = 1 if settings.auto_softener else 0
        return dps

    def _build_feature_gated_dps(
        self, params: ZeoStartParams, *, include_wash_dry_linked: bool = True
    ) -> dict[RoborockZeoProtocol, Any]:
        """Map caller-supplied feature-gated booleans to wire DPs (255/258).

        The value comes from ``params`` (the programme's config
        ``defaultIonStatus`` / UI ``wash_dry_linked`` state), not from the
        device's echo; ``None`` omits the DP. The feature bit only gates
        whether the DP is sent at all. Requesting a gated option before the
        device capabilities are loaded raises :class:`ValueError` rather than
        silently dropping the option.
        """
        features = self._features()
        dps: dict[RoborockZeoProtocol, Any] = {}
        for dp, (feature_name, field_name) in _FEATURE_GATED_DPS.items():
            if dp is RoborockZeoProtocol.WASH_DRY_LINKED and not include_wash_dry_linked:
                continue
            value = getattr(params, field_name)
            if value is None:
                continue
            if features is None:
                raise ValueError("Device capabilities are not loaded yet; call start() first")
            if getattr(features, feature_name, False):
                dps[dp] = 1 if value else 0
        return dps

    async def start_with_custom_mode(self) -> None:
        """Start the device using its saved custom programme.

        Reads the device's custom programme (DP 222, see
        :meth:`ZeoApi.get_custom_mode`) and starts with those parameters.

        Raises :class:`ValueError` when the device has no saved custom
        programme.
        """
        custom = await self._custom_mode()
        if custom is None:
            raise ValueError("Device has no saved custom programme (DP 222)")
        params = _custom_mode_to_start_params(custom)
        await self.start_with(params)

    async def preset_with(self, params: ZeoStartParams, minutes: int) -> None:
        """Schedule a delayed start with full programme parameters.

        ``COUNTDOWN`` (DP 217) is the **last** DP in the payload,
        and its value is the integer number of minutes.

        When *minutes* is ``<= 0`` only ``COUNTDOWN=0`` is sent to cancel an
        existing schedule (the sole case that is a single-DP command).

        Device behavior note: a ``COUNTDOWN`` value **> 30** is required to
        enter the delay-start countdown state. Smaller values (e.g. 20) cause
        the machine to start immediately instead. The caller is responsible
        for ensuring *minutes* satisfies this constraint.
        """
        if minutes <= 0:
            cancel_dps: dict[RoborockZeoProtocol, Any] = {RoborockZeoProtocol.COUNTDOWN: 0}
            await send_decoded_command(
                self._channel,
                cancel_dps,
                qos=MqttQos.AT_LEAST_ONCE,
                value_encoder=lambda x: x,
            )
            return
        dps: dict[RoborockZeoProtocol, Any] = {RoborockZeoProtocol.START: 1}
        dps.update(build_param_dps(params))
        dps.update(self._build_auto_dosing_dps())
        dps.update(self._build_feature_gated_dps(params, include_wash_dry_linked=False))
        dps[RoborockZeoProtocol.COUNTDOWN] = minutes
        await send_decoded_command(
            self._channel,
            dps,
            qos=MqttQos.AT_LEAST_ONCE,
            value_encoder=lambda x: x,
        )

    async def pause(self) -> None:
        """Pause the current programme (DP 201 = 1)."""
        await self._send_control(RoborockZeoProtocol.PAUSE, 1)

    async def resume(self) -> None:
        """Start/continue a paused programme (DP 200 = 1).

        Only works while the device is powered on.
        """
        await self._send_control(RoborockZeoProtocol.START, 1)

    async def stop(self) -> None:
        """Stop the current programme (DP 200 = 0)."""
        await self._send_control(RoborockZeoProtocol.START, 0)

    async def shutdown(self) -> None:
        """Power off the device (DP 202 = 1).

        Only works while the device is powered on.
        """
        await self._send_control(RoborockZeoProtocol.SHUTDOWN, 1)

    async def _send_control(self, dp: RoborockZeoProtocol, value: int) -> None:
        """Send a single-DP control command with at-least-once delivery."""
        await send_decoded_command(
            self._channel,
            {dp: value},
            qos=MqttQos.AT_LEAST_ONCE,
            value_encoder=lambda x: x,
        )


def _custom_mode_to_start_params(
    custom: ZeoCustomMode | ZeoDryerCustomMode,
) -> ZeoStartParams:
    """Convert a decoded custom programme into :class:`ZeoStartParams`.

    Washer and dryer custom modes carry the same fields (program, mode,
    drying_mode, drying_method, steam_volume) plus wash-only fields
    (temperature, rinse, spin, soak, dry_and_care) on the washer layout.
    ``total_time_min`` maps to ``total_time`` (the timed-program duration).
    """
    return ZeoStartParams(
        mode=custom.mode,
        program=custom.program,
        temperature=getattr(custom, "temperature", None),
        rinse=getattr(custom, "rinse", None),
        spin=getattr(custom, "spin", None),
        drying_mode=custom.drying_mode,
        drying_method=getattr(custom, "drying_method", None),
        steam_volume=custom.steam_volume,
        total_time=custom.total_time_min or None,
        soak=getattr(custom, "soak", None),
        dry_and_care=getattr(custom, "dry_and_care", None),
    )
