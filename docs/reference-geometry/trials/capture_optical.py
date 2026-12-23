#!/usr/bin/env python3
"""Capture the two fixed review views with stock textures and attached coverage reports."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image

from evaluate import ORIGIN, ROOT, CAMERAS
from curve_reference import CAMERAS_C

CHOICES = {"A":(0,1),"B":(0,1),"C":(1,2)}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case",required=True,choices=CHOICES)
    ap.add_argument("--map",required=True,type=Path)
    ap.add_argument("--meshes",required=True,type=Path)
    ap.add_argument("--textures",required=True,type=Path)
    ap.add_argument("--chromium",required=True,type=Path)
    ap.add_argument("--out",required=True,type=Path)
    a=ap.parse_args()
    out=a.out.resolve()
    out.mkdir(exist_ok=True,parents=True)
    specs=CAMERAS_C if a.case=="C" else CAMERAS[a.case]
    size=(840,570)
    result=[]
    for i in CHOICES[a.case]:
        name,direction,aim,width=specs[i]
        target=np.asarray(aim)+ORIGIN
        direction=np.asarray(direction,dtype=float)
        eye=target+3500*direction/np.linalg.norm(direction)
        report=out/(name+".render.json")
        frame=out/(name+".png")
        argv=[sys.executable,"-B","-m","pugc_toolkit","--json","preview",str(a.map.resolve()),
              "--meshes",str(a.meshes.resolve()),"--textures",str(a.textures.resolve()),
              "--chromium",str(a.chromium.resolve()),"--offline","--no-island","--mode","textured",
              "--binding-policy","best-effort","--allow-partial-materials",
              "--style","material-check","--eye-cm",*map(str,eye),
              "--target-cm",*map(str,target),"--ortho-height-cm",str(width*size[1]/size[0]),
              "--clip-cm","10","8000","--size",*map(str,size),"--out",str(frame),"--report",str(report)]
        submit=subprocess.run(argv,cwd=ROOT,capture_output=True,text=True,timeout=240)
        try:
            reply=json.loads(submit.stdout)
        except json.JSONDecodeError:
            reply={"ok":False,"stdout":submit.stdout,"stderr":submit.stderr}
        (out/(name+".cli.json")).write_text(json.dumps({"argv":argv,"returncode":submit.returncode,
                                                       "reply":reply},indent=2)+"\n",encoding="utf8")
        # The toolkit's viewer coordinate basis is reflected relative to the neutral
        # CPU comparison camera. Preserve original PNG; make an orientation-matched copy.
        if frame.is_file():
            with Image.open(frame) as im:
                im.transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(out/(name+"-matched.png"))
        data=reply.get("data") or {}
        result.append({"view":name,"exit":submit.returncode,"image":frame.name if frame.exists() else None,
                       "report":report.name if report.exists() else None,
                       "observed_map":data.get("pugc_sha256"),"geometry":data.get("geometry_coverage"),
                       "material":data.get("material_coverage"),"material_counts":data.get("material_counts"),
                       "diagnostics":reply.get("diagnostics")})
    print(json.dumps(result,indent=2))
    (out/"capture-index.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")
if __name__=="__main__": main()
