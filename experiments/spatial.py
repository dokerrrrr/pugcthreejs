"""Pivot queries on the exact same saved field. No model input or output here.
The benchmark returns ordered record indices. It includes collection + ordering of IDs.
"""
import hashlib
import importlib.metadata
import json
from math import ceil
from pathlib import Path
from random import Random
import sqlite3
from statistics import median
import sys
from time import perf_counter_ns, process_time_ns

import numpy as np
import shapely
from scipy.spatial import cKDTree

from execute import execute
from fixtures import WORK, SRC, read, dump, file_sha
from oracle import inspect, pos
from pugc_toolkit.pugc_codec import read_game

ROOT=WORK/'spatial'
SEED=260512
N=7
Z=1058.59375


def shapes():
    rng=Random(SEED)
    requests=[]
    for i in range(64):
        x,y=33000+120*rng.randrange(64),48000+150*rng.randrange(32)
        d=0.0001 if i%2 else 0
        requests.extend([
            ('point',[x,y,Z,x,y,Z]),
            ('small',[x-120+d,y-150,Z-1,x+120,y+150-d,Z+1]),
            ('strip',[33120,y,Z,39820,y+150,Z]),
            ('broad',[33000,48000,Z-20,x,y,Z+30]),
            ('wrong_z',[x-300,y-300,Z+.00001,x+300,y+300,Z+10]),
            ('outside',[42000,50000,Z-30,43000,51000,Z+30])
        ])
    rng.shuffle(requests)
    return requests


def expected(bounds):
    x0,y0,z0,x1,y1,z1=bounds
    if not z0<=Z<=z1:
        return []
    return [64*j+i for j in range(32) for i in range(64)
            if x0<=33000+120*i<=x1 and y0<=48000+150*j<=y1]


def decode(path):
    return [tuple(pos(row)) for row in read_game(path)['objects']]


def make(kind,points):
    close=lambda:None
    if kind=='list':
        rows=[(i,float(x),float(y),float(z)) for i,(x,y,z) in enumerate(points)]
        def query(b):
            x0,y0,z0,x1,y1,z1=b
            return [i for i,x,y,z in rows if x0<=x<=x1 and y0<=y<=y1 and z0<=z<=z1]
    elif kind=='sqlite_rtree':
        db=sqlite3.connect(':memory:')
        db.execute('CREATE VIRTUAL TABLE box USING rtree(i,x,X1,y,Y1,z,Z1)')
        db.execute('CREATE TABLE precise(i INTEGER PRIMARY KEY,x REAL,y REAL,z REAL)')
        db.executemany('INSERT INTO precise VALUES (?,?,?,?)',((i,*p) for i,p in enumerate(points)))
        db.execute('INSERT INTO box SELECT i,x,x,y,y,z,z FROM precise')
        db.commit()
        close=db.close
        # R*Tree bounds are widened 32-bit floats. The REAL predicate is essential.
        sql="""SELECT b.i FROM box b CROSS JOIN precise p
             WHERE b.i=p.i AND b.x<=?4 AND b.X1>=?1 AND b.y<=?5 AND b.Y1>=?2
             AND b.z<=?6 AND b.Z1>=?3 AND p.x BETWEEN ?1 AND ?4
             AND p.y BETWEEN ?2 AND ?5 AND p.z BETWEEN ?3 AND ?6 ORDER BY b.i"""
        def query(b):
            return [r[0] for r in db.execute(sql,b)]
    else:
        xyz=np.ascontiguousarray(points,dtype='float64')
        x,y,z=xyz.T
        def inside(x,y,z,b):
            return (x>=b[0])&(y>=b[1])&(z>=b[2])&(x<=b[3])&(y<=b[4])&(z<=b[5])
        def refine(indices,b):
            ids=np.asarray(indices,dtype=np.int64)
            f=xyz[ids]
            return np.sort(ids[inside(*f.T,b)]).tolist()
        if kind=='numpy':
            def query(b):
                return np.flatnonzero(inside(x,y,z,b)).tolist()
        elif kind=='ckdtree':
            tree=cKDTree(xyz)
            def query(b):
                c=[(b[i]+b[i+3])/2 for i in range(3)]
                r=max(max(abs(c[i]-b[i]),abs(c[i]-b[i+3])) for i in range(3))
                return refine(tree.query_ball_point(c,np.nextafter(r,np.inf),p=np.inf),b)
        elif kind=='strtree':
            tree=shapely.STRtree(shapely.points(x,y))
            def query(b):
                return refine(tree.query(shapely.box(b[0],b[1],b[3],b[4])),b)
        else:
            raise ValueError(kind)
    return query,close


