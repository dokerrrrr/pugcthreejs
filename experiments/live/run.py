"""Run from repo root. Each trial starts without previous messages or cached prefix."""
import argparse
from hashlib import file_digest
import itertools
import json
from pathlib import Path
from random import Random
from time import perf_counter

from check import prepare,verify
from spec import CARDS,SYSTEM,MODELS,SETTINGS,TASKS,SEEDS

REPLY = "Validation failed. {}. Return a complete corrected answer in the same format. No explanations."


def chat(messages):
    return ''.join(f'<|im_start|>{role}\n{content}<|im_end|>\n' for role,content in messages) + '<|im_start|>assistant\n'


def run(key,out):
    from llama_cpp import Llama
    file=Path('work/models')/(key+'.gguf')
    with file.open('rb') as src:
        assert file_digest(src,'sha256').hexdigest()==MODELS[key][3]
    root=Path('work/live')/key
    prepare(root)
    model=Llama(model_path=str(file),n_ctx=2048,n_threads=2,n_threads_batch=2,n_batch=256,verbose=False)
    out.mkdir(exist_ok=True,parents=True)
    dest=out/(key+'.jsonl')
    done=set()
    if dest.is_file():
        for line in dest.read_text().splitlines():
            x=json.loads(line)
            done.add((x['task'],x['interface'],x['seed']))
    plan=list(itertools.product(range(len(TASKS)),CARDS,SEEDS))
    Random(20261212).shuffle(plan)
    for idx,(task,fmt,seed) in enumerate(plan):
        if (task,fmt,seed) in done:
            continue
        messages=[('system',SYSTEM+CARDS[fmt]),('user',TASKS[task])]
        attempts=[]
        for t in range(2):
            model.reset()
            prompt=chat(messages)
            start=perf_counter()
            result=model.create_completion(prompt,seed=seed+1000*t,stop=['<|im_end|>','<|endoftext|>'],**SETTINGS)
            elapsed=perf_counter()-start
            answer=result['choices'][0]['text']
            feedback=verify(fmt,answer,task,root)
            attempts.append(dict(**result['usage'],seconds=round(elapsed,3),text=answer,
                                 finish=result['choices'][0]['finish_reason'],**feedback))
            if feedback['ok']:
                break
            messages.extend([('assistant',answer),('user',REPLY.format(feedback['error']))])
        with dest.open('a') as f:
            print(json.dumps(dict(model=key,task=task,interface=fmt,seed=seed,attempts=attempts),
                             separators=(',',':'),ensure_ascii=False),file=f)
        print(key,idx+1,fmt,task,seed,feedback['ok'],len(attempts),round(elapsed,1),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('model',choices=MODELS)
    p.add_argument('--out',type=Path,default=Path('work/live/log'))
    args=p.parse_args()
    run(args.model,args.out)
