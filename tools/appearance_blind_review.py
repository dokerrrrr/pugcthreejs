#!/usr/bin/env python3
"""Reproduce sealed trials D/E with the production triangle/UV raster or controls."""
from __future__ import annotations

import argparse
from dataclasses import replace
from hashlib import sha256
import importlib
import json
from pathlib import Path
import re
import runpy
import sys

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pugc_toolkit.appearance_source import load_surface_scene
from pugc_toolkit.appearance_views_input import from_native_map, from_surface, to_cameras
from pugc_toolkit.appearance_views_render import (
    Camera, Scene, SUPPORTED, TriangleBatch, preview_rgb, raster,
)
from pugc_toolkit.resources import PROFILE, TEMPLATE, file_sha256
from pugc_toolkit.ugc_project import read_saved_pair
from pugc_toolkit.ugc_validation import validate

SEAL_SHA = "2c9247e932285e47feb512c7cebbd8e7611ba6ea88d3f78eeec057b69ef75b6d"
EXAMPLES = ROOT / "examples" / "appearance-trials"
STATES = ("background", "supported", "color_unknown", "alpha_or_sidedness_unknown",
          "nonopaque_blend", "conflicting_coincident")
STATIC_FIELDS = {"objectId", "deviceIndex", "userDeviceName", "spawnTransform"}
RULES = ("deviceEventList", "userSelectableData", "roundRuleData",
         "characterRuleData", "gameRuleData")
FINISH_NEGATIVE = {
    "slate_pavers":"warm_brick", "warm_brick":"ink_enamel",
    "verdigris_ribs":"warm_brick", "ink_enamel":"warm_brick", "timber boards":"ink_enamel",
    "charcoal_seam":"pale_concrete", "sandstone_tiles":"ink_enamel", "pale_concrete":"charcoal_seam",
}


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def hashes(manifest, base):
    seen = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        file = (base / name).resolve()
        require(re.fullmatch(r"[a-f0-9]{64}", digest) and name not in seen
                and file.is_relative_to(base.resolve()), f"Unsafe/duplicate seal entry {line!r}")
        require(file_sha256(file) == digest, f"Seal mismatch: {name}")
        seen[name] = digest
    return seen


def load_seal(directory):
    require(file_sha256(directory / "SEALED.sha256") == SEAL_SHA,
            "Not the pre-author sealed manifest.")
    seals = hashes(directory / "SEALED.sha256", directory)
    packets = hashes(directory / "PUBLIC-PACKETS.sha256", ROOT)
    # Load identical frozen script, including its historical hardcoded /tmp import
    # path. Prebind public imports to this checkout so reproduction is portable.
    before = sys.path[:]
    try:
        sys.path.insert(0, str(EXAMPLES))
        builder = importlib.import_module("build_reference")
        require(Path(builder.__file__).resolve() == EXAMPLES / "build_reference.py",
                "Source generator did not resolve from the verified checkout.")
        importlib.import_module("pugc_toolkit.triangle_index")
        code = runpy.run_path(str(directory / "evaluator.py"))
    finally:
        sys.path[:] = before
    return code, {"seal_sha256": SEAL_SHA, "sealed_files": seals, "source_packets": packets}


def frozen_inputs(case, code):
    folder = EXAMPLES / case
    surface = load_surface_scene(folder / "reference.glb", origin_cm=code["ORIGIN"])
    public = json.loads((folder / "cameras.json").read_text(encoding="utf-8"))
    size = tuple(public["resolution"])
    require(size == (code["W"], code["H"]) and len(public["cameras"]) == 4
            and [p["name"] for p in public["cameras"]] == [v[0] for v in code["CAMERAS"][case]],
            "Frozen public camera contract changed.")
    return surface, from_surface(surface), public["cameras"], to_cameras(public["cameras"], *size), size


def save_json(path, report):
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                    encoding="utf-8")


def ratio(n, d):
    return float(n/d) if d else None


def at_least(v, cutoff):
    return v is not None and v >= cutoff


def at_most(v, cutoff):
    return v is not None and v <= cutoff


def mean(values):
    values = list(values)
    return float(np.mean(values)) if values and all(v is not None for v in values) else None


def counts(a):
    return {label: int((a.state == state).sum()) for state, label in enumerate(STATES)}


