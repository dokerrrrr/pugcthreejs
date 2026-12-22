#!/usr/bin/env python3
"""Saffron Crescent: generate a stock-only native compose recipe from the supplied OBJ."""
import argparse, json, math, os, subprocess
from functools import lru_cache
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from pugc_toolkit.mesh_library import MeshLibrary

args=argparse.ArgumentParser(description=__doc__)
args.add_argument('obj',type=Path)
args.add_argument('--meshes',type=Path,required=True)
args.add_argument('--base',type=Path,default=Path('base.json'))
args.add_argument('--recipe',type=Path,default=Path('recipe.json'))
args.add_argument('--pugc',default='pugc')
a=args.parse_args()
groups={}
for line in a.obj.read_text().splitlines():
    if line.startswith('o '):
        group=line[2:]; groups[group]=[]
    if line.startswith('v '): groups[group].append([float(x) for x in line.split()[1:4]])
groups={k:np.asarray(v) for k,v in groups.items()}

ORIGIN=np.asarray([51000.,51000.,1060.])
P_DECK=12005
P_SCREEN=16058
P_ROOF=16152
P_POST=12072
P_PIER=12005
operations=[]
deck_facing=np.asarray([[0,0,1],[1,0,0],[0,1,0]],dtype=float)
wall_facing=np.asarray([[0,-1,0],[1,0,0],[0,0,1]],dtype=float)
mesh=MeshLibrary(a.meshes)
@lru_cache
def shape(prop):
    g=mesh.geometry(prop)
    return g.vertices.min(axis=0).astype(float)*100,g.vertices.max(axis=0).astype(float)*100

def shape_native(prop,id_,assembly,center,frame,dimensions):
    """Apply a proper rotation and (positive) native local scale to an unmodified stock mesh."""
    bmin,bmax=shape(prop)
    sc=np.round(np.array(dimensions)/(bmax-bmin),2)
    assert np.all(sc>=0.1), (id_, sc)
    pivot=ORIGIN+center-frame@(sc*(bmax+bmin)/2)
    assert abs(np.linalg.det(frame)-1)<1e-9
    q=Rotation.from_matrix(frame).as_quat()
    operations.append({'op':'add','id':id_,
        'fields':{'objectId':prop,'assembly':assembly,'at_cm':pivot.round(6).tolist(),
        'rotation_xyzw':q.round(11).tolist(),'scale':sc.round(8).tolist()}})

def local_axes(deg,radial_rise=0,tangent_rise=0):
    ar=math.radians(deg)
    R=np.array([math.cos(ar),math.sin(ar),0.])
    T=np.array([-math.sin(ar),math.cos(ar),0.])
    r=R+np.array([0,0,radial_rise])
    t=T+np.array([0,0,tangent_rise])
    r/=np.linalg.norm(r)
    t-=r*(t@r);t/=np.linalg.norm(t)
    n=np.cross(r,t)
    return R,T,np.stack([r,t,n],axis=1)

def polar(v):
    return np.rad2deg(np.arctan2(v[...,1],v[...,0]))

def rib_slabs(prop,tag,assembly,breakpoints,radii,ztop,bank,rz,thickness,facing,max_arc):
    # Each tile tangent line follows a true pillared annular architecture; no embedded triangles.
    # At the entry/end quarter the left/right face falls on the source radial edge.
    inner,outer=radii
    cid=0
    for cell,(st,end) in enumerate(zip(breakpoints,breakpoints[1:])):
        centers=np.linspace(st,end,math.ceil((end-st)/max_arc)+1)
        for ix,theta in enumerate(centers):
            left=theta-centers[ix-1] if ix else 0
            right=centers[ix+1]-theta if ix<len(centers)-1 else 0
            lo=-outer*math.tan(math.radians(left/2))-(1.35 if ix else 0)
            hi= outer*math.tan(math.radians(right/2))+(1.35 if ix<len(centers)-1 else 0)
            grad=bank(theta,(inner+outer)/2,cell)
            R,T,frame=local_axes(theta,rz,grad)
            u,v=(inner+outer)/2,(lo+hi)/2
            # Recenter horizontal footprint using actual projected axes.
            width=(outer-inner)/np.linalg.norm(frame[:2,0])
            length=(hi-lo)/np.linalg.norm(frame[:2,1])
            thick=thickness/frame[2,2]
            peak_z=ztop(theta,u)+grad*v+([0.00,0.17,0.34][cid%3] if 0<ix<len(centers)-1 else 0)
            center=u*R+v*T+np.array([0.,0.,peak_z])-0.5*thick*frame[:,2]
            nominal=np.array([width,length,thick])
            shape_native(prop,f'{tag}-{cid:02}',assembly,center,frame@facing,abs(facing).T@nominal)
            cid+=1

deck=groups['curved_deck']
top_deck=lambda theta,_r:70+105*float(np.clip((theta+68)/43,0,1))
shelf_angles=[float(round(polar(deck).min(),4)),-68,-25,float(round(polar(deck).max(),4))]
rdeck=tuple(float(round(x,3)) for x in [np.min(np.linalg.norm(deck[:,:2],axis=1)),np.max(np.linalg.norm(deck[:,:2],axis=1))])
rib_slabs(P_DECK,'deck','01-Crescent-Deck',shelf_angles,rdeck,top_deck,
    lambda th,r,cell:(105/math.radians(43)/r if cell==1 else 0),0,27,deck_facing,5.35)

