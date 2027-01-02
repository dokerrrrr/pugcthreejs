"""Read-only, offline native object and exposed-face catalogue. No project editing."""

import base64
import gzip
import json
from functools import lru_cache
from hashlib import sha256
from math import hypot, isfinite, log

from . import atlas_coverage, underside
from .catalog_assets import (
    _SHAPE_ROTATIONS,
    _oriented_bounds_cm,
    _scale_choices,
    _tokens,
    shape_scale_limits,
)
from .resources import CATALOG, PROFILE
from .ugc_validation import building_access, finite

ATLAS = CATALOG / "atlas"
LABELS = CATALOG / "prop_labels.txt"
# Signed native right, up, observer axes. Identical to visual_faces.orientations().
BASIS = {
    "+z": (1, 2, 3),
    "-z": (1, -2, -3),
    "-y": (1, 3, -2),
    "+y": (-1, 3, 2),
    "+x": (2, 3, 1),
    "-x": (-2, 3, -1),
}
FACE = {axes[-1]: name for name, axes in BASIS.items()}
NOTICE = (
    "Use negative gap_cm to embed props (--side +x --expose-cm 6). "
    "Check player views and routes. Keep intentional effects. "
    "Plane estimates use the whole render mesh, not client collision."
)


@lru_cache(maxsize=1)
def labels():
    result = {}
    for line in LABELS.read_text(encoding="utf8").splitlines():
        if not line or line.startswith("#"):
            continue
        ids, en, ru, shape, material, cues = line.split("|")
        for token in ids.split(","):
            limits = token.split("-")
            for oid in range(int(limits[0]), int(limits[-1]) + 1):
                if oid in result:
                    raise ValueError(f"Duplicate prop label {oid}")
                result[oid] = {
                    "identity": ru,
                    "english": en,
                    "forms": shape.split(),
                    "finish_hints": material.split(),
                    "recognizable": cues,
                }
    return result


@lru_cache(maxsize=1)
def index():
    body = json.loads(gzip.decompress((ATLAS / "measurements.json.gz").read_bytes()))
    profile_bytes = PROFILE.read_bytes()
    pack = json.loads((CATALOG / "pack_contents.json").read_bytes())
    profile = json.loads(profile_bytes)
    props = {k: row for k, row in profile["objects"].items() if row["type"] == "Prop"}
    if (
        body["schema"] != 1
        or body["profile_sha256"] != sha256(profile_bytes).hexdigest()
        or body["mesh_sha256"] != pack["models_zip_sha256"]
        or body["texture_sha256"] != pack["textures_zip_sha256"]
        or body["rows"].keys() != props.keys()
        or set(body["axes"]) != set(BASIS)
        or not set(map(int, props)) <= labels().keys()
    ):
        raise ValueError("Atlas and placement profile disagree. Rebuild with tools/build_prop_atlas.py.")
    return body, profile


def size_of(row):
    return [b - a for a, b in zip(*row["bounds_cm"])]


def values(seq, axes):
    return [seq[abs(a) - 1] for a in axes]


def rounded(v):
    return [round(x, 3) for x in v]


def _patch_extent(f, side, size):
    w, h, d = values(size, BASIS[side])
    l, t, r, b = f["patch"]["rect48"]
    return [w * (r - l) / 48, h * (b - t) / 48, d]


def _known(row):
    return atlas_coverage.status(row)


def _native(oid, meta, row):
    return {
        "objectId": oid,
        "name": meta["name"],
        "category": meta["category"],
        "weight": meta["weight"],
        **labels()[oid],
        "group": "cluster" in labels()[oid]["forms"],
        "building_access": building_access(meta),
        "destructible": meta["category"] == "Destructible",
        "native_cm": rounded(size_of(row)),
        "color_evidence": _known(row),
        "underside": underside.brief(oid),
    }


def _side(row, side, scale):
    f = row["faces"][side]
    dims = [a * b for a, b in zip(size_of(row), scale)]
    facing = values(dims, BASIS[side])
    out = {k: v for k, v in f.items() if k not in ("depth48", "patch")}
    out["span_cm"] = rounded(facing)
    out["center_void_cm"] = rounded(center_void(f["depth48"], *facing[:2]))
    if "patch" in f:
        p = f["patch"]
        w, h, d = _patch_extent(f, side, dims)
        q = values(scale, BASIS[side])
        l, t, r, b = p["rect48"]
        points = [(l + r) / 96, 1 - (t + b) / 96, 1 - p["recess_cm"] * q[2] / max(d, 1e-9)]
        # Centre estimate on the sampled face, local game XYZ around the native pivot.
        center = [0.0] * 3
        for u, axis in zip(points, BASIS[side]):
            j = abs(axis) - 1
            center[j] = row["bounds_cm"][0][j] * scale[j] + (u if axis > 0 else 1 - u) * dims[j]
        out["patch"] = {
            **p,
            "size_cm": rounded([w, h]),
            "center_from_pivot_cm": rounded(center),
            "recess_cm": round(p["recess_cm"] * q[2], 3),
            "relief_cm": round(p["relief_cm"] * q[2], 3),
            "surrounding_cm": rounded(
                [l * facing[0] / 48, t * facing[1] / 48, (48 - r) * facing[0] / 48, (48 - b) * facing[1] / 48]
            ),
        }
    return out


