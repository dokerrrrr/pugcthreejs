"""Read only explicitly selected local Source materials, or a map's own bounded pak.
No Steam session, external search, download, original-asset export, VMT proxies or game execution.
"""
from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path,PurePosixPath
import re,stat,struct,zlib
import numpy as np

def canon(name):
    if not isinstance(name,str):return None
    q=name.replace('\\','/').strip().casefold()
    if q.startswith('materials/'):q=q[len('materials/'):]
    if not q or len(q)>300 or any(v in ('','.','..') for v in q.split('/')) or not re.fullmatch(r'[a-z0-9 _./+\-]+',q):return None
    return q

class SourceLibrary:
    def __init__(self,bsp_path,paths):
        from .refvbsp import _Bsp,_pak_index
        self.f=None;self.pak=None;self.pk={};self.sources=[];self.cache={};self.reasons=Counter();self.total=0;self.inspected=set()
        try:
            from srctools.vtf import VTF
            from srctools.vpk import VPK
        except ImportError:
            if paths:raise ValueError('Local Valve VPK/VTF support needs the optional [source-materials] extra with srctools. Use --diffuse for explicit local images instead.')
            self.reasons['vtf_decoder_not_installed']=1;return
        if len(paths)>4:raise ValueError('Select at most four local VPK directory files or materials roots.')
        if bsp_path is not None:
            self.f=Path(bsp_path).open('rb');bb=_Bsp(self.f,Path(bsp_path).stat().st_size);self.pak,self.pk,status=_pak_index(bb)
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
    def read(self,name,cap):
        q=canon(name)
        if not q:return None
        key='materials/'+q
        if self.total>192<<20:raise ValueError('Original material reading exceeds this book’s 192 MiB cap; narrow the selected source scope or supply measured image bindings.')
        if self.pak and (entry:=self.pk.get(key)):
            if entry.file_size>cap or entry.flag_bits&1:return None
            data=self.pak.read(entry);self.total+=len(data);return data,'embedded_source_bsp_pak'
        for kind,src,name in self.sources:
            if kind=='loose':
                p=(src/q).resolve()
                if not p.is_relative_to(src) or not p.is_file() or p.stat().st_size>cap:continue
                data=p.read_bytes();self.total+=len(data);return data,'user_selected_local_materials'
            z,path=src
            try:e=z[key]
            except KeyError:continue
            if len(e.start_data)+e.arch_len>cap:continue
            if e.arch_len and e.arch_index is not None:
                from srctools.vpk import get_arch_filename
                part=(path.parent/get_arch_filename(z.file_prefix,e.arch_index)).resolve()
                if not part.is_relative_to(path.parent) or not part.is_file() or e.offset+e.arch_len>part.stat().st_size:continue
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
        try:root=next(iter(Keyvalues.parse(data.decode('utf-8-sig','replace'),single_line=True)))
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
    def resolve(self,label):
        if label in self.cache:return self.cache[label]
        self.cache[label]=None
        if not self.sources and not self.pk:return None
        try:
            from srctools.vtf import VTF,VTFFlags
            mat=self.material(label)
            if mat:shader,opt,vhash=mat;tex=canon(opt.get('$basetexture',''))
            else:shader,opt,vhash='unconfirmed_direct_asset',{},[];tex=canon(label)
            if not tex:self.reasons['missing_base_texture_reference']+=1;return None
            found=self.read(tex.removesuffix('.vtf')+'.vtf',24<<20)
            if not found:self.reasons['referenced_diffuse_not_available']+=1;return None
            data,origin=found
            if len(data)<64 or data[:4]!=b'VTF\0':self.reasons['invalid_vtf_header']+=1;return None
            w,h=struct.unpack_from('<HH',data,16)
            if not 1<=w<=4096 or not 1<=h<=4096 or w*h>12_000_000:self.reasons['oversized_source_material']+=1;return None
            f=BytesIO(data);header=VTF.read(f,header_only=True)
            if header.flags&VTFFlags.ENVMAP or header.frame_count!=1 or header.depth!=1:self.reasons['cube_animated_or_volume_not_diffuse']+=1;return None
            f.seek(0);v=VTF.read(f)
            if opt.get('$translucent','0').strip() not in ('','0'):self.reasons['translucent_source_not_ordered']+=1;return None
            im=v.get(mipmap=0).to_PIL().convert('RGBA');im.thumbnail((1024,1024))
            cut=float(opt.get('$alphatestreference','.5')) if opt.get('$alphatest','0').strip() not in ('','0') else 0.
            if not 0<=cut<=1:cut=0.
            # Opaque materials frequently store non-opacity information in the VTF alpha channel.
            arr=np.array(im);arr[:,:,3]=arr[:,:,3] if cut else 255
            info={'label':label,'appearance':'original_local_vmt_base_diffuse' if mat else 'original_local_same_label_vtf_unconfirmed_shader','provenance':origin,'source_texture_label':tex,'source_shader':shader,'source_vmt_sha256':vhash,'source_vtf_sha256':sha256(data).hexdigest(),'source_dimensions':[w,h],'alpha_cutoff':cut,'additional_blend_layer_not_reconstructed':bool(opt.get('$basetexture2')),'confidence':'real local base-texture bytes; not complete Source shader, second blend layer, light exposure or client verification'}
            self.cache[label]=(arr,info,cut);return self.cache[label]
        except (ValueError,KeyError,IndexError,TypeError,struct.error,OSError,EOFError,NotImplementedError) as exc:
            self.reasons['unsupported_or_missing_static_diffuse']+=1;return None
    def report(self):
        return {'original_bound_materials':sum(x is not None for x in self.cache.values()),'materials_considered':len(self.cache),'read_bytes':self.total,'unresolved':dict(self.reasons),'local_external_roots_elected':len(self.sources),'network':False,'limits':'static first diffuse only. No fallback download, true cubemap mistaken for wall texture, absent-model reconstruction, VMT proxy execution, or export of original files.'}
