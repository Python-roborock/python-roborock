"""Typed writable state and setters for Zeo (washing machine / dryer) devices.

This module provides ``ZeoSettingTrait``, a single typed trait holding the
*writable* state of a Zeo device (mode, programme, wash/dry parameters,
auto-dosing, switches) plus its typed setters. The trait is shared across
washers and dryers: washers expose wash parameters (temperature, rinse, spin,
drying mode, soak, dry care) and dryers expose drying parameters (drying
method, steam volume). Fields that a given device family does not support
simply remain ``None``.

Read-only device state (state code, errors, timers, tank levels, ...) lives
in :mod:`roborock.devices.traits.a01.status` (``ZeoStatusTrait``).
"""

import datetime
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from roborock.data.containers import RoborockBase
from roborock.data.zeo.zeo_code_mappings import (
    ZeoDetergentExpansionType,
    ZeoDetergentType,
    ZeoDryAndCare,
    ZeoDryingMethod,
    ZeoDryingMode,
    ZeoMode,
    ZeoProgram,
    ZeoRinse,
    ZeoSoak,
    ZeoSoftenerExpansionType,
    ZeoSoftenerType,
    ZeoSpin,
    ZeoSteamVolume,
    ZeoTemperature,
)
from roborock.data.zeo.zeo_containers import ZeoSoundPackageInfo, ZeoStartParams
from roborock.devices.rpc.a01_channel import send_decoded_command
from roborock.devices.traits.a01.device_feature import (
    ZeoFeatures,
    is_addition_type_control_auto_addition,
    is_hyperion_halia_hera,
    supports_uv_light,
)
from roborock.devices.traits.common import DpsDataConverter, TraitUpdateListener
from roborock.devices.transport.mqtt_channel import MqttChannel
from roborock.mqtt.session import MqttQos
from roborock.roborock_message import RoborockZeoProtocol

_LOGGER = logging.getLogger(__name__)

FeaturesFn = Callable[[], ZeoFeatures | None]

# Map ZeoStartParams field names to their DP ids.
# Field → DP ordering follows the order
# (wash branch): Start, Mode, Program, Soak, Temperature, Rinse, Spin,
# DryingMode, DryCareMode, DryingMethod, SteamVolume.
_FIELD_TO_DP: dict[str, RoborockZeoProtocol] = {
    "mode": RoborockZeoProtocol.MODE,
    "program": RoborockZeoProtocol.PROGRAM,
    "soak": RoborockZeoProtocol.SOAK,
    "temperature": RoborockZeoProtocol.TEMP,
    "rinse": RoborockZeoProtocol.RINSE_TIMES,
    "spin": RoborockZeoProtocol.SPIN_LEVEL,
    "drying_mode": RoborockZeoProtocol.DRYING_MODE,
    "dry_and_care": RoborockZeoProtocol.DRY_CARE_MODE,
    "drying_method": RoborockZeoProtocol.DRYING_METHOD,
    "steam_volume": RoborockZeoProtocol.STEAM_VOLUME,
    "total_time": RoborockZeoProtocol.TOTAL_TIME,
}


def build_param_dps(params: ZeoStartParams) -> dict[RoborockZeoProtocol, Any]:
    """Map the params onto their DP ids for a START/preset frame.

    Every parameter that is set is sent; ``None`` means "not set" and is
    omitted.  ``0`` is a real level for some parameters (``soak`` / ``rinse`` /
    ``steam_volume``), so a zero-valued member is sent rather than dropped.
    ``total_time`` (DP 234) is additionally only sent when ``> 0`` — it doubles
    as the washer/dryer branch selector.
    """
    # TODO(program-config): ``total_time`` is a fixed programme-config value
    dps: dict[RoborockZeoProtocol, Any] = {}
    for field_name, dp in _FIELD_TO_DP.items():
        val = getattr(params, field_name)
        if field_name == "total_time":
            if val is not None and val > 0:
                dps[dp] = int(val)
        elif val is not None:
            dps[dp] = int(val)
    return dps


