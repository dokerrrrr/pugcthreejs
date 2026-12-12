"""Cost of the two possible continuations from each shared first answer in PROFILE.md."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from itertools import combinations
from pathlib import Path
from statistics import median

import cycle
import profile_spec as spec
from compare import contrast, count_history, save

PHASES = ('first','R0','R1')


def cases(name, path):
    rows = cycle.lines(path/(name+'.jsonl'))
    done, missing = spec.prefix(name,rows)
    assert not missing and done==len(spec.schedule())
    groups = {}
    for r in rows:
        case = groups.setdefault((r['task'],r['seed'],r['interface']),{})
        case[r['phase']] = r
        if r['ok']:
            assert r['levels']==r['evidence']['levels'] and r['final_text']==spec.FINAL
    assert len(groups)==done
    return groups


def total(rows):
    calls = [event for row in rows for event in row['cli']]
    return dict(attempts=len(rows), input=sum(r['prompt_tokens'] for r in rows),
                output=sum(r['completion_tokens'] for r in rows),
                tokens=sum(r['total_tokens'] for r in rows),
                retry_input=sum(r['prompt_tokens'] for r in rows if r['phase']!='first'),
                retry_tokens=sum(r['total_tokens'] for r in rows if r['phase']!='first'),
                final_read_estimate=sum(r.get('final_read_estimate',0) for r in rows),
                seconds=round(sum(r['seconds'] for r in rows),5),
                validation_sec=round(sum(r['validation_sec'] for r in rows),5),
                cli_calls=len(calls), cli_sec=round(sum(e['seconds'] for e in calls),5),
                cli_bytes=sum(e['bytes'] for e in calls))


def path_for(case, phase):
    use = [case['first']]
    if phase!='first' and not use[0]['ok']:
        use.append(case[phase])
    return use


def treatment(selected):
    rows = [r for seq in selected.values() for r in seq]
    final = [seq[-1] for seq in selected.values()]
    passed = [r for r in final if r['ok']]
    count = len(passed)
    budget = total(rows)
    durations = [sum(v['seconds'] for v in seq) for seq in selected.values()]
    repeats = [seq for seq in selected.values() if len(seq)==2]
    return dict(**budget, n=len(selected), passed=count, retries=len(repeats),
                rescued=sum(seq[1]['ok'] for seq in repeats),
                same_text=sum(a['text']==b['text'] for a,b in repeats),
                same_error=sum(a['error']==b.get('error') for a,b in repeats),
                failed_tokens=sum(r['total_tokens'] for seq in selected.values()
                                  if not seq[-1]['ok'] for r in seq),
                per_success=round(budget['tokens']/count,3) if count else None,
                distinct_profiles=len({tuple(r['levels']) for r in passed}),
                distinct_profiles_by_task=[len({tuple(r['levels']) for r in passed if r['task']==t})
                                           for t in range(2)],
                formula_no_table=sum(r['interface']=='F' and not r['table'] for r in passed),
                seconds_min_median_max=[round(val,5) for val in (min(durations),median(durations),max(durations))],
                errors=Counter(r['code'] for r in final if not r['ok']),
                profiles=[dict(task=t,seed=s,name=seq[-1]['evidence']['name'])
                          for (t,s),seq in selected.items() if seq[-1]['ok']])


def compare_paths(left,right):
    def wrap(group):
        return {k:dict(attempts=seq) for k,seq in group.items()}
    paired = contrast(wrap(left),wrap(right))
    same = [key for key in paired['both'] if
            left[key][-1]['evidence']['geometry']==right[key][-1]['evidence']['geometry']]
    paired['identical'] = same
    paired['identical_tokens'] = [
        sum(r['total_tokens'] for key in same for r in side[key]) for side in (left,right)
    ] if same else None
    return paired


def report(name, groups):
    actual = total([r for case in groups.values() for r in case.values()])
    forms, paths = {}, {}
    for fmt in spec.FORMS:
        subset = {(t,s):v for (t,s,f),v in groups.items() if f==fmt}
        versions = {p:{k:path_for(v,p) for k,v in subset.items()} for p in PHASES}
        paths[fmt] = versions
        exits = {phase:treatment(v) for phase,v in versions.items()}
        alternatives = [dict(task=t,seed=s,**spec.nearby(t,v['first']['levels']))
                        for (t,s),v in subset.items() if not v['first']['ok']]
        exits['R0-R1'] = compare_paths(versions['R0'],versions['R1'])
        exits['nearby'] = dict(status=Counter(x['status'] for x in alternatives),cases=alternatives)
        forms[fmt] = exits
    for field in ('attempts','tokens','input','output','final_read_estimate','cli_calls','cli_bytes'):
        assert actual[field] == sum(v['R0'][field]+v['R1'][field]-v['first'][field] for v in forms.values())
    comparisons = {p:{a+'-'+b:compare_paths(paths[a][p],paths[b][p])
                      for a,b in combinations(spec.FORMS,2)} for p in PHASES}
    return dict(model=name, signature=spec.signature(), actual=actual, forms=forms, comparisons=comparisons)


def tokens(name,groups):
    from llama_cpp import Llama, __version__
    path = cycle.ROOT/'work/models'/(name+'.gguf')
    assert cycle.file_sha(path)==cycle.MODELS[name][3]
    counts = Counter()
    by_form = {}
    with closing(Llama(model_path=str(path),vocab_only=True,n_ctx=512,verbose=False)) as llm:
        for fmt in spec.FORMS:
            subset = [v for (t,s,f),v in groups.items() if f==fmt]
            for case in subset:
                counts.update(count_history(llm,[(r['prompt'],r) for r in case.values()]))
                for r in case.values():
                    if r['ok']:
                        assert r['final_read_estimate']==len(llm.tokenize(
                            r['final_text'].encode(),add_bos=False,special=False))
            by_form[fmt] = {}
            for phase in PHASES:
                stats = Counter()
                for case in subset:
                    seq = path_for(case,phase)
                    stats.update(count_history(llm,[(r['prompt'],r) for r in seq]))
                by_form[fmt][phase] = dict(stats)
    raw = total([r for case in groups.values() for r in case.values()])
    assert counts['verified_prompts']==raw['attempts']
    assert counts['first_input']+counts['retry_rest']+counts['repeated_prefix']==raw['input']
    return dict(model=name, engine=__version__, gguf_sha256=cycle.MODELS[name][3],
                actual=counts, forms=by_form)


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--src',type=Path,default=spec.STORE)
    p.add_argument('--out',type=Path,default=spec.STAGE/'metrics')
    p.add_argument('--model',choices=cycle.MODELS)
    p.add_argument('--tokenizer',action='store_true')
    opts = p.parse_args()
    for name in ([opts.model] if opts.model else cycle.MODELS):
        data = cases(name,opts.src)
        if opts.tokenizer:
            save(opts.out/(name+'.tokens.json'),tokens(name,data))
        else:
            results = report(name,data)
            save(opts.out/(name+'.summary.json'),results)
            for fmt, v in results['forms'].items():
                print(name,fmt,[(phase,v[phase]['passed'],v[phase]['tokens']) for phase in PHASES])
