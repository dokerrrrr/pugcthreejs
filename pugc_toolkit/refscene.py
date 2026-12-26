"""Read-only, game-coordinate triangle reference IR. Never serializes geometry to PUGC."""

from __future__ import annotations

from collections import Counter
import gzip
import hashlib
import json
import math
from pathlib import Path

from .resources import file_sha256
from .ugc_storage import atomic_write, output_paths

SCHEMA = "pugc.reference/1"
MAX_TRIS, MAX_VERTS, MAX_PARTS = 750_000, 1_500_000, 65_536
MAX_IR_BYTES = 256 * 1024 * 1024
EXTENSIONS = (".obj", ".stl", ".gltf", ".glb", ".dae", ".fbx", ".vmf", ".map", ".bsp")


def numpy():
    try:
        import numpy as np

        return np
    except ModuleNotFoundError as exc:
        from .cli_protocol import CliError, RESOURCE

        raise CliError(
            RESOURCE,
            "reference_dependencies_missing",
            "Reference geometry requires NumPy.",
            "Install pubg-ugc-toolkit[geometry].",
        ) from exc


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf8")


def _finite_vec(value, length, name):
    np = numpy()
    a = np.asarray(value, dtype=float)
    if a.shape != (length,) or not np.isfinite(a).all():
        raise ValueError(f"{name} requires {length} finite numbers")
    return a


def _obb(vertices):
    """Minimum-area XY rectangle on the convex hull; bounded angular sampling for huge hulls."""
    np = numpy()
    a = np.unique(vertices[:, :2], axis=0)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    def half(points):
        chain = []
        for p in points:
            while len(chain) >= 2 and cross(chain[-2], chain[-1], p) <= 0:
                chain.pop()
            chain.append(p)
        return chain

    raw = a.tolist()
    hull = np.asarray(half(raw)[:-1] + half(raw[::-1])[:-1] or raw)
    edges = np.roll(hull, -1, axis=0) - hull
    angles = np.unique(
        np.round(np.mod(np.arctan2(edges[:, 1], edges[:, 0]), math.pi / 2), 9)
    )
    sampled = len(angles) > 128
    if sampled:
        angles = angles[np.linspace(0, len(angles) - 1, 128, dtype=int)]
    best = None
    for angle in angles:
        c, s = math.cos(angle), math.sin(angle)
        basis = np.array([[c, s], [-s, c]])
        points = hull @ basis.T
        low, high = points.min(0), points.max(0)
        dims = high - low
        key = (round(float(dims.prod()), 5), round(max(dims), 7), float(angle))
        if best is None or key < best[0]:
            best = key, (low + high) / 2 @ basis, dims, angle
    _, ctr, dims, angle = best
    if dims[1] > dims[0]:
        dims = dims[::-1]
        angle += math.pi / 2
    zlo, zhi = np.min(vertices[:, 2]), np.max(vertices[:, 2])
    yaw = (math.degrees(angle) + 90) % 180 - 90
    if abs(yaw - 90) < 1e-6 or abs(yaw + 90) < 1e-6:
        yaw = -90.0
    return {
        "center_cm": [*ctr.round(5).tolist(), round(float((zhi + zlo) / 2), 5)],
        "size_cm": [*dims.round(5).tolist(), round(float(zhi - zlo), 5)],
        "yaw_deg": round(yaw, 6),
        "method": "hull_edge_sample" if sampled else "hull_min_area",
    }


