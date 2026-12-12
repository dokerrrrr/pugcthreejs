"""Compare, restore or snapshot the registered cycle, choice, profile and vision trials. No inference or Git."""
from __future__ import annotations

import argparse
from hashlib import sha256
import re
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

HERE = Path(__file__).resolve().parent
RESULTS = HERE / 'results'
WORK = HERE.parent / 'work'
FILES = {
    'qwen4': 'cycle/qwen4.jsonl', 'coder15': 'cycle/coder15.jsonl',
    'vision': 'vision/responses.jsonl', 'smol': 'smol/responses.jsonl',
    'profile-qwen4': 'profile/qwen4.jsonl', 'profile-coder15': 'profile/coder15.jsonl',
    'choice-qwen4': 'choice/qwen4.jsonl', 'choice-coder15': 'choice/coder15.jsonl',
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    if not path.exists():
        return b''
    require(path.is_file() and not path.is_symlink(), str(path))
    return path.read_bytes()


def complete(data, path, live):
    if data and not data.endswith(b'\n'):
        if not live:
            raise ValueError(f'Unfinished last record: {path}')
        # During snapshot the writer may be appending. Never edit the source.
        data = data[:data.rfind(b'\n') + 1]
        print('Only complete lines included:', path.name)
    return data


def extend(path, old, new):
    require(new.startswith(old) and read(path) == old, f'Divergent or changed: {path}')
    if new == old:
        return
    path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(new)
    Path(f.name).replace(path)


def validate(name, data):
    rows = list(map(json.loads, data.splitlines()))
    keys = [r['key'] for r in rows]
    model = name.removeprefix('choice-').removeprefix('profile-')
    require(len(set(keys)) == len(rows) and all(r['model'] == model for r in rows),
            f'Duplicate key or wrong model: {name}')
    if name.startswith('profile-'):
        from live.profile_spec import prefix
        prefix(model, rows)
    elif name in ('vision', 'smol'):
        from vision_review import plan, verify_images
        images, cases = verify_images(), plan()
        require(len(rows) <= len(cases), 'Too many responses')
        for r, c in zip(rows, cases):
            require(all(r[k] == v for k, v in c.items()), r['key'])
            require(r['sha256'] == [images[file] for file in r['files']], r['key'])
            require(sum(kind == 'image' for kind, _ in r['chunks']) >= 3, r['key'])
    else:
        signature = ('331a8acc91b9831a0dc58100f35850b3b8352581c50b0cf0c43248235afdb9b5'
                     if name.startswith('choice-') else
                     'a78a413478aa910920dd65f4bffd97e6c315375cc6d51418004b904e1d3f2f91')
        for r in rows:
            key = '-'.join(str(r[k]) for k in ('task', 'seed', 'interface', 'phase', 'attempt'))
            require(key == r['key'] and r['signature'] == signature, key)
            require(r['total_tokens'] == r['prompt_tokens'] + r['completion_tokens'], key)
        # The original runner additionally checks order, every prompt and replayed CLI evidence.
    return len(rows)


def profile_pairs(data, source, dest, transfers):
    """A completed profile log is usable only with its matching map and receipt."""
    for line in data.splitlines():
        row = json.loads(line)
        if not row['ok']:
            continue
        e = row['evidence']
        require(re.fullmatch(r'(crest|valley)-[123]{5}', e['name']), 'Unknown profile name')
        for ext, expected in zip(('.pugc','.pugc.json'),e['pair'],strict=True):
            rel = Path('profile/maps')/(e['name']+ext)
            payload = read(source/rel)
            require(payload and sha256(payload).hexdigest()==expected, f'Invalid file: {rel}')
            if dest is not None:
                target = dest/rel
                old = read(target)
                require(not old or old == payload, f'File conflict: {rel}')
                if not old:
                    require(transfers.setdefault(target,payload)==payload, f'Divergent maps: {rel}')


def sync(mode, names, results=RESULTS, work=WORK):
    writes = []
    transfers = {}
    if any(n in names for n in ('qwen4', 'coder15')):
        target = work / 'cycle/input.json'
        published = read(results / 'cycle/input.json')
        require(published, 'Missing input')
        local = read(target)
        if local:
            a, b = map(json.loads, (local, published))
            for k in ('commands', 'kit_sha'):
                a.pop(k)
                b.pop(k)
            require(a == b, 'Cycle input mismatch')
        elif mode == 'restore':
            writes.append((target, local, published))
    for name in names:
        rel = FILES[name]
        src, dest = results / rel, work / rel
        a = complete(read(src), src, False)
        b = complete(read(dest), dest, mode == 'snapshot')
        require(a.startswith(b) or b.startswith(a), f'Incompatible logs: {rel}')
        counts = (validate(name, a), validate(name, b))
        if name.startswith('profile-'):
            profile_pairs(a, results, work if mode=='restore' else None, transfers)
            profile_pairs(b, work, results if mode=='snapshot' else None, transfers)
        print(f'{name} saved/work {counts[0]}/{counts[1]} attempts')
        if mode == 'restore' and len(a) > len(b):
            writes.append((dest, b, a))
        elif mode == 'snapshot' and len(b) > len(a):
            writes.append((src, a, b))
    for target, payload in transfers.items():
        extend(target,b'',payload)
    for item in writes:
        extend(*item)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['check', 'restore', 'snapshot'])
    p.add_argument('models', nargs='*')
    args = p.parse_args()
    require(len(args.models) == len(set(args.models)) and set(args.models) <= FILES.keys(),
            'Expected unique model names: ' + ', '.join(FILES))
    sync(args.action, args.models or list(FILES))
