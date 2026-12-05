# aiostreamsdk

[![CI](https://github.com/nyxdis/aiostreamsdk/actions/workflows/ci.yml/badge.svg)](https://github.com/nyxdis/aiostreamsdk/actions/workflows/ci.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/nyxdis/aiostreamsdk/badge)](https://scorecard.dev/viewer/?uri=github.com/nyxdis/aiostreamsdk)
[![PyPI](https://img.shields.io/pypi/v/aiostreamsdk)](https://pypi.org/project/aiostreamsdk/)

Async Python client for the local HTTP API of audio devices built on
[StreamUnlimited](https://www.streamunlimited.com/) **StreamSDK** (also called NSDK):
Teufel Cinebar Pro 2 and Motiv Home, and probably Fosi Audio S3, VSSL MX, Arcam,
JBL and other streamers with a StreamUnlimited module.

The API is undocumented. This library was written against a Teufel Cinebar Pro 2
(firmware 1.0.201) and a Teufel Motiv Home (firmware 1.0.36). It needs no login:
anyone on the local network can talk to these devices.

## Install

```bash
pip install aiostreamsdk
```

Requires Python 3.12+ and aiohttp.

## Usage

```python
import asyncio

from aiostreamsdk import EventListener, StreamSDKClient, wrap


async def main() -> None:
    async with StreamSDKClient("192.168.1.50") as sdk:
        # Read a node with its metadata
        volume = await sdk.get_node("player:volume")
        print(volume.native, volume.edit)  # 26 {'type': 'slider', 'min': '0', ...}

        # Power
        power = await sdk.get_node("powermanager:target")
        print(power.native["target"])  # "online" or "networkStandby"
        await sdk.wake()

        # Write a typed value (writes wake the device)
        await sdk.set_value("player:volume", wrap("i32_", 30))

        # Volume, mute and transport, clamped to what the device accepts
        await sdk.set_volume(35)  # clamps to 0..100, rounds to the step
        print(await sdk.get_volume())  # 35
        await sdk.change_volume(-5)  # 30
        await sdk.mute()  # settings:/mediaPlayer/mute = true
        await sdk.pause()
        await sdk.next_track()

        # List inputs: raw rows to play, nodes for their values and metadata
        rows = await sdk.get_rows("ui:")
        await sdk.play_item(rows[0])
        for node in await sdk.get_row_nodes("ui:", row_type="audio"):
            print(node.title, node.path, node.native)

        # Follow changes
        listener = EventListener(
            sdk,
            ["player:volume", "powermanager:target"],
            lambda events: print([(e.path, e.native) for e in events]),
        )
        await listener.run()  # until cancelled


asyncio.run(main())
```

## The API in short

| Request | Purpose |
|---|---|
| `GET /api/getData?path=<p>&roles=@all` | Read a node (value, title, `modifiable`, `edit` limits or `enumPath`) |
| `GET /api/getRows?path=<p>&roles=@all&from=0&to=200` | List a container (inputs at `ui:`, settings at `settings:/`) |
| `POST /api/setData` `{"path", "role": "value", "value"}` | Write a typed value such as `{"type": "i32_", "i32_": 30}` |
| `POST /api/setData` `{"path", "role": "activate", "value"}` | Trigger an action, e.g. `powermanager:goOnline` |
| `POST /api/event/modifyQueue` / `GET /api/event/pollQueue` | Subscribe to and long-poll value changes |

Useful paths: `powermanager:target` (power state), `powermanager:goOnline` /
`goNetworkStandby` / `goReboot`, `player:volume`, `settings:/mediaPlayer/mute`,
`player:player/data` (player state and current item), `player:player/control`
(play, pause, stop, next, previous). Which other nodes exist depends on the model;
`get_nodes()` skips the ones a device does not have.

`getRows` answers at most 200 rows per request however large `to` is, so
`get_rows()` pages until the window is filled; `get_row_nodes()` does the same
and parses every row into a `Node`. `Node.slider_range` gives a slider's
`(min, max, step)` as ints, which is what `set_volume()` clamps to.

## Development

```bash
uv sync
uv run ruff format . && uv run ruff check . && uv run mypy && uv run pytest
```

Releases are published to PyPI from GitHub releases via Trusted Publishing.

## License

MIT
