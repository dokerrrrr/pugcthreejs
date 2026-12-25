"""Bounded albedo subset of Source's WorldVertexTransition. No color is invented."""
import math
import re

from .source_paths import canon

# Valve's documented center / scale / rotate / translate syntax. We only claim
# scale and translation: reject non-zero rotation rather than guessing handedness.
_FIELDS=re.compile(r"center\s+(\S+)\s+(\S+)\s+scale\s+(\S+)\s+(\S+)\s+rotate\s+(\S+)\s+translate\s+(\S+)\s+(\S+)",re.I)

def affine(text):
    if not text:return [1.,1.,0.,0.]
    m=_FIELDS.fullmatch(text.strip())
    if not m:return None
    try:cx,cy,sx,sy,rot,x,y=map(float,m.groups())
    except ValueError:return None
    if any(not math.isfinite(n) or abs(n)>4096 for n in (cx,cy,sx,sy,rot,x,y)) or rot%360!=0:return None
    return [sx,sy,x+cx*(1-sx),y+cy*(1-sy)]

def bind_layers(opt,texture):
    sec=canon(opt.get('$basetexture2'));mask=canon(opt.get('$blendmodulatetexture'))
    if not sec:return None
    xfm=[affine(opt.get(k)) for k in ('$basetexturetransform','$basetexturetransform2','$blendmasktransform')]
    if None in xfm or opt.get('$seamless_scale','0').strip() not in ('','0','0.0'):return None
    s=texture(sec,0.,512)
    if not s:return None
    imgs={'source_blend_url':s[0]}
    info={'source_second_diffuse':{'label':sec,'sha256':s[2],'source':s[1],'dimensions':[s[3],s[4]],'preview_dimensions':list(s[0].shape[:2][::-1])},'source_uv_affine':xfm,
          'additional_blend_layer_not_reconstructed':False,'source_weight':'BSP CDispVert.m_flAlpha, original grid vertex order, clipped only after finite/range checks; shader perspective interpolation',
          'source_cutout':'Authored first diffuse alpha and original cutoff are retained, never synthesized from vertex blend weight.',
          'source_shader_limits':'Diffuse mixing only, not exact client material, detail/normal maps, tint, fog or exposure.'}
    def enabled(k):return opt.get(k,'0').strip().casefold() not in ('','0','0.0','false')
    # CS:GO newlayerblending is not the public SDK 2013 fancy blend function.
    # Expose the approximation. Do not pretend its proprietary softness is the SDK mask.
    if enabled('$newlayerblending') or enabled('$maskedblending') or enabled('$selfillum'):
        mode='vertex_only_nonstandard_shader_approximation'
    elif mask:
        z=texture(mask,0.,512)
        if z:
            imgs['source_blend_mask_url']=z[0]
            info['source_blend_modulation']={'label':mask,'sha256':z[2],'source':z[1],'dimensions':[z[3],z[4]],'preview_dimensions':list(z[0].shape[:2][::-1]),'color_space':'raw non-sRGB'}
            mode='sdk2013_modulation_rg'
        else:mode='vertex_only_missing_modulation_approximation'
    else:mode='vertex_linear'
    info['source_blend_mode']=mode
    return imgs,info

def first_layer_control(scene, dest, views, cams, size, chromium):
    """A/B audit: clone only the material manifest, never touch original pose or geometry."""
    from copy import copy,deepcopy
    from hashlib import sha256
    from pathlib import Path
    import numpy as np
    from PIL import Image
    from .visual_book import capture
    control=copy(scene);control.manifest=deepcopy(scene.manifest)
    switched=0
    for model in control.manifest['models'].values():
        for material in model.get('materials',()):
            if material.get('source_blend_url'):
                # Same shader, base UV transform, samplers, mip order and alpha tests.
                # Only the final painted interpolation weight changes in the control.
                material['source_blend_force_zero']=True;switched+=1
    dst=Path(dest)/'first-layer-control';dst.mkdir()
    before,_=capture(control,dst,cams,size,chromium,True)
    records=[]
    for base,paint in zip(before,views):
        ids0=(dst/base['id_file']).read_bytes();ids1=(Path(dest)/paint['id_file']).read_bytes()
        if base['camera_sha256']!=paint['camera_sha256'] or ids0!=ids1:raise ValueError('Layer control changed original camera or pickable pixel identities.')
        a=np.asarray(Image.open(dst/base['file']).convert('RGB'),dtype=np.int16)
        b=np.asarray(Image.open(Path(dest)/paint['file']).convert('RGB'),dtype=np.int16)
        delta=np.abs(a-b)
        records.append({'view':paint['id'],'camera_sha256':paint['camera_sha256'],'identical_pick_mask_sha256':sha256(ids0).hexdigest(),
                        'base_only':'images/first-layer-control/'+base['file'],'painted':'images/'+paint['file'],
                        'before_sha256':base['sha256'],'after_sha256':paint['sha256'],'mean_abs_rgb_change_0_255':round(float(delta.mean()),4),
                        'pixels_changed_max_channel_gt_3':int(np.sum(np.max(delta,axis=-1)>3)),'pixels':int(a.shape[0]*a.shape[1])})
    return {'description':'Exact same sector, camera, geometry, UV, lighting, image size, external asset bytes and feature-ID pixels; only the final painted mix weight becomes zero for the control (first diffuse); all three authored sampler transforms stay active. Neither image is a screenshot of the game client.','draw_materials_switched':switched,'views':records}
