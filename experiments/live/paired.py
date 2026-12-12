"""Follow-up registered after seeing the small model. Compare names/sets against positional data."""
from __future__ import annotations
import argparse
import ast
import hashlib
from itertools import product
import json
from pathlib import Path
from random import Random
import re
from tempfile import TemporaryDirectory
from time import perf_counter

from check import add,update,prepare,verify,expr,parse
from report import aggregate
from run import chat
from spec import MODELS,SETTINGS

ROOT=Path(__file__).resolve().parents[2]
STAGE=ROOT/'work'/'paired'
RESULTS=ROOT/'experiments'/'results'/'paired'
SEEDS=[211,557,791]
RULES=("Верни только команды без пояснений. Координаты XYZ в см, Z вверх. Всюду Z=1058.59375. "
       "Стойка 12088, скамья 16052. Поворот yaw в градусах, по умолчанию 0. "
       "Масштаб по умолчанию 1 по всем осям. Не меняй лишние объекты. ")
PYTHON=("Пиши Python. Есть константа Z, арифметика и цикл for i in range(N). "
        "Без импорта и других функций. ")
CARDS={
    'B':('JSON-массив операций compose. У новых записей уникальные строковые id. Примеры добавления, '
         'переноса на абсолютные координаты и ряда. В fields можно добавить "scale":[1,1,2].\n'
         '[{"op":"add","id":"s","fields":{"objectId":16052,"at_cm":[500,400,1058.59375],"yaw_deg":90}},'
         '{"op":"update","id":"k","fields":{"at_cm":[200,300,1058.59375]}},'
         '{"op":"array","id":"p","fields":{"objectId":12088,"at_cm":[100,100,1058.59375]},'
         '"axes":[{"count":3,"step_cm":[100,0,0]}]}]'),
    'P':PYTHON+('a(id,oid,x,y,z,yaw=0,sx=1,sy=1,sz=1) добавляет, u(id,x,y,z) переносит на абсолютные координаты. '
        'У новых объектов уникальные строковые id. Аргументы по порядку. Примеры\n'
        "a('s',16052,500,400,Z,90)\nu('k',200,300,Z)\nfor i in range(3):\n    a(f'p{i}',12088,100+i*100,100,Z)"),
    'H':PYTHON+('bench(x,y,r=0,z=Z) добавляет скамью, post(x,y,h=1,z=Z,r=0,w=1) стойку. '
        'h вертикальный масштаб, r поворот. select(id=) или select(oid=) выбирает из исходных. '
        ".one() требует одну запись, .edge('y') выбирает максимальный y. .move(dx=,dy=) сдвигает относительно. "
        "Примеры\nbench(500,400,90)\nselect(id='k').one().move(dx=100)\nfor i in range(3):\n    post(100+i*100,100)")
}
TASKS=[
    "Поставь одну скамью в (40120,50600,Z) с поворотом 45 градусов.",
    "Добавь вдоль +Y пять стоек от (39600,50300,Z) с шагом 210. Вертикальный масштаб по порядку 1, 1.25, 1.5, 1.75, 2.",
    "Поставь по одной стойке в четырёх углах прямоугольника с центром (39500,50800,Z). Длина по X 800 и ширина по Y 600.",
    "Скамья e=(40500,50100,Z), стойка d=(40500,50700,Z). Сдвинь e по Y на +180. Стойку не меняй.",
    "Есть скамьи a=(39800,51400,Z), b=(40600,51400,Z) и стойка z=(40200,50400,Z). Смести только скамьи по X на −85.",
    "Стойки a=(39000,50000,Z), b=(39800,51200,Z), c=(39000,51200,Z), скамья f=(40200,51800,Z). Сдвинь только верхний по +Y ряд стоек на +105 по Y."
]
RETRY="Проверка отклонила ответ. {}. Верни целиком исправленные команды того же формата."
Z=1058.59375


def cases(t):
    def row(k,x,y,m=12088,yaw=0,h=1):
        return k,m,x,y,Z,yaw,1,1,h
    if t==0:return [],[row('s',40120,50600,16052,45)]
    if t==1:return [],[row(str(i),39600,50300+i*210,h=1+.25*i) for i in range(5)]
    if t==2:return [],[row(f'{x}{y}',x,y) for x,y in product([39100,39900],[50500,51100])]
    if t==3:
        def two(d):return [row('e',40500,50100+d,16052),row('d',40500,50700)]
        return two(0),two(180)
    if t==4:
        def shift(d):return [row('a',39800+d,51400,16052),row('b',40600+d,51400,16052),row('z',40200,50400)]
        return shift(0),shift(-85)
    def edge(d):return [row('a',39000,50000),row('b',39800,51200+d),row('c',39000,51200+d),row('f',40200,51800,16052)]
    return edge(0),edge(105)