@dataclass(init=False)
class ZeoSettingTrait(RoborockBase, TraitUpdateListener):
    """Base trait holding shared Zeo state and providing typed setters."""

    # Shared writable state (both washers and dryers), updated from the MQTT
    # push stream. Read-only state lives in ``ZeoStatusTrait`` (status.py).
    mode: ZeoMode | None = field(default=None, metadata={"dps": RoborockZeoProtocol.MODE})
    program: ZeoProgram | None = field(default=None, metadata={"dps": RoborockZeoProtocol.PROGRAM})
    # Countdown for a delayed start (minutes). Writable via preset_with; the
    # device also reports the active countdown here.
    countdown: int | None = field(default=None, metadata={"dps": RoborockZeoProtocol.COUNTDOWN})

    # Washer-specific state (None on dryers).
    temperature: ZeoTemperature | None = field(default=None, metadata={"dps": RoborockZeoProtocol.TEMP})
    rinse: ZeoRinse | None = field(default=None, metadata={"dps": RoborockZeoProtocol.RINSE_TIMES})
    spin: ZeoSpin | None = field(default=None, metadata={"dps": RoborockZeoProtocol.SPIN_LEVEL})
    drying_mode: ZeoDryingMode | None = field(default=None, metadata={"dps": RoborockZeoProtocol.DRYING_MODE})
    soak: ZeoSoak | None = field(default=None, metadata={"dps": RoborockZeoProtocol.SOAK})
    dry_and_care: ZeoDryAndCare | None = field(default=None, metadata={"dps": RoborockZeoProtocol.DRY_CARE_MODE})

    # Dryer-specific state (None on washers). Note ``total_time`` is read-only
    # (device-reported running duration) and lives in ZeoStatusTrait.
    drying_method: ZeoDryingMethod | None = field(default=None, metadata={"dps": RoborockZeoProtocol.DRYING_METHOD})
    steam_volume: ZeoSteamVolume | None = field(default=None, metadata={"dps": RoborockZeoProtocol.STEAM_VOLUME})

    # Auto-dosing state (washers only; None on dryers). ``detergent_set``/
    # ``softener_set`` are the dedicated toggles on new series, while
    # ``detergent_type``/``softener_type`` double as the toggle on old series
    # (where a non-``none`` type implies auto-addition is on).
    detergent_set: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.DETERGENT_SET})
    softener_set: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.SOFTENER_SET})
    detergent_type: ZeoDetergentType | None = field(default=None, metadata={"dps": RoborockZeoProtocol.DETERGENT_TYPE})
    softener_type: ZeoSoftenerType | None = field(default=None, metadata={"dps": RoborockZeoProtocol.SOFTENER_TYPE})

    # Feature-gated boolean state (shared across washers and dryers).
    ion_deodorization: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.ION_DEODORIZATION})
    wash_dry_linked: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.WASH_DRY_LINKED})

    # Runtime switches (read/write state; None until reported or unsupported).
    child_lock: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.CHILD_LOCK})
    sound: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.SOUND_SET})
    dirt_detection: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.DIRT_DETECTION_SWITCH})
    uv_light: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.UV_LIGHT})
    smart_hosting: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.SMART_HOSTING})
    silent_mode: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.SILENT_MODE_ON})
    silent_mode_start_time: int | None = field(
        default=None, metadata={"dps": RoborockZeoProtocol.SILENT_MODE_START_TIME}
    )
    silent_mode_end_time: int | None = field(default=None, metadata={"dps": RoborockZeoProtocol.SILENT_MODE_END_TIME})
    smile_light: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.SMILE_LIGHT_STATUS})
    fluff_cleaned: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.FLUFF_CLEANED})
    power_light: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.POWER_LIGHT})
    default_setting: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.DEFAULT_SETTING})
    detergent_expansion_type: ZeoDetergentExpansionType | None = field(
        default=None, metadata={"dps": RoborockZeoProtocol.DETERGENT_EXPANSION_TYPE}
    )
    softener_expansion_type: ZeoSoftenerExpansionType | None = field(
        default=None, metadata={"dps": RoborockZeoProtocol.SOFTENER_EXPANSION_TYPE}
    )
    voice_volume: int | None = field(default=None, metadata={"dps": RoborockZeoProtocol.VOICE_VOLUME})
    voice_switch: bool | None = field(default=None, metadata={"dps": RoborockZeoProtocol.VOICE_SWITCH})

    def __init__(
        self,
        channel: MqttChannel,
        *,
        model: str | None,
        is_dryer: bool,
        features: FeaturesFn,
    ) -> None:
        """Initialize the settings trait."""
        TraitUpdateListener.__init__(self, _LOGGER)
        self._channel = channel
        self._model = model
        self._is_dryer = is_dryer
        self._features = features
        self._converter = _CONVERTER

    def update_from_dps(self, decoded_dps: dict[int, Any]) -> bool:
        """Update trait fields from raw device DPS data.

        The voice DPs are JSON objects carrying the scalar in a nested key, so
        they are extracted into a local copy before conversion. Returns True if
        any field changed (and notifies update listeners).
        """
        converted = dict(decoded_dps)
        for dp, key in (
            (RoborockZeoProtocol.VOICE_VOLUME, "snd_volume"),
            (RoborockZeoProtocol.VOICE_SWITCH, "speech_switch"),
        ):
            raw = converted.get(int(dp))
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except ValueError:
                    continue
            if isinstance(raw, dict):
                if key in raw:
                    converted[int(dp)] = raw[key]
                else:
                    converted.pop(int(dp), None)
        if self._converter.update_from_dps(self, converted):
            self._notify_update()
            return True
        return False

    @property
    def auto_detergent(self) -> bool | None:
        """Whether auto-dosing of detergent is on, derived from series state."""
        if self._is_dryer:
            return None
        if is_addition_type_control_auto_addition(self._model):
            return self.detergent_type is not None and self.detergent_type != ZeoDetergentType.empty
        return self.detergent_set

    @property
    def auto_softener(self) -> bool | None:
        """Whether auto-dosing of softener is on, derived from series state."""
        if self._is_dryer:
            return None
        if is_addition_type_control_auto_addition(self._model):
            return self.softener_type is not None and self.softener_type != ZeoSoftenerType.empty
        return self.softener_set

    # -- Detergent / cleanser setters ---------------------------------------

    async def set_detergent_type(self, detergent_type: ZeoDetergentType) -> None:
        """Set the detergent type (DP 213), optionally toggling auto-dosing."""
        e = int(detergent_type)
        dps: dict[RoborockZeoProtocol, Any]
        if is_addition_type_control_auto_addition(self._model):
            dps = {RoborockZeoProtocol.DETERGENT_TYPE: e}
        elif is_hyperion_halia_hera(self._model):
            if e == 0:
                dps = {RoborockZeoProtocol.DETERGENT_SET: 0}
            else:
                dps = {
                    RoborockZeoProtocol.DETERGENT_SET: 1,
                    RoborockZeoProtocol.DETERGENT_TYPE: e,
                }
        else:
            dps = {
                RoborockZeoProtocol.DETERGENT_SET: 0 if e == 0 else 1,
                RoborockZeoProtocol.DETERGENT_TYPE: e,
            }
        await self._send(dps)

    async def set_softener_type(self, softener_type: ZeoSoftenerType) -> None:
        """Set the softener type (DP 214)."""
        e = int(softener_type)
        dps: dict[RoborockZeoProtocol, Any]
        if is_addition_type_control_auto_addition(self._model):
            dps = {RoborockZeoProtocol.SOFTENER_TYPE: e}
        elif is_hyperion_halia_hera(self._model):
            if e == 0:
                dps = {RoborockZeoProtocol.SOFTENER_SET: 0}
            else:
                dps = {
                    RoborockZeoProtocol.SOFTENER_SET: 1,
                    RoborockZeoProtocol.SOFTENER_TYPE: e,
                }
        else:
            dps = {
                RoborockZeoProtocol.SOFTENER_SET: 0 if e == 0 else 1,
                RoborockZeoProtocol.SOFTENER_TYPE: e,
            }
        await self._send(dps)

    async def set_detergent_box_type(self, expansion_type: ZeoDetergentExpansionType) -> None:
        """Set the detergent expansion type (DP 248)."""
        dps = {RoborockZeoProtocol.DETERGENT_EXPANSION_TYPE: int(expansion_type)}
        await self._send(dps)

    async def set_softener_box_type(self, expansion_type: ZeoSoftenerExpansionType) -> None:
        """Set the softener expansion type (DP 245)."""
        dps = {RoborockZeoProtocol.SOFTENER_EXPANSION_TYPE: int(expansion_type)}
        await self._send(dps)

    async def set_cleanser_config(
        self,
        auto_detergent: bool,
        auto_softener: bool,
        detergent_type: ZeoDetergentType,
        softener_type: ZeoSoftenerType,
    ) -> None:
        """Set the full cleanser config in one command (DP 211/212/213/214)."""
        dps: dict[RoborockZeoProtocol, Any] = {
            RoborockZeoProtocol.DETERGENT_SET: 1 if auto_detergent else 0,
            RoborockZeoProtocol.SOFTENER_SET: 1 if auto_softener else 0,
            RoborockZeoProtocol.DETERGENT_TYPE: int(detergent_type),
            RoborockZeoProtocol.SOFTENER_TYPE: int(softener_type),
        }
        await self._send(dps)

    async def set_voice_volume(self, volume: int) -> None:
        """Set the voice volume (DP 10009)."""
        dps = {RoborockZeoProtocol.VOICE_VOLUME: json.dumps({"snd_volume": volume})}
        await self._send(dps)

    async def set_voice_switch(self, enabled: bool) -> None:
        """Enable/disable voice assistant (DP 10301)."""
        dps = {RoborockZeoProtocol.VOICE_SWITCH: json.dumps({"speech_switch": 1 if enabled else 0})}
        await self._send(dps)

    async def delete_voice_record(self, record_id: str) -> None:
        """Delete a voice record by id (DP 10304)."""
        dps = {RoborockZeoProtocol.VOICE_RECORD_DELETE: json.dumps({"dialog_delete": record_id})}
        await self._send(dps)

    async def set_sound_package(self, package: ZeoSoundPackageInfo) -> None:
        """Set the sound package (DP 10003)."""
        dps = {RoborockZeoProtocol.SET_SOUND_PACKAGE: json.dumps(package.as_dict())}
        await self._send(dps)

    async def set_silent_mode(
        self,
        enabled: bool,
        start_time: datetime.time,
        end_time: datetime.time,
    ) -> None:
        """Enable or disable silent mode with the given quiet hours.

        The three DPs (240/241/242) must be sent together.

        Requires the ``silent_mode`` feature bit; raises :class:`ValueError`
        if the device does not support it.
        """
        self._require_feature("silent_mode", "This device does not support silent mode")
        dps: dict[RoborockZeoProtocol, Any] = {
            RoborockZeoProtocol.SILENT_MODE_ON: 1 if enabled else 0,
            RoborockZeoProtocol.SILENT_MODE_START_TIME: start_time.hour * 60 + start_time.minute,
            RoborockZeoProtocol.SILENT_MODE_END_TIME: end_time.hour * 60 + end_time.minute,
        }
        await self._send(dps)

    # -- Plain boolean switch setters ---------------------------------------
    #
    # These map one-to-one onto a boolean DP. Unlike the start-parameter
    # setters above, they are *not* carried by the START command, so they are
    # genuine runtime toggles. Each is feature-gated where the device has a
    # corresponding feature bit (or series whitelist); gated setters raise
    # :class:`ValueError` when the device does not support the feature.

    async def _set_bool(self, dp: RoborockZeoProtocol, enabled: bool) -> None:
        """Send a boolean DP as its integer ``1``/``0`` (confirmed wire format)."""
        await self._send({dp: 1 if enabled else 0})

    def _require_feature(self, feature: str, message: str) -> None:
        """Raise when capabilities are not loaded yet or the feature is absent."""
        features = self._features()
        if features is None:
            raise ValueError("Device capabilities are not loaded yet; call start() first")
        if not getattr(features, feature):
            raise ValueError(message)

    async def set_child_lock(self, enabled: bool) -> None:
        """Enable/disable the child lock (DP 206)."""
        await self._set_bool(RoborockZeoProtocol.CHILD_LOCK, enabled)

    async def set_sound(self, enabled: bool) -> None:
        """Enable/disable the audible beeper (DP 223)."""
        await self._set_bool(RoborockZeoProtocol.SOUND_SET, enabled)

    async def set_dirt_detection(self, enabled: bool) -> None:
        """Enable/disable dirt detection (DP 215).

        Requires the ``dirt_detection`` feature bit.
        """
        self._require_feature("dirt_detection", "This device does not support dirt detection")
        await self._set_bool(RoborockZeoProtocol.DIRT_DETECTION_SWITCH, enabled)

    async def set_default_setting(self, enabled: bool) -> None:
        """Set the default setting (DP 225)."""
        await self._set_bool(RoborockZeoProtocol.DEFAULT_SETTING, enabled)

    async def set_uv_light(self, enabled: bool) -> None:
        """Enable/disable the UV light (DP 228).

        Requires UV-light support for the device series.
        """
        if not supports_uv_light(self._model):
            raise ValueError("This device does not support UV light")
        await self._set_bool(RoborockZeoProtocol.UV_LIGHT, enabled)

    async def set_smart_hosting(self, enabled: bool) -> None:
        """Enable/disable smart hosting (DP 235).

        Requires the ``smart_hosting`` feature bit.
        """
        self._require_feature("smart_hosting", "This device does not support smart hosting")
        await self._set_bool(RoborockZeoProtocol.SMART_HOSTING, enabled)

    async def set_smile_light(self, enabled: bool) -> None:
        """Enable/disable the smile light (DP 247).

        Requires the ``smile_light`` feature bit.
        """
        self._require_feature("smile_light", "This device does not support smile light")
        await self._set_bool(RoborockZeoProtocol.SMILE_LIGHT_STATUS, enabled)

    async def set_fluff_cleaned(self, enabled: bool) -> None:
        """Mark the fluff filter as cleaned (DP 249).

        Requires the ``fluff_clean_notification`` feature bit.
        """
        self._require_feature("fluff_clean_notification", "This device does not support fluff cleaning")
        await self._set_bool(RoborockZeoProtocol.FLUFF_CLEANED, enabled)

    async def set_power_light(self, enabled: bool) -> None:
        """Enable/disable the power-button indicator light (DP 251).

        Requires the ``power_button_indicator_light`` feature bit.
        """
        self._require_feature("power_button_indicator_light", "This device does not support the power indicator light")
        await self._set_bool(RoborockZeoProtocol.POWER_LIGHT, enabled)

    async def _send(
        self,
        dps: dict[RoborockZeoProtocol, Any],
        qos: MqttQos = MqttQos.AT_MOST_ONCE,
    ) -> None:
        """Send already wire-formatted DPs over the device channel."""
        await send_decoded_command(self._channel, dps, value_encoder=lambda x: x, qos=qos)

    async def save_cloud_program(self, params: ZeoStartParams) -> None:
        """Save the current programme parameters as a cloud custom program.

        Sends Mode/Program (and the optional Soak/Temperature/Rinse/Spin/
        DryingMode/DryCareMode/DryingMethod/SteamVolume) followed by a trigger
        signal of integer ``1``: either ``SaveAdaptedCloudProgram``(254) when
        the ``adapted_custom_program`` feature is supported, or
        ``SaveCloudProgram``(221) otherwise.
        """
        dps = build_param_dps(params)
        features = self._features()
        if features is None:
            raise ValueError("Device capabilities are not loaded yet; call start() first")
        if features.adapted_custom_program:
            dps[RoborockZeoProtocol.SAVE_ADAPTED_CLOUD_PROGRAM] = 1
        else:
            dps[RoborockZeoProtocol.CUSTOM_PARAM_SAVE] = 1
        await self._send(dps, MqttQos.AT_LEAST_ONCE)

    async def save_panel_program(self, params: ZeoStartParams) -> None:
        """Save the current programme parameters as a panel program (DP 252).

        Same parameter set as :meth:`save_cloud_program`, but the trigger
        signal is ``PanelProgramParamsSet``(252) instead.
        """
        dps = build_param_dps(params)
        dps[RoborockZeoProtocol.PANEL_PROGRAM_PARAMS_SET] = 1
        await self._send(dps, MqttQos.AT_LEAST_ONCE)

    async def load_cloud_program(self) -> None:
        """Apply the currently saved cloud custom program (DP 222 = 1).

        This only sends the trigger signal ``CUSTOM_PARAM_GET``(222) with an
        integer ``1``. The device responds by pushing the current program's
        32-bit bitfield back on DP 222 (see ``ZeoCustomMode.from_raw``).
        """
        dps: dict[RoborockZeoProtocol, Any] = {RoborockZeoProtocol.CUSTOM_PARAM_GET: 1}
        await self._send(dps, MqttQos.AT_LEAST_ONCE)


_CONVERTER = DpsDataConverter.from_dataclass(ZeoSettingTrait)
