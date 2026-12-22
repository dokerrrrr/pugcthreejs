#!/usr/bin/env python3
"""Independent architectural sources for the reference remake trials."""
import json
from math import cos, radians, sin, tan
from pathlib import Path
import struct

import numpy as np

HERE = Path(__file__).resolve().parent
COLORS = {"limestone": (205,190,160), "terracotta": (172,81,59),
          "graphite": (65,83,88), "sage": (102,135,128), "white_steel": (228,226,217),
          "travertine": (204,190,165), "glass_frame": (144,159,158)}
FACES = np.array(((0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),
                  (1,2,6),(1,6,5),(2,3,7),(2,7,6),(3,0,4),(3,4,7)), dtype=int)


class Study:
    def __init__(self):
        self.parts = []

    def box(self, name, material, x1,x2,y1,y2,z1,z2, *, transform=None, roof_slope=0):
        if not x1 < x2 or not y1 < y2 or not z1 < z2:
            raise ValueError(name)
        points = np.asarray([[x,y,z + roof_slope*y] for z in (z1,z2)
                             for x,y in ((x1,y1),(x2,y1),(x2,y2),(x1,y2))])
        if transform:
            dx,dy,a = transform
            a = radians(a)
            points[:,:2] = points[:,:2] @ [[cos(a),sin(a)],[-sin(a),cos(a)]] + [dx,dy]
        self.parts.append((name,material,points))
        return self


def meridian():
    s = Study()
    # Fictional municipal garden pavilion. No PUBG assets or kit dimensions used.
    s.box("courtyard_plinth","limestone", -810,190,-337,335,-22,0)
    s.box("gallery_roof","graphite", -810,-190,-342,335,320,349)
    s.box("west_end","terracotta", -789,-760,-286,280,0,320)
    # South arcade: ground-reaching wide and narrow openings, not panels.
    for j, (lo,hi) in enumerate(((-760,-685),(-505,-423),(-295,-204))):
        s.box(f"south_pier_{j}","terracotta",lo,hi,-318,-286,0,320)
    s.box("south_spandrel","terracotta",-760,-204,-318,-286,236,320)
    # A three-slot rear screen; the solid ends/separators are not interchangeable with a wall.
    s.box("rear_sill","terracotta",-760,116,280,312,0,155)
    s.box("rear_lintel","terracotta",-760,116,280,312,221,320)
    for j,(lo,hi) in enumerate(((-760,-695),(-550,-507),(-368,-315),(-165,116))):
        s.box(f"rear_divider_{j}","terracotta",lo,hi,280,312,155,221)
    # Axis of the ramped terrace and canopy is +28 degrees from the orthogonal courtyard.
    frame = (180,-7,28)
    for j,(lo,hi) in enumerate(((-68,-28),(-28,12),(12,52)),1):
        s.box(f"stair_{j}","limestone",lo,hi,-103,103,0,18*j,transform=frame)
    s.box("oblique_terrace","limestone",52,790,-237,237,48,72,transform=frame)
    # Base + tall slender timber-like uprights, intentionally open around the freestanding canopy.
    slope = tan(radians(9))
    for j,(u,v) in enumerate(((255,-148),(255,148),(705,-148),(705,148))):
        s.box(f"wing_post_{j}","graphite",u-17,u+17,v-17,v+17,72,360+slope*v,transform=frame)
    s.box("wing_canopy","sage",220,790,-188,188,358,386,transform=frame,roof_slope=slope)
    return s


def floating_planes():
    s = Study()
    # Abstract study of the exterior volume described by HABS IL-1105, not an as-built survey.
    s.box("upper_plane","travertine",-1100,1254,-400,495,112,149)
    s.box("roof_plane","white_steel",-1100,1254,-400,495,500,539)
    s.box("offset_lower_plane","travertine",-1230,454,-1091,-400,48,76)
    for j,x in enumerate((-825,-260,305,870)):
        for side,y in (("south",-414),("north",509)):
            s.box(f"column_{j}_{side}","white_steel",x-13,x+13,y-15,y+15,0,539)
    for j,x in enumerate((-1150,-825,-260)):
        s.box(f"lower_post_{j}_south","white_steel",x-13,x+13,-1103,-1077,0,73)
        if j==0:
            s.box("lower_post_west_north","white_steel",x-13,x+13,-414,-388,0,73)
    # Separate treads rather than a ramp/filled staircase silhouette.
    for j in range(4):
        s.box(f"lower_tread_{j}","travertine",-1045,-595,-1235+36*j,-1199+36*j,
              19*(j+1)-8,19*(j+1))
    for j in range(5):
        s.box(f"upper_tread_{j}","travertine",-925,-450,-605+41*j,-564+41*j,
              76+14.6*(j+1)-8,76+14.6*(j+1))
    # Fenestration rhythm is suggested by open frames without glazing; no interior layout.
    for j,x in enumerate((-430,-160,110,380,650,920,1190)):
        for side,y in (("south",-386),("north",481)):
            s.box(f"frame_{j}_{side}","glass_frame",x-5,x+5,y-6,y+6,149,500)
    for j,y in enumerate((-98,193)):
        s.box(f"east_return_{j}","glass_frame",1185,1195,y-6,y+6,149,500)
    # West frame is deliberately open, no real-world doors or route surveyed.
    return s


