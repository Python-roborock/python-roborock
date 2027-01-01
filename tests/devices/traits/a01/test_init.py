import datetime
import json
from typing import Any

import pytest
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
from freezegun import freeze_time

from roborock.data import DyadScheduleTask
from roborock.data.zeo.zeo_code_mappings import ZeoFeatureBits
from roborock.devices.traits.a01 import DyadApi, ZeoApi, create
from roborock.devices.traits.a01.device_feature import build_force_load_dp_list
from roborock.roborock_message import RoborockDyadDataProtocol, RoborockMessageProtocol, RoborockZeoProtocol
from roborock.testing.a01_simulator import DEFAULT_DYAD_PRODUCT
from tests.fixtures.channel_fixtures import FakeChannel
from tests.protocols.common import build_a01_message


@pytest.fixture(name="fake_channel")
def fake_channel_fixture() -> FakeChannel:
    return FakeChannel()


@pytest.fixture(name="dyad_api")
def dyad_api_fixture(fake_channel: FakeChannel) -> DyadApi:
    return DyadApi(fake_channel)  # type: ignore[arg-type]


@pytest.fixture(name="zeo_api")
def zeo_api_fixture(fake_channel: FakeChannel) -> ZeoApi:
    return ZeoApi(fake_channel)  # type: ignore[arg-type]


async def test_dyad_api_query_values(dyad_api: DyadApi, fake_channel: FakeChannel):
    """Test that DyadApi currently returns raw values without conversion."""
    fake_channel.response_queue.append(
        build_a01_message(
            {
                209: 1,  # POWER
                201: 6,  # STATUS
                207: 3,  # WATER_LEVEL
                214: 120,  # MESH_LEFT
                215: 90,  # BRUSH_LEFT
                227: 85,  # SILENT_MODE_START_TIME
                229: "3,4,5",  # RECENT_RUN_TIME
                230: 123456,  # TOTAL_RUN_TIME
                222: 1,  # STAND_LOCK_AUTO_RUN
                224: 0,  # AUTO_DRY_MODE
            }
        )
    )
    result = await dyad_api.query_values(
        [
            RoborockDyadDataProtocol.POWER,
            RoborockDyadDataProtocol.STATUS,
            RoborockDyadDataProtocol.WATER_LEVEL,
            RoborockDyadDataProtocol.MESH_LEFT,
            RoborockDyadDataProtocol.BRUSH_LEFT,
            RoborockDyadDataProtocol.SILENT_MODE_START_TIME,
            RoborockDyadDataProtocol.RECENT_RUN_TIME,
            RoborockDyadDataProtocol.TOTAL_RUN_TIME,
            RoborockDyadDataProtocol.STAND_LOCK_AUTO_RUN,
            RoborockDyadDataProtocol.AUTO_DRY_MODE,
        ]
    )
    assert result == {
        RoborockDyadDataProtocol.POWER: 1,
        RoborockDyadDataProtocol.STATUS: "self_clean_deep_cleaning",
        RoborockDyadDataProtocol.WATER_LEVEL: "l3",
        RoborockDyadDataProtocol.MESH_LEFT: 352800,
        RoborockDyadDataProtocol.BRUSH_LEFT: 354600,
        RoborockDyadDataProtocol.SILENT_MODE_START_TIME: datetime.time(1, 25),
        RoborockDyadDataProtocol.RECENT_RUN_TIME: [3, 4, 5],
        RoborockDyadDataProtocol.TOTAL_RUN_TIME: 123456,
        RoborockDyadDataProtocol.STAND_LOCK_AUTO_RUN: True,
        RoborockDyadDataProtocol.AUTO_DRY_MODE: False,
    }

    assert len(fake_channel.published_messages) == 1
    message = fake_channel.published_messages[0]
    assert message.protocol == RoborockMessageProtocol.RPC_REQUEST
    assert message.version == b"A01"
    assert message.payload is not None
    payload_data = json.loads(unpad(message.payload, AES.block_size))
    assert payload_data["dps"] == {"10000": "[209, 201, 207, 214, 215, 227, 229, 230, 222, 224]"}
    assert "t" in payload_data


