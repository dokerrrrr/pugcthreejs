"""Static Source 1 VBSP21 reference reader. Do not execute or resolve game content."""
from __future__ import annotations

from collections import Counter
import hashlib
import itertools
import lzma
import math
import os
from pathlib import Path
import stat
import struct
import zipfile
import zlib

from .reflevel import _Records, _Tokens, _cross, _dot, _position, _sub, _vmf_kv

HU_CM = 2.54  # Nominal Source world/architectural inch; caller may calibrate a scene.
_HEADER = 1036
_LUMP_CAP = 32 << 20
_READ_CAP = 96 << 20
_DECODE_CAP = 96 << 20
_PAK_DIR_CAP = 8 << 20
_MODEL_CAP = 8 << 20
_PROPS_CAP = 50_000
_MDL_HEADER = 152
_ZIP_MODEL_CODECS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
_SOURCE_CONTROL = 0x0002 | 0x0004 | 0x0040 | 0x0080 | 0x0100 | 0x0200 | 0x8000
# Deliberately exclude movable/conditional entities; parented brush models are
# omitted even if their entity class is otherwise accepted.
_STATIC_BRUSH = {"func_detail", "func_brush", "func_illusionary", "func_wall"}


def _fail(message):
    raise ValueError("VBSP21: " + message)


def _lzma(data, declared_size):
    if data[:4] != b"LZMA":
        if declared_size:
            _fail("compressed lump is missing the Valve LZMA header")
        return data
    if len(data) < 17:
        _fail("truncated Valve LZMA header")
    size, packed, props, dictionary = struct.unpack_from("<IIBI", data, 4)
    if (not 0 < size <= _LUMP_CAP or declared_size not in (0, size)
            or packed != len(data) - 17 or not 4096 <= dictionary <= _LUMP_CAP):
        _fail("Valve LZMA size/dictionary outside limits or mismatched")
    lc, rem = props % 9, props // 9
    lp, pb = rem % 5, rem // 5
    if pb > 4 or lc + lp > 4:
        _fail("invalid Valve LZMA properties")
    try:
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=[
            dict(id=lzma.FILTER_LZMA1, dict_size=dictionary, lc=lc, lp=lp, pb=pb),
        ])
        decoded = decoder.decompress(data[17:], max_length=size + 1)
    except (lzma.LZMAError, ValueError) as exc:
        raise ValueError("VBSP21: invalid Valve LZMA data") from exc
    # Valve streams can finish without an end marker. Reject size overruns and
    # trailing data when the decoder can attest the end of the stream.
    if len(decoded) != size or decoder.unused_data:
        _fail("Valve LZMA output length mismatch")
    return decoded


class _Bsp:
    def __init__(self, stream, size, *, read_cap=_READ_CAP):
        self.read_cap = read_cap
        self.stream, self.size = stream, size
        self.touched = self.expanded = 0
        self.requested = set()
        if size < 8:
            _fail("truncated BSP magic/version")
        magic, ver = struct.unpack("<4sI", self.at(0, 8))
        if magic != b"VBSP" or ver != 21:
            raise ValueError(f"unsupported BSP magic/version ({magic!r}, {ver}); only Source 1 VBSP21 is supported")
        if size < _HEADER:
            _fail("truncated Source BSP header")
        header = self.at(0, _HEADER)
        self.lumps = list(struct.iter_unpack("<4I", header[8:1032]))
        self.revision, = struct.unpack_from("<i", header, 1032)
        ranges = []
        for i, (offset, length, _version, _uncompressed) in enumerate(self.lumps):
            if length:
                if offset < _HEADER or offset + length > self.size:
                    _fail(f"lump {i} is out of bounds")
                ranges.append((offset, offset + length, i))
        ranges.sort()
        if any(a[1] > b[0] for a, b in zip(ranges, ranges[1:])):
            _fail("overlapping lumps")

    def at(self, offset, length):
        if not (0 <= length <= _LUMP_CAP and 0 <= offset <= self.size - length):
            _fail("invalid or oversized byte range")
        if self.touched + length > self.read_cap:
            _fail("selected range read budget exceeded")
        self.stream.seek(offset)
        data = self.stream.read(length)
        self.touched += len(data)
        if len(data) != length:
            _fail("short file read")
        return data

    def lump(self, i):
        offset, length, _version, uncompressed = self.lumps[i]
        if not length:
            return b""
        self.requested.add(i)
        return self.decoded(self.at(offset, length), uncompressed)

    def decoded(self, data, declared=0):
        expected = (struct.unpack_from("<I", data, 4)[0]
                    if len(data) >= 17 and data[:4] == b"LZMA" else len(data))
        if self.expanded + expected > _DECODE_CAP:
            _fail("decoded lump budget exceeded")
        data = _lzma(data, declared)
        self.expanded += len(data)
        return data

    def records(self, i, fmt):
        return _Records(self.lump(i), fmt, i)


class _Subfile:
    """A seekable, read-only view confined to the embedded pakfile lump."""
    def __init__(self, bsp, start, size):
        self.bsp, self.start, self.size = bsp, start, size
        self.pos = 0

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        base = (0, self.pos, self.size)[whence]
        if base + offset < 0:
            raise OSError("seek outside embedded BSP pakfile")
        self.pos = base + offset
        return self.pos

    def seekable(self):
        return True

    def read(self, count=-1):
        remain = max(0, self.size - self.pos)
        count = remain if count < 0 else min(remain, count)
        if not count:
            return b""
        raw = self.bsp.at(self.start + self.pos, count)
        self.pos += count
        return raw


def _model_key(name):
    # Only a label; never use a BSP path as a local filesystem path.
    return name.replace("\\", "/").casefold()


def _pak_index(bsp):
    offset, length, _, enc = bsp.lumps[40]
    if not length:
        return None, {}, "not_present"
    bsp.requested.add(40)
    if enc:
        return None, {}, "compressed_whole_pakfile_not_supported"
    try:
        n = min(length, 65557)
        tail = bsp.at(offset + length - n, n)
        end = tail.rfind(b"PK\x05\x06")
        if end < 0 or len(tail) - end < 22:
            return None, {}, "invalid_pak_directory"
        _, disk, dir_disk, entries_disk, entries, dir_size, dir_start, comment = struct.unpack_from("<4s4H2IH", tail, end)
        if (disk or dir_disk or entries_disk != entries or entries > 30_000
                or dir_size > _PAK_DIR_CAP or dir_start + dir_size != length - n + end
                or end + 22 + comment != len(tail)):
            return None, {}, "unsupported_or_over_budget_pak_directory"
        archive = zipfile.ZipFile(_Subfile(bsp, offset, length))
        index = {}
        duplicates = set()
        for entry in archive.infolist():
            name = _model_key(entry.filename)
            # Logical asset keys only. Never extract or resolve member names as OS paths.
            if ((name.startswith("models/") and name.endswith((".mdl", ".vvd", ".vtx", ".phy")))
                    or (name.startswith("materials/") and name.endswith((".vmt", ".vtf")))
                    or (name.startswith("maps/") and name.endswith(".nav"))):
                if (len(name) > 512 or any(p in ("", ".", "..") for p in name.split("/"))
                        or any(ord(c) < 32 or c == ":" for c in name)):
                    continue
                if name in index:
                    duplicates.add(name)
                index[name] = entry
        return archive, {name: entry for name, entry in index.items() if name not in duplicates}, "indexed"
    except (ValueError, EOFError, OSError, UnicodeError, zipfile.BadZipFile, struct.error):
        return None, {}, "invalid_pak_directory"


