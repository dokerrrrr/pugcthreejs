"""A measured plan derived from our own example A. Shows calibration, not image-to-3D inference."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import numpy as np
from PIL import Image,ImageDraw
from pugc_toolkit import refscene,refviews

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
src=ROOT/"examples/reference-remake-trials/A/reference.obj"
ref=refscene.build(src,units_cm=1,up_axis="Z",origin_cm=(51000,51000,1060))
chunks=list(refviews.triangles(ref));cam=refviews._camera(chunks,"plan",512)
pic,_=refviews.raster(chunks,cam,512);im=Image.fromarray(pic);draw=ImageDraw.Draw(im)
p=ref["parts"][0];lo,hi=np.asarray(p["bounds_cm"])
points=[[lo[0],lo[1]],[hi[0],lo[1]],[hi[0],hi[1]]]
_,c,pitch=cam
uvs=[np.rint((q-c)/pitch*[1,-1]+255.5).astype(int).tolist() for q in points]
for tag,(u,v) in zip("ABC",uvs,strict=True):
    draw.line((u-5,v,u+5,v),fill=(198,36,66),width=2);draw.line((u,v-5,u,v+5),fill=(198,36,66),width=2)
    draw.text((u+7,v-13),tag,fill=(114,17,40))
out=HERE/"gallery-plan.png";im.save(out)
cmd=[sys.executable,"-m","pugc_toolkit","--json","reference","image",str(out),"--kind","plan"]
for uv,xy in zip(uvs[:2],points[:2],strict=True):cmd += ["--tie",*map(str,[*uv,*xy])]
cmd+=["--pixel",*map(str,uvs[2])]
with tempfile.TemporaryDirectory() as temp:
    reply=json.loads(subprocess.check_output(cmd,cwd=temp))["data"]
observed=reply["plan"]["projections"][0]["xy_cm"]
report={"input":"gallery-plan.png","geometry_source":"original Trial A, rasterized orthographic view",
        "A_B_ties":reply["plan"]["controls"],"withheld_C_pixel":uvs[2],"withheld_C_game_xy_cm":points[2],
        "projected_C_xy_cm":observed,"error_cm":float(np.linalg.norm(np.asarray(observed)-points[2])),
        "cm_per_pixel":reply["plan"]["cm_per_pixel"],"heights_recovered":False,"image_sha256":reply["sha256"]}
(HERE/"measurement.json").write_text(json.dumps(report,indent=2)+"\n")
print(report)
