"""Inspect registered JSONL prefixes and report the next attempted key. No generation or map writes."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import choice
import compare
import cycle
import resume
from resume import require


def text_plan(rows, cells):
    """Read observed outcomes in protocol order. A failed design has no own edit."""
    index = 0
    groups = 0
    total = 16 if cells else 20

    class Missing(Exception):
        pass

    def stage(task, seed, fmt, phase):
        nonlocal index
        offsets = choice.PHASES if cells else dict(select=0, design=10000, edit=20000)
        for attempt in (1, 2):
            key = f'{task}-{seed}-{fmt}-{phase}-{attempt}'
            if index == len(rows):
                raise Missing(key)
            r = rows[index]
            require(r['key'] == key, f"Expected {key}, got {r['key']}")
            require(r['generation_seed'] == seed + offsets[phase] + 1000*(attempt-1), key)
            require(type(r['ok']) is bool and r['ok'] == ('evidence' in r) == ('error' not in r), key)
            require(('final_read_estimate' in r) == (phase in ('edit','reference') and r['ok']), key)
            index += 1
            if r['ok']:
                return True
        return False

    try:
        if cells:
            for t, seed, fmt in choice.schedule():
                if stage(t, seed, fmt, 'design'):
                    stage(t, seed, fmt, 'edit')
                stage(t, seed, fmt, 'reference')
                groups += 1
        else:
            for t, seed, forms in cycle.schedule():
                stage(t, seed, 'all', 'select')
                for fmt in forms:
                    if stage(t, seed, fmt, 'design'):
                        stage(t, seed, fmt, 'edit')
                    groups += 1
    except Missing as gap:
        return groups, total, str(gap)
    require(index == len(rows) and groups == total, 'Unexpected extra record')
    return groups, total, None


def inspect(name, saved, working):
    """Only the final live line may be in flight. Never use it until the newline is present."""
    path = Path(resume.FILES[name])
    a = resume.complete(saved, path, False)
    b = working[:working.rfind(b'\n') + 1]
    require(a.startswith(b) or b.startswith(a), f'Incompatible logs: {path}')
    data = max((a, b), key=len)
    resume.validate(name, data)
    rows = [json.loads(line) for line in data.splitlines()]
    if name.startswith('profile-'):
        import profile_spec
        done, request = profile_spec.prefix(name.removeprefix('profile-'), rows)
        total = len(profile_spec.schedule())
        following = request['key'] if request else None
    elif name in ('vision', 'smol'):
        from vision_review import plan, scores
        cases = plan()
        for r in rows:
            require(r['scores'] == scores(r['n'], r['text']), r['key'])
        done, total = len(rows), len(cases)
        following = None if done == total else cases[done]['key']
    else:
        done, total, following = text_plan(rows, name.startswith('choice-'))
    return dict(saved=a.count(b'\n'), work=b.count(b'\n'), pending_bytes=len(working)-len(b),
                attempts=len(rows), done=done, total=total, next_key=following,
                sha256=sha256(data).hexdigest() if data else None)


def history(file, current):
    """Check all committed versions, from first through HEAD, on the current line of descent."""
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=cycle.ROOT)
    path = str(file.relative_to(cycle.ROOT))
    require(git('rev-parse', '--is-shallow-repository').strip() == b'false', 'Full history required')
    revisions = git('log', '--first-parent', '--reverse', '--format=%H', '--', path).decode().splitlines()
    previous = b''
    for rev in revisions:
        data = git('show', f'{rev}:{path}')
        require(data.startswith(previous) and data.endswith(b'\n'), f'Broken prefix in {path} at {rev}')
        previous = data
    require(current.startswith(previous), f'Working copy diverged from HEAD: {path}')
    return len(revisions)


def report(check_history=False):
    results = resume.RESULTS
    status = {}
    for series in compare.SERIES:
        for model in cycle.MODELS:
            rows = compare.load_trials(results, series, model)
            path = results / series / (model + '.jsonl')
            key = f'{series}-{model}'
            status[key] = dict(starts=len(rows), attempts=sum(len(r['attempts']) for r in rows),
                               sha256=cycle.file_sha(path))
            if check_history:
                status[key]['versions'] = history(path, path.read_bytes())
    for name, rel in resume.FILES.items():
        path = results / rel
        saved = resume.read(path)
        status[name] = inspect(name, saved, resume.read(resume.WORK / rel))
        if check_history:
            status[name]['versions'] = history(path, saved)
    return status


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true')
    print(json.dumps(report(parser.parse_args().history), indent=2))
