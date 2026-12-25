"""Allocate a global static-prop budget before selecting the trial sector.

A survey is placement evidence, not source geometry. Only measured source geometry
and explicitly identified proxy landmarks can become proposed native operations.
"""
from __future__ import annotations
from collections import Counter, defaultdict
import math
from hashlib import sha256
from pathlib import Path
import json

import numpy as np
from scipy.spatial import cKDTree
from shapely import STRtree, box, linestrings
from .sector_surface import extract, unit

MAX_RECORDS=3000

def numbers(value, shape, what):
    a=np.asarray(value,float)
    if a.shape!=shape or not np.isfinite(a).all(): raise ValueError(f"{what}: expected finite shape {shape}")
    return a

class Walk:
    def __init__(self, survey):
        polys=survey.get("walkable",[])
        if not isinstance(polys,list) or not 1<=len(polys)<=100000:
            raise ValueError("Supply measured whole-map walkable polygons in game cm; region-only input is not a map-wide budget.")
        points=[]
        for p in polys:
            vs=np.asarray(p,float)
            if vs.ndim!=2 or vs.shape[1]!=3 or not 3<=len(vs)<=256 or not np.isfinite(vs).all():
                raise ValueError("walkable polygons must have 3–256 finite XYZ corners.")
            # Convex surface survey. Shared vertices and fan samples are deduplicated.
            points.extend(vs.tolist())
            for j in range(1,len(vs)-1):
                a,b,c=vs[[0,j,j+1]]
                N=max(1,min(80,math.ceil(max(np.linalg.norm(a-b),np.linalg.norm(b-c),np.linalg.norm(c-a))/220.)))
                points.extend((a+(b-a)*(i/N)+(c-a)*(k/N)).tolist() for i in range(N+1) for k in range(N+1-i))
                points.append(((a+b+c)/3).tolist())
                if len(points)>400000: raise ValueError("Walk survey exceeds 400,000 bounded samples.")
        self.pts=np.unique(np.round(points,1),axis=0)
        self.lo=self.pts.min(0); self.hi=self.pts.max(0)
        self.xyz=cKDTree(self.pts); self.xy=cKDTree(self.pts[:,:2])
        # One eye per 4 m × 4 m and per distinct deck, retaining low tunnels.
        bins=np.floor((self.pts-self.lo)/[400,400,160]); _,idx=np.unique(bins,axis=0,return_index=True)
        self.eyes=self.pts[idx]+[0,0,float(survey.get("eye_height_cm",150))]
        extra=np.asarray(survey.get("eyes_cm",[]),float)
        if extra.size:
            if extra.ndim!=2 or extra.shape[1]!=3 or not np.isfinite(extra).all(): raise ValueError("Invalid survey eyes")
            self.eyes=np.vstack((self.eyes,extra))
        self.etree=cKDTree(self.eyes)
    def eligible(self,bounds):
        return np.all(bounds[1]>=self.lo-[4000,4000,750]) and np.all(bounds[0]<=self.hi+[4000,4000,2300])

def _bbox(r):
    c=np.asarray(r["c"]); size=np.asarray(r["size"])
    ex=(np.abs(np.array([r[k] for k in ("u","v","n")]))*size[:,None]).sum(0)/2
    return c-ex,c+ex

def _landmarks(survey):
    out=[];ids=set()
    for o in survey.get("landmarks",[]):
        name=str(o["id"])
        if not name or len(name)>180 or name in ids: raise ValueError("Duplicate/invalid landmark ID.")
        ids.add(name)
        c=numbers(o["center_cm"],(3,),"landmark center");sz=numbers(o["size_cm"],(3,),"landmark size")
        R=numbers(o.get("axes",np.eye(3)),(3,3),"landmark axes")
        if min(sz)<=0 or max(sz)>100000 or not np.allclose(R@R.T,np.eye(3),atol=.015) or np.linalg.det(R)<.97:
            raise ValueError("Landmark dimensions or proper orthogonal axes invalid.")
        if not o.get("evidence"):raise ValueError("Landmark needs explicit evidence; do not infer a solid box from a prop classname.")
        role=o.get("role","landmark")
        if role not in ("cover","landmark","backdrop"): raise ValueError("Invalid landmark role.")
        out.append(dict(kind="box",role=role,c=c.tolist(),size=sz.tolist(),u=R[0].tolist(),v=R[1].tolist(),n=R[2].tolist(),
                    material=str(o.get("material","unknown")),evidence=str(o["evidence"])[:300],
                    source=[name],force=bool(o.get("force",False)),asset=o.get("asset"),landmark=True))
    return out

