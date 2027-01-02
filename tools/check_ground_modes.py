"""Exercise the installed pugc entry point. Temporary floor fixture, not a playable map."""
from argparse import ArgumentParser
from hashlib import sha256
import json, os, subprocess, tempfile
from pathlib import Path

def main():
    ap=ArgumentParser(description=__doc__)
    ap.add_argument('--pugc', required=True, type=Path);ap.add_argument('--packs',required=True,type=Path)
    ap.add_argument('--baseline-pugc',type=Path,help="Optional installed .17.4 command for before/after")
    ap.add_argument('--out', required=True, type=Path)
    a=ap.parse_args();cli=a.pugc.resolve();packs=a.packs.resolve()
    baseline=a.baseline_pugc.resolve() if a.baseline_pugc else None
    meshes=packs/'ugc_meshes_all.zip';island=packs/'mod_main_level.glb'
    assert meshes.stat().st_size==305292969 and island.stat().st_size==11579416
    calls=[]; result={}
    env={**os.environ,'PYTHONPATH':'','PUGCTHREEJS_ASSET_DIR':str(packs),'OPENBLAS_NUM_THREADS':'1'}
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp)
        def run(label,*argv,expected=0,exe=cli):
            p=subprocess.run([str(exe),'--json',*map(str,argv)],cwd=d,env=env,capture_output=True,text=True,timeout=120)
            reply=json.loads(p.stdout)
            assert reply['exit_code']==p.returncode==expected,(label,reply.get('data',{}),reply['diagnostics'])
            calls.append({'label':label,'exit':p.returncode,'diagnostics':[x['code'] for x in reply['diagnostics']]})
            return reply['data']
        box=[38550,45550,39050,45650]
        def area(label,m,*flags,code=0,exe=cli):
            return run(label,'area',*box,'--map',m,'--samples',12,'--grid','--meshes',meshes,'--offline',*flags,expected=code,exe=exe)
        def summary(v):return {k:v.get(k) for k in ('surface','ground_mode','coverage','coverage_fraction','min_z_cm','max_z_cm','base_level_sha256','pugc_sha256','mesh_sha256')}
        route={'id':'deck-route','type':'walkable_route','points_cm':[[38600,45600,1070],[39000,45600,1070]],'width_cm':65,'height_cm':178,'step_cm':40,'max_step_cm':25,'support_band_cm':45}
        def ver(label,m,terrain,code):
            fn=d/('island-route.json' if terrain else 'deck-route.json');fn.write_text(json.dumps({'schema':1,'checks':[dict(route,terrain=terrain)]}))
            v=run(label,'verify',m,fn,'--meshes',meshes,'--base-level',island,expected=code)['checks'][0]
            return {'status':v['status'],'issues':sorted(set(x['reason'] for x in v['issues'])),'client_collision':v['client_collision']}
        if baseline:
            old=run('old-init','init','old.json','--name','Old',exe=baseline)
            run('old-empty-build','build','old.json','old.pugc',exe=baseline)
            before=area('old-empty-over-dry-ground','old.pugc','--base-level',island,exe=baseline)
            result['old_empty_map_same_xy']=summary(before)
            assert before['surface']=='top' and before['coverage_fraction']==1
            legacy=area('new-reading-unchanged-old-file','old.pugc','--base-level',island)
            assert legacy['surface']=='top' and legacy['ground_mode']=='unmarked' and legacy['grid_z_cm']==before['grid_z_cm']
        init=run('new-unselected','init','base.json','--name','Ground control')
        area('undecided-does-not-choose','base.json','--base-level',d/'not-available.glb',code=1)
        # Place real 10 × 10 m slab #13001: native bbox [0,-1000,0] to [1000,0,20.0000003] cm.
        run('choose-self-support','ground-mode','base.json','--set','independent-ground','--expect-project-sha256',init['project_sha256'])
        run('self-supported-empty','build','base.json','empty.pugc')
        without=area('empty-does-not-borrow-dry-island','empty.pugc','--base-level',d/'not-available.glb',code=4)
        assert without['coverage_fraction']==0 and without['surface']=='placements' and 'base_level_sha256' not in without
        removed=ver('missing-floor-route-negative','empty.pugc',False,2)
        islandsupport=ver('same-missing-floor-with-island-as-positive-control','empty.pugc',True,0)
        assert removed['status']=='fail' and 'no_support' in removed['issues'] and islandsupport['status']=='pass'
        ctx=area('separate-context-survey','empty.pugc','--surface','terrain','--base-level',island)
        assert ctx['coverage_fraction']==1 and ctx['surface']=='terrain'
        run('native-slab','place','base.json','floor-01',13001,'--at-cm',38300,46100,1050,'--assembly','AuthoredGround')
        run('saved-slice','build','base.json','floor.pugc');per=area('default-saved-authored','floor.pugc','--base-level',d/'not-available.glb')
        ids=area('target-floor-id-and-band','floor.pugc','--ids','floor-01','--z-range-cm',1069,1071,'--base-level',d/'not-available.glb')
        assert per['coverage_fraction']==ids['coverage_fraction']==1 and per['grid_z_cm']==ids['grid_z_cm']
        assert abs(per['min_z_cm']-1070)<.001 and abs(per['max_z_cm']-1070)<.001
        supported=ver('physical-deck-route-positive','floor.pugc',False,0);assert supported['status']=='pass'
        run('reopen','import','floor.pugc','again.json')
        rr=run('read-reopened-intent','ground-mode','again.json');assert rr['ground_mode']=='independent-ground'
        binary=(d/'floor.pugc').read_bytes(); hashes={'independent-ground':sha256(binary).hexdigest()}
        for name in ['above-island','native-island']:
            rr=run('switch-'+name,'ground-mode','again.json','--set',name,'--expect-project-sha256',rr['project_sha256'])
            m=name+'.pugc';run('build-'+name,'build','again.json',m)
            hashes[name]=sha256((d/m).read_bytes()).hexdigest()
            v=area('default-'+name,m,'--base-level',island)
            assert v['surface']==('terrain' if name=='native-island' else 'placements')
            result[name+'_same_objects']=summary(v)
        assert len(set(hashes.values()))==1,hashes
        result.update({'pugc_version':run('installed-version','--version')['version'],'control':{'xy_box_cm':box,'stock_id':13001,'slab_pivot_cm':[38300,46100,1050]},'separate_island_context':summary(ctx),'own_ground_removed':summary(without),'own_floor':summary(per),'negative_route':removed,'island_route_on_same_missing_deck':islandsupport,'positive_deck_route':supported,'unchanged_game_payload_by_mode':hashes,'calls':calls})
    a.out.write_text(json.dumps(result,indent=2,sort_keys=True,ensure_ascii=False)+'\n')
    print('Verified',len(calls),'installed CLI invocations; native and custom controls:',ctx['min_z_cm'],per['min_z_cm'],without['coverage_fraction'])
if __name__=='__main__': main()
