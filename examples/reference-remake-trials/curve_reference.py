#!/usr/bin/env python3
"""Original asymmetrical crescent sculpture deck, independently tessellated."""
import json
from math import ceil, cos, radians, sin
from pathlib import Path
import struct

import numpy as np

from views import CAMERAS, make_sheet

HERE = Path(__file__).resolve().parent
MATERIALS={"stone":(214,196,166),"amber":(177,101,54),"teal":(65,119,118),"charcoal":(64,75,76)}
CAMERAS_C = [
    ("topology-plan",(0,0,1),(95,-140,215),2100),
    ("open-crescent",(1.8,.85,1.25),(95,-140,215),2100),
    ("outer-screen",(-.45,-1.8,.7),(95,-210,200),2100),
    ("rise-and-underside",(1.3,-.55,.17),(95,-210,205),2100),
]
def xy(deg,r):
    a=radians(deg)
    return r*cos(a),r*sin(a)
def deck(deg):
    return 70 + 105*min(1,max(0,(deg+68)/43))
def canopy(deg,r):
    return 435+.095*(r-640)+8*sin(radians(deg*2))
def constant(z):
    return lambda t,r:z
def offset(fn,d):
    return lambda t,r:fn(t,r)+d

def band(name,mat,start,end,r0,r1,lower,upper,extra=()):
    ts = sorted(set(float(t) for t in np.linspace(start,end,1+ceil((end-start)/1.8))) | set(extra))
    if ts[0]!=start or ts[-1]!=end:
        raise ValueError("breakpoint outside angular range")
    v=[]
    for t in ts:
        v.extend([(*xy(t,r0),lower(t,r0)),(*xy(t,r1),lower(t,r1)),
                  (*xy(t,r1),upper(t,r1)),(*xy(t,r0),upper(t,r0))])
    f=[]
    def quad(a,b,c,d): f.extend(((a,b,c),(a,c,d)))
    quad(0,1,2,3)
    for i in range(0,len(v)-4,4):
        for j in range(4):
            k=(j+1)%4
            quad(i+j,i+4+j,i+4+k,i+k)
    quad(len(v)-1,len(v)-2,len(v)-3,len(v)-4)
    return name,mat,np.array(v,dtype=float),np.array(f,dtype=int)

def post(name,mat,t,r,z1,z2,r0,r1):
    x,y=xy(t,r)
    v=np.array([(x+dx,y+dy,z) for z,rr in ((z1,r0),(z2,r1))
                for dx,dy in (xy(k*30,rr) for k in range(12))])
    f=[]
    for k in range(12):
        n=(k+1)%12
        f.extend(((k,n,n+12),(k,n+12,k+12)))
        if k in range(1,11):
            f.extend(((0,k+1,k),(12,k+12,k+13)))
    return name,mat,v,np.array(f,dtype=int)

def source():
    parts=[band("curved_deck","stone",-132,42,469,825,
                lambda t,r:deck(t)-27,lambda t,r:deck(t),(-68,-25))]
    # Low wall and cap remain curved at each of the three differently phased apertures.
    # Clearing an aperture must traverse its whole radial thickness.
    slots=[(-111,-98),(-81,-68),(-48,-32)]
    parts.extend((
        band("curved_sill","amber",-125,-18,793,821,lambda t,r:deck(t),lambda t,r:deck(t)+38,(-68,-25)),
        band("curved_lintel","amber",-125,-18,793,821,lambda t,r:deck(t)+103,lambda t,r:deck(t)+134,(-68,-25)),
    ))
    for j,(lo,hi) in enumerate(zip([-125,*[h for _,h in slots]],[*[l for l,_ in slots],-18])):
        parts.append(band(f"screen_web_{j}","amber",lo,hi,793,821,
                          lambda t,r:deck(t)+38,lambda t,r:deck(t)+103,
                          tuple(x for x in (-68,-25) if lo<x<hi)))
    parts.append(band("banked_canopy","teal",-11,36,484,829,offset(canopy,-24),canopy))
    for i,(theta,r) in enumerate(((-7,538),(-7,758),(29,538),(29,758))):
        parts.append(post(f"canopy_post_{i}","charcoal",theta,r,175,canopy(theta,r)-24,23,16))
    for i,(theta,r) in enumerate(((-123,545),(-105,743),(-66,550),(-44,739),(-5,550),(25,746),(36,551))):
        parts.append(post(f"base_pier_{i}","stone",theta,r,0,deck(theta)-24,34,26))
    return parts

