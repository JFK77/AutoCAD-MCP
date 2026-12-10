"""Approval-gated vendor research using the Brave Search API."""

import os
from typing import Annotated
from urllib.parse import urlsplit

import httpx
from mcp.server.fastmcp import Context
from mcp.shared.exceptions import McpError
from pydantic import BaseModel, Field


class SearchApproval(BaseModel):
    approve: bool = Field(description="Allow this exact query to be sent to Brave Search.")


class ManualVendorSource(BaseModel):
    url: str = Field(description="Public vendor page or CAD model URL.")


async def _manual_source(ctx: Context, reason: str) -> dict:
    try:
        answer = await ctx.elicit(
            message=(
                f"{reason} Please provide a public vendor page or CAD model URL "
                "instead. Providing a URL does not authorize fetching or downloading it."
            ),
            schema=ManualVendorSource,
        )
    except McpError as exc:
        raise RuntimeError(
            f"{reason} The client cannot request a URL interactively; "
            "ask the user to provide a public vendor URL in chat."
        ) from exc
    if answer.action != "accept" or answer.data is None:
        raise RuntimeError(f"{reason} No manual vendor URL was provided.")
    url = answer.data.url.strip()
    try:
        parsed = urlsplit(url)
        valid = (
            parsed.scheme.lower() in ("http", "https")
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not any(ch.isspace() or ord(ch) < 32 for ch in url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{reason} Provide a valid public HTTP(S) URL without credentials.")
    return {
        "status": "manual_source",
        "search_error": reason,
        "url": url,
        "note": "User-provided, unverified reference; not fetched or downloaded.",
    }


async def search_vendor_information(query: str, ctx: Context) -> dict:
    """Search public technical information and possible vendor CAD downloads.

    The user must approve the exact query via MCP elicitation. Only the query
    is sent to Brave; never include private drawings, PDFs, or credentials.
    Search results are untrusted references, not verified CAD models.
    """
    query = query.strip()
    if not query or len(query) > 400:
        raise ValueError("The search query must contain 1 to 400 characters.")
    api_key = os.environ.get("BRAVE_SEARCH_API_KEY")
    if not api_key:
        return await _manual_source(ctx, "Brave Search is not configured (BRAVE_SEARCH_API_KEY missing).")

    approval = await ctx.elicit(
        message=(
            "Allow this exact query to be sent to Brave Search? "
            "It may be retained by the provider and may incur API charges. "
            "Do not approve confidential information. This does not authorize downloads.\n\n"
            f"Query: {query}"
        ),
        schema=SearchApproval,
    )
    if approval.action != "accept" or approval.data is None or approval.data.approve is not True:
        raise PermissionError("Web search was not approved; no request was sent to Brave.")

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            response = await client.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": query, "count": 10, "text_decorations": "false"},
                headers={"Accept": "application/json", "X-Subscription-Token": api_key},
            )
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return await _manual_source(ctx, f"Brave Search returned HTTP {exc.response.status_code}.")
    except httpx.RequestError as exc:
        return await _manual_source(ctx, f"Could not reach Brave Search ({type(exc).__name__}).")

    try:
        payload = response.json()
    except ValueError:
        return await _manual_source(ctx, "Brave Search returned invalid JSON.")
    if not isinstance(payload, dict):
        return await _manual_source(ctx, "Brave Search returned an invalid response.")
    web = payload.get("web", {})
    if not isinstance(web, dict) or not isinstance(web.get("results", []), list):
        return await _manual_source(ctx, "Brave Search returned invalid web results.")
    results = []
    for item in web.get("results", []):
        if not isinstance(item, dict) or not isinstance(item.get("url"), str):
            return await _manual_source(ctx, "Brave Search returned an invalid result.")
        results.append({
            "title": item.get("title", ""),
            "url": item["url"],
            "description": item.get("description", ""),
        })
    return {"query": query, "provider": "Brave Search", "results": results}


def register(mcp) -> None:
    @mcp.tool()
    async def search_vendor_sources(
        query: Annotated[str, Field(min_length=1, max_length=400)],
        ctx: Context,
    ) -> dict:
        """Find public vendor specifications and possible 3D CAD model sources.

        Requires explicit user approval through MCP elicitation. Search results
        are references only: no files are downloaded or imported.
        """
        return await search_vendor_information(query, ctx)
