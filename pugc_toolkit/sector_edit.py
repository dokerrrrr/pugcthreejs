"""Budget-neutral assistance for a creator's measured review, not automatic proof."""
import re
import numpy as np

ROLES={"floor","wall","cover","solid","landmark","underfloor","scenery","backdrop"}


def _revised(edit, previous, roi):
    if not isinstance(edit,dict) or not str(edit.get("evidence","")).strip():
        raise ValueError("Measured edits require an evidence note, e.g. reference part/section + camera.")
    r=dict(previous)
    def a(key,value,shape):
        v=np.asarray(value,float)
        if v.shape!=shape or not np.isfinite(v).all(): raise ValueError("Missing or invalid "+key)
        return v
    kind=edit.get("kind",r.get("kind","box"));role=edit.get("role",r.get("role","landmark"))
    if kind not in ("panel","box") or role not in ROLES:raise ValueError("Unknown stock edit kind/role.")
    c=a("center_cm",edit.get("center_cm",r.get("c")),(3,))
    s=a("size_cm",edit.get("size_cm",r.get("size")),(3,))
    if np.min(s[:2])<=0 or s[2]<0 or (kind=="box" and s[2]<=0) or max(s)>100000:raise ValueError("size_cm must contain dimensions, not min/max coordinate tuples.")
    R=a("axes",edit.get("axes",[r.get(k,np.eye(3)[i]) for i,k in enumerate(("u","v","n"))]),(3,3))
    if not np.allclose(R@R.T,np.eye(3),atol=.012) or np.linalg.det(R)<.99:raise ValueError("Edit axes must form a proper orthonormal basis.")
    half=s@abs(R)/2
    if np.any(c+half<roi[:3]) or np.any(c-half>roi[3:]):raise ValueError("Edit is outside this sector; change the original full-map plan.")
    src=edit.get("source",r.get("source",[]))
    if not isinstance(src,list) or not src or len(src)>96 or not all(isinstance(x,str) and 0<len(x)<=200 for x in src):
        raise ValueError("Name the reference measurements/parts in source before adding a placement.")
    return {**r,"c":c.tolist(),"size":s.tolist(),"kind":kind,"role":role,
        "u":R[0].tolist(),"v":R[1].tolist(),"n":R[2].tolist(),"evidence":str(edit["evidence"])[:400],
        "source":src,"material":str(edit.get("material",r.get("material","unknown"))),
        "asset":edit.get("objectId",r.get("asset"))}


def reviewed(plan, overrides):
    """Return candidate edits and traceability. Never borrow from the global reserve."""
    edit=overrides.get("items",{})
    if not isinstance(edit,dict):raise ValueError("Override items must be an object.")
    extras=overrides.get("add",[])
    if not isinstance(extras,list) or len(extras)>3000: raise ValueError("Override add must be a bounded list.")
    roi=np.asarray(plan["roi_cm"],float)
    if roi.shape!=(6,) or not np.isfinite(roi).all() or np.any(roi[:3]>=roi[3:]):raise ValueError("Invalid plan ROI")
    original=plan["items"];allids=set();out=[];notes=[]
    for r in original:
        key=r["id"]
        if key in allids:raise ValueError("Duplicate plan item.")
        allids.add(key);e=edit.get(key,{})
        if not isinstance(e,dict):raise ValueError("Item edit must be an object")
        if r.get("owner")=="shared" and any(k in e for k in ("omit","replace","objectId")):
            raise ValueError("Shared sector seams cannot be changed by local overrides. Amend the whole-map programme first.")
        if e.get("omit"):
            if not e.get("reason") or "replace" in e:raise ValueError("Omitting an item needs a reason and cannot also replace that item.")
            notes.append({"item":key,"omitted":e["reason"],"role":r["role"],"was_forced":bool(r.get("force"))});continue
        if "replace" in e:
            r=_revised(e["replace"],r,roi);notes.append({"item":key,"measured_replacement":r["evidence"],"source":r["source"]})
        out.append(r)
    unknown=set(edit)-allids
    if unknown:raise ValueError("Unknown override IDs: "+", ".join(sorted(unknown)[:5]))
    for add in extras:
        key=add.get("id") if isinstance(add,dict) else None
        if not isinstance(key,str) or not re.fullmatch(r"m-[A-Za-z0-9_-]{1,60}",key) or key in allids:
            raise ValueError("Additional measurement IDs must be unique m-... names.")
        allids.add(key);r=_revised(add,{"id":key},roi);out.append(r)
        notes.append({"item":key,"measured_addition":r["evidence"],"source":r["source"]})
    if len(out)>plan["sector_cap"]:raise ValueError("Measured edits exceed the committed sector cap; omit or consolidate lower-priority placements, not the global reserve.")
    return out, notes
