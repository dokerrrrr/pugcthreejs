"""Aggregate measured, single-exposure costs. Apply the SAME optional adapter to all surfaces."""
from __future__ import annotations

import argparse
import ast
import csv
import json
from pathlib import Path
from statistics import median
from math import ceil

import tiktoken

ROOT=Path(__file__).resolve().parent
F=ROOT/'results'/'matched'
ENC=('o200k_base','cl100k_base')
PALETTE=("site_data.py даёт X,Y центр, Z высоту грунта (максимум), вода 0. 12088 стойка от низа высотой H, "
         "13001 плита (0,-1000,0)…(1000,0,20), 16052 скамья. "
         "Участки и проверки в areas.json, checks.json. OK N +добавлено ~обновлено -удалено @sha12. "
         "Нули пропущены. Полные SHA в отчёте.")


def prompt(brief):
    lines=brief.splitlines()
    task=lines[0]
    info,site=lines[1].split(' XYZ cm. ')
    # Keep every actionable note. Clearances are executable contracts on disk.
    # Shorten the JSON witness but retain its exact XYZ box.
    if info.strip().startswith('{'):
        box=json.loads(info)['checks'][0]
        assert box['type']=='clear_volume'
        info=f"пусто {box['min_cm']}…{box['max_cm']}"
    # Preserve the precise operating envelope for non-flat sites.
    a=site.partition('вода')[0]
    if len(set(a.split('грунт ')[-1].rstrip(', ').split('…')))>1:
        info+=' '+a.rstrip(', ')
    info=info.strip()
    params=' '.join(s for s in lines[2:] if s.startswith('P_'))
    return '\n'.join(p for p in (task,info,params) if p)


def compact(tr):
    if tr['audit']!='audit ok':
        return tr['reply']+'\n'+tr['audit']
    lines=[]
    for row in tr['reply'].strip().splitlines():
        key,n,h,d=row.split(maxsplit=3)
        changes=ast.literal_eval(d)
        assert set(changes)=={'add','update','delete'} and len(h)==12
        delta=''.join(s+str(changes[k]) for s,k in zip('+~-',('add','update','delete')) if changes[k])
        lines.append(' '.join((key,n,delta,'@'+h)))
    return 'OK '+'\n'.join(lines)


def measure(src):
    msg=json.loads((src/'messages.json').read_text())
    traces=msg['traces']
    with (src/'tokens.csv').open() as f:
        rows=[{k:v if k in ('task','encoding','fmt') else float(v) if k in ('seconds','audit_s') else int(v)
               for k,v in r.items()} for r in csv.DictReader(f)]
    fmt=list(dict.fromkeys(r['fmt'] for r in rows))
    tasks=sorted(msg['briefs'])
    reps=sorted(set(r['rep'] for r in rows))
    assert len(rows)==len(fmt)*len(tasks)*len(reps)*len(ENC)
    totals={}
    alt={'shared':PALETTE,'prompts':{k:prompt(v) for k,v in msg['briefs'].items()},
         'replies':{k:compact(v) for k,v in traces.items()}}
    per=[]
    for name in ENC:
        enc=tiktoken.get_encoding(name)
        def tok(s):return len(enc.encode_ordinary(s))
        totals[name]=all_f={}
        for key in fmt:
            all_rows=[r for r in rows if r['encoding']==name and r['fmt']==key]
            seq=[r for r in all_rows if r['rep']==0]
            assert sorted(r['task'] for r in seq)==tasks
            for r in seq:
                for v in all_rows:
                    if r['task']==v['task']:
                        assert all(v[k]==r[k] for k in r if k not in ('rep','seconds','audit_s'))
            for r in seq:
                task=r['task']
                old=r['prompt']+r['reply']
                r['brief_only']=tok(msg['briefs'][task].splitlines()[0])
                r['short_in']=tok(alt['prompts'][task])
                r['short_reply']=tok(alt['replies'][key+'-'+task])
                r['adapted']=r['series']-old+r['short_in']+r['short_reply']+tok(PALETTE)*(task==tasks[0])
                per.append({k:r[k] for k in ('encoding','fmt','task','docs','brief_only','prompt','reply','source',
                                           'command','helper','cold','series','warm','short_in','short_reply','adapted')})
            # One repetition for text costs, all repetitions for wall time.
            sums={k:sum(r[k] for r in seq) for k in seq[0] if k not in ('rep','encoding','fmt','task','docs','seconds','audit_s')}
            sums.update(docs=seq[0]['docs'],palette=tok(PALETTE),tasks=len(tasks),reps=len(reps))
            sums['paid_helpers']=sums['series_out']-sums['warm_out']
            sums['adapted_in']=sums['adapted']-sums['series_out']
            sums['warm_reduced']=sums['adapted']-sums['docs']-sums['paid_helpers']-sums['palette']
            sums['holdout_warm']=sum(r['warm'] for r in seq if r['task'].startswith('H'))
            sums['time_per_series']=[round(sum(r['seconds'] for r in all_rows if r['rep']==i),5) for i in reps]
            sums['series_per_success']=round(sums['series']/sums['ok'],2) if sums['ok'] else None
            for col in ('seconds','audit_s'):
                values=sorted(r[col] for r in all_rows)
                sums[col]={'min':values[0],'p50':median(values),'p95':values[ceil(.95*len(values))-1],'max':values[-1]}
            all_f[key]=sums
        for key,d in all_f.items():
            d['saving_pct']={k:round(100*(1-d[k]/all_f['B'][k]),3) for k in (
                'cold','warm','series','source','adapted','warm_reduced','holdout_warm') if all_f['B'][k]}
            d['saving_pct']['adapter_only']=round(100*(1-d['adapted']/d['series']),3)
    return totals,alt,per


def export(src,out):
    totals,alt,per=measure(src)
    out.mkdir(parents=True,exist_ok=True)
    for file,value in (('totals',totals),('adapter',alt)):
        (out/(file+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
    with (out/'per-task.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=per[0],lineterminator='\n')
        w.writeheader();w.writerows(per)
    cols='cold_in cold_out cold series_in series_out series warm source command adapted holdout_warm'.split()
    print('fmt',*cols)
    for name,rows in totals.items():
        print(name)
        for k,d in rows.items():print(k,*(d[c] for c in cols))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--src',type=Path,default=F)
    p.add_argument('--out',type=Path,default=ROOT.parent/'work'/'study'/'report')
    args=p.parse_args()
    export(args.src,args.out)