def _component_faces(vertices, faces, split, *, with_source_indices=False):
    """Weld exact canonical points, then split edge-connected triangles; keep named material boundary."""
    np = numpy()
    vertices, inverse = np.unique(vertices, axis=0, return_inverse=True)
    faces = inverse[faces]
    areas = np.cross(
        vertices[faces[:, 1]] - vertices[faces[:, 0]],
        vertices[faces[:, 2]] - vertices[faces[:, 0]],
    )
    use = np.linalg.norm(areas, axis=1) > 1e-8
    dropped = int((~use).sum())
    faces = faces[use]
    if not len(faces):
        return [], dropped
    components = [None]
    if split and len(faces) > 1:
        # Sparse connectivity without quadratic adjacency; each corner belongs to only a few edges.
        parent = list(range(len(faces)))

        def find(i):
            while i != parent[i]:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        owner = {}
        for i, (a, b, c) in enumerate(faces.tolist()):
            for e, f in ((a, b), (b, c), (c, a)):
                k = (min(e, f), max(e, f))
                prev = owner.setdefault(k, i)
                if prev != i:
                    r, t = find(i), find(prev)
                    if r != t:
                        parent[max(r, t)] = min(r, t)
        bucket = {}
        for i in range(len(faces)):
            bucket.setdefault(find(i), []).append(i)
        components = list(bucket.values())
    source_indices = np.flatnonzero(use) if with_source_indices else None
    result = []
    for component in components:
        f = faces if component is None else faces[component]
        idx, remap = np.unique(f.ravel(), return_inverse=True)
        entry = (vertices[idx], remap.reshape(-1, 3))
        if with_source_indices:
            entry += (source_indices if component is None else source_indices[component],)
        result.append(entry)
    return result, dropped


def _attach_mtl(data, path, *, raw=None):
    """Only interpret explicitly supplied color metadata. Never load maps or follow an MTL path."""
    path = Path(path)
    size = path.stat().st_size if raw is None else len(raw)
    if path.suffix.lower() != ".mtl" or size > 2 * 1024 * 1024:
        raise ValueError("Use one explicitly chosen .mtl file up to 2 MiB.")
    materials = {}
    cur = None
    mtl_text = path.read_text(encoding="utf-8-sig") if raw is None else raw.decode("utf-8-sig")
    for line in mtl_text.splitlines():
        fields = line.partition("#")[0].split()
        if not fields:
            continue
        cmd = fields[0].lower()
        args = fields[1:]
        if cmd == "newmtl":
            name = " ".join(args)
            if not name or len(materials) >= 4096 or name in materials:
                raise ValueError(
                    "Invalid/duplicate material name or more than 4096 materials."
                )
            cur = {"material_name": name, "texture_present": False}
            materials[name] = cur
        elif cur is not None:
            if (
                cmd == "kd"
                and len(args) == 3
                and args[0].lower() not in ("spectral", "xyz")
            ):
                rgb = [float(x) for x in args]
                if not all(math.isfinite(x) for x in rgb):
                    raise ValueError("MTL Kd coefficients must be finite.")
                cur.update(
                    diffuse_rgb=rgb,
                    diffuse_space="Wavefront Kd; transfer function unspecified",
                )
            elif cmd == "map_kd":
                cur["texture_present"] = True
    matched = 0
    for part in data["parts"]:
        if part["material"] in materials:
            part["appearance"] = materials[part["material"]].copy()
            matched += 1
    data["warnings"].append(
        f"Explicit MTL matched {matched}/{len(data['parts'])} adapter material groups. No texture images loaded."
    )
    sha = file_sha256(path) if raw is None else hashlib.sha256(raw).hexdigest()
    return {"name": path.name, "sha256": sha, "kind": "explicit_mtl"}


def _alignment_frame(scale, up, source_origin, origin_cm, yaw_deg, mirror_x):
    np = numpy()
    orig, dst = (
        _finite_vec(source_origin, 3, "source origin"),
        _finite_vec(origin_cm, 3, "game origin"),
    )
    angle = math.radians(float(yaw_deg))
    if not math.isfinite(angle):
        raise ValueError("yaw must be finite")
    # Proper rotations to Z up. Y maps (x,y,z)->(x,-z,y); X maps (x,y,z)->(y,z,x).
    mat = np.array(
        {
            "Z": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            "Y": [[1, 0, 0], [0, 0, -1], [0, 1, 0]],
            "X": [[0, 1, 0], [0, 0, 1], [1, 0, 0]],
        }[up],
        dtype=float,
    )
    if mirror_x:
        mat[0] *= -1
    c, s = math.cos(angle), math.sin(angle)
    mat = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]) @ mat * scale
    return orig, dst, mat