def triangle_array(scene, origin):
    return np.concatenate([b.positions_cm for b in scene.batches]) - origin


def bounds(t):
    xy = t.reshape(-1, 3)
    return np.stack((xy.min(0), xy.max(0)))


def diff(a,b,where):
    out = np.full(where.shape, np.inf)
    out[where] = abs(a[where] - b[where])
    return out


def geometry_pair(a,b):
    ar, br = np.isfinite(a.mesh_depth), np.isfinite(b.mesh_depth)
    joint = ar & br
    dep = diff(a.mesh_depth, b.mesh_depth, joint)
    return {
        "mesh_silhouette_iou": ratio(int(joint.sum()), int((ar | br).sum())),
        "shared_mesh_foreground_px": int(joint.sum()),
        "within_70cm_px": int((dep <= 70).sum()),
        "within_70cm_fraction_on_shared_foreground": ratio(int((dep <= 70).sum()), int(joint.sum())),
        "reference_nominal_foreground_px": int(ar.sum()),
        "native_nominal_foreground_px": int(br.sum()),
        "reference_only_nominal_px": int((ar & ~br).sum()),
        "native_only_nominal_px": int((br & ~ar).sum()),
        "median_shared_depth_delta_cm": float(np.median(dep[joint])) if joint.any() else None,
    }


def whole_material(a,b,code):
    hits = (a.state > 0) & (b.state > 0)
    g = code["GLOBAL"]
    close = hits & (diff(a.depth,b.depth,hits) <= g["depth_cm"])
    aligned = close & ((a.normals*b.normals).sum(-1) >= np.cos(np.radians(g["normal_deg"])))
    support = aligned & (a.state == SUPPORTED) & (b.state == SUPPORTED)
    lab = code["lab_linear"]
    delta = np.linalg.norm(lab(a.rgb_linear[support]) - lab(b.rgb_linear[support]), axis=-1)
    row = {
        "reference_front_states": counts(a), "native_front_states": counts(b),
        "missing_native_front_px": int(((a.state > 0) & ~(b.state > 0)).sum()),
        "extra_native_front_px": int(((b.state > 0) & ~(a.state > 0)).sum()),
        "depth_mismatch_px": int((hits & ~close).sum()),
        "normal_mismatch_after_depth_px": int((close & ~aligned).sum()),
        "unresolved_after_alignment_px": int((aligned & ~support).sum()),
        "matched_known_px": int(len(delta)),
        "reference_intended_foreground_px": int(np.isfinite(a.mesh_depth).sum()),
        "reference_support": ratio(len(delta), int(np.isfinite(a.mesh_depth).sum())),
        "candidate_known": ratio(int((b.state == SUPPORTED).sum()), int((b.state > 0).sum())),
        "median_delta": float(np.median(delta)) if len(delta) else None,
        "close_35": ratio(int((delta<=35).sum()), len(delta)),
    }
    row["support_pass"] = at_least(row["reference_support"],g["min_ref_supported"])
    row["candidate_known_pass"] = at_least(row["candidate_known"],g["min_candidate_known"])
    row["color_pass"] = at_most(row["median_delta"],g["max_median_delta"])
    return row, support


def export_frames(path,name,a,b,support):
    if path is None:
        return
    # Controlled albedo previews are distinct from real Chromium screenshots.
    for suffix, array in (("reference",preview_rgb(a)), ("native",preview_rgb(b)),
                          ("joint-support",support.astype(np.uint8)*255)):
        Image.fromarray(array).save(path / f"{name}-{suffix}.png")


