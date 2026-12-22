"""Replay this first native map. See README.md. Only stock static prop IDs are permitted."""
import argparse, os, json, hashlib, shutil, subprocess, sys
from pathlib import Path
from collections import defaultdict
import numpy as np
from scipy.spatial.transform import Rotation
from pugc_toolkit.mesh_library import MeshLibrary

HERE=Path(__file__).resolve().parent; origin=np.array([51000.,51000.,1060.])
parser=argparse.ArgumentParser()
parser.add_argument('--inputs',required=True,type=Path,help='Original B packet, with reference.obj, reference.mtl and reference.glb'); parser.add_argument('--base',type=Path,default=HERE/'base.json'); parser.add_argument('--out',required=True,type=Path);parser.add_argument('--assets',required=True,type=Path)
parser.add_argument('--pugc',default=os.environ.get('PUGC',shutil.which('pugc') or 'pugc'))
parser.add_argument('--render',action='store_true');parser.add_argument('--chromium',default=os.environ.get('CHROMIUM',shutil.which('chromium') or 'chromium'))
args=parser.parse_args(); S=args.inputs.resolve(); O=args.out.resolve(); assets=args.assets.resolve(); CLI=args.pugc
E=O/'evidence';V=O/'views';E.mkdir(parents=True,exist_ok=True);V.mkdir(exist_ok=True);O.mkdir(parents=True,exist_ok=True)
mesh=assets/'ugc_meshes_all.zip';textures=assets/'PUGC_Textures_Ready.zip';island=assets/'mod_main_level.glb';base=args.base.resolve(); M=O/'Floating-Planes.pugc';ref=O/'reference-game.json'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def jsonout(p,d):Path(p).write_text(json.dumps(d,indent=2,ensure_ascii=False)+'\n')
def call(name,*argv):
 cmd=[CLI,'--json',*map(str,argv)];p=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 try:x=json.loads(p.stdout)
 except ValueError:raise RuntimeError(f'{name}: {p.stderr[:3000]} / {p.stdout[:2000]}')
 jsonout(E/(name+'.json'),x)
 if p.returncode or x['status']!='ok': print(f'{name}:',p.returncode,str(x)[:7500],file=sys.stderr);raise RuntimeError(name)
 return x['data']
r=call('reference-obj','reference','import',S/'reference.obj','--out',ref,'--up','Z','--unit-cm','1','--origin-cm',*origin)
refglb=O/'reference-game-glb.json';rg=call('reference-glb','reference','import',S/'reference.glb','--out',refglb,'--origin-cm',*origin)
assert (r['part_count'],r['triangles'])==(rg['part_count'],rg['triangles'])==(40,480)
assert np.max(np.abs(np.array(r['bounds_cm'])-rg['bounds_cm']))<.001
p=call('reference-show','reference','show',ref,'--limit',100)['parts'];refparts={v['name']:np.array(v['bounds_cm']) for v in p}
call('ref-show-tread','reference','show',ref,'--part','r00016')
for label,axis,at in [('section-floor-roof','Z',[51000,51100]),('section-west-opening','Y',[50000,1360]),('section-frame-axes','X',[50614,1380]),('section-stair','Y',[50320,1148])]:
 call(label,'reference','probe',ref,'--axis',axis,'--at',*at)
call('reference-view','reference','view',ref,'--size',336,'--out',V/'reference-command.png')
choices=[('floor','r00001',[12049,13001,13011,12048]),('roof','r00002',[16201,13001,16042]),('main-post','r00004',[12005,12072,12039]),('mullion','r00025',[12039,12072,12068]),('tread','r00016',[12049,12067,13003])]
for name,part,ids in choices:
 call('fit-'+name,'reference','fit',ref,'--part',part,'--ids',*ids,'--meshes',mesh,'--limit',len(ids))
call('island-sampling','area','49770','49765','52254','51524','--samples','40','--base-level',island,'--offline')
bh=call('inspect-base','inspect',base)['project_sha256']
stock={12049,12005,12039,16201}
for i in sorted(stock):
 a=call('asset-'+str(i),'asset',i,'--meshes',mesh,'--textures',textures,'--binding-policy','strict')
 assert a['type']=='Prop' and a['mesh_available'] and all(q['texture_available'] for q in a['materials'])
def roundv(x): return np.round(np.asarray(x,dtype=float),7).tolist()
def scaled(v):return np.round(v,2)
def ry(d):return Rotation.from_euler('y',d,degrees=True)
def rx(d):return Rotation.from_euler('x',d,degrees=True)
def rz(d):return Rotation.from_euler('z',d,degrees=True)
def distribute(total,n):
 q,r=divmod(round(total*100),n)
 return [(q+(j<r))*.01 for j in range(n)]
