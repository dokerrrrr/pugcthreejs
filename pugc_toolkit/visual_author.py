"""Visual authoring entry points. Starting a book never generates stock placements."""
from pathlib import Path
from hashlib import sha256
import json,re
import numpy as np
from .visual_book import fresh,save,read,capture,contact,ingest,automatic_cameras

def start(a):
    from .refscene import build,write_ref
    from .reflevel import is_vbsp
    from .sector_survey import _nav_game,parse_nav16,MAX_INPUT,_regular_bytes
    from .visual_scene import from_input
    from .visual_page import publish
    from .sector_audit_geometry import make_frame
    from .sector_prop_identity import origin_parts
    from .rendering import check_chromium
    if not 1<=a.views<=32 or not 320<=a.width<=1440:raise ValueError('Use 1..32 cameras and width 320..1440.')
    if not 1<=a.budget<=3000 or not 0<=a.reserve<a.budget or not 0<=a.outside_allocation<a.budget or a.reserve+a.outside_allocation>=a.budget or not 1<=a.limit<=3000:raise ValueError('Invalid independent map budget, outside allocation, reserve, or local ceiling.')
    if a.region is not None and a.place:raise ValueError('Choose a region or named NAV places.')
    check_chromium(a.chromium)
    src=a.source.resolve(strict=True);kw=dict(units_cm=a.unit_cm,up_axis=a.up,source_origin=a.source_origin,origin_cm=a.origin_cm,yaw_deg=a.yaw_deg,mirror_x=a.mirror_x,split=False,material_file=a.mtl)
    scoped=(a.region is not None or a.place) and src.suffix.lower()=='.bsp' and is_vbsp(src)
    if scoped:
        from .refscene import source1_frame
        core=source1_frame(src,**kw)
    else:core=build(src,**kw)
    navpoints=[];navhash=None;navpath=a.nav;all_named=set();selected_named=set()
    if navpath is None and src.suffix.lower()=='.bsp' and src.with_suffix('.nav').is_file():navpath=src.with_suffix('.nav')
    if navpath:
        nav=parse_nav16(_regular_bytes(navpath,MAX_INPUT));navhash=nav['sha256'];rows,_=_nav_game(core,nav)
        all_named={m['place'] for _,m in rows if m.get('place')}
        if a.place:
            norm=lambda x:re.sub(r'\W+','',str(x).casefold());want={norm(n) for n in a.place};have={norm(m.get('place')) for _,m in rows}
            if want-have:raise ValueError('Unknown source NAV place: '+str(sorted(want-have)))
            rows=[(p,m) for p,m in rows if norm(m.get('place')) in want]
        navpoints=[np.mean(p,axis=0).tolist() for p,m in rows]
    elif a.place:raise ValueError('Named places require a real NAV. Use an explicit region or the complete supplied model.')
    if not navpath:rows=[]
    if a.region is not None:roi=list(a.region)
    elif a.place:
        v=np.vstack([p for p,m in rows]);roi=np.r_[v.min(0)-[140,140,160],v.max(0)+[140,140,820]].tolist()
    else:
        b=np.asarray(core['bounds_cm']);roi=np.r_[b[0]-1,b[1]+1].tolist()
    roi0=np.asarray(roi,float).reshape(2,3)
    if not np.isfinite(roi0).all() or np.any(roi0[0]>=roi0[1]):raise ValueError('Invalid game-cm bounds.')
    dest=fresh(a.out);images=dest/'images';images.mkdir();private=dest/'local-only';private.mkdir()
    within=[(v,m) for v,m in rows if np.all(np.max(v,axis=0)>=roi0[0]-100) and np.all(np.min(v,axis=0)<=roi0[1]+100)]
    floor_regions=[np.round(v,3).tolist() for v,m in within];selected_named={m['place'] for _,m in within if m.get('place')}
    save(dest/'SOURCE-STATUS.json',{'state':'incomplete','next':'Finish actual source render; retry a failed book in a fresh directory. Do not treat this as reviewed coverage.'})
    save(private/'walk-polygons.json',{'source_nav':navhash,'polygons':floor_regions})
    photos,cams=ingest(images,a.reference_bundle,a.reference_photo,core,navhash,roi)
    if not cams:cams=automatic_cameras(core,roi,navpoints)
    # Explicit eye-level cameras take precedence. No NAV or author-supplied
    # position means we do not claim an inaccessible box corner is playable.
    manual=[]
    for row in getattr(a,'player_camera',None) or []:
        pts=np.asarray(row,float)
        if pts.shape!=(6,) or not np.isfinite(pts).all() or np.linalg.norm(pts[:3]-pts[3:])<1 or len(manual)>=32:
            raise ValueError('Select up to 32 finite, distinct eye/target pairs in aligned centimetres.')
        params=dict(eye_cm=pts[:3].tolist(),target_cm=pts[3:].tolist())
        if any(all(q[k]==x for k,x in params.items()) for q in manual):raise ValueError('Duplicate player camera.')
        manual.append(dict(id='author-player-'+str(len(manual)+1),title='Author player-eye '+str(len(manual)+1),hfov_deg=79.,
                           view_kind='player',origin='author-selected eye and target; not a gameplay/clearance certificate',**params))
    cams=manual+cams
    camera_count_available=len(cams);cams=cams[:a.views]
    d=read(a.diffuse) if a.diffuse else {}
    if d:
        if not isinstance(d,dict) or len(d)>250:raise ValueError('Unsupported diffuse binding manifest.')
        d={k:{**v,'file':str((a.diffuse.resolve().parent/Path(v['file'])).resolve(strict=True))} for k,v in d.items()}
    source_only=getattr(a,'source_only',True)
    if source_only and any(v.get('kind')!='source_diffuse' for v in d.values()):
        raise ValueError('--source-only accepts only hash-verified source_diffuse overrides; no proxies.')
    input_hash=core['source']['sha256'];del core
    ref,defs,scene,report=from_input(src,kw,roi,None if source_only else a.textures,bundle_root=a.bundle_root,obj_color_space=a.obj_color_space,diffuse=d,source_assets=a.source_assets,source_model_roots=getattr(a,'source_model_root',()))
    if input_hash!=ref['source']['sha256']:raise ValueError('Source bytes changed during visual import.')
    write_ref(ref,private/'source.ref.json.gz',inputs=[src])
    frame=make_frame(ref,roi0,'game');unknown=[];rmeta=(ref.get('level_evidence') or {}).get('packed_roi_selection') or {}
    for k,p in origin_parts(ref)[1].items():
        if p.get('geometry_status') in ('packed_render_mesh','supplied_mesh'):continue
        xyz=frame.source_to_game(p['origin'])
        if np.all(xyz>=roi0[0]-650)&np.all(xyz<=roi0[1]+650):
            theta=np.deg2rad(p.get('angles',[0,0,0])[1]);axis=frame.source_to_game(np.array(p['origin'])+[np.cos(theta),np.sin(theta),0])-xyz
            name=p['model'].rsplit('/',1)[-1];sizes=re.search(r'(?:^|_)([1-9][0-9]{0,2})x([1-9][0-9]{0,2})x([1-9][0-9]{0,2})(?=[a-z_\\.]|$)',name,re.I)
            unknown.append({'id':k,'model':p['model'],'origin_game_cm':np.round(xyz,2).tolist(),'original_yaw_game_deg':round(float(np.rad2deg(np.arctan2(axis[1],axis[0]))),3),'original_scale':p.get('scale',1),'nominal_from_model_name_cm':[(int(x)*ref['alignment']['unit_cm']*p.get('scale',1)) for x in sizes.groups()] if sizes else None,'status':p.get('geometry_status','placement_only'),'bounds_game_cm':None})
    size=[a.width,max(200,round(a.width*5/8))]
    try:views,version=capture(scene,images,cams,size,a.chromium,True)
    except Exception as exc:
        save(dest/'SOURCE-STATUS.json',{'state':'render_failed','requested_cameras':len(cams),'completed_images':len(list(images.glob('*-source.png'))),'reason':str(exc)[:1500],'next':'Retry in a fresh directory; inspect and replace failed/obstructed views. Do not begin mass placement with incomplete source coverage.'})
        raise
    if getattr(a,'compare_source_layers',False):
        from .source_wvt import first_layer_control
        report['first_diffuse_control']=first_layer_control(scene,images,views,cams,size,a.chromium)
    from PIL import Image
    order=scene.manifest['source_feature_order']
    from .visual_book import projected_unknown
    for q in views:
        q['projected_unknown_pivots']=projected_unknown(q,size,unknown)
        ids=np.asarray(Image.open(images/q['id_file']),dtype=np.int64);ids=ids[:,:,0]+256*ids[:,:,1]+65536*ids[:,:,2];values,counts=np.unique(ids,return_counts=True)
        q['visible_by_pixels']=[{'id':order[i-3],'image_fraction':round(int(n)/ids.size,6)} for i,n in sorted(zip(values,counts),key=lambda e:-e[1]) if 3<=i<len(order)+3]
    report.update(source_only=source_only,chromium=version,original_game_client=False,extent='local scene and 35m visual context, not the complete exterior',original_orientation='Source-to-game alignment printed below; registered source and native cameras share the game frame.',source_alignment=ref['alignment'])
    save(dest/'appearance-provenance.json',report)
    book=dict(schema='pugc.visual-original/1',source=ref['source'],geometry_sha256=ref['geometry_sha256'],roi_game_cm=roi,size=size,source_views=views,original_photos=photos,local_budget=min(a.limit,a.budget-a.reserve-a.outside_allocation),total_budget=a.budget,reserve=a.reserve,outside_budget=a.outside_allocation,original_missing=unknown,original_missing_limit='Known placement pivots in the selected region + 6.5m; no guessed solid or appearance.',original_features=defs,render_instance_order=order,source_fact='Explicit-looking stock proxies are not original textures; verify their appearance against the independent real photos.')
    from .visual_stock import publish as stock_gallery
    book['native_stock_cards']=stock_gallery(dest,a.textures) if (not source_only or getattr(a,'stock_gallery',False)) else 0
    from .visual_workflow import ADVICE
    roles=sorted({v.get('view_kind','author-supplied') for v in views})
    book['nav_coverage']={'all_named_places':sorted(all_named),'selected_named_places':sorted(selected_named),'selected_nav_polygons':len(floor_regions)}
    book['source_render_status']='completed_render_set_coverage_not_accepted'
    book['source_coverage']={'planned_camera_count':camera_count_available,'rendered':len(views),'roles':roles,'truncated':len(cams)<camera_count_available,'photos':len(photos),'next':ADVICE}
    save(dest/'book.json',book);contact(images,views,photos);publish(dest,book)
    save(dest/'SOURCE-STATUS.json',{'state':book['source_render_status'],**book['source_coverage']})
    return dict(book=str(dest/'START-HERE.html'),contact_sheet=str(images/'CONTACT.jpg'),source_views=len(views),original_photos=len(photos),selectable_features=len(defs),unknown_placements=len(unknown),source_triangles=report['triangle_counts'],original_uvs=report['original_uv_counts'],native_objects_created=0,local_budget=book['local_budget'],source_render_status=book['source_render_status'],camera_roles=roles,coverage='inspect actual rendered images; not proof of complete scene coverage',next=ADVICE)

