"""Tests for code mappings.
These tests exercise the custom enum methods using arbitrary enum values.
"""

import logging

import pytest

from roborock import CleanRoutes, HomeDataProduct, RoborockCategory
from roborock.data.b01_q10.b01_q10_code_mappings import B01_Q10_DP, YXCleanType
from roborock.data.code_mappings import SHORT_MODEL_TO_ENUM, RoborockEnum, RoborockProductNickname, completed_warnings
from roborock.data.dyad.dyad_code_mappings import DyadCleanMode, DyadError
from roborock.data.v1.v1_code_mappings import (
    RoborockCleanType,
    RoborockDockErrorCode,
    RoborockErrorCode,
    RoborockFinishReason,
    RoborockInCleaning,
    RoborockStartType,
    RoborockStateCode,
)


def test_from_code() -> None:
    """Test from_code method."""
    assert B01_Q10_DP.START_CLEAN == B01_Q10_DP.from_code(201)
    assert B01_Q10_DP.PAUSE == B01_Q10_DP.from_code(204)
    assert B01_Q10_DP.STOP == B01_Q10_DP.from_code(206)


def test_invalid_from_code() -> None:
    """Test invalid from_code method."""
    with pytest.raises(ValueError, match="999999 is not a valid code for B01_Q10_DP"):
        B01_Q10_DP.from_code(999999)


def test_invalid_from_code_optional() -> None:
    """Test invalid from_code_optional method."""
    assert B01_Q10_DP.from_code_optional(999999) is None


def test_from_code_optional_does_not_warn(caplog: pytest.LogCaptureFixture) -> None:
    """Test that mapped codes return enum members and unmapped codes return None without warning spam."""
    completed_warnings.discard("909090 is not a valid code for B01_Q10_DP")

    # Mapped codes should now resolve to their respective enum members
    assert B01_Q10_DP.from_code_optional(112) is B01_Q10_DP.UNKNOWN_112
    assert B01_Q10_DP.from_code_optional(113) is B01_Q10_DP.UNKNOWN_113

    # Truly unmapped codes should return None silently
    with caplog.at_level(logging.WARNING):
        assert B01_Q10_DP.from_code_optional(909090) is None

    assert "is not a valid code for B01_Q10_DP" not in caplog.text


def test_from_code_still_warns(caplog: pytest.LogCaptureFixture) -> None:
    """The strict from_code keeps logging and raising on unknown codes."""
    completed_warnings.discard("87654 is not a valid code for B01_Q10_DP")
    with caplog.at_level(logging.WARNING), pytest.raises(ValueError, match="not a valid code"):
        B01_Q10_DP.from_code(87654)
    assert "87654 is not a valid code for B01_Q10_DP" in caplog.text


def test_from_name() -> None:
    """Test from_name method."""
    assert B01_Q10_DP.START_CLEAN == B01_Q10_DP.from_name("START_CLEAN")
    assert B01_Q10_DP.PAUSE == B01_Q10_DP.from_name("pause")
    assert B01_Q10_DP.STOP == B01_Q10_DP.from_name("Stop")


def test_invalid_from_name() -> None:
    """Test invalid from_name method."""
    with pytest.raises(ValueError, match="INVALID_NAME is not a valid name for B01_Q10_DP"):
        B01_Q10_DP.from_name("INVALID_NAME")


def test_from_value() -> None:
    """Test from_value method."""
    assert B01_Q10_DP.START_CLEAN == B01_Q10_DP.from_value("dpStartClean")
    assert B01_Q10_DP.PAUSE == B01_Q10_DP.from_value("dpPause")
    assert B01_Q10_DP.STOP == B01_Q10_DP.from_value("dpStop")


def test_invalid_from_value() -> None:
    """Test invalid from_value method."""
    with pytest.raises(ValueError, match="invalid_value is not a valid value for B01_Q10_DP"):
        B01_Q10_DP.from_value("invalid_value")


@pytest.mark.parametrize(
    "input_value, expected",
    [
        ("START_CLEAN", B01_Q10_DP.START_CLEAN),
        ("start_clean", B01_Q10_DP.START_CLEAN),
        ("dpStartClean", B01_Q10_DP.START_CLEAN),
        (201, B01_Q10_DP.START_CLEAN),
        ("PAUSE", B01_Q10_DP.PAUSE),
        ("pause", B01_Q10_DP.PAUSE),
        ("dpPause", B01_Q10_DP.PAUSE),
        (204, B01_Q10_DP.PAUSE),
        ("STOP", B01_Q10_DP.STOP),
        ("stop", B01_Q10_DP.STOP),
        ("dpStop", B01_Q10_DP.STOP),
        (206, B01_Q10_DP.STOP),
        ("invalid_value", None),
        (999999, None),
    ],
)
def test_from_any_optional(input_value: str | int, expected: B01_Q10_DP | None) -> None:
    """Test from_any_optional method."""
    assert B01_Q10_DP.from_any_optional(input_value) == expected


