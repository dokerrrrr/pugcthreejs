"""Small data interpreters. No eval/exec of model code. Only the test harness writes output."""
from __future__ import annotations

import ast
import hashlib
import json
import math
import operator
import re
import sqlite3
import subprocess
from pathlib import Path

from pugc_toolkit.game_space import transform_cm
from pugc_toolkit.pugc_codec import read_game

from spec import fixtures

BIN = {ast.Add:operator.add, ast.Sub:operator.sub, ast.Mult:operator.mul, ast.Div:operator.truediv,
       ast.FloorDiv:operator.floordiv, ast.Mod:operator.mod}


def expr(node, env):
    if isinstance(node, ast.Constant) and type(node.value) in (int,float,str):
        return node.value
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.JoinedStr):
        return ''.join(str(expr(v,env)) for v in node.values)
    if isinstance(node, ast.FormattedValue) and node.format_spec is None:
        return expr(node.value,env)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd,ast.USub)):
        return (-1 if isinstance(node.op,ast.USub) else 1)*float(expr(node.operand,env))
    if isinstance(node, ast.BinOp) and type(node.op) in BIN:
        x,y = expr(node.left,env),expr(node.right,env)
        if all(type(n) in (int,float) and abs(n) < 10**8 for n in (x,y)):
            return BIN[type(node.op)](x,y)
    raise ValueError('Use only numbers, strings, loop variables and arithmetic')


def add(name,oid,x,y,z,yaw=0,sx=1,sy=1,sz=1):
    return dict(op='add',id=name,fields=dict(objectId=oid,at_cm=[x,y,z],yaw_deg=yaw,scale=[sx,sy,sz]))


def update(name,x,y,z):
    return dict(op='update',id=name,fields={'at_cm':[x,y,z]})


def parse_py(stmts,env=None,depth=0):
    if depth>2:
        raise ValueError('Loop nesting >2')
    env=env or {}
    for stmt in stmts:
        if isinstance(stmt,ast.For) and isinstance(stmt.target,ast.Name) and not stmt.orelse:
            c=stmt.iter
            if isinstance(c,ast.Call) and isinstance(c.func,ast.Name) and c.func.id=='range' and not c.keywords:
                it=range(*(expr(x,env) for x in c.args))
                if len(it)>16:
                    raise ValueError('Range >16')
                for i in it:
                    yield from parse_py(stmt.body,{**env,stmt.target.id:i},depth+1)
                continue
        if isinstance(stmt,ast.Expr) and isinstance(stmt.value,ast.Call):
            call=stmt.value
            if isinstance(call.func,ast.Name) and call.func.id in ('a','u') and not call.keywords:
                yield (add if call.func.id=='a' else update)(*(expr(arg,env) for arg in call.args))
                continue
        raise ValueError('Use only positional a/u calls and for/range loops')


def parse_rows(s):
    for line in s.splitlines():
        if not line.strip():
            continue
        prefix,sep,body=line.partition('|')
        n=int(prefix) if sep else 1
        if not 1<=n<=32:
            raise ValueError('Invalid count')
        ident,*rest=(body if sep else line).split()
        terms=[ast.parse(v,mode='eval').body for v in rest]
        for i in range(n):
            vals=[expr(v,{'i':i}) for v in terms]
            key=ident.replace('{i}',str(i))
            yield update(key[1:],*vals) if key.startswith('=') else add(key,*vals)


def sqlops(s,start):
    db=sqlite3.connect(':memory:')
    db.executescript("""CREATE TABLE p(id TEXT PRIMARY KEY NOT NULL,oid INTEGER,x REAL,y REAL,z REAL,
                        yaw REAL DEFAULT 0,sx REAL DEFAULT 1,sy REAL DEFAULT 1,sz REAL DEFAULT 1);
                        CREATE TABLE seq(i INTEGER);""")
    db.executemany('INSERT INTO seq VALUES(?)',[(i,) for i in range(100)])
    db.executemany('INSERT INTO p VALUES(?,?,?,?,?,?,?,?,?)',start)
    db.commit()
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8192)
    db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 8192)
    db.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 16)
    def allow(action,table,col,*_):
        ok=(action==sqlite3.SQLITE_SELECT or
            action==sqlite3.SQLITE_READ and table in ('p','seq') or
            action in (sqlite3.SQLITE_INSERT,sqlite3.SQLITE_UPDATE) and table=='p' or
            action==sqlite3.SQLITE_FUNCTION and col in ('round','abs','sin','cos'))
        return sqlite3.SQLITE_OK if ok else sqlite3.SQLITE_DENY
    db.set_authorizer(allow)
    db.set_progress_handler(lambda: 1,10000)
    db.executescript(s)
    rows=list(db.execute('SELECT * FROM p ORDER BY rowid LIMIT 33'))
    db.close()
    original={r[0]:r for r in start}
    for row in rows:
        name=row[0]
        if name not in original:
            yield add(*row)
        elif row!=original[name]:
            if row[1]!=original[name][1] or row[5:]!=original[name][5:]:
                raise ValueError('Only xyz edits allowed')
            yield update(name,*row[2:5])


