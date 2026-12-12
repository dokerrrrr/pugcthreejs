"""Off-palette common algorithm. Prepared requests, no author model.
Keep this outside the frozen benchmark. Run from root after fixtures.py --hold.
"""
from __future__ import annotations

import cmath
from itertools import combinations
import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
import tiktoken

from fixtures import DATA, KIT, SRC, WORK, Z, config, dump, read
from fronts import setup, split, modules
from oracle import bundle, pos, rot, scale, verts, ref, mesh

OUT=WORK/'oval'
EXERCISE="""На участке [37500,48500,42500,53500] найди грунт и модели по полным мешам kit.zip.
Чередуй детали 0,17×0,17×3,62 и 0,28×0,91×0,92 м, допуск 0,02 м. Первую масштабируй по Z на 1+(i mod 5)/10, остальное 1. Совмести низ с грунтом.
48 мест по суперэллипсу. Центр (X,Y)=(40000,51000). Угол и yaw (i+0,5)·7,5° от нуля. Полуоси 1570 и 1120 см. Знаковая степень косинуса и синуса. Сохрани версии A и B для показателей 0,7 и 1,4. Z в site_data.py подставляется по результату area."""
SEARCH="""pugc --json area X0 Y0 X1 Y1 даёт coverage и min_z_cm, max_z_cm. pugc --json search --shape W D H --tolerance M --meshes kit.zip --limit 2 даёт results[].objectId, name, fit.bounds_cm от pivot и fit.rotation_xyzw. Ответы в data. Bash c pipefail, jq."""
EXTRA="""cast(oid)(x,y,z=Z,r=0,sx=1,sy=1,sz=1,k=None) создаёт объект с автоматическим id. Для явного id передай k."""
HINT="""Смещение низа по Z нужно умножить на вертикальный масштаб перед вычитанием из отметки земли. После поворота вокруг Z вертикальный диапазон не изменится. У знаковой степени отрицательная координата остаётся отрицательной."""
GUIDE=split((SRC/'guides.txt').read_text(),'## ')
CODE=split((SRC/'programs/lame.txt').read_text(),'## ')
CMDS={'B':'python build.py','P':'lab python scene.py','H':'lab scene.py','D':'lab rows scene.rows','Q':'lab sql scene.sql'}


def discovery(case):
    requests=['area 37500 48500 42500 53500',
              'search --shape .17 .17 3.62 --tolerance .02 --meshes kit.zip --limit 2',
              'search --shape .28 .91 .92 --tolerance .02 --meshes kit.zip --limit 2']
    filters=['.data|[.coverage,.min_z_cm,.max_z_cm]',
             '.data.results[]|[.objectId,.name,.fit.rotation_xyzw,.fit.bounds_cm[0][2]]']
    transcript=[]
    for i,req in enumerate(requests):
        fil=filters[min(i,1)]
        command=f"pugc --json {req} | jq -ec '{fil}'"
        start=perf_counter()
        raw=subprocess.check_output(['pugc','--json',*req.split()],text=True,cwd=case)
        short=subprocess.check_output(['jq','-ec',fil],input=raw,text=True,cwd=case)
        duration=perf_counter()-start
        if i==0:
            assert json.loads(short)==['complete',Z,Z]
        else:
            oid,_,q,z=json.loads(short)
            assert oid==[None,12072,16087][i] and q==[0,0,0,1]
            assert abs(z-([0,-100,-45.95146][i]))<.00001
        transcript.append(dict(command=command,full=raw,returned=short,seconds=round(duration,6)))
    return transcript


REVISED="""Уточнение автора после проверки. Для обеих версий замени только полуось 1120 на 1360 см и повтори выпуск. Остальные условия те же."""
EDIT="""1120 → 1360"""


