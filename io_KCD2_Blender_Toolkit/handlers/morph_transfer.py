"""Deterministic transfer of native clothing shapes through explicit mesh bindings."""
from collections import defaultdict
from hashlib import sha256
from math import isfinite
from struct import pack

from mathutils import Vector

from .skin_morphs import SkinFormatError, read_preview, read_vertex_uvs

EPSILON = 1e-8


def fingerprint(points, faces):
    """Tie a binding map to the exact target vertex order and topology."""
    digest = sha256(pack("<II", len(points), len(faces)))
    for point in points:
        digest.update(pack("<3f", *point))
    for face in faces:
        digest.update(pack("<I", len(face)))
        for index in face:
            digest.update(pack("<I", index))
    return digest.hexdigest()


def suggest_exact_bindings(source, points, source_corner_uvs=None):
    """Use exact positions and optionally original Blender corner UVs at seams.

    Every corner must be recognized; conflicting motion still requires splitting
    the target vertex or an explicit artist decision.
    """
    vertices, _, morphs = read_preview(source)
    if source_corner_uvs is not None and len(source_corner_uvs) != len(points):
        raise SkinFormatError("Expected original corner UVs for every target point")
    native_uvs = read_vertex_uvs(source, len(vertices)) if source_corner_uvs is not None else None
    indices = defaultdict(list)
    for index, position in enumerate(vertices):
        indices[position].append(index)
    deltas = [dict(morph.deltas()) for morph in morphs]
    zero = (0., 0., 0.)
    bindings = []
    summary = {"resolved": 0, "ambiguous": 0, "unmatched": 0}
    for index, point in enumerate(points):
        candidates = indices.get(tuple(point), ())
        if not candidates:
            summary["unmatched"] += 1
            bindings.append(None)
            continue
        def agrees(options):
            first = options[0]
            return all(channel.get(first, zero) == channel.get(i, zero)
                       for channel in deltas for i in options[1:])

        if not agrees(candidates) and native_uvs is not None and source_corner_uvs[index]:
            matches = [
                [i for i in candidates if abs(u - native_uvs[i][0]) <= 1e-5
                 and abs((1 - v) - native_uvs[i][1]) <= 1e-5]
                for u, v in source_corner_uvs[index]
            ]
            if all(matches):
                candidates = sorted({i for corner in matches for i in corner})
        if not agrees(candidates):
            summary["ambiguous"] += 1
            bindings.append(None)
            continue
        summary["resolved"] += 1
        bindings.append({"vertex": candidates[0]})
    return bindings, summary


def _index(value, count, label):
    if type(value) is not int or not 0 <= value < count:
        raise SkinFormatError(f"Invalid {label} index")
    return value


def _frame(points):
    origin, second, third = points
    axis = second - origin
    normal = axis.cross(third - origin)
    if axis.length <= EPSILON or normal.length <= EPSILON * axis.length:
        raise SkinFormatError("A binding triangle is degenerate")
    x, z = axis.normalized(), normal.normalized()
    return x, z.cross(x), z


def _offset(offset, old_frame, new_frame):
    return sum((axis * offset.dot(old) for old, axis in zip(old_frame, new_frame)), Vector())


def _weighted(points, weights):
    return sum((point * weight for point, weight in zip(points, weights)), Vector())


def transferred_shapes(source, points, faces, mapping):
    """Apply one versioned mapping to every target, without modifying native data."""
    if (not isinstance(mapping, dict) or type(mapping.get("version")) is not int
            or mapping["version"] != 1):
        raise SkinFormatError("Unsupported morph binding map version")
    if not all(len(p) == 3 and all(map(isfinite, p)) for p in points):
        raise SkinFormatError("Target points must be finite XYZ coordinates")
    if mapping.get("source_sha256") != sha256(source).hexdigest():
        raise SkinFormatError("Binding map belongs to a different source skin")
    if mapping.get("target_sha256") != fingerprint(points, faces):
        raise SkinFormatError("Binding map belongs to a different target mesh or vertex order")
    vertices, triangles, morphs = read_preview(source)
    table = mapping.get("bindings")
    if not isinstance(table, list) or len(table) != len(points):
        raise SkinFormatError("Expected one morph binding per target vertex")
    unresolved = [index for index, bind in enumerate(table) if bind is None]
    if unresolved:
        raise SkinFormatError(
            f"{len(unresolved)} unresolved morph bindings (first: {unresolved[:8]})"
        )

    base = tuple(Vector(point) for point in vertices)
    target = tuple(Vector(point) for point in points)
    frames = {}

    def reference(tri):
        index = _index(tri, len(triangles), "source triangle")
        if index not in frames:
            anchors = triangles[index]
            coordinates = tuple(base[i] for i in anchors)
            frames[index] = (anchors, coordinates, _frame(coordinates))
        return index

    rules = []
    for index, bind in enumerate(table):
        if not isinstance(bind, dict):
            raise SkinFormatError(f"Invalid binding for target vertex {index}")
        fields = set(bind)
        if fields == {"vertex"}:
            vertex = _index(bind["vertex"], len(vertices), "source vertex")
            if (target[index] - base[vertex]).length > 1e-6:
                raise SkinFormatError(f"Direct vertex binding is not coincident at {index}")
            rules.append(("vertex", vertex, None))
        elif fields == {"triangle", "weights"}:
            triangle = reference(bind["triangle"])
            weights = bind["weights"]
            if (not isinstance(weights, list) or len(weights) != 3
                    or any(type(w) not in (int, float) or not 0 <= w <= 1 for w in weights)
                    or abs(sum(weights) - 1) > 1e-6):
                raise SkinFormatError(f"Invalid triangle weights at target vertex {index}")
            weights = tuple(w / sum(weights) for w in weights)
            offset = target[index] - _weighted(frames[triangle][1], weights)
            rules.append(("surface", triangle, (weights, offset)))
        elif fields == {"rigid_triangle"}:
            triangle = reference(bind["rigid_triangle"])
            offset = target[index] - frames[triangle][1][0]
            rules.append(("rigid", triangle, offset))
        elif bind == {"fixed": True} and bind["fixed"] is True:
            rules.append(("fixed", None, None))
        else:
            raise SkinFormatError(f"Unrecognized binding for target vertex {index}")

    shapes = {}
    for morph in morphs:
        delta = {index: Vector(value) for index, value in morph.deltas()}
        moved = {
            index: tuple(base[vertex] + delta.get(vertex, Vector()) for vertex in anchors)
            for index, (anchors, _, _) in frames.items()
        }
        new_frames = {index: _frame(coords) for index, coords in moved.items()}
        result = []
        for point, (rule, index, info) in zip(target, rules):
            if rule == "vertex":
                position = point + delta.get(index, Vector())
            elif rule == "fixed":
                position = point
            else:
                old_frame, new_frame = frames[index][2], new_frames[index]
                if rule == "rigid":
                    position = moved[index][0] + _offset(info, old_frame, new_frame)
                else:
                    weights, offset = info
                    position = _weighted(moved[index], weights) + _offset(offset, old_frame, new_frame)
            result.append(tuple(position))
        shapes[morph.name] = result
    return shapes
