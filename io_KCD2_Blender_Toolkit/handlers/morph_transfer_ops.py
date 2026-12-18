"""Blender entry points for the explicit clothing morph binding workflow."""
import json
from hashlib import sha256
from pathlib import Path

import bpy
from bpy.props import FloatProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .morph_projection import suggest_surface_bindings
from .morph_transfer import fingerprint, suggest_exact_bindings, transferred_shapes
from .skin_morphs import SkinFormatError, read_preview


def _inputs(context):
    target = context.active_object
    sources = [
        obj for obj in context.selected_objects if obj != target
        and obj.type == 'MESH' and "kcd2_source_sha256" in obj
    ]
    if target is None or target.type != 'MESH' or len(sources) != 1:
        raise SkinFormatError("Select exactly one native morph preview and make the target mesh active")
    if target.mode != 'OBJECT' or target.modifiers or not target.matrix_world.is_identity:
        raise SkinFormatError("Target needs Object Mode, no modifiers, and applied transforms")
    if "kcd2_source_sha256" in target:
        raise SkinFormatError("Use a separate target mesh, not a native round-trip preview")
    reference = sources[0]
    if not reference.matrix_world.is_identity:
        raise SkinFormatError("The native reference must remain at its imported transform")
    source = Path(reference["kcd2_source_skin"]).read_bytes()
    if sha256(source).hexdigest() != reference["kcd2_source_sha256"]:
        raise SkinFormatError("The native .skin differs from the imported source")
    points = tuple(tuple(vertex.co) for vertex in target.data.vertices)
    faces = tuple(tuple(face.vertices) for face in target.data.polygons)
    return source, target, points, faces


def corner_uvs(mesh, layer_name):
    layer = mesh.uv_layers.get(layer_name)
    if layer is None:
        raise SkinFormatError(f"No original UV layer named {layer_name}")
    result = [[] for _ in mesh.vertices]
    for loop, uv in zip(mesh.loops, layer.data):
        result[loop.vertex_index].append(tuple(uv.uv))
    return result


class Exporter_KCD2_MorphBinding(bpy.types.Operator, ExportHelper):
    """Suggest exact surface bindings; unresolved points must be reviewed"""
    bl_idname = "export_scene.kcd2_morph_binding"
    bl_label = "Create Morph Binding Map"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})

    source_uv_layer: StringProperty(
        name="Original UV Layer",
        description="Optional unchanged Blender UV layer imported from the source; never name a new atlas",
        default="",
    )

    def draw(self, context):
        self.layout.prop(self, "source_uv_layer")

    def execute(self, context):
        try:
            source, target, points, faces = _inputs(context)
            uvs = corner_uvs(target.data, self.source_uv_layer) if self.source_uv_layer else None
            bindings, summary = suggest_exact_bindings(source, points, uvs)
            mapping = {
                "version": 1,
                "source_sha256": sha256(source).hexdigest(),
                "target_sha256": fingerprint(points, faces),
                "bindings": bindings,
            }
            with Path(self.filepath).open("x", encoding="utf-8") as output:
                json.dump(mapping, output, indent=2)
                output.write("\n")
        except (OSError, ValueError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, "Exact: {resolved}; ambiguous: {ambiguous}; "
                    "unmatched: {unmatched}".format(**summary))
        return {'FINISHED'}


class Importer_KCD2_MorphBinding(bpy.types.Operator, ImportHelper):
    """Apply a reviewed map to a separate mesh as preview-only shape keys"""
    bl_idname = "import_scene.kcd2_morph_binding"
    bl_label = "Apply Morph Binding Map (Preview)"
    bl_options = {'REGISTER', 'UNDO'}
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})

    def execute(self, context):
        try:
            source, target, points, faces = _inputs(context)
            if target.data.shape_keys or target.data.users != 1:
                raise SkinFormatError("Target must have no existing shape keys and use unshared mesh data")
            mapping = json.loads(Path(self.filepath).read_text(encoding="utf-8"))
            shapes = transferred_shapes(source, points, faces, mapping)
            if any(len(name.encode("utf-8")) > 63 or name == "Basis" for name in shapes):
                raise SkinFormatError("A source shape name is not representable in Blender")
        except (OSError, ValueError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        created = []
        try:
            created.append(target.shape_key_add(name="Basis", from_mix=False))
            for name, coordinates in shapes.items():
                key = target.shape_key_add(name=name, from_mix=False)
                created.append(key)
                key.data.foreach_set("co", [value for point in coordinates for value in point])
            target["kcd2_native_clothing_data"] = "Transferred morph preview (native rebuild required)"
        except (RuntimeError, ValueError) as error:
            for key in reversed(created):
                target.shape_key_remove(key)
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Created {len(shapes)} preview shape keys; native mesh export is unavailable")
        return {'FINISHED'}


class Exporter_KCD2_ProjectMorphPatch(bpy.types.Operator, ExportHelper):
    """Fill unassigned bindings by projecting a target group onto selected source faces"""
    bl_idname = "export_scene.kcd2_project_morph_patch"
    bl_label = "Project 3D Morph Patch (Binding Map)"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})
    binding_map: StringProperty(name="Input Binding Map", subtype='FILE_PATH')
    vertex_group: StringProperty(name="Target Vertex Group")
    max_distance: FloatProperty(name="Maximum Distance", subtype='DISTANCE', default=.003, min=0.)
    ambiguity_distance: FloatProperty(name="Ambiguity Distance", subtype='DISTANCE',
                                      default=.00010, min=0., precision=5)

    def draw(self, context):
        for field in ("binding_map", "vertex_group", "max_distance", "ambiguity_distance"):
            self.layout.prop(self, field)

    def execute(self, context):
        try:
            source, target, points, faces = _inputs(context)
            preview = next(obj for obj in context.selected_objects if obj != target
                           and "kcd2_source_sha256" in obj)
            reference_points, reference_faces, _ = read_preview(source)
            if (not preview.matrix_world.is_identity or preview.modifiers
                    or tuple(tuple(v.co) for v in preview.data.vertices) != reference_points
                    or tuple(tuple(p.vertices) for p in preview.data.polygons) != reference_faces):
                raise SkinFormatError("Source preview geometry must match the imported native mesh")
            selected = [poly.index for poly in preview.data.polygons if poly.select]
            if len(selected) == len(reference_faces):
                raise SkinFormatError("Select only the corresponding source patch, not the entire mesh")
            group = target.vertex_groups.get(self.vertex_group)
            if group is None:
                raise SkinFormatError("Specify a target vertex group for this same patch")
            targets = [v.index for v in target.data.vertices
                       if any(g.group == group.index and g.weight > 0 for g in v.groups)]
            path = Path(bpy.path.abspath(self.binding_map))
            mapping = json.loads(path.read_text(encoding="utf-8"))
            result, counts = suggest_surface_bindings(
                source, points, faces, mapping, selected, targets,
                self.max_distance, self.ambiguity_distance,
            )
            with Path(self.filepath).open("x", encoding="utf-8") as output:
                json.dump(result, output, indent=2)
                output.write("\n")
        except (OSError, ValueError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, "Projected: {projected}; ambiguous: {ambiguous}; "
                    "outside patch range: {unmatched}; unchanged: {preserved}".format(**counts))
        return {'FINISHED'}
