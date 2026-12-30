"""Pixel-only atlas comparison with conservative opaque-foreground heuristics.

Atlas colors come exclusively from known material samples, never from preview
RGB (including gray fallback or diagnostic pink missing-texture hatching).
"""
from __future__ import annotations

import base64
from colorsys import rgb_to_hsv
from collections import deque
from functools import lru_cache
from itertools import islice
from math import log, sqrt
from statistics import median

from PIL import Image, ImageOps, ImageStat

from pugc_toolkit import atlas_sheet, prop_atlas as native

PIXELS=96
N=18


def signature(mask, aspect=None):
    bbox=mask.getbbox()
    if not bbox:
        return None
    im=mask.crop(bbox)
    if aspect is None:
        aspect=im.width/im.height
    raster=bytes(int(v>=112) for v in im.resize((N,N),Image.Resampling.BILINEAR).tobytes())
    bits=int.from_bytes(raster,"big")
    # One bit per byte in the occupancy encoding, so bit_count counts pixels.
    if bits.bit_count() < 4:
        return None
    h=[sum(raster[y*N:(y+1)*N])/N for y in range(N)]
    w=[sum(raster[x::N])/N for x in range(N)]
    center=sum(raster[y*N+x] for y in range(6,12) for x in range(6,12))/36
    return bits, max(.015,min(68,aspect)), h+w, center


def distance(a,b):
    am,ar,av,ac=a
    bm,br,bv,bc=b
    overlap=(am&bm).bit_count()/max(1,(am|bm).bit_count())
    return (.80*(1-overlap)+.23*min(3,abs(log(ar/br)))+
            .38*sum(abs(x-y) for x,y in zip(av,bv))/len(av)+.12*abs(ac-bc))


def rgb_distance(a,b):
    aa=rgb_to_hsv(*(v/255 for v in a))
    bb=rgb_to_hsv(*(v/255 for v in b))
    hue=abs(aa[0]-bb[0])
    hue=min(hue,1-hue)
    center=min(1,3.0*hue)*(min(aa[1],bb[1])**.5)
    return center+.38*abs(aa[1]-bb[1])+.22*abs(aa[2]-bb[2])


def channels(pix):
    return [median(c) for c in zip(*pix)]


def dist(a,b):
    # Channel sum; chroma distinguishes similarly bright outdoor backgrounds.
    return sum(abs(x-y) for x,y in zip(a,b))


def clean(mask,w,h):
    visited=bytearray(w*h)
    groups=[]
    for seed,x in enumerate(mask):
        if not x or visited[seed]:
            continue
        queue=deque([seed]);visited[seed]=1;component=[]
        while queue:
            i=queue.popleft();component.append(i)
            y,x=divmod(i,w)
            neighbours=([i-1] if x else [])+([i+1] if x+1<w else [])+([i-w] if y else [])+([i+w] if y+1<h else [])
            for n in neighbours:
                if mask[n] and not visited[n]:
                    visited[n]=1;queue.append(n)
        if len(component)>=4:
            groups.append(component)
    if not groups:
        return None
    main=max(groups,key=len)
    bars=bytearray(w*h)
    cutoff=max(5,len(main)*.075)
    for group in groups:
        if len(group)>=cutoff:
            for i in group:
                bars[i]=255
    return Image.frombytes("L",(w,h),bytes(bars))


def chroma(pixel):
    r,g,b=pixel
    norm=max(75,r+g+b)
    return (180*(r-g)/norm,180*(g-b)/norm)


