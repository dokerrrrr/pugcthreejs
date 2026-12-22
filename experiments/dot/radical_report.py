"""Single-subject raw records, wire measures, native snapshots and byte-identical replay."""
from collections import defaultdict
import json,tempfile,subprocess,sys,os,shutil
from pathlib import Path
from gateway import ROOT,WORK,SRC,cy
from fixtures import read,dump,file_sha
from pugc_toolkit.pugc_codec import read_game
from collect import counts,zipfiles
from visual import render
from frames import CAMERAS
import radical as R
from PIL import Image,ImageDraw
OUT=R.OUT
def run(images=True):
    OUT.mkdir(parents=True,exist_ok=True)
    native=[];rows=[];sums={};ver={}
    for f in R.FS:
        terms=defaultdict(float);d=R.LAB/f
        for c in 'OLW':
            q=R.LAB/'log'/f/c
            for ap in sorted(q.glob('[12].json')):
                r=read(ap);prompt=(q/'card.txt').read_text();ans=ap.with_suffix('.txt').read_text();ack=ap.with_suffix('.feedback').read_text()
                auth=(q/'author-source.txt').read_text() if (q/'author-source.txt').exists() else ans
                for prefix,txt in [('in',prompt if r['attempt']==1 else ''),('out',ans),('author',auth),('ack',ack)]:
                    for k,v in counts(txt).items():terms[prefix+'_'+k]+=v
                terms['submissions']+=1;terms['ok']+=int(r['ok']);terms['cli']+=len(r['cli']);terms['validation_s']+=r['validation_sec']
                rows.append(dict(**r,prompt=prompt,answer=ans,feedback=ack,author_source=auth if auth!=ans else None))
                if r['ok']:
                    k=f+'_'+c;path=d/(c+'.pugc');side=Path(str(path)+'.json');native.extend([(k+'.pugc',path),(k+'.pugc.json',side)])
            if not (d/(c+'.src')).exists():break
        for k in ['utf8','o200k','cl100k']:terms['visible_'+k]=terms['in_'+k]+terms['author_'+k]+terms['ack_'+k]
        terms['complete']=int((d/'W.src').is_file());sums[f]=dict(terms)
    with (OUT/'attempts.jsonl').open('w') as of:
        for r in rows:of.write(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n')
    oldlab=R.LAB
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as t:
        R.LAB=Path(t);a=R.archetypes(R.LAB/'motifs')
        try:
            for r in rows:
                f,c=r['form'],r['phase'];res=R.evaluate(f,c,r['answer'],R.LAB/f);assert res['ok']==r['ok']
                if res['ok']:
                    assert res['evidence']['pair']==r['evidence']['pair'];ver[f+c]=res['evidence']['pair']
        finally:R.LAB=oldlab
    for f in ['arc','crease']:
        p=R.LAB/'motifs'/f/'example.pugc';native.extend([('exemplar_'+f+'.pugc',p),('exemplar_'+f+'.pugc.json',Path(str(p)+'.json'))])
    # collect.zipfiles output is the primary results root: pass a subdirectory name.
    zipfiles('radical/native-pairs.zip',native)
    frames=[];ff=[]
    if images:
        vdir=R.LAB/'frames';vdir.mkdir(exist_ok=True)
        for f in R.FS:
            d=R.LAB/f
            if not (d/'O.src').is_file():continue
            for cam in ('plan','iso'):
                p=vdir/(f+'-'+cam+'.png')
                if not p.with_suffix('.meta').exists():
                    _,m=render(d/'O.pugc',p,CAMERAS[cam],size=(672,504));dump(p.with_suffix('.meta'),m)
                frames.append(dict(form=f,camera=cam,**read(p.with_suffix('.meta'))));ff.extend([(p.name,p),(p.with_suffix('.pick').name,p.with_suffix('.pick'))])
        sheet=Image.new('RGB',(1008,4*205),'#162127');draw=ImageDraw.Draw(sheet)
        for i,f in enumerate(R.FS):
            for j,cam in enumerate(('plan','iso')):
                q=vdir/(f+'-'+cam+'.png')
                if q.exists():sheet.paste(Image.open(q).convert('RGB').resize((267,200)),(40+j*290,i*205))
            draw.text((10,i*205+92),f,fill='white')
        # Crop to the populated columns.
        sheet.crop((0,0,615,820)).save(OUT/'views.jpg',quality=90)
        zipfiles('radical/native-views.zip',ff)
        for cam in ('plan','iso'):
            records={json.dumps(r['camera_pose'],sort_keys=True) for r in frames if r['camera']==cam};assert len(records)==1
    dump(OUT/'summary.json',dict(subject='same native Sol 6.2 Medium, primary participant B',order=list(R.FS),forms=sums,stage_replays=len(rows),native_pairs_matched=ver,exemplar_pairs=a,frames=frames))
    print(json.dumps(sums));print(len(ver),'replayed pairs',len(frames),'equal-camera frames')
def replay_public():
    """Replay the committed author answers, never the model or historical work directory."""
    import hashlib,zipfile
    from pugc_toolkit.pick_index import _read_header
    rows=[json.loads(v) for v in (OUT/'attempts.jsonl').read_text().splitlines()]
    summary=read(OUT/'summary.json');matched=0;oldlab=R.LAB
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as t,zipfile.ZipFile(OUT/'native-pairs.zip') as zp,zipfile.ZipFile(OUT/'native-views.zip') as zv:
        R.LAB=Path(t)
        try:
            R.archetypes(R.LAB/'motifs')
            for key in ('arc','crease'):
                for ext in ('.pugc','.pugc.json'):assert (R.LAB/'motifs'/key/('example'+ext)).read_bytes()==zp.read('exemplar_'+key+ext)
            for r in rows:
                f,c=r['form'],r['phase'];a=R.evaluate(f,c,r['answer'],R.LAB/f)
                assert a['ok']==r['ok']
                if not a['ok']:assert a['error']==r['error'];continue
                assert a['evidence']['pair']==r['evidence']['pair']
                for ext in ('.pugc','.pugc.json'):assert (R.LAB/f/(c+ext)).read_bytes()==zp.read(f+'_'+c+ext)
                matched+=1
            for rec in summary['frames']:
                key=rec['form']+'-'+rec['camera']
                with zv.open(key+'.pick') as h:head=_read_header(h)
                assert hashlib.sha256(zv.read(key+'.png')).hexdigest()==rec['frame_sha256']==head['frame_sha256'] and head['pugc_sha256']==rec['pugc_sha256']
        finally:R.LAB=oldlab
    print(json.dumps(dict(original_submissions=len(rows),matched_intermediate_pairs=matched,matched_exemplar_pairs=2,signed_frames=len(summary['frames']))))
if __name__=='__main__':
    if '--replay' in sys.argv:replay_public()
    else:run('--no-frames' not in sys.argv)
