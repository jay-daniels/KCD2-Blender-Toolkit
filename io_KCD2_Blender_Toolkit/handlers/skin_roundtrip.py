"""Repack supported morph targets in place without rebuilding the native mesh."""
from dataclasses import replace
from math import hypot, isclose, isfinite

from .skin_morphs import CHUNK, HEADER, SkinFormatError, encode_morphs, read_preview

MORPH_CHUNK = 0x2002


def export_native_skin(source, shape_positions):
    """Update existing target deltas, preserving their ranges and packed bounds.

    The caller must additionally establish that the edited mesh's base vertices
    and topology still match the exact compiled source order.
    """
    base, _, targets = read_preview(source)
    if set(shape_positions) != {target.name for target in targets}:
        raise SkinFormatError("Existing native morph names must not change")

    updated = []
    for target in targets:
        positions = shape_positions[target.name]
        if len(positions) != len(base):
            raise SkinFormatError("Shape key vertex count does not match the source")
        supported = {index for index, _ in target.deltas()}
        for index, (original, edited) in enumerate(zip(base, positions)):
            if len(edited) != 3 or not all(isfinite(x) for x in edited):
                raise SkinFormatError("Shape key positions must be finite XYZ coordinates")
            if index not in supported and any(
                not isclose(a, b, rel_tol=0.0, abs_tol=1e-6) for a, b in zip(original, edited)
            ):
                raise SkinFormatError("Cannot add a vertex to an existing native morph span")
        packed = bytearray(target.packed_xyz)
        for cursor, (index, old) in enumerate(target.deltas()):
            start = 3 * cursor
            for axis, (coordinate, basis, previous, low, high) in enumerate(
                zip(positions[index], base[index], old, target.minimum, target.maximum)
            ):
                delta = coordinate - basis
                if isclose(delta, previous, rel_tol=0.0, abs_tol=1e-6):
                    continue
                if high == low or not low <= delta <= high:
                    raise SkinFormatError("Edited delta is outside the original morph bounds")
                packed[start + axis] = round(255 * (delta - low) / (high - low))
            if packed[start:start + 3] != target.packed_xyz[start:start + 3]:
                decoded = tuple(
                    low + (high - low) / 255 * value
                    for low, high, value in zip(
                        target.minimum, target.maximum, packed[start:start + 3]
                    )
                )
                if hypot(*decoded) > max(hypot(*old), target.max_delta) + 1e-9:
                    raise SkinFormatError("Edited delta expands the original displacement limit")
        updated.append(replace(target, packed_xyz=bytes(packed)))

    encoded = encode_morphs(updated, len(base))
    _, _, count, table = HEADER.unpack_from(source)
    for i in range(count):
        kind, _, _, size, start = CHUNK.unpack_from(source, table + i * CHUNK.size)
        if kind == MORPH_CHUNK:
            if len(encoded) != size:
                raise SkinFormatError("Native morph payload changed size")
            return source[:start] + encoded + source[start + size:]
    raise SkinFormatError("No native morph chunk to write")
