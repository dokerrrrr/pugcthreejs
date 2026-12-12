"""Scheduling, input materialization, messages, timings. Timed runs never reuse old outputs."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter

from fixtures import DATA,KIT,SRC,WORK,config,read,dump
from fronts import solution,setup,modules


def prepare(t,fmt,parent):
    config()
    folder=parent/f'{fmt}-{t}'
    if folder.exists(): shutil.rmtree(folder)
    shutil.copytree(DATA/t,folder)
    os.symlink(KIT,folder/'kit.zip')
    keys,body=solution(t,fmt)
    actions={'B':'python build.py','P':'lab python scene.py','D':'lab rows scene.rows','Q':'lab sql scene.sql','H':'lab scene.py'}
    action=actions[fmt]
    # Agent chooses the snapshot. This explicit command is charged in each interface.
    choice={'10':'B.json'}.get(t)
    if t=='07' and fmt=='Q': choice='current.json'
    if choice:
        action='cp '+choice+' base.json\n'+action
        shutil.copyfile(folder/choice,folder/'base.json')
    if fmt=='B':
        code=setup(keys)+'\n'+body
        (folder/'build.py').write_text(code)
    else:
        code=body
    dump(folder/'command.json',dict(fmt=fmt,body=code))
    return folder,dict(action=action,body=body,keys=keys,brief=(folder/'brief.txt').read_text())


def execute(t,fmt,parent):
    folder,spec=prepare(t,fmt,parent)
    start=perf_counter()
    proc=subprocess.run([sys.executable,'-B',SRC/'worker.py'],capture_output=True,text=True,
                        cwd=folder,timeout=160)
    seconds=perf_counter()-start
    log=read(folder/'events.json') if (folder/'events.json').exists() else []
    (folder/'stdout.log').write_text(proc.stdout)
    if proc.returncode:
        (folder/'stderr.log').write_text(proc.stderr)
    return folder,dict(**spec,seconds=round(seconds,5),events=log,reply=proc.stdout+proc.stderr,
                      code=proc.returncode)


if __name__=='__main__':
    cases=sys.argv[1:] or list(read(SRC/'briefs.json'))
    for t in cases:
        for fmt in os.getenv('FRONTS','BPDQ'):
            path,r=execute(t,fmt,WORK/'smoke')
            print(t,fmt,r['code'],r['seconds'],r['reply'][:70] if not r['code'] else r['reply'][-350:],flush=True)
