"""Single-Sol follow-up, separate from main study. Three generative mechanisms + one code baseline."""
from itertools import product,combinations
from math import atan2,degrees,radians,cos,sin
from pathlib import Path
from copy import deepcopy
import json,math,sqlite3,sys,time,zipfile,hashlib,tempfile
import numpy as np
from gateway import ROOT,WORK,SRC,cy,DATA0
from fixtures import DATA,Z,KIT,dump,read,file_sha
from garden import chk,lower,readmap,add
from oracle import verts,scale,pos,yaw
LAB=WORK/'radical'; OUT=SRC/'results/radical'; FS='CVEP'
COMMON="""Спроектируй аллею из двух изогнутых лент. Локальные XY в сантиметрах от (40000,51000), земля Z=1058.59375. Участок X −1450…1450, Y −950…950. Коридор |Y|≤105 высотой 210 см должен остаться пуст. Стойка ~53×53×311.45 см, скамья ~246×115×106 см; обе pivot снизу. В северной ленте n0,n1,n2,n3 и скамья nb (Y>105); в южной s0…s3 и sb (Y<−105). Центры четырёх стоек каждой стороны идут по возрастанию X с шагом ≥180 см и размахом ≥1500 см. Как минимум один внутренний столб отстоит по Y от прямой между крайними ≥75 см. У северных высота строго растёт, у южных падает, каждое различие ≥15 см; XY-scale=1, Z-scale=0.65…1.90. Скамьи полноразмерные, с углом на 10…75° от оси X по модулю 180°, без пересечений с наземными габаритами. Не устанавливай устройства/настройки. Нужен запас для последующего сдвига внутреннего столба и разведения лент; ни одна часть не должна выйти за участок. Композицию автор выбирает сам. Общая материализация округляет масштаб до двух знаков, как требует формат."""
CARDS={
'C':"""Декларативный конечный решатель. JSON объект с ключами n и s. Для каждой ленты задай {"x":[4 строго растущих станции],"domain":[3…6 допустимых положительных удалений от оси, 200…750],"bend":"out"|"in","objective":"compact"|"smooth","heights":[4 масштаба стоек],"seat":[x,y,yaw]}. Решатель сам перебирает все назначения удалений 4 станциям, переводит знак по стороне, требует отклонение в заданную сторону >=75 от хорды хотя бы у одной внутренней станции, убирает перекрытия со скамьёй, и минимизирует сумму удалений (compact) либо вторые разности (smooth с тай-брейком по сумме). Не давай готовый y каждой стойки: каждая может выбрать любое значение domain. Габарит детали и проход затем проверит native. Нужны n и s для всей сцены.""",
'V':"""Векторный чертёж, а не перечень размещений. JSON с n и s. Для каждой {"curve":[[x0,y0],[x1,y1],[x2,y2],[x3,y3]],"height":[начальный,конечный Z-scale],"seat_line":[[x0,y0],[x1,y1]]}. curve — управляющие точки одной кубической Bézier; компилятор размещает 4 стойки по равным ДЛИНАМ ДУГИ от первого конца до последнего, не в контрольных точках. Высоты интерполируются. Центр скамьи — середина направленного отрезка, yaw из направления. Форму и направление задаёшь геометрией графических примитивов, assetId не вводится. Реальные детали подбираются по геометрическим размерам, а не назначаются по имени автора.""",
'E':"""Перенос существующего нативного примера. JSON с n и s. Каждая {"motif":"arc"|"crease","anchors":[[x0,y0],[x1,y1]],"mirror":false|true,"profile":"keep"|"reverse"}. Выбирается готовая ОТДЕЛЬНАЯ карта (4 стойки и скамья), читаются её реальные записи. Крайние центры исходника [0,0],[1500,0] совмещаются с твоими двумя anchors преобразованием подобия, mirror отражает поперечный профиль; ширина и длина размещения меняются вместе. Размер мешей сохраняется; profile разворачивает только толщину/высоты стоек в порядке, а не координаты. У arc локальные XY стоек [0,0],[400,145],[910,155],[1500,0], высоты .73,.97,1.23,1.55, скамья [735,270] с yaw 27°. У crease [0,0],[430,-140],[980,105],[1500,0], высоты .70,.99,1.28,1.62, скамья [750,300], yaw -29°. Учитывай знак после mirror и чтобы сиденья не вошли в проход и не вышли за границы. Не переписывай пример стойка за стойкой.""",
'P':"""Контроль: обычная Python-обвязка над compose. Одна программа: a(id,oid,local_x,local_y,Z,yaw=0,sx=1,sy=1,sz=1); oid 12088 для стойки, 16052 для скамьи. range, enumerate, zip, sin, cos, radians, min, max, len, round, abs, pi; разрешены def, циклы, списки и условия; импорты и файлы не нужны."""}
EDIT={
'C':'Используй решатель только для разрешённого экземпляра: {"unlock":"n1","dy_domain":[варианты смещений по Y от прежней позиции],"min_dy":число,"max_dy":число,"objective":"least_motion"}. Остальные заморожены. Если это не значение исходной решётки, будет записано расширение локального домена.',
'V':'Родная правка: {"north_curve":[4 новые управляющие точки]}; лучевая выборка полностью пересчитается. Альтернатива — общий явный нативный override {"fallback":{"id":"n1","dy":число}}, если точечное изменение ненадёжно выразить кривой. Выбор fallback будет отмечен, а не выдан за свойство кривой.',
'E':'Коррекция конкретной копии примера: {"override":{"instance":"n","part":"p1","dy":число}}, смещение в системе собранного участка; исходная карта-мотив не меняется.',
'P':'Python: move("id",dx,dy) прибавляет смещение в локальной системе XY. Имена известны из карточки.'}
WIDE={
'C':'Пересобрать с прежним ограничением: JSON {"side_offset":{"n":dy,"s":dy},"retain_constraints":true}.',
'V':'Перевести исходные кривые и отрезки обеих лент и переиграть последующие правки: JSON {"translate":{"n":[dx,dy],"s":[dx,dy]},"retain_local":true}.',
'E':'Перенести обе пары исходных якорей и переиграть индивидуальный слой экземпляра: JSON {"anchor_dy":{"n":dy,"s":dy},"retain_overrides":true}.',
'P':'Python поверх заново прочитанного материала: rows содержит [id,oid,local_x,local_y,z,yaw,sx,sy,sz], move(id,dx,dy). Глобальный шаг выполняется после повторного исполнения исходной программы и локальной правки.'}
SCENES={'arc':[(0,0,.73),(400,145,.97),(910,155,1.23),(1500,0,1.55),(735,270,27)],'crease':[(0,0,.70),(430,-140,.99),(980,105,1.28),(1500,0,1.62),(750,300,-29)]}
def archetypes(root):
    root.mkdir(parents=True,exist_ok=True)
    for key,parts in SCENES.items():
        d=root/key;d.mkdir(exist_ok=True);e=cy.Engine(DATA0,d)
        rows=[['p'+str(i),12088,x-850,y-400,Z,0,1,1,h] for i,(x,y,h) in enumerate(parts[:4])]
        x,y,ang=parts[-1];rows.append(['b',16052,x-850,y-400,Z,ang,1,1,1])
        build(e,d,'example',rows,check=False)
    return {k:cy.couple(root/k,'example') for k in SCENES}