@pytest.mark.parametrize(
    ("short_model", "expected"),
    [
        ("a144", RoborockProductNickname.CORALPRO),
        ("a308", RoborockProductNickname.CORALPRO),
        ("a288", RoborockProductNickname.CORALPROSAW),
        ("a187", RoborockProductNickname.VIVIANC),
        ("a210", RoborockProductNickname.VIVIANC),
        ("a185", RoborockProductNickname.VIVIANS),
        ("a226", RoborockProductNickname.VIVIANSPRO),
        ("a298", RoborockProductNickname.VIVIANSPROC),
        ("a296", RoborockProductNickname.VIDA),
        ("a245", RoborockProductNickname.BERYLLITE),
        ("a306", RoborockProductNickname.BERYLS),
        ("a328", RoborockProductNickname.BERYLC),
        ("a199", RoborockProductNickname.PEARLCLITE),
        ("a326", RoborockProductNickname.PEARLEH),
        ("a170", RoborockProductNickname.PEARLELITE),
        ("a294", RoborockProductNickname.QUINN),
        ("a179", RoborockProductNickname.R50),
        ("a279", RoborockProductNickname.VERDELITES),
        ("a361", RoborockProductNickname.TALCSC),
        ("a999", None),
    ],
)
def test_short_model_to_product_nickname(short_model: str, expected: RoborockProductNickname | None) -> None:
    """Test short models resolve to the product nickname the app assigns them."""
    assert SHORT_MODEL_TO_ENUM.get(short_model) == expected


def test_short_models_belong_to_one_product_nickname() -> None:
    """Test no short model is listed under two product nicknames."""
    short_models = [model for product in RoborockProductNickname for model in product.value.short_models]
    assert len(short_models) == len(set(short_models))


def test_homedata_product_unknown_category():
    """Test that HomeDataProduct can handle unknown categories."""
    data = {
        "id": "unknown_cat_id",
        "name": "Unknown Device",
        "model": "roborock.vacuum.a87",
        "category": "roborock.random.category",
        "schema": [],
    }

    product = HomeDataProduct.from_dict(data)
    assert product.id == "unknown_cat_id"
    assert product.category == RoborockCategory.UNKNOWN


@pytest.mark.parametrize(
    ("readable_value", "expected_clean_type"),
    [
        ("vac_and_mop", YXCleanType.VAC_AND_MOP),
        ("vacuum", YXCleanType.VACUUM),
        ("mop", YXCleanType.MOP),
        ("customized", YXCleanType.CUSTOMIZED),
    ],
)
def test_yx_clean_type_from_value_readable_values(readable_value: str, expected_clean_type: YXCleanType) -> None:
    """Test YXCleanType accepts canonical readable values."""
    assert YXCleanType.from_value(readable_value) is expected_clean_type
    assert expected_clean_type.value == readable_value


def test_yx_clean_type_from_code_customized() -> None:
    """Test YXCleanType accepts custom mode code used by Q10 status updates."""
    assert YXCleanType.from_code(4) is YXCleanType.CUSTOMIZED


def test_roborock_enum_display_names_group_duplicate_protocol_codes() -> None:
    """Duplicate protocol meanings keep raw codes but expose one user-facing name."""
    assert RoborockStateCode(25) is RoborockStateCode.washing_the_mop_2
    assert RoborockStateCode(25).value == 25
    assert RoborockStateCode(25).display_name == "washing_the_mop"
    assert RoborockStateCode.keys().count("washing_the_mop") == 1
    assert "washing_the_mop_2" not in RoborockStateCode.keys()

    assert RoborockErrorCode(45).display_name == "mopping_roller_1"
    assert RoborockErrorCode.keys().count("mopping_roller_1") == 1
    assert "mopping_roller_2" not in RoborockErrorCode.keys()
    assert RoborockErrorCode(68).display_name == "mechanical_arm_stuck"
    assert "mechanical_arm_stuck_2" not in RoborockErrorCode.keys()

    assert RoborockFinishReason(56).display_name == "finished_cleaning"
    assert "finished_cleaning_4" not in RoborockFinishReason.keys()

    assert DyadError(20008).display_name == "battery_temperature_protection"
    assert "battery_temperature_protection_2" not in DyadError.keys()


def test_roborock_mode_enum_display_names_group_duplicate_protocol_codes() -> None:
    """Mode variants keep distinct codes but expose one translation key."""
    assert CleanRoutes.DEEP_PLUS.code == 303
    assert CleanRoutes.DEEP_PLUS_CN.code == 305
    assert CleanRoutes.DEEP_PLUS_CN.value == "deep_plus_cn"
    assert CleanRoutes.DEEP_PLUS_CN.display_name == "deep_plus"
    assert CleanRoutes.keys().count("deep_plus") == 1
    assert "deep_plus_cn" not in CleanRoutes.keys()


