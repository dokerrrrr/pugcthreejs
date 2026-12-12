"""Post-hoc paired choice study. Inputs are limited data. Never run generated source."""
from __future__ import annotations

import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from random import Random
import re
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter

import cycle as c

STORE = c.SRC/'results/choice'
STAGE = c.ROOT/'work/choice'
FORMS = ('P+', 'H+', 'XY', 'K')
SEEDS = (3163, 4787)
PHASES = dict(design=10000,edit=20000,reference=30000)
NAMES = ('l','r','seat')
OIDS = (12088,12088,16052)
POINTS = dict(enumerate(c.COORDS,1))
NUMBERS = {v:k for k,v in POINTS.items()}
FINAL = 'Проверены обе старые версии, одна скамья перемещена в запрошенную клетку. Проход свободен.'
LABELS = dict(design='Варианты',edit='Собственная правка',reference='Заданная пара')


def schedule():
    groups = list(product((0,1),SEEDS))
    rng = Random(61727)
    rng.shuffle(groups)
    for t,seed in groups:
        forms = list(FORMS)
        rng.shuffle(forms)
        for form in forms:
            yield t,seed,form


def sides(t):
    return [[i for i,p in POINTS.items() if c.allowed(t,p) and
             int(p[t]>(40000,51000)[t])==j] for j in (0,1)]


def placements(ids):
    return [[k,m,*POINTS[num],c.Z] for k,m,num in zip(NAMES,OIDS,ids,strict=True)]


def numbers(t,state):
    posts=sorted((r[2],r[3]) for r in state if r[1]==12088)
    posts.sort(key=lambda p:p[t])
    [seat]=[(r[2],r[3]) for r in state if r[1]==16052]
    return tuple(NUMBERS[p] for p in posts+[seat])


def table(t):
    a,b=sides(t)
    return ('Сетка по номерам, пропуски заняты проходом. Стойка 12088, скамья 16052. '
            'Z=1058.59375. Разрешённые клетки в формате номер:X,Y.\n'+
            '\n'.join(' '.join(f'{i}:{x},{y}' for i,(x,y) in POINTS.items()
                               if c.allowed(t,(x,y)) and y==row)
                      for row in sorted({p[1] for p in POINTS.values()}))+
            '\nПервая стойка из '+c.compact(a)+', вторая из '+c.compact(b)+
            '. Скамья из любой незанятой разрешённой клетки.\n')

def challenge(t,fmt,phase,engine,plans):
    create=phase=='design'
    if fmt in ('P+','H+'):
        fmt_help=c.CARDS[fmt[0]][0 if create else 1]
        if create:
            fmt_help+='\nОтдели A от B отдельной строкой ---'
    elif fmt=='K':
        fmt_help=('План — строка из трёх целых номеров через пробел в порядке первая стойка, '
                  'вторая стойка, скамья. Ровно две строки.' if create else
                  'Верни только одно целое число — номер целевой клетки скамьи.')
    else:
        fmt_help=('План — строка из шести целых координат через пробел в порядке '
                  'X Y первой стойки, X Y второй стойки, X Y скамьи. Ровно две строки.' if create else
                  'Верни только два целых числа X Y целевой клетки скамьи через пробел.')
    system=c.RULES+table(t)+fmt_help
    if create:
        user=('Создай два разных плана сквера. Сначала A, затем B. Не печатай заголовки. '
              'В каждом ровно две стойки и одна скамья в трёх разных клетках. '
              'В B каждая из двух стоек и скамья должны сменить место по сравнению с A. '
              'Локальные имена допустимо использовать повторно в другом плане. '+c.PASSAGES[t])
    else:
        state,target=engine.memory(t,plans)
        data=[[k,m,NUMBERS[x,y],x,y] for k,m,x,y,z in state]
        user=('Новая сессия. Выбран B. Записи [id,objectId,номер,X,Y].\n'+c.compact(data)+
              f'\nПеренеси только скамью в клетку {NUMBERS[target]} с X={target[0]} Y={target[1]}. '
              'Остальные записи и A сохрани.')
    return system,user


