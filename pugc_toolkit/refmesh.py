"""Static mesh references. Coordinates remain in the declared source basis."""
from __future__ import annotations

import base64
import binascii
import json
import math
from pathlib import Path
import re
import stat
import struct
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET


class MeshFormatError(ValueError):
    """Invalid or intentionally unsupported static mesh reference."""


_IDENTITY = (
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)
_MAX_BYTES = 128 * 1024 * 1024
_MAX_ITEMS = 4_000_000
_MAX_DEPTH = 128
_MAX_POLYGON = 512


def _need(condition, message):
    if not condition:
        raise MeshFormatError(message)


def _numbers(values, n=None):
    result = tuple(float(x) for x in values)
    _need(n is None or len(result) == n, f"expected {n} numeric fields")
    _need(all(map(math.isfinite, result)), "non-finite number")
    return result


def _json_numbers(values, n):
    _need(isinstance(values, list) and all(type(x) in (int, float) for x in values),
          "expected JSON numbers")
    return _numbers(values, n)


def _file(path, cap=_MAX_BYTES):
    st = path.stat()
    _need(stat.S_ISREG(st.st_mode), f"not a regular file: {path.name}")
    _need(st.st_size <= cap, f"mesh resource exceeds byte limit: {path.name}")
    with path.open("rb") as f:
        data = f.read(cap + 1)
    _need(len(data) <= cap, f"mesh resource exceeds byte limit: {path.name}")
    return data


def _mul(a, b):
    result = tuple(tuple(sum(a[i][k] * b[k][j] for k in range(4))
                         for j in range(4)) for i in range(4))
    _need(all(math.isfinite(n) for row in result for n in row), "non-finite scene transform")
    return result


def _matrix(values):
    result = tuple(tuple(values[col * 4 + row] for col in range(4)) for row in range(4))
    _need(result[3] == (0.0, 0.0, 0.0, 1.0), "projective matrix is not supported")
    return result


def _det(m):
    a, b, c = (r[:3] for r in m[:3])
    return (a[0] * (b[1] * c[2] - b[2] * c[1]) -
            a[1] * (b[0] * c[2] - b[2] * c[0]) +
            a[2] * (b[0] * c[1] - b[1] * c[0]))


def _translation(x, y, z):
    return ((1, 0, 0, x), (0, 1, 0, y), (0, 0, 1, z), (0, 0, 0, 1))


def _scale(x, y, z):
    return ((x, 0, 0, 0), (0, y, 0, 0), (0, 0, z, 0), (0, 0, 0, 1))


def _rotation(x, y, z, w):
    return (
        (1 - 2 * (y*y + z*z), 2 * (x*y - z*w), 2 * (x*z + y*w), 0),
        (2 * (x*y + z*w), 1 - 2 * (x*x + z*z), 2 * (y*z - x*w), 0),
        (2 * (x*z - y*w), 2 * (y*z + x*w), 1 - 2 * (x*x + y*y), 0),
        (0, 0, 0, 1),
    )


def _triangulate(points, polygon):
    n = len(polygon)
    _need(3 <= n <= _MAX_POLYGON, f"expected a polygon of 3..{_MAX_POLYGON} corners")
    if n == 3:
        return [polygon]
    # Newell projection onto the dominant plane, ear clipping preserves winding.
    xyz = [points[i] for i in polygon]
    origin = xyz[0]
    xyz = [tuple(p[k] - origin[k] for k in range(3)) for p in xyz]
    normal = [sum((a[(k + 1) % 3] - b[(k + 1) % 3]) *
                  (a[(k + 2) % 3] + b[(k + 2) % 3])
                  for a, b in zip(xyz, xyz[1:] + xyz[:1])) for k in range(3)]
    drop = max(range(3), key=lambda k: abs(normal[k]))
    dims = ((drop + 1) % 3, (drop + 2) % 3)
    uv = [(p[dims[0]], p[dims[1]]) for p in xyz]
    span = max(abs(x) for a in uv for x in a)
    tol = span * span * 1e-12
    _need(math.isfinite(normal[drop]) and abs(normal[drop]) > tol,
          "degenerate polygon")
    sign = 1 if normal[drop] > 0 else -1

    def cross(a, b, c):
        x, y = uv[a]
        u, v = uv[b]
        s, t = uv[c]
        return sign * ((u - x) * (t - y) - (v - y) * (s - x))

    todo = list(range(n))
    faces = []
    while len(todo) > 3:
        for i, b in enumerate(todo):
            a, c = todo[i - 1], todo[(i + 1) % len(todo)]
            if cross(a, b, c) <= tol:
                continue
            if any(cross(a, b, d) >= -tol and cross(b, c, d) >= -tol and
                   cross(c, a, d) >= -tol for d in todo if d not in (a, b, c)):
                continue
            faces.append([polygon[a], polygon[b], polygon[c]])
            todo.pop(i)
            break
        else:
            raise MeshFormatError("could not triangulate polygon; export triangulated faces")
    _need(cross(*todo) > tol, "degenerate polygon; export triangulated faces")
    return faces + [[polygon[i] for i in todo]]