def _visibility(rows, walk, count=4):
    """Targeted finite eye rays vs fitted opaque panel rectangles, in all 3 axes.
    This is sampled visibility, not omniscience. Opaque inclines can occlude;
    small/transparent/prop proxies cannot become an occlusion authority."""
    centers=np.array([r["c"] for r in rows]); reach=float(6500)
    geom=[]; ix=[]
    for i,r in enumerate(rows):
        if r["kind"]!="panel" or min(r["size"][:2])<40 or any(k in r["material"].lower() for k in ("glass","grate","transparent","fence","rail")):continue
        lo,hi=_bbox(r); geom.append(box(lo[0]-.1,lo[1]-.1,hi[0]+.1,hi[1]+.1));ix.append(i)
    tree=STRtree(geom)
    u=np.array([r["u"] for r in rows]);v=np.array([r["v"] for r in rows]);n=np.array([r["n"] for r in rows])
    sz=np.array([r["size"] for r in rows]); closest=min(len(walk.eyes), max(count*4,16))
    d,idx=walk.etree.query(centers,k=closest)
    d=np.asarray(d).reshape(len(rows),closest);idx=np.asarray(idx).reshape(len(rows),closest)
    visible=np.zeros(len(rows),int); attempts=np.zeros(len(rows),int); ix=np.asarray(ix,dtype=int)
    for j in np.unique(np.linspace(0,closest-1,min(count,closest)).astype(int)):
        ids=np.flatnonzero(d[:,j]<reach)
        for offset in (0.,.36,-.36):
            dest=centers[ids]+offset*(u[ids]*sz[ids,0:1]+v[ids]*sz[ids,1:2])
            eyes=walk.eyes[idx[ids,j]]
            for a in range(0,len(ids),240):
                inds=ids[a:a+240]; start=eyes[a:a+240]; end=dest[a:a+240]; dr=end-start
                visible_ray=np.ones(len(inds),bool)
                if len(ix):
                    ray,w=tree.query(linestrings(np.stack([start[:,:2],end[:,:2]],axis=1)))
                    wall=ix[w]; den=np.einsum("ij,ij->i",dr[ray],n[wall])
                    t=np.divide(np.einsum("ij,ij->i",centers[wall]-start[ray],n[wall]),den,
                                out=np.full_like(den,-1),where=abs(den)>1e-8)
                    margin=2./np.maximum(3,np.linalg.norm(dr[ray],axis=1))
                    take=(t>margin)&(t<1-margin)&(wall!=inds[ray])
                    ray,wall,t=ray[take],wall[take],t[take]
                    q=start[ray]+t[:,None]*dr[ray]-centers[wall]
                    hits=(abs(np.einsum("ij,ij->i",q,u[wall]))<sz[wall,0]/2-1)&(
                          abs(np.einsum("ij,ij->i",q,v[wall]))<sz[wall,1]/2-1)
                    visible_ray[ray[hits]]=False
                visible[inds]+=visible_ray.astype(int);attempts[inds]+=1
    return visible,attempts

def _apportion(cap, weights, floors, demand):
    """Reserve operational minima globally, then distribute using largest remainders."""
    keys=sorted(demand)
    minima={k:min(floors[k],demand[k]) for k in keys}
    infeasible=sum(minima.values())>cap
    out={k:0 if infeasible else minima[k] for k in keys}
    while sum(out.values())<min(cap,sum(demand.values())):
        rem=cap-sum(out.values()); cand=[k for k in keys if out[k]<demand[k]]
        if not cand:break
        w=np.array([minima[k] if infeasible else weights[k] for k in cand],float)
        if sum(w)<=0:w[:]=1.
        shares=rem*w/w.sum()
        for k,x in zip(cand,shares): out[k]+=min(demand[k]-out[k],math.floor(x))
        for i in sorted(range(len(cand)),key=lambda i:(-(shares[i]%1),cand[i])):
            k=cand[i]
            if out[k]<demand[k] and sum(out.values())<cap:out[k]+=1
    return out,infeasible

