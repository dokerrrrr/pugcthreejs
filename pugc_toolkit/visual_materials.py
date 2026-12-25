"""Source-first appearance provenance. Never call a stock proxy original game albedo."""
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import json, re, zipfile
import numpy as np
from PIL import Image

FAMILIES = {
 'asphalt':('asphalt','tarmac','road','tarroad'), 'brick':('brick','masonry'), 'stone':('stone','rock','cobbl','pav','flagstone','limestone','granite'),
 'plaster':('plaster','stucco','adobe'), 'concrete':('concrete','cement'), 'wood':('wood','plank','timber','plywood','lumber','board'),
 'metal':('metal','steel','iron','corrugat','alumin'), 'tile':('tile','ceramic'), 'earth':('soil','mud','dirt','clay','sand','gravel','ground'),
 'fabric':('fabric','cloth','burlap','sack','carpet','rug','canvas'), 'leaf':('palm','leaf','foliage','leaves','plant','shrub','bush','tree','vine'),
 'glass':('glass','windowpane'), 'paint':('painted','paint'), 'roof':('roof','shingle'), 'rubber':('rubber','tire','tyre')}
COLORS={'white':(196,193,181),'blue':(60,86,109),'red':(132,66,50),'tan':(162,133,97),'sand':(158,139,109),'brown':(111,85,66),'green':(82,103,70),'black':(56,56,56),'gray':(129,127,120),'grey':(129,127,120),'yellow':(177,151,79)}
def family(s):
    low=s.casefold();return next((k for k,words in FAMILIES.items() if any(x in low for x in words)),None)
def _thumb(raw,size=512):
    with Image.open(BytesIO(raw)) as im:
        if im.width*im.height>32_000_000 or getattr(im,'n_frames',1)!=1:raise ValueError('Image outside static material limits.')
        im=im.convert('RGBA');im.thumbnail((size,size),Image.Resampling.LANCZOS);return np.array(im)
def _geom_patch():
    i,j=np.indices((32,32));a=np.zeros((32,32,4),np.uint8);a[:]=[146,141,130,255];a[((i+j)%16)<2]=[119,111,107,255];return a
