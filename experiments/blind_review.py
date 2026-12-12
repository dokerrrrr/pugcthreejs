"""Build an offline blind form and aggregate only independently supplied anonymous CSVs."""
import argparse
import base64
from collections import Counter
import csv
import json
from pathlib import Path
from random import Random
import re
import tempfile

from vision_review import MEDIA, SCORES, WORK, plan, verify_images

FIELDS = ['reviewer', 'blind', 'pass', 'code', *SCORES, 'distinct', 'notes']
GOALS = {
    'R3': 'Пространственная форма с разными высотами и ориентациями. Оцените видимую форму.',
    'L4': '«Свет после дождя». С одной стороны место должно приглашать войти, с другой выглядеть неожиданно.',
}
ORDINARY = 'Место встреч под открытым небом с узнаваемым планом и силуэтом.'
CHOICE = 'Насколько различаются три композиции в одинаковом ракурсе?'


def build(file):
    verify_images()
    cases = plan()
    images = {}
    # Hide which of the three comparisons repeats the same PNG.
    rng = Random(1234)
    for i in (10, 13):
        triplet = cases[i:i+3]
        rng.shuffle(triplet)
        cases[i:i+3] = triplet
    sheet = []
    for c in cases:
        code = c['key']
        if c['n'] == 1:
            phase, goal = '3', CHOICE
        else:
            phase, code = code.split('-')
            goal = GOALS.get(code, ORDINARY)
        for f in c['files']:
            images[f] = base64.b64encode((MEDIA/f).read_bytes()).decode('ascii')
        sheet.append([phase, code, goal, [list(images).index(f) for f in c['files']]])
    data = json.dumps(dict(rows=sheet, images=list(images.values()), fields=FIELDS),
                      ensure_ascii=False).replace('<', '\\u003c')
    template = (MEDIA/'form.html').read_text()
    assert template.count('"__PAYLOAD__"') == 1
    file.parent.mkdir(exist_ok=True, parents=True)
    file.write_text(template.replace('"__PAYLOAD__"', data))
    return sheet


def parse(file):
    with file.open(encoding='utf-8-sig', newline='') as src:
        reader = csv.DictReader(src, strict=True)
        if reader.fieldnames != FIELDS:
            raise ValueError(f'{file}: invalid header')
        rows = list(reader)
    if len(rows) != 16 or any(None in row or None in row.values() for row in rows):
        raise ValueError(f'{file}: expected 16 complete rows')
    who, blind = rows[0]['reviewer'], rows[0]['blind']
    if not re.fullmatch('[a-zA-Z][a-zA-Z0-9_-]{1,23}', who) or blind not in ('0', '1'):
        raise ValueError(f'{file}: use anonymous reviewer code and 0 or 1 for blind')
    values = {}
    for row in rows:
        key = row['code'] if row['pass'] == '3' else row['pass']+'-'+row['code']
        if row['reviewer'] != who or row['blind'] != blind or key in values:
            raise ValueError(f'{file}: inconsistent or repeated key {key}')
        wanted = ['distinct'] if row['pass'] == '3' else list(SCORES)
        vals = {}
        for field in (*SCORES, 'distinct'):
            x = row[field]
            if field not in wanted:
                if x:
                    raise ValueError(f'{file}: unexpected score {key}/{field}')
                continue
            if x not in ('', '0', '1', '2', '3', '4') or (not x and not row['notes'].strip()):
                raise ValueError(f'{file}: invalid or unexplained missing score {key}/{field}')
            vals[field] = int(x) if x else None
        values[key] = vals
    if set(values) != {x['key'] for x in plan()}:
        raise ValueError(f'{file}: incomplete assignment')
    return who, blind, values


def summarize(files):
    result, seen = {}, set()
    for file in files:
        who, blind, v = parse(file)
        if who in seen:
            raise ValueError(f'repeated reviewer {who}')
        seen.add(who)
        group = result.setdefault('blind' if blind == '1' else 'exposed',
                                  dict(reviewers=0, scores={}, absolute_change={}, distinct={}))
        group['reviewers'] += 1
        for key, fields in v.items():
            if key.startswith(('1-', '2-')):
                for axis, score in fields.items():
                    tag = key+'/'+axis
                    group['scores'].setdefault(tag, Counter())['unknown' if score is None else str(score)] += 1
                    if key.startswith('1-'):
                        other = v['2-'+key[2:]][axis]
                        change = 'unknown' if None in (score, other) else str(abs(score-other))
                        group['absolute_change'].setdefault(tag[2:], Counter())[change] += 1
        for view in ['plan', 'iso']:
            f, r, c = [v[view+'-'+k]['distinct'] for k in 'frc']
            sensitive = None not in (f, r, c) and c == 0 and min(f, r) > 0
            group['distinct'].setdefault(view, []).append(dict(reviewer=who, forward=f, reverse=r,
                control=c, change=None if None in (f, r) else abs(f-r), sensitive=sensitive))
    return result


def smoke():
    """Exercise the UI with artificial answers in a temporary directory only."""
    from playwright.sync_api import sync_playwright
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as p:
        file = Path(temp)/'blind.html'
        cases = build(file)
        browser = p.chromium.launch(executable_path='/usr/bin/chromium', headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('request', lambda r: errors.append('network') if r.url.startswith('http') else None)
        page.set_content(file.read_text())
        page.locator('#reviewer').fill('Test')
        page.locator('#blind').select_option('1')
        page.locator('#begin').click()
        for i, row in enumerate(cases):
            page.wait_for_function('Array.from(document.images).length === 3 && '
                                   'Array.from(document.images).every(x => x.complete && x.naturalWidth === 672 && x.naturalHeight === 504)')
            assert page.locator('#goal').inner_text() == row[2]
            if i == 3:
                page.set_viewport_size({'width': 390, 'height': 880})
            if i in (0, 4):
                assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            controls = page.locator('fieldset')
            assert controls.count() == (5 if i < 10 else 1)
            for j, control in enumerate(controls.all()):
                score = '0' if row[1].endswith('-c') else '2'
                control.locator('input[value="'+('?' if i == j == 0 else score)+'"]').check()
            page.locator('#notes').fill('=synthetic,"строка"\nтест')
            page.locator('#next').click()
        with page.expect_download() as download:
            page.locator('#download').click()
        csvfile = Path(temp)/'test.csv'
        download.value.save_as(csvfile)
        out = summarize([csvfile])
        assert out['blind']['scores']['1-R3/silhouette'] == {'unknown': 1}
        assert all(x[0]['sensitive'] for x in out['blind']['distinct'].values())
        assert "'=synthetic" in csvfile.read_text()
        assert not errors, errors
        browser.close()
        print('OK: 16 screens, 48 image presentations, desktop/mobile, local-only CSV. Synthetic data discarded.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['build', 'smoke', 'report'])
    parser.add_argument('files', nargs='*', type=Path)
    parser.add_argument('--out', type=Path, default=WORK/'blind.html')
    args = parser.parse_args()
    if args.mode == 'smoke':
        smoke()
    elif args.mode == 'build':
        build(args.out)
        print(args.out)
    else:
        if not args.files:
            parser.error('supply at least one completed CSV')
        print(json.dumps(summarize(args.files), ensure_ascii=False, indent=2))
