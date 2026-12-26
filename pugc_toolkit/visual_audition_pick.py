"""Explicit selection of an EXISTING native object from its actual rendered pixel.

It is an instruction about a trial copy, never a heuristic to remove nearby
geometry. The saved selection is bound to both the input pair and source book.
"""
import base64,json
from html import escape
from pathlib import Path
import math
from PIL import Image

def native_at(root,baseline,order,request):
    if not isinstance(request,(list,tuple)) or len(request)!=3:raise ValueError('Use native camera number, U and V.')
    n,u,v=request
    if not all(type(f) in (int,float) and math.isfinite(f) for f in (n,u,v)) or n!=int(n) or not 0<=u<1 or not 0<=v<1:raise ValueError('Choose a valid native pixel: camera, U,V in [0,1).')
    view=next((q for q in baseline if q['source_camera_number']==int(n)),None)
    if not view or not view.get('id_file'):raise ValueError('The elected native pixel must be in a replayed --camera.')
    with Image.open(root/view['id_file']) as im:
        rgb=im.getpixel((math.floor(u*im.width),math.floor(v*im.height)))
    i=int(rgb[0])+256*int(rgb[1])+65536*int(rgb[2])-3
    if not 0<=i<len(order):raise ValueError('No visible native instance at that current-map pixel; background is not a replacement.')
    return order[i]['id']

def saved_selection(path,pin,geom):
    if not path:return []
    p=Path(path)
    if p.stat().st_size>2<<20:raise ValueError('Native selection file is too large.')
    d=json.loads(p.read_bytes())
    if not isinstance(d,dict) or d.get('schema')!='pugc.audition-native-selection/1' or d.get('input_pair_sha256')!=pin or d.get('source_geometry_sha256')!=geom:
        raise ValueError('Native replacement selection belongs to a different map or source; nothing was changed.')
    ids=d.get('replace_native_ids')
    if not isinstance(ids,list) or any(not isinstance(k,str) or not k for k in ids) or len(ids)!=len(set(ids)):
        raise ValueError('Native selection must contain distinct existing instance IDs.')
    return ids

def section(dest,r):
    order=r.get('native_pick_order')
    if order is None:return ''
    keep=r['options'][0];images=[];maps={}
    for q in keep['views']:
        n=q['source_camera_number']
        if not q.get('id_file'):continue
        maps[str(n)]=base64.b64encode((dest/'keep'/'views'/q['id_file']).read_bytes()).decode()
        label='Камера '+str(n)
        images.append(f'<figure><img class="nativepicker" data-cam="{n}" src="keep/views/'+escape(q['file'],quote=True)+'" alt="Щёлкнуть по существующему объекту"><figcaption>'+label+'</figcaption></figure>')
    if not images:return ''
    data={'items':order,'maps':maps,'pin':r['input_pair_sha256'],'source':r['source_geometry_sha256']}
    js=json.dumps(data,ensure_ascii=True,separators=(',',':')).replace('<','\\u003c')
    return '<details><summary>Заменить существующую деталь в одной из следующих примерок? Отметить на изображении моей карты</summary><p>Щёлкните непосредственно по нативной детали. Повторный клик снимает отметку. Скрытые и соседние объекты сами не выбираются. Скачанный файл относится только к этой версии; передайте его с <code>--replace-selection native-selection.json</code> и новым <code>--out</code>. Он не изменяет эту или исходную карту.</p><div class="row">'+''.join(images)+'</div><p id="picklist">Ничего не отмечено.</p><button id="pickdownload" type="button" disabled>Скачать отмеченные детали</button></details><script>const pickdata='+js+''';const idsChosen=new Set(),buffers={};for(const [cam,bin] of Object.entries(pickdata.maps)){const img=new Image;img.onload=()=>{const c=document.createElement("canvas");c.width=img.width;c.height=img.height;const ctx=c.getContext("2d");ctx.drawImage(img,0,0);buffers[cam]={w:c.width,h:c.height,px:ctx.getImageData(0,0,c.width,c.height).data}};img.src="data:image/png;base64,"+bin};const list=document.getElementById("picklist"),savepick=document.getElementById("pickdownload");document.querySelectorAll(".nativepicker").forEach(im=>im.onclick=e=>{const b=buffers[im.dataset.cam];if(!b){list.textContent="Дождитесь загрузки изображения.";return}const r=im.getBoundingClientRect(),x=Math.floor((e.clientX-r.left)*b.w/r.width),y=Math.floor((e.clientY-r.top)*b.h/r.height);if(x<0||y<0||x>=b.w||y>=b.h)return;const off=(y*b.w+x)*4,i=b.px[off]+256*b.px[off+1]+65536*b.px[off+2]-3,k=pickdata.items[i];if(!k){list.textContent="В этой точке нет видимой нативной детали. Текущий выбор сохранён.";return}if(idsChosen.has(k.id))idsChosen.delete(k.id);else idsChosen.add(k.id);list.textContent=idsChosen.size?Array.from(idsChosen).map(id=>{const z=pickdata.items.find(a=>a.id===id);return id+" (штатный "+z.objectId+")"}).join(", "):"Ничего не отмечено.";savepick.disabled=!idsChosen.size});savepick.onclick=()=>{if(!idsChosen.size)return;const data={schema:"pugc.audition-native-selection/1",input_pair_sha256:pickdata.pin,source_geometry_sha256:pickdata.source,replace_native_ids:Array.from(idsChosen)};const bytes=new TextEncoder().encode(JSON.stringify(data,null,2));let s="";for(const v of bytes)s+=String.fromCharCode(v);const a=document.createElement("a");a.href="data:application/json;base64,"+btoa(s);a.download="native-selection.json";a.click()};</script>'''
