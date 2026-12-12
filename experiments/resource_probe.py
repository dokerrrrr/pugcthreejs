"""Static inventory and measured retrieval from the complete local pack, not just the shared kit."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import json
import os
import subprocess
import zipfile

import numpy as np
import tiktoken

from fixtures import ASSETS, ROOT, WORK, read, dump, config, file_sha
from pugc_toolkit.mesh_library import MeshLibrary

ARCHIVE=ASSETS/'ugc_meshes_all.zip'
TEXTURES=ASSETS/'PUGC_Textures_Ready.zip'
PROFILE=ROOT/'catalog/placement_profile.json'
INDEX=ROOT/'catalog/texture_id_index.json'
OUT=WORK/'resources'
QUERIES=['3 .56 .56 --tolerance .06','.17 .17 3.62 --tolerance .02','.28 .91 .92 --tolerance .02',
         '3 .56 .56 --tolerance .06 --scale-range .75 1.5']
FILTER='.data|[.total,.next_offset,[.results[]|[.objectId,.name,.weight,.dimensions_source,.fit]]]'


def inventory():
    profile=read(PROFILE)
    index=read(INDEX)
    props={int(k) for k,x in profile['objects'].items() if x['type']=='Prop'}
    known={int(k) for k in profile['objects']}
    with zipfile.ZipFile(TEXTURES) as archive:
        webps=len([k for k in archive.namelist() if k.endswith('.webp')])
    rows=[]
    with MeshLibrary(ARCHIVE) as lib:
        available=lib.ids
        assert props<=available
        for k in sorted(props):
            m=lib.geometry(k)
            assert np.isfinite(m.vertices).all() and np.isfinite(m.triangle_uvs).all()
            assert len(m.triangles)>0 and m.triangles.max()<len(m.vertices)
            bounds=[m.vertices.min(0).astype(float),m.vertices.max(0).astype(float)]
            size=bounds[1]-bounds[0]
            approx=index.get(str(k),{}).get('dimensions_m')
            diff=None if approx is None else float(np.max(np.abs(size-approx))*100)
            rows.append(dict(id=k,triangles=len(m.triangles),max_sample_error_cm=diff,
                             zmin_cm=float(bounds[0][2]*100),zmax_cm=float(bounds[1][2]*100)))
    b=read(ROOT/'docs/research/baseline.json')
    for key,h in b['lfs'].items():assert file_sha(ROOT/key)==h
    errors=[r['max_sample_error_cm'] for r in rows if r['max_sample_error_cm'] is not None]
    stats=dict(profile=profile['id'],profile_sha256=file_sha(PROFILE),index_sha256=file_sha(INDEX),
               archive_sha256=file_sha(ARCHIVE),profiles=len(known),mesh_ids=len(available),
               unprofiled_mesh_count=len(available-known),missing_profiled_count=len(known-available),
               webps=webps,props=len(rows),prop_weights=dict(Counter(
                   v['weight'] for v in profile['objects'].values() if v['type']=='Prop')),
               triangles=sum(r['triangles'] for r in rows),unknown_size=len(rows)-len(errors),
               min_z_more_than_1cm_from_zero=sum(abs(r['zmin_cm'])>1 for r in rows),
               sample_error_over_1cm=sum(x>1 for x in errors),sample_error_over_6cm=sum(x>6 for x in errors),
               max_sample_error_cm=max(errors))
    dump(OUT/'probes.json',rows)
    print(stats,flush=True)
    return stats


def discovery(cache):
    trials=[]
    for index,query in enumerate(QUERIES):
        for mode in (['sample','full','cached'] if index==0 else ['sample','cached']):
            suffix='' if mode=='sample' else ' --meshes assets/ugc_meshes_all.zip'
            cmd=f'pugc --json search --shape {query} --limit 5'+suffix
            start=perf_counter()
            reply=subprocess.check_output(cmd.split(),env=dict(os.environ,XDG_CACHE_HOME=str(cache)),text=True)
            duration=perf_counter()-start
            short=subprocess.check_output(['jq','-ce',FILTER],input=reply,text=True)
            data=json.loads(reply)['data']
            returned=[r['objectId'] for r in data['results']]
            assert all(r['type']=='Prop' and (mode=='sample' or r['dimensions_source']=='complete_mesh')
                       for r in data['results'])
            if index==0 and mode=='cached':assert reply==trials[-1]['raw']
            costs={}
            for encoding in ('o200k_base','cl100k_base'):
                enc=tiktoken.get_encoding(encoding)
                tok=lambda s:len(enc.encode_ordinary(s))
                costs[encoding]=dict(command=tok(cmd),raw=tok(reply),filtered_command=tok(cmd+" | jq -ce '"+FILTER+"'"),
                                     filtered=tok(short))
            trial=dict(query=index,mode=mode,total=data['total'],returned=returned,seconds=round(duration,6),
                       cmd=cmd,costs=costs,short=short,raw=reply)
            print(index,mode,returned,trial['seconds'],costs['o200k_base'],flush=True)
            trials.append(trial)
    return trials


if __name__=='__main__':
    config()
    OUT.mkdir(exist_ok=True,parents=True)
    stats=inventory()
    with TemporaryDirectory(dir=OUT) as tmp:
        runs=discovery(Path(tmp))
    (OUT/'traces.jsonl').write_text(''.join(json.dumps(x,separators=(',',':'))+'\n' for x in runs))
    stats.update(queries=QUERIES,filter=FILTER,runs=[{k:v for k,v in a.items() if k not in ('raw','short')} for a in runs])
    dump(OUT/'summary.json',stats)
