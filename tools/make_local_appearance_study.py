#!/usr/bin/env python3
"""Rebuild the post-study F fixture locally from authorized stock packs.

Keep all generated files private; they contain stock-derived content.
Do not use this generator to prepare or score a new blind author attempt.
"""
import argparse
import hashlib
from io import BytesIO
import json
from math import cos,sin,radians
from pathlib import Path
import os
import re
import struct
import subprocess
import sys
import zlib

# The tool writes only to its newly created outside-checkout output.
sys.dont_write_bytecode = True

import numpy as np
import PIL
from PIL import Image, features
import scipy
from scipy.spatial.transform import Rotation

from pugc_toolkit.appearance_palette import NativeAppearance
from pugc_toolkit.appearance_source import load_surface_scene
from pugc_toolkit.appearance_views_input import from_native_map, from_surface, to_cameras
from pugc_toolkit.appearance_views_render import raster, preview_rgb
from pugc_toolkit.appearance_views import compare_scenes
from pugc_toolkit.resources import CATALOG
from pugc_toolkit.triangle_index import TriangleIndex
from pugc_toolkit.ugc_project import new_game_project
from pugc_toolkit.ugc_storage import json_bytes

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED = ROOT / "docs/appearance/review/F"
PROTOCOL = PUBLISHED / "PROTOCOL.pre-author.md"
# Order and names match the original sha256sum transcript.
FROZEN_MEMBERS = ("packet/BRIEF.md", "packet/cameras.json", "packet/reference-views.png",
                  "packet/reference.glb", "sealed/PROTOCOL.md", "sealed/whole_controls.json")
SOURCE_TIMESTAMP = 1797982860  # Original authored fixture edit time; not now().
ORIGIN=np.array([51000.,51000.,1060.])
W,H=620,440
BRIEF = """# F: Sketch Exchange pavilion

Create a stock-only native PUBG PC UGC remake of the supplied complete small artists' waiting and exchange pavilion. The target is attainable using ordinary native props, but no list of parts, candidate previews, stock object IDs, source filenames, material bindings or provenance labels is provided. The anonymous source contains only shaped geometry, neutral groups, image textures and texture coordinates. Work from this packet and normal stock resources only. Do not seek the evaluator, original placements, other authors' work, or ask for candidate suggestions before freeze.

The target is reference.glb (right-handed Y-up meters, local game coordinates mapped by x,z,-y divided by 100). Apply only the fixed translation **[51000,51000,1060] cm**, no global extra rotation, scale or mirror. reference-views.png provides four source views; cameras.json defines matching physical frames in the native camera basis. The source omits the stock island. Capture ordinary full-site stock renders with and without the island when possible.

Keep the pale supported pavilion with its two-part green canopy and sheltered open front; the separate rear screen pieces and the opening between them; public seats; projecting diagonal timber landing and small stepped approach; contrast and direction of visible textures; and the color order of the four small enamel accent forms. The brief deliberately does not identify exact stock parts or explain a reconstruction. Material assignments must be ordinary stock; no custom textures, uploaded geometry, stock archive changes, marketing graphics, map devices, game-rule changes, or decoration that plugs the original openings.

Budget **30 ordinary static placements**. Submit your first complete verified PUGC and companion JSON before receiving an evaluator score. Include reproducible build inputs, timestamps/hashes, deliberate compromises, material coverage and actual image observations. No destructive operations or remote modifications are requested. This local study package is for private authoring only and must not be redistributed or committed. Do not republish the original GLB or textures.
"""


def sha(p):
 with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()

def run(*args,path=None):
 p=subprocess.run([sys.executable,"-B","-m","pugc_toolkit","--json",*map(str,args)],
         capture_output=True,text=True,timeout=120)
 if p.returncode: raise RuntimeError(p.stdout+"\n"+p.stderr)
 if path: path.write_text(p.stdout,encoding="utf8")
 return json.loads(p.stdout)["data"]