def select(node,start,env):
    if type(node)!=ast.Call:raise ValueError('Expected select()')
    if isinstance(node.func,ast.Name) and node.func.id=='select':
        if node.args or len(node.keywords)!=1:raise ValueError('Use select(id=...) or select(oid=...)')
        term=node.keywords[0]
        axis={'id':0,'oid':1}[term.arg]
        got=[r for r in start if r[axis]==expr(term.value,env)]
        if not got:raise ValueError('No matches')
        return got
    if not isinstance(node.func,ast.Attribute) or node.keywords:
        raise ValueError('Expected one() or edge(axis)')
    rs=select(node.func.value,start,env)
    if node.func.attr=='one' and not node.args and len(rs)==1:return rs
    if node.func.attr=='edge' and len(node.args)==1:
        idx={'x':2,'y':3,'z':4}[expr(node.args[0],env)]
        return [r for r in rs if r[idx]==max(q[idx] for q in rs)]
    raise ValueError('Invalid selection')


def compile_safe(fmt,stmts,start,env,out,depth=0):
    if depth>2:raise ValueError('Loop nesting >2')
    for st in stmts:
        if len(out)>=32:raise ValueError('Limit 32')
        if isinstance(st,ast.For) and not st.orelse and isinstance(st.target,ast.Name):
            c=st.iter
            if isinstance(c,ast.Call) and isinstance(c.func,ast.Name) and c.func.id=='range' and not c.keywords:
                it=range(*(expr(a,env) for a in c.args))
                if len(it)>16:raise ValueError('Range >16')
                for i in it:compile_safe(fmt,st.body,start,{**env,st.target.id:i},out,depth+1)
                continue
        if not isinstance(st,ast.Expr) or not isinstance(st.value,ast.Call):
            raise ValueError('Only calls and for/range')
        c=st.value
        values=[expr(a,env) for a in c.args]
        kwargs={k.arg:expr(k.value,env) for k in c.keywords}
        if len(kwargs)!=len(c.keywords):raise ValueError('Repeated key')
        if fmt=='P' and isinstance(c.func,ast.Name) and c.func.id in ('a','u') and not kwargs:
            out.append((add if c.func.id=='a' else update)(*values))
        elif fmt=='H' and isinstance(c.func,ast.Name) and c.func.id in ('bench','post'):
            def bench(x,y,r=0,z=Z):return add(f'item{len(out)}',16052,x,y,z,r)
            def post(x,y,h=1,z=Z,r=0,w=1):return add(f'item{len(out)}',12088,x,y,z,r,w,w,h)
            out.append((bench if c.func.id=='bench' else post)(*values,**kwargs))
        elif fmt=='H' and isinstance(c.func,ast.Attribute) and c.func.attr=='move' and not values:
            if not kwargs or set(kwargs)-{'dx','dy','dz'}:raise ValueError('Use dx, dy, dz')
            for k,m,x,y,z,*rest in select(c.func.value,start,env):
                out.append(update(k,x+kwargs.get('dx',0),y+kwargs.get('dy',0),z+kwargs.get('dz',0)))
        else:
            raise ValueError('Unsupported call')


def parser(fmt,s,start):
    if fmt=='B':return parse('B',s,start)
    fence=re.fullmatch(r'`{3}[^\n]*\n(.*?)\n?`{3}',s.strip(),re.S)
    if fence:s=fence.group(1)
    ops=[]
    compile_safe(fmt,ast.parse(s).body,start,{'Z':Z},ops)
    if not ops:raise ValueError('No operations')
    if len(ops)>32:raise ValueError('Expected 1..32')
    for op in ops:
        f=op['fields']
        if f.get('objectId',12088) not in (12088,16052):raise ValueError('Unexpected objectId')
        if op['op']=='add':f['assembly']='test'
    return ops


def score(k,s,t,path):
    return verify(k,s,t,path,cases,parser)


