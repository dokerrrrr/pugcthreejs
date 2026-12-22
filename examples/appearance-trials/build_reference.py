#!/usr/bin/env python3
"""Two authored exterior studies, with embedded base-color PNGs and real UVs."""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import numpy as np
from PIL import Image, ImageDraw

HERE=Path(__file__).resolve().parent
ORIGIN=(51000,51000,1060)
S=192
MATS={
 "slate_pavers":((122,132,140),(120,120),"staggered gray paving stones"),
 "warm_brick":((159,88,59),(92,66),"warm thin-course terracotta bond"),
 "verdigris_ribs":((69,114,103),(120,160),"muted green metal, directional ribs"),
 "pale_concrete":((192,184,167),(130,130),"warm pale mineral support"),
 "timber boards":((155,118,79),(150,105),"honey-toned long timber boards"),
 "ink_enamel":((68,105,130),(115,130),"muted blue vertical standing seams"),
 "charcoal_seam":((64,74,82),(135,160),"dark cool roofing, directional seams"),
 "sandstone_tiles":((194,178,149),(150,150),"warm large square stone tiles"),
}
CAMERAS={
 "D":[("courtyard-overview",(1.1,-2.2,1.3),(50,130,200),3000),
      ("rear-overview",(-1.25,1.8,1.07),(50,130,200),3000),
      ("whole-plan",(0,0,1),(40,160,150),2960),
      ("through-bays",(.16,.95,.075),(50,130,220),2820)],
 "E":[("flight-overview",(-1.65,-1.8,1.32),(-60,60,260),3000),
      ("canopy-overview",(1.5,1.95,1.14),(-60,60,260),3000),
      ("whole-plan",(0,0,1),(-60,80,240),3060),
      ("open-underside",(-.14,-1.0,.13),(-60,60,240),2900)],
}
W,H=690,460

def texture(name, wrong_orientation=False):
 rgb,_,_=MATS[name]; k=list(MATS).index(name)
 rng=np.random.default_rng(510037+k)
 v,u=np.indices((S,S))/S
 noise=(sum((3+i*.9)*np.sin(2*np.pi*((i+1)*u + (i%3+1)*v)+rng.uniform(0,6.28))
            for i in range(4)) + rng.normal(0,2.5,(S,S)))
 tint=np.broadcast_to(rgb,(S,S,3)).astype(float).copy()
 if name in ("slate_pavers","warm_brick"):
  nr,nc = (4,2) if name=="slate_pavers" else (6,4)
  stagger=.5*(np.floor(v*nr)%2)
  xx=(u*nc+stagger)%1; yy=(v*nr)%1
  seam=(xx<.029)|(yy<(.11 if name=="slate_pavers" else .095))
  block_col=np.floor((u*nc+stagger))%nc
  block_row=np.floor(v*nr)
  shard=6*np.sin(1.71*block_row+4.2*block_col)+3*np.cos(4.3*block_row+2.7*block_col)
  tint+=shard[:,:,None] + noise[:,:,None]*.6
  tint[seam]=np.array((90,101,111) if name=="slate_pavers" else (185,149,119))+noise[seam,None]*.45
  if name=="slate_pavers":
   tint+=np.where((yy>.11)&(yy<.19),8.,0.)[:,:,None]
 elif name in ("verdigris_ribs","charcoal_seam","ink_enamel"):
  n={"verdigris_ribs":6,"charcoal_seam":5,"ink_enamel":4}[name]
  phase=(u*n)%1
  seam= (19*np.exp(-((phase-.15)/.055)**2) - 21*np.exp(-((phase-.22)/.082)**2))
  tint+=seam[:,:,None]+noise[:,:,None]*.37
  tint+=3*np.sin(2*np.pi*(n*u+v))[:,:,None]
 elif name=="timber boards":
  band=v*6; y=band%1
  tint+=((8*np.sin(np.floor(band)*3.8)-25*(y<.058))[:,:,None]+noise[:,:,None]*.3)
  tint+=(3.5*np.sin(2*np.pi*(35*v+0.6*np.sin(u*2*np.pi)))+2*np.sin(2*np.pi*(61*v+1.0*np.sin(u*4*np.pi))))[:,:,None]
 elif name=="sandstone_tiles":
  seam=((u*3)%1<.05)|((v*3)%1<.05)
  tint+=noise[:,:,None]*.62
  tint[seam]-=19
 else:
  tint+=noise[:,:,None]*.49
 arr=np.clip(np.round(tint),0,255).astype(np.uint8)
 if wrong_orientation:
  arr=np.rot90(arr,k=1).copy()
 return Image.fromarray(arr)

