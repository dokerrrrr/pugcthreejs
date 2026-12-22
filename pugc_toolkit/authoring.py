"""Trusted, local Python helpers that emit ordinary compose recipe JSON.

Import this in your own Python process. Toolkit commands never import or run
an authoring program. This is not a Python sandbox or a second map backend.
"""
from copy import deepcopy
import json
from math import prod

from .batch_edit import MAX_GENERATED_PLACEMENTS, _array_axes, parse_assemblies, parse_request
from .game_space import SPACE
from .scene_ir import SCENE
from .source_ref import is_sha256
from .ugc_validation import finite
from .verify_map import parse_checks

MAX_ROWS = 10_000
MAX_RECIPE_BYTES = 4 * 1024 * 1024
MAX_DEPTH = 64


def _json_value(value, location, depth=0):
    """Reject lossy JSON coercion and non-finite data, reporting the authored location."""
    if depth > MAX_DEPTH:
        raise ValueError(f"{location}: JSON exceeds {MAX_DEPTH} nested levels.")
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError(f"{location}: JSON object keys must be strings.")
            _json_value(item, f"{location}.{key}", depth + 1)
    elif type(value) is list:
        for index, item in enumerate(value):
            _json_value(item, f"{location}[{index}]", depth + 1)
    elif value is not None and type(value) not in {str, bool} and not (
            type(value) in {int, float} and finite(value)):
        raise ValueError(f"{location}: expected a JSON value with finite numbers.")


def _vector(value, name, key, *, positive=False):
    if (not isinstance(value, (tuple, list)) or len(value) != 3 or not all(map(finite, value))
            or (positive and any(x <= 0 for x in value))):
        kind = "positive and finite" if positive else "finite"
        raise ValueError(f"{key!r}.{name}: expected three {kind} numbers.")
    return list(value)


class Recipe:
    """Ordered commands for one specific base, with stable caller-chosen placement IDs."""

    def __init__(self, base_sha256):
        if not is_sha256(base_sha256):
            raise ValueError("base_sha256: use the revision from init, inspect or scene-ir read.")
        self._revision = base_sha256.lower()
        self._operations = []
        self._checks = []
        self._assemblies = {}
        self._added = set()

    @classmethod
    def from_scene(cls, scene):
        """Bind to a native scene-ir read snapshot without changing or copying its placements."""
        if not isinstance(scene, dict) or scene.get("schema") != SCENE or scene.get("coordinate_space") != SPACE:
            raise ValueError(f"Expected a {SCENE} snapshot in {SPACE}.")
        return cls(scene.get("project_sha256"))

    def add(self, key, object_id, at_cm, *, assembly, yaw_deg=None, scale=None):
        """Place a native object: game XYZ centimetres, yaw degrees about +Z."""
        if not isinstance(key, str) or not key or type(object_id) is not int:
            raise ValueError(f"{key!r}: a nonempty key and integer object_id are required.")
        if not isinstance(assembly, str) or not assembly:
            raise ValueError(f"{key!r}.assembly: use a nonempty name.")
        fields = {"objectId": object_id, "at_cm": _vector(at_cm, "at_cm", key), "assembly": assembly}
        if yaw_deg is not None:
            if not finite(yaw_deg):
                raise ValueError(f"{key!r}.yaw_deg: expected finite angle in degrees.")
            fields["yaw_deg"] = yaw_deg
        if scale is not None:
            fields["scale"] = _vector(scale, "scale", key, positive=True)
        self.native({"op": "add", "id": key, "fields": fields})

    def native(self, operation):
        """Append a native operation exactly, including fields not wrapped by this helper."""
        loc = f"operations[{len(self._operations)}]"
        if len(self._operations) >= MAX_ROWS:
            raise ValueError(f"{loc}: at most {MAX_ROWS} operations per recipe.")
        if type(operation) is not dict or type(operation.get("op")) is not str or not operation["op"]:
            raise ValueError(f"{loc}: expected a native operation with op.")
        _json_value(operation, loc, 2)
        kind, key = operation["op"], operation.get("id")
        if (kind in {"add", "place_relative"} or "id" in operation) and (not isinstance(key, str) or not key):
            raise ValueError(f"{loc}.id: expected a nonempty stable placement ID.")
        if kind in {"add", "place_relative"} and key in self._added:
            raise ValueError(f"{loc}.id: duplicate placement {key!r}.")
        if kind in {"add", "place_relative"}:
            self._added.add(key)
        elif kind == "delete":
            self._added.discard(key)
        self._operations.append(deepcopy(operation))

    def assembly(self, name, parts):
        """Add a native named assembly definition, without expanding it."""
        if not isinstance(name, str) or not name or name in self._assemblies:
            raise ValueError(f"assemblies[{name!r}]: use a unique nonempty name.")
        _json_value(parts, f"assemblies[{name!r}]", 2)
        self._assemblies[name] = deepcopy(parts)

    def check(self, check):
        """Append a native verification check. Execution remains in compose/verify."""
        loc = f"checks[{len(self._checks)}]"
        if len(self._checks) >= MAX_ROWS:
            raise ValueError(f"{loc}: at most {MAX_ROWS} checks per recipe.")
        _json_value(check, loc, 2)
        self._checks.append(deepcopy(check))

    def to_json(self):
        """Materialize bounded JSON with no file writes; pass it to standard compose."""
        request = {"schema": 1, "base_sha256": self._revision, "operations": self._operations}
        generated = 0
        if self._assemblies:
            if sum(len(parts) for parts in self._assemblies.values() if isinstance(parts, list)) > MAX_ROWS:
                raise ValueError(f"assemblies: define at most {MAX_ROWS} parts total.")
            parse_assemblies(self._assemblies, None)
        for index, operation in enumerate(self._operations):
            if operation["op"] == "array":
                axes = _array_axes(operation, None, f"operations[{index}]")
                generated += prod(axis["count"] for axis in axes)
            elif operation["op"] == "place_assembly":
                assembly = operation.get("assembly")
                if type(assembly) is not str or assembly not in self._assemblies:
                    raise ValueError(f"operations[{index}].assembly: reference a named assembly.")
                generated += len(self._assemblies[assembly])
            if generated > MAX_GENERATED_PLACEMENTS:
                raise ValueError(f"operations[{index}]: at most {MAX_GENERATED_PLACEMENTS} generated placements.")
        parse_request(request, None)
        if self._assemblies:
            request["assemblies"] = self._assemblies
        if self._checks:
            parse_checks(self._checks, None)
            request["checks"] = self._checks
        encoded = json.dumps(request, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
        if len(encoded.encode("utf-8")) > MAX_RECIPE_BYTES:
            raise ValueError(f"Recipe exceeds {MAX_RECIPE_BYTES} UTF-8 bytes.")
        return encoded