ops=[]; checks=[]; groups=defaultdict(list); details=[]
lib=MeshLibrary(mesh)
loc={i:lib.geometry(i).vertices.astype(float)*100 for i in stock}
bnds={i:np.array([v.min(0),v.max(0)]) for i,v in loc.items()}
def corners(bb):return np.array([[x,y,z] for x in bb[:,0] for y in bb[:,1] for z in bb[:,2]])
def add(name,src,oid,R,scale,target,anchor=None):
 scale=scaled(scale);assert np.min(scale)>=.09999
 mn,mx=bnds[oid];a=(mn+mx)/2 if anchor is None else anchor
 trans=np.asarray(target)-R.apply(a*scale)
 ops.append({'op':'add','id':name,'fields':{'objectId':oid,'assembly':'floating-planes','at_cm':roundv(trans),'rotation_xyzw':roundv(R.as_quat()),'scale':roundv(scale)}})
 groups[src].append(name);details.append(dict(id=name,source=src,objectId=oid))
# Warm cement columns are laid on their sides. Join their capped ends internally, keeping
# long surfaces and plain cut outer ends. Size from the continuous shaft, not the oversized cap.
cp=loc[12049]; b=bnds[12049]; near=cp[cp[:,2]<b[0,2]+.1]; shaftmin=near.min(0);shaftmax=near.max(0)
shaftmid=(shaftmin+shaftmax)/2; core=shaftmax-shaftmin; full=b[1]-b[0];ash=shaftmid.copy();ash[2]=b[:,2].mean()
for src,rows in [('upper_plane',8),('offset_lower_plane',7)]:
 lo,hi=refparts[src];size=hi-lo;center=(lo+hi)/2
 xs=distribute(size[0]/full[2],2);ys=distribute(size[1]/core[1],rows);zs=scaled(size[2]/core[0])
 y=center[1]-sum(ys)*core[1]/2
 for j,sy in enumerate(ys):
  x=center[0]-sum(xs)*full[2]/2
  for k,sx in enumerate(xs):
   # Dressed sides remain visible; physical ends touch at the center, no hidden one-sided sheet.
   rot=rz(0 if k==0 else 180)*ry(90)
   add(f'{src}-course-{j+1:02d}-{k+1}',src,12049,rot,[zs,sy,sx],[x+sx*full[2]/2,y+sy*core[1]/2,center[2]+.045*(j%3)],ash)
   x+=sx*full[2]
  y+=sy*core[1]
# The two stairs are nine separately fitted solid treads; no fill, ramp or block under them.
for src,bb in refparts.items():
 if 'tread' not in src:continue
 lo,hi=bb;s=hi-lo
 add(src,src,12049,ry(90),[s[2]/core[0],s[1]/core[1],s[0]/full[2]],bb.mean(0),ash)
# Eight freestanding tall columns and four lower terrace feet, accurately using their native off-center pivots.
for src,bb in refparts.items():
 if not src.startswith(('column_','lower_post_')):continue
 add(src,src,12005,rz(0),(bb[1]-bb[0])/(bnds[12005][1]-bnds[12005][0]),bb.mean(0))
# The smooth blue-gray principal shaft is 40.4 cm square, whereas the small stock collars reach 48.6 cm.
# Fit the shaft to the source openings; allow minor collars and tuck both ends under the planes.
for src,bb in refparts.items():
 if not src.startswith(('frame_','east_return_')):continue
 s=bb[1]-bb[0];rot=rz(0);zheight=s[2]+3.
 add(src,src,12039,rot,[s[0]/40.4,s[1]/40.4,zheight/np.ptp(loc[12039],axis=0)[2]],bb.mean(0))
# Two real back-to-back steel stock panels in each strip: every outward broad face is neutral
# galvanized trim, not signage; actual fascia closures conceal the colored sides from ALL directions.
src='roof_plane';bb=refparts[src];lo,hi=bb;mid=bb.mean(0);W=hi-lo
pb=bnds[16201];pd=pb[1]-pb[0]; sx=1.01;sy1=.97;sy2=.98;sz=1.37
for k in range(2):
 y=mid[1]+(k-.5)*pd[2]*sz
 for label,rot,sy,z in [('soffit',rx(90),sy1,lo[2]),('top',rx(-90),sy2,hi[2])]:
  # local -Y is the genuine plain industrial trim. Anchor that face on its external plane.
  anc=pb.mean(0);anc[1]=pb[0,1]
  add(f'roof-{label}-{k+1}',src,16201,rot,[sx,sy,sz],[mid[0],y,z],anc)
# Four independent solid edge members. Meet each pair of normally open native tails at its center.
# Their canted, capped ends and faint arrises are visible, not graphic strips on a camera-facing plane.
edge=bnds[12005];dim=edge[1]-edge[0]
for d,axislong,across,mid_trans,thick,span in [('south',0,1,lo[1]+5.8,12.32,W[0]),('north',0,1,hi[1]-5.8,12.32,W[0]),('west',1,0,lo[0]+6.8,14.1,W[1]),('east',1,0,hi[0]-6.8,14.1,W[1])]:
 sc=distribute(span/dim[2],2); cursor=mid[axislong]-sum(sc)*dim[2]/2
 for k,s in enumerate(sc):
  target=mid.copy();target[axislong]=cursor+dim[2]*s/2;target[across]=mid_trans;target[2]+=.13 if axislong else -.13
  az=(180 if k==0 else 0)+(90 if axislong else 0)
  add(f'roof-fascia-{d}-{k+1}',src,12005,rz(az)*ry(90),[W[2]/dim[0],thick/dim[1],s],target)
  cursor+=s*dim[2]
