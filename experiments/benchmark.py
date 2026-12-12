"""Cost of visible messages for successful prepared programs, never estimated LLM success."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter
import traceback

import tiktoken

from fixtures import DATA,WORK,SRC,ROOT,config,dump,read
from fronts import modules,split
from execute import execute
from oracle import inspect

ENCODINGS=('o200k_base','cl100k_base')


def run(fronts,tasks,repeats,out):
    config()
    out.mkdir(parents=True,exist_ok=True)
    cache=WORK/'runs'
    cache.mkdir(exist_ok=True)
    guides=split((SRC/'guides.txt').read_text(),'## ')
    lib=modules()
    messages=dict(shared=guides['shared'][1],docs={f:guides[f][1] for f in fronts},
                  helpers=lib,briefs={},traces={})
    with (out/'events.jsonl').open('w') as log:
        for rep in range(repeats):
            for j,t in enumerate(tasks):
                shift=(j+rep)%len(fronts)
                order=fronts[shift:]+fronts[:shift]
                if rep%2:
                    order=order[::-1]
                for f in order:
                    folder,result=execute(t,f,cache)
                    body=result.pop('body')
                    prompt=result.pop('brief')
                    action=result.pop('action')
                    keys=result.pop('keys')
                    reply=result.pop('reply')
                    ok=False
                    try:
                        if result['code']:
                            raise RuntimeError(reply[-250:])
                        start=perf_counter()
                        evidence=inspect(t,folder)
                        elapsed=perf_counter()-start
                        result.update(oracle_sec=round(elapsed,5),evidence=evidence)
                        ok=True
                    except Exception as error:
                        traceback.print_exc()
                        result.update(error=str(error)[:500])
                    name=f+'-'+t
                    messages['briefs'][t]=prompt
                    parts=[k for k in lib if k in {'main','save',*keys}] if f=='B' else []
                    trace=dict(parts=parts,source=body,action=action,reply=reply,
                               audit='audit ok' if ok else 'audit failed '+result.get('error',''))
                    if name in messages['traces']:
                        assert messages['traces'][name]==trace,('non-deterministic messages',name)
                    else:
                        messages['traces'][name]=trace
                    result.update(rep=rep,task=t,fmt=f,ok=ok)
                    line=json.dumps(result,ensure_ascii=False,separators=(',',':'))
                    print(line,file=log,flush=True)
                    print(rep,t,f,'ok' if ok else 'FAIL',result['seconds'],flush=True)
        dump(out/'messages.json',messages)
    encode(out)


def encode(out):
    events=[json.loads(line) for line in (out/'events.jsonl').read_text().splitlines()]
    msg=read(out/'messages.json')
    all_rows=[]
    for name in ENCODINGS:
        enc=tiktoken.get_encoding(name)
        def cost(s):
            return len(enc.encode_ordinary(s))
        for rep in sorted(set(r['rep'] for r in events)):
            paid=set()
            for r in sorted((ev for ev in events if ev['rep']==rep),key=lambda e:(e['fmt'],e['task'])):
                t,f=r['task'],r['fmt']
                tr=msg['traces'][f+'-'+t]
                guide=cost(msg['shared'])+cost(msg['docs'][f])
                task=cost(msg['briefs'][t])
                reply=cost(tr['reply'])+cost(tr['audit'])
                code=cost(tr['source'])
                command=cost(tr['action'])
                inputs=guide+task+reply
                # Each reusable definition is transferred once as its own fragment.
                helper=sum(cost(msg['helpers'][p]) for p in tr['parts'])
                outputs=code+command+helper
                paid_docs=0 if f in paid else guide
                paid.add(f)
                new=sum(cost(msg['helpers'][p]) for p in tr['parts'] if (f,p) not in paid)
                paid.update((f,p) for p in tr['parts'])
                asm=sum(v['n'] for v in r.get('evidence',{}).values())
                all_rows.append(dict(encoding=name,rep=rep,task=t,fmt=f,ok=int(r['ok']),docs=guide,
                    prompt=task,reply=reply,source=code,command=command,helper=helper,
                    cold_in=inputs,cold_out=outputs,cold=inputs+outputs,
                    series_in=paid_docs+task+reply,series_out=new+code+command,
                    series=paid_docs+task+reply+new+code+command,
                    warm_in=task+reply,warm_out=code+command,warm=task+reply+code+command,
                    handoff=task if t=='10' else 0,visible_calls=1,cli_calls=len(r['events']),
                    cli_in_bytes=sum(e['sent'] for e in r['events']),
                    cli_out_bytes=sum(e['received'] for e in r['events']),
                    repairs=int(t in ('06','15')),retries=0,images=0,
                    seconds=r['seconds'],audit_s=r.get('oracle_sec',0),placements=asm,
                    published_bytes=sum(v['pair_bytes'] for v in r.get('evidence',{}).values())))
    with (out/'tokens.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=all_rows[0],lineterminator='\n')
        w.writeheader()
        w.writerows(all_rows)
    # Check geometry equality across interfaces, order independent, and repeat stability.
    semantics={}
    binaries={}
    for r in events:
        for n,d in r.get('evidence',{}).items():
            k=r['task']+':'+n
            assert semantics.setdefault(k,d['geometry'])==d['geometry'],('scene mismatch',r['fmt'],k)
            assert binaries.setdefault(r['fmt']+k,d['sha'])==d['sha'],('nondeterministic',r['fmt'],k)
    print(len(events),'episodes;',len(semantics),'distinct task outputs;',len(binaries),'stable streams')


def docs(out):
    config()
    texts={p:(ROOT/p).read_text() for p in ('AGENTS.md','.agents/skills/pugc-map/SKILL.md',
                                            'README.md','docs/API.md','docs/SCENE.md')}
    for cmd in ('schema compose','schema verify','--json capabilities'):
        texts['pugc '+cmd]=subprocess.check_output(['pugc',*cmd.split()],text=True)
    for label,s in split((SRC/'guides.txt').read_text(),'## ').items():
        texts['card '+label]=s[1]
    data={s:{k:len(tiktoken.get_encoding(s).encode_ordinary(v)) for k,v in texts.items()}
          for s in ENCODINGS}
    dump(out/'docs.json',data)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--fronts',default='BPDQH')
    p.add_argument('--tasks',nargs='+')
    p.add_argument('--repeat',type=int,default=3)
    p.add_argument('--out',type=Path,default=WORK/'measure')
    p.add_argument('--recount',action='store_true')
    args=p.parse_args()
    if args.recount:
        encode(args.out)
    else:
        cases=args.tasks or sorted(d.name for d in DATA.iterdir() if d.is_dir())
        run(args.fronts,cases,args.repeat,args.out)
    docs(args.out)