def fixed_exterior_contract(selected, discarded, ceiling, total):
    """Explicit owner budget for a fresh source-derived plan. Retain all locked
    seams and landmarks. Prefer existing global choices; do not fill unused
    demand or transfer the external allowance into the local sector."""
    if type(ceiling) is not int or not 1<=ceiling<total:
        raise ValueError("Outside allocation must leave capacity for both the sector and the global reserve.")
    original={r['id'] for a in selected.values() for r in a}; pools={g:[*selected[g],*discarded[g]] for g in ('target','shared','rest')}
    def pick(pool,cap):
        locked=[r for r in pool if r.get('force') or r.get('owner')=='shared' and r['id'] in original]
        if len(locked)>cap:raise ValueError("Declared allocation cannot retain the fixed seams/landmarks. Increase its ceiling or decline the reallocation.")
        flags={r['id'] for r in locked};order=sorted((r for r in pool if r['id'] not in flags),key=lambda r:(r['id'] not in original,not r['minimum'],-r['priority'],r['id']))
        return locked+order[:cap-len(locked)]
    chosen=pick(pools['rest'],ceiling)+pick(pools['target']+pools['shared'],total-ceiling)
    ids={r['id'] for r in chosen}
    new={g:[r for r in pools[g] if r['id'] in ids] for g in pools}
    deleted={g:[r for r in pools[g] if r['id'] not in ids] for g in pools}
    return new,deleted