def _flags(meta, row, scale, oid):
    status = underside.brief(oid)["status"]
    warnings = ["underside_" + status] if status in underside.FLAGGED else []
    if meta["category"] == "Destructible":
        warnings.append("destructible")
    if building_access(meta) != "not_building" and any(v != 1 for v in scale):
        warnings.append("check_doors_stairs_access")
    if max(scale) / min(scale) > 1.5:
        warnings.append("nonuniform_stretch")
    if max(scale) > 3 or min(scale) < 0.33:
        warnings.append("check_texture_density")
    status = _known(row)
    if status != "sampled":
        warnings.append("texture_" + status)
    return warnings


def _check_embedding(side, expose, backroom, *, choosing_face=False):
    if expose is None:
        if backroom is not None:
            raise ValueError("backroom_cm needs expose_cm.")
        return
    if not choosing_face and side is None:
        raise ValueError("Choose a native side for expose_cm, or search by face_cm.")
    for name, value in (("expose_cm", expose), ("backroom_cm", backroom)):
        if value is not None and (not finite(value) or not 0 <= value < 1e100):
            raise ValueError(f"{name} must be finite and nonnegative.")


def _embedding(row, side, scale, expose, backroom):
    """Estimate a full prop against one ideal opaque plane, positive towards the observer."""
    normal = BASIS[side][2]
    j = abs(normal) - 1
    depth = size_of(row)[j] * scale[j]
    front = min(depth, expose)
    behind = depth - front
    tip = row["bounds_cm"][1][j] if normal > 0 else -row["bounds_cm"][0][j]
    face = row["faces"][side]
    # In build_prop_atlas.evidence, 0 means empty, 2 is the back and 254 the front.
    samples = base64.b64decode(face["depth48"])
    hits = len(samples) - samples.count(0)
    above = sum(1 for z in samples if z and (254 - z) * depth < 252 * front)
    report = {
        "side": side,
        "front_cm": round(front, 3),
        "behind_plane_cm": round(behind, 3),
        "gap_cm": round(-behind, 3),
        "pivot_from_plane_cm": round(front - tip * scale[j], 3),
        "front_sample_fraction": round(above / hits, 4) if hits else None,
    }
    if "patch" in face:
        report["patch_median_cm"] = round(front - face["patch"]["recess_cm"] * scale[j], 3)
    if backroom is not None:
        report["past_back_cm"] = round(max(0, behind - backroom), 3)
    return report


def card(oid, scale=(1, 1, 1), *, side=None, expose_cm=None, backroom_cm=None):
    atlas, profile = index()
    if type(oid) is not int or str(oid) not in atlas["rows"]:
        raise ValueError(f"{oid} is not a native Prop in the placement profile.")
    validate_scale(scale, profile)
    if side is not None and (not isinstance(side, str) or side not in BASIS or expose_cm is None):
        raise ValueError("For atlas show, supply a signed native side together with expose_cm.")
    _check_embedding(side, expose_cm, backroom_cm)
    row = atlas["rows"][str(oid)]
    meta = profile["objects"][str(oid)]
    result = {
        **_native(oid, meta, row),
        "scale": list(scale),
        "warnings": _flags(meta, row, scale, oid),
        "underside": underside.brief(oid, detail=True),
        "size_cm": rounded([s * x for s, x in zip(scale, size_of(row))]),
        "bounds_cm": [rounded([s * x for s, x in zip(scale, c)]) for c in row["bounds_cm"]],
        "triangles": row["triangles"],
        "mesh_instances": row["pieces"],
        "faces": {side: _side(row, side, scale) for side in row["faces"]},
        **({
            "color_coverage_native": atlas_coverage.metrics(row["faces"].values()),
            "material_gaps": row.get("material_gaps", []),
            "reviewed_materials": row.get("reviewed_materials", {}),
            "coverage_scope": atlas_coverage.SCOPE,
        } if atlas_coverage.has_exact_counts(row) else {}),
        "evidence": "Labels and finish hints: native thumbnails and names. Dimensions: complete native mesh. "
        "RGB: sampled unlit base colour only. Unknown material pixels excluded.",
        "coordinate_space": "local-game-xyz-cm",
        "mesh_sha256": atlas["mesh_sha256"],
        "texture_sha256": atlas["texture_sha256"],
        "limit": NOTICE,
    }
    if expose_cm is not None:
        result["embedding"] = _embedding(row, side, scale, expose_cm, backroom_cm)
    return result


def validate_scale(scale, profile):
    if (
        not isinstance(scale, (list, tuple))
        or len(scale) != 3
        or any(
            not finite(x)
            or x >= 1e100
            or x < profile["scale_min"]
            or round(x, profile["scale_decimal_places"]) != x
            for x in scale
        )
    ):
        raise ValueError(
            "Use three positive native scale factors respecting the placement profile (min 0.10, step 0.01)."
        )


