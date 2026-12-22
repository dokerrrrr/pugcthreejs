"""Open garden. All arms lower to main compose; no previous model outputs here."""
import ast, json, math, re, sqlite3, time
from copy import deepcopy
from collections import Counter
from itertools import combinations
from pathlib import Path
import numpy as np
from gateway import cy, DATA0
from fixtures import DATA,KIT,ROOT,Z,dump,read,file_sha
from oracle import verts,pos,yaw,scale
from pugc_toolkit.pugc_codec import read_game

BRIEF="""Создай оригинальный «Сад с просветом»: открытая скульптурная композиция вдоль прямой дорожки. Замысел, изгибы, интервалы и асимметрия твои. Участок X=38500…41500, Y=49900…52100, грунт Z=1058.59375 см, Z вверх. Полностью свободный коридор вдоль X: Y 50890…51110 от земли до +220 см. Реальные меши: 12088 — стойка, основание в центре, ширина 53.12, высота 311.45 см; 16052 — скамья, примерно 246×115×106 см, pivot примерно в центре основания. Опционально до двух 13001 — плиты, локальные границы X 0…1000, Y −1000…0, Z 0…20 см; при использовании низ плиты должен касаться верха реальной стойки в её плане.
Нужны 6…12 стоек: не меньше двух с каждой стороны дорожки, общий размах их центров по X ≥1400 см и по Y ≥600 см. У стоек scale XY=1, Z=0.6…2.0. Стойка с id beacon должна быть высшей и минимум на 30 см выше следующей. Не менее трёх разных высот с разрывом ≥10 см. Нужны 2…4 полноразмерные скамьи, минимум одна с каждой стороны. Одной дай id turn и косой yaw (не ближе 10° к кратному 90°). Все основания стоек и скамей на грунте. Габариты наземных деталей не перекрывать; оставить запас: позже turn повернут и скамьи немного передвинут. Вариант должен работать после этих правок. Плита не обязательна. Возможна свободная расстановка вне какой-либо сетки. Оригинальные игровые настройки/устройства не менять."""
CARDS={
'B':"""Нативный main compose: JSON-массив операций. Добавление {"op":"add","id":"имя","fields":{"objectId":12088,"at_cm":[39200,50400,1058.59375],"yaw_deg":0,"scale":[1,1,1]}}. Возможен родной op array с axes; задавай нужные уникальные id. При необходимости вместо массива можно объект {"operations":[...],"assemblies":{...}}. Нативные операции без добавления функциональности стендом.""",
'P':"""Python-генератор поверх main compose: a(id,oid,x,y,z,yaw=0,sx=1,sy=1,sz=1). Константа Z, функции range,len,enumerate,zip,min,max,abs,round,sin,cos,radians,pi; локальные переменные, условия, списки, кортежи, циклы и свои def разрешены. Без импортов и файлов. Выдай только программу.""",
'Q':"""SQLite: таблица p(id TEXT PRIMARY KEY,oid,x,y,z,yaw DEFAULT 0,sx DEFAULT 1,sy DEFAULT 1,sz DEFAULT 1); seq(i) = целые [0,99]. Задавай INSERT INTO p(...) VALUES(...) или INSERT ... SELECT; доступны арифметика, CASE, CTE, JOIN, sin/cos/radians. Только SQL, не Markdown. Z=1058.59375.""",
'G':"""JSON DAG {"out":"корень","nodes":{...}}. Узел {"rows":[[id,oid,x,y,z,yaw,sx,sy,sz],...]} (последние 4 поля опциональны: 0,1,1,1). {"array":"ссылка","n":3,"dx":300,"dy":0,"dz":0,"dyaw":0,"dsz":0.1} порождает копии i=0…n−1, прибавляет i×дельту, id исходной строки получает суффикс .i. {"join":["ссылка1","ссылка2"]} соединяет результаты. Для точного имени beacon/turn используй rows вне array. Топологический порядок не важен.""",
'H':"""Python с ролями и общим размещением: post(id,x,y,sz=1,yaw=0); bench(id,x,y,yaw=0); part(id,oid,x,y,z,yaw=0,sx=1,sy=1,sz=1) — произвольная разрешённая деталь. Константа Z, функции range,len,enumerate,zip,min,max,abs,round,sin,cos,radians,pi; допустимы локальные переменные, списки, условия, циклы и свои def. Без импортов и файлов. Только программа."""}
EC={
'B':'Нативный JSON-массив: {"op":"update","id":"…","fields":{"yaw_deg":АБСОЛЮТНЫЙ_УГОЛ}} или {"op":"update","id":"…","fields":{"at_cm":[X,Y,Z]}} для каждой изменённой детали.',
'P':'Python: rows — список строк [id,oid,x,y,z,yaw,sx,sy,sz] из сохранённой карты. rotate(id,delta_degrees); move(id,dx,dy). Циклы и условия разрешены.',
'Q':'SQLite: p(id,oid,x,y,z,yaw,sx,sy,sz) содержит загруженную карту; верни команды UPDATE.',
'G':'JSON узел поверх сохранённого графа: {"from":"@saved","where":{"id":"…"},"dyaw":17}. where допускает id или oid; разрешённые дельты: dx,dy,dyaw.',
'H':'Python: select(id="…") или select(oid=ЧИСЛО), затем .rotate(dyaw=ЧИСЛО) или .move(dx=ЧИСЛО,dy=ЧИСЛО); для точного id можно .one().'}
def chk(v,msg):
    if not v:raise ValueError(msg)
