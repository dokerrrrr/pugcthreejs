"""Build a standalone bilingual-evidence gallery for a completed native audit cache. No network, font, CDN or mesh runtime."""
from __future__ import annotations
import argparse, base64, hashlib, json
from io import BytesIO
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from PIL import Image
from pugc_toolkit.underside import data, TEXT, summary
from pugc_toolkit.atlas_sheet import tile
from pugc_toolkit.prop_atlas import labels

VIEW=["bottom","east_below","west_below","north_below","south_below"]
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("cache",type=Path);p.add_argument("output",type=Path)
    args=p.parse_args();body,profile=data();images=[];memo={};source_to_thumb={};rows=[]
    def pack(pic,size):
        pic.thumbnail((size,size),Image.Resampling.LANCZOS)
        out=BytesIO();pic.save(out,format="WEBP",quality=76,method=2)
        raw=out.getvalue();key=hashlib.sha256(raw).hexdigest()
        if key not in memo:
            memo[key]=len(images);images.append(base64.b64encode(raw).decode())
        return memo[key]
    for k,v in sorted(body["rows"].items(),key=lambda x:int(x[0])):
        oid=int(k);name=labels()[oid];info=profile["objects"][k]
        r={"id":oid,"en":name["english"],"ru":name["identity"],"asset":info["name"],"c":info["category"],
           "s":v["status"],"why":v["scope_reason"],"t":pack(tile(oid,6),92)}
        if "pairs" in v:
            r["v"]={}
            r["sample_low"]=v["views"]["bottom_low"]
            r["tri"]=v["triangles"];r["down"]=v["down_area_m2"];r["up"]=v["up_area_m2"]
            for camera in VIEW:
                meta=v["pairs"][camera];imrefs=[]
                for source,mode in zip(meta["rgb"],("both","front"),strict=True):
                    if source not in source_to_thumb:
                        path=args.cache/k/(camera+"_"+mode+".webp")
                        pic=Image.open(path).convert("RGB")
                        if hashlib.sha256(pic.tobytes()).hexdigest()!=source:raise ValueError(f"Wrong RGB {path}")
                        source_to_thumb[source]=pack(pic,192 if camera=="bottom" else 144)
                    imrefs.append(source_to_thumb[source])
                r["v"][camera]={"pics":imrefs,"span":meta["xy_span_m"],"size":meta["size"],"sha":meta["rgb"],
                                **v["views"][camera]}
        rows.append(r)
    payload={"rows":rows,"images":images,"notes":TEXT,"stats":summary(),"mesh":body["mesh_sha256"],"texture":body["texture_sha256"]}
    encoded=json.dumps(payload,ensure_ascii=False,separators=(",",":"),allow_nan=False).replace("<","\\u003c")
    tpl=(ROOT/"tools"/"underside_gallery.html").read_text()
    dest=tpl.replace("@@DATA@@",encoded)
    if len(dest.encode())>30_000_000:raise ValueError("Gallery exceeds 30 MB")
    args.output.write_text(dest,encoding="utf-8")
    print(f"{len(rows)} props; {len(source_to_thumb)} unique raw RGBs; {len(images)} embedded images; {args.output.stat().st_size} bytes")
if __name__=="__main__":main()
