"""Incremental dataflow with named nodes, on-disk values, sparse edits and stale-key rejection."""
from __future__ import annotations

import hashlib
import inspect as pyinspect
import json
import shutil
import sys
from time import perf_counter

from fixtures import DATA,KIT,SRC,WORK,HEIGHT,Z,config,dump,read
from execute import execute
from oracle import inspect


class Graph:
    def __init__(self,path):
        self.path=path
        path.mkdir(exist_ok=True,parents=True)
        self.nodes={}
        self.visiting=set()
        self.memo={}
        self.hits=[]
        self.built=[]

    def add(self,name,dependencies,compute):
        if name in self.nodes: raise ValueError('duplicate node')
        self.nodes[name]=(dependencies,compute)

    def evaluate(self,name):
        if name in self.visiting: raise ValueError('cycle:'+name)
        if name in self.memo: return self.memo[name]
        deps,fn=self.nodes[name]
        self.visiting.add(name)
        children=[self.evaluate(n) for n in deps]
        self.visiting.remove(name)
        src=pyinspect.getsource(fn) if callable(fn) else fn
        identity=['lab-1',name,src,[key for key,_ in children]]
        key=hashlib.sha256(json.dumps(identity,separators=(',',':')).encode()).hexdigest()
        file=self.path/(key+'.json')
        if file.exists():
            self.hits.append(name)
            value=read(file)
        else:
            self.built.append(name)
            value=fn(*(v for _,v in children)) if callable(fn) else fn
            dump(file,value)
        self.memo[name]=(key,value)
        return key,value


# All resources are explicit inputs here. Arbitrary closures would need provenance.
def bays(n):
    return [38600+400*i for i in range(n)]


def edges(width,cy):
    return [cy-width/2,cy+width/2]


def columns(xs,ys,base):
    return [[f'post{i}.{j*2-1}',12088,x,y,base] for i,x in enumerate(xs) for j,y in enumerate(ys)]


def tops(xs,ys,base,h):
    return [['lid'+str(i),13001,x-200,ys[1]+50,base+h,0,.4,round((ys[1]-ys[0]+100)/1000,2),1]
            for i,x in enumerate(xs)]


def seats(xs,cy,base):
    return [['seat'+str(i),16052,x,cy-120,base,0] for i,x in enumerate(xs)]


def assemble(legs,caps,benches,patch):
    parts=[]
    for i,seat in enumerate(benches):
        parts.extend([*legs[i*2:i*2+2],caps[i],list(seat)])
    index={p[0]:p for p in parts}
    if len(index)!=len(parts): raise ValueError('duplicate placement')
    for k,dx,dr in patch:
        if k not in index: raise ValueError('orphan:'+k)
        index[k][2]+=dx
        index[k][5]+=dr
    return parts


def build(path,width=600,n=8,patch=None):
    g=Graph(path)
    for name,param in dict(n=n,width=width,y=51000,z=Z,h=HEIGHT,
                           patch=[['seat4',35,15]] if patch is None else patch).items():
        g.add(name,[],param)
    g.add('bays',['n'],bays)
    g.add('edges',['width','y'],edges)
    g.add('posts',['bays','edges','z'],columns)
    g.add('caps',['bays','edges','z','h'],tops)
    g.add('seats',['bays','y','z'],seats)
    g.add('scene',['posts','caps','seats','patch'],assemble)
    key,scene=g.evaluate('scene')
    return scene,dict(rebuilt=g.built,reused=g.hits,sha=key)


def probe():
    config()
    path=WORK/'graph'
    if path.is_dir(): shutil.rmtree(path)
    root=path/'cache'
    log={}
    for name,kw in [('load',{}),('new_context',{}),('width',dict(width=900)),
                    ('override',dict(width=900,patch=[['seat4',35,15],['seat7',40,10]]))]:
        scene,log[name]=build(root,**kw)
        if name=='width':
            assert set(log[name]['rebuilt'])=={'width','edges','posts','caps','scene'}
            assert 'seats' in log[name]['reused']
            # The graph is a separate generator. Use the same backend as P.
            from fronts import setup
            import subprocess
            import os
            case=path/'release'
            shutil.copytree(DATA/'07',case)
            os.symlink(KIT,case/'kit.zip')
            dump(case/'scene.json',scene)
            (case/'build.py').write_text(setup(['a'])+'for p in load("scene.json"): a(*p)\nsave()\n')
            subprocess.run([sys.executable,'build.py'],cwd=case,capture_output=True,check=True)
            log['release']=inspect('07',case)
    assert log['new_context']['rebuilt']==[]
    assert set(log['override']['rebuilt'])=={'patch','scene'}
    for name in ['orphan','cycle']:
        try:
            if name=='orphan': build(root,n=4)
            else:
                g=Graph(root)
                g.add('a',['b'],bays)
                g.add('b',['a'],bays)
                g.evaluate('a')
            raise AssertionError(name)
        except ValueError as e:
            assert str(e).startswith(name)
            log[name]=str(e)
    dump(WORK/'graph.json',log)
    print(json.dumps(log,indent=2))


if __name__=='__main__': probe()