def canon(rows):return json.dumps(rows,ensure_ascii=False,separators=(',',':'))
def pair(d,n):return cy.couple(d,n)
def readmap(d,n):
    f=d/(n+'.pugc'); raw=read_game(f); receipt=read(Path(str(f)+'.json'))
    chk(receipt['pugc_sha256']==file_sha(f),'Подпись квитанции не совпала')
    ids=[v['id'] for v in receipt['instances']]
    rows=[[k,r['objectId'],*map(float,pos(r)),round(float(yaw(r)),6),*map(float,scale(r))] for k,r in zip(ids,raw['objects'],strict=True)]
    return raw,receipt,rows
def garden_card(case,f,d):
    if case=='O':return BRIEF+'\n'+CARDS[f]
    prev={'L':'O','W':'L'}[case]; _,_,rows=readmap(d,prev)
    compact=[[k,m,x,y,z,a] for k,m,x,y,z,a,*_ in rows if (k=='turn' if case=='L' else m==16052)]
    job=('Поверни только скамью turn на +17° по yaw относительно текущего угла. ' if case=='L' else 'Все скамьи сдвинь ровно на +70 см по X. Сохрани их текущие углы, включая последнюю локальную правку. ')
    return job+'Не менять прочие поля и варианты. Выдержка из импортированной карты [id,oid,x,y,z,yaw]: '+canon(compact)+'\n'+EC[f]
def add(row): 
    k,m,x,y,z,a,sx,sy,sz=row
    return dict(op='add',id=k,fields=dict(objectId=m,at_cm=[x,y,z],yaw_deg=a,scale=[sx,sy,sz]))
def full(row):
    chk(isinstance(row,(tuple,list)) and 5<=len(row)<=9,'Строка должна иметь 5…9 полей')
    return list(row)+[0,1,1,1][len(row)-5:]