STUDIES = {"A": meridian, "B": floating_planes}


def save_obj(s, directory):
    (directory/"reference.mtl").write_text("".join(
        "newmtl "+name+"\nKd "+" ".join(f"{c/255:.6f}" for c in rgb)+"\n\n"
        for name,rgb in COLORS.items()), encoding="utf-8")
    chunks = ["# Independent architectural study; game x,y,z in centimeters (Z up).\nmtllib reference.mtl\n"]
    for i,(name,material,points) in enumerate(s.parts):
        chunks += [f"o {name}\nusemtl {material}\n",
                   "".join("v "+" ".join(f"{v:.6f}" for v in p)+"\n" for p in points),
                   "".join("f "+" ".join(str(v+1+8*i) for v in f)+"\n" for f in FACES)]
    (directory/"reference.obj").write_text("".join(chunks), encoding="utf-8")


def save_glb(s, directory):
    blob = bytearray()
    materials = list(COLORS)
    g = {"asset":{"version":"2.0","generator":"Independent PUGC reference trials"},
         "scene":0,"scenes":[{"nodes":[0]}],"nodes":[{"mesh":0}],"meshes":[{"primitives":[]}],
         "buffers":[],"bufferViews":[],"accessors":[],"materials":[]}
    for rgb in COLORS.values():
        g["materials"].append({"pbrMetallicRoughness":{"baseColorFactor":[*(c/255 for c in rgb),1],
                                                    "metallicFactor":0,"roughnessFactor":.9}})
    def append(array, component_type, data_type, target):
        while len(blob)%4: blob.append(0)
        j = len(g["bufferViews"])
        g["bufferViews"].append({"buffer":0,"byteOffset":len(blob),"byteLength":array.nbytes,"target":target})
        desc = {"bufferView":j,"componentType":component_type,"count":len(array),"type":data_type}
        if data_type=="VEC3":
            desc.update(min=array.min(0).tolist(),max=array.max(0).tolist())
        g["accessors"].append(desc)
        blob.extend(array.tobytes())
        return j
    for material in materials:
        parts = [p for _,m,p in s.parts if m==material]
        if not parts: continue
        points = (np.concatenate(parts)[:,[0,2,1]] * [.01,.01,-.01]).astype("<f4")
        faces = np.concatenate([FACES+8*i for i in range(len(parts))]).astype("<u2").ravel()
        p,f = append(points,5126,"VEC3",34962),append(faces,5123,"SCALAR",34963)
        g["meshes"][0]["primitives"].append({"attributes":{"POSITION":p},"indices":f,
                                           "material":materials.index(material)})
    while len(blob)%4: blob.append(0)
    g["buffers"].append({"byteLength":len(blob)})
    j = json.dumps(g,separators=(",",":")).encode()
    j += b" " * (-len(j)%4)
    whole = struct.pack("<4sII",b"glTF",2,28+len(j)+len(blob))
    whole += struct.pack("<I4s",len(j),b"JSON")+j+struct.pack("<I4s",len(blob),b"BIN\0")+blob
    (directory/"reference.glb").write_bytes(whole)


def mesh(s):
    return (np.concatenate([points[FACES] for _,_,points in s.parts]),
            np.asarray([COLORS[m] for _,m,_ in s.parts for _ in FACES]))


if __name__=="__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out",type=Path,default=HERE)
    args = ap.parse_args()
    for case,fn in STUDIES.items():
        d = args.out/case
        d.mkdir(parents=True,exist_ok=True)
        save_obj(fn(),d)
        save_glb(fn(),d)
