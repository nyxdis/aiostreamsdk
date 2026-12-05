"""Values, nodes and events of the StreamSDK API."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any


def unwrap(value: Any) -> Any:
    """Return the plain value of a typed StreamSDK value.

    ``{"type": "i32_", "i32_": 40}`` becomes ``40``. Values without a type
    wrapper (for example ``player:player/data``) are returned unchanged.
    """
    if isinstance(value, dict):
        type_name = value.get("type")
        if isinstance(type_name, str) and type_name in value:
            return value[type_name]
    return value


def wrap(type_name: str, value: Any) -> dict[str, Any]:
    """Build a typed StreamSDK value, e.g. ``wrap("bool_", True)``."""
    return {"type": type_name, type_name: value}


@dataclass(frozen=True, slots=True)
class Node:
    """A node of the StreamSDK tree with its metadata."""

    path: str
    type: str
    title: str | None = None
    value: Any = None
    modifiable: bool = False
    edit: dict[str, Any] = field(default_factory=dict)
    unit: str | None = None
    description: str | None = None

    @classmethod
    def from_api(cls, path: str, data: dict[str, Any]) -> Node:
        """Create a node from a getData/getRows answer."""
        edit = data.get("edit")
        return cls(
            path=str(data.get("path", path)),
            type=str(data.get("type", "value")),
            title=data.get("title"),
            value=data.get("value"),
            modifiable=bool(data.get("modifiable", False)),
            edit=edit if isinstance(edit, dict) else {},
            unit=data.get("valueUnit"),
            description=data.get("description"),
        )

    @property
    def native(self) -> Any:
        """The plain value without its type wrapper."""
        return unwrap(self.value)

    @property
    def value_type(self) -> str | None:
        """The StreamSDK type of the value, e.g. ``i32_`` or ``bool_``."""
        if isinstance(self.value, dict):
            type_name = self.value.get("type")
            if isinstance(type_name, str):
                return type_name
        return None

    @property
    def enum_path(self) -> str | None:
        """Path of the container listing allowed values, if any."""
        if self.edit.get("type") == "enum_" and self.edit.get("enumPath"):
            return str(self.edit["enumPath"])
        return None

    @property
    def slider_range(self) -> tuple[int, int, int] | None:
        """``(min, max, step)`` of a slider node, as ints, if it is one.

        The API sends these limits as strings (``{"min": "0", "max": "100",
        "step": "1"}``); a node whose limits are missing, not numeric or
        inverted reports ``None`` instead of a range nobody can write.
        """
        if self.edit.get("type") != "slider":
            return None
        try:
            low = int(self.edit.get("min", 0))
            high = int(self.edit.get("max", 0))
            step = int(self.edit.get("step", 1))
        except (TypeError, ValueError):
            return None
        if high < low:
            return None
        return low, high, step if step > 0 else 1

    def with_value(self, value: Any) -> Node:
        """Return a copy of the node with a new value."""
        return replace(self, value=value)


@dataclass(frozen=True, slots=True)
class Event:
    """One entry from an event queue."""

    path: str
    item_type: str
    value: Any = None
    has_value: bool = False
    rows_events: list[Any] = field(default_factory=list)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Event:
        """Create an event from a pollQueue entry."""
        rows = data.get("rowsEvents")
        return cls(
            path=str(data.get("path", "")),
            item_type=str(data.get("itemType", "")),
            value=data.get("itemValue"),
            has_value="itemValue" in data,
            rows_events=rows if isinstance(rows, list) else [],
        )

    @property
    def native(self) -> Any:
        """The plain new value."""
        return unwrap(self.value)