def plan(ref, survey, *, budget=3000, reserve=90, retain_context=False, outside_allocation=None, whole_supplied_scene=False):
    if not isinstance(budget,int) or not 1<=budget<=MAX_RECORDS or not 0<=reserve<budget:
        raise ValueError("Budget must be 1..3000 and reserve smaller than budget.")
    roi=numbers(survey["roi_cm"],(6,),"roi_cm")
    if np.any(roi[:3]>=roi[3:]):raise ValueError("ROI min must precede max.")
    for key,lo,hi in (("edge_cm",1,50),("plane_tolerance_cm",.2,40),("eye_height_cm",20,240)):
        v=float(survey.get(key,{"edge_cm":3,"plane_tolerance_cm":9,"eye_height_cm":150}[key]))
        if not math.isfinite(v) or not lo<=v<=hi: raise ValueError(f"{key} outside [{lo}, {hi}]")
    if whole_supplied_scene:
        bounds=np.asarray(ref.get('bounds_cm'),float)
        if outside_allocation is not None or bounds.shape!=(2,3) or np.any(bounds[0]<roi[:3]-1.) or np.any(bounds[1]>roi[3:]+1.):raise ValueError("Whole supplied-scene mode requires the complete supplied reference bounds and cannot spend a separate exterior allocation.")
    walk=Walk(survey)
    rows,stats=extract(ref,survey,walk.eligible,float(survey.get("plane_tolerance_cm",9)))
    from .sector_support import Support
    from .sector_walls import Walls
    support=Support(ref,survey); walls=Walls(ref,survey)
    structural=[r for r in rows if not support.redundant(r) and not walls.redundant(r)]
    stats["wall_unions"]=walls.stats
    stats["surface_candidates_replaced_by_grounded_support"]=len(rows)-len(structural)
    stats["survey_support_candidates"]=len(support.candidates)
    stats["survey_patches_without_measured_support"]=support.rejected
    rows=structural+support.candidates+walls.candidates+_landmarks(survey)
    if not rows: raise ValueError("No measured geometry in the playable survey envelope.")
    seen,attempt=_visibility(rows,walk)
    weights=defaultdict(float); demand=Counter(); floor=Counter(); ignored=Counter()
    grouped=defaultdict(list); evidence=Counter()
    for i,r in enumerate(rows):
        c=np.asarray(r["c"]); size=np.array(r["size"]); lo,hi=_bbox(r)
        outer=not (np.all(hi>=roi[:3]) and np.all(lo<=roi[3:]))
        inner=np.all(lo>=roi[:3]) and np.all(hi<=roi[3:])
        group="rest" if outer else "target" if inner else "shared"
        if r["kind"]=="box" and r.get("force"): group="target" if np.all(c>=roi[:3]) and np.all(c<=roi[3:]) else group
        ds,idx=walk.xy.query(c[:2],k=min(16,len(walk.pts))); dxy=np.atleast_1d(ds)
        height=(c[2]-walk.pts[np.atleast_1d(idx),2]); n=np.asarray(r["n"])
        j=int(np.argmin(np.hypot(dxy,height*.7))); dist=float(dxy[j]); dz=float(height[j])
        role=r.get("role")
        if r.get("wall_support"):dist=min(dist,r["distance_to_play_cm"])
        if not role:
            if abs(n[2])>.60 and -32<=dz<=44 and dist<=280:role="floor"
            elif abs(n[2])<.50 and dist<=430 and lo[2]-walk.pts[np.atleast_1d(idx)[j],2]<195 and hi[2]-walk.pts[np.atleast_1d(idx)[j],2]>20:role="wall"
            elif abs(n[2])>.60 and dz<0 and dist<160:role="underfloor"
            else:role="scenery"
        near=role in ("floor","wall","cover","solid")
        evidence[r["evidence"]]+=1
        area=float(np.prod(np.sort(size)[-2:])/10000)
        if not (r.get("force") or r.get("support") or (r.get("wall_support") and role=="wall")) and (not seen[i]) and not (near and dist<200):
            ignored["not_seen_from_sampled_eyes"]+=1;continue
        if area<.018 and not r.get("force"):ignored["sub_threshold_detail"]+=1;continue
        # Topology and measured landmarks precede facade accents. Diminishing
        # returns by area ensure one giant roof never outweighs a missing crate.
        k={"cover":8,"floor":4.7,"wall":3.5,"solid":3.3,"landmark":1.65,"underfloor":.8,"scenery":.9,"backdrop":.55}[role]
        vis=.36+.64*min(1.,seen[i]/max(1,attempt[i])/.4)
        score=k*(.28+np.sqrt(area))*vis/(1+max(0,dist-160)/950)
        if r.get("support"): score*=2.6
        if r.get("wall_support") and role=="wall":score=max(score,2.6*(1+np.sqrt(float(r["play_overlap_cm2"])/10000.)))*2.8
        hard=bool(r.get("force")) or (r.get("support") and area>.30) or (role=="floor" and area>3.5 and dist<145) or (role=="wall" and area>4 and dist<215) or (bool(r.get("wall_support")) and r["play_overlap_cm2"]>1500)
        r.update(id=f"s{i:06d}",role=role,owner=group,priority=round(float(score),5),minimum=hard,
                 seen=int(seen[i]),rays=int(attempt[i]),distance_to_survey_cm=round(dist))
        grouped[group].append(r);demand[group]+=1;floor[group]+=hard
        weights[group]+=min(14,.5+score)**.72
    for k in ("target","shared","rest"):demand[k]+=0
    if (not demand["rest"] and not whole_supplied_scene) or not (demand["target"]+demand["shared"]):
        raise ValueError("Cannot establish a proportional sector cap: measured play evidence must cover both the requested ROI and the rest of the map.")
    # The ROI is *not* an allocation zone. Build one whole-map programme in
    # a stable geometry grid. Adjacent crops therefore see the same global IDs;
    # a facade touching two crops is counted only once when their IDs are united.
    cell_rows=defaultdict(list);cell_demand=Counter();cell_min=Counter();cell_weight=Counter()
    for arr in grouped.values():
        for row in arr:
            cx,cy=(np.asarray(row["c"][:2])//1600).astype(int)
            cell=f"{cx}:{cy}";row["budget_cell"]=cell
            cell_rows[cell].append(row);cell_demand[cell]+=1
            cell_min[cell]+=bool(row["minimum"]);cell_weight[cell]+=min(14,.5+row["priority"])**.72
    cell_cap,overflow=_apportion(budget-reserve,cell_weight,cell_min,cell_demand)
    selected={k:[] for k in demand}; discarded={k:[] for k in demand}
    globally_selected=[]
    for cell,records in sorted(cell_rows.items()):
        order=sorted(records,key=lambda q:(not q.get("force",False),not q["minimum"],-q["priority"],q["id"]))
        for row in order[:cell_cap[cell]]:
            selected[row["owner"]].append(row);globally_selected.append(row["id"])
        for row in order[cell_cap[cell]:]:discarded[row["owner"]].append(row)
    frozen_cell_caps=dict(sorted(cell_cap.items()))
    if outside_allocation is not None:
        selected,discarded=fixed_exterior_contract(selected,discarded,outside_allocation,budget-reserve)
        globally_selected=[r['id'] for items in selected.values() for r in items]
        cell_cap=Counter(r['budget_cell'] for v in selected.values() for r in v)
    cap={k:len(v) for k,v in selected.items()}
    omitted={k:dict(Counter(r["role"] for r in v)) for k,v in discarded.items()}
    if (not cap["rest"] and not whole_supplied_scene) or (not cap["target"] and not cap["shared"]):
        raise ValueError("No global allocation in this crop or its complement at this budget.")
    chosen=selected["target"]+selected["shared"]
    included=[r for v in selected.values() for r in v]
    expected=sum(map(len,selected.values()))
    if expected+reserve>budget:raise AssertionError("Global allocation invariant")
    return {"schema":"pugc.sector-plan/1",**({"budget_scope":"whole supplied scene only; no larger map or exterior claimed"} if whole_supplied_scene else {}),"selection_basis":("fixed 1600cm XY map-wide cells; ROI assigned after global IDs selected" if outside_allocation is None else "creator declared separate exterior allowance for this fresh project; global preferences preserved within the two budgets"),"cell_allocation":dict(sorted(cell_cap.items())),
        **({"explicit_outside_allocation":outside_allocation,"local_allocation_ceiling":budget-reserve-outside_allocation,"prior_global_cell_allocation":frozen_cell_caps} if outside_allocation is not None else {}),
        "global_selection_sha256":sha256(("\n".join(sorted(globally_selected))+"\n").encode()).hexdigest(),"source_sha256":ref.get("source",{}).get("sha256"),"reference_alignment":ref.get("alignment"),"geometry_sha256":ref["geometry_sha256"],"roi_cm":roi.tolist(),
        "global_budget":budget,"unspent_reserve":reserve,"global_selected":expected,"unused_unallocated":budget-reserve-expected,
        "sector_cap":cap["target"]+cap["shared"],"map_allocation":cap,"source_demand":dict(demand),
        "structural_minimum_demand":dict(floor),"structural_minimum_infeasible":overflow,
        "missing_force_ids":[r["source"][0] for k in grouped for r in grouped[k] if r.get("force") and r["id"] not in {q["id"] for q in selected[k]}],
        "weights":{k:round(float(weights[k]),2) for k in demand},"per_owner_omissions":omitted,
        "survey":{"whole_map_polygons":len(survey["walkable"]),"samples":len(walk.pts),"eyes":len(walk.eyes),
            "bounds_cm":[walk.lo.tolist(),walk.hi.tolist()],"evidence":survey.get("evidence")},
        "ignored":dict(ignored),"measured":stats,"evidence_kinds":dict(evidence),"candidate_count":len(rows),
        "sector_roles":dict(Counter(r["role"] for r in chosen)),"items":chosen,
        **({"outside_context":selected["rest"]} if retain_context else {}),
        "notes":["Globally select from the full survey before cropping. Shared straddler IDs occur in each overlapping preview but count only once in the full map; union IDs when assembling adjacent previews.",
                 "The unspent reserve is global, not free detail for the tested sector.",
                 "Unseen means occluded or out of range for sampled eye rays, not invisible everywhere.",
                 "Reference boxes or landmark envelopes are not original collision meshes; inspect all uncertain landmarks.",
                 "A whole-map budget bound is not a whole-map playability or fidelity result."]}
