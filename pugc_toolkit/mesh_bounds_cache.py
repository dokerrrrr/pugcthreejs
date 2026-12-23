"""Reuse measured game-space bounds for an unchanged mesh archive."""
import json

from .resources import user_cache_dir
from .ugc_storage import PublicationError, atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import finite

SCHEMA = 1
FIELDS = ("dimensions", "bounds_min", "bounds_max", "materials")


def _cache_path(digest, basis):
    name = digest if basis == "game" else f"{digest}-{basis}"
    return user_cache_dir() / "mesh-bounds" / f"{name}.json"


def _read(path, digest):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if (not isinstance(value, dict) or value.get("schema") != SCHEMA
            or value.get("mesh_sha256") != digest or not isinstance(value.get("meshes"), dict)):
        return {}
    return value["meshes"]


def _valid(summary):
    if not isinstance(summary, dict) or summary.keys() != set(FIELDS):
        return False
    for field in FIELDS[:3]:
        values = summary[field]
        if not isinstance(values, list) or len(values) != 3 or not all(map(finite, values)):
            return False
    materials = summary["materials"]
    return (all(size >= 0 for size in summary["dimensions"])
            and all(lo <= hi for lo, hi in zip(summary["bounds_min"], summary["bounds_max"], strict=True))
            and isinstance(materials, list) and all(isinstance(name, str) for name in materials))


def _publish(path, archive, digest, pending):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        (path,) = output_paths((path,), inputs=(archive,))
        with lock_outputs((path,)):
            latest = {key: summary for key, summary in _read(path, digest).items() if _valid(summary)}
            latest.update(pending)
            atomic_write(path, json_bytes({"schema": SCHEMA, "mesh_sha256": digest, "meshes": latest}))
    except (OSError, PublicationError):
        # Cache writes are optional. The measured results are already available.
        return


def mesh_summaries(library, object_ids, *, with_digest=False):
    if not object_ids and not with_digest:
        return {}
    with library.archive_snapshot() as digest:
        path = _cache_path(digest, library.coordinate_basis)
        cached = _read(path, digest)
        result, pending = {}, {}
        for object_id in object_ids:
            key = str(object_id)
            summary = cached.get(key)
            if not _valid(summary):
                measured, _ = library.load(object_id, 1)
                summary = {field: measured[field] for field in FIELDS}
                if _valid(summary):
                    pending[key] = summary
            result[object_id] = summary
    if pending:
        _publish(path, library.zip_path, digest, pending)
    return (result, digest) if with_digest else result
