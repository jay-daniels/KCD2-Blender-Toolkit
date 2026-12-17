"""Integration test: run with Blender, a local Duel .skin and optional Duel .blend."""
import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import io_KCD2_Blender_Toolkit as toolkit
from io_KCD2_Blender_Toolkit.handlers import morph_projection as projection, morph_transfer as transfer
from io_KCD2_Blender_Toolkit.handlers.skin_morphs import read_preview, read_vertex_uvs

args = sys.argv[sys.argv.index("--") + 1:]
fixture = Path(args[0]).resolve()
source = fixture.read_bytes()
base, triangles, original = read_preview(source)
toolkit.register()

def select(source_obj, target):
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    source_obj.select_set(True)
    target.select_set(True)
    bpy.context.view_layer.objects.active = target

def equivalent(a, b):
    return (Vector(a) - Vector(b)).length < 1e-6

with TemporaryDirectory() as work:
    assert bpy.ops.import_scene.kcd2_morph_preview(filepath=str(fixture)) == {'FINISHED'}
    preview = bpy.context.active_object
    mesh = bpy.data.meshes.new("Duel test")
    mesh.from_pydata(base, (), triangles)
    obj = bpy.data.objects.new("Duel test", mesh)
    bpy.context.collection.objects.link(obj)
    select(preview, obj)
    path = Path(work) / "bindings.json"
    assert bpy.ops.export_scene.kcd2_morph_binding(filepath=str(path)) == {'FINISHED'}
    mapping = json.loads(path.read_text())
    assert len(mapping["bindings"]) == len(base)
    assert any(bind is None for bind in mapping["bindings"])
    try:
        bpy.ops.import_scene.kcd2_morph_binding(filepath=str(path))
    except RuntimeError as err:
        assert "unresolved morph bindings" in str(err)
    else:
        raise AssertionError("The operator accepted ambiguous assignments")
    assert obj.data.shape_keys is None
    native_uv = read_vertex_uvs(source, len(base))
    layer = mesh.uv_layers.new(name="Native UV")
    for corner, loop in zip(layer.data, mesh.loops):
        u, v = native_uv[loop.vertex_index]
        corner.uv = (u, 1 - v)
    uv_path = Path(work) / "seam-bindings.json"
    assert bpy.ops.export_scene.kcd2_morph_binding(filepath=str(uv_path), source_uv_layer=layer.name) == {'FINISHED'}
    uv_mapping = json.loads(uv_path.read_text())
    assert sum(bind is None for bind in uv_mapping["bindings"]) < sum(
        bind is None for bind in mapping["bindings"]
    )
    for morph in original:
        deltas = dict(morph.deltas())
        for index, binding in enumerate(uv_mapping["bindings"]):
            if binding is not None:
                assert deltas.get(index) == deltas.get(binding["vertex"])
    print("DUEL_NATIVE_UV_SEAM_DISAMBIGUATION_PASS")
    mapping["bindings"] = [{"vertex": i} for i in range(len(base))]
    path.write_text(json.dumps(mapping))
    assert bpy.ops.import_scene.kcd2_morph_binding(filepath=str(path)) == {'FINISHED'}
    for morph in original:
        actual = obj.data.shape_keys.key_blocks[morph.name]
        expected = preview.data.shape_keys.key_blocks[morph.name]
        assert all(equivalent(a.co, b.co) for a, b in zip(actual.data, expected.data))
    assert not bpy.ops.export_scene.kcd2_native_morphs.poll()
    print("DUEL_IDENTITY_TRANSFER_PASS", fixture.name)

    # Replace the topology with a new surface sample and two rigid vertices
    # driven by a real native triangle that moves in the first morph.
    first_delta = dict(original[0].deltas())
    triangle_index, corners = next(
        (i, face) for i, face in enumerate(triangles)
        if all(v in first_delta for v in face)
        and (Vector(base[face[1]]) - Vector(base[face[0]])).cross(
            Vector(base[face[2]]) - Vector(base[face[0]])
        ).length > 1e-8
    )
    center = sum((Vector(base[i]) for i in corners), Vector()) / 3
    projected = [tuple(center), tuple(center + Vector((.002, 0, 0))),
                 tuple(center + Vector((0, .003, 0)))]
    new_mesh = bpy.data.meshes.new("Duel generated geometry")
    new_mesh.from_pydata(projected, [], [(0, 1, 2)])
    new_obj = bpy.data.objects.new("Duel generated geometry", new_mesh)
    bpy.context.collection.objects.link(new_obj)
    select(preview, new_obj)
    mapped_points = [tuple(v.co) for v in new_mesh.vertices]
    for poly in preview.data.polygons:
        poly.select = poly.index == triangle_index
    group = new_obj.vertex_groups.new(name="Leather")
    group.add([0], 1., 'REPLACE')
    path = Path(work) / "new_geometry.json"
    path.write_text(json.dumps({
        "version": 1, "source_sha256": hashlib.sha256(source).hexdigest(),
        "target_sha256": transfer.fingerprint(mapped_points, [(0, 1, 2)]),
        "bindings": [None,
                     {"rigid_triangle": triangle_index}, {"rigid_triangle": triangle_index}],
    }))
    projected_path = Path(work) / "projected.json"
    assert bpy.ops.export_scene.kcd2_project_morph_patch(
        filepath=str(projected_path), binding_map=str(path), vertex_group=group.name
    ) == {'FINISHED'}
    projected_map = json.loads(projected_path.read_text())
    assert projected_map["bindings"][0]["triangle"] == triangle_index
    assert all(abs(w - 1/3) < 1e-4 for w in projected_map["bindings"][0]["weights"])
    assert bpy.ops.import_scene.kcd2_morph_binding(filepath=str(projected_path)) == {'FINISHED'}
    for morph in original:
        old_key = preview.data.shape_keys.key_blocks[morph.name]
        new_key = new_obj.data.shape_keys.key_blocks[morph.name]
        assert equivalent(new_key.data[0].co, sum((old_key.data[i].co for i in corners), Vector()) / 3)
        assert abs((new_key.data[1].co - new_key.data[2].co).length
                   - (Vector(projected[1]) - Vector(projected[2])).length) < 1e-6
    print("DUEL_CHANGED_TOPOLOGY_PREVIEW_PASS", fixture.name)