def crossing(a,b):
    """Strict interior segment/triangle witness. No hit does not prove non-overlap."""
    for source,target in ((a,b),(b,a)):
        edges=verts(source)[mesh(source['objectId']).triangles]
        tri=verts(target)[mesh(target['objectId']).triangles]
        e1=tri[:,1]-tri[:,0]
        e2=tri[:,2]-tri[:,0]
        for j,(x,y) in enumerate(zip(edges.reshape(-1,3),np.roll(edges,-1,axis=1).reshape(-1,3))):
            d=y-x
            p=np.cross(d,e2)
            det=(p*e1).sum(1)
            delta=x-tri[:,0]
            q=np.cross(delta,e1)
            with np.errstate(divide='ignore',invalid='ignore'):
                u=(delta*p).sum(1)/det
                v=(d*q).sum(1)/det
                t=(e2*q).sum(1)/det
                k=np.flatnonzero((abs(det)>1e-7)&(u>1e-7)&(v>1e-7)&(u+v<1-1e-7)&(t>1e-7)&(t<1-1e-7))
            if len(k):
                h=int(k[0])
                return dict(source_oid=source['objectId'],source_triangle=j//3,edge=j%3,target_triangle=h,
                            barycentric=[float(u[h]),float(v[h])],fraction=float(t[h]),
                            point_cm=(x+d*t[h]).round(6).tolist())
    return None


def assess(path,radius):
    expected=ref('05')
    expected.pop('objects')
    facts={}
    for name,power in [('A',.7),('B',1.4)]:
        raw,detail=bundle(path,name)
        items=raw.pop('objects')
        assert len(items)==detail['weight']==48 and raw==expected
        boxes=[]
        errors=[]
        for i,row in enumerate(items):
            t=7.5*(i+.5)
            q=cmath.rect(1,cmath.pi*t/180)
            f=lambda u:u*abs(u)**(power-1)
            x,y=40000+1570*f(q.real),51000+radius*f(q.imag)
            assert row['objectId']==(16087 if i%2 else 12072)
            assert np.allclose(pos(row)[:2],[x,y],rtol=0,atol=.0001)
            assert np.allclose(scale(row),[1,1,1 if i%2 else 1+i%5/10],atol=1e-7,rtol=0)
            assert np.allclose(rot(row),[[q.real,-q.imag,0],[q.imag,q.real,0],[0,0,1]],rtol=0,atol=1e-6)
            v=verts(row)
            lo,hi=v.min(0),v.max(0)
            assert 37500<=lo[0]<=hi[0]<=42500 and 48500<=lo[1]<=hi[1]<=53500
            errors.append(float(abs(lo[2]-Z)))
            boxes.append((lo,hi))
        assert max(errors)<.001
        sep=[float(np.max(np.maximum(a-d,c-b)[:2])) for (a,b),(c,d) in combinations(boxes,2)]
        near=[dict(i=i,j=j,axis_gap_cm=round(m,6),crossing=crossing(items[i],items[j]))
              for (i,j),m in zip(combinations(range(48),2),sep) if m<=0]
        if near:
            assert [(n['i'],n['j']) for n in near]==[(0,47),(23,24)] and all(n['crossing'] for n in near)
        detail.update(aabb_pass=not near,conflicts=near)
        assert bool(near)==(name=='B' and radius==1120),near
        detail.update(max_bottom_error_cm=max(errors),min_xy_axis_separation_cm=round(min(sep),6))
        facts[name]=detail
    assert facts['A']['geometry']!=facts['B']['geometry']
    return facts


def run(case,k,radius):
    f='H' if k=='Hcast' else k
    body=CODE['P' if k=='B' else k][1]
    if radius!=1120:body=body.replace('1120',str(radius))
    fragments=[body]
    extras=[]
    if f=='D':
        (case/'oval.rows').write_text(CODE['oval'][1].replace('1120',str(radius)))
        fragments.append((case/'oval.rows').read_text())
    if f=='B':
        extras=[v for key,v in modules().items() if key in ('main','a','save')]
        body=setup(['a'])+'\n'+body
    dump(case/'command.json',dict(fmt=f,body=body))
    start=perf_counter()
    p=subprocess.run([sys.executable,'-B',SRC/'worker.py'],cwd=case,capture_output=True,text=True,timeout=90)
    duration=perf_counter()-start
    assert not p.returncode,(p.stdout,p.stderr)
    start=perf_counter()
    facts=assess(case,radius)
    audit=perf_counter()-start
    note=dict(card=[GUIDE['shared'][1],GUIDE[f][1],SEARCH]+([EXTRA] if k=='Hcast' else []),
              helpers=extras,sources=fragments,action=CMDS[f],reply=p.stdout+p.stderr,audit=('audit ok' if radius!=1120 else
                'B: AABB overlap i=0 j=47, gap '+str(facts['B']['min_xy_axis_separation_cm'])+' cm. See evidence.'))
    return note,dict(fmt=k,radius=radius,passed=radius!=1120,seconds=round(duration,5),audit_s=round(audit,5),evidence=facts,
                     internal=read(case/'events.json'))


