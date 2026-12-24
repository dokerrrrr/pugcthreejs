"""Optional native analogues, NOT recovered source models. Use an actual source
instance/transform, a type confirmed by the creator from their reference photo,
and separately declared approximate stock height. No guessed source dimensions,
private texture copying, extra device, or generated offsets for missing landmarks."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re,stat
import numpy as np
from shapely import points,STRtree,polygons
from .sector_audit_geometry import make_frame
from .sector_refine_sheets import collect
from .sector_refine_witness import _known_floors

def parse_types(dots,photos):
    if not dots:return {},[]
    if not photos:raise ValueError("When confirming a visual landmark type, also name at least one local corroborating reference photo. This is an author confirmation, not automatic image recognition.")
    wanted={}
    for v in dots:
        try:kind,ss=v.split(':');height=float(ss)
        except (ValueError,TypeError):raise ValueError("Use palm:650, pine:900 or broadleaf:700; the number is the chosen *native proxy height* in cm.")
        if kind not in ('palm','pine','broadleaf') or kind in wanted or not np.isfinite(height) or not 240<=height<=2200:raise ValueError("Use an unambiguous confirmed type and reasonable 240..2200 cm editor height.")
        wanted[kind]=height
    from PIL import Image
    images=[]
    for p in photos:
        p=Path(p)
        if not p.is_file() or not 0<p.stat().st_size<=32*1024**2:raise ValueError("A regular, bounded local reference photo is required.")
        with Image.open(p) as im:
            if im.format not in ('PNG','JPEG','WEBP') or im.width*im.height>16_777_216:raise ValueError("Use a single bounded reference image.")
            size=im.size;im.verify()
        images.append({'file':p.name,'sha256':sha256(p.read_bytes()).hexdigest(),'width':size[0],'height':size[1]})
    return wanted,images
def species(label):
    words=set(re.findall(r'[a-z]+',str(label).casefold().rsplit('/',1)[-1]))
    if words&{'stump','trunk','fallen','log','dead','branch','cut','frond','leaf'}:return None
    for kind,keys in [('palm',{'palm','palmtree','coconut','areca'}),('pine',{'pine','conifer','spruce','fir'}),('broadleaf',{'oak','maple','poplar','birch','olive','aspen'})]:
        if words&keys:return kind
    return None
def components(kind,height):
    if kind=='palm':
        # No palm tree model in this stock catalogue. A narrow upright measured
        # wood beam plus real existing fern crowns reads more plausibly than a
        # tinted pine. Both are charged physical props, with intentional overlap.
        return [('trunk',12068,[height*.054,height*.054,height*.76],height*.36),('fronds',16142,[height*.66,height*.64,height*.36],height*.82)]
    return [('tree',15038 if kind=='pine' else 15005,[height*.43 if kind=='pine' else height*.63,height*.44 if kind=='pine' else height*.62,height],height*.495)]
def proposals(ref,survey,wanted,photos,stock_occupied=()):
    if not wanted:return [],{'mode':'disabled'}
    roi=np.asarray(survey['roi_cm']).reshape(2,3);fr=make_frame(ref,roi,'game');tri,n,a,owners,_,mats=collect(ref,roi,context=350);floor=(n[:,2]>.62)&np.array([not any(w in m.casefold() for w in ('decal','leaves','foliage','glass','water','grate')) for m in mats])[owners]
    ts=tri[floor];ns=n[floor];tree=STRtree(polygons(ts[:,:,:2]));feet,_=_known_floors(survey['walkable'],tri,n,roi)
    if not len(feet):return [],{'mode':'no_known_ground'}
    outcomes=Counter();groups=[];seen=set()
    for s in (ref.get('level_evidence') or {}).get('static_props',[]):
        kind=species(s.get('model'))
        if kind not in wanted:continue
        if s.get('geometry_status') not in ('placement_only','bounds_only','header_bounds_only'):continue
        O=fr.source_to_game(s['origin']);p=np.asarray(s.get('angles'),float);scale=s.get('scale',1.)
        if not (np.all(O[:2]>=roi[0,:2]) and np.all(O[:2]<=roi[1,:2]) and roi[0,2]-30<=O[2]<=roi[1,2]+45):continue
        if p.shape!=(3,) or not np.isfinite(p).all() or abs((p[0]+180)%360-180)>12 or abs((p[2]+180)%360-180)>12 or not 0<scale<=4:outcomes['tilted_or_unusable_anchor']+=1;continue
        if any(np.linalg.norm(np.array(pt)[:2]-O[:2])<105. and abs(np.array(pt)[2]-O[2])<480 for pt in stock_occupied):outcomes['already_paid_native_vegetation_near_anchor']+=1;continue
        i=tree.query(points(*O[:2]),predicate='intersects')
        if not len(i):outcomes['no_original_support_at_source_pivot']+=1;continue
        z=ts[i,0,2]-np.einsum('ij,ij->i',O[:2]-ts[i,0,:2],ns[i,:2])/ns[i,2];ok=abs(z-O[2])<=90.
        if not ok.any():outcomes['no_near_height_original_support']+=1;continue
        floorz=float(z[ok][int(np.argmin(abs(z[ok]-O[2])))]);base=O.copy();base[2]=floorz
        height=wanted[kind]*scale
        # "small" in the authored source label is a qualitative authoring hint,
        # not measured original bounds. Record the corresponding proxy choice.
        small='small' in set(re.findall(r'[a-z]+',s['model'].casefold().rsplit('/',1)[-1]));height*=.66 if small else 1.
        yaw=np.deg2rad(p[1]);u=fr.source_to_game(np.asarray(s['origin'])+[np.cos(yaw),np.sin(yaw),0])-O;u[2]=0;u/=max(np.linalg.norm(u),1e-12);v=np.cross([0.,0.,1.],u);rs=[];clash=False
        for role,stock,sz,offset in components(kind,height):
            c=base+[0.,0.,offset];q=(feet[:,:2]-c[:2])@np.array([u[:2],v[:2]]).T
            # Never claim foliage collision is absent. Reject even the conservative
            # scaled box when it would enter a 60 x 180 cm original standing body.
            applicable=(abs(q[:,0])<=sz[0]/2+32)&(abs(q[:,1])<=sz[1]/2+32)&(feet[:,2]+182>c[2]-sz[2]/2)&(feet[:,2]+1<c[2]+sz[2]/2)
            if applicable.any():clash=True;break
            sig=sha256((str(ref['source'].get('sha256',''))+s['id']+role+str(height)).encode()).hexdigest()[:23]
            rs.append({'id':'analogue-'+sig,'kind':'box','role':'landmark','owner':'target','asset':stock,'material':kind,'c':c.tolist(),'u':u.tolist(),'v':v.tolist(),'n':[0.,0.,1.],'size':sz,'source':[s['id']],'source_model_label':s['model'],'source_anchor_game_cm':O.tolist(),'ground_support_height_cm':floorz,'chosen_proxy_height_cm':round(height,3),'force':False,'priority':0.,'evidence':'Real source prop label, pivot and scale; author-confirmed visual kind, approximate stock analogue. Neither original missing MDL vertices, dimensions nor collision are recovered.'})
        if clash:outcomes['would_intrude_original_standing_space']+=1;continue
        key=tuple(np.round(base/40).astype(int))
        if key in seen:continue
        seen.add(key);dist=np.linalg.norm(feet[:,:2]-base[:2],axis=1);near=dist[dist>75.];opp=float(np.quantile(near,.15)) if len(near) else 6000.;groups.append((height/max(opp,140.),str(s['id']),rs))
    groups.sort(key=lambda x:(-x[0],x[1]));return [r for _,_,r in groups],{'mode':'explicit_creator_candidate','confirmed_type_and_proxy_heights_cm':wanted,'creator_reference_images':photos,'eligible_supported_original_instances':len(groups),'rejected':dict(outcomes),'limits':'The source asset label, instance and scale are observed. Its missing mesh and exact size remain unknown. The creator confirms type from the supplied photo; native scale/stock and foliage appearance are artistic approximations.'}
