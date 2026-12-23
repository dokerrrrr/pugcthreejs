"""Common identity, fixed camera, and non-destructive artifact helpers for appearances."""
from contextlib import contextmanager
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .ugc_storage import lock_outputs


def canonical_sha(value):
    return sha256(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest()


def fresh_cameras(surface, path=None, *, width=480, height=360):
    """Absolute game cm; fix framing on reference, never independently refit the remake."""
    import numpy as np
    from .camera_motion import camera_record
    from .game_space import view_to_game
    from .preview_tools import _fit_pose
    from .ugc_validation import finite

    if not (type(width) is int and type(height) is int and 32 <= width <= 1600
            and 32 <= height <= 1600 and width * height <= 2_000_000):
        raise ValueError("Each image edge must be 32..1600, at most 2M pixels.")
    if path is None:
        bounds = (surface.geometry_ref.get("bounds_cm") if isinstance(surface.geometry_ref, dict) else None)
        if not (isinstance(bounds, (tuple, list)) and len(bounds) == 2):
            if not len(surface.triangles):
                raise ValueError("Empty reference cannot frame a whole-map camera.")
            pts = np.asarray([v for tri in surface.triangles for v in tri.vertices_cm], dtype=float)
            bounds = [pts.min(0), pts.max(0)]
        box = np.asarray(bounds, dtype=float)[:, [0, 2, 1]] / 100
        rows = []
        for name, direction in [("overview", (.9,.65,1.)), ("reverse", (-1.,.65,-.8)),
                                ("plan", (0.,1.,0.)), ("street", (.25,.22,-1.))]:
            d = np.asarray(direction); d /= np.linalg.norm(d)
            pose = _fit_pose(box, d, (width, height), .07, perspective=False)
            rows.append({"name": name, **pose})
    else:
        path = Path(path)
        if path.stat().st_size > 128 * 1024:
            raise ValueError("Camera protocol exceeds 128 KiB.")
        data = json.loads(path.read_bytes())
        rows = data.get("cameras") if isinstance(data, dict) else data
        if not isinstance(rows, list) or not 1 <= len(rows) <= 12:
            raise ValueError("Give 1..12 fixed cameras; each needs a distinct safe name.")
        if isinstance(data, dict) and "resolution" in data and list(data["resolution"]) != [width, height]:
            raise ValueError("Requested resolution differs from the frozen cameras; use the matching --size W H.")
        if rows and isinstance(rows[0], list):
            # Sealed fixture shorthand: direction camera<-target, target LOCAL cm, VERTICAL field height cm.
            # Horizontal spans cannot be silently substituted. Direction is normalized.
            if not isinstance(data, dict) or data.get("span_axis") != "vertical":
                raise ValueError("Compact cameras must explicitly declare span_axis=vertical.")
            origin = np.asarray(data["origin_cm"], float)
            if origin.shape != (3,) or not np.isfinite(origin).all():
                raise ValueError("Expected finite three-coordinate camera origin.")
            converted = []
            for name, view, local, span in rows:
                d, look = np.asarray(view,float), np.asarray(local,float)
                if (d.shape != (3,) or look.shape != (3,) or not np.isfinite([d,look]).all()
                        or not finite(span) or span <= 0 or np.linalg.norm(d) < 1e-9):
                    raise ValueError("Invalid compact orthographic camera.")
                look = look + origin
                eye = look + d / np.linalg.norm(d) * max(4.*span, 5000.)
                converted.append({"name":name,"eye_cm":eye.tolist(),"target_cm":look.tolist(),
                                  "ortho_height_cm":float(span)})
            rows = converted
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Expected a camera object with name, eye_cm, target_cm and ortho_height_cm.")
        name = row.get("name")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}",name)
                or any(c["name"] == name for c in result)):
            raise ValueError("Camera names must be unique safe file basenames (1..48).")
        pose = {k:v for k,v in row.items() if k!="name"}
        if "ortho_height_cm" not in pose or float(pose.get("roll_deg",0)) != 0.:
            raise ValueError("Paired cameras require positive orthographic field height and zero roll; use preview for free perspective.")
        camera_record(pose, (width,height))
        result.append({"name":name,**pose})
    return result


@contextmanager
def fresh_directory(path):
    """Expose an entirely new capture, never delete/overwrite user files on failure."""
    raw = Path(path).expanduser()
    if raw.is_symlink():
        raise ValueError("Output directory may not be a symbolic link.")
    dest = raw.resolve()
    if not dest.parent.is_dir() or dest.exists():
        raise ValueError("Choose a NEW output directory under an existing parent.")
    with lock_outputs((dest,)), TemporaryDirectory(prefix=".appearance-",dir=dest.parent) as t:
        work = Path(t) / "capture"
        work.mkdir()
        yield work
        if dest.exists() or dest.is_symlink():
            raise ValueError("Destination appeared during capture, refusing to replace it.")
        work.rename(dest)


def native_pair(path, expected=None):
    from .candidate_publish import pair_state
    from .pair_identity import require_expected_pair, validate_expected_pair
    p = Path(path)
    if p.suffix.lower() != ".pugc":
        raise ValueError("Supply a saved native .pugc and matching .pugc.json, not an editable project.")
    validate_expected_pair(expected)
    res = pair_state((p, p.with_suffix(p.suffix+".json")))
    if not res.get("pair_sha256"):
        raise ValueError("A verified saved .pugc and matching sidecar are required.")
    require_expected_pair(expected, res, path=p)
    return res

