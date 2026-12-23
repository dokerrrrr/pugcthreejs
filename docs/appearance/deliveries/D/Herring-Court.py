#!/usr/bin/env python3
"""Herring Court final: fixed site, material-aware native assembly from the D public reference."""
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
P.add_argument('--out',type=Path,default=Path('Herring-Court.recipe.json'))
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
def emit(name,cat,id,center_w,extent,rot=I,turn=I,anchor=None,selection=None):
 """extent in the panel axes; turn aligns native axes into panel axes."""
 b=np.array(json.loads((args.stock/f'{id}.json').read_text())['data']['bounds_cm'])
 if selection is not None: b=np.array(selection)
 dims=(b[1]-b[0]); turn_axes=abs(turn.as_matrix()).round(6)
 assert (turn_axes.sum(axis=0)==1).all()
 scale=np.maximum(.10,np.ceil((turn_axes.T@extent)/dims*100-1e-7)/100)
 assert scale.max()<=3., (name, scale)
 final=rot*turn
 pivot=O+center_w-final.apply(((b[0]+b[1])/2 if anchor is None else anchor)*scale)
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

def layered(name,cat,id,heading,thick,point_height,turn=I,pitch=0,grid=(1200,425),edge_step=38,underlay=0):
 """Large near-native UV rectangles inside each footprint; separate cropped-looking edge fillers.
 Mirroring the stock model is neither required nor used. Adjacent faces overlap by tiny sub-centimetre steps.
 """
 r=R('z',heading); loc=r.inv().apply(parts[name])
 xy=np.unique(np.round(loc[:,:2],4),axis=0); p=xy[ConvexHull(xy).vertices]
 edges=list(pairwise([*p,p[0]])); levels=sorted(set(p[:,1]))
 # Intersect horizontal lines in each open interval and compute common body.
 def extent(y):
  hits=[v[0]+(w[0]-v[0])*(y-v[1])/(w[1]-v[1]) for v,w in edges if min(v[1],w[1])<=y<=max(v[1],w[1]) and abs(v[1]-w[1])>1e-5]
  return min(hits), max(hits)
 lo,hi=levels[0],levels[-1]
 C0=max(extent(y)[0] for y in levels); C1=min(extent(y)[1] for y in levels)
 size=np.array(json.loads((args.stock/f'{id}.json').read_text())['data']['bounds_cm'])
 md=abs(turn.as_matrix()).round(6)@(size[1]-size[0])*.10
 slope=math.radians(pitch)
 serial=0
 def grid_cut(x0,x1,a,b,zslack=0,edge=None):
  nonlocal serial
  if x1-x0<.06 or b-a<.06:return
  for xlo,xhi in pairwise(np.linspace(x0,x1,max(1,math.ceil((x1-x0)/grid[0]))+1)):
   if xhi-xlo<md[0]:
    if edge=='left': xhi=xlo+md[0]
    elif edge=='right': xlo=xhi-md[0]
   for ylo,yhi in pairwise(np.linspace(a,b,max(1,math.ceil((b-a)/grid[1]))+1)):
    x,y=(xlo+xhi)/2,(ylo+yhi)/2
    w,h=xhi-xlo,yhi-ylo
    z=point_height(x,y)-(thick/2)/math.cos(slope)+zslack+(serial%2)*.16
    emit(f'{name}-{serial:02d}',cat,id,r.apply([x,y,z]),[w+.35,(h+.35)/math.cos(slope),thick],r*R('x',pitch),turn)
    serial+=1
 if C1-C0<25:
  for a,b in pairwise(levels):
   for q,v in pairwise(np.linspace(a,b,max(1,math.ceil((b-a)/edge_step))+1)):
    x0,x1=extent((q+v)/2);grid_cut(x0,x1,q,v)
  return
 grid_cut(C0,C1,lo,hi)
 for a,b in pairwise(levels):
  b0,b1=extent((2*a+b)/3);c0,c1=extent((a+2*b)/3)
  widths=(abs(b0-c0),abs(b1-c1))
  steps=max(1,math.ceil((b-a)/edge_step)) if max(widths)>.08 else 1
  for q,v in pairwise(np.linspace(a,b,steps+1)):
   x0,x1=extent((q+v)/2)
   if x0<C0-.3: grid_cut(x0,C0+2,q,v,-.45,edge='left')
   if x1>C1+.3: grid_cut(C1-2,x1,q,v,-.45,edge='right')


