"""Experiment-only inputs. No new syntax is registered with pugc."""
from copy import deepcopy
import json
from math import isfinite

ORIGINAL = [
 ["p0",16052,[50071,51091,1200],12],["p1",12005,[50254,51120,1200],1],
 ["p2",13003,[50517,51050,1200],36],["p3",16052,[50700,51198,1200],47],
 ["p4",12005,[50718,51370,1200],-8],["p5",13003,[50770,51521,1200],-25],
 ["p6",16052,[50626,51757,1200],76],["p7",12005,[50498,51910,1200],5],
 ["p8",13003,[50337,51907,1200],-47],["p9",16052,[50120,51731,1200],11],
 ["p10",12005,[50075,51415,1200],93],["p11",13003,[50304,51508,1200],126]]
COLS = ["id","objectId","at_cm","yaw_deg","scale"]
PYTHON_SOURCE = 'ops=[dict(op="add",id=i,fields=dict(assembly="Двор",objectId=o,at_cm=p,yaw_deg=y,scale=s)) for i,o,p,y,s in ROWS]'
ORIGINAL_SOURCE = 'ops=[dict(op="add",id=i,fields=dict(assembly="Court",objectId=o,at_cm=p,yaw_deg=y)) for i,o,p,y in ROWS]'
TEACH = {"table": 'Use one add_rows object: defaults supplies assembly; columns names each field once; every row matches columns in order. IDs must be unique. Fix the indicated row/column; use ordinary update for a later single-ID edit.',
         "python": 'The prepared Python entry accepts rows [id,objectId,at_cm,yaw_deg,scale] with assembly Двор. Entries become ordinary add operations. Fix the indicated row/column; use ordinary update for a later single-ID edit.'}

def mini(v):return json.dumps(v,ensure_ascii=False,separators=(",",":"),allow_nan=False)

class BadRow(ValueError):
    def __init__(self,row,column,code):
        self.diagnostic={"row":row,"column":column,"code":code}
        super().__init__(mini(self.diagnostic))

def rows(n):
    if n not in (12,48):raise ValueError("Only frozen 12/48 cases")
    scales=[[1.1,1,1],[1,1.2,1],[.9,1,1.1],[1,1.1,.9],[1.2,.9,1],[1,1,1.2],
            [.8,1.1,1],[1,1,.9],[1.1,.8,1],[1,1.3,1],[.9,1,1.2],[1.2,1,.8]]
    src=[[*deepcopy(r),s] for r,s in zip(ORIGINAL,scales)]
    for i in range(12,n):
        src.append([f"p{i}",[16052,12005,13003][i%3],[50000+i*137%1300,51000+i*211%2000,1200],
                    [-47,11,93,126,5,-25,76,1,36,47,-8,12][i%12],
                    [round(1+(i%3)*.1,2),round(1-(i%2)*.1,2),round(1+(i%4)*.05,2)]])
    return src

def table_payload(values):
    return mini([{"op":"add_rows","defaults":{"assembly":"Двор"},"columns":COLS,"rows":values}])

def numeric(x):
    try:return type(x) in (int,float) and isfinite(x)
    except OverflowError:return False

def validate_ops(ops):
    used=set()
    for index,op in enumerate(ops):
        key=op["id"];fields=op["fields"]
        if not isinstance(key,str) or not key or key in used: raise BadRow(index,"id","invalid_or_duplicate_id")
        used.add(key)
        if not isinstance(fields["assembly"],str) or not fields["assembly"]:raise BadRow(index,"assembly","nonempty_string")
        if type(fields["objectId"]) is not int: raise BadRow(index,"objectId","integer_required")
        for c in ("at_cm","scale"):
            v=fields[c]
            if not isinstance(v,list) or len(v)!=3 or not all(numeric(x) for x in v):
                raise BadRow(index,c,"three_finite_numbers")
        if not numeric(fields["yaw_deg"]): raise BadRow(index,"yaw_deg","finite_number")
    return ops

def _pairs(pairs):
    obj={}
    for k,v in pairs:
        if k in obj:raise BadRow(None,k,"duplicate_key")
        obj[k]=v
    return obj

def lower_table(text):
    """Read the actual proposed object: columns map by name, not fixed tuple order."""
    data=json.loads(text,object_pairs_hook=_pairs)
    if not isinstance(data,list) or len(data)!=1 or not isinstance(data[0],dict):raise BadRow(None,"op","expected_one_table")
    o=data[0]
    if set(o)!={"op","defaults","columns","rows"} or o["op"]!="add_rows":raise BadRow(None,"op","invalid_table")
    cols,defaults,rs=o["columns"],o["defaults"],o["rows"]
    if not isinstance(cols,list) or any(not isinstance(c,str) for c in cols) or len(set(cols))!=len(cols):
        raise BadRow(None,"columns","duplicate_or_invalid_column")
    if not isinstance(defaults,dict) or set(defaults).intersection(cols):raise BadRow(None,"defaults","field_conflict")
    if set(cols)|set(defaults)!=set(COLS)|{"assembly"} or "id" not in cols:raise BadRow(None,"columns","unknown_or_missing")
    if not isinstance(rs,list) or len(rs)>10000:raise BadRow(None,"rows","invalid_rows")
    ops=[]
    for i,row in enumerate(rs):
        if not isinstance(row,list) or len(row)!=len(cols):raise BadRow(i,"row","wrong_length")
        f={**defaults,**dict(zip(cols,row))};key=f.pop("id")
        ops.append({"op":"add","id":key,"fields":f})
    return validate_ops(ops)

def lower_python(text):
    """Independent, ordinary prepared Python comprehension. Never execute supplied source."""
    rs=json.loads(text)
    if not isinstance(rs,list) or len(rs)>10000:raise BadRow(None,"rows","invalid_rows")
    for i,row in enumerate(rs):
        if not isinstance(row,list) or len(row)!=5:raise BadRow(i,"row","wrong_length")
    ops=[dict(op="add",id=i,fields=dict(assembly="Двор",objectId=o,at_cm=p,yaw_deg=y,scale=s)) for i,o,p,y,s in rs]
    return validate_ops(ops)