@pytest.mark.parametrize(
    ("query", "response", "expected_result"),
    [
        (
            [RoborockDyadDataProtocol.STATUS],
            {
                7: 1,
                RoborockDyadDataProtocol.STATUS: 3,
                9999: -3,
            },
            {
                RoborockDyadDataProtocol.STATUS: "charging",
            },
        ),
        (
            [RoborockDyadDataProtocol.SILENT_MODE_START_TIME],
            {
                RoborockDyadDataProtocol.SILENT_MODE_START_TIME: "invalid",
            },
            {
                RoborockDyadDataProtocol.SILENT_MODE_START_TIME: None,
            },
        ),
        (
            [RoborockDyadDataProtocol.SILENT_MODE_START_TIME],
            {
                RoborockDyadDataProtocol.SILENT_MODE_START_TIME: 85,
                RoborockDyadDataProtocol.POWER: 2,
                9999: -3,
            },
            {
                RoborockDyadDataProtocol.SILENT_MODE_START_TIME: datetime.time(1, 25),
            },
        ),
    ],
    ids=[
        "ignored-unknown-protocol",
        "invalid-value",
        "additional-returned-values",
    ],
)
async def test_dyad_invalid_response_value(
    query: list[RoborockDyadDataProtocol],
    response: dict[int, Any],
    expected_result: dict[RoborockDyadDataProtocol, Any],
    dyad_api: DyadApi,
    fake_channel: FakeChannel,
):
    """Test that DyadApi currently returns raw values without conversion."""
    fake_channel.response_queue.append(build_a01_message(response))

    result = await dyad_api.query_values(query)
    assert result == expected_result


async def test_dyad_values_track_pushes(dyad_api: DyadApi, fake_channel: FakeChannel):
    """Pushed values are merged into `values` in arrival order."""
    assert dyad_api.values == {}
    await dyad_api.start()

    fake_channel.notify_subscribers(build_a01_message({201: 6, 209: 80}))
    assert dyad_api.values == {
        RoborockDyadDataProtocol.STATUS: "self_clean_deep_cleaning",
        RoborockDyadDataProtocol.POWER: 80,
    }

    fake_channel.notify_subscribers(build_a01_message({209: 50, 999: 1}))
    assert dyad_api.values == {
        RoborockDyadDataProtocol.STATUS: "self_clean_deep_cleaning",
        RoborockDyadDataProtocol.POWER: 50,
    }


async def test_dyad_f25_ultra_status_snapshot(dyad_api: DyadApi, fake_channel: FakeChannel):
    """Data points pushed by an F25 Ultra (roborock.wdv.a194) are decoded."""
    await dyad_api.start()

    fake_channel.notify_subscribers(
        build_a01_message({238: 0, 239: 1, 240: 1, 241: 2, 242: 3, 243: 2, 244: 3, 245: 2, 246: 0, 247: 100, 248: 0})
    )
    fake_channel.notify_subscribers(build_a01_message({270: 0, 271: 3, 272: 5}))

    assert dyad_api.values == {
        RoborockDyadDataProtocol.SET_CLEANSER_AMOUNT: "off",
        RoborockDyadDataProtocol.AUTO_SMART_SELF_CLEAN_SET: True,
        RoborockDyadDataProtocol.LIGHT_SET: True,
        RoborockDyadDataProtocol.CLEAN_ASSIST_POWER_SET: "moderate",
        RoborockDyadDataProtocol.SELF_CLEAN_WATER_TEMP_LEVEL_SET: "high",
        RoborockDyadDataProtocol.DOCK_TYPE: 2,
        RoborockDyadDataProtocol.WATER_MODE_SUCTION: "l3",
        RoborockDyadDataProtocol.WATER_MODE_BRUSH_SPEED: "l2",
        RoborockDyadDataProtocol.CHARGE_ERROR_STATUS: False,
        RoborockDyadDataProtocol.DRYING_RATE: 100,
        RoborockDyadDataProtocol.FLAT_STATUS: "standing",
        RoborockDyadDataProtocol.SELF_CLEAN_CUR_MODE: "smart",
        RoborockDyadDataProtocol.SELF_CLEAN_CUR_TEMP: "high",
        RoborockDyadDataProtocol.DRY_CUR_MODE: "fast",
    }


