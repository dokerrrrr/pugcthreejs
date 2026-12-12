# @main
import json, subprocess
from pathlib import Path
from math import *
from site_data import *

def cli(*args,data=None):
    p=subprocess.run(['pugc','--json',*args],input=json.dumps(data),capture_output=True,text=True)
    r=json.loads(p.stdout)
    if p.returncode: raise ValueError(r['diagnostics'][:2])
    return r['data']

base='base.json'
ops=[]
load=lambda path:json.loads(Path(path).read_text())
# @import
cli('import','source.pugc',base,'--ignore-receipt')
# @save
def save(name='map'):
    out=name+'.pugc'
    req=dict(schema=1,base_sha256=cli('inspect',base)['project_sha256'],operations=ops)
    args=['compose',base,'-','--meshes','kit.zip']
    if Path('checks.json').exists(): req.update(load('checks.json'))
    pre=cli(*args,data=req)['pugc_sha256']
    r=cli(*args,'--out',out,'--expect-pugc-sha256',pre,data=req)
    if 'checks' in req:
        assert cli('verify',out,'checks.json','--meshes','kit.zip')['pugc_sha256']==pre
    else: assert cli('validate',out)['valid']
    assert load(out+'.json')['pugc_sha256']==pre
    print(name,r['instances'],pre[:12],r['changes'])
# @a
def a(k,m,x,y,z,yaw=0,sx=1,sy=1,sz=1):
    ops.append(dict(op='add',id=k,fields=dict(assembly='site',objectId=m,
        at_cm=[x,y,z],yaw_deg=yaw,scale=[sx,sy,sz])))
# @u
def u(k,x,y,z):
    ops.append(dict(op='update',id=k,fields=dict(at_cm=[x,y,z])))
# @rows
rows=[(p['id'],p['objectId'],*(p['spawnTransform']['translation'][c] for c in 'xyz'))
      for p in load(base)['instances']]
# @lid
def lid(k,x,y,z,w,d,r=0):
    c,s=cos(radians(r)),sin(radians(r))
    a(k,13001,x-(w*c+d*s)/2,y+(d*c-w*s)/2,z,r,round(w/1000,2),round(d/1000,2))
# @foot
from pugc_toolkit.placement_geometry import PlacementGeometry,oriented_vertices
from pugc_toolkit.game_space import transform_cm
geo=PlacementGeometry(Path('kit.zip'),None)
def foot(m,x,y):
    v=oriented_vertices(geo.mesh(dict(objectId=m)),transform_cm([0,0,0]))
    h=geo.contact(v,[x,y],'terrain')
    return h['height_cm']-h['bottom_offset_cm']
# @grid
def grid(k,m,x,y,z,nx,ny,dx,dy):
    ops.append(dict(op='array',id=k,fields=dict(assembly='site',objectId=m,at_cm=[x,y,z]),
        axes=[dict(count=ny,step_cm=[0,dy,0]),dict(count=nx,step_cm=[dx,0,0])]))
# @fit
def fit(k,x,y,z,w,d,h):
    p=cli('search','--shape',*map(str,(w,d,h)),'--tolerance','.06','--meshes','kit.zip','--limit','1')['results'][0]
    f=p['fit']
    ops.append(dict(op='add',id=k,fields=dict(objectId=p['objectId'],assembly='site',
        at_cm=[x,y,z-f['bounds_cm'][0][2]],rotation_xyzw=f['rotation_xyzw'])))
# @hit
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.volume_geometry import VolumeMesh
from pugc_toolkit.game_space import transform_cm
from functools import lru_cache
@lru_cache
def vol(m):
    with MeshLibrary(Path('kit.zip')) as lib: return VolumeMesh(lib.geometry(m))
box=load('checks.json')['checks'][0]
def hit(m,x,y,z):
    return int(bool(vol(m).obstruction(transform_cm([x,y,z]),box['min_cm'],box['max_cm'])))
# @sheet
sheet=load('sheet.json')
