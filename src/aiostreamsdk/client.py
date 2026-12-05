"""Async client for the StreamSDK HTTP API.

The API is a tree of nodes addressed by paths such as ``player:volume``:

* ``GET  /api/getData?path=...&roles=@all`` reads a node,
* ``GET  /api/getRows?path=...&roles=@all&from=0&to=200`` lists a container,
* ``POST /api/setData`` with ``{"path", "role", "value"}`` writes a value
  (role ``value``) or triggers an action (role ``activate``),
* ``POST /api/event/modifyQueue`` and ``GET /api/event/pollQueue`` deliver
  change events.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
import json
from types import TracebackType
from typing import Any, Self

import aiohttp

from .exceptions import (
    StreamSDKApiError,
    StreamSDKConnectionError,
    StreamSDKError,
    StreamSDKNotModifiableError,
    StreamSDKPathNotFoundError,
)
from .models import Node, wrap

DEFAULT_TIMEOUT = 10.0
DEFAULT_PORT = 80
ROWS_PAGE_SIZE = 200

PATH_POWER = "powermanager:target"
PATH_GO_ONLINE = "powermanager:goOnline"
PATH_GO_STANDBY = "powermanager:goNetworkStandby"
PATH_REBOOT = "powermanager:goReboot"
PATH_PLAYER_CONTROL = "player:player/control"
PATH_VOLUME = "player:volume"
PATH_MUTE = "settings:/mediaPlayer/mute"


class StreamSDKClient:
    """Talk to one StreamSDK device over its local HTTP API.

    Pass an existing :class:`aiohttp.ClientSession` (recommended), or use the
    client as an async context manager to let it manage its own session.
    """

    def __init__(
        self,
        host: str,
        session: aiohttp.ClientSession | None = None,
        *,
        port: int = DEFAULT_PORT,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Create a client for the device at ``host``."""
        self.host = host
        self.port = port
        self._session = session
        self._owns_session = session is None
        self._timeout = timeout

    async def __aenter__(self) -> Self:
        """Enter the context, creating a session if needed."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the session if the client created it."""
        await self.close()

    async def close(self) -> None:
        """Close the session if the client created it."""
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    @property
    def base_url(self) -> str:
        """URL of the API root."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        port = "" if self.port == DEFAULT_PORT else f":{self.port}"
        return f"http://{host}{port}/api"

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession()
        return self._session

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, str] | None = None,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Send one request and decode the JSON answer."""
        url = f"{self.base_url}/{endpoint}"
        try:
            async with self._get_session().request(
                method,
                url,
                params=params,
                data=json.dumps(payload) if payload is not None else None,
                headers={"Content-Type": "application/json"}
                if payload is not None
                else None,
                timeout=aiohttp.ClientTimeout(total=timeout or self._timeout),
            ) as response:
                text = await response.text()
                status = response.status
        except (TimeoutError, aiohttp.ClientError) as err:
            raise StreamSDKConnectionError(
                f"Error talking to {self.host}: {err!r}"
            ) from err

        try:
            data = json.loads(text) if text else None
        except ValueError as err:
            raise StreamSDKConnectionError(
                f"Invalid answer from {self.host} (HTTP {status})"
            ) from err

        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            error = data["error"]
            name = str(error.get("name", "unknown"))
            message = str(error.get("message", ""))
            if name.endswith("invalidPath"):
                raise StreamSDKPathNotFoundError(name, message)
            if "not modifiable" in message.lower():
                raise StreamSDKNotModifiableError(name, message)
            raise StreamSDKApiError(name, message)
        if status >= 400:
            raise StreamSDKConnectionError(f"HTTP {status} from {self.host}")
        return data

    async def get_node(self, path: str) -> Node:
        """Read a node with all its metadata."""
        data = await self._request(
            "GET", "getData", params={"path": path, "roles": "@all"}
        )
        if not isinstance(data, dict):
            raise StreamSDKApiError("invalidAnswer", f"Unexpected answer for {path}")
        return Node.from_api(path, data)

    async def get_nodes(
        self, paths: Iterable[str], *, max_parallel: int = 4
    ) -> dict[str, Node]:
        """Read several nodes.

        Paths the device does not have are left out; all other errors are raised.
        """
        if max_parallel < 1:
            raise ValueError(f"max_parallel must be >= 1, got {max_parallel}")
        semaphore = asyncio.Semaphore(max_parallel)

        async def fetch(path: str) -> Node | None:
            async with semaphore:
                try:
                    return await self.get_node(path)
                except StreamSDKPathNotFoundError:
                    return None

        ordered = list(dict.fromkeys(paths))
        results = await asyncio.gather(*(fetch(path) for path in ordered))
        return {
            path: node
            for path, node in zip(ordered, results, strict=True)
            if node is not None
        }

    async def get_value(self, path: str) -> Any:
        """Read only the (typed) value of a node."""
        data = await self._request(
            "GET", "getData", params={"path": path, "roles": "value"}
        )
        if isinstance(data, list) and data:
            return data[0]
        if isinstance(data, dict):
            return data.get("value")
        return None

    async def get_rows(
        self, path: str, start: int = 0, end: int | None = None
    ) -> list[dict[str, Any]]:
        """List the children of a container node.

        Reads rows ``start`` up to (but not including) ``end``; without ``end``
        everything from ``start`` on is fetched. Pages are read until the window
        is filled, because a device answers at most
        :data:`ROWS_PAGE_SIZE` rows per request however large ``to`` is.
        """
        if start < 0:
            raise ValueError(f"start must be >= 0, got {start}")
        if end is not None and end < start:
            raise ValueError(f"end must be >= start={start}, got end={end}")

        rows: list[dict[str, Any]] = []
        position = start
        while True:
            if end is not None and position >= end:
                return rows
            page_end = (
                position + ROWS_PAGE_SIZE
                if end is None
                else min(position + ROWS_PAGE_SIZE, end)
            )
            data = await self._request(
                "GET",
                "getRows",
                params={
                    "path": path,
                    "roles": "@all",
                    "from": str(position),
                    "to": str(page_end),
                },
            )
            page = data.get("rows") if isinstance(data, dict) else None
            raw = page if isinstance(page, list) else []
            rows.extend(row for row in raw if isinstance(row, dict))
            position += len(raw)
            count = data.get("rowsCount") if isinstance(data, dict) else None
            if not raw or not isinstance(count, int) or position >= count:
                return rows

    async def get_row_nodes(
        self,
        path: str,
        start: int = 0,
        end: int | None = None,
        *,
        type: str | None = None,  # noqa: A002 - matches the API field name
    ) -> list[Node]:
        """List a container as :class:`Node` objects instead of raw dicts.

        ``type`` keeps only rows of that row type, e.g. ``"audio"`` for the
        inputs of ``ui:``. Rows the device answers without a ``path`` keep the
        container path they were read from.
        """
        rows = await self.get_rows(path, start, end)
        nodes = [Node.from_api(str(row.get("path", path)), row) for row in rows]
        if type is None:
            return nodes
        return [node for node in nodes if node.type == type]

    async def set_value(self, path: str, value: dict[str, Any]) -> None:
        """Write a typed value (see :func:`aiostreamsdk.wrap`).

        Note that writes count as user activity and wake the device.
        """
        if not isinstance(value, dict) or not isinstance(value.get("type"), str):
            raise ValueError(
                f"value for {path} must be a typed value such as wrap('i32_', 30)"
            )
        await self._request(
            "POST",
            "setData",
            payload={"path": path, "role": "value", "value": value},
        )

    async def activate(self, path: str, value: Any = None) -> Any:
        """Trigger an action node."""
        return await self._request(
            "POST",
            "setData",
            payload={
                "path": path,
                "role": "activate",
                "value": {} if value is None else value,
            },
        )

    async def wake(self) -> None:
        """Leave network standby."""
        await self.activate(PATH_GO_ONLINE)

    async def standby(self) -> None:
        """Go to network standby."""
        await self.activate(PATH_GO_STANDBY)

    async def reboot(self) -> None:
        """Reboot the device."""
        await self.activate(PATH_REBOOT)

    async def player_control(self, control: str, **extra: Any) -> None:
        """Send a player command: play, pause, stop, next, previous, ..."""
        await self.activate(PATH_PLAYER_CONTROL, {"control": control, **extra})

    async def play_item(self, media_roles: dict[str, Any]) -> None:
        """Play an item, e.g. an input row from ``getRows("ui:")``."""
        await self.player_control("play", mediaRoles=media_roles)

    async def play(self) -> None:
        """Resume playback."""
        await self.player_control("play")

    async def pause(self) -> None:
        """Pause playback."""
        await self.player_control("pause")

    async def stop(self) -> None:
        """Stop playback."""
        await self.player_control("stop")

    async def next_track(self) -> None:
        """Skip to the next track."""
        await self.player_control("next")

    async def previous_track(self) -> None:
        """Go back to the previous track."""
        await self.player_control("previous")

    async def get_volume(self, *, path: str = PATH_VOLUME) -> int | None:
        """Current volume, or ``None`` when the node holds no number."""
        node = await self.get_node(path)
        value = node.native
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    async def set_volume(self, volume: int, *, path: str = PATH_VOLUME) -> int:
        """Set the volume, clamped to the node's slider limits and step.

        The device rejects out-of-range values, so ``set_volume(150)`` on a
        0-100 device writes 100. Returns the value that was written. Writes
        wake the device.
        """
        node = await self.get_node(path)
        target = int(round(volume))
        limits = node.slider_range
        if limits is not None:
            low, high, step = limits
            target = min(max(target, low), high)
            target = low + int(round((target - low) / step)) * step
            target = min(max(target, low), high)
        await self.set_value(path, wrap(node.value_type or "i32_", target))
        return target

    async def change_volume(self, delta: int, *, path: str = PATH_VOLUME) -> int:
        """Add ``delta`` to the volume (clamped) and return the new value."""
        current = await self.get_volume(path=path)
        if current is None:
            raise StreamSDKApiError("invalidAnswer", f"{path} holds no volume")
        return await self.set_volume(current + delta, path=path)

    async def is_muted(self, *, path: str = PATH_MUTE) -> bool:
        """Whether the device is muted."""
        return bool((await self.get_node(path)).native)

    async def mute(self, muted: bool = True, *, path: str = PATH_MUTE) -> None:
        """Mute or unmute the device."""
        await self.set_value(path, wrap("bool_", muted))

    async def create_queue(self, paths: Iterable[str]) -> str:
        """Create an event queue subscribed to value changes of ``paths``."""
        data = await self._request(
            "POST",
            "event/modifyQueue",
            payload={
                "queueId": "",
                "subscribe": [{"path": p, "type": "itemWithValue"} for p in paths],
                "unsubscribe": [],
            },
        )
        if not isinstance(data, str) or not data:
            raise StreamSDKApiError("invalidAnswer", "No queue id returned")
        return data

    async def poll_queue(
        self, queue_id: str, timeout: int = 10
    ) -> list[dict[str, Any]]:
        """Wait up to ``timeout`` seconds for events on a queue."""
        data = await self._request(
            "GET",
            "event/pollQueue",
            params={"queueId": queue_id, "timeout": str(timeout)},
            timeout=timeout + self._timeout,
        )
        if not isinstance(data, list):
            raise StreamSDKApiError("invalidAnswer", "Event queue answer is not a list")
        return [event for event in data if isinstance(event, dict)]

    async def delete_queue(
        self, queue_id: str, paths: Iterable[str], *, timeout: float | None = None
    ) -> None:
        """Unsubscribe paths from a queue (best effort, never raises)."""
        try:
            await self._request(
                "POST",
                "event/modifyQueue",
                timeout=timeout,
                payload={
                    "queueId": queue_id,
                    "subscribe": [],
                    "unsubscribe": [
                        {"path": p, "type": "itemWithValue"} for p in paths
                    ],
                },
            )
        except StreamSDKError:
            return
