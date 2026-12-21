"""Tests for ZeoStatusTrait decoding and typed containers."""

import json
from typing import Any

import pytest

from roborock.data.zeo.zeo_code_mappings import (
    ZeoDirtDetectionStatus,
    ZeoDryerStartError,
    ZeoError,
    ZeoProgram,
    ZeoState,
)
from roborock.data.zeo.zeo_containers import ZeoProductInfo, ZeoWashLog
from roborock.devices.traits.a01.status import ZeoStatusTrait
from roborock.roborock_message import RoborockZeoProtocol


@pytest.mark.parametrize(
    ("protocol", "raw", "field", "expected"),
    [
        (RoborockZeoProtocol.STATE, 4, "state", ZeoState.washing),
        (RoborockZeoProtocol.ERROR, 1, "error", ZeoError.refill_error),
        (RoborockZeoProtocol.WASHING_LEFT, 12, "washing_left", 12),
        (RoborockZeoProtocol.DOORLOCK_STATE, 1, "doorlock_state", True),
        (RoborockZeoProtocol.TIMES_AFTER_CLEAN, 3, "times_after_clean", 3),
        (RoborockZeoProtocol.APP_AUTHORIZATION, 1, "app_authorization", True),
        (
            RoborockZeoProtocol.DIRT_DETECTION_STATUS,
            2,
            "dirt_detection_status",
            ZeoDirtDetectionStatus.detection_completed,
        ),
        (RoborockZeoProtocol.DETERGENT_EMPTY, 1, "detergent_empty", True),
        (RoborockZeoProtocol.SOFTENER_EMPTY, 0, "softener_empty", False),
        (RoborockZeoProtocol.TOTAL_TIME, 90, "total_time", 90),
        (RoborockZeoProtocol.CLOTH_PUT_IN, 1, "cloth_put_in", True),
        (RoborockZeoProtocol.CLOTH_READY_TO_DRY_COUNT_DOWN, 15, "cloth_ready_to_dry_count_down", 15),
        (RoborockZeoProtocol.START_DRYER_ERROR, 3, "start_dryer_error", ZeoDryerStartError.dryer_done),
        (RoborockZeoProtocol.SMART_HOSTING_TIME, 120, "smart_hosting_time", 120),
        (RoborockZeoProtocol.SMART_HOSTING_WAITED_TIME, 30, "smart_hosting_waited_time", 30),
        (RoborockZeoProtocol.IS_NEED_FLUFF_CLEAN, 1, "is_need_fluff_clean", True),
        (RoborockZeoProtocol.CUSTOM_PROGRAM_CLEANING_TIME, 45, "custom_program_cleaning_time", 45),
        (RoborockZeoProtocol.PANEL_PROGRAM_PARAMS_SET_RESULT, 1, "panel_program_params_set_result", 1),
        (RoborockZeoProtocol.PANEL_TIMING_PROGRAM_PARAMS, 7, "panel_timing_program_params", 7),
        (RoborockZeoProtocol.STEAM_CARE_TIME, 20, "steam_care_time", 20),
        (RoborockZeoProtocol.DEVICE_BOUND, 0, "device_bound", False),
    ],
)
def test_status_field_decoding(protocol: RoborockZeoProtocol, raw: Any, field: str, expected: Any) -> None:
    """Each status field decodes its DP into the declared typed field."""
    trait = ZeoStatusTrait()

    assert trait.update_from_dps({int(protocol): raw}) is True
    assert getattr(trait, field) == expected

    # Updating with the same value reports no change.
    assert trait.update_from_dps({int(protocol): raw}) is False


def test_status_fields_start_as_none() -> None:
    """A fresh trait has no state until the device reports something."""
    trait = ZeoStatusTrait()

    assert trait.state is None
    assert trait.error is None
    assert trait.washing_left is None
    assert trait.product_info is None
    assert trait.washing_log is None


def test_status_partial_update_preserves_other_fields() -> None:
    """A partial update only touches the fields present in the datapoints."""
    trait = ZeoStatusTrait()
    trait.update_from_dps({int(RoborockZeoProtocol.STATE): 4, int(RoborockZeoProtocol.WASHING_LEFT): 12})

    trait.update_from_dps({int(RoborockZeoProtocol.STATE): 6})

    assert trait.state == ZeoState.spinning
    assert trait.washing_left == 12


def test_status_invalid_value_does_not_break_other_fields() -> None:
    """A malformed enum value falls back to the enum default without breaking updates."""
    trait = ZeoStatusTrait()
    trait.update_from_dps(
        {
            int(RoborockZeoProtocol.STATE): 4,
            int(RoborockZeoProtocol.WASHING_LEFT): 12,
        }
    )

    trait.update_from_dps({int(RoborockZeoProtocol.STATE): "not-an-int"})

    assert trait.state == ZeoState.null
    assert trait.washing_left == 12