def sample(fn,*a):
    w=perf_counter_ns()
    c=process_time_ns()
    result=fn(*a)
    return result,dict(cpu_ns=process_time_ns()-c,wall_ns=perf_counter_ns()-w)


def digest(v):
    return hashlib.sha256(json.dumps(v,separators=(',',':')).encode()).hexdigest()


def stats(ns):
    v=sorted(ns)
    return dict(min=v[0],p50=median(v),p95=v[ceil(len(v)*.95)-1],max=v[-1])


def main():
    ROOT.mkdir(exist_ok=True,parents=True)
    case=ROOT/'B-05'
    if not (case/'map.pugc').exists():
        case,run=execute('05','B',ROOT)
        assert run['code']==0,run['reply']
    file=case/'map.pugc'
    evidence=inspect('05',case)['map']
    original=next(r['evidence']['map'] for r in map(json.loads,(SRC/'results/matched/events.jsonl').read_text().splitlines())
                  if r['fmt']=='B' and r['task']=='05')
    assert evidence==original,(evidence,original)
    assert len({x['id'] for x in read(case/'map.pugc.json')['instances']})==2048
    tests=shapes()
    oracle=[expected(b) for _,b in tests]
    points,first=sample(decode,file)
    assert points==[(33000+i%64*120,48000+i//64*150,Z) for i in range(2048)]
    load=[]
    events=[]
    methods=['list','numpy','ckdtree','strtree','sqlite_rtree']
    for rep in range(N):
        again,t=sample(decode,file)
        assert again==points
        load.append(t)
        seq=methods[rep%len(methods):]+methods[:rep%len(methods)]
        if rep%2:seq=seq[::-1]
        for kind in seq:
            (query,close),build=sample(make,kind,points)
            answer,timing=sample(lambda:[query(b) for _,b in tests])
            close()
            assert answer==oracle,kind
            events.append(dict(rep=rep,kind=kind,build=build,batch=timing,ids_sha256=digest(answer)))
            del query,close
    summary={}
    for kind in methods:
        obs=[v for v in events if v['kind']==kind]
        summary[kind]={op:{clock:stats([v[op][clock] for v in obs]) for clock in ('wall_ns','cpu_ns')}
                       for op in ('build','batch')}
    versions={k:importlib.metadata.version(k) for k in ('numpy','scipy','shapely')}
    versions.update(python=sys.version.split()[0],sqlite=sqlite3.sqlite_version,geos=shapely.geos_version_string)
    data=dict(seed=SEED,versions=versions,repeats=N,queries=len(tests),file=evidence,
              receipt_sha256=file_sha(case/'map.pugc.json'),first_decode=first,decode=load,
              ids_returned=sum(map(len,oracle)),ids_sha256=digest(oracle),methods=summary)
    dump(ROOT/'summary.json',data)
    dump(ROOT/'queries.json',[dict(kind=k,bounds=b,n=len(a),id_sha256=digest(a)) for (k,b),a in zip(tests,oracle)])
    (ROOT/'events.jsonl').write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in events))
    print(json.dumps(data,indent=2))


if __name__=='__main__':
    main()
