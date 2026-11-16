"""Google Drive: find the user's files and read what's in them. Read-only.

Google Docs, Sheets and Slides aren't ordinary files, so they can't be
downloaded as they are. Drive converts ("exports") them to plain text or CSV
on request. Ordinary text files are downloaded directly.
"""

from __future__ import annotations

import re
from typing import Any

from scopes import DRIVE_READ_SCOPE
from tools.base import Tool, ToolContext, ToolError, ToolResult
from tools.google_client import google_download, google_request

FILES_URL = "https://www.googleapis.com/drive/v3/files"

# Long documents are cut here so one file can't flood the model's context.
MAX_CONTENT_CHARS = 8000

# Google's own file types, and the text format to export each one as.
EXPORT_AS = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
    "application/vnd.google-apps.presentation": "text/plain",
}

FILE_KINDS = {
    "application/vnd.google-apps.document": "Google Doc",
    "application/vnd.google-apps.spreadsheet": "Google Sheet",
    "application/vnd.google-apps.presentation": "Google Slides",
    "application/vnd.google-apps.folder": "folder",
    "application/pdf": "PDF",
}


def _kind(mime_type: str) -> str:
    return FILE_KINDS.get(mime_type, mime_type)


async def search_files(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    query = str(args.get("query", "")).strip()
    try:
        limit = max(1, min(int(args.get("max_results", 8)), 20))
    except (TypeError, ValueError):
        limit = 8

    params: dict[str, Any] = {
        "pageSize": limit,
        "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
    }
    if query:
        # Drive has its own query language. Quotes and backslashes inside the
        # user's words are escaped so they can't change the query's meaning.
        safe = query.replace("\\", "\\\\").replace("'", "\\'")
        params["q"] = f"(name contains '{safe}' or fullText contains '{safe}') and trashed = false"
        # Drive doesn't allow sorting together with full-text search.
    else:
        params["q"] = "trashed = false"
        params["orderBy"] = "modifiedTime desc"

    body = await google_request(ctx, "GET", FILES_URL, scope=DRIVE_READ_SCOPE, params=params)

    files = [
        {
            "file_id": item["id"],
            "name": item.get("name"),
            "kind": _kind(item.get("mimeType", "")),
            "modified": item.get("modifiedTime"),
            "link": item.get("webViewLink"),
        }
        for item in body.get("files", [])
    ]

    noun = "file" if len(files) == 1 else "files"
    label = f"for '{query}'" if query else "most recent"
    return ToolResult(
        data={"count": len(files), "files": files},
        summary=f"{len(files)} {noun} ({label})",
    )


async def read_file(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    file_id = str(args.get("file_id", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", file_id):
        raise ToolError("That isn't a valid file_id. Use one returned by drive_search.")

    meta = await google_request(
        ctx, "GET", f"{FILES_URL}/{file_id}", scope=DRIVE_READ_SCOPE,
        params={"fields": "id,name,mimeType,size"},
    )
    name = meta.get("name", "file")
    mime_type = meta.get("mimeType", "")

    if mime_type in EXPORT_AS:
        content = await google_download(
            ctx, f"{FILES_URL}/{file_id}/export", scope=DRIVE_READ_SCOPE,
            params={"mimeType": EXPORT_AS[mime_type]},
        )
    elif mime_type.startswith("text/") or mime_type in ("application/json",):
        if int(meta.get("size") or 0) > 2_000_000:
            raise ToolError(f"'{name}' is too large to read here.")
        content = await google_download(
            ctx, f"{FILES_URL}/{file_id}", scope=DRIVE_READ_SCOPE,
            params={"alt": "media"},
        )
    else:
        raise ToolError(
            f"'{name}' is a {_kind(mime_type)}, which Rain can't read yet. "
            "It can read Google Docs, Sheets, Slides and plain text files."
        )

    content = content.strip()
    return ToolResult(
        data={
            "file_id": file_id,
            "name": name,
            "kind": _kind(mime_type),
            "content": content[:MAX_CONTENT_CHARS],
            "content_truncated": len(content) > MAX_CONTENT_CHARS,
        },
        summary=f"Read: {name[:60]}",
    )


TOOLS = [
    Tool(
        name="drive_search",
        description=(
            "Search the user's Google Drive for files by name or by words "
            "inside them. Covers Google Docs, Sheets, Slides and uploaded "
            "files. With no query, lists the most recently changed files."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Words from the file's name or contents.",
                },
                "max_results": {
                    "type": "integer",
                    "description": "How many files, 1 to 20. Default 8.",
                },
            },
        },
        handler=search_files,
        requires_user=True,
    ),
    Tool(
        name="drive_read",
        description=(
            "Read the text of one Google Doc, Sheet, Slides deck or text file, "
            "using a file_id returned by drive_search. Use to answer questions "
            "about what a document says or to summarise it."
        ),
        parameters={
            "type": "object",
            "properties": {
                "file_id": {
                    "type": "string",
                    "description": "The file_id from drive_search.",
                },
            },
            "required": ["file_id"],
        },
        handler=read_file,
        requires_user=True,
    ),
]
