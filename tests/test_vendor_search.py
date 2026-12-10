"""MCP-level tests for consent-gated vendor research."""

import asyncio
import json

import httpx
import pytest
from mcp import types
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

from tools import vendor_search


@pytest.mark.parametrize(
    ("action", "approved", "expected_requests"),
    [("accept", True, 1), ("accept", False, 0), ("decline", None, 0), ("cancel", None, 0)],
)
def test_search_requires_approval(monkeypatch, action, approved, expected_requests):
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "test-key")
    requests = []
    messages = []
    original_client = httpx.AsyncClient

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"web": {"results": [
            {"title": "Vendor", "url": "https://vendor.example/model", "description": "CAD"},
        ]}})

    monkeypatch.setattr(
        vendor_search.httpx, "AsyncClient",
        lambda **kwargs: original_client(transport=httpx.MockTransport(handle), **kwargs),
    )
    server = FastMCP("test")
    vendor_search.register(server)

    async def elicit(context, params):
        messages.append(params.message)
        content = {"approve": approved} if approved is not None else None
        return types.ElicitResult(action=action, content=content)

    async def run():
        async with create_connected_server_and_client_session(
            server, elicitation_callback=elicit
        ) as client:
            return await client.call_tool(
                "search_vendor_sources", {"query": "PFIFFNER EOF 123 CAD"}
            )

    response = asyncio.run(run())
    assert len(requests) == expected_requests
    assert "PFIFFNER EOF 123 CAD" in messages[0]
    assert "Brave" in messages[0]
    if expected_requests:
        assert not response.isError
        assert requests[0].url.params["q"] == "PFIFFNER EOF 123 CAD"
        assert requests[0].headers["X-Subscription-Token"] == "test-key"
        assert json.loads(response.content[0].text)["results"][0]["url"] == "https://vendor.example/model"
    else:
        assert response.isError


def test_unsupported_elicitation_never_searches(monkeypatch):
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "test-key")
    monkeypatch.setattr(
        vendor_search.httpx, "AsyncClient",
        lambda **kwargs: pytest.fail("No network client should be created"),
    )
    server = FastMCP("test")
    vendor_search.register(server)

    async def run():
        async with create_connected_server_and_client_session(server) as client:
            return await client.call_tool("search_vendor_sources", {"query": "product"})

    assert asyncio.run(run()).isError


def test_missing_key_requests_manual_url_without_search(monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    monkeypatch.setattr(
        vendor_search.httpx, "AsyncClient",
        lambda **kwargs: pytest.fail("No network client should be created"),
    )
    server = FastMCP("test")
    vendor_search.register(server)
    messages = []

    async def elicit(context, params):
        messages.append(params.message)
        return types.ElicitResult(action="accept", content={"url": "https://vendor.example/model"})

    async def run():
        async with create_connected_server_and_client_session(
            server, elicitation_callback=elicit
        ) as client:
            return await client.call_tool("search_vendor_sources", {"query": "product"})

    response = asyncio.run(run())
    result = json.loads(response.content[0].text)
    assert not response.isError
    assert "BRAVE_SEARCH_API_KEY" in messages[0]
    assert result["status"] == "manual_source"
    assert result["url"] == "https://vendor.example/model"
    assert "not fetched" in result["note"]


def test_provider_failure_is_reported(monkeypatch):
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "test-key")
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        vendor_search.httpx, "AsyncClient",
        lambda **kwargs: original_client(
            transport=httpx.MockTransport(lambda request: httpx.Response(429)), **kwargs
        ),
    )
    server = FastMCP("test")
    vendor_search.register(server)

    prompts = []

    async def elicit(context, params):
        prompts.append(params.message)
        if len(prompts) == 1:
            return types.ElicitResult(action="accept", content={"approve": True})
        return types.ElicitResult(action="accept", content={"url": "https://vendor.example/cad"})

    async def run():
        async with create_connected_server_and_client_session(
            server, elicitation_callback=elicit
        ) as client:
            return await client.call_tool("search_vendor_sources", {"query": "product"})

    response = asyncio.run(run())
    result = json.loads(response.content[0].text)
    assert not response.isError
    assert "429" in prompts[1]
    assert "429" in result["search_error"]
    assert result["url"] == "https://vendor.example/cad"


@pytest.mark.parametrize("url", ["file:///tmp/model", "https://user:pass@vendor.example", "not a url"])
def test_invalid_manual_url_is_rejected(monkeypatch, url):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    server = FastMCP("test")
    vendor_search.register(server)

    async def elicit(context, params):
        return types.ElicitResult(action="accept", content={"url": url})

    async def run():
        async with create_connected_server_and_client_session(
            server, elicitation_callback=elicit
        ) as client:
            return await client.call_tool("search_vendor_sources", {"query": "product"})

    assert asyncio.run(run()).isError


def test_unsupported_manual_url_prompt_reports_fallback(monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    server = FastMCP("test")
    vendor_search.register(server)

    async def run():
        async with create_connected_server_and_client_session(server) as client:
            return await client.call_tool("search_vendor_sources", {"query": "product"})

    response = asyncio.run(run())
    assert response.isError
    assert "provide a public vendor URL in chat" in response.content[0].text