# Vocabulary maps observations, not recipes. Role hints only suggest shapes, never a fixed ID.
SYNONYMS = {
    "barrel": "barrels бочка бочку бочки бочек бочонок",
    "tire": "tires tyre wheel колесо шина шины покрышка покрышки",
    "house": "houses дом дома домик коттедж",
    "warehouse": "warehouse склад ангар",
    "car": "auto машина автомобиль машины",
    "truck": "грузовик самосвал",
    "pillar": "pillars column post столб столбы стойка колонна колонны опора опоры",
    "beam": "beams lintel балка балки балку перекладина поперечина перемычка брус",
    "fence": "fences забор забора ограда ограждение изгородь",
    "wall": "walls стена стенка стены стену",
    "floor": "flooring пол настил",
    "roof": "крыша кровля кровли",
    "canopy": "навес козырек укрытие",
    "stairs": "stair staircase лестница ступени",
    "gate": "ворота калитка",
    "bridge": "мост",
    "pier": "dock причал пирс",
    "rock": "rocks boulder камень валун скала камни",
    "container": "контейнер контейнера контейнеры",
    "crate": "crates ящик ящики ящика",
    "box": "boxes коробка коробки коробку",
    "bench": "benches скамья скамейка лавка скамейку",
    "tree": "trees дерево деревья",
    "tower": "tower вышка башня",
    "ramp": "пандус трамплин",
    "lamp": "лампа светильник фонарь",
    "tank": "цистерна бак резервуар",
    "sign": "указатель знак табличка",
    "billboard": "билборд щит вывеска",
    "pallet": "поддон палета паллета",
    "metal": "металл металлический металлическая металлические металлическую металлическое сталь steel iron железный железная",
    "wood": "деревянный деревянная деревянную деревянные деревянное древесина wooden timber",
    "concrete": "бетон бетонный бетонная бетонное бетонные бетонную цемент",
    "brick": "кирпич кирпичный кирпичная кирпичную",
    "stone": "каменная каменный каменную каменные",
    "plastic": "пластик пластиковая пластиковый пластиковую",
    "rubber": "резина резиновый резиновая",
    "glass": "стекло стеклянная стеклянный",
    "fabric": "ткань тканевый",
    "red": "красная красный красную красное",
    "blue": "синий синяя синюю голубой голубая синее",
    "dark": "черный черная темная темный темную black",
    "light": "белый белая светлый светлая white",
    "gray": "серый серая серую grey",
    "green": "зеленая зеленый зеленую",
    "yellow": "желтая желтый",
    "rust": "ржавый ржавая ржавчина rusty",
    "single": "one одна один одно одиночная одиночный одиночную одну",
    "cluster": "группа набор стопка штабель несколько group stack bundle",
    "ring": "кольцо обод обруч кольцевой кольцевая",
    "disk": "диск шайба",
    "rod": "стержень рейка длинный длинная длинное штанга",
    "panel": "панель пластина плоский плоская панельная панельный пластину панельку лист тонкий тонкая",
    "slab": "плита плиту плиты плитка площадка",
    "block": "блок параллелепипед",
    "cylinder": "цилиндр цилиндрический цилиндрическая труба трубка",
    "round": "круглая круглый круглое круг круглая circular",
    "square": "квадрат квадратная квадратный",
    "opening": "проем отверстие проемом отверстием вырез сквозной сквозная дырка",
    "solid": "сплошной сплошная сплошное сплошную цельный цельная глухая глухой",
    "frame": "рама каркас рамка рамку",
    "mesh": "сетка сетчатый сетчатая рабица",
    "lattice": "решетка решетчатый решетчатая решетку перфорированная",
    "ribbed": "ребристый ребристая рифленый рифленая гофра профлист рифление",
    "truss": "ферма ферму",
    "cube": "куб кубик",
    "arch": "арка арку арочный арочная",
    "curve": "изогнутая изогнутый дуга дугу",
    "tapered": "конус конический конусная",
    "slope": "скат скос наклон наклонный наклонная",
    "broken": "разбитый сломанный разрушенный поврежденный",
}
ALIASES = {w: k for k, v in SYNONYMS.items() for w in (k + " " + v).split()}
FINISH = set(
    "metal wood concrete brick stone plastic rubber glass fabric paint ceramic straw leaves cardboard".split()
)
COLORS = {
    "blue": (65, 110, 155),
    "red": (159, 66, 49),
    "gray": (133, 133, 133),
    "green": (72, 110, 68),
    "light": (210, 207, 195),
    "dark": (53, 52, 51),
    "yellow": (202, 161, 66),
    "rust": (140, 81, 50),
}
ROLE_FORMS = {
    "beam": {"rod"},
    "pillar": {"rod", "column"},
    "roof": {"panel", "slab", "canopy"},
    "canopy": {"canopy", "panel", "slab"},
    "wall": {"panel"},
    "floor": {"slab", "panel"},
    "arch": {"arch"},
    "ramp": {"slope", "wedge"},
    "truss": {"lattice", "truss"},
    "sign": {"panel"},
    "pier": {"platform", "slab"},
    "bridge": {"platform", "truss"},
    "railing": {"rail", "posts"},
    "round": {"disk", "cylinder", "ring", "dome"},
    "lattice": {"grid", "mesh", "lattice", "truss"},
    "panel": {"slab", "panel"},
}
FORMS = set(
    "rod column cube block ring cylinder round square disk frame grid mesh lattice truss ribbed "
    "slab panel opening solid curve arch posts platform strip slope triangle tapered organic "
    "slats wedge broken canopy shell spiral dome rail".split()
)


