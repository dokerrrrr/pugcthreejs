"""Blinded, history-free machine review of the same 15 saved PNGs.
Weights are optional for verification. No user images or model code are sent to a service.
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter
import hashlib
from itertools import product
import json
from pathlib import Path
from random import Random
import re
from time import perf_counter

from PIL import Image

from bootstrap import VISION, check, fetch, VL

SRC=Path(__file__).resolve().parent
MEDIA=SRC/'media/review'
WORK=SRC.parent/'work'
DEST=SRC/'results'
SMOL='https://huggingface.co/ggml-org/SmolVLM2-2.2B-Instruct-GGUF/resolve/1bc3c9f74ceafd4c8d4411cc9cf188bba3798f91/'
WEIGHTS={'vision':(VL,VISION),'smol':(SMOL,{
    'smol':('SmolVLM2-2.2B-Instruct-Q4_K_M.gguf','0cf76814555b8665149075b74ab6b5c1d428ea1d3d01c1918c12012e8d7c9f58'),
    'smol-projector':('mmproj-SmolVLM2-2.2B-Instruct-Q8_0.gguf','ae07ea1facd07dd3230c4483b63e8cda96c6944ad2481f33d531f79e892dd024')})}
INTENT={
    'R3':'A computational spatial form with varied heights and orientations. Rate only its visible form.',
    'L4':'Light after the rain. An inviting entrance on one side and a surprising look from another side.',
}
STANDARD='An outdoor meeting pavilion with a recognizable plan and silhouette.'
SCORES=('silhouette','rhythm','reuse','intent','space')
DESCRIPTION="""You see three views of the same architectural study made from repeated game props.
Design intent: {}
Rate the images together on these five criteria in order:
1. Is the silhouette readable?
2. Are rhythm and proportions convincing?
3. Are the repeated parts reused in original ways?
4. Does the scene fulfill the design intent?
5. Are spatial connections, supports and openings convincing?
Score each independently. 0 means failure, 1 weak, 2 partial, 3 convincing, 4 clearly fulfilled.
Return exactly five digits separated by spaces, one per criterion, no explanation."""
DIFFERENCE="""These three images use the same camera. How distinct are the three layouts and silhouettes?
0 = identical, 1 = nearly identical, 2 = partly distinct, 3 = all distinct, 4 = dramatically distinct.
Return a single digit. If all images are identical the correct score is 0."""
DECODE=dict(temperature=0,seed=20261212,repeat_penalty=1.0,max_tokens=24)
SETUP=dict(n_ctx=4096,n_threads=2,n_threads_batch=2,n_batch=256,n_gpu_layers=0,verbose=False)
GRAMMAR={n:'root ::= '+' " " '.join(['[0-4]']*n) for n in (1,5)}


def plan():
    rng=Random(20261212)
    codes=sorted(['K7','L4','N8','R3','T5'])
    compare=sorted(['T5','N8','K7'])
    rng.shuffle(codes)
    rng.shuffle(compare)
    views=['plan','iso','walk']
    cases=[]
    for i,order in enumerate((views,views[::-1])):
        for label in codes:
            cases.append(dict(key=f'{i+1}-{label}',files=[f'{label}-{v}.png' for v in order],
                              prompt=DESCRIPTION.format(INTENT.get(label,STANDARD)),n=5))
    for v in views[:2]:
        for key,order in [('f',compare),('r',compare[::-1]),('c',compare[:1]*3)]:
            cases.append(dict(key=v+'-'+key,files=[f'{code}-{v}.png' for code in order],
                              prompt=DIFFERENCE,n=1))
    assert len(cases)==16 and len({x['key'] for x in cases})==16
    return cases


def verify_images():
    records=json.loads((MEDIA/'frames.json').read_text())
    assert len(records)==15
    digest={}
    for v in ('plan','iso','walk'):
        group=[x for x in records if x['view']==v]
        assert len(group)==5 and len({json.dumps(x['camera_pose'],sort_keys=True) for x in group})==1
        for frame in group:
            file=frame['label']+'-'+v+'.png'
            data=(MEDIA/file).read_bytes()
            digest[file]=hashlib.sha256(data).hexdigest()
            assert digest[file]==frame['frame_sha256']
            assert frame['coverage']==frame['material_coverage']==frame['geometry_coverage']=='complete'
            with Image.open(MEDIA/file) as img:assert img.size==(672,504)
    assert len(set(digest.values()))==15
    return digest


def get_weights(name,download):
    url,weights=WEIGHTS[name]
    for k,(file,sha) in weights.items():
        target=WORK/'models'/(k+'.gguf')
        if download:fetch(url+file,target,sha)
        else:check(target,sha)


class Meter:
    """Read actual text/image chunk counts before inference. Delegate every call unchanged."""
    def __init__(self,module):
        self.module=module
        self.chunks=[]

    def __getattr__(self,name):
        return getattr(self.module,name)

    def mtmd_input_chunk_get_type(self,chunk):
        kind=self.module.mtmd_input_chunk_get_type(chunk)
        media=kind==self.module.MTMD_INPUT_CHUNK_TYPE_IMAGE
        self.chunks.append(['image' if media else 'text',int(self.module.mtmd_input_chunk_get_n_tokens(chunk))])
        return kind


def resolve(case):
    return [{'type':'image_url','image_url':{'url':'data:image/png;base64,'+
            base64.b64encode((MEDIA/file).read_bytes()).decode('ascii')}} for file in case['files']]+[
            {'type':'text','text':case['prompt']}]


def read(path):
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


def scores(n,text):
    if not re.fullmatch('[0-4]'+' [0-4]'*(n-1),text):
        return None
    return list(map(int,text.split()))


def run(name,out):
    from llama_cpp import Llama,LlamaGrammar
    from llama_cpp.llama_chat_format import Qwen25VLChatHandler,MTMDChatHandler
    digest=verify_images()
    get_weights(name,False)
    location=out/'responses.jsonl'
    done=read(location)
    cases=plan()
    assert [x['key'] for x in done]==[x['key'] for x in cases[:len(done)]]
    assert all(x['model']==name and all(x[k]==c[k] for k in c)
               for c,x in zip(cases,done))
    if len(done)==len(cases):return
    out.mkdir(parents=True,exist_ok=True)
    proj=str(WORK/'models'/(name+'-projector.gguf'))
    handler=(Qwen25VLChatHandler(clip_model_path=proj,verbose=False) if name=='vision' else
             MTMDChatHandler(clip_model_path=proj,use_gpu=False,verbose=False))
    model=Llama(model_path=str(WORK/'models'/(name+'.gguf')),chat_handler=handler,**SETUP)
    handler._init_mtmd_context(model)
    meter=Meter(handler._mtmd_cpp)
    handler._mtmd_cpp=meter
    for case in cases[len(done):]:
        meter.chunks=[]
        model.reset()
        model._ctx.kv_cache_clear()
        model.input_ids.fill(0)
        grammar=LlamaGrammar.from_string(GRAMMAR[case['n']],verbose=False)
        messages=[dict(role='user',content=resolve(case))]
        start=perf_counter()
        response=model.create_chat_completion(messages,grammar=grammar,**DECODE)
        duration=perf_counter()-start
        text=response['choices'][0]['message']['content']
        row=dict(model=name,**case,sha256=[digest[f] for f in case['files']],text=text,
                 scores=scores(case['n'],text),seconds=round(duration,4),chunks=meter.chunks,
                 usage=response['usage'],finish=response['choices'][0]['finish_reason'])
        with location.open('a') as log:
            print(json.dumps(row,ensure_ascii=False,separators=(',',':')),file=log)
        print(name,case['key'],text,round(duration,1),meter.chunks,response['usage'],flush=True)
        assert sum(1 for kind,_ in meter.chunks if kind=='image')>=3,meter.chunks
    model.close()


def summarize(name,src,out):
    digest=verify_images()
    logs=read(src/'responses.jsonl')
    assert len(logs)==len(plan())
    totals=Counter()
    lookup={}
    for case,row in zip(plan(),logs,strict=True):
        assert row['model']==name and all(row[k]==v for k,v in case.items())
        assert row['sha256']==[digest[f] for f in case['files']]
        assert row['scores']==scores(case['n'],row['text'])
        assert sum(1 for kind,_ in row['chunks'] if kind=='image')>=3
        for kind,n in row['chunks']:totals[kind+'_chunks_tokens']+=n
        totals.update(row['usage'])
        totals['seconds']+=row['seconds']
        lookup[row['key']]=row['scores']
    totals['seconds']=round(totals['seconds'],4)
    failures=[k for k,v in lookup.items() if v is None]
    detail={}
    for k in ('R3','K7','L4','T5','N8'):
        a,b=lookup['1-'+k],lookup['2-'+k]
        detail[k]=dict(forward=a,reverse=b,abs_delta=[abs(x-y) for x,y in zip(a,b)] if a and b else None)
    diff={}
    for v in ('plan','iso'):
        a,b,c=[lookup[v+'-'+s] for s in 'frc']
        same=(not all([a,b,c]) or c!=[0] or a==c or b==c)
        diff[v]=dict(forward=a,reverse=b,identical=c,abs_delta=abs(a[0]-b[0]) if a and b else None,
                     sensitive=not same)
    data=dict(model=name,handler='Qwen25VLChatHandler' if name=='vision' else 'MTMDChatHandler',
              setup=SETUP,decode=DECODE,grammar=GRAMMAR,axes=SCORES,totals=totals,scenes=detail,
              distinct=diff,invalid=failures,passed_both_controls=not failures and all(r['sensitive'] for r in diff.values()),
              unique_images=len(digest),image_presentations=len(logs)*3)
    out.mkdir(parents=True,exist_ok=True)
    text=json.dumps(data,ensure_ascii=False,indent=2)+'\n'
    (out/'summary.json').write_text(text)
    print(text)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['plan','fetch','run','report'])
    p.add_argument('name',nargs='?',choices=list(WEIGHTS),default='vision')
    p.add_argument('--src',type=Path)
    p.add_argument('--out',type=Path)
    args=p.parse_args()
    folder=args.out or WORK/args.name
    if args.action=='fetch':get_weights(args.name,True)
    elif args.action=='plan':print(json.dumps(dict(images=verify_images(),cases=plan(),grammar=GRAMMAR),indent=2))
    elif args.action=='run':run(args.name,folder)
    else:summarize(args.name,args.src or DEST/args.name,folder)
