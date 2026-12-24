"""Select whole features by their *actually visible pixels* in an author-selected family of source views."""
import re
import numpy as np
from PIL import Image
def region(b,base,s):
    if not isinstance(s,dict) or set(s)-{'views','rect','materials','material_contains','origin','max_features','minimum_pixels','scope','source_type'}:raise ValueError('Invalid visual brush. Supply original views and visible-family conditions.')
    poses=s.get('views',list(range(1,len(b['source_views'])+1)))
    if not isinstance(poses,list) or not poses or len(poses)>32 or any(type(j)is not int or not 1<=j<=len(b['source_views']) for j in poses):raise ValueError('Choose real source view numbers.')
    box=s.get('rect',[0,0,1,1]);scope=s.get('scope','local');mx=s.get('max_features',64);limit=s.get('minimum_pixels',60)
    if len(box)!=4 or not 0<=box[0]<box[2]<=1 or not 0<=box[1]<box[3]<=1 or type(mx)is not int or not 1<=mx<=1500 or type(limit)is not int or limit<1 or scope not in ('local','local-and-near-boundary'):raise ValueError('Bad visible selection bounds, ownership, or cost.')
    defs=b['original_features'];ids=b['render_instance_order'];vol=np.asarray(b['roi_game_cm']).reshape(2,3);p={};h=np.zeros(len(ids)+3,dtype=np.int64);best={}
    for j in poses:
        q=b['source_views'][j-1]
        with Image.open(base/'images'/q['id_file']) as im:
            sz=np.array([*im.size,*im.size]);bb=tuple(np.round(np.array(box)*sz).astype(int));a=np.asarray(im.crop(bb),dtype=np.int64);code=a[:,:,0]+256*a[:,:,1]+65536*a[:,:,2]
        n=np.bincount(code.ravel(),minlength=len(h))
        if len(n)!=len(h):raise ValueError('Original frame ID references the wrong source book.')
        h+=n
        for k in np.flatnonzero(n[3:])+3:
            if k not in best or n[k]>best[k][0]:best[k]=(n[k],j)
    out=[]
    for k in sorted(np.flatnonzero(h[3:]>=limit)+3,key=lambda k:(-int(h[k]),ids[k-3])):
        d=defs[ids[k-3]];a=np.asarray(d['bounds_game_cm']);gap=np.maximum(0,np.maximum(a[0],vol[0])-np.minimum(a[1],vol[1]));near=float(np.linalg.norm(gap));m=d['original_materials']
        if near>(.5 if scope=='local' else 650):continue
        if s.get('materials') and not set(m)&set(s['materials']):continue
        if s.get('material_contains') and not any(str(s['material_contains']).casefold() in x.casefold() for x in m):continue
        if s.get('origin') and d['origin'] not in ([s['origin']] if isinstance(s['origin'],str) else s['origin']):continue
        if s.get('source_type') and d.get('original_visual_type')!=s['source_type']:continue
        out.append({'id':ids[k-3],'seen_pixels_total':int(h[k]),'best_view':best[k][1],'distance_outside_region_cm':round(near,2),'materials':m,'origin':d['origin']})
        if len(out)>=mx:break
    return out