def parse(t,fmt,text,start):
    if fmt in ('P+','H+'):
        return c.ops(fmt[0],text,start)
    assert fmt in ('XY','K')
    n=(1 if start else 3)*(1 if fmt=='K' else 2)
    raw=c.strip(text)
    c.need(re.fullmatch('[0-9]{1,5}'+r'(?:[ \t]+[0-9]{1,5})'*(n-1),raw),
           f'Нужны {n} целых чисел в одной строке')
    values=list(map(int,raw.split()))
    if fmt=='K':
        c.need(all(v in POINTS for v in values),'Нет такого номера')
        ids=values
    else:
        pts=list(zip(values[::2],values[1::2],strict=True))
        c.need(all(xy in NUMBERS for xy in pts),'Пара XY вне сетки')
        ids=[NUMBERS[xy] for xy in pts]
    c.need(all(c.allowed(t,POINTS[i]) for i in ids),'Нельзя занять проход')
    if start:
        k=next(row[0] for row in start if row[1]==16052)
        operations=[c.update(k,*POINTS[ids[0]],c.Z)]
    else:
        left,right=sides(t)
        c.need(ids[0] in left and ids[1] in right,'Первая и вторая стойки нужны на своих сторонах')
        operations=[c.add(*r) for r in placements(ids)]
    return c.ops('B',c.compact(operations),start)


def encode(fmt,ids):
    if fmt in ('P+','H+'):
        return c.solution(fmt[0],placements(ids))
    if fmt=='K':
        return ' '.join(map(str,ids))
    return ' '.join(str(v) for k in ids for v in POINTS[k])


def join(fmt,a,b):
    return encode(fmt,a)+('\n---\n' if fmt in ('P+','H+') else '\n')+encode(fmt,b)


def move(fmt,state,target):
    if fmt in ('P+','H+'):
        return c.revision(fmt[0],state,target)
    if fmt=='K':
        return str(NUMBERS[tuple(target)])
    return ' '.join(map(str,target))


def example(t):
    return ((2,25,17),(1,24,6)) if t==0 else ((1,25,17),(2,24,6))


def accepted(engine,t,fmt,text):
    raw=c.strip(text)
    if fmt in ('P+','H+'):
        parts=re.split(r'(?m)^[ \t]*---[ \t]*$',raw)
        c.need(len(parts)==2,'Раздели два плана отдельной строкой ---')
    else:
        parts=raw.splitlines()
        c.need(len(parts)==2,'Нужны ровно две строки по одной на каждый план')
    evidence={}
    for label,body in zip('AB',parts,strict=True):
        try:
            evidence[label]=engine.save(t,label,parse(t,fmt,body,[]))
        except c.Bad as e:
            raise c.Bad('Вариант '+label+'. '+str(e)) from e
    a,b=(numbers(t,evidence[name]['rows']) for name in 'AB')
    c.need(all(x!=y for x,y in zip(a,b,strict=True)),'Обе стойки и скамья должны сменить места')
    return evidence


def evaluate(phase,engine,t,fmt,text,plans=None):
    engine.events=[]
    start=perf_counter()
    try:
        if phase=='design':
            value=accepted(engine,t,fmt,text)
        else:
            before,_=engine.memory(t,plans)
            changes=parse(t,fmt,text,before)
            value=engine.edit(t,'B',c.compact(changes),plans)
        record=dict(ok=True,evidence=value)
    except (ValueError,KeyError,TypeError,ArithmeticError,SyntaxError,IndexError,RecursionError) as e:
        record=dict(ok=False,error=str(e).replace(str(engine.folder),'work').splitlines()[0][:240])
    record.update(validation_sec=round(perf_counter()-start,5),cli=engine.events.copy())
    return record


def coverage(data):
    report=[]
    for t in (0,1):
        left,right=sides(t)
        valid=left+right
        universe=set()
        for a,b,k in product(left,right,valid):
            if k in (a,b):
                continue
            ids=(a,b,k)
            assert ids not in universe
            universe.add(ids)
            state=placements(ids)
            c.inspect(t,state,data)
            # Check clear volume separately by full-mesh bounds for the three roles.
            box=c.area(t)
            for key,m,x,y,z in state:
                lo,hi=data['bounds_cm'][str(m)]
                assert ([x,y][t]+hi[t]<=box['min_cm'][t] or [x,y][t]+lo[t]>=box['max_cm'][t])
            for fmt in FORMS:
                ops=parse(t,fmt,encode(fmt,ids),[])
                expected=sorted(r[1:] for r in state)
                assert sorted([op['fields']['objectId'],*op['fields']['at_cm']] for op in ops)==expected
        assert len(universe)==1800
        # Enumerate independently of the analytic combinatorial formula.
        totals=Counter(sum(l!=a and r!=b and s!=k for l,r,s in universe)
                       for a,b,k in universe)
        assert totals=={1386:1800}
        ordered=sum(v*n for v,n in totals.items())
        assert ordered==2494800
        report.append(dict(task=t,available=sorted(valid),plans=len(universe),paired=ordered,
                           ids_sha=c.digest(sorted(universe)),checked=list(FORMS)))
    return report


