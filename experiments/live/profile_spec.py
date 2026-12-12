"""Predeclared finite profile experiment. Pure Python checks, no eval, inference or map writes."""
from __future__ import annotations

import ast
from hashlib import sha256
from itertools import accumulate, product
import json
import operator
from pathlib import Path
from random import Random
import re

HERE = Path(__file__).resolve().parent
STORE = HERE.parent/'results/profile'
STAGE = HERE.parents[1]/'work/profile'
FORMS = ('L', 'J', 'F')
SEEDS = (6073, 7211, 8537)
LIMIT = 192
RULES = ('Верни только ответ указанного формата без Markdown и пояснений. '
         'Выбери ритм крыши галереи. 11 секций с индексами i от -5 до 5 слева направо. '
         'Уровень каждой крыши целый от 10 до 20, это масштаб стойки по высоте в десятых. '
         'Профиль зеркальный относительно i=0. Соседние уровни различаются на 1, 2 или 3. '
         'Используй хотя бы два разных размера шага.\n')
CARDS = {
    'L': 'Напиши одну строку из 11 целых уровней через пробел в порядке от i=-5 до i=5.',
    'J': ('Напиши одну строку из 5 положительных целых шагов через пробел от центра к правому краю. '
          'Я сам применю нужный знак, начну с уровня центра и отражу профиль влево.'),
    'F': ('Напиши одно выражение Python, которое для любого данного i возвращает его уровень. '
          'Без присваивания. Разрешены целые числа, i, скобки, + - * // %, abs, min, max, '
          'список целых чисел с индексом в квадратных скобках.'),
}
TASKS = (
    'Гребень. В центре 20, на краях 10. От центра к каждому краю уровни строго убывают.',
    'Впадина. В центре 10, на краях 20. От центра к каждому краю уровни строго растут.',
)
RETRY = 'Проверка отклонила ответ. {}Верни исправленный ответ целиком в том же формате.'
FINAL = 'Проверено 11 секций, 33 детали. Профиль соблюдён, проход свободен, пара файлов сохранена.'
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
FNS = {'min': min, 'max': max, 'abs': abs}


