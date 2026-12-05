"""Tests for StreamSDKClient against the fake device."""

from __future__ import annotations

import socket

from aiohttp import ClientSession, web
import pytest

from aiostreamsdk import (
    Node,
    StreamSDKApiError,
    StreamSDKClient,
    StreamSDKConnectionError,
    StreamSDKNotModifiableError,
    StreamSDKPathNotFoundError,
    unwrap,
    wrap,
)

from .conftest import FakeDevice, _error


def test_unwrap_with_typed_value_returns_plain_value() -> None:
    assert unwrap({"type": "i32_", "i32_": 40}) == 40


def test_unwrap_without_type_returns_value_unchanged() -> None:
    raw = {"state": "playing"}
    assert unwrap(raw) is raw
    assert unwrap(5) == 5


def test_wrap_builds_typed_value() -> None:
    assert wrap("bool_", True) == {"type": "bool_", "bool_": True}


def test_node_properties_expose_value_type_and_enum_path() -> None:
    node = Node.from_api(
        "settings:/teufel/soundmode",
        {
            "type": "value",
            "value": {"type": "dspSoundMode", "dspSoundMode": "night"},
            "edit": {"type": "enum_", "enumPath": "settings:/teufel/soundmodes"},
        },
    )
    assert node.native == "night"
    assert node.value_type == "dspSoundMode"
    assert node.enum_path == "settings:/teufel/soundmodes"
    assert node.with_value(wrap("dspSoundMode", "off")).native == "off"


def test_node_without_typed_value_has_no_value_type() -> None:
    node = Node.from_api(
        "player:player/data", {"type": "value", "value": {"state": "x"}}
    )
    assert node.value_type is None
    assert node.enum_path is None
    assert node.edit == {}


def test_node_slider_range_parses_the_string_limits() -> None:
    node = Node.from_api(
        "player:volume",
        {
            "type": "value",
            "value": {"type": "i32_", "i32_": 26},
            "edit": {"type": "slider", "step": "5", "min": "0", "max": "100"},
        },
    )
    assert node.slider_range == (0, 100, 5)


def test_node_slider_range_is_none_when_the_limits_are_unusable() -> None:
    assert (
        Node.from_api("x", {"edit": {"type": "enum_", "enumPath": "y"}}).slider_range
        is None
    )
    assert (
        Node.from_api(
            "x", {"edit": {"type": "slider", "min": "a", "max": "100"}}
        ).slider_range
        is None
    )
    assert (
        Node.from_api(
            "x", {"edit": {"type": "slider", "min": "10", "max": "1"}}
        ).slider_range
        is None
    )
    assert Node.from_api(
        "x", {"edit": {"type": "slider", "min": "0", "max": "100"}}
    ).slider_range == (0, 100, 1)
    assert Node.from_api(
        "x", {"edit": {"type": "slider", "min": "0", "max": "100", "step": "0"}}
    ).slider_range == (0, 100, 1)


def test_base_url_formats_ipv6_and_port() -> None:
    assert StreamSDKClient("192.0.2.1").base_url == "http://192.0.2.1/api"
    assert StreamSDKClient("fe80::1", port=8080).base_url == "http://[fe80::1]:8080/api"


async def test_get_node_with_existing_path_returns_metadata(
    client: StreamSDKClient,
) -> None:
    node = await client.get_node("player:volume")
    assert node.native == 26
    assert node.modifiable is True
    assert node.title == "Volume"
    assert node.edit["max"] == "100"


async def test_get_node_with_unknown_path_raises_path_not_found(
    client: StreamSDKClient,
) -> None:
    with pytest.raises(StreamSDKPathNotFoundError):
        await client.get_node("nope:/nothing")


async def test_get_nodes_skips_missing_paths(client: StreamSDKClient) -> None:
    nodes = await client.get_nodes(["player:volume", "nope:/x", "player:volume"])
    assert list(nodes) == ["player:volume"]


