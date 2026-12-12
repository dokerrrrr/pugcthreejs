"""Render saved binaries, verify index provenance and measure silhouettes. No model favoured."""
from __future__ import annotations

import csv
from itertools import combinations
import json
import os
from pathlib import Path
from time import perf_counter
import zlib

import numpy as np
from pugc_toolkit.pick_index import _read_header,pick
from fixtures import WORK,DATA,KIT,config,cli,dump,file_sha,read
from execute import execute
from oracle import inspect

CAMERAS={
    'iso':['--eye-cm',43300,47600,4200,'--target-cm',40000,51000,1380,'--ortho-height-cm',3350],
    'plan':['--eye-cm',40000,50999,7050,'--target-cm',40000,51000,1250,'--ortho-height-cm',3550],
    'walk':['--eye-cm',42800,50100,1224,'--target-cm',40000,51000,1380,'--fov-deg',48],
}
LABELS={'K7':('08','C'),'L4':('11','map'),'N8':('08','A'),'R3':('12','map'),'T5':('08','B')}
OUT=WORK/'visual'


def render(file,frame,cam,size=(672,504),kit=KIT):
    config()
    index=frame.with_suffix('.pick')
    report=frame.with_suffix('.json')
    t=perf_counter()
    data=cli('preview',file,'--meshes',kit,'--mode','textured','--style','presentation',
             '--size',*size,'--chromium',os.getenv('CHROMIUM','/usr/bin/chromium'),
             *cam,'--pick-index',index,'--out',frame)
    seconds=perf_counter()-t
    dump(report,data)
    assert data['pugc_sha256']==file_sha(file)
    assert data['material_coverage']==data['geometry_coverage']=='complete'
    with index.open('rb') as f:
        header=_read_header(f)
        assert header['pugc_sha256']==data['pugc_sha256'] and header['frame_sha256']==file_sha(frame)
        assert header['coverage']=='complete'
        w,h=header['resolution']
        rgb=np.frombuffer(zlib.decompress(f.read()),np.uint8).reshape(h,w,3)
    ids=rgb.astype(np.int32)@np.array([1,256,65536])-3
    mask=ids>=0
    assert np.any(mask)
    assert ids.max()<len(header['instances'])
    yy,xx=np.where(mask)
    # Check packed byte order against the public hit path.
    mid=np.argmin((yy-h/2)**2+(xx-w/2)**2)
    u,v=int(xx[mid]),int(yy[mid])
    answer=pick(index,frame,u,v)['data']
    assert answer['instance_id']==header['instances'][ids[v,u]][0]
    keys=('pugc_sha256','render_fingerprint','mesh_sha256','island_sha256','material_sha256',
          'renderer_sha256','resolution','camera_pose','coverage','material_coverage','geometry_coverage')
    row={k:data[k] for k in keys}
    row.update(frame_sha256=file_sha(frame),seconds=round(seconds,4),index_bytes=index.stat().st_size,
               visible=int(len(np.unique(ids[mask]))),total=len(header['instances']),
               fill=round(float(mask.mean()),6),box=[int(v) for v in (xx.min(),yy.min(),xx.max(),yy.max())],
               nearest_hit=answer)
    return mask,row


def compare(masks,names):
    out=[]
    for a,b in combinations(names,2):
        stats={}
        for k in CAMERAS:
            m,n=masks[a,k],masks[b,k]
            stats[k]=round(float(np.logical_xor(m,n).sum()/np.logical_or(m,n).sum()),6)
        out.append(dict(pair=a+'/'+b,**stats))
    return out


def run():
    OUT.mkdir(parents=True,exist_ok=True)
    masks={}
    records=[]
    cases={}
    for label,(t,name) in LABELS.items():
        if t not in cases:
            path,result=execute(t,'H',WORK/'media-input')
            assert not result['code'],result['reply']
            inspect(t,path)
            cases[t]=path
        file=cases[t]/(name+'.pugc')
        for k,camera in CAMERAS.items():
            png=OUT/f'{label}-{k}.png'
            mask,row=render(file,png,camera)
            assert min(row['box'])>0 and row['box'][2]<671 and row['box'][3]<503 if k!='walk' else True
            masks[label,k]=mask
            records.append(dict(label=label,view=k,**row))
            print(label,k,row['visible'],row['fill'],row['box'],flush=True)
    for k in CAMERAS:
        assert len({json.dumps(r['camera_pose']) for r in records if r['view']==k})==1
    dump(OUT/'frames.json',records)
    dump(OUT/'silhouettes.json',compare(masks,[k for k,v in LABELS.items() if v[0]=='08']))


if __name__=='__main__':run()
