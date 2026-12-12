"""Controlled two-session gallery. Trusted sources only. See GALLERY.md for the registered test."""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
from itertools import combinations
import json
from math import pi, sin
from pathlib import Path
import shlex
import shutil
from statistics import median
import subprocess
import sys
from time import perf_counter

import numpy as np
import tiktoken

from fixtures import ASSETS, KIT, SRC, WORK, Z, HEIGHT, clear, config, dump, file_sha, read
from fronts import setup, split
from oracle import bundle, delta, key, pos, rot, same, scale, tiled, verts

STAGE = WORK / 'gallery'
METHODS = 'BPDQH'
ORDER = {
    'A': (0, 0, 800, 0),
    'B': (1, 0, 800, 0),
    'refused': (1, 0, 800, 160),
    'fixed': (1, 0, 800, 90),
    'wide': (1, -1, 1000, 90),
}
CHECK = clear([37500, 50890, Z], [42500, 51110, Z+220])
TARGETS = {12088: (.53, .53, 3.11), 13001: (10, 10, .2), 16052: (2.46, 1.15, 1.06)}
ACTIONS = dict(B='python build.py', P='lab python scene.py', D='lab rows scene.rows',
               Q='lab sql scene.sql', H='lab scene.py')
BRIEF = (
    'Создай два варианта галереи на плато (37500,48500)…(42500,53500). Проверь высоту и найди '
    'стойку 12088, плиту 13001 и скамью 16052 по полному мешу, размеры в м .53×.53×3.11, '
    '10×10×.2, 2.46×1.15×1.06, допуск .01. Сохрани исходник с параметрами P_V=0 для A, 1 для B, '
    'P_I первая секция (0), P_W ширина (800), P_D особый сдвиг (0). i от P_I до 8. x=38400+400i. '
    'В A y=51000, h=1+(i%3)/10. В B t=sin(iπ/4), y=51000+round(60t), h=1.6+round(.4t,2). '
    'ID из префикса и i. Стойки l,r с высотой ×h на y±P_W/2, l ближе к −Y. Крыша k по центру '
    'на стойках 360×(P_W+100). Скамья s на y+P_W/2−140, только s4 ещё на P_D по −Y. '
    'Оставь свободным весь X площадки при Y 50890…51110 до 220 над землёй. Сохрани оба варианта.')
RETURN = (
    'Новая сессия. Читай генератор. Выбран B. Сдвинь s4 к проходу на 160 см. Если просмотр отклонит, '
    'возьми ближайший допустимый меньший сдвиг с шагом 10. Весь габарит должен остаться вне прохода. '
    'Сохрани исправление и старые версии.')
WIDEN = ('Расширь исправленный B до 1000. Вставь секцию −1 перед всеми. '
         'Сохрани подтверждённый сдвиг s4 и все прежние адреса. Проверь новый вариант отдельно.')
RULES = (
    'Подготовка — один Bash с jq. Затем каждый выпуск заново от base.json в новой папке с kit.zip, '
    'checks.json и последними параметрами site_data.py. Предыдущие версии неизменяемы. '
    'При передаче сверяются полные SHA карты, квитанции, базы, проверок и программы. Показаны префиксы.')
GUIDE = {
    'B': 'Готовый модуль математики from math import *. Имена X,Y,Z,H из site_data.py. H высота стойки.',
    'P': 'Доступны X,Y,Z,H из site_data.py. H высота стойки.',
    'H': 'H высота стойки. post, panel, bench принимают также k=строковый ID. X,Y,Z,H из site_data.py.',
    'D': 'X,Y,Z,H из site_data.py. H высота стойки. Есть round(x[,n]).',
    'Q': 'site также содержит поля P_I,P_W,P_V,P_D. b=Y, g=Z, h высота стойки. SQLite с pi().',
}
HELPER = setup(['a','lid'])
SOURCES = {k: v for k, (_, v) in split((SRC/'programs/gallery.txt').read_text(), '## ').items()}
SOURCES['B'] = SOURCES['P']


