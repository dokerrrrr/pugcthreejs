#!/usr/bin/env python3
"""Sealed independent topology and appearance protocol for source plots D/E."""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from scipy.ndimage import gaussian_filter, binary_erosion
from scipy.stats import binned_statistic

ROOT=Path("/tmp/appear75")
EXAMPLES=ROOT/"examples/appearance-trials"
sys.path[:0]=[str(EXAMPLES),str(ROOT)]
from build_reference import CAMERAS, H, W, ORIGIN, MATS, STUDIES, Study, axes, raster, texture
from pugc_toolkit.triangle_index import TriangleIndex

# Publication thresholds, written before viewing any author proposal.
BUDGET={"D":140,"E":155}
GEOM={"min_iou":.62,"mean_iou":.75,"min_depth70":.62,"mean_depth70":.76,"bounds_margin":90}
GLOBAL={"min_ref_supported":.78,"mean_ref_supported":.86,"min_candidate_known":.97,"max_median_delta":26,
        "max_mean_median_delta":22,"min_mean_close35":.76,"depth_cm":45,"normal_deg":28}
PATCH={"min_ref_supported":.75,"min_candidate_known":.95,"max_median_delta":27,"max_angle":28,
       "strength_floor":.65,"strength_scale":.22,"anisotropy_floor":.10,"anisotropy_scale":.32,
       "pitch_ratio_min":.45,"pitch_ratio_max":2.2}

def dxy(x,y):
 u,v=axes(32)
 return tuple(np.asarray([204,74])+u*x+v*y)
def level(x,y,start,z,tol): return ("height",(x,y,start),z,tol)
def near(xyz,tol): return ("near",xyz,tol)
def clear(point,direction,length): return ("clear",point,direction,length)
def g(rows,minimum=1.): return minimum,tuple(rows)

def gap_y(xs,y,zs,d=-1,L=135):
 return [clear((x,y,z),(0,d,0),L) for x in xs for z in zs]
D={
 "main_court_level":g(level(x,y,190,49,19) for x,y in [(-750,-230),(-267,130),(-380,311),(-171,-377)]),
 "wall_first_opening":g(gap_y((-781,-672),657,(107,208))),
 "wall_second_opening":g(gap_y((-160,-14),657,(107,208))),
 "screen_piers_lintel":g([near((x,599,130),29) for x in (-973,-423,103)]+[near((x,599,291),32) for x in (-738,-100)],.8),
 "cross_wall_clear":g(clear((-1080,y,z),(1,0,0),148) for y in (60,132) for z in (102,182)),
 "rising_connection":g(level(*dxy(x,0),211,49+(x+144)*.46,19) for x in (-111,-48,5)),
 "raised_wing_level":g(level(*dxy(x,y),201,135,21) for x in (202,690) for y in (-199,201)),
 "roof_low_strip":g(level(*dxy(x,-165),630,457-.105*165,23) for x in (254,471,760)),
 "roof_high_strip":g(level(*dxy(x,165),630,457+.105*165,23) for x in (254,471,760)),
 "six_pale_stanchions":g(near((*dxy(x,y),265),33) for x,y in ((160,-188),(160,174),(494,-188),(494,174),(831,-168),(831,167))),
 "air_between_arcade_posts":g(clear((*dxy(152,y),280),(*axes(32)[0],0),691) for y in (-100,0,100)),
}
E={
 "arrival_ground_plane":g(level(x,y,119,48,19) for x,y in [(-1098,-333),(-839,-509),(-755,295)]),
 "stairs_distinct_rise":g([level(-930+44*j,0,260,48+20*(j+1),13) for j in range(9)],.88),
 "main_upper_plane":g(level(x,y,330,228,18) for x in (-422,-115,132) for y in (-645,183,710)),
 "crosswise_upper_branch":g(level(x,y,344,228,18) for x in (483,729,788) for y in (-112,176)),
 "low_eastern_apron":g(level(x,y,124,52,18) for x,y in [(417,-372),(710,-479),(847,-275)]),
 **{f"blue_opening_{i}": g(gap_y(xs,690,(337,389),L=137)) for i,xs in enumerate(((-375,-324),(-188,-125),(35,92)),1)},
 "blue_strips_between_openings":g(near((x,641,383),25) for x in (-450,-256,-56,206)),
 "open_underside":g(clear((x,-749,100),(0,1,0),1532) for x in (-249,-65,41)),
 "distinct_gabled_roof_levels":g(level(x,y,690,518-abs(y-90)*.125,19)
                                for x in (513,769) for y in (-101,91,259)),
 "four_canopy_stanchions":g(near((x,y,355),32) for x,y in ((403,-89),(400,262),(865,-89),(850,260))),
}
PROBES={"D":D,"E":E}
# Patch camera extents are part of seal: view name, direction toward observer,
# local target cm, width cm, depth half-slice, source part substring, repeated pattern.
WINDOWS={
 "D": [
  ("slate_court",(0,0,1),(-527,-190,49),455,44,"courtyard slate",True),
  ("slate_wing",(0,0,1),(*dxy(454,0),135),345,54,"raised diagonal",True),
  ("warm_screen",(0,1,0),(-416,599,181),379,44,"warm brick screen",True),
  ("green_roof",(0,0,1),(*dxy(488,0),457),345,64,"standing-seam",True),
  ("pale_entry",(0,0,1),(-467,-630,39),226,40,"pale entry",False),
 ],
 "E": [
  ("mineral_arrival",(0,0,1),(-870,-379,48),433,52,"sandstone arrival",False),
  ("timber_main",(0,0,1),(-160,-400,228),425,55,"main open timber",True),
  ("timber_branch",(0,0,1),(606,123,228),330,55,"side open timber",True),
  ("blue_screen",(0,1,0),(-127,641,371),610,60,"blue",True),
  ("dark_roof",(0,0,1),(609,86,509),347,63,"dark gabled",True),
 ],
}
DELTAS={
 "D":[("slate_court","slate_wing","max",15),("warm_screen","slate_court","min",17),("warm_screen","green_roof","min",18)],
 "E":[("timber_main","timber_branch","max",14),("mineral_arrival","timber_main","min",12),
      ("blue_screen","timber_main","min",18),("dark_roof","timber_main","min",15)]
}

