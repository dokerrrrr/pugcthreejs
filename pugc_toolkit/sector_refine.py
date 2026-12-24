"""Refine a selected sector's private interior slots against additional measured detail.
The world allocation is immutable: exact inherited seam IDs and forced landmarks
survive unchanged. Never use a rendered game picture as structural geometry.
"""
from hashlib import sha256
import json
import numpy as np
from .sector_refine_sheets import collect,proxy_sheets,relief_sheets
from .sector_refine_witness import witnesses,select

def signature(row):
    raw=[row["kind"],[round(float(x),2) for key in ("c","u","v","n","size") for x in row[key]],row.get("material","")]
    return sha256(json.dumps(raw,separators=(",",":")).encode()).hexdigest()

def refine(base,detail,survey,*,core=None,max_eyes=48,continuous=False):
    if base.get("schema")!="pugc.sector-plan/1":raise ValueError("Expected the original whole-map sector plan.")
    if type(max_eyes) is not int or not 8<=max_eyes<=96:raise ValueError("Choose between 8 and 96 sampled player positions.")
    roi=np.asarray(base["roi_cm"],float).reshape(2,3)
    if list(base["roi_cm"])!=survey.get("roi_cm") or not np.isfinite(roi).all() or np.any(roi[1]<=roi[0]):raise ValueError("Survey and plan must name the same valid ROI.")
    if core is not None:
        if core.get("geometry_sha256")!=base["geometry_sha256"]:raise ValueError("Base reference does not match the original whole-map plan.")
        expected=core.get("source",{}).get("sha256");alignment=core.get("alignment")
    else:expected=base.get("source_sha256");alignment=base.get("reference_alignment")
    if detail.get("geometry_sha256")!=base["geometry_sha256"] and (not expected or not alignment or detail.get("source",{}).get("sha256")!=expected or detail.get("alignment")!=alignment):
        raise ValueError("Detailed and original IR must be registered from the same source file and at the same alignment. Supply --base-reference for older plans.")
    allocation=base["map_allocation"];cap=base["sector_cap"]
    if not 1<=cap<=3000 or cap!=allocation["target"]+allocation["shared"] or cap+allocation["rest"]+base["unspent_reserve"]+base["unused_unallocated"]!=base["global_budget"]:
        raise ValueError("Invalid global allocation; never expand the quota for a detailed ROI.")
    tri,N,sizes,owner,names,mats=collect(detail,roi,context=700.)
    omitted_cards=0
    if continuous:
        from .sector_continuity import appearance_only
        nonstructural=np.array([appearance_only(m) for m in mats])[owner]
        omitted_cards=int(nonstructural.sum());use=~nonstructural
        tri,N,sizes,owner=tri[use],N[use],sizes[use],owner[use]
    options,ng=proxy_sheets(tri,N,sizes,owner,names,mats,roi)
    relief,bad_relief=relief_sheets(tri,N,sizes,owner,names,mats,roi);options.extend(relief)
    continuity=None
    if continuous:
        from .sector_continuity import propose
        sheets,components=propose(tri,N,sizes,owner,names,mats,roi);options.extend(sheets)
        continuity={"large_measured_components":components,"proposed":len(sheets),"nonstructural_card_triangles_not_walls":omitted_cards}
    rows=[dict(r) for r in base["items"]]
    if not 0<len(rows)<=cap or len({r["id"] for r in rows})!=len(rows):raise ValueError("Incomplete or duplicate base placements.")
    existing={signature(r) for r in rows}
    for r in options:
        k=signature(r)
        if k in existing:continue
        existing.add(k);r.update(id="rr-"+k[:24],owner="target",minimum=False,force=False);rows.append(r)
    if len({r["id"] for r in rows})!=len(rows):raise AssertionError("Local candidate identity collision.")
    see_through=np.array([any(x in m.lower() for x in ("glass","grate","transparent","chainlink","fence","rail")) for m in mats])
    opaque=~see_through[owner]
    pt,norm,kind,freq,eye_count=witnesses(tri[opaque],N[opaque],survey,roi,max_eyes=max_eyes,context_cm=700.)
    if continuous:
        from .sector_continuity import visible_area_samples
        points,norms=visible_area_samples(sheets,tri[opaque],N[opaque],survey,roi,max_eyes)
        pt=np.vstack((pt,points));norm=np.vstack((norm,norms))
        kind=np.r_[kind,np.full(len(points),3,dtype=int)];freq=np.r_[freq,np.ones(len(points))]
        continuity["line_of_sight_area_samples"]=len(points)
    locked=[bool(r.get("force")) or r.get("owner")=="shared" or r.get("role")=="cover" for r in rows]
    selected,report=select(rows,locked,pt,norm,kind,freq,cap)
    if continuity is not None:
        continuity["selected_new_ids"]=sum(str(rows[i].get("evidence","")).startswith("large inscribed") for i in selected)
        report["continuous_surfaces"]=continuity
    chosen=[rows[i] for i in selected]
    if continuous:
        from .sector_continuity import backing_layers
        chosen,offset_report=backing_layers(chosen,roi);continuity.update(offset_report)
    locked_seam=[r["id"] for r in base["items"] if r["owner"]=="shared"]; final_seam=[r["id"] for r in chosen if r["owner"]=="shared"]
    if locked_seam!=final_seam or len(chosen)>cap:raise AssertionError("Refinement changed the shared seam or quota.")
    from collections import Counter
    cuts=[r["id"] for r in base["items"] if r["id"] not in {c["id"] for c in chosen}]
    report.update({"parent_plan_selection_sha256":base["global_selection_sha256"],"detail_geometry_sha256":detail["geometry_sha256"],"source_triangles_examined":len(tri),"source_plane_clusters":ng,"omitted_optional_relief_components_due_to_topology":bad_relief,"sampled_play_eyes":eye_count,"interior_replacements":len(cuts),"unchanged_shared_ids":locked_seam,"released_original_ids":cuts,"measured_local_native_ids_sha256":sha256(("\n".join(sorted(r["id"] for r in chosen))+"\n").encode()).hexdigest(),
    "meaning":"Original world programme determines the cap and original seam IDs. This local interior edit is not a reallocation of other sectors; its own selected-ID hash is separate."})
    return {**base,"items":chosen,"sector_roles":dict(Counter(r["role"] for r in chosen)),"refinement":report,"notes":[*base["notes"],"Refinement samples actual visible geometry from within the measured play space, not the examiner's cameras. A wall shell covers only its measured projection. Empty slots are not padded with zero-observation scenery. Recheck the saved .pugc."]}
