"""Build original unseen creator-study inputs; contains no native placements or solutions."""
from pathlib import Path
import json, runpy, sys
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
core = runpy.run_path(str(ROOT / "examples/appearance-trials/build_reference.py"))
O = [51000,51000,1060]

def make(kind, out):
    s = core["Study"]()
    if kind == "portico":
        boxes = [
            ("landing","slate_pavers",-390,390,-215,215,20,45),
            ("left pier","pale_concrete",-285,-235,-105,-55,45,310),
            ("right pier","pale_concrete",185,235,-105,-55,45,310),
            ("back stripe","warm_brick",-285,235,125,160,45,310),
            ("roof","charcoal_seam",-315,260,-140,174,310,335),
            ("side seat","timber boards",275,357,-60,100,45,88),
        ]
    else:
        boxes = [
            ("front terrace","sandstone_tiles",-390,365,-230,110,20,44),
            ("left brick wing","warm_brick",-355,-105,57,105,44,230),
            ("right brick wing","warm_brick",55,310,57,105,44,230),
            ("bridge lintel","pale_concrete",-105,55,57,105,203,230),
            ("sign footing","pale_concrete",199,272,-167,-99,44,73),
            ("blue marker","ink_enamel",218,251,-151,-119,73,198),
            ("rear step","slate_pavers",-120,75,110,173,22,44),
        ]
    for box in boxes:
        s.rect(*box)
    images = {name:core["texture"](name) for name in sorted({b[1] for b in boxes})}
    out.mkdir(parents=True, exist_ok=True)
    core["glb"](s,images,out/"reference.glb")
    cams=[]
    for name,offset in [('arrival',(670,-1080,520)),('reverse',(-730,1210,730)),('front',(0,-1300,145)),('plan',(0,0,1450))]:
        target=np.array(O)+[0,0,145]
        cams.append(dict(name=name,eye_cm=(target+offset).tolist(),target_cm=target.tolist(),ortho_height_cm=640,clip_cm=[1,8000]))
    (out/"cameras.json").write_text(json.dumps(dict(resolution=[576,384],cameras=cams),indent=2)+'\n')

if __name__ == "__main__":
    make(sys.argv[1], Path(sys.argv[2]))