# Planar courses. The ordinary stock UVs follow the yard axes and are turned with
# the gallery and ramp. Each slab overlaps its neighbour past the bevel.
def courses(n,cat,oid,heading,thick,height,maxxy,step,turn=I):
 r=R('z',heading); v=r.inv().apply(parts[n]); xy=np.unique(np.round(v[:,:2],4),axis=0)
 q=xy[ConvexHull(xy).vertices]; edges=list(pairwise([*q,q[0]])); lev=sorted(set(q[:,1]))
 def span(y):
  hits=[a[0]+(b[0]-a[0])*(y-a[1])/(b[1]-a[1]) for a,b in edges if min(a[1],b[1])<=y<=max(a[1],b[1]) and abs(b[1]-a[1])>1e-5]
  return min(hits),max(hits)
 left=max(span(y)[0] for y in lev); right=min(span(y)[1] for y in lev)
 serial=0
 def rect(x0,x1,y0,y1,edge=False):
  nonlocal serial
  if x1-x0<2:return
  for a,b in pairwise(np.linspace(x0,x1,max(1,math.ceil((x1-x0)/maxxy[0]))+1)):
   for c,d in pairwise(np.linspace(y0,y1,max(1,math.ceil((y1-y0)/maxxy[1]))+1)):
    if oid==13003: pad=(max(5.4,(b-a)*.027),max(7.,(d-c)*.020))
    elif oid==13009: pad=(3.5,3.5) # plaster floor's outer trim is acceptable
    else: pad=(2.,2.)
    if edge:
     # Narrow filler can be minimally scaled, but must extend IN over the body,
     # never out beyond the sloping side merely to satisfy a scale minimum.
     md=abs(turn.as_matrix()).round(5) @ np.diff(np.array(json.loads((args.stock/f'{oid}.json').read_text())['data']['bounds_cm']),axis=0)[0]*.10
     m=max(0,md[0]-(b-a+pad[0]))
     if edge=='left': b+=m
     else: a-=m
    emit(f'{n}-{serial:02d}',cat,oid,r.apply([(a+b)/2,(c+d)/2,height-thick/2-(.3 if edge else 0)+(serial%19)*.024]),[b-a+pad[0],d-c+pad[1],thick],r,turn)
    serial+=1
 rect(left,right,lev[0],lev[-1])
 for a,b in pairwise(lev):
  s,t=span((2*a+b)/3),span((a+2*b)/3)
  count=max(1,math.ceil((b-a)/step)) if max(abs(s[0]-t[0]),abs(s[1]-t[1]))>.05 else 1
  for c,d in pairwise(np.linspace(a,b,count+1)):
   x0,x1=span((c+d)/2)
   if x0<left-2: rect(x0,left+5,c,d,'left')
   if x1>right+2: rect(right-5,x1,c,d,'right')

courses('courtyard_slate_paving','court',13003,0,18,49,(455,325),39,R('z',90))
for n,z,t in [('pale_entry_apron',39,15),('north_sandstone_loading_strip',43,21)]:
 courses(n,'approach',13009,0,t,z,(650,180),35,R('z',90))
for n in parts:
 if n.startswith(('warm_brick_screen_','warm_brick_return_')):
  heading=0 if '_screen_' in n else 90
  if n.endswith('lintel'):
   r=R('z',heading); v=r.inv().apply(parts[n]); lo,hi=v.min(0),v.max(0)
   for i,(xl,xh) in enumerate(pairwise(np.linspace(lo[0],hi[0],math.ceil((hi-lo)[0]/480)+1))):
    c=(lo+hi)/2;c[0]=(xl+xh)/2
    emit(f'{n}-{i}','masonry',12059,r.apply(c),[xh-xl+.3,hi[1]-lo[1],hi[2]-lo[2]],r)
  else: box(n,'masonry',12059,heading)
box('detached_low_sandstone_bench','fixtures',13009,0,R('z',90))
box('pale_niche_shelf','fixtures',13009,0,R('z',90))