screen=groups['curved_sill']
lo,hi=(round(float(x),5) for x in [polar(screen).min(),polar(screen).max()])
webs=[]
for i in range(4):
    g=groups[f'screen_web_{i}']
    webs.append((round(float(polar(g).min()),5),round(float(polar(g).max()),5)))
knots=sorted(set([lo,hi,-68,-25]+[s for w in webs for s in w]))
screen_i=0
for st,end in zip(knots,knots[1:]):
    ticks=np.linspace(st,end,math.ceil((end-st)/8.20)+1)
    for left,right in zip(ticks,ticks[1:]):
        theta=(left+right)/2
        r=807
        length=2*r*math.sin(math.radians((right-left)/2))
        z0=top_deck(left,0); z1=top_deck(right,0)
        grad=(z1-z0)/length
        R,T,frame=local_axes(theta,0,grad)
        center_plan=r*math.cos(math.radians((right-left)/2))*R
        for tag,dz,h,extra in [('sill',0,38,5.3),('lintel',103,31,5.3),('web',38,65,0.0)]:
            if tag=='web' and not any(l<=theta<=u for l,u in webs): continue
            z=(z0+z1)/2+dz+h/2
            h0=h+(0.55 if tag=='web' else .2)
            nominal=np.array([28.,math.hypot(length+extra,z1-z0),h0/frame[2,2]])
            shape_native(P_SCREEN,f'{tag}-{screen_i:02}','02-Amber-Screen',
                center_plan+np.array([0,0,z]),frame@wall_facing,abs(wall_facing).T@nominal)
        screen_i+=1

roof=groups['banked_canopy']; outer=roof[2::4]; inner=roof[3::4]
assert np.max(np.abs(np.linalg.norm(outer[:,:2],axis=1)-829))<1e-4
rt=(np.linalg.norm(outer[0,:2])-np.linalg.norm(inner[0,:2]))
bank=(outer[0,2]-inner[0,2])/rt
# Solve the inventory slopes from the actual inner crown vertices, keeping radial bank separate.
g=np.linalg.lstsq(np.c_[inner[:,:2],np.ones(len(inner))], inner[:,2],rcond=None)[0]
def roof_height(th,r):
    u=math.radians(th)
    return g[0]*484*math.cos(u)+g[1]*484*math.sin(u)+g[2]+bank*(r-484)
def roof_bank(th,r,_cell):
    u=math.radians(th)
    return 484/r*(-g[0]*math.sin(u)+g[1]*math.cos(u))
angle_roof=[round(float(polar(roof).min()),5),round(float(polar(roof).max()),5)]
# This catalog item is an open container lid rather than a filled cuboid.
# First revision: pair a downward-facing crown with an upward-facing soffit.
# Their ~6 cm interior normal overlap joins the rims; centerline surfaces remain
# reference top/bottom. The lower shell is slightly recessed under the upper edge.
rib_slabs(P_ROOF,'canopy-crown','03-Banked-Canopy',angle_roof,(484,829),roof_height,roof_bank,
          bank,15,np.diag([1.,-1.,-1.]),4.9)
rib_slabs(P_ROOF,'canopy-soffit','03-Banked-Canopy',angle_roof,(485.2,827.8),
          lambda th,r:roof_height(th,r)-9,roof_bank,
          bank,15,np.eye(3),4.9)

for family,n,prop,assembly in [('base_pier',7,P_PIER,'04-Limestone-Piers'),
                                ('canopy_post',4,P_POST,'05-Charcoal-Posts')]:
    for j in range(n):
        g=groups[f'{family}_{j}']; b0=g.min(axis=0); b1=g.max(axis=0)
        if family=='canopy_post':
            b0[2]-=0.6
            b1[2]+=1.2  # actual crown has cosmetic shell corrugation; support reaches underside.
        else:
            b0[2]-=2.0  # buried tolerance at the actual measured fixed site
            b0[:2]+=2.0; b1[:2]-=2.0  # square chamfered native pier, match mean round footprint
            b1[2]+=.8
        r=Rotation.from_euler('z',17+23*j,degrees=True).as_matrix()
        shape_native(prop,f'{family}-{j:02}',assembly,(b0+b1)/2,r,b1-b0)

assert len(operations)<=155
base=json.loads(subprocess.check_output([a.pugc,'--json','inspect',str(a.base)]))['data']
checks=[]
for item in [operations[0],operations[-1]]:
    checks.append(dict(id='measured-'+item['id'],type='position',instance=item['id'],
       expected_cm=item['fields']['at_cm'],tolerance_cm=.02))
a.recipe.write_text(json.dumps(dict(schema=1,base_sha256=base['project_sha256'],
                 operations=operations,checks=checks),indent=2)+'\n')
print(len(operations),'stock placements')
