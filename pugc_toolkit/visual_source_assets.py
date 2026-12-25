"""Read only explicitly selected local Source materials, or a map's own bounded pak.
No Steam session, external search, download, original-asset export, VMT proxies or game execution.
"""
from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path,PurePosixPath
import re,stat,struct,zlib,zipfile
import numpy as np

from .source_paths import canon

_MATERIAL_BYTES = 192 << 20  # raw read budget; geometry reads have a separate ledger
_PREVIEW_BYTES = 384 << 20  # distinct retained decoded images, including alpha variants

def _preview_extent(size, used, cap, w, h):
    """Bound RGBA retention without denying all remaining materials at threshold.
    A late material keeps genuine pixels at a lower, explicitly reported resolution.
    """
    r=used/cap
    candidates=((1024,.52),(768,.70),(512,.84),(256,.94),(128,1.)) if size==1024 else ((512,.72),(256,.89),(128,1.))
    for limit,ratio in (*candidates,(64,1.)):
        if r>=ratio:continue
        scale=min(1.,limit/max(w,h))
        # ceil is a conservative bound for Pillow rounding, preserves aspect ratio.
        import math
        reserve=4*max(1,math.ceil(w*scale))*max(1,math.ceil(h*scale))
        if reserve<=cap-used:return limit
    return None


class _MaterialBudget(ValueError):
    pass