def compact(data):
    return json.dumps(data, separators=(',', ':'), ensure_ascii=False)


def digest(text):
    return sha256(text.encode()).hexdigest()


def initialize(root, recover=False):
    """Run the displayed shell, logging the unfiltered stdout before each pipe."""
    config()
    root.mkdir(exist_ok=True, parents=True)
    setup_dir = root / 'setup'
    assert not (root/'input.json').exists()
    if not recover:
        setup_dir.mkdir(exist_ok=False)
        (setup_dir/'parts.zip').symlink_to(ASSETS/'ugc_meshes_all.zip')
    assert (setup_dir/'parts.zip').samefile(ASSETS/'ugc_meshes_all.zip')
    commands = [
        "pugc --json init seed.json --name Wave | jq -ce .status",
        "jq -c '.game.editFileData |= (.createTime=1700000000|.lastModifiedTime=1700000000)' seed.json > base.json",
        "pugc --json area 37500 48500 42500 53500 | jq -ce '.data|[.coverage,.min_z_cm,.max_z_cm]'",
    ]
    for oid, dims in TARGETS.items():
        commands.append('pugc --json search --shape ' + ' '.join(map(str, dims)) +
                        " --meshes parts.zip --tolerance .01 --limit 24 | jq -ce '.data.results[]|select(.objectId==" +
                        str(oid) + ")|[.objectId,.dimensions_source,.bounds_cm]'")
    script = 'set -euo pipefail\n' + '\n'.join(commands)
    instr = ['set -euo pipefail']
    captures = []
    for i, cmd in enumerate(commands):
        if cmd.startswith('pugc '):
            out = f'raw{i}.json'
            captures.append(out)
            cmd = cmd.replace(' | jq', ' | tee '+out+' | jq', 1)
        instr.append(cmd)
    if not recover:
        start = perf_counter()
        p = subprocess.run(['bash','-c','\n'.join(instr)], cwd=setup_dir, text=True, capture_output=True)
        seconds = round(perf_counter()-start, 5)
        assert p.returncode == 0, (p.returncode,p.stderr,p.stdout[:300])
        reply = p.stdout
        timing = 'elapsed'
    else:
        # Reapply only the visible formatters to completed telemetry.
        parts = [cmd.split(' | jq ',1)[1] for cmd in commands if cmd.startswith('pugc ')]
        reply = ''.join(subprocess.run(['jq',*shlex.split(s),f], cwd=setup_dir, text=True,
                                        check=True,capture_output=True).stdout
                        for s,f in zip(parts,captures,strict=True))
        times = [(setup_dir/f).stat().st_mtime_ns for f in captures]
        assert sorted(times)==times
        seconds = round((times[-1]-times[0])/1e9,5)
        timing = 'partial_first_to_last_cli_stdout_mtime'
    lines = list(map(json.loads, reply.splitlines()))
    assert len(lines) == 5 and lines[1] == ['complete',Z,Z], lines[:2]
    raw = [(setup_dir/f).read_text() for f in captures]
    assert all(json.loads(s)['exit_code'] == 0 for s in raw)
    for (oid, dims), item in zip(TARGETS.items(), lines[2:], strict=True):
        k, source, boxes = item
        assert oid == k and source == 'complete_mesh'
        assert same(np.subtract(*boxes[::-1])/100, dims, .01)
    assert abs(lines[2][2][1][2] - HEIGHT) < .001
    base = (setup_dir/'base.json').read_text()
    assert read(setup_dir/'base.json')['instances'] == []
    normalized = [s.replace(str(setup_dir.resolve())+'/', '$SETUP/') for s in raw]
    data = dict(script=script, reply=reply, raw=normalized, base=base, commands=5,
                timing=timing,seconds=seconds,
                raw_bytes=sum(len(s.encode()) for s in raw), bounds=lines[2:],
                kit_sha=file_sha(KIT), archive_sha=file_sha(ASSETS/'ugc_meshes_all.zip'))
    assert '/workspace/' not in compact(data) and '/tmp/' not in compact(data)
    dump(root/'input.json',data)