def _embedded_nav(archive, packing, stem, bsp):
    """Identity evidence from exactly the map-named member; no NAV data exported."""
    if not stem or "/" in stem or "\\" in stem:
        return None
    name = f"maps/{stem.casefold()}.nav"
    entry = packing.get(name)
    if entry is None:
        return None  # absent or ambiguous (case-insensitive duplicate)
    result = {"member": name}
    if (entry.compress_type not in _ZIP_MODEL_CODECS or entry.flag_bits & 1
            or not 0 < entry.file_size <= 16 << 20 or entry.compress_size > 16 << 20
            or entry.compress_size + 131072 > bsp.read_cap - bsp.touched):
        return dict(result, status="unsupported_or_over_budget")
    try:
        h = hashlib.sha256()
        total = 0
        with archive.open(entry) as stream:
            while chunk := stream.read(65536):
                total += len(chunk)
                if total > entry.file_size:
                    raise ValueError("NAV member size mismatch")
                h.update(chunk)
        if total == entry.file_size:  # end of ZIP stream also checks CRC
            return dict(result, status="verified_member_bytes", bytes=total, sha256=h.hexdigest())
    except _STREAM_ERRORS:
        pass
    return dict(result, status="unreadable_member")


def _mdl_bounds(raw, length, provenance):
    if len(raw) != _MDL_HEADER:
        raise ValueError("truncated MDL studio header")
    magic, version, _checksum = struct.unpack_from("<4sii", raw)
    if (magic != b"IDST" or version not in {44, 45, 46, 47, 48, 49}
            or struct.unpack_from("<i", raw, 76)[0] != length):
        raise ValueError("unsupported or mismatched Source MDL header")
    for offset, kind in ((128, "mdl_view_clipping_bounds"), (104, "mdl_ideal_movement_hull_bounds")):
        lo = _position(struct.unpack_from("<3f", raw, offset))
        hi = _position(struct.unpack_from("<3f", raw, offset + 12))
        if all(a <= b for a, b in zip(lo, hi)) and any(a < b for a, b in zip(lo, hi)):
            return {"kind": kind, "provenance": provenance, "local_bounds": [lo, hi],
                    "mdl_version": version, "header_sha256": hashlib.sha256(raw).hexdigest()}
    raise ValueError("no usable bounds declared in MDL studio header")


def _explicit_model(file):
    from . import refmesh
    file = Path(file)
    info = file.stat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MODEL_CAP:
        raise ValueError("model must be a regular local file up to 8 MiB")
    if file.suffix.lower() == ".mdl":
        with file.open("rb") as stream:
            return _mdl_bounds(stream.read(_MDL_HEADER), info.st_size, "explicit_local_mdl_header"), None
    if file.suffix.lower() not in {".obj", ".stl"}:
        raise ValueError("explicit model must be an MDL header source or a model-local HU OBJ/STL")
    raw = refmesh._file(file, _MODEL_CAP)
    data = refmesh._obj(raw, file.stem) if file.suffix.lower() == ".obj" else refmesh._stl(raw, file.stem)
    parts = []
    for part in data["parts"]:
        vertices = part["vertices"]
        faces = []
        for face in part["faces"]:
            a, b, c = (vertices[i] for i in face)
            if any(_cross(_sub(b, a), _sub(c, a))):
                faces.append(face)
        if faces:
            parts.append(dict(part, faces=faces))
    bounds = _bounds(_position(part["vertices"][i]) for part in parts
                     for face in part["faces"] for i in face)
    return {"kind": "provided_mesh_vertex_bounds", "provenance": "explicit_local_model_mesh",
            "local_bounds": bounds, "mesh_sha256": hashlib.sha256(raw).hexdigest()}, parts


def validate_model_files(model_files):
    if model_files is None:
        return {}
    from collections.abc import Mapping
    if not isinstance(model_files, Mapping) or len(model_files) > 1024:
        raise ValueError("model_files must map up to 1024 Source model labels to explicit local paths")
    result = {}
    for name, file in model_files.items():
        if not isinstance(name, str) or not name.strip() or len(name) > 256:
            raise ValueError("invalid Source model label in model_files")
        key = _model_key(name)
        if key in result:
            raise ValueError("duplicate normalized Source model label in model_files")
        result[key] = Path(file)
    return result


def validate_packed_model_names(names):
    if names is None:
        return {}
    if isinstance(names, (str, bytes)):
        raise ValueError("packed models require an explicit list of Source model labels")
    out = {}
    for name in itertools.islice(names, 13):
        if not isinstance(name, str) or not 1 <= len(name) <= 256:
            raise ValueError("invalid exact packed model label")
        key = _model_key(name)
        if (not key.startswith("models/") or not key.endswith(".mdl")
                or any(p in ("", ".", "..") for p in key.split("/"))
                or any(ord(c) < 32 or c in "*?[]:" for c in key)):
            raise ValueError("packed model labels must be exact models/path/name.mdl asset names")
        if key in out:
            raise ValueError("duplicate normalized packed model selection")
        out[key] = name
    if len(out) > 12:
        raise ValueError("select up to 12 exact packed model labels")
    return out


def _packed_entries(packing, key):
    stem = key.removesuffix(".mdl")
    return (packing.get(key), packing.get(stem + ".vvd"),
            packing.get(stem + ".dx90.vtx") or packing.get(stem + ".vtx"))


_STREAM_ERRORS = (ValueError, RuntimeError, NotImplementedError, OSError, EOFError,
                  zipfile.BadZipFile, struct.error, zlib.error)


_PACKED_DEFAULT_LIMITS = {"model_attempts":24,"aggregate_asset_bytes":24<<20,
                           "added_triangles":120000,"added_parts":2000}
_PACKED_EXPANDED_LIMITS = {"model_attempts":48,"aggregate_asset_bytes":36<<20,
                            "added_triangles":180000,"added_parts":3000}