def whole(reference,native,cameras,size,code,output=None):
    all_rows = {}
    cache_a, cache_b = {},{}
    for cam in cameras:
        a = raster(reference,cam,*size,samplers=cache_a)
        b = a if native is reference else raster(native,cam,*size,samplers=cache_b)
        m,support = whole_material(a,b,code)
        all_rows[cam.name] = {
            "camera": cam.json(*size), "reference_framing": a.framing, "native_framing": b.framing,
            "geometry": geometry_pair(a,b), "material": m,
        }
        export_frames(output,cam.name,a,b,support)
    geom, mat = [r["geometry"] for r in all_rows.values()], [r["material"] for r in all_rows.values()]
    u,d = zip(*((r["mesh_silhouette_iou"],r["within_70cm_fraction_on_shared_foreground"])
                for r in geom))
    g,m = code["GEOM"],code["GLOBAL"]
    summary = {
        "all_whole_views_unclipped": all(r["reference_framing"]["completely_framed"] and
                                        r["native_framing"]["completely_framed"] for r in all_rows.values()),
        "mean_iou": mean(u), "mean_depth70": mean(d),
        "mean_reference_support": mean(r["reference_support"] for r in mat),
        "mean_median_delta": mean(r["median_delta"] for r in mat),
        "mean_close35": mean(r["close_35"] for r in mat),
        "all_candidate_known": all(r["candidate_known_pass"] for r in mat),
    }
    summary["whole_geometry_pass"] = bool(
        summary["all_whole_views_unclipped"] and all(at_least(x,g["min_iou"]) for x in u) and
        all(at_least(x,g["min_depth70"]) for x in d) and at_least(summary["mean_iou"],g["mean_iou"]) and
        at_least(summary["mean_depth70"],g["mean_depth70"]))
    summary["whole_material_pass"] = bool(
        summary["all_whole_views_unclipped"] and summary["all_candidate_known"] and
        all(r["support_pass"] and r["color_pass"] for r in mat) and
        at_least(summary["mean_reference_support"],m["mean_ref_supported"]) and
        at_most(summary["mean_median_delta"],m["max_mean_median_delta"]) and
        at_least(summary["mean_close35"],m["min_mean_close35"]))
    return {"views":all_rows, "summary":summary}


def patches(reference,native,case,code,output=None):
    wpx,hpx = 440,240
    out = {}
    ca,cb = {},{}
    for name,d,target,width,cut,role,pattern in code["WINDOWS"][case]:
        camera = Camera(name,tuple(d),(0,1,0) if d[2] else (0,0,1),
                        tuple(np.asarray(target)+code["ORIGIN"]),width,depth_interval_cm=(-cut,cut))
        roles = [i for i,b in enumerate(reference.batches) if role in (b.region or "")]
        require(roles, f"Missing sealed reference role {role!r} for {case}/{name}")
        a = raster(reference,camera,wpx,hpx,samplers=ca)
        b = a if native is reference else raster(native,camera,wpx,hpx,samplers=cb)
        mask = np.isfinite(a.mesh_depth) & np.isin(a.batch,roles)
        known = (a.state==SUPPORTED) & (b.state==SUPPORTED)
        support = mask & known
        n = int(mask.sum())
        m = int((b.state>0).sum())
        # The frozen local rule uses same projected pixels inside the physical
        # XYZ slice and role; 45 cm/28° only gates whole-plot sample support.
        a_lab = code["lab_linear"](a.rgb_linear)
        b_lab = code["lab_linear"](b.rgb_linear)
        out[name] = {
            "camera":camera.json(wpx,hpx), "role_substring":role,
            "resolved_source_roles":[reference.batches[i].region for i in roles],
            "pattern_expected":pattern,"reference_role_px":n,
            "reference_front_states":counts(a),"candidate_front_states":counts(b),
            **code["window_score"](a_lab,b_lab,mask,known,ratio(int(support.sum()),n) or 0.,
                                   ratio(int((b.state==SUPPORTED).sum()),m) or 0.,
                                   width,pattern),
        }
        export_frames(output,"patch-"+name,a,b,support)
    relations = []
    for name_a,name_b,op,limit in code["DELTAS"][case]:
        a,b = (out[k].get("candidate_median_lab") for k in (name_a,name_b))
        delta = float(np.linalg.norm(np.array(a)-b)) if a is not None and b is not None else None
        relations.append({"a":name_a,"b":name_b,"condition":op,"limit":limit,"delta":delta,
                          "pass":(at_most if op=="max" else at_least)(delta,limit)})
    return {"windows":out,"relations":relations,
            "local_material_pass":all(r["pass"] for r in out.values()) and all(r["pass"] for r in relations)}


