"""Bounded native load control; not an AI trial, a visual grade or a client acceptance."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
from tempfile import TemporaryDirectory
import sys,subprocess,json,time
from gateway import ROOT,WORK
from fixtures import DATA,KIT,read,dump,file_sha
from pugc_toolkit.pugc_codec import read_game
from audit_flow import operations
OUT=Path(__file__).parent/'results/audit/scale.json'
def main():
    results=[]
    for n in (1000,3000,3001,10000):
        rec=dict(records=n,per_native_call_timeout_s=45,stages=[])
        with TemporaryDirectory(dir=WORK) as td:
            d=Path(td);(d/'empty.json').write_bytes((DATA/'empty.json').read_bytes())
            def cli(stage,*argv):
                s=time.perf_counter()
                try:p=subprocess.run(['pugc','--json',*map(str,argv)],cwd=d,capture_output=True,text=True,timeout=45)
                except subprocess.TimeoutExpired:
                    rec['stages'].append(dict(name=stage,timeout=True,wall_s=round(time.perf_counter()-s,4)));raise
                val=json.loads(p.stdout);rec['stages'].append(dict(name=stage,exit=p.returncode,wall_s=round(time.perf_counter()-s,4),stdout_utf8=len(p.stdout.encode())))
                if p.returncode:
                    diagnostics=val.get('diagnostics') or [{}];rec['diagnostics']=[{k:v for k,v in row.items() if k in ('code','message','details')} for row in diagnostics[:3]]
                    raise ValueError(str(diagnostics[0].get('code','other_native_error')))
                return val['data']
            def pos(i):return [38000+90*(i%100),50000+90*(i//100),1058.59375]
            mid=n//2;obj=12088
            try:
                common="for i in range("+str(n)+"):\n    k=f'p{i}'\n    x=38000+90*(i%100)\n    y=50000+90*(i//100)\n    "
                ss=common+"a(k,12088,x,y,1058.59375,0)"
                ms=common+"emit({'op':'add','id':k,'fields':{'objectId':12088,'at_cm':[x,y,1058.59375],'assembly':'audit','yaw_deg':0}})"
                m=operations('M',ms,read(d/'empty.json'));h=operations('H',ss,read(d/'empty.json'));assert m==h and len(m)==n
                rec['identical_frontend_operations']=True
                checks=[dict(type='position',id='s'+str(i),instance='p'+str(i),expected_cm=pos(i),tolerance_cm=.01) for i in (0,mid,n-1)]
                dump(d/'checks.json',dict(schema=1,checks=checks))
                def compose(st,base,ops):
                    dump(d/'recipe.json',dict(schema=1,base_sha256=file_sha(d/base),operations=ops,checks=checks))
                    args=['compose',base,'recipe.json','--meshes',str(KIT)]
                    prev=cli(st+'_preview',*args);sha=prev['pugc_sha256'];cli(st+'_write',*args,'--expect-pugc-sha256',sha,'--out',st+'.pugc')
                    verified=cli(st+'_verify','verify',st+'.pugc','checks.json','--meshes',str(KIT))
                    assert verified['valid'] and file_sha(d/(st+'.pugc'))==sha==verified['pugc_sha256']
                    return sha
                rec['initial_sha']=compose('built','empty.json',m)
                cli('import','import','built.pugc','foreign.json')
                pr=read(d/'foreign.json');stable=[r['id'] for r in pr['instances']];assert len(set(stable))==n and stable[mid]=='p'+str(mid)
                m2=operations('M',"emit({'op':'update','id':'p"+str(mid)+"','fields':{'yaw_deg':23.0}})",pr);h2=operations('H',"rotate('p"+str(mid)+"',23)",pr);assert m2==h2
                rec['edited_sha']=compose('edited','foreign.json',h2)
                a=read_game(d/'built.pugc');b=read_game(d/'edited.pugc');assert a['objects'][mid]['spawnTransform']['rotation']!=b['objects'][mid]['spawnTransform']['rotation']
                b['objects'][mid]['spawnTransform']['rotation']=a['objects'][mid]['spawnTransform']['rotation'];assert a==b
                assert stable==[v['id'] for v in read(d/'edited.pugc.json')['instances']]
                rec.update(ok=True,one_rotation_only=True,stable_ids=n)
            except (subprocess.TimeoutExpired,ValueError) as e:
                rec['ok']=False;rec['error']='native command exceeded 45 s' if isinstance(e,subprocess.TimeoutExpired) else str(e)
        results.append(rec);dump(OUT,dict(note='synthetic off-grid stock props; identical lowered operations; no author, game client, global collision/terrain/beauty proof, or performance distribution',cases=results));print(n,rec['ok'],flush=True)
if __name__=='__main__':main()