def triangles():
    p=source()
    return (np.concatenate([v[f] for _,_,v,f in p]),
            np.concatenate([np.tile(MATERIALS[m],(len(f),1)) for _,m,v,f in p]))

def write(directory):
    parts=source()
    directory.mkdir(parents=True,exist_ok=True)
    obj=["# Fictional crescent source. XYZ game cm (Z up).\nmtllib reference.mtl\n"]
    j=1
    for name,material,v,f in parts:
        obj.extend((f"o {name}\nusemtl {material}\n",
            "".join("v %.6f %.6f %.6f\n"%tuple(p) for p in v),
            "".join("f %d %d %d\n"%tuple(q+j) for q in f)))
        j+=len(v)
    (directory/"reference.obj").write_text("".join(obj),encoding="utf8")
    (directory/"reference.mtl").write_text("".join(f"newmtl {m}\nKd %.6f %.6f %.6f\n\n"%tuple(c/255 for c in rgb)
        for m,rgb in MATERIALS.items()),encoding="utf8")
    blob=bytearray()
    g={"asset":{"version":"2.0","generator":"Independent curved PUGC reference trial"},
       "scene":0,"scenes":[{"nodes":[0]}],"nodes":[{"mesh":0}],"meshes":[{"primitives":[]}],
       "buffers":[],"bufferViews":[],"accessors":[],"materials":[]}
    for k,(m,rgb) in enumerate(MATERIALS.items()):
        g["materials"].append({"name":m,"doubleSided":True,"pbrMetallicRoughness":{"baseColorFactor":
            [*(v/255 for v in rgb),1],"metallicFactor":0,"roughnessFactor":.8}})
    def add(value,as_type,component,target):
        while len(blob)%4: blob.append(0)
        ii=len(g["bufferViews"])
        g["bufferViews"].append({"buffer":0,"byteOffset":len(blob),"byteLength":value.nbytes,"target":target})
        blob.extend(value.tobytes())
        x={"bufferView":ii,"componentType":component,"count":len(value),"type":as_type}
        if as_type=="VEC3": x.update(min=value.min(0).tolist(),max=value.max(0).tolist())
        g["accessors"].append(x)
        return ii
    for _,m,p,f in parts:
        p=add((p[:,[0,2,1]]*[.01,.01,-.01]).astype("<f4"),"VEC3",5126,34962)
        f=add(f.astype("<u2").ravel(),"SCALAR",5123,34963)
        g["meshes"][0]["primitives"].append({"attributes":{"POSITION":p},"indices":f,"material":list(MATERIALS).index(m)})
    while len(blob)%4: blob.append(0)
    g["buffers"].append({"byteLength":len(blob)})
    j=json.dumps(g,separators=(",",":")).encode()
    j+=b" "*(-len(j)%4)
    (directory/"reference.glb").write_bytes(struct.pack("<4sII",b"glTF",2,28+len(j)+len(blob))
      +struct.pack("<I4s",len(j),b"JSON")+j+struct.pack("<I4s",len(blob),b"BIN\0")+blob)
    CAMERAS["C"]=CAMERAS_C
    p,c=triangles()
    make_sheet("C",p,c,"Reference C").save(directory/"views.png",optimize=True)

if __name__=="__main__":
    write(HERE/"C")