def triangulation_and_features(reference,native,case,code):
    origin = np.asarray(code["ORIGIN"])
    t = triangle_array(native,origin)
    ar, br = bounds(triangle_array(reference,origin)), bounds(t)
    extension = np.stack((np.maximum(ar[0]-br[0],0),np.maximum(br[1]-ar[1],0)))
    features = code["features"](case,t)
    return {"bounds_reference_local_cm":ar.tolist(),"bounds_native_local_cm":br.tolist(),
            "exterior_bound_extension_cm":extension.tolist(),
            "bounds_pass":bool((extension<=code["GEOM"]["bounds_margin"]).all()),
            "feature_groups":features,"feature_pass":all(r["pass"] for r in features.values()),
            "triangles":int(len(t))}


def exact_source_cross_format(surface,case,code):
    obj = load_surface_scene(EXAMPLES / case / "reference.obj", origin_cm=code["ORIGIN"],
                             units_cm=1, up_axis="Z", bundle_root=EXAMPLES / case,
                             obj_color_space="linear")
    def corners(s):
        rows=[]
        for t in s.triangles:
            p,uv=np.asarray(t.vertices_cm),np.asarray(t.uv)
            k=sorted(range(3),key=lambda i:tuple(p[i].round(3)))
            rows.append((tuple(p[k].round(3).reshape(-1)),p[k],uv[k]))
        return sorted(rows,key=lambda row:(row[0],tuple(row[2].round(6).reshape(-1))))
    a,b=corners(surface),corners(obj)
    require(len(a)==len(b) and all(p[0]==q[0] for p,q in zip(a,b)), "OBJ and GLB triangles differ.")
    errxyz=float(max(np.max(abs(p[1]-q[1])) for p,q in zip(a,b)))
    erruv=float(max(np.max(abs(p[2]-q[2])) for p,q in zip(a,b)))
    def textures(s):
        return {m.name.replace(" ", "_"):sha256(np.ascontiguousarray(m.texture.rgba)).hexdigest()
                for m in s.materials.values() if m.texture is not None}
    ma,mb=textures(surface),textures(obj)
    require(errxyz < .001 and erruv < .00001 and ma == mb and len(ma)>0,
            "OBJ and GLB corner UV or decoded bindings differ")
    return {"triangles_each":len(a),"maximum_position_delta_cm":errxyz,"maximum_paired_corner_uv_delta":erruv,
            "identical_decoded_rgba_maps":len(ma),"pass":True}


def altered(reference,code,arm):
    batches = []
    materials = {}
    if arm=="closed":
        s = code["Study"]()
        s.rect("bad solid opening","pale_concrete",
               *((-823,-632,554,599,49,259) if reference.identity["trial"]=="D" else
                 (-405,-291,610,641,308,431)))
        p,u,_ = s.arrays()
        mat = next(b.material for b in reference.batches if b.material.label=="pale_concrete")
        return Scene((*reference.batches, TriangleBatch(p+code["ORIGIN"],mat,u,region="closed-opening")),
                     {"control":arm})
    for b in reference.batches:
        if arm=="shift":
            batches.append(replace(b, positions_cm=b.positions_cm+[150,0,0]))
            continue
        m=b.material
        if m not in materials:
            image=m.texture.rgba
            if arm=="rotated":
                turned=np.rot90(image)
                require(np.array_equal(image.sum((0,1),dtype=np.uint64), turned.sum((0,1),dtype=np.uint64)),
                        "Rotation must preserve exact complete-pixel histogram and channel sums.")
            else:
                off=np.asarray(code["texture"](FINISH_NEGATIVE[m.label]).convert("RGBA"))
                turned=off
            t=replace(m.texture,rgba=turned)
            materials[m]=replace(m, texture=t)
        batches.append(replace(b,material=materials[m]))
    return Scene(tuple(batches),{"control":arm})


