"""An offline, local author board. An offered row is an editable decision, not a verified solution."""
from html import escape as E
from base64 import b64encode
from pathlib import Path
from shlex import quote
from PIL import Image,ImageDraw,ImageFont
from .visual_match_evidence import open_local
def publish(out,r,b,base):
    rows=[];surface=' / '.join(r['semantics_source_only']) or 'плоскость или предмет без подтверждённого имени';ev=r['source_appearance']
    for j,q in enumerate(r['candidates'],1):
        d=q['uv_and_texture_density'];t=d.get('cm_per_bound_texture_texel_u_v_p90');tx='неизвестно' if not t else ' × '.join(f'{v:.3f}' for v in t)+' см/тексель'
        density=d.get('visible_anisotropy_p90');values='?' if density is None else f'{density:.2f}:1'
        mats=', '.join(q['actual_materials_on_exposed_side']);back=q['backing_depth_including_allowed_hidden_cm']
        label=f"{q['name']} · {q['stock']}";dims=' × '.join(str(i) for i in q['largest_compared_face_cm'])
        loc='Предмет: вид сбоку, совпадение класса не гарантирует точную форму.' if back is None else f'Передняя поверхность остаётся на месте; глубина за ней {back:.1f} см.'
        payload=b64encode((out/q['choice_file']).read_bytes()).decode('ascii')
        rows.append('<article><h3>'+E(label)+'</h3><div class=face><img src="'+q['actual_visible_face_preview']+'"></div><p>'+E(mats)+'</p><p>Сторона '+E(q['side'])+' · '+str(q['actual_object_cost'])+' шт. · '+E(dims)+' см.<br>Относительное растяжение '+values+'; '+tx+'. '+E(loc)+'</p><a download="'+q['choice_file']+'" href="data:application/json;base64,'+payload+'">Взять редактируемое решение</a><small><code>pugc --agent reference visual-edit '+E(quote(str(base)))+' '+E(quote(str(out/q['choice_file'])))+' --out revision-'+str(j)+'</code></small></article>')
    images=[]
    for j,p in enumerate(b['original_photos'],1):
        im=open_local(base,p['file']);im.thumbnail((480,300));img=f'source-photo-{j}.jpg';im.save(out/img,quality=87)
        images.append('<figure><img src="'+img+'"><figcaption>'+E(p['title'])+' · '+E(p['credit'])+'</figcaption></figure>')
    page="<!doctype html><html lang=ru><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><style>*{box-sizing:border-box}body{font:16px/1.45 system-ui;background:#17232a;color:#edf0ee;max-width:1350px;margin:auto;padding:20px}h1{font-size:26px}main,aside{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:14px}article,figure,section{margin:0;background:#28363c;padding:14px;border-radius:6px}img{max-width:100%;max-height:300px;object-fit:contain}.face{height:180px;display:flex;justify-content:center;align-items:center;background:#152026}.face img{max-height:170px}a{color:#a9e6f5}small,code{display:block;overflow-wrap:anywhere}label,figcaption{color:#d1d5d5}</style><h1>Цельная поверхность или узнаваемый предмет?</h1><section><b>"+E(surface)+"</b> · "+str(r['structural_group']['source_feature_count'])+" исходных элементов. <p>Что сравнивается: "+E(ev['mode'])+"</p><img src='original-observation.png'><p>Пиксели штатной/неизвестной покраски исходника не участвуют в выборе цвета. Сверяйте с настоящими снимками. Вид детали — фактический наружный слой штатного меша и UV, без игрового освещения; пропорции соответствуют установке. Не обещаем такой же шейдер в клиенте.</p></section><h2>Варианты</h2><main>"+(''.join(rows) or '<p>Доказуемого варианта по заданным условиям нет. Не подставляем автоматически посторонний объект. Измените выбор, исходное фото или разрешите осознанный аналог.</p>')+"</main><h2>Настоящие исходные изображения (без автоматической привязки)</h2><aside>"+(''.join(images) or '<p>Не предоставлены.</p>')+"</aside><p>Начните с одной целой детали; разбивайте только при заметной пользе. Внутри непрозрачной стены, под полом и вне игрового пространства скрытый объём разрешён. Проверяйте двери, подходы и реальные кадры после применения. <a href='MATCH.json'>Подробные измерения</a></p>"
    command='pugc --agent reference visual-audition '+quote(str(base))+' work/current/map.pugc '+quote(str(out))+' --out audition'
    guide='<section><h2>Примерить в моей карте, ничего не меняя</h2><p>Укажите свой путь вместо <code>work/current/map.pugc</code>. Откройте созданный <code>audition/AUDITION.html</code>: сначала ваша карта, затем отдельные копии в тех же камерах. Можно оставить всё как есть или сравнить собственные choices.json вместо предложений.</p><code>'+E(command)+'</code></section>'
    page=page.replace('</h1>','</h1>'+guide,1)
    (out/'MATCH.html').write_text(page,encoding='utf8')
