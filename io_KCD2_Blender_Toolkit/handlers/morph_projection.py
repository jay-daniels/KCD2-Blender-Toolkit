"""Conservative 3D-only binding suggestions on an explicitly selected surface."""
from hashlib import sha256
from math import isfinite

from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .morph_transfer import fingerprint
from .skin_morphs import SkinFormatError, read_preview


def _barycentric(point, a, b, c):
    u, v, p = b - a, c - a, point - a
    uu, uv, vv = u.dot(u), u.dot(v), v.dot(v)
    den = uu * vv - uv * uv
    if den <= 0. or den < uu * vv * 1e-10:
        return None
    wp, wq = p.dot(u), p.dot(v)
    x = (vv * wp - uv * wq) / den
    y = (uu * wq - uv * wp) / den
    weights = (1. - x - y, x, y)
    if min(weights) < -1e-5:
        return None
    weights = tuple(max(0., w) for w in weights)
    total = sum(weights)
    return [w / total for w in weights]


def _edge_weights(triangle, weights):
    return {i: w for i, w in zip(triangle, weights) if w > 1e-5}


def _same_edge(hits, triangles):
    reference_id, reference_weights, reference_distance = hits[0]
    if reference_distance > 1e-6:
        return False
    reference = _edge_weights(triangles[reference_id], reference_weights)
    for triangle_id, weights, distance in hits[1:]:
        other = _edge_weights(triangles[triangle_id], weights)
        if (distance > 1e-6 or reference.keys() != other.keys()
                or any(abs(weight - other[i]) > 1e-5 for i, weight in reference.items())):
            return False
    return True


def suggest_surface_bindings(source, points, faces, mapping, source_triangles,
                             targets, max_distance, ambiguity_distance):
    """Fill unresolved vertices only, leaving competing surfaces unassigned.

    A source patch is an explicit author decision. Distances are in native model
    units. Neither UVs nor material names participate.
    """
    if not (isfinite(max_distance) and isfinite(ambiguity_distance)
            and 0 <= ambiguity_distance < max_distance):
        raise SkinFormatError("Projection distances must be finite and the maximum must exceed the tie gap")
    if (not isinstance(mapping, dict) or type(mapping.get("version")) is not int
            or mapping["version"] != 1
            or mapping.get("source_sha256") != sha256(source).hexdigest()
            or mapping.get("target_sha256") != fingerprint(points, faces)):
        raise SkinFormatError("Binding map does not match these exact source and target meshes")
    bindings = mapping.get("bindings")
    if not isinstance(bindings, list) or len(bindings) != len(points):
        raise SkinFormatError("Expected one morph binding per target vertex")
    vertices, triangles, _ = read_preview(source)
    if not source_triangles or any(
        type(i) is not int or not 0 <= i < len(triangles) for i in source_triangles
    ):
        raise SkinFormatError("Select valid triangles on the original surface")
    if not targets or any(type(i) is not int or not 0 <= i < len(points) for i in targets):
        raise SkinFormatError("Select valid points on the target surface")
    ids = sorted(set(source_triangles))
    vertices = tuple(Vector(p) for p in vertices)
    # Reject degenerate source triangles before constructing the projection tree.
    ids = [i for i in ids if _barycentric(vertices[triangles[i][0]],
           *(vertices[j] for j in triangles[i])) is not None]
    if not ids:
        raise SkinFormatError("Source patch contains no nondegenerate triangles")
    tree = BVHTree.FromPolygons(vertices, [triangles[i] for i in ids], all_triangles=True)
    updated = list(bindings)
    counts = dict(projected=0, ambiguous=0, unmatched=0, preserved=0)
    for index in sorted(set(targets)):
        if updated[index] is not None:
            counts["preserved"] += 1
            continue
        point = Vector(points[index])
        near = tree.find_nearest(point, max_distance)
        if near[2] is None:
            counts["unmatched"] += 1
            continue
        radius = min(max_distance, near[3] + max(ambiguity_distance, 1e-7))
        candidates = sorted(tree.find_nearest_range(point, radius),
                            key=lambda hit: (hit[3], ids[hit[2]]))
        if not candidates:
            candidates = [near]
        hits = []
        for location, _, ordinal, distance in candidates:
            triangle_id = ids[ordinal]
            face = triangles[triangle_id]
            weights = _barycentric(location, *(vertices[i] for i in face))
            if weights is not None:
                hits.append((triangle_id, weights, distance))
        if not hits:
            counts["unmatched"] += 1
            continue
        triangle, weights, _ = hits[0]
        # Coincident triangles may share a seam position but different native
        # vertices. Only accept ties on an identical compiled edge at zero offset.
        if len(hits) > 1 and not _same_edge(hits, triangles):
            counts["ambiguous"] += 1
            continue
        updated[index] = {"triangle": triangle, "weights": weights}
        counts["projected"] += 1
    return dict(mapping, bindings=updated), counts
