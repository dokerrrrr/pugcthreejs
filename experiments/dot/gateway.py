"""Blind participant gateway. Run with project venv from any directory. ASCII participant IDs A..E."""
from pathlib import Path
import argparse, hashlib, json, os, sys, time
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parents[2]
os.environ['PATH']=str(Path(sys.executable).parent)+os.pathsep+os.environ.get('PATH','')
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
os.environ['PUGCTHREEJS_ASSET_DIR']=str(ROOT/'assets')
sys.path[:0]=[str(ROOT/'experiments/live'),str(ROOT/'experiments'),str(ROOT)]
import cycle as cy
from fixtures import KIT,DATA,read,dump
SRC=Path(__file__).parent
WORK=ROOT/'work/dot'
DATA0=read(ROOT/'experiments/results/cycle/input.json')
SUB='ABCDE'
def details(who, case):
    if who not in SUB or len(who)!=1:raise ValueError('unknown participant')
    if case not in ('X','Y','XE','YE','O','L','W'):raise ValueError('unknown phase')
    ii=SUB.index(who)
    orig=SUB[(ii-1)%5] if case in ('XE','YE','L','W') else who
    t=int(case.startswith('Y'))
    fmt=('BPQGH' if case[0] not in 'XY' else ('DHSBP' if t else 'BPDHS'))[SUB.index(orig)]
    return orig,t,fmt,WORK/(case[0] if case[0] in 'XY' else 'O')/orig
def square_card(case, t, f, folder):
    phase='edit' if case.endswith('E') else 'design'
    if phase=='edit':
        eng=cy.Engine(DATA0,folder)
        plans=read(folder/'plans.json')
    else:eng=plans=None
    return '\n'.join(cy.challenge(DATA0,t,1301,f,phase,eng,plans))
def main():
    if len(sys.argv)!=4:raise SystemExit('card|submit|grade WHO X|Y|XE|YE|O|L|W')
    action,who,case=sys.argv[1:]
    o,t,f,d=details(who,case)
    if case[0] in 'XY':
        prompt=square_card(case,t,f,d)
    else:
        from garden import garden_card
        prompt=garden_card(case,f,d)
    if action=='card':
        print(prompt);return
    if action not in ('submit','grade'): raise ValueError(action)
    d.mkdir(parents=True,exist_ok=True)
    q=WORK/'log'/who/case
    q.mkdir(parents=True,exist_ok=True)
    done=sorted(q.glob('[12].json'))
    if done and read(done[-1])['ok']:print('Уже принято.');return
    n=len(done)+1
    if n>2:print('Исчерпаны две попытки.');return
    staged=q/f'{n}.txt'
    if action=='submit':
        raw=sys.stdin.read()
        if not raw.strip():raise ValueError('empty submission')
        if staged.exists() and staged.read_text()!=raw:raise ValueError('An ungraded different submission already exists')
        if not staged.exists():staged.write_text(raw)
        (q/'card.txt').write_text(prompt)
    raw=staged.read_text()
    if not KIT.is_file() or not (DATA/'empty.json').is_file():
        print('Исходник сохранён. Ожидается проверка нативных ресурсов.');return
    if case[0] in 'XY':
        e=cy.Engine(DATA0,d)
        phase='edit' if case.endswith('E') else 'design'
        v=cy.evaluate(phase,e,t,f,raw,read(d/'plans.json') if phase=='edit' else None)
        if v['ok'] and phase=='design':dump(d/'plans.json',v['evidence'])
    else:
        from garden import garden_check
        v=garden_check(case,f,d,raw)
    v.update(who=who,author=o,case=case,form=f,attempt=n,
        input_utf8=len(prompt.encode()),output_utf8=len(raw.encode()),utc=datetime.now(timezone.utc).isoformat())
    dump(q/f'{n}.json',v)
    result='Принято.' if v['ok'] else 'Отклонено: '+v['error']+'. Повтори весь ответ в том же формате.' if n<2 else 'Отклонено: '+v['error']+'. Попытки исчерпаны.'
    print(result);(q/f'{n}.feedback').write_text(result)
if __name__=='__main__':main()
