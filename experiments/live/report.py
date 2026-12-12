"""Aggregate all attempts on every model. Optional deterministic re-evaluation without weights."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from spec import CARDS,TASKS,SEEDS,MODELS,fixtures
from check import verify,prepare,add,update

HERE=Path(__file__).resolve().parent
WORK=HERE.parents[1]/'work'/'live'
RESULTS=HERE.parent/'results'/'live'


def classify(error):
    if 'placements, need' in error:return 'count'
    if 'Wrong position' in error or 'Check object IDs' in error:return 'transform_or_object'
    if 'Unsupported field' in error:return 'fields'
    if 'unique' in error.lower() or 'duplicate' in error.lower():return 'id'
    return 'syntax_contract_or_other'


def aggregate(rows):
    flat=[a for r in rows for a in r['attempts']]
    ok=sum(int(r['attempts'][-1]['ok']) for r in rows)
    first=sum(int(r['attempts'][0]['ok']) for r in rows)
    info=dict(n=len(rows),first=first,passed=ok,repairs=len(flat)-len(rows),rescued=ok-first,
              attempts=len(flat),cli=sum(a['calls'] for a in flat),input=sum(a['prompt_tokens'] for a in flat),
              output=sum(a['completion_tokens'] for a in flat),tokens=sum(a['total_tokens'] for a in flat),
              retry_input=sum(a['prompt_tokens'] for r in rows for a in r['attempts'][1:]),
              seconds=round(sum(a['seconds'] for a in flat),3),truncated=sum(a['finish']=='length' for a in flat),
              median_s=round(median(sum(a['seconds'] for a in r['attempts']) for r in rows),3),
              last_failure=dict(Counter(classify(r['attempts'][-1]['error'])
                                        for r in rows if not r['attempts'][-1]['ok'])))
    assert info['input']+info['output']==info['tokens']
    info['per_success']=round(info['tokens']/ok,2) if ok else None
    info['per_task']=[sum(r['task']==t and r['attempts'][-1]['ok'] for r in rows)
                      for t in sorted({r['task'] for r in rows})]
    return info


def gold(fmt,t):
    start,out=fixtures(t)
    buf=[]
    for i,row in enumerate(out):
        if start and row==start[i]: continue
        k,m,x,y,z,yaw,sx,sy,sz=row
        k=k if start else 'p'+str(i)
        args=(k,x,y,z) if start else (k,m,x,y,z,yaw,sx,sy,sz)
        if fmt=='P':
            buf.append(('u' if start else 'a')+repr(args))
        if fmt=='B':
            buf.append((update if start else add)(*args))
        if fmt=='D':
            buf.append(('=' if start else '')+' '.join(map(str,args)))
        if fmt=='Q':
            buf.append(f"UPDATE p SET x={x},y={y},z={z} WHERE id='{k}';" if start else
                       f"INSERT INTO p VALUES {args};")
    return json.dumps(buf) if fmt=='B' else '\n'.join(buf)


def check_all(results,root):
    prepare(root)
    for fmt,t in product(CARDS,range(len(TASKS))):
        result=verify(fmt,gold(fmt,t),t,root)
        assert result['ok'],(fmt,t,result)
    print('24/24 positive controls')
    for row in results:
        for a in row['attempts']:
            status=verify(row['interface'],a['text'],row['task'],root)
            assert all(a.get(k)==v for k,v in status.items()),(row,status)
    print('Replayed',sum(len(r['attempts']) for r in results),'answers')


def summarize(src,dest,keys,recheck):
    dest.mkdir(parents=True,exist_ok=True)
    all_rows=[]
    summary={}
    for name in keys:
        rs=[json.loads(s) for s in (src/(name+'.jsonl')).read_text().splitlines()]
        expected=set(product(CARDS,range(len(TASKS)),SEEDS))
        assert len(rs)==len(expected) and {(r['interface'],r['task'],r['seed']) for r in rs}==expected
        assert all(r['model']==name and len(r['attempts'])==(1 if r['attempts'][0]['ok'] else 2) for r in rs)
        all_rows.extend(rs)
        summary[name]={}
        print(name)
        for k in CARDS:
            computed=aggregate([r for r in rs if r['interface']==k])
            summary[name][k]=computed
            print(k,computed['first'],computed['passed'],computed['tokens'],computed['per_success'],computed['per_task'])
    if recheck:
        with TemporaryDirectory(dir=dest) as root:
            check_all(all_rows,Path(root))
    (dest/'summary.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False)+'\n')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--src',type=Path,default=RESULTS)
    p.add_argument('--out',type=Path,default=WORK/'metrics')
    p.add_argument('--models',nargs='+',choices=MODELS,default=list(MODELS))
    p.add_argument('--recheck',action='store_true')
    args=p.parse_args()
    summarize(args.src,args.out,args.models,args.recheck)