# Use the reference's measured incline, leaving complementary overlap at both
# landings. Evaluate the finished native surface, not just centreline intent.
r=R('z',32); loc=r.inv().apply(parts['diagonal_slit_transition_ramp'])
x0,x1=loc[:,0].min(),loc[:,0].max(); y0,y1=loc[:,1].min(),loc[:,1].max()
slope=(134.56-49)/(x1-x0); angle=math.degrees(math.atan(slope)); t=14.
xz=np.array([(x0+x1)/2,(y0+y1)/2,(134.56+49)/2])
normal=(r*R('y',-angle)).apply([0,0,1])
emit('diagonal_slit_transition_ramp','raised',13003,r.apply(xz)-normal*t/2,
 [(x1-x0+10)*math.hypot(1,slope),y1-y0+6,t],r*R('y',-angle),R('z',90))
courses('raised_diagonal_slate_gallery','raised',13003,32,18,135,(430,300),45,R('z',90))
for n in parts:
 if n.startswith('pale_arcade_post_'):
  box(n,'arcade',12005,32)
# Measured crossfall. The roof is continuous: solid fascia below a turned stock
# metal panel. 12065 is the intact version; align its sheet, not the fence frame.
n='standing-seam_arcade_canopy'
r=R('z',32); v=r.inv().apply(parts[n]); xy=np.unique(np.round(v[:,:2],4),axis=0)
q=xy[ConvexHull(xy).vertices]; ed=list(pairwise([*q,q[0]])); lev=sorted(set(q[:,1]))
sl=(v[:,2].max()-v[:,2].min()-29)/(v[:,1].max()-v[:,1].min())
z0=v[:,2].min()+29-sl*v[:,1].min()
pitch=math.atan(sl); tilt=R('x',math.degrees(pitch)); rot=r*tilt
def span(y):
 hits=[a[0]+(b[0]-a[0])*(y-a[1])/(b[1]-a[1]) for a,b in ed if min(a[1],b[1])<=y<=max(a[1],b[1]) and abs(b[1]-a[1])>1e-5]
 return min(hits),max(hits)
mid=(lev[0]+lev[-1])/2
roofidx=0
def roof_rect(a,b,c,d,top=False):
 global roofidx
 if b-a<3:return
 mx=425 if top else 294
 for x0,x1 in pairwise(np.linspace(a,b,max(1,math.ceil((b-a)/mx))+1)):
  for y0,y1 in pairwise(np.linspace(c,d,max(1,math.ceil((d-c)/(240 if top else 270)))+1)):
   x,y=(x0+x1)/2, (y0+y1)/2
   base=np.array([x,y,z0+sl*y])
   w,h=x1-x0,(y1-y0)/math.cos(pitch)
   if top:
    frame=I if y<mid else R('z',180)
    face=[[-.43,-5.56,9.37],[300.18,4.72,201.31]]
    anchor=np.mean(face,axis=0);anchor[1]=4.72 + (roofidx%17)*.18
    emit(f'{n}-skin-{roofidx:02d}','arcade',12065,r.apply(base),[w+4.0,h+3.0,11.],rot,frame*R('x',90),anchor,face)
   else:
    # A continuous dark underside contacts all posts; panel bearers sit inside.
    emit(f'{n}-fascia-{roofidx:02d}','arcade',16200,r.apply(base+tilt.apply([0,0,-21.2-(roofidx%13)*.024])),[w+2.4,h+2.3,16.2],rot)
   roofidx+=1
right=min(span(y)[1] for y in lev)
left=max(span(y)[0] for y in lev)
for aa,bb in [(lev[0],mid),(mid,lev[-1])]:
 roof_rect(left,right,aa,bb)
 roof_rect(left+1.,right+.1,aa+1. if aa==lev[0] else aa,bb-1. if bb==lev[-1] else bb,True)
for a,b in pairwise(lev):
 for c,d in pairwise(np.linspace(a,b,max(1,math.ceil((b-a)/48))+1)):
  x=span((c+d)/2)[1]
  if x>right+3:
   roof_rect(right-2,x,c,d)
   if x-right>26:roof_rect(right-4,x-3,c,d,True)
# A dark quiet visor, compact full-thickness modules retaining the open return.
slats('small_shade_visor','fixtures',16200,0,155,25,lambda x,y:314,maxspan=282,pad=1.5)
box('pale_small_visor_support','fixtures',12005)
assert len(ops)<=140, len(ops)
print(__import__('collections').Counter(op['fields']['assembly'] for op in ops));args.out.write_text(json.dumps({'schema':1,'base_sha256':args.base_sha256,'operations':ops},indent=2)+'\n')
print(f'{len(ops)} static native Props')