def _selected_meshes(props, selections, archive, packing, limits=None, *, with_uv=False):
    """Decode only selected models, all-or-none per label under global caps."""
    from .refstudio import render_parts

    limits = limits or _PACKED_DEFAULT_LIMITS
    wanted = {k: [] for k in selections}
    for prop in props:
        key = _model_key(prop["model"])
        if key in wanted:
            wanted[key].append(prop)
    out, report = {}, []
    acquired = triangle_total = part_total = vertex_total = 0
    for key, label in selections.items():
        placements = wanted[key]
        row = {"model": label, "matched_static_placements": len(placements)}
        report.append(row)
        if not placements:
            row["status"] = "no_matching_static_placement"
            continue
        entries = _packed_entries(packing, key)
        if not all(entries):
            row["status"] = "missing_packed_studio_files"
            continue
        if len(placements) > 64:
            row["status"] = "packed_placement_cap_exceeded"
            continue
        if any(e.compress_type not in _ZIP_MODEL_CODECS for e in entries):
            row["status"] = "unsupported_packed_model_compression"
            continue
        if any(max(e.file_size, e.compress_size) > _MODEL_CAP for e in entries):
            row["status"] = "packed_model_component_exceeds_8_mib"
            continue
        size = sum(e.file_size for e in entries)
        if acquired + size > limits["aggregate_asset_bytes"]:
            row["status"] = "aggregate_packed_model_budget_exhausted"
            continue
        acquired += size
        seen, use, use_parts, use_verts, instances = {}, 0, 0, 0, []
        try:
            raw = tuple(archive.read(entry) for entry in entries)
            origins = {k:getattr(entry,"origin","embedded_source_bsp_pak") for k,entry in zip(("mdl","vvd","vtx"), entries)}
            external = any(o!="embedded_source_bsp_pak" for o in origins.values())
            if external:row["studio_component_origins"] = origins
            for prop in placements:
                skin = prop["skin"]
                if skin not in seen:
                    if len(seen) >= 8:
                        raise ValueError("more than eight actual skins for this selected label")
                    evidence, parts = render_parts(*raw, skin=skin, with_uv=with_uv)
                    if external:
                        evidence = dict(evidence, provenance="explicit_local_static_studio_mesh", studio_component_origins=origins)
                    seen[skin] = evidence, parts, sum(len(p["faces"]) for p in parts), sum(len(p["vertices"]) for p in parts)
                evidence, parts, count, num_verts = seen[skin]
                use_verts += num_verts
                use += count
                use_parts += len(parts)
                if (use + triangle_total > limits["added_triangles"] or use_parts + part_total > limits["added_parts"]
                        or "added_vertices" in limits and use_verts + vertex_total > limits["added_vertices"]):
                    break
                instances.append((prop["id"], (evidence, parts, evidence["provenance"])))
        except _STREAM_ERRORS as exc:
            row.update(status="invalid_or_unsupported_studio_mesh", reason=str(exc))
            continue
        if len(instances) != len(placements):
            row["status"] = "packed_part_or_triangle_budget_exhausted"
            continue
        triangle_total += use
        vertex_total += use_verts
        part_total += use_parts
        out.update(instances)
        row.update(status="placed_render_mesh", placed_triangles=use, placed_vertices=use_verts,
                   placement_ids=[p["id"] for p in placements],
                   coverage="reference_render_mesh_not_collision")
    return out, report


def _matrix(angles):
    pitch, yaw, roll = map(math.radians, angles)
    sp, sy, sr = map(math.sin, (pitch, yaw, roll))
    cp, cy, cr = map(math.cos, (pitch, yaw, roll))
    return ((cp*cy, sr*sp*cy-cr*sy, cr*sp*cy+sr*sy),
            (cp*sy, sr*sp*sy+cr*cy, cr*sp*sy-sr*cy),
            (-sp, sr*cp, cr*cp))


def _transformed(v, matrix, origin, scale=1):
    return _position(tuple(_dot(row, v) * scale + pos for row, pos in zip(matrix, origin)))


def _bounds(points):
    iterator = iter(points)
    first = next(iterator, None)
    if first is None:
        raise ValueError("model mesh has no measured triangle vertices")
    lo, hi = list(first), list(first)
    for p in iterator:
        for i in range(3):
            lo[i], hi[i] = min(lo[i], p[i]), max(hi[i], p[i])
    return [lo, hi]


def _transform_bounds(evidence, matrix, origin, scale):
    lo, hi = evidence["local_bounds"]
    return _bounds(_transformed(v, matrix, origin, scale)
                   for v in itertools.product(*zip(lo, hi)))


def bind_models(geometry, props, model_files, archive=None, packing=None, *, selected_parts=None, embedded_packing=None):
    """Attach real evidence only. Never insert an MDL-box proxy as geometry."""
    model_files, packing = model_files or {}, packing or {}
    embedded = packing if embedded_packing is None else embedded_packing
    selected_parts = selected_parts or {}
    model_evidence = {}
    prop_stats = Counter()
    mesh_bytes = 0
    try:
        for prop in props:
            key = _model_key(prop["model"])
            packed = prop["id"] in selected_parts
            if not packed and key not in model_evidence:
                evidence = parts = None
                resource = "external_model_not_supplied"
                try:
                    if key in model_files:
                        resource = "explicit_model_invalid_or_unavailable"
                        length = model_files[key].stat().st_size
                        if mesh_bytes + length > _LUMP_CAP:
                            raise ValueError("explicit model aggregate byte limit reached")
                        mesh_bytes += length
                        evidence, parts = _explicit_model(model_files[key])
                        resource = evidence["provenance"]
                    elif key in packing:
                        entry = packing[key]
                        resource = "embedded_mdl_header_invalid_or_unavailable"
                        if (max(entry.file_size, entry.compress_size) > _MODEL_CAP
                                or entry.compress_type not in _ZIP_MODEL_CODECS):
                            raise ValueError("embedded MDL has unsupported compression or exceeds model size limit")
                        with archive.open(entry) as stream:
                            evidence = _mdl_bounds(stream.read(_MDL_HEADER), entry.file_size, "explicit_local_studio_header" if hasattr(entry,"origin") else "embedded_mdl_header")
                        resource = evidence["provenance"]
                except (ValueError, RuntimeError, NotImplementedError, OSError, EOFError, zipfile.BadZipFile, struct.error, zlib.error):
                    pass
                model_evidence[key] = evidence, parts, resource
            evidence, parts, resource = selected_parts[prop["id"]] if packed else model_evidence[key]
            prop["model_status"] = resource
            if key in embedded:
                stem = key.removesuffix(".mdl")
                prop["embedded_companions"] = {
                    "vvd": stem + ".vvd" in embedded,
                    "vtx": any(stem + ext in embedded for ext in (".dx90.vtx", ".vtx")),
                    "phy": stem + ".phy" in embedded,
                }
            if evidence is None:
                prop["geometry_status"] = "placement_only"
            else:
                matrix = _matrix(prop["angles"])
                origin, scale = prop["origin"], prop["scale"]
                prop["bounds_evidence"] = evidence
                if parts is None:
                    prop["bounds_source"] = _transform_bounds(evidence, matrix, origin, scale)
                    prop["geometry_status"] = "declared_bounds_only"
                else:
                    local_studio = packed and resource == "explicit_local_static_studio_mesh"
                    names = []
                    bounds = []
                    for i, part in enumerate(parts):
                        name = f'{prop["id"]}/mesh:{i}'
                        raw_label = part["material"]
                        candidates = part.get("material_candidates", [])
                        label = next((q for q in candidates if "materials/" + q + ".vmt" in packing), raw_label)
                        vertices = [_transformed(v, matrix, origin, scale) for v in part["vertices"]]
                        bounds += _bounds(vertices[j] for f in part["faces"] for j in f)
                        surface = {"mode": "vbsp21", "index": f"{key}:{label}", "uv": part.get("uv"),
                                   "kind": "external_studio_prop_mesh" if local_studio else "packed_prop_mesh" if packed else "explicit_prop_mesh",
                                   **({"studio_material_label":raw_label, "studio_material_candidates":candidates} if candidates else {}),
                                   "surface_flags": 0}
                        geometry.add(name, label, vertices, part["faces"],
                                     surface_data=surface if geometry.surfaces else None)
                        names.append(name)
                    prop["bounds_source"] = _bounds(bounds)
                    prop["part_names"] = names
                    prop["geometry_status"] = "packed_render_mesh" if packed and not local_studio else "supplied_mesh"
            prop_stats[prop["geometry_status"]] += 1
    finally:
        if archive is not None:
            archive.close()
    return dict(sorted(prop_stats.items()))


def _entity_vec(raw):
    if not raw:
        return 0., 0., 0.
    values = tuple(float(x) for x in raw.split())
    if len(values) != 3:
        raise ValueError("expected entity XYZ triplet")
    return _position(values)


def _get(node, key, default=""):
    return next((val for name, val in node if name == key and isinstance(val, str)), default)


