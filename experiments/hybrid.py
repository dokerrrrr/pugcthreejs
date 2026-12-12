"""Experimental Python authoring, bound catalog roles, small set API, local geometric search."""
from collections import Counter
from dataclasses import dataclass
from math import sin,cos,radians
from pathlib import Path
import re


def execute(s,api):
    X,Y,Z=(api[k] for k in 'XYZ')
    add,update=api['a'],api['u']
    serial=Counter()
    def key(role,k=None):
        if k is not None: return k
        serial[role]+=1
        return role+'-'+str(serial[role])

    def cast(m):
        def place(x,y,z=Z,r=0,sx=1,sy=1,sz=1,k=None):
            add(key('m'+str(m),k),m,x,y,z,r,sx,sy,sz)
        return place

    # Bindings of this lab palette. Arbitrary native IDs still available via cast/a.
    def post(x,y,h=1,z=Z,r=0,w=1,k=None):
        cast(12088)(x,y,z,r,w,w,h,k)

    def bench(x,y,r=0,z=Z,k=None):
        cast(16052)(x,y,z,r,k=k)

    def panel(x,y,z,w,d,r=0,k=None):
        api['lid'](key('cap',k),x,y,z,w,d,r)

    def turn(u,v,r,x=X,y=Y):
        c,s=cos(radians(r)),sin(radians(r))
        return x+u*c-v*s,y+u*s+v*c

    def variant(name):
        api['save'](name)
        api['ops'].clear()
        serial.clear()

    def run(module,**kwargs):
        if not re.fullmatch('[a-z_]+',module): raise ValueError(module)
        src=Path(module+'.py').read_text()
        exec(compile(src,module+'.py','exec'),{**api,**kwargs})

    @dataclass(frozen=True)
    class Row:
        id:str
        oid:int
        x:float
        y:float
        z:float
        def set(self,**kw):
            if not kw or kw.keys()-set('xyz'):
                raise ValueError(kw)
            update(self.id,*(kw.get(k,getattr(self,k)) for k in 'xyz'))
        def move(self,dx=0,dy=0,dz=0):
            self.set(x=self.x+dx,y=self.y+dy,z=self.z+dz)
        def hit(self,**override):
            # This probe supports only axis-aligned unit scale blockers.
            tr=original[self.id]['spawnTransform']
            if tr['scale3D']!={'x':1,'y':1,'z':1} or abs(tr['rotation']['w']-1)>1e-8:
                raise ValueError('unsupported blocker transform')
            return api['hit'](self.oid,*(override.get(k,getattr(self,k)) for k in 'xyz'))

    class Selection(list):
        def one(self):
            if len(self)!=1: raise ValueError(f'expected one, got {len(self)}')
            return self[0]
        def move(self,**delta):
            if not self: raise ValueError('empty selection')
            for p in self: p.move(**delta)
        def rare(self,axis,count=1):
            counts=Counter(getattr(p,axis) for p in self)
            return Selection(p for p in self if counts[getattr(p,axis)]<=count)
        def nearest(self,axis,v,min_count=1):
            hist=Counter(getattr(p,axis) for p in self)
            dist=sorted((abs(y-v),y) for y,n in hist.items() if n>=min_count)
            if not dist or len(dist)>1 and dist[0][0]==dist[1][0]: raise ValueError('ambiguous level')
            return dist[0][1]
        def edge(self,axis):
            v=max(getattr(p,axis) for p in self)
            return Selection(p for p in self if getattr(p,axis)==v)
        def blocked(self):
            return Selection(p for p in self if p.hit())

    original={p['id']:p for p in api['load'](api['base'])['instances']}
    def select(**where):
        return Selection(p for p in map(lambda row:Row(*row),api['rows'])
                         if all(getattr(p,k)==v for k,v in where.items()))

    def clear(p,axis,step,limit):
        if axis not in ('x','y','z') or step<=0 or limit<step: raise ValueError('invalid range')
        for d in range(step,limit+1,step):
            for sign in (1,-1):
                delta={axis:getattr(p,axis)+d*sign}
                if not p.hit(**delta):
                    p.set(**delta)
                    return
        raise ValueError('unsatisfiable within bound')

    api.update(cast=cast,post=post,bench=bench,panel=panel,turn=turn,variant=variant,
               run=run,select=select,clear=clear)
    exec(compile(s,'scene.py','exec'),api)
    if api['ops']: api['save']()
