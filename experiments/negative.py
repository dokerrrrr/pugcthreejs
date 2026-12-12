"""Fault-injection tests outside the paired averages. Operate only on fresh copies."""
import json
import subprocess
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from fixtures import WORK,KIT,SRC,DATA,config,dump,read,file_sha,cli
from oracle import inspect
from execute import prepare

def test(temp):
    results={}
    path,_=prepare('01','H',temp)
    correct=WORK/'runs'/'H-01'
    for file in correct.glob('map.pugc*'):
        shutil.copyfile(file,path/file.name)
    def pair():
        return tuple(file_sha(path/('map.pugc'+s)) for s in ('','.json'))
    before=pair()
    def probe(label,expected,*argv,body=None,code=None):
        proc=subprocess.run(['pugc','--json',*map(str,argv)],cwd=path,
                            input=json.dumps(body),capture_output=True,text=True)
        rsp=json.loads(proc.stdout)
        kind=rsp['diagnostics'][0]['code'] if rsp.get('diagnostics') else None
        assert proc.returncode==expected,(label,proc.returncode,kind,proc.stdout[:500])
        if code:assert kind==code,(label,kind)
        assert pair()==before
        results[label]={'exit':proc.returncode,'code':kind,'pair_unchanged':True}
        return rsp
    cols=dict(objectId=12088,at_cm=[49700,50800,1064.84375],assembly='test')
    request=dict(schema=1,base_sha256=file_sha(path/'base.json'),operations=[dict(op='add',id='a',fields=cols)])
    compose=('compose','base.json','-','--out','map.pugc')
    probe('stale_base',5,*compose,body={**request,'base_sha256':'0'*64},code='revision_conflict')
    probe('candidate_changed',5,*compose,'--expect-pugc-sha256',before[0],body=request,code='candidate_changed')
    probe('receipt',1,'verify','map.pugc','checks.json','--receipt',WORK/'runs'/'H-02'/'map.pugc.json',
          '--meshes',KIT,code='invalid_map')
    cli('fetch-assets','--ids',12088,'--out',temp/'posts.zip','--summary')
    incomplete=probe('missing_cap_mesh',4,'verify','map.pugc','checks.json','--meshes',temp/'posts.zip')
    row=incomplete['data']['checks'][0]
    assert row['coverage']=='partial' and row['status']=='unavailable'
    results['missing_cap_mesh'].update(coverage=row['coverage'],status=row['status'],missing=row['missing_geometry'])
    array=dict(op='array',id='p',fields={**cols,'at_cm':[37000,48000,1058.59375]},
               axes=[dict(count=3001,step_cm=[1,0,0])])
    exceeded=probe('over_budget',1,*compose,body={**request,'operations':[array]})
    assert '3000' in json.dumps(exceeded) and '3001' in json.dumps(exceeded)
    # A valid export and a free box cannot imply a roof exists.
    posts=[dict(op='add',id=f'p{i}',fields={**cols,'at_cm':[x,y,1064.84375]})
           for i,(x,y) in enumerate((x,y) for x in (49700,50300) for y in (50800,51200))]
    broken=temp/'no_cap'
    broken.mkdir()
    result=probe('absent_roof',0,'compose','base.json','-','--out',broken/'map.pugc','--meshes',KIT,
                 body={**request,'operations':posts,**read(path/'checks.json')})
    assert result['data']['checks'][0]['status']=='pass'
    try:
        inspect('01',broken)
    except (AssertionError,ValueError):
        results['absent_roof'].update(clearance='pass',task_oracle='rejected')
    else:
        raise AssertionError('Accepted missing roof')
    media=SRC/'media'/'tide'
    probe('wrong_frame',2,'pick',media/'bay.pick','--frame',media/'side.png','--pixel',300,250,code='pick_frame_mismatch')
    # Bound the search below its minimal solution. It must fail without writing a pair.
    fail,_=prepare('15','H',temp)
    cmd=read(fail/'command.json')
    cmd['body']=cmd['body'].replace(',250)',',110)')
    assert ',110)' in cmd['body']
    dump(fail/'command.json',cmd)
    p=subprocess.run([sys.executable,'-B',SRC/'worker.py'],cwd=fail,capture_output=True,text=True)
    assert p.returncode!=0 and 'unsatisfiable' in p.stderr and not list(fail.glob('map.pugc*'))
    results['no_move']={'limit':110,'rejected':True,'pair_written':False}
    return results


if __name__=='__main__':
    config()
    with TemporaryDirectory(dir=WORK) as tmp:
        data=test(Path(tmp))
    print(json.dumps(data,indent=2))
    dump(WORK/'negative.json',data)