def lower(fmt,src,start,case,normal_python=False):
    """Small trusted-author lab dialects. Not a production code sandbox."""
    if fmt=='B':
        j=json.loads(src)
        if isinstance(j,list):return {'operations':j}
        chk(isinstance(j,dict) and set(j)<= {'assemblies','operations'} and 'operations' in j,'Нужны operations');return j
    data=deepcopy(start)
    def place(k,oid,x,y,z,yaw=0,sx=1,sy=1,sz=1):
        chk(len(data)<64,'Слишком много деталей')
        data.append([k,oid,x,y,z,yaw,sx,sy,sz])
    def choose(**f):
        chk(len(f)==1 and next(iter(f)) in ('id','oid'),'Нужен id или oid')
        return [r for r in data if r[0 if 'id' in f else 1]==next(iter(f.values()))]
    class Sel:
        def __init__(self,**q):self.r=choose(**q)
        def one(self):
            chk(len(self.r)==1,'Селектор не уникален');return self
        def move(self,dx=0,dy=0):
            for r in self.r:r[2]+=dx;r[3]+=dy
        def rotate(self,dyaw):
            for r in self.r:r[5]+=dyaw
    if fmt in 'PH':
        tree=ast.parse(src)
        for n in ast.walk(tree):
            chk(not isinstance(n,(ast.Import,ast.ImportFrom,ast.While,ast.With,ast.Try,ast.ClassDef,ast.Global,ast.Nonlocal,ast.Lambda,ast.AsyncFunctionDef)),'Недоступная конструкция')
            if isinstance(n,ast.Attribute):chk(n.attr in ('one','move','rotate','append'),'Неизвестный метод: '+n.attr)
            if isinstance(n,ast.Name):chk(not n.id.startswith('_'),'Недопустимое имя')
        env=dict(__builtins__={},Z=Z,range=range,enumerate=enumerate,zip=zip,len=len,min=min,max=max,abs=abs,round=round,
                 sin=math.sin,cos=math.cos,pi=math.pi,radians=math.radians)
        if normal_python:env['str']=str
        if fmt=='P':env.update(a=place,rows=deepcopy(start),rotate=lambda k,v:Sel(id=k).one().rotate(v),move=lambda k,dx,dy:Sel(id=k).one().move(dx,dy))
        else:env.update(part=place,post=lambda id,x,y,sz=1,yaw=0:place(id,12088,x,y,Z,yaw,1,1,sz),bench=lambda id,x,y,yaw=0:place(id,16052,x,y,Z,yaw),select=Sel)
        exec(compile(tree,'<garden>','exec'),env,env)
    elif fmt=='Q':
        db=sqlite3.connect(':memory:')
        db.execute('CREATE TABLE p(id TEXT PRIMARY KEY,oid INTEGER,x REAL,y REAL,z REAL,yaw REAL DEFAULT 0,sx REAL DEFAULT 1,sy REAL DEFAULT 1,sz REAL DEFAULT 1)')
        db.execute('CREATE TABLE seq(i INTEGER)');db.executemany('INSERT INTO seq VALUES (?)',[(i,) for i in range(100)])
        db.executemany('INSERT INTO p VALUES(?,?,?,?,?,?,?,?,?)',data)
        for name,fn in [('sin',math.sin),('cos',math.cos),('radians',math.radians)]:db.create_function(name,1,fn)
        allowed={sqlite3.SQLITE_SELECT,sqlite3.SQLITE_READ,sqlite3.SQLITE_INSERT,sqlite3.SQLITE_UPDATE,sqlite3.SQLITE_FUNCTION,sqlite3.SQLITE_RECURSIVE,sqlite3.SQLITE_TRANSACTION}
        db.set_authorizer(lambda op,*rest:sqlite3.SQLITE_OK if op in allowed and (op not in {sqlite3.SQLITE_INSERT,sqlite3.SQLITE_UPDATE} or rest[0]=='p') else sqlite3.SQLITE_DENY)
        db.executescript(src);data=[list(r) for r in db.execute('SELECT * FROM p ORDER BY rowid')];db.close()
    elif fmt=='G':
        g=json.loads(src)
        if case=='O':
            visiting=set();memo={}
            def use(k):
                if k in memo:return deepcopy(memo[k])
                chk(k not in visiting,'Цикл в графе');visiting.add(k);node=g['nodes'][k]
                if 'rows' in node: rows=[full(r) for r in node['rows']]
                elif 'array' in node:
                    orig=use(node['array']);rows=[]
                    chk(type(node['n'])==int and 1<=node['n']<=32,'Нужен n от 1 до 32')
                    for i in range(node['n']):
                        for row in orig:
                            r=row.copy();r[0]+='.'+str(i)
                            for ax,j in zip(('dx','dy','dz','dyaw','dsz'),(2,3,4,5,8)):r[j]+=i*node.get(ax,0)
                            rows.append(r)
                else:rows=[r for sub in node['join'] for r in use(sub)]
                visiting.remove(k);chk(len(rows)<=64,'Слишком много деталей');memo[k]=rows;return deepcopy(rows)
            data=use(g['out'])
        else:
            chk(g['from']=='@saved','Нужен узел @saved')
            for r in choose(**g['where']):
                for off,j in [('dx',2),('dy',3),('dyaw',5)]:r[j]+=g.get(off,0)
    chk(len(data)<=64 and len(set(r[0] for r in data))==len(data),'Нужны уникальные id')
    if not start:return dict(operations=[add(r) for r in data])
    chk([r[:2] for r in start]==[r[:2] for r in data],'Запрещено менять набор')
    ops=[]
    for old,r in zip(start,data):
        fields={}
        if old[2:5]!=r[2:5]:fields['at_cm']=r[2:5]
        if old[5]!=r[5]:fields['yaw_deg']=r[5]
        if old[6:]!=r[6:]:fields['scale']=r[6:]
        if fields:ops.append(dict(op='update',id=r[0],fields=fields))
    return dict(operations=ops)
