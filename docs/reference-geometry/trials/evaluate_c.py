#!/usr/bin/env python3
"""Independent held-out case C, with A/B evaluation rules untouched."""
import argparse
from math import radians, cos, sin
import json
from pathlib import Path
import struct
from zipfile import BadZipFile
import numpy as np

import evaluate as base
from curve_reference import CAMERAS_C, canopy, deck, triangles, xy
from probes import clear, group, level, near

CASE="C"
BUDGET=155
SEAL=Path(__file__).with_name("SEALED-C.sha256")
base.CAMERAS[CASE]=CAMERAS_C

def sight(t,z):
    return clear((*xy(t,868),z),(-cos(radians(t)),-sin(radians(t)),0),124)

base.PROBES[CASE]={
    "crescent_center_void":group([clear((*xy(t,r),570),(0,0,-1),580)
                                  for t in (-116,-84,-52,-20,14,35) for r in (270,392)]),
    "inner_boundary_approach_clear":group([clear((*xy(t,414),570),(0,0,-1),580)
                                           for t in (-112,-80,-51,-14,18,33)],.83),
    "curved_inner_edge":group([near((*xy(t,469),deck(t)-15),39)
                                for t in (-128,-112,-86,-59,-37,-17,10,36)],.875),
    "curved_outer_edge":group([near((*xy(t,825),deck(t)-15),39)
                                for t in (-128,-112,-86,-59,-37,-17,10,36)],.875),
    "lower_level":group([level(*xy(t,644),310,70,17) for t in (-125,-102,-78)],.99),
    "continuous_rise":group([level(*xy(t,644),310,deck(t),20) for t in (-61,-53,-44,-32)],.99),
    "upper_level":group([level(*xy(t,644),310,175,17) for t in (-21,-4,17,36)],.99),
    **{f"radial_opening_{i}":group([sight(t,deck(t)+z) for t in (center-3.2,center+3.2) for z in (64,82)])
       for i,center in enumerate((-104.5,-74.5,-40),1)},
    "curved_screen_webs":group([near((*xy(t,821),deck(t)+73),29)
                                 for t in (-119,-89,-56,-23)],.99),
    "banked_canopy_inner":group([level(*xy(t,512),560,canopy(t,512),16)
                                  for t in (-5,12,31)],.99),
    "banked_canopy_outer":group([level(*xy(t,805),560,canopy(t,805),16)
                                  for t in (-5,12,31)],.99),
    "four_canopy_supports":group([near((*xy(t,r),285),35) for t in (-7,29) for r in (538,758)]),
    "under_canopy_clear":group([clear((*xy(t,852),282),(-cos(radians(t)),-sin(radians(t)),0),390)
                                for t in (3,11,19)]),
}

def verify_exports(ref):
    import trimesh
    from scipy.spatial import cKDTree
    here=base.EXAMPLE/CASE
    def load(suffix):
        s=trimesh.load(here/f"reference.{suffix}",force="scene",process=False)
        faces=np.concatenate([m.triangles for m in s.dump()])
        return faces if suffix=="obj" else faces[:,:,[0,2,1]]*[100,-100,100]
    def check(x,y):
        assert len(x)==len(y)
        tree=cKDTree(y.mean(1))
        for a,choices in zip(x,tree.query_ball_point(x.mean(1),r=.001),strict=True):
            assert any(np.linalg.norm(a[:,None,:]-y[i][None,:,:],axis=2).min(1).max()<.001
                       for i in choices)
    a,b=load("obj"),load("glb")
    for x,y in ((ref,a),(a,ref),(ref,b),(b,ref)):
        check(x,y)
    return len(a)

def control():
    from curve_reference import band
    from reference_geometry import Study, mesh
    p,_=triangles()
    selfsame=base.score(CASE,p,p)
    translated=base.score(CASE,p,p+[120,0,0])
    slab,_=mesh(Study().box("wrong_core","limestone",-405,415,-525,280,57,70))
    plugged=band("wrong_window", "amber",-111,-98,793,821,
                 lambda t,r:deck(t)+38,lambda t,r:deck(t)+103)
    blocked=base.score(CASE,p,np.concatenate((p,plugged[2][plugged[3]])))
    patched=base.score(CASE,p,np.concatenate((p,slab)))
    assert selfsame["geometric_pass"],[k for k,v in selfsame["feature_groups"].items() if not v["pass"]]
    assert not translated["geometric_pass"]
    assert not blocked["feature_groups"]["radial_opening_1"]["pass"]
    assert not patched["feature_groups"]["crescent_center_void"]["pass"]
    return {"exported_triangles":verify_exports(p),"identical":selfsame["geometric_pass"],
            "shifted_pass":translated["geometric_pass"],"shifted_mean_iou":translated["mean_iou"],
            "plugged_slot_pass":blocked["feature_groups"]["radial_opening_1"]["pass"],
            "plugged_mean_iou":blocked["mean_iou"],
            "filled_crescent_pass":patched["feature_groups"]["crescent_center_void"]["pass"],
            "filled_crescent_mean_iou":patched["mean_iou"]}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--controls",action="store_true")
    ap.add_argument("--map",type=Path)
    ap.add_argument("--meshes",type=Path)
    ap.add_argument("--out",type=Path)
    a=ap.parse_args()
    if a.controls:
        result=control()
    else:
        if not a.map or not a.meshes: ap.error("--map and --meshes required")
        points,colors=triangles()
        try:
            candidate,coverage=base.native(a.map,a.meshes)
        except (ValueError,KeyError,OSError,BadZipFile,struct.error) as ex:
            candidate=np.empty((0,3,3))
            coverage={"placed_objects":0,"valid_meshed_objects":0,
                      "issues":[{"code":"native_input_unavailable","detail":str(ex)}]}
        over_budget=coverage["placed_objects"]>BUDGET
        result={"case":CASE,"origin_cm":base.ORIGIN.tolist(),"native_coverage":coverage,
                "budget_exceeded":over_budget,"effective_seal_sha256":base.sha256(SEAL),
                "client_status":"not_tested","material_status":"requires_textured_review"}
        if coverage["issues"] or not len(candidate):
            result.update(geometric_status="unavailable",geometric_pass=False)
        else:
            result["geometry"]=base.score(CASE,points,candidate)
            result["geometric_status"]="complete"
            result["geometric_pass"]=result["geometry"]["geometric_pass"] and not over_budget
            if a.out:
                a.out.mkdir(exist_ok=True,parents=True)
                base.make_sheet(CASE,points,colors,"Reference C").save(a.out/"reference.png")
                base.make_sheet(CASE,candidate,None,"Native C (neutral)").save(a.out/"native.png")
    data=json.dumps(result,indent=2,allow_nan=False)+"\n"
    if a.out:
        a.out.mkdir(exist_ok=True,parents=True)
        (a.out/"result.json").write_text(data,encoding="utf-8")
    print(data,end="")
if __name__=="__main__":
    main()