def segment(im):
    """Try background differences and chromatic salience, not semantic detection."""
    w,h=im.size
    data=list(im.getdata())
    ed=max(1,min(w,h)//13)
    border=[p for i,p in enumerate(data) if (i%w < ed or i%w >= w-ed or i//w < ed or i//w >= h-ed)]
    if not border:
        return
    global_color=channels(border)
    variations=sorted(dist(p,global_color) for p in border)
    local_profiles=[]
    for y in range(h):
        ys=range(max(0,y-3),min(h,y+4))
        left=channels([data[j*w+i] for j in ys for i in range(ed)])
        right=channels([data[j*w+i] for j in ys for i in range(w-ed,w)])
        local_profiles.append((left,right))
    row_mask=[0]*(w*h)
    global_mask=[0]*(w*h)
    color_mask=[0]*(w*h)
    global_threshold=max(36,min(85,variations[(len(variations)*7)//10]+14))
    edges=[tuple(chroma(v) for v in pair) for pair in local_profiles]
    ref=chroma(global_color)
    for i,p in enumerate(data):
        y,x=divmod(i,w)
        local=local_profiles[y]
        global_mask[i]=int(dist(p,global_color)>global_threshold)
        row_mask[i]=int(min(dist(p,v) for v in local)>44)
        signal=chroma(p)
        color_mask[i]=int(min(dist(signal,v) for v in (*edges[y],ref))>29 and
                          min(dist(p,v) for v in local)>25)
    for hard in (color_mask,row_mask,global_mask):
        mask=clean(hard,w,h)
        if mask is None:
            continue
        bbox=mask.getbbox()
        count=mask.histogram()[255]
        fill=count/(w*h)
        if not (.012<fill<.83) or min(bbox[2]-bbox[0],bbox[3]-bbox[1])<5:
            continue
        sides=sum((bbox[0]<2,bbox[1]<2,w-bbox[2]<2,h-bbox[3]<2))
        penalty=.02*sides+(.052 if fill<.045 else 0)
        # An isolated chromatic component can reject a cast shadow in an
        # otherwise near-neutral scene. Keep other hypotheses for gray props.
        yield mask,penalty-(.06 if hard is color_mask else 0)


def pattern(im,mask):
    """Small normalized interior edge profile, independent of absolute light."""
    box=mask.getbbox()
    if not box:
        return None
    n=26
    mono=im.convert("L").crop(box).resize((n,n),Image.Resampling.BILINEAR).tobytes()
    valid=mask.crop(box).resize((n,n),Image.Resampling.BILINEAR).tobytes()
    total=0
    bins=[0.]*18
    for y in range(1,n-1):
        for x in range(1,n-1):
            j=y*n+x
            if min(valid[j],valid[j-1],valid[j+1],valid[j-n],valid[j+n])<225:
                continue
            dx=abs(mono[j+1]-mono[j-1])
            dy=abs(mono[j+n]-mono[j-n])
            q=(min(2,3*y//n)*3+min(2,3*x//n))*2
            bins[q]+=dx
            bins[q+1]+=dy
            total+=dx+dy
    if total<170:
        return None
    return [v/total for v in bins]


def pattern_loss(a,b):
    if a is None:
        return 0.
    if b is None:
        return .08
    return .21*sum(abs(x-y) for x,y in zip(a,b))


def photo(path):
    with Image.open(path) as source:
        if source.width*source.height>16_777_216 or getattr(source,"n_frames",1)!=1:
            raise ValueError("Use a single image up to 16 megapixels.")
        im=ImageOps.exif_transpose(source).convert("RGBA")
    im.thumbnail((PIXELS,PIXELS),Image.Resampling.LANCZOS)
    alpha=im.getchannel("A").point(lambda a:255 if a>=128 else 0)
    masks=[(alpha,0)] if alpha.getextrema()[0]==0 else list(segment(im.convert("RGB")))
    results=[]
    for mask,penalty in masks:
        descriptor=signature(mask)
        if descriptor is None:
            continue
        color=ImageStat.Stat(im.convert("RGB"),mask).median
        flip=signature(mask.transpose(Image.Transpose.FLIP_LEFT_RIGHT))
        results.append((descriptor,flip,color,penalty,pattern(im,mask)))
    return results,("supplied_alpha" if alpha.getextrema()[0]==0 else "estimated_opaque_foreground")


@lru_cache(maxsize=1)
def catalogue():
    known=native.index()[0]["rows"]
    evidence={}
    for key,row in known.items():
        oid=int(key)
        axes=native.size_of(row)
        outlines=[];color=[]
        for side,f in row["faces"].items():
            w,h,_=native.values(axes,native.BASIS[side])
            if w>0 and h>0:
                mask=Image.frombytes("L",(48,48),base64.b64decode(f["depth48"])).point(lambda v:255 if v else 0)
                s=signature(mask,w/h)
                if s:
                    rgb = f.get("rgb") if f["known"]>.45*f["fill"] else None
                    appearance=None
                    color_pool=[rgb] if rgb is not None else []
                    if rgb is not None and f["known"]>=f["fill"]-0.000001:
                        # Only complete orthographic faces are sampled; even
                        # here the conservative interior omits alpha edges.
                        full=atlas_sheet.tile(oid,side)
                        a=full.getchannel("A").point(lambda v:255 if v>=247 else 0)
                        if a.getbbox():
                            appearance=pattern(full,a)
                            thumb=full.resize((24,24),Image.Resampling.BILINEAR)
                            pix=[p[:3] for p in list(thumb.getdata()) if p[3]>=247]
                            if pix:
                                sats=sorted(pix,key=lambda p:rgb_to_hsv(*(v/255 for v in p))[1])
                                color_pool.append(channels(sats[max(0,len(sats)*3//4):]))
                    outlines.append((s,color_pool,appearance))
                    if rgb is not None:
                        color.append(rgb)
        for j in range(6,10):
            alpha=atlas_sheet.tile(oid,j).getchannel("A").point(lambda a:255 if a>=128 else 0)
            outline=signature(alpha)
            if outline:
                outlines.append((outline,[],None))
        if outlines:
            evidence[oid]=(outlines,color)
    return evidence


def compare_photo(path,request,budget,eligible):
    observations,source=photo(path)
    if not observations:
        return [],("color_only_no_credible_foreground" if source!="supplied_alpha" else "color_and_silhouette")
    scored=[]
    for oid,(views,colors) in catalogue().items():
        best=None
        for desc,flip,rgb,penalty,appearance in observations:
            # When low-saturation/uncertain, prefer the shape rather than
            # pretending that the photo lighting matches game base color.
            saturation=rgb_to_hsv(*(v/255 for v in rgb))[1]
            color_weight=.33+.47*saturation
            color_scores=[rgb_distance(rgb,c) for c in colors]
            fallback=min(color_scores) if colors else .24
            for view,measured,texture in views:
                matching=min(distance(desc,view),distance(flip,view))
                color_loss=min((rgb_distance(rgb,c) for c in measured),default=fallback)
                structure=pattern_loss(appearance,texture) if source=="estimated_opaque_foreground" else 0.
                value=matching+color_weight*color_loss+structure+penalty
                if best is None or value<best:
                    best=value
        scored.append((best,oid))
    scored.sort()
    by={oid:s for s,oid in scored}
    candidates=[]
    order=iter(oid for _,oid in scored)
    while (ids:=list(islice(order,24))):
        for r in eligible(ids,request,budget):
            oid=r["objectId"]
            value=by[oid]
            candidates.append((value,oid,r))
        if len(candidates)>=max(38,5*request.get("limit",5)):
            break
    candidates.sort(key=lambda p:(p[0],p[1]))
    return [r for _,_,r in candidates],source+"_shape_and_known_color"