def inspect(raw,receipt):
    obs=raw['objects'];ids=[v['id'] for v in receipt['instances']]
    groups={m:[(k,r) for k,r in zip(ids,obs) if r['objectId']==m] for m in (12088,16052,13001)}
    posts,benches,slabs=groups.values()
    chk(6<=len(posts)<=12 and 2<=len(benches)<=4 and len(slabs)<=2 and sum(map(len,groups.values()))==len(obs),'Нужны 6…12 стоек, 2…4 скамьи, 0…2 плиты')
    arrays={k:verts(r) for k,r in zip(ids,obs)};bounds={k:(v.min(axis=0),v.max(axis=0)) for k,v in arrays.items()}
    for k,(lo,hi) in bounds.items():chk(lo[0]>=38499.9 and hi[0]<=41500.1 and lo[1]>=49899.9 and hi[1]<=52100.1,'За участком: '+k)
    for k,r in posts+benches:
        chk(abs(bounds[k][0][2]-Z)<.1,'Нет контакта с землёй: '+k)
        s=scale(r);chk(max(abs(s[:2]-1))<.0001 and (.5999<=s[2]<=2.0001 if r['objectId']==12088 else abs(s[2]-1)<.0001),'Неверный масштаб: '+k)
    for (k,_),(j,_) in combinations(posts+benches,2):
        a,b=bounds[k];c,d=bounds[j];chk(bool(np.any((b<=c+.05)|(d<=a+.05))),'Перекрытие наземных габаритов: '+k+'/'+j)
    for group,n in [(posts,2),(benches,1)]:
        chk(sum(pos(r)[1]<51000 for _,r in group)>=n and sum(pos(r)[1]>51000 for _,r in group)>=n,'Нужны детали с обеих сторон')
    xy=np.array([pos(r)[:2] for _,r in posts]);span=np.ptp(xy,axis=0)
    chk(span[0]>=1399.99 and span[1]>=599.99,'Недостаточный размах стоек')
    h=sorted((float(bounds[k][1][2]-Z),k) for k,_ in posts)
    chk(h[-1][1]=='beacon' and h[-1][0]-h[-2][0]>=29.99,'beacon должен быть выше следующей стойки минимум на 30 см')
    unique=[h[0][0]]
    for v,_ in h:
        if v-unique[-1]>=9.99:unique.append(v)
    chk(len(unique)>=3,'Нужно не менее трёх различимых высот')
    turns=[r for k,r in benches if k=='turn'];chk(len(turns)==1,'Требуется скамья turn')
    for k,r in slabs:
        lo,hi=bounds[k]
        # Transform support centres into slab local XY to respect its pivot and rotation.
        p=pos(r);theta=math.radians(float(yaw(r)));s=scale(r)
        def touches(j,rp):
            dx,dy=pos(rp)[:2]-p[:2]
            x=(dx*math.cos(theta)+dy*math.sin(theta))/s[0];y=(-dx*math.sin(theta)+dy*math.cos(theta))/s[1]
            return abs(bounds[j][1][2]-lo[2])<=1.1 and -1<=x<=1001 and -1001<=y<=1
        chk(any(touches(j,rp) for j,rp in posts),'Плита без контакта с опорой: '+k)
    return dict(posts=len(posts),benches=len(benches),slabs=len(slabs),distinct_heights=len(unique),span_cm=span.tolist(),beacon_lead_cm=h[-1][0]-h[-2][0],turn_yaw=float(yaw(turns[0])))
