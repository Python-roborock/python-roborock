"""Tests for A01 (Zeo) per-model feature gating."""

from dataclasses import fields

import pytest

from roborock.data.containers import RoborockBase
from roborock.data.zeo.zeo_code_mappings import ZeoFeatureBits
from roborock.devices.traits.a01.device_feature import (
    ZeoFeatures,
    build_feature_dp_list,
    build_force_load_dp_list,
    is_addition_type_control_auto_addition,
    is_dryer,
    is_hyperion_halia_hera,
    supports_default_setting,
    supports_feature_bits,
    supports_smart_clean,
    supports_uv_light,
)
from roborock.roborock_message import RoborockZeoProtocol


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("roborock.wm.a63", False),  # H1
        ("roborock.wm.a102", True),  # H1 Overseas
        ("roborock.wm.a90", False),  # H1 Lite / H1 Neo
        ("roborock.wm.a91", True),  # H1 Lite Overseas
        (None, True),  # unknown model: assume supported
    ],
)
def test_supports_default_setting(model: str | None, expected: bool) -> None:
    """DP 225 is unsupported on H1 (a63) and H1 Lite (a90)."""
    assert supports_default_setting(model) is expected


@pytest.mark.parametrize("model", ["roborock.wm.a63", "roborock.wm.a90"])
def test_force_load_omits_default_setting_for_h1(model: str) -> None:
    """H1 variants have a softener compartment but must not be queried for DP 225."""
    dp_list = build_force_load_dp_list(model)

    assert RoborockZeoProtocol.DEFAULT_SETTING not in dp_list
    # The remaining softener DPs are still queried.
    assert RoborockZeoProtocol.SOFTENER_SET in dp_list
    assert RoborockZeoProtocol.SOFTENER_TYPE in dp_list
    assert RoborockZeoProtocol.SOFTENER_EMPTY in dp_list


def test_force_load_keeps_default_setting_for_other_softener_models() -> None:
    """Other softener-equipped models still query DP 225."""
    assert RoborockZeoProtocol.DEFAULT_SETTING in build_force_load_dp_list("roborock.wm.a102")


def test_force_load_omits_default_setting_without_softener() -> None:
    """Models without a softener compartment never query DP 225."""
    assert RoborockZeoProtocol.DEFAULT_SETTING not in build_force_load_dp_list("roborock.wm.a92")


def test_zeo_features_is_robocockbase_dataclass() -> None:
    """ZeoFeatures is a RoborockBase dataclass matching ZeoFeatureBits member names."""
    assert issubclass(ZeoFeatures, RoborockBase)
    assert {f.name for f in fields(ZeoFeatures)} == {member.name for member in ZeoFeatureBits}


def test_zeo_features_zero_bits() -> None:
    """A zero bitfield enables no capabilities."""
    features = ZeoFeatures.from_feature_bits(0)

    assert features.get_supported_features() == []
    for f in fields(ZeoFeatures):
        assert getattr(features, f.name) is False


@pytest.mark.parametrize("feature", list(ZeoFeatureBits))
def test_zeo_features_individual_bits(feature: ZeoFeatureBits) -> None:
    """Each feature bit maps to the field of the same name."""
    features = ZeoFeatures.from_feature_bits(1 << feature.value)

    assert getattr(features, feature.name) is True
    assert features.get_supported_features() == [feature.name]


