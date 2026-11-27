"""Fakes for the MCP-server side (ported from the goose harness's slack tests).

``fake_client`` is a mock of ``harness_slack.ops.WebApi`` (the ``slack_sdk``-style
adapter), so the ops, claims and server tests never build an HTTP client.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

from harness_slack.ops import WebApi

CHANNEL = "C0HARNESS1"
OTHER_CHANNEL = "C0ELSEWHERE"


def _page(messages: list[dict[str, Any]], next_cursor: str = "") -> dict[str, Any]:
    return {"ok": True, "messages": messages, "response_metadata": {"next_cursor": next_cursor}}


def fake_client(
    history_pages: list[list[dict[str, Any]]] | None = None,
    threads: dict[str, list[dict[str, Any]]] | None = None,
) -> MagicMock:
    """A WebApi mock whose history is served in pages keyed by cursor index."""
    pages = history_pages if history_pages is not None else [[]]
    thread_map = threads or {}
    client = MagicMock(spec=WebApi)

    def history(**kwargs: Any) -> dict[str, Any]:
        index = int(kwargs.get("cursor") or 0)
        more = str(index + 1) if index + 1 < len(pages) else ""
        return _page(pages[index], more)

    def replies(**kwargs: Any) -> dict[str, Any]:
        return _page(thread_map[kwargs["ts"]])

    client.conversations_history.side_effect = history
    client.conversations_replies.side_effect = replies
    client.chat_postMessage.return_value = {
        "ok": True,
        "channel": CHANNEL,
        "ts": "1700000099.000100",
    }
    return client


def msg(ts: str, text: str, **extra: Any) -> dict[str, Any]:
    return {"ts": ts, "user": "U0AGENT", "text": text, **extra}
