"""Compute the two independent endpoints in CHOICE.md. Does not generate responses."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from itertools import combinations
from pathlib import Path
from statistics import median

import choice as study
from choice import c
from compare import contrast, count_history, save
from cycle_report import passed, stage_outcomes, totals

ENDPOINTS={'own':('design','edit'),'supplied':('reference',)}
METRICS=study.STAGE/'metrics'


def get_log(name,path):
    rows=c.lines(path)
    keys={r['key'] for r in rows}
    assert len(keys)==len(rows) and rows
    sig={r['signature'] for r in rows}
    assert len(sig)==1
    it=iter(rows)

    def stage(t,seed,fmt,phase):
        group=[]
        for attempt in (1,2):
            r=next(it)
            assert r['key']==f'{t}-{seed}-{fmt}-{phase}-{attempt}'
            assert r['generation_seed']==seed+study.PHASES[phase]+(attempt-1)*1000
            assert [r[k] for k in ('model','task','seed','interface','phase','attempt')]==[
                name,t,seed,fmt,phase,attempt]
            assert r['prompt_tokens']+r['completion_tokens']==r['total_tokens']
            assert r['ok']==('evidence' in r)==('error' not in r)
            assert ('final_read_estimate' in r)==(phase!='design' and r['ok'])
            if r['ok'] and phase!='design':
                assert r['evidence']['unchanged_pairs'] and len(r['evidence']['untouched'])==2
            group.append(r)
            if r['ok']:
                break
        return group

    runs=[]
    for t,seed,fmt in study.schedule():
        design=stage(t,seed,fmt,'design')
        edit=stage(t,seed,fmt,'edit') if passed(design) else []
        ref=stage(t,seed,fmt,'reference')
        runs.append(dict(task=t,seed=seed,interface=fmt,design=design,edit=edit,reference=ref))
    assert next(it,None) is None and len(runs)==16
    return rows,runs


def full(case,steps):
    return all(passed(case[k]) for k in steps)


def messages(case,steps):
    return [r for k in steps for r in case[k]]


def per_case(case,steps):
    t=case['task']
    r=dict(task=t,seed=case['seed'],successful=full(case,steps),
           **totals(messages(case,steps)))
    if 'design' in steps and passed(case['design']):
        e=case['design'][-1]['evidence']
        r['plans']=[study.numbers(t,e[k]['rows']) for k in 'AB']
        assert all(a!=b for a,b in zip(*r['plans'],strict=True))
    if r['successful']:
        end=case[steps[-1]][-1]['evidence']['edited']
        r['after']=study.numbers(t,end['rows'])
        r['geometry']=c.digest(end['placements'])
    return r


def per_form(cases,steps):
    checks=[per_case(v,steps) for v in cases]
    times=[r['seconds'] for r in checks]
    success=sum(v['successful'] for v in checks)
    all_costs=totals([r for v in cases for r in messages(v,steps)])
    result=dict(**all_costs,n=len(cases),passed=success,
                first_all=sum(all(v[k] and v[k][0]['ok'] for k in steps) for v in cases),
                per_success=round(all_costs['tokens']/success,3) if success else None,
                failed_tokens=sum(v['tokens'] for v in checks if not v['successful']),
                seconds_min_median_max=[min(times),round(median(times),5),max(times)],
                stages={k:stage_outcomes([v[k] for v in cases]) for k in steps},
                distinct_after=len({v['geometry'] for v in checks if v['successful']}),cases=checks)
    if 'design' in steps:
        positions=set()
        plans=set()
        pairs=set()
        for v in checks:
            if 'plans' in v:
                # Compare geometry, including which prop is the bench, ignoring left/right labels.
                ordered=[]
                for a,b,s in v['plans']:
                    positions.update([a,b,s])
                    key=(min(a,b),max(a,b),s)
                    plans.add(key)
                    ordered.append(key)
                pairs.add(tuple(ordered))
        result.update(distinct_plans=len(plans),distinct_pairs=len(pairs),occupied_cells=sorted(positions))
    return result


def endpoint(cases,steps):
    groups={fmt:[v for v in cases if v['interface']==fmt] for fmt in study.FORMS}
    forms={fmt:per_form(v,steps) for fmt,v in groups.items()}
    paired={fmt:{(v['task'],v['seed']):dict(
        attempts=[dict(ok=v['successful'],total_tokens=v['tokens'])])
        for v in form['cases']} for fmt,form in forms.items()}
    return dict(forms=forms, comparisons={
        a+'-'+b:contrast(paired[a],paired[b]) for a,b in combinations(study.FORMS,2)},
        **totals([r for case in cases for r in messages(case,steps)]))


def report(name,source):
    rows,cases=get_log(name,source/(name+'.jsonl'))
    out=dict(model=name,signature=rows[0]['signature'],actual=totals(rows))
    for name,steps in ENDPOINTS.items():
        out[name]=endpoint(cases,steps)
    for key in ('attempts','input','output','tokens','cli_calls','retry_tokens','final_read_estimate'):
        assert out['actual'][key]==sum(out[k][key] for k in ENDPOINTS)
    return out


def vocab(name,source):
    from llama_cpp import Llama,__version__
    path=c.ROOT/'work/models'/(name+'.gguf')
    assert c.file_sha(path)==c.MODELS[name][3]
    rows,cases=get_log(name,source/(name+'.jsonl'))
    budget={}
    with closing(Llama(model_path=str(path),vocab_only=True,n_ctx=512,verbose=False)) as llm:
        for endpoint_name,steps in ENDPOINTS.items():
            counts=Counter()
            for case in cases:
                for phase in steps:
                    pairs=[(r['prompt'],r) for r in case[phase]]
                    if pairs:
                        counts.update(count_history(llm,pairs))
            measured=totals([r for case in cases for r in messages(case,steps)])
            assert counts['verified_prompts']==measured['attempts']
            assert sum(counts[k] for k in ('first_input','repeated_prefix','retry_rest'))==measured['input']
            budget[endpoint_name]=dict(counts)
        for r in rows:
            if 'final_text' in r:
                assert r['final_text']==study.FINAL
                assert len(llm.tokenize(r['final_text'].encode(),add_bos=False,special=False))==r['final_read_estimate']
    return dict(model=name,engine=__version__,gguf_sha256=c.MODELS[name][3],**budget)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--src',type=Path,default=study.STORE)
    p.add_argument('--out',type=Path,default=METRICS)
    p.add_argument('--model',choices=c.MODELS)
    p.add_argument('--tokenizer',action='store_true')
    args=p.parse_args()
    for name in ([args.model] if args.model else c.MODELS):
        if args.tokenizer:
            save(args.out/(name+'.tokens.json'),vocab(name,args.src))
        else:
            results=report(name,args.src)
            save(args.out/(name+'.summary.json'),results)
            for ep in ENDPOINTS:
                for fmt,row in results[ep]['forms'].items():
                    print(name,ep,fmt,row['passed'],row['tokens'],row['per_success'])