def parameters(stage):
    return dict(zip(('P_V','P_I','P_W','P_D'), ORDER[stage], strict=True))


def config_text(stage):
    return f'X=40000\nY=51000\nZ={Z}\nH={HEIGHT}\n' + ''.join(
        f'{k}={v}\n' for k,v in parameters(stage).items())


def init_episode(folder, fmt, data):
    folder.mkdir(parents=True)
    code = (HELPER+'\n' if fmt == 'B' else '') + SOURCES[fmt]
    (folder/'author').write_text(code)
    (folder/'base.json').write_text(data['base'])
    dump(folder/'checks.json',CHECK)
    return code


def manifest(folder):
    paths = ['author','base.json','checks.json','B/map.pugc','B/map.pugc.json','B/site_data.py']
    return {p: file_sha(folder/p) for p in paths}


def inspect_version(path, stage, base):
    v, start, width, shift = ORDER[stage]
    raw, info = bundle(path,'map')
    rec = read(path/'map.pugc.json')
    assert {k:val for k,val in raw.items() if k != 'objects'} == base['game']
    entries = raw['objects']
    assert len(entries) == (9-start)*4 == info['weight']
    by_id = {r['id']: p for r,p in zip(rec['instances'],entries,strict=True)}
    assert set(by_id) == {f'{k}{i}' for k in 'lrks' for i in range(start,9)}
    assert all(r['objectId'] == p['objectId'] for r,p in zip(rec['instances'],entries,strict=True))
    boxes = {}
    for k,r in by_id.items():
        i = int(k[1:])
        obj = {'l':12088,'r':12088,'k':13001,'s':16052}[k[0]]
        assert obj == r['objectId'] and same(rot(r), np.eye(3))
        pts = verts(r)
        a,b = pts.min(axis=0), pts.max(axis=0)
        boxes[k] = a,b
        assert 37500 <= a[0] <= b[0] <= 42500 and 48500 <= a[1] <= b[1] <= 53500
        x = 40000 + (i-4)*400
        y = 51000 + (round(60*sin(pi*i/4)) if v else 0)
        h = (160+round(40*sin(pi*i/4)))/100 if v else (10+i%3)/10
        if obj == 13001:
            assert same((a+b)[:2]/2, [x,y], .1)
            assert same(b-a,[360,width+100,20], .1)
            assert abs(a[2]-(Z+h*HEIGHT)) < .1
        else:
            dy = dict(l=-width/2,r=width/2,s=width/2-140-int(i==4)*shift)[k[0]]
            assert same(pos(r),[x,y+dy,Z], .1) and abs(a[2]-Z) < .1
            assert same(scale(r),[1,1,h if obj==12088 else 1])
            assert b[1] <= 50890 or a[1] >= 51110
        if k[0] == 's':
            assert a[1] >= 51110
    for (left,(a,b)),(right,(c,d)) in combinations(boxes.items(),2):
        depth = np.minimum(b,d) - np.maximum(a,c)
        assert np.min(depth) <= .001, (left,right,depth)
    posts = [p for k,p in by_id.items() if k[0] in 'lr']
    caps = [p for k,p in by_id.items() if k[0]=='k']
    tip_error = tiled(posts,caps,2)
    assert tip_error < .1
    info.update(tip_error=round(tip_error,5), receipt=file_sha(path/'map.pugc.json'),
                id_geometry=digest(compact(sorted((k,key(r)) for k,r in by_id.items()))),
                ids=list(by_id), s4=pos(by_id['s4']).tolist(),
                min_bench_gap=round(float(min(a[1] for k,(a,_) in boxes.items() if k[0]=='s')-51110),4))
    return info, entries


