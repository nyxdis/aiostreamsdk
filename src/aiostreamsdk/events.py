"""Follow value changes of a device through its event queue."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
import logging

from .client import StreamSDKClient
from .exceptions import StreamSDKError
from .models import Event

_LOGGER = logging.getLogger(__name__)

# Cancelling a listener must not wait the full client timeout when the device is gone.
UNSUBSCRIBE_TIMEOUT = 2.0

EventCallback = Callable[[list[Event]], None]
ConnectionCallback = Callable[[bool], None]


class EventListener:
    """Subscribe to paths and call back with value changes.

    :meth:`run` long-polls the device until it is cancelled. When the queue
    is lost (device offline or rebooted, queue expired), it waits
    ``retry_delay`` seconds and subscribes again.
    """

    def __init__(
        self,
        client: StreamSDKClient,
        paths: Iterable[str],
        on_events: EventCallback,
        *,
        on_connection_change: ConnectionCallback | None = None,
        poll_timeout: int = 10,
        retry_delay: float = 5.0,
    ) -> None:
        """Prepare a listener; nothing happens until :meth:`run` is awaited."""
        self._client = client
        self._paths = list(dict.fromkeys(paths))
        self._on_events = on_events
        self._on_connection_change = on_connection_change
        self._poll_timeout = poll_timeout
        self._retry_delay = retry_delay
        self._connected = False

    @property
    def connected(self) -> bool:
        """True while a queue is subscribed and answering."""
        return self._connected

    @property
    def paths(self) -> list[str]:
        """Subscribed paths."""
        return list(self._paths)

    def _set_connected(self, connected: bool) -> None:
        if connected == self._connected:
            return
        self._connected = connected
        if self._on_connection_change is not None:
            try:
                self._on_connection_change(connected)
            except Exception:
                _LOGGER.exception("Connection callback of %s failed", self._client.host)

    async def run(self) -> None:
        """Listen until cancelled."""
        queue_id: str | None = None
        try:
            while True:
                try:
                    if queue_id is None:
                        queue_id = await self._client.create_queue(self._paths)
                        self._set_connected(True)
                    raw = await self._client.poll_queue(queue_id, self._poll_timeout)
                except StreamSDKError as err:
                    if self._connected:
                        _LOGGER.debug(
                            "Event queue of %s lost (%s), retrying",
                            self._client.host,
                            err,
                        )
                    self._set_connected(False)
                    queue_id = None
                    await asyncio.sleep(self._retry_delay)
                    continue
                if raw:
                    try:
                        self._on_events([Event.from_api(item) for item in raw])
                    except Exception:
                        _LOGGER.exception(
                            "Event callback of %s failed", self._client.host
                        )
        finally:
            try:
                if queue_id is not None:
                    await self._client.delete_queue(
                        queue_id, self._paths, timeout=UNSUBSCRIBE_TIMEOUT
                    )
            finally:
                self._set_connected(False)
