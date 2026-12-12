"""Three experimental front ends plus an installed-CLI reference.

Only checked-in programs run here. This lab is NOT an isolation boundary.
See live/check.py for the separate model response interpreters.
"""
from __future__ import annotations

import ast
from collections import Counter
import json
import math
from pathlib import Path
import re
import sqlite3

SRC=Path(__file__).resolve().parent
PROG=SRC/'programs'
NAMES={'B':'python','P':'python','D':'rows','Q':'sql','H':'hybrid'}


def split(source,sep):
    parts={}
    for block in ('\n'+source).split('\n'+sep)[1:]:
        head,body=block.split('\n',1)
        name,*features=head.split()
        parts[name]=(features,body.rstrip()+'\n')
    return parts


def modules():
    return {k:s for k,(_,s) in split((PROG/'baseline.py').read_text(),'# @').items()}


def solution(t,fmt):
    path=SRC/'hold' if t.startswith('H') else PROG
    name=NAMES[fmt]
    return split((path/(name+'.txt')).read_text(),'## ')[t]


def setup(keys):
    return ''.join(v for k,v in modules().items() if k in {'main','save',*keys})


def environment(directory,program):
    # Preload only general-purpose features, never an exercise-specific program.
    keys=['a','u','lid','rows','foot','fit','grid']
    if not (directory/'base.json').exists():
        keys+=['import']
    if (directory/'sheet.json').exists():
        keys+=['sheet']
    if (directory/'checks.json').exists():
        keys+=['hit']
    env={'__name__':'__map__'}
    exec(compile(setup(keys),'<library>','exec'),env)
    return env


def formula(s,env):
    """Restricted arithmetic formulas for the row prototype. Trusted local sources only."""
    tree=ast.parse(s,mode='eval')
    allowed=(ast.Expression,ast.Constant,ast.Name,ast.Load,ast.BinOp,ast.UnaryOp,ast.BoolOp,
             ast.Compare,ast.Call,ast.operator,ast.unaryop,ast.cmpop,ast.boolop,ast.IfExp)
    for n in ast.walk(tree):
        if not isinstance(n,allowed) or isinstance(n,ast.Call) and not isinstance(n.func,ast.Name):
            raise ValueError('Unsupported expression: '+s)
    return eval(compile(tree,'<row>','eval'),{'__builtins__':{}},env)


def rows_program(s,api):
    data=api['rows']
    hist=Counter(item[3] for item in data)
    scope={k:v for k,v in api.items() if k in vars(math) or k in ('foot','hit') or
           (k[0].isupper() and isinstance(v,(int,float)))}
    scope.update(abs=abs,round=round,min=min,max=max,freq=lambda y:hist[y],
                 nearest=lambda y,n:min((j for j in hist if hist[j]>=n),key=lambda j:abs(j-y)),
                 maxY=lambda m:max(y for k,oid,x,y,z in data if m==oid))
    table=[dict(zip(('k','m','x','y','z','r'),row),i=i) for i,row in enumerate(api.get('sheet',[]))]
    records=[dict(k=k,m=m,x=x,y=y,z=z,i=i) for i,(k,m,x,y,z) in enumerate(data)]

    class StopBlock(Exception):
        pass

    def execute(text,env):
        lines=[line.rstrip() for line in text.splitlines() if line.strip()]
        def block(start,end,e):
            while start<end:
                raw=lines[start]
                op=raw.strip()
                indent=len(raw)-len(op)
                start+=1
                if re.fullmatch(r'@[a-z_]+',op) and op not in ('@rows','@sheet'):
                    execute(Path(op[1:]+'.rows').read_text(),e)
                    continue
                if op[0] in '*?@':
                    j=start
                    while j<end and len(lines[j])-len(lines[j].lstrip())>indent:
                        j+=1
                    if j==start:
                        raise ValueError('Indent a block after '+op)
                    if op.startswith('*'):
                        var,values=op[1:].split(maxsplit=1)
                        it=([formula(v,e) for v in values.split(',')] if ',' in values
                            else range(formula(values,e)))
                        items=[{var:v} for v in it]
                    elif op.startswith('?'):
                        items=[{}] if formula(op[1:],e) else []
                    else:
                        items={'@rows':records,'@sheet':table}[op]
                    for item in items:
                        block(start,j,{**e,**item})
                    start=j
                elif op=='stop':
                    raise StopBlock()
                elif op[0]=='!':
                    api['save'](op[1:] or 'map')
                elif op=='~':
                    api['ops'].clear()
                elif re.match(r'^\w+=',op):
                    var,expr=op.split('=',1)
                    e[var]=formula(expr,e)
                else:
                    key,*fields=op.split()
                    fun={'^':'lid','+':'fit','%':'grid','=':'u'}.get(key[0],'a')
                    if fun!='a':
                        key=key[1:]
                    key=re.sub(r'\{(\w+)\}',lambda m:str(e[m[1]]),key)
                    api[fun](key,*(formula(f,e) for f in fields))
        # 'stop' finishes the top-level search and continues with the next statement.
        start=0
        for j in range(1,len(lines)+1):
            if j==len(lines) or not lines[j][0].isspace():
                try: block(start,j,env)
                except StopBlock: pass
                start=j
    execute(s,scope)


