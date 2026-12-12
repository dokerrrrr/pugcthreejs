"""Small counterexamples to over-interpreting the original matrix. No production changes.
Use only trusted test fixtures and local copies. Run after fixtures.py --hold.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from fixtures import DATA, KIT, WORK, SRC, read, dump, file_sha, config
from graph_probe import Graph
from oracle import bundle, inspect, pos
from pugc_toolkit.pugc_codec import read_game


def author(root,name,fmt,code,base,expect_ok=True):
    case=root/name
    case.mkdir()
    os.symlink(KIT,case/'kit.zip')
    shutil.copyfile(base,case/'base.json')
    shutil.copyfile(DATA/'05/site_data.py',case/'site_data.py')
    dump(case/'command.json',dict(fmt=fmt,body=code))
    proc=subprocess.run([sys.executable,'-B',SRC/'worker.py'],cwd=case,text=True,
                        capture_output=True,timeout=60)
    assert (proc.returncode==0)==expect_ok,(name,proc.stdout,proc.stderr)
    if expect_ok:
        raw,details=bundle(case,'map')
    else:
        assert not list(case.glob('map.pugc*'))
        raw=None
        details=dict(error=proc.stderr.splitlines()[-1])
    return case,raw,dict(program=code,**details)


def stored(path):
    data=read_game(path/'map.pugc')
    receipt=read(path/'map.pugc.json')
    return {p['id']:pos(r).tolist() for p,r in zip(receipt['instances'],data['objects'],strict=True)}


def exercise(root):
    out={}
    base=DATA/'10/B.json'
    empty=DATA/'empty.json'
    # Two deltas from different passes of the author program target the same instance.
    p='''p=select(id='niche-7').one()
p.move(dx=40)
p.move(dy=75)'''
    case,raw,details=author(root,'twice','H',p,base)
    actual=stored(case)['niche-7']
    original=pos(read(base)['instances'][-1]).tolist()
    desired=[original[0]+40,original[1]+75,original[2]]
    assert actual[1]==desired[1] and actual[0]==original[0]
    out['two_relative_moves']=dict(**details,origin=original,wanted=desired,actual=actual)
    p2="select(id='niche-7').one().move(dx=40,dy=75)"
    combined,_,control=author(root,'combined','H',p2,base)
    assert stored(combined)['niche-7']==desired
    out['combined']=dict(**control,actual=desired)
    # Automatic names reflect emission order. A regenerated graph can silently retarget a patch.
    old="for x in [39600,40000,40400]:post(x,Y)"
    added=old.replace('[39600','[39200,39600')
    before,_,a=author(root,'short','H',old,empty)
    after,_,b=author(root,'long','H',added,empty)
    target='m12088-2'
    assert stored(before)[target][0]==40000 and stored(after)[target][0]==39600
    out['serial_id']=dict(target=target,before=a,after=b,old_pt=stored(before)[target],new_pt=stored(after)[target])
    key="for x in [39600,40000,40400]:post(x,Y,k=f'bay-{x}')"
    one,_,c=author(root,'key-old','H',key,empty)
    two,_,d=author(root,'key-new','H',key.replace('[39600','[39200,39600'),empty)
    assert stored(one)['bay-40000']==stored(two)['bay-40000']
    out['explicit_id']=dict(target='bay-40000',before=c,after=d,pt=stored(two)['bay-40000'])
    # Unsupported deletion in this SQL prototype. Its documented edit modes are XYZ/scale.
    sql="delete from p where id='niche-7';\n!"
    case,_,details=author(root,'sql','Q',sql,base)
    assert 'niche-7' in stored(case)
    out['sql_unsupported_delete']=dict(**details,retained=True)
    # Near-tie. The row prototype uses the first encountered value, H refuses.
    sample=read(DATA/'06/base.json')
    sample['instances']=sample['instances'][:5]
    for row,y in zip(sample['instances'],(50700,50700,51300,51300,51000)):
        row['spawnTransform']['translation']['y']=y
    dump(root/'tie.json',sample)
    code="q=select()\np=q.rare('y').one()\np.set(y=q.nearest('y',p.y,2))"
    _,_,h=author(root,'ambig','H',code,root/'tie.json',False)
    assert 'ambiguous level' in h['error']
    code="@rows\n ?freq(y)==1\n  ={k} x nearest(y,2) z\n!"
    _,raw,d=author(root,'ambig-d','D',code,root/'tie.json')
    out['tie']=dict(H=h,D=d,d_result_y=pos(raw['objects'][-1]).tolist()[1])
    # One valid output of 10, then a different *receipt* for identical game bytes.
    case,_,details=author(root,'receipt','H',"select(id='niche-7').one().move(dy=75)",base)
    for k in 'ABC':shutil.copyfile(DATA/'10'/(k+'.json'),case/(k+'.json'))
    facts=inspect('10',case)
    r=case/'map.pugc.json'
    orig=file_sha(r)
    ids=read(r)
    a,b=ids['instances'][-2:]
    assert a['objectId']==b['objectId']==16052
    text=r.read_text()
    x,y=json.dumps(a['id']),json.dumps(b['id'])
    assert text.count(x)==text.count(y)==1 and len(x)==len(y)
    r.write_text(text.replace(x,'__swap__').replace(y,x).replace('__swap__',y))
    assert inspect('10',case)==facts
    validate=subprocess.run(['pugc','--json','validate','map.pugc'],cwd=case,text=True,capture_output=True)
    guard=dict(schema=1,checks=[dict(type='position',id='bench',instance='niche-7',
                                   expected_cm=[original[0],original[1]+75,original[2]])])
    verify=subprocess.run(['pugc','--json','verify','map.pugc','-'],input=json.dumps(guard),
                          cwd=case,text=True,capture_output=True)
    assert validate.returncode==0 and verify.returncode==2,(validate.stdout,verify.stdout)
    out['receipt_binding']=dict(**details,receipt_before=orig,receipt_after=file_sha(r),
        validate=validate.returncode,oracle_10='accepted',expected_point=guard['checks'][0]['expected_cm'],
        name_resolves_to=stored(case)['niche-7'],position_check=json.loads(verify.stdout)['data']['checks'])
    # Deliberate undeclared input into a graph node. Cache identity omits closure state.
    def value(salt):
        g=Graph(root/'graph-cache')
        g.add('source',[],lambda: [salt])
        return g.evaluate('source')
    first=value(1)
    second=value(2)
    assert first==second
    out['hidden_input']=dict(expected=[2],actual=second[1],sha=first[0])
    return out


def main():
    config()
    with TemporaryDirectory(dir=WORK) as folder:
        data=exercise(Path(folder))
    dump(WORK/'edge_cases.json',data)
    print(json.dumps(data,indent=2))


if __name__=='__main__':
    main()