def axes(yaw):
 a=np.radians(yaw); return np.asarray([np.cos(a),np.sin(a)]),np.asarray([-np.sin(a),np.cos(a)])

@dataclass
class Part:
 name:str
 mat:str
 tris:np.ndarray
 uv:np.ndarray

class Study:
 def __init__(self): self.parts=[]
 def surfaces(self,name,m,faces, yaw=0):
  tris=[];uv=[]
  au,av=axes(yaw); ratio=np.array(MATS[m][1])
  for points in faces:
   p=np.asarray(points,dtype=float)
   n=np.cross(p[1]-p[0],p[2]-p[0]); normal=n/np.linalg.norm(n)
   if abs(normal[2])>.50:
    uvp=np.column_stack((p[:,:2]@au,p[:,:2]@av))/ratio
   else:
    tangent=np.cross([0,0,1],normal)[:2]
    tangent/=np.linalg.norm(tangent)
    if tangent[np.argmax(np.abs(tangent))]<0:
     tangent*=-1
    uvp=np.column_stack((p[:,:2]@tangent,p[:,2]))/ratio
   for j in range(1,len(p)-1):
    tris.append(p[[0,j,j+1]]); uv.append(uvp[[0,j,j+1]])
  self.parts.append(Part(name,m,np.asarray(tris),np.asarray(uv)))
 def plate(self,name,m,poly, lo, hi, yaw=0, anchor=(0,0), world_yaw=None):
  p=np.asarray(poly,dtype=float)
  zlow=np.asarray([lo(x,y) for x,y in p]) if callable(lo) else np.broadcast_to(lo,len(p))
  zhigh=np.asarray([hi(x,y) for x,y in p]) if callable(hi) else np.broadcast_to(hi,len(p))
  au,av=axes(yaw)
  q=p@np.vstack((au,av))+anchor
  a,b=(np.column_stack((q,zz)) for zz in (zlow,zhigh))
  faces=[b,a[::-1],*[[a[i],a[(i+1)%len(a)],b[(i+1)%len(a)],b[i]] for i in range(len(a))]]
  self.surfaces(name,m,faces,yaw if world_yaw is None else world_yaw)
 def rect(self,name,m,x0,x1,y0,y1,z0,z1, yaw=0, anchor=(0,0), world_yaw=None):
  self.plate(name,m,[(x0,y0),(x1,y0),(x1,y1),(x0,y1)],z0,z1,yaw,anchor,world_yaw)
 def arrays(self):
  return (np.concatenate([p.tris for p in self.parts]),np.concatenate([p.uv for p in self.parts]),
          np.concatenate([np.full(len(p.tris),i) for i,p in enumerate(self.parts)]))

