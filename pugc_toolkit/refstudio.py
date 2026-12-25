"""Bounded diagnostic topology for Source 1 static MDL/VVD/VTX triples.

Layouts follow Valve's public studio.h and optimize.h; the MDL49 VTX
tessellation fields are carried in the group/strip headers but are not rendered.
This reads static root-LOD triangle indices, never PHY collision geometry.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import math
import struct

from .reflevel import _cross, _position, _sub


_MAX_ROWS = 200_000
_MAX_TRIANGLES = 160_000


def _need(ok, message):
    if not ok:
        raise ValueError(message)


def _range(raw, start, count, stride=1, limit=_MAX_ROWS):
    _need(0 <= count <= limit and 0 <= start <= len(raw) - count * stride,
          "Source studio record range outside file or budget")
    return range(start, start + count * stride, stride)


def _at(raw, fmt, offset):
    record = struct.Struct(fmt)
    _range(raw, offset, 1, record.size)
    return record.unpack_from(raw, offset)


def _text(raw, start):
    _range(raw, start, 1)
    end = raw.find(b"\0", start, min(len(raw), start + 513))
    _need(end >= 0, "invalid studio material name")
    return raw[start:end].decode("utf-8", errors="replace")


def _bounds(points):
    iterator = iter(points)
    first = next(iterator)
    lo, hi = list(first), list(first)
    for point in iterator:
        for i, value in enumerate(point):
            lo[i], hi[i] = min(lo[i], value), max(hi[i], value)
    return [lo, hi]


def _vvd(raw, checksum, *, with_uv=False):
    magic, version, actual, lod_count, *arr = _at(raw, "<4s15I", 0)
    lod_sizes, (fix_count, fix_start, verts_start, tangents) = arr[:8], arr[8:]
    count = lod_sizes[0]
    _need((magic, version, actual) == (b"IDSV", 4, checksum) and 1 <= lod_count <= 8,
          "VVD version or checksum does not match the MDL")
    _need(all(0 <= lo <= hi <= count for lo, hi in zip(lod_sizes[1:lod_count], lod_sizes[:lod_count-1])),
          "invalid VVD LOD sizes")
    _need(0 < count <= _MAX_ROWS and 64 <= verts_start <= len(raw) - count * 48,
          "invalid VVD vertex table")
    _need(not tangents or verts_start + count * 48 <= tangents <= len(raw),
          "invalid VVD tangent table")
    vertices = [(_position(fields[:3]), _position(fields[3:]))
                for off in _range(raw, verts_start, count, 48)
                for fields in [_at(raw, "<6f", off + 16)]]
    if with_uv:
        uv = [_at(raw, "<2f", off + 40) for off in _range(raw, verts_start, count, 48)]
        _need(all(math.isfinite(x) and abs(x) < 1e7 for p in uv for x in p), "invalid compiled VVD texture coordinates")
        vertices = [(*p, u) for p, u in zip(vertices, uv)]
    if not fix_count:
        return vertices
    _need(64 <= fix_start <= verts_start - fix_count * 12, "invalid VVD fixup table")
    # For root LOD the fixup includes every vertex exactly once, but may reorder.
    order = []
    for off in _range(raw, fix_start, fix_count, 12):
        lod, source, length = _at(raw, "<3I", off)
        _need(lod < lod_count and source + length <= count and len(order) + length <= count,
              "invalid VVD vertex fixup")
        order.extend(range(source, source + length))
    _need(len(order) == len(set(order)) == count, "VVD root fixups are not a permutation")
    return [vertices[i] for i in order]


def _material_table(mdl):
    n, p = _at(mdl, "<2i", 204)
    return [_text(mdl, data + _at(mdl, "<i", data)[0])
            for data in _range(mdl, p, n, 64, 8192)]


def _material_dirs(mdl):
    # studiohdr_t::pCdtexture: offsets to NUL-terminated strings, absolute
    # relative to the MDL header (not relative to the directory table).
    count, start = _at(mdl, "<2i", 212)
    if not count:
        return []
    return [_text(mdl, _at(mdl, "<i", pos)[0]) for pos in _range(mdl, start, count, 4, 64)]


def studio_material_candidates(name, dirs):
    """Only authored directories, in order. No global basename or guessed model path."""
    from .source_paths import canon
    raw = canon(name)
    if raw is None:
        return []
    raw = raw.removesuffix(".vmt")
    result = []
    for d in dirs or [""]:
        path = d.replace("\\", "/").strip("/")
        item = canon((path + "/" if path else "") + raw)
        if item and item not in result:
            result.append(item)
    # Some studio labels already include a complete material path.
    if "/" in raw and raw not in result:
        result.append(raw)
    return result


def _mesh_indices(vtx, mesh, version, mesh_vertex_count, charge):
    count, offset, _flags = _at(vtx, "<iiB", mesh)
    charge(count)
    group_stride, strip_stride = (33, 35) if version == 49 else (25, 27)
    for group in _range(vtx, mesh + offset, count, group_stride, 1024):
        num_v, vo, num_i, io, num_s, so, _flags = _at(vtx, "<6iB", group)
        charge(num_v, num_i, num_s)
        vertices = [_at(vtx, "<H", p + 4)[0] for p in _range(vtx, group + vo, num_v, 9)]
        _need(all(v < mesh_vertex_count for v in vertices), "VTX mesh vertex outside the MDL vertex span")
        ind = [_at(vtx, "<H", p)[0] for p in _range(vtx, group + io, num_i, 2, 3*_MAX_ROWS)]
        _need(all(v < len(vertices) for v in ind), "VTX strip-group index outside the vertex array")
        for strip in _range(vtx, group + so, num_s, strip_stride, 4096):
            size, first, size_v, first_v, _bones, flags = _at(vtx, "<4ihB", strip)
            charge(size)
            _need(0 <= first <= len(ind) - size and 0 <= first_v <= len(vertices) - size_v
                  and size >= 0 and size_v >= 0, "VTX strip outside the strip group")
            selected = ind[first:first+size]
            _need(all(first_v <= v < first_v + size_v for v in selected),
                  "VTX strip indexes vertices outside its declared span")
            result = [vertices[v] for v in selected]
            if flags == 1:  # explicit triangle list
                _need(not len(result) % 3, "VTX triangle list has a partial triangle")
                yield from zip(result[::3], result[1::3], result[2::3])
            elif flags == 2:  # alternating winding on a triangle strip
                for i in range(len(result) - 2):
                    a, b, c = result[i:i+3]
                    yield (b, a, c) if i % 2 else (a, b, c)
            else:
                raise ValueError("unsupported VTX strip encoding")


def _mesh_triangles(mdl, vtx, version, checksum, v_count, skin):
    vtx_ver, vtx_sum, lods, _material_replacements, bodies, body_start = (
        _at(vtx, "<i", 0)[0], *_at(vtx, "<5I", 16))
    _need(vtx_ver == 7 and vtx_sum == checksum and 1 <= lods <= 8,
          "VTX version or checksum does not match the MDL")
    mdl_bodies, mdl_start = _at(mdl, "<2i", 232)
    _need(0 < mdl_bodies == bodies <= 128, "VTX and MDL body part tables differ")
    labels = _material_table(mdl)
    nskinref, nskins, skin_start = _at(mdl, "<3i", 220)
    if nskins:
        _need(0 <= skin < nskins <= 4096 and 0 < nskinref <= 8192, "MDL skin index outside authored table")
        _range(mdl, skin_start, nskins*nskinref, 2, _MAX_ROWS)
        resolved = [_at(mdl, "<H", skin_start + 2*(skin*nskinref + i))[0] for i in range(nskinref)]
    else:
        _need(skin == 0, "non-default skin requested without a skin table")
        resolved = list(range(len(labels)))
    refs = []
    remaining = 2_000_000

    def charge(*counts):
        nonlocal remaining
        _need(all(x >= 0 for x in counts), "negative studio work count")
        remaining -= sum(counts)
        _need(remaining >= 0, "studio model exceeds topology work budget")

    for vb, mb in zip(_range(vtx, body_start, bodies, 8), _range(mdl, mdl_start, bodies, 16)):
        v_models, v_model_offset = _at(vtx, "<2i", vb)
        _, m_models, _base, m_model_offset = _at(mdl, "<4i", mb)
        _need(0 < v_models == m_models <= 128, "VTX and MDL body variant tables differ")
        # Body 0 is authored default; sprp has no adjustable body-group field.
        vm, mm = vb + v_model_offset, mb + m_model_offset
        _range(vtx, vm, v_models, 8, 128)
        _range(mdl, mm, m_models, 148, 128)
        nmesh, moff, size, voff = _at(mdl, "<4i", mm + 72)
        offset0 = voff // 48
        _need(voff >= 0 and voff % 48 == 0 and 0 <= size <= v_count - offset0,
              "MDL model vertices outside the root VVD table")
        model_lods, v_lod = _at(vtx, "<2i", vm)
        _need(0 < model_lods <= lods, "VTX zero or excessive model LOD count")
        vl = vm + v_lod
        _range(vtx, vl, model_lods, 12, 8)
        vc, v_mesh = _at(vtx, "<2i", vl)
        _need(0 <= nmesh == vc <= 4096, "VTX root LOD and MDL mesh tables differ")
        charge(nmesh)
        for mg, vg in zip(_range(mdl, mm + moff, nmesh, 116, 4096),
                          _range(vtx, vl + v_mesh, nmesh, 9, 4096)):
            slot, _, count, start = _at(mdl, "<4i", mg)
            _need(0 <= count <= size and 0 <= start <= size - count, "MDL mesh span outside model")
            _need(0 <= slot < len(resolved) and 0 <= resolved[slot] < len(labels), "invalid MDL material binding")
            material = labels[resolved[slot]]
            for face in _mesh_indices(vtx, vg, version, count, charge):
                refs.append((tuple(offset0 + start + i for i in face), material))
                _need(len(refs) <= _MAX_TRIANGLES, "studio model exceeds diagnostic triangle budget")
    _need(bool(refs), "no LOD0 render triangles found")
    return refs


def _components(vertices, faces, max_components):
    """Weld exactly coincident points, audit triangle-edge connectivity, not PHY."""
    point_ids = {}
    by_face = set()
    unique = []
    degenerate = duplicate = 0
    for tri, material in faces:
        points = tuple(vertices[i] for i in tri)
        cross = _cross(_sub(points[1], points[0]), _sub(points[2], points[0]))
        area = math.sqrt(sum(x*x for x in cross)) / 2
        if not area:
            degenerate += 1
            continue
        welded = tuple(point_ids.setdefault(p, len(point_ids)) for p in points)
        key = tuple(sorted(welded))
        if key in by_face:
            duplicate += 1
            continue
        by_face.add(key)
        unique.append((welded, material, area))
    _need(bool(unique), "only degenerate studio triangles")
    points = list(point_ids)
    parent = list(range(len(unique)))
    edges = {}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, ((a, b, c), label, area) in enumerate(unique):
        for x, y in ((a, b), (b, c), (c, a)):
            edge = (min(x, y), max(x, y))
            first, n = edges.get(edge, (i, 0))
            edges[edge] = first, n+1
            ra, rb = root(first), root(i)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
    stats = defaultdict(lambda: [0, 0., 0, 0, set(), Counter()])
    for i, (verts, label, area) in enumerate(unique):
        dest = stats[root(i)]
        dest[0] += 1
        dest[1] += area
        dest[4].update(verts)
        dest[5][label] += 1
    for first, n in edges.values():
        dest = stats[root(first)]
        if n == 1:
            dest[2] += 1
        elif n > 2:
            dest[3] += 1
    selected = sorted(stats.items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[0]))[:max_components]
    components = [
        {"local_bounds_source": _bounds(points[j] for j in ids), "triangle_count": n,
         "area_source_units2": area, "boundary_edge_count": boundary, "nonmanifold_edge_count": nonmanifold,
         "closed_by_edge_incidence": boundary == nonmanifold == 0, "materials": dict(sorted(labels.items()))}
        for _, (n, area, boundary, nonmanifold, ids, labels) in selected
    ]
    return {
        "kind": "studio_lod0_render_triangle_bounds",
        "local_bounds_source": _bounds(points), "triangle_count": len(unique),
        "vertex_count_after_exact_weld": len(points), "degenerate_triangles": degenerate,
        "duplicate_triangles": duplicate, "component_count": len(stats),
        "boundary_edge_count": sum(row[2] for row in stats.values()),
        "nonmanifold_edge_count": sum(row[3] for row in stats.values()),
        "components": components, "components_omitted": len(stats) - len(components),
        "collision_solidity": "not_measured",
    }


def _decode(mdl, vvd, vtx, skin, *, with_uv=False):
    magic, version, checksum = _at(mdl, "<4s2I", 0)
    # Valve's published Studio_ConvertStudioHdrToNewVersion (studio.h) handles
    # pre-48 animation/cache fields only; these static root-LOD tables, VTX7
    # and VVD4 are independently checked before any geometry is emitted.
    _need(magic == b"IDST" and version in {44, 45, 46, 47, 48, 49} and _at(mdl, "<I", 76)[0] == len(mdl)
          and _at(mdl, "<I", 152)[0] & 0x10, "requires a supported static MDL44..49")
    _need(type(skin) is int and 0 <= skin <= 4095, "invalid skin index")
    vertices = _vvd(vvd, checksum, with_uv=with_uv)
    faces = _mesh_triangles(mdl, vtx, version, checksum, len(vertices), skin)
    provenance = dict(mdl_version=version, lod=0, skin=skin, body_selection="default_only",
                      asset_sha256={k: hashlib.sha256(v).hexdigest()
                                    for k, v in zip(("mdl", "vvd", "vtx"), (mdl, vvd, vtx))})
    return vertices, faces, provenance


def render_parts(mdl, vvd, vtx, *, skin=0, with_uv=False):
    """Return used root-LOD triangle positions, split on authored materials."""
    vertices, faces, evidence = _decode(mdl, vvd, vtx, skin, with_uv=with_uv)
    by_material = {}
    orientation = Counter()
    for tri, label in faces:
        va, vb, vc = [vertices[i] for i in tri]
        pa, pb, pc = va[0], vb[0], vc[0]
        normal = _cross(_sub(pb, pa), _sub(pc, pa))
        if not any(normal):
            orientation["degenerate_omitted"] += 1
            continue
        # Orient the decoded triangle against its compiled vertex normals
        # (rather than assuming a particular API's culling winding).
        align = sum(normal[i]*(va[1][i]+vb[1][i]+vc[1][i]) for i in range(3))
        if align < 0:
            tri = (tri[0], tri[2], tri[1])
            orientation["vertex_normal_flip"] += 1
        elif align > 0:
            orientation["vertex_normal_aligned"] += 1
        else:
            orientation["compiled_index_order_retained"] += 1
        seen, vv, fs = by_material.setdefault(label, ({}, [], []))
        row = []
        for index in tri:
            if index not in seen:
                seen[index] = len(vv)
                vv.append(vertices[index][0])
            row.append(seen[index])
        fs.append(tuple(row))
    _need(bool(by_material), "no nondegenerate packed triangles")
    parts = [{"material": label, "vertices": vv, "faces": fs}
             for label, (_, vv, fs) in by_material.items()]
    dirs = _material_dirs(mdl)
    if dirs:
        for part in parts:
            part["material_candidates"] = studio_material_candidates(part["material"], dirs)
    if with_uv:
        for p in parts:
            indices = by_material[p["material"]][0]
            p["uv"] = [vertices[i][2] for i in indices]  # original studio indices, including UV seams
    evidence.update(kind="packed_lod0_mesh_vertex_bounds", provenance="explicit_embedded_static_studio_mesh",
                    local_bounds=_bounds(v for part in parts for v in part["vertices"]),
                    geometry_semantics="render triangles; not collision or animation",
                    orientation=dict(sorted(orientation.items())))
    return evidence, parts


def measure(mdl, vvd, vtx, *, skin=0, max_components=16):
    """Measure actual selected static-model triangles, without emitting those triangles."""
    _need(type(max_components) is int and 0 <= max_components <= 64, "invalid component limit")
    vertices, faces, provenance = _decode(mdl, vvd, vtx, skin)
    report = _components([v[0] for v in vertices], faces, max_components)
    return dict(report, **provenance)
