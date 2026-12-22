"""Export the unshifted axis of a path repeat as a separately verifiable route."""
from pathlib import Path

from . import cli_protocol as cli
from .batch_edit import parse_assemblies
from .repeat_layout import plan
from .ugc_storage import json_bytes, lock_outputs, atomic_write
from .ugc_validation import finite
from .verify_map import parse_checks


def arguments(sub):
    sub.add_argument("recipe", type=cli.request_path)
    sub.add_argument("--id", required=True, help="ID of one path repeat in the recipe")
    sub.add_argument("--surface-z-cm", required=True, nargs="+", type=float,
                     help="Walkable surface Z; one height or one per path control vertex (never pivot Z)")
    sub.add_argument("--width-cm", required=True, type=float)
    sub.add_argument("--height-cm", required=True, type=float)
    sub.add_argument("--max-step-cm", required=True, type=float)
    sub.add_argument("--terrain", action="store_true", help="Allow terrain as a route support")
    sub.add_argument("--out", type=Path, required=True, help="New verification request; an existing file is never replaced")


def run(args):
    def fail(message):
        raise cli.CliError(cli.INVALID, "invalid_repeat_route", message,
                           "Choose one valid path repeat, actual floor heights, and a new output path.")
    from .recipe_diagnostics import _read
    obj, errors = _read(args.recipe)
    if errors:
        return cli.response(diagnostics=errors, exit_code=cli.INVALID)
    if not isinstance(obj, dict) or not isinstance(obj.get("operations"),list):
        fail("Expected a compose recipe with operations.")
    ops=[o for o in obj["operations"] if isinstance(o,dict) and o.get("id")==args.id and o.get("op")=="repeat"]
    if len(ops)!=1 or "path" not in ops[0]:
        fail("Expected exactly one path repeat of the selected name.")
    app=parse_assemblies(obj.get("assemblies",{}),args.recipe)
    try:
        plan(ops[0], {name:{part["id"] for _,part in rows} for name,rows in app.items()})
    except ValueError as exc:
        fail(str(exc))
    pts=ops[0]["path"]["points_cm"]
    zs=args.surface_z_cm
    if len(zs) not in (1,len(pts)) or not all(map(finite,zs)):
        fail("Specify one finite surface Z, or one for every path control vertex.")
    points=[[p[0],p[1],zs[0 if len(zs)==1 else i]] for i,p in enumerate(pts)]
    check={"id":args.id+"-axis","type":"walkable_route","points_cm":points,"width_cm":args.width_cm,
           "height_cm":args.height_cm,"max_step_cm":args.max_step_cm,"terrain":args.terrain}
    parse_checks([check],args.recipe)
    path=args.out.resolve()
    with lock_outputs([path]):
        if path.exists() or path.is_symlink():
            fail("Output already exists; refusing to replace it.")
        atomic_write(path,json_bytes({"schema":1,"checks":[check]}))
    return cli.response({"id":check["id"],"axis_vertices":len(points),"visual_status":"not_evaluated"},
                        artifacts={"checks":path})