def constraint(side,j,meta):
    xs=j['x'];dom=j['domain'];hs=j['heights'];sx,sy,angle=j['seat'];sgn=1 if side=='n' else -1
    chk(len(xs)==len(hs)==4 and len(dom)==len(set(dom)) and 3<=len(dom)<=6 and all(200<=d<=750 for d in dom),'Неверные размеры домена')
    chk(j['bend'] in ('in','out') and j['objective'] in ('compact','smooth'),'Неизвестная цель/изгиб')
    cand=[];total=0;bound=0
    # Conservative prefilter using full seat AABB in local XY, not the final geometry oracle.
    th=radians(angle);hx=125*abs(cos(th))+62*abs(sin(th));hy=125*abs(sin(th))+62*abs(cos(th))
    for ys in product(dom,repeat=4):
        total+=1
        dev=[ys[i]-(ys[0]+(ys[-1]-ys[0])*(xs[i]-xs[0])/(xs[-1]-xs[0])) for i in (1,2)]
        if (max(dev) if j['bend']=='out' else -min(dev))<75:continue
        if any(abs(x-sx)<hx+27 and abs(sgn*y-sy)<hy+27 for x,y in zip(xs,ys)):continue
        bound+=1;curv=sum((ys[i-1]-2*ys[i]+ys[i+1])**2 for i in (1,2))
        score=(sum(ys),curv,ys) if j['objective']=='compact' else (curv,sum(ys),ys)
        cand.append((score,ys))
    chk(cand,'Нет допустимого назначения finite-domain');score,ys=min(cand)
    meta[side]=dict(examined=total,feasible=bound,selected=list(ys),objective=j['objective'],objective_value=score[0])
    return [[side+str(i),12088,x,sgn*y,Z,0,1,1,h] for i,(x,y,h) in enumerate(zip(xs,ys,hs))]+[[side+'b',16052,sx,sy,Z,angle,1,1,1]]