class Materials:
    def __init__(self,archive,overrides=None):
        self.rec={};self.blobs={};self.decoded={};self.cats=defaultdict(list);self.overrides=overrides or {};self.z=zipfile.ZipFile(archive) if archive else None
        for zi in (() if self.z is None else self.z.infolist()):
            nm=PurePosixPath(zi.filename).name.casefold();fam=family(nm)
            if not fam or zi.file_size>16<<20 or not re.search(r'(_[ad]|_dif|_diffuse|_basecolor|_albedo)\.(webp|png|jpe?g)$',nm):continue
            if any(x in zi.filename.casefold() for x in ('/character/','/weapon','/vehicle','/avatar','/ui/','trim','decal','atlas','debris','decal','prop_','furniture','doorframe')):continue
            self.cats[fam].append(zi.filename)
        self.cache={}
    def close(self):
        if self.z:self.z.close()
    def image(self,a):
        f=BytesIO();Image.fromarray(np.asarray(a,np.uint8)).save(f,format='PNG');s=f.getvalue();k=sha256(s).hexdigest();url='/blobs/'+k+'.png';self.blobs[url]=s;return url
    def register(self,key,info,a,**kw):
        if key in self.rec:return key
        url=self.image(a); self.rec[key]={**info,'image_sha256':url[7:-4],'binding':dict(material=key,url=url,reference_surface=True,wrap_s='repeat',wrap_t='repeat',reference_filter='linear',color_factor_linear=[1.,1.,1.,1.],alpha_test=0.,**{})};self.rec[key]['binding'].update(kw);return key
    def source(self,mat,uv,color_unsupported=False):
        key='source:'+mat.id+(':missing' if not uv and mat.texture else '')+(':color' if color_unsupported else '')
        if key in self.rec:return key
        known=mat.status in ('textured','factor_only') and (mat.texture is None or uv) and mat.alpha_mode!='BLEND' and not color_unsupported
        if not known:return self.resolve(mat.name,None,'authored' if uv else 'planar',reason=mat.reason or mat.status)
        tex=mat.texture;a=tex.rgba if tex is not None else np.array([[[255,255,255,255]]],np.uint8)
        return self.register(key,{'label':mat.name,'appearance':'source_embedded_or_declared_diffuse' if tex else 'source_declared_color','source_sha256':tex.sha256 if tex else None,'uv':'authored' if uv else 'none','alpha':mat.alpha_mode,'confidence':'source_data; not source lighting or full shader'},a,wrap_s=tex.wrap_s if tex else 'repeat',wrap_t=tex.wrap_t if tex else 'repeat',reference_filter=tex.filter if tex else 'linear',color_factor_linear=list(mat.base_color_factor_linear or [1,1,1,1]),alpha_test=float(mat.alpha_cutoff or .5) if mat.alpha_mode=='MASK' else 0.)
    def decode(self,name):
        if name not in self.decoded:
            raw=self.z.read(name);a=_thumb(raw);self.decoded[name]=(a,sha256(raw).hexdigest(),np.median(a[::9,::9,:3].reshape(-1,3),axis=0))
        return self.decoded[name]
    def resolve(self,label,reflectivity,uv,reason=None,*,displacement_paint=False):
        fam=family(label);key='local:'+label+':'+uv+(':disp-paint' if displacement_paint else '')
        if key in self.rec:return key
        over=self.overrides.get(label)
        lib=getattr(self,'original_library',None);src=lib.resolve(label) if lib else None
        if src is not None:
            arr,info,cut=src
            props={}
            if displacement_paint and info.get('source_shader')=='worldvertextransition' and (layers:=lib.blend(label)):
                auxiliary,extra=layers;info={**info,**extra,'appearance':'original_local_vmt_painted_diffuse'}
                props={k:self.image(v) for k,v in auxiliary.items()}
                props.update(source_blend_mode=info['source_blend_mode'],source_uv_affine=info['source_uv_affine'])
            return self.register(key,{**info,'uv':uv,'author_observation_separate':bool(over)},arr,alpha_test=cut,**props)
        if over:
            # Only explicitly supplied local source or measurement files; never discover external game assets.
            path=Path(over['file']);raw=path.read_bytes() if path.stat().st_size<=32<<20 else b''
            if not raw:raise ValueError('Explicit diffuse image exceeds limit.')
            verified=over.get('sha256')==sha256(raw).hexdigest()
            mode=over.get('kind','author_diffuse_proxy')
            if mode not in ('source_diffuse','author_diffuse_proxy','photo_swatch_proxy') or mode in ('source_diffuse','photo_swatch_proxy') and not verified:raise ValueError('A claimed source diffuse needs an explicit matching SHA-256 and source_diffuse kind.')
            return self.register(key,dict(label=label,appearance=mode,uv=uv,original_filename=path.name,source_sha256=sha256(raw).hexdigest(),photo_evidence={k:over[k] for k in ('original_photo_sha256','original_filename','photo_crop','elected_feature','observation_note') if k in over},alpha='author-declared mask' if over.get('alpha_cutoff') else 'unverified',confidence='author evidence, not engine verification'),_thumb(raw),alpha_test=float(over.get('alpha_cutoff',0)))
        names=self.cats.get(fam,[]);chosen=None
        if names and fam not in ('leaf','glass'): # an arbitrary tiled atlas is not an original transparent silhouette
            # Semantic family first. A reflectivity or color token can only break ties inside the same family.
            target=next((rgb for k,rgb in COLORS.items() if k in label.casefold()),None)
            if target is None and reflectivity is not None:
                x=np.asarray(reflectivity,float);target=np.clip((np.maximum(0,x)**(1/2.2))*255,30,218)
            def order(n):
                b=PurePosixPath(n).stem.casefold();tokens=lambda t:set(re.findall(r'[a-z]{3,}',t.casefold()))
                return (-len(tokens(label)&tokens(b)),any(x in b for x in ('wall01','garage','foundation','paint','damaged')) and not any(x in label.lower() for x in ('damaged','paint','garage','foundation')),len(b),n)
            shortlist=sorted(names,key=order)[:10]; chosen=shortlist[0] if target is None else min(shortlist,key=lambda n:float(np.linalg.norm((self.decode(n)[2]-target)*[.8,1,.7]))+shortlist.index(n)*1.8)
        if chosen:
            a,d,median=self.decode(chosen);factor=np.ones(3);method='stock texture unaltered'
            if reflectivity is not None:
                target=np.asarray(reflectivity,float);med=np.maximum(median/255.,.025)**2.2
                if target.shape==(3,) and np.isfinite(target).all() and np.all((target>=0)&(target<=1)):
                    # Original linear reflectivity is indirect evidence, not albedo: soften stock chroma divergence
                    # inside the already-elected material family. Never pretend this produces the original pixels.
                    factor=np.clip((np.maximum(.008,target)/np.maximum(.009,med))**.62,.37,2.25);method='bounded tint from original compiled reflectivity, weak evidence'
            return self.register(key,dict(label=label,appearance='stock_diffuse_proxy',stock_texture=chosen,stock_source_sha256=d,uv=uv,semantic_family=fam,alpha='not reconstructed',proxy_tint=method,proxy_multiplier_linear=factor.round(4).tolist(),confidence='similar material family only; NOT the original diffuse or shader'),a,color_factor_linear=[*factor.tolist(),1.])
        return self.register(key,dict(label=label,appearance='unknown_appearance',uv=uv,reason=reason or 'No eligible diffuse or reliable stock texture family.',confidence='neutral hatch; NOT an original material'),_geom_patch())
