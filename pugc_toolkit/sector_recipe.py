"""Convert an editable sector proposal into standard compose operations.

No source mesh is injected into a map. The native mesh determines pivot, real
dimensions and legal scale. Geometric predictions remain separate from QA.
"""
from hashlib import sha256
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from .mesh_library import MeshLibrary


def palette_default(r):
    m=str(r.get("material","")).lower()
    if r["kind"]=="box":
        return 16070 if any(s in m for s in ("wood","crate","box","tarp")) or r["role"]=="cover" else 16200
    # These panel models use local XY as their face. Crenellated masonry may
    # have a matching tint but is deliberately not accepted as a closed wall.
    if any(s in m for s in ("wood","timber","plank")): return 13016
    if any(s in m for s in ("sand","dirt","soil")): return 13008
    if any(s in m for s in ("pave","tile","road","asphalt","stone","brick")):return 13011
    return 13003


def recipe(plan, base, meshes, overrides=None, *, finish=None):
    if plan.get("schema")!="pugc.sector-plan/1":raise ValueError("Expected a sector-plan document.")
    if len(plan["items"])>plan["sector_cap"] or plan["sector_cap"]+plan["map_allocation"]["rest"]+plan["unspent_reserve"]>plan["global_budget"]:
        raise ValueError("Sector proposal exceeds its precommitted map-wide cap.")
    from .sector_edit import reviewed
    lib=MeshLibrary(meshes); bounds={}
    overrides=overrides or {}; ops=[]; face_cache={}; measured_selections={}; unconfirmed=[]
    rows,notes=reviewed(plan,overrides)
    palette=overrides.get("materials",{}); edits=overrides.get("items",{})
    if not isinstance(palette,dict) or not isinstance(edits,dict):raise ValueError("Override materials/items must be objects.")
    existing=len(__import__("json").loads(Path(base).read_text())["instances"])
    if existing>plan["unspent_reserve"]:raise ValueError("Existing base records exceed the global reserve. Count them when planning.")
    shared_contract = [];solid_choices={};sunk=[]
    if finish is not None:
        from .sector_native_panel import choose as choose_finish
        finish.collecting=True
        for r in rows:
            if r['kind']!='panel' or r.get('owner')=='shared' or not finish.active(r) or not plan.get('refinement'):continue
            if edits.get(r['id'],{}).get('objectId') or palette.get(r['material']) or r.get('asset'):continue
            wanted=np.array(r['size'],float);wanted[:2]+=.8;wanted[2]=max(4,min(16,.035*min(wanted[:2])))
            choose_finish(r,wanted,int(palette_default(r)),lib,face_cache,finish)
        finish.freeze()
    for r in rows:
        key=r["id"]; e=edits.get(key,{})
        seam = r.get("owner")=="shared"
        override=(r.get("asset") if seam else e.get("objectId",palette.get(r["material"],r.get("asset"))))
        oid=int(override or palette_default(r))
        mat=np.array([r[k] for k in ("u","v","n")],dtype=float).T
        if not np.allclose(mat.T@mat,np.eye(3),atol=.02) or np.linalg.det(mat)<.97:raise ValueError("Invalid candidate orientation.")
        loc=np.array(r["c"],float); wanted=np.array(r["size"],float)
        wall=r["kind"]=="panel"
        if wall:
            wanted[:2]+=.8 # small seam allowance, bounded in cm
            wanted[2]=max(4,min(16,.035*min(wanted[:2])))
        measured=None;basis_change=np.eye(3)
        if wall and not seam and override is None and plan.get("refinement"):
            from .sector_native_panel import choose
            measured=choose(r,wanted,oid,lib,face_cache,finish)
            if measured:
                oid,basis_change,report=measured
                if report.get("hidden_native_depth_cm") is not None:
                    wanted[2]=report["hidden_native_depth_cm"]
                    if r.get("backing_certificate"):sunk.append({"id":key,"certificate":r["backing_certificate"],"actual_depth_cm":round(float(wanted[2]),3),"allowance_cm":r["backing_allowance_cm"]})
                wanted=abs(basis_change).T@wanted
                mat=mat@basis_change
                measured_selections[oid]=measured_selections.get(oid,0)+1
            else:unconfirmed.append(key)
        def pose(asset):
            if asset not in bounds:
                g=lib.geometry(asset); a=np.asarray(g.vertices)*100
                bounds[asset]=np.stack([a.min(0),a.max(0)])
            b=bounds[asset];ext=b[1]-b[0]
            if min(ext)<=0:raise ValueError("Degenerate native stock shape")
            mult=np.maximum(.1,np.round(wanted/ext,2));actual=ext*mult
            return b,mult,actual
        if not wall and r.get("certified_solid") and not seam and override is None:
            from .sector_native_backing import cuboid_native
            oid,orient,b,s,in_world_axes=cuboid_native(r,lib,face_cache);mat=mat@orient;actual=(b[1]-b[0])*s;wanted=abs(orient).T@wanted
            solid_choices[oid]=solid_choices.get(oid,0)+1
        else:b,s,actual=pose(oid)
        if wall and r.get("check_backing_depth") and not seam and override is None and measured is None:
            raise ValueError("No registered stock silhouette has allowed exposed and buried depth; do not pad unknown space.")
        if wall and override is None and measured is None and np.any(actual[:2]-wanted[:2]>np.maximum(3.,.04*wanted[:2])):
            oid=16200;b,s,actual=pose(oid)
        # Native 13016 has its textured flat face on local -Z. Preserve the
        # source normal and local handedness while exposing that face.
        if wall and oid==13016 and measured is None:mat=mat@np.diag([1.,-1.,-1.])
        target=loc-np.asarray(r["n"])*(abs(basis_change)@actual)[2]/2 if wall else loc
        q=Rotation.from_matrix(mat).as_quat(canonical=True)
        pos=target-mat@((b[0]+b[1])/2*s)
        ops.append({"op":"add","id":key,"fields":{"objectId":oid,"assembly":"sector-"+r["role"],
            "at_cm":pos.round(5).tolist(),"rotation_xyzw":q.round(12).tolist(),"scale":s.round(2).tolist()}})
        if seam:shared_contract.append(ops[-1])
        if np.max(np.abs(wanted-actual))>max(4,.07*max(wanted)):
            notes.append({"item":key,"native_dim_error_cm":np.round(actual-wanted,2).tolist()})
    base_hash=sha256(Path(base).read_bytes()).hexdigest()
    if not ops: raise ValueError("No retained candidate operations inside requested sector.")
    checks=[{"id":f"anchor-{i}","type":"position","instance":ops[i]["id"],
             "expected_cm":ops[i]["fields"]["at_cm"],"tolerance_cm":.05}
            for i in sorted({0,len(ops)//2,len(ops)-1})]
    return {"schema":1,"base_sha256":base_hash,"operations":ops,"checks":checks}, {
       "proposal_records":len(plan["items"]),"actual_records":len(ops),"existing":existing,
       "sector_cap":plan["sector_cap"],"global_reserve_remaining":plan["unspent_reserve"]-existing,
       "native_meshes_measured":len(bounds),"changes":notes,
       "shared_native_transform_count":len(shared_contract),"shared_native_operations_sha256":sha256(__import__("json").dumps(sorted(shared_contract,key=lambda op:op["id"]),sort_keys=True,separators=(",",":")).encode()).hexdigest(),
       "measured_opaque_panel_stock":measured_selections,**({"certified_solid_stock":solid_choices,"certified_burial":sunk} if solid_choices or sunk else {}),"unconfirmed_native_silhouette":unconfirmed,
       **({"visible_finish_matches":len(finish.rows),"visible_finish_examples":finish.rows[:10],"native_finish_dictionary":finish.dictionary,"candidate_stock_ids_from_catalog":len({oid for q in finish.stock_pool.values() for oid,_ in q}),"finish_evidence_by_source":{k:v.get("mode") for k,v in finish.hints.items()},
           "finish_limits":"Local area pixels on the exposed stock face, after all fit constraints. A photograph does not determine original albedo; BSP reflectivity is only a weak hint. No shader/visual acceptance."} if finish is not None else {}),
       "limits":"Base/recipe only. Compose the binary pair, check sector geometry using that saved pair, then review fixed views."}
