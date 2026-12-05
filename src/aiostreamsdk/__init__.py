"""Async client for StreamUnlimited StreamSDK audio devices."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from .client import (
    PATH_GO_ONLINE,
    PATH_GO_STANDBY,
    PATH_MUTE,
    PATH_PLAYER_CONTROL,
    PATH_POWER,
    PATH_REBOOT,
    PATH_VOLUME,
    StreamSDKClient,
)
from .events import EventListener
from .exceptions import (
    StreamSDKApiError,
    StreamSDKConnectionError,
    StreamSDKError,
    StreamSDKNotModifiableError,
    StreamSDKPathNotFoundError,
)
from .models import Event, Node, unwrap, wrap

try:
    __version__ = version("aiostreamsdk")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "0.0.0"

__all__ = [
    "PATH_GO_ONLINE",
    "PATH_GO_STANDBY",
    "PATH_MUTE",
    "PATH_PLAYER_CONTROL",
    "PATH_POWER",
    "PATH_REBOOT",
    "PATH_VOLUME",
    "Event",
    "EventListener",
    "Node",
    "StreamSDKApiError",
    "StreamSDKClient",
    "StreamSDKConnectionError",
    "StreamSDKError",
    "StreamSDKNotModifiableError",
    "StreamSDKPathNotFoundError",
    "__version__",
    "unwrap",
    "wrap",
]