def words(text):
    return _tokens(text.replace("ё", "е").replace("Ё", "Е"))


def parse(query):
    raw = words(query)
    return list(
        dict.fromkeys(
            ALIASES.get(w, w) for w in raw if w not in {"и", "с", "из", "на", "для", "a", "the", "of", "with"}
        )
    )


@lru_cache(maxsize=1)
def vocabulary():
    body, profile = index()
    result = {}
    for key in body["rows"]:
        label = labels()[int(key)]
        tokens = words(label["english"] + " " + label["identity"] + " " + profile["objects"][key]["name"])
        result[key] = set(tokens) | {ALIASES.get(s, s) for s in tokens} | {key}
    return result


def _numbers(seq, n):
    return isinstance(seq, (list, tuple)) and len(seq) == n and all(finite(v) and 0 < v < 1e100 for v in seq)


def _check(request):
    body, _ = index()
    shape, face = request.get("size_cm"), request.get("face_cm")
    if shape is not None and face is not None:
        raise ValueError("Choose whole size_cm or exposed face_cm.")
    for name, x, n in (
        ("size_cm", shape, 3),
        ("face_cm", face, 2),
        ("scale_range", request.get("scale_range"), 2),
    ):
        if x is not None and not _numbers(x, n):
            raise ValueError(f"{name} needs {n} positive finite numbers.")
    for name in ("max_depth_cm", "max_weight", "tolerance_cm"):
        if request.get(name) is not None and (not finite(request[name]) or not 0 <= request[name] < 1e100):
            raise ValueError(f"Invalid {name}.")
    if request.get("max_depth_cm") is not None and face is None:
        raise ValueError("max_depth_cm requires face_cm.")
    _check_embedding(request.get("side"), request.get("expose_cm"), request.get("backroom_cm"),
                     choosing_face=face is not None)
    if not shape and not face and any(request.get(k) is not None for k in ("tolerance_cm", "scale_range")):
        raise ValueError("Tolerance and scale range require size_cm or face_cm.")
    if request.get("similarity", "mixed") not in ("shape", "finish", "identity", "mixed"):
        raise ValueError("Choose shape, finish, identity or mixed similarity.")
    if request.get("similarity", "mixed") != "mixed" and request.get("like") is None:
        raise ValueError("A similarity channel requires a reference ID.")
    if request.get("mode", "auto") not in ("auto", "literal", "form"):
        raise ValueError("Unknown atlas search mode.")
    if not isinstance(request.get("query", ""), str) or len(request.get("query", "")) > 300:
        raise ValueError("Use a short text query.")
    if request.get("like") is not None and (
        type(request["like"]) is not int or str(request["like"]) not in body["rows"]
    ):
        raise ValueError("Provide a native prop ID for 'like'.")
    if request.get("min_opening_cm") is not None:
        if not _numbers(request["min_opening_cm"], 2) or face is not None:
            raise ValueError("min_opening_cm requires two positive dimensions and a whole prop.")
    if request.get("side") is not None and (
        not isinstance(request["side"], str) or request["side"] not in BASIS
    ):
        raise ValueError("Use a native signed face, e.g. +x.")
    if type(request.get("limit", 5)) is not int or not 1 <= request.get("limit", 5) <= 24:
        raise ValueError("Choose 1–24 results.")
    if type(request.get("copies", 1)) is not int or not 1 <= request.get("copies", 1) <= 10000:
        raise ValueError("Choose 1–10000 copies.")
    if request.get("ids") is not None and (
        not isinstance(request["ids"], list)
        or not request["ids"]
        or any(type(k) is not int or str(k) not in body["rows"] for k in request["ids"])
    ):
        raise ValueError("Specify existing native prop IDs.")
    for key in ("uniform", "single", "exclude_destructible", "blind", "allow_building_scale"):
        if key in request and type(request[key]) is not bool:
            raise ValueError(f"{key} must be boolean.")
    if request.get("mode") == "form" and request.get("similarity") == "identity":
        raise ValueError("Identity similarity needs literal or auto mode.")
    if request.get("blind") and request.get("mode", "auto") != "form":
        raise ValueError("Blind search requires form mode.")
    return shape, face