def test_status_product_info_is_typed_dataclass() -> None:
    """DP 10005 is decoded into a ZeoProductInfo dataclass."""
    trait = ZeoStatusTrait()
    raw = {
        "sn": "SN123",
        "ssid": "test-net",
        "timezone": "Europe/Berlin",
        "posixTimezone": "CET-1CEST,M3.5.0/2,M10.5.0/3",
        "ip": "192.0.2.10",
        "mac": "00:00:5e:00:53:01",
        "rssi": -55,
        "oba": {"bom": "A.01"},
    }

    trait.update_from_dps({int(RoborockZeoProtocol.PRODUCT_INFO): raw})

    assert isinstance(trait.product_info, ZeoProductInfo)
    assert trait.product_info.sn == "SN123"
    assert trait.product_info.ssid == "test-net"
    assert trait.product_info.posix_timezone == "CET-1CEST,M3.5.0/2,M10.5.0/3"
    assert trait.product_info.ip == "192.0.2.10"
    assert trait.product_info.rssi == -55
    assert trait.product_info.oba == {"bom": "A.01"}


def test_status_washing_log_is_typed_and_parsed_from_json() -> None:
    """DP 10008 JSON is parsed into ZeoWashLog with typed ZeoWashRecord entries."""
    trait = ZeoStatusTrait()
    raw = {
        "cnt": 2,
        "washCnt": 2,
        "dryCnt": 1,
        "washDryCnt": 1,
        "washes": [
            {
                "ctrlType": 2,
                "progType": int(ZeoProgram.silk),
                "category": 1,
                "endType": 1,
                "duration": 45,
                "t": 1000,
                "endT": 1045,
            },
            {
                "ctrlType": 1,
                "progType": 999,
                "category": 999,
                "endType": 2,
                "duration": 0,
                "t": 2000,
                "endT": 2000,
            },
        ],
    }

    trait.update_from_dps({int(RoborockZeoProtocol.WASHING_LOG): json.dumps(raw)})

    log = trait.washing_log
    assert isinstance(log, ZeoWashLog)
    assert log.cnt == 2
    assert log.wash_cnt == 2
    assert log.dry_cnt == 1
    assert log.wash_dry_cnt == 1
    assert len(log.washes) == 2
    assert log.washes[0].ctrl_type == 2
    assert log.washes[0].prog_type == ZeoProgram.silk
    assert log.washes[0].duration == 45
    assert log.washes[0].end_t == 1045
    # Unknown enum values do not break decoding of the log.
    assert isinstance(log.washes[1].prog_type, ZeoProgram)
    assert log.washes[1].duration == 0


@pytest.mark.parametrize(
    ("record", "expected_duration"),
    [
        ({"duration": 12}, 12),
        # The consumer reads the misspelled `duraiton` key in real payloads.
        ({"duraiton": 37}, 37),
        ({"duration": 12, "duraiton": 99}, 12),
    ],
)
def test_status_wash_record_accepts_duration_spellings(record: dict[str, Any], expected_duration: int) -> None:
    """Both `duration` and the misspelled `duraiton` key decode into the duration field."""
    trait = ZeoStatusTrait()
    raw = {
        "cnt": 1,
        "washCnt": 1,
        "washes": [{"ctrlType": 2, "progType": int(ZeoProgram.silk), "category": 1, **record}],
    }

    trait.update_from_dps({int(RoborockZeoProtocol.WASHING_LOG): json.dumps(raw)})

    assert trait.washing_log is not None
    assert len(trait.washing_log.washes) == 1
    assert trait.washing_log.washes[0].duration == expected_duration


def test_status_update_does_not_mutate_input_dict() -> None:
    """Lash-L regression: JSON meta parsing must not modify the caller's dict."""
    trait = ZeoStatusTrait()
    raw_info = '{"sn":"SN123"}'
    raw_log = '{"cnt":1,"washes":[]}'
    datapoints: dict[int, Any] = {
        int(RoborockZeoProtocol.PRODUCT_INFO): raw_info,
        int(RoborockZeoProtocol.WASHING_LOG): raw_log,
    }

    trait.update_from_dps(datapoints)

    assert datapoints[int(RoborockZeoProtocol.PRODUCT_INFO)] == raw_info
    assert datapoints[int(RoborockZeoProtocol.WASHING_LOG)] == raw_log
    assert trait.product_info is not None
    assert trait.product_info.sn == "SN123"
    assert trait.washing_log is not None
    assert trait.washing_log.cnt == 1


@pytest.mark.parametrize("raw", ["not-json", "{broken", "[1,2]", "", None])
def test_status_malformed_meta_values_degrade_gracefully(raw: Any) -> None:
    """Malformed JSON meta values do not raise or corrupt unrelated fields."""
    trait = ZeoStatusTrait()
    trait.update_from_dps({int(RoborockZeoProtocol.STATE): 4})

    trait.update_from_dps(
        {
            int(RoborockZeoProtocol.PRODUCT_INFO): raw,
            int(RoborockZeoProtocol.WASHING_LOG): raw,
        }
    )

    assert trait.state == ZeoState.washing
    assert trait.product_info is None
    assert trait.washing_log is None