@pytest.mark.parametrize(
    ("protocol", "raw", "expected"),
    [
        (RoborockDyadDataProtocol.SET_CLEANSER_AMOUNT, 0, "off"),
        (RoborockDyadDataProtocol.SET_CLEANSER_AMOUNT, 1, "low"),
        (RoborockDyadDataProtocol.SET_CLEANSER_AMOUNT, 2, "standard"),
        (RoborockDyadDataProtocol.SET_CLEANSER_AMOUNT, 3, "high"),
        (RoborockDyadDataProtocol.SET_CLEANSER_AMOUNT, 42, "unknown"),
        (RoborockDyadDataProtocol.CLEAN_ASSIST_POWER_SET, 1, "gentle"),
        (RoborockDyadDataProtocol.CLEAN_ASSIST_POWER_SET, 2, "moderate"),
        (RoborockDyadDataProtocol.CLEAN_ASSIST_POWER_SET, 3, "strong"),
        (RoborockDyadDataProtocol.SELF_CLEAN_WATER_TEMP_LEVEL_SET, 3, "high"),
        (RoborockDyadDataProtocol.SELF_CLEAN_WATER_TEMP_LEVEL_SET, 4, "steam"),
        (RoborockDyadDataProtocol.SELF_CLEAN_WATER_TEMP_LEVEL_SET, 1, "low"),
        (RoborockDyadDataProtocol.SELF_CLEAN_WATER_TEMP_LEVEL_SET, 2, "mid"),
        (RoborockDyadDataProtocol.SELF_CLEAN_WATER_TEMP_LEVEL_SET, 9, "unknown"),
        (RoborockDyadDataProtocol.SELF_CLEAN_CUR_TEMP, 4, "steam"),
        (RoborockDyadDataProtocol.SELF_CLEAN_CUR_MODE, 0, "smart"),
        (RoborockDyadDataProtocol.SELF_CLEAN_CUR_MODE, 1, "standard"),
        (RoborockDyadDataProtocol.SELF_CLEAN_CUR_MODE, 2, "deep"),
        (RoborockDyadDataProtocol.WATER_MODE_SUCTION, 4, "l4"),
        (RoborockDyadDataProtocol.LIGHT_SET, 0, False),
        (RoborockDyadDataProtocol.AUTO_SMART_SELF_CLEAN_SET, 0, False),
        (RoborockDyadDataProtocol.CHARGE_ERROR_STATUS, 1, True),
        (RoborockDyadDataProtocol.AUTO_SELF_CLEAN_SET, 1, True),
        (RoborockDyadDataProtocol.AUTO_SELF_CLEAN_SET, 0, False),
        (RoborockDyadDataProtocol.AUTO_SELF_CLEAN_SET_MODE, 2, "deep"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 0, "stop"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 1, "forward"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 2, "backward"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 3, "left"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 4, "right"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 5, "forward_left"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 6, "forward_right"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 7, "backward_left"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 8, "backward_right"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 9, "exit"),
        (RoborockDyadDataProtocol.POWERWHEEL_DIRECTION, 10, "unknown"),
        (RoborockDyadDataProtocol.FLAT_STATUS, 1, "flat"),
        (RoborockDyadDataProtocol.FLAT_STATUS, 2, "error"),
        (RoborockDyadDataProtocol.FLAT_STATUS, 3, "unknown"),
        (RoborockDyadDataProtocol.STATUS, 15, "combination"),
        (RoborockDyadDataProtocol.ERROR, 20010, "dirty_tank_or_filter_not_installed"),
        (RoborockDyadDataProtocol.ERROR, 20011, "squeegee_out_of_position"),
        (RoborockDyadDataProtocol.ERROR, 12345, "unknown"),
        (RoborockDyadDataProtocol.FEATURE_INFO, 102, 102),
        (RoborockDyadDataProtocol.SELF_CLEAN_PROGRESS, 50, 50),
        (RoborockDyadDataProtocol.SPRAY_MODE, 0, "only_hot_water"),
        (RoborockDyadDataProtocol.SPRAY_MODE, 1, "all_modes"),
        (RoborockDyadDataProtocol.SPRAY_MODE, 2, "off"),
        (RoborockDyadDataProtocol.SPRAY_MODE, 3, "unknown"),
        (RoborockDyadDataProtocol.TRIGGER_MODE, 0, "hold_to_boost"),
        (RoborockDyadDataProtocol.TRIGGER_MODE, 1, "press_two_seconds_to_boost"),
        (RoborockDyadDataProtocol.TRIGGER_MODE, 2, "unknown"),
        (RoborockDyadDataProtocol.BATTERY_THRESHOLD, 3, 3),
        (RoborockDyadDataProtocol.MECHANICAL_ARM, 0, False),
        (RoborockDyadDataProtocol.MECHANICAL_ARM, 1, True),
        (RoborockDyadDataProtocol.SELF_CLEAN_REMINDER, 0, False),
        (RoborockDyadDataProtocol.SELF_CLEAN_REMINDER, 1, True),
        (RoborockDyadDataProtocol.POWERWHEEL_SPEED, 15, 15),
        (RoborockDyadDataProtocol.DRY_CUR_MODE, 5, "fast"),
        (RoborockDyadDataProtocol.DRY_CUR_MODE, 22, "silent"),
        (RoborockDyadDataProtocol.DRY_CUR_MODE, 7, "unknown"),
        (RoborockDyadDataProtocol.SILENT_DRY_DURATION, 22, 22),
    ],
)
async def test_dyad_f25_ultra_value_conversion(
    protocol: RoborockDyadDataProtocol,
    raw: int,
    expected: Any,
    dyad_api: DyadApi,
    fake_channel: FakeChannel,
):
    """Values observed on an F25 Ultra while changing settings in the app."""
    await dyad_api.start()
    fake_channel.notify_subscribers(build_a01_message({int(protocol): raw}))
    assert dyad_api.values == {protocol: expected}