def _scales(native, wanted, tolerance, limits, uniform, fixed):
    low, high, places = limits
    if fixed:
        options = [(1.0,) * len(native)] if low <= 1 <= high else []
    elif uniform:
        # Least squares in relative dimension errors, intersecting tolerance bands first.
        ratios = [n / w for n, w in zip(native, wanted)]
        if not any(ratios):
            return
        u = sum(ratios) / sum(r * r for r in ratios)
        if tolerance is not None:
            for n, w in zip(native, wanted):
                if n:
                    low = max(low, (w - tolerance) / n)
                    high = min(high, (w + tolerance) / n)
        if low > high + 1e-12:
            return
        vals = {round(max(low, min(high, x)), places) for x in (u, 1, low, high)}
        options = [(v,) * len(native) for v in sorted(vals)]
    else:
        options = _scale_choices(native, wanted, tolerance, limits)
    for factors in options:
        if any(not limits[0] <= t <= limits[1] for t in factors):
            continue
        dims = [t * n for t, n in zip(factors, native)]
        err = [abs(v - w) for v, w in zip(dims, wanted)]
        if tolerance is not None and max(err) > tolerance + 1e-7:
            continue
        relative = hypot(*(e / max(0.1, w) for e, w in zip(err, wanted)))
        stretch = max(factors) / min(factors)
        change = max(abs(log(t)) for t in factors)
        loss = 3 * relative + 0.18 * log(stretch) + 0.042 * change
        yield loss, list(factors), dims, max(err)


def _whole(row, size, limits, request, locked):
    native = size_of(row)
    if not size:
        return 0, {"scale": [1.0, 1.0, 1.0], "size_cm": rounded(native)}
    best = None
    for axes, rotation in _SHAPE_ROTATIONS[:2] if locked else _SHAPE_ROTATIONS:
        for cost, fac, dims, err in _scales(
            values(native, axes), size, request.get("tolerance_cm"), limits, request.get("uniform"), locked
        ):
            scale = [1.0, 1.0, 1.0]
            for axis, t in zip(axes, fac):
                scale[abs(axis) - 1] = t
            if best is None or cost < best[0]:
                # game XYZ = rotated (local XYZ multiplied by local scale)
                bounds = _oriented_bounds_cm([[v / 100 for v in c] for c in row["bounds_cm"]], axes, scale)
                best = (
                    cost,
                    {
                        "scale": scale,
                        "size_cm": rounded(dims),
                        "rotation_xyzw": list(rotation),
                        "axes": list(axes),
                        "max_error_cm": round(err, 4),
                        "bounds_cm": [rounded(c) for c in bounds],
                    },
                )
    return best


def _surface(row, side, face, limits, request, locked):
    f = row["faces"][side]
    if not f.get("patch"):
        return
    w, h, d = _patch_extent(f, side, size_of(row))
    if min(w, h) < 0.01:
        return
    low, high, places = limits
    if request.get("max_depth_cm") is not None and d:
        from math import floor

        high = min(high, floor((request["max_depth_cm"] / d + 1e-10) * 10**places) / 10**places)
    if high < low:
        return
    for turn in (0, 90):
        axes = BASIS[side]
        if turn:
            axes = (axes[1], -axes[0], axes[2])
        uniform = request.get("uniform")
        bounds = (low, high, places) if uniform else limits
        for cost, fac, dims, err in _scales(
            [h, w] if turn else [w, h], face, request.get("tolerance_cm"), bounds, uniform, locked
        ):
            z = (
                fac[0]
                if uniform
                else (1 if locked else min(high, max(low, round((fac[0] * fac[1]) ** 0.5, places))))
            )
            if not low <= z <= high:
                continue
            scale = [1.0, 1.0, 1.0]
            for a, t in zip(axes, fac + [z]):
                scale[abs(a) - 1] = t
            depth = d * z
            relief = f["patch"]["relief_cm"] * z
            cost += 0.28 * (1 - f["patch"]["fraction"]) + 0.6 * min(1, relief / max(0.1, min(dims)))
            # A buried backing need not be thin. Keep the explicit full-depth cap above.
            exposed = request.get("expose_cm")
            penalized = depth
            if exposed is not None:
                behind = max(0, depth - exposed)
                room = request.get("backroom_cm")
                penalized -= behind if room is None else min(room, behind)
            cost += 0.07 * min(2, penalized / max(0.1, min(dims))) + 0.025 * abs(
                log(z / (fac[0] * fac[1]) ** 0.5)
            )
            yield (
                cost,
                {
                    "scale": scale,
                    "size_cm": rounded([v * t for v, t in zip(size_of(row), scale)]),
                    "patch_size_cm": rounded(dims),
                    "max_error_cm": round(err, 4),
                    "normal_depth_cm": round(depth, 3),
                    "face_axes": list(axes),
                    "turn_deg": turn,
                    "surface_stretch": round(max(fac) / min(fac), 3),
                },
            )


