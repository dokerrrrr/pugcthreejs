"""Actual direct CLI conversations for 01 and 05, compared to a paid Python helper.
Only trusted, static fixture data is used to construct commands. No model text is run.
Run from the repository root after fixtures.py --hold.
"""
import json
import os
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

import tiktoken

from execute import execute
from fixtures import DATA, KIT, SRC, WORK, config, dump, read, file_sha
from fronts import split, modules
from oracle import inspect

STAGE = WORK / 'direct'
GUIDES = split((SRC/'guides.txt').read_text(),'## ')
CARD = ('Bash с pipefail, jq. pugc --json inspect base.json → data.project_sha256. '
        'compose base.json r --meshes kit.zip принимает {schema:1,base_sha256,operations,checks?}. '
        'Сначала preview, затем --out map.pugc --expect-pugc-sha256 HASH из data.pugc_sha256. '
        'verify map.pugc checks.json --meshes kit.zip или validate map.pugc. '
        'Проверить valid и pugc_sha256 квитанции. add с id, fields:{objectId,assembly,at_cm,scale}. '
        'array с axes:[{count,step_cm}].')
# Only harness instrumentation. Each CLI emits its own exact JSON on stdout.
TRACE = 'pugc() { command pugc "$@" | tee -a cli.jsonl; }\n'


def operations(task):
    if task=='01':
        xyz,nx,ny,dx,dy=[49700,50800,1064.84375],2,2,600,400
    else:
        xyz,nx,ny,dx,dy=[33000,48000,1058.59375],64,32,120,150
    rows=[dict(op='array',id='p',fields=dict(objectId=12088,assembly='a',at_cm=xyz),
               axes=[dict(count=ny,step_cm=[0,dy,0]),dict(count=nx,step_cm=[dx,0,0])])]
    if task=='01':
        rows.append(dict(op='add',id='c',fields=dict(objectId=13001,assembly='a',
                         at_cm=[49650,51250,1376.29385],scale=[.7,.5,1])))
    return rows


def run_cli(task,path,auto):
    transcript=[]
    def agent(command):
        p=subprocess.run(['bash','-euo','pipefail','-c',TRACE+command],cwd=path,
                         capture_output=True,text=True,timeout=60)
        assert p.returncode==0,(command,p.stdout[:500],p.stderr)
        assert not p.stderr,p.stderr
        transcript.append(dict(out=command,incoming=p.stdout))
        return p.stdout.strip()
    check=('pugc --json verify map.pugc checks.json --meshes kit.zip | jq -er .data.pugc_sha256'
           if task=='01' else 'pugc --json validate map.pugc | jq -e .data.valid')
    rev='pugc --json inspect base.json | jq -er .data.project_sha256'
    preview='pugc --json compose base.json r --meshes kit.zip'
    get=' | jq -er .data.pugc_sha256'
    show=" | jq -ec '.data|[.instances,.changes,.pugc_sha256[:12]]'"
    receipt='jq -er .pugc_sha256 map.pugc.json'
    opts=read(path/'checks.json') if task=='01' else {}
    def recipe(h):
        v=dict(schema=1,base_sha256=h,operations=operations(task))
        v.update(opts)
        return json.dumps(v,separators=(',',':'))
    if auto:
        # Hash substitution happens inside one shell action. No value from the
        # full CLI JSON crosses the model boundary unless printed here.
        final=('test "$h" = "$('+check+')"'
               if task=='01' else check+' >/dev/null')
        agent('\n'.join(['b=$('+rev+')','cat >r <<EOF',recipe('$b'),'EOF',
                          'h=$('+preview+get+')',preview+' --out map.pugc --expect-pugc-sha256 "$h"'+show,
                          final,'test "$h" = "$('+receipt+')"']))
    else:
        b=agent(rev)
        h=agent("echo '"+recipe(b)+"' >r\n"+preview+get)
        answer=json.loads(agent(preview+' --out map.pugc --expect-pugc-sha256 '+h+show+'\n'+check+'\n'+receipt).splitlines()[0])
        emitted=transcript[-1]['incoming'].splitlines()[1:]
        assert emitted==[h if task=='01' else 'true',h] and answer[-1]==h[:12]
    raw=(path/'cli.jsonl').read_text()
    rows=[json.loads(line) for line in raw.splitlines()]
    assert len(rows)==4 and all(x['exit_code']==0 for x in rows)
    assert read(path/'r')['base_sha256']==file_sha(path/'base.json')
    assert rows[1]['data']['pugc_sha256']==rows[2]['data']['pugc_sha256']==file_sha(path/'map.pugc')
    return transcript,len(rows),len(raw.encode())


