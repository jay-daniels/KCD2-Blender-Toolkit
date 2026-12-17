"""Decode KCD2 clothing morphs in the original compiled render-vertex order."""
from dataclasses import dataclass
from math import isfinite
from struct import Struct

HEADER = Struct("<4sIII")
CHUNK = Struct("<HHIII")
UINT = Struct("<I")
TARGET = Struct("<iIII6fIf")
SPAN = Struct("<HH")
STREAM = Struct("<6I")


class SkinFormatError(ValueError):
    """The asset format cannot be decoded without guessing."""


@dataclass(frozen=True)
class Morph:
    name: str
    minimum: tuple
    maximum: tuple
    spans: tuple
    packed_xyz: bytes
    internal_count: int
    max_delta: float

    def deltas(self):
        scale = tuple((high - low) / 255 for low, high in zip(self.minimum, self.maximum))
        cursor = 0
        for first, stop in self.spans:
            for index in range(first, stop):
                yield index, tuple(low + step * value for low, step, value in zip(
                    self.minimum, scale, self.packed_xyz[cursor:cursor + 3]
                ))
                cursor += 3


def read_chunks(blob):
    if len(blob) < HEADER.size:
        raise SkinFormatError("Truncated CryEngine header")
    magic, version, count, table = HEADER.unpack_from(blob)
    end_table = table + count * CHUNK.size
    if (magic, version) != (b"CrCh", 0x746) or not HEADER.size <= table <= end_table <= len(blob):
        raise SkinFormatError("Invalid KCD2 CrCh 0x746 chunk table")
    occupied = [(0, HEADER.size), (table, end_table)]
    chunks = []
    ids = set()
    for entry in range(table, end_table, CHUNK.size):
        kind, chunk_version, id_, size, start = CHUNK.unpack_from(blob, entry)
        end = start + size
        if id_ in ids or end > len(blob):
            raise SkinFormatError("Duplicate chunk ID or truncated chunk")
        ids.add(id_)
        if size:
            occupied.append((start, end))
        chunks.append((kind, chunk_version, memoryview(blob)[start:end]))
    occupied.sort()
    if any(end > start for (_, end), (start, _) in zip(occupied, occupied[1:])):
        raise SkinFormatError("Overlapping CryEngine chunks")
    return tuple(chunks)


def read_morphs(data, vertex_count):
    if len(data) < UINT.size:
        raise SkinFormatError("Truncated morph count")
    count, = UINT.unpack_from(data)
    cursor = UINT.size
    if count > (len(data) - cursor) // TARGET.size:
        raise SkinFormatError("Invalid morph count")
    targets, names = [], set()
    for _ in range(count):
        if cursor + TARGET.size > len(data):
            raise SkinFormatError("Truncated morph header")
        marker, name_size, internal_count, extent, *bounds, range_count, max_delta = (
            TARGET.unpack_from(data, cursor)
        )
        cursor += TARGET.size
        name_end = cursor + name_size
        ranges_end = name_end + range_count * SPAN.size
        end = ranges_end + extent * 3
        low, high = tuple(bounds[:3]), tuple(bounds[3:])
        if (marker != -1 or not name_size or end > len(data)
                or internal_count > extent or extent > vertex_count
                or not all(map(isfinite, (*bounds, max_delta)))
                or any(a > b for a, b in zip(low, high))):
            raise SkinFormatError("Invalid morph header or payload")
        name_bytes = bytes(data[cursor:name_end])
        if not name_bytes.endswith(b"\x00") or b"\x00" in name_bytes[:-1]:
            raise SkinFormatError("Invalid morph name")
        try:
            name = name_bytes[:-1].decode("utf-8")
        except UnicodeDecodeError as error:
            raise SkinFormatError("Invalid UTF-8 morph name") from error
        if not name or name in names:
            raise SkinFormatError("Missing or repeated morph name")
        names.add(name)
        spans = tuple(SPAN.iter_unpack(data[name_end:ranges_end]))
        previous_stop, actual_count = 0, 0
        for first, stop in spans:
            if not previous_stop <= first < stop <= vertex_count:
                raise SkinFormatError("Morph ranges overlap or exceed render vertices")
            previous_stop = stop
            actual_count += stop - first
        if actual_count != extent:
            raise SkinFormatError("Morph ranges and payload counts differ")
        targets.append(Morph(
            name, low, high, spans, bytes(data[ranges_end:end]), internal_count, max_delta
        ))
        cursor = end
    if cursor != len(data):
        raise SkinFormatError("Unexpected trailing bytes in morph chunk")
    return tuple(targets)


