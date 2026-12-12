"""Audit the registered order of complete cycle logs. Pure report, no generation or map writes."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from hashlib import file_digest
from itertools import combinations
import json
from pathlib import Path
from statistics import median

import cycle
from compare import contrast, count_history, save

PHASES = ('select', 'design', 'edit')
WORK = cycle.STAGE / 'metrics'


def passed(stage):
    return bool(stage and stage[-1]['ok'])


def get_cases(name, path):
    rows = cycle.lines(path)
    keys = {r['key'] for r in rows}
    assert len(keys) == len(rows) and rows
    it = iter(rows)

    def stage(t, seed, fmt, phase):
        output = []
        for attempt in (1, 2):
            entry = next(it)
            key = f'{t}-{seed}-{fmt}-{phase}-{attempt}'
            assert entry['key'] == key
            assert [entry[k] for k in ('model', 'task', 'seed', 'interface', 'phase', 'attempt')] == [
                name, t, seed, fmt, phase, attempt]
            assert entry['prompt_tokens'] + entry['completion_tokens'] == entry['total_tokens']
            assert entry['ok'] == ('evidence' in entry) == ('error' not in entry)
            assert ('final_read_estimate' in entry) == (phase == 'edit' and entry['ok'])
            output.append(entry)
            if entry['ok']:
                break
        return output

    cases = []
    for t, seed, forms in cycle.schedule():
        common = stage(t, seed, 'all', 'select')
        for fmt in forms:
            design = stage(t, seed, fmt, 'design')
            edit = stage(t, seed, fmt, 'edit') if passed(design) else []
            cases.append(dict(task=t, seed=seed, interface=fmt, select=common, design=design, edit=edit))
    assert next(it, None) is None and len(cases) == 20
    return rows, cases


def totals(rows):
    events = [e for r in rows for e in r['cli']]
    result = dict(
        attempts=len(rows), input=sum(r['prompt_tokens'] for r in rows),
        output=sum(r['completion_tokens'] for r in rows), tokens=sum(r['total_tokens'] for r in rows),
        retry_input=sum(r['prompt_tokens'] for r in rows if r['attempt'] == 2),
        retry_tokens=sum(r['total_tokens'] for r in rows if r['attempt'] == 2),
        exact_text_repeats=sum(r['attempt'] == 2 and rows[i-1]['text'] == r['text']
                               for i, r in enumerate(rows)),
        truncated=sum(r['finish'] == 'length' for r in rows),
        seconds=round(sum(r['seconds'] for r in rows), 5),
        validation_sec=round(sum(r['validation_sec'] for r in rows), 5),
        cli_calls=len(events), cli_output_bytes=sum(e['bytes'] for e in events),
        cli_sec=round(sum(e['seconds'] for e in events), 5),
        final_read_estimate=sum(r.get('final_read_estimate', 0) for r in rows),
    )
    assert result['input'] + result['output'] == result['tokens']
    return result


def stage_outcomes(stages):
    reached = [x for x in stages if x]
    ok = sum(map(passed, reached))
    first = sum(x[0]['ok'] for x in reached)
    return dict(reached=len(reached), first=first, passed=ok, rescued=ok-first,
                last_errors=Counter(x[-1]['error'] for x in reached if not passed(x)),
                **totals([r for x in reached for r in x]))


def all_rows(c):
    return [r for phase in PHASES for r in c[phase]]


def successful(c):
    return all(passed(c[p]) for p in PHASES)


def paired_input(c):
    # An unsuccessful asset choice cannot become a complete success via the supplied fallback.
    return dict(attempts=[dict(total_tokens=sum(r['total_tokens'] for r in all_rows(c)), ok=successful(c))])


def form_report(cases):
    budget = totals([r for c in cases for r in all_rows(c)])
    per_case = []
    plans = set()
    distinct_pairs = set()
    edited = set()
    for c in cases:
        phases = {p: passed(c[p]) for p in PHASES}
        record = dict(task=c['task'], seed=c['seed'], **phases, full=successful(c),
                      **totals(all_rows(c)))
        if phases['design']:
            evidence = c['design'][-1]['evidence']
            # Ignore serialization order and arbitrary receipt IDs. Compare role and actual XYZ.
            a, b = [cycle.compact(evidence[k]['placements']) for k in 'AB']
            assert a != b
            plans.update((a, b))
            distinct_pairs.add((a, b))
            record['plans'] = {k: cycle.digest(evidence[k]['placements']) for k in 'AB'}
        if phases['edit']:
            evidence = c['edit'][-1]['evidence']
            assert evidence['unchanged_pairs'] and len(evidence['untouched']) == 2
            edited.add(cycle.compact(evidence['edited']['placements']))
            record['after'] = cycle.digest(evidence['edited']['placements'])
        per_case.append(record)
    ok = sum(successful(c) for c in cases)
    ok_edit = sum(passed(c['edit']) for c in cases)
    times = [r['seconds'] for r in per_case]
    return dict(
        **budget, n=len(cases), first_all=sum(all(c[p] and c[p][0]['ok'] for p in PHASES)
                                                for c in cases),
        passed=ok, passed_given_supplied_roles=ok_edit,
        edit_reached=sum(bool(c['edit']) for c in cases),
        failed_tokens=sum(r['tokens'] for r in per_case if not r['full']),
        per_success=round(budget['tokens']/ok, 3) if ok else None,
        seconds_min_median_max=[min(times), round(median(times), 5), max(times)],
        distinct_plans=len(plans), distinct_ordered_pairs=len(distinct_pairs),
        distinct_edited=len(edited),
        stages={p: stage_outcomes([c[p] for c in cases]) for p in PHASES},
        cases=per_case,
    )


def summarize(name, src):
    rows, cases = get_cases(name, src / (name + '.jsonl'))
    groups = {f: [c for c in cases if c['interface'] == f] for f in cycle.FORMS}
    matched = {f: {(c['task'], c['seed']): paired_input(c) for c in group}
               for f, group in groups.items()}
    actual = totals(rows)
    common = totals([r for r in rows if r['phase'] == 'select'])
    reports = {k: form_report(group) for k, group in groups.items()}
    for field in ('attempts', 'input', 'output', 'tokens', 'cli_calls', 'retry_tokens'):
        assert sum(x[field] for x in reports.values()) == (
            actual[field] + (len(groups)-1)*common[field])
    return dict(
        model=name, actual=actual, shared_selection=common, forms=reports,
        # All 5 alternatives receive the full cost of the shared selection for standalone comparison.
        comparisons={a+'-'+b: contrast(matched[a], matched[b]) for a,b in combinations(groups, 2)},
        all_common=sorted(set.intersection(*(
            {(c['task'], c['seed']) for c in group if successful(c)} for group in groups.values()))),
    )


def vocab(name, src):
    from llama_cpp import Llama, __version__
    path = cycle.ROOT / 'work/models' / (name + '.gguf')
    with path.open('rb') as f:
        assert file_digest(f, 'sha256').hexdigest() == cycle.MODELS[name][3]
    rows, cases = get_cases(name, src / (name + '.jsonl'))
    seen = set()
    counts = Counter()
    with closing(Llama(model_path=str(path), vocab_only=True, n_ctx=512, verbose=False)) as llm:
        for c in cases:
            for phase in PHASES:
                stage = c[phase]
                if not stage or stage[0]['key'] in seen:
                    continue
                seen.add(stage[0]['key'])
                counts.update(count_history(llm, [(r['prompt'], r) for r in stage]))
                for r in stage:
                    if 'final_text' in r:
                        assert len(llm.tokenize(r['final_text'].encode(), add_bos=False,
                                                special=False)) == r['final_read_estimate']
    assert counts['verified_prompts'] == len(rows)
    assert sum(counts[k] for k in ('first_input','repeated_prefix','retry_rest')) == totals(rows)['input']
    return dict(model=name, engine=__version__, gguf_sha256=cycle.MODELS[name][3], **counts)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--src', type=Path, default=cycle.STORE)
    p.add_argument('--out', type=Path, default=WORK)
    p.add_argument('--model', choices=cycle.MODELS)
    p.add_argument('--tokenizer', action='store_true')
    opts = p.parse_args()
    for model in ([opts.model] if opts.model else cycle.MODELS):
        if opts.tokenizer:
            save(opts.out / (model + '.tokens.json'), vocab(model, opts.src))
        else:
            result = summarize(model, opts.src)
            save(opts.out / (model + '.summary.json'), result)
            for form, v in result['forms'].items():
                print(model, form, v['passed'], v['tokens'], v['per_success'], v['distinct_plans'])