def copy_pairs(source,target):
    target.mkdir(exist_ok=True,parents=True)
    for name in 'AB':
        for ext in ('.pugc','.pugc.json'):
            path=target/(name+ext)
            assert not path.exists()
            shutil.copyfile(source/(name+ext),path)


def controls(data,destination):
    destination.mkdir(parents=True,exist_ok=True)
    assert not (destination/'controls.jsonl').exists()
    assert not (destination/'coverage.json').exists()
    c.dump(destination/'coverage.json',coverage(data))
    print('Coverage passed',flush=True)
    with TemporaryDirectory(dir=STAGE) as tmp, (destination/'controls.jsonl').open('x') as log:
        for t,fmt in product((0,1),FORMS):
            engine=c.Engine(data,Path(tmp)/f'{t}-{fmt}')
            a,b=example(t)
            def check(label,want,phase,answer,plans=None):
                r=evaluate(phase,engine,t,fmt,answer,plans)
                print(c.compact(dict(task=t,interface=fmt,label=label,text=answer,**r)),file=log,flush=True)
                assert r['ok']==want,(label,t,fmt,r.get('error'))
                return r.get('evidence')
            check('unsupported',False,'design','???\n???')
            check('same_post',False,'design',join(fmt,a,(a[0],b[1],b[2])))
            check('same_bench',False,'design',join(fmt,a,(b[0],b[1],a[2])))
            check('passage',False,'design',join(fmt,a,(b[0],b[1],13)))
            check('overlap',False,'design',join(fmt,a,(b[0],b[1],b[0])))
            plans=check('plans',True,'design',join(fmt,a,b))
            if fmt=='P+':
                copy_pairs(engine.folder,destination/'reference'/str(t))
            state,target=engine.memory(t,plans)
            assert numbers(t,state)==b
            check('occupied',False,'edit',move(fmt,state,POINTS[b[0]]),plans)
            answer=move(fmt,state,target)
            check('edit',True,'edit',answer,plans)
            tampered={name:dict(pair=list(plans[name]['pair'])) for name in 'AB'}
            tampered['B']['pair'][1]='0'*64
            check('receipt',False,'edit',answer,tampered)
            print('Checks passed',t,fmt,flush=True)


def bindings(results):
    rows=c.lines(results/'controls.jsonl')
    assert len(rows)==len({(r['task'],r['interface'],r['label']) for r in rows})==72
    assert all(r['ok']==(r['label'] in ('plans','edit')) for r in rows)
    assert sum(r['ok'] for r in rows)==16
    controls=c.read(results/'coverage.json')
    assert [r['task'] for r in controls]==[0,1]
    assert all(r['checked']==list(FORMS) and r['plans']==1800 and r['paired']==2494800
               for r in controls)
    bound={}
    for t in (0,1):
        spec=[r for r in rows if r['task']==t and r['interface']=='P+' and r['label']=='plans']
        assert len(spec)==1
        bound[t]={}
        for label,want in zip('AB',example(t),strict=True):
            sig=spec[0]['evidence'][label]['pair']
            state,_,_=c.reopen(results/'reference'/str(t),label,sig)
            assert state==placements(want)
            bound[t][label]=dict(pair=sig)
    return bound


def signature(results,data):
    checked={p:c.file_sha(Path(__file__).with_name(p)) for p in
             ('choice.py','cycle.py','paired.py','check.py','run.py','spec.py')}
    return c.digest(dict(source=checked,model=c.MODELS,params=[c.CONTEXT,c.SET],
                         fixtures=c.context(data),schedule=list(schedule()),reference=bindings(results)))