async def test_dyad_update_listener(dyad_api: DyadApi, fake_channel: FakeChannel):
    """Update listeners are notified when a value changes, not on identical pushes."""
    updates: list[dict[RoborockDyadDataProtocol, Any]] = []
    unsub = dyad_api.add_update_listener(lambda: updates.append(dyad_api.values))
    await dyad_api.start()

    fake_channel.notify_subscribers(build_a01_message({209: 80}))
    assert updates == [{RoborockDyadDataProtocol.POWER: 80}]

    fake_channel.notify_subscribers(build_a01_message({209: 80}))
    assert len(updates) == 1

    fake_channel.notify_subscribers(build_a01_message({209: 50}))
    assert len(updates) == 2
    assert updates[1] == {RoborockDyadDataProtocol.POWER: 50}

    unsub()
    fake_channel.notify_subscribers(build_a01_message({209: 20}))
    assert len(updates) == 2


async def test_dyad_query_values_updates_values(dyad_api: DyadApi, fake_channel: FakeChannel):
    """Query responses populate `values` even without an active subscription."""
    fake_channel.response_queue.append(build_a01_message({201: 6, 209: 80}))
    await dyad_api.query_values([RoborockDyadDataProtocol.STATUS, RoborockDyadDataProtocol.POWER])

    assert dyad_api.values == {
        RoborockDyadDataProtocol.STATUS: "self_clean_deep_cleaning",
        RoborockDyadDataProtocol.POWER: 80,
    }
    assert dyad_api.last_message_time is not None


async def test_dyad_query_response_does_not_overwrite_newer_push(dyad_api: DyadApi, fake_channel: FakeChannel):
    """A push arriving while the query is still in flight wins over the query response."""
    await dyad_api.start()
    fake_channel.response_queue.append(build_a01_message({209: 80}))

    # Deliver the push in the suspension window between the response arriving
    # and query_values() returning.
    async def push_before_query_returns() -> None:
        fake_channel.notify_subscribers(build_a01_message({209: 50}))

    fake_channel.health_manager.on_success = push_before_query_returns  # type: ignore[method-assign]

    result = await dyad_api.query_values([RoborockDyadDataProtocol.POWER])
    assert result == {RoborockDyadDataProtocol.POWER: 80}
    assert dyad_api.values == {RoborockDyadDataProtocol.POWER: 50}


async def test_dyad_last_message_time(dyad_api: DyadApi, fake_channel: FakeChannel):
    """Every decoded message updates last_message_time, even an identical heartbeat."""
    assert dyad_api.last_message_time is None
    await dyad_api.start()

    with freeze_time("2026-08-31 10:00:00") as frozen:
        fake_channel.notify_subscribers(build_a01_message({209: 80}))
        first = dyad_api.last_message_time
        assert first is not None

        frozen.tick(datetime.timedelta(seconds=30))
        fake_channel.notify_subscribers(build_a01_message({209: 80}))
        assert dyad_api.last_message_time == first + datetime.timedelta(seconds=30)


async def test_dyad_initial_status_seeds_values(fake_channel: FakeChannel):
    """The cloud status snapshot populates `values` without a device round trip."""
    api = DyadApi(fake_channel, initial_status={201: 6, 209: 80, 999: 1})  # type: ignore[arg-type]

    assert api.values == {
        RoborockDyadDataProtocol.STATUS: "self_clean_deep_cleaning",
        RoborockDyadDataProtocol.POWER: 80,
    }
    assert api.last_message_time is None


