"""Typed views of ClickUp task, comment and status JSON, for the MCP tools.

The client returns the API's JSON verbatim; ``tools.py`` turns it into these
small, stable records before handing it to a model. Ported from the goose
harness client.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ClickUpTask:
    id: str
    name: str
    description: str
    tags: tuple[str, ...]
    parent: str | None
    url: str
    status: str
    list_id: str | None = None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> ClickUpTask:
        return cls(
            id=raw["id"],
            name=raw["name"],
            description=raw.get("description") or raw.get("text_content") or "",
            tags=tuple(t["name"] for t in raw.get("tags", [])),
            parent=raw.get("parent"),
            url=raw.get("url", ""),
            status=(raw.get("status") or {}).get("status", ""),
            list_id=(raw.get("list") or {}).get("id"),
        )


@dataclass(frozen=True)
class ClickUpComment:
    id: str
    text: str
    user: str
    date_ms: int | None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> ClickUpComment:
        user = raw.get("user") or {}
        date = raw.get("date")
        return cls(
            id=str(raw["id"]),
            text=raw.get("comment_text") or "",
            user=user.get("username") or user.get("email") or "",
            date_ms=int(date) if date is not None else None,
        )


@dataclass(frozen=True)
class ClickUpStatus:
    status: str
    type: str
    orderindex: int | None = None
    color: str = ""

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> ClickUpStatus:
        orderindex = raw.get("orderindex")
        return cls(
            status=raw["status"],
            type=raw.get("type") or "",
            orderindex=int(orderindex) if orderindex is not None else None,
            color=raw.get("color") or "",
        )