# Control test: rotate about Z 90 degrees, translate +3X. Both rigid distances
# and the signed offset of a leather point above its face must survive.
class TestMorph:
    name = "test"

    def deltas(self):
        return iter(((0, (3, 0, 0)), (1, (2, 1, 0)), (2, (2, -1, 0))))

base = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
points = [(0., 0., 0.), (.2, .3, .04), (1., 0., .2), (0., 2., .2), (.4, .4, .4)]
faces = [(0, 1, 2), (0, 3, 4)]
mapping = {
    "version": 1,
    "source_sha256": hashlib.sha256(source).hexdigest(),
    "target_sha256": transfer.fingerprint(points, faces),
    "bindings": [{"vertex": 0}, {"triangle": 0, "weights": [.5, .2, .3]},
                 {"rigid_triangle": 0}, {"rigid_triangle": 0}, {"fixed": True}],
}
with patch.object(transfer, "read_preview", return_value=(base, [(0, 1, 2)], [TestMorph()])):
    expected = [(3., 0., 0.), (2.7, .2, .04), (3., 1., .2), (1., 0., .2), points[-1]]
    shapes = transfer.transferred_shapes(source, points, faces, mapping)
    assert all(equivalent(a, b) for a, b in zip(shapes["test"], expected))
    assert shapes == transfer.transferred_shapes(source, points, faces, mapping)
    try:
        transfer.transferred_shapes(source, points[::-1], faces, mapping)
    except ValueError as err:
        assert "vertex order" in str(err)
    else:
        raise AssertionError("Reordered vertices accepted")
print("LEATHER_OFFSET_AND_RIGID_ATTACHMENT_PASS")

# A point halfway between two near layers may not silently bind to one.
plane0 = [(0., 0., 0.), (1., 0., 0.), (0., 1., 0.)]
plane1 = [(x, y, .002) for x, y, _ in plane0]
points3d = [(.2, .3, .001), (.2, .3, .0001), (10., 10., 10.), (.3, .4, 0.)]
map3d = {
    "version": 1, "source_sha256": hashlib.sha256(source).hexdigest(),
    "target_sha256": transfer.fingerprint(points3d, []),
    "bindings": [None, None, None, {"fixed": True}],
}
with patch.object(projection, "read_preview", return_value=(plane0 + plane1,
                  [(0, 1, 2), (3, 4, 5)], [])):
    bound, counts = projection.suggest_surface_bindings(
        source, points3d, [], map3d, [1, 0], [3, 2, 1, 0], .003, .0002
    )
    assert counts == {"projected": 1, "ambiguous": 1, "unmatched": 1, "preserved": 1}
    assert [None, {"triangle": 0}, None, {"fixed": True}] == [
        {k: v for k, v in entry.items() if k != "weights"} if entry else None
        for entry in bound["bindings"]
    ]
    assert map3d["bindings"][1] is None
print("AMBIGUOUS_CLOSE_SURFACES_REFUSED_PASS")

if len(args) > 1:
    bpy.ops.wm.open_mainfile(filepath=args[1])
    for obj in bpy.data.objects:
        if obj.type == 'MESH' and "belt" in obj.name.lower():
            points = [tuple(vertex.co) for vertex in obj.data.vertices]
            from io_KCD2_Blender_Toolkit.handlers.morph_transfer_ops import corner_uvs
            uvs = corner_uvs(obj.data, "Source UV") if "Source UV" in obj.data.uv_layers else None
            _, summary = transfer.suggest_exact_bindings(source, points, uvs)
            print("DUEL_EDITED_BINDING_AUDIT", obj.name, len(points),
                  "identity transform", obj.matrix_world.is_identity, summary)
toolkit.unregister()
