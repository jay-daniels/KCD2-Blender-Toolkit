"""Preview original clothing morphs without changing the existing rig import."""
from hashlib import sha256
from pathlib import Path

import bpy
from bpy_extras.io_utils import ExportHelper, ImportHelper
from bpy.props import BoolProperty, StringProperty

from .skin_morphs import SkinFormatError, read_preview
from .skin_roundtrip import export_native_skin


class Importer_KCD2_MorphPreview(bpy.types.Operator, ImportHelper):
    """Inspect clothing morphs as shape keys without rig, materials, or export"""
    bl_idname = "import_scene.kcd2_morph_preview"
    bl_label = "Import KCD2 Clothing Morph Preview"
    bl_options = {'REGISTER', 'UNDO'}
    filename_ext = ".skin"
    filter_glob: StringProperty(default="*.skin", options={'HIDDEN'}, maxlen=255)

    def execute(self, context):
        try:
            source_path = Path(self.filepath).resolve()
            source = source_path.read_bytes()
            vertices, triangles, morphs = read_preview(source)
        except (OSError, ValueError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}

        name = f"{Path(self.filepath).stem} | morph preview"
        mesh = bpy.data.meshes.new(name)
        obj = bpy.data.objects.new(name, mesh)
        try:
            mesh.from_pydata(vertices, (), triangles)
            mesh.update()
            obj["kcd2_native_clothing_data"] = "Native morph source"
            obj["kcd2_source_skin"] = str(source_path)
            obj["kcd2_source_sha256"] = sha256(source).hexdigest()
            obj.shape_key_add(name="Basis", from_mix=False)
            for morph in morphs:
                key = obj.shape_key_add(name=morph.name, from_mix=False)
                for index, delta in morph.deltas():
                    key.data[index].co = tuple(
                        position + displacement
                        for position, displacement in zip(vertices[index], delta)
                    )
            context.collection.objects.link(obj)
        except (ValueError, RuntimeError) as error:
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}

        for selected in context.selected_objects:
            selected.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        self.report({'INFO'}, f"Loaded {len(morphs)} clothing morphs as preview shape keys")
        return {'FINISHED'}


class Exporter_KCD2_NativeMorphs(bpy.types.Operator, ExportHelper):
    """Write .skin using the original compiled mesh, updating only existing morphs"""
    bl_idname = "export_scene.kcd2_native_morphs"
    bl_label = "Export Native Clothing Morphs"
    filename_ext = ".skin"
    filter_glob: StringProperty(default="*.skin", options={'HIDDEN'}, maxlen=255)

    include_morph_edits: BoolProperty(
        name="Export Edited Morph Targets",
        description="Apply edited shape keys to existing native morph targets; "
                    "leave unchecked to preserve the original morph data",
        default=False,
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "include_morph_edits")
        layout.label(text="Original mesh topology is required.", icon='INFO')
        if not self.include_morph_edits:
            layout.label(text="Original morphs will be preserved.")

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == 'MESH' and "kcd2_source_sha256" in obj

    def execute(self, context):
        obj = context.active_object
        try:
            if obj.mode != 'OBJECT':
                raise SkinFormatError("Leave Edit Mode before exporting native morphs")
            if obj.modifiers or not obj.matrix_world.is_identity:
                raise SkinFormatError("Object transforms and modifiers are not native morph edits")
            original = Path(obj["kcd2_source_skin"])
            output = Path(self.filepath)
            if output.resolve() == original.resolve():
                raise SkinFormatError("Choose a new file to preserve the original .skin")
            source = original.read_bytes()
            if sha256(source).hexdigest() != obj["kcd2_source_sha256"]:
                raise SkinFormatError("Original .skin differs from the imported source")
            vertices, triangles, _ = read_preview(source)
            if tuple(tuple(poly.vertices) for poly in obj.data.polygons) != triangles:
                raise SkinFormatError("Topology changed; native .skin mesh rebuilding is unsupported")
            self._validate_base(obj.data.vertices, vertices)
            keys = obj.data.shape_keys
            if keys is not None and keys.reference_key is not None:
                self._validate_base(keys.reference_key.data, vertices)
            result = source
            if self.include_morph_edits:
                if keys is None or keys.reference_key is None:
                    raise SkinFormatError("Missing native morph shape keys")
                basis = keys.reference_key
                if (not keys.use_relative or any(
                    key.relative_key != basis or key.vertex_group
                    for key in keys.key_blocks if key != basis
                )):
                    raise SkinFormatError("Native shape keys must remain relative to Basis without masks")
                positions = {key.name: [tuple(point.co) for point in key.data]
                             for key in keys.key_blocks if key != basis}
                result = export_native_skin(source, positions)
            with output.open("xb") as destination:
                destination.write(result)
        except (KeyError, OSError, ValueError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        message = ("Wrote native .skin with existing morph edits"
                   if self.include_morph_edits else "Wrote native .skin with original morphs preserved")
        self.report({'INFO'}, message)
        return {'FINISHED'}

    @staticmethod
    def _validate_base(coords, vertices):
        if len(coords) != len(vertices) or any(
            tuple(item.co) != position for item, position in zip(coords, vertices)
        ):
            raise SkinFormatError("Base vertices changed or were reordered")
