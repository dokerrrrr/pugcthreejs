#!/usr/bin/env python3
"""Trial A: manually decomposed stock architecture. No imported mesh is passed to compose."""
from pathlib import Path
import argparse, math, json, subprocess, hashlib

ARGS=argparse.ArgumentParser()
ARGS.add_argument("--pugc", required=True)
ARGS.add_argument("--base", required=True)
ARGS.add_argument("--meshes", required=True)
ARGS.add_argument("--style", choices=['stone','pale','pale-metal','pale-slate'], default='pale-slate')
ARGS.add_argument("--out", required=True)
args=ARGS.parse_args()
inspect=json.loads(subprocess.check_output([args.pugc,"--json","inspect",args.base,"--summary"]))
assert inspect['status']=='ok' and inspect['data']['matches']==0
base_sha=inspect['data']['project_sha256']
with open(args.meshes,'rb') as f:
    mesh_sha=hashlib.file_digest(f,'sha256').hexdigest()
origin=(51000.,51000.,1060.)

# Native pivot-relative measurements came from 'pugc asset --meshes', not catalog nominal sizes.
assets = {
    12059: ((-1.1612550355494,1.04746278375,-300.0),(498.8395690918,36.61440014839,167.4095749855)),
    13001: ((0.,-1000.,0.),(1000.,0.,20.000000298)),
    13010: ((-1802.6250839233,-1956.6535949707,-100.0015616417),(1802.6250839233,2000.,0.)),
    13004: ((-598.6921310425,-229.8753499985,-.0000076294),(603.2645225525,229.8753023148,10.0000306964)),
    16200: ((-50.,-50.,-50.),(50.,50.,50.)),
    16042: ((-87.80235052,-87.80235052,-.3916320857),(87.802362442,87.802362442,175.3180742264)),
    12066: ((3.917061165,-15.24454653,-49.999797345),(310.2945327759,20.480674506,206.0661792755)),
}
operations=[]
checks=[]
actual={}

def xyz(relative):
    return [round(a+b,7) for a,b in zip(origin,relative)]

def roll_yaw(v, roll, yaw):
    x,y,z=v
    r,t=math.radians(roll),math.radians(yaw)
    y,z=math.cos(r)*y-math.sin(r)*z,math.sin(r)*y+math.cos(r)*z
    return (math.cos(t)*x-math.sin(t)*y, math.sin(t)*x+math.cos(t)*y,z)

def scale_for(d, span):
    return max(.10, round(d/span,2))

def put(name, oid, section, center, span_native_axes, yaw=0., roll=0., z_fit_center=None):
    lo,hi=assets[oid]
    span=[b-a for a,b in zip(lo,hi)]
    scale=[scale_for(a,b) for a,b in zip(span_native_axes,span)]
    assert min(scale)>=.1
    dimensions=[a*b for a,b in zip(span,scale)]
    center=list(center)
    if z_fit_center is not None:
        elevation,rel=z_fit_center
        vertical_axis=2 if not roll else 1
        center[2]=elevation+rel*dimensions[vertical_axis]*.5
    rc=roll_yaw([(a+b)*s*.5 for a,b,s in zip(lo,hi,scale)],roll,yaw)
    t,r=math.radians(yaw)/2,math.radians(roll)/2
    quaternion=[math.cos(t)*math.sin(r),math.sin(t)*math.sin(r),math.sin(t)*math.cos(r),math.cos(t)*math.cos(r)]
    args = {"objectId":oid,"assembly":"Meridian Gallery","role":section,
            "at_cm":xyz([a-b for a,b in zip(center,rc)]),"scale":scale}
    if roll:
        args["rotation_xyzw"]=[round(v,12) for v in quaternion]
    else:
        args["yaw_deg"]=yaw
    operations.append({"op":"add","id":name,"fields":args})
    actual[name]=(center,dimensions)

def brick(name,section,xy,length,height,z,z_edge=1,yaw=0.):
    put(name,12059,section,(*xy,0.),(length,32.,height),yaw,z_fit_center=(z,z_edge))

def clear(name,a,b):
    checks.append(dict(id=name,type="clear_volume",min_cm=xyz(a),max_cm=xyz(b),mesh_sha256=mesh_sha))

def support(name,part,on,z):
    checks.append(dict(id=name,type="rests_on",instance=part,on=[on],tolerance_cm=1.2,
                       surface_z_range_cm=[origin[2]+z-1,origin[2]+z+1],
                       mesh_sha256=mesh_sha,details=True))

# Preserve the lower floor at reference elevation rather than raising the
# complete scene to hide terrain variation. The terrace is a separate plane.
plinth_id=16042 if args.style.startswith('pale') else 13010
put("court-plinth",plinth_id,"paving",(-310.,-1.,0.),(1000.,672.,22.),z_fit_center=(0.,-1))
put("wing-terrace",plinth_id,"paving",(551.39,190.21,0.),(738.59,474.18,24.),28.,z_fit_center=(72.,-1))
for n,c,w,h in ((1,(137.,-29.5),39.7,18.),(2,(172.44,-10.89),40.7,36.),(3,(207.56,7.89),40.7,54.)):
    put(f"connector-step-{n}",16042,"three separate stair treads",(*c,0.),(206.,w,h),
        yaw=-62.,z_fit_center=(h,-1))

