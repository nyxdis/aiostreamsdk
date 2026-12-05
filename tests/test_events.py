"""Tests for EventListener."""

from __future__ import annotations

import asyncio
import contextlib
import time

from aiohttp import web
import pytest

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


def _volume_event(value: int) -> list[dict[str, object]]:
    return [
        {
            "path": "player:volume",
            "itemType": "update",
            "itemValue": wrap("i32_", value),
        }
    ]


async def test_listener_with_raising_callback_keeps_delivering_events(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    batches: list[list[Event]] = []

    def on_events(events: list[Event]) -> None:
        batches.append(events)
        if len(batches) == 1:
            raise RuntimeError("boom")

    listener = EventListener(
        client, ["player:volume"], on_events, poll_timeout=1, retry_delay=0.01
    )
    task = asyncio.create_task(listener.run())
    await _wait_for(lambda: listener.connected)
    device.events.put_nowait(_volume_event(1))
    device.events.put_nowait(_volume_event(2))
    await _wait_for(lambda: len(batches) == 2)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert batches[1][0].native == 2


async def test_listener_with_raising_connection_callback_keeps_delivering_events(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    received: list[list[Event]] = []

    def on_connection_change(_: bool) -> None:
        raise RuntimeError("boom")

    listener = EventListener(
        client,
        ["player:volume"],
        received.append,
        on_connection_change=on_connection_change,
        poll_timeout=1,
        retry_delay=0.01,
    )
    task = asyncio.create_task(listener.run())
    await _wait_for(lambda: listener.connected)
    device.events.put_nowait(_volume_event(5))
    await _wait_for(lambda: received)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert received[0][0].native == 5


async def test_listener_cancelled_while_connected_unsubscribes_queue(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    listener = EventListener(
        client, ["player:volume"], lambda _: None, poll_timeout=1, retry_delay=0.01
    )
    task = asyncio.create_task(listener.run())
    await _wait_for(lambda: listener.connected)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    last = device.subscriptions[-1]
    assert last["queueId"] == device.queue_id
    assert last["unsubscribe"]
    assert not listener.connected


async def test_listener_cancelled_before_subscribing_sends_no_unsubscribe(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.Response(status=503)
    listener = EventListener(client, ["player:volume"], lambda _: None, retry_delay=30)
    task = asyncio.create_task(listener.run())
    await _wait_for(lambda: device.fail_next is None)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert device.subscriptions == []


async def test_listener_cancelled_while_device_is_silent_still_ends_cancelled(
    client: StreamSDKClient, device: FakeDevice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("aiostreamsdk.events.UNSUBSCRIBE_TIMEOUT", 0.05)
    listener = EventListener(
        client, ["player:volume"], lambda _: None, poll_timeout=1, retry_delay=0.01
    )
    task = asyncio.create_task(listener.run())
    await _wait_for(lambda: listener.connected)
    device.hang_modify_queue = True
    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - started < 1
    assert not listener.connected