def _entity_props(entities):
    props, omissions = [], Counter()
    for ordinal, e in enumerate(entities):
        classname = _get(e, "classname").casefold()
        if not classname.startswith("prop_"):
            continue
        if not _get(e, "model"):
            if classname == "prop_static":
                omissions["static_prop_entities_without_model"] += 1
            continue
        if classname != "prop_static" or _get(e, "parentname"):
            omissions["nonstatic_or_parented_model_entities"] += 1
            continue
        if len(props) >= _PROPS_CAP:
            raise ValueError("too many Source prop entities")
        try:
            scale = float(_get(e, "modelscale", "1"))
            model = _get(e, "model")
            if not 0 < scale <= 100 or len(model) > 256:
                raise ValueError("invalid scale or model name")
            props.append({"id": f"entity:{ordinal}", "source": "entity", "model": model,
                          "origin": _entity_vec(_get(e, "origin")), "angles": _entity_vec(_get(e, "angles")),
                          "scale": scale, "skin": int(_get(e, "skin", "0")),
                          "solid": int(_get(e, "solid", "0"))})
        except ValueError:
            omissions["invalid_static_prop_entities"] += 1
    return props, omissions


def _entities(raw):
    text = raw.rstrip(b"\0")
    if b"\0" in text:
        _fail("interior NUL in entity lump")
    src = _Tokens(text.decode("utf-8", errors="replace"))
    out = []
    while src.kind is not None:
        src.symbol("{")
        out.append(_vmf_kv(src))
        src.symbol("}")
        if len(out) > 100_000:
            _fail("too many entities")
    return out


def _game_lump(bsp):
    off, length, version, enc = bsp.lumps[35]
    if not length:
        return {}, []
    # Game sub-lump file offsets are absolute; only read its directory and
    # selected child. Whole compressed game lumps are intentionally unsupported.
    if enc:
        return {"status": "compressed_whole_game_lump_not_supported"}, []
    bsp.requested.add(35)
    if length < 4:
        _fail("truncated game lump header")
    count, = struct.unpack("<I", bsp.at(off, 4))
    if count > 1024 or 4 + count * 16 > length:
        _fail("game lump directory is out of bounds")
    end = off + 4 + count * 16
    data = bsp.at(off + 4, count * 16)
    entries = list(struct.iter_unpack("<4sHHII", data))
    static = [row for row in entries if row[0] in (b"prps", b"sprp")]
    info = {"status": "not_present",
            "detail_prop_lump_present": any(row[0] in (b"prpd", b"dprp") for row in entries)}
    if not static:
        return info, []
    if len(static) > 1:
        _fail("multiple static prop game lumps")
    _label, flags, version, start, size = static[0]
    info.update(status="unsupported_version", version=version)
    if version != 11:
        return info, []
    if flags not in (0, 1):
        info["status"] = "unsupported_flags"
        return info, []
    end_child = min((x[3] for x in entries if x[3] > start), default=off + length)
    if not end <= start <= end_child <= off + length or start + 4 > end_child:
        _fail("static prop game lump outside its parent or overlapping sibling")
    if flags & 1:
        if start + 17 > end_child:
            _fail("truncated compressed static prop game lump")
        prefix = bsp.at(start, 17)
        decoded, compressed = struct.unpack_from("<II", prefix, 4)
        packed_size = 17 + compressed
        if prefix[:4] != b"LZMA" or start + packed_size > end_child or size not in (packed_size, decoded):
            _fail("compressed static prop game lump length mismatch")
        raw = bsp.decoded(bsp.at(start, packed_size), decoded)
    else:
        if size < 12 or start + size > end_child:
            _fail("static prop game lump extent invalid")
        raw = bsp.decoded(bsp.at(start, size))

    def count_at(pos):
        if pos + 4 > len(raw):
            _fail("truncated static prop table")
        return struct.unpack_from("<I", raw, pos)[0]

    names_count = count_at(0)
    pos = 4 + names_count * 128
    if names_count > _PROPS_CAP:
        _fail("too many static prop model names")
    leaf_count = count_at(pos)
    pos += 4 + leaf_count * 2
    props_count = count_at(pos)
    pos += 4
    if props_count > _PROPS_CAP or pos + props_count * 80 != len(raw):
        _fail("invalid CS:GO static prop v11 records (expected 80-byte stride)")
    names = [raw[4 + i*128:4 + (i+1)*128].split(b"\0", 1)[0].decode("utf-8", errors="replace")
             for i in range(names_count)]
    props = []
    for i in range(props_count):
        p = pos + i*80
        origin = _position(struct.unpack_from("<3f", raw, p))
        angles = _position(struct.unpack_from("<3f", raw, p + 12))
        model, first_leaf, leaves, solid, flags, skin = struct.unpack_from("<3H2Bi", raw, p + 24)
        scale, = struct.unpack_from("<f", raw, p + 76)
        if model >= names_count or not names[model] or first_leaf + leaves > leaf_count or not 0 < scale <= 100:
            _fail(f"invalid static prop placement {i}")
        props.append({"id": f"sprp:{i}", "source": "gamelump_sprp", "model": names[model],
                      "origin": origin, "angles": angles, "scale": scale, "skin": skin,
                      "solid": solid, "flags": flags})
    info.update(status="parsed", record_stride=80, model_name_count=names_count, placement_count=props_count)
    return info, props


def _materials(bsp):
    texdatas = bsp.records(2, "<3f5i")
    offsets = bsp.records(44, "<i")
    labels = bsp.lump(43)
    if offsets.count > 100_000 or texdatas.count > 100_000:
        _fail("too many material names or texdata records")
    mats = []
    for i in range(texdatas.count):
        row = texdatas.at(i)
        off, = offsets.at(row[3])
        if not 0 <= off < len(labels):
            _fail("material name offset outside string-data lump")
        end = labels.find(b"\0", off, min(off + 513, len(labels)))
        if end < 0:
            _fail("material name lacks terminator or exceeds 512-byte label limit")
        name = labels[off:end].decode("utf-8", errors="replace") or f"texdata:{i}"
        reflectivity = tuple(row[:3])
        if not all(math.isfinite(v) for v in reflectivity):
            reflectivity = None
        dims = tuple(row[4:6])
        mats.append((name, dims if all(0 < x <= 65536 for x in dims) else None, reflectivity))
    return mats


def _world_models(bsp, entities, faces):
    models = bsp.records(14, "<9f3i")
    if not models.count or models.count > 50_000:
        _fail("unexpected model count")
    owner = [-1] * faces.count
    transforms = {}
    source_classes = {}
    by_model = {}
    for ent in entities:
        model = _get(ent, "model")
        if model.startswith("*") and len(model) <= 10 and model[1:].isascii() and model[1:].isdigit():
            by_model.setdefault(int(model[1:]), []).append(ent)
    omissions = Counter()
    for i in range(models.count):
        row = models.at(i)
        interval = faces.interval(row[10], row[11])
        for j in interval:
            if owner[j] >= 0:
                _fail("overlapping brush model face ranges")
            owner[j] = i
        if i == 0:
            continue
        choices = by_model.get(i, ())
        classname = (_get(choices[0], "classname").casefold() if len(choices) == 1
                     else "unknown_or_ambiguous")
        if (len(choices) != 1 or classname not in _STATIC_BRUSH or _get(choices[0], "parentname")
                or _get(choices[0], "startdisabled", "0") != "0"
                or _get(choices[0], "rendermode", "0") == "10"):
            omissions["nonstatic_or_unresolved_brush_models"] += 1
            omissions["nonstatic_or_unresolved_brush_model_faces"] += len(interval)
            continue
        ent = choices[0]
        origin = _entity_vec(_get(ent, "origin")) if _get(ent, "origin") else _position(row[6:9])
        angles = _entity_vec(_get(ent, "angles"))
        transforms[i] = _matrix(angles), origin
        source_classes[i] = classname
    omissions["unowned_faces"] = owner.count(-1)
    return owner, transforms, source_classes, omissions


