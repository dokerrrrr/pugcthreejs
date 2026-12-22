"""Three equal native cameras and blinded, balanced peer presentation with one duplicate per rater."""
import json, os, sys
from pathlib import Path
from PIL import Image,ImageDraw
from gateway import ROOT,WORK,SUB
from fixtures import read,dump,file_sha
from visual import render
CAMERAS={
'plan':['--eye-cm',40000,50999,7050,'--target-cm',40000,51000,1250,'--ortho-height-cm',2900],
'iso':['--eye-cm',43000,47700,3650,'--target-cm',40000,51000,1270,'--ortho-height-cm',2900],
'walk':['--eye-cm',41750,50740,1250,'--target-cm',39600,51050,1270,'--fov-deg',59]}
# Each judge sees two unfamiliar sources (not their creation or transfer), each source twice overall.
VIEWS={'A':['C','D','C'],'B':['E','D','D'],'C':['E','A','E'],'D':['A','B','B'],'E':['C','B','C']}
CODES={'A':['K4','R6','J8'],'B':['V9','B4','X1'],'C':['T6','F3','U2'],'D':['P7','M1','A5'],'E':['C3','Z8','H2']}
def main():
    out=WORK/'frames';out.mkdir(parents=True,exist_ok=True)
    for who in SUB:
        expected=WORK/'log'/who/'O'
        attempts=sorted(expected.glob('[12].json'))
        if not attempts or not read(attempts[-1])['ok']:continue
        d=WORK/'O'/who
        for v,cam in CAMERAS.items():
            name=who+'-'+v
            if (out/(name+'.meta')).is_file():continue
            _,meta=render(d/'O.pugc',out/(name+'.png'),cam,size=(672,504))
            dump(out/(name+'.meta'),meta);print(name,meta['visible'],meta['fill'],flush=True)
        pics=[Image.open(out/(who+'-'+v+'.png')).convert('RGB') for v in CAMERAS]
        plate=Image.new('RGB',(1344,930),(22,26,26));g=ImageDraw.Draw(plate)
        for i,im in enumerate(pics[:2]):plate.paste(im,(i*672,22))
        plate.paste(pics[2].resize((560,420)),(392,510))
        for x,l in [(8,'01 / PLAN'),(680,'02 / AXONOMETRIC'),(395,'03 / EYE HEIGHT')]:g.text((x,2 if x!=395 else 510),l,fill='white',stroke_width=1,stroke_fill='black')
        plate.save(out/(who+'.jpg'),quality=89,subsampling=0)
    for w,authors in VIEWS.items():
        box=WORK/'blind'/w;box.mkdir(parents=True,exist_ok=True)
        for code,src in zip(CODES[w],authors):
            orig=out/(src+'.jpg')
            if orig.exists():(box/(code+'.jpg')).write_bytes(orig.read_bytes())
    rows=[read(p) for p in sorted(out.glob('*.meta'))]
    if len(rows)==15:
        for cam in CAMERAS:
            metas=[read(out/(k+'-'+cam+'.meta')) for k in SUB];assert len({json.dumps(m['camera_pose'],sort_keys=True) for m in metas})==1
        print('Verified 3 camera equalities',flush=True)
if __name__=='__main__':main()
