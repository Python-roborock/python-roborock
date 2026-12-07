"""Tests for the OnlineTracker class."""

import logging
from unittest.mock import Mock

import pytest

from roborock.devices.online_tracker import OnlineTracker


@pytest.fixture(name="tracker")
def tracker_fixture() -> OnlineTracker:
    """Fixture to set up the tracker for tests."""
    return OnlineTracker(logging.getLogger(__name__))


def test_starts_unknown(tracker: OnlineTracker) -> None:
    """The state is unknown until it is set."""
    assert tracker.is_online is None


def test_listener_called_only_on_change(tracker: OnlineTracker) -> None:
    """Listeners hear each change once and read the new state."""
    seen: list[bool | None] = []
    tracker.add_online_listener(lambda: seen.append(tracker.is_online))

    tracker.set_online(False)
    tracker.set_online(False)
    tracker.set_online(True)

    assert seen == [False, True]
    assert tracker.is_online is True


def test_remove_listener(tracker: OnlineTracker) -> None:
    """A removed listener is not called again."""
    listener = Mock()
    remove = tracker.add_online_listener(listener)
    tracker.set_online(False)

    remove()
    tracker.set_online(True)

    listener.assert_called_once_with()


def test_raising_listener_does_not_stop_others(tracker: OnlineTracker) -> None:
    """A failing listener does not keep the next one from running."""
    failing = Mock(side_effect=Exception("listener failed"))
    listener = Mock()
    tracker.add_online_listener(failing)
    tracker.add_online_listener(listener)

    tracker.set_online(True)

    failing.assert_called_once_with()
    listener.assert_called_once_with()
