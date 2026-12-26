"""Explicit author match from an actual photograph to the selected visible original finish, never implicit registration."""
from hashlib import sha256
from pathlib import Path
import os
from PIL import Image
from .visual_book import read,save,fresh
from .visual_author import select

def swatches(a):
    b=read(a.book/'book.json');inp=read(a.observations)
    if not isinstance(inp,dict) or not isinstance(inp.get('observations'),list) or len(inp['observations'])>128:raise ValueError('Expected a bounded list of photographed material observations.')
    dest=fresh(a.out);result={};log=[]
    for i,q in enumerate(inp['observations']):
        fid=q.get('id') or select(b,a.book,q['view'],q['at'])
        if fid not in b['original_features']:raise ValueError('Choose a visible measured original, not empty space.')
        d=b['original_features'][fid];mat=q.get('material') or (d['original_materials'][0] if len(d['original_materials'])==1 else None)
        if mat not in d['original_materials']:raise ValueError('Name the specific observed source material on a multi-finish element.')
        photo=q.get('photo',0)
        if type(photo)is not int or not 1<=photo<=len(b['original_photos']):raise ValueError('Pick a genuine supplied original photograph.')
        row=b['original_photos'][photo-1];crop=q.get('crop')
        if not isinstance(crop,list) or len(crop)!=4 or not 0<=crop[0]<crop[2]<=1 or not 0<=crop[1]<crop[3]<=1:raise ValueError('A photo crop is a normalized [left,top,right,bottom] rectangle.')
        with Image.open(a.book/'images'/row['file']) as im:
            box=tuple(round(x*y) for x,y in zip(crop,(*im.size,*im.size)))
            if min(box[2]-box[0],box[3]-box[1])<4:raise ValueError('The original photo observation has too few independent pixels.')
            tile=im.convert('RGB').crop(box);tile.thumbnail((512,512));file='observed-%03d.png'%(i+1);tile.save(dest/file)
        if mat in result:raise ValueError('Use one elected source observation per material per revision.')
        rec={'kind':'photo_swatch_proxy','file':file,'sha256':sha256((dest/file).read_bytes()).hexdigest(),'original_photo_sha256':row['input_sha256'],'original_filename':row['input_name'],'photo_crop':crop,'elected_feature':fid,'observation_note':str(q.get('reason',''))[:300]}
        result[mat]=rec;log.append({'source_material':mat,**rec})
    save(dest/'bindings.json',result);save(dest/'SOURCE.json',{'original_geometry_sha256':b['geometry_sha256'],'observations':log,'limits':'Visual observations of photographs only. Perspective and lighting may be baked into the swatch; never original UV/albedo, automatic photo pose or stock-map content.'});return {'bindings':str(dest/'bindings.json'),'matched_materials':len(result)}