assert len(groups)==40 and len(ops)<=130
# Independent mesh/read-back checks. Tolerances reflect actual small stock coping/collars, never raw pivots.
for src,ids in groups.items():
 tol=6.5 if src in ('upper_plane','offset_lower_plane') else 4.3 if 'tread' in src else 3 if src.startswith(('frame','east')) else 2.3
 checks.append({'id':'bounds-'+src,'type':'bounds','ids':ids,'expected_cm':roundv(refparts[src]),'tolerance_cm':tol})
def empty(name,lower,upper):
 checks.append({'id':name,'type':'clear_volume','min_cm':roundv(origin+lower),'max_cm':roundv(origin+upper)})
empty('open-west-terrace',[-1065,-377,161],[-450,470,485])
empty('open-underside-upper',[-1090,-370,12],[1238,470,104])
empty('open-underside-lower',[-1115,-1050,9],[435,-440,41])
empty('open-through-enclosure',[-100,-390,160],[94,478,489])
empty('empty-between-south-post-bays',[-789,-428,158],[-459,-398,482])
# Slits between successive floating treads, including their actual full-width central portion.
for key in ['lower','upper']:
 seq=[(name,bb) for name,bb in refparts.items() if name.startswith(key+'_tread')]
 seq.sort()
 for n,((_,a),(_,b)) in enumerate(zip(seq,seq[1:])):
  ymin=a[1,1]-3; ymax=b[0,1]+3; x0=a[0,0]+9;x1=a[1,0]-9; z0=a[1,2]+2.;z1=b[0,2]-2.
  checks.append({'id':f'open-{key}-riser-{n+1}','type':'clear_volume','min_cm':roundv([x0,ymin,z0]),'max_cm':roundv([x1,ymax,z1])})
assert len(checks)==52
recipe=O/'recipe.json';chk=O/'checks.json';jsonout(recipe,dict(schema=1,base_sha256=bh,operations=ops,checks=checks));jsonout(chk,dict(schema=1,checks=checks));jsonout(E/'native-part-index.json',details)
pr=call('compose-preview','compose',base,recipe,'--meshes',mesh,'--base-level',island,'--allowed-ids',*sorted(stock))
print('Preview:',str(pr)[:430],flush=True)
saved=call('compose-publish','compose',base,recipe,'--meshes',mesh,'--base-level',island,'--allowed-ids',*sorted(stock),'--expect-pugc-sha256',pr['pugc_sha256'],'--out',M)
assert pr['pugc_sha256']==saved['pugc_sha256']==sha(M)
rs=call('release','release-status',M)
pair=rs.get('pair_sha256') or rs.get('pair',{}).get('pair_sha256')
assert pair,rs
val=call('validate','validate',M,'--strict-scale','--expect-pair-sha256',pair,'--allowed-ids',*sorted(stock))
v=call('verify','verify',M,chk,'--strict-scale','--expect-pair-sha256',pair,'--meshes',mesh,'--base-level',island,'--allowed-ids',*sorted(stock))
readback=O/'readback-project.json';call('readback','import',M,readback,'--expect-pair-sha256',pair)
rb=json.loads(readback.read_text());srcbase=json.loads(base.read_text())
assert rb['game']==srcbase['game'],(rb['game'],srcbase['game'])
assert len(rb['instances'])==len(ops) and all(i['objectId'] in stock for i in rb['instances'])
assert {i['id'] for i in rb['instances']}=={i['id'] for i in ops}
df=call('reference-compare','reference','compare',ref,M,'--assembly','floating-planes','--meshes',mesh,'--size','320','--tolerance-cm','15','--out',V/'reference-compare.png')
print('Native',len(ops),'placements;',len(checks),'checks; map',sha(M),'pair',pair,flush=True)
if args.render:
 cameras=[('terrace-approach',[-1850,-3490,1670],[50,-350,222],32),
          ('open-bays',[2320,-3740,1130],[110,-350,214],31),
          ('frame-rhythm',[2530,2850,880],[75,-72,265],28),
          ('low-approach',[-1720,-2445,445],[30,-224,197],42),
          ('entry-eye-170cm',[-1420,-2370,170],[-85,-225,224],50)]
 for label,eye,target,fov in cameras:
  call('render-'+label,'preview',M,'--mode','textured','--style','presentation','--binding-policy','strict','--meshes',mesh,'--textures',textures,'--base-level',island,'--offline','--chromium',args.chromium,'--eye-cm',*roundv(origin+eye),'--target-cm',*roundv(origin+target),'--fov-deg',fov,'--clip-cm',80,100000,'--size',1000,630,'--out',V/(label+'.png'),'--report',E/('material-'+label+'.json'))
