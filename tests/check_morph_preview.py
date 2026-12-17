"""Run: blender -b --factory-startup --python-exit-code 1 --python this.py -- file.skin"""
import sys
from pathlib import Path
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import io_KCD2_Blender_Toolkit as toolkit
from io_KCD2_Blender_Toolkit.handlers.skin_morphs import (
    encode_morphs, read_chunks, read_preview, SkinFormatError,
)
from io_bcry_exporter import exceptions, export

fixture = Path(sys.argv[sys.argv.index("--") + 1])
source = fixture.read_bytes()
verts, tris, targets = read_preview(source)
assert len(verts) == 5881 and len(tris) == 5540
original_payload, = (data for kind, _, data in read_chunks(source) if kind == 0x2002)
assert encode_morphs(targets, len(verts)) == original_payload
assert [(target.name, sum(1 for _ in target.deltas())) for target in targets] == [
    ("#extend_secondary_belt", 4103),
    ("#extend_secondary_belt_more", 4274),
]
for invalid in (b"", source[:-1], b"FOUR" + source[4:]):
    try:
        read_preview(invalid)
    except SkinFormatError:
        pass
    else:
        raise AssertionError("Invalid input accepted")

toolkit.register()
assert bpy.ops.import_scene.kcd2_morph_preview(filepath=str(fixture)) == {'FINISHED'}
obj = bpy.context.active_object
keys = obj.data.shape_keys.key_blocks
assert len(keys) == 3
for target in targets:
    affected = set()
    for i, delta in target.deltas():
        affected.add(i)
        assert all(abs(a - (o + d)) < 1e-6 for a, o, d in zip(
            keys[target.name].data[i].co, verts[i], delta
        ))
    unaffected = set(range(len(verts))) - affected
    assert unaffected
    assert all(keys[target.name].data[i].co == keys["Basis"].data[i].co for i in unaffected)

node = bpy.data.collections.new("test.skin")
node.objects.link(obj)
class Config:
    export_selected_nodes = False
    fix_weights = False

exporter = export.CrytekDaeExporter(Config())
with patch.object(export.utils, "get_export_nodes", return_value=(node,)):
    with patch.object(export.utils, "clean_file") as clean:
        try:
            exporter._prepare_for_export()
        except exceptions.BCryException:
            pass
        else:
            raise AssertionError("Lossy native clothing export was not blocked")
        clean.assert_not_called()
        del obj["kcd2_native_clothing_data"]
        exporter._prepare_for_export()
        clean.assert_called_once_with(False)

toolkit.unregister()
assert fixture.read_bytes() == source
print("KCD2_MORPH_PREVIEW_PASS")