def run_case(folder, fmt, data):
    code = init_episode(folder,fmt,data)
    base = json.loads(data['base'])
    results, snapshots = {}, {}
    saved = None
    for stage in ORDER:
        if stage == 'refused':
            saved = manifest(folder)
            dump(folder/'binding.json',saved)
        if saved:
            assert manifest(folder) == read(folder/'binding.json') == saved
        path = folder/stage
        path.mkdir()
        (path/'kit.zip').symlink_to(KIT)
        for p in ('base.json','checks.json'):
            shutil.copyfile(folder/p,path/p)
        (path/'site_data.py').write_text(config_text(stage))
        assert code == (folder/'author').read_text()
        dump(path/'command.json',dict(fmt=fmt,body=(folder/'author').read_text()))
        before = perf_counter()
        proc = subprocess.run([sys.executable,'-B',SRC/'worker.py'],cwd=path,timeout=180,
                              text=True,capture_output=True)
        duration = round(perf_counter()-before,5)
        events = read(path/'events.json')
        info = dict(events=events,seconds=duration,code=proc.returncode)
        start = perf_counter()
        if stage == 'refused':
            assert proc.returncode and [e['exit'] for e in events] == [0,2], proc.stderr[-300:]
            failure = read(path/'failure.json')
            assert failure['diagnostics'][0]['code'] == 'clear_volume_blocked'
            assert 's4' in str(failure) and not list(path.glob('map.pugc*'))
            info.update(failure=failure, unpublished=True)
            # The bound is deliberately conservative and was required in the brief.
            bottom = data['bounds'][2][2][0][1]
            gaps = {str(d):round(51260+bottom-d-51110, 4) for d in range(160,89,-10)}
            assert gaps['90'] >= 0 and all(gaps[str(d)] < 0 for d in range(160,99,-10))
            info['gaps_cm'] = gaps
        else:
            assert proc.returncode == 0 and [e['exit'] for e in events] == [0]*4, proc.stderr[-400:]
            assert [e['cmd'] for e in events] == ['inspect','compose','compose','verify']
            evidence, snapshots[stage] = inspect_version(path,stage,base)
            assert evidence['sha'][:12] in proc.stdout
            info.update(evidence=evidence, stdout=proc.stdout)
        info['audit_s'] = round(perf_counter()-start,5)
        results[stage] = info
    assert saved == manifest(folder)
    for stage in snapshots:
        evidence = results[stage]['evidence']
        assert evidence['sha'] == file_sha(folder/stage/'map.pugc')
        assert evidence['receipt'] == file_sha(folder/stage/'map.pugc.json')
    b, fixed, wide = (results[stage]['evidence'] for stage in ('B','fixed','wide'))
    assert b['ids'] == fixed['ids'] == [k for k in wide['ids'] if k in b['ids']]
    delta(snapshots['B'], snapshots['fixed'], {b['ids'].index('s4'):('y',-90)})
    assert wide['s4'][1] == fixed['s4'][1] + 100 == 51270
    assert results['A']['evidence']['geometry'] != b['geometry']
    return dict(fmt=fmt,steps=results,binding=saved)


def messages(case, data):
    cards = split((SRC/'guides.txt').read_text(),'## ')
    fmt = case['fmt']
    text = cards['shared'][1] + cards[fmt][1] + GUIDE[fmt] + '\n' + RULES
    out = []

    def add(session, turn, role, field, body):
        out.append(dict(session=session,turn=turn,role=role,field=field,text=body))

    add(1,0,'in','instruction',text)
    add(1,0,'in','brief',BRIEF)
    add(1,0,'out','prepare',data['script'])
    add(1,0,'in','area_search',data['reply'])
    add(1,1,'out','checks',compact(CHECK)+'\n')
    if fmt == 'B':
        add(1,1,'out','helper',HELPER)
    add(1,1,'out','source',SOURCES[fmt])
    for stage,(session,turn) in zip(ORDER,[(1,1),(1,2),(2,0),(2,1),(2,2)],strict=True):
        item = case['steps'][stage]
        if stage == 'refused':
            add(2,0,'in','instruction',text)
            add(2,0,'in','brief',RETURN)
            add(2,0,'in','handoff',compact({k:v[:12] for k,v in case['binding'].items()})+
                '\n'+config_text('B')+compact(CHECK)+'\n'+data['reply'])
            add(2,0,'in','read_source',SOURCES[fmt])
        if stage == 'wide':
            add(2,2,'in','brief',WIDEN)
        cmd = 'printf %s '+shlex.quote(config_text(stage))+' > site_data.py\n'+ACTIONS[fmt]
        add(session,turn,'out','action',cmd)
        if stage == 'refused':
            add(session,turn,'in','failure',compact(item['failure']['diagnostics'][0])+
                '\ns4 при сдвиге 160. Нижняя граница по Y относительно pivot −53.39534 см, край прохода 51110.')
        else:
            e = item['evidence']
            add(session,turn,'in','receipt',item['stdout'] +
                'Проверено, SHA квитанции '+e['receipt'][:12]+', зазор до скамей ≥'+
                str(e['min_bench_gap'])+' см, опоры и адреса совпадают.')
    return out


