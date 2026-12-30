"""Tests for the typed Zeo traits (command/settings/status).

Unlike the lazy design, these traits are built eagerly and are projected from
the same raw datapoints that feed ``values``: unsolicited pushes, query
responses, and the initial cloud status snapshot.
"""

import pytest

from roborock.data.zeo.zeo_code_mappings import ZeoFeatureBits, ZeoMode
from roborock.data.zeo.zeo_containers import ZeoSoundPackageInfo
from roborock.devices.traits.a01 import ZeoApi
from roborock.devices.traits.a01.device_feature import build_force_load_dp_list
from roborock.roborock_message import RoborockZeoProtocol
from tests.fixtures.channel_fixtures import FakeChannel
from tests.protocols.common import build_a01_message

STATE = int(RoborockZeoProtocol.STATE)
MODE = int(RoborockZeoProtocol.MODE)
WASHING_LEFT = int(RoborockZeoProtocol.WASHING_LEFT)
FEATURE_BITS = int(RoborockZeoProtocol.FEATURE_BITS)


@pytest.fixture(name="fake_channel")
def fake_channel_fixture() -> FakeChannel:
    return FakeChannel()


@pytest.fixture(name="zeo_api")
def zeo_api_fixture(fake_channel: FakeChannel) -> ZeoApi:
    return ZeoApi(fake_channel)  # type: ignore[arg-type]


async def test_zeo_traits_track_pushes(zeo_api: ZeoApi, fake_channel: FakeChannel) -> None:
    """Unsolicited pushes are projected into the typed traits."""
    fake_channel.response_queue.append(build_a01_message({int(dp): 0 for dp in build_force_load_dp_list(None)}))
    await zeo_api.start()

    fake_channel.notify_subscribers(build_a01_message({STATE: 6, MODE: 1, WASHING_LEFT: 12}))

    assert zeo_api.settings.mode == ZeoMode.wash
    assert zeo_api.status.state is not None
    assert zeo_api.status.washing_left == 12

    # A partial push only updates the reported DP, leaving the rest intact.
    fake_channel.notify_subscribers(build_a01_message({MODE: 2}))

    assert zeo_api.settings.mode == ZeoMode.wash_and_dry
    assert zeo_api.status.washing_left == 12


async def test_zeo_traits_seeded_from_initial_status(fake_channel: FakeChannel) -> None:
    """The cloud status snapshot seeds the traits without a device round trip."""
    api = ZeoApi(fake_channel, initial_status={STATE: 6, MODE: 1})  # type: ignore[arg-type]

    assert api.settings.mode == ZeoMode.wash
    assert api.status.state is not None
    # The shared `values` view is seeded from the same snapshot.
    assert api.values[RoborockZeoProtocol.STATE] == "spinning"


async def test_features_seeded_from_initial_status(fake_channel: FakeChannel) -> None:
    """A cloud status snapshot carrying DP 237 populates api.features immediately."""
    bit = 1 << ZeoFeatureBits.silent_mode.value
    api = ZeoApi(fake_channel, initial_status={FEATURE_BITS: bit})  # type: ignore[arg-type]

    assert api.features is not None
    assert api.features.silent_mode is True
    assert api.supports(ZeoFeatureBits.silent_mode) is True


async def test_features_updated_from_mqtt_push(zeo_api: ZeoApi, fake_channel: FakeChannel) -> None:
    """A pushed FEATURE_BITS DP refreshes the parsed capabilities."""
    fake_channel.response_queue.append(build_a01_message({int(dp): 0 for dp in build_force_load_dp_list(None)}))
    await zeo_api.start()
    assert zeo_api.features is not None
    assert zeo_api.features.silent_mode is False

    fake_channel.notify_subscribers(build_a01_message({FEATURE_BITS: 1 << ZeoFeatureBits.silent_mode.value}))

    assert zeo_api.features is not None
    assert zeo_api.features.silent_mode is True
    assert zeo_api.supports(ZeoFeatureBits.silent_mode) is True


async def test_features_updated_from_unsubscribed_query(zeo_api: ZeoApi, fake_channel: FakeChannel) -> None:
    """A query response for DP 237 also refreshes the parsed capabilities."""
    fake_channel.response_queue.append(build_a01_message({FEATURE_BITS: 1 << ZeoFeatureBits.smart_hosting.value}))

    await zeo_api.query_values([RoborockZeoProtocol.FEATURE_BITS])

    assert zeo_api.features is not None
    assert zeo_api.features.smart_hosting is True
    assert zeo_api.features.silent_mode is False


def test_protocol_sound_state_alias_kept() -> None:
    """SND_STATE remains a backward-compatible alias for SOUND_PACKAGE_INFO."""
    assert RoborockZeoProtocol.SND_STATE is RoborockZeoProtocol.SOUND_PACKAGE_INFO


async def test_zeo_traits_are_built_eagerly(zeo_api: ZeoApi) -> None:
    """The typed traits exist (and are empty) before any message arrives."""
    assert zeo_api.settings.mode is None
    assert zeo_api.status.state is None
    assert zeo_api.features is None
    assert zeo_api.command is not None


async def test_update_sound_package_info_returns_dataclass(zeo_api: ZeoApi, fake_channel: FakeChannel) -> None:
    """DP 10004 is returned as a ZeoSoundPackageInfo dataclass."""
    fake_channel.response_queue.append(
        build_a01_message(
            {
                int(RoborockZeoProtocol.SOUND_PACKAGE_INFO): {
                    "sid_in_use": 21,
                    "location": "de",
                    "language": "en",
                }
            }
        )
    )

    info = await zeo_api.update_sound_package_info()

    assert isinstance(info, ZeoSoundPackageInfo)
    assert info.sid_in_use == 21
    assert info.location == "de"
    assert info.language == "en"


async def test_update_sound_package_info_invalid_payload_returns_none(
    zeo_api: ZeoApi, fake_channel: FakeChannel
) -> None:
    """A non-object DP value is filtered out instead of leaking a raw value."""
    fake_channel.response_queue.append(build_a01_message({int(RoborockZeoProtocol.SOUND_PACKAGE_INFO): 123}))

    assert await zeo_api.update_sound_package_info() is None
