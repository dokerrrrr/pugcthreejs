"""User's original photographic observations + tool's registered perspective source renders. Private output only."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path,PurePosixPath
import json,math,re,zipfile,zlib
import numpy as np
from PIL import Image,ImageDraw,ImageFont
from .ugc_storage import atomic_write

def save(p,data):atomic_write(Path(p),json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf8'))
def read(p):return json.loads(Path(p).read_bytes())
def fresh(path):
    p=Path(path)
    if p.exists() or p.is_symlink():raise ValueError('Choose a new output directory; never overwrite a source or previous native revision.')
    p.mkdir(parents=True);return p

def ingest(dest,bundle,extra,ref,navhash,roi):
    from .sector_audit_geometry import make_frame
    photos=[];cams=[];frame=make_frame(ref,np.asarray(roi).reshape(2,3),'game')
    def photo(raw,title,credit,kind,supplied,src=None):
        if len(raw)>24<<20:raise ValueError('Original photograph exceeds 24 MiB.')
        with Image.open(BytesIO(raw)) as im:
            if im.width*im.height>20_000_000 or getattr(im,'n_frames',1)!=1:raise ValueError('Use a bounded still original photo.')
            im=im.convert('RGB');im.thumbnail((1440,1000));name='photo-%02d.jpg'%(len(photos)+1);im.save(dest/name,quality=91)
        photos.append(dict(file=name,title=title,credit=credit,kind=kind,input_name=supplied,input_sha256=sha256(raw).hexdigest(),source_page=src,pose='unregistered; never compare pixelwise to a different camera'))
    if bundle:
        with zipfile.ZipFile(bundle) as z:
            def bounded(n,cap):
                if not isinstance(n,str) or '\\' in n or n.startswith('/') or '..' in PurePosixPath(n).parts:raise ValueError('Unsafe original-bundle member.')
                q=z.getinfo(n)
                if q.file_size>cap or q.flag_bits&1:raise ValueError('Original-bundle member exceeds supported limits.')
                return z.read(q)
            inds=[x.filename for x in z.infolist() if PurePosixPath(x.filename).name.upper()=='INDEX.JSON']
            if len(inds)!=1:raise ValueError('A reference ZIP needs exactly one INDEX.json.')
            root=PurePosixPath(inds[0]).parent;idx=json.loads(bounded(inds[0],2<<20))
            if idx.get('input_bsp_sha256',idx.get('input_source_sha256'))!=ref['source']['sha256']:raise ValueError('Original view bundle is pinned to different source bytes.')
            if idx.get('input_nav_sha256') and navhash and idx['input_nav_sha256']!=navhash:raise ValueError('Original view bundle NAV identity disagrees.')
            if len(idx.get('original_screenshots',[]))>32 or len(idx.get('measured_views',[]))>32:raise ValueError('Use at most 32 poses and 32 original stills.')
            for q in idx.get('original_screenshots',[]):
                raw=bounded(str(root/q['file']),24<<20)
                if sha256(raw).hexdigest()!=q.get('sha256'):raise ValueError('Source photograph hash mismatch.')
                photo(raw,q.get('subject',q['file']),q.get('credit','supplied'),q.get('kind','photographic observation'),q['file'],q.get('source_page'))
            for j,q in enumerate(idx.get('measured_views',[])):
                if q.get('eye_source_hu') is not None and q.get('target_source_hu') is not None:eye,target=frame.source_to_game([q['eye_source_hu'],q['target_source_hu']]).tolist()
                elif idx.get('input_alignment')==ref.get('alignment'):eye,target=q['eye_game_cm'],q['target_game_cm']
                else:raise ValueError('Camera poses require original coordinates or the matching alignment.')
                cams.append(dict(id='view-%02d'%(j+1),title=q.get('title','Original camera'),eye_cm=eye,target_cm=target,hfov_deg=q['hfov_deg'],origin='source bundle measurement; not an original photograph pose',view_kind=q.get('view_kind','author-supplied')))
    for path in extra or []:
        p=Path(path)
        if not p.is_file() or p.stat().st_size>24<<20:raise ValueError('Use bounded local original photographs.')
        photo(p.read_bytes(),p.stem,'user-supplied','unregistered original photo',p.name)
    return photos,cams

def automatic_cameras(core,roi,navpoints):
    """Generate diverse source-only starting views, not an exhaustive coverage guarantee."""
    b=np.asarray(roi).reshape(2,3);mid=b.mean(0);span=np.maximum(b[1]-b[0],50);poses=[];seen=set()
    def add(eye,look,title,kind):
        eye=np.round(eye,3);look=np.round(look,3)
        key=tuple(np.r_[eye,look])
        if np.linalg.norm(eye-look)>1 and key not in seen:
            seen.add(key);poses.append(dict(id='view-%02d'%(len(poses)+1),eye_cm=eye.tolist(),target_cm=look.tolist(),title=title,hfov_deg=79.,view_kind=kind,origin='source-only derived camera; not a registered photo'))
    q=np.asarray(navpoints).reshape(-1,3);q=q[np.all((q>=b[0]-1)&(q<=b[1]+1),axis=1)]
    take=[]
    if len(q):
        take=[np.linalg.norm(q[:,:2]-mid[:2],axis=1).argmin()]
        for _ in range(min(7,len(q)-1)):
            d=np.linalg.norm(q[:,None,:]-q[take][None,:,:],axis=2).min(1);d[take]=-1
            take.append(int(d.argmax()))
    def ground(i,angle,kind,number):
        eye=q[i]+[0,0,164];v=mid-eye;v[2]=0
        # Interior-facing view plus distinct reverse/side perspectives.
        if np.linalg.norm(v)<20:v=np.array([1.,0.,0.])
        v/=np.linalg.norm(v);theta=np.radians(angle);v=np.array([v[0]*np.cos(theta)-v[1]*np.sin(theta),v[0]*np.sin(theta)+v[1]*np.cos(theta),0.])
        dist=275 if kind=='detail' else 550
        add(eye,eye+v*dist+[0,0,-85 if kind=='detail' else -25],kind.capitalize()+' '+str(number),kind)
    if take:ground(take[0],0,'player',1)
    # Do not put every overview after a long list that is usually truncated.
    for n,(x,y) in enumerate(((-1,-1),(1,1),(-1,1),(1,-1))):
        eye=mid+np.array([x*span[0]*.73,y*span[1]*.73,max(span[:2])*.55]);add(eye,mid,'Original scene overview '+str(n+1),'overview')
        if n+1<len(take):
            ground(take[n+1],0,'player',n+2);ground(take[n+1],95,'transition',n+1)
        if n<len(take):ground(take[n],-60,'detail',n+1)
    if take:
        ground(take[0],180,'transition',0)
        for n,i in enumerate(take[5:],6):
            ground(i,0,'player',n);ground(i,105,'transition',n);ground(i,-65,'detail',n)
    else:
        # No gameplay height is known. These are exterior/close geometry views,
        # not asserted player or playable transition cameras. Pass --player-camera for an actual elected eye level.
        for n,(x,y) in enumerate(((-1,0),(0,-1),(1,0),(0,1))):
            eye=mid+np.array([x*span[0]*.85,y*span[1]*.85,span[2]*.10])
            add(eye,mid,'Low oblique '+str(n+1),'detail')
            for side in (-1,1):
                target=mid+np.array([-y*span[0]*.24*side,x*span[1]*.24*side,0.])
                add(eye,target,'Detail '+str(n+1)+' / '+str(side),'detail')
    return poses

def camera(cam,size):
    from .camera_motion import camera_record
    w,h=size;f=float(cam['hfov_deg'])
    x=np.asarray([cam['eye_cm'],cam['target_cm']],float)
    if x.shape!=(2,3) or not np.isfinite(x).all() or np.linalg.norm(x[0]-x[1])<.1 or not 20<=f<=140:raise ValueError('Bad reference camera.')
    v=math.degrees(2*math.atan(math.tan(math.radians(f*.5))*h/w))
    return camera_record(dict(eye_cm=x[0].tolist(),target_cm=x[1].tolist(),fov_deg=v,clip_cm=[3,75000]),size)[0]

def projected_unknown(q,size,items):
    if not items:return []
    pose=camera(q,size);world=np.array(pose['matrix']);p=np.array([x['origin_game_cm'] for x in items])[:,[0,2,1]]/100.;v=(p-world[:3,3])@world[:3,:3];l,r,b,t,n,f=pose['planes'];d=-v[:,2];ok=(d>n)&(d<f)
    with np.errstate(divide='ignore',invalid='ignore'):
        x=(v[:,0]*n/d-l)/(r-l);y=1-(v[:,1]*n/d-b)/(t-b)
    return [{'id':items[j]['id'],'model':items[j]['model'],'u':round(float(x[j]),5),'v':round(float(y[j]),5),'depth_cm':round(float(d[j]*100),1)} for j in np.flatnonzero(ok&(x>=0)&(x<1)&(y>=0)&(y<1))]

def capture(scene,dest,cams,size,chromium,source=True,*,native_pick=False):
    from .rendering import renderer
    from .preview_tools import render_profile
    result=[];stem='source' if source else 'native';w,h=size
    scene.manifest.update(project_sha256=scene.manifest.get('project_sha256') or (None if scene.manifest.get('pugc_sha256') else '0'*64))
    with renderer(scene,chromium=chromium,profile=render_profile('material-check',{'background_color':'#9fb0bd'})) as (engine,(url,)):
        version=engine.page.context.browser.version
        for j,q in enumerate(cams):
            name='%02d-%s.png'%(j+1,stem);pose=camera(q,size);png,stats,pix=engine.capture(url,dest/name,resolution=size,camera=pose,preset='iso',ids=None,island=False,pick=(source or native_pick))
            atomic_write(dest/name,png);rec={**q,'file':name,'sha256':sha256(png).hexdigest(),'camera_sha256':sha256(json.dumps(pose,sort_keys=True).encode()).hexdigest()}
            if source or native_pick:
                d=zlib.decompressobj();raw=d.decompress(pix,w*h*3+1)
                if len(raw)!=w*h*3 or not d.eof or d.unused_data:raise ValueError('Bad original-pick buffer.')
                ids=np.frombuffer(raw,np.uint8).reshape(h,w,3);name2=('%02d-original-IDs.png' if source else '%02d-native-IDs.png')%(j+1);Image.fromarray(ids).save(dest/name2);rec['id_file']=name2
            result.append(rec)
    return result,version

def contact(dest,views,photos,name='CONTACT.jpg'):
    c=3;w,h=318,198;items=[(q['file'],'ORIGINAL PHOTO / '+q['title']) for q in photos]+[(q['file'],'SOURCE RENDER / '+q['title']) for q in views]
    sheet=Image.new('RGB',(c*w,math.ceil(len(items)/c)*(h+32)),(26,32,38));ds=ImageDraw.Draw(sheet)
    try: font=ImageFont.truetype('DejaVuSans.ttf',12)
    except OSError: font=ImageFont.load_default()
    for i,(f,label) in enumerate(items):
        with Image.open(dest/f) as im:
            im.thumbnail((w-4,h));x=i%c*w;y=i//c*(h+32);sheet.paste(im,(x+(w-im.width)//2,y+(h-im.height)//2));ds.text((x+4,y+h+3),label[:53],font=font,fill='white')
    sheet.save(dest/name,quality=88)
