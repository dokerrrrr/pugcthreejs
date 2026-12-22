"""Paired real Three.js/WebGL captures. Reference mesh/texture data never enters a PUGC."""
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

from .appearance_io import canonical_sha, native_pair
from .resources import CATALOG, file_sha256


def _png(array):
    from PIL import Image
    out = BytesIO()
    Image.fromarray(array).save(out, format="PNG")
    return out.getvalue()


def browser_reference(surface, *, island=None):
    """Adapt imported UV+albedo to the same stock preview shader, with conspicuous unknowns."""
    import numpy as np
    from .scene import IDENTITY, model, new_scene
    from .mesh_library import Section
    from dataclasses import asdict

    out = new_scene("appearance_reference", "Reference (never exported)", island=island)
    groups = defaultdict(list)
    for tri in surface.triangles:
        mat = surface.materials[tri.material_id]
        status = mat.status
        if status == "textured" and (mat.texture is None or tri.uv is None):
            status = "uv_or_image_missing"
        if mat.base_color_factor_linear is None and status == "factor_only":
            status = "unknown_factor"
        if mat.alpha_mode == "BLEND":
            status = "unsupported_translucency"
        if tri.vertex_rgba_linear is not None:
            # Unlike the albedo comparator, historical WebGL model buffers contain no vertex color.
            if not np.allclose(tri.vertex_rgba_linear, 1, atol=1e-9):
                status = "unsupported_vertex_color_in_shaded_view"
        groups[(mat.id, status)].append(tri)
    opaque = np.ones((1,1,4),dtype=np.uint8)*255
    unknown = np.empty((16,16,4),dtype=np.uint8)
    yy, xx = np.indices((16,16)); unknown[:]=[36,28,41,255]
    unknown[(xx//4+yy//4)%2==1]=[255,0,208,255]
    memo = {}
    def attach(image, cachekey):
        if cachekey not in memo:
            raw = _png(image)
            url = f"/blobs/{sha256(raw).hexdigest()}.png"
            out.blobs[url]=raw
            memo[cachekey]=url
        return memo[cachekey]

    counts = Counter()
    for serial, ((mid, status), tris) in enumerate(groups.items()):
        mat = surface.materials[mid]
        known = status in {"textured","factor_only"} and mat.base_color_factor_linear is not None
        tex = mat.texture if known else None
        url = (attach(tex.rgba,("tex",tex.sha256)) if tex is not None else
               attach(opaque if known else unknown,("fallback",known)))
        uv = np.asarray([(t.uv if t.uv is not None else ((0.,0.),(1.,0.),(0.,1.))) for t in tris],dtype=float)
        vertices = np.array([v for t in tris for v in t.vertices_cm],dtype=float)[:,[0,2,1]] / 100.
        # Coordinate swap is a reflection; corner UV must follow the same reordered triangle indices.
        faces = np.arange(len(vertices),dtype=np.uint32).reshape(-1,3)[:,[0,2,1]]
        uv = uv[:,[0,2,1]]
        binding = {"material":mid,"url":url,"reference_surface":True,
                   "wrap_s":tex.wrap_s if tex else "repeat","wrap_t":tex.wrap_t if tex else "repeat",
                   "color_factor_linear":list(mat.base_color_factor_linear) if known else [1.,1.,1.,1.],
                   "reference_filter":tex.filter if tex else "linear",
                   "min_filter":tex.min_filter if tex else None,"mag_filter":tex.mag_filter if tex else None,
                   "alpha_test":float(mat.alpha_cutoff if mat.alpha_cutoff is not None else .5)
                         if known and mat.alpha_mode == "MASK" else 0.}
        if not (known and mat.alpha_mode == "MASK"):
            binding["color_factor_linear"][3] = 1.
        asset = model(vertices, faces, uv, [asdict(Section(0,len(tris),mid))])
        asset.key = canonical_sha({"geometry":asset.key,"reference_binding":binding})
        asset.asset["materials"] = [binding]
        out.add(asset, IDENTITY, id=f"reference-{serial}", assembly="Reference")
        counts[status] += len(tris)
    out.manifest.update(bounds=out.bounds(), mode="textured")
    return out, {"triangle_status":dict(counts), "unknown_visualization":"magenta checker; never numerical evidence",
                 "shading":"Shared standard roughness .85, metallic 0, diffuse base color and supported mask. No scene-specific PBR/normal/emissive, no per-vertex colors/BLEND; double-sided."}


def capture_pair(surface, pugc, *, meshes, textures, cameras, width, height, out_dir,
                 bindings=None, island=None, chromium=None, style="material-check", profile=None):
    """Call only with a fresh owned directory; renderer never edits or replaces either input."""
    from .camera_motion import camera_record
    from .materials import read_bindings
    from .preview_tools import render_profile
    from .scene import map_scene, texture_scene
    from .rendering import renderer
    from .ugc_storage import json_bytes
    from .web_assets import load_web_bundle
    from PIL import Image

    out_dir=Path(out_dir)
    identity=native_pair(pugc)
    if island is not None:
        from .base_level import ISLAND_SHA256, ISLAND_SIZE
        if Path(island).stat().st_size!=ISLAND_SIZE or file_sha256(Path(island))!=ISLAND_SHA256:
            raise ValueError("Pass the verified original island GLB, or omit --base-level to isolate the plot.")
    ref,coverage=browser_reference(surface,island=island)
    native=map_scene(pugc,meshes,island=island)
    texture_scene(native,textures,json.loads((CATALOG/"texture_material_candidates.json").read_bytes()),
                  read_bindings(bindings),meshes=meshes,policy="strict")
    profile=render_profile(style,profile)
    views=[]
    with renderer(ref,native,chromium=chromium,profile=profile) as (engine,urls):
        version=engine.page.context.browser.version
        for row in cameras:
            name=row["name"]
            pose={k:v for k,v in row.items() if k!="name"}
            record,settings=camera_record(pose,(width,height))
            pair=[]
            for key,url in zip(("reference","native"),urls):
                dest=out_dir/f"{name}-{key}.png"
                engine.frame(url,dest,resolution=(width,height),camera=record,island=island is not None)
                pair.append({"file":dest.name,"sha256":file_sha256(dest)})
            # Adjacent unmodified originals, no overlays or independent resizing.
            sheet=Image.new("RGB",(width*2,height))
            for i,item in enumerate(pair):
                with Image.open(out_dir/item["file"]) as src:
                    sheet.paste(src.convert("RGB"),(width*i,0))
            side=out_dir/f"{name}-pair.png"; sheet.save(side)
            views.append({"name":name,"camera":settings,"camera_sha256":canonical_sha(record),
                          "reference":pair[0],"native":pair[1],"pair":{"file":side.name,"sha256":file_sha256(side)}})
    if native_pair(pugc)!=identity:
        raise ValueError("Native pair changed while rendering; discard and recapture.")
    report={"schema":"pugc.appearance.browser/1","method":"actual Chromium/WebGL2 / Three.js; reference on left, native on right",
            **identity,"reference_geometry_sha256":surface.geometry_sha256,
            "reference_appearance_sha256":surface.evidence.get("appearance_sha256") or
                    canonical_sha({"bindings":[(k,m.status,m.base_color_factor_linear,getattr(m.texture,"sha256",None))
                                               for k,m in sorted(surface.materials.items())],
                                   "geometry":surface.geometry_sha256,
                                   "tri_uv_and_colors":canonical_sha([(t.role_key,t.material_id,t.uv,t.vertex_rgba_linear)
                                                                      for t in surface.triangles])}),
            "native_mesh_sha256":file_sha256(Path(meshes)),"native_textures_sha256":file_sha256(Path(textures)),
            "renderer_bundle_sha256":sha256(load_web_bundle()["/render.js"]).hexdigest(),"chromium_version":version,
            "reference_coverage":coverage,"native_materials":native.material_report,
            "native_material_diagnostics":native.material_diagnostics,"missing_native_geometry":native.manifest["missing_meshes"],
            "budget":native.manifest.get("budget"),"lighting":profile,"light_sha256":canonical_sha(profile),
            "cameras_sha256":canonical_sha(cameras),"size":[width,height],"environment_island_sha256":file_sha256(Path(island)) if island else None,
            "views":views,"interpretation":"Screens are for optical review, not a shader/physics/client reproduction or a single quality score. "
                    "Neutral on unknown native slots and magenta reference unknowns are not matches. "
                    "Geometry, camera coverage and missing materials must be inspected separately."}
    (out_dir/"browser.json").write_bytes(json_bytes(report))
    return report

