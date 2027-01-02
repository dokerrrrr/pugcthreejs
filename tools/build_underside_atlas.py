"""Bake underside *geometry* risks. Double-sided preview is deliberately not changed.
Build dependency: geometry extra + SciPy + C compiler; reading the baked index uses only stdlib.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
import gzip
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pugc_toolkit.appearance_palette import NativeAppearance
from pugc_toolkit.prop_atlas import labels
from pugc_toolkit.resources import CATALOG, MESHES, PROFILE, TEXTURES
from tools.atlas_material_review import load_reviews, apply_review
from tools.build_prop_atlas import library, BASES

# Categories are a starting point, not an exclusion by ID range. Individually reviewed
# exceptions are equipment, vehicles, discrete fragments or reusable prefab components.
HOUSE_PROPS = {
    10008:"radar_antenna_equipment", 10033:"separate_ruin_debris", 10034:"separate_ruin_debris",
    10074:"gantry_crane_equipment", 10224:"mobile_trailer", 10225:"rail_vehicle", 10226:"rail_vehicle",
    10281:"industrial_vessel", 10305:"industrial_vessels_and_pipes", 10306:"industrial_vessels_and_pipes",
    10311:"rail_vehicle", 10312:"rail_vehicle", 10412:"floating_deck_module", 10461:"ship", 10462:"ship",
    10469:"crane_equipment", 10483:"pot_collection", 10520:"ramp_module", 10701:"rail_vehicle",
}
OTHER_BUILDS = {14011:"whole_bridge",14021:"whole_bridge",16025:"fortification_tower",
                16072:"fixed_radio_tower",16131:"bus_shelter"}
AXIAL_SIZES = (133, 320)
OBLIQUE_SIZE = 160
EYES = [("bottom", (0.,0.,-1.)), ("east_below",(.5,0.,-1.)), ("west_below",(-.5,0.,-1.)),
        ("north_below",(0.,.5,-1.)), ("south_below",(0.,-.5,-1.))]


def scope(oid, category, identity):
    if oid in OTHER_BUILDS: return False, OTHER_BUILDS[oid]
    if oid in HOUSE_PROPS: return True, HOUSE_PROPS[oid]
    if category in {"SmallHouse","MediumHouse","LargeHouse"}: return False, "building_or_complete_structure:" + identity
    return True, "native_prop_or_reusable_component"


def classification(low, high, obliques, downward_area, projected_area, sheet_material):
    """Stable coherent geometric loss is required. No threshold can turn a local sample into a client test."""
    def robust(v):
        return (v["loss"] >= 12 and v["fraction"] >= .001 and v["core"] >= 1)
    if min(low["covered"],high["covered"]) < 12: return "review"
    if robust(low) and robust(high):
        if sheet_material: return "review_material"
        if (low["loss"] == low["covered"] and high["loss"] == high["covered"] and
               downward_area <= max(projected_area*1e-10,1e-16)): return "open"
        return "partial"
    if high["loss"] or low["loss"]: return "review_trace"
    if any(robust(v) for v in obliques): return "oblique_only"
    return "no_axial_loss"


def _basis(eye):
    eye=np.asarray(eye,float); eye/=np.linalg.norm(eye)
    u=np.cross((0.,0.,1.),eye)
    if np.linalg.norm(u)<1e-9: return BASES["-z"]
    u/=np.linalg.norm(u)
    return np.stack((u,np.cross(eye,u),eye))


class Model:
    def __init__(self,native,oid,reviews):
        g=native.geometry(oid)
        if not len(g.triangles): raise ValueError(f"empty geometry: {oid}")
        rows={k:m for k,m in native.materials(oid).items() if k.strip().casefold() not in {"","none"}}
        for key,m in list(rows.items()):
            if m.entry and m.entry.casefold().startswith("tslgame/content/assets/world/buildings/textures/masks/"):
                rows[key]=replace(m,status="unknown",texture=None)
            elif key in reviews: rows[key]=apply_review(native,m,reviews[key])
        self.mats=["unassigned",*rows]; looks={name:i for i,name in enumerate(self.mats)}
        self.xyz=np.ascontiguousarray(g.vertices,np.float32)
        self.idx=np.ascontiguousarray(g.triangles,np.int32)
        self.uv=np.ascontiguousarray(g.triangle_uvs,np.float32)
        self.uvok=np.ascontiguousarray(np.isfinite(self.uv).all((1,2)) & (np.max(np.abs(self.uv),(1,2))<1e7)
                                        & (np.ptp(self.uv,axis=1).max(1)>1e-9),np.uint8)
        self.slots=np.zeros(len(self.idx),np.int32)
        for s in g.sections:
            self.slots[s.first_triangle:s.first_triangle+s.triangle_count]=looks.get(s.material,0)
        self.images=[None]+[np.ascontiguousarray(m.texture) if m.texture is not None else None for m in rows.values()]
        self.wh=np.array([(0,0) if im is None else im.shape[1::-1] for im in self.images],np.int32)
        self.imptr=np.array([im.ctypes.data if im is not None else 0 for im in self.images],np.uintp)
        self.zeros=np.zeros_like(self.imptr)
        self.cut=np.array([0]+[255*(m.alpha_cutoff if m.alpha_mode=="mask" else .5 if m.alpha_mode=="blend" else 0)
                               for m in rows.values()],np.float32)
        t=self.xyz[self.idx].astype(float);self.n=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);del t
        self.alpha_sensitive=[i for i,m in enumerate(rows.values(),1) if m.alpha_mode in {"mask","blend"}]
        self.total_tris=len(self.idx)

    def pose(self,Q):
        p=self.xyz @ Q.T
        lo=p.min(0);hi=p.max(0); span=hi-lo
        # Sample in tight projection independently on both axes (not an aspect-distorted display).
        # Preserve physical aspect ratio when rendering images for a review.
        mat=np.ascontiguousarray(np.column_stack((Q,-(hi+lo)/2)) / np.maximum(span*.505,1e-7)[:,None],np.float32)
        return mat, span

    def render(self,draw,size,M,front=None,geometry_only=False):
        arrays=(self.idx,self.uv,self.uvok,self.slots)
        if front is not None: arrays=tuple(np.ascontiguousarray(a[front]) for a in arrays)
        idx,uv,uvok,slots=arrays
        depth=np.full((size,size),-2,np.float32);owner=np.full((size,size),-1,np.int32)
        observed=np.zeros((size,size),np.uint8);rgba=np.zeros((size,size,4),np.uint8)
        pointers=[a.ctypes.data for a in (self.xyz,idx,uv,uvok,slots,self.zeros if geometry_only else self.imptr,
                                           self.wh,self.cut,M)]
        draw(len(idx),size,*pointers,0.,*(a.ctypes.data for a in (depth,owner,observed,rgba)))
        return owner,observed,rgba

    def compare(self,draw,size,Q):
        M,span=self.pose(Q); front=(self.n @ Q[2])>0
        ref,known,colref=self.render(draw,size,M)
        viewed,_,colfront=self.render(draw,size,M,front)
        geom,_,_=self.render(draw,size,M,front,geometry_only=True)
        mask=ref>=0
        # Background only, never grazing an internal surface. Geometry-only foreground
        # prevents alpha cutouts or missing texture bindings from creating a gap.
        loss=mask & (geom<0)
        if np.any(loss & (viewed>=0)): raise ValueError("material generated coverage without a triangle")
        cnt=int(mask.sum()); missing=int(loss.sum())
        stats=dict(covered=cnt,loss=missing,fraction=round(missing/max(1,cnt),8),
                   core=int(ndimage.binary_erosion(loss,np.ones((3,3),bool)).sum()),
                   alpha_only=int(np.sum(mask&(viewed<0)&(geom>=0))),
                   missing_rgb_loss=int(np.sum(loss & (known==0))),
                   masked_loss=int(np.sum(loss & np.isin(ref,self.alpha_sensitive))))
        return stats,span,(colref,colfront),loss


def visual(im,span):
    # Composite on a checkerboard so a dark opaque surface is NOT visually identical to transparency.
    size=im.shape[0]
    px=np.indices((size,size));ch=((px[0]//13+px[1]//13)%2).astype(bool)
    bg=np.empty((size,size,3),np.uint8);bg[:]=(49,67,86);bg[ch]=(78,102,121)
    bg[im[:,:,3]!=0]=im[im[:,:,3]!=0,:3]
    return Image.fromarray(bg)


def fingerprint(rgb): return sha256(np.asarray(rgb).tobytes()).hexdigest()


def analyse(native,draw,oid,reviews,dir):
    m=Model(native,oid,reviews); d=dir/str(oid);d.mkdir(exist_ok=True)
    views={}; pairs={}
    for i,(name,eye) in enumerate(EYES):
        Q=_basis(eye)
        for j,size in enumerate(AXIAL_SIZES if i==0 else (OBLIQUE_SIZE,)):
            stats,span,images,loss=m.compare(draw,size,Q)
            key="bottom_low" if i==0 and j==0 else name
            views[key]=stats
            if key=="bottom_low":continue
            # Save full-resolution, unscaled RGB comparison; UI restores aspect from span.
            hashes=[]
            for mode,im in zip(("both","front"),images):
                pic=visual(im,span); hashes.append(fingerprint(pic))
                pic.save(d/f"{name}_{mode}.webp",lossless=True,method=1)
            pairs[key]={"rgb":hashes,"xy_span_m":np.round(span[:2],7).tolist(),"size":size}
    low,high=views["bottom_low"],views["bottom"]
    uv=float(np.maximum(m.n[:,2],0).sum()/2);dv=float(np.maximum(-m.n[:,2],0).sum()/2)
    foliage=labels()[oid]["finish_hints"]
    sheet_like=(bool(set(foliage)&{"leaves","foliage"}) or "tree" in labels()[oid]["english"]
                or bool(high["loss"] and (high["masked_loss"]/high["loss"]>.65 or
                                            high["missing_rgb_loss"]/high["loss"]>.65)))
    status=classification(low,high,list(views.values())[2:],dv,uv,sheet_like)
    evidence={"id":oid,"status":status,"triangles":m.total_tris,"up_area_m2":round(uv,9),
              "down_area_m2":round(dv,9),"views":views,"pairs":pairs}
    (d/"proof.json").write_text(json.dumps(evidence,separators=(",",":"),allow_nan=False))
    return oid,status


def group(task):
    ids,mesh,tex,so,output=task;reviews=load_reviews();draw=library(so)
    with NativeAppearance(mesh,tex) as native:
        if not(native.identity["canonical_mesh_pack"] and native.identity["canonical_texture_pack"]):
            raise ValueError("Canonical LFS archives required.")
        native._image=lru_cache(maxsize=8)(native._decode)
        for n,oid in enumerate(ids,1):
            analyse(native,draw,oid,reviews,output)
            native.library._geometry.cache_clear()
            if n%20==0: print(f"{oid}: {n}/{len(ids)}",flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--cache",type=Path,required=True)
    p.add_argument("--output",type=Path,default=CATALOG/"atlas"/"undersides.json.gz")
    p.add_argument("--workers",type=int,default=2);p.add_argument("--meshes",type=Path,default=MESHES)
    p.add_argument("--textures",type=Path,default=TEXTURES); args=p.parse_args()
    if not 1<=args.workers<=16: p.error("--workers must be between 1 and 16")
    args.cache.mkdir(exist_ok=True,parents=True)
    profiles=json.loads(PROFILE.read_bytes())["objects"]; names=labels()
    rows={};eligible=[]
    for k,meta in sorted(profiles.items(),key=lambda i:int(i[0])):
        if meta["type"]!="Prop":continue
        oid=int(k); ok,why=scope(oid,meta["category"],names[oid]["english"])
        rows[k]={"scope_reason":why,"status":"excluded"} if not ok else {"scope_reason":why}
        if ok:eligible.append(oid)
    print(f"Audit {len(eligible)}/{len(rows)}; {len(rows)-len(eligible)} excluded",flush=True)
    pack=json.loads((CATALOG/"pack_contents.json").read_bytes())
    with tempfile.TemporaryDirectory() as tmp:
        so=Path(tmp)/"draw.so"
        subprocess.run(["cc","-O2","-shared","-fPIC",str(ROOT/"tools"/"atlas_raster.c"),"-lm","-o",str(so)],check=True)
        jobs=[(eligible[i::args.workers],args.meshes,args.textures,so,args.cache) for i in range(args.workers)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:list(pool.map(group,jobs))
    for oid in eligible:
        r=json.loads((args.cache/str(oid)/"proof.json").read_bytes());rows[str(oid)].update({k:v for k,v in r.items() if k!="id"})
    res={"schema":1,"profile_sha256":sha256(PROFILE.read_bytes()).hexdigest(),"mesh_sha256":pack["models_zip_sha256"],
         "texture_sha256":pack["textures_zip_sha256"],"rows":rows}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    raw=json.dumps(res,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":")).encode()
    args.output.write_bytes(gzip.compress(raw,mtime=0))
    print(Counter(r["status"] for r in rows.values()),flush=True)

if __name__=="__main__": main()