class Reject(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def expression(node, i):
    if type(node) is ast.Constant and type(node.value) is int:
        value = node.value
    elif type(node) is ast.Name and node.id == 'i':
        value = i
    elif type(node) is ast.UnaryOp and type(node.op) in (ast.UAdd, ast.USub):
        value = expression(node.operand, i) * (-1 if type(node.op) is ast.USub else 1)
    elif type(node) is ast.BinOp and type(node.op) in OPS:
        a, b = expression(node.left, i), expression(node.right, i)
        if not b and type(node.op) in (ast.FloorDiv, ast.Mod):
            raise Reject('zero', f'При i={i} делитель равен нулю.')
        value = OPS[type(node.op)](a, b)
    elif (type(node) is ast.Call and type(node.func) is ast.Name and node.func.id in FNS
          and not node.keywords and (len(node.args)==1 if node.func.id=='abs' else len(node.args)>=2)):
        value = FNS[node.func.id](*(expression(a, i) for a in node.args))
    elif type(node) is ast.Subscript and type(node.value) is ast.List:
        xs = node.value.elts
        if not xs or not all(type(x) is ast.Constant and type(x.value) is int for x in xs):
            raise Reject('table', 'Нужен непустой список целых литералов.')
        idx = expression(node.slice, i)
        if not -len(xs) <= idx < len(xs):
            raise Reject('index', f'При i={i} индекс {idx} вне списка длины {len(xs)}.')
        value = expression(xs[idx], i)
    else:
        raise Reject('node', f'Недопустимый элемент выражения {type(node).__name__}.')
    if abs(value) > 1_000_000:
        raise Reject('range', f'При i={i} превышен предел вычисления 1000000 по модулю.')
    return value


def expand(t, jumps):
    sign, start = ((-1,20),(1,10))[t]
    right = list(accumulate((sign*x for x in jumps), initial=start))
    return right[:0:-1] + right


def universe(t):
    return {ds: expand(t,ds) for ds in product((1,2,3), repeat=5)
            if sum(ds)==10 and len(set(ds))>1}


def parse(t, fmt, text):
    raw = text.strip()
    if len(raw)>1024 or len(raw.splitlines())!=1:
        raise Reject('line', 'Нужна ровно одна непустая строка до 1024 знаков.')
    if fmt in ('L','J'):
        n = 11 if fmt=='L' else 5
        parts = raw.split()
        if len(parts)!=n:
            raise Reject('count', f'Получено полей {len(parts)}, нужно {n} через пробел.')
        for j, token in enumerate(parts,1):
            if not re.fullmatch(r'[+-]?[0-9]{1,6}', token):
                raise Reject('integer', f'В поле {j} ожидается целое число.')
        numbers = list(map(int,parts))
        return (numbers if fmt=='L' else expand(t,numbers)), False
    if fmt != 'F':
        raise ValueError(fmt)
    if '#' in raw:
        raise Reject('comment', 'Нужно выражение без комментария.')
    try:
        tree = ast.parse(raw, mode='eval')
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise Reject('expression', 'Ожидается одно выражение Python без присваивания.') from exc
    if sum(1 for _ in ast.walk(tree)) > 160:
        raise Reject('length', 'В выражении больше 160 узлов.')
    return [expression(tree.body, i) for i in range(-5,6)], any(
        type(node) is ast.Subscript for node in ast.walk(tree))


def check(t, h):
    start, end = ((20,10),(10,20))[t]
    for i, v in ((0,start), (-5,end), (5,end)):
        if h[5+i] != v:
            raise Reject('anchor', f'При i={i} уровень {h[5+i]}, требуется {v}.')
    for i in range(1,6):
        a, b = h[5-i], h[5+i]
        if a != b:
            raise Reject('symmetry', f'При i={-i} и {i} уровни {a} и {b} должны совпадать.')
    jumps = []
    for i in range(1,6):
        a, b = h[i+4:i+6]
        diff = (b-a) if t else (a-b)
        if diff not in (1,2,3):
            verb = 'рост' if t else 'спад'
            raise Reject('step', f'От i={i-1} до {i} уровни {a} и {b}, нужен {verb} на 1, 2 или 3.')
        jumps.append(diff)
    if len(set(jumps))<2:
        raise Reject('rhythm', f'У всех соседей одинаковый шаг {jumps[0]}, смени ритм.')


def assess(t, fmt, text):
    levels = None
    try:
        levels, table = parse(t,fmt,text)
        check(t,levels)
        assert levels in universe(t).values()
        return dict(ok=True, levels=levels, table=table)
    except Reject as exc:
        return dict(ok=False, levels=levels, code=exc.code, error=str(exc))


def nearby(t, levels):
    if levels is None:
        return dict(status='unreadable')
    feasible = []
    for candidate in universe(t).values():
        deltas = [abs(x-y) for x,y in zip(levels,candidate,strict=True)]
        if max(deltas)<=1 and sum(deltas)<=2:
            feasible.append((sum(deltas),candidate))
    if not feasible:
        return dict(status='outside')
    cost = min(x for x,_ in feasible)
    best = [v for x,v in feasible if x==cost]
    return dict(status='unique' if len(best)==1 else 'tie', cost=cost, count=len(best),
                proposal=best[0] if len(best)==1 else None)


def schedule():
    trials = list(product((0,1), SEEDS, FORMS))
    Random(90217).shuffle(trials)
    return trials


def signature():
    files = [HERE/p for p in ('profile_spec.py','profile_trial.py','spec.py','cycle.py','run.py','check.py')]
    files += [HERE.parent/p for p in ('PROFILE.md','fixtures.py','oracle.py',
                                      'results/cycle/input.json','results/gallery/input.json')]
    blob = {str(p.relative_to(HERE.parent)): sha256(p.read_bytes()).hexdigest() for p in files}
    return sha256(json.dumps(blob,sort_keys=True).encode()).hexdigest()


def requests(model):
    version = signature()
    for seq,(t, seed, fmt) in enumerate(schedule()):
        turns = [('system',RULES+CARDS[fmt]), ('user',TASKS[t])]
        retries = ('R0','R1') if seq%2==0 else ('R1','R0')
        for phase in ('first', *retries):
            history = turns
            if phase != 'first':
                hint = first['error']+' ' if phase=='R1' else ''
                history = turns+[('assistant',first['text']), ('user',RETRY.format(hint))]
            prompt = ''.join(f'<|im_start|>{k}\n{v}<|im_end|>\n' for k,v in history)
            row = yield dict(model=model, task=t, seed=seed, interface=fmt, phase=phase,
                             key=f'{t}-{seed}-{fmt}-{phase}', signature=version,
                             generation_seed=seed+(0 if phase=='first' else 10000),
                             prompt=prompt+'<|im_start|>assistant\n')
            if phase=='first':
                first = row
                if first['ok']:
                    break


def prefix(model, rows):
    iterator = requests(model)
    expected = next(iterator)
    groups = 0
    for row in rows:
        if not expected or not all(row[k]==v for k,v in expected.items()):
            raise ValueError(f"Out of order or altered: {row.get('key')}")
        assessment = assess(row['task'],row['interface'],row['text'])
        if not all(row[k]==v for k,v in assessment.items()):
            raise ValueError(f"Changed verdict: {row['key']}")
        if (row['total_tokens'] != row['prompt_tokens']+row['completion_tokens']
            or row['ok'] != ('evidence' in row) or row['ok'] != ('final_read_estimate' in row)
            or not row['ok'] and row['cli']):
            raise ValueError(f"Invalid evidence or tokens: {row['key']}")
        try:
            expected = iterator.send(row)
        except StopIteration:
            expected = None
        if not expected or expected['phase']=='first':
            groups += 1
    return groups, expected
