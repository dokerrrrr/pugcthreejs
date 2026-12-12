"""Alternative calculations: complex numbers and explicit deltas on original records."""
import cmath
import math
from oracle import pos,scale,yaw,delta,same
from fixtures import Z

def check(t,rows,source,params,facts):
    n=params['P_N']
    assert len(rows)==n
    d=params['P_D']
    if t=='H1':
        for i,r in enumerate(rows):
            a=i*params['P_A']
            xy=40000+51000j+cmath.rect(d*math.sqrt(1+i),math.radians(a))
            assert r['objectId']==12088 and same(pos(r),[xy.real,xy.imag,Z])
            assert abs((yaw(r)-a-90+180)%360-180)<.001
            assert same(scale(r),[1,1,(10+i%7)/10])
    else:
        allowed={i:('y',-d) for i,r in enumerate(source['objects']) if r['objectId']==12088
                 and abs(complex(*pos(r)[:2])-(40000+51000j))<params['P_R']}
        assert 0<len(allowed)<n
        delta(source['objects'],rows,allowed)
        facts['changed']=len(allowed)