def transform(mesh,width,xy,z,angles):
 src=mesh.vertices*100
 m=Rotation.from_euler("xyz",angles,degrees=True)
 sc=np.round(np.asarray(width)/np.ptp(src,axis=0),2)
 if sc.min()<.09: raise ValueError(sc)
 w=m.apply(src*sc)
 low,high=w.min(0),w.max(0)
 pos=np.round(np.array([*xy,z])-np.array([*((low[:2]+high[:2])/2),low[2]])+ORIGIN,5)
 return dict(at_cm=pos.tolist(),scale=sc.tolist(),rotation_xyzw=m.as_quat().tolist()),w+pos

def uvstream(scene):
 pos=[]; uv=[]
 for t in scene.triangles:
  pos.append(t.vertices_cm); uv.append(t.uv)
 return np.asarray(pos),np.asarray(uv)

def make(sealed, pack, textures):
 base_path = sealed / "base.json"
 project = new_game_project("Blind native attainable study")
 project["game"]["editFileData"].update(createTime=SOURCE_TIMESTAMP, lastModifiedTime=SOURCE_TIMESTAMP)
 base_path.write_bytes(json_bytes(project))
 base = sha(base_path)
 placement=[]; roof=[]; points=[]
 def xy(x,y):
  a=radians(-19); return (475+cos(a)*x-sin(a)*y,-20+sin(a)*x+cos(a)*y)
 with NativeAppearance(pack,textures) as stock:
  def add(k,oid,dimensions,center,bottom,angles=(0,0,0)):
   mesh=stock.geometry(oid)
   t,w=transform(mesh,dimensions,center,bottom,angles)
   placement.append((k,oid,t)); return w[mesh.triangles]
  add("base",13001,(1020,610,33),(-40,15),23)
  for j,(u,z) in enumerate(((101,38),(302,38))):
   add(f"porch-{j}",13016,(200,305,18),xy(u,0),z,(0,0,-19+(90 if j==1 else 0))) if j==0 else add(f"porch-{j}",13016,(305,200,18),xy(u,0),z,(0,0,71))
  for j,(u,z) in enumerate(((421,28),(453,16),(485,4))):
   add(f"entry-{j}",13016,(188,32,14),xy(u,0),z,(0,0,71))
  for j,(cy,roll) in enumerate(((-130,8),(145,-8))):
   roof.append(add(f"roof-{j}",16152,(1015,285,22),(-39,cy),336,(roll,0,0)))
  rt=np.concatenate(roof)
  ix=TriangleIndex(rt.reshape(-1,3),np.arange(len(rt)*3).reshape(-1,3))
  for j,xy0 in enumerate(((-443,-211),(365,-211),(-443,225),(365,225))):
   hit,*_=ix.ray_cast((*tuple(np.asarray(xy0)+ORIGIN[:2]),ORIGIN[2]+230),(0,0,1),230)
   top=hit[2]-ORIGIN[2] if hit is not None else 348
   add(f"post-{j}",12005,(36,36,top-55.4),xy0,56)
  for j,(center,width) in enumerate(((-320,185),(130,287))):
   add(f"reed-screen-{j}",12046,(width,24,143),(center,273),56)
  add("seat-a",16052,(246,114,106),(-242,129),56,(0,0,-7))
  add("seat-b",16052,(224,101,99),(258,39),56,(0,0,70))
  # Two physically identical stock variants with different finishes. Exact native
  # negative control exchanges the two finishes without moving any geometry/UV.
  markers=((16037,-305,-147),(16038,-78,-147),(16038,36,146),(16037,285,145))
  for j,(oid,u,v) in enumerate(markers):
   x,y=xy(u+205,v)
   # Front row stays outside the central portal and ramp travel strip.
   add(f"enamel-marker-{j}",oid,(70,70,95),(x,y),40,(0,0,17+13*j))
   points.append((x,y))
  ca,cb=(stock.geometry(x) for x in (16037,16038))
  for f in ("vertices","triangles","triangle_uvs"):
   assert np.array_equal(getattr(ca,f),getattr(cb,f))
 assert 12<=len(placement)<=25
 def build(which,alt=False):
  operations=[]
  for k,oid,t in placement:
   if alt and k.startswith("enamel-marker-"):
    oid={16037:16038,16038:16037}[oid]
   operations.append(dict(op="add",id=k,fields={"objectId":oid,"assembly":"Study",**t}))
  recipe={"schema":1,"base_sha256":base,"operations":operations}
  (sealed/f"{which}.recipe.json").write_text(json.dumps(recipe,indent=2)+"\n",encoding="utf8")
  p=sealed/f"{which}.pugc"
  run("compose",base_path,sealed/f"{which}.recipe.json","--meshes",pack,"--out",p,path=sealed/f"{which}.publish.json")
  run("release-status",p,path=sealed/f"{which}.status.json")
  return p
 return build("oracle"),build("stock-finish-swap",True),points

