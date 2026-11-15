"""Tests for the CarpetBoostTrait class."""

from unittest.mock import AsyncMock, call

import pytest

from roborock.data import HomeDataDevice
from roborock.devices.device import RoborockDevice
from roborock.devices.traits.v1.carpet_boost import CarpetBoostTrait
from roborock.exceptions import RoborockParsingException, RoborockTimeout
from roborock.roborock_typing import RoborockCommand
from tests import mock_data

# Reports is_no_need_carpet_press_set_supported, so writes send the boost flag alone.
SAROS_10R = mock_data.DEVICE_PRODUCT_PAIRS["home_data_device_saros_10r.json"][0]
# Does not report is_no_need_carpet_press_set_supported, so writes replay the tuning values.
S7_MAXV = mock_data.DEVICE_PRODUCT_PAIRS["home_data_device_s7_maxv.json"][0]
# Clears robot_new_features bit 512 (is_carpet_supported) but still has carpet boost in the app.
S5_MAX = mock_data.DEVICE_PRODUCT_PAIRS["home_data_device_s5e.json"][0]

# Captured from a Qrevo 2 Pro (roborock.vacuum.a294) via get_carpet_mode
CARPET_MODE_RESPONSE = [
    {"enable": 1, "current_integral": 1000, "current_high": 500, "current_low": 1000, "stall_time": 10}
]
TUNING = {"current_integral": 1000, "current_high": 500, "current_low": 1000, "stall_time": 10}


@pytest.fixture(name="carpet_boost")
def carpet_boost_trait(
    device: RoborockDevice,
    discover_features_fixture: None,
) -> CarpetBoostTrait | None:
    """Return the trait created by feature discovery."""
    assert device.v1_properties
    return device.v1_properties.carpet_boost


@pytest.mark.parametrize("device_info", [SAROS_10R, S7_MAXV, S5_MAX], ids=["saros_10r", "s7_maxv", "s5_max"])
async def test_supported(
    carpet_boost: CarpetBoostTrait | None,
    device_info: HomeDataDevice,
) -> None:
    """The trait is created for models outside the RubyPlus blacklist, with or without bit 512."""
    assert carpet_boost is not None


@pytest.mark.parametrize("device_info", [SAROS_10R])
async def test_refresh(
    carpet_boost: CarpetBoostTrait | None,
    device_info: HomeDataDevice,
    mock_rpc_channel: AsyncMock,
) -> None:
    """Refreshing reads the boost setting; the motor tuning values are not exposed."""
    assert carpet_boost is not None
    assert not carpet_boost.is_on
    mock_rpc_channel.send_command.return_value = CARPET_MODE_RESPONSE

    await carpet_boost.refresh()

    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.GET_CARPET_MODE)
    assert carpet_boost.is_on
    assert carpet_boost.as_dict() == {"enabled": True}


@pytest.mark.parametrize("device_info", [S7_MAXV])
@pytest.mark.parametrize(
    "response",
    [
        pytest.param([{"enable": 1, "current_integral": 1000}], id="missing-field"),
        pytest.param([{**CARPET_MODE_RESPONSE[0], "current_integral": None}], id="null-field"),
        pytest.param([], id="empty-list"),
    ],
)
async def test_refresh_malformed_response(
    carpet_boost: CarpetBoostTrait | None,
    device_info: HomeDataDevice,
    mock_rpc_channel: AsyncMock,
    response: list,
) -> None:
    """A malformed response is rejected and the previously read values are kept for writes."""
    assert carpet_boost is not None
    mock_rpc_channel.send_command.return_value = CARPET_MODE_RESPONSE
    await carpet_boost.refresh()

    mock_rpc_channel.send_command.return_value = response
    with pytest.raises(RoborockParsingException):
        await carpet_boost.refresh()
    assert carpet_boost.is_on

    mock_rpc_channel.send_command.reset_mock()
    await carpet_boost.disable()
    mock_rpc_channel.send_command.assert_called_once_with(
        RoborockCommand.SET_CARPET_MODE, params=[{"enable": 0, **TUNING}]
    )


@pytest.mark.parametrize(
    ("device_info", "expected_params"),
    [
        pytest.param(SAROS_10R, [[{"enable": 0}], [{"enable": 1}]], id="flag-only"),
        pytest.param(S7_MAXV, [[{"enable": 0, **TUNING}], [{"enable": 1, **TUNING}]], id="replay-tuning"),
    ],
)
async def test_disable_and_enable(
    carpet_boost: CarpetBoostTrait | None,
    device_info: HomeDataDevice,
    mock_rpc_channel: AsyncMock,
    expected_params: list[list[dict[str, int]]],
) -> None:
    """Writes send the flag alone or with the tuning values from the last refresh, per device feature."""
    assert carpet_boost is not None
    mock_rpc_channel.send_command.return_value = CARPET_MODE_RESPONSE
    await carpet_boost.refresh()
    mock_rpc_channel.send_command.reset_mock()

    await carpet_boost.disable()
    assert not carpet_boost.is_on
    await carpet_boost.enable()
    assert carpet_boost.is_on

    assert mock_rpc_channel.send_command.call_args_list == [
        call(RoborockCommand.SET_CARPET_MODE, params=params) for params in expected_params
    ]


@pytest.mark.parametrize(
    ("device_info", "expected_calls"),
    [
        pytest.param(
            SAROS_10R,
            [
                call(RoborockCommand.SET_CARPET_MODE, params=[{"enable": 0}]),
                call(RoborockCommand.SET_CARPET_MODE, params=[{"enable": 1}]),
            ],
            id="flag-only",
        ),
        pytest.param(
            S7_MAXV,
            [
                call(RoborockCommand.GET_CARPET_MODE),
                call(RoborockCommand.SET_CARPET_MODE, params=[{"enable": 0, **TUNING}]),
                call(RoborockCommand.SET_CARPET_MODE, params=[{"enable": 1, **TUNING}]),
            ],
            id="replay-tuning",
        ),
    ],
)
async def test_first_write_without_refresh(
    carpet_boost: CarpetBoostTrait | None,
    device_info: HomeDataDevice,
    mock_rpc_channel: AsyncMock,
    expected_calls: list,
) -> None:
    """Before any refresh, only robots that need the tuning values read them first."""
    assert carpet_boost is not None
    mock_rpc_channel.send_command.side_effect = [CARPET_MODE_RESPONSE, {}, {}]

    await carpet_boost.disable()
    assert not carpet_boost.is_on
    await carpet_boost.enable()
    assert carpet_boost.is_on

    assert mock_rpc_channel.send_command.call_args_list == expected_calls


@pytest.mark.parametrize("device_info", [S7_MAXV])
@pytest.mark.parametrize(
    ("side_effect", "expected_error"),
    [
        pytest.param(RoborockTimeout("timeout"), RoborockTimeout, id="timeout"),
        pytest.param([[]], RoborockParsingException, id="malformed"),
    ],
)
async def test_first_write_failed_read(
    carpet_boost: CarpetBoostTrait | None,
    device_info: HomeDataDevice,
    mock_rpc_channel: AsyncMock,
    side_effect: Exception | list,
    expected_error: type[Exception],
) -> None:
    """If the initial tuning read fails, the error propagates and nothing is written."""
    assert carpet_boost is not None
    mock_rpc_channel.send_command.side_effect = side_effect

    with pytest.raises(expected_error):
        await carpet_boost.enable()

    mock_rpc_channel.send_command.assert_called_once_with(RoborockCommand.GET_CARPET_MODE)
    assert not carpet_boost.is_on
