"""Post-hoc prices of actual partial-probe text, without fabricating a complete interaction."""
import argparse
import ast
import hashlib
import json
from pathlib import Path

import tiktoken

SRC=Path(__file__).resolve().parent
ROOT=SRC.parent
MEDIA=SRC/'media/tide'


def extract(path,names=None):
    source=path.read_text()
    if names is not None:
        nodes={n.name:n for n in ast.parse(source).body if isinstance(n,(ast.ClassDef,ast.FunctionDef))}
        assert all(name in nodes for name in names)
        lines=source.splitlines(keepends=True)
        first,last=nodes[names[0]],nodes[names[-1]]
        assert [k for k,v in nodes.items() if first.lineno<=v.lineno<=last.lineno]==names
        source=''.join(lines[first.lineno-1:last.end_lineno])
    return source


def prices():
    costs={}
    encs={name:tiktoken.get_encoding(name) for name in ('o200k_base','cl100k_base')}
    def record(name,path,names=None):
        source=extract(path,names)
        costs[name]=dict(file=str(path.relative_to(ROOT)),definitions=names,
                         bytes=len(source.encode()),sha256=hashlib.sha256(source.encode()).hexdigest(),
                         **{k:len(enc.encode_ordinary(source)) for k,enc in encs.items()})
    record('graph_engine',SRC/'graph_probe.py',['Graph'])
    record('graph_definition',SRC/'graph_probe.py',
           ['bays','edges','columns','tops','seats','assemble','build'])
    record('continuous',SRC/'constraints_probe.py',['frame'])
    record('integer',SRC/'constraints_probe.py',['discrete'])
    record('pixel_test',SRC/'sight.py',['run'])
    record('free_design',SRC/'programs/tide.py')
    for k in ('checks','initial-failure','verification','views','sight','site','light','map.pugc'):
        record('tide_'+k,MEDIA/(k+'.json'))
    return costs


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,default=ROOT/'work/fragment-cost.json')
    args=p.parse_args()
    data=prices()
    args.out.parent.mkdir(exist_ok=True,parents=True)
    args.out.write_text(json.dumps(data,indent=2)+'\n')
    for key,r in data.items():
        print(key,r['o200k_base'],r['cl100k_base'])
