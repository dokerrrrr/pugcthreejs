"""Bind frozen reference evidence and the exact saved native pair to paired views."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from zipfile import BadZipFile

import numpy as np

from .appearance_views_render import Camera, Material, Scene, Texture, TriangleBatch


def from_surface(source_scene):
    """Preserve triangulation, sidedness and per-corner UV/color source evidence."""
    materials, texture_cache, groups = {}, {}, defaultdict(list)
    for mid, m in source_scene.materials.items():
        t = m.texture
        if t is not None:
            key = id(t)
            if key not in texture_cache:
                texture_cache[key] = Texture(t.rgba,t.wrap_s,t.wrap_t,t.filter)
            t = texture_cache[key]
        materials[mid] = Material(
            m.name, m.status, m.base_color_factor_linear, t, m.alpha_mode,
            .5 if m.alpha_cutoff is None else m.alpha_cutoff, m.double_sided,
            {"source_material_id": mid, "reason": m.reason, "pbr_hints_unscored": m.hints,
             "base_color_uv_set": m.uv_set, "base_color_uv_transform": m.uv_transform},
        )
    roles = source_scene.evidence.get("roles", {})
    for tri in source_scene.triangles:
        groups[(tri.role_key,tri.material_id,tri.uv is not None,tri.vertex_rgba_linear is not None)].append(tri)
    batches = []
    for (role,mid,has_uv,has_vertex), items in groups.items():
        part = roles.get(role,{})
        name = f"{role}: {part['name']}" if part.get("name") else role
        batches.append(TriangleBatch(np.array([t.vertices_cm for t in items]),materials[mid],
            np.array([t.uv for t in items]) if has_uv else None,
            np.array([t.vertex_rgba_linear for t in items]) if has_vertex else None,
            name))
    return Scene(tuple(batches), {
        "source_geometry_sha256": source_scene.geometry_sha256,
        "source_appearance_sha256": source_scene.evidence.get("appearance_sha256"),
        "source": source_scene.evidence.get("source"),
        "resources": source_scene.evidence.get("resources"),
        "surface_evidence": source_scene.evidence,
        "geometry_normalization_warnings": getattr(source_scene,"geometry_ref",{}).get("warnings",[]),
    })


def from_native_map(path, *, meshes, textures, bindings=None, expected_pair=None):
    """Require the real saved pair; no inferred companion, missing mesh or box proxy."""
    from .appearance_palette import NativeAppearance
    from .game_space import TRANSFORM
    from .placement_geometry import world_vertices
    from .ugc_project import read_saved_pair

    path = Path(path)
    if path.suffix.lower() != ".pugc":
        raise ValueError("Paired comparison needs the saved .pugc and matching .pugc.json, not an editable recipe")
    raw, receipt, pair = read_saved_pair(path, expected_pair=expected_pair)
    if pair["pair_sha256"] is None:
        raise ValueError("The matching saved .pugc.json companion is required")
    batches, prototypes, images, object_ids = [], {}, {}, set()
    total, texture_bytes = 0, 0
    unsectioned = Material("Unsectioned native triangle", "unknown", None, alpha_mode=None,
                           evidence={"reason":"unassigned_archive_mesh_section"})
    try:
        with NativeAppearance(meshes,textures,bindings=bindings) as n:
            for meta, obj in zip(receipt["instances"],raw["objects"],strict=True):
                oid = int(obj["objectId"])
                object_ids.add(oid)
                try:
                    g = n.geometry(oid)
                except KeyError as exc:
                    raise ValueError(f"Missing native mesh {oid} ({meta['id']}); incomplete whole-map geometry, not scored") from exc
                if not len(g.triangles):
                    raise ValueError(f"Empty native mesh {oid} ({meta['id']}); whole-map observation unavailable")
                total += len(g.triangles)
                if total > 1_500_000:
                    raise ValueError("Whole map exceeds 1,500,000 triangles; refusing to silently compare a subset")
                if oid not in prototypes:
                    mats = {}
                    for name, row in n.materials(oid).items():
                        texture = None
                        if row.texture is not None:
                            # The same stock atlas may be bound by multiple object IDs.
                            # Cutout alpha can differ; array equality is checked, not guessed from names.
                            k = (row.evidence.get("texture_sha256"),row.evidence.get("alpha_sha256"),row.alpha_mode)
                            base = images.get(k)
                            if base is not None and np.array_equal(base.rgba,row.texture):
                                texture = base
                            else:
                                texture_bytes += row.texture.nbytes
                                if texture_bytes > 512 * 1024 * 1024:
                                    raise ValueError("Resolved native texture evidence exceeds 512 MiB; no subset scored")
                                texture = Texture(row.texture)
                                images[k] = texture
                        mats[name] = Material(name,row.status,(1,1,1,1) if row.status=="textured" else None,
                            texture,{"opaque":"OPAQUE","mask":"MASK","blend":"BLEND"}.get(row.alpha_mode),
                            row.alpha_cutoff,row.double_sided,{"object_id":oid,**row.evidence})
                    uv = n.uv_for_geometry(g)
                    section_ids = np.full(len(g.triangles),-1,np.int32)
                    for i, sec in enumerate(g.sections):
                        section_ids[sec.first_triangle:sec.first_triangle+sec.triangle_count] = i
                    grouped = defaultdict(list)
                    for i,sec in enumerate(g.sections):
                        grouped[sec.material].append(i)
                    pieces = [(np.flatnonzero(section_ids<0),unsectioned)] if (section_ids<0).any() else []
                    for name, indices in grouped.items():
                        mask = np.flatnonzero(np.isin(section_ids,indices))
                        if len(mask):
                            pieces.append((mask,mats.get(name,unsectioned)))
                    prototypes[oid] = (uv,pieces)
                uv, pieces = prototypes[oid]
                matrix = obj[TRANSFORM]
                points = world_vertices(g,matrix)[g.triangles]
                mirrored = np.prod([matrix["scale3D"][axis] for axis in "xyz"]) < 0
                for selected, mat in pieces:
                    xyz, texcoords = points[selected], uv[selected]
                    if mirrored:
                        xyz, texcoords = xyz[:,[0,2,1]], texcoords[:,[0,2,1]]
                    batches.append(TriangleBatch(xyz, mat, texcoords,
                        region=f"{meta['id']}:{oid}"))
            identity = {**n.identity, **pair, "scope": "every native placement in the validated saved binary",
                        "placements": len(raw["objects"]), "native_object_ids": sorted(object_ids)}
    except BadZipFile as exc:
        raise ValueError("Native meshes/textures must be local materialized ZIPs, not LFS pointers") from exc
    return Scene(tuple(batches),identity)


def to_cameras(poses, width, height):
    """Use exactly the editor camera's reflected basis and centimetre clip interval."""
    from .camera_motion import camera_record
    result = []
    for pose in poses:
        if isinstance(pose,Camera):
            result.append(pose)
            continue
        d = dict(pose)
        name = d.pop("name")
        if "ortho_height_cm" not in d:
            raise ValueError("Paired camera requires an explicit vertical orthographic field")
        rec, settings = camera_record(d,(width,height))
        eye = np.asarray(settings["eye_cm"])
        aim = np.asarray(settings["target_cm"])
        toward = eye-aim
        dist = float(np.linalg.norm(toward))
        basis = np.asarray(rec["matrix"])[[0,2,1],:3].T * np.array([1,-1,1])[:,None]
        near,far = settings["clip_cm"]
        result.append(Camera(name,tuple(toward),tuple(-basis[1]),tuple(aim),
                             settings["ortho_height_cm"]*width/height,
                             tuple(tuple(v) for v in basis),(dist-far,dist-near),settings))
    return tuple(result)


def compare_native(surface_scene, map_path, *, meshes, textures, bindings=None, expected_pair=None,
                   cameras=None, width=640, height=448, **compare_options):
    from .appearance_views import compare_scenes
    reference = from_surface(surface_scene)
    native = from_native_map(map_path, meshes=meshes,textures=textures,bindings=bindings,
                             expected_pair=expected_pair)
    actual = to_cameras(cameras,width,height) if cameras is not None else None
    return compare_scenes(reference,native,cameras=actual,width=width,height=height,**compare_options)


def compare_files(reference, map_path, *, source_options=None, camera_path=None, cameras=None,
                  width=640, height=448, **native_options):
    from .appearance_source import load_surface_scene
    if camera_path is not None and cameras is not None:
        raise ValueError("Provide a camera file or supplied camera objects, not both")
    src = load_surface_scene(reference,**(source_options or {}))
    if cameras is None:
        from .appearance_io import fresh_cameras
        cameras = fresh_cameras(src,camera_path,width=width,height=height)
    return compare_native(src,map_path,cameras=cameras,width=width,height=height,**native_options)
