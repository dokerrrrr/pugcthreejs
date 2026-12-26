"""Black-box wheel acceptance, executed outside the checkout with fresh, real source/native buffers.

Test placements are fixed, explicitly authored fixtures. No native fitting to the
source geometry takes place. Requires local authorized packs, Chromium and .16.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
def digest(path):return sha256(path.read_bytes()).hexdigest()
def read(path):return json.loads(path.read_bytes())
def write(path,data):path.write_text(json.dumps(data));return path

def run(exe,assets,browser,work):
    exe=Path(exe).resolve(strict=True);assets=Path(assets).resolve(strict=True);browser=Path(browser).resolve(strict=True)
    work=Path(work).resolve();work.mkdir(parents=True,exist_ok=False)
    env={**os.environ,'PUGCTHREEJS_ASSET_DIR':str(assets),'PYTHONPATH':''}
    counts={'successful_cli':0,'expected_rejections':0}
    def call(*words,reject=False):
        proc=subprocess.run([str(exe),'--agent',*map(str,words)],capture_output=True,text=True,cwd=work,env=env)
        try:result=json.loads(proc.stdout)
        except ValueError:raise AssertionError((words,proc.returncode,proc.stderr[:800],proc.stdout[:120]))
        if (proc.returncode!=0)!=reject:raise AssertionError((words,proc.returncode,result))
        counts['expected_rejections' if reject else 'successful_cli']+=1
        return result['data']
    ver=call('--version')['version'];assert ver=='1.3.0+sector.16',ver
    manifest=read(ROOT/'docs/sectors/distribution.json')['wheel']
    glb=ROOT/'examples/appearance-trials/D/reference.glb'
    obj=ROOT/'examples/appearance-trials/D/reference.obj'
    bsp=ROOT/'tests/fixtures/reference-geometry/level/quake29-wedge.bsp'
    cases={};native0=set(work.rglob('*.pugc'))
    for name,source,flags in [('glb',glb,[]),('obj',obj,['--unit-cm',1,'--up','Z','--mtl',obj.with_suffix('.mtl'),'--bundle-root',obj.parent,'--obj-color-space','srgb']),('bsp',bsp,[])]:
        ir=work/(name+'.ref.json')
        # Import source measurements without reading stock libraries. Appearance-only flags belong to visual-start.
        geoflags=['--unit-cm',1,'--up','Z','--mtl',obj.with_suffix('.mtl')] if name=='obj' else (['--unit-cm',1,'--up','Z'] if name=='bsp' else [])
        d=call('reference','import',source,*geoflags,'--out',ir)
        g=read(ir);assert 'operations' not in g and 'instances' not in g and g['parts']
        cases[name]={'source_sha256':digest(source),'ir_sha256':digest(ir),'source_parts':len(g['parts'])}
        # The historic BSP29 fixture tests reference measurement; visual-start uses the
        # Source1 VBSP21 loader for textured BSP. Never fabricate BSP29 textures.
        if name=='bsp':continue
        book=work/(name+'-book')
        cap=call('reference','visual-start',source,*flags,'--views',3,'--width',400,'--player-camera',
                 50800,50040,1810,51000,51100,1710,'--out',book,'--chromium',browser)
        assert cap['native_objects_created']==0
        b=read(book/'book.json');assert b['source_views'][0]['view_kind']=='player'
        assert read(book/'appearance-provenance.json')['source_only'] is True
        cases[name]['source_frames']=[digest(book/'images'/x['file']) for x in b['source_views']]
    assert set(work.rglob('*.pugc'))==native0
    book=work/'glb-book';b=read(book/'book.json')
    base=work/'base.json';call('reference','visual-init',book,'--out',base)
    assert read(base)['instances']==[] and read(base)['placement_policy']=='explicit-reference/1'
    # Compare materials only, and prove there is no executable choice file.
    frame=next((v for v in b['source_views'] if v['visible_by_pixels']),None);assert frame
    fid=frame['visible_by_pixels'][0]['id'];match=work/'catalogue'
    call('reference','visual-match',book,'--id',fid,'--view',b['source_views'].index(frame)+1,'--single',
         '--stock',13003,12016,'--offers',2,'--segments',1,'--out',match)
    report=read(match/'MATCH.json');assert report['schema']=='pugc.visual-match-evidence/2'
    assert not list(match.glob('choice*')) and not list(match.rglob('*.pugc'))
    assert all(not (r.keys() & {'choice','choice_file','compose_add','operations'}) for r in report['candidates'])
    # Select two ordinary literal props in game cm, independent of inspected source parts.
    envelope={'schema':'pugc.manual-reference-choices/1','geometry_sha256':b['geometry_sha256']}
    first={'key':'west','mode':'place','stock':12005,'anchor':'base','position_game_cm':[50800,50900,1620]}
    second={'key':'east','mode':'place','stock':12005,'anchor':'base','position_game_cm':[51200,50900,1620],'rotate_deg':[0,0,90]}
    choices=write(work/'mine.json',{**envelope,'choices':[first,second]})
    costs=call('reference','visual-cost',book,choices,'--out',work/'cost');assert costs['native_cost']==2 and costs['native_created']==0
    rev=work/'r1';out=call('reference','visual-edit',book,choices,'--chromium',browser,'--out',rev)
    assert out['native_count']==2 and read(rev/'map.pugc.json')['placement_policy']=='explicit-reference/1'
    binary1=digest(rev/'map.pugc');side1=digest(rev/'map.pugc.json')
    assert len(read(rev/'map.recipe.json')['operations'])==2
    delta=write(work/'changes.json',{**envelope,'choices':[{'mode':'omit','key':'west'},{**second,'rotate_deg':[0,0,35]}]})
    rev2=work/'r2';changed=call('reference','visual-edit',book,delta,'--previous',rev,'--chromium',browser,'--out',rev2)
    assert changed['native_count']==1 and binary1==digest(rev/'map.pugc') and side1==digest(rev/'map.pugc.json')
    plus=write(work/'third.json',{**envelope,'choices':[{**first,'key':'third','position_game_cm':[51300,51080,1630]}]})
    compare=work/'audition';a=call('reference','visual-audition',book,rev2,plus,'--camera',1,2,'--chromium',browser,'--out',compare)
    assert a['available_alternatives']==1 and a['automatically_selected'] is None,a
    replay=call('reference','visual-review',book,rev2/'map.pugc','--chromium',browser,'--out',work/'review')
    assert replay['pair_sha256']==changed['native_pair_sha256']
    for i,bad in enumerate((match/'MATCH.json',write(work/'legacy.json',{'geometry_sha256':b['geometry_sha256'],'choices':[{'mode':'surface','stock':13003,'id':fid}]}),
                            write(work/'brush.json',{**envelope,'choices':[{'brush':{'minimum_pixels':1},'stock':13003}]}))):
        dest=work/f'rejected-{i}'
        for cmd in ('visual-cost','visual-edit'):call('reference',cmd,book,bad,'--out',dest,reject=True)
        call('reference','visual-audition',book,rev2,bad,'--out',dest,reject=True)
        assert not dest.exists()
    again=work/'roundtrip.json';call('import',rev2/'map.pugc',again);assert read(again)['placement_policy']=='explicit-reference/1'
    rewritten=work/'roundtrip.pugc';call('build',again,rewritten);assert digest(rewritten)==digest(rev2/'map.pugc')
    result={'version':ver,'distribution_wheel_sha256':manifest['sha256'],**counts,'sources':cases,'native_after_source_count':0,
            'catalogue_evidence_rows':len(report['candidates']),'native_edits':[2,1],'native_pair_sha256':changed['native_pair_sha256'],
            'roundtrip_binary_identical':True,'reviewed_native_frames':replay['views'],'first_native_frame_sha256':
            digest(rev2/'views'/read(rev2/'REVISION.json')['source_views_replayed'][0]['file']),
            'pubg_client_tested':False}
    write(work/'acceptance.json',result)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for field in ('pugc','assets','chromium','work'):p.add_argument('--'+field,type=Path,required=True)
    a=p.parse_args();print(json.dumps(run(a.pugc,a.assets,a.chromium,a.work),indent=2))
