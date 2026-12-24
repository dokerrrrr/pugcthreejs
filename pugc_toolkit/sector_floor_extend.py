"""Enlarge an existing paid rectangular floor using verified neighbouring
ground or a closed solid; a projected real hole cannot be covered by padding.
No extra record is allocated. Floor gradients and distinct levels are preserved."""
from __future__ import annotations
from hashlib import sha256
import numpy as np
from shapely import Polygon,box,union_all,polygons as tri_polys
from .sector_continuity import appearance_only,_roi_polygon

def clip(poly,n,b):
    if len(poly)==0:return poly
    a=poly[-1];fa=b-a@n;out=[]
    for p in poly:
        fp=b-p@n
        if (fa>=0)!=(fp>=0):out.append(a+(p-a)*(fa/(fa-fp)))
        if fp>=0:out.append(p)
        a=p;fa=fp
    return np.array(out) if out else np.empty((0,poly.shape[1]))

def closed_section(planes,c,B,corners,depth=16.):
    p=np.asarray(corners,float)
    for face in planes:
        n=face[:3];k=n@B.T
        # Every point from -depth to +1 cm, not just a cross-section of the middle.
        rhs=face[3]-.08-c@n-max(k[2],-depth*k[2])
        p=clip(p,k[:2],rhs)
        if len(p)<3:return None
    out=Polygon(p);return out if out.is_valid and out.area>1. else None

def grow(start,safe,limits):
    start=np.asarray(start,float);r=start.copy();limit=np.asarray(limits,float)
    for _ in range(2):
        todo={0,1,2,3}
        while todo:
            options=[]
            for axis in sorted(todo):
                direction=(-1 if axis<2 else 1);room=max(0,direction*(limit[axis]-r[axis]))
                if room<1.:continue
                lo=0.;hi=room
                probe=r.copy();probe[axis]+=direction*hi
                if safe.covers(box(*probe)):lo=hi
                else:
                    for _ in range(10):
                        m=(lo+hi)/2.;probe[axis]=r[axis]+direction*m
                        if safe.covers(box(*probe)):lo=m
                        else:hi=m
                gain=lo*(r[3-axis%2]-r[1-axis%2]);options.append((gain,-axis,lo,axis,direction))
            if not options:break
            _,_,lo,axis,sgn=max(options);todo.remove(axis)
            if lo>=1.:r[axis]+=sgn*(np.floor(lo*20.)/20.)
    return r

def extend(rows,tri,N,owner,mats,roi,volumes=()):
    from .sector_finishes import family
    trlo=tri.min(1);trhi=tri.max(1);solid=[(np.asarray(p),np.min(v,0),np.max(v,0)) for _,_,p,v in volumes if len(v)]
    allowed=np.array([not appearance_only(m) and not any(w in m.lower() for w in ('glass','chainlink','grate','rail','fence','water','clip','tool/','decal','plant','leaf','branch')) for m in mats])[owner]
    fams=[family(m) for m in mats];out=list(rows);used=0;area=solarea=0.;records=[]
    for j,r0 in enumerate(rows):
        r=dict(r0);w,h=np.array(r['size'][:2],float);n=np.array(r['n'],float)
        # Preserve the fixed shared interface and all editor/landmark choices.
        if r['kind']!='panel' or r.get('owner')=='shared' or r.get('force') or r.get('role') not in ('floor','relief') or n[2]<.60 or w*h<30000 or min(w,h)<80:continue
        c=np.array(r['c']);B=np.array([r['u'],r['v'],n]);st=np.array([-w/2,-h/2,w/2,h/2]);pad=np.clip(np.array([w,h])*.65,28.,430.);lr=st+np.r_[-pad,pad]
        lim=box(*lr);corners=np.asarray(lim.exterior.coords[:-1]);world=c+corners@B[:2];zl=c-n*20.
        lo=world.min(0)-65.;hi=world.max(0)+65.;same=np.array([m==r['material'] or (fams[k]!='unknown' and fams[k]==family(r['material'])) for k,m in enumerate(mats)],bool)[owner]
        ii=np.flatnonzero(allowed&same&((N@n)>.80)&np.all(trhi>=lo,1)&np.all(trlo<=hi,1))
        if not len(ii):continue
        q=(tri[ii]-c)@B.T;depth= max(11.,min(45.,float(r.get('span_depth_cm',18.))+3.))
        vtop=(q[:,:,2].min(1)>=-9.5)&(q[:,:,2].max(1)<=depth)
        near=(q[:,:,2].max(1)>=-9.5)&(q[:,:,2].min(1)<=depth)
        shapes=list(tri_polys(q[vtop,:,:2])) if np.any(vtop) else []
        for poly in q[near&~vtop]:
            pp=clip(clip(poly,np.array([0.,0.,1.]),depth),np.array([0.,0.,-1.]),9.5)
            if len(pp)>2:
                g=Polygon(pp[:,:2])
                if g.is_valid and g.area>1.:shapes.append(g)
        if not shapes:continue
        top=union_all(shapes,grid_size=.025);original=box(*st);sc=[]
        for p,sl,sh in solid:
            if np.any(sh<lo) or np.any(sl>hi):continue
            a=closed_section(p,c,B,corners)
            if a is not None:sc.append(a)
        # The old face is not re-certified here; only the added strip is new.
        # .055 cm is Boolean numerical closure, not a real slit tolerance.
        domain=union_all([top,original,*sc],grid_size=.025).buffer(.055,join_style='mitre')
        crop=_roi_polygon(lr,c,B[0],B[1],roi)
        safe=domain.intersection(crop.union(original.buffer(.055,join_style='mitre')))
        bounds=grow(st,safe,lr);add=box(*bounds).difference(original)
        if add.is_empty or add.area<max(1100.,w*h*.027):continue
        # A filled known wall may permit spelling the long floor with one block,
        # but a purely hidden extension must not debit resources for no new face.
        actual=add.intersection(top).area;buried=max(0.,add.area-actual)
        if actual<max(750.,.015*w*h):continue
        x,y,X,Y=bounds;cc=c+((X+x)/2)*B[0]+((Y+y)/2)*B[1]
        # Recess a small measured amount to reduce coplanar overlap at seams.
        cc-=1.6*n;r.update(c=cc.tolist(),size=[X-x,Y-y,r['size'][2]],floor_extension_cm2=round(add.area,2),under_confirmed_solid_cm2=round(buried,2),pre_extension_id=r['id'])
        sig=np.round(np.r_[cc,B.ravel(),r['size']],5).tobytes()+r['material'].encode()
        r['id']='floor-'+sha256(sig).hexdigest()[:24];r['evidence']=r.get('evidence','')+'; slot-preserving continuation only into measured grade or complete closed solid section'
        out[j]=r;used+=1;area+=actual;solarea+=buried
        if len(records)<12:records.append({'id':r['id'],'represented_source_m2':round(actual/10000,3),'buried_m2':round(buried/10000,3)})
    return out,{'updated_paid_floor_placements':used,'added_measured_floor_m2_summed_not_union':round(area/10000,2),'added_hidden_solid_m2_summed_not_union':round(solarea/10000,2),'added_native_records':0,'examples':records,'limits':'Measured local grade/closed-solid evidence for the proposed face, not a native collision or a guarantee that the fitted stock material is correct. Real holes and different levels cannot be bridged.'}