@pytest.mark.parametrize(
    "code, expected",
    [
        # Codes reported by an F25 Ultra when switching modes in the app.
        (1, DyadCleanMode.auto),
        (3, DyadCleanMode.dehydration),  # "Sponge" on the F25 Ultra
        (5, DyadCleanMode.hot_water),
        (6, DyadCleanMode.steam),
    ],
)
def test_dyad_clean_mode_codes(code: int, expected: DyadCleanMode, caplog: pytest.LogCaptureFixture) -> None:
    """Dyad clean mode codes reported by devices decode without warnings."""
    completed_warnings.clear()
    with caplog.at_level(logging.WARNING):
        assert DyadCleanMode(code) == expected
    assert "Missing DyadCleanMode" not in caplog.text


def test_dyad_clean_mode_unknown_code() -> None:
    """An unrecognized Dyad clean mode falls back to 'unknown' instead of 'auto'."""
    assert DyadCleanMode(99) == DyadCleanMode.unknown


@pytest.mark.parametrize(
    ("code", "name"),
    [
        (57, "cleaning_brush_exception"),
        (85, "mop_mount_not_installed"),
        (99, "check_clean_carousel_hall"),
    ],
)
def test_roborock_error_code_newer_models(code: int, name: str) -> None:
    """Error codes above 56, named as in the Roborock app, decode by name."""
    assert RoborockErrorCode(code).name == name


@pytest.mark.parametrize(
    ("code", "name"),
    [
        (33, "auto_empty_dock_fan_error"),
        (46, "no_dust_bag"),
        (73, "mechanical_arm_camera_error"),
        (74, "upper_surface_sensor_dirty"),
        (75, "strainer_error"),
        (154, "side_brush_error"),
        (155, "fan_error"),
    ],
)
def test_roborock_error_code_gaps(code: int, name: str) -> None:
    """Error codes the library did not know decode by name, reusing a name when the meaning is the same."""
    assert RoborockErrorCode(code).display_name == name
    assert RoborockErrorCode.keys().count(name) == 1


@pytest.mark.parametrize(
    ("enum_cls", "code"),
    [
        (RoborockErrorCode, 58),
        (RoborockDockErrorCode, 9),
        (RoborockInCleaning, 5),
        (RoborockFinishReason, 999),
        (RoborockCleanType, 9),
        (RoborockStartType, 999),
    ],
)
def test_v1_enum_unknown_code(enum_cls: type[RoborockEnum], code: int) -> None:
    """An unrecognized V1 code falls back to 'unknown' instead of the first member."""
    assert enum_cls(code).name == "unknown"


@pytest.mark.parametrize(
    ("enum_cls", "code", "name"),
    [
        (RoborockStartType, 121, "matter"),
        (RoborockStartType, 822, "voice_routine"),
        (RoborockStartType, 823, "manual_routine"),
        (RoborockStartType, 824, "scheduled_routine"),
        (RoborockFinishReason, 13, "manual_interrupt"),
        (RoborockFinishReason, 78, "finished_cleaning"),
        (RoborockFinishReason, 79, "finished_cleaning"),
        (RoborockFinishReason, 80, "finished_cleaning"),
        (RoborockFinishReason, 81, "finished_cleaning"),
        (RoborockFinishReason, 122, "tidy_up_finished"),
        (RoborockFinishReason, 135, "object_patrol_success"),
        (RoborockFinishReason, 136, "object_patrol_fail"),
    ],
)
def test_v1_start_type_and_finish_reason_codes(enum_cls: type[RoborockEnum], code: int, name: str) -> None:
    """Start types and finish reasons added for newer features decode by name."""
    assert enum_cls(code).display_name == name


@pytest.mark.parametrize(
    ("code", "name"),
    [
        (4, "quick_build_map_not_complete"),
        (11, "segment_zone_clean_not_complete"),
    ],
)
def test_v1_in_cleaning_resume_codes(code: int, name: str) -> None:
    """The in_cleaning codes for unfinished map building and combined cleans decode by name."""
    assert RoborockInCleaning(code).name == name


@pytest.mark.parametrize(
    ("code", "expected_member"),
    [
        (37, RoborockStateCode.dancing_mode),
        (38, RoborockStateCode.sorting_items),
        (39, RoborockStateCode.remote_control_to_pick_up),
        (41, RoborockStateCode.retracting_the_arm),
    ],
)
def test_roborock_state_code_g20s_ultra_and_g30_space(
    code: int,
    expected_member: RoborockStateCode,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """State codes for G20S Ultra and G30 Space decode without warnings."""
    completed_warnings.clear()
    with caplog.at_level(logging.WARNING):
        state = RoborockStateCode(code)
        assert state is expected_member
        assert state.value == code
        assert state.display_name == expected_member.name
    assert "Missing RoborockStateCode" not in caplog.text