def features(case, triangles):
 c=TriangleIndex(triangles.reshape(-1,3),np.arange(len(triangles)*3).reshape(-1,3))
 groups={}
 for k,(minpass,rr) in PROBES[case].items():
  result=[]
  for row in rr:
   kind=row[0]
   if kind=="near":
    _,at,t=row; *_,d=c.find_nearest(at); ok=d is not None and d<=t
   elif kind=="height":
    _,at,target,t=row; p,*_=c.ray_cast(at,(0,0,-1),at[2]+100)
    d=None if p is None else float(p[2]); ok=d is not None and abs(d-target)<=t
   else:
    _,at,direction,length=row; *_,d=c.ray_cast(at,direction,length); ok=d is None
   result.append({"spec":row,"pass":bool(ok),"measured":None if d is None else float(d)})
  hits=sum(v["pass"] for v in result)
  groups[k]={"passed":hits,"total":len(result),"pass":hits/len(result)>=minpass,"witnesses":result}
 return groups

def lab(sr):
 a=np.asarray(sr)/255.
 s=np.where(a<=.04045,a/12.92,((a+.055)/1.055)**2.4)
 return lab_linear(s)
def lab_linear(s):
 m=np.array([[.4124564,.3575761,.1804375],[.2126729,.7151522,.0721750],[.0193339,.1191920,.9503041]])
 xyz=np.asarray(s)@m.T/np.array([.95047,1.,1.08883])
 f=np.where(xyz>(6/29)**3,np.cbrt(xyz),xyz/(3*(6/29)**2)+4/29)
 return np.stack((116*f[...,1]-16,500*(f[...,0]-f[...,1]),200*(f[...,1]-f[...,2])),axis=-1)