def market_d():
 s=Study()
 s.plate("courtyard slate paving","slate_pavers",[(-1185,-435),(-953,-546),(196,-546),
       (196,638),(-1110,638),(-1185,466)],20,49)
 s.plate("pale entry apron","pale_concrete",[(-910,-720),(-71,-720),(74,-546),(-977,-546)],24,39)
 s.plate("north sandstone loading strip","sandstone_tiles",[(-1095,638),(195,638),(195,779),(-959,779)],22,43)
 # Main brick wall is assembled from continuous patterned spans around unequal openings.
 for j,(lo,hi) in enumerate(((-1080,-823),(-632,-201),(25,166))):
  s.rect(f"warm brick screen web {j}","warm_brick",lo,hi,554,599,49,350)
 s.rect("warm brick screen lintel","warm_brick",-1080,166,554,599,259,350)
 for j,(lo,hi) in enumerate(((-235,27),(164,554))):
  s.rect(f"warm brick return {j}","warm_brick",-1028,-990,lo,hi,49,291)
 s.rect("warm brick return lintel","warm_brick",-1028,-990,-235,554,225,291)
 s.rect("detached low sandstone bench","sandstone_tiles",-895,-490,355,404,49,111)
 s.rect("pale niche shelf","pale_concrete",-982,-680,475,541,49,97)
 # Raised and skew gallery. Main slate is continued, intentionally turned with this axis.
 a=(204,74); yaw=32
 s.rect("diagonal slit transition ramp","slate_pavers",-144,42,-114,114,33,
        lambda x,y:49+(x+144)*.46,yaw,a)
 s.plate("raised diagonal slate gallery","slate_pavers",[(42,-243),(812,-243),
      (1005,-151),(1005,162),(845,237),(42,237)],109,135,yaw,a)
 for j,(x,y) in enumerate(((160,-188),(160,174),(494,-188),(494,174),(831,-168),(831,167))):
  s.rect(f"pale arcade post {j}","pale_concrete",x-22,x+22,y-22,y+22,135,430+.105*y,yaw,a)
 s.plate("standing-seam arcade canopy","verdigris_ribs",[(105,-212),(835,-212),(963,-139),(963,172),
      (866,211),(105,211)],lambda x,y:428+.105*y,lambda x,y:457+.105*y,yaw,a)
 s.plate("small shade visor","charcoal_seam",[(-1082,158),(-795,135),(-794,551),(-1082,551)],
         289,314,world_yaw=90)
 s.rect("pale small visor support","pale_concrete",-828,-793,166,211,49,292)
 return s

def waterside_e():
 s=Study()
 s.plate("sandstone arrival court","sandstone_tiles",[(-1190,-525),(-1030,-785),(-556,-785),
     (-556,450),(-901,515),(-1165,220)],12,48)
 s.plate("pale eastern low apron","pale_concrete",[(309,-552),(721,-572),(972,-434),(972,-159),(302,-159)],14,52)
 for i in range(9):
  hi=48+20*(i+1)
  s.rect(f"stone stair tread {i}","sandstone_tiles",-952+44*i,-907+44*i,-127,133,hi-14,hi)
 s.plate("main open timber deck lengthwise","timber boards",[(-556,-758),(-432,-860),(209,-860),
     (300,-709),(300,749),(183,847),(-452,847),(-556,671)],196,228,world_yaw=90)
 s.plate("side open timber deck crosswise","timber boards",[(300,-159),(863,-159),(1012,-35),
     (1012,235),(858,353),(300,353)],196,228,world_yaw=0)
 # Opposite tail has three clear windows in blue tracer panels (no literal panes).
 for j,(lo,hi) in enumerate(((-495,-405),(-291,-220),(-102,2),(122,261))):
  s.rect(f"blue upright panel {j}","ink_enamel",lo,hi,610,641,228,512)
 s.rect("blue long panel sill","ink_enamel",-495,261,610,641,228,308)
 s.rect("blue long panel lintel","ink_enamel",-495,261,610,641,431,512)
 for j,(lo,hi) in enumerate(((410,493),(563,642))):
  s.rect(f"blue perpendicular return {j}","ink_enamel",-494,-460,lo,hi,228,466)
 s.rect("blue perpendicular high return","ink_enamel",-494,-460,410,642,394,466)
 s.rect("stone top seat","pale_concrete",-161,170,482,527,228,281)
 for j,(x,y) in enumerate(((-433,-666),(170,-669),(-442,-112),(175,-115),(-424,462),
                             (174,483),(874,-86),(870,227))):
  s.rect(f"erect pier {j}","pale_concrete",x-28,x+28,y-28,y+28,0,200)
 for j,(x,y) in enumerate(((403,-89),(400,262),(865,-89),(850,260))):
  s.rect(f"canopy column {j}","pale_concrete",x-18,x+18,y-18,y+18,228,488)
 # Gable edge on the crosswise upper platform. The roof finish has distinct
 # ribs oriented down each pitched panel, at a different scale from the timber.
 for j,(y0,y1) in enumerate(((-154,90),(90,321))):
  z=lambda x,y: 518-abs(y-90)*.125
  s.plate(f"dark gabled canopy half {j}","charcoal_seam",[(313,y0),(886,y0),(982,y1),(313,y1)],
             lambda x,y:z(x,y)-27,z,world_yaw=0)
 s.rect("stone landing at clipped nose","pale_concrete",805,940,75,138,228,273)
 return s

