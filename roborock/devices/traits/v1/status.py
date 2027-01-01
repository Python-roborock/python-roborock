import asyncio
import dataclasses
import logging
from functools import cached_property
from typing import Any, TypeVar

from roborock import (
    CleaningMode,
    CleanRoutes,
    RoborockDockErrorCode,
    RoborockDockState,
    RoborockErrorCode,
    StatusV2,
    VacuumModes,
    WaterModes,
    get_clean_modes,
    get_clean_routes,
    get_clean_sequence_parameters,
    get_cleaning_mode_options,
    get_cleaning_mode_parameters,
    get_current_cleaning_mode,
    get_dock_state,
    get_water_mode_mapping,
    get_water_modes,
    get_water_slide_mode_name,
    resolve_cleaning_mode,
)
from roborock.data.containers import RoborockBase
from roborock.devices.traits.common import DpsDataConverter, TraitUpdateListener
from roborock.exceptions import RoborockException
from roborock.protocols.v1_protocol import RpcNotification
from roborock.roborock_message import RoborockDataProtocol
from roborock.roborock_typing import RoborockCommand

from . import common
from .device_features import DeviceFeaturesTrait

_LOGGER = logging.getLogger(__name__)

_K = TypeVar("_K")
_DPS_CONVERTER = DpsDataConverter.from_dataclass(StatusV2)
_STATUS_FIELD_TYPES: dict[str, Any] = {field.name: field.type for field in dataclasses.fields(StatusV2)}

# Delay before reading status back after a fan power or water mode push. The
# robot never pushes the mop mode, so a read-back is needed to get it right.
_STATUS_REFRESH_DELAY = 1.0

# Non-slider codes that water-slide devices report as valid (custom and smart mode).
_WATER_MODE_CODES_KEPT = frozenset({WaterModes.CUSTOMIZED.code, WaterModes.SMART_MODE.code})


def _drop_unresolvable_water_level(data: dict[_K, Any], key: _K) -> dict[_K, Any]:
    """Return the pushed data without a water code a water-slide device cannot name.

    Water-slide devices push legacy codes (201-203, 208) that get_status never
    returns. Only slider codes, off, smart water, smart mode and custom are kept.
    """
    if key not in data:
        return data
    # The pushed value is raw JSON, so narrow it to an integer before resolving it.
    raw = data[key]
    code: int | None = None
    if isinstance(raw, int) and not isinstance(raw, bool):
        code = raw
    elif isinstance(raw, str):
        try:
            code = int(raw)
        except ValueError:
            code = None
    if code is not None and (code in _WATER_MODE_CODES_KEPT or get_water_slide_mode_name(code) is not None):
        return data
    return {k: v for k, v in data.items() if k != key}


def _extract_status_fields(notification: RpcNotification) -> dict[str, Any] | None:
    """Extract raw StatusV2 fields from a V1 JSON-RPC push notification."""
    params = notification.params
    if notification.method == "event.status":
        props = params[0] if isinstance(params, list) and params else params
        return props if isinstance(props, dict) else None
    if notification.method == "props":
        return params if isinstance(params, dict) else None
    if notification.method == "event.error_code":
        if isinstance(params, list) and params and isinstance(params[0], int) and not isinstance(params[0], bool):
            return {"error_code": params[0]}
        return None
    _LOGGER.debug("Ignoring unsupported V1 RPC notification method: %s", notification.method)
    return None