def match(need):
    rows=DATA0['rows']  # archived catalog query rows, also available in a clean clone
    f=[r[0] for r in rows if max(abs(a-b) for a,b in zip(r[2:],need))<=.01];chk(len(f)==1,'Нет уникального совпадения по размерам');return f[0]
def vector(side,j,meta):
    ctrl=np.asarray(j['curve'],dtype=float);h=j['height'];seat=np.asarray(j['seat_line'],dtype=float)
    chk(ctrl.shape==(4,2) and seat.shape==(2,2) and len(h)==2 and np.linalg.norm(seat[1]-seat[0])>0,'Проверь размер кривой или сиденья')
    t=np.linspace(0,1,1025)[:,None];v=(1-t)**3*ctrl[0]+3*(1-t)**2*t*ctrl[1]+3*(1-t)*t**2*ctrl[2]+t**3*ctrl[3]
    ds=np.r_[0,np.cumsum(np.linalg.norm(np.diff(v,axis=0),axis=1))];chk(ds[-1]>0,'Кривая нулевой длины')
    ss=np.linspace(0,ds[-1],4);xy=np.c_[np.interp(ss,ds,v[:,0]),np.interp(ss,ds,v[:,1])]
    post=match((.53,.53,3.11));bench=match((2.46,1.15,1.06));meta[side]=dict(arc_cm=float(ds[-1]),mesh_matches=[post,bench],sampled_xy=xy.round(4).tolist())
    center=seat.mean(axis=0);r=degrees(atan2(*(seat[1]-seat[0])[::-1]))
    return [[side+str(i),post,*map(float,pt),Z,0,1,1,float(h[0]+(h[1]-h[0])*i/3)] for i,pt in enumerate(xy)]+[[side+'b',bench,*map(float,center),Z,r,1,1,1]]
def exemplar(side,j,meta):
    root=LAB/'motifs';k=j['motif'];chk(k in SCENES,'Нет такого примера')
    raw,receipt,rr=readmap(root/k,'example')
    arr=np.asarray(j['anchors'],dtype=float);chk(arr.shape==(2,2),'Нужны две точки привязки')
    a,b=arr;dx,dy=b-a;th=atan2(dy,dx);fac=math.hypot(dx,dy)/1500;sgn=-1 if j['mirror'] else 1
    heights=[r[8] for r in rr[:4]];chk(j['profile'] in ('keep','reverse'),'Неверный профиль')
    if j['profile']=='reverse':heights.reverse()
    out=[]
    for i,row in enumerate(rr):
        _,oid,x,y,z,ang,sx,sy,sz=row
        x-=rr[0][2];y=(y-rr[0][3])*sgn
        px=a[0]+fac*(x*cos(th)-y*sin(th));py=a[1]+fac*(x*sin(th)+y*cos(th))
        out.append([side+(str(i) if i<4 else 'b'),oid,float(px),float(py),z,(degrees(th)+sgn*ang) if i==4 else 0,sx,sy,heights[i] if i<4 else sz])
    meta[side]=dict(motif=k,source_sha=receipt['pugc_sha256'],position_scale=fac,mirror=j['mirror'],profile=j['profile'])
    return out
def design(f,src):
    meta={}
    if f=='P':
        vals=lower('P',src,[],'O')['operations'];out=[]
        for op in vals:
            ff=op['fields'];out.append([op['id'],ff['objectId'],*ff['at_cm'],ff['yaw_deg'],*ff['scale']])
        return out,meta
    j=json.loads(src);chk(set(j)=={'n','s'},'Нужны ровно n и s')
    fn={'C':constraint,'V':vector,'E':exemplar}[f]
    return fn('n',j['n'],meta)+fn('s',j['s'],meta),meta
def local(f,original,src):
    rows,meta=design(f,original);target=next(r for r in rows if r[0]=='n1');info={}
    if f=='P':
        ops=lower('P',src,rows,'L')['operations']
        for op in ops:
            r=next(a for a in rows if a[0]==op['id']);r[2:5]=op['fields']['at_cm']
    else:
        j=json.loads(src)
        if 'fallback' in j:
            p=j['fallback'];chk(p['id']=='n1','Неверное исключение');target[3]+=p['dy'];info['fallback']=True
        elif f=='C':
            chk(j['unlock']=='n1' and j['objective']=='least_motion','Неверные ограничения')
            poss=[x for x in j['dy_domain'] if j['min_dy']<=x<=j['max_dy']];chk(poss,'Домен не имеет решения');delta=min(poss,key=lambda x:(abs(x),x));target[3]+=delta
            info.update(locked=len(rows)-1,admissible=len(poss),enumerated=len(j['dy_domain']),expanded_domain=target[3] not in json.loads(original)['n']['domain'])
        elif f=='V':
            s=json.loads(original);s['n']['curve']=j['north_curve'];rows,_=design(f,json.dumps(s));info['refit']=True
        else:
            p=j['override'];chk(p['instance']=='n' and p['part']=='p1','Неверная копия мотива');target[3]+=p['dy'];info['instance_override']=True
    return rows,info
