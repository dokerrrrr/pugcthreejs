"""Ablation on real failed and accepted candidates. Does not infer causes from evidence."""
from collections import Counter,defaultdict
import hashlib
from pathlib import Path
import json
import tiktoken

BASE=Path(__file__).resolve().parent
SRC=BASE/'media'/'tide'
OUT=BASE.parent/'work'/'study'/'feedback.json'


def compress(report):
    payload=report.get('data',report)
    sha=payload.get('pugc_sha256',payload.get('sha'))
    assert len(sha)==64
    decoder={}
    text=[]
    for item in payload['checks']:
        key=item['id']
        status=item['status']
        coverage=item['coverage']
        if coverage!='complete' or status=='unavailable':
            raise ValueError('Unknown coverage. Escalate the full report.')
        assert not item['missing_geometry']
        if item['type']=='clear_volume':
            entries=item['obstacles']
            assert len(entries)==item['obstacle_count'],'truncated evidence'
            problems=[(v['reason'],v) for v in entries]
            header=f'{key} {status} {coverage} blockers={len(entries)}'
        elif item['type']=='walkable_route':
            problems=[(v['reason'],v['obstacle']) for v in item['issues']]
            header=f"{key} {status} {coverage} samples={len(item['samples'])} issues={len(problems)}"
        else:
            raise ValueError('Unknown check. Use full result.')
        assert (status=='pass')==(len(problems)==0)
        text.append(header)
        groups=defaultdict(list)
        for i,(why,witness) in enumerate(problems):
            assert witness['source_ref']['pugc_sha256']==sha
            groups[why,witness['object_id']].append((i,witness))
        decoder[key]=[]
        for (why,oid),members in groups.items():
            unique={w['instance_id']:w['source_ref']['record_index'] for _,w in members}
            start,w=members[0]
            text.append(f"{why} {oid} ×{len(members)} on {len(unique)} objects, "
                        f"e.g. {w['instance_id']} #{w['source_ref']['record_index']}")
            decoder[key].append({'why':why,'oid':oid,'members':[i for i,w in members],
                                 'records':unique})
        assert sorted(i for g in decoder[key] for i in g['members'])==list(range(len(problems)))
    outcome='OK' if all(c['status']=='pass' for c in payload['checks']) else 'BLOCK'
    text.insert(0,outcome+' @'+sha[:12])
    text.append('render meshes only · details '+('verification' if outcome=='OK' else 'initial-failure')+'.json')
    return '\n'.join(text),decoder


def run():
    messages={}
    groups={}
    for key,filename in [('fail','initial-failure.json'),('pass','verification.json')]:
        raw=(SRC/filename).read_text()
        result=json.loads(raw)
        messages[key+'_full']=raw
        messages[key+'_short'],groups[key]=compress(result)
        # Never silently accept partial coverage or truncated lists.
        if key=='fail':
            for mutation in ('truncated','unknown'):
                r=json.loads(raw)
                check=r['data']['checks'][0]
                if mutation=='truncated':check['obstacles'].pop()
                else:check['coverage']='partial'
                try:compress(r)
                except (ValueError,AssertionError):pass
                else:raise AssertionError(mutation)
    code=(BASE/'programs/tide.py').read_text()
    messages['correct_source']=code
    messages['initial_source']=code.replace('Y+155*s,90*(s+1),Z','Y+155*s,90*s,Z')
    messages['local_edit']='Y+155*s,90*s,Z → Y+155*s,90*(s+1),Z'
    tables={}
    for name in ('o200k_base','cl100k_base'):
        enc=tiktoken.get_encoding(name)
        counts={k:len(enc.encode_ordinary(v)) for k,v in messages.items()}
        counts['visible_before']=sum(counts[k] for k in ('initial_source','fail_full','local_edit','pass_full'))
        counts['visible_after']=sum(counts[k] for k in ('initial_source','fail_short','local_edit','pass_short'))
        tables[name]=counts
    out={'messages':{k:v for k,v in messages.items() if k.endswith('_short') or k=='local_edit'},
         'groups':groups,'tokens':tables}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
    print(out['messages'],tables)


if __name__=='__main__':run()