async def test_get_nodes_with_other_api_error_raises(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = _error("CMAbstractWorker::internal", "boom")
    with pytest.raises(StreamSDKApiError):
        await client.get_nodes(["player:volume"])


async def test_get_value_returns_typed_value(client: StreamSDKClient) -> None:
    assert await client.get_value("player:volume") == {"type": "i32_", "i32_": 26}


async def test_get_rows_lists_children(client: StreamSDKClient) -> None:
    rows = await client.get_rows("settings:/teufel/soundmodes")
    assert [row["title"] for row in rows] == ["Off", "Night"]


async def test_get_rows_without_end_fetches_all_pages_in_order(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    path = "ui:"
    device.rows[path] = [{"title": str(i), "path": f"ui:/{i}"} for i in range(450)]
    rows = await client.get_rows(path)
    assert [row["title"] for row in rows] == [str(i) for i in range(450)]
    assert [(r["from"], r["to"]) for r in device.row_requests] == [
        ("0", "200"),
        ("200", "400"),
        ("400", "600"),
    ]


async def test_get_rows_with_end_reads_past_the_device_page_cap(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.rows["ui:"] = [{"title": str(i)} for i in range(450)]
    device.page_cap = 200
    rows = await client.get_rows("ui:", 0, 450)
    assert [row["title"] for row in rows] == [str(i) for i in range(450)]
    assert [(r["from"], r["to"]) for r in device.row_requests] == [
        ("0", "200"),
        ("200", "400"),
        ("400", "450"),
    ]


async def test_get_rows_with_end_makes_one_request(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.rows["ui:"] = [{"title": str(i)} for i in range(450)]
    rows = await client.get_rows("ui:", 10, 20)
    assert [row["title"] for row in rows] == [str(i) for i in range(10, 20)]
    assert len(device.row_requests) == 1


async def test_get_rows_without_rows_count_stops_after_first_page(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.json_response({"rows": [{"title": "a"}, 3]})
    assert await client.get_rows("ui:") == [{"title": "a"}]


async def test_get_rows_with_non_dict_answer_returns_empty(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.json_response([1, 2])
    assert await client.get_rows("ui:") == []


async def test_set_value_writes_typed_value(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    await client.set_value("player:volume", wrap("i32_", 30))
    assert device.writes[-1] == {
        "path": "player:volume",
        "role": "value",
        "value": {"type": "i32_", "i32_": 30},
    }
    assert (await client.get_node("player:volume")).native == 30


async def test_set_value_on_locked_setting_raises_not_modifiable(
    client: StreamSDKClient,
) -> None:
    with pytest.raises(StreamSDKNotModifiableError):
        await client.set_value("settings:/system/maxIdleTime", wrap("i32_", 60))


async def test_power_helpers_activate_power_actions(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    await client.wake()
    await client.standby()
    await client.reboot()
    assert [(w["path"], w["role"], w["value"]) for w in device.writes] == [
        ("powermanager:goOnline", "activate", {}),
        ("powermanager:goNetworkStandby", "activate", {}),
        ("powermanager:goReboot", "activate", {}),
    ]


async def test_play_item_sends_play_control_with_media_roles(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    row = {"title": "HDMI-eARC", "type": "audio"}
    await client.play_item(row)
    await client.player_control("pause")
    assert device.writes[0]["value"] == {"control": "play", "mediaRoles": row}
    assert device.writes[1]["value"] == {"control": "pause"}


async def test_get_row_nodes_returns_nodes_and_filters_by_type(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.rows["ui:"] = [
        {"title": "HDMI-eARC", "type": "audio", "path": "ui:/hdmi"},
        {"title": "Radio", "type": "audioService", "path": "ui:/radio"},
        {"title": "Settings"},  # no path: keeps the container path
    ]
    assert [node.path for node in await client.get_row_nodes("ui:")] == [
        "ui:/hdmi",
        "ui:/radio",
        "ui:",
    ]
    audio = await client.get_row_nodes("ui:", 0, 2, row_type="audio")
    assert [node.title for node in audio] == ["HDMI-eARC"]
    assert audio[0].type == "audio"


async def test_get_rows_with_an_empty_window_makes_no_request(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.rows["ui:"] = [{"title": "a"}]
    assert await client.get_rows("ui:", 1, 1) == []
    assert device.row_requests == []


async def test_get_rows_with_invalid_window_raises(
    client: StreamSDKClient,
) -> None:
    with pytest.raises(ValueError, match="start"):
        await client.get_rows("ui:", -1)
    with pytest.raises(ValueError, match="end"):
        await client.get_rows("ui:", 10, 5)


async def test_get_nodes_with_invalid_max_parallel_raises(
    client: StreamSDKClient,
) -> None:
    with pytest.raises(ValueError, match="max_parallel"):
        await client.get_nodes(["player:volume"], max_parallel=0)


async def test_set_value_with_untyped_value_raises(client: StreamSDKClient) -> None:
    with pytest.raises(ValueError, match="typed"):
        await client.set_value("player:volume", 30)  # type: ignore[arg-type]


async def test_get_volume_returns_number_or_none(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    assert await client.get_volume() == 26
    device.nodes["player:volume"]["value"] = {
        "type": "dspSoundMode",
        "dspSoundMode": "night",
    }
    assert await client.get_volume() is None


async def test_set_volume_clamps_to_the_slider_limits(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    assert await client.set_volume(150) == 100
    assert device.writes[-1] == {
        "path": "player:volume",
        "role": "value",
        "value": {"type": "i32_", "i32_": 100},
    }
    assert await client.set_volume(-5) == 0
    assert await client.get_volume() == 0


async def test_set_volume_rounds_to_the_slider_step(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.nodes["player:volume"]["edit"] = {
        "type": "slider",
        "step": "5",
        "min": "0",
        "max": "100",
    }
    assert await client.set_volume(33) == 35
    assert await client.set_volume(99) == 100


async def test_set_volume_without_limits_writes_the_value(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.nodes["player:volume"]["edit"] = {}
    assert await client.set_volume(150) == 150
    assert (await client.get_node("player:volume")).native == 150


async def test_change_volume_adds_and_clamps(
    client: StreamSDKClient,
) -> None:
    assert await client.change_volume(-6) == 20
    assert await client.change_volume(-100) == 0
    assert await client.change_volume(5) == 5
    assert await client.get_volume() == 5


async def test_change_volume_without_a_number_raises(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.nodes["player:volume"]["value"] = {
        "type": "dspSoundMode",
        "dspSoundMode": "x",
    }
    with pytest.raises(StreamSDKApiError):
        await client.change_volume(1)


async def test_mute_and_is_muted(client: StreamSDKClient, device: FakeDevice) -> None:
    device.nodes["settings:/mediaPlayer/mute"] = {
        "title": "Mute",
        "type": "value",
        "modifiable": True,
        "path": "settings:/mediaPlayer/mute",
        "value": {"type": "bool_", "bool_": False},
    }
    assert await client.is_muted() is False
    await client.mute()
    assert device.writes[-1] == {
        "path": "settings:/mediaPlayer/mute",
        "role": "value",
        "value": {"type": "bool_", "bool_": True},
    }
    assert await client.is_muted() is True
    await client.mute(False)
    assert await client.is_muted() is False


async def test_transport_helpers_send_player_controls(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    await client.play()
    await client.pause()
    await client.stop()
    await client.next_track()
    await client.previous_track()
    assert [w["path"] for w in device.writes] == ["player:player/control"] * 5
    assert [w["value"]["control"] for w in device.writes] == [
        "play",
        "pause",
        "stop",
        "next",
        "previous",
    ]


async def test_queue_create_poll_and_delete(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    queue_id = await client.create_queue(["player:volume"])
    assert device.subscriptions[0]["subscribe"] == [
        {"path": "player:volume", "type": "itemWithValue"}
    ]
    event = {
        "path": "player:volume",
        "itemType": "update",
        "itemValue": wrap("i32_", 5),
    }
    device.events.put_nowait([event, "garbage"])
    assert await client.poll_queue(queue_id, timeout=1) == [event]
    assert await client.poll_queue(queue_id, timeout=1) == []
    await client.delete_queue(queue_id, ["player:volume"])
    assert device.subscriptions[-1]["unsubscribe"] == [
        {"path": "player:volume", "type": "itemWithValue"}
    ]


async def test_poll_unknown_queue_raises_api_error(client: StreamSDKClient) -> None:
    with pytest.raises(StreamSDKApiError):
        await client.poll_queue("{unknown}", timeout=1)


async def test_create_queue_without_id_raises_api_error(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.json_response({"unexpected": True})
    with pytest.raises(StreamSDKApiError):
        await client.create_queue(["player:volume"])


async def test_poll_queue_with_non_list_answer_raises_api_error(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.json_response({"unexpected": True})
    with pytest.raises(StreamSDKApiError):
        await client.poll_queue(device.queue_id, timeout=1)


async def test_delete_queue_ignores_errors(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.Response(status=503)
    await client.delete_queue("x", ["player:volume"])


async def test_get_node_with_non_dict_answer_raises_api_error(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.json_response([1, 2])
    with pytest.raises(StreamSDKApiError):
        await client.get_node("player:volume")


async def test_get_value_with_dict_or_empty_answer(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.json_response({"value": 7})
    assert await client.get_value("player:volume") == 7
    device.fail_next = web.json_response([])
    assert await client.get_value("player:volume") is None


async def test_invalid_json_raises_connection_error(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.Response(text="<html>oops</html>", status=502)
    with pytest.raises(StreamSDKConnectionError):
        await client.get_node("player:volume")


async def test_http_error_without_body_raises_connection_error(
    client: StreamSDKClient, device: FakeDevice
) -> None:
    device.fail_next = web.Response(status=503)
    with pytest.raises(StreamSDKConnectionError):
        await client.get_node("player:volume")


async def test_unreachable_host_raises_connection_error() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    async with ClientSession() as session:
        sdk = StreamSDKClient("127.0.0.1", session, port=port, timeout=1)
        with pytest.raises(StreamSDKConnectionError):
            await sdk.get_node("player:volume")
        await sdk.close()
        assert not session.closed


async def test_client_creates_and_closes_own_session(server: object) -> None:
    sdk = StreamSDKClient("127.0.0.1", port=server.port)  # type: ignore[attr-defined]
    assert (await sdk.get_node("player:volume")).native == 26
    await sdk.close()
    await sdk.close()