def _oriented(faces, vertices, normal):
    result = []
    for a, b, c in faces:
        cross = _cross(_sub(vertices[b], vertices[a]), _sub(vertices[c], vertices[a]))
        result.append((a, c, b) if _dot(cross, normal) < 0 else (a, b, c))
    return result


def _disp_grid(base, start, power, offsets, *, registration=None):
    # Grid X steps toward the PREVIOUS oriented corner; grid Y advances
    # toward the NEXT corner in the original BSP surfedge winding.
    n = (1 << power) + 1
    candidates = sorted((math.dist(v, start), i) for i, v in enumerate(base))
    (distance, first), (runner_up, _) = candidates[:2]
    p0, p1, p2, p3 = (*base[first:], *base[:first])
    # StartPosition is the named corner: a wrong face reference must not
    # silently create a mirrored/rotated visual approximation.
    if distance > .5:
        # Minor compile-time drift may exceed 0.5 HU; tolerate at most 1 HU
        # (2.54 cm), only when the runner-up is at least 16 times farther.
        # The grid is still generated on the original surfedge corners.
        if distance > 1. or runner_up < 16 * distance:
            _fail("displacement start is not an unambiguous base-quad corner")
        if registration is not None:
            registration(distance, runner_up, first)
    elif runner_up <= distance + 1e-8:
        _fail("displacement start is not a unique base-quad corner")
    vertices, bases, triangles = [], [], []
    for y in range(n):
        fy = y / (n - 1)
        for x in range(n):
            fx = x / (n - 1)
            a = len(vertices)
            b = tuple((1-fx)*((1-fy)*p0[i] + fy*p1[i]) + fx*((1-fy)*p3[i] + fy*p2[i])
                      for i in range(3))
            dx, dy, dz = next(offsets)
            bases.append(b)
            vertices.append(_position((b[0] + dx, b[1] + dy, b[2] + dz)))
            if x < n-1 and y < n-1:
                triangles.extend(((a, a+n, a+1), (a+n, a+n+1, a+1)) if (x+y) % 2 == 0
                                 else ((a, a+n, a+n+1), (a, a+n+1, a+1)))
    return vertices, bases, triangles


def _displacement(info, verts, tri_tags, index, face, base, *, registration=None, paint=None):
    # Source SDK ddispinfo_t: startPosition, DispVertStart, DispTriStart,
    # power, ... and MapFace at byte 36. Network LE record stride 176.
    info.interval(index, 1)
    pos = index * info.record.size
    start = _position(struct.unpack_from("<3f", info.data, pos))
    vert, tri, power = struct.unpack_from("<3i", info.data, pos + 12)
    map_face, = struct.unpack_from("<H", info.data, pos + 36)
    if map_face != face or power not in (2, 3, 4) or len(base) != 4:
        _fail("unsupported displacement face, grid power or mismapped MapFace")
    if tri_tags.count:
        tri_tags.interval(tri, 2 * (1 << power)**2)

    def offsets():
        for i in verts.interval(vert, ((1 << power) + 1)**2):
            x, y, z, distance, alpha = verts.at(i)
            if paint is not None:paint.append(alpha)
            yield _position((x * distance, y * distance, z * distance))

    return _disp_grid(base, start, power, offsets(), registration=registration)


def _visual_source_box(options):
    """Conservative inverse image AABB of the aligned visual halo, in Source HU.
    Never use base corners to cull displacements: offsets can move them into view.
    """
    if not options or "world_scope_cm" not in options:
        return None
    lo, hi = options["world_scope_cm"][:3], options["world_scope_cm"][3:]
    m, dst, orig = options["matrix_cm"], options["game_origin"], options["source_origin"]
    # Refscene's frame is an orthogonal, uniformly scaled basis.
    sq = sum(v*v for v in m[0])
    return _bounds([o + sum(row[k]*(x-d) for row,x,d in zip(m,point,dst))/sq
                    for k,o in enumerate(orig)] for point in itertools.product(*zip(lo,hi)))


