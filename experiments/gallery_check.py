"""Read the four published gallery pairs and eight indexed frames independently of their builders."""
from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess

from pugc_toolkit.pick_index import pick, _read_header
from pugc_toolkit.pugc_codec import read_game
from cross import FILES, CODEC, blob
from fixtures import SRC, WORK, read, dump, file_sha, config
from gallery import rows, inspect_version, ORDER

STAGES = [k for k in ORDER if k!='refused']


def verify(folder,results,codec):
    config()
    logs=rows(results)
    assert len(logs)==15
    chosen=next(r for r in logs if r['rep']==0 and r['fmt']=='B')
    base=read(results/'input.json')
    import json
    inputs=[]
    for stage in STAGES:
        path=folder/stage
        facts,objects=inspect_version(path,stage,json.loads(base['base']))
        assert facts == chosen['steps'][stage]['evidence']
        inputs.append((stage,str(path/'map.pugc')))
        print(stage,'verified',len(objects),'objects',facts['sha'][:12])
    frames=read(folder/'frames.json')
    assert [(r['stage'],r['view']) for r in frames]==[(s,k) for s in STAGES for k in ['iso','entry']]
    cameras={}
    for f in frames:
        path=folder/(f["stage"]+'-'+f["view"]+'.png')
        idx=path.with_suffix('.pick')
        assert file_sha(path)==f['frame_sha256'] and idx.stat().st_size==f['index_bytes']
        assert f['camera_pose']==cameras.setdefault(f['view'],f['camera_pose'])
        assert f['pugc_sha256']==chosen['steps'][f['stage']]['evidence']['sha']
        assert f['resolution']==[960,640]
        with idx.open('rb') as stream:
            header=_read_header(stream)
        assert header['frame_sha256']==f['frame_sha256'] and header['pugc_sha256']==f['pugc_sha256']
        sample=f['nearest_hit']
        actual=pick(idx,path,*sample['pixel'])['data']
        assert actual==sample and actual['source_ref']['pugc_sha256']==f['pugc_sha256']
    print('8 frames, two fixed cameras, index and pixel matches')
    if codec:
        for name,expected in FILES.items():
            assert blob(CODEC/name)==expected
        WORK.mkdir(exist_ok=True,parents=True)
        with TemporaryDirectory(dir=WORK) as tmp:
            out=Path(tmp)
            dump(out/'inputs.json',inputs)
            for stage,p in inputs:
                dump(out/(stage+'.json'), read_game(Path(p)))
            subprocess.run(['node',SRC/'cross.mjs',CODEC/'pugc-codec-client.js',out],check=True)
            count=0
            for stage,p in inputs:
                raw=read_game(out/(stage+'.pugc'))
                assert raw==read_game(Path(p))
                count+=len(raw['objects'])
            print('Back in Python, native contents unchanged:',count,'records')


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--media',type=Path,default=SRC/'media/gallery')
    p.add_argument('--src',type=Path,default=SRC/'results/gallery')
    p.add_argument('--codec',action='store_true')
    args=p.parse_args()
    verify(args.media,args.src,args.codec)