def test_zeo_features_all_bits_and_unknown_bits() -> None:
    """All known bits are parsed and unknown high bits are ignored."""
    raw = sum(1 << feature.value for feature in ZeoFeatureBits)
    features = ZeoFeatures.from_feature_bits(raw)

    assert all(getattr(features, f.name) is True for f in fields(ZeoFeatures))
    assert len(features.get_supported_features()) == len(list(ZeoFeatureBits))

    unknown = ZeoFeatures.from_feature_bits(1 << 30)
    assert unknown.get_supported_features() == []


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("roborock.cd.a188", True),
        ("roborock.cd.a258", True),
        ("roborock.wm.a92", False),
        (None, False),
    ],
)
def test_is_dryer(model: str | None, expected: bool) -> None:
    """Dryer models use the cd.* product ids."""
    assert is_dryer(model) is expected


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("roborock.wm.a63", False),
        ("roborock.wm.a90", False),
        ("roborock.wm.a92", True),
        (None, True),
    ],
)
def test_supports_feature_bits(model: str | None, expected: bool) -> None:
    """Entry-level devices lack DP 237; unknown models are assumed supported."""
    assert supports_feature_bits(model) is expected


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("roborock.wm.a92", True),  # M1
        ("roborock.wm.a142", True),  # Muse
        ("roborock.cd.a188", True),  # Apollo
        ("roborock.wm.a63", False),  # H1
        ("roborock.wm.a240", True),  # Halia
        (None, False),
    ],
)
def test_supports_smart_clean(model: str | None, expected: bool) -> None:
    """Smart-clean (DP 239) is limited to a model whitelist."""
    assert supports_smart_clean(model) is expected


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("roborock.wm.a92", True),
        ("roborock.wm.a63", False),
        ("roborock.cd.a188", True),  # Apollo
        (None, False),
    ],
)
def test_supports_uv_light(model: str | None, expected: bool) -> None:
    """UV light (DP 228) is gated by the series whitelist."""
    assert supports_uv_light(model) is expected


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("roborock.wm.a92", True),  # M1
        ("roborock.wm.a63", False),  # H1
        ("roborock.wm.a90", False),  # H1 Lite
        ("roborock.wm.a141", False),  # Hyperion
        (None, False),
    ],
)
def test_is_addition_type_control_auto_addition(model: str | None, expected: bool) -> None:
    """DetergentType controls auto-addition on models outside the excluded series."""
    assert is_addition_type_control_auto_addition(model) is expected


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("roborock.wm.a141", True),  # Hyperion
        ("roborock.wm.a240", True),  # Halia
        ("roborock.wm.a227", True),  # Hera
        ("roborock.wm.a92", False),  # M1
        ("roborock.cd.a188", False),
        (None, False),
    ],
)
def test_is_hyperion_halia_hera(model: str | None, expected: bool) -> None:
    """Hyperion / Halia / Hera series share the e==0 setter special case."""
    assert is_hyperion_halia_hera(model) is expected


def test_force_load_feature_dp_lists() -> None:
    """Model-specific force-load lists include only applicable DPs."""
    washer = build_force_load_dp_list("roborock.wm.a63")
    assert RoborockZeoProtocol.FEATURE_BITS not in washer

    smart_clean = build_force_load_dp_list("roborock.wm.a92")
    assert RoborockZeoProtocol.CUSTOM_PROGRAM_CLEANING_TIME in smart_clean
    assert RoborockZeoProtocol.TOTAL_TIME not in smart_clean

    non_smart_clean = build_force_load_dp_list("roborock.wm.a63")
    assert RoborockZeoProtocol.CUSTOM_PROGRAM_CLEANING_TIME not in non_smart_clean
    assert RoborockZeoProtocol.TOTAL_TIME not in non_smart_clean

    dryer = build_force_load_dp_list("roborock.cd.a188")
    assert RoborockZeoProtocol.DRYING_METHOD in dryer
    assert RoborockZeoProtocol.TOTAL_TIME not in dryer


def test_build_feature_dp_list_includes_fluff_need_and_deduplicates() -> None:
    """Enabled feature bits contribute their DPs once; DP 249 is not queried."""
    bits = (
        (1 << ZeoFeatureBits.fluff_clean_notification.value)
        | (1 << ZeoFeatureBits.expand_softener.value)
        | (1 << ZeoFeatureBits.wool_detergent.value)
    )

    dps = build_feature_dp_list(bits)

    assert RoborockZeoProtocol.IS_NEED_FLUFF_CLEAN in dps
    # 249 (FLUFF_CLEANED) is a write-only acknowledgement and must not be queried.
    assert RoborockZeoProtocol.FLUFF_CLEANED not in dps
    assert dps.count(RoborockZeoProtocol.SOFTENER_EXPANSION_TYPE) == 1

    assert build_feature_dp_list(0) == []


def test_build_feature_dp_list_wash_dry_linkage_is_model_specific() -> None:
    """DP 264/265 are only queried for wash-dry linkage on washers."""
    bits = 1 << ZeoFeatureBits.wash_dry_linkage.value

    washer_dps = build_feature_dp_list(bits, "roborock.wm.a92")
    assert RoborockZeoProtocol.WASH_DRY_LINKED in washer_dps
    assert RoborockZeoProtocol.DEVICE_BOUND in washer_dps
    assert RoborockZeoProtocol.CLOTH_PUT_IN in washer_dps
    assert RoborockZeoProtocol.CLOTH_READY_TO_DRY_COUNT_DOWN in washer_dps
    assert RoborockZeoProtocol.START_DRYER_ERROR in washer_dps

    dryer_dps = build_feature_dp_list(bits, "roborock.cd.a188")
    assert RoborockZeoProtocol.WASH_DRY_LINKED in dryer_dps
    assert RoborockZeoProtocol.DEVICE_BOUND in dryer_dps
    assert RoborockZeoProtocol.CLOTH_PUT_IN in dryer_dps
    assert RoborockZeoProtocol.CLOTH_READY_TO_DRY_COUNT_DOWN not in dryer_dps
    assert RoborockZeoProtocol.START_DRYER_ERROR not in dryer_dps