def _faces(bsp, geometry, entities, roi=None):
    face_lump = 7 if bsp.lumps[7][1] else 58
    if bsp.lumps[face_lump][2] not in (0, 1):
        _fail("unsupported face lump version")
    faces = bsp.records(face_lump, "<HbBi4h4Bif5i2HI")
    if faces.count > 100_000:
        _fail("too many compiled faces")
    owner, transforms, source_classes, omissions = _world_models(bsp, entities, faces)
    planes = bsp.records(1, "<4fi")
    vertices = bsp.records(3, "<3f")
    edges = bsp.records(12, "<2H")
    surfedges = bsp.records(13, "<i")
    texinfos = bsp.records(6, "<16f2i")
    materials = _materials(bsp)
    dispinfo = bsp.records(26, "<176s")
    dispverts = bsp.records(33, "<5f")
    # Tags describe walking/buildable/surface type, not the authored positions.
    # Full-res tessellation is an offline visual reference, not Source collision/LOD.
    disptris = bsp.records(48, "<H")
    counts = Counter()
    scope = _visual_source_box(roi)
    scope_stats = {"whole_parts_outside_halo": 0, "triangles_outside_halo": 0, "scanned_world_triangles": 0}
    reg = {"extended_tolerance_count": 0, "max_error_hu": 0., "examples": [],
           "policy": "nearest actual quad corner; above 0.5 HU require <=1 HU and runner-up distance >=16 times nearest; retain original surfedge vertices"}
    def record_drift(distance, runner_up, corner):
        reg["extended_tolerance_count"] += 1
        reg["max_error_hu"] = max(reg["max_error_hu"], distance)
        if len(reg["examples"]) < 64:
            reg["examples"].append({"face_index": i, "displacement_index": disp, "corner_index": corner,
                                    "error_hu": distance, "runner_up_hu": runner_up})
    material_coverage = [Counter() for _ in materials]
    for i in range(faces.count):
        face = faces.at(i)
        plane, side, _node, first, count, tex, disp = face[:7]
        model = owner[i]
        if model < 0 or model > 0 and model not in transforms:
            continue
        if count < 3:
            omissions["degenerate_face_records"] += 1
            continue
        if count > 512:
            _fail("face has too many edges")
        if tex < 0:
            omissions["faces_without_texinfo"] += 1
            continue
        info = texinfos.at(tex)
        flags, mat = info[-2:]
        if flags & _SOURCE_CONTROL:
            omissions["control_or_sky_faces"] += 1
            continue
        if not 0 <= mat < len(materials):
            _fail("texture info references an invalid material")
        material, dims, reflectivity = materials[mat]
        normal_row = _position(planes.at(plane)[:3])
        normal = tuple(-x for x in normal_row) if side else normal_row
        corner_ids = []
        previous_end = None
        for j in surfedges.interval(first, count):
            signed, = surfedges.at(j)
            start_id, end_id = edges.at(abs(signed))
            if signed < 0:
                start_id, end_id = end_id, start_id
            if previous_end is not None and start_id != previous_end:
                _fail("disconnected face surfedges")
            corner_ids.append(start_id)
            previous_end = end_id
        if previous_end != corner_ids[0]:
            _fail("unclosed face surfedges")
        base = [_position(vertices.at(i)) for i in corner_ids]
        if face[-3] & 0x7fff:
            omissions["face_primitive_overrides_not_reconstructed"] += 1
        kind = "face"
        paint = [] if geometry.surfaces and disp >= 0 else None
        if disp >= 0:
            vs, uv_basis, fs = _displacement(dispinfo, dispverts, disptris, disp, i, base, registration=record_drift, paint=paint)
            kind = "displacement"
        else:
            vs = uv_basis = base
            fs = [(0, j, j+1) for j in range(1, count-1)]
        if scope is not None:
            scope_stats["scanned_world_triangles"] += len(fs)
            if scope_stats["scanned_world_triangles"] > 2_000_000:
                _fail("visual world scan exceeds 2M input triangles; export a bounded source sector")
            posed = ([_transformed(v, *transforms[model]) for v in vs] if model else vs)
            actual = _bounds(posed)
            if any(a > d+1e-5 or b < c-1e-5 for a,b,c,d in zip(*actual, *scope)):
                scope_stats["whole_parts_outside_halo"] += 1
                scope_stats["triangles_outside_halo"] += len(fs)
                continue
        # Establish orientation on the undeformed plane so legal folds do not
        # get individually flipped back toward the brush normal.
        fs = _oriented(fs, uv_basis, normal)
        if model:
            rotation, origin = transforms[model]
            vs = posed if scope is not None else [_transformed(v, rotation, origin) for v in vs]
        surface = None
        if geometry.surfaces:
            uv = None
            if dims is not None and all(math.isfinite(x) for x in info[:8]):
                s, t = info[:4], info[4:8]
                uv = [((_dot(s, v) + s[3]) / dims[0], (_dot(t, v) + t[3]) / dims[1])
                      for v in uv_basis]
            if disp >= 0:
                # Valve's CCoreDispSurface::CalcLuxelCoords numbers the authored start corner as (0,0)
                # and spans the *declared displacement grid* in U/V. Using brush texinfo here rotates
                # rectangular displacement shadows. SDK source: github.com/ValveSoftware/source-sdk-2013
                # /blob/master/src/public/builddisp.cpp (CalcLuxelCoords and GenerateDispSurf).
                side=math.isqrt(len(uv_basis))
                if side<2 or side*side!=len(uv_basis):_fail("invalid displacement lightmap grid")
                light_uv=[[face[14]+(j%side)*face[16]/(side-1),face[15]+(j//side)*face[17]/(side-1)] for j in range(len(uv_basis))]
            else:
                light_uv=[[_dot(info[8:12],v)+info[11],_dot(info[12:16],v)+info[15]] for v in uv_basis]
            surface = {"mode": "vbsp21", "index": mat, "uv": uv, "surface_flags": flags,
                       "texinfo_index": tex, "texture_dimensions": dims, "kind": kind,
                       "source_reflectivity_rgb": reflectivity, "face_index":i,
                       "lightmap_texinfo":light_uv,"light_uv_method":"source_displacement_grid" if disp>=0 else "brush_texinfo"}
            # CDispVert.m_flAlpha follows the very same DispVertStart row as XYZ.
            # Source stores a vertex colour, not a per-triangle material choice.
            if paint is not None and all(math.isfinite(a) and -1 <= a <= 256 for a in paint):
                surface["displacement_paint_alpha"]=[max(0.,min(1.,a/255.)) for a in paint]
        name = "world" if model == 0 else f"brushmodel:{model}/{source_classes[model]}"
        geometry.add(f"{name}/{kind}:{i}", material, vs, fs, surface_data=surface)
        counts["compiled_face_parts"] += 1
        material_coverage[mat].update(face_parts=1, triangles=len(fs))
        counts["world_face_parts" if model == 0 else "static_brush_face_parts"] += 1
        if disp >= 0:
            counts["displacement_parts"] += 1
            counts["displacement_triangles"] += len(fs)
    counts.update({"compiled_face_records": faces.count, "displacement_records": dispinfo.count,
                   "brush_model_count": len(transforms), "texdata_records": len(materials)})
    material_evidence = [
        {"texdata_index": i, "label": name, "declared_texture_size_px": dims,
         "reflectivity_rgb_metadata_not_albedo": reflectivity, "render_face_parts": cov["face_parts"],
         "render_triangles": cov["triangles"]}
        for i, ((name, dims, reflectivity), cov) in enumerate(zip(materials, material_coverage))
    ]
    if reg["extended_tolerance_count"]:
        geometry.warnings.append(f"{reg['extended_tolerance_count']} verified displacement corner registration(s) exceeded 0.5 HU. Original vertices retained; see displacement_start_registration.")
    return face_lump, dict(sorted(counts.items())), omissions, material_evidence, reg, scope_stats if scope is not None else None


def _roi_meshes(props, options, model_files, archive, packing, *, with_uv=False, room=None):
    """Bounded spatial opt-in: header boxes *select* known meshes, never replace them."""
    roi = options["bounds_cm"]
    context = options["context_cm"]
    low, high = roi[:3], roi[3:]
    halo_lo = [x-context for x in low]; halo_hi = [x+context for x in high]
    frame = options["matrix_cm"]; src = options["source_origin"]; dst = options["game_origin"]
    middle = [(a+b)/2 for a,b in zip(low,high)]
    diagonal = max(1.,math.dist(low,high))
    preset=options.get("preset","standard")
    limits=({"model_attempts":240,"aggregate_asset_bytes":160<<20,"added_triangles":525000,"added_parts":4600} if preset=="creator-views" else {"model_attempts":120,"aggregate_asset_bytes":72<<20,"added_triangles":280000,"added_parts":3600} if preset=="creator" else _PACKED_EXPANDED_LIMITS if preset=="expanded" else _PACKED_DEFAULT_LIMITS)
    limits = dict(limits)
    if room is not None:
        for k, cap in room.items():
            limits[k] = min(cap, limits.get(k, cap))
    # Fixed physical cells, bounded representative samples of large headers.
    # These are a prioritization heuristic, not generated geometry.
    def cells(bounds):
        axes=[]
        for a,b,c,d,step in zip(*bounds,halo_lo,halo_hi,(300.,300.,180.)):
            lo=math.floor(max(a,c)/step);hi=math.floor(min(b,d)/step)
            count=max(1,hi-lo+1)
            take=min(4,count)
            axes.append([lo if take==1 else lo+round(i*(count-1)/(take-1)) for i in range(take)])
        return set(itertools.product(*axes))

    def game(point):
        return tuple(_dot(row,_sub_point(point,src))+o for row,o in zip(frame,dst))

    def overlaps(bounds,lo,hi):
        return all(a<=d+1e-6 and b>=c-1e-6 for a,b,c,d in zip(bounds[0],bounds[1],lo,hi))

    header_cache={}
    eligible=[]
    groups={}
    unknown_outside=0
    outside=0
    for prop in props:
        key=_model_key(prop["model"])
        if key not in header_cache:
            evidence=None
            entry=packing.get(key)
            if entry is not None:
                try:
                    if (max(entry.file_size,entry.compress_size)<=_MODEL_CAP
                            and entry.compress_type in _ZIP_MODEL_CODECS):
                        with archive.open(entry) as stream:
                            evidence=_mdl_bounds(stream.read(_MDL_HEADER),entry.file_size,"explicit_local_studio_header" if hasattr(entry,"origin") else "embedded_mdl_header")
                except _STREAM_ERRORS:
                    pass
            header_cache[key]=evidence
        evidence=header_cache[key]
        try:
            if evidence:
                bounds=_bounds(game(_transformed(v,_matrix(prop["angles"]),prop["origin"],prop["scale"]))
                               for v in itertools.product(*zip(*evidence["local_bounds"])))
                basis="posed_declared_model_header_bounds"
            else:
                origin=game(prop["origin"])
                bounds=[origin,origin]
                basis="placement_origin_only"
        except (ValueError,OverflowError):
            origin=game(prop["origin"])
            bounds=[origin,origin]
            basis="placement_origin_only"
        if not overlaps(bounds,halo_lo,halo_hi):
            if basis=="placement_origin_only":unknown_outside+=1
            else:outside+=1
            continue
        core=overlaps(bounds,low,high)
        prop["packed_roi"]={"zone":"core" if core else "context","selection_basis":basis}
        eligible.append(prop)
        status=prop["packed_roi"]
        if key in (model_files or {}):
            status["status"]="explicit_model_input"
        elif not all(_packed_entries(packing,key)):
            status["status"]="missing_packed_studio_files"
        else:
            size=[max(0.,min(b,d)-max(a,c)) for a,b,c,d in zip(*bounds,halo_lo,halo_hi)]
            vertical=max(size[1]*size[2],size[0]*size[2])
            area=max(size[0]*size[1],1.8*vertical)
            center=[(a+b)/2 for a,b in zip(*bounds)]
            # Large enclosure surfaces and floor panels compete; solidity is
            # only a relevance hint. Spatial novelty is applied model-wide below.
            score=(math.sqrt(max(1.,min(area,1_500_000.)))*(1.4 if prop["solid"] else 1.)
                   /(1+math.dist(center,middle)/diagonal))
            # VTX bytes are a bounded directory-only approximation of the
            # decoding/topology cost, not a count of triangles. Penalize high
            # cost against measured header extent. Only exceptionally expensive
            # non-solid assets without a PHY companion receive an additional
            # resource penalty (cheap visual-only windows/trim compete normally).
            vtx_cost=_packed_entries(packing,key)[2].file_size
            score /= 1+.7*vtx_cost/65536
            if not prop["solid"] and key.removesuffix(".mdl")+".phy" not in packing and vtx_cost>163840:
                score /= 1+(vtx_cost-163840)/65536
            status["vtx_asset_bytes_cost_hint"]=vtx_cost
            # Origin-only candidates can be probed if assets exist, but never
            # outrank a known model of comparable geometric relevance.
            rank=(int(core),score if evidence else 0.)
            previous=groups.get(key)
            if previous is None:
                groups[key]=[rank,prop["model"],cells(bounds)]
            else:
                if rank>previous[0]:previous[0]=rank
                if len(previous[2])<256:previous[2].update(cells(bounds))
            status["status"]="candidate"
    qualified=sorted(groups,key=lambda k:(-groups[k][0][0],-groups[k][0][1],k))
    # Bounded proposal pool: keep the strongest candidate per coarse cell,
    # then highest base scores. Prevent arbitrary name count from dominating.
    # The 50,000-placement global cap precedes this smaller greedy pool.
    best_by_cell={}
    for k in qualified:
        for cell in groups[k][2]:
            best_by_cell.setdefault(cell,k)
    winners=set(best_by_cell.values())
    pool=( [k for k in qualified if k in winners][:512] +
           [k for k in qualified if k not in winners][:512] )
    remaining=set(pool)
    covered=set()
    chosen=[]
    while remaining and len(chosen)<limits["model_attempts"]:
        def priority(k):
            base,_,foot=groups[k]
            novelty=len(foot-covered)/max(1,len(foot))
            return (-base[0],-base[1]*(.18+.82*novelty),-base[1],k)
        pick=min(remaining,key=priority)
        chosen.append(pick);remaining.remove(pick);covered.update(groups[pick][2])
    selections={k:groups[k][1] for k in chosen}
    decoded, report=_selected_meshes(eligible,selections,archive,packing,limits,with_uv=with_uv)
    outcomes={_model_key(row["model"]):row["status"] for row in report}
    for prop in eligible:
        status=prop["packed_roi"]
        if status["status"]=="candidate":
            key=_model_key(prop["model"])
            status["status"]=outcomes.get(key,"packed_roi_model_attempt_cap")
    breakdown=Counter((p["packed_roi"]["zone"],p["packed_roi"]["status"]) for p in eligible)
    return decoded, report, {
        "bounds_cm":roi,"context_cm":context,
        "selection_order":"core before context; vertical face-area prioritized over footprint, solidity hint, distance, VTX directory byte cost and greedy new 3D-cell coverage; exact-label tie-break",
        "visibility":"spatial size/proximity ranking only; no camera-visibility or collision claim",
        "cost_policy":"VTX directory size estimates work; especially costly non-solid assets lacking PHY are deprioritized, never removed by name or by lack of PHY alone",
        "preset":preset,"limits":dict(limits,per_asset_bytes=_MODEL_CAP,placements_per_model=64),
        "spatial_priority":{"cell_cm":[300,300,180],"ranked_pool_cap":1024,"eligible_pool_labels":len(pool),
                            "selected_cells_before_decode":len(covered)},
        "matching_contract":"all eligible static placements of each selected model, or none; full render meshes not spatially cropped",
        "bounds_semantics":"header-bound overlaps are conservative; unknown-size external placements tested by origin only, so off-ROI origin cannot prove no overlap",
        "models_with_complete_packed_companions_in_scope":sum(all(not hasattr(e,"origin") for e in _packed_entries(packing,k)) for k in groups),
        "models_with_complete_studio_companions_in_scope":len(groups),"model_attempt_cap":limits["model_attempts"],
        "models_attempted":len(chosen),"models_not_attempted":len(qualified)-len(chosen),
        "matching_static_placements":len(eligible),"placed_render_mesh_instances":len(decoded),
        "known_header_bounds_outside_scope":outside,"unknown_size_origins_outside_scope":unknown_outside,
        "status_counts_by_zone":{zone:{status:n for (z,status),n in sorted(breakdown.items()) if z==zone}
                                 for zone in ("core","context")},
    }


def _sub_point(a,b):
    return tuple(x-y for x,y in zip(a,b))


def read_vbsp(stream, size, geometry, model_files=None, packed_models=None, packed_roi=None, *, map_stem=None):
    bsp = _Bsp(stream, size)
    if bsp.lumps[0][1] > (8 << 20):
        _fail("entity lump exceeds 8 MiB")
    entities = _entities(bsp.lump(0))
    face_lump, counts, omissions, material_evidence, registration, world_scope = _faces(bsp, geometry, entities, packed_roi)
    static, props = _game_lump(bsp)
    entity_props, ent_omissions = _entity_props(entities)
    props += entity_props
    omissions.update(ent_omissions)
    archive, packing, pak_status = _pak_index(bsp) if map_stem or props or packed_models or packed_roi is not None else (None, {}, "not_needed")
    embedded_nav = _embedded_nav(archive, packing, map_stem, bsp)
    embedded = packing
    mounted = None
    if packed_roi and packed_roi.get("local_model_roots"):
        from .refstudio_assets import MountedModels
        mounted = MountedModels(archive, embedded, props, packed_roi["local_model_roots"])
        archive, packing = mounted, mounted.index
    roi_report = None
    if packed_roi is not None:
        room = None
        if world_scope is not None:
            cap = packed_roi["ir_limits"]
            used = {"triangles": geometry.triangles, "vertices": geometry.vertex_count, "parts": len(geometry.parts)}
            room = {"added_"+k: limit-used[k] for k,limit in cap.items()}
            if min(room.values()) < 0:
                _fail("visible world alone exceeds bounded reference IR; choose a smaller source region")
            world_scope.update(bounds_game_cm=packed_roi["world_scope_cm"], retained_world=used,
                               reference_ir_caps=cap, scan_triangle_cap=2_000_000,
                               semantics="conservative AABB of whole posed/deformed face; no triangle decimation")
        selected, selection_report, roi_report = _roi_meshes(props, packed_roi, model_files, archive, packing, with_uv=geometry.surfaces, room=room)
    else:
        selected, selection_report = _selected_meshes(props, packed_models, archive, packing, with_uv=geometry.surfaces) if packed_models else ({}, [])
    stats = bind_models(geometry, props, model_files, archive, packing, selected_parts=selected, embedded_packing=embedded)
    if roi_report is not None:
        by_zone = {zone: Counter(p["geometry_status"] for p in props
                    if p.get("packed_roi", {}).get("zone") == zone)
                   for zone in ("core", "context")}
        roi_report["final_geometry_status_by_zone"] = {zone:dict(sorted(counts.items()))
                                                       for zone,counts in by_zone.items()}
        roi_report["eligible_render_mesh_instances"] = sum(
            counts.get("packed_render_mesh", 0)+counts.get("supplied_mesh", 0) for counts in by_zone.values())
        roi_report["eligible_unresolved_geometry_instances"] = (
            roi_report["matching_static_placements"] - roi_report["eligible_render_mesh_instances"])
        geometry.warnings.append(
            f"Source ROI selected {roi_report['placed_render_mesh_instances']} real static render mesh placement(s); "
            f"{roi_report['eligible_unresolved_geometry_instances']} in-scope static placements remain unresolved "
            "as geometry, according to header bounds or available origins. See packed_roi_selection."
        )
    if selection_report:
        geometry.warnings.append(
            "Selected packed model geometry is included only as a private source-reference measurement, "
            "not as a transferable game asset or proof of collision."
        )
        if any(row["status"] != "placed_render_mesh" for row in selection_report):
            geometry.warnings.append("One or more selected packed models lack usable triangles; see packed_model_selection.")
    counts.update(static_prop_placements=len(props), static_prop_geometry=stats)
    if any(omissions.values()):
        geometry.warnings.append("VBSP omitted or simplified: " + ", ".join(f"{k}={v}" for k, v in sorted(omissions.items()) if v) + ".")
    if stats.get("placement_only") or stats.get("declared_bounds_only"):
        geometry.warnings.append(
            f"VBSP static prop triangles unresolved for {stats.get('placement_only', 0) + stats.get('declared_bounds_only', 0)} "
            f"instance(s) ({stats.get('declared_bounds_only', 0)} have declared MDL bounds only); no placeholder triangles were generated."
        )
    if static.get("status") not in {None, "parsed", "not_present"}:
        geometry.warnings.append(f'VBSP static prop game lump: {static["status"]}.')
    geometry.warnings.append(
        "Source 1 static reference only. Collision/visibility, runtime entities, detail props, 3D skybox placement, "
        "displacement LOD/tag semantics, shaders, textures and lighting are not reconstructed. "
        "Packed Source model triangles require a named opt-in."
    )
    return {
        "format": "source1_vbsp21", "bsp_version": 21, "map_revision": bsp.revision, "face_lump": face_lump,
        "nominal_units": "Hammer units, 2.54 cm/HU world-scale convention; can be calibrated by caller",
        "counts": counts, "static_prop_lump": static, "static_props": props,
        "materials": material_evidence,
        "displacement_start_registration": registration,
        **({"explicit_source_model_library":mounted.report()} if mounted else {}),
        **({"visual_world_scope": world_scope} if world_scope is not None else {}),
        **({"embedded_nav": embedded_nav} if embedded_nav is not None else {}),
        **({"packed_model_selection": selection_report} if selection_report or packed_roi is not None else {}),
        **({"packed_roi_selection": dict(roi_report, model_results=selection_report)} if roi_report is not None else {}),
        "pak_model_directory": {"status": pak_status, "mdl_entries": sum(k.endswith(".mdl") for k in embedded)},
        "omissions": {k: v for k, v in sorted(omissions.items()) if v},
        "io": {"file_bytes": size, "adapter_bytes_read": bsp.touched, "selected_lumps": sorted(bsp.requested)},
    }


def stream_size(stream):
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Source BSP must be a regular file")
    return info.st_size


def measure_packed_models(path, names, *, max_components=16):
    """Measure named packaged render meshes without adding triangles to the map IR.

    names may contain Source MDL path labels or (label, skin) pairs. Only
    matched resources within the supplied BSP are read; selection and aggregate
    uncompressed reads are bounded. Reports are model-local Z-up Hammer units.
    Closed edge-incidence or a packed PHY filename does not prove collision.
    """
    from . import refstudio

    if isinstance(names, (str, bytes)):
        raise ValueError("provide a sequence of model labels, not one string")
    requested = list(itertools.islice(names, 33))
    if not 0 < len(requested) <= 32:
        raise ValueError("request 1 to 32 explicit packed model labels")
    selected = []
    for row in requested:
        if isinstance(row, str):
            name, skin = row, 0
        elif isinstance(row, (tuple, list)) and len(row) == 2:
            name, skin = row
        else:
            raise ValueError("packed model selection needs a label or [label, skin]")
        if (not isinstance(name, str) or len(name) > 256 or not name.lower().endswith(".mdl")
                or type(skin) is not int or not 0 <= skin <= 4095):
            raise ValueError("invalid packed model label or skin")
        selected.append((name, skin))
    if type(max_components) is not int or not 0 <= max_components <= 64:
        raise ValueError("component limit must be in the range 0 to 64")
    reports = []
    acquired = 0
    with Path(path).open("rb") as stream:
        bsp = _Bsp(stream, stream_size(stream))
        archive, packing, pak_status = _pak_index(bsp)
        try:
            for name, skin in selected:
                key = _model_key(name)
                stem = key.removesuffix(".mdl")
                entries = _packed_entries(packing, key)
                report = {"model": name, "skin": skin}
                if not all(entries):
                    report["status"] = "missing_packed_studio_files"
                elif any(max(e.file_size, e.compress_size) > _MODEL_CAP for e in entries):
                    report["status"] = "packed_model_component_exceeds_8_mib"
                elif any(e.compress_type not in _ZIP_MODEL_CODECS for e in entries):
                    report["status"] = "unsupported_packed_model_compression"
                elif acquired + sum(e.file_size for e in entries) > (24 << 20):
                    report["status"] = "aggregate_packed_model_budget_exhausted"
                else:
                    acquired += sum(e.file_size for e in entries)
                    try:
                        material_geometry = refstudio.measure(*(archive.read(e) for e in entries),
                                                             skin=skin, max_components=max_components)
                    except (ValueError, RuntimeError, NotImplementedError, OSError, EOFError,
                            zipfile.BadZipFile, struct.error, zlib.error) as exc:
                        report.update(status="invalid_or_unsupported_studio_mesh", reason=str(exc))
                    else:
                        report.update(status="measured_render_mesh", **material_geometry,
                                      packed_phy_exists=stem + ".phy" in packing)
                reports.append(report)
        finally:
            if archive is not None:
                archive.close()
    return {"format": "source1_packed_static_model_measurements", "map_revision": bsp.revision,
            "pak_directory_status": pak_status, "source_unit_cm_nominal": HU_CM, "models": reports,
            "io": {"file_bytes": bsp.size, "adapter_bytes_read": bsp.touched}}
