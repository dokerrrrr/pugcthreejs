"""Keep a local sector literal while adding its already-funded exterior context.
No allocations or transforms from another author, programme, or crop are spliced.
"""
from hashlib import sha256
from pathlib import Path
from .sector_recipe import recipe

def assemble(world,local,base,meshes):
    alloc=world.get("map_allocation",{});ext=world.get("outside_context");inside=world.get("items");cap=world.get("sector_cap",-1)
    if world.get("schema")!="pugc.sector-plan/1" or not isinstance(ext,list) or not isinstance(inside,list) or world.get("refinement"):
        raise ValueError("Use the original unmodified sector-plan --retain-context programme.")
    if len(ext)!=alloc.get("rest") or cap!=len(inside) or cap!=alloc.get("target",0)+alloc.get("shared",0) or len(ext)+cap+world["unspent_reserve"]+world["unused_unallocated"]!=world["global_budget"]:
        raise ValueError("Original whole programme and its exterior allocation must agree.")
    ids=[r['id'] for r in [*inside,*ext]]
    if len(ids)!=len(set(ids)) or any(r.get("owner")!="rest" for r in ext) or any(r.get("owner") not in ("target","shared") for r in inside):
        raise ValueError("Exterior, private interior and shared IDs must be disjoint and belong to the original programme.")
    if sha256(("\n".join(sorted(ids))+"\n").encode()).hexdigest()!=world['global_selection_sha256']:
        raise ValueError("Full selection does not match its original ID commitment.")
    if local.get("schema")!=1 or local.get("base_sha256")!=sha256(Path(base).read_bytes()).hexdigest():
        raise ValueError("The local recipe must match this exact base.")
    ops=local.get("operations");outside={r["id"] for r in ext};shared={r["id"] for r in inside if r["owner"]=="shared"}
    if not isinstance(ops,list) or not 1<=len(ops)<=cap or any(not isinstance(r,dict) or r.get("op")!="add" or not isinstance(r.get("id"),str) for r in ops):
        raise ValueError("Supply a bounded, add-only local recipe; never spend the exterior budget inside the sector.")
    by={r["id"]:r for r in ops}
    if len(by)!=len(ops) or by.keys()&outside:raise ValueError("Local IDs may not duplicate each other or a funded exterior placement.")
    # Reproduce the original byte-shaped seam operations, not simply their IDs.
    pristine,_=recipe(world,base,meshes)
    for r in pristine["operations"]:
        if r["id"] in shared and by.get(r["id"])!=r:raise ValueError("A seam operation changed or is missing; do not splice different programmes.")
    if ext:
        other={**world,'sector_cap':len(ext),'map_allocation':{'rest':0},'items':ext,'refinement':{'exterior_stock_silhouettes':True}}
        exterior,report=recipe(other,base,meshes);extra=exterior["operations"]
    else:extra=[]
    return {**local,"operations":[*ops,*extra]},{
       "scope":"Full context preview only. Original sector recipe operations remain literal and first. Exterior rows were already funded but not locally refined; this is not a playable full-map release.",
       "sector_records":len(ops),"sector_cap":cap,"exact_shared_operations":len(shared),"exterior_records":len(extra),"global_reserve":world["unspent_reserve"],
       "global_budget":world["global_budget"],"global_selection_sha256":world['global_selection_sha256']}