def _part(name, material, vertices, faces, matrix=_IDENTITY):
    remap, out_vertices, out_faces = {}, [], []
    determinant = _det(matrix)
    _need(math.isfinite(determinant), "non-finite scene determinant")
    mirror = determinant < 0
    for face in faces:
        _need(len(face) == 3 and all(0 <= v < len(vertices) for v in face),
              "face vertex index outside source positions")
        indices = []
        for v in face:
            if v not in remap:
                remap[v] = len(out_vertices)
                point = vertices[v]
                out_vertices.append(list(_numbers(
                    (sum(matrix[i][k] * point[k] for k in range(3)) + matrix[i][3]
                     for i in range(3)), 3)))
            indices.append(remap[v])
        if mirror:
            indices[1], indices[2] = indices[2], indices[1]
        out_faces.append(indices)
    return {"name": name, "material": material, "vertices": out_vertices, "faces": out_faces}


def _result(parts, units, axis, warnings=()):
    parts = [p for p in parts if p["faces"]]
    _need(parts, "no occupied triangle meshes found")
    _need(sum(len(p["faces"]) + len(p["vertices"]) for p in parts) <= _MAX_ITEMS,
          "mesh output exceeds geometry limit")
    return {"parts": parts, "units_cm": units, "up_axis": axis, "warnings": list(warnings)}


def _obj_lines(data):
    pending = ""
    for raw in data.decode("utf-8-sig").splitlines():
        line = raw.partition("#")[0].strip()
        if line.endswith("\\"):
            pending += line[:-1] + " "
        else:
            yield pending + line
            pending = ""
    _need(not pending, "unterminated OBJ line continuation")


def _obj(data, name, *, surfaces=False):
    vertices, groups = [], {}
    vt = []
    corners = {}
    colored_vertices = set()
    obj, group, material = name, "", ""
    ignored = set()
    normals = texcoords = face_count = 0

    def resolve_idx(value, length):
        value = int(value)
        index = value - 1 if value > 0 else value + length
        _need(value != 0 and 0 <= index < length, "OBJ index outside source array")
        return index

    for line in _obj_lines(data):
        fields = line.split()
        if not fields:
            continue
        op, fields = fields[0], fields[1:]
        if op == "v":
            v = _numbers(fields)
            _need(len(v) in (3, 4, 6, 7), "unsupported OBJ vertex record")
            # The optional fourth value is the weight for rational curves
            # and surfaces, not a scale on the XYZ of polygonal faces.
            if surfaces and len(v) in (6, 7):
                colored_vertices.add(len(vertices))
            vertices.append(v[:3])
        elif op == "vt":
            _need(1 <= len(fields) <= 3, "invalid OBJ texture coordinate")
            values = _numbers(fields)
            if surfaces:
                vt.append((values[0], values[1] if len(values) >= 2 else 0.0))
                _need(len(vt) <= _MAX_ITEMS, "OBJ exceeds UV limit")
            texcoords += 1
        elif op == "vn":
            _numbers(fields, 3)
            normals += 1
        elif op == "f":
            indices, uv_indices = [], []
            for field in fields:
                sub = field.split("/")
                _need(1 <= len(sub) <= 3 and bool(sub[0]), "invalid OBJ face index")
                indices.append(resolve_idx(sub[0], len(vertices)))
                tf = resolve_idx(sub[1], texcoords) if len(sub) >= 2 and sub[1] else -1
                if surfaces:
                    uv_indices.append(tf)
                if len(sub) == 3 and sub[2]:
                    resolve_idx(sub[2], normals)
            key = (obj, group, material)
            if surfaces:
                corners_ = _triangulate([vertices[i] for i in indices], list(range(len(indices))))
                triangles = [[indices[i] for i in t] for t in corners_]
                corners.setdefault(key, []).extend(tuple(uv_indices[i] for i in t) for t in corners_)
            else:
                triangles = _triangulate(vertices, indices)
            face_count += len(triangles)
            groups.setdefault(key, []).extend(triangles)
        elif op == "o":
            obj, group = " ".join(fields) or name, ""
        elif op == "g":
            group = " ".join(fields)
        elif op == "usemtl":
            material = " ".join(fields)
        elif op in {"s", "mg"}:
            continue
        elif op in {"mtllib", "l", "p"}:
            ignored.add(op)
        else:
            raise MeshFormatError(f"unsupported OBJ directive: {op}")
        _need(len(vertices) + face_count <= _MAX_ITEMS, "OBJ exceeds geometry limit")
    parts = [_part("/".join(filter(None, (obj, group))), m, vertices, faces)
             for (obj, group, m), faces in groups.items()]
    if surfaces:
        for part, key in zip(parts, groups):
            part["_obj_corners"] = corners[key]
            part["_obj_vertex_rgb_present"] = any(v in colored_vertices for t in groups[key] for v in t)
    warnings = [f"OBJ directive ignored: {op}" for op in sorted(ignored)]
    result = _result(parts, None, None, warnings)
    if surfaces:
        result["_obj_uvs"] = vt
    return result


def _stl_part(name, triangles):
    index, vertices, faces = {}, [], []
    for tri in triangles:
        face = []
        for point in tri:
            point = _numbers(point, 3)
            if point not in index:
                index[point] = len(vertices)
                vertices.append(list(point))
            face.append(index[point])
        faces.append(face)
        _need(len(vertices) + len(faces) <= _MAX_ITEMS, "STL exceeds geometry limit")
    return {"name": name, "material": "", "vertices": vertices, "faces": faces}


