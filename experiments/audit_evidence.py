"""Cross-check saved evidence, not a new benchmark. Run from the research checkout."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
from itertools import product
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit

from hold_rule import params

LAB = Path(__file__).resolve().parent
ROOT = LAB.parent
DOC = ROOT / 'docs/research'
DATA = LAB / 'results'
BASE = 'feb73a573a252ffefa1b386964ec3141d5f21356'
FREEZE = 'cf7ed4e605bb6749d43d527227afbe822d6a35ac'
BRANCH = 'research/ai-native-v2'


def read(file):
    return json.loads(file.read_text())


def sha(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def lines(path):
    data = path.read_bytes()
    assert data.endswith(b'\n'), path
    return list(map(json.loads, data.splitlines()))


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT).decode().strip()


def repository(baseline, remote):
    assert git('rev-parse', BASE + '^{tree}') == baseline['tree']
    paths = git('diff', '--name-only', BASE, 'HEAD').splitlines()
    assert all(s.startswith(('experiments/','docs/research/','docs/architecture/')) for s in paths)
    assert not git('diff','--name-only',FREEZE,'HEAD','--','experiments/fronts.py',
                   'experiments/hybrid.py','experiments/hold_rule.py')
    if remote:
        lines = git('ls-remote','--heads','origin').splitlines()
        refs = {s.split()[1]: s.split()[0] for s in lines}
        for name, expected in baseline['refs'].items():
            assert refs[name] == expected, (name,refs[name])
        assert refs['refs/heads/'+BRANCH] == git('rev-parse','HEAD')
    print('Verified baseline tree, frozen interfaces and scope of',len(paths),'paths')


def issues(path, baseline):
    """JSONL of normalized GitHub search_issues results. No authentication required here."""
    records = lines(path)
    current = {r['issue_number']: r for r in records}
    assert len(current) == len(records)
    for expected in baseline['issues']:
        actual = current.pop(expected['issue_number'])
        actual['body_sha256'] = hashlib.sha256(actual['body'].encode()).hexdigest()
        for k,v in expected.items():
            assert actual[k] == v, (expected['issue_number'], k)
    new = [r for r in current.values() if r['title'].startswith('[AI V2]')]
    assert len({r['title'] for r in new})==len(new)
    assert all(r['body'] for r in new)
    print('Unchanged historical issues:',len(baseline['issues']),'new [AI V2]:',len(new))


def links():
    files = [f for directory in (DOC, ROOT/'docs/architecture', LAB)
             for f in directory.rglob('*.md')]
    count = 0
    for file in files:
        for item in re.findall(r'\]\(([^)]+)\)', file.read_text()):
            url = urlsplit(item)
            if not url.scheme and url.path:
                target = (file.parent/unquote(url.path)).resolve()
                assert target.is_relative_to(ROOT) and target.exists(), (file,item)
                count += 1
    print('Verified',count,'relative paths in',len(files),'Markdown files')


def historical():
    assert params(FREEZE) == read(LAB/'hold/params.json')
    events = lines(DATA/'matched/events.jsonl')
    tasks = set(read(LAB/'briefs.json')) | set(read(LAB/'hold/briefs.json'))
    expected = set(product(range(3),'BPDQH',tasks))
    assert len(events) == len(expected) == 255
    geometry, files = {}, {}
    calls = Counter()
    for e in events:
        rep,fmt,t = e['rep'],e['fmt'],e['task']
        expected.remove((rep,fmt,t))
        assert e['ok'] and e['code'] == 0
        calls[rep,fmt] += len(e['events'])
        for name,d in e['evidence'].items():
            key = (t,name)
            values = (d['geometry'], d['n'], d['weight'])
            assert values == geometry.setdefault(key,values)
            label = f'{fmt}-{t}_{name}'
            assert d['sha']==files.setdefault(label,d['sha'])
    assert not expected and len(files) == 100 and len(geometry) == 20
    assert set(calls.values()) == {83}
    assert sum(k[1] for k in geometry.values()) == 3163
    files['tide'] = sha(LAB/'media/tide/map.pugc')
    cross = read(DATA/'probes/cross.json')
    assert {r['key']:r['sha'] for r in cross['files']} == files
    assert cross['passed'] == len(files) == 101
    assert cross['distinct_sha'] == len(set(files.values())) == 47
    assert cross['records'] == sum(r['records'] for r in cross['files']) == 16155
    assert read(LAB/'media/tide/map.pugc.json')['pugc_sha256'] == files['tide']
    for row in lines(DATA/'direct/events.jsonl'):
        assert row['evidence']['geometry'] == geometry[row['task'],'map'][0]
    assert len(lines(DATA/'direct/events.jsonl')) == 18
    identity = read(DATA/'probes/identity.json')
    assert identity['matched_frozen'] and identity['matched_id_order'] and identity['checked_records'] == 2055
    oval = lines(DATA/'oval/events.jsonl')
    assert len(oval) == 36 and sum(r['passed'] for r in oval)==18
    for row in oval:
        assert row['passed'] == (row['radius'] == 1360)
        pairs = row['evidence']['B']['conflicts']
        assert len(pairs) == (0 if row['passed'] else 2)
        assert all('crossing' in x for x in pairs)
    print('Frozen trials: 255, stable streams: 100, cross-decoder records: 16155')


def secondary():
    probes = read(DATA/'resources/probes.json')
    assert len(probes)==len({r['id'] for r in probes})==698
    assert sum(p['triangles'] for p in probes)==57187541
    assert sum(abs(p['zmin_cm'])>1 for p in probes)==519
    assert sum(p['max_sample_error_cm']>1 for p in probes)==330
    records = lines(DATA/'resources/queries.jsonl')
    assert len(records)==len({(r['mode'],r['tol'],r['target']) for r in records})==2792
    for row in read(DATA/'resources/recall.json')['groups']:
        cases=[r for r in records if r['mode']==row['mode'] and r['tol']==row['tolerance_m']]
        assert len(cases)==698
        assert sum(not r['top'] for r in cases)==row['no_candidates']
        assert sum(r['target'] in r['top'] for r in cases)==row['same_at_5']
        assert sum(any(r['valid']) for r in cases)==row['fits_at_5']
        assert sum(len(r['top'])-len(r['valid']) for r in cases)==row['bad_returned']
    bench = lines(DATA/'spatial/events.jsonl')
    assert len(bench)==len({(r['rep'],r['kind']) for r in bench})==35
    assert {r['ids_sha256'] for r in bench}=={read(DATA/'spatial/summary.json')['ids_sha256']}
    controls = lines(DATA/'cycle/controls.jsonl')
    assert len(controls)==len({(r['task'],r['fmt'],r['label']) for r in controls})==100
    assert sum(r['ok'] for r in controls)==30
    assert all(r['ok']==(r['label'] in ('resource','plans','edit')) for r in controls)
    print('Checked resources, 2792 queries, 35 index tests and 100 cycle controls')


def images():
    from vision_review import verify_images
    from pugc_toolkit.pick_index import pick
    verified = verify_images()
    for row in read(LAB/'media/review/frames.json'):
        path = LAB/'media/review'/(row['label']+'-'+row['view']+'.png')
        sample = row['nearest_hit']
        reply = pick(path.with_suffix('.pick'),path,*sample['pixel'])['data']
        assert reply == sample and reply['source_ref']['pugc_sha256']==row['pugc_sha256']
    print('Verified',len(verified),'PNGs, matched indices, cameras and recorded pixel hits')


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled')
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--git',action='store_true',help='Requires both historical commits locally')
    p.add_argument('--remote',action='store_true',help='Also compare the two old branches and published HEAD')
    p.add_argument('--issues',type=Path,help='Normalized JSONL from GitHub connector')
    p.add_argument('--assets',action='store_true',help='Also hash the three LFS assets')
    opts=p.parse_args()
    snapshot=read(DOC/'baseline.json')
    if opts.git or opts.remote:
        repository(snapshot, opts.remote)
    if opts.assets:
        for rel,oid in snapshot['lfs'].items():
            assert sha(ROOT/rel)==oid,rel
        print('Matched all three LFS objects')
    if opts.issues:
        issues(opts.issues,snapshot)
    links()
    historical()
    secondary()
    images()
