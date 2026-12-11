"""Variant selection and solid-block workflow tests without AutoCAD."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from mcp import types
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

from cad.transaction_guard import GuardedExecutionError
from tools import variant_tools


VARIANTS = ["EOF 123", "EOF 145", "EOF 170", "EOF 245"]


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ([{"model_all": True}], VARIANTS),
        ([{"model_all": False}, {"names": "EOF 145, EOF 245"}], ["EOF 145", "EOF 245"]),
    ],
)
def test_variant_selection_over_mcp(answers, expected):
    server = FastMCP("test")
    variant_tools.register(server)
    prompts = []

    async def elicit(context, params):
        prompts.append(params.message)
        return types.ElicitResult(action="accept", content=answers[len(prompts) - 1])

    async def run():
        async with create_connected_server_and_client_session(server, elicitation_callback=elicit) as client:
            return await client.call_tool("select_product_variants", {"variants": VARIANTS})

    response = asyncio.run(run())
    assert not response.isError
    assert json.loads(response.content[0].text)["selected_variants"] == expected
    assert all(name in prompts[0] for name in VARIANTS)


def test_declined_selection_does_not_choose_variants():
    class Context:
        async def elicit(self, **kwargs):
            return SimpleNamespace(action="decline", data=None)

    with pytest.raises(PermissionError):
        asyncio.run(variant_tools.choose_product_variants(VARIANTS, Context()))


def test_invalid_subset_is_rejected():
    class Context:
        calls = 0

        async def elicit(self, **kwargs):
            self.calls += 1
            data = SimpleNamespace(model_all=False) if self.calls == 1 else SimpleNamespace(names="EOF 999")
            return SimpleNamespace(action="accept", data=data)

    with pytest.raises(ValueError, match="provided list"):
        asyncio.run(variant_tools.choose_product_variants(VARIANTS, Context()))


def variant(name="EOF 123", kind="box"):
    component = {
        "kind": kind, "category": "metal_parts", "position": [0, 0, 0],
        "length": 1, "width": 2, "height": 3,
    }
    return {"name": name, "insertion_point": [4, 0, 0], "components": [component]}


def test_preview_preserves_variant_insertion_and_converts_units():
    result = variant_tools.create_variant_blocks([variant()], units="m")
    assert result["dry_run"] and not result["executed"]
    assert result["variants"][0]["insertion_point"] == [4000, 0, 0]
    assert result["plan"][0]["parameters"]["height"] == 3000
    assert result["plan"][0]["layer_name"] == "PT-METAL"


def test_non_solid_variant_is_rejected():
    entry = variant()
    entry["components"] = [{"kind": "line", "start": [0, 0, 0], "end": [1, 0, 0]}]
    with pytest.raises(ValueError, match="only solid"):
        variant_tools.create_variant_blocks([entry])


def test_unknown_category_never_opens_document(monkeypatch):
    from cad import solids

    monkeypatch.setattr(solids, "active_document", lambda: pytest.fail("Must not connect"))
    entry = variant()
    entry["components"][0]["category"] = "unknown"
    with pytest.raises(GuardedExecutionError, match="Refusing to execute"):
        variant_tools.create_variant_blocks([entry], dry_run=False)


def test_block_creation_checks_contents_and_insertion(monkeypatch):
    from cad import variant_blocks

    calls = []

    class Block:
        Count = 1

        def Item(self, index):
            return SimpleNamespace(ObjectName="AcDb3dSolid")

    block = Block()

    class Connection:
        document = SimpleNamespace(
            Blocks=SimpleNamespace(Add=lambda origin, name: block),
            ModelSpace=SimpleNamespace(InsertBlock=lambda *args: calls.append(args) or
                                       SimpleNamespace(ObjectID=42, Handle="A")),
        )

        def ensure_document(self):
            pass

    monkeypatch.setattr(variant_blocks, "to_variant_point", lambda *args: args)
    monkeypatch.setattr(variant_blocks.solids, "create_box", lambda doc, **kwargs: calls.append(kwargs))
    data = {"name": "EOF 123", "insertion_point": [2000, 0, 0], "components": [{
        "kind": "box", "category": "metal_parts",
        "parameters": {"position": [0, 0, 0], "length": 1, "width": 2, "height": 3},
    }]}
    result = variant_blocks.create_variant_block(Connection(), data)
    assert calls[0]["space"] is block
    assert calls[1][0] == (2000, 0, 0)
    assert result["variant"] == "EOF 123"
    assert result["solid_count"] == 1


def test_non_solid_block_content_prevents_insertion(monkeypatch):
    from cad import variant_blocks

    block = SimpleNamespace(Count=1, Item=lambda index: SimpleNamespace(ObjectName="AcDbLine"))
    connection = SimpleNamespace(
        ensure_document=lambda: None,
        document=SimpleNamespace(
            Blocks=SimpleNamespace(Add=lambda origin, name: block),
            ModelSpace=SimpleNamespace(InsertBlock=lambda *args: pytest.fail("Must not insert")),
        ),
    )
    monkeypatch.setattr(variant_blocks, "to_variant_point", lambda *args: args)
    monkeypatch.setattr(variant_blocks.solids, "create_box", lambda *args, **kwargs: None)
    data = {"name": "test", "insertion_point": [0, 0, 0], "components": [{
        "kind": "box", "category": "metal_parts", "parameters": {
            "position": [0, 0, 0], "length": 1, "width": 1, "height": 1,
        },
    }]}
    with pytest.raises(RuntimeError, match="non-solid"):
        variant_blocks.create_variant_block(connection, data)


def test_create_variant_blocks_tool_previews_over_mcp():
    server = FastMCP("test")
    variant_tools.register(server)

    async def run():
        async with create_connected_server_and_client_session(server) as client:
            return await client.call_tool(
                "create_product_variant_blocks", {"variants": [variant()], "units": "m"}
            )

    response = asyncio.run(run())
    assert not response.isError
    result = json.loads(response.content[0].text)
    assert result["executed"] is False
    assert result["variants"][0]["insertion_point"] == [4000, 0, 0]


def test_variant_tool_publishes_and_enforces_component_schema():
    server = FastMCP("test")
    variant_tools.register(server)

    async def run():
        async with create_connected_server_and_client_session(server) as client:
            tool = next(t for t in (await client.list_tools()).tools if t.name == "create_product_variant_blocks")
            invalid = variant()
            invalid["components"] = [{"type": "box", "center": [0, 0, 0], "size": [1, 2, 3]}]
            response = await client.call_tool(
                "create_product_variant_blocks", {"variants": [invalid], "dry_run": False}
            )
            return tool.inputSchema, response

    schema, response = asyncio.run(run())
    assert schema["$defs"]["VariantToolSpec"]["properties"]["components"]["items"]["discriminator"]["propertyName"] == "kind"
    assert schema["$defs"]["BoxSpec"]["required"] == ["kind", "category", "position", "length", "width", "height"]
    assert response.isError
