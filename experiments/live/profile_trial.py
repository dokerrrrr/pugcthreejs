"""Original profile trial. Only levels accepted by the finite checker reach the CLI."""
from __future__ import annotations

import argparse
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import cycle as c
import profile_spec as spec
import numpy as np
from fixtures import HEIGHT, Z, clear
from oracle import bundle, pos, rot, same, scale, tiled, verts
from resume import extend, read as binary

CHECKS = clear([37500,50890,Z], [42500,51110,Z+220])
PARAMS = dict(c.SET, max_tokens=spec.LIMIT)
INPUT = c.STORE/'input.json'


def setup():
    c.config()
    info = c.read(INPUT)
    assert c.context(info) == 'a78a413478aa910920dd65f4bffd97e6c315375cc6d51418004b904e1d3f2f91'
    assert c.file_sha(c.DATA/'empty.json') == info['base_sha']
    area = c.read(c.KIT.parent/'areas.json')['plaza']
    assert area['bounds_cm'] == [37500,48500,42500,53500]
    assert area['coverage'] == 'complete' and area['max_z_cm'] == area['min_z_cm'] == Z
    assert area['base_level_sha256'] == c.file_sha(c.ASSETS/'mod_main_level.glb')
    gallery = c.read(c.SRC/'results/gallery/input.json')
    assert info['mesh_sha'] == gallery['archive_sha']
    with c.MeshLibrary(c.KIT) as kit:
        for oid, method, limits in gallery['bounds'][:2]:
            mesh = kit.load(oid,1)[0]
            assert method == 'complete_mesh'
            assert limits == [[100*v for v in mesh[k]] for k in ('bounds_min','bounds_max')]
    assert [r[0] for r in gallery['bounds'][:2]] == [12088,13001]


def recipe(levels):
    changes = []
    for i, h in enumerate(levels,-5):
        x = 40000 + 340*i
        changes.extend([c.add(f'l{i}',12088,x,50700,Z,sz=h/10),
                        c.add(f'r{i}',12088,x,51300,Z,sz=h/10),
                        c.add(f'k{i}',13001,x-150,51350,Z+HEIGHT*h/10,sx=.3,sy=.7)])
    for op in changes:
        op['fields']['assembly'] = 'profile'
    return dict(schema=1, base_sha256=c.read(INPUT)['base_sha'], operations=changes,
                checks=CHECKS['checks'])


def basename(t, levels):
    [steps] = [ds for ds,h in spec.universe(t).items() if h == levels]
    return ('crest','valley')[t] + '-' + ''.join(map(str,steps))


def examine(folder, t, levels):
    """Decode the file, reconstruct the profile, check mesh bounds independently from recipe()."""
    name = basename(t,levels)
    raw, facts = bundle(folder,name)
    records = raw.pop('objects')
    assert raw == c.read(c.DATA/'empty.json')['game'] and raw['dataVersion']==3
    assert facts['weight']==facts['n']==33
    side = c.read(folder/(name+'.pugc.json'))
    names = [f'{p}{j}' for j in range(-5,6) for p in 'lrk']
    assert [v['id'] for v in side['instances']] == names
    assert [v['objectId'] for v in side['instances']] == [12088,12088,13001]*11
    assert [v['objectId'] for v in records] == [12088,12088,13001]*11
    measured, boxes, offsets = [], [], []
    for n in range(11):
        x = 38300 + 340*n
        a,b,cap = records[3*n:3*n+3]
        h = round(10*scale(a)[2])
        measured.append(h)
        assert same(scale(cap),[.30,.70,1])
        for row,y in ((a,50700),(b,51300)):
            assert same(pos(row),[x,y,Z]) and same(scale(row),[1,1,h/10])
        local = []
        for row in (a,b,cap):
            assert same(rot(row),np.eye(3))
            vertices = verts(row)
            lo,hi = vertices.min(axis=0),vertices.max(axis=0)
            assert lo[0]>=37500 and hi[0]<=42500 and lo[1]>=48500 and hi[1]<=53500
            local.append((lo,hi))
        boxes.extend(local)
        floor,top = local[2]
        assert same(floor[:2],[x-150,50650]) and same(top[:2],[x+150,51350])
        assert abs(top[2]-floor[2]-20)<.1
        for lo,hi in local[:2]:
            assert abs(lo[2]-Z)<.1
            assert np.all(lo[:2]>=floor[:2]) and np.all(hi[:2]<=top[:2])
            offsets.append(abs(hi[2]-floor[2]))
    assert max(offsets)<.1 and measured==levels and measured in spec.universe(t).values()
    for (a,b),(d,e) in combinations(boxes,2):
        assert np.any(np.minimum(b,e)-np.maximum(a,d)<=1e-5)
    assert tiled([r for r in records if r['objectId']==12088],records[2::3],2) < .1
    pair = c.couple(folder,name)
    assert facts['sha']==pair[0]
    return dict(name=name, pair=pair, levels=measured, tip_error_cm=round(float(max(offsets)),7),
                recipe_sha256=c.digest(recipe(levels)), **facts)


def publish(root, t, levels):
    name = basename(t,levels)
    target = root/'maps'
    target.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        engine = c.Engine(c.read(INPUT),folder)
        c.dump(folder/'recipe.json',recipe(levels))
        c.dump(folder/'checks.json',CHECKS)
        args = ('compose','base.json','recipe.json','--meshes','kit.zip')
        preview = engine.call(*args)
        key = preview['pugc_sha256']
        file = name+'.pugc'
        published = engine.call(*args,'--out',file,'--expect-pugc-sha256',key)
        checked = engine.call('verify',file,'checks.json','--meshes','kit.zip')
        assert published['publication']=='published' and checked['valid']
        proof = examine(folder,t,levels)
        assert proof['sha']==key==published['pugc_sha256']==checked['pugc_sha256']
        for part in (file,file+'.json'):
            src, dst = folder/part, target/part
            if dst.exists():
                assert binary(src)==binary(dst)
            else:
                extend(dst,b'',binary(src))
        return dict(evidence=proof, cli=engine.events)


