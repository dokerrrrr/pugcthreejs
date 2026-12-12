"""A bounded design episode. No model source is executed. All CLI files stay in this lab."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
from itertools import combinations, product
import json
import math
from pathlib import Path
from random import Random
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from check import add, parse, update
from paired import parser, Z
from run import chat
from spec import MODELS, SETTINGS

sys.path.append(str(Path(__file__).resolve().parents[1]))
from fixtures import ASSETS, ROOT, DATA, KIT, SRC, config, dump, read, file_sha
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.pugc_codec import read_game

STORE = SRC/'results/cycle'
STAGE = ROOT/'work/cycle'
SEEDS = [1301, 2029]
FORMS = 'BPDHS'
COORDS = [(39500+250*i, 50500+250*j) for j in range(5) for i in range(5)]
TYPES = (12088, 16052)
DIMS = ((.53, .53, 3.11), (2.46, 1.15, 1.06))
ARCHIVE = ASSETS/'ugc_meshes_all.zip'
SET = dict(SETTINGS, max_tokens=768)
CONTEXT = dict(n_ctx=4096, n_threads=2, n_threads_batch=2, n_batch=256, n_gpu_layers=0, verbose=False)
RULES = (
    'Верни только ответ указанного формата, без пояснений и Markdown. '
    'Игровые XYZ в сантиметрах, Z вверх. Угол 0, масштаб 1.\n')
SELECT = (
    'Выбери из таблицы стойку 0.53×0.53×3.11 м и скамью 2.46×1.15×1.06 м. '
    'Допуск 0.01 м по каждой оси без поворота. Верни ровно два целых objectId через пробел '
    'в порядке стойка скамья. Таблица содержит ID, имя и размеры XYZ в метрах.\n')
SHARED = (
    'Сетка 5×5. X столбцов слева направо 39500 39750 40000 40250 40500. '
    'Y строк сверху вниз 50500 50750 51000 51250 51500. Z=1058.59375 всюду. '
    'Стойка 12088, скамья 16052. В клетке одна деталь или пусто.\n')
KEYS = 'Имена id внутри плана уникальны, 1…36 букв, цифр, точек, дефисов или подчёркиваний.\n'
MAKE = (
    'Придумай два плана сквера A и B. В каждом ровно две стойки и одна скамья. '
    'Между A и B измени хотя бы одну позицию стойки. Напечатай сначала план A, затем строку --- '
    'и затем план B. Не пиши заголовки.\n')
PASSAGES = [
    'Оставь пустым центральный столбец X=40000. Одна стойка слева и одна справа от него.',
    'Оставь пустой центральную строку Y=51000. Одна стойка выше и одна ниже неё.']
CARDS = {
    'B': (
        KEYS+'Каждый план — JSON-массив операций compose. Пример одной стойки '
        '[{"op":"add","id":"k","fields":{"objectId":12088,"at_cm":[39500,50500,1058.59375]}}]. '
        'Допустим также op array с axes [{"count":2,"step_cm":[500,0,0]}].',
        'JSON-массив compose из одного переноса на абсолютные координаты, пример '
        '[{"op":"update","id":"k","fields":{"at_cm":[39500,50500,1058.59375]}}].'),
    'P': (
        KEYS+'Каждый план — вызовы Python a(id,objectId,x,y,Z) по одному в строке. '
        'Пример одной стойки a("k",12088,39500,50500,Z). '
        'Можно for i in range(N), f-строки и арифметику. Без импортов.',
        'Один вызов Python u(id,x,y,Z) с абсолютными координатами, пример u("k",39500,50500,Z).'),
    'D': (
        KEYS+'Каждый план — строки id objectId x y z через пробелы. '
        'Пример одной стойки k 12088 39500 50500 1058.59375',
        'Одна строка =id x y z с абсолютными координатами, пример =k 39500 50500 1058.59375'),
    'H': (
        'Каждый план — вызовы Python post(x,y) для стойки, bench(x,y) для скамьи. '
        'По одному вызову в строке. Пример одной стойки post(39500,50500). '
        'Можно for i in range(N) и арифметику. Без импортов.',
        'Один вызов Python select(oid=ЧИСЛО).one().move(dx=СДВИГ_X,dy=СДВИГ_Y) '
        'с относительными сдвигами в см. Пример select(oid=16052).one().move(dx=250,dy=0).'),
    'S': (
        'Каждый план — пять строк по пять символов без пробелов. P стойка, B скамья, . пусто. '
        'Пример первой строки с одной стойкой P....',
        'Верни исправленный план целиком, пять строк по пять символов без пробелов. '
        'P стойка, B скамья, . пусто. Пример первой строки с одной стойкой P....')}
RETRY = 'Проверка отклонила ответ. {}. Повтори весь ответ этого шага в том же формате без пояснений.'


class Bad(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise Bad(message)


def compact(x):
    return json.dumps(x, ensure_ascii=False, separators=(',', ':'))


def digest(x):
    return hashlib.sha256(compact(x).encode()).hexdigest()


def prepare(directory):
    """Record full raw search/area commands as internal processing. Only short table goes to model."""
    config()
    directory.mkdir(exist_ok=True, parents=True)
    commands = [['area', 39300, 50300, 40700, 51700]] + [
        ['search', '--shape', *sizes, '--limit', 4, '--meshes', 'assets/ugc_meshes_all.zip'] for sizes in DIMS]
    replies = []
    for args in commands:
        cmd = ['pugc', '--json', *map(str, args)]
        start = perf_counter()
        output = subprocess.check_output(cmd, cwd=ROOT, text=True)
        replies.append(dict(cmd=cmd, seconds=round(perf_counter()-start, 5), raw=output))
    area, *sets = [json.loads(reply['raw'])['data'] for reply in replies]
    assert area['coverage'] == 'complete' and area['min_z_cm'] == area['max_z_cm'] == Z
    rows = [[r['objectId'], r['name'], *[round(x, 4) for x in r['dimensions_m']]]
            for group in sets for r in group['results']]
    assert len(rows) == 8 and len(set(r[0] for r in rows)) == 8
    for d, oid in zip(DIMS, TYPES, strict=True):
        assert [r[0] for r in rows if max(abs(x-y) for x,y in zip(d, r[2:], strict=True)) <= .01] == [oid]
    geom = {}
    with MeshLibrary(KIT) as kit, MeshLibrary(ARCHIVE) as full:
        for oid in TYPES:
            native, m = full.load(oid, 1)[0], kit.load(oid, 1)[0]
            geom[str(oid)] = [[v*100 for v in m[t]] for t in ('bounds_min', 'bounds_max')]
            assert all(native[t] == m[t] for t in ('dimensions', 'bounds_min', 'bounds_max'))
    data = dict(commands=replies, mesh_sha=file_sha(ARCHIVE), base_sha=file_sha(DATA/'empty.json'),
                kit_sha=file_sha(KIT), rows=rows, z=Z, bounds_cm=geom)
    assert '/workspace/' not in str(data)
    dump(directory/'input.json', data)
    print('Prepared', len(rows), 'cards, bounds and area', flush=True)
    return data


def allowed(t, p):
    return tuple(p) in COORDS and p[t] != (40000, 51000)[t]


def strip(s):
    fence = re.fullmatch(r'```[^\n]*\n(.*?)\n?```', s.strip(), re.S)
    return (fence.group(1) if fence else s).strip()


def choose(text):
    need(bool(re.fullmatch(r'[0-9]+\s+[0-9]+', strip(text))), 'Нужны два ID через пробел')
    a, b = map(int, strip(text).split())
    need(a == TYPES[0], 'Первый ID не проходит допуск для стойки')
    need(b == TYPES[1], 'Второй ID не проходит допуск для скамьи')
    return dict(selected=[a,b])


def grid(text, start):
    rows = text.strip().splitlines()
    need(len(rows) == 5 and all(re.fullmatch(r'[.BP]{5}', row) for row in rows),
         'Нужны 5 строк по 5 символов . P B без пробелов')
    triples = [(12088 if mark == 'P' else 16052, *p)
               for mark, p in zip(''.join(rows), COORDS, strict=True) if mark != '.']
    if start:
        need(sorted((x,y) for m,x,y in triples if m == 12088) ==
             sorted((x,y) for _,m,x,y,*_ in start if m == 12088), 'Не меняй позиции стоек')
        bench = [(x,y) for m,x,y in triples if m == 16052]
        need(len(bench) == 1, 'Нужна ровно одна скамья')
        return [update(next(k for k,m,*_ in start if m == 16052), *bench[0], Z)]
    return [add(f'item{i}', m, x, y, Z) for i,(m,x,y) in enumerate(triples)]


def ops(fmt, s, start):
    """Restrict the transaction before handing any values over to the CLI."""
    s = strip(s)
    if fmt == 'S':
        values = grid(s, start)
    elif fmt == 'D':
        values = parse('D', s, start)
    elif fmt == 'B':
        values = json.loads(s)
    else:
        values = parser(fmt, s, start)
    need(isinstance(values, list) and 1 <= len(values) <= (1 if start else 3),
         'Ожидается один перенос' if start else 'Нужны 1…3 операции')
    n = 0
    for op in values:
        need(isinstance(op, dict) and set(op) in ({'op','id','fields'}, {'op','id','fields','axes'}),
             'Нужны op, id, fields и только для array также axes')
        kind, k, f = op['op'], op['id'], op['fields']
        need((kind == 'update' if start else kind in ('add','array')) and
             ('axes' in op) == (kind == 'array'), 'Неверная операция')
        need(type(k) == str and re.fullmatch(r'[\w.-]{1,36}', k), 'Неверное имя id')
        if start:
            need(k == next(row[0] for row in start if row[1] == 16052), 'Можно двигать только скамью')
        need(isinstance(f, dict) and 'at_cm' in f and set(f) <= (
            {'at_cm'} if start else {'at_cm','objectId','assembly','yaw_deg','scale'}), 'Неверные поля')
        def xyz(p):
            return type(p) == list and len(p) == 3 and all(type(x) in (int,float)
                   and math.isfinite(x) and abs(x) <= 200000 for x in p)
        need(xyz(f['at_cm']) and f['at_cm'][2] == Z, 'Нужны три координаты с верной высотой Z')
        if not start:
            need(type(f.get('objectId')) == int and f['objectId'] in TYPES, 'Неизвестный objectId')
            need(f.get('yaw_deg', 0) == 0 and f.get('scale', [1,1,1]) == [1,1,1],
                 'Только нулевой угол и масштаб 1')
            need(f.get('assembly', 'test') == 'test', 'Не задавай assembly')
            f['assembly'] = 'test'
        if kind == 'array':
            axes = op['axes']
            need(isinstance(axes, list) and len(axes) == 1, 'Допустима одна ось повтора')
            ax = axes[0]
            need(type(ax) == dict and set(ax) == {'count','step_cm'} and type(ax['count']) == int and
                 1 <= ax['count'] <= 3 and xyz(ax['step_cm']), 'Проверь count и step_cm')
            n += ax['count']
        else:
            n += 1
    need(n == (1 if start else 3), 'Ожидается три размещения в плане или один перенос')
    return values


def rows(raw, receipt):
    out = []
    assert len(raw['objects']) == len(receipt['instances'])
    for r, meta in zip(raw['objects'], receipt['instances'], strict=True):
        t = r['spawnTransform']
        p = [t['translation'][v] for v in 'xyz']
        assert r['objectId'] == meta['objectId']
        need([t['rotation'][v] for v in 'xyzw'] == [0,0,0,1] and
             [t['scale3D'][v] for v in 'xyz'] == [1,1,1], 'Нарушены поворот или масштаб')
        out.append([meta['id'], r['objectId'], *p])
    return out


def inspect(t, state, data):
    need(sorted(r[1] for r in state) == [12088,12088,16052], 'Нужны две стойки и одна скамья')
    need(len(set(tuple(r[2:4]) for r in state)) == 3, 'Клетка занята дважды')
    sides = set()
    boxes = []
    for k, m, x, y, z in state:
        need(allowed(t, (x,y)), f'{k} вне сетки или на проходе')
        lo, hi = data['bounds_cm'][str(m)]
        xyz = [x,y,z]
        a,b = [[u+v for u,v in zip(xyz, corner)] for corner in (lo,hi)]
        need(abs(a[2]-Z) <= .1, 'Низ детали не на поверхности')
        need(a[0]>=39300 and a[1]>=50300 and b[0]<=40700 and b[1]<=51700, 'Выход за участок')
        if m == 12088:
            sides.add((x,y)[t] > (40000,51000)[t])
        boxes.append((a,b))
    need(len(sides)==2, 'Стойки нужны с разных сторон прохода')
    for (a,b),(c,d) in combinations(boxes,2):
        need(any(hi<=lo2 or hi2<=lo for lo,hi,lo2,hi2 in zip(a,b,c,d)), 'Перекрытие габаритов')
    return boxes


def area(t):
    a,b = [39300,50300,Z], [40700,51700,Z+220]
    mid = (40000,51000)[t]
    a[t], b[t] = mid-110, mid+110
    return dict(id='path', type='clear_volume', min_cm=a, max_cm=b)


def couple(folder, name):
    file = folder/(name+'.pugc')
    return [file_sha(file), file_sha(Path(str(file)+'.json'))]


def reopen(folder, name, wanted):
    need(couple(folder,name) == wanted, 'Изменились версия карты или её квитанция')
    file = folder/(name+'.pugc')
    receipt = read(Path(str(file)+'.json'))
    assert receipt['pugc_sha256'] == wanted[0]
    raw = read_game(file)
    return rows(raw,receipt),raw,receipt


class Engine:
    def __init__(self, data, folder):
        self.data, self.folder = data,folder
        folder.mkdir(exist_ok=True,parents=True)
        self.events = []
        if not (folder/'kit.zip').exists():
            (folder/'kit.zip').symlink_to(KIT)
        shutil.copyfile(DATA/'empty.json', folder/'base.json')
        assert file_sha(folder/'base.json') == data['base_sha']

    def call(self, *args):
        cmd = ['pugc','--json',*args]
        start = perf_counter()
        p = subprocess.run(cmd, cwd=self.folder, capture_output=True, text=True, timeout=90)
        value = json.loads(p.stdout)
        self.events.append(dict(args=args, code=p.returncode, seconds=round(perf_counter()-start,5),
                                bytes=len(p.stdout.encode()), reply_sha=digest(value)))
        if p.returncode != 0:
            # Incomplete resources and operational conflicts invalidate the harness.
            assert p.returncode in (1,2), (p.returncode, value)
            diag = value.get('diagnostics', [{}])[0]
            raise Bad('CLI '+diag.get('code', 'отказ')+': '+diag.get('message', '')[:160])
        return value['data']

    def save(self, t, name, changes, base='base.json', target=None):
        checks = [area(t)]
        if target is not None:
            checks.append(dict(id='seat',type='position',instance=changes[0]['id'],
                               expected_cm=[*target,Z],tolerance_cm=0))
        recipe = dict(schema=1,base_sha256=file_sha(self.folder/base),operations=changes,checks=checks)
        dump(self.folder/'recipe.json',recipe)
        dump(self.folder/'checks.json',dict(schema=1,checks=checks))
        args = ['compose',base,'recipe.json','--meshes','kit.zip']
        preview = self.call(*args)
        namefile = name+'.pugc'
        key = preview['pugc_sha256']
        result = self.call(*args,'--out',namefile,'--expect-pugc-sha256',key)
        review = self.call('verify',namefile,'checks.json','--meshes','kit.zip')
        fingerprints = couple(self.folder,name)
        assert key == result['pugc_sha256'] == review['pugc_sha256'] == fingerprints[0]
        assert result['publication'] == 'published' and review['valid']
        state, raw, receipt = reopen(self.folder,name,fingerprints)
        boxes = inspect(t,state,self.data)
        assert {k:v for k,v in raw.items() if k != 'objects'} == read(DATA/'empty.json')['game']
        return dict(name=name, pair=fingerprints, rows=state, boxes=boxes, checks=checks,
                    placements=sorted(r[1:] for r in state), recipe=recipe)

    def design(self, t, fmt, text):
        pieces = re.split(r'(?m)^[ \t]*---[ \t]*$', strip(text))
        need(len(pieces) == 2, 'Между двумя планами нужна одна строка ---')
        out = {}
        for name, s in zip('AB', pieces, strict=True):
            try:
                out[name] = self.save(t, name, ops(fmt, s, []))
            except Bad as e:
                raise Bad('План '+name+'. '+str(e)) from e
        need(out['A']['placements'][:2] != out['B']['placements'][:2], 'Смени место хотя бы одной стойки')
        return out

    def memory(self, t, plans):
        for key in 'AB':
            state, *_ = reopen(self.folder,key,plans[key]['pair'])
        occupied = {tuple(r[2:4]) for r in state}
        target = next(p for p in COORDS if allowed(t,p) and p not in occupied)
        return state, target

    def edit(self, t, fmt, text, plans):
        before, target = self.memory(t, plans)
        changes = ops(fmt, text, before)
        need(tuple(changes[0]['fields']['at_cm'][:2]) == target, 'Нужно перенести точно в заданную клетку')
        _,old,meta = reopen(self.folder,'B',plans['B']['pair'])
        reply = self.call('import','B.pugc','edit.json')
        assert reply['project_sha256'] == file_sha(self.folder/'edit.json')
        result = self.save(t, 'edited', changes, 'edit.json', target)
        _,new,after = reopen(self.folder,'edited',result['pair'])
        j = next(i for i,r in enumerate(before) if r[1] == 16052)
        expected = deepcopy(old)
        expected['objects'][j]['spawnTransform']['translation'].update(x=target[0],y=target[1])
        need(expected == new and meta['instances'] == after['instances'], 'Изменились другие данные')
        for name in 'AB':
            assert couple(self.folder,name) == plans[name]['pair']
        return dict(edited=result, target=list(target), untouched=[i for i in range(3) if i != j],
                    unchanged_pairs=True)


def sketch(state):
    cells = {tuple(r[2:4]):'P' if r[1]==12088 else 'B' for r in state}
    flat = ''.join(cells.get(p,'.') for p in COORDS)
    return '\n'.join(flat[i:i+5] for i in range(0,25,5))


def challenge(data,t,seed,fmt,phase,engine=None,plans=None):
    if phase=='select':
        candidates = data['rows'].copy()
        Random(seed+73*t).shuffle(candidates)
        brief = 'Участок 39300…40700 × 50300…51700 см, рельеф проверен, Z='+str(data['z'])+'.\n'
        return RULES+SELECT, brief+'\n'.join(' '.join(map(str,r)) for r in candidates)
    if phase=='design':
        return RULES+SHARED+CARDS[fmt][0], MAKE+PASSAGES[t]
    state, target = engine.memory(t,plans)
    page = sketch(state) if fmt=='S' else 'Строки [id,objectId,x,y,z].\n'+compact(state)
    return (RULES+SHARED+CARDS[fmt][1], 'Новая сессия. Выбран вариант B.\n'+page+
            '\nПеренеси только скамью в свободную клетку X='+str(target[0])+' Y='+str(target[1])+
            '. Остальные записи и вариант A сохрани.')


def evaluate(phase,engine,t,fmt,text,plans=None):
    engine.events = []
    start = perf_counter()
    try:
        if phase=='select':
            output = choose(text)
        elif phase=='design':
            output = engine.design(t,fmt,text)
        else:
            output = engine.edit(t,fmt,text,plans)
        value = dict(ok=True, evidence=output)
    except (ValueError, KeyError, TypeError, ArithmeticError, SyntaxError, IndexError, RecursionError) as e:
        value = dict(ok=False, error=str(e).replace(str(engine.folder),'work').splitlines()[0][:240])
    value.update(validation_sec=round(perf_counter()-start,5), cli=engine.events.copy())
    return value


def solution(fmt, state):
    if fmt == 'S':
        return sketch(state)
    if fmt == 'B':
        return compact([dict(op='add',id=k,fields=dict(objectId=m,at_cm=[x,y,z]))
                        for k,m,x,y,z in state])
    lines = []
    for k,m,x,y,z in state:
        if fmt == 'P':
            lines.append(f'a("{k}",{m},{x},{y},Z)')
        elif fmt == 'D':
            lines.append(f'{k} {m} {x} {y} {z}')
        elif fmt == 'H':
            method = 'bench' if m == 16052 else 'post'
            lines.append(f'{method}({x},{y})')
    return '\n'.join(lines)


def revision(fmt, state, target, what=16052):
    k, _, x, y, _ = next(r for r in state if r[1]==what)
    a,b = target
    if fmt == 'B':
        return compact([update(k,a,b,Z)])
    if fmt == 'P':
        return f'u("{k}",{a},{b},Z)'
    if fmt == 'D':
        return f'={k} {a} {b} {Z}'
    if fmt == 'H':
        return f'select(id="{k}").one().move(dx={a-x},dy={b-y})'
    return sketch([[k,m,a,b,Z] if key == k else [key,m,xx,yy,z] for key,m,xx,yy,z in state])


def controls(data,out,forms=FORMS):
    out.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=STAGE) as temp, (out/'controls.jsonl').open('w') as log:
        originals = {}
        for t, fmt in product((0,1),forms):
            engine = Engine(data,Path(temp)/(fmt+str(t)))
            def check(label, ok, phase, text, plans=None):
                res = evaluate(phase,engine,t,fmt,text,plans)
                print(compact(dict(task=t,fmt=fmt,label=label,source=text,**res)),file=log,flush=True)
                assert res['ok']==ok, (fmt,t,label,text,res)
                return res.get('evidence')
            check('resource',True,'select','12088 16052')
            check('wrong_resource',False,'select','12005 16052')
            check('unexpected_call',False,'design','print("unexpected")\n---\npost(39500,50500)')
            a = [['x',12088,39500,50500,Z], ['y',12088,40500,51500,Z], ['s',16052,39750,51250,Z]]
            b = deepcopy(a)
            b[0][2] = 39750
            pa,pb = solution(fmt,a),solution(fmt,b)
            sep = '\n---\n'
            check('same_plan',False,'design',pa+sep+pa)
            fail = deepcopy(a)
            fail[0][2+t] = (40000,51000)[t]
            check('passage',False,'design',solution(fmt,fail)+sep+pb)
            plans = check('plans',True,'design',pa+sep+pb)
            state, target = engine.memory(t,plans)
            check('other_record',False,'edit',revision(fmt,state,target,12088),plans)
            check('occupied',False,'edit',revision(fmt,state,state[0][2:4]),plans)
            result = check('edit',True,'edit',revision(fmt,state,target),plans)
            signature = [plans[c]['placements'] for c in 'AB']+[result['edited']['placements']]
            assert signature == originals.setdefault(t,signature)
            modified = deepcopy(plans)
            modified['B']['pair'][1] = '0'*64
            check('receipt',False,'edit',revision(fmt,state,target),modified)
            print('Controls OK',t,fmt,flush=True)


def schedule():
    groups = list(product((0,1),SEEDS))
    rng = Random(89131)
    rng.shuffle(groups)
    for t,seed in groups:
        forms = list(FORMS)
        rng.shuffle(forms)
        yield t,seed,forms


def lines(path):
    if not path.exists():
        return []
    payload = path.read_bytes()
    assert not payload or payload.endswith(b'\n'), f'incomplete row in {path}'
    return list(map(json.loads,payload.splitlines()))


def context(data):
    relevant = {k:v for k,v in data.items() if k != 'commands'}
    assert relevant['mesh_sha'] == file_sha(ARCHIVE)
    with MeshLibrary(KIT) as lib:
        for oid in TYPES:
            mesh = lib.load(oid,1)[0]
            assert data['bounds_cm'][str(oid)] == [
                [v*100 for v in mesh[k]] for k in ('bounds_min','bounds_max')]
    # ZIP timestamps may differ across builds. Native sizes and hashes of the official pack remain fixed.
    return digest({k:v for k,v in relevant.items() if k != 'kit_sha'})


def canonical_evidence(value):
    # CLI embeds absolute import_source paths. Only the imported project's byte hash
    # changes with the lab folder. Verify the real hash inside each run and
    # compare both original/edited pairs, identities, payloads and checks here.
    value = deepcopy(value)
    if isinstance(value, dict) and 'edited' in value:
        old = value['edited']['recipe'].pop('base_sha256')
        assert re.fullmatch('[a-f0-9]{64}', old)
    return compact(value)


def walk(model_name, path, data, generate=False):
    from collections import Counter
    config()
    assert model_name in MODELS
    signature = context(data)
    STAGE.mkdir(parents=True,exist_ok=True)
    existing = lines(path)
    keycounts = Counter(row['key'] for row in existing)
    assert all(n==1 for n in keycounts.values())
    consumed = 0
    llm = None
    cases = []

    def stage(engine,t,seed,fmt,phase,plans=None):
        nonlocal consumed,llm
        advance = {'select':0, 'design':10000, 'edit':20000}[phase]
        sysmsg, user = challenge(data,t,seed,fmt,phase,engine,plans)
        turns = [('system',sysmsg),('user',user)]
        records = []
        for attempt in (1,2):
            prompt = chat(turns)
            key = f'{t}-{seed}-{fmt}-{phase}-{attempt}'
            generation_seed = seed+advance+1000*(attempt-1)
            fixed = dict(key=key,model=model_name,task=t,seed=seed,interface=fmt,phase=phase,
                         attempt=attempt,signature=signature,generation_seed=generation_seed,prompt=prompt)
            if consumed < len(existing):
                row = existing[consumed]
                assert all(row[k]==v for k,v in fixed.items()),key
                current = evaluate(phase,engine,t,fmt,row['text'],plans)
                for k in ('ok','error','evidence'):
                    assert canonical_evidence(current.get(k)) == canonical_evidence(row.get(k)),(key,k)
                assert [(e['args'],e['code']) for e in current['cli']] == [
                    (tuple(e['args']),e['code']) for e in row['cli']], key
                # Rechecking leaves original timings untouched.
                assert row['total_tokens']==row['prompt_tokens']+row['completion_tokens']
            else:
                assert generate, 'missing row: '+key
                if llm is None:
                    from llama_cpp import Llama
                    file = ROOT/'work/models'/(model_name+'.gguf')
                    assert file_sha(file) == MODELS[model_name][3]
                    llm = Llama(model_path=str(file),**CONTEXT)
                llm.reset()
                llm._ctx.kv_cache_clear()
                llm.input_ids.fill(0)
                begin = perf_counter()
                response = llm.create_completion(prompt,seed=generation_seed,
                    stop=['<|im_end|>','<|endoftext|>'],**SET)
                duration = round(perf_counter()-begin,5)
                answer = response['choices'][0]
                result = evaluate(phase,engine,t,fmt,answer['text'],plans)
                row = dict(**fixed,**response['usage'],seconds=duration,text=answer['text'],
                           finish=answer['finish_reason'],**result)
                if phase=='edit' and row['ok']:
                    final = 'Проверено B. Перемещена одна скамья, остальное сохранено. 3 детали, проход свободен.'
                    row.update(final_text=final, final_read_estimate=len(
                        llm.tokenize(final.encode(),add_bos=False,special=False)))
                record = compact(row)+'\n'
                assert '/workspace/' not in record and '/tmp/' not in record
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('a') as log:
                    log.write(record)
                print(model_name,key,row['ok'],row['total_tokens'],duration,flush=True)
            consumed += 1
            records.append(row)
            if row['ok']:
                break
            turns += [('assistant',row['text']), ('user',RETRY.format(row['error']))]
        return records

    with TemporaryDirectory(dir=STAGE) as tmp:
        for t,seed,forms in schedule():
            shared = stage(Engine(data,Path(tmp)/f'{t}-{seed}-selection'),t,seed,'all','select')
            for fmt in forms:
                folder = Path(tmp)/f'{t}-{seed}-{fmt}'
                design = stage(Engine(data,folder),t,seed,fmt,'design')
                edit = []
                if design[-1]['ok']:
                    # The new client receives only a receipt-bound snapshot. No author program or old turns.
                    plans = {k:dict(pair=v['pair']) for k,v in design[-1]['evidence'].items()}
                    edit = stage(Engine(data,folder),t,seed,fmt,'edit',plans)
                cases.append(dict(task=t,seed=seed,interface=fmt,select=shared,design=design,edit=edit))
    assert consumed >= len(existing)
    if llm:
        llm.close()
    print(model_name,'checked',len(cases),'episodes,',consumed,'recorded attempts',flush=True)
    return cases


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('action',choices=['prepare','controls','run','recheck'])
    p.add_argument('model',nargs='?',choices=MODELS)
    p.add_argument('--src',type=Path)
    p.add_argument('--out',type=Path,default=STAGE)
    opts = p.parse_args()
    config()
    STAGE.mkdir(exist_ok=True,parents=True)
    if opts.action=='prepare':
        prepare(opts.out)
    else:
        source = opts.src or (STORE if opts.action=='recheck' else opts.out)
        inputs = read(source/'input.json')
        if opts.action == 'controls':
            controls(inputs,opts.out)
        else:
            for m in ([opts.model] if opts.model else MODELS):
                walk(m,source/(m+'.jsonl'),inputs,opts.action=='run')