def spectrum(L,mask,cm_px):
 smooth_valid=gaussian_filter(mask.astype(float),1.1/cm_px)
 x=gaussian_filter(np.where(mask,L,0.),1.1/cm_px)/np.maximum(smooth_valid,1e-6)
 sm2=gaussian_filter(mask.astype(float),13.0/cm_px)
 y=gaussian_filter(np.where(mask,L,0.),13.0/cm_px)/np.maximum(sm2,1e-6)
 keep=binary_erosion(mask,iterations=max(2,int(5/cm_px)))
 n=int(keep.sum())
 if n<300:return {"defined":False,"samples":n}
 band=x-y
 strength=float(np.std(band[keep]))
 win=np.outer(np.hanning(L.shape[0]),np.hanning(L.shape[1]))
 p=np.abs(np.fft.fft2(np.where(keep,(band-band[keep].mean())*win,0)))**2
 sx,sy=np.meshgrid(np.fft.fftfreq(L.shape[1],d=cm_px),np.fft.fftfreq(L.shape[0],d=cm_px))
 r=np.hypot(sx,sy); theta=np.arctan2(sy,sx)
 m=(r>=1/120)&(r<=1/8)
 weight=p[m]
 if not weight.sum():
  return {"defined":False,"samples":n,"strength_lstar":strength}
 z=(weight*np.exp(2j*theta[m])).sum()/weight.sum()
 angle=float(np.angle(z)/2)
 distance=np.abs((theta-angle+np.pi/2)%np.pi-np.pi/2)
 m&=distance<=np.radians(22)
 if not m.any():return {"defined":False,"samples":n}
 edges=np.geomspace(1/120,1/8,25)
 power=binned_statistic(r[m],p[m],statistic="sum",bins=edges).statistic
 i=int(np.nanargmax(power)) if not np.isnan(power).all() else 0
 return {"defined":True,"samples":n,"strength_lstar":strength,"anisotropy":float(abs(z)),
         "angle_deg":float(np.degrees(angle)%180),"pitch_cm":float(1/np.sqrt(edges[i]*edges[i+1]))}

def window_score(ref_lab,cand_lab,mask,known,left_support,right_known,w,expect_pattern):
 valid=mask&known
 n=int(valid.sum())
 out={"compared":n,"reference_support":float(left_support),"candidate_known":float(right_known)}
 if n<300:
  return {**out,"pass":False,"reason":"insufficient validated pixels"}
 d=np.linalg.norm(ref_lab[valid]-cand_lab[valid],axis=1)
 out.update(median_delta=float(np.median(d)),candidate_median_lab=np.median(cand_lab[valid],axis=0).tolist())
 out["color_pass"]=out["reference_support"]>=PATCH["min_ref_supported"] and out["candidate_known"]>=PATCH["min_candidate_known"] and out["median_delta"]<=PATCH["max_median_delta"]
 if expect_pattern:
  ref=spectrum(ref_lab[...,0],valid,w/ref_lab.shape[1]); stock=spectrum(cand_lab[...,0],valid,w/ref_lab.shape[1])
  out.update(source_pattern=ref,native_pattern=stock,pattern_pass=False)
  if ref["defined"] and stock["defined"]:
   angle=abs((ref["angle_deg"]-stock["angle_deg"]+90)%180-90)
   pitch=stock["pitch_cm"]/ref["pitch_cm"]
   ok=stock["strength_lstar"]>=max(PATCH["strength_floor"],PATCH["strength_scale"]*ref["strength_lstar"])
   ok=ok and stock["anisotropy"]>=max(PATCH["anisotropy_floor"],PATCH["anisotropy_scale"]*ref["anisotropy"])
   out.update(angle_error=angle,pitch_ratio=pitch,pattern_pass=bool(ok and angle<=PATCH["max_angle"] and PATCH["pitch_ratio_min"]<=pitch<=PATCH["pitch_ratio_max"]))
 out["pass"]=out["color_pass"] and out.get("pattern_pass",True)
 return out

