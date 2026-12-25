"""Actual supplied stock thumbnail book, not guessed geometry or a remote store."""
from io import BytesIO
from pathlib import Path
from collections import defaultdict
from PIL import Image,ImageDraw
import json,zipfile,html
def publish(dest,textures):
    from .resources import PROFILE
    inv=json.loads(PROFILE.read_bytes())['objects'];folder=dest/'stock';folder.mkdir();rows={};by=defaultdict(list)
    with zipfile.ZipFile(textures) as z:
        for k,v in sorted(inv.items(),key=lambda e:int(e[0])):
            n=v.get('thumbnail');oid=int(k)
            if v.get('type')!='Prop' or not n or n not in z.NameToInfo:continue
            info=z.getinfo(n)
            if info.file_size>4<<20:continue
            with Image.open(BytesIO(z.read(info))) as im:
                if im.width*im.height>2_000_000:continue
                im=im.convert('RGBA');im.thumbnail((102,88));card=Image.new('RGB',(112,112),(48,53,55));card.paste(im,((112-im.width)//2,(88-im.height)//2),im);d=ImageDraw.Draw(card);d.text((5,91),str(oid),fill='white');card.save(folder/(k+'.jpg'),quality=84)
            rows[k]={'id':oid,'name':v['name'],'category':v['category'],'thumbnail':'stock/'+k+'.jpg','evidence':'original supplied native catalog thumbnail, not a guarantee of visible texture after scaling'}
            by[v['category']].append(k)
    sheets=[]
    for c,ids in by.items():
        for i in range(0,len(ids),60):
            chunk=ids[i:i+60];sheet=Image.new('RGB',(112*8,112*((len(chunk)+7)//8)),(37,42,45))
            for j,n in enumerate(chunk):
                with Image.open(folder/(n+'.jpg')) as im:sheet.paste(im,(j%8*112,j//8*112))
            name=c+'-'+str(i//60+1)+'.jpg';sheet.save(folder/name,quality=87);sheets.append({'category':c,'file':'stock/'+name,'ids':[int(x) for x in chunk]})
    (dest/'stock.json').write_text(json.dumps({'rows':rows,'sheets':sheets},separators=(',',':')),encoding='utf8')
    cards=''.join('<article data-q="'+html.escape(q['category']+' '+q['name']+' '+k,quote=True)+'"><img loading=lazy src="'+q['thumbnail']+'"><span>'+html.escape(q['name'])+'</span></article>' for k,q in rows.items())
    (dest/'NATIVE-STOCK.html').write_text('<meta charset=utf-8><title>Native stock</title><style>body{background:#20282d;color:white;font:14px system-ui}main{display:flex;flex-wrap:wrap}article{width:115px;margin:4px;overflow-wrap:anywhere}span{display:block}input{min-width:330px;padding:.5rem}</style><h1>Изображения штатных объектов PUBG</h1><p>Для выбора детали, не доказательство её вида после установки. Сверяйте финальный рендер.</p><input autofocus id=q placeholder="ID, wall, barrel, road, plaster, palm…"><main>'+cards+'</main><script>q.oninput=()=>document.querySelectorAll("article").forEach(e=>e.hidden=!q.value.toLowerCase().trim().split(/ +/).every(k=>e.dataset.q.toLowerCase().includes(k)))</script>',encoding='utf8')
    return len(rows)
