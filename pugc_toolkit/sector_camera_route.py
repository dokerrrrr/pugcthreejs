"""Generate one editable, reference-only sector-audit spec with reproducible
perspective views. The output can be pinned before composing any native map.
"""
import numpy as np

def make(ref,survey,positions=4,directions=2,seed=0):
    from .sector_refine_sheets import collect
    from .sector_refine_witness import _known_floors
    from .sector_continuity import appearance_only
    if type(positions)is not int or type(directions)is not int or not (1<=positions<=8 and 1<=directions<=8 and positions*directions<=8):
        raise ValueError("Use 1..8 cameras per audit; positions times directions may not exceed 8.")
    if type(seed)is not int or not 0<=seed<2**31:raise ValueError("Use an integer view seed in [0,2^31).")
    if 'walkable' not in survey or 'roi_cm' not in survey:raise ValueError("A measured sector survey with navigable surfaces is required.")
    pin=survey.get('reference',{})
    if pin:
        actual=ref.get('source',{}).get('sha256')
        same_geometry=pin.get('geometry_sha256')==ref.get('geometry_sha256') and bool(ref.get('geometry_sha256'))
        if not same_geometry and not (actual and pin.get('source',{}).get('sha256')==actual and pin.get('alignment')==ref.get('alignment')):
            raise ValueError("Survey and camera source must use the same original geometry or original file and alignment.")
    roi=np.asarray(survey['roi_cm'],float).reshape(2,3);tri,n,a,o,_,m=collect(ref,roi)
    known=np.array([not appearance_only(k) and not any(s in k.lower() for s in ('grate','glass','chainlink','fence','rail')) for k in m])[o]
    ground,_=_known_floors(survey['walkable'],tri[known],n[known],roi)
    if len(ground)<positions:raise ValueError("Not enough measured source-supported positions for this many player cameras.")
    # Explore distinct elevations as well as distant XY positions. Reordering of
    # incoming model parts cannot pick a new view through a mere list order.
    q=np.round(ground,4);q=q[np.lexsort((q[:,2],q[:,1],q[:,0]))]
    rng=np.random.default_rng(seed);eligible=np.unique(np.floor(q/[95.,95.,45.]),axis=0,return_index=True)[1]
    q=q[eligible];rng.shuffle(q)
    if len(q)<positions:raise ValueError("Not enough spatially distinct measured source points for the requested player-camera positions.")
    chosen=[0];d=np.full(len(q),np.inf)
    for i in range(1,positions):
        delta=(q-q[chosen[-1]])*np.array([1.,1.,2.1]);d=np.minimum(d,(delta*delta).sum(1));chosen.append(int(np.argmax(d)))
    cameras=[]
    for i,k in enumerate(chosen):
        eye=q[k]+[0,0,float(survey.get('eye_height_cm',150.))];yaw=float(rng.uniform(0,2*np.pi))
        for j in range(directions):
            ang=yaw+j*2*np.pi/directions;pitch=np.deg2rad(-6. if j%2==0 else 5.)
            fw=np.array([np.cos(ang)*np.cos(pitch),np.sin(ang)*np.cos(pitch),np.sin(pitch)])
            cameras.append({'id':f'eye-{i+1}-angle-{j+1}','eye_cm':eye.round(4).tolist(),'target_cm':(eye+fw*400.).round(4).tolist(),'hfov_deg':78.,'width':144,'height':90})
    return {'region':roi.ravel().tolist(),'space':'game','step_cm':65.,'tolerance_cm':45.,'cameras':cameras}
