"""Tests for EventListener."""

from __future__ import annotations

import asyncio
import contextlib

from aiohttp import web

from aiostreamsdk import Event, EventListener, StreamSDKClient, wrap

from .conftest import FakeDevice


def test_event_from_api_parses_value_and_rows() -> None:
    event = Event.from_api(
        {"path": "player:volume", "itemType": "update", "itemValue": wrap("i32_", 3)}
    )
    assert event.native == 3
    assert event.has_value
    assert event.rows_events == []
    rows_event = Event.from_api({"path": "ui:", "itemType": "rows", "rowsEvents": [1]})
    assert not rows_event.has_value
    assert rows_event.rows_events == [1]


async def _wait_for(condition: object, timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():  # type: ignore[operator]
            await asyncio.sleep(0.01)


async def test_listener_delivers_events_and_tracks_connection(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    received: list[list[Event]] = []
    states: list[bool] = []
    listener = EventListener(
        client,
        ["player:volume", "player:volume", "powermanager:target"],
        received.append,
        on_connection_change=states.append,
        poll_timeout=1,
        retry_delay=0.01,
    )
    assert listener.paths == ["player:volume", "powermanager:target"]
    task = asyncio.create_task(listener.run())
    await _wait_for(lambda: listener.connected)

    device.events.put_nowait(
        [{"path": "player:volume", "itemType": "update", "itemValue": wrap("i32_", 9)}]
    )
    await _wait_for(lambda: received)
    assert received[0][0].path == "player:volume"
    assert received[0][0].native == 9

    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert states == [True, False]
    assert not listener.connected


async def test_listener_resubscribes_after_queue_loss(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    received: list[list[Event]] = []
    states: list[bool] = []
    listener = EventListener(
        client,
        ["player:volume"],
        received.append,
        on_connection_change=states.append,
        poll_timeout=1,
        retry_delay=0.01,
    )
    task = asyncio.create_task(listener.run())
    await _wait_for(lambda: listener.connected)

    # The device forgets the queue (e.g. after a reboot).
    device.queue_id = "{00000000-0000-4000-8000-000000000002}"
    device.events.put_nowait([])
    await _wait_for(lambda: len(device.subscriptions) >= 2)
    await _wait_for(lambda: listener.connected)

    device.events.put_nowait(
        [{"path": "player:volume", "itemType": "update", "itemValue": wrap("i32_", 1)}]
    )
    await _wait_for(lambda: received)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert states[:3] == [True, False, True]


async def test_listener_retries_when_subscribe_fails(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.Response(status=503)
    listener = EventListener(
        client, ["player:volume"], lambda _: None, retry_delay=0.01
    )
    task = asyncio.create_task(listener.run())
    await _wait_for(lambda: listener.connected)
    assert len(device.subscriptions) == 1
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