class SourceLibrary:
    def __init__(self,bsp_path,paths):
        from .refvbsp import _Bsp,_pak_index
        self.wvt={};self.blends={};self.layer_preview_bytes=0;self.f=None;self.pak=None;self.pk={};self.sources=[];self.cache={};self.reasons=Counter();self.total=0;self.inspected=set();self.material_paths={};self.images={};self.preview_bytes=0;self.pak_status="no_bsp"
        try:
            from srctools.vtf import VTF
            from srctools.vpk import VPK
        except ImportError:
            if paths:raise ValueError('Local Valve VPK/VTF support needs the optional [source-materials] extra with srctools. Use --diffuse for explicit local images instead.')
            self.reasons['vtf_decoder_not_installed']=1;self.pak_status='decoder_not_installed';return
        if len(paths)>4:raise ValueError('Select at most four local VPK directory files or materials roots.')
        if bsp_path is not None:
            self.f=Path(bsp_path).open('rb');bb=_Bsp(self.f,Path(bsp_path).stat().st_size,read_cap=_MATERIAL_BYTES+(24<<20));self.pak,self.pk,self.pak_status=_pak_index(bb)
        for z in paths:
            z=Path(z).resolve(strict=True)
            if z.is_dir():
                self.sources.append(('loose',(z/'materials').resolve() if (z/'materials').is_dir() else z,z.name));continue
            if not z.is_file() or not z.name.casefold().endswith('_dir.vpk') or z.stat().st_size>256<<20:raise ValueError('Choose a regular, bounded Source _dir.vpk and keep its parts beside it, or an explicit materials directory.')
            with z.open('rb') as f:header=f.read(28)
            if len(header)<12 or struct.unpack_from('<I',header)[0]!=0x55aa1234 or struct.unpack_from('<I',header,4)[0] not in (1,2) or struct.unpack_from('<I',header,8)[0]>64<<20:raise ValueError('Unsupported or oversized original VPK directory.')
            self.sources.append(('vpk',(VPK(z,mode='r'),z),z.name))
    def close(self):
        if self.pak:self.pak.close()
        if self.f:self.f.close()
    def material_path(self,candidates):
        """Check VMT existence in author-declared order without decoding unrelated assets."""
        candidates=tuple(candidates)
        if candidates in self.material_paths:return self.material_paths[candidates]
        for label in candidates:
            n=canon(label)
            if not n:continue
            q=n.removesuffix('.vmt')+'.vmt';key='materials/'+q
            if key in self.pk:break
            found=False
            for kind,src,_ in self.sources:
                if kind=='vpk':
                    if key in src[0]:found=True;break
                else:
                    path=(src/q).resolve()
                    if path.is_relative_to(src) and path.is_file():found=True;break
            if found:break
        else:label=None
        self.material_paths[candidates]=label
        return label
    def check_size(self,n):
        if n<0 or n>_MATERIAL_BYTES-self.total:raise _MaterialBudget('original material byte budget exhausted')
    def read(self,name,cap):
        q=canon(name)
        if not q:return None
        key='materials/'+q
        if self.pak and (entry:=self.pk.get(key)):
            if (entry.file_size>cap or entry.compress_size>cap+65536 or entry.flag_bits&1
                    or entry.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED)):return None
            self.check_size(entry.file_size)
            data=self.pak.read(entry);self.total+=len(data);return data,'embedded_source_bsp_pak'
        for kind,src,name in self.sources:
            if kind=='loose':
                p=(src/q).resolve()
                if not p.is_relative_to(src) or not p.is_file() or p.stat().st_size>cap:continue
                self.check_size(p.stat().st_size)
                with p.open('rb') as f:data=f.read(cap+1)
                if len(data)>cap:return None
                self.check_size(len(data));self.total+=len(data);return data,'user_selected_local_materials'
            z,path=src
            try:e=z[key]
            except KeyError:continue
            if len(e.start_data)+e.arch_len>cap:continue
            if e.arch_len and e.arch_index is not None:
                from srctools.vpk import get_arch_filename
                part=(path.parent/get_arch_filename(z.file_prefix,e.arch_index)).resolve()
                if not part.is_relative_to(path.parent) or not part.is_file() or e.offset+e.arch_len>part.stat().st_size:continue
            self.check_size(len(e.start_data)+e.arch_len)
            data=e.read()
            if (zlib.crc32(data)&0xffffffff)!=e.crc or len(data)!=len(e.start_data)+e.arch_len:continue
            self.total+=len(data);return data,'user_selected_local_vpk'
        return None
    def material(self,label,chain=()):
        from srctools import Keyvalues
        label=canon(label)
        if not label or label in chain or len(chain)>4:return None
        found=self.read(label.removesuffix('.vmt')+'.vmt',256<<10)
        if not found:return None
        data,origin=found
        # No proxies, console commands or scripts are interpreted; only the static diffuse and opacity flags below.
        try:root=next(iter(Keyvalues.parse(data.decode('utf-8-sig','replace'),single_line=True,allow_escapes=False)))
        except (ValueError,StopIteration):return None
        values={c.name:c.value for c in root if not c.has_children()};shader=root.name;files=[sha256(data).hexdigest()]
        if shader=='patch':
            inc=values.get('include','');parent=self.material(inc,(*chain,label))
            if not parent:return None
            shader,values,files=parent;values=dict(values);files=files+[sha256(data).hexdigest()]
            for k in root:
                if k.name in ('replace','insert') and k.has_children():
                    for c in k:
                        if not c.has_children() and (k.name=='replace' or c.name not in values):values[c.name]=c.value
        return shader,values,files
    def texture(self,tex,cut=0.,size=1024):
        from srctools.vtf import VTF,VTFFlags
        tex=canon(tex)
        if not tex:return None
        image_key=(tex.removesuffix('.vtf'),bool(cut),size)
        if image_key in self.images:
            arr,origin,digest,w,h,opaque_pixels=self.images[image_key]
        else:
            found=self.read(image_key[0]+'.vtf',24<<20)
            if not found:self.reasons['referenced_diffuse_not_available']+=1;return None
            data,origin=found
            if len(data)<64 or data[:4]!=b'VTF\0':self.reasons['invalid_vtf_header']+=1;return None
            w,h=struct.unpack_from('<HH',data,16)
            if not 1<=w<=4096 or not 1<=h<=4096 or w*h>12_000_000:self.reasons['oversized_source_material']+=1;return None
            # Reserve before decoding. An entire GPU/decoder working set is not claimed by this counter.
            extent=_preview_extent(size,self.preview_bytes if size==1024 else self.layer_preview_bytes,_PREVIEW_BYTES if size==1024 else 128<<20,w,h)
            if extent is None:
                self.reasons['decoded_preview_budget_exhausted']+=1;return None
            f=BytesIO(data);header=VTF.read(f,header_only=True)
            if header.flags&VTFFlags.ENVMAP or header.frame_count!=1 or header.depth!=1:self.reasons['cube_animated_or_volume_not_diffuse']+=1;return None
            f.seek(0);v=VTF.read(f)
            im=v.get(mipmap=0).to_PIL().convert('RGBA');opaque_pixels=im.getchannel('A').getextrema()==(255,255);im.thumbnail((extent,extent))
            arr=np.array(im)
            if not cut:arr[:,:,3]=255
            digest=sha256(data).hexdigest()
            self.images[image_key]=(arr,origin,digest,w,h,opaque_pixels)
            if size==1024:self.preview_bytes+=arr.nbytes
            else:self.layer_preview_bytes+=arr.nbytes
        return arr,origin,digest,w,h,opaque_pixels

    def blend(self,label):
        """Return source maps only; keep bindable arrays separate from JSON provenance."""
        from .source_wvt import bind_layers
        if label not in self.blends:
            self.blends[label]=None
            try:
                opts=self.wvt.get(label)
                if opts:self.blends[label]=bind_layers(opts,self.texture)
            except _MaterialBudget:self.reasons['material_read_budget_exhausted']+=1
            except (ValueError,KeyError,IndexError,TypeError,struct.error,OSError,EOFError,NotImplementedError,zipfile.BadZipFile,zlib.error):
                self.reasons['unsupported_secondary_diffuse']+=1
        return self.blends[label]

    def resolve(self,label):
        if label in self.cache:return self.cache[label]
        self.cache[label]=None
        if not self.sources and not self.pk:return None
        try:
            from srctools.vtf import VTF,VTFFlags
            mat=self.material(label)
            if mat:shader,opt,vhash=mat;tex=canon(opt.get('$basetexture',''))
            else:shader,opt,vhash='unconfirmed_direct_asset',{},[];tex=canon(label)
            if shader=='worldvertextransition' and opt.get('$basetexture2'):self.wvt[label]=opt
            if not tex:self.reasons['missing_base_texture_reference']+=1;return None
            if opt.get('$translucent','0').strip() not in ('','0'):
                self.reasons['translucent_source_not_ordered']+=1;return None
            cut=float(opt.get('$alphatestreference','.5')) if opt.get('$alphatest','0').strip() not in ('','0') else 0.
            if not 0<=cut<=1:cut=0.
            row=self.texture(tex,cut)
            if row is None:return None
            arr,origin,digest,w,h,opaque_pixels=row
            opaque=(mat is not None and opaque_pixels and not cut and shader in ('vertexlitgeneric','lightmappedgeneric','unlitgeneric')
                    and all(opt.get(k,'0').strip() in ('','0') for k in ('$additive','$decal','$vertexalpha','$translucent')) and opt.get('$alpha','1').strip() in ('1','1.0'))
            info={'source_static_opacity':('authored_alpha_test' if cut else 'verified_opaque_diffuse_and_shader' if opaque else 'other_or_unverified'),
                  'label':label,'appearance':'original_local_vmt_base_diffuse' if mat else 'original_local_same_label_vtf_unconfirmed_shader','provenance':origin,'source_texture_label':tex,'source_shader':shader,'source_vmt_sha256':vhash,'source_vtf_sha256':digest,'source_dimensions':[w,h],'preview_dimensions':[arr.shape[1],arr.shape[0]],'alpha_cutoff':cut,'additional_blend_layer_not_reconstructed':bool(opt.get('$basetexture2')),'confidence':'real local base-texture bytes; not complete Source shader, secondary layer, material modulation, light exposure or client verification'}
            self.cache[label]=(arr,info,cut);return self.cache[label]
        except _MaterialBudget:
            self.reasons['material_read_budget_exhausted']+=1;return None
        except (ValueError,KeyError,IndexError,TypeError,struct.error,OSError,EOFError,NotImplementedError,zipfile.BadZipFile,zlib.error) as exc:
            self.reasons['unsupported_or_missing_static_diffuse']+=1;return None
    def report(self):
        return {'original_bound_materials':sum(x is not None for x in self.cache.values()),'materials_considered':len(self.cache),'read_bytes':self.total,'max_read_bytes':_MATERIAL_BYTES,'distinct_decoded_previews':len(self.images),'retained_preview_bytes':self.preview_bytes,'preview_byte_cap':_PREVIEW_BYTES,'secondary_preview_bytes':self.layer_preview_bytes,'secondary_preview_byte_cap':128<<20,'resolution_policy':'progressively reduced maximum for later previews instead of discarding available source colors under memory pressure; each VTF records original and actual preview dimensions','embedded_pak_status':self.pak_status,'indexed_embedded_vmt':sum(k.endswith('.vmt') for k in self.pk),'indexed_embedded_vtf':sum(k.endswith('.vtf') for k in self.pk),'unresolved':dict(self.reasons),'local_external_roots_elected':len(self.sources),'network':False,'limits':'Static diffuse and, where explicitly bound, authored world transition layers. No fallback download, true cubemap mistaken for wall texture, absent-model reconstruction, VMT proxy execution, or export of original files.'}