def counts(pair,context,enc):
    msg=pair['1120']
    fixed=pair['1360']
    assert [x.replace('1120','1360') for x in msg['sources']]==fixed['sources']
    tok=lambda s:len(enc.encode_ordinary(s))
    req=sum(tok(t['command']) for t in context)
    answers=sum(tok(t['returned']) for t in context)
    full=sum(tok(t['full']) for t in context)
    body=sum(map(tok,msg['sources']))
    action=tok(msg['action'])
    helpers=sum(map(tok,msg['helpers']))
    guide=sum(map(tok,msg['card']))
    incoming=tok(EXERCISE)+answers+tok(msg['reply'])+tok(msg['audit'])
    out=req+body+action
    first_in=incoming+guide
    first_out=out+helpers
    repair_in=tok(REVISED)+tok(fixed['reply'])+tok(fixed['audit'])
    repair_out=tok(EDIT)+tok(fixed['action'])
    incoming+=repair_in
    out+=repair_out
    cold=incoming+guide+out+helpers
    retry_full=first_in+first_out+tok(REVISED)+sum(map(tok,fixed['sources']))+tok(fixed['action'])+tok(fixed['reply'])+tok(fixed['audit'])
    return dict(task=tok(EXERCISE),search_in=answers,search_out=req,search_full=full,
                source=body,command=action,helper=helpers,guide=guide,reply=tok(msg['reply'])+tok(msg['audit']),
                warm_in=incoming,warm_out=out,warm=incoming+out,cold_in=incoming+guide,
                cold_out=out+helpers,cold=cold,hinted_cold=cold+tok(HINT),
                full_cold=cold+full-answers,visible_calls=5,cli_calls=19,
                first_in=first_in,first_out=first_out,repair_in=repair_in,repair_out=repair_out,
                full_rewrite_cold=retry_full,first_pass=0,passed_revised=1)


def main():
    config()
    OUT.mkdir(parents=True,exist_ok=True)
    rows=[]
    notes={}
    methods=['B','P','D','Q','H','Hcast']
    discovery_log=[]
    reference={}
    for rep in range(3):
        with TemporaryDirectory(dir=OUT) as tmp:
            folder=Path(tmp)
            os.symlink(KIT,folder/'kit.zip')
            context=discovery(folder)
            discovery_log.append(context)
            assert [{k:v for k,v in a.items() if k!='seconds'} for a in context]==[
                {k:v for k,v in a.items() if k!='seconds'} for a in discovery_log[0]]
            order=methods[rep*2:]+methods[:rep*2]
            for k,radius in [(v,r) for v in (order[::-1] if rep%2 else order) for r in (1120,1360)]:
                case=folder/(k+str(radius))
                case.mkdir()
                os.symlink(KIT,case/'kit.zip')
                shutil.copyfile(DATA/'empty.json',case/'base.json')
                (case/'site_data.py').write_text(f'X,Y,Z=40000,51000,{Z}\nH=311.4501\n')
                note,rec=run(case,k,radius)
                assert len(rec['internal'])==8
                assert note==notes.setdefault(k,{}).setdefault(str(radius),note)
                for name,facts in rec['evidence'].items():
                    assert facts['geometry']==reference.setdefault((radius,name),facts['geometry'])
                    assert facts['sha']==reference.setdefault((radius,name,k),facts['sha'])
                rows.append(dict(rep=rep,**rec))
                print(rep,k,radius,rec['seconds'],rec['evidence']['B']['min_xy_axis_separation_cm'],flush=True)
    summary={enc:{k:counts(msg,discovery_log[0],tiktoken.get_encoding(enc)) for k,msg in notes.items()}
             for enc in ('o200k_base','cl100k_base')}
    summary['timing']={k:median(sum(r['seconds'] for r in rows if r['fmt']==k and r['rep']==j) for j in range(3)) for k in methods}
    dump(OUT/'summary.json',summary)
    dump(OUT/'messages.json',dict(task=EXERCISE,hint=HINT,revised=REVISED,edit=EDIT,calls=discovery_log,methods=notes))
    (OUT/'events.jsonl').write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in rows))


if __name__=='__main__':
    main()
