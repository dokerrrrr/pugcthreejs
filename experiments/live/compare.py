"""Read-only paired analysis of the archived short trials. Never generate a completion."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
from itertools import combinations, product
import json
from pathlib import Path
from random import Random
from statistics import median

import paired
import run
import spec
from report import aggregate

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / 'experiments' / 'results'
WORK = ROOT / 'work' / 'comparisons'
SERIES = {'live': (spec, 20261212), 'paired': (paired, 122612)}


def load_trials(src, series, model):
    description, order = SERIES[series]
    path = src / series / (model + '.jsonl')
    data = path.read_bytes()
    assert data.endswith(b'\n'), path
    if series == 'live' and model == 'qwen4':
        original = path.with_suffix('.partial.jsonl').read_bytes()
        assert len(original.splitlines()) == 7 and data.startswith(original)
    records = [json.loads(line) for line in data.splitlines()]
    plan = list(product(range(len(description.TASKS)), description.CARDS, description.SEEDS))
    Random(order).shuffle(plan)
    for row, expected in zip(records, plan, strict=True):
        assert (row['task'], row['interface'], row['seed']) == expected
        assert row['model'] == model
        assert len(row['attempts']) == (1 if row['attempts'][0]['ok'] else 2)
        for a in row['attempts']:
            assert a['prompt_tokens'] + a['completion_tokens'] == a['total_tokens']
            assert (a['finish'] == 'length') == (a['completion_tokens'] == spec.SETTINGS['max_tokens'])
            assert ('sha' in a) == a['ok'] == ('error' not in a)
    return records


def cost(row):
    return sum(a['total_tokens'] for a in row['attempts'])


def success(row):
    return row['attempts'][-1]['ok']


def outcome(rows):
    rows = list(rows)
    ok = sum(success(r) for r in rows)
    tokens = sum(cost(r) for r in rows)
    return dict(n=len(rows), passed=ok, tokens=tokens,
                per_success=round(tokens / ok, 3) if ok else None)


def per_form(rows):
    by_task = {}
    for t in sorted({r['task'] for r in rows}):
        subset = [r for r in rows if r['task'] == t]
        by_task[t] = outcome(subset) | {
            'first': sum(r['attempts'][0]['ok'] for r in subset),
            'attempts': sum(len(r['attempts']) for r in subset),
            'distinct_first_answers': len({r['attempts'][0]['text'] for r in subset}),
        }
    repeated = [r['attempts'] for r in rows if len(r['attempts']) == 2]
    seconds = [sum(a['seconds'] for a in r['attempts']) for r in rows]
    stats = dict(
        by_task=by_task,
        distinct_tasks_solved=sum(v['passed'] > 0 for v in by_task.values()),
        retry_same_text=sum(a['text'] == b['text'] for a, b in repeated),
        retry_same_error=sum(a['error'] == b.get('error') for a, b in repeated),
        retry_tokens=sum(b['total_tokens'] for _, b in repeated),
        failed_episode_tokens=sum(cost(r) for r in rows if not success(r)),
        range_seconds=[round(min(seconds), 3), round(max(seconds), 3)],
        last_errors=Counter(r['attempts'][-1]['error'] for r in rows if not success(r)),
    )
    return stats


def contrast(left, right):
    assert left.keys() == right.keys()
    hits = {k for k in left if success(left[k])}
    other = {k for k in right if success(right[k])}
    paired_hits = sorted(hits & other)
    l_cost = [cost(left[k]) for k in paired_hits]
    r_cost = [cost(right[k]) for k in paired_hits]
    diffs = [a - b for a, b in zip(l_cost, r_cost, strict=True)]
    leave_out = {}
    for t in sorted({k[0] for k in left}):
        l = outcome(v for k, v in left.items() if k[0] != t)
        r = outcome(v for k, v in right.items() if k[0] != t)
        leave_out[t] = dict(left=l, right=r, delta_passed=l['passed'] - r['passed'])
    return dict(
        both=paired_hits, left_only=sorted(hits - other), right_only=sorted(other - hits),
        neither=len(left) - len(hits | other),
        common_tokens=[sum(l_cost), sum(r_cost)] if paired_hits else None,
        common_median_delta=median(diffs) if diffs else None,
        common_saving_right_pct=round(100 * (1 - sum(r_cost) / sum(l_cost)), 3) if l_cost else None,
        omit_task=leave_out,
    )


def analyze(src, series, model):
    records = load_trials(src, series, model)
    summary = json.loads((src / series / 'summary.json').read_text())[model]
    groups = {k: {(r['task'], r['seed']): r for r in records if r['interface'] == k}
              for k in SERIES[series][0].CARDS}
    for k, group in groups.items():
        assert aggregate(list(group.values())) == summary[k]
    all_hits = sorted(set.intersection(*({k for k, row in g.items() if success(row)}
                                         for g in groups.values())))
    return dict(
        rows=len(records), attempts=sum(len(r['attempts']) for r in records),
        all_common=all_hits,
        forms={k: per_form(list(group.values())) for k, group in groups.items()},
        pairs={a + '-' + b: contrast(groups[a], groups[b]) for a, b in combinations(groups, 2)},
    )


def prompts(series, row):
    description = SERIES[series][0]
    system, retry = ((spec.SYSTEM, run.REPLY) if series == 'live' else (paired.RULES, paired.RETRY))
    turns = [('system', system + description.CARDS[row['interface']]),
             ('user', description.TASKS[row['task']])]
    for attempt in row['attempts']:
        yield run.chat(turns), attempt
        if not attempt['ok']:
            turns.extend([('assistant', attempt['text']), ('user', retry.format(attempt['error']))])


def count_history(llm, pairs):
    """Audit prompt tokens. Generation tokens are measured by the engine, not re-encoded."""
    counts = Counter()
    first = None
    for text, a in pairs:
        tokens = llm.tokenize(text.encode(), add_bos=False, special=True)
        assert len(tokens) == a['prompt_tokens'], (len(tokens), a['prompt_tokens'])
        counts['verified_prompts'] += 1
        if first is None:
            first = tokens
            counts['first_input'] += len(first)
        else:
            # Byte-level concatenation can merge tokens at the boundary. Compare IDs.
            shared = next((j for j, (x, y) in enumerate(zip(first, tokens)) if x != y),
                          min(len(first), len(tokens)))
            counts['repeated_prefix'] += shared
            counts['retry_rest'] += len(tokens) - shared
    return counts


def token_audit(src, model):
    from llama_cpp import Llama, __version__
    file = ROOT / 'work' / 'models' / (model + '.gguf')
    from hashlib import file_digest
    with file.open('rb') as f:
        assert file_digest(f, 'sha256').hexdigest() == spec.MODELS[model][3]
    results = dict(model=model, gguf_sha256=spec.MODELS[model][3], engine=__version__)
    with closing(Llama(model_path=str(file), vocab_only=True, n_ctx=512, verbose=False)) as llm:
        for series in SERIES:
            records = load_trials(src, series, model)
            counts = {k: Counter() for k in SERIES[series][0].CARDS}
            digest = sha256()
            for r in records:
                pairs = list(prompts(series, r))
                for p, _ in pairs:
                    digest.update((p + '\0').encode())
                counts[r['interface']].update(count_history(llm, pairs))
            for k, c in counts.items():
                actual = aggregate([r for r in records if r['interface'] == k])
                assert c['first_input'] + c['repeated_prefix'] + c['retry_rest'] == actual['input']
                assert c['repeated_prefix'] + c['retry_rest'] == actual['retry_input']
            results[series] = dict(forms=counts, prompts_nul_delimited_sha256=digest.hexdigest())
    return results


def save(file, value):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    print(file.name, sha256(file.read_bytes()).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--src', type=Path, default=RESULTS)
    parser.add_argument('--out', type=Path, default=WORK)
    parser.add_argument('--tokenizer', choices=spec.MODELS)
    args = parser.parse_args()
    if args.tokenizer:
        save(args.out / (args.tokenizer + '.tokens.json'), token_audit(args.src, args.tokenizer))
    else:
        for series in SERIES:
            save(args.out / (series + '.json'),
                 {m: analyze(args.src, series, m) for m in spec.MODELS})
