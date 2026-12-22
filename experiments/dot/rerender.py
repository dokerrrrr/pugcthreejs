"""Regenerate the 15 main and 8 radical native frames from the published binaries."""
import hashlib,json,tempfile,zipfile
from pathlib import Path
from gateway import ROOT,SRC
from fixtures import file_sha,read
from frames import CAMERAS
from visual import render
from PIL import Image
import io,numpy as np
def run():
    allrows=[]
    for category,src,rows in [('primary',SRC/'results',[(r['who']+'-'+r['view'],'O_'+r['who']+'_O',r['view']) for r in read(SRC/'results/frames.json')]),('radical',SRC/'results/radical',[(r['form']+'-'+r['camera'],r['form']+'_O',r['camera']) for r in read(SRC/'results/radical/summary.json')['frames']])]:
        with zipfile.ZipFile(src/'native-pairs.zip') as pairs,zipfile.ZipFile(src/'native-views.zip') as views,tempfile.TemporaryDirectory(dir=ROOT/'work') as td:
            for key,source,cam in rows:
                d=Path(td)/key;d.mkdir()
                for ext in ('.pugc','.pugc.json'):(d/('O'+ext)).write_bytes(pairs.read(source+ext))
                frame=d/'view.png';_,metrics=render(d/'O.pugc',frame,CAMERAS[cam])
                old=views.read(key+'.png');idx=views.read(key+'.pick')
                dxy=np.abs(np.asarray(Image.open(io.BytesIO(old)).convert('RGB'),dtype=np.int16)-np.asarray(Image.open(frame).convert('RGB'),dtype=np.int16))
                allrows.append(dict(category=category,key=key,pugc_sha256=file_sha(d/'O.pugc'),stored_png=hashlib.sha256(old).hexdigest(),new_png=file_sha(frame),png_identical=old==frame.read_bytes(),index_identical=idx==frame.with_suffix('.pick').read_bytes(),pixel_max=int(dxy.max()),mean_absolute_rgb=round(float(dxy.mean()),6)))
    return allrows
if __name__=='__main__':
    import argparse
    ap=argparse.ArgumentParser();ap.add_argument('--out',type=Path,required=True);args=ap.parse_args()
    aa=run();args.out.write_text(json.dumps(aa,indent=2)+'\n')
    print('native rerender:',len(aa),'frames;',sum(r['png_identical'] for r in aa),'PNG and',sum(r['index_identical'] for r in aa),'pixel indexes byte-identical; max RGB delta',max(r['pixel_max'] for r in aa))
