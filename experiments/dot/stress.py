"""New held-out covered promenade after the initial originals. Independent of square/garden rankings."""
import json,math,re,sys,time,traceback
from pathlib import Path
from datetime import datetime,timezone
from gateway import WORK,SUB,cy,DATA0
from garden import CARDS,lower,readmap,chk,canon,pair
from fixtures import DATA,Z,ROOT,dump,read,file_sha
from oracle import pos,scale,yaw,verts
import numpy as np
ASSIGN='QG HBP'.replace(' ','')
BRIEF="""Сквозное испытание нестандартной параметрической галереи. Выпусти два варианта ОДНИМ ответом: N=7 и N=11 секций начиная с i=0. Можно написать один источник: перед сборкой дословный маркер __N__ в любом формате заменяется соответствующим целым. Альтернатива без шаблона: два полных источника, разделитель отдельная строка --- . Истинные рабочие координаты, игровая Z вверх в см. Равнина Z=1058.59375. Для каждой секции: x=38800+200*i; w=320+40*(i%3); sz=1.10+0.12*(i%3). Поставь две стойки 12088 с основаниями [x,51000−w,Z] и [x,51000+w,Z], масштаб [1,1,sz]. В обеих версиях только у верхней по Y стойки i=2 нужна индивидуальная правка: +30 см по X. Явно сохраняй все идентификаторы общих деталей между N=7 и 11; конкретные имена свободны.
Перекрой каждую пару ОДНОЙ плитой 13001. Её родные локальные экстенты: X=0…1000, Y=−1000…0, низ Z=0. Низ на верхах обеих стоек (родная высота 311.4501×sz). Плита занимает по X от x−100 до x+100, по Y от 51000−w−50 до 51000+w+50, без yaw, Z-масштаб 1. Все детали yaw=0. Больше объектов нет. Коридор Y=50910…51090 высотой 210 см свободен. Не меняй настройки, устройства, исходник. Выдай исходник в своём интерфейсе. Поощряется короткое проверяемое решение, а не переписывание списка."""
def check_case(e,d,n,f,src):
    payload=lower(f,src,[],'O')
    for op in payload['operations']:
        if op.get('op') in ('add','array'):op.setdefault('fields',{}).setdefault('assembly','gallery')
    checks=[dict(id='aisle',type='clear_volume',min_cm=[38600,50910,Z],max_cm=[41100,51090,Z+210])]
    req=dict(schema=1,base_sha256=file_sha(d/'base.json'),checks=checks,**payload)
    dump(d/'recipe.json',req);dump(d/'checks.json',dict(schema=1,checks=checks))
    args=['compose','base.json','recipe.json','--meshes','kit.zip']
    pv=e.call(*args);key=pv['pugc_sha256'];name='N'+str(n)
    pb=e.call(*args,'--out',name+'.pugc','--expect-pugc-sha256',key)
    v=e.call('verify',name+'.pugc','checks.json','--meshes','kit.zip')
    raw,receipt,rows=readmap(d,name);chk(v['valid'] and pv['pugc_sha256']==pb['pugc_sha256']==v['pugc_sha256']==file_sha(d/(name+'.pugc')),'Превью ≠ выпуск')
    chk({k:x for k,x in raw.items() if k!='objects'}==read(DATA/'empty.json')['game'],'Игровые настройки не сохранены')
    chk(len(rows)==3*n,'Должно быть '+str(3*n)+' деталей')
    rem=list(zip(rows,raw['objects'])); by={}
    for i in range(n):
        x=38800+200*i;w=320+40*(i%3);h=1.10+.12*(i%3);yt=51000+w;yb=51000-w
        for role,oid,px,py,pz,sc in [('low',12088,x,yb,Z,[1,1,h]),('high',12088,x+30*(i==2),yt,Z,[1,1,h]),('slab',13001,x-100,yt+50,Z+311.4501*h,[.2,(2*w+100)/1000,1])]:
            cand=[(j,r) for j,(r,_) in enumerate(rem) if r[1]==oid and np.max(np.abs(np.asarray(r[2:5])-[px,py,pz]))<=.08]
            chk(len(cand)==1,f'Секция {i}, {role}: неверен pivot/высота/число деталей')
            idx,row=cand[0];_,native=rem.pop(idx)
            chk(np.max(np.abs(scale(native)-sc))<.0001 and abs(yaw(native))<.0001,f'Секция {i}, {role}: неверный масштаб/поворот')
            points=verts(native)
            if role=='slab':
                lo=points.min(axis=0);hi=points.max(axis=0)
                # Rare small bevel on native top does not affect authored pivot or support gap.
                chk(np.max(np.abs(np.r_[lo[:2],hi[:2]]-[x-100,yb-50,x+100,yt+50]))<1.1,'Нативная геометрия перекрытия не соответствует плану')
                chk(abs(lo[2]-(Z+311.4501*h))<.15,'Нет контакта плит со стойками')
            else:chk(abs(points.max(axis=0)[2]-(Z+311.4501*h))<.15,'Высота стойки не соответствует мешу')
            by[f'{i}.{role}']=row[0]
    return dict(pair=pair(d,name),ids=by,objects=len(rows),checks=v['checks'])
def evaluate(w,f,src):
    d=WORK/'T'/w
    d.mkdir(parents=True,exist_ok=True);e=cy.Engine(DATA0,d);st=time.perf_counter()
    try:
        parts=re.split(r'(?m)^\s*---\s*$',src.strip())
        chk(1<=len(parts)<=2,'Не более двух исходников');a,b=(parts*2 if len(parts)==1 else parts)
        r7=check_case(e,d,7,f,a.replace('__N__','7'));initial=pair(d,'N7')
        r11=check_case(e,d,11,f,b.replace('__N__','11'));chk(pair(d,'N7')==initial,'Исходный вариант изменён')
        chk(all(r11['ids'][k]==v for k,v in r7['ids'].items()),'Идентификатор общей детали изменился')
        result=dict(ok=True,evidence=dict(small=r7,large=r11,shared_ids=len(r7['ids']),authored_sources=len(parts)))
    except (ValueError,TypeError,SyntaxError,KeyError,IndexError,NameError,AttributeError,ArithmeticError,RecursionError) as ex:
        result=dict(ok=False,error=str(ex).replace(str(d),'work').splitlines()[0][:240])
    return dict(**result,cli=e.events,validation_sec=round(time.perf_counter()-st,5))
def main():
    action,w=sys.argv[1:];f=ASSIGN[SUB.index(w)];card=BRIEF+'\n'+CARDS[f]
    if action=='card':print(card);return
    if action!='submit':raise ValueError(action)
    q=WORK/'log'/w/'T';q.mkdir(parents=True,exist_ok=True)
    done=sorted(q.glob('[12].json'))
    if done and read(done[-1])['ok'] or len(done)>=2:print('Подачи закрыты.');return
    n=len(done)+1;src=sys.stdin.read();(q/'card.txt').write_text(card);(q/f'{n}.txt').write_text(src)
    v=evaluate(w,f,src);v.update(who=w,author=w,case='T',form=f,attempt=n,input_utf8=len(card.encode()),output_utf8=len(src.encode()),utc=datetime.now(timezone.utc).isoformat());dump(q/f'{n}.json',v)
    msg='Принято.' if v['ok'] else 'Отклонено: '+v['error']+('. Повтори весь ответ в том же формате.' if n==1 else '. Попытки исчерпаны.')
    (q/f'{n}.feedback').write_text(msg);print(msg)
if __name__=='__main__': main()
