"""Errors raised by aiostreamsdk."""

from __future__ import annotations


class StreamSDKError(Exception):
    """Base error."""


class StreamSDKConnectionError(StreamSDKError):
    """The device could not be reached or did not answer in time."""


class StreamSDKApiError(StreamSDKError):
    """The device answered with an application-level error."""

    def __init__(self, name: str, message: str) -> None:
        """Store the StreamSDK error name and message."""
        super().__init__(f"{name}: {message}")
        self.name = name
        self.message = message


class StreamSDKPathNotFoundError(StreamSDKApiError):
    """The requested node does not exist on this device."""


class StreamSDKNotModifiableError(StreamSDKApiError):
    """The node exists but cannot be written."""
