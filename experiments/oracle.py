"""Acceptance on decoded output, independent of the authoring front ends.

Logical source preservation is exact (integers and equivalent JSON floats compare equal).
Geometry uses a distinct scipy transform path and the same catalog and island as the toolkit.
"""
from collections import Counter
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np
from scipy.spatial.transform import Rotation

from pugc_toolkit.game_space import native_records
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.placement_geometry import terrain_height
from pugc_toolkit.pugc_codec import read_game
from pugc_toolkit.ugc_validation import validate
from pugc_toolkit.volume_geometry import VolumeMesh
from fixtures import (ROOT,DATA,WORK,KIT,ASSETS,Z,HEIGHT,read,file_sha,porch)

PROFILE=read(ROOT/'catalog'/'placement_profile.json')
TR='spawnTransform'
ISLAND=ASSETS/'mod_main_level.glb'
P,L,B=12088,13001,16052


def vec(v,s='xyz'):
    return np.array([v[k] for k in s],dtype=float)


def pos(r):
    return vec(r[TR]['translation'])


def scale(r):
    return vec(r[TR]['scale3D'])


def rot(r):
    return Rotation.from_quat(vec(r[TR]['rotation'],'xyzw')).as_matrix()


def yaw(r):
    m=rot(r)
    return np.degrees(np.arctan2(m[1,0],m[0,0]))


def same(a,b,eps=.001):
    return bool(np.max(np.abs(np.asarray(a)-np.asarray(b)))<=eps)


@lru_cache
def mesh(m):
    with MeshLibrary(KIT) as lib:
        return lib.geometry(m)


def verts(r):
    return (mesh(r['objectId']).vertices.astype(float)*100*scale(r))@rot(r).T+pos(r)


def key(r):
    v=np.concatenate((pos(r),scale(r),rot(r).flatten())).round(5)
    v[v==0]=0
    return (r['objectId'],*v.tolist())


def ref(t,name='base'):
    return native_records(read(DATA/t/(name+'.json')))


def delta(old,new,allowed):
    assert len(old)==len(new)
    diff={i for i,(a,b) in enumerate(zip(old,new)) if a!=b}
    assert diff==set(allowed),(diff,allowed)
    for i,(axis,d) in allowed.items():
        v=deepcopy(old[i])
        v[TR]['translation'][axis]+=d
        assert v==new[i],(i,v,new[i])


def tiled(legs,panels,n):
    # Match a support tip to exactly one panel's local rectangle, including non-central pivots.
    candidates=np.array([pos(r) for r in panels])
    dims=np.array([scale(r) for r in panels])*1000
    rotations=np.array([rot(r) for r in panels])
    counts=Counter()
    errors=[]
    for r in legs:
        tip=pos(r)+rot(r)[:,2]*HEIGHT*scale(r)[2]
        local=np.einsum('ij,ijk->ik',tip-candidates,rotations)
        dz=np.abs(local[:,2])
        match=np.where((local[:,0]>=0)&(local[:,0]<=dims[:,0])&
                       (local[:,1]>=-dims[:,1])&(local[:,1]<=0)&(dz<=(HEIGHT*.005+1)))[0]
        assert len(match)==1,(tip,match)
        counts[int(match[0])]+=1
        errors.append(dz[match[0]])
    assert len(counts)==len(panels) and set(counts.values())=={n},counts
    return float(max(errors))


def ground(r):
    v=verts(r)
    bottom=v[:,2].min()
    pts=np.unique(np.round(v[v[:,2]<=bottom+.02,:2],5),axis=0)
    # Test all lowest vertices, even if a production contact test sampled extrema.
    return bottom-max(terrain_height(ISLAND,*xy) for xy in pts)


