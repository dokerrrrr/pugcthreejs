"""Compile only the author's visual decisions to stock objects; render that saved pair in registered views."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json,math,re
import numpy as np
from PIL import Image,ImageDraw
from .visual_book import read,save,fresh,capture
from .visual_author import select
from .visual_fitting import geometry,panels,object_fit,native_operation,finite

KEYS={'id','ids','key','view','at','stock','mode','reason','analogue_reason','depth_cm','max_objects','min_width_cm','normal_game','yaw_deg','size_cm','bulk_scale','shift_game_cm','native_front','bays','trim_stock','trim_width_cm','nonplayable_verified','unknown_placement','observed_height_cm','repeats','photo','point_on_object','flatten_cm','if_unsupported','stock_parts','anchor','position_game_cm','orientation','rotate_deg','protect_walk','split_long','anchor_only','disjoint_fronts'}
def validate(b,base,q):
    if not isinstance(q,dict) or set(q)-KEYS:raise ValueError('Unknown choice fields: '+str(sorted(set(q)-KEYS)) if isinstance(q,dict) else 'Each choice is an object.')
    q=dict(q);view=q.get('view',1)
    if type(view)is not int or not 1<=view<=len(b['source_views']):raise ValueError('Invalid reference view.')
    if 'id' not in q and 'at' in q:q['id']=select(b,base,view,q['at'])
    ids=q.get('ids') or ([q['id']] if q.get('id') else [])
    mode=q.get('mode','surface')
    if mode not in ('surface','object','facade','omit','landmark','stairs','place'):raise ValueError('Choose place (free native object), surface, object, stairs, facade, omit, or landmark.')
    missing=q.get('unknown_placement')
    if len(ids)>200 or len(set(ids))!=len(ids) or any(i not in b['original_features'] for i in ids):raise ValueError('Unknown or repeated source features.')
    if not ids and not missing and not (mode=='omit' and 'key' in q) and not (mode=='place' and 'position_game_cm' in q and 'key' in q):raise ValueError('Elect a real source element, pixel or a known unresolved placement.')
    if missing and not any(i['id']==missing for i in b['original_missing']):raise ValueError('Unrecognized unresolved original placement.')
    if missing and mode not in ('landmark','omit'):raise ValueError('Unresolved source models must stay explicit as approximate landmarks.')
    if mode!='omit' and (type(q.get('stock'))is not int or not 1<=q['stock']<10**7):raise ValueError('Choose a real stock objectId from the native thumbnails, do not invent a mesh.')
    if 'photo' in q and (type(q['photo'])is not int or not 1<=q['photo']<=len(b['original_photos'])):raise ValueError('Photo evidence number not in this source book.')
    if mode=='place' and not 'key' in q:
        q['key']='placed-'+sha256(json.dumps([view,q.get('at'),q.get('position_game_cm'),q.get('stock')],sort_keys=True).encode()).hexdigest()[:14]
    if 'key' not in q:q['key']=ids[0] if len(ids)==1 else str(missing or 'group-'+sha256('|'.join(sorted(ids)).encode()).hexdigest()[:18])
    if not isinstance(q['key'],str) or not re.fullmatch(r'[\w:-]{1,90}',q['key']):raise ValueError('Use a short stable decision key.')
    q['ids']=ids;q['mode']=mode;q['view']=view;return q

def compose(b,book,choices,mesh,stock,paths,*,cost=False):
    from .refscene import read_ref
    from .mesh_library import MeshLibrary
    from .sector_prop_identity import kind
    ref=read_ref(book/'local-only/source.ref.json.gz')
    if ref['geometry_sha256']!=b['geometry_sha256'] or ref['source']['sha256']!=b['source']['sha256']:raise ValueError('The local measurement source does not match this visual book.')
    parts={x['id']:x for x in ref['parts']};ops=[];log=[];by={};native={}
    with MeshLibrary(mesh) as lib:
        for q in choices:
            mode=q['mode'];key=q['key'];defs=[b['original_features'][i] for i in q['ids']]
            if mode=='omit':log.append({'key':key,'status':'author_omission','reason':q.get('reason')});continue
            oid=q['stock'];item=stock.get(str(oid),{})
            if item.get('type')!='Prop':raise ValueError('Chosen catalog ID is not a native placeable prop.')
            from .visual_identity import stock_type,identity_evidence
            types={d['original_visual_type'] for d in defs if d.get('original_visual_type')};tp=stock_type(item.get('name'))
            proof=identity_evidence(types,tp,q) if mode in ('object','place') else None
            if mode=='landmark':
                if not q.get('reason') or not q.get('photo'):raise ValueError('An unresolved model needs an original photograph and explicit visual rationale, not an inferred solid.')
                src=next(x for x in b['original_missing'] if x['id']==q['unknown_placement']);sz=finite(q.get('size_cm'),(3,),'explicit approximate landmark dimensions')
                if min(sz)<=0:raise ValueError('Landmark dimensions must be positive.')
                anchor=q.get('anchor','base')
                if anchor not in ('base','center','top'):raise ValueError('Use an explicit stock pivot convention: base, center, or top.')
                yaw=math.radians(float(q.get('yaw_deg',src.get('original_yaw_game_deg',0.))));c,s=math.cos(yaw),math.sin(yaw);basis=np.array([[c,-s,0],[s,c,0],[0,0,1.]])
                center=np.array(src['origin_game_cm'])+[0,0,sz[2]*{'base':.5,'center':0.,'top':-.5}[anchor]];fitted=[(center,basis,sz,oid)];a=[{'actual_source_geometry':False,'input_model':src['model'],'approximate_dimensions_cm':sz.tolist(),'assumed_anchor':anchor}]
            elif mode=='place':
                from .visual_place import placement
                if 'position_game_cm' not in q and (len(defs)!=1 or select(b,book,q['view'],q.get('at'))!=defs[0]['feature_id']):raise ValueError('The selected original pixel cannot be associated with that feature.')
                tri=geometry(parts,defs) if defs and 'position_game_cm' not in q else None
                fitted,a=placement(q,tri,b['source_views'][q['view']-1],b['size'],lib.geometry(oid))
            else:
                tri=geometry(parts,defs);eye=b['source_views'][q['view']-1]['eye_cm']
                try:
                    if mode in ('surface','facade'):fitted,a=panels(tri,eye,q,paths)
                    elif mode=='stairs':
                        if item.get('category')!='Stair':raise ValueError('Elect an actual native staircase from the catalog.')
                        from .visual_stairs import fit as staircase
                        fitted,a=staircase(tri,lib,q)
                    else:fitted,a=object_fit(tri,q)
                except ValueError as err:
                    if q.get('if_unsupported')!='report_unbuilt':raise
                    log.append({'key':key,'mode':mode,'status':'unbuilt_not_silently_fitted','reason':str(err)});continue
            extra=q.get('stock_parts',[])
            if not isinstance(extra,list) or len(extra)>12 or (extra and mode not in ('object','landmark')):raise ValueError('Use at most 12 explicitly elected native parts for one object/landmark.')
            if extra:
                center,axes,sz,_=fitted[0]
                for sub in extra:
                    if not isinstance(sub,dict) or set(sub)-{'stock','offset_local_cm','size_cm','yaw_deg'} or type(sub.get('stock'))is not int:raise ValueError('Bad elected stock component.')
                    offset=finite(sub.get('offset_local_cm',[0,0,0]),(3,),'component position relative to parent center');dim=finite(sub.get('size_cm'),(3,),'component size')
                    if min(dim)<=0:raise ValueError('Component dimensions must be positive.')
                    yaw=math.radians(float(sub.get('yaw_deg',0)));cs,sn=math.cos(yaw),math.sin(yaw);rr=axes@np.array([[cs,-sn,0],[sn,cs,0],[0,0,1.]])
                    fitted.append((center+axes@offset,rr,dim,sub['stock']))
            if len(ops)+len(fitted)>6500 or (not cost and len(ops)+len(fitted)>b['local_budget']):raise ValueError('These visible decisions exceed the local native-object budget; simplify or omit selected pieces. No objects were cut silently.')
            opkeys=[];fits=[];label=sha256(key.encode()).hexdigest()[:14]
            for j,(center,R,size,stockid) in enumerate(fitted):
                if stock.get(str(stockid),{}).get('type')!='Prop':raise ValueError('Unusable native stock or trim ID.')
                op,fit=native_operation(lib,stockid,center,R,size,q,'v-'+label+'-'+str(j+1),label,(mode in ('surface','facade') or mode=='place' and q.get('orientation')=='parallel'))
                if q.get('protect_walk'):
                    if not paths:raise ValueError('No original walking evidence. Inspect the accessible space; no checked-clear claim is possible.')
                    from .visual_fitting import avoids_walking_body
                    if not avoids_walking_body(np.array(fit['native_oBB_center_cm']),R,np.array(fit['visible_basis_extent_cm']),paths):raise ValueError('Elected native placement intersects a measured original standing body. Move, resize, or sink it.')
                    fit['original_nav_standing_overlap']='none observed'
                ops.append(op);opkeys.append(op['id']);fits.append(fit);native[op['id']]=key
            log.append({'key':key,'mode':mode,'original_features':q['ids'],'source_visual_type':sorted(types),'stock_id':oid,'stock_name':item['name'],'stock_visual_type':tp,'reason':q.get('reason'),'identity_evidence':proof,'elected_analogue_reason':q.get('analogue_reason'),'native_instances':opkeys,'geometry_measurements':a,'native_fits':fits})
    if not ops:raise ValueError('No retained native choices. Inspect the original with visual-pick or the offline book, then elect a stock item.')
    return ops,log,native

def comparison(dest,book,b,views):
    cols=2;w,h=245,153;n=len(views);sheet=Image.new('RGB',(2*w*cols,(h+35)*math.ceil(n/cols)+63),(27,32,37));draw=ImageDraw.Draw(sheet)
    draw.text((8,5),'Paired actual source render | saved native PUGC. Same registered camera, lens and viewport.',fill='white')
    draw.text((8,27),'Source may use documented material proxies. Additional authentic source photos in original book. No client test.',fill=(200,207,210))
    for i,q in enumerate(views):
        s=b['source_views'][i]
        if s['camera_sha256']!=q['camera_sha256']:raise ValueError('Native camera did not match original.')
        x=i%cols*w*2;y=i//cols*(h+35)+60
        for k,p in enumerate((book/'images'/s['file'],dest/'views'/q['file'])):
            with Image.open(p) as im:sheet.paste(im.convert('RGB').resize((w,h),Image.Resampling.LANCZOS),(x+k*w,y))
        for k,label in enumerate(('SOURCE '+str(i+1),'NATIVE '+str(i+1))):draw.text((x+k*w+5,y+h+3),label,fill='white')
    sheet.save(dest/'COMPARE.jpg',quality=90)
    # Higher-detail per-camera comparison and readily available separate photo panel.
    import html,os
    pages=[]
    for i,q in enumerate(views):
        s=b['source_views'][i];src=os.path.relpath(book/'images'/s['file'],dest)
        pages.append('<section><h3>'+html.escape(q['title'])+'</h3><div class="pair"><img src="'+html.escape(src,quote=True)+'"><img src="views/'+q['file']+'"></div></section>')
    photos=''.join('<figure><img src="'+html.escape(os.path.relpath(book/'images'/p['file'],dest),quote=True)+'"><figcaption>'+html.escape(p['credit']+' | '+p['title'])+'</figcaption></figure>' for p in b['original_photos'])
    (dest/'REVIEW.html').write_text('<meta charset=utf-8><title>Compare actual native revision</title><style>body{background:#20272c;color:white;font:16px system-ui}.pair,.photos{display:flex;flex-wrap:wrap}.pair img{width:50%}figure{width:31%;margin:1%}figure img{width:100%}</style><h1>Ревизия · слева исходный рендер, справа сохранённая нативная карта</h1><h2>Настоящие исходные скриншоты (отдельные камеры)</h2><div class=photos>'+photos+'</div>'+''.join(pages),encoding='utf8')

def edit(a):
    from .sector_draft import _cli,_pin
    from .resources import PROFILE,CATALOG
    from .scene import map_scene,texture_scene
    from .materials import read_bindings
    from .rendering import check_chromium
    book=a.book.resolve();b=read(book/'book.json');doc=read(a.choices)
    if not isinstance(doc,dict) or doc.get('geometry_sha256',b['geometry_sha256'])!=b['geometry_sha256'] or not isinstance(doc.get('choices'),list) or len(doc['choices'])>3000:raise ValueError('Provide choices.json with a list of visual decisions for this original.')
    pool={};previous=None
    if a.previous:
        prev=read(a.previous/'REVISION.json');previous=_pin(a.previous/'map.pugc')
        if prev.get('native_pair_sha256')!=previous or prev.get('geometry_sha256')!=b['geometry_sha256']:raise ValueError('Prior native revision or source changed.')
        pool={r['key']:r for r in prev['choices']}
    for r in doc['choices']:
        if isinstance(r,dict) and 'brush' in r:
            from .visual_brush import region
            chosen=region(b,book,r['brush']);template={k:v for k,v in r.items() if k not in ('brush','key','ids','id','at','view')}
            if not chosen:raise ValueError('The elected original image brush selected no visible source elements.')
            if len(pool)+len(chosen)>6500:raise ValueError('Visual decision count exceeds the bounded book.')
            values=[{**template,'id':x['id'],'view':x['best_view']} for x in chosen]
        else:values=[r]
        for raw in values:
            q=validate(b,book,raw);pool[q['key']]=q
    stock=read(PROFILE);walking=book/'local-only/walk-polygons.json';wp=read(walking) if walking.is_file() else {'polygons':[]}
    dry=getattr(a,'ref_action','visual-edit')=='visual-cost'
    ops,logs,mapping=compose(b,book,list(pool.values()),a.meshes,stock['objects'],wp['polygons'],cost=dry)
    if dry:
        dest=fresh(a.out);stats={'native_cost':len(ops),'local_limit':b['local_budget'],'over_budget':max(0,len(ops)-b['local_budget']),'unbuilt':sum(1 for x in logs if x.get('status')=='unbuilt_not_silently_fitted'),'elections':len(pool),'native_created':0}
        save(dest/'COST.json',{'geometry_sha256':b['geometry_sha256'],**stats,'choices':list(pool.values()),'native_by_decision':logs});return stats
    check_chromium(a.chromium);dest=fresh(a.out);base=dest/'base.json';_cli('init',base,'--name',a.name or 'Visual reconstruction')
    rp=dest/'map.recipe.json';p=dest/'map.pugc';rec={'schema':1,'base_sha256':sha256(base.read_bytes()).hexdigest(),'operations':ops,'checks':[{'id':'first-visible-decision','type':'position','instance':ops[0]['id'],'expected_cm':ops[0]['fields']['at_cm'],'tolerance_cm':.05}]}
    save(rp,rec);_cli('compose',base,rp,'--meshes',a.meshes,'--out',p);pin=_pin(p);scene=map_scene(p,a.meshes,receipt_path=Path(str(p)+'.json'))
    texture_scene(scene,a.textures,read(CATALOG/'texture_material_candidates.json'),read_bindings(None),meshes=a.meshes,policy='strict')
    (dest/'views').mkdir();cams=b['source_views']
    if a.views is not None:
        if not 1<=a.views<=len(cams):raise ValueError('Invalid number of source cameras to replay.')
        cams=cams[:a.views]
    results,version=capture(scene,dest/'views',cams,b['size'],a.chromium,False);comparison(dest,book,b,results)
    if _pin(p)!=pin:raise ValueError('Saved native pair changed during review.')
    report={'schema':'pugc.visual-author-revision/1','geometry_sha256':b['geometry_sha256'],'native_pair_sha256':pin,'binary_sha256':sha256(p.read_bytes()).hexdigest(),'companion_sha256':sha256(Path(str(p)+'.json').read_bytes()).hexdigest(),'previous_pair_sha256':previous,'choices':list(pool.values()),'native_by_decision':logs,'native_count':len(ops),'local_limit':b['local_budget'],'global_outside_allocation':b['outside_budget'],'global_reserve':b['reserve'],'source_views_replayed':results,'native_texture_report':scene.material_report,'chromium':version,'can_overlap_and_bury':True,'client_tested':False,'limits':'Review visual differences at all original cameras and against authentic photos. Available render meshes are not game collision. No visual acceptance inferred from number of objects or camera registration.'}
    from .visual_workflow import write_review,ADVICE
    write_review(dest,book,b,p,cams,results,dest/'views',expected_pair=pin)
    report['visual_state']='draft_comparison_ready';report['next']=ADVICE
    save(dest/'REVISION.json',report);return {k:report[k] for k in ('native_pair_sha256','previous_pair_sha256','native_count','local_limit','client_tested')}|{'registered_native_views':len(results),'review':str(dest/'REVIEW.html'),'state':'draft_comparison_ready','next':ADVICE}
