"""Slack operations behind the MCP server, as plain functions over a web client.

Ported from the goose harness's ``harness_slack.client``. The functions take a
duck-typed client exposing ``conversations_history``, ``conversations_replies``
and ``chat_postMessage`` with keyword arguments (the ``slack_sdk`` spelling),
so tests pass a mock and never touch the network. ``WebApi`` is the real one:
an adapter over this package's own retrying ``SlackClient``, so there is one
HTTP client (``requests``) and one retry policy for the CLI and the server.

Posting is outward-facing: ``post_message`` and ``reply`` refuse any channel ID
not listed in ``HARNESS_SLACK_ALLOWED_CHANNELS`` before any API call. Unset
means posting is disabled everywhere. Reads are unrestricted.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any, Protocol

from . import config
from .client import SlackAPIError, SlackClient

PAGE_SIZE = 200

_MESSAGE_FIELDS = ("ts", "thread_ts", "user", "bot_id", "subtype", "text", "reply_count")


class SlackHarnessError(RuntimeError):
    pass


class PostingRefused(SlackHarnessError):
    """Raised before any API call when a post targets a channel not on the allowlist."""


class WebLike(Protocol):
    def conversations_history(self, **kwargs: Any) -> dict[str, Any]: ...

    def conversations_replies(self, **kwargs: Any) -> dict[str, Any]: ...

    def chat_postMessage(self, **kwargs: Any) -> dict[str, Any]: ...  # noqa: N802


class WebApi:
    """``slack_sdk``-style method names over ``SlackClient``.

    ``SlackClient`` honours ``Retry-After`` on 429 for every method and never
    re-sends ``chat.postMessage`` after a 5xx or transport error, because the
    message may already have posted.
    """

    def __init__(self, client: SlackClient) -> None:
        self._client = client

    def __repr__(self) -> str:  # never expose the token
        return "WebApi(SlackClient(token=<redacted>))"

    def conversations_history(self, **kwargs: Any) -> dict[str, Any]:
        return self._client.call("conversations.history", kwargs)

    def conversations_replies(self, **kwargs: Any) -> dict[str, Any]:
        return self._client.call("conversations.replies", kwargs)

    def chat_postMessage(self, **kwargs: Any) -> dict[str, Any]:  # noqa: N802
        return self._client.call("chat.postMessage", kwargs, http="POST_JSON")


def make_web_client(token: str | None = None) -> WebApi:
    """The only place the bot token is read."""
    return WebApi(SlackClient(token if token is not None else config.bot_token()))


def _call(client: WebLike, method: str, **kwargs: Any) -> Any:
    try:
        return getattr(client, method)(**kwargs)
    except SlackAPIError as exc:
        raise SlackHarnessError(f"Slack API {method} failed: {exc.error}") from exc


def paginate(client: WebLike, method: str, **kwargs: Any) -> Iterator[dict[str, Any]]:
    cursor: str | None = None
    while True:
        page_kwargs = dict(kwargs, limit=PAGE_SIZE)
        if cursor:
            page_kwargs["cursor"] = cursor
        response = _call(client, method, **page_kwargs)
        yield from response.get("messages", [])
        cursor = (response.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            return


def normalize_message(raw: dict[str, Any]) -> dict[str, Any]:
    return {key: raw[key] for key in _MESSAGE_FIELDS if raw.get(key) is not None}


def oldest_ts(hours: float, now: float | None) -> str:
    if hours <= 0:
        raise ValueError(f"hours must be positive, got {hours}")
    return f"{(time.time() if now is None else now) - hours * 3600:.6f}"


def read_channel(
    client: WebLike,
    channel: str,
    hours: float = 24,
    limit: int = 200,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """The newest `limit` top-level messages from the last `hours`, oldest first."""
    if limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    oldest = oldest_ts(hours, now)
    messages: list[dict[str, Any]] = []
    for raw in paginate(client, "conversations_history", channel=channel, oldest=oldest):
        messages.append(normalize_message(raw))
        if len(messages) >= limit:
            break
    messages.reverse()
    return {"channel": channel, "oldest": oldest, "count": len(messages), "messages": messages}


def thread_messages(client: WebLike, channel: str, thread_ts: str) -> list[dict[str, Any]]:
    return [
        normalize_message(raw)
        for raw in paginate(client, "conversations_replies", channel=channel, ts=thread_ts)
    ]


def read_thread(client: WebLike, channel: str, thread_ts: str) -> dict[str, Any]:
    """The thread parent followed by every reply, oldest first."""
    messages = thread_messages(client, channel, thread_ts)
    return {
        "channel": channel,
        "thread_ts": thread_ts,
        "count": len(messages),
        "messages": messages,
    }


def _require_postable(channel: str) -> None:
    allowed = config.allowed_channels()
    if channel in allowed:
        return
    if not allowed:
        reason = f"{config.ALLOWED_CHANNELS_VAR} is unset, so posting is disabled everywhere"
    else:
        reason = f"it is not in {config.ALLOWED_CHANNELS_VAR} ({', '.join(sorted(allowed))})"
    raise PostingRefused(
        f"Refusing to post to channel {channel!r}: {reason}. Posting is outward-facing; "
        f"add the channel ID (not its name) to {config.ALLOWED_CHANNELS_VAR} to allow it."
    )


def post_message(client: WebLike, channel: str, text: str) -> dict[str, Any]:
    _require_postable(channel)
    response = _call(client, "chat_postMessage", channel=channel, text=text)
    return {"channel": response.get("channel", channel), "ts": response.get("ts")}


def reply(client: WebLike, channel: str, thread_ts: str, text: str) -> dict[str, Any]:
    _require_postable(channel)
    response = _call(client, "chat_postMessage", channel=channel, thread_ts=thread_ts, text=text)
    return {
        "channel": response.get("channel", channel),
        "thread_ts": thread_ts,
        "ts": response.get("ts"),
    }
