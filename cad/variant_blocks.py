"""Create product variant blocks containing only 3D solids."""

from uuid import uuid4

from autocad_mcp.cad.geometry import to_variant_point
from cad import solids


def create_variant_block(connection, variant):
    connection.ensure_document()
    doc = connection.document
    block_name = f"PT_VARIANT_{uuid4().hex}"
    block = doc.Blocks.Add(to_variant_point(0, 0, 0), block_name)
    for component in variant["components"]:
        connection.ensure_document()
        args = dict(component["parameters"])
        args["category"] = component["category"]
        args["position"] = tuple(args["position"])
        args["space"] = block
        if component["kind"] == "box":
            solids.create_box(doc, **args)
        else:
            solids.create_cylinder(doc, **args)
    if block.Count != len(variant["components"]):
        raise RuntimeError(f"Block {block_name} has an unexpected number of entities.")
    for index in range(block.Count):
        if block.Item(index).ObjectName != "AcDb3dSolid":
            raise RuntimeError(f"Block {block_name} contains non-solid geometry.")
    connection.ensure_document()
    instance = doc.ModelSpace.InsertBlock(
        to_variant_point(*variant["insertion_point"]), block_name, 1.0, 1.0, 1.0, 0.0
    )
    return {
        "variant": variant["name"],
        "block_name": block_name,
        "object_id": instance.ObjectID,
        "handle": instance.Handle,
        "solid_count": block.Count,
    }