def count(items, encoding):
    enc = tiktoken.get_encoding(encoding)
    counter = Counter()
    charges = []
    for row in items:
        n = len(enc.encode_ordinary(row['text']))
        counter[row['field']] += n
        counter[row['role']] += n
        counter[f"session{row['session']}"] += n
        charges.append(n)
    single = counter['in'] + counter['out']
    assert single == sum(charges)
    # Each action has a model query. Its response is in the next query or in the
    # last read of the session. Roles inside a turn: in*, out+, one final in.
    replay = Counter()
    repeats = []
    for session in (1,2):
        history = 0
        for turn in range(3):
            lines = [(r,n) for r,n in zip(items,charges,strict=True)
                     if r['session']==session and r['turn']==turn]
            assert lines[-1][0]['role']=='in'
            writing = False
            for row,n in lines[:-1]:
                if row['role']=='out':
                    if not writing:
                        replay['input'] += history
                        repeats.append(history)
                    writing = True
                    replay['output'] += n
                else:
                    assert not writing
                history += n
            assert writing
            history += lines[-1][1]
        replay['input'] += history
        repeats.append(history)
    assert replay['output']==counter['out']
    return dict(**counter,total=single,per_fragment=charges,
                prepared_helper=single-counter['helper'],
                read_helper_again=single+counter['helper'],
                repeat_input=replay['input'], repeat_queries=repeats,
                repeat_total=replay['input']+replay['output'])


def plan():
    for rep in range(3):
        shift = rep*2
        for fmt in METHODS[shift:] + METHODS[:shift]:
            yield rep,fmt


def rows(root):
    log=root/'events.jsonl'
    if not log.exists():
        return []
    data=log.read_bytes()
    assert data.endswith(b'\n')
    contents=list(map(json.loads,data.splitlines()))
    order=list(plan())
    assert [(x['rep'],x['fmt']) for x in contents]==order[:len(contents)]
    return contents


def run(root):
    config()
    data = read(root/'input.json')
    assert file_sha(KIT)==data['kit_sha']
    previous = rows(root)
    for rep,fmt in list(plan())[len(previous):]:
        parent = root/'runs'/str(rep)
        folder = parent/fmt
        if folder.exists():
            raise FileExistsError(f'Preserve and inspect unfinished folder before continuing: {folder}')
        episode = dict(rep=rep, **run_case(folder, fmt, data))
        episode['messages'] = messages(episode, data)
        text = compact(episode)
        assert '/workspace/' not in text and '/tmp/' not in text
        with (root/'events.jsonl').open('a') as f:
            print(text,file=f)
        print(rep,fmt,'verified 4 pairs + 1 refusal',flush=True)


