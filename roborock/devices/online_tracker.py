"""Tracks whether a device is online."""

import logging
from collections.abc import Callable

from roborock.callbacks import CallbackList


class OnlineTracker:
    """Holds the online state of a device and notifies listeners when it changes."""

    def __init__(self, logger: logging.Logger | logging.LoggerAdapter) -> None:
        """Initialize the tracker with an unknown state."""
        self._is_online: bool | None = None
        self._callbacks: CallbackList[None] = CallbackList(logger)

    @property
    def is_online(self) -> bool | None:
        """Whether the device is online, or None until something arrives."""
        return self._is_online

    def set_online(self, online: bool) -> None:
        """Record the online state, notifying listeners if it changed."""
        if online == self._is_online:
            return
        self._is_online = online
        self._callbacks(None)

    def add_online_listener(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Register a callback for changes of `is_online`, returning a callable that removes it."""
        return self._callbacks.add_callback(lambda _: callback())