def source1_frame(path, *, units_cm=None, up_axis=None, source_origin=(0,0,0),
                  origin_cm=(0,0,0), yaw_deg=0., mirror_x=False, split=False, **_):
    """Identity + alignment only for deciding a *specified* visual ROI.
    Not a geometry IR and no implied full-world materialization."""
    from .refvbsp import _Bsp, _pak_index, _embedded_nav, stream_size, HU_CM
    path = Path(path)
    scale, up = HU_CM if units_cm is None else units_cm, up_axis or "Z"
    if not math.isfinite(scale) or scale <= 0 or up not in ("X", "Y", "Z"):
        raise ValueError("Invalid reference scale or up axis.")
    orig, dst, _frame = _alignment_frame(scale, up, source_origin, origin_cm, yaw_deg, mirror_x)
    with path.open("rb") as stream:
        size = stream_size(stream)
        bsp = _Bsp(stream, size)
        archive, packing, _status = _pak_index(bsp)
        try:
            nav = _embedded_nav(archive, packing, path.stem, bsp)
        finally:
            if archive is not None: archive.close()
    return {"source":{"name":path.name,"sha256":file_sha256(path)},
            "alignment":{"up":up,"unit_cm":scale,"origin_cm":dst.tolist(),"source_origin":orig.tolist(),
                         "yaw_deg":yaw_deg,"mirror_x":bool(mirror_x),"split_edge_islands":bool(split)},
            "level_evidence":{"format":"source1_vbsp21", "io":{"file_bytes":size},
                              **({"embedded_nav":nav} if nav else {})}}


