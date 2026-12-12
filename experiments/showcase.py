"""Independent extra study. Keep it out of the matched benchmark."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from fixtures import WORK,SRC,DATA,config,dump,read,cli,file_sha
from visual import render
from oracle import bundle

SITE=WORK/'showcase'
IDS=[12088,12067,12068,12069,12046,12042,13001,13004,15002,15008,15015,16052,
     16097,16140,16159,16163,16168,16130,12078,16087]
PROFILE={'style':'presentation','exposure':1.67,'sun_azimuth_deg':295,'sun_elevation_deg':36,
         'sun_intensity':3.0,'shadows':True,'water_color':'#317f91'}
VIEWS={
   'bay':['--eye-cm',59950,48250,2000,'--target-cm',57500,51000,620,'--fov-deg',39],
   'entrance':['--eye-cm',56472,51000,631,'--target-cm',58100,51000,750,'--fov-deg',65],
   'side':['--eye-cm',59000,54500,1500,'--target-cm',57500,51000,620,'--fov-deg',36],
}


def build():
    config()
    SITE.mkdir(parents=True,exist_ok=True)
    if not (SITE/'kit.zip').exists():
        cli('fetch-assets','--ids',*IDS,'--out',SITE/'kit.zip','--summary')
    area=cli('area',56500,49800,58800,52200)
    dump(SITE/'site.json',area)
    assert area['coverage']=='complete'
    shutil.copyfile(DATA/'empty.json',SITE/'base.json')
    (SITE/'site_data.py').write_text('X,Y,Z,H=57650,51000,466,311.4501\n')
    dump(SITE/'checks.json',{'schema':1,'checks':[
        dict(id='aisle',type='clear_volume',min_cm=[56460,50930,467],max_cm=[58500,51070,667]),
        dict(id='promenade',type='walkable_route',points_cm=[[56480,51000,466],[58500,51000,466]],
             width_cm=120,height_cm=190,max_step_cm=12,step_cm=25,terrain=True)
    ]})
    body=(SRC/'programs/tide.py').read_text()
    if '--negative' in sys.argv:
        # Deliberately regress the shared orientation without touching a previously verified release.
        before={p.name:file_sha(p) for p in SITE.glob('map.pugc*')}
        wrong=body.replace('Y+155*s,90*(s+1),Z','Y+155*s,90*s,Z')
        assert wrong!=body
        dump(SITE/'command.json',dict(fmt='H',body=wrong))
        fail=subprocess.run([sys.executable,'-B',SRC/'worker.py'],cwd=SITE,capture_output=True)
        assert fail.returncode!=0 and before=={p.name:file_sha(p) for p in SITE.glob('map.pugc*')}
        data=read(SITE/'failure.json')
        assert data['exit_code']==2 and data['data']['checks'][0]['obstacle_count']==10
        dump(SITE/'initial-failure.json',data)
    dump(SITE/'command.json',dict(fmt='H',body=body))
    subprocess.run([sys.executable,'-B',SRC/'worker.py'],cwd=SITE,check=True)
    m=SITE/'map.pugc'
    raw,evidence=bundle(SITE,'map')
    report=cli('verify',m,SITE/'checks.json','--meshes',SITE/'kit.zip')
    assert report['pugc_sha256']==evidence['sha']
    evidence.update(models=sorted({r['objectId'] for r in raw['objects']}),checks=report['checks'])
    dump(SITE/'verification.json',evidence)
    print(evidence['n'],len(evidence['models']),evidence['sha'],flush=True)


def frames():
    dump(SITE/'light.json',PROFILE)
    results={}
    for k,cam in VIEWS.items():
        _,r=render(SITE/'map.pugc',SITE/(k+'.png'),[*cam,'--render-profile',SITE/'light.json'],
                   size=(960,640),kit=SITE/'kit.zip')
        results[k]=r
        print(k,r['visible'],r['box'],flush=True)
    dump(SITE/'views.json',results)


if __name__=='__main__':
    if '--frames-only' not in sys.argv: build()
    if '--build-only' not in sys.argv: frames()