def widen(f,original,local_src,src):
    rows,meta=local(f,original,local_src)
    if f=='P':
        for op in lower('P',src,rows,'W')['operations']:
            row=next(a for a in rows if a[0]==op['id']);row[2:5]=op['fields']['at_cm']
        return rows,dict(local_replayed=True)
    j=json.loads(src)
    if f=='C':offset={s:(0,j['side_offset'][s]) for s in 'ns'};keep=j['retain_constraints']
    elif f=='E':offset={s:(0,j['anchor_dy'][s]) for s in 'ns'};keep=j['retain_overrides']
    else:offset=j['translate'];keep=j['retain_local']
    if not keep:rows,_=design(f,original)
    # For a translation, moving all samples is equivalent to translating both Bézier control
    # points, constraint coordinate frame, or source-to-target anchors. Never mutate the motif.
    for r in rows:dx,dy=offset[r[0][0]];r[2]+=dx;r[3]+=dy
    return rows,dict(local_replayed=bool(keep),translation_equivariant=True)
def build(e,d,name,rows,check=True):
    native=[add([k,oid,x+40000,y+51000,z,a,round(sx,2),round(sy,2),round(sz,2)]) for k,oid,x,y,z,a,sx,sy,sz in rows]
    for op in native:op['fields']['assembly']='ribbon'
    checks=[dict(id='aisle',type='clear_volume',min_cm=[38550,50895,Z],max_cm=[41450,51105,Z+210])] if check else [dict(id='anchor',type='position',instance=rows[0][0],expected_cm=[40000+rows[0][2],51000+rows[0][3],rows[0][4]],tolerance_cm=.01)]
    req=dict(schema=1,base_sha256=file_sha(d/'base.json'),operations=native,checks=checks)
    dump(d/'recipe.json',req);dump(d/'checks.json',dict(schema=1,checks=checks))
    args=['compose','base.json','recipe.json','--meshes','kit.zip'];p=e.call(*args);key=p['pugc_sha256'];e.call(*args,'--out',name+'.pugc','--expect-pugc-sha256',key)
    v=e.call('verify',name+'.pugc','checks.json','--meshes','kit.zip')
    raw,meta,rr=readmap(d,name)
    chk(key==meta['pugc_sha256']==v['pugc_sha256'] and v['valid'],'Проверка/сигнатура не совпала')
    chk({k:x for k,x in raw.items() if k!='objects'}==read(DATA/'empty.json')['game'],'Изменены игровые данные')
    return raw,meta,rr
def geometry(raw,meta):
    rr={m['id']:r for m,r in zip(meta['instances'],raw['objects'],strict=True)}
    chk(set(rr)=={s+k for s in 'ns' for k in ['0','1','2','3','b']} and len(raw['objects'])==10,'Неверны набор имён или количество')
    bnds={}
    for k,r in rr.items():
        chk(r['objectId']==(16052 if k[-1]=='b' else 12088),'Неверная деталь '+k)
        v=verts(r);lo,hi=v.min(axis=0),v.max(axis=0);bnds[k]=(lo,hi)
        chk(lo[0]>=38549.9 and hi[0]<=41450.1 and lo[1]>=50049.9 and hi[1]<=51950.1,'Габарит за участком '+k)
        chk(abs(lo[2]-Z)<=.1,'Деталь не на земле '+k)
        chk((lo[1]>51104.9 if k[0]=='n' else hi[1]<50895.1),'Не с требуемой стороны '+k)
        ss=scale(r);chk(max(abs(ss[:2]-1))<1e-5 and (.64999<=ss[2]<=1.90001 if k[-1]!='b' else abs(ss[2]-1)<1e-5),'Неверный масштаб '+k)
        if k[-1]=='b':
            angle=abs((float(yaw(r))+90)%180-90);chk(9.99<=angle<=75.01,'Неверный угол скамьи '+k)
    for a,b in combinations(bnds,2):
        l,h=bnds[a];m,n=bnds[b];chk(bool(np.any((h<=m+.05)|(n<=l+.05))),'Перекрытие '+a+'/'+b)
    result={}
    for s in 'ns':
        rs=[rr[s+str(i)] for i in range(4)];xx=np.array([pos(r)[0] for r in rs]);yy=np.array([pos(r)[1] for r in rs]);hh=np.array([verts(r).max(axis=0)[2] for r in rs])
        chk(np.min(np.diff(xx))>=179.99 and xx[-1]-xx[0]>=1499.99,'Проверь станции '+s)
        dev=max(abs(yy[1:3]-np.interp(xx[1:3],xx[[0,3]],yy[[0,3]])))
        chk(dev>=74.99,'Недостаточный изгиб '+s)
        dh=np.diff(hh)*(1 if s=='n' else -1);chk(min(dh)>=14.99,'Неверное направление высот '+s)
        result[s]=dict(span=float(xx[-1]-xx[0]),bend=float(dev),min_height_step=float(min(dh)))
    return result