def build(
    path,
    *,
    units_cm=None,
    up_axis=None,
    source_origin=(0, 0, 0),
    origin_cm=(0, 0, 0),
    yaw_deg=0,
    mirror_x=False,
    split=True,
    material_file=None,
    model_files=None,
    packed_models=None,
    packed_roi=None,
    packed_roi_context_cm=None,
    packed_roi_preset=None,
    _adapter_data=None,
    _source_digest=None,
    _surface_hook=None,
    _material_bytes=None,
    _visual_scope_cm=None,
    _local_model_roots=(),
):
    np = numpy()
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in EXTENSIONS:
        raise ValueError(
            "Unsupported reference extension. Use an advertised adapter; pictures use reference image."
        )
    if path.stat().st_size > MAX_IR_BYTES and ext != ".bsp":
        raise ValueError(
            "Reference exceeds the 256 MiB per-file import limit; export a region first."
        )
    if ext in (".map", ".vmf", ".bsp"):
        from .reflevel import read_level as reader
    else:
        from .refmesh import read_mesh as reader
    if model_files and ext not in (".vmf",".bsp"):
        raise ValueError("Explicit Source model evidence files are for VMF and supported VBSP only.")
    if (packed_models or packed_roi is not None) and (ext != ".bsp" or _adapter_data is not None):
        raise ValueError("Packed model selection requires a direct Source 1 VBSP21 input.")
    if packed_roi is not None and packed_models:
        raise ValueError("Choose either exact packed model names or a packed ROI, not both.")
    if (packed_roi_context_cm is not None or packed_roi_preset is not None) and packed_roi is None:
        raise ValueError("Packed ROI context/preset requires a packed ROI.")
    if packed_roi_preset not in (None,"standard","expanded","creator","creator-views"):
        raise ValueError("Packed ROI preset must be standard, expanded, creator, or creator-views.")
    roi_options = None
    if packed_roi is not None:
        from .refvbsp import HU_CM
        roi = _finite_vec(packed_roi, 6, "packed ROI in game centimeters")
        context = 250. if packed_roi_context_cm is None else float(packed_roi_context_cm)
        if not math.isfinite(context) or not 0 <= context <= 1500 or not np.all(roi[:3]<roi[3:]):
            raise ValueError("Packed ROI must have positive extents; context must be 0..1500 cm.")
        scale = HU_CM if units_cm is None else units_cm
        up = "Z" if up_axis is None else up_axis
        if not math.isfinite(scale) or scale <= 0 or up not in ("X","Y","Z"):
            raise ValueError("Invalid packed ROI source scale or up-axis.")
        orig, dst, mat = _alignment_frame(scale, up, source_origin, origin_cm, yaw_deg, mirror_x)
        roi_options = {"bounds_cm": roi.tolist(), "context_cm": context, "preset":packed_roi_preset or "standard",
                       "source_origin": orig.tolist(), "game_origin": dst.tolist(),
                       "matrix_cm": mat.tolist()}
    if _visual_scope_cm is not None:
        if not roi_options or _surface_hook is None:
            raise ValueError("A visual world scope requires direct VBSP ROI import with surfaces.")
        scope = _finite_vec(_visual_scope_cm, 6, "visual world scope")
        if not np.all(scope[:3] < scope[3:]):
            raise ValueError("Invalid source visual scope.")
        roi_options.update(world_scope_cm=scope.tolist(), ir_limits={
            "triangles": MAX_TRIS, "vertices": MAX_VERTS, "parts": MAX_PARTS})
    if _local_model_roots:
        if not roi_options:
            raise ValueError("Local studio model roots require a direct BSP ROI.")
        roi_options["local_model_roots"] = _local_model_roots
    data = (_adapter_data if _adapter_data is not None else
            reader(path, model_files=model_files, packed_models=packed_models, packed_roi=roi_options, _surfaces=_surface_hook is not None)
            if model_files or packed_models or roi_options else reader(path))
    dependencies = []
    if material_file is not None:
        if ext != ".obj":
            raise ValueError("--mtl is only for OBJ materials.")
        dependencies.append(_attach_mtl(data, material_file, raw=_material_bytes))
    scale = data.get("units_cm") if units_cm is None else units_cm
    up = data.get("up_axis") if up_axis is None else up_axis
    if scale is None or not math.isfinite(scale) or scale <= 0:
        raise ValueError(
            "Unknown or invalid physical units: measure a feature, then supply positive --unit-cm (cm/source unit)."
        )
    if up not in ("X", "Y", "Z"):
        raise ValueError(
            "Unknown up axis; supply --up X, Y or Z after checking the source."
        )
    orig, dst, mat = _alignment_frame(scale, up, source_origin, origin_cm, yaw_deg, mirror_x)
    rows, vcount, fcount, dropped = [], 0, 0, 0
    for i, part in enumerate(data["parts"]):
        raw_v = np.asarray(part["vertices"], dtype=float)
        raw_f = np.asarray(part["faces"])
        if not len(raw_f):
            continue
        if (
            raw_v.ndim != 2
            or raw_v.shape[1] != 3
            or not len(raw_v)
            or not np.isfinite(raw_v).all()
        ):
            raise ValueError(f"Invalid source vertices in part {i}")
        if (
            raw_f.ndim != 2
            or raw_f.shape[1] != 3
            or raw_f.dtype.kind not in "iu"
            or raw_f.min() < 0
            or raw_f.max() >= len(raw_v)
        ):
            raise ValueError(f"Invalid triangle indices in part {i}")
        vcount += len(raw_v)
        fcount += len(raw_f)
        if vcount > MAX_VERTS or fcount > MAX_TRIS:
            raise ValueError(
                "Reference exceeds 750k source triangles or 1.5M vertices; export a region first."
            )
        verts = ((raw_v - orig) @ mat.T + dst).round(5)
        if not np.isfinite(verts).all() or np.max(np.abs(verts)) > 1e10:
            raise ValueError(
                "Unreasonable transformed cm coordinates; check units and origin."
            )
        groups, skipped = _component_faces(
            verts, raw_f[:, ::-1] if mirror_x else raw_f, split,
            with_source_indices=_surface_hook is not None,
        )
        dropped += skipped
        for subid, component in enumerate(groups):
            v, f = component[:2]
            if len(rows) >= MAX_PARTS:
                raise ValueError("Too many islands; reduce scope or try --keep-groups.")
            normals = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
            areas2 = np.linalg.norm(normals, axis=1)
            flatness = np.abs(normals[:, 2]) / areas2
            total = areas2.sum()
            role = f"r{len(rows) + 1:05}"
            if _surface_hook is not None:
                _surface_hook(part, role, v, f, component[2])
            rows.append(
                {
                    "id": role,
                    "name": str(part["name"])[:240],
                    "material": str(part["material"])[:240],
                    **(
                        {"appearance": part["appearance"]}
                        if part.get("appearance")
                        else {}
                    ),
                    "source_group": i,
                    "island": subid,
                    "bounds_cm": [v.min(0).tolist(), v.max(0).tolist()],
                    "obb": _obb(v),
                    "area_m2": round(float(total / 20000), 7),
                    "area_fraction": {
                        "horizontal": round(
                            float(areas2[flatness > 0.95].sum() / total), 5
                        ),
                        "vertical": round(
                            float(areas2[flatness < 0.15].sum() / total), 5
                        ),
                    },
                    "vertices_cm": v.tolist(),
                    "faces": f.tolist(),
                }
            )
    if not rows:
        raise ValueError("No measured non-degenerate triangles in this reference.")
    warnings = list(data.get("warnings", []))
    if up_axis is not None and data.get("up_axis") and up_axis != data["up_axis"]:
        warnings.append(
            "Explicit up-axis overrides the adapter output axis, not a pre-conversion authoring axis."
        )
    if (
        units_cm is not None
        and data.get("units_cm")
        and not math.isclose(units_cm, data["units_cm"])
    ):
        warnings.append(
            "Explicit unit-cm differs from the adapter-reported physical scale."
        )
    if dropped:
        warnings.append(f"Dropped {dropped} zero-area triangles.")
    bounds = np.array([r["bounds_cm"] for r in rows])
    result = {
        "schema": SCHEMA,
        "space": "game XYZ cm; Z up; source is reference only",
        "source": {
            "name": path.name,
            "sha256": file_sha256(path) if _source_digest is None else _source_digest,
            "format": ext[1:],
            "explicit_material_files": dependencies,
            "adapter_unit_cm": data.get("units_cm"),
            "adapter_up": data.get("up_axis"),
        },
        "alignment": {
            "unit_cm": scale,
            "up": up,
            "origin_cm": dst.tolist(),
            "source_origin": orig.tolist(),
            "yaw_deg": yaw_deg,
            "mirror_x": bool(mirror_x),
            "split_edge_islands": bool(split),
        },
        "bounds_cm": [bounds[:, 0].min(0).tolist(), bounds[:, 1].max(0).tolist()],
        "warnings": warnings,
        "parts": rows,
    }
    if data.get("level_evidence"):
        result["level_evidence"] = data["level_evidence"]
        result["level_evidence_sha256"] = hashlib.sha256(encoded(data["level_evidence"])).hexdigest()
    result["geometry_sha256"] = hashlib.sha256(encoded(rows)).hexdigest()
    return result


