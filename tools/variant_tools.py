"""Select product variants and create solid-only block instances."""

import math
from typing import Annotated, Union

from mcp.server.fastmcp import Context
from pydantic import BaseModel, ConfigDict, Field

from cad.transaction_guard import guarded_write, plan_component
from tools.primtech_3d import BoxSpec, CylinderSpec, UNIT_SCALE, _SPEC_LIST, _convert


class VariantChoice(BaseModel):
    model_all: bool = Field(description="Model all variants shown in the measurement table?")


class VariantSubset(BaseModel):
    names: str = Field(description="Comma-separated variant names, exactly as shown.")


class VariantSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    insertion_point: tuple[float, float, float]
    components: list[dict] = Field(min_length=1)


class VariantToolSpec(VariantSpec):
    components: list[Annotated[Union[BoxSpec, CylinderSpec], Field(discriminator="kind")]] = Field(min_length=1)


async def choose_product_variants(variants: list[str], ctx: Context) -> dict:
    if not variants or any(not name.strip() or name != name.strip() for name in variants):
        raise ValueError("Provide non-empty variant names without surrounding whitespace.")
    if len(variants) != len(set(variants)) or any("," in name for name in variants):
        raise ValueError("Variant names must be unique and must not contain commas.")
    choice = await ctx.elicit(
        message="Model all variants found in the measurement table as block instances?\n\n"
                + "\n".join(f"- {name}" for name in variants),
        schema=VariantChoice,
    )
    if choice.action != "accept" or choice.data is None:
        raise PermissionError("Variant selection was cancelled or declined.")
    if choice.data.model_all:
        return {"selected_variants": variants}
    subset = await ctx.elicit(
        message="Which variants should be modeled? Enter the exact names separated by commas:\n\n"
                + "\n".join(f"- {name}" for name in variants),
        schema=VariantSubset,
    )
    if subset.action != "accept" or subset.data is None:
        raise PermissionError("Variant selection was cancelled or declined.")
    names = [name.strip() for name in subset.data.names.split(",")]
    if not names or any(name not in variants for name in names) or len(names) != len(set(names)):
        raise ValueError("Select one or more distinct variant names from the provided list.")
    return {"selected_variants": names}


def create_variant_blocks(variants: list[dict], units: str = "mm", dry_run: bool = True) -> dict:
    if units not in UNIT_SCALE:
        raise ValueError("Unsupported units; use mm or m.")
    validated = [VariantSpec.model_validate(variant) for variant in variants]
    if not validated or len({v.name for v in validated}) != len(validated):
        raise ValueError("Provide one or more uniquely named variants.")
    factor = UNIT_SCALE[units]
    planned, prepared = [], []
    for variant in validated:
        point = [value * factor for value in variant.insertion_point]
        if not all(math.isfinite(value) for value in point):
            raise ValueError("Insertion coordinates must be finite.")
        components = _SPEC_LIST.validate_python(variant.components)
        converted = []
        for index, component in enumerate(components):
            if not isinstance(component, (BoxSpec, CylinderSpec)):
                raise ValueError("Variant blocks may contain only solid box or cylinder components.")
            params, warnings = _convert(component, factor, index)
            numbers = [*params["position"], *(params[key] for key in ("length", "width", "height") if key in params),
                       *(params[key] for key in ("radius", "rotation_deg") if key in params)]
            if not all(math.isfinite(value) for value in numbers):
                raise ValueError("Component coordinates and dimensions must be finite.")
            plan = plan_component(component.kind, component.category, params, warnings)
            planned.append(plan)
            converted.append({"kind": component.kind, "category": component.category, "parameters": params})
        prepared.append({"name": variant.name, "insertion_point": point, "components": converted})
    if dry_run or any(item.errors for item in planned):
        result = guarded_write(None, planned, lambda: None, dry_run=dry_run)
    else:
        from cad.solids import active_document
        from cad.variant_blocks import create_variant_block

        with active_document() as connection:
            result = guarded_write(
                connection.document, planned,
                lambda: [create_variant_block(connection, variant) for variant in prepared],
                dry_run=False,
            )
            result["document"] = connection.document.Name
    result["variants"] = prepared
    return result


def register(mcp) -> None:
    @mcp.tool()
    async def select_product_variants(variants: list[str], ctx: Context) -> dict:
        """Ask whether to model all listed variants, or choose a subset."""
        return await choose_product_variants(variants, ctx)

    @mcp.tool()
    def create_product_variant_blocks(
        variants: Annotated[list[VariantToolSpec], Field(min_length=1)],
        units: str = "mm",
        dry_run: bool = True,
    ) -> dict:
        """Preview or create selected product variants as blocks of 3D solids.

        Provide an insertion point and local box/cylinder components for each
        variant. Every component requires kind, category, position (center of
        bottom face), height, and either length/width (box) or radius (cylinder).
        Dry-run is the default; real execution changes the active drawing and
        uses the existing undo guard.
        """
        return create_variant_blocks([variant.model_dump() for variant in variants], units, dry_run)