def _face_loss(f, color, material, face):
    observed = f["patch"] if face and "patch" in f else f
    loss = 0
    if color:
        rgb = observed.get("rgb")
        loss += min(1.0, hypot(*(x - y for x, y in zip(color, rgb))) / 155) if rgb else 1.1
        loss += 0.16 * (1 - f["known"] / max(1e-5, f["fill"]))
    if material:
        mats = [(observed["material"], 1)] if "material" in observed else f.get("mats", [])
        loss += 0.18 * (1 - max([0] + [s for m, s in mats if material & set(words(m))]))
    return loss


@lru_cache(maxsize=4500)
def vector(depth48):
    data = base64.b64decode(depth48)
    # A 12x12 vector preserves occupancy and front depth separately.
    sub = data[::4]
    samples = b"".join(sub[y * 12 : (y + 1) * 12] for y in range(1, 48, 4))
    return int.from_bytes(bytes(255 if v else 0 for v in samples), "big"), samples


def _similarity(a, b):
    # Best silhouette among the six axis-aligned observations, plus relative aspect.
    sa, sb = sorted(size_of(a)), sorted(size_of(b))
    ratios = sum(abs(x / max(sa) - y / max(sb)) for x, y in zip(sa, sb))

    def compare(f, candidates):
        mask, depth = vector(f["depth48"])
        best = 1.5
        for g in candidates:
            other, q = vector(g["depth48"])
            union = (mask | other).bit_count()
            if not union:
                continue
            overlap = (mask & other).bit_count() / union
            diff = (
                sum(abs(v - w) for v, w in zip(depth, q) if v and w)
                / max(1, (mask & other).bit_count() / 8)
                / 255
            )
            best = min(best, 1 - overlap + 0.45 * diff)
        return best

    return 0.32 * ratios + sum(compare(f, b["faces"].values()) for f in a["faces"].values()) / 6


def _text_info(tokens, request):
    single = request.get("single") or "single" in tokens
    materials = set(tokens) & FINISH
    colors = [COLORS[k] for k in tokens if k in COLORS]
    neutral = set(tokens) & FORMS
    roles = [
        w
        for w in tokens
        if w not in FINISH | COLORS.keys() | {"single", "cluster", "solid"}
        and (w not in FORMS or w in ("arch", "truss", "cube"))
    ]
    forms = [ROLE_FORMS.get(w, {w}) for w in tokens if w in (FORMS - {"solid"}) or w in ROLE_FORMS]
    if "cluster" in tokens:
        forms.append({"cluster"})
    return single, materials, colors[0] if colors else None, neutral, roles, forms


def _known_forms(row, label):
    traits = set(label["forms"])
    thin, mid, long = sorted(size_of(row))
    if long > 3 * mid:
        traits.add("rod")
    if thin < 0.20 * mid:
        traits.update(["panel", "slab"])
    if all(f["fill"] > 0.95 for f in row["faces"].values()):
        traits.add("solid")
    return traits