def run(name):
    from llama_cpp import Llama
    file=ROOT/'work'/'models'/(name+'.gguf')
    with file.open('rb') as f:
        assert hashlib.file_digest(f,'sha256').hexdigest()==MODELS[name][3]
    path=STAGE/name
    prepare(path,cases)
    dest=STAGE/(name+'.jsonl')
    done=set()
    if dest.exists():
        for s in dest.read_text().splitlines():
            r=json.loads(s)
            done.add((r['task'],r['interface'],r['seed']))
    model=Llama(model_path=str(file),n_ctx=2048,n_threads=2,n_threads_batch=2,n_batch=256,verbose=False)
    plan=list(product(range(len(TASKS)),CARDS,SEEDS))
    Random(122612).shuffle(plan)
    for i,(t,k,seed) in enumerate(plan):
        if (t,k,seed) in done:continue
        turns=[('system',RULES+CARDS[k]),('user',TASKS[t])]
        attempts=[]
        for j in range(2):
            model.reset()
            prompt=chat(turns)
            start=perf_counter()
            answer=model.create_completion(prompt,seed=seed+1000*j,
                stop=['<|im_end|>','<|endoftext|>'],**SETTINGS)
            elapsed=perf_counter()-start
            response=answer['choices'][0]['text']
            verdict=score(k,response,t,path)
            attempts.append(dict(text=response,seconds=round(elapsed,3),**answer['usage'],
                                 finish=answer['choices'][0]['finish_reason'],**verdict))
            if verdict['ok']:break
            turns.extend([('assistant',response),('user',RETRY.format(verdict['error']))])
        with dest.open('a') as out:
            print(json.dumps(dict(model=name,task=t,interface=k,seed=seed,attempts=attempts),ensure_ascii=False,
                             separators=(',',':')),file=out)
        print(name,i+1,k,t,seed,verdict['ok'],len(attempts),round(elapsed,1),flush=True)


def controls(path):
    prepare(path,cases)
    h=['bench(40120,50600,45)','for i in range(5):post(39600,50300+i*210,h=1+.25*i)',
       'for i in range(4):post(39100+800*(i%2),50500+600*(i//2))',
       "select(id='e').one().move(dy=180)","select(oid=16052).move(dx=-85)",
       "select(oid=12088).edge('y').move(dy=105)"]
    for i in range(6):
        start,target=cases(i)
        cmds=[]
        py=[]
        for j,(k,m,x,y,z,yaw,sx,sy,sz) in enumerate(target):
            if not start:
                cmds.append(add('p'+str(j),m,x,y,z,yaw,sx,sy,sz))
                py.append('a'+repr(('p'+str(j),m,x,y,z,yaw,sx,sy,sz)))
            elif start[j]!=target[j]:
                cmds.append(update(k,x,y,z))
                py.append('u'+repr((k,x,y,z)))
        for k,s in [('B',json.dumps(cmds)),('P','\n'.join(py)),('H',h[i])]:
            result=score(k,s,i,path)
            assert result['ok'],(i,k,result)
            assert not score(k,'other()',i,path)['ok']
    print('Controls 18/18 positive, 18/18 negative')


def report(src,out):
    totals={}
    with TemporaryDirectory() as tmp:
        path=Path(tmp)
        controls(path)
        for name in MODELS:
            records=[json.loads(s) for s in (src/(name+'.jsonl')).read_text().splitlines()]
            assert sorted((r['task'],r['interface'],r['seed']) for r in records)==sorted(product(range(6),CARDS,SEEDS))
            for r in records:
                assert r['model']==name and len(r['attempts'])==(1 if r['attempts'][0]['ok'] else 2)
                for a in r['attempts']:
                    again=score(r['interface'],a['text'],r['task'],path)
                    assert all(a.get(k)==v for k,v in again.items()),(r,again)
            totals[name]={k:aggregate([r for r in records if r['interface']==k]) for k in CARDS}
            for k,v in totals[name].items():print(name,k,v['first'],v['passed'],v['per_success'])
    out.mkdir(parents=True,exist_ok=True)
    (out/'summary.json').write_text(json.dumps(totals,indent=2,ensure_ascii=False)+'\n')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('cmd',choices=['controls','report',*MODELS])
    p.add_argument('--src',type=Path,default=RESULTS)
    p.add_argument('--out',type=Path,default=STAGE/'metrics')
    args=p.parse_args()
    if args.cmd=='controls':
        with TemporaryDirectory() as tmp:controls(Path(tmp))
    elif args.cmd=='report':report(args.src,args.out)
    else:run(args.cmd)