def write_ref(ref, path, *, inputs):
    (path,) = output_paths([path], inputs=inputs)
    data = encoded(ref)
    if len(data) > MAX_IR_BYTES:
        raise ValueError("Expanded reference exceeds 256 MiB; export a region.")
    atomic_write(path, gzip.compress(data, mtime=0) if path.suffix == ".gz" else data)


def read_ref(path):
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as stream:
        data = stream.read(MAX_IR_BYTES + 1)
    if len(data) > MAX_IR_BYTES:
        raise ValueError("Reference IR exceeds 256 MiB.")
    ref = json.loads(data)
    if (
        not isinstance(ref, dict)
        or ref.get("schema") != SCHEMA
        or not isinstance(ref.get("parts"), list)
        or not 1 <= len(ref["parts"]) <= MAX_PARTS
    ):
        raise ValueError("Expected a pugc.reference/1 document from reference import.")
    if hashlib.sha256(encoded(ref["parts"])).hexdigest() != ref.get("geometry_sha256"):
        raise ValueError(
            "Reference part content changed; re-import the correct source."
        )
    if ("level_evidence" in ref or "level_evidence_sha256" in ref) and (
        "level_evidence" not in ref or hashlib.sha256(encoded(ref["level_evidence"])).hexdigest()!=ref.get("level_evidence_sha256")):
        raise ValueError("Reference level evidence changed; repeat reference import.")
    return ref


def summary(ref):
    parts = ref["parts"]
    mats = Counter(p["material"] for p in parts)
    return {
        k: ref[k]
        for k in (
            "schema",
            "source",
            "geometry_sha256",
            "bounds_cm",
            "alignment",
            "warnings",
        )
    } | {
        **({"level_coverage": ref["level_evidence"].get("counts",{}),
            "level_evidence": "ref.level_evidence retains instance status, source-space transforms and measured/unknown dependencies"}
            if "level_evidence" in ref else {}),
        "part_count": len(parts),
        "triangles": sum(len(p["faces"]) for p in parts),
        "material_count": len(mats),
        "top_materials": mats.most_common(10),
    }