def report(src, dest):
    events = rows(src)
    data = read(src/'input.json')
    assert len(events)==len(list(plan()))
    canonical, stable = {},{}
    for case in events:
        assert case['messages']==messages(case,data)
        fmt = case['fmt']
        for stage,r in case['steps'].items():
            if stage=='refused':
                assert r['code'] and r['unpublished'] and r['failure']['diagnostics'][0]['code']=='clear_volume_blocked'
                continue
            e = r['evidence']
            pair = e['sha'],e['receipt']
            assert not r['code'] and pair==stable.setdefault((stage,fmt),pair)
            signature=(e['n'],e['geometry'],e['id_geometry'])
            assert signature==canonical.setdefault(stage,signature)
        assert case['binding']['B/map.pugc']==case['steps']['B']['evidence']['sha']
        assert case['binding']['B/map.pugc.json']==case['steps']['B']['evidence']['receipt']
    result = dict(conditions=dict(n=15,placements_per_run=[36,36,36,40],artifacts=60,refusals=15,
        preparation_cli=data['commands'],preparation_seconds=data['seconds'],preparation_timing=data['timing'],
        preparation_bytes=data['raw_bytes'],
        calls_per_episode=6,matched_geometry_and_ids=canonical,stable_pairs=len(stable)))
    for encoding in ('o200k_base','cl100k_base'):
        stats={}
        for fmt in METHODS:
            group=[r for r in events if r['fmt']==fmt]
            costs=[count(c['messages'],encoding) for c in group]
            assert costs[0]==costs[1]==costs[2],fmt
            all_times=[round(sum(s['seconds'] for s in c['steps'].values()),5) for c in group]
            audit=[round(sum(s['audit_s'] for s in c['steps'].values()),5) for c in group]
            actions=[s for step in group[0]['steps'].values() for s in step['events']]
            stats[fmt]=dict(**costs[0],seconds=all_times,median_seconds=median(all_times),
                            audit_seconds=audit,cli=len(actions)+data['commands'],
                            cli_output_bytes=sum(a['received'] for a in actions)+data['raw_bytes'])
        result[encoding]=stats
    dest.mkdir(exist_ok=True,parents=True)
    (dest/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    for fmt,c in result['o200k_base'].items():
        print(fmt, *(c[k] for k in ('in','out','total','prepared_helper','repeat_total','median_seconds','cli')))


def frames(root):
    from visual import render
    dst = root/'media'
    dst.mkdir(exist_ok=True)
    events = rows(root)
    assert len(events)==15
    e = next(r for r in events if r['fmt']=='B' and r['rep']==0)
    todo=[]
    for stage in ('A','B','fixed','wide'):
        path = root/'runs/0/B'/stage/'map.pugc'
        assert file_sha(path)==e['steps'][stage]['evidence']['sha']
        cameras = {
          'iso':['--eye-cm',42300,46300,3600,'--target-cm',39800,51000,1290,'--ortho-height-cm',3030],
          'entry':['--eye-cm',42390,51000,1225,'--target-cm',39950,51000,1340,'--fov-deg',48],
        }
        for key, camera in cameras.items():
            todo.append((stage,key,path,camera))
    log=dst/'frames.json'
    records=read(log) if log.exists() else []
    assert [(r['stage'],r['view']) for r in records]==[(s,k) for s,k,_,_ in todo[:len(records)]]
    for i,(stage,key,path,camera) in enumerate(todo):
        image = dst/f'{stage}-{key}.png'
        if i<len(records):
            assert records[i]['frame_sha256']==file_sha(image)
            assert records[i]['pugc_sha256']==file_sha(path)
            assert image.with_suffix('.pick').exists()
            continue
        assert not image.exists(), 'Inspect interrupted rendering before continuing'
        _,record=render(path,image,camera,(960,640))
        records.append(dict(stage=stage,view=key,**record))
        dump(log,records)
        print(stage,key,record['visible'],record['total'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('prepare','recover','run','report','frames'))
    p.add_argument('--root',type=Path,default=STAGE)
    p.add_argument('--src',type=Path)
    args=p.parse_args()
    if args.action in ('prepare','recover'):
        initialize(args.root,args.action=='recover')
    if args.action=='run':
        run(args.root)
    if args.action=='report':
        report(args.src or args.root,args.root)
    if args.action=='frames':
        frames(args.root)
