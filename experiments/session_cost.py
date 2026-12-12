"""Counterfactual cost of all ways to split the frozen sequence into consecutive sessions."""
from collections import Counter
from itertools import combinations
import json
from math import comb
from pathlib import Path
from statistics import median

from sensitivity import context

HERE = Path(__file__).resolve().parent
RESULTS = HERE/'results'
OUT = HERE.parent/'work/session-cost.json'
FIXED = ('B','installed_B','P','D','Q','H')
POLICIES = ('P_if_short','free_choice_PH')


def prep(methods):
    """Charge an authored helper on its original first use only, even after a context reset."""
    groups = {}
    for fmt in FIXED:
        seen = set()
        entries = methods['B' if fmt=='installed_B' else fmt]
        traces = []
        for row in entries['tasks']:
            parts = {} if fmt=='installed_B' else {k:v for k,v in row['parts'].items() if k not in seen}
            seen.update(parts)
            traces.append(dict(row,parts=parts))
        groups[fmt] = traces
    return groups


def ranges(values):
    return [min(values),median(values),max(values)]


def analyze(source):
    groups = prep(source['methods'])
    tasks = [r['task'] for r in groups['B']]
    n = len(tasks)
    assert n==17 and all([row['task'] for row in group]==tasks for group in groups.values())
    intervals = {}
    for i,j in combinations(range(n+1),2):
        costs = {fmt:context(rows[i:j],set()) for fmt,rows in groups.items()}
        intervals[i,j] = {}
        for mode in ('once','with_replay'):
            v = {fmt:bill[mode] for fmt,bill in costs.items()}
            # Both compared on the original P and H cards. Assume no switching overhead.
            v['P_if_short'] = v['P'] if j-i<=2 else v['H']
            v['free_choice_PH'] = min(v['P'],v['H'])
            intervals[i,j][mode] = v
    outputs = {}
    for mode in ('once','with_replay'):
        per_count = {}
        examples = {}
        for size in range(1,n+1):
            prices = {key:[] for key in (*FIXED,*POLICIES)}
            winners = Counter()
            winners_ph = Counter()
            for cuts in combinations(range(1,n),size-1):
                segments = [intervals[a,b][mode] for a,b in zip((0,)+cuts,cuts+(n,),strict=True)]
                budget = {key:sum(s[key] for s in segments) for key in prices}
                for key,x in budget.items():
                    prices[key].append(x)
                lowest = min(budget[f] for f in FIXED)
                winners['='.join(f for f in FIXED if budget[f]==lowest)] += 1
                d = budget['P']-budget['H']
                winners_ph['P' if d<0 else 'H' if d>0 else 'tie'] += 1
                if cuts in ((),(tasks.index('10'),),tuple(range(1,n))):
                    label = {1:'one',2:'reset_at_10',n:'every'}[size]
                    examples[label] = budget
                    for fmt in FIXED:
                        if fmt!='installed_B':
                            assert budget[fmt]==source['methods'][fmt]['sessions'][label][mode]
            count = comb(n-1,size-1)
            assert sum(winners.values())==sum(winners_ph.values())==count
            better = list(map(min,prices['P'],prices['H']))
            gap = [base-mix for base,mix in zip(better,prices['free_choice_PH'],strict=True)]
            assert min(gap)>=0
            rule = [base-mix for base,mix in zip(better,prices['P_if_short'],strict=True)]
            per_count[size] = dict(partitions=count,winners=winners,winners_PH=winners_ph,
                min_median_max={k:ranges(v) for k,v in prices.items()},
                gain_of_free_choice_vs_better_PH=ranges(gap),
                gain_of_short_rule_vs_better_PH=ranges(rule),
                short_rule_strictly_cheaper=sum(x>0 for x in rule))
        assert sum(r['partitions'] for r in per_count.values())==2**(n-1)
        outputs[mode]=dict(by_sessions=per_count,examples=examples)
    return dict(tasks=tasks, **outputs)


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled')
    data = json.loads((RESULTS/'sensitivity/summary.json').read_text())
    report = {k:analyze(data[k]) for k in ('o200k_base','cl100k_base')}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(report,indent=2)+'\n')
    for key,analysis in report.items():
        for mode in ('once','with_replay'):
            print(key,mode,analysis[mode]['examples'])