def browse(ref, *, part=None, region=None, offset=0, limit=12):
    np = numpy()
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("limit must be 1–100 and offset >=0")
    all_rows = ref["parts"]
    selected = all_rows
    if region is not None:
        r = _finite_vec(region, 6, "region")
        if np.any(r[:3] > r[3:]):
            raise ValueError("region min must not exceed max")
        selected = [
            p
            for p in selected
            if np.all(np.asarray(p["bounds_cm"][0]) <= r[3:])
            and np.all(np.asarray(p["bounds_cm"][1]) >= r[:3])
        ]
    if part:
        selected = [p for p in selected if p["id"] == part]
        if not selected:
            raise ValueError(f"No matching part {part} in the region")

    def card(p):
        return (
            {
                k: p[k]
                for k in (
                    "id",
                    "name",
                    "material",
                    "source_group",
                    "island",
                    "obb",
                    "bounds_cm",
                    "area_m2",
                    "area_fraction",
                )
            }
            | ({"appearance": p["appearance"]} if p.get("appearance") else {})
            | {"triangles": len(p["faces"])}
        )

    result = {
        "total_matching": len(selected),
        "offset": offset,
        "next_offset": offset + limit if offset + limit < len(selected) else None,
        "parts": [card(p) for p in selected[offset : offset + limit]],
    }
    if part:
        a = selected[0]
        ba = np.asarray(a["bounds_cm"])

        def rel(p):
            bb = np.asarray(p["bounds_cm"])
            gap = np.maximum(0, np.maximum(ba[0] - bb[1], bb[0] - ba[1]))
            return {
                "id": p["id"],
                "box_gap_cm": round(float(np.linalg.norm(gap)), 4),
                "center_delta_cm": (
                    np.asarray(p["obb"]["center_cm"]) - a["obb"]["center_cm"]
                )
                .round(3)
                .tolist(),
            }

        near = sorted(
            (rel(p) for p in all_rows if p is not a),
            key=lambda d: (
                d["box_gap_cm"],
                sum(c * c for c in d["center_delta_cm"]),
                d["id"],
            ),
        )
        result["nearby_bounds_not_contacts"] = near[:8]
    return result


def probe(ref, point, axis="Z"):
    """Line-of-sight intersections on actual triangles (not bounding hulls). point is in the other axes."""
    np = numpy()
    axis = "XYZ".index(axis)
    others = [i for i in range(3) if i != axis]
    q = _finite_vec(point, 2, "probe coordinates")
    hits = []
    for p in ref["parts"]:
        b = np.asarray(p["bounds_cm"])[:, others]
        if np.any(q < b[0] - 1e-7) or np.any(q > b[1] + 1e-7):
            continue
        t = np.asarray(p["vertices_cm"])[p["faces"]]
        a = t[:, 0]
        e = t[:, 1] - a
        f = t[:, 2] - a
        u, v = others
        d = e[:, u] * f[:, v] - e[:, v] * f[:, u]
        dx, dy = q[0] - a[:, u], q[1] - a[:, v]
        s = np.divide(
            dx * f[:, v] - dy * f[:, u], d, out=np.zeros(len(d)), where=abs(d) > 1e-9
        )
        h = np.divide(
            e[:, u] * dy - e[:, v] * dx, d, out=np.zeros(len(d)), where=abs(d) > 1e-9
        )
        mask = (abs(d) > 1e-9) & (s >= -1e-8) & (h >= -1e-8) & (s + h <= 1 + 1e-8)
        zs = a[:, axis] + s * e[:, axis] + h * f[:, axis]
        hits.extend((float(k), p["id"]) for k in np.unique(zs[mask].round(4)))
    hits.sort()
    return {
        "axis": "XYZ"[axis],
        "other_axes": "".join("XYZ"[i] for i in others),
        "point_cm": q.tolist(),
        "count": len(hits),
        "hits": [{"at_cm": v, "id": p} for v, p in hits[:128]],
        "truncated": len(hits) > 128,
        "coverage": "all imported triangles, two-sided; coplanar triangles excluded, not game collision",
    }