# Regular terracotta masonry. Place each actual box individually and keep
# lintels/sills as independent solids instead of using a false facade.
put("gallery-roof",16200,"graphite arcade roof",(-500.,-3.5,334.5),(620.,677.,29.))
put("west-wall",12059,"terracotta end wall",(-774.5,-3.,0.),(566.,29.,322.),90.,z_fit_center=(0.,1))
for i,(x,w) in enumerate(((-722.5,75.),(-464.,82.),(-249.5,91.)),1):
    brick(f"front-pier-{i}","arcade masonry pier",(x,-302.),w,320.,0.)
brick("front-head","arcade spandrel",(-482.,-302.),556.,84.,236.)
brick("rear-sill","three-slot screen sill",(-322.,296.),876.,158.,155.,-1.)
brick("rear-lintel","three-slot screen lintel",(-322.,296.),876.,99.,221.)
for i,(x,w) in enumerate(((-727.5,65.),(-528.,43.),(-341.5,53.),(-24.5,281.)),1):
    brick(f"rear-divider-{i}","three-slot screen divider",(x,296.),w,69.,153.5)

# Wing, following the prescribed 28° plan and 9° cross-slope.
# A true rectangular rotated slab only differs at the edges from the
# reference's sheared vertical side faces (approximately 2.2 cm).
roll=9.0
canopy_center=(625.888535,230.08314,372.)
canopy_depth=376./math.cos(math.radians(roll))
put("wing-roof",16200,"sloped canopy",canopy_center,(570.,canopy_depth,27.65),28.,roll)
for i,(x,y,h) in enumerate(((474.63343,-17.961,264.5591),(335.66984,243.39149,311.4409),
                           (871.95985,193.30121,264.5591),(732.99626,454.65370,311.4409)),1):
    # Square stock dark posts. Crown overlaps the slope at low edges while
    # remaining above the centreline roof underside to avoid a daylight seam.
    put(f"wing-post-{i}",16200,"slender canopy post",(x,y,0.),(34.,34.,h+3.0),28.,z_fit_center=(72.,1.))
    support(f"post-{i}-contacts-deck",f"wing-post-{i}","wing-terrace",72.)
if args.style=='pale-metal':
    # Real thin corrugation used only as the exposed upper roofing skin.
    # Holds a shadow line inside the charcoal fascia and never fills an opening.
    ux=(math.cos(math.radians(28.)),math.sin(math.radians(28.)),0.)
    uy=roll_yaw((0.,1.,0.),roll,28.)
    normal=roll_yaw((0.,0.,1.),roll,28.)
    for row,v in enumerate((-92.5,92.5),1):
        for col,u in enumerate((-139.5,139.5),1):
            c=tuple(canopy_center[i]+u*ux[i]+v*uy[i]+16.25*normal[i] for i in range(3))
            put(f"wing-seam-{row}-{col}",12066,"cool corrugated roof skin",c,(279.,3.6,184.5),28.,roll+90.)

elif args.style=='pale-slate':
    normal=roll_yaw((0.,0.,1.),roll,28.)
    c=tuple(canopy_center[i]+14.6*normal[i] for i in range(3))
    put("wing-slate-skin",13004,"continuous cool mineral canopy surface",c,(560.,canopy_depth-6.,1.1),28.,roll)

clear("front-west-opening",(-682.,-327.,3.),(-508.,-275.,233.))
clear("front-east-opening",(-419.,-327.,3.),(-298.,-275.,233.))
for i,(a,b) in enumerate(((-692.,-553.1),(-502.9,-371.),(-311.,-169.)),1):
    clear(f"rear-slot-{i}",(a,274.,158.),(b,318.,217.))
checks.append(dict(id="overhead-west-gallery",type="overhead",ids=["gallery-roof"],
                   points_cm=[xyz((-625.,-270.,0.)),xyz((-625.,265.,0.))],
                   width_cm=115.,height_range_cm=[317.,350.],min_fraction=1.,step_cm=40.,mesh_sha256=mesh_sha))
checks.append(dict(id="overhead-wing-slope",type="overhead",ids=["wing-roof"],
                   points_cm=[xyz((404.,112.,72.)),xyz((842.,344.,72.))],
                   width_cm=120.,height_range_cm=[268.,308.],min_fraction=1.,step_cm=40.,mesh_sha256=mesh_sha))
assert len(operations) <=100 and len({o["id"] for o in operations})==len(operations)
Path(args.out).write_text(json.dumps(dict(schema=1,base_sha256=base_sha,operations=operations,checks=checks),
                                    ensure_ascii=False,separators=(',',':'))+'\n',encoding='utf-8')
