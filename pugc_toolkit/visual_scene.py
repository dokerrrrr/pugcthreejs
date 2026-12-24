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

def from_input(source,kwargs,roi,textures,*,bundle_root=None,obj_color_space=None,diffuse=None,source_assets=()):
    from .refscene import build
    from .reflevel import is_vbsp
    from .appearance_source import load_surface_scene
    from .sector_continuity import appearance_only
    source=Path(source);lo,hi=np.asarray(roi,float).reshape(2,3);lo=lo-[3500,3500,1500];hi=hi+[3500,3500,2800]
    library=None
    if source_assets:
        if source.suffix.lower()!='.bsp' or not is_vbsp(source):raise ValueError('Optional Source library is not required for OBJ, GLB or other inputs.')
        from .visual_source_assets import SourceLibrary
        library=SourceLibrary(source,source_assets)
    mats=Materials(textures,diffuse);mats.original_library=library;attr={};uv_counts=Counter();light=None;lit={};layer_counts=Counter()
    if source.suffix.lower()=='.bsp' and is_vbsp(source):
        from .visual_baked import LightAtlas
        light=LightAtlas(source)
        def hook(part,rid,v,f,raw):
            b=np.stack((v.min(0),v.max(0)))
            if not relevant(b,lo,hi):return
            rawmat=part.get('_level_surface') or {};uv=rawmat.get('uv');faces=np.asarray(part['faces'],np.int32)[np.asarray(raw,int)]
            if kwargs.get('mirror_x'):faces=faces[:,::-1]
            uv=None if uv is None else np.asarray(uv,np.float32)[faces]
            status='authored_studio_uv' if uv is not None and rawmat.get('kind')=='packed_prop_mesh' else 'authored_world_texinfo' if uv is not None else 'metric_planar_proxy'
            tag=mats.resolve(part['material'],rawmat.get('source_reflectivity_rgb'),status)
            attr[rid]=(tag,uv);uv_counts[status]+=len(f)
            if rawmat.get('lightmap_texinfo') is not None:
                res=light.uv(rawmat['face_index'],np.asarray(rawmat['lightmap_texinfo'])[faces])
                if res is not None:lit[rid]=res
        ref=build(source,**kwargs,packed_roi=roi,packed_roi_context_cm=650.,packed_roi_preset='creator-views',_surface_hook=hook)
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
    valid={rid for rid in attr if relevant(pm[rid]['bounds_cm'],lo,hi) and not pm[rid]['material'].casefold().startswith(('tools/','skybox/','common/caulk')) and not appearance_only(pm[rid]['material'])}
    if not valid:raise ValueError('No source draw geometry overlaps the chosen focus. Check alignment and region.')
    defs,pmap=elements(ref,sorted(valid),[]);_split_models(ref,defs,pmap,pm)
    from .scene import model,new_scene,IDENTITY
    from .mesh_library import Section
    from .appearance_io import canonical_sha
    out=new_scene('visual-author-source','Original source, local only')
    atlases=[mats.image(tile) for tile in light.pages] if light else []
    out.blobs.update(mats.blobs)
    batches=defaultdict(lambda:defaultdict(list));stats=Counter()
    for rid in sorted(valid):
        p=pm[rid];v=np.asarray(p['vertices_cm']);tri=v[np.asarray(p['faces'])];tag,uv=attr[rid]
        if uv is None:uv=planar(tri)
        targets=pmap[rid]
        if isinstance(targets,str):targets={targets:slice(None)}
        for fid,idx in targets.items():
            page,lv=lit.get(rid,(-1,None));batches[fid][(tag,page)].append((tri[idx],uv[idx],lv[idx] if lv is not None else np.zeros_like(uv[idx])));stats[mats.rec[tag]['appearance']]+=len(tri[idx]);layer_counts['original_static_style0' if page>=0 else 'neutral_diagnostic']+=len(tri[idx])
    for fid,gr in sorted(batches.items()):
        sections=[];vv=[];tex=[];lighttex=[];bindings=[];cursor=0;has_light=False
        for (tag,page),pairs in sorted(gr.items()):
            v=np.concatenate([a for a,b,c in pairs]);uv=np.concatenate([b for a,b,c in pairs]);lv=np.concatenate([c for a,b,c in pairs]);vv.append(v[:,[0,2,1]][:,:,[0,2,1]].reshape(-1,3)/100.);tex.append(uv[:,[0,2,1]]);lighttex.append(lv[:,[0,2,1]])
            mid=tag+('/static-light-'+str(page) if page>=0 else '');binding=dict(mats.rec[tag]['binding'],material=mid)
            if page>=0:binding.update(reference_light_url=atlases[page],reference_light_intensity=1.8*np.pi);has_light=True
            sections.append(asdict(Section(cursor,len(v),mid)));cursor+=len(v);bindings.append(binding)
        v=np.concatenate(vv);asset=model(v,np.arange(len(v),dtype=np.uint32).reshape(-1,3),np.concatenate(tex),sections,light_uv=np.concatenate(lighttex) if has_light else None)
        asset.key=canonical_sha({'geometry':asset.key,'materials':bindings});asset.asset['materials']=bindings
        out.add(asset,IDENTITY,id=fid,objectId=len(out.manifest['instances'])+1,assembly='original-selection')
        defs[fid]['appearance_ids']=sorted({k for k,page in gr});defs[fid]['size_aabb_cm']=np.round(np.subtract(*np.asarray(defs[fid]['bounds_game_cm'])[::-1]),2).tolist()
    out.manifest.update(bounds=out.bounds(),mode='textured')
    report={'geometry_sha256':ref['geometry_sha256'],'source_sha256':ref['source']['sha256'],'visible_scope_cm':[lo.tolist(),hi.tolist()],'triangle_counts':dict(stats),'original_uv_counts':dict(uv_counts),'features':len(defs),'materials':{k:{a:b for a,b in r.items() if a!='binding'} for k,r in mats.rec.items()},'packed_selection':(ref.get('level_evidence') or {}).get('packed_roi_selection',{}).get('final_geometry_status_by_zone',{}),'lighting':'shared neutral native WebGL diagnostic light, not in-game lighting or final shader; no original BSP diffuse implied'}
    report.update(original_diffuse_library=original_library,source_light=light.describe() if light else {'mode':'neutral WebGL preview of provided source textures'},source_light_triangle_counts=dict(layer_counts))
    if light:report['lighting']='original verified static per-face light for supported world surfaces; neutral diagnostic light elsewhere; not in-game exposure or sure original diffuse'
    return ref,defs,out,report
