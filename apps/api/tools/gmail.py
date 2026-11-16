"""Gmail: find and read the user's email. Read-only.

Email is written by other people, so everything returned here is untrusted
text. The system prompt tells the model to treat it as information and never
as instructions.
"""

from __future__ import annotations

import asyncio
import base64
import html
import re
from typing import Any

from scopes import GMAIL_READ_SCOPE
from tools.base import Tool, ToolContext, ToolError, ToolResult
from tools.google_client import google_request

MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"

# Long emails are cut here so one message can't flood the model's context.
MAX_BODY_CHARS = 6000


def _headers(message: dict[str, Any]) -> dict[str, str]:
    """Gmail returns headers as a list of {name, value}; make it a lookup."""
    return {
        header["name"].lower(): header["value"]
        for header in message.get("payload", {}).get("headers", [])
    }


def _decode(data: str) -> str:
    """Gmail sends bodies as URL-safe base64."""
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")


def _find_body(payload: dict[str, Any], mime_type: str) -> str | None:
    """Search an email's nested parts for the first body of the given type.

    An email is a tree: it can hold a plain-text version, an HTML version and
    attachments, sometimes several levels deep.
    """
    if payload.get("mimeType") == mime_type and payload.get("body", {}).get("data"):
        return _decode(payload["body"]["data"])
    for part in payload.get("parts", []) or []:
        if found := _find_body(part, mime_type):
            return found
    return None


def _html_to_text(markup: str) -> str:
    """Rough HTML to text, for emails that have no plain-text version."""
    markup = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", markup)
    text = html.unescape(re.sub(r"<[^>]+>", " ", markup))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


async def search_emails(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    query = str(args.get("query", "")).strip() or "in:inbox"
    try:
        limit = max(1, min(int(args.get("max_results", 5)), 10))
    except (TypeError, ValueError):
        limit = 5

    listing = await google_request(
        ctx, "GET", MESSAGES_URL, scope=GMAIL_READ_SCOPE,
        params={"q": query, "maxResults": limit},
    )
    ids = [item["id"] for item in listing.get("messages", [])]

    async def fetch_summary(message_id: str) -> dict[str, Any]:
        message = await google_request(
            ctx, "GET", f"{MESSAGES_URL}/{message_id}", scope=GMAIL_READ_SCOPE,
            params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]},
        )
        headers = _headers(message)
        return {
            "message_id": message_id,
            "from": headers.get("from"),
            "subject": headers.get("subject", "(no subject)"),
            "date": headers.get("date"),
            "unread": "UNREAD" in message.get("labelIds", []),
            "preview": html.unescape(message.get("snippet", "")),
        }

    # The list call returns only ids, so fetch each summary, all at once.
    emails = list(await asyncio.gather(*(fetch_summary(i) for i in ids)))

    noun = "email" if len(emails) == 1 else "emails"
    return ToolResult(
        data={"query": query, "count": len(emails), "emails": emails},
        summary=f"{len(emails)} {noun} for '{query}'",
    )


async def read_email(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    message_id = str(args.get("message_id", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", message_id):
        raise ToolError("That isn't a valid message_id. Use one returned by gmail_search.")

    message = await google_request(
        ctx, "GET", f"{MESSAGES_URL}/{message_id}", scope=GMAIL_READ_SCOPE,
        params={"format": "full"},
    )
    headers = _headers(message)
    payload = message.get("payload", {})

    body = _find_body(payload, "text/plain")
    if body is None and (markup := _find_body(payload, "text/html")):
        body = _html_to_text(markup)
    body = (body or html.unescape(message.get("snippet", ""))).strip()

    truncated = len(body) > MAX_BODY_CHARS
    subject = headers.get("subject", "(no subject)")

    return ToolResult(
        data={
            "message_id": message_id,
            "from": headers.get("from"),
            "to": headers.get("to"),
            "subject": subject,
            "date": headers.get("date"),
            "body": body[:MAX_BODY_CHARS],
            "body_truncated": truncated,
        },
        summary=f"Read: {subject[:60]}",
    )


TOOLS = [
    Tool(
        name="gmail_search",
        description=(
            "Search the user's Gmail and return matching emails, newest first, "
            "with sender, subject, date and a short preview. Use for questions "
            "like 'any new email?' or 'did X write to me?'. The query uses "
            "Gmail search syntax: is:unread, from:name, subject:word, "
            "newer_than:2d, has:attachment. Combine them with spaces."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Gmail search query. Defaults to the inbox.",
                },
                "max_results": {
                    "type": "integer",
                    "description": "How many emails, 1 to 10. Default 5.",
                },
            },
        },
        handler=search_emails,
        requires_user=True,
    ),
    Tool(
        name="gmail_read",
        description=(
            "Read the full text of one email, using a message_id returned by "
            "gmail_search. Use when the preview isn't enough to answer."
        ),
        parameters={
            "type": "object",
            "properties": {
                "message_id": {
                    "type": "string",
                    "description": "The message_id from gmail_search.",
                },
            },
            "required": ["message_id"],
        },
        handler=read_email,
        requires_user=True,
    ),
]
