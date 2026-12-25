"""Single ordinary creator front door: source -> two editable structural map
alternatives and absolute visual review. Ambiguity is surfaced, never a fabricated
playability claim; all source-derived intermediates remain private local files."""
from __future__ import annotations
from pathlib import Path
from hashlib import sha256
import json,re,subprocess,sys
import numpy as np
from .refscene import build,write_ref,encoded
from .ugc_storage import atomic_write
from .resources import MESHES,TEXTURES
from .sector_survey import build_survey,_mesh_game,_nav_game,parse_nav16,_regular_bytes,MAX_INPUT
from .sector_plan import plan
from .sector_refine import refine
from .sector_recipe import recipe
from .sector_camera_route import make as cameras
from .sector_visual_compare import compare
def _read(p):return json.loads(Path(p).read_bytes())
def _save(p,x):atomic_write(p,encoded(x))
def _pin(path):
    from .ugc_project import read_saved_pair
    return read_saved_pair(path)[2]['pair_sha256']
def _cli(*args):
    call=subprocess.run([sys.executable,'-m','pugc_toolkit','--agent',*map(str,args)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:d=json.loads(call.stdout)
    except ValueError:raise ValueError("Native compose front door did not produce its documented result.")
    if call.returncode:raise ValueError(str(d.get('diagnostics',[]))[:1250])
    return d['data']
def named_floors(ref):
    """Only geometry actually labelled like a floor by the content author: no
    bounding-box top, guessed low slab, roof or generic horizontal surface."""
    selected=[]
    for r in ref['parts']:
        txt=(r['name']+' '+r['material']).casefold();words=set(re.findall(r'[a-z]+',txt))
        if words&{'roof','ceiling','cap','trim','decal','decals','fence','wall','rail','carpet','sign'} or not words&{'floor','floors','ground','walk','footway','walkway','sidewalk','street','pavement','paving','paver','pavers','road','ramp','stairs','landing','platform','deck'}:continue
        t=np.asarray(r['vertices_cm'])[np.asarray(r['faces'],int)];n=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);m=np.linalg.norm(n,axis=1)
        ix=np.flatnonzero(n[:,2]>.67*np.maximum(m,1e-9))
        if len(ix) and m[ix].sum()/2>=8000.:selected.append({'part':r['id'],'faces':ix.tolist()})
    if not selected:raise ValueError("No trustworthy author-labelled floor surfaces. Provide your source NAV, --floor-part or explicit --walkable-selection. A generic roof/top is not automatically a playable floor.")
    return selected
def marks_from_file(path,source,allow_nominal=False):
    if path is None:return [],{'mode':'no_external_landmarks','read':0}
    path=Path(path)
    if path.stat().st_size>16*1024*1024:raise ValueError("Local landmark evidence exceeds 16 MiB.")
    data=_read(path)
    if isinstance(data,list):return data,{'mode':'explicit_measured_boxes','read':len(data)}
    if not isinstance(data,dict):raise ValueError("Expected a bounded list of real measured landmarks.")
    if 'landmarks' in data:
        proof=data.get('reference',{})
        sig=proof.get('sha256') or (proof.get('source') or {}).get('sha256')
        if sig and sig!=source['source']['sha256']:raise ValueError("Landmark survey belongs to a different original source.")
        if 'alignment' in proof and proof['alignment']!=source['alignment']:raise ValueError("Landmark survey uses a different source alignment.")
        if not isinstance(data['landmarks'],list):raise ValueError("Landmarks must be a list.")
        allowed={'id','role','center_cm','size_cm','axes','material','evidence','force','asset','confidence'}
        kept=[];omitted=0
        for row in data['landmarks']:
            if not isinstance(row,dict) or set(row)-allowed-{'source_instance_id','paired_tarp_finish_only'}:raise ValueError("Unsupported fields in supplied landmark observations.")
            if row.get('confidence')=='nominal_proxy_not_exact' and not allow_nominal:omitted+=1;continue
            kept.append({k:v for k,v in row.items() if k in allowed})
        return kept,{'mode':'explicit_measured_boxes','read':len(kept),'supplied_landmarks':len(data['landmarks']),'nominal_unverified_not_selected':omitted,'explicit_nominal_allowed':bool(allow_nominal),'original_pin_verified':bool(sig)}
    if data.get('schema')!='reference-cover-v1' or data.get('units')!='cm' or not isinstance(data.get('cover'),list) or len(data['cover'])>10000:
        raise ValueError("Unrecognized landmark evidence. Supply actual measured boxes, not guessed pivot bounds.")
    found=[];unknown=0
    for item in data['cover']:
        if not isinstance(item,dict):raise ValueError("Invalid source cover item.")
        components=item.get('mesh_components_significant')
        if not components:unknown+=1;continue
        for comp in components:
            ob=comp.get('horizontal_minimum_obb_cm') or {};z=comp.get('z_minmax_cm');center=ob.get('center');dims=ob.get('size');ang=ob.get('yaw_deg')
            if not isinstance(z,list) or len(z)!=2 or not isinstance(center,list) or len(center)!=2 or not isinstance(dims,list) or len(dims)!=2 or not isinstance(ang,(int,float)):raise ValueError("A measured component requires its oriented footprint, angle and height interval.")
            f=np.deg2rad(ang);c,s=float(np.cos(f)),float(np.sin(f));label=str(item.get('model','unknown'));words=label.lower()
            # Broad shape is optional, not automatically a forced barricade.
            # A loose prop collection's AABB/unknown pivot is never a solid.
            found.append({'id':f"component-{item['id']}-{comp['mesh_component']}",'role':'landmark','center_cm':[*center,sum(z)*.5],'size_cm':[*dims,z[1]-z[0]],'axes':[[c,s,0],[-s,c,0],[0,0,1]],'material':'wood' if any(k in words for k in ('wood','crate','pallet')) else 'unknown','evidence':'Explicit local per-component measured oriented bounds: '+label+'; not collision or a guaranteed full volume.','force':False})
    return found,{'mode':'measured_per_component_only','read':len(found),'unlocalized_or_bounds_only_items_not_synthesized':unknown}
def run(a):
    from .sector_source_landmarks import parse_types
    confirmed,photos=parse_types(a.confirm_landmark_type,a.reference_photo)
    source=Path(a.source).resolve();dest=Path(a.out)
    if not source.is_file():raise ValueError("Supply the actual local source model/level.")
    if dest.exists() or dest.is_symlink():raise ValueError("Choose a new output directory; existing user files are not overwritten.")
    if a.chromium and a.no_preview:raise ValueError("Choose either textured replay with a local browser or --no-preview.")
    if a.region is not None and a.place:raise ValueError("Choose a measured region OR one or more source waypoint-place names.")
    if not 1<=a.budget<=3000 or not 0<=a.reserve<a.budget or (a.limit is not None and not 1<=a.limit<=a.budget-a.reserve):
        raise ValueError("Invalid whole-map budget, reserve or local object ceiling.")
    if not 0<=a.padding_cm<=800:raise ValueError("Named-region horizontal padding must be in 0..800 cm.")
    kwargs=dict(units_cm=a.unit_cm,up_axis=a.up,origin_cm=a.origin_cm,source_origin=a.source_origin,yaw_deg=a.yaw_deg,mirror_x=a.mirror_x,split=False,material_file=a.mtl)
    dest.mkdir(parents=True,exist_ok=False);private=dest/'local-reference-do-not-distribute';private.mkdir()
    core=build(source,**kwargs);write_ref(core,private/'whole.ref.json.gz',inputs=[source])
    navpath=a.nav
    if navpath is None and not a.walkable_selection and not a.floor_part and source.suffix.lower()=='.bsp' and source.with_suffix('.nav').is_file():navpath=source.with_suffix('.nav')
    nav=parse_nav16(_regular_bytes(navpath,MAX_INPUT)) if navpath is not None else None
    sfile=_read(a.walkable_selection) if a.walkable_selection else None
    provisional=not (nav or sfile or a.floor_part)
    if provisional:sfile=named_floors(core)
    if nav is not None:
        if sfile or a.floor_part:raise ValueError("Do not silently combine a NAV and a distinct walk annotation.")
        data,_=_nav_game(core,nav)
    else:data,_=_mesh_game(core,a.floor_part or (),sfile or ())
    if a.region:roi=list(a.region);origin='explicit_marked_region'
    else:
        if a.place:
            if not nav:raise ValueError("Named places need an actual local NAV; use --region for a mesh.")
            normalize=lambda s:re.sub(r'[^\w]+','',str(s).casefold())
            names={normalize(m.get('place')):m.get('place') for _,m in data if m.get('place')};asked={normalize(k) for k in a.place}
            unknown=asked-set(names)
            if unknown:raise ValueError("Unknown source waypoint place; supplied names: "+", ".join(map(str,sorted(names.values())))[:1300])
            polys=[q for q,m in data if normalize(m.get('place')) in asked];origin='source_named_places'
        else:polys=[q for q,m in data];origin='bounds_of_the_whole_supplied_walk_floor'
        allpts=np.vstack(polys);lo=allpts.min(0)-[a.padding_cm,a.padding_cm,160.];hi=allpts.max(0)+[a.padding_cm,a.padding_cm,820.];roi=np.r_[lo,hi].tolist()
    whole=not a.place and a.region is None and a.outside_allocation is None
    if whole:
        bounds=np.asarray(core['bounds_cm'],float);r=np.array(roi).reshape(2,3);roi=np.r_[np.minimum(r[0],bounds[0]-.5),np.maximum(r[1],bounds[1]+.5)].tolist();origin='complete_supplied_geometry_and_floor_bounds_not_a_larger_map'
    marks,mark_report=marks_from_file(a.landmarks,core,a.allow_nominal_landmarks)
    sur=build_survey(core,region=roi,region_id=', '.join(a.place or ()) or 'author-focus',nav=nav,walkable_parts=a.floor_part or (),selection=sfile or (),landmarks=marks)
    if provisional:sur['survey_provenance']['kind']='provisional_content_author_labelled_upward_surface';sur['limitations'].append('Floor names and upward actual faces were selected automatically. This is a provisional walking hypothesis, not navigation, underpass clearance, or game collision.')
    _save(private/'survey.json',sur);world=plan(core,sur,budget=a.budget,reserve=a.reserve,retain_context=True,outside_allocation=a.outside_allocation,whole_supplied_scene=whole);_save(private/'whole-plan.json',world)
    detail=visual=core
    detail_basis='whole_input'
    if (core.get('level_evidence') or {}).get('format')=='source1_vbsp21':
        from .sector_refine_sheets import collect
        visual=build(source,**kwargs,packed_roi=roi,packed_roi_context_cm=650.,packed_roi_preset='creator-views');detail=visual;detail_basis='complete_available_visual_roi_with_separate_architecture_and_placed_program'
        try:collect(detail,np.array(roi).reshape(2,3),context=700.)
        except ValueError as e:
            if 'local triangles' not in str(e):raise
            detail=build(source,**kwargs,packed_roi=roi,packed_roi_context_cm=650.,packed_roi_preset='creator');detail_basis='bounded_planning_fallback_separate_from_full_original_view'
            try:collect(detail,np.array(roi).reshape(2,3),context=700.)
            except ValueError as f:
                if 'local triangles' not in str(f):raise
                detail=build(source,**kwargs,packed_roi=roi,packed_roi_preset='expanded')
            write_ref(detail,private/'bounded-planning.ref.json.gz',inputs=[source])
        write_ref(visual,private/'detail.ref.json.gz',inputs=[source])
    cap=min(a.limit or world['sector_cap'],world['sector_cap']);base=dest/'base.json';_cli('init',base,'--name',a.name or source.stem)
    first={**world};locked=[r for r in first['items'] if r.get('force') or r['owner']=='shared' or r['role']=='cover'];protected={r['id'] for r in locked}
    if len(locked)>cap:raise ValueError("Your local object ceiling is below the already-committed seams and landmarks; no unsafe truncation.")
    keep=protected|{r['id'] for r in [x for x in first['items'] if x['id'] not in protected][:cap-len(locked)]};first['items']=[r for r in first['items'] if r['id'] in keep]
    from .sector_functional_covers import discover
    from .sector_prop_identity import tag,bridge_plan
    from .sector_prop_select import choose as choose_prop
    from .sector_simple_walls import propose as cheap_walls
    offers,feature_report=discover(visual,world,sur);offers=[{**r,'origin_geometry_sha256':visual['geometry_sha256']} for r in offers];pool={}
    opts=dict(separate_placed=True,important_placed=offers,evidence_sink=pool,core=core,continuous=True,structural_spans=True,solid_backings=True,solid_source=source if detail is not core else None,max_eyes=48,selection_cap=cap)
    refined=refine(world,detail,sur,**opts);_save(private/'structural-plan.json',refined)
    if a.limit is not None and len(refined['items'])>a.limit:raise AssertionError("Elective local object limit exceeded.")
    refined=bridge_plan(refined,detail,visual);pool['rows']=bridge_plan({'items':pool['rows']},detail,visual)['items'];planning_source=detail;detail=visual
    refined,found=tag(refined,detail);first,_=tag(bridge_plan(first,core,detail),detail);ids={};matched={}
    from .sector_finishes import Match,material_hints,add_source_surfaces,explicit
    from .appearance_palette import NativeAppearance
    hints=material_hints(detail,{r['material'] for r in refined['items']})
    if source.suffix.lower() in ('.glb','.gltf','.obj'):
        from .appearance_source import load_surface_scene
        scene=load_surface_scene(source,bundle_root=a.bundle_root,obj_color_space=a.obj_color_space,**kwargs)
        add_source_surfaces(scene,{r['material'] for r in refined['items']},hints)
    explicit(a.finish_evidence,hints)
    before=len(refined['items']);refined,walls,domains=cheap_walls(refined,detail,sur,hints)
    with NativeAppearance(a.meshes,a.textures) as na:refined,prop_report=choose_prop(refined,found,na,hints)
    _save(private/'elected-structure-plan.json',refined)
    program={'origin_import':detail_basis,'visual_reference_geometry_sha256':visual['geometry_sha256'],'planner_geometry_sha256':planning_source['geometry_sha256'],'visible_original_packed_by_zone':((visual.get('level_evidence') or {}).get('packed_roi_selection') or {}).get('final_geometry_status_by_zone'),'original_placed_components':feature_report,'source_program_records_before_economy':before,'simplified_nonplayable_walls':walls,'stock_identity_elections':prop_report,'limits':'Uses actual loaded geometry, visible stock UVs and explicit original photo observations when supplied. Missing original meshes are not geometry. Source type, gameplay purpose and substituted visual category are distinct.'}
    variants=[('baseline',first),('structures',refined)]
    for label,proposal in variants:
        if label=='structures' and hints:
            with NativeAppearance(a.meshes,a.textures) as na:rec,rr=recipe(proposal,base,a.meshes,finish=Match(na,hints))
        else:rec,rr=recipe(proposal,base,a.meshes)
        path=dest/(label+'.pugc');_save(dest/(label+'.recipe.json'),rec);_save(private/(label+'-fit.json'),rr);_cli('compose',base,dest/(label+'.recipe.json'),'--meshes',a.meshes,'--out',path)
        ids[label]=_pin(path);matched[label]=rr.get('visible_finish_matches',0)
    # Budget any recovered slots against the first *actual saved* work, including
    # the already-paid rest of the original programme. Never buy its distant scenery.
    if len(refined['items'])<cap:
        from .sector_context import assemble
        from .sector_residual_budget import invest
        from .sector_boundary_budget import add as add_boundary
        seedrec=_read(dest/'structures.recipe.json');current_rec=seedrec;current_plan=refined
        def paid_native(rec,tag):
            cr,_=assemble(world,rec,base,a.meshes);crpath=private/(tag+'.recipe.json');_save(crpath,cr);paid=private/(tag+'.pugc');_cli('compose',base,crpath,'--meshes',a.meshes,'--out',paid);return paid
        def append_measured(before,after,prev,tag):
            old={r['id'] for r in before['items']};new=[r for r in after['items'] if r['id'] not in old]
            if not new:return prev
            more=material_hints(detail,{r['material'] for r in new});more.update(hints)
            with NativeAppearance(a.meshes,a.textures) as na:delta,rr=recipe({**after,'items':new},base,a.meshes,finish=Match(na,more))
            _save(private/(tag+'-fit.json'),rr);return {**prev,'operations':prev['operations']+delta['operations']}
        paid=paid_native(seedrec,'already-funded-first');actual,stocktake=invest(refined,detail,world,pool,paid,_pin(paid),a.meshes,cap,domains);program['reinvestment']=stocktake
        current_rec=append_measured(refined,actual,seedrec,'interior-additions');current_plan=actual
        if a.visible_boundaries and len(actual['items'])<cap:
            if stocktake['purchased']:paid=paid_native(current_rec,'already-funded-after-interior')
            seen,br=add_boundary(actual,detail,sur,world,paid,_pin(paid),a.meshes,cap);program['free_slots_for_confirmed_boundary_only']=br
            current_rec=append_measured(actual,seen,current_rec,'boundary-additions');current_plan=seen
        if len(current_rec['operations'])>len(seedrec['operations']):
            rp=dest/'elements.recipe.json';out=dest/'elements.pugc';_save(rp,current_rec);_cli('compose',base,rp,'--meshes',a.meshes,'--out',out);_save(private/'elements-plan.json',current_plan)
            program['pre_investment_pair_sha256']=ids['structures'];program['elements_pair_sha256']=_pin(out);program['first_structure_remains_available']='structures.pugc';program['verified_source_ordered_spend']=len(current_rec['operations']);program['published_elective_file']='elements.pugc'
            if a.with_context or a.visible_boundaries or confirmed:
                cr,_=assemble(world,current_rec,base,a.meshes);p=private/'elements-context.recipe.json';_save(p,cr);full=dest/'elements-with-context.pugc';_cli('compose',base,p,'--meshes',a.meshes,'--out',full);program['elements_with_context_pair_sha256']=_pin(full)
    _save(dest/'elements-budget.json',program)
    spec=cameras(planning_source,sur,min(4,max(1,len(sur['walkable']))),2,a.seed);_save(dest/'player-cameras.json',spec)
    view_data=[]
    res=compare(detail,spec,dest/'baseline.pugc',dest/'structures.pugc',a.meshes,[ids['baseline'],ids['structures']],6,view_data);_save(dest/'visible-defects.json',res)
    choices=[(tag,dest/(tag+'.pugc')) for tag,_ in variants];out_context={};boundary_result=None;reviewing=bool(a.visible_boundaries or confirmed)
    if a.with_context or reviewing:
        from .sector_context import assemble
        choices=[]
        for tag,_ in variants:
            combined,info=assemble(world,_read(dest/(tag+'.recipe.json')),base,a.meshes)
            rec=private/(tag+'-context.recipe.json');_save(rec,combined);full=dest/(tag+'-with-context.pugc')
            _cli('compose',base,rec,'--meshes',a.meshes,'--out',full);choices.append((tag,full))
            out_context[tag]={'pair_sha256':_pin(full),'exterior_records':len(world['outside_context']),'total_native_records':len(combined['operations']),'scope':'already-funded exterior starter, not a finished map'}
    from .sector_draft_views import publish
    if not a.with_context:choices=[(tag,dest/(tag+'.pugc')) for tag,_ in variants]
    images=publish(dest,choices,spec,view_data,a.meshes,a.textures,_cli,a.chromium,not a.no_preview);_save(dest/'views.json',images)
    if reviewing:
        from .sector_surroundings import propose
        paid=dest/'structures-with-context.pugc';proposal,information=propose(refined,detail,sur,world=world,native=dest/'structures.pugc',meshes=a.meshes,pin=ids['structures'],paid_context=paid,paid_context_pin=out_context['structures']['pair_sha256'],elected_cap=cap,landmark_types=confirmed,landmark_photos=photos)
        _save(private/'boundary-plan.json',proposal);_save(dest/'boundary-budget.json',information)
        if information['newly_occupied_outside_supports']+information['approved_type_analogue_stock_records']:
            more=material_hints(detail,{r['material'] for r in proposal['items']});more.update(hints)
            with NativeAppearance(a.meshes,a.textures) as na:rec,rr=recipe(proposal,base,a.meshes,finish=Match(na,more))
            out=dest/'boundary.pugc';rp=dest/'boundary.recipe.json';_save(rp,rec);_save(private/'boundary-fit.json',rr);_cli('compose',base,rp,'--meshes',a.meshes,'--out',out)
            pin=_pin(out);ids['boundary']=pin
            cr,ci=assemble(world,rec,base,a.meshes);path=private/'boundary-context.recipe.json';full=dest/'boundary-with-context.pugc';_save(path,cr);_cli('compose',base,path,'--meshes',a.meshes,'--out',full)
            out_context['boundary']={'pair_sha256':_pin(full),'exterior_records':len(world['outside_context']),'total_native_records':len(cr['operations'])}
            bdata=[];audit=compare(detail,spec,dest/'structures.pugc',out,a.meshes,[ids['structures'],pin],6,bdata);_save(dest/'boundary-defects.json',audit)
            bd=dest/'boundary-review';bd.mkdir();src=paid if a.with_context else dest/'structures.pugc';dst=full if a.with_context else out
            sheet=publish(bd,[('baseline',src),('structures',dst)],spec,bdata,a.meshes,a.textures,_cli,a.chromium,not a.no_preview,('Strict local','Charged boundary'));_save(bd/'views.json',sheet)
            boundary_result={'native':'boundary.pugc','budget_report':'boundary-budget.json','known_inner_comparison':'boundary-defects.json','actual_views':'boundary-review','native_records':len(rec['operations']),'new_known_inner_connected_errors':len(audit['new_known_losses']),'limits':'Separate elective artist choice; original/candidate outside ROI must be visually reviewed. Local crop audit alone cannot approve surroundings or photographic similarity.'}
        else:boundary_result={'budget_report':'boundary-budget.json','native':None,'reason':'No safely funded, useful nearby support or approved analogue; no duplicate alternative emitted.'}
    if program.get('published_elective_file'):
        ed=dest/'elements-review';ed.mkdir();bdata=[];prev=dest/'structures.pugc';cand=dest/'elements.pugc';a2=compare(detail,spec,prev,cand,a.meshes,[ids['structures'],program['elements_pair_sha256']],6,bdata);_save(ed/'absolute-geometry.json',a2);p1=dest/'structures-with-context.pugc' if a.with_context else prev;p2=dest/'elements-with-context.pugc' if a.with_context else cand
        vs=publish(ed,[('baseline',p1),('structures',p2)],spec,bdata,a.meshes,a.textures,_cli,a.chromium,not a.no_preview,('Before new structure','After new structure'));_save(ed/'views.json',vs)
    from .sector_source_picker import publish as source_picker
    picker_report=source_picker(private,detail,spec,a.reference_photo,current_plan if len(refined['items'])<cap else refined,prop_report)
    results={'editable_first_file_for_review':program.get('published_elective_file','structures.pugc'),'private_source_picker':picker_report,'element_program':'elements-budget.json','private_selectable_original':'local-reference-do-not-distribute/source-picker.html','optional_boundary_alternative':boundary_result,'landmark_evidence':mark_report,'previews':{'geometry':images['geometry_sheet'],'textured':images['texture_sheet'],'skipped_reason':images['texture_skip_reason']},'funded_exterior_context':out_context,'stage':'editable_native_alternatives_not_a_visual_approval','source':source.name,'region_cm':roi,'region_basis':origin,'provisional_floor_annotation':provisional,'original_map_cap':world['sector_cap'],'committed_global_budget':world['global_budget'],'unused_global_reserve':world['unspent_reserve'],'elected_local_limit':cap,'records':res['records'],'exact_pair_sha256':ids,'appearance_observed_placements':matched,'visual_review':res['decision'],'new_connected_errors':len(res['new_known_losses']),'client':'not_tested','scope':'Two real editable native alternatives. The relative visual report does not approve either one. Preserve baseline, inspect actual textures/landmarks and routes. Never distribute private source/intermediates.'}
    _save(dest/'RESULT.json',results);return results