def encode_morphs(morphs, vertex_count):
    """Emit the lossless compiled payload; never infer or change vertex binding.

    This codec alone cannot reconcile indices with the engine's Resource
    Compiler or update native clothing-feature chunks.
    """
    parts = [UINT.pack(len(morphs))]
    for morph in morphs:
        name = morph.name.encode("utf-8") + b"\x00"
        parts.append(TARGET.pack(
            -1, len(name), morph.internal_count, len(morph.packed_xyz) // 3,
            *morph.minimum, *morph.maximum, len(morph.spans), morph.max_delta
        ))
        parts.append(name)
        parts.extend(SPAN.pack(first, stop) for first, stop in morph.spans)
        parts.append(morph.packed_xyz)
    payload = b"".join(parts)
    read_morphs(memoryview(payload), vertex_count)
    return payload


def read_preview(blob):
    """Read the exact indexed base mesh rather than position-matching DAE vertices."""
    chunks = read_chunks(blob)
    targets = [(version, data) for kind, version, data in chunks if kind == 0x2002]
    if len(targets) != 1 or targets[0][0] != 0x802:
        raise SkinFormatError("Expected one KCD2 0x802 morph chunk (usually LOD0)")
    if sum(kind == 0x1000 for kind, _, _ in chunks) != 1:
        raise SkinFormatError("Preview requires exactly one mesh")
    streams = {}
    for kind, version, data in chunks:
        if kind != 0x1016:
            continue
        if version != 0x800 or len(data) < STREAM.size:
            raise SkinFormatError("Unsupported mesh stream")
        _, key, count, width, _, _ = STREAM.unpack_from(data)
        if key not in (0, 5):
            continue
        if key in streams or STREAM.size + count * width != len(data):
            raise SkinFormatError("Ambiguous or truncated mesh stream")
        streams[key] = (count, width, data[STREAM.size:])
    try:
        n, width, points = streams[0]
        index_count, index_width, indices = streams[5]
        pos = {8: Struct("<3e2x"), 12: Struct("<3f")}[width]
        idx = {2: Struct("<3H"), 4: Struct("<3I")}[index_width]
    except KeyError as error:
        raise SkinFormatError("Unsupported position or triangle stream") from error
    if not n or not index_count or index_count % 3:
        raise SkinFormatError("Invalid triangle count")
    vertices = tuple(pos.iter_unpack(points))
    triangles = tuple(idx.iter_unpack(indices))
    if (any(not all(map(isfinite, vertex)) for vertex in vertices)
            or any(max(triangle) >= n for triangle in triangles)):
        raise SkinFormatError("Invalid vertex coordinates or triangle indices")
    morphs = read_morphs(targets[0][1], n)
    if not morphs:
        raise SkinFormatError("No clothing morphs in this asset")
    return vertices, triangles, morphs


def read_vertex_uvs(blob, vertex_count):
    """Read KCD2 float32 UV stream 2 in native render-vertex order."""
    matches = []
    for kind, version, data in read_chunks(blob):
        if kind != 0x1016 or len(data) < STREAM.size:
            continue
        _, key, count, width, _, _ = STREAM.unpack_from(data)
        if key == 2:
            if (version != 0x800 or count != vertex_count or width != 8
                    or len(data) != STREAM.size + count * width):
                raise SkinFormatError("Unsupported native UV stream")
            matches.append(tuple(Struct("<2f").iter_unpack(data[STREAM.size:])))
    if len(matches) != 1 or any(not all(map(isfinite, pair)) for pair in matches[0]):
        raise SkinFormatError("Expected one finite native UV stream")
    return matches[0]