def controls(root):
    path = root/'controls.json'
    assert not path.exists()
    data = dict(signature=spec.signature(), context=c.CONTEXT, sampling=PARAMS,
                checks=CHECKS, seeds=spec.SEEDS, coverage=[], examples=[], rejects=[])
    for t in (0,1):
        universe = spec.universe(t)
        assert len(universe)==len({tuple(h) for h in universe.values()})==50
        for ds,h in universe.items():
            texts = dict(L=' '.join(map(str,h)), J=' '.join(map(str,ds)), F=str(h)+'[i+5]')
            for fmt,text in texts.items():
                result = spec.assess(t,fmt,text)
                assert result['ok'] and result['levels']==h
        data['coverage'].append(dict(task=t, profiles=50, forms=spec.FORMS,
                                     profiles_sha256=c.digest(list(universe.values()))))
        math = '2*abs(i)+10-min(1,abs(i),5-abs(i))' if t else '20-2*abs(i)+min(1,abs(i),5-abs(i))'
        assert spec.assess(t,'F',math)['ok']
        for fmt,text in [('L','10 12 14'), ('J','1 2 3 4 5'), ('J','2 2 2 2 2'),
                         ('J','0 2 2 3 3'), ('L',' '.join(map(str,[10]*11))),
                         ('F','open("bad")'), ('F','abs(i)/2'), ('F','i//i'),
                         ('F','[10,12][i]'), ('F','i**2'), ('F','a = i'),
                         ('F','[20][0] #')]:
            verdict = spec.assess(t,fmt,text)
            assert not verdict['ok']
            data['rejects'].append(dict(task=t,interface=fmt,text=text,**verdict))
        for steps in (min(universe),max(universe)):
            data['examples'].append(dict(task=t,steps=steps,**publish(root,t,universe[steps])))
    c.dump(path,data)
    print('300 exact encodings, two non-table expressions,',len(data['rejects']),
          'rejections and',len(data['examples']),'releases',data['signature'])


def verify_record(root, row):
    if row['ok']:
        assert row['evidence']==examine(root/'maps',row['task'],row['levels'])
        assert len(row['cli'])==3 and all(event['code']==0 for event in row['cli'])
        assert row['cli'][1]['args'][-1]==row['evidence']['sha']
        assert row['final_text']==spec.FINAL


def run(name, root, generate):
    controls = c.read(spec.STORE/'controls.json')
    assert controls['signature']==spec.signature()
    assert controls['context']==c.CONTEXT and controls['sampling']==PARAMS
    root.mkdir(exist_ok=True,parents=True)
    log = root/(name+'.jsonl')
    rows = c.lines(log)
    done, expected = spec.prefix(name,rows)
    for r in rows:
        verify_record(root,r)
    if not generate:
        assert not expected, expected['key'] if expected else None
        print('Checked',name,done,'starts and',len(rows),'responses')
        return
    if not expected:
        print('Already complete:',name)
        return
    assert root.resolve()!=spec.STORE.resolve()
    from llama_cpp import Llama
    file = c.ROOT/'work/models'/(name+'.gguf')
    assert c.file_sha(file)==c.MODELS[name][3]
    model = Llama(model_path=str(file), **c.CONTEXT)
    try:
        while expected:
            # A complete generation can survive an interrupted map check locally.
            pending = root/'staged'/(name+'-'+expected['key']+'.json')
            if not pending.exists():
                model.reset()
                model._ctx.kv_cache_clear()
                model.input_ids.fill(0)
                start = perf_counter()
                result = model.create_completion(expected['prompt'],seed=expected['generation_seed'],
                    stop=['<|im_end|>','<|endoftext|>'],**PARAMS)
                sec = round(perf_counter()-start,5)
                answer = result['choices'][0]
                raw = dict(**expected, **result['usage'], text=answer['text'],
                           finish=answer['finish_reason'],seconds=sec)
                extend(pending,b'',(c.compact(raw)+'\n').encode())
            row = c.read(pending)
            assert all(row[k]==v for k,v in expected.items())
            start = perf_counter()
            row.update(spec.assess(row['task'],row['interface'],row['text']),cli=[])
            if row['ok']:
                row.update(publish(root,row['task'],row['levels']))
                row.update(final_text=spec.FINAL,final_read_estimate=len(
                    model.tokenize(spec.FINAL.encode(),add_bos=False,special=False)))
            row['validation_sec'] = round(perf_counter()-start,5)
            payload = c.compact(row)+'\n'
            assert '/workspace/' not in payload and '/tmp/' not in payload
            rows.append(row)
            done, expected = spec.prefix(name,rows)
            with log.open('a') as f:
                f.write(payload)
            print(name,row['key'],row['ok'],row['total_tokens'],row['seconds'],flush=True)
    finally:
        model.close()
    print('Finished',name,done,'starts and',len(rows),'responses')


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['controls','run','recheck'])
    p.add_argument('model',nargs='?',choices=c.MODELS)
    p.add_argument('--src',type=Path)
    args = p.parse_args()
    setup()
    root = args.src or (spec.STORE if args.action=='recheck' else spec.STAGE)
    if args.action=='controls':
        controls(root)
    else:
        if args.action=='run' and not args.model:
            p.error('Specify one model')
        for model in ([args.model] if args.model else c.MODELS):
            run(model,root,args.action=='run')
