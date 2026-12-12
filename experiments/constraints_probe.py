"""Targeted experiments with exact linear relations and quantized heights."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
from time import perf_counter

import kiwisolver as kiwi
import numpy as np
from scipy.optimize import Bounds,LinearConstraint,milp

from fixtures import WORK,DATA,KIT,HEIGHT,config,dump
from fronts import setup
from oracle import inspect


def frame(gap,span,limit):
    # Change the gap without moving the centre. Bound the roof and its overhang.
    left,right,lo,hi=[kiwi.Variable(k) for k in ['left','right','lo','hi']]
    s=kiwi.Solver()
    for c in [left+right==102000,right-left==gap,left-lo==span,hi-right==span,hi-lo<=limit]:
        s.addConstraint(c)
    s.updateVariables()
    return [round(v.value(),6) for v in (left,right,lo,hi)]


def discrete(z,target,max_scale_units=None):
    # Minimize L1 height error after export under an optional shared scale budget.
    # q is the integer number of 0.01 increments, e is in centimetres.
    n=len(z)
    ident=np.eye(n)
    need=target-z
    a=np.block([[HEIGHT*.01*ident,-ident],[-HEIGHT*.01*ident,-ident]])
    rhs=np.r_[need,-need]
    if max_scale_units is not None:
        a=np.vstack([a,np.r_[np.ones(n),np.zeros(n)]])
        rhs=np.r_[rhs,max_scale_units]
    return milp(np.r_[np.zeros(n),np.ones(n)],integrality=np.r_[np.ones(n),np.zeros(n)],
                bounds=Bounds(np.r_[np.full(n,10.),np.zeros(n)],np.full(2*n,np.inf)),
                constraints=LinearConstraint(a,-np.inf,rhs),options=dict(time_limit=10))


def probe():
    config()
    path=WORK/'constraints'
    if path.exists(): shutil.rmtree(path)
    shutil.copytree(DATA/'04',path)
    os.symlink(KIT,path/'kit.zip')
    src=setup(['a','foot','lid'])
    env={}
    import contextlib
    sys.path.insert(0,str(path))
    with contextlib.chdir(path):
        exec(src,env)
        xy=[(56900+200*i,y) for i in range(6) for y in (50800,51200)]
        ground=np.array([env['foot'](12088,*p) for p in xy])
        stats={}
        for name,fn in [('milp',lambda:discrete(ground,430)),('round',lambda:np.rint((430-ground)*100/HEIGHT))]:
            times=[]
            for _ in range(15):
                t=perf_counter()
                val=fn()
                times.append(perf_counter()-t)
            stats[name+'_ms']=round(float(np.median(times)*1e3),6)
            if name=='milp':
                assert val.success
                q=np.rint(val.x[:len(xy)])
            else: assert np.array_equal(q,val)
        stats['q']=q.astype(int).tolist()
        stats['infeasible']=discrete(ground,430,119).status==2
        assert stats['infeasible']
        stats['frame']=frame(900,50,1000)
        try: frame(900,50,990)
        except kiwi.UnsatisfiableConstraint: stats['width_rejected']=True
        assert stats.get('width_rejected') and stats['frame']==[50550.,51450.,50500.,51500.]
        for j,((x,y),z,sz) in enumerate(zip(xy,ground,q,strict=True)):
            env['a'](str(j),12088,x,y,z,0,1,1,sz/100)
        for i in range(6): env['lid']('s'+str(i),56900+200*i,51000,430,200,500)
        env['save']()
    stats['export']=inspect('04',path)
    dump(WORK/'constraints.json',stats)
    print(stats)


if __name__=='__main__':probe()
