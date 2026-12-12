"""Post-hoc observability of the one-bench edit. Read only, no new rendering."""
import argparse
from pathlib import Path
import zlib

import numpy as np
from pugc_toolkit.pick_index import _read_header, pick
from fixtures import SRC, ROOT, file_sha, dump, read


def measure(folder):
    records=read(folder/'frames.json')
    result={}
    for view in ('iso','entry'):
        masks=[]
        details={}
        camera=None
        for stage in ('B','fixed'):
            f=next(x for x in records if x['stage']==stage and x['view']==view)
            path=folder/f'{stage}-{view}.png'
            index=path.with_suffix('.pick')
            if camera is None:
                camera=f['camera_pose']
            assert f['camera_pose']==camera
            with index.open('rb') as stream:
                header=_read_header(stream)
                assert file_sha(path)==header['frame_sha256']==f['frame_sha256']
                assert header['pugc_sha256']==file_sha(folder/stage/'map.pugc')==f['pugc_sha256']
                width,height=header['resolution']
                assert (width,height)==(960,640)
                rgb=np.frombuffer(zlib.decompress(stream.read()),np.uint8).reshape(height,width,3)
            ids=rgb.astype(np.int32) @ np.array([1,256,65536]) - 3
            idx=[e[0] for e in header['instances']].index('s4')
            mask=ids==idx
            masks.append(mask)
            y,x=np.where(mask)
            d=dict(visible_pixels=len(y))
            if len(y):
                # Choose an actual pixel of that instance, including when the box centre is empty.
                i=np.argmin((x-x.mean())**2+(y-y.mean())**2)
                hit=pick(index,path,int(x[i]),int(y[i]))['data']
                assert hit['instance_id']=='s4'
                d.update(box=[int(x.min()),int(y.min()),int(x.max()),int(y.max())],hit=hit)
            details[stage]=d
        xor=int(np.count_nonzero(masks[0]^masks[1]))
        result[view]=dict(**details,xor_pixels=xor,pct_frame=round(xor/(width*height)*100,6))
        print(view,details['B']['visible_pixels'],details['fixed']['visible_pixels'],xor,result[view]['pct_frame'])
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--media',type=Path,default=SRC/'media/gallery')
    p.add_argument('--output',type=Path,default=ROOT/'work/gallery-visibility.json')
    args=p.parse_args()
    dump(args.output,measure(args.media))