def _stl(data, name):
    warnings = []
    if len(data) >= 84:
        count, = struct.unpack_from("<I", data, 80)
        if len(data) == 84 + 50 * count:
            _need(count <= _MAX_ITEMS, "STL exceeds facet limit")
            def binary():
                has_attributes = False
                for f in struct.iter_unpack("<12fH", memoryview(data)[84:]):
                    _need(all(map(math.isfinite, f[:3])), "non-finite STL normal")
                    has_attributes |= f[12] != 0
                    yield f[3:6], f[6:9], f[9:12]
                if has_attributes:
                    warnings.append("STL facet attributes/color ignored")
            part = _stl_part(name, binary())
            return _result([part], None, None, warnings)
    lines = iter(line.split() for line in data.decode("ascii").splitlines() if line.strip())

    def fields(expected, count):
        got = next(lines, [])
        _need([s.lower() for s in got[:len(expected)]] == expected and len(got) == count,
              f"invalid ASCII STL; expected {' '.join(expected)}")
        return got[len(expected):]

    parts = []
    for start in lines:
        _need(start[0].lower() == "solid", "invalid ASCII STL or binary length mismatch")
        def ascii_triangles():
            for facet in lines:
                if facet[0].lower() == "endsolid":
                    return
                _need(len(facet) == 5 and [s.lower() for s in facet[:2]] == ["facet", "normal"],
                      "invalid ASCII STL facet")
                _numbers(facet[2:], 3)
                fields(["outer", "loop"], 2)
                tri = [fields(["vertex"], 4) for _ in range(3)]
                fields(["endloop"], 1)
                fields(["endfacet"], 1)
                yield tri
            raise MeshFormatError("missing ASCII STL endsolid")
        parts.append(_stl_part(" ".join(start[1:]) or name, ascii_triangles()))
    return _result(parts, None, None)


def _integer(val, label, minimum=0, maximum=None):
    _need(type(val) is int and val >= minimum and (maximum is None or val <= maximum),
          f"invalid integer: {label}")
    return val


def _at(values, n, label):
    _need(isinstance(values, list), f"invalid list: {label}")
    return values[_integer(n, label, maximum=len(values) - 1)]


def _named(value, fallback):
    return (value or fallback) if isinstance(value, str) else fallback


def _glb(data):
    _need(len(data) >= 20, "truncated GLB")
    magic, version, length = struct.unpack_from("<4sII", data)
    _need(magic == b"glTF" and version == 2 and length == len(data), "invalid GLB 2.0 header")
    offset, json_data, bin_data = 12, None, None
    while offset < length:
        _need(offset + 8 <= length, "truncated GLB chunk")
        size, kind = struct.unpack_from("<I4s", data, offset)
        start, end = offset + 8, offset + 8 + size
        _need(end <= length and size % 4 == 0, "invalid GLB chunk size")
        if offset == 12:
            _need(kind == b"JSON", "GLB first chunk must be JSON")
            json_data = data[start:end]
        elif kind == b"BIN\x00":
            _need(bin_data is None and offset == 20 + len(json_data),
                  "GLB BIN chunk must be unique and second")
            bin_data = memoryview(data)[start:end]
        elif kind == b"JSON":
            raise MeshFormatError("duplicate GLB JSON chunk")
        offset = end
    return json_data, bin_data


def _buffer_sidecar(root, uri, cap):
    # Geometry-only sidecars, restricted to relative .bin paths under the model
    # directory. Never follow a symlink, remote URI or drive-qualified path.
    _need(isinstance(uri, str) and not uri.startswith(("//", "\\", "/")),
          "external glTF geometry requires a relative .bin sidecar")
    split = urlsplit(uri)
    name = unquote(split.path, errors="strict")
    parts = name.split("/")
    _need(not (split.scheme or split.netloc or split.query or split.fragment)
          and "\\" not in name and ":" not in name
          and Path(name).suffix.lower() == ".bin"
          and all(part not in {"", ".", ".."} for part in parts),
          "external glTF geometry requires a relative .bin sidecar")
    candidate = root
    for part in parts:
        candidate /= part
        _need(not candidate.is_symlink(), "symlink glTF sidecar refused")
    return _file(candidate, cap)


