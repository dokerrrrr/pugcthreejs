"""Optional external files for exact replication. No model or asset is silently installed."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from live.spec import MODELS

ROOT=Path(__file__).resolve().parent.parent
WORK=ROOT/'work'
CACHE=WORK/'tiktoken'
TIK={'cl100k_base':'223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7',
     'o200k_base':'446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d'}
JS='https://raw.githubusercontent.com/PlzDntKilMeh/pugc-editor/3bd69a10c3ad9ebe8f9aa44964a36784b7bce29b/scene-editor/codec/'
BLOBS={'pugc-codec-client.js':'c19ec25a21f48778e0469c52aab7e20e784e4d39',
       'aes256-ecb.js':'fe146bfc125858d3360d6110cf66abd7dd9356cb',
       'pugc-codec.js':'ab796a9dfafb4fb4aa25ecc8af69601a53b0b953'}
CLIP='https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/6b7c523703ae26e39be4b03774966f8571c7f523/'
PARTS={'preprocessor_config.json':'6f638fb9401a6d6296feff533ee7efe657b787c49f954f82f5906b36ef2a1b1f',
       'tokenizer.json':'f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd',
       'onnx/text_model_quantized.onnx':'73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a',
       'onnx/vision_model_quantized.onnx':'583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299'}
VL='https://huggingface.co/ggml-org/Qwen2.5-VL-3B-Instruct-GGUF/resolve/5037fcf163dd95d1e41d1974465f0898ed108ca2/'
VISION={'vision-projector':('mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf','980c9b2f78c04e6cff93d277ada09e768394f112d75db3b4e9dea8a69f9fb904'),
        'vision':('Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf','d02fe9b69ad8cadbbd228e387667af66612c44bed29ffc8eb1e7caf9ac486c12')}


def check(path,expected):
    if len(expected)==40:
        data=path.read_bytes()
        result=hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
    else:
        with path.open('rb') as f:
            result=hashlib.file_digest(f,'sha256').hexdigest()
    if result!=expected:
        raise ValueError(f'Unexpected digest for {path.name} {result}')
    print(path.name,result)


def fetch(url,path,expected):
    path.parent.mkdir(exist_ok=True,parents=True)
    if path.exists():
        check(path,expected)
        return
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        new=Path(tmp)/path.name
        subprocess.run(['curl','-fsSL','--max-time','2400','--retry','2','-o',new,url],check=True)
        check(new,expected)
        new.replace(path)


def tokens():
    # If the normal Azure location is unavailable, reconstruct from npm's official tiktoken.
    # Only the byte-for-byte expected BPE files are used.
    CACHE.mkdir(exist_ok=True,parents=True)
    tools=WORK/'tools'
    for k,d in TIK.items():
        url=f'https://openaipublic.blob.core.windows.net/encodings/{k}.tiktoken'
        file=CACHE/hashlib.sha1(url.encode()).hexdigest()
        if not file.is_file():
            enc=tools/'node_modules'/'tiktoken'/'encoders'/(k+'.json')
            if not enc.exists():
                subprocess.run(['npm','--prefix',tools,'install','--ignore-scripts','--no-audit',
                                '--no-fund','tiktoken@1.0.22'],check=True)
            ranks=json.loads(enc.read_text())['bpe_ranks'].split()
            assert ranks[:2]==['!','0']
            data=''.join(f'{p} {j}\n' for j,p in enumerate(ranks[2:])).encode()
            if hashlib.sha256(data).hexdigest()!=d:
                raise ValueError('Unexpected rank table')
            file.write_bytes(data)
        check(file,d)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('groups',nargs='+',choices=['codec','clip','vision','tokens',*MODELS])
    args=p.parse_args()
    for name in args.groups:
        if name=='tokens':
            tokens()
        elif name=='codec':
            for k,d in BLOBS.items():fetch(JS+k,WORK/'codec'/k,d)
        elif name=='clip':
            for k,d in PARTS.items():fetch(CLIP+k,WORK/'models'/'clip'/Path(k).name,d)
        elif name=='vision':
            for k,(file,d) in VISION.items():fetch(VL+file,WORK/'models'/(k+'.gguf'),d)
        elif name in MODELS:
            repo,revision,file,d=MODELS[name]
            fetch(f'https://huggingface.co/{repo}/resolve/{revision}/{file}',
                  WORK/'models'/(name+'.gguf'),d)


if __name__=='__main__':main()
