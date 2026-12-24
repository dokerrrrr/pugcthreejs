"""Screenshot outranks diagnostic proxy; no unknown or stock-painted source is an appearance target."""
import hashlib
from pathlib import Path
import numpy as np
from PIL import Image
from .appearance_palette import _lab,SRGB
from .sector_pattern import structure,local_axis
from .sector_prop_appearance import side_signature,distance
from .sector_finishes import fit_family
from .visual_book import read

def open_local(base,name):
    root=(Path(base)/'images').resolve();p=(root/name).resolve()
    if not p.is_relative_to(root) or not p.is_file() or p.stat().st_size>28<<20:raise ValueError('Invalid original book image.')
    with Image.open(p) as i:
        if i.width*i.height>20_000_000:raise ValueError('Oversized local image.')
        return i.convert('RGB')

def evidence(book,base,fs,view,photo,crop):
    all_ids=book['render_instance_order'];rec=book['source_views'][view-1];ids=read(base/'appearance-provenance.json')['materials']
    modes={ids.get(k,{}).get('appearance','unknown') for f in fs for k in f.get('appearance_ids',[])}
    valid={'source_embedded_or_declared_diffuse','source_diffuse','local_source_vmt_vtf','source_vmt_vtf','source_constant_base_color','original_local_vmt_base_diffuse'}
    allowed=bool(modes) and all(k in valid or k.startswith('source_authored_') or k.startswith('source_vmt') for k in modes)
    if photo is not None:
        if type(photo)is not int or not 1<=photo<=len(book['original_photos']):raise ValueError('Choose an actual supplied original photo number.')
        if crop is None or len(crop)!=4 or not 0<=crop[0]<crop[2]<=1 or not 0<=crop[1]<crop[3]<=1:raise ValueError('Choose the corresponding original photo crop in normalized x0 y0 x1 y1.')
        p=book['original_photos'][photo-1];orig=open_local(base,p['file']);box=np.rint(np.array(crop)*np.array([orig.width,orig.height,orig.width,orig.height])).astype(int)
        im=orig.crop(tuple(box));mask=Image.new('L',im.size,255)
        if min(im.size)<12:raise ValueError('Original photo crop must span at least twelve genuine pixels on each axis.')
        method=('author-linked supplied original reference image; its photographic provenance is not inferred' if p.get('credit')=='user-supplied' else 'author-linked supplied original photograph or game screenshot; not a registered renderer pose');supported=True
        ident={'photo_number':photo,'normalized_crop':list(crop),'input_photo_sha256':p['input_sha256'],'photo_title':p['title']}
    else:
        if crop is not None:raise ValueError('A photo crop must refer to an actual supplied photograph.')
        orig=open_local(base,rec['file']);codes=np.asarray(open_local(base,rec['id_file']),dtype=int);code=codes[:,:,0]+256*codes[:,:,1]+65536*codes[:,:,2];m=np.isin(code,[all_ids.index(f['feature_id'])+3 for f in fs]);ys,xs=np.where(m)
        if not len(xs):raise ValueError('This original element is not visible in this view; choose a camera showing it.')
        bounds=(xs.min(),ys.min(),xs.max()+1,ys.max()+1);im=orig.crop(bounds);mask=Image.fromarray(m.astype('uint8')*255).crop(bounds)
        supported=bool(allowed and len(xs)>=100);method='registered source render with authored original diffuse, includes lighting' if supported else 'diagnostic view only; proxy, missing original appearance, or insufficient visible samples -- NOT used to rank colour'
        ident={'view':view,'visible_selected_pixels':int(len(xs)),'original_appearance_modes':sorted(modes)}
    image=im.copy();sz=(48,48);rgb=np.asarray(im.resize(sz,Image.Resampling.BILINEAR));mk=np.asarray(mask.resize(sz,Image.Resampling.NEAREST))>0;lab=_lab(SRGB[rgb]);enough=mk.sum()>=70
    return image,{'mode':method,'colour_evidence_available':bool(supported and enough),'source_physical_pattern_scale':'unknown: this is a perspective viewport or unregistered photograph; no centimetres inferred from it',**ident},({'median':np.median(lab[mk],axis=0),'texture':structure(lab,mk),'side':side_signature(lab,mk)} if supported and enough else None)

def losses(hint,d,density,source_material,prop,segments):
    sem=fit_family(source_material,d['visible_materials'])[0] if not prop else 0.
    a=density.get('visible_anisotropy_p90');mag=density.get('visible_major_minor_scale_p90') or (None,None)
    detail=min(1.,max(.10,d['light_range']/.22));uv=detail*(.095*abs(np.log(max(1.,a)))+.032*np.mean(abs(np.log(np.maximum(.09,mag))))) if a and mag[0] else .12
    result={'observed_face_family':round(sem,5),'visible_uv_distortion':round(uv,5),'additional_native_objects':round(.080*(segments-1),5),'photo_or_trusted_source_palette':None,'observed_pattern':None,'band_contrast':None}
    if hint is not None:
        result['photo_or_trusted_source_palette']=round(float(np.linalg.norm((hint['median']-np.asarray(d['oklab_med']))*[.62,3.0,3.0])),5)
        v=local_axis(hint['texture'],d['image_pattern']);result['observed_pattern']=round(2*v,5) if v is not None else None
        if prop and hint['side']:
            h=side_signature(d['_outer_lab'],d['_outer_known'])
            if h:cost,component=distance(hint['side'],h);result['band_contrast']=round(float(component['different_broad_side_bands']+component['different_palette_contrast']),5)
    return result