def parse(fmt,s,start):
    fence=re.fullmatch(r'`{3}[^\n]*\n(.*?)\n?`{3}',s.strip(),re.S)
    if fence:
        s=fence.group(1)
    if fmt=='B':
        ops=json.loads(s)
    elif fmt=='P':
        ops=list(parse_py(ast.parse(s).body))
    elif fmt=='D':
        ops=list(parse_rows(s))
    else:
        ops=list(sqlops(s,start))
    if not isinstance(ops,list) or not 1<=len(ops)<=32:
        raise ValueError('Expected 1..32 operations')
    for op in ops:
        if not isinstance(op,dict) or op.get('op') not in ('add','update','array'):
            raise ValueError('Expected add/update/array')
        f=op.get('fields',{})
        if set(f)-{'objectId','at_cm','scale','yaw_deg'} or 'objectId' in f and f['objectId'] not in (12088,16052):
            raise ValueError('Unsupported field or object')
        if op["op"] in ("add","array"):
            f["assembly"]="test"  # implicit for every card, including native JSON
        if op['op']=='array' and not 1<=math.prod(ax['count'] for ax in op['axes'])<=32:
            raise ValueError('Invalid repeat')
    return ops


def prepare(path:Path,cases=fixtures):
    path.mkdir(parents=True,exist_ok=True)
    if not (path/'empty.json').exists():
        subprocess.run(['pugc','--json','init','empty.json','--name','Experiment'],cwd=path,
                       capture_output=True,check=True)
    for t in range(6):
        obj=json.loads((path/'empty.json').read_text())
        for k in ['createTime','lastModifiedTime']:
            obj['game']['editFileData'][k]=1700000000
        obj['instances']=[dict(id=k,objectId=m,zone='near',assembly='test',
                               spawnTransform=transform_cm([x,y,z],a,[sx,sy,sz]))
                          for k,m,x,y,z,a,sx,sy,sz in cases(t)[0]]
        (path/f'{t}.json').write_text(json.dumps(obj,ensure_ascii=False))


def verify(fmt,s,t,path,cases=fixtures,parser=parse):
    calls=0
    try:
        start,expected=cases(t)
        ops=parser(fmt,s,start)
        digest=hashlib.sha256((path/f'{t}.json').read_bytes()).hexdigest()
        request=dict(schema=1,base_sha256=digest,operations=ops)
        calls+=1
        proc=subprocess.run(['pugc','--json','compose',f'{t}.json','-','--out','candidate.pugc'],
                            cwd=path,input=json.dumps(request,allow_nan=False),text=True,
                            capture_output=True,timeout=12)
        res=json.loads(proc.stdout)
        if proc.returncode:
            raise ValueError(res['diagnostics'][0]['message'])
        file=path/'candidate.pugc'
        receipt=json.loads((path/'candidate.pugc.json').read_text())
        sha=hashlib.sha256(file.read_bytes()).hexdigest()
        if sha!=receipt['pugc_sha256'] or sha!=res['data']['pugc_sha256']:
            raise RuntimeError('Pair mismatch')
        raw=read_game(file)
        objects=raw.pop('objects')
        if raw!=json.loads((path/f'{t}.json').read_text())['game']:
            raise RuntimeError('Unexpected metadata change')
        if len(objects)!=len(expected):
            raise ValueError(f'Got {len(objects)} placements, need {len(expected)}')
        def values(oid,tr):
            q=tr['rotation']
            return (oid,*(round(tr['translation'][k],4) for k in 'xyz'),
                    round(abs(q['w']),5),round(abs(q['z']),5),round(q['w']*q['z'],5),
                    *(round(tr['scale3D'][k],5) for k in 'xyz'))
        actual=[values(obj['objectId'],obj['spawnTransform']) for obj in objects]
        target=[values(m,transform_cm([x,y,z],a,[sx,sy,sz])) for _,m,x,y,z,a,sx,sy,sz in expected]
        if start:
            if [i['id'] for i in receipt['instances']]!=[x[0] for x in start] or actual!=target:
                raise ValueError('Wrong position or change to an unaffected placement')
        elif sorted(actual)!=sorted(target):
            raise ValueError('Check object IDs, positions, yaw and scales')
        return dict(ok=True,sha=sha,calls=calls)
    except (ValueError,TypeError,KeyError,SyntaxError,OverflowError,ZeroDivisionError,sqlite3.Error,
            AttributeError,IndexError,RecursionError) as e:
        return dict(ok=False,error=str(e)[:145],calls=calls)
