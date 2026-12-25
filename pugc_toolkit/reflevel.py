"""Read static geometry from explicitly supported editor maps and BSP variants."""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations
import math
from pathlib import Path
import re
import stat
import struct

_MAX_MAP_BYTES = 32 * 1024 * 1024
_MAX_BSP_BYTES = 160 * 1024 * 1024
_MAX_BRUSH_SIDES = 512
_SMALL_BRUSH_SIDES = 24
_MAX_COORD = 10_000_000
_MAX_TRIANGLES = 1_000_000
_MAX_PARTS = 100_000
_EPS = 1e-5
_TOKEN = re.compile(
    r'(?P<space>\s+|//[^\r\n]*|/\*[\s\S]*?\*/)|'
    r'(?P<quoted>"(?:\\["\\]|\\(?!["\\])|[^"\\\r\n])*")|'
    r'(?P<symbol>[{}()\[\]])|(?P<bare>[^\s"{}()\[\]]+)'
)
_FLOAT = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')


def is_vbsp(path: Path) -> bool:
    """Identify the bounded Source adapter without loading the whole BSP."""
    path = Path(path)
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("BSP source must be a regular file")
    with path.open("rb") as stream:
        return stream.read(4) == b"VBSP"


def read_level(path: Path, *, _raw: bytes | None = None, _surfaces: bool = False,
               model_files=None, packed_models=None, packed_roi=None) -> dict:
    """Read static editor/compiled geometry in original coordinates.

    Source 1 VBSP21 uses the nominal architectural 2.54 cm/HU convention.
    Other adapters declare no physical unit. Source model_files is an explicit
    label->local MDL header or model-local Z-up HU OBJ/STL mapping; no game
    installation or archive outside the given source BSP is searched. Named
    packed_models explicitly select original static render geometry in the BSP.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in {".map", ".vmf", ".bsp"}:
        raise ValueError("level format must be .map, .vmf or .bsp")
    if model_files is not None:
        from .refvbsp import validate_model_files
        model_files = validate_model_files(model_files)
        if model_files and suffix not in {".vmf", ".bsp"}:
            raise ValueError("explicit Source model files are only supported for VMF/VBSP21")
    if packed_models:
        from .refvbsp import validate_packed_model_names
        packed_models = validate_packed_model_names(packed_models)
        if suffix != ".bsp":
            raise ValueError("packed model selection is only supported for Source 1 VBSP21")
        if set(model_files or {}).intersection(packed_models):
            raise ValueError("cannot supply an explicit local file and select the same packed model")
    if packed_roi is not None and (packed_models or suffix != ".bsp"):
        raise ValueError("Packed ROI requires Source 1 VBSP21 and no explicit packed model labels.")
    limit = _MAX_BSP_BYTES if suffix == ".bsp" else _MAX_MAP_BYTES
    result = _Geometry(surfaces=_surfaces)
    level_evidence, units = None, None
    data = _raw
    if (suffix == ".bsp" and
            (data[:4] == b"VBSP" if data is not None else is_vbsp(path))):
        from .refvbsp import HU_CM, read_vbsp, stream_size
        if data is None:
            with path.open("rb") as stream:
                level_evidence = read_vbsp(stream, stream_size(stream), result, model_files, packed_models, packed_roi, map_stem=path.stem)
        else:
            from io import BytesIO
            level_evidence = read_vbsp(BytesIO(data), len(data), result, model_files, packed_models, packed_roi, map_stem=path.stem)
        units = HU_CM
    else:
        if packed_models or packed_roi is not None:
            raise ValueError("packed model selection is only supported for Source 1 VBSP21")
        if data is None:
            with path.open("rb") as stream:
                data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"{suffix} file exceeds the {limit // (1024 * 1024)} MiB limit")
        if suffix == ".bsp":
            if model_files:
                raise ValueError("explicit Source model files are only supported for VMF/VBSP21")
            _read_bsp(data, result)
        else:
            # Hammer and older MAP editors can emit Windows-1252 instead of UTF-8.
            try:
                source = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                source = data.decode("cp1252", errors="replace")
                result.warnings.append("Level text decoded as Windows-1252, not UTF-8.")
            if "\x00" in source:
                raise ValueError("unexpected NUL in text level")
            if suffix == ".map":
                _read_map(_Tokens(source), result)
            else:
                level_evidence = _read_vmf(_Tokens(source), result, model_files)
            if result.editor_counts:
                level_evidence = level_evidence or {"format": "editor_map", "counts": {}, "omissions": {}}
                level_evidence["counts"].update(result.editor_counts)
                level_evidence["editor_brush_evidence"] = {
                    "inactive_plane_examples": result.editor_examples,
                    "bounded_clip_work": result.brush_clip_work,
                }
                inactive = (result.editor_counts.get("duplicate_planes", 0)
                            + result.editor_counts.get("inactive_planes", 0))
                if inactive:
                    result.warnings.append(
                        f"Editor import found {inactive} duplicate or inactive authored brush planes; "
                        "they create no additional boundary surface. See level_evidence.editor_brush_evidence."
                    )
            result.warnings.append(
                "Editor solids are raw brush shells: overlapping and tool-material faces "
                "are kept; UVs and compiled visibility are not reconstructed."
            )
    if not result.parts:
        details = f" ({'; '.join(result.warnings)})" if result.warnings else ""
        raise ValueError(f"level contains no supported static faces{details}")
    answer = {"parts": result.parts, "units_cm": units, "up_axis": "Z", "warnings": result.warnings}
    if level_evidence is not None:
        answer["level_evidence"] = level_evidence
    return answer


class _Geometry:
    def __init__(self, *, surfaces=False):
        self.surfaces = surfaces
        self.parts: list[dict] = []
        self.warnings: list[str] = []
        self.triangles = 0
        self.vertex_count = 0
        self.brush_checks = 0
        self.brush_clip_work = 0
        self.editor_counts = Counter()
        self.editor_examples = []

    def add(self, name, material, vertices, faces, *, surface_data=None):
        if not faces:
            return
        self.triangles += len(faces)
        self.vertex_count += len(vertices)
        if self.triangles > _MAX_TRIANGLES or len(self.parts) >= _MAX_PARTS:
            raise ValueError("level exceeds output geometry limits")
        self.parts.append({
            "name": name, "material": material,
            "vertices": [list(v) for v in vertices], "faces": [list(f) for f in faces],
            **({"_level_surface": surface_data} if surface_data is not None else {}),
        })

    def brush(self, name, sides, *, face_handler=None):
        self.editor_counts["brushes_imported"] += 1
        self.editor_counts["authored_brush_planes"] += len(sides)
        self.editor_counts["maximum_brush_planes"] = max(
            self.editor_counts["maximum_brush_planes"], len(sides))
        try:
            polygons = None
            if len(sides) <= _SMALL_BRUSH_SIDES:
                self.brush_checks += math.comb(len(sides), 3)
                if self.brush_checks > 5_000_000:
                    raise ValueError("level exceeds the brush plane-intersection budget")
                try:
                    polygons = _brush_polygons(sides)
                except ValueError as exc:
                    if not any(k in str(exc) for k in ("empty or redundant", "closed convex", "duplicate brush plane")):
                        raise
            if polygons is None:
                from .refeditor import clip, MAX_WORK

                def charge(work):
                    self.brush_clip_work += work
                    if self.brush_clip_work > MAX_WORK:
                        raise ValueError("level exceeds the convex clipping work budget")

                polygons, duplicates, inactive = clip(sides, _MAX_COORD, charge)
                self.editor_counts["bounded_clipped_brushes"] += 1
                self.editor_counts["duplicate_planes"] += len(duplicates)
                self.editor_counts["inactive_planes"] += len(inactive)
                if duplicates or inactive:
                    self.editor_counts["brushes_with_inactive_planes"] += 1
                    if len(self.editor_examples) < 64:
                        self.editor_examples.append({"brush": name, "duplicate_count": len(duplicates),
                            "inactive_count": len(inactive), "duplicate_examples": duplicates[:16],
                            "inactive_examples": inactive[:16]})
            self.editor_counts["boundary_brush_faces"] += len(polygons)
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc
        groups = defaultdict(list)
        for ids, material in polygons:
            if face_handler is not None:
                material = face_handler(ids, material)
                if material is None:
                    continue
            groups[material].append(ids)
        for material, windings in groups.items():
            vertices, faces = _mesh(windings)
            self.add(f"{name}/{material}", material, vertices, faces)


class _Tokens:
    def __init__(self, text):
        self.text = text
        self.pos = 0
        self.start = 0
        self.kind = None
        self.value = None
        self._next()

    def _next(self):
        while self.pos < len(self.text):
            self.start = self.pos
            match = _TOKEN.match(self.text, self.pos)
            if match is None:
                self.fail("invalid token or unterminated quote")
            self.pos = match.end()
            self.kind = match.lastgroup
            if self.kind != "space":
                self.value = match.group()
                if self.kind == "quoted":
                    self.value = re.sub(r'\\(["\\])', r'\1', self.value[1:-1])
                return
        self.start = self.pos
        self.kind = self.value = None

    def fail(self, message):
        line = self.text.count("\n", 0, self.start) + 1
        raise ValueError(f"level syntax at line {line}: {message}")

    def is_symbol(self, value):
        return self.kind == "symbol" and self.value == value

    def symbol(self, value):
        if not self.is_symbol(value):
            self.fail(f"expected {value!r}")
        self._next()

    def string(self, *, quoted=False):
        if self.kind not in ({"quoted"} if quoted else {"quoted", "bare"}):
            self.fail("expected text")
        value = self.value
        self._next()
        return value

    def number(self, max_abs=_MAX_COORD):
        value = self.value
        if self.kind != "bare" or _FLOAT.fullmatch(value) is None:
            self.fail("expected a finite number")
        number = float(value)
        if not math.isfinite(number) or abs(number) > max_abs:
            self.fail("number outside supported range")
        self._next()
        return number

    def vec(self, start="(", end=")", size=3):
        self.symbol(start)
        vector = tuple(self.number() for _ in range(size))
        self.symbol(end)
        return vector


def _key(items, key):
    values = [v for k, v in items if k.casefold() == key and isinstance(v, str)]
    return values[-1] if values else ""


def _map_brush(src, omitted):
    src.symbol("{")
    if src.kind == "bare":
        kind = src.string()
        if kind not in {"patchDef2", "patchDef3", "brushDef", "brushDef2", "brushDef3"}:
            src.fail("unsupported MAP primitive")
        depth = 1
        while depth:
            if src.kind is None:
                src.fail("unterminated unsupported MAP primitive")
            depth += int(src.is_symbol("{")) - int(src.is_symbol("}"))
            if depth > 32:
                src.fail("nested MAP primitive is too deep")
            src._next()
        omitted[kind] += 1
        return None
    sides = []
    while not src.is_symbol("}"):
        points = tuple(src.vec() for _ in range(3))
        material = src.string()
        if not material:
            src.fail("empty material")
        if src.is_symbol("["):  # Valve 220 U and V projected texture axes
            src.vec("[", "]", 4)
            src.vec("[", "]", 4)
        else:
            src.number()
            src.number()
        for _ in range(3):  # rotation and two scale factors
            src.number()
        if src.kind == "bare":  # optional Quake II/III contents, flags, value
            for _ in range(3):
                value = src.number(2 ** 32 - 1)
                if not value.is_integer():
                    src.fail("expected integer face flags")
        sides.append((points, material))
        if len(sides) > _MAX_BRUSH_SIDES:
            src.fail("brush exceeds side limit")
    src.symbol("}")
    if not sides:
        src.fail("empty MAP brush")
    return sides


def _read_map(src, geometry):
    omitted = Counter()
    seen_world = False
    entity_no = 0
    while src.kind is not None:
        src.symbol("{")
        entity_no += 1
        attrs = []
        brushes = []
        while not src.is_symbol("}"):
            if src.is_symbol("{"):
                sides = _map_brush(src, omitted)
                if sides is not None:
                    brushes.append(sides)
            else:
                attrs.append((src.string(quoted=True), src.string(quoted=True)))
        src.symbol("}")
        classname = _key(attrs, "classname").casefold()
        if classname == "worldspawn":
            if seen_world:
                src.fail("multiple MAP worldspawn entities")
            seen_world = True
        if classname in {"worldspawn", "func_detail", "func_group"}:
            for number, brush in enumerate(brushes, 1):
                geometry.brush(f"{classname}:{entity_no}/brush:{number}", brush)
        else:
            omitted["non-world entity"] += 1
    if not seen_world:
        raise ValueError("MAP has no worldspawn entity")
    for kind, count in sorted(omitted.items()):
        geometry.warnings.append(f"MAP omitted {count} {kind} block(s).")


def _vmf_kv(src, depth=0):
    if depth > 32:
        src.fail("VMF nesting is too deep")
    result = []
    while src.kind is not None and not src.is_symbol("}"):
        key = src.string().casefold()
        if src.is_symbol("{"):
            src.symbol("{")
            children = _vmf_kv(src, depth + 1)
            src.symbol("}")
            result.append((key, children))
        else:
            result.append((key, src.string()))
    return result


def _vmf_brush(geometry, name, solid):
    from .refvmfdisp import render_grid
    sides, grids = [], {}
    stats = Counter()
    for key, side in solid:
        if key != "side" or not isinstance(side, list):
            continue
        material = _key(side, "material")
        if not material:
            raise ValueError(f"{name}: VMF side has no material")
        raw = _Tokens(_key(side, "plane"))
        planes = tuple(raw.vec() for _ in range(3))
        if raw.kind is not None:
            raw.fail("trailing data in VMF plane")
        blocks = [v for k, v in side if k == "dispinfo"]
        if blocks:
            if len(blocks) != 1 or not isinstance(blocks[0], list):
                raise ValueError(f"{name}: invalid or repeated VMF dispinfo")
            material = (material, len(sides) + 1)
            grids[material] = blocks[0]
        sides.append((planes, material))
        if len(sides) > _MAX_BRUSH_SIDES:
            raise ValueError(f"{name}: VMF brush exceeds side limit")

    processed = set()

    def face(winding, key):
        if key not in grids:
            return key
        processed.add(key)
        material, side_number = key
        try:
            output, reason = render_grid(winding, grids[key])
        except ValueError as exc:
            raise ValueError(f"{name}/side:{side_number}: {exc}") from exc
        if reason is not None:
            stats["base_only/" + reason] += 1
            return material
        vertices, triangles, moved = output
        geometry.add(f"{name}/side:{side_number}/displacement", material, vertices, triangles)
        stats["grids"] += 1
        stats["triangles"] += len(triangles)
        stats["moved_vertices"] += moved
        stats["nonflat_grids"] += int(moved > 0)
        return None

    geometry.brush(name, sides, face_handler=face if grids else None)
    stats["inactive"] += len(grids.keys()-processed)
    return stats


def _read_vmf(src, geometry, model_files=None):
    nodes = _vmf_kv(src)
    if src.kind is not None:
        src.fail("unexpected closing brace")
    world_count = 0
    omitted_count = hidden = 0
    displaced = Counter()
    for i, (key, block) in enumerate(nodes, 1):
        if not isinstance(block, list):
            continue
        if key == "hidden":
            hidden += 1
        if key == "entity" and _key(block, "classname").casefold() != "func_detail":
            omitted_count += 1
            continue
        if key not in {"world", "entity"}:
            continue
        if key == "world":
            world_count += 1
        for j, (child, solid) in enumerate(block, 1):
            if child == "hidden":
                hidden += 1
            if child == "solid" and isinstance(solid, list):
                displaced.update(_vmf_brush(geometry, f"{key}:{i}/solid:{j}", solid))
    if world_count != 1:
        raise ValueError("VMF must contain one world block")
    if omitted_count or hidden:
        geometry.warnings.append(
            f"VMF omitted brush geometry from {omitted_count} non-world entity block(s) and omitted "
            f"{hidden} hidden block(s)."
        )
    base_only = {key.removeprefix("base_only/"): count for key,count in displaced.items() if key.startswith("base_only/")}
    if base_only:
        geometry.warnings.append(f"VMF kept flat base planes for {sum(base_only.values())} unsupported displacement(s), not the relief: {base_only}.")
    if displaced["grids"]:
        geometry.warnings.append("VMF LOD0 measured displacement grids are included. Collision tags, rendering of blend alpha, LOD stitching and compiled BSP visibility are not reconstructed.")
    from .refvbsp import _entity_props, bind_models
    props, prop_omissions = _entity_props([block for key, block in nodes if key == "entity" and isinstance(block, list)])
    stats = bind_models(geometry, props, model_files)
    if props:
        geometry.warnings.append(
            f"VMF recorded {len(props)} prop_static transform(s); without explicit model evidence, a transform is not geometry."
        )
    omissions = {key: value for key, value in {
        "non_world_entity_blocks_not_imported_as_brushes": omitted_count,
        "hidden_blocks": hidden, "flat_displacement_base_planes": sum(base_only.values()),
        "displacements_on_inactive_brush_faces": displaced["inactive"],
        **prop_omissions,
    }.items() if value}
    return {
        "format": "source1_vmf", "static_props": props,
        "nominal_units": "Hammer source coordinates; caller must supply measured units",
        "counts": {"static_prop_placements": len(props), "static_prop_geometry": stats,
                   "displacement_render_grids": displaced["grids"], "displacement_render_triangles": displaced["triangles"],
                   "displacement_nonflat_grids": displaced["nonflat_grids"], "displacement_moved_vertices": displaced["moved_vertices"]},
        "omissions": omissions,
    }


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    x, y, z = a
    u, v, w = b
    return (y * w - z * v, z * u - x * w, x * v - y * u)


def _brush_polygons(sides):
    if len(sides) < 4:
        raise ValueError("a closed convex brush needs at least four sides")
    planes = []
    for (a, b, c), material in sides:
        raw = _cross(_sub(c, a), _sub(b, a))
        size = math.hypot(*raw)
        if size <= _EPS:
            raise ValueError("collinear brush plane points")
        normal = tuple(v / size for v in raw)
        distance = _dot(a, normal)
        if any(
            abs(d - distance) <= _EPS and math.dist(n, normal) <= 1e-8
            for n, d, _ in planes
        ):
            raise ValueError("duplicate brush plane")
        planes.append((normal, distance, material))

    corners = []
    for (a, da, _), (b, db, _), (c, dc, _) in combinations(planes, 3):
        bc, ca, ab = _cross(b, c), _cross(c, a), _cross(a, b)
        det = _dot(a, bc)
        if abs(det) <= 1e-10:
            continue
        p = tuple((da * x + db * y + dc * z) / det for x, y, z in zip(bc, ca, ab))
        if any(_dot(n, p) > d + _EPS for n, d, _ in planes):
            continue
        if any(not math.isfinite(x) or abs(x) > _MAX_COORD for x in p):
            raise ValueError("brush vertex outside supported coordinate range")
        if not any(math.dist(p, q) <= _EPS for q in corners):
            corners.append(p)

    polygons = []
    edges = Counter()
    for normal, distance, material in planes:
        points = [p for p in corners if abs(_dot(normal, p) - distance) <= _EPS]
        if len(points) < 3:
            raise ValueError("empty or redundant brush face")
        center = tuple(sum(row) / len(points) for row in zip(*points))
        axis = min(range(3), key=lambda i: abs(normal[i]))
        u = _cross(tuple(float(i == axis) for i in range(3)), normal)
        v = _cross(normal, u)
        points.sort(key=lambda p: math.atan2(_dot(_sub(p, center), v), _dot(_sub(p, center), u)))
        edges.update(zip(points, points[1:] + points[:1]))
        polygons.append((points, material))
    if any(count != 1 or edges[(b, a)] != 1 for (a, b), count in edges.items()):
        raise ValueError("brush planes do not form a closed convex solid")
    return polygons


def _mesh(windings):
    indices = {}
    triangles = []
    for ring in windings:
        origin = ring[0]
        for a, b in zip(ring[1:], ring[2:]):
            if math.hypot(*_cross(_sub(a, origin), _sub(b, origin))) <= 1e-10:
                continue  # legal T-junction / collinear extra vertex
            triangles.append(tuple(indices.setdefault(p, len(indices)) for p in (origin, a, b)))
    return list(indices), triangles


class _Bsp:
    def __init__(self, data, begin, count):
        header = begin + 8 * count
        if len(data) < header:
            raise ValueError("truncated BSP header")
        self.data = memoryview(data)
        self.lumps = []
        occupied = []
        for number in range(count):
            offset, length = struct.unpack_from("<ii", data, begin + 8 * number)
            if offset < 0 or length < 0 or (length and offset < header) or offset + length > len(data):
                raise ValueError(f"BSP lump {number} is out of bounds")
            if length:
                occupied.append((offset, offset + length))
            self.lumps.append(self.data[offset:offset + length])
        occupied.sort()
        if any(hi > next_lo for (_, hi), (next_lo, _) in zip(occupied, occupied[1:])):
            raise ValueError("overlapping BSP lumps")

    def records(self, number, fmt):
        return _Records(self.lumps[number], fmt, number)


class _Records:
    def __init__(self, data, fmt, lump):
        self.data = data
        self.record = struct.Struct(fmt)
        self.lump = lump
        self.count, remainder = divmod(len(data), self.record.size)
        if remainder:
            raise ValueError(f"BSP lump {lump} has a partial record")

    def interval(self, start, count):
        if start < 0 or count < 0 or start + count > self.count:
            raise ValueError(f"BSP record range outside lump {self.lump}")
        return range(start, start + count)

    def at(self, index):
        self.interval(index, 1)
        return self.record.unpack_from(self.data, index * self.record.size)


def _read_bsp(data, geometry):
    if len(data) < 4:
        raise ValueError("truncated BSP magic/version")
    if data[:4] == b"\x1d\x00\x00\x00":
        _quake29(_Bsp(data, 4, 15), geometry)
    elif data[:4] == b"IBSP" and len(data) >= 8 and struct.unpack_from("<i", data, 4)[0] == 46:
        _idtech3(_Bsp(data, 8, 17), geometry)
    else:
        raise ValueError("unsupported BSP magic/version (supported: Quake 29, IBSP 46 and Source 1 VBSP 21)")
    geometry.warnings.append(
        "Compiled BSP import is world draw geometry only: submodels, entities, collision "
        "brushes, embedded/external textures, shaders and lighting are not reconstructed."
    )


def _label(raw, fallback):
    label = raw.partition(b"\x00")[0].decode("utf-8", errors="replace")
    return label or fallback


def _position(point):
    if any(not math.isfinite(v) or abs(v) > _MAX_COORD for v in point):
        raise ValueError("BSP geometry contains an invalid coordinate")
    return point


def _quake_miptex(data, *, dimensions=False):
    if len(data) < 4:
        raise ValueError("truncated BSP29 miptex table")
    count, = struct.unpack_from("<i", data)
    if count < 0 or count > (len(data) - 4) // 4:
        raise ValueError("BSP29 miptex count outside lump")
    end = 4 + count * 4
    materials = []
    for i in range(count):
        offset, = struct.unpack_from("<i", data, 4 + i * 4)
        if offset == -1:
            label = f"miptex:{i}"
            materials.append((label, None) if dimensions else label)
        elif offset < end or offset + 40 > len(data):
            raise ValueError("BSP29 miptex header outside lump")
        else:
            label = _label(bytes(data[offset:offset+16]), f"miptex:{i}")
            # Header dimensions suffice for the authored UV projection. Never
            # open the palette, unpack texels or interpret mip offsets here.
            if dimensions:
                dims = struct.unpack_from("<2I", data, offset + 16)
                materials.append((label, dims if all(dims) else None))
            else:
                materials.append(label)
    return materials


def _quake29(bsp, geometry):
    planes = bsp.records(1, "<4fi")
    materials = _quake_miptex(bsp.lumps[2], dimensions=geometry.surfaces)
    vertices = bsp.records(3, "<3f")
    texinfos = bsp.records(6, "<8fii")
    faces = bsp.records(7, "<Hhihh4Bi")
    edges = bsp.records(12, "<HH")
    surfedges = bsp.records(13, "<i")
    models = bsp.records(14, "<9f7i")
    first_face, count = models.at(0)[-2:]
    if count > _MAX_PARTS:
        raise ValueError("BSP29 world face count exceeds the limit")
    for index in faces.interval(first_face, count):
        plane, side, start, nedge, texinfo, *_ = faces.at(index)
        if side not in (0, 1) or nedge < 3:
            raise ValueError(f"BSP29 face {index} has invalid side/edge count")
        texture_info = texinfos.at(texinfo)
        miptex, texture_flags = texture_info[8:10]
        if not 0 <= miptex < len(materials):
            raise ValueError(f"BSP29 face {index} refers to an unknown miptex")
        if geometry.surfaces:
            material, dims = materials[miptex]
        else:
            material = materials[miptex]
        linked = []
        for i in surfedges.interval(start, nedge):
            edge, = surfedges.at(i)
            a, b = edges.at(abs(edge))
            linked.append((a, b) if edge >= 0 else (b, a))
        if any(b != c for (_, b), (c, _) in zip(linked, linked[1:] + linked[:1])):
            raise ValueError(f"BSP29 face {index} has disconnected surfedges")
        ring = [_position(vertices.at(a)) for a, _ in linked]
        normal = _position(planes.at(plane)[:3])
        if side:
            normal = tuple(-v for v in normal)
        winding_normal = (0.0, 0.0, 0.0)
        for a, b in zip(ring[1:], ring[2:]):
            n = _cross(_sub(a, ring[0]), _sub(b, ring[0]))
            winding_normal = tuple(x + y for x, y in zip(winding_normal, n))
        if _dot(winding_normal, normal) < 0:
            ring.reverse()
        points, triangles = _mesh([ring])
        if not triangles:
            raise ValueError(f"BSP29 face {index} has no area")
        surface = None
        if geometry.surfaces:
            uvs = None
            if dims is not None and all(math.isfinite(x) for x in texture_info[:8]):
                s_axis, t_axis = texture_info[:4], texture_info[4:8]
                uvs = [((_dot(p, s_axis[:3]) + s_axis[3]) / dims[0],
                        (_dot(p, t_axis[:3]) + t_axis[3]) / dims[1]) for p in points]
            surface = {"mode": "quake29", "index": miptex, "uv": uvs, "texture_flags": texture_flags,
                       "texinfo_index": texinfo, "texture_dimensions": dims}
        geometry.add(f"world/face:{index}", material, points, triangles, surface_data=surface)


def _idtech3(bsp, geometry):
    shaders = bsp.records(1, "<64sii")
    models = bsp.records(7, "<6f4i")
    vertices = bsp.records(10, "<10f4B")
    draw_indexes = bsp.records(11, "<i")
    surfaces = bsp.records(13, "<12i12f2i")
    first, count = models.at(0)[6:8]
    if count > _MAX_PARTS:
        raise ValueError("IBSP 46 world surface count exceeds the limit")
    skipped = Counter()
    for i in surfaces.interval(first, count):
        shader, _fog, kind, vbase, nv, ibase, ni = surfaces.at(i)[:7]
        if kind not in {1, 3}:  # planar and indexed triangle-soup draw surfaces
            skipped[kind] += 1
            continue
        shader_name, surface_flags, contents_flags = shaders.at(shader)
        material = _label(shader_name, f"shader:{shader}")
        if nv < 3 or ni < 3 or ni % 3:
            raise ValueError(f"IBSP 46 surface {i} has an invalid triangle count")
        if geometry.triangles + ni // 3 > _MAX_TRIANGLES or nv > 1_000_000:
            raise ValueError("IBSP 46 exceeds output geometry limits")
        vertex_range = vertices.interval(vbase, nv)
        index_range = draw_indexes.interval(ibase, ni)
        surface = None
        if geometry.surfaces:
            points, uvs = [], []
            for j in vertex_range:
                v = vertices.at(j)
                points.append(_position(v[:3]))
                # st[2] is base image UV. lightmap[2] is distinct and not substituted.
                uvs.append(v[3:5])
            surface = {"mode": "ibsp46", "index": shader, "uv": uvs, "kind": kind,
                       "surface_flags": surface_flags, "contents_flags": contents_flags}
        else:
            points = [_position(vertices.at(j)[:3]) for j in vertex_range]
        indices = [draw_indexes.at(j)[0] for j in index_range]
        if any(j < 0 or j >= nv for j in indices):
            raise ValueError(f"IBSP 46 surface {i} has an out-of-range local index")
        triangles = [indices[j:j+3] for j in range(0, ni, 3)]
        geometry.add(f"world/surface:{i}", material, points, triangles, surface_data=surface)
    for kind, number in sorted(skipped.items()):
        label = {2: "patch", 4: "flare"}.get(kind, f"unknown type {kind}")
        geometry.warnings.append(f"IBSP 46 omitted {number} {label} draw surface(s).")

