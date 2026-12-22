"""Offline replay of recorded subjects' public artifacts, never another model call."""
import json,tempfile,sys,zipfile,hashlib
from pathlib import Path
from gateway import ROOT,WORK,SRC,cy,DATA0
from fixtures import file_sha,read,dump,DATA
from garden import garden_card,garden_check
from pugc_toolkit.pugc_codec import read_game
from pugc_toolkit.pick_index import _read_header
import stress
OUT=SRC/'results'
def replay(archive):
    rows=[json.loads(l) for l in (archive/'attempts.jsonl').read_text().splitlines()]
    counts=dict(selections=0,stage_submissions=0,native_pairs=0,matching_cards=0)
    orig=stress.WORK
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as td:
        temp=Path(td);stress.WORK=temp
        try:
            for row in rows:
                if row.get('phase')=='select':
                    assert cy.choose(row['answer'])['selected']==[12088,16052] and row['ok'];counts['selections']+=1;continue
                c=row['case'];o=row['author'];f=row['form']
                if c[0] in 'XY':
                    t=int(c[0]=='Y');d=temp/c[0]/o;e=cy.Engine(DATA0,d)
                    phase='edit' if c.endswith('E') else 'design';plans=read(d/'plans.json') if phase=='edit' else None
                    card='\n'.join(cy.challenge(DATA0,t,1301,f,phase,e,plans))
                    v=cy.evaluate(phase,e,t,f,row['answer'],plans)
                    if v['ok']:
                        if phase=='design':
                            dump(d/'plans.json',v['evidence'])
                            for k in 'AB':assert v['evidence'][k]['pair']==row['evidence'][k]['pair'];counts['native_pairs']+=1
                        else:assert v['evidence']['edited']['pair']==row['evidence']['edited']['pair'];counts['native_pairs']+=1
                elif c in ('O','L','W'):
                    d=temp/'O'/o;d.mkdir(parents=True,exist_ok=True);card=garden_card(c,f,d)
                    v=garden_check(c,f,d,row['answer'])
                    if v['ok']:assert v['evidence']['pair']==row['evidence']['pair'];counts['native_pairs']+=1
                else:
                    card=stress.BRIEF+'\n'+stress.CARDS[f];v=stress.evaluate(o,f,row['answer'])
                    if v['ok']:
                        for k in ['small','large']:assert v['evidence'][k]['pair']==row['evidence'][k]['pair'];counts['native_pairs']+=1
                assert card==row['prompt'];counts['matching_cards']+=1
                assert v['ok']==row['ok'] and (v['ok'] or v['error']==row['error']);counts['stage_submissions']+=1
        finally:stress.WORK=orig
    with zipfile.ZipFile(archive/'native-pairs.zip') as z:
        for item in read(archive/'cross.json')['files']:
            k=item['key'];ma=z.read(k+'.pugc');si=z.read(k+'.pugc.json')
            assert hashlib.sha256(ma).hexdigest()==item['sha']==json.loads(si)['pugc_sha256'] and hashlib.sha256(si).hexdigest()==item['side']
    vp=archive/'native-views.zip'
    if vp.exists():
        with zipfile.ZipFile(vp) as z:
            for rec in read(archive/'frames.json'):
                k=rec['who']+'-'+rec['view']
                with z.open(k+'.pick') as f:h=_read_header(f)
                assert hashlib.sha256(z.read(k+'.png')).hexdigest()==rec['frame_sha256']==h['frame_sha256'] and h['pugc_sha256']==rec['pugc_sha256']
        counts['bound_native_frames']=15
    print(json.dumps(counts));return counts
if __name__=='__main__':replay(OUT)