class StatusTrait(StatusV2, common.V1TraitMixin, TraitUpdateListener):
    """Trait for managing the status of Roborock devices.

    The StatusTrait gives you the access to the state of a Roborock vacuum.
    The various attribute options on state change per each device.
    Values like fan speed, mop mode, etc. have different options for every device
    and are dynamically determined.

    Usage:
        Before accessing status properties, you should call `refresh()` to fetch
        the latest data from the device. You must pass in the device feature trait
        to this trait so that the dynamic attributes can be pre-determined.

    The current dynamic attributes are:
    - Fan Speed
    - Water Mode
    - Mop Route
    - Cleaning order (``seq_type``, reported as ``CleaningMode.VAC_THEN_MOP``)

    You should use the _options version of the attribute to know which are
    supported for your device (i.e. fan_speed_options)
    Then you can use the _mapping to convert an int value to the actual Enum.
    (i.e. fan_speed_mapping)
    You can use the _name property to get the str value of the enum. (i.e. fan_speed_name)

    """

    command = RoborockCommand.GET_STATUS
    converter = common.DefaultConverter(StatusV2)

    def __init__(self, device_feature_trait: DeviceFeaturesTrait, region: str | None = None) -> None:
        """Initialize the StatusTrait."""
        super().__init__()
        TraitUpdateListener.__init__(self, logger=_LOGGER)
        self._device_features_trait = device_feature_trait
        self._region = region
        # A single task serializes the status read-backs after pushes; the flag
        # records that a push still needs one. The task reference is kept so it
        # is not garbage collected and can be cancelled in close().
        self._status_refresh_needed = False
        self._status_refresh_task: asyncio.Task[None] | None = None

    def close(self) -> None:
        """Cancel any pending or running status read-back."""
        self._status_refresh_needed = False
        if self._status_refresh_task:
            self._status_refresh_task.cancel()
            self._status_refresh_task = None

    @property
    def dock_state(self) -> RoborockDockState:
        """Return the feature-aware dock state used by the Roborock app."""
        return get_dock_state(
            state=self.state,
            battery=self.battery,
            charge_status=self.charge_status,
            is_supported_valley_electricity=self._device_features_trait.is_supported_valley_electricity,
        )

    @property
    def is_battery_charging(self) -> bool:
        """Return whether the battery is actively charging."""
        return self.dock_state == RoborockDockState.charging

    @cached_property
    def fan_speed_options(self) -> list[VacuumModes]:
        return get_clean_modes(self._device_features_trait)

    @cached_property
    def fan_speed_mapping(self) -> dict[int, str]:
        return {fan.code: fan.value for fan in self.fan_speed_options}

    @cached_property
    def water_mode_options(self) -> list[WaterModes]:
        return get_water_modes(self._device_features_trait)

    @cached_property
    def water_mode_mapping(self) -> dict[int, str]:
        return get_water_mode_mapping(self._device_features_trait)

    @cached_property
    def mop_route_options(self) -> list[CleanRoutes]:
        return get_clean_routes(self._device_features_trait, self._region or "us")

    @cached_property
    def mop_route_mapping(self) -> dict[int, str]:
        return {route.code: route.display_name for route in self.mop_route_options}

    @cached_property
    def cleaning_mode_options(self) -> list[CleaningMode]:
        return get_cleaning_mode_options(self._device_features_trait)

    @property
    def fan_speed_name(self) -> str | None:
        if self.fan_power is None:
            return None
        return self.fan_speed_mapping.get(self.fan_power)

    @property
    def water_mode_name(self) -> str | None:
        if self.water_box_mode is None:
            return None
        if self._device_features_trait.is_water_slide_mode_supported:
            return get_water_slide_mode_name(self.water_box_mode)
        return self.water_mode_mapping.get(self.water_box_mode)

    @property
    def mop_route_name(self) -> str | None:
        if self.mop_mode is None:
            return None
        return self.mop_route_mapping.get(self.mop_mode)

    @property
    def current_cleaning_mode(self) -> CleaningMode | None:
        return get_current_cleaning_mode(
            clean_mode=self.fan_power,
            water_mode=self.water_box_mode,
            mop_mode=self.mop_mode,
            features=self._device_features_trait,
            seq_type=self.seq_type,
        )

    @property
    def current_cleaning_mode_name(self) -> str | None:
        if (cleaning_mode := self.current_cleaning_mode) is None:
            return None
        return cleaning_mode.value

    async def set_cleaning_mode(self, cleaning_mode: str | CleaningMode) -> None:
        """Set the preferred high-level cleaning mode for the device.

        On devices that support clean then mop, the cleaning order is part of the
        mode. Like the app, a change that may touch the order is sent as a single
        ``app_set_clean_sequence_type`` request, which carries the motor settings
        too: it enables the order for ``CleaningMode.VAC_THEN_MOP`` and clears it
        for the other modes, unless the device already reports it off.
        ``CUSTOM`` and ``SMART_MODE`` only write the motor settings.
        """
        mode = resolve_cleaning_mode(cleaning_mode)
        if not self._sets_clean_sequence(mode):
            motor_params = get_cleaning_mode_parameters(mode, self._device_features_trait)
            await self.rpc_channel.send_command(RoborockCommand.SET_CLEAN_MOTOR_MODE, params=motor_params)
            return
        sequence_params = get_clean_sequence_parameters(mode, self._device_features_trait)
        await self.rpc_channel.send_command(RoborockCommand.APP_SET_CLEAN_SEQUENCE_TYPE, params=sequence_params)
        # The request sets all of these at once, so listeners must see them change together.
        self.fan_power = sequence_params["fan_power"]
        self.water_box_mode = sequence_params["water_box_mode"]
        if "mop_mode" in sequence_params:
            self.mop_mode = sequence_params["mop_mode"]
        self.seq_type = sequence_params["type"]
        self._notify_update()

    def _sets_clean_sequence(self, mode: CleaningMode) -> bool:
        """Whether switching to ``mode`` goes through the cleaning order request."""
        if not self._device_features_trait.is_clean_then_mop_mode_supported:
            return False
        # Their placeholder codes are not known to be accepted by the sequence request,
        # and they are reported ahead of the order, so the order can stay as it is.
        if mode in (CleaningMode.CUSTOM, CleaningMode.SMART_MODE):
            return False
        # An order that has not been loaded yet (None) may be on, so only a known 0 is skipped.
        return mode == CleaningMode.VAC_THEN_MOP or self.seq_type != 0

    async def resolve_error(self, error_code: int | None = None) -> None:
        """Resolve an error, like tapping "Resolved" in the Roborock app.

        Without an explicit code this resolves the current dock error if there is one,
        otherwise the current robot error. A dock error such as water_empty stays latched
        on the device until it is resolved, even after the cause has been fixed. Error
        codes this library does not recognize are not resolved automatically.
        """
        if error_code is None:
            if self.dock_error_status and self.dock_error_status != RoborockDockErrorCode.unknown:
                error_code = int(self.dock_error_status)
            elif self.error_code and self.error_code != RoborockErrorCode.unknown:
                error_code = int(self.error_code)
            else:
                return
        await self.rpc_channel.send_command(RoborockCommand.RESOLVE_ERROR, params={"error_code": error_code})
        await self.refresh()

    def update_from_dps(self, decoded_dps: dict[RoborockDataProtocol, Any]) -> None:
        """Update the trait from data protocol push message data.

        This handles unsolicited status updates pushed by the device
        via RoborockDataProtocol codes (e.g. STATE=121, BATTERY=122).

        A push of the fan power or water mode also schedules a debounced status
        read-back, since the device never pushes the mop mode. This needs a
        running event loop.
        """
        # Decide on the raw push, before the water code filter below rebinds it.
        needs_read_back = (
            RoborockDataProtocol.FAN_POWER in decoded_dps or RoborockDataProtocol.WATER_BOX_MODE in decoded_dps
        )
        # Water-slide devices push legacy codes (e.g. 201-203, 208) while get_status
        # returns slider codes, so a pushed legacy code would overwrite the real value.
        if self._device_features_trait.is_water_slide_mode_supported:
            decoded_dps = _drop_unresolvable_water_level(decoded_dps, RoborockDataProtocol.WATER_BOX_MODE)
        if _DPS_CONVERTER.update_from_dps(self, decoded_dps):
            self._notify_update()
        if needs_read_back:
            self._schedule_status_refresh()

    def update_from_rpc_notification(self, notification: RpcNotification) -> None:
        """Update the trait from a V1 JSON-RPC push notification (DPS 102).

        Older V1 firmware (e.g. Roborock S6) pushes status changes via
        ``event.status``, ``props``, and ``event.error_code`` notifications
        instead of flat numeric DPS keys.
        """
        raw_fields = _extract_status_fields(notification)
        if not raw_fields:
            return
        needs_read_back = "fan_power" in raw_fields or "water_box_mode" in raw_fields
        if self._device_features_trait.is_water_slide_mode_supported:
            raw_fields = _drop_unresolvable_water_level(raw_fields, "water_box_mode")
        conversions = RoborockBase.convert_dict(
            _STATUS_FIELD_TYPES,
            {key: value for key, value in raw_fields.items() if value is not None},
        )
        changed = False
        for field_name, value in conversions.items():
            if getattr(self, field_name) != value:
                setattr(self, field_name, value)
                changed = True
        if changed:
            self._notify_update()
        if needs_read_back:
            self._schedule_status_refresh()

    def _schedule_status_refresh(self) -> None:
        """Request a debounced status read-back, starting the worker if it is idle."""
        self._status_refresh_needed = True
        # At most one read-back per delay window, and never two at once.
        if self._status_refresh_task and not self._status_refresh_task.done():
            return
        # Look up the loop first so a missing loop raises before a coroutine is created.
        loop = asyncio.get_running_loop()
        self._status_refresh_task = loop.create_task(self._refresh_status_after_push())

    async def _refresh_status_after_push(self) -> None:
        """Read status back after a short delay to pick up values that are not pushed."""
        while self._status_refresh_needed:
            await asyncio.sleep(_STATUS_REFRESH_DELAY)
            # Clear before reading so a push during the read-back requests another one.
            self._status_refresh_needed = False
            try:
                await self.refresh_and_notify()
            except RoborockException as err:
                _LOGGER.warning("Failed to refresh status after a push: %s", err)

    async def refresh_and_notify(self) -> None:
        """Refresh the status and notify update listeners if any value changed."""
        before = self.as_dict()
        await self.refresh()
        if self.as_dict() != before:
            self._notify_update()