STUDIES={"D":market_d,"E":waterside_e}

def glb(scene, images, out):
 b=bytearray()
 g={"asset":{"version":"2.0","generator":"Original UV appearance challenge"},"scene":0,
    "scenes":[{"nodes":[]}],"nodes":[],"meshes":[],"bufferViews":[],"accessors":[],"buffers":[],
    "images":[],"textures":[],"samplers":[{"wrapS":10497,"wrapT":10497}],"materials":[]}
 def blob(data,target=None):
  b.extend(b"\0"*(-len(b)%4)); idx=len(g["bufferViews"])
  row={"buffer":0,"byteOffset":len(b),"byteLength":len(data)}
  if target:row["target"]=target
  g["bufferViews"].append(row); b.extend(data); return idx
 def acc(a,t):
  a=a.astype("<f4")
  x={"bufferView":blob(a.tobytes(),34962),"componentType":5126,"count":len(a),"type":t}
  if t=="VEC3":x.update(min=a.min(0).tolist(),max=a.max(0).tolist())
  i=len(g["accessors"]); g["accessors"].append(x); return i
 for n,img in images.items():
  data=io.BytesIO(); img.save(data,format="PNG")
  j=len(g["materials"])
  g["images"].append({"name":n,"bufferView":blob(data.getvalue()),"mimeType":"image/png"})
  g["textures"].append({"source":j,"sampler":0})
  g["materials"].append({"name":n,"doubleSided":True,"pbrMetallicRoughness":
                         {"baseColorTexture":{"index":j},"metallicFactor":0,"roughnessFactor":.85}})
 for part in scene.parts:
  pos=(part.tris.reshape(-1,3)[:,[0,2,1]]*[.01,.01,-.01])
  uv=part.uv.reshape(-1,2)*[1,-1]+[0,1]
  i=len(g["nodes"]); g["scenes"][0]["nodes"].append(i)
  g["nodes"].append({"name":part.name,"mesh":i})
  g["meshes"].append({"name":part.name,"primitives":[{"attributes":{"POSITION":acc(pos,"VEC3"),
        "TEXCOORD_0":acc(uv,"VEC2")},"material":list(images).index(part.mat),"mode":4}]})
 b.extend(b"\0"*(-len(b)%4)); g["buffers"]=[{"byteLength":len(b)}]
 j=json.dumps(g,separators=(",",":")).encode(); j+=b" "*(-len(j)%4)
 out.write_bytes(struct.pack("<4sII",b"glTF",2,28+len(j)+len(b))+
     struct.pack("<I4s",len(j),b"JSON")+j+struct.pack("<I4s",len(b),b"BIN\0")+b)

def obj(scene,images,out):
 p=["# Original source, XYZ game centimeters (Z up)\nmtllib reference.mtl\n"]; j=1
 for part in scene.parts:
  p.append("o "+part.name.replace(" ","_")+"\nusemtl "+part.mat.replace(" ","_")+"\n")
  p.extend("v %.6f %.6f %.6f\n"%tuple(v) for v in part.tris.reshape(-1,3))
  p.extend("vt %.8f %.8f\n"%tuple(v) for v in part.uv.reshape(-1,2))
  for _ in part.tris:
   p.append("f "+" ".join(f"{i}/{i}" for i in range(j,j+3))+"\n"); j+=3
 (out/"reference.obj").write_text("".join(p),encoding="utf8")
 (out/"reference.mtl").write_text("".join(f"newmtl {n.replace(' ','_')}\nKd 1.0 1.0 1.0\nmap_Kd textures/{n.replace(' ','_')}.png\n\n"
      for n in images),encoding="utf8")

def basis(cam):
 name,eye,aim,extent=cam
 eye=np.asarray(eye,dtype=float);eye/=np.linalg.norm(eye)
 up=np.array([0,0,1.]) if abs(eye[2])<.999 else np.array([0,1.,0])
 right=np.cross(up,eye);right/=np.linalg.norm(right)
 up=np.cross(eye,right)
 return np.asarray(aim),np.stack((right,-up,eye)),extent