def control_phase(args,code,seal):
    evidence={}
    for case in "DE":
        surface,ref,_,cameras,size=frozen_inputs(case,code)
        ref.identity["trial"]=case
        full = {arm:whole(ref,candidate,cameras,size,code) for arm,candidate in (
            ("exact",ref), *((k,altered(ref,code,k)) for k in ("shift","closed","wrong","rotated")))}
        ordinal = {arm:patches(ref,candidate,case,code) for arm,candidate in (
            ("exact",ref), ("wrong",altered(ref,code,"wrong")), ("rotated",altered(ref,code,"rotated")))}
        topo = {arm:triangulation_and_features(ref,candidate,case,code) for arm,candidate in (
            ("exact",ref), ("shift",altered(ref,code,"shift")), ("closed",altered(ref,code,"closed")))}
        exact,wrong,rotated = (ordinal[k]["windows"] for k in ("exact","wrong","rotated"))
        geometry_same={k:all(v["geometry"]==full["exact"]["views"][n]["geometry"] for n,v in full[k]["views"].items())
                       for k in ("wrong","rotated")}
        flags = {
            "whole_exact_geometry":full["exact"]["summary"]["whole_geometry_pass"],
            "whole_exact_material":full["exact"]["summary"]["whole_material_pass"],
            "whole_wrong_material_fails":not full["wrong"]["summary"]["whole_material_pass"],
            "wrong_and_rotated_nominal_geometry_unchanged":all(geometry_same.values()),
            "feature_exact":topo["exact"]["bounds_pass"] and topo["exact"]["feature_pass"],
            "shift_discriminated":not topo["shift"]["bounds_pass"] and not topo["shift"]["feature_pass"],
            "closed_discriminated":not topo["closed"]["feature_pass"],
            "all_local_exact_pass":all(r["pass"] for r in exact.values()),
            "all_local_wrong_fail":all(not r["pass"] for r in wrong.values()),
            "all_expected_pattern_rotations_fail":all(not r.get("pattern_pass",True)
                                                       for r in rotated.values() if r["pattern_expected"]),
            "all_intended_source_relations_pass":ordinal["exact"]["local_material_pass"],
        }
        evidence[case]={"obj_vs_glb":exact_source_cross_format(surface,case,code),
                        "checks":flags,"production_whole_raster":full,
                        "production_source_windows":ordinal,"production_triangle_index":topo}
    passed=all(all(e["checks"].values()) for e in evidence.values())
    return {"schema":"pugc.appearance.sealed-raster-controls/1", **seal,
            "entries":evidence,"pass":passed,
            "note":"Original sealed source-controls.json uses the independent authoring raster; these are repeats using production sample, triangle and material code. No author pair read."}


def valid_pair(map_path,expected,case,code):
    raw,receipt,identity=read_saved_pair(map_path,expected_pair=expected)
    profile = json.loads(PROFILE.read_bytes())
    template = json.loads(TEMPLATE.read_bytes())
    validation = validate(raw,profile,labels=[r["id"] for r in receipt["instances"]])
    default_rules = all(raw.get(k)==template[k] for k in RULES)
    no_extra_root_fields = not (raw.keys()-template.keys())
    stock_static = all(profile["objects"].get(str(o["objectId"]),{}).get("type")=="Prop" and
                       o["deviceIndex"]==-1 and not o["userDeviceName"] and o.keys()==STATIC_FIELDS
                       for o in raw["objects"])
    count = len(raw["objects"])
    return {"identity":identity,"validation":validation,"default_gameplay_settings":default_rules,
            "root_fields_are_default_schema":no_extra_root_fields,"only_stock_static_props":stock_static,
            "placements":count,"placement_limit":code["BUDGET"][case],
            "basic_native_pass":bool(identity["pair_sha256"] and validation["valid"] and default_rules
                               and no_extra_root_fields and stock_static and 0 < count <= code["BUDGET"][case])}


