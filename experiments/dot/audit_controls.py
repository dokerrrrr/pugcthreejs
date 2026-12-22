"""Preflight and methodological counterfactual. Never writes a participant ledger."""
import json,tempfile,sys
from pathlib import Path
from gateway import ROOT
from fixtures import read,dump
import radical as R,audit_flow as A
def main():
    out=A.OUT;out.mkdir(exist_ok=True,parents=True)
    first=(R.LAB/'log/P/O/1.txt').read_text();second=read(R.LAB/'log/P/O/2.json')
    old=R.lower
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as td:
        try:
            R.lower=lambda f,ss,rows,c:old(f,ss,rows,c,normal_python=True)
            r=R.evaluate('P','O',first,Path(td)/'str')
            assert r['ok'] and r['evidence']['pair']==second['evidence']['pair']
            dump(out/'python-counterfactual.json',dict(untouched_first_source=True,outcome=r['ok'],same_map_and_sidecar=True,pair=r['evidence']['pair'],original_rejection=read(R.LAB/'log/P/O/1.json')['error'],change='enable str only',interpretation='harness restriction, not geometry failure'))
        finally:R.lower=old
    logs=[]
    for key,(mode,role,seed) in A.CASES.items():
        if '--extra' in sys.argv and int(key)<5:continue
        d=A.BASE/key;ff=read(d/'fixture.json')
        hit,_=A.observe(d,{'op':'pick','pixel':ff['pixel']},ff);current,_=A.observe(d,{'op':'inspect'},ff);area,_=A.observe(d,{'op':'area'},ff);cand,_=A.observe(d,{'op':'shape','m':A.TARGETS[role][1]},ff)
        oid,_=A.TARGETS[role];res=next(r for r in cand['candidates'] if r['oid']==oid)
        x,y,_=current['xyz'];z=area['min_z_cm']-res['bounds_cm'][0][2];k=current['id'];ang=current['yaw']+23
        ops=[dict(op='update',id=k,fields=dict(yaw_deg=ang))]
        for dx,n in [(-330,'nearL'),(330,'nearR')]:ops.append(dict(op='add',id=n,fields=dict(objectId=oid,at_cm=[x+dx,y,z],assembly='audit')))
        src='\n'.join('emit('+repr(r)+')' for r in ops) if mode=='M' else f"rotate({k!r},23)\na('nearL',{oid},{x-330},{y},{z})\na('nearR',{oid},{x+330},{y},{z})"
        bad=src.replace(str(z),str(area['min_z_cm']))
        try:A.verify_artifact(d,ff,role,'base0.json',bad,mode,'control-negative');raise AssertionError('accepted off-ground asset')
        except ValueError:pass
        good0,_,_=A.verify_artifact(d,ff,role,'base0.json',src,mode,'control0')
        stale,t=A.cli0(d,'compose','base1.json','candidate.json','--meshes',str(A.KIT),'--out','control-stale.pugc')
        assert stale['diagnostics'][0]['code']=='revision_conflict' and not (d/'control-stale.pugc').exists()
        good1,_,_=A.verify_artifact(d,ff,role,'base1.json',src,mode,'control1');assert good0!=good1
        if not (d/'ledger.jsonl').exists() and (d/'hit.json').exists():(d/'hit.json').unlink()
        logs.append(dict(key=key,role=role,positive=True,negative_wrong_ground=True,rejected_stale=True,hash_changed_with_concurrent_edit=True))
    if '--extra' in sys.argv: logs=[r for r in read(out/'controls.json') if int(r['key'])<5]+logs
    dump(out/'controls.json',logs);print('str regrade and preflights passed',len(logs))
if __name__=='__main__':main()