class _GLTF:
    _types = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
    _uint = {5121, 5123, 5125}

    def __init__(self, doc, bin_data, directory, source_size, *, allowed_required=(), external_buffer=None):
        _need(isinstance(doc, dict) and doc.get("asset", {}).get("version") == "2.0"
              and doc["asset"].get("minVersion", "2.0") in ("2.0", "1.0"),
              "only glTF 2.0 is supported")
        required = doc.get("extensionsRequired", [])
        _need(isinstance(required, list) and all(isinstance(x, str) for x in required),
              "invalid glTF required extensions")
        unsupported = [x for x in required if x not in allowed_required]
        _need(not unsupported, f"required glTF extensions not supported: {unsupported}")
        self.external_buffer = external_buffer
        self.doc, self.bin, self.directory = doc, bin_data, directory
        self.cache, self.buffers = {}, {}
        self.sidecar_remaining = _MAX_BYTES - source_size
        self.value_budget = 3 * _MAX_ITEMS

    def buffer(self, index):
        buffer = _at(self.doc.get("buffers", []), index, "buffer")
        if index not in self.buffers:
            length = _integer(buffer["byteLength"], "buffer byteLength", 1, _MAX_BYTES)
            if "uri" not in buffer:
                _need(index == 0 and self.bin is not None, "missing GLB BIN chunk")
                raw = self.bin
                _need(length <= len(raw) <= length + 3 and not any(raw[length:]),
                      "GLB BIN length or padding does not match its declared buffer")
            else:
                uri = buffer["uri"]
                _need(isinstance(uri, str), "invalid glTF buffer URI")
                if uri.startswith("data:"):
                    prefix, _, encoded = uri.partition(",")
                    _need(prefix in {"data:application/octet-stream;base64",
                                     "data:application/gltf-buffer;base64"},
                          "unsupported data URI media type for glTF buffer")
                    raw = base64.b64decode(encoded, validate=True)
                else:
                    _need(length <= self.sidecar_remaining, "glTF sidecars exceed byte limit")
                    raw = (_buffer_sidecar(self.directory, uri, length)
                           if self.external_buffer is None else self.external_buffer(uri, length))
                    self.sidecar_remaining -= len(raw)
                _need(len(raw) == length, "glTF buffer byteLength mismatch")
            self.buffers[index] = memoryview(raw)[:length]
        return self.buffers[index]

    def read_view(self, view_index, offset, count, components, component, interleaved=False):
        view = _at(self.doc.get("bufferViews", []), view_index, "bufferView")
        raw = self.buffer(view["buffer"])
        start = _integer(view.get("byteOffset", 0), "bufferView byteOffset")
        length = _integer(view["byteLength"], "bufferView byteLength", 1)
        code = self._types[component]
        unpacker = struct.Struct("<" + code * components)
        elem = unpacker.size
        unit = elem // components
        stride = _integer(view.get("byteStride", elem), "bufferView byteStride", elem)
        if "byteStride" in view:
            _need(interleaved and 4 <= stride <= 252 and stride % 4 == 0,
                  "invalid glTF interleaved bufferView")
        _need(offset % unit == 0 and (start + offset) % unit == 0,
              "unaligned glTF accessor")
        _need(start + length <= len(raw) and offset + (count - 1) * stride + elem <= length,
              "glTF accessor exceeds its bufferView")
        start += offset
        if stride == elem:
            return list(unpacker.iter_unpack(raw[start:start + count * elem]))
        return [unpacker.unpack_from(raw, start + i * stride) for i in range(count)]

    def accessor(self, index, position):
        accessor = _at(self.doc.get("accessors", []), index, "accessor")
        component = _integer(accessor["componentType"], "componentType")
        if position:
            _need(accessor["type"] == "VEC3" and component == 5126
                  and not accessor.get("normalized", False),
                  "glTF POSITION must be float VEC3")
        else:
            _need(accessor["type"] == "SCALAR" and component in self._uint
                  and not accessor.get("normalized", False),
                  "glTF triangle indices require an unsigned SCALAR accessor")
        if index in self.cache:
            return self.cache[index]
        components = 3 if position else 1
        count = _integer(accessor["count"], "accessor count", 1, _MAX_ITEMS)
        offset = _integer(accessor.get("byteOffset", 0), "accessor byteOffset")
        self.value_budget -= count * components
        _need(self.value_budget >= 0, "glTF accessors exceed decoded geometry limit")
        if "bufferView" in accessor:
            values = self.read_view(accessor["bufferView"], offset, count, components,
                                    component, interleaved=position)
        else:
            _need(offset == 0, "glTF accessor byteOffset without bufferView")
            values = [(0,) * components] * count
        if "sparse" in accessor:
            sparse = accessor["sparse"]
            n = _integer(sparse["count"], "sparse count", 1, count)
            keys, vals = sparse["indices"], sparse["values"]
            sparse_component = _integer(keys["componentType"], "sparse index component type")
            _need(sparse_component in self._uint, "invalid glTF sparse index component type")
            offsets = self.read_view(keys["bufferView"],
                                     _integer(keys.get("byteOffset", 0), "sparse index offset"),
                                     n, 1, sparse_component)
            patches = self.read_view(vals["bufferView"],
                                     _integer(vals.get("byteOffset", 0), "sparse value offset"),
                                     n, components, component)
            previous = -1
            for (dest,), patch in zip(offsets, patches):
                _need(previous < dest < count, "invalid glTF sparse index ordering or bounds")
                values[dest], previous = patch, dest
        if position:
            _need(all(math.isfinite(v) for point in values for v in point), "non-finite glTF POSITION")
        else:
            values = [v[0] for v in values]
        self.cache[index] = values
        return values


def _gltf_transform(node):
    if "matrix" in node:
        _need(not any(k in node for k in ("translation", "rotation", "scale")),
              "glTF node cannot specify both matrix and TRS")
        return _matrix(_json_numbers(node["matrix"], 16))
    translate = _translation(*_json_numbers(node.get("translation", [0, 0, 0]), 3))
    scale = _scale(*_json_numbers(node.get("scale", [1, 1, 1]), 3))
    q = _json_numbers(node.get("rotation", [0, 0, 0, 1]), 4)
    norm = math.hypot(*q)
    _need(abs(norm - 1) < 1e-4, "glTF quaternion is not unit length")
    rotate = _rotation(*(a / norm for a in q))
    return _mul(_mul(translate, rotate), scale)


