"""Validate addressed joints without requiring the optional geometry stack."""
from .source_ref import is_sha256
from .ugc_validation import finite

FACES = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")


def vector(value, count=3):
    return isinstance(value, list) and len(value) == count and all(map(finite, value))


def selector_error(value, *, addressed):
    if not isinstance(value, dict):
        return "Expected a face or local point selector."
    keys = set(value) - ({"id"} if addressed else set())
    if addressed and (not isinstance(value.get("id"), str) or not value["id"]):
        return "Expected one already placed instance ID."
    if keys == {"face"}:
        if value["face"] not in FACES:
            return "Expected one signed local axis: +X, -X, +Y, -Y, +Z or -Z."
    elif keys in ({"point_cm"}, {"point_cm", "normal"}):
        if not vector(value["point_cm"]):
            return "Expected one finite local XYZ point in centimetres."
        if "normal" in keys and (not vector(value["normal"]) or not any(value["normal"])):
            return "Expected a finite, nonzero local normal."
    else:
        return "Choose exactly one face or point_cm (the latter can have a normal)."
    return None


def oriented(value):
    return "face" in value or "normal" in value


def digest_valid(value):
    return is_sha256(value) and value == value.lower()