def raster(tris,uv,ids,images,cam,shade=True,w=W,h=H):
 """Returns best-visibility depth, exact material image, and per-pixel part labels."""
 aim,axes,extent=basis(cam)
 xy=(tris-aim)@axes.T
 xy[:,:,:2]=xy[:,:,:2]*w/extent+[w/2,h/2]
 image=np.full((h,w,3),[234,236,237],dtype=np.uint8)
 lab=np.full((h,w),-1,dtype=np.int32)
 depth=np.full((h,w),-np.inf)
 n=np.cross(tris[:,1]-tris[:,0],tris[:,2]-tris[:,0])
 shade = (.78+.22*np.abs(n@np.asarray([.405,-.49,.772]))/np.maximum(1e-15,np.linalg.norm(n,axis=1))) if shade else np.ones(len(tris))
 lo=np.maximum(0,np.ceil(xy[:,:,:2].min(1)-.5)).astype(int)
 hi=np.minimum([w-1,h-1],np.floor(xy[:,:,:2].max(1)-.5)).astype(int)
 for i in np.flatnonzero(np.all(lo<=hi,axis=1)):
  a,b,c=xy[i]; u=b-a;v=c-a
  det=u[0]*v[1]-u[1]*v[0]
  if abs(det)<1e-10: continue
  x0,y0=lo[i];x1,y1=hi[i];sl=(slice(y0,y1+1),slice(x0,x1+1))
  xx=np.arange(x0,x1+1)[None,:]+.5-a[0]
  yy=np.arange(y0,y1+1)[:,None]+.5-a[1]
  u0=(v[1]*xx-v[0]*yy)/det;v0=(-u[1]*xx+u[0]*yy)/det
  z=a[2]+u0*u[2]+v0*v[2]
  mask=(u0>=-1e-9)&(v0>=-1e-9)&(u0+v0<=1+1e-9)&(z>depth[sl])
  if not mask.any():continue
  depth[sl][mask]=z[mask]
  lab[sl][mask]=ids[i]
  t=images[ids[i]]
  if t is None:
   image[sl][mask]=np.asarray([154,169,180])*shade[i]
  else:
   q=uv[i,0]+u0[mask,None]*(uv[i,1]-uv[i,0])+v0[mask,None]*(uv[i,2]-uv[i,0])
   x=np.floor((q[:,0]%1)*t.shape[1]).astype(int)%t.shape[1]
   y=np.floor((-q[:,1]%1)*t.shape[0]).astype(int)%t.shape[0]
   image[sl][mask]=np.clip(t[y,x,:3]*shade[i],0,255).astype(np.uint8)
 return depth,image,lab

def sheet(scene, images, cameras, title):
 tris,uv,ids=scene.arrays(); s=Image.new("RGB",(W*2,H*2))
 pix=[np.asarray(images[p.mat]) for p in scene.parts]
 for i,cam in enumerate(cameras):
  _,a,_=raster(tris,uv,ids,pix,cam)
  img=Image.fromarray(a)
  ImageDraw.Draw(img).text((15,15),title+" / "+cam[0],fill=(28,43,52))
  s.paste(img,((i%2)*W,(i//2)*H))
 return s

def main():
 for case,fn in STUDIES.items():
  scene=fn(); out=HERE/case; out.joinpath("textures").mkdir(exist_ok=True,parents=True)
  images={n:texture(n) for n in MATS if n in {p.mat for p in scene.parts}}
  for n,img in images.items():
   img.save(out/"textures"/f"{n.replace(' ','_')}.png",optimize=True)
  glb(scene,images,out/"reference.glb"); obj(scene,images,out)
  sheet(scene,images,CAMERAS[case],"Reference "+case).save(out/"whole-views.png",optimize=True)
  pairs=[]
  for name,eye,aim,extent in CAMERAS[case]:
   target=np.asarray(aim)+np.asarray(ORIGIN)
   toward=np.asarray(eye,dtype=float)
   eye=target+5000*toward/np.linalg.norm(toward)
   pairs.append({"name":name,"eye_cm":eye.tolist(),"target_cm":target.tolist(),
                 "ortho_height_cm":extent*H/W,"clip_cm":[10,8500]})
  (out/"cameras.json").write_text(json.dumps({"resolution":[W,H],"cameras":pairs},
       indent=2)+"\n",encoding="utf8")

if __name__=="__main__": main()
