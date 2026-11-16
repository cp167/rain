"""Web search, through Tavily (a search API built for AI assistants).

Tavily returns a short direct answer plus the pages it came from, already
cut down to the relevant text, so the model doesn't have to read whole
web pages.
"""

from __future__ import annotations

from typing import Any

import httpx

from config import settings
from tools.base import Tool, ToolContext, ToolError, ToolResult

SEARCH_URL = "https://api.tavily.com/search"


async def web_search(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ToolError("No search query was given.")
    if not settings.tavily_api_key:
        raise ToolError("Web search isn't set up yet: TAVILY_API_KEY is missing from .env.")

    async with httpx.AsyncClient(timeout=12) as http:
        response = await http.post(
            SEARCH_URL,
            headers={"Authorization": f"Bearer {settings.tavily_api_key}"},
            json={
                "query": query,
                "max_results": 5,
                "search_depth": "basic",
                "include_answer": True,
            },
        )

    if response.status_code in (401, 403):
        raise ToolError("The web search key was rejected. Check TAVILY_API_KEY in .env.")
    if response.status_code in (429, 432):
        raise ToolError("The web search quota has run out for now.")
    response.raise_for_status()
    body = response.json()

    results = [
        {
            "title": item.get("title"),
            "url": item.get("url"),
            "content": (item.get("content") or "")[:800],
        }
        for item in body.get("results", [])
    ]

    noun = "result" if len(results) == 1 else "results"
    return ToolResult(
        data={"query": query, "answer": body.get("answer"), "results": results},
        summary=f"{len(results)} {noun} for '{query}'",
    )


TOOLS = [
    Tool(
        name="web_search",
        description=(
            "Search the web for current information: news, facts you aren't "
            "sure of, prices, scores, anything recent or that may have "
            "changed. Returns a short answer and the source pages."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What to search for, written as a search query.",
                },
            },
            "required": ["query"],
        },
        handler=web_search,
    ),
]