def anonymous_glb(out,scene,permutation=False):
 """No object/material labels, assembly keys, paths, source IDs, atlas hash, or metadata."""
 g={"asset":{"version":"2.0"},"scene":0,"scenes":[{"nodes":[]}],"nodes":[],"meshes":[],
    "bufferViews":[],"accessors":[],"buffers":[],"materials":[],"images":[],"textures":[],
    "samplers":[{"wrapS":10497,"wrapT":10497,"minFilter":9987,"magFilter":9729}]}
 b=bytearray(); mats={}
 def push(data,target=None):
  b.extend(b"\0"*(-len(b)%4)); i=len(g["bufferViews"])
  desc={"buffer":0,"byteOffset":len(b),"byteLength":len(data)}
  if target:desc["target"]=target
  g["bufferViews"].append(desc);b.extend(data);return i
 def acc(data,kind):
  x=np.asarray(data,dtype="<f4"); i=len(g["accessors"])
  g["accessors"].append({"bufferView":push(x.tobytes(),34962),"componentType":5126,
    "count":len(x),"type":kind,"min":x.min(0).tolist(),"max":x.max(0).tolist()})
  return i
 order=np.random.default_rng(112358).permutation(len(scene.batches))
 for j,k in enumerate(order):
  batch=scene.batches[k]
  m=batch.material
  if m.texture is None or m.alpha_mode!="OPAQUE" or m.status!="textured" or batch.uv is None:
   raise ValueError("Blind source includes unresolved appearance; refusing author packet")
  if m not in mats:
   i=len(g["materials"])
   rgba=m.texture.rgba
   ny,nx=rgba.shape[:2]
   dx = max(1,nx//8); dy=max(1,ny//8)
   r=np.roll(rgba,shift=(dy,dx),axis=(0,1))
   if permutation: r=np.rot90(r)
   assert np.array_equal(r.sum((0,1),dtype=np.uint64),rgba.sum((0,1),dtype=np.uint64))
   f=BytesIO(); Image.fromarray(r).save(f,format="PNG")
   g["images"].append({"bufferView":push(f.getvalue()),"mimeType":"image/png"})
   g["textures"].append({"sampler":0,"source":i})
   g["materials"].append({"doubleSided":bool(m.double_sided),"alphaMode":"OPAQUE",
              "pbrMetallicRoughness":{"baseColorTexture":{"index":i},"baseColorFactor":m.factor.tolist(),
                                    "roughnessFactor":.85,"metallicFactor":0}})
   mats[m]=(i,dx/nx,dy/ny)
  i,u,v=mats[m]
  p=((batch.positions_cm-np.asarray(ORIGIN))/100)[:,:,[0,2,1]]*[1,1,-1]
  q=batch.uv+[u,v]+[2.0,-3.0]
  g["nodes"].append({"name":f"Group {j+1:03d}","mesh":j})
  g["scenes"][0]["nodes"].append(j)
  g["meshes"].append({"primitives":[{"attributes":{"POSITION":acc(p.reshape(-1,3),"VEC3"),
       "TEXCOORD_0":acc(q.reshape(-1,2),"VEC2")},"mode":4,"material":i}]})
 b.extend(b"\0"*(-len(b)%4))
 g["buffers"]=[{"byteLength":len(b)}]
 j=json.dumps(g,separators=(",",":")).encode(); j+=b" "*(-len(j)%4)
 # Check JSON only. Image bits have been decoded, shifted/re-encoded, and carry no ancillary source paths.
 if re.search(rb"objectId|TslGame|\\.webp|native|oracle|stock|\\.png|Baltic",j,re.I):
  raise AssertionError("private metadata leaked into author GLB")
 out.write_bytes(struct.pack("<4sII",b"glTF",2,28+len(j)+len(b))+
     struct.pack("<I4s",len(j),b"JSON")+j+struct.pack("<I4s",len(b),b"BIN\0")+b)
 return len(mats)

def cameras(packet):
 rows=[]
 for name,d,aim,span in (("front-overview",(1.05,-1.75,1.1),(105,65,200),1960),
   ("reverse-overview",(-1.1,1.65,.92),(105,65,200),1960),
   ("whole-plan",(0,0,1),(105,65,175),1960),
   ("low-approach",(.35,-1,.10),(105,65,205),1960)):
  target=np.asarray(aim)+ORIGIN; d=np.asarray(d,dtype=float); eye=target+4500*d/np.linalg.norm(d)
  rows.append({"name":name,"eye_cm":eye.tolist(),"target_cm":target.tolist(),"ortho_height_cm":span*H/W,
               "clip_cm":[15,8000]})
 (packet/"cameras.json").write_text(json.dumps({"resolution":[W,H],"cameras":rows},indent=2)+"\n",encoding="utf8")
 return to_cameras(rows,W,H)

def controls(p,n,src,rot,cams,sealed,pack,textures):
 def ls(path):return from_surface(load_surface_scene(path,origin_cm=ORIGIN,split=False))
 s=ls(src); vr=ls(rot)
 na=from_native_map(n,meshes=pack,textures=textures)
 packed=[]
 for case,source,candidate in (("attainable",s,p),("native_marker_swap",s,na),("same_histogram_uv_misrotation",vr,p)):
  actual=compare_scenes(source,candidate,cameras=cams,width=W,height=H,
      depth_tolerance_cm=40,normal_tolerance_deg=24,min_shared_px=100,min_support_fraction=.75)
  rows={}
  for name,x in actual["views"].items():
   g=x["geometry_only"];c=x["color"];a=x["base_color_support"]
   rows[name]=dict(iou=g["projected_mesh_silhouette_iou"],depth_cm=g["median_abs_depth_delta_on_front_overlap_cm"],
     support=a["matched_px"],lab=c["mean_oklab_distance"],physical_views_framed=x["reference"]["completely_framed"] and x["native"]["completely_framed"])
  packed.append({"arm":case,"views":rows})
 # Preserve that marker-swap truly retains every assembled native triangle and UV, not only the bbox.
 assert len(p.batches)==len(na.batches)
 assert all(np.array_equal(x.positions_cm,y.positions_cm) and np.array_equal(x.uv,y.uv)
            for x,y in zip(p.batches,na.batches,strict=True))
 vg,vu=uvstream(load_surface_scene(src,origin_cm=ORIGIN,split=False))
 rg,ru=uvstream(load_surface_scene(rot,origin_cm=ORIGIN,split=False))
 assert np.array_equal(vg,rg) and np.array_equal(vu,ru)
 assert all(v["iou"]>.995 and v["lab"]<.005 and v["physical_views_framed"]
            for v in packed[0]["views"].values())
 assert max(v["lab"] for v in packed[1]["views"].values())>.0008
 assert max(v["lab"] for v in packed[2]["views"].values())>.012
 (sealed/"whole_controls.json").write_text(json.dumps({"positions_and_uv_exact_in_both_negative_pairs":True,
               "scope":"verification bridge; Oklab diagnostics, separate from sealed primary F albedo/shape gates",
                "arms":packed},indent=2)+"\n",encoding="utf8")
 return s

def environment():
 return {"python": sys.version.split()[0], "numpy": np.__version__,
         "scipy": scipy.__version__, "pillow": PIL.__version__,
         "zlib_runtime": zlib.ZLIB_RUNTIME_VERSION, "libwebp": features.version("webp")}


def main(argv=None):
 parser = argparse.ArgumentParser(description=__doc__)
 parser.add_argument("--meshes", type=Path, required=True, help="Your authorized canonical native meshes ZIP")
 parser.add_argument("--textures", type=Path, required=True, help="Your authorized canonical native textures ZIP")
 parser.add_argument("--out", type=Path, required=True, help="A new directory outside the checkout")
 parser.add_argument("--ack-private", action="store_true",
                     help="Confirm that the generated study stays on your machine; do not publish it")
 args = parser.parse_args(argv)
 if not args.ack_private:
  parser.error("Pass --ack-private to confirm this private-only generation.")
 if not __debug__:
  parser.error("Run without Python optimization (-O) so the fixture's control checks execute.")
 out = args.out.resolve()
 if out.is_relative_to(ROOT) or any((parent / ".git").exists() for parent in out.parents):
  parser.error("--out must be outside Git checkouts.")
 if os.path.lexists(args.out) or os.path.lexists(out) or not out.parent.is_dir():
  parser.error("--out must not exist; create its parent separately.")
 pack, textures = args.meshes.resolve(), args.textures.resolve()
 if not pack.is_file() or not textures.is_file():
  parser.error("Supply both local canonical stock ZIP files.")
 canonical = json.loads((CATALOG/"pack_contents.json").read_bytes())
 if sha(pack) != canonical["models_zip_sha256"] or sha(textures) != canonical["textures_zip_sha256"]:
  parser.error("The supplied ZIP bytes do not match the canonical local stock packs.")
 published = json.loads((PUBLISHED/"review.json").read_bytes())
 frozen = published["frozen_inputs"]
 identities = published["review_inputs"]
 if set(frozen) != set(FROZEN_MEMBERS) or sha(PROTOCOL) != frozen["sealed/PROTOCOL.md"]:
  parser.error("The repository's pre-author protocol or frozen member list is not exact.")
 out.mkdir(mode=0o700)
 packet, sealed = out/"packet", out/"sealed"
 packet.mkdir()
 sealed.mkdir()
 (packet/"BRIEF.md").write_bytes(BRIEF.encode("utf8"))
 (sealed/"PROTOCOL.md").write_bytes(PROTOCOL.read_bytes())
 a,n,points=make(sealed,pack,textures)
 p=from_native_map(a,meshes=pack,textures=textures)
 cp=packet/"reference.glb"; npth=sealed/"rot90.glb"
 count=anonymous_glb(cp,p)
 anonymous_glb(npth,p,permutation=True)
 cam=cameras(packet)
 sc=controls(p,n,cp,npth,cam,sealed,pack,textures)
 sheet=Image.new("RGB",(W*2,H*2))
 for i,c in enumerate(cam):
  pix=preview_rgb(raster(sc,c,W,H),shaded=True)
  sheet.paste(Image.fromarray(pix),((i%2)*W,(i//2)*H))
 sheet.save(packet/"reference-views.png",optimize=True)
 (sealed/"marker-locations.json").write_bytes((json.dumps(points)+"\n").encode("utf8"))
 measured = {name: sha(out/name) for name in FROZEN_MEMBERS}
 comparisons = {name: {"exact": measured[name] == expected, "expected": expected,
                       "actual": measured[name]} for name, expected in frozen.items()}
 for name, actual in (
     ("oracle_pair_sha256",p.identity["pair_sha256"]),
     ("stock_swap_pair_sha256",run("release-status",n)["pair_sha256"]),
     ("rotated_glb_sha256",sha(npth)),
     ("marker_locations_sha256",sha(sealed/"marker-locations.json")),
 ):
  expected=identities[name]
  comparisons[name]={"exact": actual == expected, "expected": expected, "actual": actual}
 exact=all(c["exact"] for c in comparisons.values())
 report={"schema":"pugc-appearance-local-study/1","original_seal_reproduced":exact,
         "environment":environment(),"comparisons":comparisons,"texture_count":count,
         "placement_count":p.identity["placements"],"local_numeric_controls_pass":True}
 (out/"local-reproduction.json").write_bytes(json_bytes(report))
 if not exact:
  differences=", ".join(k for k,v in comparisons.items() if not v["exact"])
  print(f"Local controls ran; original freeze not reproduced ({differences}). "
        "No FREEZE.sha256 written; see the private local-reproduction.json.", file=sys.stderr)
  return 1
 # Use measured bytes, never refresh the published expected digests.
 (sealed/"FREEZE.sha256").write_bytes("".join(f"{measured[name]}  {name}\n" for name in FROZEN_MEMBERS).encode("ascii"))
 print(json.dumps({"original_seal_reproduced":True,"textures":count,
                   "placements":p.identity["placements"],"output":str(out)}))
 return 0


if __name__=="__main__":
 raise SystemExit(main())
