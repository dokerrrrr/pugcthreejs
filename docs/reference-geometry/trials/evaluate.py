#!/usr/bin/env python3
"""Independent fixed-camera evaluation of real stock meshes from a verified saved PUGC pair."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
from zipfile import BadZipFile

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT/"examples/reference-remake-trials"
sys.path[:0] = [str(ROOT), str(EXAMPLE)]
from pugc_toolkit.game_space import TRANSFORM, placements_by_id
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.placement_geometry import world_vertices
from pugc_toolkit.triangle_index import TriangleIndex
from pugc_toolkit.ugc_project import read_saved_pair
from pugc_toolkit.ugc_validation import transform_diagnostics
from probes import PROBES
from reference_geometry import Study, STUDIES, mesh
from views import CAMERAS, make_sheet, raster

ORIGIN = np.array([51000,51000,1060])
BUDGETS = {"A":100,"B":130}
EXPECTED_PACK = json.loads((ROOT/"catalog/pack_contents.json").read_text())["models_zip_sha256"]
PROFILE = json.loads((ROOT/"catalog/placement_profile.json").read_text())["objects"]
GAME = json.loads((ROOT/"catalog/pugc_v3_empty.json").read_text())
GAME_FIELDS = ("deviceEventList","userSelectableData","roundRuleData","characterRuleData","gameRuleData")


def native(path, mesh_path):
    receipt = Path(str(path)+".json")
    raw, metadata, identity = read_saved_pair(path,receipt)
    entries = placements_by_id(raw,metadata)
    issues = [{"code":"nondefault_game_field","field":k} for k in GAME_FIELDS if raw.get(k)!=GAME[k]]
    geometry = []
    with MeshLibrary(mesh_path) as library, library.archive_snapshot() as mesh_hash:
        if mesh_hash != EXPECTED_PACK:
            issues.append({"code":"mesh_pack_mismatch","expected":EXPECTED_PACK,"actual":mesh_hash})
        for key,item in entries.items():
            oid = item.get("objectId")
            why = transform_diagnostics(item.get(TRANSFORM),key)[0]
            profile = PROFILE.get(str(oid),{})
            if profile.get("type")!="Prop" or profile.get("category")=="Foliage":
                why.append("not a stock static prop")
            if oid not in library.ids:
                why.append("missing stock mesh")
            if not why:
                try:
                    g = library.geometry(oid)
                    t = world_vertices(g,item[TRANSFORM])[g.triangles] - ORIGIN
                    if not len(t) or not np.isfinite(t).all():
                        why.append("empty or malformed native mesh")
                except (KeyError,ValueError,struct.error,OSError) as exc:
                    why.append(f"native mesh read failure: {exc}")
            if why:
                issues.append({"id":key,"objectId":oid,"problems":why})
            else:
                geometry.append(t)
    details = {**identity,"mesh_archive_sha256":mesh_hash,"placed_objects":len(entries),
               "valid_meshed_objects":len(geometry),"issues":issues}
    details["triangles"] = sum(len(t) for t in geometry)
    return np.concatenate(geometry) if geometry else np.empty((0,3,3)),details


def features(case, candidate):
    index = TriangleIndex(candidate.reshape(-1,3),np.arange(len(candidate)*3).reshape(-1,3))
    outcome = {}
    for label,(minimum,rows) in PROBES[case].items():
        sampled = []
        for row in rows:
            kind = row[0]
            if kind=="near":
                _,at,tol = row
                _,_,_,actual = index.find_nearest(at)
                ok = actual is not None and actual <= tol
            elif kind=="height":
                _,at,target,tol = row
                hit,*_ = index.ray_cast(at,(0,0,-1),at[2]+100)
                actual = None if hit is None else float(hit[2])
                ok = actual is not None and abs(actual-target) <= tol
            else:
                _,at,direction,length = row
                _,_,_,actual = index.ray_cast(at,direction,length)
                ok = actual is None
            sampled.append({"probe":row,"pass":bool(ok),"measured":actual})
        passed = sum(s["pass"] for s in sampled)
        outcome[label] = {"minimum":minimum,"passed":passed,"total":len(sampled),
                          "pass":passed/len(sampled)>=minimum,"witnesses":sampled}
    return outcome


def score(case, reference, proposed):
    multimodal = []
    for camera in CAMERAS[case]:
        ref,_ = raster(reference,camera)
        out,_ = raster(proposed,camera)
        a,b = np.isfinite(ref),np.isfinite(out)
        overlap = a&b
        union = (a|b).sum()
        errors = abs(ref[overlap]-out[overlap])
        multimodal.append({"name":camera[0],"reference_pixels":int(a.sum()),"native_pixels":int(b.sum()),
                           "overlap_pixels":int(overlap.sum()),"iou":float(overlap.sum()/union) if union else 0,
                           "depth_close":float((errors<=60).mean()) if len(errors) else 0,
                           "depth_median_cm":float(np.median(errors)) if len(errors) else None,
                           "depth_p90_cm":float(np.percentile(errors,90)) if len(errors) else None})
    iou = [m["iou"] for m in multimodal]
    depth = [m["depth_close"] for m in multimodal]
    f = features(case,proposed)
    if len(proposed):
        lo,hi = proposed.min((0,1)),proposed.max((0,1))
        parts_bounds = [lo.tolist(),hi.tolist()]
        envelope = bool(np.all(lo>=reference.min((0,1))-85) and np.all(hi<=reference.max((0,1))+85))
    else:
        parts_bounds,envelope = None,False
    checks = {
        "min_iou": min(iou)>=.62, "mean_iou":np.mean(iou)>=.76,
        "min_depth_close":min(depth)>=.65, "mean_depth_close":np.mean(depth)>=.78,
        "all_feature_groups":all(x["pass"] for x in f.values()), "bounds_envelope":envelope,
    }
    checks = {k:bool(v) for k,v in checks.items()}
    return {"geometric_pass":all(checks.values()),"checks":checks,"views":multimodal,
            "mean_iou":float(np.mean(iou)),"mean_depth_close":float(np.mean(depth)),
            "bounds_cm_local":parts_bounds,"feature_groups":f}


def exported(case):
    """Read delivered files independently, verify their triangle sets and interop."""
    import trimesh
    directory = EXAMPLE/case
    a = trimesh.load(directory/"reference.obj",force="scene",process=False)
    b = trimesh.load(directory/"reference.glb",force="scene",process=False)
    ta = np.concatenate([m.triangles for m in a.dump()])
    tb = np.concatenate([m.triangles for m in b.dump()])[:,:,[0,2,1]] * [100,-100,100]
    def signature(t):
        # Each triangle is independent of vertex and primitive ordering. 0.001 cm resolution.
        return sorted(tuple(sorted(map(tuple,np.round(points,3)))) for points in t)
    if signature(ta) != signature(tb):
        raise AssertionError("OBJ and GLB triangle sets differ")
    expected,_ = mesh(STUDIES[case]())
    if signature(ta)!=signature(expected):
        raise AssertionError("exports differ from scored source")
    return len(ta)


def controls():
    checks = {}
    for case,source in STUDIES.items():
        p,_ = mesh(source())
        own = score(case,p,p)
        shifted = score(case,p,p+[120,0,0])
        extra = Study()
        if case=="A":
            extra.box("blocking-control","limestone",-685,-505,-318,-286,0,236)
            group = "wide_entry_clear"
        else:
            extra.box("blocking-control","limestone",-950,1200,-310,320,0,110)
            group = "clear_underside"
        w,_ = mesh(extra)
        filled = score(case,p,np.concatenate([p,w]))
        failures = {name:[k for k,v in report["feature_groups"].items() if not v["pass"]]
                    for name,report in (("self",own),("shifted",shifted),("filled",filled))}
        assert own["geometric_pass"], (case,failures["self"])
        assert not shifted["geometric_pass"]
        assert not filled["feature_groups"][group]["pass"]
        checks[case] = {"exported_triangles":exported(case),
                        "identical":own["geometric_pass"],"shifted_geometric_pass":shifted["geometric_pass"],
                        "shifted_mean_iou":shifted["mean_iou"],"filled_geometric_pass":filled["geometric_pass"],
                        "filled_mean_iou":filled["mean_iou"],"failed_probe_groups":failures}
    return checks


def sha256(path):
    with open(path,"rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controls",action="store_true")
    parser.add_argument("--native-control",type=Path,help="Known native pair for loader-only positive control")
    parser.add_argument("--case",choices=STUDIES)
    parser.add_argument("--map",type=Path)
    parser.add_argument("--meshes",type=Path)
    parser.add_argument("--out",type=Path)
    a = parser.parse_args()
    if a.controls:
        result = controls()
    elif a.native_control:
        if not a.meshes: parser.error("--native-control requires --meshes")
        try:
            _,result = native(a.native_control,a.meshes)
        except (ValueError,KeyError,OSError,BadZipFile,struct.error) as exc:
            result = {"placed_objects":0,"valid_meshed_objects":0,
                      "issues":[{"code":"native_input_unavailable","detail":str(exc)}]}
        result["native_control_pass"] = result["placed_objects"] == result["valid_meshed_objects"] > 0 and not result["issues"]
    else:
        if not a.case or not a.map or not a.meshes: parser.error("need --case, --map and --meshes or a control")
        points,colors = mesh(STUDIES[a.case]())
        try:
            candidate,coverage = native(a.map,a.meshes)
        except (ValueError,KeyError,OSError,BadZipFile,struct.error) as exc:
            candidate = np.empty((0,3,3))
            coverage = {"placed_objects":0,"valid_meshed_objects":0,
                        "issues":[{"code":"native_input_unavailable","detail":str(exc)}]}
        over_budget = coverage["placed_objects"]>BUDGETS[a.case]
        result = {"case":a.case,"origin_cm":ORIGIN.tolist(),"native_coverage":coverage,"budget_exceeded":over_budget,
                  "effective_seal_sha256":sha256(Path(__file__).with_name("SEALED-ERRATA.sha256")),
                  "client_status":"not_tested","material_status":"requires_textured_review"}
        if coverage["issues"] or not len(candidate):
            result.update(geometric_status="unavailable",geometric_pass=False)
        else:
            result["geometry"] = score(a.case,points,candidate)
            result["geometric_status"] = "complete"
            result["geometric_pass"] = result["geometry"]["geometric_pass"] and not over_budget
            if a.out:
                a.out.mkdir(exist_ok=True,parents=True)
                make_sheet(a.case,points,colors,"Reference "+a.case).save(a.out/"reference.png")
                make_sheet(a.case,candidate,None,"Native "+a.case+" (neutral)").save(a.out/"native.png")
    data = json.dumps(result,indent=2,allow_nan=False)+"\n"
    if a.out:
        a.out.mkdir(exist_ok=True,parents=True)
        (a.out/"result.json").write_text(data,encoding="utf-8")
    print(data,end="")


if __name__=="__main__":
    main()