def clip_depth_raster(tris,uv,ids,images,cam,slice_depth,w=440,h=240):
 # Clip triangles against the two world-space depth planes, interpolating the
 # corresponding UV on each new edge. Both reference and candidate use these planes.
 eye=np.asarray(cam[1],dtype=float);eye/=np.linalg.norm(eye)
 at=np.asarray(cam[2],dtype=float); tt=[];uu=[];ii=[]
 def plane(pts,sign):
  out=[]
  for a,b in zip(pts,pts[1:]+pts[:1]):
   d0=slice_depth-sign*((a[:3]-at)@eye);d1=slice_depth-sign*((b[:3]-at)@eye)
   if d0>=0:out.append(a)
   if (d0>=0)!=(d1>=0):out.append(a+(b-a)*(d0/(d0-d1)))
  return out
 pos=(tris-at)@eye
 original=np.flatnonzero(np.all(abs(pos)<=slice_depth,axis=1))
 if len(original):tt.extend(tris[original]);uu.extend(uv[original]);ii.extend(ids[original])
 ii2=np.flatnonzero((pos.min(1)<=slice_depth)&(pos.max(1)>=-slice_depth)&~np.all(abs(pos)<=slice_depth,axis=1))
 for i in ii2:
  poly=plane(list(np.concatenate((tris[i],uv[i]),axis=1)),1)
  if len(poly)<3:continue
  poly=plane(poly,-1)
  for j in range(1,len(poly)-1):
   tri=np.asarray([poly[k] for k in (0,j,j+1)]);tt.append(tri[:,:3]);uu.append(tri[:,3:]);ii.append(ids[i])
 if not tt:
  return np.full((h,w),-np.inf),np.full((h,w,3),230,dtype=np.uint8),np.full((h,w),-1,dtype=np.int32)
 return raster(np.asarray(tt),np.asarray(uu),np.asarray(ii),images,cam,shade=False,w=w,h=h)

def controls(case):
 scene=STUDIES[case](); p,u,ids=scene.arrays()
 cc={"self_features":[],"shift_features":[],"closed_features":[],"windows":{}}
 sf,tf=features(case,p),features(case,p+[150,0,0])
 extra=Study()
 if case=="D": extra.rect("bad solid opening","pale_concrete",-823,-632,554,599,49,259)
 else: extra.rect("bad solid opening","pale_concrete",-405,-291,610,641,308,431)
 ep,*_=extra.arrays()
 bad=features(case,np.concatenate((p,ep)))
 for out,item in (("self_features",sf),("shift_features",tf),("closed_features",bad)):
  cc[out]=[k for k,v in item.items() if not v["pass"]]
 assert not cc["self_features"] and cc["shift_features"] and cc["closed_features"],(case,cc)
 pix=[np.asarray(texture(x.mat)) for x in scene.parts]
 alt={"slate_pavers":"warm_brick","warm_brick":"ink_enamel","verdigris_ribs":"warm_brick",
      "ink_enamel":"warm_brick","timber boards":"ink_enamel","charcoal_seam":"pale_concrete",
      "sandstone_tiles":"ink_enamel","pale_concrete":"charcoal_seam"}
 off=[np.asarray(texture(alt[x.mat])) for x in scene.parts]
 rot=[np.asarray(texture(x.mat,wrong_orientation=True)) for x in scene.parts]
 assert all(np.array_equal(a.astype('i8').sum((0,1)),b.astype('i8').sum((0,1))) for a,b in zip(pix,rot))
 for key,d,at,w,cut,role,pattern in WINDOWS[case]:
  cam=(key,d,at,w)
  dep,img,parts=clip_depth_raster(p,u,ids,pix,cam,cut)
  _,wrong,_=clip_depth_raster(p,u,ids,off,cam,cut)
  _,turned,_=clip_depth_raster(p,u,ids,rot,cam,cut)
  refid=np.isin(parts,[i for i,a in enumerate(scene.parts) if role in a.name])
  a,b,c=lab(img),lab(wrong),lab(turned)
  scores=[window_score(a,x,refid,refid,1,1,w,pattern) for x in (a,b,c)]
  cc["windows"][key]=[{"pass":s["pass"],"median_delta":s.get("median_delta"),
     "angle_error":s.get("angle_error"),"pitch_ratio":s.get("pitch_ratio"),
     "ref_aniso":s.get("source_pattern",{}).get("anisotropy"),"source_strength":s.get("source_pattern",{}).get("strength_lstar"),
     "source_pitch":s.get("source_pattern",{}).get("pitch_cm"),"samples":s["compared"]} for s in scores]
 assert all(v[0]["pass"] for v in cc["windows"].values()),(case,cc)
 assert any(not v[1]["pass"] for v in cc["windows"].values())
 assert any(not v[2]["pass"] for v in cc["windows"].values())
 return cc

if __name__=="__main__":
 print(json.dumps({case:controls(case) for case in STUDIES},indent=2,allow_nan=False))
