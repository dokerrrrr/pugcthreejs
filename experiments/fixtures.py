"""Construct shared inputs. Never writes the source checkout or a user's map."""
from __future__ import annotations

from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile

from pugc_toolkit.game_space import native_records, transform_cm
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.pugc_codec import encode_raw

SRC=Path(__file__).resolve().parent
ROOT=SRC.parent
WORK=ROOT/'work'/'study'
KIT=WORK/'kit.zip'
DATA=WORK/'fixtures'
ASSETS=ROOT/'assets'
Z=1058.59375
HEIGHT=311.4501
MODELS=(12088,13001,12005,16052,16087,13003,16097,12072,13004,15006,16180,16197)
PLATEAU=(37500,48500,42500,53500)
SITES=dict(small=(49600,50500,50400,51500),plaza=PLATEAU,
           field=(32900,47900,40700,52750),shore=(56800,50500,58000,51500))


def config():
    os.environ['PUGCTHREEJS_ASSET_DIR']=str(ASSETS)


def cli(*args):
    cmd=['pugc','--json',*map(str,args)]
    result=subprocess.run(cmd,capture_output=True,text=True)
    if result.returncode:
        raise RuntimeError(cmd,result.stdout[:1000],result.stderr[:500])
    return json.loads(result.stdout)['data']


def dump(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':'))+'\n')


def read(path):
    return json.loads(path.read_text())


def file_sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def post(k,x,y,z=Z,m=12088,r=0,s=(1,1,1),assembly='site'):
    return dict(id=k,objectId=m,zone='near',assembly=assembly,spawnTransform=transform_cm([x,y,z],r,s))


def clear(lo,hi):
    return dict(schema=1,checks=[dict(id='void',type='clear_volume',min_cm=lo,max_cm=hi)])


def porch(w=600):
    parts=[]
    for i in range(8):
        x=38600+400*i
        parts.extend([post(f'post{i}.{j}',x,51000+j*w/2) for j in (-1,1)])
        parts.append(post('lid'+str(i),x-200,51000+(w+100)/2,Z+HEIGHT,13001,s=(.4,(w+100)/1000,1)))
        parts.append(post('seat'+str(i),x+35*(i==4),50880,Z,16052,15*(i==4)))
    return parts


def imported(base,h2=None):
    # Retain extra per-record metadata and a non-target outlier. IDs are removed by export.
    rows=[post(str(i),38000+180*(i%20),50500+950*(i//20),m=12088,r=(i*15)%360) for i in range(40)]
    rows.extend([post(f'b{i}',38000+390*i,51900,m=16052) for i in range(4)])
    if h2:
        # Different distribution from the main import. No labels, no sorted x order.
        rows=[post(str(i),38200+(i*613)%3370,50100+(i*227)%1800,Z,16052 if i%5==0 else 12088,
                   i*23%360) for i in range(h2['P_N'])]
    raw=native_records(dict(base,instances=rows))
    for i,r in enumerate(raw['objects']):
        r['researchUnknown']={'origin':i,'opaque':[True,'ёж',None]}
    return encode_raw(raw)


def build(include_hold=False):
    config()
    WORK.mkdir(exist_ok=True,parents=True)
    if DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir()
    data=read(SRC/'briefs.json')
    if include_hold:
        data.update(read(SRC/'hold'/'briefs.json'))
    if not KIT.exists():
        cli('fetch-assets','--ids',*MODELS,'--out',KIT,'--summary')
    with MeshLibrary(KIT) as lib:
        assert all(len(lib.geometry(oid).triangles)>0 for oid in MODELS)
        assert abs(float(lib.geometry(12088).vertices[:,2].max()*100)-HEIGHT)<.001
    areas={k:cli('area',*b) for k,b in SITES.items()}
    for k in ('field','plaza','small'):
        assert areas[k]['coverage']=='complete' and areas[k]['min_z_cm']==areas[k]['max_z_cm']
    assert areas['field']['min_z_cm']==areas['plaza']['min_z_cm']==Z
    dump(WORK/'areas.json',areas)
    cli('init',DATA/'empty.json','--name','AI V2 Lab')
    empty=read(DATA/'empty.json')
    for key in ('createTime','lastModifiedTime'):
        empty['game']['editFileData'][key]=1700000000
    dump(DATA/'empty.json',empty)
    # Compact hand-off is part of input tokens even though detailed reports stay on disk.
    for t in data:
        directory=DATA/t
        directory.mkdir()
        area=areas[{'01':'small','04':'shore','05':'field'}.get(t,'plaza')]
        x=50000 if t=='01' else 40000
        context=dict(X=x,Y=51000,Z=area['max_z_cm'],H=HEIGHT)
        base=read(DATA/'empty.json')
        checks=None
        info=''
        if t=='01':
            checks=clear([49910,50700,1065],[50090,51300,1265])
        if t=='02':
            checks=clear([39420,50420,Z+1],[40580,51580,Z+1000])
        if t=='06':
            base['instances']=[post(f'n{i*673%997}',37800+70*(i%64),50700+600*(i//64)+
                                    (115 if i==93 else 0)) for i in range(128)]
        if t=='07':
            # Recipes recompile from the empty base. SQL edits the materialized version.
            dump(directory/'current.json',dict(base,instances=porch()))
            for name in ('porch.py','porch.rows'):
                shutil.copy(SRC/'programs'/name,directory/name)
            info="porch(w=600) связан с исходной базой. Текущая материализация в current.json."
        if t in ('09','H2'):
            h2=read(SRC/'hold'/'params.json')['H2'] if t=='H2' else None
            (directory/'source.pugc').write_bytes(imported(base,h2))
        if t=='10':
            for k,offset in [('A',-60),('B',0),('C',60)]:
                scene=porch()
                scene.extend(post(f'niche-{i}',38500+i*420,51700+offset,m=16052) for i in range(8))
                dump(directory/f'{k}.json',dict(base,instances=scene))
            info="handoff.txt • Выбран B.json. Не меняй A и C. Скамья у выхода = niche-7."
            (directory/'handoff.txt').write_text(info)
        if t=='13':
            sheet=[[f's{i}',16052 if i%3==0 else 12088,38900+(i*397)%2100,
                    50000+(i*833)%2000,Z,(i*47+13)%360] for i in range(21)]
            dump(directory/'sheet.json',sheet)
            info="sheet.json — строки [id,oid,x,y,z,yaw]. После сохранения first прибавь к X строки с индексом 3 ровно 40."
        if t=='15':
            base['instances']=[post('west',39700,51000),post('east',40300,51000),post('centre',40000,51000)]
            checks=clear([39910,50700,Z+1],[40090,51300,Z+205])
        if t.startswith('H'):
            context.update(read(SRC/'hold'/'params.json')[t])
        if t not in ('09','H2','10'):
            dump(directory/'base.json',base)
        if checks:
            dump(directory/'checks.json',checks)
            info+=' '+json.dumps(checks,separators=(',',':'))
        info+=f" XYZ cm. Участок {area['bounds_cm']}, грунт {area['min_z_cm']}…{area['max_z_cm']}, вода 0. "
        info+='12088 стойка от основания, 13001 плита от (0,-1000,0) до (1000,0,20), 16052 скамья.'
        (directory/'site_data.py').write_text(''.join(f'{k}={v!r}\n' for k,v in context.items()))
        (directory/'brief.txt').write_text(data[t]+'\n'+info+'\n'+(directory/'site_data.py').read_text())
    print(len(data),'scenarios, kit',file_sha(KIT))


if __name__=='__main__':
    build('--hold' in sys.argv)
