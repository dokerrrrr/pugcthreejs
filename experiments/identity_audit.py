"""Additional checks on identity-critical frozen programs, after the receipt counterexample.
The original 255 timings and counters are never overwritten or included as new observations.
"""
from __future__ import annotations

from hashlib import sha256
import json
from tempfile import TemporaryDirectory
from pathlib import Path

from execute import execute
from fixtures import SRC, WORK, DATA, read, dump, file_sha
from oracle import inspect, key
from pugc_toolkit.pugc_codec import read_game


def records(path,task,name):
    if task=='13':
        return [(k,oid) for k,oid,*_ in read(DATA/task/'sheet.json')]
    src={'06':'base','07':'current','09':'base','10':'B','H2':'base'}[task]
    items=read(path/(src+'.json'))['instances']
    if task in ('09','H2'):
        assert [p['id'] for p in items]==['import-'+str(i).zfill(4) for i in range(len(items))]
        source=read_game(DATA/task/'source.pugc')['objects']
        assert [p['objectId'] for p in items]==[r['objectId'] for r in source]
    return [(p['id'],p['objectId']) for p in items]


def hashed(obj):
    return sha256(json.dumps(obj,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def main():
    first=[r for r in map(json.loads,(SRC/'results/matched/events.jsonl').read_text().splitlines()) if r['rep']==0]
    out=WORK/'identity'
    out.mkdir(exist_ok=True,parents=True)
    seen={}
    trace=[]
    for t in ('06','07','09','10','13','H2'):
        for method in 'BPDQH':
            with TemporaryDirectory(dir=out) as tmp:
                path,result=execute(t,method,Path(tmp))
                assert result['code']==0,result['reply']
                facts=inspect(t,path)
                frozen=next(r for r in first if r['task']==t and r['fmt']==method)
                assert facts==frozen['evidence'],(t,method,facts,frozen)
                for name,details in facts.items():
                    receipt=path/(name+'.pugc.json')
                    r=read(receipt)
                    raw=read_game(path/(name+'.pugc'))
                    pairs=records(path,t,name)
                    assert [(q['id'],q['objectId']) for q in r['instances']]==pairs,(t,method)
                    assert [m for _,m in pairs]==[row['objectId'] for row in raw['objects']]
                    # Compare the association of each name and transform, without sorting.
                    tied=hashed([(k,key(row)) for (k,_),row in zip(pairs,raw['objects'],strict=True)])
                    assert seen.setdefault((t,name),tied)==tied,(t,method,name)
                    trace.append(dict(task=t,fmt=method,name=name,rows=len(pairs),binary=details['sha'],
                                      receipt=file_sha(receipt),names_and_oids=hashed(pairs),identity_geometry=tied))
            print(t,method,len(trace),flush=True)
    assert len(trace)==35 and len(seen)==7
    dump(out/'identity.json',dict(replayed_episodes=30,outputs=len(trace),
        checked_records=sum(r['rows'] for r in trace),matched_frozen=True,matched_id_order=True,rows=trace))


if __name__=='__main__':
    main()
