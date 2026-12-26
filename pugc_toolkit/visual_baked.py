"""Private source illumination: actual paired Source-1 static style-0 RGBExp32 light samples.
No radiance, diffuse textures, lightmaps, or authored geometry may be exported in the PUGC.
"""
from collections import Counter
import struct
import numpy as np

class LightAtlas:
    side=1024
    def __init__(self,path):
        from .refvbsp import _Bsp
        self.errors=Counter();self.count=0;self.pages=[];self.cursor=[0,0,0];self.cache={};self.samples=0
        with path.open('rb') as f:
            bsp=_Bsp(f,path.stat().st_size);sourceidx=7 if bsp.lumps[7][1] else 58
            pair=next(((i,j) for i,j in ((58,53),(7,8)) if bsp.lumps[i][1] and bsp.lumps[j][1] and max(bsp.lumps[j][1],bsp.lumps[j][3])<=64<<20),None)
            self.pair=pair;self.faces=self.data=self.original=b''
            if pair:self.faces=bsp.lump(pair[0]);self.data=bsp.lump(pair[1]);self.original=self.faces if sourceidx==pair[0] else bsp.lump(sourceidx)
    def tile(self,i):
        if i in self.cache:return self.cache[i]
        self.cache[i]=None
        if not self.pair or i<0 or 56*(i+1)>min(len(self.faces),len(self.original)):return None
        o=i*56;f=self.faces
        # Matching face number alone is insufficient when HDR and geometry face tables differ.
        if self.original[o:o+16]!=f[o:o+16] or self.original[o+28:o+44]!=f[o+28:o+44]:self.errors['unmatched_source_face']+=1;return None
        off=struct.unpack_from('<i',f,o+20)[0];x,y,wm,hm=struct.unpack_from('<4i',f,o+28);w,h=wm+1,hm+1
        if f[o+16]!=0 or off<0 or not (1<=w<=512 and 1<=h<=512) or off+4*w*h>len(self.data):self.errors['no_verified_static_style0']+=1;return None
        raw=np.frombuffer(self.data,np.uint8,count=w*h*4,offset=off).reshape(h,w,4);exp=raw[:,:,3].copy().view(np.int8)
        if abs(exp.astype(int)).max()>40:self.errors['unsupported_exponent']+=1;return None
        rgb=np.ldexp(raw[:,:,:3].astype(float),exp[:,:,None])
        # Diagnostic exposure curve, common to every face. RGB data and local shadow gradients really are from the source;
        # this is not the original engine's HDR adaptation, tonemapping, ambient probe or shader.
        scale=np.maximum(.001,rgb/135.);lum=scale@np.array([.2126,.7152,.0722]);ratio=np.clip(scale/np.maximum(.02,lum[:,:,None]),.58,1.45)
        mod=np.clip(np.maximum(.025,lum)**.59,.10,1.62)[:,:,None]*(.76+.24*ratio);rgb=np.uint8(np.round(np.clip(mod/1.8,0,1)*255.))
        xx,yy,row=self.cursor
        if xx+w+4>self.side:xx,yy,row=0,yy+row,0
        if not self.pages or yy+h+4>self.side:
            if len(self.pages)>=12:self.errors['bounded_atlas_capacity']+=1;return None
            self.pages.append(np.full((self.side,self.side,3),142,np.uint8));xx=yy=row=0
        atlas=self.pages[-1];xx+=2;yy+=2;atlas[yy-2:yy+h+2,xx-2:xx+w+2]=np.pad(rgb,((2,2),(2,2),(0,0)),mode='edge')
        self.cursor=[xx+w+2,yy-2,max(row,h+4)];self.count+=1;self.samples+=w*h
        val=(len(self.pages)-1,np.array([xx-x+.5,yy-y+.5]),(w,h,x,y));self.cache[i]=val;return val
    def uv(self,i,raw):
        row=self.tile(i)
        if row is None:return None
        p,offset,(w,h,x,y)=row;u=np.asarray(raw,float)
        if not np.isfinite(u).all() or np.min(u[:,:,0])<x-1.2 or np.max(u[:,:,0])>x+w+.2 or np.min(u[:,:,1])<y-1.2 or np.max(u[:,:,1])>y+h+.2:
            self.errors['declared_coordinate_mismatch']+=1;return None
        return (p,(u+offset).astype(np.float32)/self.side)
    def describe(self):
        return dict(geometry_to_light_face_validation='plane/surfedge span, texinfo, displacement and lightmap extents match paired faces',light_lump=self.pair[1] if self.pair else None,face_lump=self.pair[0] if self.pair else None,verified_style0_faces=self.count,actual_light_samples=self.samples,atlas_pages=len(self.pages),skipped=dict(self.errors),mode='original static world style 0 RGBExp32 irradiance, diagnostic bounded exposure; unsupported models use neutral lighting, not original Source client')