def select(book,base,view,at):
    from PIL import Image
    if type(view)is not int or not 1<=view<=len(book['source_views']):raise ValueError('Invalid original view number.')
    if not isinstance(at,(tuple,list)) or len(at)!=2 or not all(0<=n<1 for n in at):raise ValueError('Use normalized coordinates U,V in [0,1), from the top left.')
    q=book['source_views'][view-1];p=base/'images'/q['id_file']
    with Image.open(p) as im:
        x,y=map(int,np.floor(np.array(at)*im.size));rgb=im.getpixel((x,y));i=int(rgb[0])+256*int(rgb[1])+65536*int(rgb[2])-3
    return book['render_instance_order'][i] if 0<=i<len(book['render_instance_order']) else None

def pick(a):
    b=read(a.book/'book.json')
    if a.unknown_near:
        if not a.at or not 1<=a.view<=len(b['source_views']):raise ValueError('Supply a real view and normalized --at U V.')
        found=b['source_views'][a.view-1].get('projected_unknown_pivots',[])
        return {'projected_nearby_pivots':sorted(found,key=lambda x:((x['u']-a.at[0])**2+(x['v']-a.at[1])**2,x['depth_cm']))[:min(12,a.listed)],'limit':'Known source positions only; an intervening wall may hide a pivot and the source prop shape/texture are absent.'}
    if a.id or a.at:
        fid=a.id or select(b,a.book,a.view,a.at)
        if fid is None:return {'selection':None,'why':'The frame has no verified visible original geometry at that pixel.'}
        rec=b['original_features'].get(fid)
        if rec is None:raise ValueError('Unknown feature ID.')
        point={}
        if a.at:
            if select(b,a.book,a.view,a.at)!=fid:raise ValueError('That original feature is not visible at this pixel.')
            from .visual_place import hit
            from .visual_fitting import geometry
            from .refscene import read_ref
            measured=read_ref(a.book/'local-only/source.ref.json.gz')
            if measured['geometry_sha256']!=b['geometry_sha256']:raise ValueError('The original measurements differ from this view book.')
            position,normal=hit(geometry(measured,[rec]),b['source_views'][a.view-1],b['size'],a.at)
            point={'point_game_cm':position.round(4).tolist(),'face_normal_game':normal.round(6).tolist()}
        return {**point,'selection':{k:v for k,v in rec.items() if k not in ('source_parts','source_face_subset')},'source_parts_count':len(rec['source_parts']),'note':'Measure from this geometry; judge the actual appearance against source views AND photos.'}
    if not 1<=a.view<=len(b['source_views']) or not 1<=a.listed<=100:raise ValueError('Bad view or display count.')
    return {'largest_visible':[dict(**x,material=b['original_features'][x['id']]['original_materials'],origin=b['original_features'][x['id']]['origin']) for x in b['source_views'][a.view-1]['visible_by_pixels'][:a.listed]]}
