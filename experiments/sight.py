"""Pixel-to-record edit without access to the authored source or the receipt."""
from pathlib import Path
import json
import shutil
import subprocess
import numpy as np
from PIL import Image
from pugc_toolkit.pugc_codec import read_game

from fixtures import SRC,WORK,read,dump,file_sha,config
from oracle import delta
from showcase import VIEWS,PROFILE
from visual import render

EVIDENCE=SRC/'media'/'tide'
STAGE=WORK/'sight'
PIXEL=(280,460)


def run():
    config()
    STAGE.mkdir(exist_ok=True)
    def call(*args,body=None,expected=0):
        r=subprocess.run(['pugc','--json',*map(str,args)],text=True,input=json.dumps(body),
                         cwd=STAGE,capture_output=True)
        assert r.returncode==expected,(r.returncode,r.stdout[:500],r.stderr)
        return json.loads(r.stdout)
    src=STAGE/'blind.pugc'
    dst=STAGE/'edited.pugc'
    shutil.copyfile(EVIDENCE/'map.pugc',src)
    assert not src.with_suffix('.pugc.json').exists()
    kit=WORK/'showcase'/'kit.zip'
    png=EVIDENCE/'entrance.png'
    got=call('pick',png.with_suffix('.pick'),'--frame',png,'--pixel',*PIXEL)['data']
    assert got['coverage']=='complete' and got['object_id']==16052
    ref=got['source_ref']
    assert ref['pugc_sha256']==file_sha(src)
    # The name printed on the old frame is intentionally discarded.
    dump(STAGE/'hit.json',ref)
    info=call('import',src,'source.json','--ignore-receipt')['data']
    assert not info['used_receipt']
    target=call('inspect','source.json','--source-ref','hit.json')['data']
    [row]=target['placements']
    assert row['source_ref']==ref and row['id']!=got['instance_id']
    pt=row['spawnTransform']['translation']
    xyz=[pt['x']+45,pt['y'],pt['z']]
    request=dict(schema=1,base_sha256=info['project_sha256'],operations=[
        dict(op='update',id=row['id'],fields=dict(at_cm=xyz))],checks=read(EVIDENCE/'checks.json')['checks'])
    args=['compose','source.json','-','--meshes',kit]
    pre=call(*args,body=request)['data']
    sha=pre['pugc_sha256']
    accepted=call(*args,'--out',dst,'--expect-pugc-sha256',sha,body=request)['data']
    assert accepted['changes']==dict(add=0,update=1,delete=0)
    audit=call('verify',dst,EVIDENCE/'checks.json','--meshes',kit)['data']
    assert audit['pugc_sha256']==file_sha(dst)==sha and all(c['status']=='pass' for c in audit['checks'])
    old,new=read_game(src),read_game(dst)
    delta(old.pop('objects'),new.pop('objects'),{ref['record_index']:('x',45)})
    assert old==new
    assert file_sha(src)==ref['pugc_sha256']
    # A pixel from the old frame cannot be applied to a new imported generation.
    call('import',dst,'next.json','--ignore-receipt')
    rejected=call('inspect','next.json','--source-ref','hit.json',expected=2)
    assert rejected['diagnostics'][0]['code']=='source_ref_map_mismatch'
    new_png=STAGE/'moved.png'
    _,frame=render(dst,new_png,[*VIEWS['entrance'],'--render-profile',EVIDENCE/'light.json'],(960,640),kit)
    assert frame['pugc_sha256']==sha
    diff=np.any(np.asarray(Image.open(png).convert('RGB'))!=np.asarray(Image.open(new_png).convert('RGB')),axis=2)
    y,x=np.where(diff)
    assert len(x)>500
    new_pick=call('pick',new_png.with_suffix('.pick'),'--frame',new_png,'--pixel',*PIXEL)['data']
    out=dict(hit=got,resolved=row['id'],changes=accepted['changes'],position=xyz,sha=sha,
             stale=rejected['diagnostics'][0]['code'],checks={c['id']:c['status'] for c in audit['checks']},
             delta_pixels=int(diff.sum()),bbox=list(map(int,[x.min(),y.min(),x.max(),y.max()])),
             new_pick=new_pick,frame_sha=frame['frame_sha256'])
    dump(STAGE/'sight.json',out)
    print(out)


if __name__=='__main__':run()