async def test_create_seeds_values_from_device_status(fake_channel: FakeChannel):
    """create() normalizes the string-keyed cloud snapshot before seeding."""
    api = create(DEFAULT_DYAD_PRODUCT, fake_channel, device_status={"201": 6, "209": 80})  # type: ignore[arg-type]

    assert isinstance(api, DyadApi)
    assert api.values == {
        RoborockDyadDataProtocol.STATUS: "self_clean_deep_cleaning",
        RoborockDyadDataProtocol.POWER: 80,
    }


PRODUCT_INFO_JSON = json.dumps(
    {
        "sn": "TESTSERIAL",
        "ssid": "test-network",
        "timezone": "Europe/Warsaw",
        "posix_timezone": "CET-1CEST,M3.5.0/2,M10.5.0/3",
        "ip": "192.0.2.1",
        "mac": "00:00:5e:00:53:01",
        "rssi": -53,
        "oba": {"bom": "A.01"},
    }
)


SND_STATE_JSON = '{"sid_in_use":21,"sid_version":3,"location":"de","bom":"A.01","language":"en"}'


def assert_json_string_data_points_decoded(values: dict[RoborockDyadDataProtocol, Any]) -> None:
    assert values[RoborockDyadDataProtocol.SND_STATE].sid_in_use == 21
    product_info = values[RoborockDyadDataProtocol.PRODUCT_INFO]
    assert product_info.sn == "TESTSERIAL"
    assert product_info.posix_timezone == "CET-1CEST,M3.5.0/2,M10.5.0/3"
    assert product_info.oba == {"bom": "A.01"}


async def test_dyad_decodes_json_string_data_points_from_status_snapshot(fake_channel: FakeChannel):
    """The cloud status snapshot holds product info and voice pack state as JSON strings."""
    api = create(
        DEFAULT_DYAD_PRODUCT,
        fake_channel,  # type: ignore[arg-type]
        device_status={"10004": SND_STATE_JSON, "10005": PRODUCT_INFO_JSON},
    )

    assert_json_string_data_points_decoded(api.values)  # type: ignore[arg-type]


async def test_dyad_decodes_json_string_data_points_from_push(dyad_api: DyadApi, fake_channel: FakeChannel):
    """The device pushes product info and voice pack state as JSON strings over MQTT."""
    await dyad_api.start()
    fake_channel.notify_subscribers(build_a01_message({10004: SND_STATE_JSON, 10005: PRODUCT_INFO_JSON}))

    assert_json_string_data_points_decoded(dyad_api.values)


async def test_dyad_decodes_json_string_data_points_from_query(dyad_api: DyadApi, fake_channel: FakeChannel):
    """Query responses over MQTT hold product info and voice pack state as JSON strings."""
    fake_channel.response_queue.append(build_a01_message({10004: SND_STATE_JSON, 10005: PRODUCT_INFO_JSON}))

    result = await dyad_api.query_values([RoborockDyadDataProtocol.SND_STATE, RoborockDyadDataProtocol.PRODUCT_INFO])

    assert_json_string_data_points_decoded(result)


@pytest.mark.parametrize("value", ["", "not json", None])
async def test_dyad_invalid_json_string_data_point(fake_channel: FakeChannel, value: str | None):
    """A malformed JSON data point leaves the value unset."""
    api = create(DEFAULT_DYAD_PRODUCT, fake_channel, device_status={"10005": value})  # type: ignore[arg-type]

    assert api.values == {}


async def test_dyad_as_dict_is_plain_data(fake_channel: FakeChannel):
    """Decoded values are converted to JSON serializable data for diagnostics."""
    api = create(
        DEFAULT_DYAD_PRODUCT,
        fake_channel,  # type: ignore[arg-type]
        device_status={
            "201": 3,
            "227": 1320,
            "10002": '[{"id":1,"on":false,"cron":"15 14 31 10 *","dpAction":{"200":1}}]',
            "10005": PRODUCT_INFO_JSON,
        },
    )

    data = api.as_dict()

    assert data["status"] == "charging"
    assert data["silent_mode_start_time"] == "22:00:00"
    assert data["schedule_task"][0]["cron"] == "15 14 31 10 *"
    assert data["product_info"]["timezone"] == "Europe/Warsaw"


async def test_zeo_as_dict(fake_channel: FakeChannel):
    """Zeo state is keyed by data point name for diagnostics."""
    api = ZeoApi(fake_channel, initial_status={RoborockZeoProtocol.COUNTDOWN.value: 5})  # type: ignore[arg-type]

    assert api.as_dict() == {RoborockZeoProtocol.COUNTDOWN.name: 5}