def bundle(path,name):
    file=path/(name+'.pugc')
    side=read(path/(name+'.pugc.json'))
    raw=read_game(file)
    digest=file_sha(file)
    assert side['pugc_sha256']==digest and len(side['instances'])==len(raw['objects'])
    assert len({i['id'] for i in side['instances']})==len(raw['objects'])
    report=validate(raw,PROFILE)
    assert report['valid'] and not report['warnings'],(report['errors'],report['warnings'])
    for r in raw['objects']:
        assert r['deviceIndex']==-1 and PROFILE['objects'][str(r['objectId'])]['type']=='Prop'
        assert np.isfinite(pos(r)).all() and abs(np.linalg.norm(vec(r[TR]['rotation'],'xyzw'))-1)<1e-6
    rows=raw['objects']
    canonical=json.dumps(sorted(key(r) for r in rows),separators=(',',':'))
    facts=dict(n=len(rows),weight=next(i['weight'] for i in report['budget'] if i['key']=='prop'),
               sha=digest,geometry=sha256(canonical.encode()).hexdigest(),
               pair_bytes=file.stat().st_size+(path/(name+'.pugc.json')).stat().st_size)
    return raw,facts


def inspect(t,path):
    f=DATA/t
    names={'08':['A','B','C'],'13':['first','map']}.get(t,['map'])
    facts={}
    records={}
    if t in ('09','H2'):
        source=read_game(f/'source.pugc')
    else:
        source=ref(t,'B' if t=='10' else 'base')
    meta={k:v for k,v in source.items() if k!='objects'}
    for name in names:
        raw,details=bundle(path,name)
        rows=raw.pop('objects')
        assert meta==raw,'Header, original data or settings changed'
        facts[name]=details
        records[name]=rows
    if t=='08':
        assert len({d['geometry'] for d in facts.values()})==3
        for name,rows in records.items():
            assert 18<=len(rows)<=100
            posts=[r for r in rows if r['objectId']==P]
            caps=[r for r in rows if r['objectId']==L]
            assert len(posts)==32 and len(caps)==16
            assert all(abs(pos(r)[2]-Z)<.01 for r in posts)
            facts[name]['tip_error']=round(tiled(posts,caps,2),5)
            assert facts[name]['tip_error']<1
        return facts
    rows=records['map']
    a=facts['map']
    n=len(rows)
    by=lambda m:[r for r in rows if r['objectId']==m]
    legs,panels,seats=by(P),by(L),by(B)
    if t in ('01','02','03','04','07','11','12'):
        count={'01':4,'02':4,'03':2,'04':2,'07':2,'11':1,'12':1}[t]
        a['tip_error']=round(tiled(legs,panels,count),5)
        assert a['tip_error']<= (1+.005*HEIGHT if t=='04' else 1)
    if t in ('01','02','15'):
        box=read(f/'checks.json')['checks'][0]
        def blocked(r):
            return VolumeMesh(mesh(r['objectId'])).obstruction(r[TR],box['min_cm'],box['max_cm']) is not None
        assert not any(blocked(r) for r in rows)
    if t in ('03','07','11','12'):
        assert all(abs(pos(r)[2]-Z)<.01 for r in legs+seats)
    if t=='01':
        assert n==5 and len(legs)==4 and len(panels)==1
        assert same(sorted(pos(r).tolist() for r in legs),[[x,y,1064.84375] for x in [49700,50300] for y in [50800,51200]])
    elif t=='02':
        assert n>=100 and len(legs)==96 and len(panels)==24 and len(seats)==12
        assert Counter(round(pos(r)[2],2) for r in legs)==Counter({round(Z,2):48,round(Z+HEIGHT+20,2):48})
        assert all(abs(pos(r)[2]-Z)<.01 for r in seats)
        assert len({tuple(pos(r)[:2].round(1)) for r in seats})==12
        lower=[r for r in panels if pos(r)[2]<Z+HEIGHT+1]
        upper=[r for r in legs if pos(r)[2]>Z+1]
        floors={tuple(pos(r)[:2].round(2)) for r in legs if pos(r)[2]<Z+1}
        assert len(lower)==12 and {tuple(pos(r)[:2].round(2)) for r in upper}==floors
    elif t=='03':
        assert n==3*len(panels)>=72
        centers=np.array([verts(r).mean(axis=0) for r in panels])
        assert np.ptp(centers[:,2])>=100
        assert len({round(float(yaw(r)),1) for r in panels})>=16
        d=np.linalg.norm(np.diff(centers[:,:2],axis=0),axis=1)
        assert np.ptp(d)>=10
        a['step_range']=np.round([min(d),max(d)],2).tolist()
    elif t=='04':
        assert len(legs)>=8 and all(abs(verts(r)[:,2].min()-430)<.01 for r in panels)
        feet=np.array([pos(r)[2] for r in legs])
        assert min(feet)<0<max(feet) and np.ptp(feet)>=300
        a['ground_error']=round(float(max(abs(ground(r)) for r in legs)),5)
        a['relief']=round(float(np.ptp(feet)),3)
        assert a['ground_error']<=1
    elif t=='05':
        assert n==len(legs)==2048 and a['weight']==2048
        xy={(33000+120*i,48000+150*j) for i in range(64) for j in range(32)}
        assert {tuple(pos(r)[:2]) for r in legs}==xy
        plateau=read(WORK/'areas.json')['field']
        assert plateau['coverage']=='complete' and plateau['min_z_cm']==plateau['max_z_cm']==Z
        x0,y0,x1,y1=plateau['bounds_cm']
        for r in legs:
            x,y,z=pos(r)
            assert x0+27<x<x1-27 and y0+27<y<y1-27 and z==Z
            assert same(scale(r),[1,1,1]) and same(rot(r),np.eye(3))
        assert abs(verts(legs[0])[:,2].min()-Z)<.01
    elif t=='06':
        delta(source['objects'],rows,{93:('y',-115)})
        assert all((pos(r)[1]==50700+600*(i//64)) for i,r in enumerate(rows))
    elif t=='07':
        correct=porch(900)
        assert sorted(key(r) for r in rows)==sorted(key(r) for r in correct)
        assert len(panels)==8 and len(legs)==16 and len(seats)==8
        assert all(same([verts(r)[:,1].min(),verts(r)[:,1].max()],[50500,51500]) for r in panels)
        assert {pos(r)[1] for r in legs}=={50550,51450}
        assert all(same(pos(r),pos(q)) for r,q in zip(seats,porch()[3::4],strict=True))
    elif t=='09':
        assert not (f/'source.pugc.json').exists()
        delta(source['objects'],rows,{i:('x',125) for i in range(20,40)})
    elif t=='10':
        delta(source['objects'],rows,{39:('y',75)})
        assert all(file_sha(f/n)==file_sha(path/n) for n in ('A.json','B.json','C.json'))
    elif t=='11':
        assert 0<n<=120 and len(seats)>0
    elif t=='12':
        assert n>=40 and len({round(float(yaw(r)),1) for r in panels})>=20
        assert np.ptp([pos(r)[2] for r in panels])>200
    elif t=='13':
        original=records['first']
        for r,(k,m,x,y,z,angle) in zip(original,read(f/'sheet.json'),strict=True):
            assert r['objectId']==m and same(pos(r),[x,y,z]) and abs((yaw(r)-angle+180)%360-180)<.001
        delta(original,rows,{3:('x',40)})
    elif t=='14':
        assert n==1 and same(scale(rows[0]),[1,1,1])
        v=verts(rows[0])
        assert same(np.ptp(v,axis=0),[300,56,56],6) and abs(v[:,2].min()-1400)<=1
        a['bounds']=np.round(np.ptp(v,axis=0),3).tolist()
    elif t=='15':
        moving=deepcopy(source['objects'][2])
        assert blocked(moving)
        prior=pos(moving)[0]
        tried=0
        for dx in (s*d for d in range(10,251,10) for s in (1,-1)):
            moving[TR]['translation']['x']=prior+dx
            tried+=1
            if not blocked(moving): break
        else: raise AssertionError('No legal repair')
        delta(source['objects'],rows,{2:('x',dx)})
        a.update(dx=dx,tried=tried)
    elif t in ('H1','H2'):
        from hold.check import check
        check(t,rows,source,read(SRC_HOLD/'params.json')[t],a)
    else:
        raise ValueError(t)
    return facts


SRC_HOLD=Path(__file__).resolve().parent/'hold'
if __name__=='__main__':
    for path in sorted((WORK/'smoke').glob('*-*')):
        t=path.name.split('-')[-1]
        try:
            z=inspect(t,path)
            print(path.name,[(v['n'],v['geometry'][:10]) for v in z.values()])
        except Exception as e:
            import traceback
            print(path.name,'ERROR',repr(e)[:120],traceback.extract_tb(e.__traceback__)[-1].lineno)
