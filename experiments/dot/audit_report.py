"""Compute both sides of the observed port ledger and replay eight author workflows offline."""
import argparse,base64,hashlib,io,json,tempfile,zipfile
from pathlib import Path
from collections import Counter,defaultdict
from copy import deepcopy
from gateway import ROOT
from fixtures import dump,read,file_sha,cli
from collect import counts,zipfiles
from pugc_toolkit.pugc_codec import read_game
from pugc_toolkit.pick_index import _read_header
import audit_flow as A
OUT=A.OUT
def parse(p):return [json.loads(v) for v in p.read_text().splitlines() if v.strip()]
def ident(x):return {k:v for k,v in x.items() if k!='revision'}
def archive():
    rows=[];info=[];pack=[];images=[]
    for k,(mode,task,seed) in A.CASES.items():
        d=A.BASE/k; ff=read(d/'fixture.json'); ack=read(d/'accepted.json'); old=read_game(d/'source.pugc'); raw=read_game(d/'final.pugc')
        assert ack['ok'] and ack['source_unchanged'] and ack['other_edit_preserved'] and ack['sha']==file_sha(d/'final.pugc')
        assert (not (d/'source.pugc.json').exists()) and len(old['objects'])==12 and len(raw['objects'])==14
        ops=[];sums=defaultdict(int);events=parse(d/'ledger.jsonl');author='B' if int(k)<5 else 'F'
        for ev in events:
            kind=ev['kind'];inp=ev['input'];out=ev['output'];op=kind if kind!='query' else json.loads(inp)['op'];ops.append(op)
            for name,st in [('input',inp),('output',out),('source',inp if kind=='submit' else ''),('card',out if kind=='card' else ''),('observation',out if op in ('pick','inspect','area','shape','refresh','help') else '')]:
                for enc,n in counts(st).items():sums[name+'_'+enc]+=n
            sums['native_calls']+=len(ev.get('native',[]));sums['native_stdout_utf8']+=sum(t['stdout_utf8'] for t in ev.get('native',[]))
            rows.append(dict(case=k,author=author,mode=mode,task=task,**ev))
        assert set(('card','pick','inspect','shape','area','submit','refresh','release'))<=set(ops)
        conflicts=[r for r in events if r['kind']=='submit' and json.loads(r['output']).get('code')=='revision_conflict']
        assert len(conflicts)==1 and not (d/'stale.pugc').exists() and 'revision_conflict'==read(d/'conflict.json')['code']
        assert all('auditOpaque' in r for r in old['objects']) and [r['auditOpaque'] for r in old['objects']]==[r['auditOpaque'] for r in raw['objects'][:12]]
        for name in ('preview','final'):
            assert read(d/(name+'.pugc.json'))['pugc_sha256']==file_sha(d/(name+'.pugc'))
        for enc in ('utf8','o200k','cl100k'):sums['visible_'+enc]=sums['input_'+enc]+sums['output_'+enc]
        info.append(dict(case=k,author=author,mode=mode,task=task,seed=seed,events=len(events),submissions=ops.count('submit'),ops=ops,ok=True,opaque=12,records=14,
                         native={name:file_sha(d/name) for name in ('source.pugc','source.png','source.pick','preview.pugc','preview.pugc.json','final.pugc','final.pugc.json')},totals=dict(sums)))
        for name in ('source.pugc','preview.pugc','preview.pugc.json','final.pugc','final.pugc.json','fixture.json','draft.src'):
            pack.append((k+'/'+name,d/name))
        images.extend([(k+'/'+name,d/name) for name in ['source.png','source.pick']])
    with (OUT/'attempts.jsonl').open('w') as h:
        for r in rows:h.write(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n')
    for nm,items in [('native-pairs.zip',pack),('source-views.zip',images)]:zipfiles('audit/'+nm,items)
    agg={}
    for name,v in [('mode',[(x['mode'],x) for x in info]),('author_mode',[(x['author']+'_'+x['mode'],x) for x in info]),('task_mode',[(x['task']+'_'+x['mode'],x) for x in info])]:
        ag=defaultdict(Counter)
        for f,r in v:
            ag[f].update(r['totals']);ag[f]['chains']+=1;ag[f]['events']+=r['events'];ag[f]['submissions']+=r['submissions']
        agg[name]={f:dict(s) for f,s in ag.items()}
    dump(OUT/'summary.json',dict(cases=info,aggregate=agg,counted='all observed card/query/source/receipt UTF-8 of the port; o200k and cl100k proxies, not actual Dot billing or full context'))
def portable_zip(name):
    # The branch stores the exact ZIP bytes in portable base64 text; local collection produces ordinary zip files.
    path=OUT/name
    data=path.read_bytes() if path.exists() else base64.b64decode((OUT/(name+'.b64')).read_bytes())
    index=OUT/'archive-index.json'
    if index.exists():assert hashlib.sha256(data).hexdigest()==read(index)[name]['sha256']
    return zipfile.ZipFile(io.BytesIO(data))
def replay():
    summary=read(OUT/'summary.json');rows=parse(OUT/'attempts.jsonl');rpt=[]
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as tmp,portable_zip('native-pairs.zip') as zp,portable_zip('source-views.zip') as zi:
        for cs in summary['cases']:
            k=cs['case'];mode=cs['mode'];role=cs['task'];d=Path(tmp)/k;d.mkdir();e=[x for x in rows if x['case']==k]
            for name in ('source.pugc','fixture.json','draft.src','source.png','source.pick'):
                (d/name).write_bytes((zi if name in ('source.png','source.pick') else zp).read(k+'/'+name))
            assert all(file_sha(d/name)==cs['native'][name] for name in ('source.pugc','source.png','source.pick'))
            with (d/'source.pick').open('rb') as f:h=_read_header(f)
            assert h['frame_sha256']==file_sha(d/'source.png') and h['pugc_sha256']==file_sha(d/'source.pugc')
            ff=read(d/'fixture.json');cli('import',d/'source.pugc',d/'base0.json');pr=read(d/'base0.json')
            pr['instances'][ff['peer']]['spawnTransform']['translation']['x']+=13;dump(d/'base1.json',pr)
            ns=0;pin=0;rh=None
            for ev in e:
                kind,i,o=ev['kind'],ev['input'],ev['output']
                if kind=='card':assert A.brief(k,d)==o;continue
                rr=json.loads(o)
                if kind=='query':
                    req=json.loads(i);op=req['op']
                    if op=='release':
                        assert rh and any(json.loads(v['output']).get('revision')==req['revision'] for v in e if v['kind']=='query')
                        assert rh==file_sha(d/'base1.json')
                        A.verify_artifact(d,ff,role,'base1.json',(d/'draft.src').read_text(),mode,'final')
                        assert rr['ok'] and rr['sha']==file_sha(d/'final.pugc')
                    else:
                        result,_=A.observe(d,req,ff);assert ident(result)==ident(rr)
                        if op=='refresh':rh=result['revision']
                        pin+=1
                else:
                    assert kind=='submit'
                    try: s,_,_=A.verify_artifact(d,ff,role,'base0.json',i,mode,'preview')
                    except (ValueError,KeyError,TypeError,IndexError,NameError,SyntaxError) as ex:
                        assert 'error' in rr and str(ex)==rr['error'];continue
                    assert s==rr['preview']
                    bad,_=A.cli0(d,'compose','base1.json','candidate.json','--meshes',str(A.KIT),'--out','stale.pugc')
                    assert bad['diagnostics'][0]['code']==rr['code']=='revision_conflict' and not (d/'stale.pugc').exists()
                    (d/'draft.src').write_text(i);dump(d/'conflict.json',rr);ns+=1
            assert ns==1
            for name in ('preview.pugc','preview.pugc.json','final.pugc','final.pugc.json'):
                assert (d/name).read_bytes()==zp.read(k+'/'+name) and file_sha(d/name)==cs['native'][name]
            rpt.append(dict(case=k,signed_frame=True,matched_observations=pin,real_stale_rejection=True,unpublished_stale=True,preview_and_final_pairs_byte_exact=True))
    return rpt
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--replay',action='store_true');args=ap.parse_args()
    if not args.replay:archive()
    results=replay()
    if not args.replay:dump(OUT/'replay.json',dict(verified=results,import_path_note='Native project SHA includes the absolute import path. A fresh replay binds release to its freshly observed full SHA; signed input, selection, content and native output pairs match byte for byte.'))
    print(json.dumps(results))
