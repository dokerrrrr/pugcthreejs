"""Private, offline author view: click a visible original surface or positioned
prop to inspect provenance, stable element ID, competing source types and
the editable native rows. A display photo is not geometric ground truth."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import json,base64
import numpy as np

def key(*things):
    return sha256(json.dumps(things,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode()).hexdigest()[:19]

def elements(ref,visible,rows):
    from .sector_prop_identity import origin_parts,kind
    from .sector_floor_finish import canon
    from .sector_surface import polygons,basis
    from shapely import polygons as triangles,union_all
    pmap={p['id']:p for p in ref['parts']};orig,reg=origin_parts(ref);assoc=defaultdict(list);plans={r['id']:r for r in rows}
    for r in rows:
        for i in r.get('source',[]):assoc[i].append(r['id'])
    groups=defaultdict(list);defs={};partmap={}
    def register(parts,gid,org,placed=False):
        p=pmap[parts[0]];mat=sorted({pmap[x]['material'] for x in parts});xs=np.vstack([np.asarray(pmap[x]['bounds_cm']) for x in parts]);rowids=sorted(set(j for k in parts for j in assoc[k]));q={'feature_id':gid,'origin':org,'original_materials':mat,'source_parts':sorted(parts),'bounds_game_cm':np.round([xs.min(0),xs.max(0)],1).tolist(),'native_rows':rowids,'gameplay_purposes':sorted({plans[j]['role'] for j in rowids})}
        if placed:
            rr=reg[placed];q.update(original_placement=placed,original_model=rr['model'],original_visual_type=kind(rr['model']),verified_original_geometry=rr['geometry_status'])
        defs[gid]=q
        for i in parts:partmap[i]=gid
    props=defaultdict(list)
    for i in visible:
        p=pmap[i];o,inst=orig[i]
        if inst:props[inst].append(i);continue
        v=np.asarray(p['vertices_cm']);t=v[np.asarray(p['faces'],int)];x=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);w=np.linalg.norm(x,axis=1);first=x[np.argmax(w)];x=np.where(((x@first)<0)[:,None],-x,x);n=x.sum(0);n/=max(1e-12,np.linalg.norm(n));n*=1 if n[abs(n).argmax()]>=0 else -1
        if len(t)>8000 or not np.all(abs((v-v.mean(0))@n)<1.6):register([i],key(o,canon(p['material']),np.round(p['bounds_cm'],1).tolist()),o);continue
        k=(o,canon(p['material']),*tuple(np.round(n,3)),round(float(v.mean(0)@n),0));groups[k].append(i)
    for inst,ps in props.items():register(ps,'prop-'+key(reg[inst]['model'],reg[inst].get('origin'),reg[inst].get('angles')),'placed_prop_render',inst)
    for k,ps in groups.items():
        if len(ps)==1:
            i=ps[0];register(ps,'surface-'+key(k,np.round(pmap[i]['bounds_cm'],1).tolist()),k[0]);continue
        n=np.array(k[2:5]);U,V=basis(n);B=np.stack((U,V),axis=1);shapes=[]
        for i in ps:
            p=pmap[i];t=np.asarray(p['vertices_cm'])[np.asarray(p['faces'])];shapes.append(union_all(triangles(t@B),grid_size=.04))
        union=union_all(shapes,grid_size=.04);bundles=defaultdict(list);pieces=polygons(union)
        for i,sh in zip(ps,shapes):
            pnt=sh.representative_point();j=next((j for j,b in enumerate(pieces) if b.buffer(.08).covers(pnt)),None);bundles[(j,i if j is None else None)].append(i)
        for _,ps0 in bundles.items():
            xs=np.vstack([pmap[i]['bounds_cm'] for i in ps0]);bounds=np.round([xs.min(0),xs.max(0)],1).tolist();register(ps0,'surface-'+key(k,bounds),k[0])
    return defs,partmap

def publish(dest,ref,spec,photo_files,plan,elections):
    from PIL import Image
    from .sector_audit import _source,_bounds,_unknown
    from .sector_audit_geometry import make_frame,Surfaces,packet_hits,clip_rays
    from .sector_continuity import appearance_only
    dest=Path(dest);out=dest/'original-view-picker';out.mkdir();frame=make_frame(ref,_bounds(spec['region'],'region'),spec['space'])
    omit={p['material'] for p in ref['parts'] if p['material'].casefold().startswith(('tools/','skybox/','common/caulk')) or appearance_only(p['material'])}
    sur=Surfaces.build(_source(ref,frame,set(),omit));index=sur.index();unknown,ui=_unknown(ref,frame,[]);look=[];visible=set()
    for i,cam in enumerate(spec['cameras']):
        eye=frame.local(cam['eye_cm']);d=frame.local(cam['target_cm'])-eye;d/=np.linalg.norm(d);r=np.cross(d,[0.,0.,1.]);r/=np.linalg.norm(r);u=np.cross(r,d);w,h=176,110
        x,y=np.meshgrid((np.arange(w)+.5)/w*2-1,(1-2*(np.arange(h)+.5)/h)*h/w);s=np.tan(np.deg2rad(cam['hfov_deg']*.5));ray=d-x.ravel()[:,None]*s*r+y.ravel()[:,None]*s*u;ray/=np.linalg.norm(ray,axis=1,keepdims=True)
        enter,leave,valid=clip_rays(eye,ray,frame.low,frame.high,.1,12000);z,hit=packet_hits(index,eye,ray,enter,leave,valid);uncertain=np.zeros(w*h,bool)
        for _,lo,hi in unknown:
            en,_,yes=clip_rays(eye,ray,lo,hi,enter,leave);uncertain|=valid&yes&(en<=z)
        good=(hit>=0)&~uncertain;reg=np.full(w*h,-1,int);reg[good]=sur.owners[hit[good]];visible.update(sur.labels[j] for j in np.unique(reg[good]));im=np.full((w*h,3),[30,37,46],dtype=np.uint8)
        ns=sur.normals[hit[good]];light=.45+.49*abs(ns@np.array([.31,-.46,.82]));depth=np.minimum(1.,z[good]/7000)
        im[good]=np.clip(np.array([204,202,193])*light[:,None]*(1-.19*depth[:,None]),0,255);im[uncertain]=[112,78,131];f='eye-%02d.png'%(i+1);Image.fromarray(im.reshape(h,w,3)).save(out/f);look.append((f,cam,w,h,reg))
    defs,partmap=elements(ref,set(sur.labels),plan['items']);labels=sorted(defs);ids={k:i+1 for i,k in enumerate(labels)};views=[]
    for f,cam,w,h,reg in look:
        codes=np.zeros(w*h,'<u2');sel=reg>=0
        if len(defs)>65534:raise ValueError('Too many selectable original elements in one sector.')
        code=np.array([ids[partmap[k]] for k in sur.labels],dtype='<u2');codes[sel]=code[reg[sel]];views.append(dict(file=f,w=w,h=h,camera=cam,codes=base64.b64encode(codes.tobytes()).decode('ascii')))
    photos=[]
    for i,p in enumerate(photo_files or []):
        p=Path(p)
        if not p.is_file() or p.stat().st_size>32*1024*1024:raise ValueError('Require a bounded local original photo.')
        with Image.open(p) as im:
            if im.format not in ('JPEG','PNG','WEBP') or im.width*im.height>16777216 or getattr(im,'n_frames',1)!=1:raise ValueError('Use one original image per file.')
            tmp=im.convert('RGB');tmp.thumbnail((1440,1000));name='photo-%02d.jpg'%(i+1);tmp.save(out/name,quality=90)
        photos.append({'file':name,'original_name':p.name,'sha256':sha256(p.read_bytes()).hexdigest(),'pose':'unregistered: visual comparison only'})
    data={'source_sha256':ref['source']['sha256'],'views':views,'elements':[defs[k] for k in labels],'photos':photos,'elected_props':elections,'unknown_original_geometry':ui}
    (out/'registry.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf8');embedded=json.dumps(data,ensure_ascii=True).replace('<','\\u003c')
    page="""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Original source picker</title><style>body{margin:1.3rem auto;max-width:68rem;background:#192028;color:#edf2f4;font:16px/1.45 system-ui}main{display:grid;grid-template-columns:minmax(18rem,3fr) minmax(14rem,2fr);gap:1rem}img{max-width:100%}#eye{width:100%;image-rendering:pixelated;cursor:crosshair}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:14px}select{max-width:100%;padding:.4rem}aside{background:#26313d;padding:.6rem}#photo{max-height:450px}@media(max-width:700px){body{margin:1rem}main{display:block}}</style><h1>Оригинал: выберите поверхность</h1><p>Кликните на геометрию исходника, а не на черновик. Серый цвет — форма, а не исходная текстура. Фиолетовый — неизвестная ближняя геометрия; тёмный — нет измеренного пересечения. Не выдавайте фото без привязки камеры за совпадающий вид.</p><main><section><label>Ракурс <select id=cams></select></label><img id=eye alt="Кликабельная геометрия исходника"><label>Фото исходника <select id=ps></select></label><img id=photo alt="Отдельная фотография"><p id=pc></p></section><aside><strong>Цельный элемент / экземпляр</strong><pre id=info>Кликните на измеренную поверхность или проп.</pre><p>Проверьте игровую роль отдельно от внешнего типа. Сохраните ID при редактировании; не заменяйте все укрытия одним ящиком. Исходные материалы и фотографии остаются только в этой локальной папке.</p><div id=editor><h2>Привязать наблюдение</h2><p>Сначала кликните на элемент исходной 3D-сцены. Затем протяните рамку по наблюдаемой отделке на выбранном фото. Это авторская привязка, не автоматически найденная пара камер.</p><label>Материал <select id=mat></select></label> <label>Назначение <select id=layer><option value="">исходный материал</option><option value="@mass">основа фасада</option><option value="@frame">детали рамы</option><option value="@inset">внутренняя панель</option></select></label><p><label><input type=checkbox id=form>Разрешаю для этого исходного типа похожий одиночный вертикальный контейнер (по фото, не точная вещь).</label></p><button id=record disabled>Добавить окно на фото</button> <button id=download>Скачать finish-evidence.json</button><pre id=state></pre></div></aside></main><script>const data=__DATA__;const el=id=>document.getElementById(id),opt=(s,label,i)=>s.add(new Option(label,i));data.views.forEach((a,i)=>opt(el('cams'),a.camera.id,i));function view(){let a=data.views[+el('cams').value];el('eye').src='original-view-picker/'+a.file;el('eye').onclick=e=>{let k=el('eye').getBoundingClientRect(),x=Math.floor((e.clientX-k.left)/k.width*a.w),y=Math.floor((e.clientY-k.top)/k.height*a.h),j=(y*a.w+x)*2,b=atob(a.codes),v=b.charCodeAt(j)+256*b.charCodeAt(j+1),item=data.elements[v-1];if(!item){el('info').textContent='Здесь нет надёжно видимого элемента.';return}chooseElement(item);let found=data.elected_props.filter(q=>q.registered_source_instance===item.original_placement);el('info').textContent=JSON.stringify({...item,selected_native_candidates:found.map(q=>({decision:q.decision,stock:q.selected_stock,actual_native_type:q.actual_native_type}))},null,2)}}el('cams').onchange=view;if(data.views.length)view();data.photos.forEach((p,i)=>opt(el('ps'),p.original_name,i));function photo(){let p=data.photos[+el('ps').value];if(!p){el('pc').textContent='Фото не приложены';el('photo').hidden=true;return}el('photo').src='original-view-picker/'+p.file;el('pc').textContent=p.original_name+' | '+p.pose}el('ps').onchange=()=>{photo();crop=null;el('record').disabled=true};photo();let picked=null,crop=null,start=null,observed={};el('photo').style.touchAction='none';function chooseElement(item){picked=item;el('mat').replaceChildren();(item.original_materials||[]).forEach((s,i)=>el('mat').add(new Option(s,s)));el('form').checked=false;el('form').disabled=!['sack','barrel','gas_cylinder'].includes(item.original_visual_type);el('record').disabled=!crop}function pos(e){let z=el('photo').getBoundingClientRect();return [Math.max(0,Math.min(1,(e.clientX-z.left)/z.width)),Math.max(0,Math.min(1,(e.clientY-z.top)/z.height))]}el('photo').ondragstart=e=>e.preventDefault();el('photo').onpointerdown=e=>{start=pos(e);el('photo').setPointerCapture(e.pointerId)};el('photo').onpointerup=e=>{if(!start)return;let [a,b]=start,[c,d]=pos(e);start=null;crop=[Math.min(a,c),Math.min(b,d),Math.max(a,c),Math.max(b,d)].map(x=>+x.toFixed(5));el('state').textContent='Окно: '+crop.join(', ');el('record').disabled=!picked||!crop};el('record').onclick=()=>{let p=data.photos[+el('ps').value];if(!p||!picked||!crop)return;let m=el('mat').value+el('layer').value;observed[m]={photo:p.original_name,xyxy_fraction:crop};if(el('form').checked){observed[m].visual_form='single_upright_closed_container';observed[m].allow_stock_analogues=['barrel','sack','gas_cylinder'];observed[m].visible_side_xyxy_fraction=crop}el('state').textContent='Сохранены наблюдения: '+Object.keys(observed).length+'; последнее: '+m};el('download').onclick=()=>{if(!Object.keys(observed).length){el('state').textContent='Сначала привяжите хотя бы одно окно.';return}let url=URL.createObjectURL(new Blob([JSON.stringify({schema:'pugc.finish-observations/1',materials:observed},null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download='finish-evidence.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),9000);el('state').textContent='Положите JSON рядом с полноразмерными исходными фото. Для следующего черновика: --finish-evidence finish-evidence.json.'};</script>""".replace('__DATA__',embedded)
    (dest/'source-picker.html').write_text(page,encoding='utf-8');return {'selectable_elements':len(defs),'visible_elements':len({partmap[x] for x in visible}),'registered_views':len(views),'separate_original_photos':len(photos)}
