"""Local comparison page. Deliberate choices only; the source/current pair is never a target."""
from html import escape
import json,os
from urllib.parse import quote

def attr(path):return escape(quote(str(path),safe='/.-_'),quote=True)

def page(dest,book,b,r):
    rows=r['options'];ok=[q for q in rows if q['status']=='available'];parts=[]
    def image(url,label):
        return '<figure><a href="'+attr(url)+'"><img loading="lazy" src="'+attr(url)+'" alt="'+escape(label,quote=True)+'"></a><figcaption>'+escape(label)+'</figcaption></figure>'
    for j,cam in enumerate(r['views']):
        number=cam['source_camera_number'];orig=os.path.relpath(book/'images'/cam['file'],dest)
        cells=[image(orig,'Измеренный исходный вид · '+str(number))]
        for row in ok:
            native=row['views'][j]
            note=''
            if row.get('visible_differences'):
                delta=row['visible_differences'][j]
                note=' · нет видимого изменения в этой камере' if not delta['pixels_changed_above_4'] else ' · изменилось '+format(100*delta['pixels_changed_above_4']/delta['pixels'],'.1f')+'% пикселей'
            cells.append(image(row['key']+'/views/'+native['file'],row['label']+' · '+str(row['native_count'])+' объектов'+note))
        parts.append('<section><h2>Камера '+str(number)+': '+escape(cam['title'])+'</h2><div class="row">'+''.join(cells)+'</div></section>')
    photos=''.join(image(os.path.relpath(book/'images'/p['file'],dest),p['title']+' · '+p['credit']) for p in b['original_photos'])
    controls=[]
    for q in rows:
        if q['status']!='available':
            controls.append('<p>'+escape(q['label'])+' недоступен: '+escape(q['reason'])+'</p>');continue
        links=''
        if q['path']:links=' · <a href="'+attr(q['path'])+'" download>карта</a> + <a href="'+attr(q['path']+'.json')+'" download>спутник JSON</a>'
        controls.append('<div class="choice"><label><input type="radio" name="choice" value="'+escape(q['key'],quote=True)+'"> '+escape(q['label'])+('</label> · ничего не менять' if q['key']=='keep' else '</label> · соседние записи без изменений: '+str(q['kept_records']))+links+'</div>')
    choices={q['key']:{'schema':'pugc.visual-audition-decision/1','source_geometry_sha256':r['source_geometry_sha256'],'input_pair_sha256':r['input_pair_sha256'],'choice':q['key'],'selected_pair_sha256':q['pair_sha256'],'relative_native_path':q['path'],'camera_numbers':r['camera_numbers'],'note':'Explicit offline review choice. The current map was not overwritten.'} for q in ok}
    js=json.dumps(choices,ensure_ascii=True).replace('<','\\u003c')
    html='''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Сравнение в вашей карте</title><style>body{background:#192025;color:#edf0ed;font:16px/1.4 system-ui;margin:18px}p{max-width:85ch}figure{margin:0}img{width:100%;display:block}a{color:#9ddfe6}.row{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(290px,98%),1fr));gap:6px}.choice{padding:4px 0}button{padding:.6em}section{margin-block:20px}</style><h1>Сравнить в моей карте</h1><p>Ни один вариант не выбран и ничего не заменено. В каждой строке одна и та же исходная камера и ваша полная нативная сцена. Нажмите на кадр, чтобы приблизить. Пересечения и скрытые части сами по себе не являются ошибками.</p>'''
    from .visual_audition_pick import section as native_selector
    html+=''.join(parts)+native_selector(dest,r)+'<section><h2>Отдельные исходные фотографии</h2><p>Ракурсы фото не совмещены автоматически. Измеренные исходные рендеры могут использовать обозначенные в альбоме приближённые материалы; рендеры карты не являются кадрами PUBG.</p><div class="row">'+photos+'</div></section><h2>Мой выбор</h2>'+''.join(controls)
    html+='<p><button type="button" id="download" disabled>Сохранить решение</button></p><p id="notice">Можно не выбирать ничего. Входная карта останется как была.</p><script>const d='+js+';const btn=document.getElementById("download");let selected=null;document.querySelectorAll("input[name=choice]").forEach(x=>x.onchange=()=>{selected=x.value;btn.disabled=false});btn.onclick=()=>{if(!selected)return;const bytes=new TextEncoder().encode(JSON.stringify(d[selected],null,2));let bin="";for(const c of bytes)bin+=String.fromCharCode(c);const a=document.createElement("a");a.href="data:application/json;base64,"+btoa(bin);a.download="my-audition-decision.json";a.click();document.getElementById("notice").textContent=selected==="keep"?"Вы оставили свою карту. Перезаписи нет.":"Сохранено решение. Выбранную новую нативную пару можно взять по ссылкам рядом; исходная карта не менялась."};</script></html>'
    (dest/'AUDITION.html').write_text(html,encoding='utf8')