def once(t,fmt,folder):
    if fmt=='B':
        path,log=execute(t,fmt,folder)
        assert log['code']==0,log['reply']
        # Tokenize as separate messages exactly as the frozen benchmark does.
        script=log['body']
        frags=[s for k,s in modules().items() if k in {'main','save',*log['keys']}]
        chat=[dict(out=log['action'],incoming=log['reply'])]
        sec=log['seconds']
        calls=len(log['events'])
        raw=sum(c['received'] for c in log['events'])
    else:
        import shutil
        path=folder/f'{fmt}-{t}'
        shutil.copytree(DATA/t,path)
        os.symlink(KIT,path/'kit.zip')
        frags=[]
        script=''
        start=perf_counter()
        chat,calls,raw=run_cli(t,path,fmt=='shell')
        sec=perf_counter()-start
    start=perf_counter()
    facts=inspect(t,path)['map']
    audit=perf_counter()-start
    note=dict(brief=(path/'brief.txt').read_text(),shared=GUIDES['shared'][1],
              guide=GUIDES['B'][1] if fmt=='B' else CARD,steps=chat,source=script,
              helpers=frags,audit='audit ok')
    counts={}
    for name in ('o200k_base','cl100k_base'):
        enc=tiktoken.get_encoding(name)
        tok=lambda s:len(enc.encode_ordinary(s))
        inputs=tok(note['brief'])+tok(note['audit'])+sum(tok(x['incoming']) for x in chat)
        outputs=tok(script)+sum(tok(x['out']) for x in chat)
        guide=tok(note['guide'])+tok(note['shared'])
        helper=sum(map(tok,frags))
        counts[name]=dict(guide=guide,helper=helper,warm_in=inputs,warm_out=outputs,
                          cold_in=inputs+guide,cold_out=outputs+helper,cold=inputs+outputs+guide+helper,
                          warm=inputs+outputs,returned=sum(tok(x['incoming']) for x in chat))
    return dict(fmt=fmt,task=t,calls=len(chat),internal_calls=calls,raw_bytes=raw,seconds=round(sec,5),
                audit_s=round(audit,5),evidence=facts,counts=counts),note


def main():
    config()
    STAGE.mkdir(exist_ok=True,parents=True)
    ref=SRC/'results/matched'
    frozen=[json.loads(s) for s in (ref/'events.jsonl').read_text().splitlines()]
    rows=[]
    messages={}
    methods=['direct','shell','B']
    for r in range(3):
        for t in ('01','05'):
            shift=(r+int(t))%3
            for k in methods[shift:]+methods[:shift]:
                with TemporaryDirectory(dir=STAGE) as tmp:
                    rec,msg=once(t,k,Path(tmp))
                k0=k+'-'+t
                assert messages.setdefault(k0,msg)==msg
                expected=next(a for a in frozen if a['fmt']=='B' and a['task']==t)
                assert rec['evidence']['geometry']==expected['evidence']['map']['geometry']
                rows.append(dict(rep=r,**rec))
                print(r,k0,rec['counts']['o200k_base']['cold'],rec['counts']['o200k_base']['warm'],flush=True)
    stats={}
    for t in ('01','05'):
        for k in methods:
            chosen=[x for x in rows if x['task']==t and x['fmt']==k]
            assert len({a['evidence']['sha'] for a in chosen})==1
            sec=[x['seconds'] for x in chosen]
            stats[k+'-'+t]=dict(**chosen[0]['counts'],median=median(sec),min=min(sec),max=max(sec))
    for enc in ('o200k_base','cl100k_base'):
        for k in methods:
            a,b=[messages[k+'-'+t] for t in ('01','05')]
            pieces={*a['helpers'],*b['helpers'],a['shared'],a['guide']}
            training=sum(len(tiktoken.get_encoding(enc).encode_ordinary(x)) for x in pieces)
            stats.setdefault('pair',{}).setdefault(enc,{})[k]=training+sum(
                stats[k+'-'+t][enc]['warm'] for t in ('01','05'))
    dump(STAGE/'messages.json',messages)
    dump(STAGE/'summary.json',stats)
    (STAGE/'events.jsonl').write_text(''.join(json.dumps(x,separators=(',',':'))+'\n' for x in rows))


if __name__=='__main__':
    main()