def _gltf_faces(indices, mode):
    if mode == 4:
        _need(len(indices) >= 3 and len(indices) % 3 == 0, "incomplete glTF triangles")
        return (indices[i:i + 3] for i in range(0, len(indices), 3))
    _need(len(indices) >= 3, "incomplete glTF triangle strip/fan")
    if mode == 5:
        # Triangle strip odd faces invert the vertex order.
        return ((indices[i + (i % 2)], indices[i + (1 - i % 2)], indices[i + 2])
                for i in range(len(indices) - 2))
    if mode == 6:
        return ((indices[0], indices[i], indices[i + 1]) for i in range(1, len(indices) - 1))
    raise MeshFormatError(f"unsupported glTF primitive mode: {mode}")


def _gltf(data, path, *, surfaces=False, external_buffer=None, allowed_required=()):
    json_data, bin_data = _glb(data) if path.suffix.lower() == ".glb" else (data, None)
    doc = json.loads(json_data.decode("utf-8-sig"))
    parser = _GLTF(doc, bin_data, path.parent.resolve(), len(data),
                   external_buffer=external_buffer, allowed_required=allowed_required)
    nodes, meshes, scenes = (doc.get(k, []) for k in ("nodes", "meshes", "scenes"))
    _need(all(isinstance(x, list) for x in (nodes, meshes, scenes)), "invalid glTF scene lists")
    warnings = []
    if scenes:
        roots = _at(scenes, doc.get("scene", 0), "scene").get("nodes", [])
        if "scene" not in doc:
            warnings.append("glTF has no default scene; using scene 0")
        elif len(scenes) > 1:
            warnings.append("Only the default glTF scene is imported")
    else:
        children = {child for n in nodes for child in n.get("children", [])}
        for child in children:
            _at(nodes, child, "child node")
        roots = [i for i in range(len(nodes)) if i not in children]
        warnings.append("glTF has no scenes; importing its root nodes")
    if doc.get("animations"):
        warnings.append("glTF animations ignored; imported the default static pose")
    if doc.get("extensionsUsed"):
        warnings.append("Optional glTF extensions ignored when core geometry is available")
    seen, parts = set(), []
    budget = _MAX_ITEMS

    def visit(i, parent, path, depth):
        nonlocal budget
        _need(depth < _MAX_DEPTH, "glTF node hierarchy too deep")
        node = _at(nodes, i, "scene node")
        _need(i not in seen, "glTF scene node graph is not a tree")
        seen.add(i)
        _need("skin" not in node and "weights" not in node and
              "EXT_mesh_gpu_instancing" not in node.get("extensions", {}),
              "skinned, morphed or GPU-instanced glTF nodes are not supported")
        world = _mul(parent, _gltf_transform(node))
        label = path + _named(node.get("name"), f"node_{i}")
        if "mesh" in node:
            mesh = _at(meshes, node["mesh"], "mesh")
            _need("weights" not in mesh, "glTF morph-weight mesh is not supported")
            for j, primitive in enumerate(mesh["primitives"]):
                _need("targets" not in primitive, "glTF morph targets are not supported")
                mode = _integer(primitive.get("mode", 4), "primitive mode", maximum=6)
                _need(mode in (4, 5, 6), f"unsupported non-triangle glTF primitive mode: {mode}")
                attrs = primitive.get("attributes", {})
                _need("POSITION" in attrs, "glTF primitive has no core POSITION data")
                vertices = parser.accessor(attrs["POSITION"], True)
                indices = parser.accessor(primitive["indices"], False) if "indices" in primitive else range(len(vertices))
                budget -= len(vertices) + (len(indices) // 3 if mode == 4 else len(indices) - 2)
                _need(budget >= 0, "glTF scene instances exceed decoded geometry limit")
                material, appearance = "", None
                if "material" in primitive:
                    m = primitive["material"]
                    source_mat = _at(doc.get("materials", []), m, "material")
                    material = _named(source_mat.get("name"), f"material_{m}")
                    pbr = source_mat.get("pbrMetallicRoughness", {})
                    rgba = _json_numbers(pbr.get("baseColorFactor", [1, 1, 1, 1]), 4)
                    _need(all(0 <= factor <= 1 for factor in rgba),
                          "glTF material baseColorFactor outside [0,1]")
                    texture = pbr.get("baseColorTexture")
                    if "baseColorTexture" in pbr:
                        _at(doc.get("textures", []), texture["index"], "base color texture")
                    appearance = {"material_name": material, "base_color_rgba": list(rgba),
                                  "base_color_space": "linear-srgb", "texture_present": texture is not None}
                mesh_name = _named(mesh.get("name"), f"mesh_{node['mesh']}")
                faces = _gltf_faces(indices, mode)
                if surfaces:
                    faces = list(faces)
                part = _part(f"{label}/{mesh_name}:{j}", material, vertices, faces, world)
                if surfaces:
                    part["_gltf_corners"] = (
                        [(a, c, b) for a, b, c in faces] if _det(world) < 0 else faces
                    )
                    part["_gltf_attrs"] = attrs
                    part["_gltf_material"] = primitive.get("material")
                if appearance is not None:
                    part["appearance"] = appearance
                parts.append(part)
        for child in node.get("children", []):
            visit(child, world, label + "/", depth + 1)

    _need(isinstance(roots, list), "invalid glTF scene roots")
    for root in roots:
        visit(root, _IDENTITY, "", 0)
    if not scenes:
        _need(len(seen) == len(nodes), "glTF scene graph contains unreachable cyclic nodes")
    result = _result(parts, 100.0, "Y", warnings)
    if surfaces:
        result["_gltf_parser"] = parser
    return result


def _collada(data):
    xml = data.decode("utf-8-sig")
    _need(re.search(r"<!\s*(DOCTYPE|ENTITY)", xml, re.I) is None,
          "COLLADA document types and entities are not supported")
    root = ET.fromstring(xml)
    prefix = "{http://www.collada.org/2005/11/COLLADASchema}"
    _need(root.tag == prefix + "COLLADA" and root.get("version") in ("1.4.0", "1.4.1"),
          "only COLLADA 1.4.x is supported")
    ids = {}
    for element in root.iter():
        if element.tag.startswith(prefix):
            element.tag = element.tag[len(prefix):]
            ref = element.get("id")
            if ref is not None:
                _need(ref not in ids, f"duplicate COLLADA id: {ref}")
                ids[ref] = element

    def local(uri, tag):
        _need(isinstance(uri, str) and uri.startswith("#") and uri.count("#") == 1,
              f"COLLADA {tag} reference must be local (#id)")
        element = ids.get(unquote(uri[1:], errors="strict"))
        _need(element is not None and element.tag == tag, f"invalid COLLADA {tag} reference: {uri}")
        return element

    def coordinates(asset, units=100., up="Y_UP"):
        if asset is None:
            return units, up
        unit = asset.find("unit")
        if unit is not None:
            units = _numbers([unit.get("meter", "1")])[0] * 100
        up = (asset.findtext("up_axis") or up).strip()
        _need(math.isfinite(units) and units > 0 and up in ("X_UP", "Y_UP", "Z_UP"),
              "invalid COLLADA unit or up axis")
        return units, up

    root_asset = root.find("asset")
    units, up = coordinates(root_asset)
    for asset in root.iter("asset"):
        if asset is not root_asset:
            _need(coordinates(asset, units, up) == (units, up),
                  "nested COLLADA unit/axis override is not supported")
    scene = root.find("./scene/instance_visual_scene")
    _need(scene is not None, "COLLADA has no active visual scene")
    visual = local(scene.get("url"), "visual_scene")
    warns = set()
    if root.find("library_animations") is not None:
        warns.add("COLLADA animations ignored; imported the default static pose")

    positions_cache, geometries = {}, {}
    budget = _MAX_ITEMS
    input_budget = 3 * _MAX_ITEMS

    def positions(vertices):
        nonlocal input_budget
        if vertices not in positions_cache:
            ref = vertices.find("./input[@semantic='POSITION']")
            _need(ref is not None, "COLLADA vertices have no POSITION input")
            source = local(ref.get("source"), "source")
            accessor = source.find("./technique_common/accessor")
            _need(accessor is not None, "COLLADA POSITION source has no accessor")
            array = local(accessor.get("source"), "float_array")
            _need(array in source, "COLLADA POSITION accessor must address its own source")
            size = int(array.get("count", "0"))
            input_budget -= size
            _need(size > 0 and input_budget >= 0, "COLLADA position array exceeds geometry limit")
            values = _numbers((array.text or "").split(), size)
            stride, start, count = (int(accessor.get(k, default))
                                    for k, default in (("stride", "1"), ("offset", "0"), ("count", "0")))
            params = [p.get("name") for p in accessor.findall("param")]
            _need(1 <= count <= _MAX_ITEMS and start >= 0 and stride >= len(params)
                  and all(k in params for k in ("X", "Y", "Z")),
                  "invalid COLLADA POSITION accessor")
            dims = [params.index(k) for k in ("X", "Y", "Z")]
            _need(start + (count - 1) * stride + max(dims) < size,
                  "COLLADA POSITION accessor exceeds its array")
            positions_cache[vertices] = [tuple(values[start + v * stride + d] for d in dims)
                                         for v in range(count)]
        return positions_cache[vertices]

    def geometry(element):
        nonlocal input_budget
        if element in geometries:
            return geometries[element]
        mesh = element.find("mesh")
        _need(mesh is not None, "COLLADA geometry is not polygonal mesh")
        fill = []
        for primitive in mesh:
            mode = primitive.tag
            if mode in {"source", "vertices", "extra"}:
                continue
            if mode in {"lines", "linestrips"}:
                warns.add(f"COLLADA non-face primitive ignored: {mode}")
                continue
            _need(mode in {"triangles", "polylist", "polygons", "trifans", "tristrips"},
                  f"unsupported COLLADA primitive: {mode}")
            _need(primitive.find("ph") is None, "COLLADA polygon holes are not supported")
            inputs = primitive.findall("input")
            offsets = [int(i.get("offset", "0")) for i in inputs]
            candidates = [i for i, elem in enumerate(inputs) if elem.get("semantic") == "VERTEX"]
            _need(len(candidates) == 1 and all(i >= 0 for i in offsets),
                  "invalid COLLADA primitive VERTEX input")
            vi = candidates[0]
            verts = positions(local(inputs[vi].get("source"), "vertices"))
            step, vertex_offset = max(offsets) + 1, offsets[vi]
            count = int(primitive.get("count", "0"))
            _need(0 <= count <= _MAX_ITEMS, "COLLADA primitive count exceeds limit")
            indices = []
            for p in primitive.findall("p"):
                tokens = (p.text or "").split()
                input_budget -= len(tokens)
                _need(input_budget >= 0 and len(tokens) % step == 0,
                      "COLLADA index count or tuple width invalid")
                row = [int(x) for x in tokens[vertex_offset::step]]
                _need(all(0 <= v < len(verts) for v in row), "COLLADA vertex index out of range")
                indices.append(row)
            faces = []
            if mode in {"triangles", "polylist"}:
                flat = sum(map(len, indices))
                sizes = ([3] * count if mode == "triangles" else
                         [int(v) for v in (primitive.findtext("vcount") or "").split()])
                _need(len(sizes) == count and all(3 <= n <= _MAX_POLYGON for n in sizes)
                      and sum(sizes) == flat, "COLLADA primitive count mismatch")
                row = [v for chunk in indices for v in chunk]
                start = 0
                for n in sizes:
                    faces.extend(_triangulate(verts, row[start:start + n]))
                    start += n
            else:
                _need(len(indices) == count, "COLLADA primitive count mismatch")
                for polygon in indices:
                    if mode == "polygons":
                        faces.extend(_triangulate(verts, polygon))
                    else:
                        faces.extend(_gltf_faces(polygon, 5 if mode == "tristrips" else 6))
            fill.append((verts, faces, primitive.get("material", "")))
        geometries[element] = fill
        return fill

    def local_transform(node):
        mat = _IDENTITY
        for child in node:
            kind = child.tag
            if kind not in {"matrix", "translate", "scale", "rotate", "lookat", "skew"}:
                continue
            values = _numbers((child.text or "").split(), {"matrix": 16, "translate": 3,
                                                           "scale": 3, "rotate": 4,
                                                           "lookat": 9, "skew": 7}[kind])
            if kind == "matrix":
                # COLLADA writes a column-vector matrix row by row.
                piece = tuple(values[i:i + 4] for i in range(0, 16, 4))
                _need(piece[3] == (0., 0., 0., 1.), "projective COLLADA matrix is not supported")
            elif kind == "translate":
                piece = _translation(*values)
            elif kind == "scale":
                piece = _scale(*values)
            elif kind == "rotate":
                norm = math.hypot(*values[:3])
                _need(norm > 0 and math.isfinite(norm), "invalid COLLADA rotation axis")
                angle = math.radians(values[3]) / 2
                piece = _rotation(*(a / norm * math.sin(angle) for a in values[:3]), math.cos(angle))
            else:
                raise MeshFormatError(f"unsupported COLLADA transform: {kind}")
            mat = _mul(mat, piece)
        return mat

    parts = []
    active = set()
    node_count = 0

    def visit(node, parent, path, depth):
        nonlocal budget, node_count
        node_count += 1
        _need(depth < _MAX_DEPTH and node not in active and node_count <= _MAX_ITEMS,
              "cyclic or oversized COLLADA node hierarchy")
        active.add(node)
        _need(node.find("instance_controller") is None,
              "COLLADA skin and morph controllers are not supported")
        world = _mul(parent, local_transform(node))
        label = path + (node.get("name") or node.get("id") or "node")
        for elem in node:
            if elem.tag == "node" or elem.tag == "instance_node":
                child = elem if elem.tag == "node" else local(elem.get("url"), "node")
                visit(child, world, label + "/", depth + 1)
            elif elem.tag == "instance_geometry":
                geo = local(elem.get("url"), "geometry")
                materials = {}
                for binding in elem.findall("./bind_material/technique_common/instance_material"):
                    target = local(binding.get("target"), "material")
                    symbol = binding.get("symbol")
                    _need(symbol and symbol not in materials, "duplicate or empty COLLADA material binding")
                    materials[symbol] = target.get("name") or target.get("id")
                for j, (verts, faces, symbol) in enumerate(geometry(geo)):
                    budget -= len(verts) + len(faces)
                    _need(budget >= 0, "COLLADA instances exceed decoded geometry limit")
                    name = f"{label}/{geo.get('name') or geo.get('id')}:{j}"
                    if symbol and symbol not in materials:
                        warns.add("Unbound COLLADA material symbols are kept as names")
                    parts.append(_part(name, materials.get(symbol, symbol), verts, faces, world))
        active.remove(node)

    for node in visual.findall("node"):
        visit(node, _IDENTITY, "", 0)
    return _result(parts, units, up[0], sorted(warns))


def read_mesh(path: Path) -> dict:
    """Read a static mesh as scene-world positions and zero-based triangles.

    Positions are not converted to game space; units_cm and up_axis describe
    the returned coordinate system. An empty material string means unassigned.
    Throws MeshFormatError rather than returning an incomplete reference.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    _need(suffix in {".obj", ".stl", ".gltf", ".glb", ".dae", ".fbx"},
          f"unsupported mesh reference extension: {suffix or '(none)'}")
    try:
        data = _file(path)
        if suffix == ".obj":
            return _obj(data, path.stem)
        if suffix == ".stl":
            return _stl(data, path.stem)
        if suffix in {".gltf", ".glb"}:
            return _gltf(data, path)
        if suffix == ".dae":
            return _collada(data)
        return _fbx(data)
    except MeshFormatError as exc:
        raise MeshFormatError(f"{path.name}: {exc}") from exc
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError,
            RecursionError, struct.error, ET.ParseError, binascii.Error) as exc:
        raise MeshFormatError(f"{path.name}: malformed or unreadable mesh: {exc}") from exc


_FBX_PACKAGE = (
    "pyfbx-ufbx @ git+https://github.com/Digon-SK/PyFBX.git"
    "@463cdccc7a1b7c201b0deac8f99aceeb3ef51982"
)


def _fbx(data):
    try:
        from importlib.metadata import version
        if version("pyfbx-ufbx") != "0.1.0":
            raise ImportError("unsupported pyfbx-ufbx version")
        import pyfbx
        if not all(hasattr(pyfbx, x) for x in ("loads", "LoadOptions", "AxisSystem", "LoadError")):
            raise ImportError("wrong pyfbx module")
    except ImportError as exc:
        raise MeshFormatError(
            f'FBX requires the optional adapter: python -m pip install "{_FBX_PACKAGE}"; '
            "or re-export to GLB"
        ) from exc
    try:
        scene = pyfbx.loads(data, options=pyfbx.LoadOptions(
            ignore_animation=True, ignore_embedded=True, evaluate_skinning=False,
            evaluate_caches=False, load_external_files=False, generate_missing_normals=False,
            strict=True, retain_dom=True, target_axes=pyfbx.AxisSystem.RIGHT_HANDED_Y_UP,
            target_unit_meters=1.0, node_depth_limit=_MAX_DEPTH, memory_limit_bytes=_MAX_BYTES,
        ))
    except pyfbx.LoadError as exc:
        raise MeshFormatError(f"FBX load failed: {exc}") from exc

    _need(scene.file_format == "fbx" and 7000 <= scene.file_version < 8000,
          "only FBX 7.x is supported")
    globals_ = next((c for c in scene.dom.children if c.name == "GlobalSettings"), None)
    props = next((c for c in globals_.children if c.name == "Properties70"), None) if globals_ else None
    axes = {}
    if props:
        for entry in props.children:
            values = entry.values
            if entry.name == "P" and len(values) >= 5 and values[0] in {
                "UpAxis", "FrontAxis", "CoordAxis", "UpAxisSign", "FrontAxisSign", "CoordAxisSign",
            }:
                axes[values[0]] = values[-1]
    up, front, right = (axes.get(a) for a in ("UpAxis", "FrontAxis", "CoordAxis"))
    _need({up, front, right} == {0, 1, 2} and
          all(axes.get(a) in {-1, 1} for a in ("UpAxisSign", "FrontAxisSign", "CoordAxisSign")),
          "FBX requires explicit valid coordinate axes; re-export to GLB")
    _need(math.isfinite(scene.unit_meters) and scene.unit_meters > 0,
          "invalid FBX file units")
    _need(not any(scene.elements_of_type(element) for element in
                  ("cache_deformer", "nurbs_surface", "nurbs_trim_surface", "procedural_geometry")),
          "FBX cache deformers and non-polygonal surfaces are not supported")

    warnings = ["FBX imported as static geometry; animation, visibility and textures are ignored"]
    if scene.warnings:
        warnings.append(f"FBX decoder reported {len(scene.warnings)} warnings")
    parts, budget = [], _MAX_ITEMS
    for node in scene.nodes:
        mesh = node.mesh
        if mesh is None:
            continue
        _need(not mesh.skin_deformers and not mesh.blend_deformers,
              "FBX skin and blend deformers are not supported")
        budget -= mesh.num_vertices + mesh.num_indices + mesh.num_triangles
        _need(budget >= 0, "FBX instances exceed decoded geometry limit")
        mat = tuple(_numbers(row, 4) for row in node.geometry_to_world)
        _need(len(mat) == 4 and mat[-1] == _IDENTITY[-1], "invalid FBX geometry transform")
        positions = mesh.vertices
        face_materials = mesh.face_material_indices
        materials = node.materials or mesh.materials
        groups = {}
        for i, face in enumerate(mesh.faces):
            _need(all(0 <= f < len(positions) for f in face), "invalid FBX polygon index")
            if len(face) < 3:
                if "FBX point/line faces ignored" not in warnings:
                    warnings.append("FBX point/line faces ignored")
                continue
            material = ""
            if materials:
                slot = face_materials[i] if face_materials is not None else 0
                _need(0 <= slot < len(materials), "invalid FBX face material index")
                material = materials[slot].name or f"material_{slot}"
            groups.setdefault(material, []).extend(_triangulate(positions, face))
        name = node.path or node.name or mesh.name or f"node_{node.element_id}"
        for m, faces in groups.items():
            parts.append(_part(name, m, positions, faces, mat))
    return _result(parts, 100.0, "Y", warnings)