async def test_dyad_close_stops_tracking(dyad_api: DyadApi, fake_channel: FakeChannel):
    """After close(), pushes no longer update `values`."""
    await dyad_api.start()
    fake_channel.notify_subscribers(build_a01_message({209: 80}))
    assert dyad_api.values == {RoborockDyadDataProtocol.POWER: 80}

    dyad_api.close()
    fake_channel.notify_subscribers(build_a01_message({209: 50}))
    assert dyad_api.values == {RoborockDyadDataProtocol.POWER: 80}


async def test_zeo_values_track_pushes(zeo_api: ZeoApi, fake_channel: FakeChannel):
    """Pushed values are merged into `values` after start()."""
    force_load_response = {int(dp): 0 for dp in build_force_load_dp_list(None)}
    fake_channel.response_queue.append(build_a01_message(force_load_response))
    await zeo_api.start()

    fake_channel.notify_subscribers(build_a01_message({203: 6, 218: 12}))
    assert zeo_api.values[RoborockZeoProtocol.STATE] == "spinning"
    assert zeo_api.values[RoborockZeoProtocol.WASHING_LEFT] == 12

    fake_channel.notify_subscribers(build_a01_message({203: 7}))
    assert zeo_api.values[RoborockZeoProtocol.STATE] == "drying"
    assert zeo_api.values[RoborockZeoProtocol.WASHING_LEFT] == 12


async def test_dyad_add_listener(dyad_api: DyadApi, fake_channel: FakeChannel):
    """add_listener delivers decoded values for pushed messages and skips unknown codes."""
    received: list[dict[RoborockDyadDataProtocol, Any]] = []
    unsub = await dyad_api.add_listener(received.append)

    fake_channel.notify_subscribers(build_a01_message({206: 3, 209: 80, 216: 0, 999: 1}))

    assert received == [
        {
            RoborockDyadDataProtocol.SUCTION: "l3",
            RoborockDyadDataProtocol.POWER: 80,
            RoborockDyadDataProtocol.ERROR: "none",
        }
    ]

    unsub()
    fake_channel.notify_subscribers(build_a01_message({206: 1}))
    assert len(received) == 1


async def test_zeo_api_query_values(zeo_api: ZeoApi, fake_channel: FakeChannel):
    """Test that ZeoApi currently returns raw values without conversion."""
    fake_channel.response_queue.append(
        build_a01_message(
            {
                203: 6,  # spinning
                207: 3,  # medium
                226: 1,
                227: 0,
                224: 1,  # Times after clean. Testing int value
                218: 0,  # Washing left. Testing zero int value
            }
        )
    )
    result = await zeo_api.query_values(
        [
            RoborockZeoProtocol.STATE,
            RoborockZeoProtocol.TEMP,
            RoborockZeoProtocol.DETERGENT_EMPTY,
            RoborockZeoProtocol.SOFTENER_EMPTY,
            RoborockZeoProtocol.TIMES_AFTER_CLEAN,
            RoborockZeoProtocol.WASHING_LEFT,
        ]
    )
    assert result == {
        # Note: Bug here, should return enum/bool values
        RoborockZeoProtocol.STATE: "spinning",
        RoborockZeoProtocol.TEMP: "medium",
        RoborockZeoProtocol.DETERGENT_EMPTY: True,
        RoborockZeoProtocol.SOFTENER_EMPTY: False,
        RoborockZeoProtocol.TIMES_AFTER_CLEAN: 1,
        RoborockZeoProtocol.WASHING_LEFT: 0,
    }

    assert len(fake_channel.published_messages) == 1
    message = fake_channel.published_messages[0]
    assert message.protocol == RoborockMessageProtocol.RPC_REQUEST
    assert message.version == b"A01"
    assert message.payload is not None
    payload_data = json.loads(unpad(message.payload, AES.block_size))
    assert payload_data["dps"] == {"10000": "[203, 207, 226, 227, 224, 218]"}
    assert "t" in payload_data


