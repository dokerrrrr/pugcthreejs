"""Audit remedy: common measured observation broker for both authoring arms on unfamiliar imports."""
# Two authors, opposite orders. Only data from real Toolkit operations enters compact observations.
from pathlib import Path
from copy import deepcopy
from math import atan2,degrees
from random import Random
import ast,hashlib,json,math,sys,time,zlib
import numpy as np
from gateway import ROOT,WORK,cy,DATA0
from garden import chk,lower,readmap
from fixtures import DATA,KIT,ASSETS,Z,post,read,dump,file_sha,cli
from oracle import verts,yaw,pos
from pugc_toolkit.game_space import native_records
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.pugc_codec import read_game,encode_raw
from pugc_toolkit.pick_index import _read_header,pick
from visual import render
from frames import CAMERAS
from collect import counts
BASE=WORK/'audit';OUT=Path(__file__).parent/'results/audit'
# Paired order: M on U then H on V, H on U then M on V. Distinct fixtures prevent record copying.
CASES={'1':('M','U',101),'2':('H','V',201),'3':('H','U',103),'4':('M','V',203),'5':('H','U',105),'6':('M','V',205),'7':('M','U',107),'8':('H','V',207)}
TARGETS={'U':(16087,[.2789,.914,.9190]),'V':(12072,[.170,.170,3.620])}
def compact(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def prep(d,key,seed):
    d.mkdir(parents=True,exist_ok=True);rng=Random(seed)
    cx,cyy=40000+rng.randrange(-280,281),51000+rng.randrange(-220,221)
    scene=[]
    for sign in [-1,1]:
        for i,x in enumerate([-960,-270,370,970]):
            scene.append(post(f'p{sign}.{i}',cx+x,cyy+sign*880,Z,12088,5*i))
    for i,(x,y) in enumerate([(-650,-350),(630,320),(-620,390),(640,-330)]):
        scene.append(post('bench'+str(i),cx+x,cyy+y,Z,16052,[-19,35,-31,22][i]+rng.choice([-2,0,2])))
    rng.shuffle(scene);target=next(i for i,o in enumerate(scene) if o['id']=='bench'+str(seed%4));peer=next(i for i,o in enumerate(scene) if o['objectId']==12088)
    data=read(DATA/'empty.json');raw=native_records(dict(data,instances=scene))
    for i,r in enumerate(raw['objects']):r['auditOpaque']={'label':f'u{seed*19+i}','flags':[None,True,4]}
    (d/'source.pugc').write_bytes(encode_raw(raw));cli('import',d/'source.pugc',d/'base0.json')
    orig=read(d/'base0.json');other=deepcopy(orig);other['instances'][peer]['spawnTransform']['translation']['x']+=13;dump(d/'base1.json',other)
    png=d/'source.png';m=render(d/'source.pugc',png,['--eye-cm',cx,cyy-1,6750,'--target-cm',cx,cyy,1250,'--ortho-height-cm',2550],size=(512,384))[1]
    with png.with_suffix('.pick').open('rb') as fh:
        h=_read_header(fh);ww,hh=h['resolution'];buf=np.frombuffer(zlib.decompress(fh.read()),dtype=np.uint8).reshape(hh,ww,3)
    ids=buf.astype('int32')@np.array([1,256,65536])-3
    yy,xx=np.where(ids==target);chk(len(xx)>0,'Целевой объект не виден')
    near=np.argmin((xx-np.mean(xx))**2+(yy-np.mean(yy))**2);pixel=[int(xx[near]),int(yy[near])]
    q=pick(png.with_suffix('.pick'),png,*pixel)['data'];assert q['source_ref']['record_index']==target
    dump(d/'fixture.json',dict(target=target,peer=peer,site=[cx-1350,cyy-1000,cx+1350,cyy+1000],pixel=pixel,source=file_sha(d/'source.pugc'),frame=m['frame_sha256'],base0=file_sha(d/'base0.json'),base1=file_sha(d/'base1.json'),role=CASES[key][1]))
def brief(k,d):
    mode,role,seed=CASES[k];ff=read(d/'fixture.json');dim=TARGETS[role][1];pixel=ff['pixel']
    base=f"""Задача с чужой картой без файла-квитанции. Заказчик указал пиксель {pixel} на нативном кадре source.png (512×384); это не номер объекта. Поверни ТОЛЬКО указанную скамью на +23° по yaw. Добавь два одинаковых нативных реквизита nearL и nearR на X выбранной скамьи −330 и +330 см, её Y, yaw=0, scale=1. Требуемые родные габариты XYZ: {dim} м, допуск 0.01 м по каждой оси без поворота. Их НИЗ должен быть на реальной земле, учитывай нецентральный pivot. Сохрани чужую разметку и все прочие поля. Не придумывай objectId, высоту или ID экземпляра.
Инструмент: query принимает JSON через stdin. Доступно {{"op":"pick","pixel":[x,y]}} (нативный кадр), {{"op":"inspect"}} (привязка текущего pick к импортированной карте), {{"op":"area"}} (участок), {{"op":"shape","m":[x,y,z]}} (поиск во всём паке, собственные bounds в см), {{"op":"help"}} (необязательно). Команды одинаково доступны обоим способам. submit принимает исходник через stdin. Цикл: своя проверенная заявка → попытка выпуска. При revision_conflict проверь {{"op":"refresh"}} и явно выпусти только если прежняя цель всё ещё та же: {{"op":"release","revision":"полный SHA из refresh"}}. Никакого чтения ответов/эталонов или посторонней справки: запросы и ответы этого порта аудируются. Сначала получи реальные наблюдения, затем подай код. Все координаты в игре, см, Z вверх. Не открывай исходное изображение, если достаточно точного пикселя: считаем именно обработку переданной метки, а не зрительное распознавание."""
    if mode=='M':return base+'\nСильный текущий main: обычная программа Python для генерации нативного рецепта. emit({...}) добавляет одну нативную операцию compose. Можно писать свои функции, циклы, списки, арифметику. Для op add укажи постоянную assembly="audit"; op update адресуется по id и fields. Можно вместо программы подать сам JSON-массив операций.'
    return base+'\nТонкий проектируемый SDK над тем же compose: a(id,oid,x,y,z,yaw=0) создаёт; rotate(id,delta_degrees) читает текущий угол и прибавляет. Доступны Python-циклы, списки, функции и арифметика. Общая assembly="audit".'
def log(d,kind,request,response,extra=None):
    entry=dict(kind=kind,input=request,output=response,**(extra or {}))
    with (d/'ledger.jsonl').open('a') as f:f.write(compact(entry)+'\n')
    print(response)
def cli0(d,*args):
    # Manual wrapper for native rejects, persisted compact response only. Abs paths never published.
    import subprocess
    s=time.perf_counter();proc=subprocess.run(['pugc','--json',*map(str,args)],cwd=d,text=True,capture_output=True)
    j=json.loads(proc.stdout)
    return j,dict(seconds=round(time.perf_counter()-s,5),code=proc.returncode,stdout_utf8=len(proc.stdout.encode()),command=args[0])
def operations(mode,src,pr):
    occ=[r for r in pr['instances']];ops=[]
    def rot(k,dy):
        r=next(r for r in occ if r['id']==k)
        ops.append({'op':'update','id':k,'fields':{'yaw_deg':float(yaw(r))+dy}})
    def add(k,oid,x,y,z,yaw=0):ops.append({'op':'add','id':k,'fields':{'objectId':oid,'at_cm':[x,y,z],'yaw_deg':yaw,'assembly':'audit'}})
    if src.strip().startswith('[') and mode=='M':return json.loads(src)
    tree=ast.parse(src)
    for n in ast.walk(tree):
        chk(not isinstance(n,(ast.Import,ast.ImportFrom,ast.Attribute,ast.While,ast.Try,ast.With,ast.ClassDef,ast.Lambda,ast.Global,ast.Nonlocal)),'Неподдерживаемая конструкция в исследовательской обвязке')
        if isinstance(n,ast.Name):chk(not n.id.startswith('_'),'Неизвестное имя')
    env={'__builtins__':{},'range':range,'zip':zip,'enumerate':enumerate,'len':len,'round':round,'str':str,'min':min,'max':max,'abs':abs}
    env.update({'emit':ops.append} if mode=='M' else {'a':add,'rotate':rot})
    exec(compile(tree,'<author>','exec'),env,env);return ops
def verify_artifact(d,fixture,role,base,src,mode,output):
    p=read(d/base);ops=operations(mode,src,p)
    ix=fixture['target'];orig=read_game(d/'source.pugc')
    if base=='base1.json':orig['objects'][fixture['peer']]['spawnTransform']['translation']['x']+=13
    target=orig['objects'][ix];px,py,pz=pos(target)
    oid=TARGETS[role][0];with_mesh=KIT
    with MeshLibrary(KIT) as lib:low=float(lib.geometry(oid).vertices[:,2].min()*100)
    expectedz=Z-low;expected_yaw=float(yaw(target))+23
    checks=[dict(type='position',id='new'+suffix,instance=name,expected_cm=[px+shift,py,expectedz],tolerance_cm=.15) for suffix,name,shift in [('L','nearL',-330),('R','nearR',330)]]
    q=dict(schema=1,base_sha256=file_sha(d/base),operations=ops,checks=checks);dump(d/'candidate.json',q);dump(d/'checks.json',dict(schema=1,checks=checks))
    native=['compose',base,'candidate.json','--meshes',str(KIT)]
    j1,t1=cli0(d,*native)
    if j1['exit_code']!=0:raise ValueError(j1['diagnostics'][0]['code']+': '+j1['diagnostics'][0]['message'])
    sha=j1['data']['pugc_sha256'];j2,t2=cli0(d,*native,'--expect-pugc-sha256',sha,'--out',output+'.pugc')
    chk(j2.get('exit_code')==0,'Отклонён второй этап публикации');j3,t3=cli0(d,'verify',output+'.pugc','checks.json','--meshes',str(KIT));chk(j3['data']['valid'],'native verify failed')
    raw,meta,rows=readmap(d,output);chk(j3['data']['pugc_sha256']==sha==meta['pugc_sha256'],'Hash mismatch')
    chk({k:v for k,v in raw.items() if k!='objects'}=={k:v for k,v in orig.items() if k!='objects'},'Изменились настройки')
    chk(len(raw['objects'])==len(orig['objects'])+2,'Нужны ровно два новых объекта')
    exp=deepcopy(orig['objects']);act=raw['objects'][:len(exp)];newt=act[ix];chk(abs((yaw(newt)-expected_yaw+180)%360-180)<1e-4,'Иной угол отмеченной скамьи')
    chk(abs(newt['spawnTransform']['rotation']['x'])+abs(newt['spawnTransform']['rotation']['y'])<.0001,'Изменён наклон')
    exp[ix]['spawnTransform']['rotation']=newt['spawnTransform']['rotation']
    chk(exp==act,'Лишние изменения исходных записей или исчезли opaque-поля')
    for r in raw['objects'][-2:]:
        chk(r['objectId']==oid and abs(verts(r)[:,2].min()-Z)<.15 and abs(yaw(r))<.001 and np.max(abs(np.asarray(list(r['spawnTransform']['scale3D'].values()))-1))<.0001,'Меш/угол/масштаб/фактическая опора неверны')
    return sha,q,[t1,t2,t3]
def observe(d,o,ff):
    cmd=o['op'];role=ff['role'];extra=[]
    if cmd=='pick':
        j,t=cli0(d,'pick','source.pick','--frame','source.png','--pixel',*o['pixel']);extra.append(t);v=j['data'];chk(v['kind']=='placement','Пиксель не попал в объект')
        dump(d/'hit.json',v['source_ref']);return {a:v[a] for a in ['kind','source_ref','object_id','coverage']},extra
    if cmd in ('inspect','refresh'):
        if cmd=='refresh':chk((d/'conflict.json').exists(),'Конфликта ещё не было')
        base='base1.json' if cmd=='refresh' else 'base0.json'
        j,t=cli0(d,'inspect',base,'--source-ref','hit.json');extra.append(t);p=j['data']['placements'][0]
        return dict(id=p['id'],oid=p['objectId'],xyz=list(map(float,pos(p))),yaw=round(float(yaw(p)),6),revision=j['data']['project_sha256'],source_ref=p['source_ref']),extra
    if cmd=='area':
        j,t=cli0(d,'area',*ff['site']);extra.append(t);v=j['data'];return {k:v[k] for k in ('coverage','min_z_cm','max_z_cm')},extra
    if cmd=='shape':
        j,t=cli0(d,'search','--shape',*o['m'],'--limit',4,'--meshes',str(ASSETS/'ugc_meshes_all.zip'));extra.append(t)
        rows=[]
        with MeshLibrary(ASSETS/'ugc_meshes_all.zip') as ml:
            for e in j['data']['results']:
                oid=e['objectId'];m=ml.load(oid,1)[0]
                rows.append(dict(oid=oid,name=e['name'],xyz_m=[round(float(x),4) for x in m['dimensions']],bounds_cm=[[round(float(x)*100,4) for x in m[z]] for z in ('bounds_min','bounds_max')]))
        return dict(candidates=rows),extra
    if cmd=='help':return {'main':'emit({"op":"update","id":id,"fields":{"yaw_deg":ABS}}); emit({"op":"add","id":name,"fields":{"objectId":oid,"at_cm":[x,y,z],"assembly":"audit"}})','sdk':'rotate(id,DELTA); a(name,oid,x,y,z)'},extra
    raise ValueError('Неизвестная команда')
def main():
    act,*opt=sys.argv[1:]
    if act=='prepare':
        for k,(_,_,seed) in CASES.items():
            if not (BASE/k/'fixture.json').exists():prep(BASE/k,k,seed)
        return
    key=opt[0];mode,role,seed=CASES[key];d=BASE/key;fixture=read(d/'fixture.json')
    if act=='card':return log(d,'card','card '+key,brief(key,d))
    raw=sys.stdin.read();native=[]
    try:
        if act=='query':
            o=json.loads(raw)
            if o['op']=='release':
                chk((d/'conflict.json').exists() and (d/'draft.src').exists(),'Нет проверенного черновика/конфликта')
                chk(o.get('revision')==file_sha(d/'base1.json'),'Укажи полный новый SHA')
                sha,_,native=verify_artifact(d,fixture,role,'base1.json',(d/'draft.src').read_text(),mode,'final')
                out=dict(ok=True,publication='published',sha=sha,source_unchanged=file_sha(d/'source.pugc')==fixture['source'],opaque=len(read_game(d/'source.pugc')['objects']),other_edit_preserved=True)
                dump(d/'accepted.json',out)
            else:out,native=observe(d,o,fixture)
        elif act=='submit':
            logdata=[json.loads(l) for l in (d/'ledger.jsonl').read_text().splitlines()]
            calls={json.loads(r['input'])['op'] for r in logdata if r['kind']=='query'}
            chk({'area','pick','inspect','shape'}<=calls,'Сначала измерь участок, геометрию и реальную отмеченную запись')
            chk(sum(r['kind']=='submit' for r in logdata)<2,'Попытки исчерпаны')
            sha,q,native=verify_artifact(d,fixture,role,'base0.json',raw,mode,'preview')
            (d/'draft.src').write_text(raw)
            bad,t=cli0(d,'compose','base1.json','candidate.json','--meshes',str(KIT),'--out','stale.pugc')
            chk(bad['exit_code']!=0 and bad['diagnostics'][0]['code']=='revision_conflict' and not (d/'stale.pugc').exists(),'Не остановлена просроченная заявка');native.append(t)
            out=dict(ok=False,stage='release',code='revision_conflict',preview=sha,message='Пара проверена, но до публикации изменена другая запись. Обнови цель по source_ref и явно согласуй новую ревизию.');dump(d/'conflict.json',out)
        else:raise ValueError(act)
    except (ValueError,KeyError,TypeError,IndexError,NameError,FileNotFoundError,StopIteration,SyntaxError) as e:out=dict(ok=False,error=str(e).replace(str(d),'work')[:400])
    log(d,act,raw,compact(out),dict(native=native))
if __name__=='__main__':main()
