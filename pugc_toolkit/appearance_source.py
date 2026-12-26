"""Load actual external-model base color as read-only evidence in measured game space.

Nothing in this module imports textures or geometry into a native map. Source
triangles and the exact existing geometry IR are held in memory for matching and
diagnostic views. Texture comparisons are unlit level-0 base color, not a shader
reproduction. Asset filenames/resource identities are recorded; no network use.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import math
from pathlib import Path
from xml.etree.ElementTree import ParseError

from . import reflevel, refmesh, refscene
from .appearance_source_gltf import GltfAppearance, VISUAL_EXTENSIONS
from .appearance_source_level import LevelAppearance
from .appearance_source_models import SurfaceMaterial, SurfaceScene, SurfaceTexture, SurfaceTriangle
from .appearance_source_obj import ObjAppearance
from .appearance_source_resources import Resources, SurfaceResourceError, digest

SCHEMA = "pugc.reference-appearance/1"
MAX_SURFACE_TRIANGLES = 250_000
_MAX_VBSP_SURFACE_TRIANGLES = 400_000
_GEOMETRY_ONLY = {
    ".stl": "STL has no standard base texture or material; vendor-specific facet colors are not interpreted.",
    ".dae": "COLLADA bindings are reported as labels; effect graphs and UVs have not been interpreted.",
    ".fbx": "FBX bindings are reported as labels; embedded images, external textures and shader graphs are not interpreted.",
    ".vmf": "VMF brush sides have material labels; projected UVs and Source material shaders are not interpreted.",
    ".map": "MAP brush sides have material labels; texture projections and external game assets are not interpreted.",
}


def _vertices(rows):
    return tuple(tuple(float(n) for n in vertex) for vertex in rows)


def _uv(uvs, idx, mat, *, obj):
    if uvs is None or idx is None or any(i < 0 for i in idx):
        return None
    offset, scale, rot = mat.uv_transform
    c, s = math.cos(rot), math.sin(rot)
    out = []
    for i in idx:
        u, v = uvs[i][0] * scale[0], uvs[i][1] * scale[1]
        u, v = offset[0] + c * u - s * v, offset[1] + s * u + c * v
        if not math.isfinite(u) or not math.isfinite(v):
            return None
        out.append((u, 1 - v if obj else v))
    return tuple(out)


def material_evidence(material):
    texture = material.texture
    result = {
        "id": material.id, "name": material.name, "status": material.status, "reason": material.reason,
        "base_color_factor_linear": material.base_color_factor_linear,
        "alpha_mode": material.alpha_mode, "alpha_cutoff": material.alpha_cutoff,
        "double_sided": material.double_sided, "hints": material.hints,
    }
    if texture is not None:
        result["texture"] = {
            "origin": texture.origin, "name": texture.name, "sha256": texture.sha256,
            "width": texture.rgba.shape[1], "height": texture.rgba.shape[0],
            "color_space": "srgb_rgb_linear_alpha", "wrap_s": texture.wrap_s,
            "wrap_t": texture.wrap_t, "level_0_filter": texture.filter,
            "min_filter": texture.min_filter, "mag_filter": texture.mag_filter,
            "uv_set": material.uv_set, "source_uv_transform": material.uv_transform,
        }
    return result


def load_surface_scene(source, *, bundle_root=None, texture_files=None, obj_color_space=None,
                       units_cm=None, up_axis=None, source_origin=(0, 0, 0), origin_cm=(0, 0, 0),
                       yaw_deg=0, mirror_x=False, split=True, material_file=None) -> SurfaceScene:
    """Read local static surface evidence; dimensions in game cm. Never writes.

    Alignment parameters follow reference import, and role_key is its stable
    geometry-part ID for the same source+options. Inline glTF/GLB PNG/JPEG
    and supported EXT_texture_webp are decoded; external images and buffers
    are read only from a selected local bundle_root, or individual images from
    explicit name-to-path mappings in texture_files. For OBJ, optionally
    supply one material_file or a bundle containing its mtllib(s). Set
    obj_color_space='linear' or 'srgb' to interpret numeric MTL Kd; omitted
    means unknown. Sampler UVs use the top-left image convention and already
    include source texture transforms. Triangles with unsupported/missing color
    return None, not a fabricated flat color. IBSP46/BSP29 may pair authored
    base UVs with explicit local PNG/JPEG diffuse proxies keyed by shader or
    miptex name, not recovered game shader behavior. Source VBSP21 uses the same
    explicit proxy policy with authored texinfo. The remaining formats
    retain geometry/material labels with unknown or unsupported appearance.
    """
    path = Path(source)
    ext = path.suffix.lower()
    if ext not in refscene.EXTENSIONS:
        raise ValueError("Unsupported appearance source; see reference import formats.")
    if (material_file is not None or obj_color_space is not None) and ext != ".obj":
        raise ValueError("Explicit MTL and OBJ color space are only available for .obj sources.")
    if obj_color_space not in (None, "srgb", "linear"):
        raise ValueError("OBJ color space must be 'srgb' or 'linear'.")
    resources = Resources(bundle_root, texture_files)
    level = ext in (".map", ".vmf", ".bsp")
    level_bytes = reflevel._MAX_BSP_BYTES if ext == ".bsp" else reflevel._MAX_MAP_BYTES
    seek_bsp = ext == ".bsp" and reflevel.is_vbsp(path)
    tri_limit = _MAX_VBSP_SURFACE_TRIANGLES if seek_bsp else MAX_SURFACE_TRIANGLES
    raw = None if seek_bsp else (refmesh._file(path, level_bytes) if level else refmesh._file(path))
    source_digest = None if seek_bsp else digest(raw)  # refscene streams the full file for identity
    adapter, material_data = None, None
    notes = set()
    materials = {}
    if ext in (".gltf", ".glb"):
        def read_buffer(uri, length):
            from .appearance_source_resources import relative_name
            parts = relative_name(uri, uri=True)
            if not parts[-1].lower().endswith((".bin", ".glbin", ".glbuf")):
                raise SurfaceResourceError("blocked", "glTF geometry buffer extension not allowed")
            try:
                data, _, _ = resources.local(uri, path.parent, kind="geometry_buffer", cap=length, uri=True)
                return data
            except SurfaceResourceError as exc:
                raise ValueError(f"External glTF geometry buffer unavailable: {exc.reason}. Supply the local bundle or export GLB.") from exc
        try:
            adapter = refmesh._gltf(raw, path, surfaces=True, external_buffer=read_buffer,
                                    allowed_required=VISUAL_EXTENSIONS)
        except (KeyError, AttributeError, TypeError, OverflowError, RecursionError) as exc:
            raise ValueError("Malformed glTF geometry.") from exc
        material_data = GltfAppearance(adapter, path, resources)
        materials = material_data.materials
    elif ext == ".obj":
        adapter = refmesh._obj(raw, path.stem, surfaces=True)
        material_data = ObjAppearance(raw, adapter, path, material_file, resources, obj_color_space)
        materials = material_data.materials
    else:
        if level:
            adapter = reflevel.read_level(path, _raw=raw, _surfaces=ext == ".bsp")
            if ext == ".bsp":
                material_data = LevelAppearance(path, resources)
                materials = material_data.materials
        elif ext == ".stl":
            adapter = refmesh._stl(raw, path.stem)
        elif ext == ".dae":
            try:
                adapter = refmesh._collada(raw)
            except ParseError as exc:
                raise ValueError("Malformed COLLADA XML; no surface evidence extracted.") from exc
        else:
            adapter = refmesh._fbx(raw)
        if ext in _GEOMETRY_ONLY:
            notes.add(_GEOMETRY_ONLY[ext])

    np = refscene.numpy()
    tris = []
    coverage = defaultdict(lambda: {"triangles": 0, "area_cm2": 0.})
    by_role = {}
    unknown_alpha = 0
    corner_color_triangles = 0
    diffuse_proxy_triangles = 0

    def hook(part, role, v, f, raw_indices):
        nonlocal unknown_alpha, corner_color_triangles, diffuse_proxy_triangles
        if len(tris) + len(f) > tri_limit:
            raise ValueError(f"Reference appearance exceeds {tri_limit:,} triangles; export a smaller region.")
        if ext in (".glb", ".gltf"):
            corners = part["_gltf_corners"]
            material, uvs, colors = material_data.attrs(part, material_data.material(part["_gltf_material"]))
        elif ext == ".bsp":
            material, corners, uvs = material_data.attrs(part)
            colors = None
        elif ext == ".obj":
            corners, uvs, colors = part["_obj_corners"], material_data.uvs, None
            material = material_data.material(part["material"])
            if part["_obj_vertex_rgb_present"]:
                key = material.id + ":obj_vertex_rgb_unsupported"
                material = materials.setdefault(key, replace(material, id=key, status="unsupported",
                                                              reason="nonstandard_obj_vertex_color_not_sampled"))
        else:
            label = part.get("material", "")
            key = f"{ext[1:]}:{label}"
            status = "unknown" if ext == ".stl" else "unsupported"
            material = materials.setdefault(key, SurfaceMaterial(key, label, status, reason="geometry_adapter_only",
                                                                  hints={"source_material_label": label or None}))
            corners = uvs = colors = None
        idxs = (None if corners is None else (corners[int(i)] for i in raw_indices))
        vertices = v[f]
        normals = np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 2] - vertices[:, 0])
        areas = np.linalg.norm(normals, axis=1) / 2
        role_stats = defaultdict(lambda: {"triangles": 0, "area_cm2": 0.})
        for vi, area in zip(vertices, areas):
            indices = next(idxs) if idxs is not None else None
            if mirror_x and indices is not None:
                indices = indices[::-1]
            uv = _uv(uvs, indices, material, obj=ext == ".obj")
            rgba = None if indices is None or colors is None else tuple(colors[j] for j in indices)
            if rgba is not None:
                corner_color_triangles += 1
            tris.append(SurfaceTriangle(_vertices(vi), role, material.id, uv, rgba))
            status = material.status
            if status == "textured" and uv is None:
                status = "unknown"
                notes.add(f"{material.id}: resolved image but one or more triangles have unavailable UV")
            if ext == ".bsp" and status == "textured":
                diffuse_proxy_triangles += 1
            for stats in (coverage, role_stats):
                stats[status]["triangles"] += 1
                stats[status]["area_cm2"] += float(area)
            if material.alpha_mode is None:
                unknown_alpha += 1
        row = {"name": part["name"], "material_id": material.id, "coverage": _coverage(role_stats)}
        if ext == ".bsp":
            source = part["_level_surface"]
            row["source_projection"] = {k: source[k] for k in ("mode", "kind", "texinfo_index", "surface_flags") if k in source}
        by_role[role] = row

    geometry = refscene.build(path, units_cm=units_cm, up_axis=up_axis,
                              source_origin=source_origin, origin_cm=origin_cm, yaw_deg=yaw_deg,
                              mirror_x=mirror_x, split=split, material_file=material_file,
                              _adapter_data=adapter, _source_digest=source_digest, _surface_hook=hook,
                              _material_bytes=getattr(material_data, "explicit_mtl_bytes", None))
    if material_data is not None:
        notes.update(material_data.notes)
    evidence = {
        "schema": SCHEMA, "source": geometry["source"], "alignment": geometry["alignment"],
        "geometry_sha256": geometry["geometry_sha256"],
        "uv_convention": "top_left_after_source_transform",
        "color_convention": "unlit base color; RGB linear at sample stage; no derivative-based filter or shading",
        "obj_kd_interpretation": obj_color_space,
        "coverage": _coverage(coverage), "triangle_count": len(tris),
        "coverage_basis": "in-source measured triangle area; not projected visibility or shaded coverage",
        "triangles_with_unknown_alpha_mode": unknown_alpha,
        "triangles_with_vertex_rgba": corner_color_triangles,
        "materials": [material_evidence(materials[x]) for x in sorted(materials)],
        "resources": resources.evidence(),
        "notes": sorted(notes),
    }
    if ext == ".bsp":
        evidence["triangles_with_user_diffuse_proxy"] = diffuse_proxy_triangles
    evidence["roles"] = by_role
    evidence["appearance_sha256"] = digest(refscene.encoded(evidence))
    return SurfaceScene(tuple(tris), materials, geometry["geometry_sha256"], geometry, evidence)


def _coverage(stats):
    return {key: {"triangles": val["triangles"], "area_cm2": round(val["area_cm2"], 6)}
            for key, val in sorted(stats.items())}
