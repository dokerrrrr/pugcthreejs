"""Baked native underside risk labels. The client-side material setting is unknown."""
from collections import Counter
from functools import lru_cache
import gzip
from hashlib import sha256
import json

from .resources import CATALOG, PROFILE

FLAGGED = {"open", "partial"}
REVIEWS = {"review_material", "review_trace", "review"}
TEXT = {
    "open": ("Нет нижней поверхности («нет нижней текстуры»). В одностороннем режиме модель видна насквозь строго снизу: внутренние стороны внешних полигонов не отрисовываются.",
             "Open underside (often called a missing bottom texture). In a single-sided renderer the model is see-through from directly below: the inside faces of the exterior polygons are not drawn."),
    "partial": ("Снизу есть незакрытый участок. В одностороннем режиме в этом месте виден фон насквозь: внутренние стороны полигонов не отрисовываются. Это не значит, что пропадает вся модель.",
                "There is an open region underneath. In a single-sided renderer the background shows through there because polygon backs are not drawn. This does not imply that the entire model disappears."),
    "review_material": ("Потеря покрытия затрагивает растительность, вырезной материал или зависит преимущественно от материала без подтверждённой цветовой привязки. Двусторонность материала в игре неизвестна; не отмечено как открытое дно.",
                        "The coverage loss involves vegetation, a cutout material, or predominantly unverified base-colour bindings. Game material sidedness is unknown; not flagged as an open bottom."),
    "review_trace": ("Расхождение слишком мало, узко или нестабильно между разрешениями. Не отмечено как открытое дно.",
                     "The change is too small, thin or unstable across sample resolutions. Not flagged as an open bottom."),
    "review": ("Недостаточно надёжных отсчётов строго снизу.", "Too few reliable samples from directly below."),
    "oblique_only": ("Строго снизу потери не обнаружено; есть сквозной участок при взгляде снизу под углом. Это может быть боковая сторона.",
                     "No direct-bottom loss detected; an oblique lower view reveals an open region. This can be a side surface."),
    "no_axial_loss": ("При проверке строго снизу новой сквозной области не обнаружено. Это не гарантия герметичности.",
                      "No newly see-through region detected when sampled directly from below. This is not a watertightness guarantee."),
    "excluded": ("Дом или отдельная постройка: нижняя поверхность не проверялась.", "Building or standalone structure: underside not audited."),
}
FILTERS = ("all", "flagged", "eligible", "review_required", *TEXT)
SCOPE = ("Local upright −Z; native render triangles, not collision. Compare occupied double-sided pixels to single-sided "
         "geometry; ignore pre-existing gaps and alpha-only loss. Stock preview is double-sided. Game client and "
         "native game material sidedness are not verified.")
SOURCE = CATALOG / "atlas" / "undersides.json.gz"


@lru_cache(maxsize=1)
def data():
    body = json.loads(gzip.decompress(SOURCE.read_bytes()))
    raw = PROFILE.read_bytes()
    profile = json.loads(raw)
    props = {k for k, v in profile["objects"].items() if v["type"] == "Prop"}
    pack = json.loads((CATALOG / "pack_contents.json").read_bytes())
    if (body["schema"] != 1 or body["profile_sha256"] != sha256(raw).hexdigest()
            or body["mesh_sha256"] != pack["models_zip_sha256"] or body["texture_sha256"] != pack["textures_zip_sha256"]
            or body["rows"].keys() != props or any(r["status"] not in TEXT for r in body["rows"].values())):
        raise ValueError("Underside audit and active native catalogue disagree. Rebuild with tools/build_underside_atlas.py.")
    return body, profile


def matches(status, selection):
    if selection not in FILTERS:
        raise ValueError("Unknown underside status; use one of: " + ", ".join(FILTERS))
    return (selection == "all" or selection == status or (selection == "flagged" and status in FLAGGED)
            or (selection == "eligible" and status != "excluded") or (selection == "review_required" and status in REVIEWS))


def brief(oid, *, detail=False):
    row = data()[0]["rows"][str(oid)]
    status = row["status"]
    result = {"status": status, "flagged": status in FLAGGED}
    if status != "excluded":
        result["geometric_loss_fraction_from_below"] = row["views"]["bottom"]["fraction"]
    if detail or status in FLAGGED:
        result.update(note_ru=TEXT[status][0], note_en=TEXT[status][1])
    if detail:
        result.update(scope_reason=row["scope_reason"], game_client_verified=False,
                      stock_preview_double_sided=True)
        if "views" in row:
            result.update({k: row[k] for k in ("up_area_m2", "down_area_m2", "views", "pairs")})
    return result


def native_asset(oid, profile, card, profiles):
    # An author can supply an unrelated custom profile with native-looking numeric IDs.
    if not profile or card.get("type") != "Prop":
        return None
    body, canonical = data()
    key = str(oid)
    if (profile.get("revision") != canonical["revision"] or profile.get("id") != canonical["id"]
            or key not in body["rows"] or profiles.get(key) != canonical["objects"][key]):
        return None
    return brief(oid)


def summary():
    rows = data()[0]["rows"]
    counts = Counter(r["status"] for r in rows.values())
    return {"props": len(rows), "eligible": len(rows)-counts["excluded"], "flagged": sum(counts[s] for s in FLAGGED),
            "counts": dict(sorted(counts.items())), "scope": SCOPE,
            "list": "pugc --agent atlas undersides --status flagged --limit 100"}


def inventory(selection="flagged", *, offset=0, limit=100):
    from .prop_atlas import labels
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("Use offset >= 0 and a limit from 1 to 1000.")
    body, profile = data()
    selected = sorted((int(k) for k, r in body["rows"].items() if matches(r["status"], selection)))
    items = []
    for oid in selected[offset:offset+limit]:
        key = str(oid)
        items.append({"objectId": oid, "name": profile["objects"][key]["name"], "identity": labels()[oid]["identity"],
                      **brief(oid), "scope_reason": body["rows"][key]["scope_reason"]})
    return {"status_filter": selection, "total": len(selected), "items": items,
            "next_offset": offset+limit if offset+limit < len(selected) else None,
            "scope": SCOPE, "game_client_verified": False}