def sql_program(s,api):
    """Persistent local table with a writable centered-panel view and scalar geometry UDFs."""
    db=sqlite3.connect('model.sqlite')
    db.executescript("""
        create table p(id text primary key not null,oid int,x real,y real,z real,
          yaw real default 0,sx real default 1,sy real default 1,sz real default 1);
        create table seq(i integer primary key);
        create table sheet(id,oid,x,y,z,yaw);
        create table fit(k,x,y,z,w,d,h);
        create view cap(k,x,y,z,w,d,r) as select null,null,null,null,null,null,null where 0;
        create trigger putcap instead of insert on cap begin
        insert into p values(new.k,13001,new.x-(new.w*cos(radians(new.r))+new.d*sin(radians(new.r)))/2,
          new.y+(new.d*cos(radians(new.r))-new.w*sin(radians(new.r)))/2,new.z,new.r,
          round(new.w/1000.0,2),round(new.d/1000.0,2),1);
        end;
    """)
    db.executemany('insert into seq values(?)',((i,) for i in range(3000)))
    db.executemany('insert into sheet values(?,?,?,?,?,?)',api.get('sheet',[]))
    site=dict(o=api['X'],b=api['Y'],g=api['Z'],h=api['H'])
    site.update({k:v for k,v in api.items() if k.startswith('P_')})
    db.execute('create table site('+','.join(site)+')')
    db.execute('insert into site values('+','.join('?'*len(site))+')',tuple(site.values()))
    db.create_function('foot',3,api['foot'])
    if 'hit' in api: db.create_function('hit',4,api['hit'])
    originals={}
    for p in api['load'](api['base'])['instances']:
        tr=p['spawnTransform']
        r=tr['rotation']
        if abs(r['x'])+abs(r['y'])>1e-8: raise ValueError('Yaw only')
        v=(p['id'],p['objectId'],*(tr['translation'][k] for k in 'xyz'),
           math.degrees(2*math.atan2(r['z'],r['w'])),*(tr['scale3D'][k] for k in 'xyz'))
        originals[v[0]]=v
        db.execute('insert into p values(?,?,?,?,?,?,?,?,?)',v)
    buf=''
    for line in s.splitlines():
        if not line.startswith('!'):
            buf+=line+'\n'
            continue
        db.executescript(buf)
        db.commit()
        buf=''
        api['ops'].clear()
        for row in db.execute('select * from p order by rowid'):
            k=row[0]
            if k not in originals:
                api['a'](*row)
            elif row!=originals[k]:
                assert row[1]==originals[k][1] and row[5]==originals[k][5]
                api['u'](k,*row[2:5])
                if row[6:]!=originals[k][6:]:
                    api['ops'][-1]['fields']['scale']=list(row[6:])
        for row in db.execute('select * from fit'):
            api['fit'](*row)
        api['save'](line[1:] or 'map')
    if buf.strip(): raise ValueError('Missing !')
    db.close()


def run(fmt,body):
    if fmt=='B':
        exec(compile(body,'build.py','exec'),{'__name__':'__main__'})
        return
    api=environment(Path.cwd(),body)
    if fmt=='P':
        exec(compile(body,'scene.py','exec'),api)
    elif fmt=='H':
        from hybrid import execute
        execute(body,api)
    elif fmt=='D':
        rows_program(body,api)
    elif fmt=='Q':
        sql_program(body,api)
    else:
        raise ValueError(fmt)