def assert_edit(old,new,meta,meta2,case):
    chk(meta['instances']==meta2['instances'],'Порядок/идентичность изменились')
    exp=deepcopy(old); ids=[v['id'] for v in meta['instances']]
    for i,(k,r) in enumerate(zip(ids,exp['objects'])):
        if case=='L' and k=='turn':
            newr=new['objects'][i];diff=(yaw(newr)-yaw(r)-17+180)%360-180
            chk(abs(diff)<1e-4,'Угол turn не увеличен ровно на 17°')
            # yaw-only rotation, no roll/pitch (sign of quaternion immaterial).
            q=newr['spawnTransform']['rotation'];chk(max(abs(q[k]) for k in 'xy')<.00001,'Появился наклон')
            r['spawnTransform']['rotation']=newr['spawnTransform']['rotation']
        if case=='W' and r['objectId']==16052:r['spawnTransform']['translation']['x']+=70
    chk(exp==new,'Изменились лишние поля или пропущена правка')
def garden_check(case,fmt,d,text):
    engine=cy.Engine(DATA0,d);st=time.perf_counter();orig_pairs={}
    try:
        if case=='O':base='base.json';start=[];old=meta0=None
        else:
            prev={'L':'O','W':'L'}[case]
            for n in ('O',) if case=='L' else ('O','L'):orig_pairs[n]=pair(d,n)
            old,meta0,start=readmap(d,prev)
            base='base-'+case+'.json'
            engine.call('import',prev+'.pugc',base)
        changes=lower(fmt,text,start,case)
        # Common transport envelope: required constant namespace, like the square lab.
        # No coordinates, ids, transforms or author source are edited.
        for op in changes['operations']:
            if op.get('op') in ('add','array'):
                op.setdefault('fields',{}).setdefault('assembly','garden')
        checks=[dict(id='aisle',type='clear_volume',min_cm=[38500,50890,Z],max_cm=[41500,51110,Z+220])]
        req=dict(schema=1,base_sha256=file_sha(d/base),checks=checks,**changes)
        dump(d/'request.json',req);dump(d/'checks.json',dict(schema=1,checks=checks))
        args=['compose',base,'request.json','--meshes','kit.zip']
        p=engine.call(*args);key=p['pugc_sha256'];n=case
        pub=engine.call(*args,'--out',n+'.pugc','--expect-pugc-sha256',key)
        ver=engine.call('verify',n+'.pugc','checks.json','--meshes','kit.zip')
        raw,meta,rows=readmap(d,n)
        chk(pub['publication']=='published' and ver['valid'] and key==pub['pugc_sha256']==ver['pugc_sha256']==file_sha(d/(n+'.pugc')),'Не совпала квитанция')
        chk({k:v for k,v in raw.items() if k!='objects'}==read(DATA/'empty.json')['game'],'Изменены игровые данные')
        shape=inspect(raw,meta)
        if case=='O':chk(abs((shape['turn_yaw']+45)%90-45)>=9.999,'Скамья turn должна быть косой')
        else:assert_edit(old,raw,meta0,meta,case)
        chk(all(pair(d,n)==vals for n,vals in orig_pairs.items()),'Исходная пара изменилась')
        result=dict(ok=True,evidence=dict(pair=pair(d,n),geometry=shape,preserved_pairs=orig_pairs,rows=rows,checks=ver['checks']))
    except (ValueError,TypeError,NameError,KeyError,AttributeError,IndexError,ArithmeticError,SyntaxError,sqlite3.Error,RecursionError) as ex:
        result=dict(ok=False,error=str(ex).replace(str(d),'work').splitlines()[0][:240])
    return dict(**result,validation_sec=round(time.perf_counter()-st,5),cli=engine.events)