@pytest.mark.parametrize(
    ("query", "response", "expected_result"),
    [
        (
            [RoborockZeoProtocol.STATE],
            {
                7: 1,
                RoborockZeoProtocol.STATE: 1,
                9999: -3,
            },
            {
                RoborockZeoProtocol.STATE: "standby",
            },
        ),
        (
            [RoborockZeoProtocol.WASHING_LEFT],
            {
                RoborockZeoProtocol.WASHING_LEFT: "invalid",
            },
            {
                RoborockZeoProtocol.WASHING_LEFT: None,
            },
        ),
        (
            [RoborockZeoProtocol.STATE],
            {
                RoborockZeoProtocol.STATE: 1,
                RoborockZeoProtocol.WASHING_LEFT: 2,
                9999: -3,
            },
            {
                RoborockZeoProtocol.STATE: "standby",
            },
        ),
    ],
    ids=[
        "ignored-unknown-protocol",
        "invalid-value",
        "additional-returned-values",
    ],
)
async def test_zeo_invalid_response_value(
    query: list[RoborockZeoProtocol],
    response: dict[int, Any],
    expected_result: dict[RoborockZeoProtocol, Any],
    zeo_api: ZeoApi,
    fake_channel: FakeChannel,
):
    """Test that ZeoApi currently returns raw values without conversion."""
    fake_channel.response_queue.append(build_a01_message(response))

    result = await zeo_api.query_values(query)
    assert result == expected_result


async def test_dyad_partial_query_leaves_missing_values_none(
    dyad_api: DyadApi, fake_channel: FakeChannel, monkeypatch: pytest.MonkeyPatch
):
    """A data point the device does not report is None rather than a converted default."""
    monkeypatch.setattr("roborock.devices.rpc.a01_channel._TIMEOUT", 0.01)
    fake_channel.response_queue.append(build_a01_message({201: 3}))

    result = await dyad_api.query_values([RoborockDyadDataProtocol.STATUS, RoborockDyadDataProtocol.AUTO_DRY])

    assert result == {RoborockDyadDataProtocol.STATUS: "charging", RoborockDyadDataProtocol.AUTO_DRY: None}
    assert dyad_api.values == {RoborockDyadDataProtocol.STATUS: "charging"}


async def test_zeo_partial_query_keeps_known_values(fake_channel: FakeChannel, monkeypatch: pytest.MonkeyPatch):
    """Unreported data points are None and do not replace previously known values."""
    monkeypatch.setattr("roborock.devices.rpc.a01_channel._TIMEOUT", 0.01)
    zeo_api = ZeoApi(fake_channel, initial_status={227: 1, 214: 2})  # type: ignore[arg-type]
    fake_channel.response_queue.append(build_a01_message({203: 1}))

    result = await zeo_api.query_values(
        [RoborockZeoProtocol.STATE, RoborockZeoProtocol.SOFTENER_TYPE, RoborockZeoProtocol.SOFTENER_EMPTY]
    )

    assert result == {
        RoborockZeoProtocol.STATE: "standby",
        RoborockZeoProtocol.SOFTENER_TYPE: None,
        RoborockZeoProtocol.SOFTENER_EMPTY: None,
    }
    assert zeo_api.values == {
        RoborockZeoProtocol.STATE: "standby",
        RoborockZeoProtocol.SOFTENER_TYPE: "medium",
        RoborockZeoProtocol.SOFTENER_EMPTY: True,
    }


async def test_zeo_start_without_feature_bits(
    zeo_api: ZeoApi, fake_channel: FakeChannel, monkeypatch: pytest.MonkeyPatch
):
    """Start succeeds when the device does not report FEATURE_BITS; no feature is supported."""
    monkeypatch.setattr("roborock.devices.rpc.a01_channel._TIMEOUT", 0.01)
    force_load_response = {
        int(dp): 0 for dp in build_force_load_dp_list(None) if dp != RoborockZeoProtocol.FEATURE_BITS
    }
    fake_channel.response_queue.append(build_a01_message(force_load_response))

    await zeo_api.start()

    assert not any(zeo_api.supports(feature) for feature in ZeoFeatureBits)


async def test_zeo_restart_without_feature_bits_keeps_features(
    zeo_api: ZeoApi, fake_channel: FakeChannel, monkeypatch: pytest.MonkeyPatch
):
    """A restart whose reply omits FEATURE_BITS keeps the previously reported features."""
    monkeypatch.setattr("roborock.devices.rpc.a01_channel._TIMEOUT", 0.01)
    force_load_response = {int(dp): 0 for dp in build_force_load_dp_list(None)}
    force_load_response[RoborockZeoProtocol.FEATURE_BITS] = 1 << ZeoFeatureBits.dry_care.value
    fake_channel.response_queue.append(build_a01_message(force_load_response))
    fake_channel.response_queue.append(build_a01_message({244: 1}))
    await zeo_api.start()

    del force_load_response[RoborockZeoProtocol.FEATURE_BITS]
    fake_channel.response_queue.append(build_a01_message(force_load_response))
    fake_channel.response_queue.append(build_a01_message({244: 1}))
    await zeo_api.start()

    assert zeo_api.supports(ZeoFeatureBits.dry_care)
    assert len(fake_channel.published_messages) == 4
    assert fake_channel.published_messages[3].payload is not None
    payload_data = json.loads(unpad(fake_channel.published_messages[3].payload, AES.block_size))
    assert payload_data["dps"] == {"10000": "[244]"}


