"""Integration test: run with Blender and local LOD0 .skin fixture paths after --."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import io_KCD2_Blender_Toolkit as toolkit
from io_KCD2_Blender_Toolkit.handlers.skin_morphs import read_chunks, read_preview

fixtures = sys.argv[sys.argv.index("--") + 1:]
assert fixtures, "Pass local LOD0 .skin fixture paths after --"
toolkit.register()
for fixture_name in fixtures:
    fixture = Path(fixture_name).resolve()
    source = fixture.read_bytes()
    base, triangles, original = read_preview(source)
    assert bpy.ops.import_scene.kcd2_morph_preview(filepath=str(fixture)) == {'FINISHED'}
    obj = bpy.context.active_object
    with TemporaryDirectory() as work:
        dest = Path(work) / "identical.skin"
        assert bpy.ops.export_scene.kcd2_native_morphs(filepath=str(dest), include_morph_edits=True) == {'FINISHED'}
        assert dest.read_bytes() == source
        target = original[0]
        vertex, delta = next(target.deltas())
        axis = max(range(3), key=lambda i: target.maximum[i] - target.minimum[i])
        step = (target.maximum[axis] - target.minimum[axis]) / 255
        assert step > 0
        # Step one quantization unit towards zero, keeping the existing range.
        q = target.packed_xyz[axis]
        shift = -1 if (q > 0 and delta[axis] > 0) or q == 255 else 1
        key = obj.data.shape_keys.key_blocks[target.name]
        point = key.data[vertex]
        point.co[axis] += shift * step
        preserved = Path(work) / "preserved.skin"
        assert bpy.ops.export_scene.kcd2_native_morphs(filepath=str(preserved)) == {'FINISHED'}
        assert preserved.read_bytes() == source, "Unchecked must preserve original morphs"
        edited = Path(work) / "edited.skin"
        assert bpy.ops.export_scene.kcd2_native_morphs(filepath=str(edited), include_morph_edits=True) == {'FINISHED'}
        result = edited.read_bytes()
        assert len(source) == len(result)
        assert sum(a != b for a, b in zip(source, result)) == 1
        assert [bytes(d) for k, _, d in read_chunks(source) if k != 0x2002] == [
            bytes(d) for k, _, d in read_chunks(result) if k != 0x2002
        ]
        new_base, new_triangles, new_targets = read_preview(result)
        assert (new_base, new_triangles) == (base, triangles)
        assert new_targets[0].packed_xyz[axis] == q + shift
        assert new_targets[1:] == original[1:]
        obj.data.shape_keys.reference_key.data[0].co.x += .01
        blocked = Path(work) / "blocked.skin"
        try:
            bpy.ops.export_scene.kcd2_native_morphs(filepath=str(blocked))
        except RuntimeError as err:
            assert "Base vertices changed or were reordered" in str(err)
        else:
            raise AssertionError("The exporter accepted a changed basis")
        assert not blocked.exists() and fixture.read_bytes() == source
    bpy.data.objects.remove(obj, do_unlink=True)
    print(f"NATIVE_MORPH_ROUNDTRIP_PASS {fixture.name}")
toolkit.unregister()
