"""A fake StreamSDK device served by a real aiohttp test server.

Response shapes are taken from a Teufel Cinebar Pro 2 (firmware 1.0.201).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import copy
import json
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from aiostreamsdk import StreamSDKClient

NODES: dict[str, dict[str, Any]] = {
    "player:volume": {
        "title": "Volume",
        "type": "value",
        "modifiable": True,
        "path": "player:volume",
        "value": {"type": "i32_", "i32_": 26},
        "edit": {"type": "slider", "step": "1", "min": "0", "max": "100"},
    },
    "powermanager:target": {
        "type": "value",
        "path": "powermanager:target",
        "value": {
            "type": "powerTarget",
            "powerTarget": {
                "nextReason": "none",
                "nextTarget": "none",
                "reason": "idleTimer",
                "target": "networkStandby",
            },
        },
    },
    "settings:/system/maxIdleTime": {
        "title": "Timer",
        "type": "value",
        "path": "settings:/system/maxIdleTime",
        "value": {"type": "i32_", "i32_": 900},
    },
    "settings:/teufel/soundmode": {
        "title": "Mode",
        "type": "value",
        "modifiable": True,
        "path": "settings:/teufel/soundmode",
        "value": {"type": "dspSoundMode", "dspSoundMode": "off"},
        "edit": {"type": "enum_", "enumPath": "settings:/teufel/soundmodes"},
        "valueUnit": None,
    },
    "powermanager:goOnline": {"type": "action", "path": "powermanager:goOnline"},
    "powermanager:goNetworkStandby": {
        "type": "action",
        "path": "powermanager:goNetworkStandby",
    },
    "powermanager:goReboot": {"type": "action", "path": "powermanager:goReboot"},
    "player:player/control": {"type": "action", "path": "player:player/control"},
}

ROWS: dict[str, list[dict[str, Any]]] = {
    "settings:/teufel/soundmodes": [
        {
            "title": "Off",
            "type": "value",
            "path": "settings:/teufel/soundmodes/01-off",
            "value": {"type": "dspSoundMode", "dspSoundMode": "off"},
        },
        {
            "title": "Night",
            "type": "value",
            "path": "settings:/teufel/soundmodes/03-night",
            "value": {"type": "dspSoundMode", "dspSoundMode": "night"},
        },
    ],
}

NOT_MODIFIABLE = {"settings:/system/maxIdleTime"}


def _error(name: str, message: str) -> web.Response:
    return web.json_response(
        {
            "error": {
                "title": "Error",
                "name": name,
                "message": message,
                "actionReply": {},
            }
        },
        status=500,
    )


def _invalid_path(path: str) -> web.Response:
    return _error(
        "CMAbstractWorker::invalidPath", f"Node at path '{path}' does not exist"
    )


class FakeDevice:
    """In-memory StreamSDK device."""

    def __init__(self) -> None:
        self.nodes = copy.deepcopy(NODES)
        self.rows = copy.deepcopy(ROWS)
        self.writes: list[dict[str, Any]] = []
        self.subscriptions: list[dict[str, Any]] = []
        self.row_requests: list[dict[str, str]] = []
        # Devices cap one getRows answer at ROWS_PAGE_SIZE rows, which is why
        # the client pages; None means "answer exactly the requested window".
        self.page_cap: int | None = None
        self.events: asyncio.Queue[list[dict[str, Any]]] = asyncio.Queue()
        self.queue_id = "{00000000-0000-4000-8000-000000000001}"
        self.fail_next: web.Response | None = None
        self.hang_modify_queue = False
        self.app = web.Application()
        self.app.router.add_get("/api/getData", self.get_data)
        self.app.router.add_get("/api/getRows", self.get_rows)
        self.app.router.add_post("/api/setData", self.set_data)
        self.app.router.add_post("/api/event/modifyQueue", self.modify_queue)
        self.app.router.add_get("/api/event/pollQueue", self.poll_queue)

    def _take_failure(self) -> web.Response | None:
        failure, self.fail_next = self.fail_next, None
        return failure

    async def get_data(self, request: web.Request) -> web.Response:
        if failure := self._take_failure():
            return failure
        path = request.query["path"]
        node = self.nodes.get(path)
        if node is None:
            return _invalid_path(path)
        if request.query.get("roles") == "value":
            return web.json_response([node.get("value")])
        return web.json_response({k: v for k, v in node.items() if v is not None})

    async def get_rows(self, request: web.Request) -> web.Response:
        if failure := self._take_failure():
            return failure
        path = request.query["path"]
        if path not in self.rows:
            return _invalid_path(path)
        rows = self.rows[path]
        self.row_requests.append(dict(request.query))
        start, end = int(request.query["from"]), int(request.query["to"])
        window = rows[start:end]
        if self.page_cap is not None:
            window = window[: self.page_cap]
        return web.json_response(
            {"rowsCount": len(rows), "rows": window, "rowsVersion": 0}
        )

    async def set_data(self, request: web.Request) -> web.Response:
        if failure := self._take_failure():
            return failure
        body = json.loads(await request.text())
        self.writes.append(body)
        path = body["path"]
        if path not in self.nodes:
            return _invalid_path(path)
        if body["role"] == "value":
            if path in NOT_MODIFIABLE:
                return _error(
                    "CMAbstractWorker::internal",
                    f"Setting is not modifiable; path:{path}",
                )
            self.nodes[path]["value"] = body["value"]
            return web.json_response({"value": body["value"], "timestamp": 1})
        return web.Response(text="null", content_type="application/json")

    async def modify_queue(self, request: web.Request) -> web.Response:
        if self.hang_modify_queue:
            await asyncio.sleep(60)
        if failure := self._take_failure():
            return failure
        self.subscriptions.append(json.loads(await request.text()))
        return web.json_response(self.queue_id)

    async def poll_queue(self, request: web.Request) -> web.Response:
        if failure := self._take_failure():
            return failure
        if request.query["queueId"] != self.queue_id:
            return _error("EventQueue::invalidQueue", "Unknown queue")
        try:
            async with asyncio.timeout(float(request.query.get("timeout", "1"))):
                events = await self.events.get()
        except TimeoutError:
            events = []
        return web.json_response(events)


@pytest.fixture
def device() -> FakeDevice:
    """The fake device."""
    return FakeDevice()


@pytest.fixture
async def server(device: FakeDevice) -> AsyncIterator[TestServer]:
    """Serve the fake device on a random local port."""
    test_server = TestServer(device.app)
    await test_server.start_server()
    yield test_server
    await test_server.close()


@pytest.fixture
async def client(server: TestServer) -> AsyncIterator[StreamSDKClient]:
    """A client talking to the fake device."""
    async with StreamSDKClient("127.0.0.1", port=server.port, timeout=2) as sdk:
        yield sdk
