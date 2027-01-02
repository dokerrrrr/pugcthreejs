"""Small trust boundary between reference measurements and native authoring.

Reference inputs describe the world, not what to build. Persist the editing
policy only in the toolkit project and receipt (never in a game record).
"""

import re

KEY = "placement_policy"
POLICY = "explicit-reference/1"

def active(project):
    if KEY not in project:
        return False
    if project[KEY] != POLICY or project.get("schema") != 2:
        raise ValueError("Unknown reference placement policy or non-native coordinate system.")
    return True

def inherit(source, target):
    if active(source):
        target[KEY] = POLICY

def stamp_project(path):
    from .ugc_storage import atomic_write, json_bytes
    from .ugc_project import load_json
    p=load_json(path)
    p[KEY]=POLICY
    active(p)
    atomic_write(path,json_bytes(p))

def check_operations(project, ops, *, assemblies=None, palette=None):
    """Called by the shared edit/compose compiler before operation expansion."""
    if not active(project):
        return
    if assemblies or palette:
        raise ValueError("Manual reference projects accept explicit per-object operations, not assembly or palette generators.")
    for i,op in enumerate(ops):
        if (isinstance(op,dict) and op.get("op")=="transform_set"
                and isinstance(op.get("select"),dict) and set(op["select"])=={"ids"}
                and isinstance(op["select"]["ids"],list) and op["select"]["ids"]
                and op.get("expect_count")==len(op["select"]["ids"]) and "selection_file" not in op):
            # The existing transform_set validator checks each exact existing ID,
            # transform, count and optional member hash. Does not create records.
            continue
        if isinstance(op,dict) and op.get("op")=="add" and isinstance(op.get("fields"),dict):
            fields=op["fields"];key=str(op.get("id",""));group=str(fields.get("assembly",""))
            # Reserved *output namespaces* of the retired official writers.
            # Do not classify edits by coordinates, object counts, equal shapes
            # or names such as "west-wall". Existing imported records survive.
            visual=re.fullmatch(r"v-([0-9a-f]{14})-[1-9][0-9]*",key)
            if (group in {"sector-"+r for r in ("cover","floor","wall","solid","landmark","underfloor","scenery","backdrop")}
                    or (group=="reference-remake" and re.fullmatch(r"r[0-9]+",key))
                    or (visual and group=="visual-"+visual.group(1))):
                raise ValueError("Manual reference: reserved legacy-generated add namespace. Inspect the old map as a reference; author the objects you actually want. Existing maps remain readable.")
        if (not isinstance(op,dict) or op.get("op") not in ("add","update","delete")
                or "support" in op or not isinstance(op.get("fields",{}),dict)
                or "fit_ref" in op.get("fields",{})):
            raise ValueError(f"Manual reference operation {i+1} must explicitly add, update or delete one named object. Procedural layout, seating, selectors and inferred fits are not placement decisions.")

def init(book_path, out, name, current=None):
    """Create a separately named native authoring base with zero implicit additions."""
    import json
    from pathlib import Path
    from .ugc_project import new_game_project,read_saved_pair,native_project_from_map
    from .ugc_storage import atomic_write,output_paths,json_bytes
    book_path=Path(book_path);out=Path(out)
    if out.resolve().is_relative_to(book_path.resolve()):raise ValueError('Keep the native project outside the original source book.')
    if out.suffix.lower()!='.json' or out.exists():raise ValueError("Choose a new .json authoring project.")
    book=json.loads((book_path/'book.json').read_bytes())
    if book.get('schema')!='pugc.visual-original/1' or not book.get('source_views'):
        raise ValueError("Supply the original visual book, not a plan, native recipe, or map.")
    inputs=[book_path/'book.json']
    if current:
        current=Path(current)
        companion=Path(str(current)+'.json')
        raw,receipt,_=read_saved_pair(current,companion)
        project=native_project_from_map(raw,receipt)
        inputs.extend([current,companion])
    else:
        project=new_game_project(name, ground_mode=None)
    project[KEY]=POLICY
    (dest,)=output_paths([out],inputs=inputs)
    atomic_write(dest,json_bytes(project))
    return {"project":str(dest),KEY:POLICY,"native_objects_added":0,"retained_existing":len(project["instances"])}
