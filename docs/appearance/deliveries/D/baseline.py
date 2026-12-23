#!/usr/bin/env python3
"""Pure geometry first: extruded footprints plus stock panel fittings, no evaluator data."""
import argparse,json, math
from itertools import pairwise
from pathlib import Path
import numpy as np
from scipy.spatial import ConvexHull
from scipy.spatial.transform import Rotation
P=argparse.ArgumentParser()
P.add_argument('source',type=Path,help='D reference.obj in local game cm')
P.add_argument('base_sha256')
P.add_argument('--stock',type=Path,default=Path('stock'))
P.add_argument('--out',type=Path,default=Path('baseline.recipe.json'))
args=P.parse_args()
O=np.array([51000,51000,1060.])
ops=[]
parts={}
for l in args.source.read_text().splitlines():
 if l.startswith('o '): name=l[2:];parts[name]=set()
 if l.startswith('v '): parts[name].add(tuple(map(float,l.split()[1:])))
parts={n:np.array(sorted(v)) for n,v in parts.items()}

def R(axis,d):
 return Rotation.from_euler(axis,d,degrees=True)
I=R('z',0)
def emit(name,cat,id,center_w,extent,rot=I,turn=I):
 """extent in the panel axes; turn aligns native axes into panel axes."""
 b=np.array(json.loads((args.stock/f'{id}.json').read_text())['data']['bounds_cm'])
 dims=(b[1]-b[0]); turn_axes=abs(turn.as_matrix()).round(6)
 assert (turn_axes.sum(axis=0)==1).all()
 scale=np.maximum(.10,np.ceil((turn_axes.T@extent)/dims*100-1e-7)/100)
 final=rot*turn
 pivot=O+center_w-final.apply((b[0]+b[1])/2*scale)
 ops.append({'op':'add','id':name,'fields':{'objectId':id,'assembly':cat,'at_cm':list(pivot.round(5)),'scale':list(scale.round(2)),'rotation_xyzw':list(final.as_quat().round(12))}})

def slats(name,cat,id,heading,split,thick,point_height,turn=I,pitch=0,cover='center',maxspan=None,pad=0):
 """Sample the convex footprint on box strips along its second axis."""
 r=R('z',heading); loc=r.inv().apply(parts[name])
 xy=np.unique(np.round(loc[:,:2],4),axis=0); p=xy[ConvexHull(xy).vertices]
 edges=list(pairwise([*p,p[0]])); levels=sorted(set(p[:,1]))
 segments=[]
 for a,b in pairwise(levels):
  if b-a<.01:continue
  nn=max(1,math.ceil((b-a)/split)) if (b-a)<500 else 1
  segments.extend(pairwise(np.linspace(a,b,nn+1)))
 for j,(a,b) in enumerate(segments):
  y=(a+b)/2
  hits=[v[0]+(w[0]-v[0])*(y-v[1])/(w[1]-v[1]) for v,w in edges if min(v[1],w[1])<y<max(v[1],w[1])]
  if not hits:continue
  x0,x1=min(hits),max(hits)
  ns=max(1,math.ceil((x1-x0)/maxspan)) if maxspan else 1
  for k,(c,d) in enumerate(pairwise(np.linspace(x0,x1,ns+1))):
   x=(c+d)/2
   # At shared edges the sub-centimetre vertical staggering avoids coplanar z-fighting.
   center=r.apply([x,y,point_height(x,y)-(thick/2)/math.cos(math.radians(pitch))+((j+k)%2)*.12])
   emit(f'{name}-{j}-{k}',cat,id,center,[d-c+pad,(b-a+pad)/math.cos(math.radians(pitch)),thick],r*R('x',pitch),turn)
def box(name,cat,id,heading=0,turn=I):
 r=R('z',heading); v=r.inv().apply(parts[name]); lo,hi=v.min(0),v.max(0)
 emit(name,cat,id,r.apply((lo+hi)/2),hi-lo,r,turn)

slats('courtyard_slate_paving','court',13001,0,24,29,lambda x,y:49,maxspan=740)
for n,top,t,sp in [('pale_entry_apron',39,15,34),('north_sandstone_loading_strip',43,21,32)]:
 slats(n,'approach',13001,0,sp*1.35,t,lambda x,y:top,maxspan=480)
for n in parts:
 if n.startswith(('warm_brick_screen_','warm_brick_return_')):
  box(n,'masonry',12052,0 if '_screen_' in n else 90)
box('detached_low_sandstone_bench','fixtures',12025,0,R('x',90))
box('pale_niche_shelf','fixtures',12025,0,R('x',90))
# Exact rise and length measured from the source ramp's four top corners.
r=R('z',32); loc=r.inv().apply(parts['diagonal_slit_transition_ramp'])
x0,x1=loc[:,0].min(),loc[:,0].max(); y0,y1=loc[:,1].min(),loc[:,1].max()
slope=(134.56-49)/(x1-x0); angle=math.degrees(math.atan(slope)); t=13.5
xz=np.array([(x0+x1)/2,(y0+y1)/2,(134.56+49)/2])
normal=(r*R('y',-angle)).apply([0,0,1])
emit('diagonal_slit_transition_ramp','raised',13001,r.apply(xz)-normal*t/2,
 [(x1-x0)*math.hypot(1,slope),y1-y0,t],r*R('y',-angle))
slats('raised_diagonal_slate_gallery','raised',13002,32,38,26,lambda x,y:135,R('z',90),maxspan=490)
for n in parts:
 if n.startswith('pale_arcade_post_'):
  box(n,'arcade',12005,32)
roof=R('z',32).inv().apply(parts['standing-seam_arcade_canopy'])
# Crossfall from the source canopy's actual upper plane (slope is across, not along).
sl=(roof[:,2].max()-roof[:,2].min()-29)/(roof[:,1].max()-roof[:,1].min())
intercept=roof[:,2].min()+29-sl*roof[:,1].min()
slats('standing-seam_arcade_canopy','arcade',12025,32,65,29,
 lambda x,y:intercept+sl*y,R('x',90),math.degrees(math.atan(sl)),maxspan=430)
slats('small_shade_visor','fixtures',12025,-90,70,25,lambda x,y:314,R('x',90),maxspan=420)
box('pale_small_visor_support','fixtures',12005)
assert len(ops)<=140, len(ops)
print(__import__('collections').Counter(op['fields']['assembly'] for op in ops));args.out.write_text(json.dumps({'schema':1,'base_sha256':args.base_sha256,'operations':ops},indent=2)+'\n')
print(f'{len(ops)} static native Props')
