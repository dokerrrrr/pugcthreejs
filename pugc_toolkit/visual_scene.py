"""Private original visual scene. Whole-element IDs are independent from native stock or gameplay role."""
from collections import Counter,defaultdict
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import json
import numpy as np
from .sector_source_picker import elements,key
from .visual_materials import Materials

def relevant(pts,lo,hi):
    return np.all(pts[1]>=lo) and np.all(pts[0]<=hi)

def confirmed_appearance_surface(rec):
    # Never guess whether a leaf card is opaque from its name. Conversely,
    # do not discard a fully opaque, authored leaf-shaped mesh just by name.
    return ((rec['binding'].get('alpha_test',0)>0 and rec.get('appearance') in
             ('original_local_vmt_base_diffuse','source_diffuse','source_embedded_or_declared_diffuse'))
            or rec.get('source_static_opacity')=='verified_opaque_diffuse_and_shader'
            or rec.get('appearance') in ('source_embedded_or_declared_diffuse','source_declared_color') and rec.get('alpha')=='OPAQUE')

def planar(tri):
    cross=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);axis=np.argmax(abs(cross),axis=1);uv=np.empty((*tri.shape[:2],2),float)
    for k,axes in enumerate(((1,2),(0,2),(0,1))):
        mask=axis==k
        if mask.any():uv[mask]=tri[mask][:,:,axes]/200.
    return uv

def _split_models(ref,defs,pmap,geometry):
    from .sector_prop_identity import connected
    reg={k:q for q in defs.values() if (k:=q.get('original_placement'))}
    # Only split measured, physically disjoint repeated objects. Touching ornaments on one prop remain one election.
    for q in list(reg.values()):
        if len(q['source_parts'])!=1:continue
        rid=q['source_parts'][0]; p=geometry[rid]
        if not 20<=len(p['faces'])<=40000:continue
        if q.get('original_visual_type') not in ('sack','crate','barrel','basket','gas_cylinder'):continue
        v=np.asarray(p['vertices_cm']);f=np.asarray(p['faces']);groups=connected(v,f)
        if not 2<=len(groups)<=16:continue
        lookup={tuple(x):j for j,x in enumerate(f)};parts=[]
        for g in groups:
            if len(g)<12:break
            idx=np.array([lookup[tuple(a)] for a in g],int);pts=v[g.ravel()];b=np.stack((pts.min(0),pts.max(0)));parts.append((idx,b))
        if len(parts)!=len(groups):continue
        # Single auto-combined prop assets often contain multiple separately placed items,
        # each built from a body + disconnected rim/lid/surface. Group these local shells first.
        links=list(range(len(parts)))
        def root(i):
            while links[i]!=i:i=links[i]
            return i
        for i,(_,b) in enumerate(parts):
            for j,(_,c) in enumerate(parts[:i]):
                gap=np.maximum(0,np.maximum(b[0],c[0])-np.minimum(b[1],c[1]))
                footprint=np.maximum(0,np.minimum(b[1],c[1])-np.maximum(b[0],c[0]))
                # Require overlapping footprint on two axes; do not merge whole adjacent crates merely because edges touch.
                thinner=np.minimum(b[1]-b[0],c[1]-c[0]);aligned=(footprint/np.maximum(1.,thinner)>.54)
                if np.linalg.norm(gap)<=4 and aligned.sum()>=2 and (np.min(b[1]-b[0])<.38*np.max(b[1]-b[0]) or np.min(c[1]-c[0])<.38*np.max(c[1]-c[0])):links[root(i)]=root(j)
        gathered=defaultdict(list)
        for i,item in enumerate(parts):gathered[root(i)].append(item)
        if len(gathered)<2:continue
        parts=[(np.concatenate([i for i,b in ss]),np.stack([np.min([b[0] for i,b in ss],axis=0),np.max([b[1] for i,b in ss],axis=0)])) for ss in gathered.values()]
        slices={};del defs[q['feature_id']]
        for idx,b in parts:
            fid='object-'+key(q['feature_id'],np.round(b,1).tolist());q2={**q,'feature_id':fid,'bounds_game_cm':np.round(b,2).tolist(),'original_group':q['feature_id'],'source_face_subset':{rid:idx.tolist()}}
            defs[fid]=q2;slices[fid]=idx
        pmap[rid]=slices