def go(name,source,generate=False,registered=STORE):
    c.config()
    data=c.read(c.STORE/'input.json')
    bound=bindings(registered)
    version=signature(registered,data)
    path=source/(name+'.jsonl')
    saved=c.lines(path)
    assert len(saved)==len({r['key'] for r in saved})
    i=0
    model=None
    STAGE.mkdir(exist_ok=True,parents=True)

    def stage(t,seed,fmt,phase,engine,plans=None):
        nonlocal model,i
        system,user=challenge(t,fmt,phase,engine,plans)
        turns=[('system',system),('user',user)]
        for attempt in (1,2):
            prompt=c.chat(turns)
            key=f'{t}-{seed}-{fmt}-{phase}-{attempt}'
            gen=seed+PHASES[phase]+1000*(attempt-1)
            fixed=dict(key=key,model=name,task=t,seed=seed,interface=fmt,phase=phase,attempt=attempt,
                       generation_seed=gen,prompt=prompt,signature=version)
            if i<len(saved):
                r=saved[i]
                assert all(r[k]==v for k,v in fixed.items()),key
                actual=evaluate(phase,engine,t,fmt,r['text'],plans)
                for k in ('ok','error','evidence'):
                    assert c.canonical_evidence(actual.get(k))==c.canonical_evidence(r.get(k)),(k,key)
                assert [(list(e['args']),e['code']) for e in actual['cli']]==[
                    (e['args'],e['code']) for e in r['cli']], key
            else:
                if not generate:
                    raise RuntimeError('Incomplete series, next key '+key)
                if model is None:
                    from llama_cpp import Llama
                    p=c.ROOT/'work/models'/(name+'.gguf')
                    assert c.file_sha(p)==c.MODELS[name][3]
                    model=Llama(model_path=str(p),**c.CONTEXT)
                model.reset()
                model._ctx.kv_cache_clear()
                model.input_ids.fill(0)
                start=perf_counter()
                response=model.create_completion(prompt,seed=gen,stop=['<|im_end|>','<|endoftext|>'],**c.SET)
                elapsed=round(perf_counter()-start,5)
                answer=response['choices'][0]
                result=evaluate(phase,engine,t,fmt,answer['text'],plans)
                r=dict(**fixed,**response['usage'],seconds=elapsed,text=answer['text'],
                       finish=answer['finish_reason'],**result)
                if phase!='design' and r['ok']:
                    r.update(final_text=FINAL,final_read_estimate=len(
                        model.tokenize(FINAL.encode(),add_bos=False,special=False)))
                line=c.compact(r)+'\n'
                assert '/workspace/' not in line and '/tmp/' not in line
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('a') as out:
                    out.write(line)
                print(name,key,r['ok'],r['total_tokens'],r['seconds'],flush=True)
            assert r['total_tokens']==r['prompt_tokens']+r['completion_tokens']
            assert ('final_text' in r)==(phase!='design' and r['ok'])
            if 'final_text' in r:
                assert r['final_text']==FINAL
            i+=1
            if r['ok']:
                break
            turns += [('assistant',r['text']),('user',c.RETRY.format(r['error']))]
        return r

    with TemporaryDirectory(dir=STAGE) as tmp:
        for t,seed,fmt in schedule():
            folder=Path(tmp)/f'{t}-{seed}-{fmt}'
            plan=stage(t,seed,fmt,'design',c.Engine(data,folder/'own'))
            if plan['ok']:
                commitments={s:dict(pair=plan['evidence'][s]['pair']) for s in 'AB'}
                stage(t,seed,fmt,'edit',c.Engine(data,folder/'own'),commitments)
            ref=c.Engine(data,folder/'reference')
            copy_pairs(registered/'reference'/str(t),ref.folder)
            stage(t,seed,fmt,'reference',ref,bound[t])
    if model:
        model.close()
    assert i>=len(saved)
    print(name,'verified',len(list(schedule())),'chains and references,',i,'attempts',flush=True)


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled')
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['controls','coverage','run','recheck'])
    p.add_argument('model',nargs='?',choices=c.MODELS)
    p.add_argument('--src',type=Path)
    p.add_argument('--registered',type=Path,default=STORE)
    opts=p.parse_args()
    c.config()
    STAGE.mkdir(exist_ok=True,parents=True)
    if opts.action=='controls':
        controls(c.read(c.STORE/'input.json'),opts.src or STAGE)
    elif opts.action=='coverage':
        data=c.read(c.STORE/'input.json')
        assert c.read(opts.registered/'coverage.json')==coverage(data)
        print('Controls, coverage and binding',signature(opts.registered,data))
    else:
        if opts.action=='run' and opts.model is None:
            p.error('Specify one model to generate')
        src=opts.src or (STAGE if opts.action=='run' else opts.registered)
        if opts.action=='run':
            assert src.resolve()!=opts.registered.resolve()
        for name in ([opts.model] if opts.model else c.MODELS):
            go(name,src,opts.action=='run',opts.registered)
