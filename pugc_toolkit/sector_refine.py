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
    # New solvers can disagree by a few 1e-14 cm on a decimal midpoint
    # across supported NumPy/GEOS builds without changing one native byte.
    # Canonicalize only the new families; historical/default IDs stay immutable.
    new=any(k in row for k in ("ribbon_height_error_cm","span_depth_cm","certified_solid"))
    def coord(x):
        if not new:return round(float(x),2)
        val=round(round(float(x),8),2)
        return 0. if val==0 else val
    raw=[row["kind"],[coord(x) for key in ("c","u","v","n","size") for x in row[key]],row.get("material","")]
    return sha256(json.dumps(raw,separators=(",",":")).encode()).hexdigest()

def refine(base,detail,survey,*,core=None,max_eyes=48,continuous=False,solid_backings=False,solid_source=None,structural_spans=False,selection_cap=None,recessed_paving=False,evidence_sink=None,important_placed=(),separate_placed=False):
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
    if structural_spans and not continuous:raise ValueError("--structural-spans requires --continuous-surfaces.")
    if solid_source is not None and not solid_backings or solid_backings and not continuous:
        raise ValueError("Use --solid-source only with --solid-backings and --continuous-surfaces.")
    if selection_cap is not None:
        if type(selection_cap)is not int or not 1<=selection_cap<=cap:raise ValueError("Elective cap must not exceed the original fixed sector budget.")
        cap=selection_cap
    tri,N,sizes,owner,names,mats=collect(detail,roi,context=700.)
    omitted_cards=0
    if continuous:
        from .sector_continuity import appearance_only
        nonstructural=np.array([appearance_only(m) for m in mats])[owner]
        omitted_cards=int(nonstructural.sum());use=~nonstructural
        tri,N,sizes,owner=tri[use],N[use],sizes[use],owner[use]
    measured=(tri,N,sizes,owner);excluded_parts={};split_report={}
    if separate_placed:
        from .sector_prop_identity import structural_parts
        from collections import Counter as Tally
        keep,excluded_parts=structural_parts(detail,names);mask=keep[owner]
        split_report={'separate_discrete_original_props':dict(Tally(excluded_parts.values())),'discrete_or_thin_prop_triangles_excluded_from_architectural_proposals':int((~mask).sum()),'kept_in_original_player_view_evidence':True}
        tri,N,sizes,owner=tri[mask],N[mask],sizes[mask],owner[mask]
        if not len(tri):raise ValueError("No structural source faces remain after separating positioned props. Supply level geometry and a real floor.")
    options,ng=proxy_sheets(tri,N,sizes,owner,names,mats,roi)
    relief,bad_relief=relief_sheets(tri,N,sizes,owner,names,mats,roi);options.extend(relief)
    continuity=None
    if continuous:
        from .sector_continuity import propose
        sheets,components=propose(tri,N,sizes,owner,names,mats,roi);options.extend(sheets)
        continuity={"large_measured_components":components,"proposed":len(sheets),"nonstructural_card_triangles_not_walls":omitted_cards}
    if structural_spans:
        from .sector_spans import proposals,consolidate_source_parts
        flat,planeN,plane_report=consolidate_source_parts(tri,N,sizes,owner,mats)
        spans,ngroups=proposals(flat,planeN,sizes,owner,names,mats,roi);options.extend(spans)
        from .sector_ribbons import proposals as walk_ribbons
        ribbons,ribbon_report=walk_ribbons(tri,N,sizes,owner,names,mats,roi);options.extend(ribbons)
        from .sector_paving import broad_paving
        paving,pave_stat=broad_paving(tri,N,sizes,owner,names,mats,roi,survey) if recessed_paving else ([],{"mode":"research_alternative_not_selected_by_default"});options.extend(paving)
        continuity["structural_spans"]={"recessed_paving":pave_stat,"source_projected_components":ngroups,"candidates":len(spans),"walk_ribbons":ribbon_report,**plane_report}
    cert=[];volumes=[];solid_report=None
    if solid_backings:
        from .sector_backing import propose as volume_proposals,convex_mesh_solids,bsp_solids
        volumes=list(convex_mesh_solids({**detail,'parts':[p for p in detail['parts'] if p['id'] not in excluded_parts]},roi))
        if solid_source is not None:volumes+=bsp_solids(solid_source,detail,roi)
        cuboids,cert=volume_proposals(volumes,roi)
        from .sector_backing import filter_visible_boxes
        cuboids,volume_counts=filter_visible_boxes(cuboids,tri,N,owner,mats,survey,roi);options.extend(cuboids)
        solid_report={"closed_convex_sources":len(volumes),"inscribed_cuboid_candidates":len(cuboids),"source_world_brushes_used":solid_source is not None,**volume_counts}
        continuity["solid_backings"]=solid_report
    rows=[dict(r) for r in base["items"]]
    if not 0<len(rows)<=base["sector_cap"] or len({r["id"] for r in rows})!=len(rows):raise ValueError("Incomplete or duplicate base placements.")
    # Proven source prop identities compete before optional scenery; never use unknown pivots as a solid.
    free=cap-sum(bool(r.get("force")) or r.get("owner")=="shared" or r.get("role")=="cover" for r in rows)
    if any(r.get("origin_family")!="placed_prop_render" or not r.get("source_instance") or r.get("role")!="cover" for r in important_placed):raise ValueError("A priority cover must be a confirmed source component, not a generic role.")
    options=list(important_placed[:min(max(0,free),max(1,cap//12))])+options
    existing={signature(r):j for j,r in enumerate(rows)}
    for r in options:
        k=signature(r)
        if k in existing:
            if r.get("span_layouts"):
                old=rows[existing[k]]
                for group in r["span_layouts"]:
                    if group not in old.get("span_layouts",[]):old.setdefault("span_layouts",[]).append(group)
            continue
        existing[k]=len(rows);r.update(id="rr-"+k[:24],owner="target",minimum=False,force=False);rows.append(r)
    if len({r["id"] for r in rows})!=len(rows):raise AssertionError("Local candidate identity collision.")
    tri,N,sizes,owner=measured
    see_through=np.array([any(x in m.lower() for x in ("glass","grate","transparent","chainlink","fence","rail")) for m in mats])
    opaque=~see_through[owner]
    pt,norm,kind,freq,eye_count=witnesses(tri[opaque],N[opaque],survey,roi,max_eyes=max_eyes,context_cm=700.)
    if continuous:
        from .sector_continuity import visible_area_samples
        points,norms=visible_area_samples(sheets,tri[opaque],N[opaque],survey,roi,max_eyes)
        pt=np.vstack((pt,points));norm=np.vstack((norm,norms))
        kind=np.r_[kind,np.full(len(points),3,dtype=int)];freq=np.r_[freq,np.ones(len(points))]
        if structural_spans:
            from .sector_area_evidence import sample
            area_pts,area_norm=sample(tri[opaque],N[opaque],sizes[opaque],owner[opaque],mats,survey,roi,max_eyes)
            # This is source-only evidence: unlike candidate-based samples it also
            # sees continuous original surfaces for which no perfect stock fit exists.
            pt=np.vstack((pt,area_pts));norm=np.vstack((norm,area_norm))
            kind=np.r_[kind,np.full(len(area_pts),4,dtype=int)];freq=np.r_[freq,np.ones(len(area_pts))]
            continuity["original_visible_area_samples"]=len(area_pts)
        continuity["line_of_sight_area_samples"]=len(points)
    locked=[bool(r.get("force")) or r.get("owner")=="shared" or r.get("role")=="cover" for r in rows]
    if structural_spans:
        from .sector_spans import graded_select
        selected,report=graded_select(rows,locked,pt,norm,kind,freq,cap)
        from .sector_spans import restore_observed_remainders
        selected,remaining=restore_observed_remainders(rows,selected,cap);report.update(remaining,unused_sector_slots_no_positive_gain=cap-len(selected))
        continuity["structural_spans"]["recessed_paving"]["selected"]=sum(bool(rows[i].get("paving_backing")) for i in selected)
        continuity["structural_spans"]["selected"]=sum("span_depth_cm" in rows[i] for i in selected)
        continuity["structural_spans"]["walk_ribbons"]["selected"]=sum("ribbon_height_error_cm" in rows[i] for i in selected)
    else:selected,report=select(rows,locked,pt,norm,kind,freq,cap)
    if continuity is not None:
        continuity["selected_new_ids"]=sum(str(rows[i].get("evidence","")).startswith("large inscribed") for i in selected)
        report["continuous_surfaces"]=continuity
    if evidence_sink is not None:evidence_sink.update(rows=rows,points=pt,normals=norm,kinds=kind,frequency=freq)
    chosen=[rows[i] for i in selected]
    if structural_spans:
        from .sector_floor_extend import extend
        chosen,expansion=extend(chosen,tri[opaque],N[opaque],owner[opaque],mats,roi,volumes);continuity["structural_spans"]["whole_floor_extensions"]=expansion
        from .sector_floor_finish import material_rows
        chosen,fm=material_rows(chosen,tri[opaque],N[opaque],owner[opaque],mats);continuity["structural_spans"]["original_outer_ground_finishes"]=fm
    if continuous:
        from .sector_continuity import backing_layers
        chosen,offset_report=backing_layers(chosen,roi);continuity.update(offset_report)
    if solid_backings:
        from .sector_backing import certify_backing,annotate_faces,sampled_hidden_backings
        chosen,num=certify_backing(chosen,cert);chosen=annotate_faces(chosen,pt,norm);chosen,hide=sampled_hidden_backings(chosen,tri[opaque],N[opaque],survey,roi);solid_report.update(hide);solid_report.update(selected_inscribed_cuboids=sum(bool(r.get("certified_solid")) for r in chosen),certified_one_sided_panels=num)
    locked_seam=[r["id"] for r in base["items"] if r["owner"]=="shared"]; final_seam=[r["id"] for r in chosen if r["owner"]=="shared"]
    if locked_seam!=final_seam or len(chosen)>cap:raise AssertionError("Refinement changed the shared seam or quota.")
    from collections import Counter
    cuts=[r["id"] for r in base["items"] if r["id"] not in {c["id"] for c in chosen}]
    report.update({**split_report,"parent_plan_selection_sha256":base["global_selection_sha256"],"detail_geometry_sha256":detail["geometry_sha256"],"source_triangles_examined":len(tri),"source_plane_clusters":ng,"omitted_optional_relief_components_due_to_topology":bad_relief,"sampled_play_eyes":eye_count,"interior_replacements":len(cuts),"unchanged_shared_ids":locked_seam,"released_original_ids":cuts,"measured_local_native_ids_sha256":sha256(("\n".join(sorted(r["id"] for r in chosen))+"\n").encode()).hexdigest(),
    "meaning":"Original world programme determines the cap and original seam IDs. This local interior edit is not a reallocation of other sectors; its own selected-ID hash is separate."})
    hints={}
    if structural_spans:
        from .sector_finishes import material_hints
        hints=material_hints(detail,{r["material"] for r in chosen})
    return {**base,**({"source_finish_hints":hints} if hints else {}),"items":chosen,"sector_roles":dict(Counter(r["role"] for r in chosen)),"refinement":report,"notes":[*base["notes"],"Refinement samples actual visible geometry from within the measured play space, not the examiner's cameras. A wall shell covers only its measured projection. Empty slots are not padded with zero-observation scenery. Recheck the saved .pugc."]}
