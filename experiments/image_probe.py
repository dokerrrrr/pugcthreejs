"""Compare silhouettes with a separate frozen visual embedding model. Not an aesthetic score."""
from itertools import combinations
import json
from pathlib import Path

import numpy as np
from PIL import Image

from fixtures import ROOT,dump,read
from visual import CAMERAS,LABELS,OUT

TEXT=['a ring of pillars arranged in a circle','two parallel rows of rising steps',
      'a sinuous wavy line of pillars']
KEY={'N8':0,'T5':1,'K7':2}
PATH=ROOT/'work/models/clip'


def unit(v):
    return v/np.linalg.norm(v)


def run():
    import onnxruntime as ort
    from tokenizers import Tokenizer
    opts=ort.SessionOptions()
    opts.intra_op_num_threads=1
    def session(name):
        return ort.InferenceSession(str(PATH/(name+'_model_quantized.onnx')),opts,
                                    providers=['CPUExecutionProvider'])
    enc=Tokenizer.from_file(str(PATH/'tokenizer.json'))
    text=session('text')
    vision=session('vision')
    prompts=np.array([unit(text.run(None,{'input_ids':np.array([enc.encode(c).ids],dtype='int64')})[0][0])
                      for c in TEXT])
    config=read(PATH/'preprocessor_config.json')
    mean=np.array(config['image_mean'])
    std=np.array(config['image_std'])
    result=[]
    vectors={}
    for label in sorted(LABELS):
        for view in CAMERAS:
            image=Image.open(OUT/f'{label}-{view}.png').convert('RGB')
            # Standard resized shortest side and square centre crop. Input only, no image rewriting.
            w,h=image.size
            image=image.resize((int(224*w/h),224),Image.Resampling.BICUBIC)
            x=(image.width-224)//2
            tensor=((np.asarray(image)[:,x:x+224,:]/255-mean)/std).transpose(2,0,1)
            v=unit(vision.run(None,{'pixel_values':np.float32(tensor[None])})[0][0])
            vectors[label,view]=v
            if label in KEY:
                scores=prompts@v
                result.append(dict(label=label,view=view,cosines=scores.tolist(),expected=KEY[label],
                                   predicted=int(scores.argmax()),ok=bool(scores.argmax()==KEY[label])))
    distances=[]
    for a,b in combinations(sorted(LABELS),2):
        d={view:float(1-vectors[a,view]@vectors[b,view]) for view in CAMERAS}
        distances.append(dict(pair=a+'/'+b,**d))
    stats=dict(model='Xenova/clip-vit-base-patch32',quantized=True,prompts=TEXT,trials=result,
               correct=sum(t['ok'] for t in result),total=len(result),image_distance=distances)
    dump(OUT/'clip.json',stats)
    print(stats['correct'],stats['total'])


if __name__=='__main__':run()