def evaluate(args,code,seal):
    case=args.case
    native_gate=valid_pair(args.map,args.expected_pair,case,code)
    surface,ref,poses,cameras,size=frozen_inputs(case,code)
    native=from_native_map(args.map,meshes=args.meshes,textures=args.textures,expected_pair=args.expected_pair)
    mesh_pin = native.identity["canonical_mesh_pack"]
    tex_pin = native.identity["canonical_texture_pack"]
    topo=triangulation_and_features(ref,native,case,code)
    whole_report=whole(ref,native,cameras,size,code,args.out)
    patch_report=patches(ref,native,case,code,args.out)
    got=native.identity
    native_gate.update(canonical_mesh_pack=mesh_pin,canonical_texture_pack=tex_pin,
                       native_geometry_triangles=topo["triangles"],
                       native_gate_pass=bool(native_gate["basic_native_pass"] and mesh_pin and tex_pin))
    flags={
        "native":native_gate["native_gate_pass"],
        "geometry_triangles":topo["bounds_pass"] and topo["feature_pass"] and
            whole_report["summary"]["whole_geometry_pass"],
        "whole_plot_unlit_material":tex_pin and whole_report["summary"]["whole_material_pass"],
        "local_semantics":tex_pin and patch_report["local_material_pass"],
    }
    result={
        "schema":"pugc.appearance.sealed-trial-review/1","case":case,"phase":args.phase,**seal,
        "thresholds":{k:code[k] for k in ("BUDGET","GEOM","GLOBAL","PATCH")},
        "native":native_gate,"pinned_assets":{k:got[k] for k in ("mesh_sha256","texture_sha256")},
        "native_appearance_binding_diagnostics":got["material_diagnostics"],
        "reference_geometry_sha256":surface.geometry_sha256,
        "reference_appearance_sha256":surface.evidence["appearance_sha256"],
        "fixed_origin_cm":code["ORIGIN"],"geometry":topo,"whole":whole_report,"local":patch_report,
        "gates":flags,"pass_automated_gates":all(flags.values()), "PUBG_PC_client":"not_tested",
    }
    save_json(args.out/"review.json", result)
    if args.chromium:
        from pugc_toolkit.appearance_browser import capture_pair
        capture = {"in-situ":poses, "plot-only":poses}
        for mode,rows in capture.items():
            dest=args.out/mode
            dest.mkdir()
            b=capture_pair(surface,args.map,meshes=args.meshes,textures=args.textures,
                           cameras=rows,width=size[0],height=size[1],out_dir=dest,
                           island=args.island if mode=="in-situ" else None,chromium=args.chromium)
            require(b["pair_sha256"]==args.expected_pair and b["pugc_sha256"]==got["pugc_sha256"],
                    f"Unexpected native hash in Chromium {mode} capture.")
        from pugc_toolkit.placement_geometry import terrain_height
        terrain=[]
        for name,r in topo["feature_groups"].items():
            for p in r["witnesses"]:
                if p["spec"][0]!="height":
                    continue
                _,(x,y,_),z,_ = p["spec"]
                tx,ty = x+code["ORIGIN"][0],y+code["ORIGIN"][1]
                tz=terrain_height(args.island,tx,ty)
                native_z = None if p["measured"] is None else p["measured"]+code["ORIGIN"][2]
                terrain.append({"feature":name,"xy_cm":[tx,ty],"terrain_triangle_z_cm":tz,
                                "reference_nominal_top_z_cm":z+code["ORIGIN"][2],"native_top_z_cm":native_z,
                                "native_top_minus_terrain_cm":None if native_z is None else native_z-tz})
        save_json(args.out/"terrain.json",{"pair_sha256":args.expected_pair,"island_sha256":file_sha256(args.island),
                   "samples":terrain,"interpretation":"Native above/below terrain at fixed height probes; not a foundation/collision proof."})
    read_saved_pair(args.map,expected_pair=args.expected_pair)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seal",type=Path,default=ROOT/"docs/appearance/review/sealed")
    p.add_argument("--out",required=True,type=Path,help="Fresh evaluator-owned output directory")
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("controls",help="Run source and physical raster controls; reads no candidate pair")
    q=sub.add_parser("score",help="Score one already frozen and hash-identified pair")
    q.add_argument("case",choices=("D","E"))
    q.add_argument("phase",choices=("baseline","first","final","diagnostic"))
    q.add_argument("map",type=Path)
    q.add_argument("--expected-pair",required=True,help="Pre-announced combined saved-pair SHA-256")
    q.add_argument("--meshes",required=True,type=Path)
    q.add_argument("--textures",required=True,type=Path)
    q.add_argument("--chromium",type=Path)
    q.add_argument("--island",type=Path)
    args=p.parse_args()
    if args.command=="score" and (bool(args.chromium)!=bool(args.island)):
        p.error("Pass both --chromium and --island for the separate optical/site review.")
    code,seal=load_seal(args.seal)
    args.out.mkdir(exist_ok=False)
    if args.command=="controls":
        report=control_phase(args,code,seal)
        save_json(args.out/"controls.json",report)
        print(json.dumps({k:r["checks"] for k,r in report["entries"].items()},indent=2))
        return 0 if report["pass"] else 2
    report=evaluate(args,code,seal)
    print(json.dumps({"case":args.case,"phase":args.phase,**report["gates"]},indent=2))
    # A completed measurement is distinct from an artifact passing the gates.
    return 0


if __name__=="__main__":
    sys.exit(main())