async def test_dyad_api_set_value(dyad_api: DyadApi, fake_channel: FakeChannel):
    """Test DyadApi set_value sends correct command."""
    await dyad_api.set_value(RoborockDyadDataProtocol.POWER, 1)

    assert len(fake_channel.published_messages) == 1
    message = fake_channel.published_messages[0]

    assert message.protocol == RoborockMessageProtocol.RPC_REQUEST
    assert message.version == b"A01"

    # decode the payload to verify contents
    assert message.payload is not None
    payload_data = json.loads(unpad(message.payload, AES.block_size))
    # A01 protocol expects values to be strings in the dps dict
    assert payload_data["dps"] == {"209": 1}
    assert "t" in payload_data


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", []),
        (
            '[{"id":1794139256726,"on":true,"cron":"0 15 * * 1,2,3,4,5","dpAction":{"200":1,"204":1}}]',
            [DyadScheduleTask(id=1794139256726, on=True, cron="0 15 * * 1,2,3,4,5", dp_action={200: 1, 204: 1})],
        ),
    ],
    ids=["empty", "weekdays"],
)
async def test_dyad_schedule_task(
    raw: str,
    expected: list[DyadScheduleTask],
    dyad_api: DyadApi,
    fake_channel: FakeChannel,
):
    """The schedule payload seen on an F25 Ultra is decoded into typed tasks."""
    await dyad_api.start()
    fake_channel.notify_subscribers(build_a01_message({10002: raw}))
    assert dyad_api.values == {RoborockDyadDataProtocol.SCHEDULE_TASK: expected}


async def test_dyad_schedule_task_invalid(dyad_api: DyadApi, fake_channel: FakeChannel):
    """A malformed schedule payload does not produce a value."""
    await dyad_api.start()
    fake_channel.notify_subscribers(build_a01_message({10002: "not json"}))
    assert dyad_api.values == {}


@pytest.mark.parametrize(
    ("method", "expected_dps"),
    [
        ("start_drying", {"200": 1, "204": 1}),
        ("stop_drying", {"200": 0}),
        ("reset_filter", {"218": 1}),
        ("reset_brush", {"219": 1}),
    ],
)
async def test_dyad_action_commands(
    method: str,
    expected_dps: dict[str, int],
    dyad_api: DyadApi,
    fake_channel: FakeChannel,
):
    """Action commands send the data points used by the app."""
    await getattr(dyad_api, method)()

    assert len(fake_channel.published_messages) == 1
    assert fake_channel.published_messages[0].payload is not None
    payload_data = json.loads(unpad(fake_channel.published_messages[0].payload, AES.block_size))
    assert payload_data["dps"] == expected_dps


async def test_zeo_api_set_value(zeo_api: ZeoApi, fake_channel: FakeChannel):
    """Test ZeoApi set_value sends correct command."""
    await zeo_api.set_value(RoborockZeoProtocol.MODE, "standard")

    assert len(fake_channel.published_messages) == 1
    message = fake_channel.published_messages[0]

    assert message.protocol == RoborockMessageProtocol.RPC_REQUEST
    assert message.version == b"A01"

    # decode the payload to verify contents
    assert message.payload is not None
    payload_data = json.loads(unpad(message.payload, AES.block_size))
    # A01 protocol expects values to be strings in the dps dict
    assert payload_data["dps"] == {"204": "standard"}
    assert "t" in payload_data


async def test_zeo_values_preserve_door_lock_fault_code(zeo_api: ZeoApi, fake_channel: FakeChannel):
    """A DP 219 push keeps the fault code in values rather than collapsing it to bool."""
    force_load_response = {int(dp): 0 for dp in build_force_load_dp_list(None)}
    fake_channel.response_queue.append(build_a01_message(force_load_response))
    await zeo_api.start()

    fake_channel.notify_subscribers(build_a01_message({219: 4}))

    assert zeo_api.values[RoborockZeoProtocol.DOORLOCK_STATE] == 4