def _diverse(pool, limit):
    seen = set()
    first, rest = [], []
    for candidate in pool:
        oid = candidate["objectId"]
        info = labels()[oid]
        dims = candidate["native_cm"]
        key = (
            tuple(info["forms"]),
            tuple(sorted(info["finish_hints"])),
            tuple(round(a / max(dims) * 5) for a in sorted(dims)),
            tuple(c // 35 for c in (candidate.get("rgb") or [])),
        )
        (rest if key in seen else first).append(candidate)
        seen.add(key)
        if len(first) >= limit:
            break
    return (first + rest)[:limit]


REQUEST_KEYS = {
    "underside",
    "query",
    "mode",
    "size_cm",
    "face_cm",
    "max_depth_cm",
    "expose_cm",
    "backroom_cm",
    "uniform",
    "scale_range",
    "tolerance_cm",
    "single",
    "exclude_destructible",
    "max_weight",
    "limit",
    "like",
    "side",
    "blind",
    "ids",
    "allow_building_scale",
    "copies",
    "min_opening_cm",
    "similarity",
}


def find(request, *, baseline=None, image_features=None):
    if not isinstance(request, dict) or request.keys() - REQUEST_KEYS:
        raise ValueError("Unknown atlas request fields.")
    selection = request.get("underside", "all")
    underside.matches("open", selection)  # validate even when the query returns nothing
    shape, face = _check(request)
    mode = request.get("mode", "auto")
    limit = request.get("limit", 5)
    data, profile = index()
    tokens = parse(request.get("query", ""))
    single, mats, color, traits, roles, forms = _text_info(tokens, request)
    like = request.get("like")
    lookup = vocabulary() if mode != "form" else {}
    explicit = request.get("ids")
    if image_features:
        color = image_features.get("rgb") or color
    similarity = request.get("similarity", "mixed")
    if like is not None and not color and similarity in ("finish", "mixed"):
        src = data["rows"][str(like)]
        color = max(src["faces"].values(), key=lambda f: f["known"]).get("rgb")
    can_form = bool(
        shape
        or face
        or forms
        or traits
        or mats
        or color
        or like is not None
        or explicit
        or "underside" in request
        or image_features
        or request.get("min_opening_cm")
        or "cluster" in tokens
    )
    if roles and mode == "auto" and not (forms or shape or face or image_features or like or explicit):
        can_form = False
    if not tokens and not can_form:
        raise ValueError("Describe an item, size, face, similar ID or image.")
    if mode == "form" and not can_form:
        raise ValueError("Form mode requires physical properties. Supply dimensions, shape or visual traits.")
    if request.get("scale_range"):
        limits = shape_scale_limits(request["scale_range"], profile)
    else:
        # No invented upper bound: use the largest factor needed by a nonzero candidate axis.
        limits = (profile["scale_min"], float("inf"), profile["scale_decimal_places"])
    skipped = {}
    exact, creative = [], []
    unmatched = set(tokens) - FINISH - COLORS.keys() - FORMS - {"cluster", "single"} - ROLE_FORMS.keys()
    for known in lookup.values():
        unmatched.difference_update(known)

    def reject(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    for key, row in data["rows"].items():
        oid = int(key)
        if explicit and oid not in explicit:
            continue
        if selection != "all" and not underside.matches(underside.brief(oid)["status"], selection):
            reject("underside")
            continue
        if oid == like:
            continue
        meta = profile["objects"][key]
        info = labels()[oid]
        group = "cluster" in info["forms"]
        if (single and group) or ("cluster" in tokens and not group):
            reject("group_size")
            continue
        if request.get("exclude_destructible") and meta["category"] == "Destructible":
            reject("destructible")
            continue
        if request.get("max_weight") is not None and meta["weight"] > request["max_weight"]:
            reject("weight")
            continue
        if baseline is not None:
            from .palette import _blocked_budget

            reasons, _ = _blocked_budget(profile, baseline, oid, request.get("copies", 1))
            if reasons:
                reject("budget")
                continue
        # The geometric branch is independent from the label match.
        literal = mode != "form" and bool(roles) and all(k in lookup[key] for k in roles)
        if mode != "form" and any(t.isdecimal() for t in roles) and not literal:
            continue
        if mode == "literal" and roles and not literal:
            continue
        if not literal and not can_form:
            continue
        visible = _known_forms(row, info)
        shape_matches = [bool(pool & visible) for pool in forms]
        if forms and not any(shape_matches) and not (literal or shape or face or like or image_features):
            continue
        access = building_access(meta)
        locked = access in {"enterable", "likely_enterable", "unknown"} and not request.get(
            "allow_building_scale"
        )
        # Reduce coefficient space to the necessary finite interval for this candidate.
        dims = size_of(row)
        cap = limits
        if not isfinite(limits[1]):
            goal = shape or face or [1]
            cap = (limits[0], max(1, round(max(goal) * 48 / min(x for x in dims if x > 0) + 1, 2)), limits[2])
        whole = None if face else _whole(row, shape, cap, request, locked)
        if not face and whole is None:
            reject("size_or_scale")
            continue
        best = None
        for side, f in row["faces"].items():
            if request.get("side") and side != request["side"]:
                continue
            if not f["fill"] or ("solid" in tokens and not face and f["fill"] < 0.94):
                continue
            if face and "patch" not in f:
                continue
            loss = _face_loss(f, color, mats, face)
            if "ring" in tokens or "opening" in tokens:
                loss += 0.65 * f["center"] + 0.2 * max(0, 0.25 - f["fill"])
            if request.get("min_opening_cm"):
                actual = [a * b for a, b in zip(dims, whole[1]["scale"])]
                w, h, _ = values(actual, BASIS[side])
                clear = center_void(f["depth48"], w, h, request["min_opening_cm"])
                if not all(clear):
                    continue
            if image_features:
                from .atlas_sheet import image_distance

                loss += image_distance(f, side, dims, image_features)
            if not face:
                w, h, d = values(dims, BASIS[side])
                loss += 0.05 * (1 - f["fill"]) + 0.025 * (1 - w * h / max(1, w * h, d * w, d * h))
            fits = _surface(row, side, face, cap, request, locked) if face else [whole]
            for cost, fit in fits:
                if best is None or cost + loss < best[0]:
                    best = (cost + loss, side, fit)
        if best is None:
            reject("face_or_limits")
            continue
        cost, side, fit = best
        f = row["faces"][side]
        if not face:
            w, h, _ = values([a * b for a, b in zip(dims, fit["scale"])], BASIS[side])
            fit["center_void_cm"] = rounded(center_void(f["depth48"], w, h, request.get("min_opening_cm")))
        material_match = mats & set(info["finish_hints"])
        cost += 0.44 * len(mats - material_match)
        if shape_matches:
            cost += 0.54 * (1 - sum(shape_matches) / len(shape_matches))
        if like is not None:
            if similarity in ("mixed", "shape"):
                cost += 2 * _similarity(data["rows"][str(like)], row)
            if similarity in ("mixed", "finish"):
                src = data["rows"][str(like)]
                cost += finish_distance(src, row)
            if similarity == "identity":
                a = set(parse(labels()[like]["english"]))
                b = set(parse(info["english"]))
                cost += 1 - len(a & b) / max(1, len(a | b))
        if group and "cluster" not in tokens:
            cost += 0.34
        if meta["category"] == "Destructible":
            cost += 0.10
        if access in {"unknown", "likely_enterable", "enterable"} and not literal:
            cost += 0.15
        if literal:
            primary = set(parse(info["english"]))
            cost += 0.12 * sum(w not in primary for w in roles)
        if color and not f.get("rgb") and not (shape or face or like or literal or explicit):
            continue
        if face:
            patch = _side(row, side, fit["scale"])["patch"]
            fit = {**fit, "patch": patch}
        loss_total = round(cost, 5)
        result = {
            **_native(oid, meta, row),
            "match": "identity" if literal and mode != "form" else "properties",
            "forms": sorted(visible),
            "side": side,
            "fill": f["fill"],
            "rgb": (fit["patch"] if face else f).get("rgb"),
            "fit": fit,
            "warnings": _flags(meta, row, fit["scale"], oid),
            "matched_forms": sorted(set().union(*forms) & visible) if forms else [],
            "matched_finish_hints": sorted(material_match),
            "loss": loss_total,
        }
        (exact if literal and mode != "form" else creative).append(result)
    rank = lambda item: (item["loss"], item["objectId"])
    exact.sort(key=rank)
    creative.sort(key=rank)
    # Preserve the best direct match; reserve an independent form suggestion when useful.
    if mode == "auto" and exact and creative and limit > 1:
        chosen = exact[:1] + creative[:1] + sorted(exact[1:] + creative[1:], key=rank)
    else:
        chosen = exact + creative
    chosen = _diverse(chosen, limit)
    if request.get("expose_cm") is not None:
        for item in chosen:
            row = data["rows"][str(item["objectId"])]
            fit = item["fit"]
            fit["embedding"] = _embedding(row, item["side"], fit["scale"], request["expose_cm"],
                                          request.get("backroom_cm"))
    if request.get("blind"):
        chosen = [
            {
                k: v
                for k, v in r.items()
                if k
                not in {
                    "name",
                    "category",
                    "identity",
                    "english",
                    "recognizable",
                    "finish_hints",
                    "building_access",
                }
            }
            for r in chosen
        ]
        for item in chosen:
            if "patch" in item["fit"]:
                item["fit"]["patch"].pop("material", None)
    return {
        "mode": mode,
        "status": "matched" if chosen else "no_matches",
        "unmatched_terms": sorted(unmatched),
        "identity_matches": len(exact),
        "property_matches": len(creative),
        "excluded": skipped,
        "results": chosen,
        "limit": NOTICE,
        "budget": "per_role" if baseline is not None else "not_checked",
        "copies": request.get("copies", 1),
    }


@lru_cache(maxsize=4800)
def _void_frontier(depth48):
    """Nondominated centred empty boxes, in half-pixels, enclosed along both axes."""
    field = base64.b64decode(depth48)
    if field[24 * 48 + 24] or field[23 * 48 + 23]:
        return ()
    mid = field[24 * 48 : 25 * 48]
    if not (
        any(mid[:24]) and any(mid[24:]) and any(field[24 : 24 * 48 : 48]) and any(field[24 * 48 + 24 :: 48])
    ):
        return ()
    frontier = []
    width = 24
    for offset in range(24):
        for y in (23 - offset, 24 + offset):
            line = field[48 * y : 48 * y + 48]
            while width and any(line[24 - width : 24 + width]):
                width -= 1
        if not width:
            break
        candidate = (width, offset + 1)
        if frontier and frontier[-1][0] == width:
            frontier[-1] = candidate
        else:
            frontier.append(candidate)
    return tuple(frontier)


def center_void(depth48, w, h, minimum=None):
    # The largest-area box can be too wide and short, or too tall and narrow.
    # Return a *single actual witness* fitting both requested dimensions.
    # Unconstrained cards retain their historical largest-area measurement.
    boxes = _void_frontier(depth48)
    if minimum is not None:
        boxes = [(x, y) for x, y in boxes if x*w/24 >= minimum[0] and y*h/24 >= minimum[1]]
    width, height = max(boxes, key=lambda box: box[0]*box[1], default=(0, 0))
    return (width * w / 24, height * h / 24)


def finish_distance(a, b):
    # Six directional colour/contrast features; symmetric nearest-face distance.
    def observed(row):
        return [
            (*v["rgb"], v["contrast"] * 1.5)
            for v in row["faces"].values()
            if "rgb" in v and v["known"] >= 0.3 * v["fill"]
        ]

    aa, bb = observed(a), observed(b)
    if not aa or not bb:
        return 1.0

    def cost(x, y):
        return sum(min(hypot(*(p - q for p, q in zip(v, w))) for w in y) for v in x) / len(x)

    return (cost(aa, bb) + cost(bb, aa)) / 350