def from_input(source,kwargs,roi,textures,*,bundle_root=None,obj_color_space=None,diffuse=None,source_assets=(),source_model_roots=()):
    from .refscene import build
    from .reflevel import is_vbsp
    from .appearance_source import load_surface_scene
    from .sector_continuity import appearance_only
    source=Path(source);lo,hi=np.asarray(roi,float).reshape(2,3);lo=lo-[3500,3500,1500];hi=hi+[3500,3500,2800]
    library=None
    vbsp=source.suffix.lower()=='.bsp' and is_vbsp(source)
    if (source_assets or source_model_roots) and not vbsp:raise ValueError('Optional Source library is not required for OBJ, GLB or other inputs.')
    if vbsp:
        from .visual_source_assets import SourceLibrary
        library=SourceLibrary(source,source_assets)
    mats=Materials(textures,diffuse);mats.original_library=library;attr={};uv_counts=Counter();light=None;lit={};painted={};layer_counts=Counter()
    skipped=Counter();hidden_labels=Counter();verified_labels=Counter()
    if vbsp:
        from .visual_baked import LightAtlas
        light=LightAtlas(source)
        def hook(part,rid,v,f,raw):
            b=np.stack((v.min(0),v.max(0)))
            label=part['material'].casefold()
            if not relevant(b,lo,hi):
                skipped['outside_exact_visual_aabb']+=len(f);return
            if label.startswith(('tools/','skybox/','common/caulk')):
                skipped['source_control_or_sky_label']+=len(f);return
            rawmat=part.get('_level_surface') or {};uv=rawmat.get('uv');faces=np.asarray(part['faces'],np.int32)[np.asarray(raw,int)]
            if kwargs.get('mirror_x'):faces=faces[:,::-1]
            uv=None if uv is None else np.asarray(uv,np.float32)[faces]
            status='authored_studio_uv' if uv is not None and rawmat.get('kind') in ('packed_prop_mesh','external_studio_prop_mesh') else 'authored_world_texinfo' if uv is not None else 'metric_planar_proxy'
            candidates=rawmat.get('studio_material_candidates',[])
            found=library.material_path(candidates) if candidates else None
            label=found or (candidates[0] if candidates else part['material'])
            if found:part['material']=found
            paint=rawmat.get('displacement_paint_alpha')
            tag=mats.resolve(label,rawmat.get('source_reflectivity_rgb'),status,displacement_paint=paint is not None and uv is not None)
            if mats.rec[tag]['binding'].get('source_blend_url'):painted[rid]=np.asarray(paint,np.float32)[faces]
            if appearance_only(label):
                if not (uv is not None and confirmed_appearance_surface(mats.rec[tag])):
                    skipped['unverified_visual_only_surface']+=len(f);hidden_labels[label]+=len(f);return
                verified_labels[mats.rec[tag].get('source_static_opacity','source_material')]+=len(f)
            attr[rid]=(tag,uv);uv_counts[status]+=len(f)
            if rawmat.get('lightmap_texinfo') is not None:
                res=light.uv(rawmat['face_index'],np.asarray(rawmat['lightmap_texinfo'])[faces])
                if res is not None:lit[rid]=res
        ref=build(source,**kwargs,packed_roi=roi,packed_roi_context_cm=650.,packed_roi_preset='creator-views',_surface_hook=hook,_visual_scope_cm=[*lo,*hi],_local_model_roots=source_model_roots)
    else:
        s=load_surface_scene(source,**kwargs,bundle_root=bundle_root,obj_color_space=obj_color_space)
        ref=s.geometry_ref;group=defaultdict(list)
        for t in s.triangles:group[t.role_key].append(t)
        for rid,tris in group.items():
            uv0=all(t.uv is not None for t in tris);mat=s.materials[tris[0].material_id]
            tag=mats.source(mat,uv0,any(t.vertex_rgba_linear is not None and not np.allclose(t.vertex_rgba_linear,1.) for t in tris))
            attr[rid]=(tag,np.asarray([t.uv for t in tris],np.float32) if uv0 else None);uv_counts['authored_uv' if uv0 else 'no_authored_uv']+=len(tris)
    mats.close();original_library=library.report() if library else None
    if library:library.close()
    pm={p['id']:p for p in ref['parts']}
    valid={rid for rid in attr if relevant(pm[rid]['bounds_cm'],lo,hi) and not pm[rid]['material'].casefold().startswith(('tools/','skybox/','common/caulk')) and (not appearance_only(pm[rid]['material']) or (attr[rid][1] is not None and confirmed_appearance_surface(mats.rec[attr[rid][0]])))}
    if not valid:raise ValueError('No source draw geometry overlaps the chosen focus. Check alignment and region.')
    defs,pmap=elements(ref,sorted(valid),[]);_split_models(ref,defs,pmap,pm)
    from .scene import new_scene
    from .visual_source_batches import add_batches
    out=new_scene('visual-author-source','Original source, local only')
    atlases=[mats.image(tile) for tile in light.pages] if light else []
    out.blobs.update(mats.blobs)
    batches=defaultdict(lambda:defaultdict(list));stats=Counter()
    order=sorted(defs);codes={fid:i+3 for i,fid in enumerate(order)};feature_mats=defaultdict(set);blend_counts=Counter();paint_counts={}
    for rid in sorted(valid):
        p=pm[rid];v=np.asarray(p['vertices_cm']);tri=v[np.asarray(p['faces'])];tag,uv=attr[rid]
        if uv is None:uv=planar(tri)
        targets=pmap[rid]
        if isinstance(targets,str):targets={targets:slice(None)}
        for fid,idx in targets.items():
            page,lv=lit.get(rid,(-1,None));t=tri[idx]
            batches[tag][page].append((codes[fid],t,uv[idx],lv[idx] if lv is not None else None,painted[rid][idx] if rid in painted else None))
            stats[mats.rec[tag]['appearance']]+=len(t);
            if mats.rec[tag].get('source_shader')=='worldvertextransition':
                blend_counts[mats.rec[tag].get('source_blend_mode','base_only_missing_source_or_paint')]+=len(t)
                if rid in painted:
                    a=painted[rid][idx];row=paint_counts.setdefault(mats.rec[tag]['label'],dict(triangles=0,zero_corners=0,full_corners=0,intermediate_corners=0,min=1.,max=0.))
                    zero=int(np.count_nonzero(a==0));full=int(np.count_nonzero(a==1))
                    row['triangles']+=len(t);row['zero_corners']+=zero;row['full_corners']+=full;row['intermediate_corners']+=int(a.size)-zero-full
                    row['min']=min(row['min'],float(a.min()));row['max']=max(row['max'],float(a.max()))
            layer_counts['original_static_style0' if page>=0 else 'neutral_diagnostic']+=len(t)
            feature_mats[fid].add(tag)
    for fid, tags in feature_mats.items():
        defs[fid]['appearance_ids']=sorted(tags);defs[fid]['size_aabb_cm']=np.round(np.subtract(*np.asarray(defs[fid]['bounds_game_cm'])[::-1]),2).tolist()
    transport=add_batches(out,batches,mats,atlases,order)
    out.manifest.update(bounds=out.bounds(),mode='textured')
    report={'geometry_sha256':ref['geometry_sha256'],'source_sha256':ref['source']['sha256'],'visible_scope_cm':[lo.tolist(),hi.tolist()],'triangle_counts':dict(stats),'original_uv_counts':dict(uv_counts),'source_transition_triangles_by_mode':dict(blend_counts),'source_paint_corners_by_material':paint_counts,'features':len(defs),'materials':{k:{a:b for a,b in r.items() if a!='binding'} for k,r in mats.rec.items()},'packed_selection':(ref.get('level_evidence') or {}).get('packed_roi_selection',{}).get('final_geometry_status_by_zone',{}),'lighting':'shared neutral native WebGL diagnostic light, not in-game lighting or final shader; no original BSP diffuse implied'}
    report.update(explicit_source_model_library=(ref.get('level_evidence') or {}).get('explicit_source_model_library'),transport=transport,visual_world_scope=(ref.get('level_evidence') or {}).get('visual_world_scope'),original_diffuse_library=original_library,source_light=light.describe() if light else {'mode':'neutral WebGL preview of provided source textures'},source_light_triangle_counts=dict(layer_counts))
    if vbsp:
        report['source_display_filter']={'omitted_triangles':dict(skipped),'omitted_visual_labels_top32':dict(hidden_labels.most_common(32)),
            'restored_by_authored_opacity':dict(verified_labels),'note':'Whole retained source triangles before visibility testing; not screen pixel coverage.'}
        report['orientation']={'source_axes':'Source Z-up; Source camera-right is -Y when facing +X',
            'explicit_mirror_x':bool(kwargs.get('mirror_x')),
            'source_to_three_handedness':'preserved' if kwargs.get('mirror_x') else 'reflected',
            'note':'Game XYZ to Three XYZ swaps Y/Z. For a Source-faithful visible orientation use the explicit --mirror-x transform; NAV and registered source cameras follow the same alignment.'}
    if light:report['lighting']='original verified static per-face light for supported world surfaces; neutral diagnostic light elsewhere; not in-game exposure or sure original diffuse'
    return ref,defs,out,report