def validate_delta(d,oldname,name,case):
    old,m,rs=readmap(d,oldname);new,m2,_=readmap(d,name);chk(m['instances']==m2['instances'],'Порядок экземпляров изменился')
    exp=deepcopy(old)
    for i,r in enumerate(exp['objects']):
        k=m['instances'][i]['id'];dt=125 if case=='L' and k=='n1' else (60 if k[0]=='n' else -60) if case=='W' else 0
        ref=r['spawnTransform']['translation'];ref['y']+=dt
        # Round-trip JSON floating positions after vector baking may differ at sub-nanometre scale.
        current=new['objects'][i]['spawnTransform']['translation']['y']
        chk(abs(current-ref['y'])<1e-6,'Не сохранена нужная координата '+k);ref['y']=current
    chk(exp==new,'За пределами допуска изменились другие нативные поля')
def card(f,c,d):
    if c=='O':return COMMON+'\n'+CARDS[f]
    if c=='L':return 'Измени только стойку n1 на +125 см по Y в мировой/локальной системе участка. Остальные 9 размещений и остальные поля сохрани. Исходная карта неизменна.\n'+EDIT[f]
    return 'Пересобери из исходных источников обе ленты на 60 см наружу: север +60 по Y, юг −60. Сохрани индивидуальную правку n1 и прошлые варианты.\n'+WIDE[f]
def evaluate(f,c,src,d):
    d.mkdir(parents=True,exist_ok=True);e=cy.Engine(DATA0,d);st=time.perf_counter()
    before={n:cy.couple(d,n) for n in ('O','L') if n!=c and (d/(n+'.pugc')).exists()}
    try:
        if c=='O':rs,trace=design(f,src)
        elif c=='L':rs,trace=local(f,(d/'O.src').read_text(),src)
        else:rs,trace=widen(f,(d/'O.src').read_text(),(d/'L.src').read_text(),src)
        raw,receipt,rr=build(e,d,c,rs);shape=geometry(raw,receipt)
        if c!='O':validate_delta(d,{'L':'O','W':'L'}[c],c,c)
        chk(all(cy.couple(d,k)==v for k,v in before.items()),'Изменена предыдущая пара')
        (d/(c+'.src')).write_text(src)
        result=dict(ok=True,evidence=dict(pair=cy.couple(d,c),geometry=shape,trace=trace,preserved=before))
    except (ValueError,TypeError,KeyError,IndexError,NameError,ArithmeticError,SyntaxError,sqlite3.Error) as ex:result=dict(ok=False,error=str(ex).replace(str(d),'work').splitlines()[0][:240])
    return dict(**result,validation_sec=round(time.perf_counter()-st,5),cli=e.events)
def main():
    action,*args=sys.argv[1:];LAB.mkdir(parents=True,exist_ok=True)
    if action=='prepare':
        print(archetypes(LAB/'motifs'));return
    f,c=args;assert f in FS and c in 'OLW'
    d=LAB/f;q=LAB/'log'/f/c;txt=card(f,c,d)
    if action=='card':print(txt);return
    assert action=='submit';q.mkdir(parents=True,exist_ok=True)
    prev=sorted(q.glob('[12].json'))
    if (prev and read(prev[-1])['ok']) or len(prev)>=2:print('Этап закрыт.');return
    n=len(prev)+1;src=sys.stdin.read();(q/'card.txt').write_text(txt);(q/f'{n}.txt').write_text(src)
    v=evaluate(f,c,src,d);v.update(form=f,phase=c,attempt=n,utc=time.time());dump(q/f'{n}.json',v)
    msg='Принято.' if v['ok'] else 'Отклонено: '+v['error']+('. Допустима одна коррекция.' if n==1 else '. Попытки исчерпаны.')
    (q/f'{n}.feedback').write_text(msg);print(msg)
if __name__=='__main__':main()
