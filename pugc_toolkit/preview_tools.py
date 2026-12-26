"""Reproducible framing and render profiles for Three.js previews."""
from math import radians, tan
import re

import numpy as np

from .camera_motion import camera_record
from .game_space import view_to_game
from .scene import corners, instance_bounds
from .triangle_index import TriangleIndex, intersects
from .ugc_geometry import apply_matrix
from .ugc_validation import finite

VIEWS = {
    "iso": (.85, .64, 1),
    "top": (0, 1, 0),
    "side": (1, 0, 0),
    "approach": (.85, .17, 1),
}
STYLES = ("diagnostic", "material-check", "presentation")


def render_profile(style, settings=None):
    settings = {} if settings is None else settings
    allowed = {"style", "exposure", "sun_azimuth_deg", "sun_elevation_deg", "sun_intensity", "shadows",
               "fog_cm", "water_color", "background_color"}
    if not isinstance(settings, dict) or settings.keys() - allowed:
        raise ValueError("Unknown render profile fields.")
    profile = {"style": style, **settings}
    if profile["style"] not in STYLES:
        raise ValueError("Expected diagnostic, material-check or presentation style.")
    for field, lower, upper in (("exposure", .01, 10), ("sun_azimuth_deg", -360, 360),
                                ("sun_elevation_deg", 0, 90), ("sun_intensity", 0, 20)):
        if field in profile and (not finite(profile[field]) or not lower <= profile[field] <= upper):
            raise ValueError(f"Render profile {field} must be between {lower} and {upper}.")
    if "shadows" in profile and type(profile["shadows"]) is not bool:
        raise ValueError("Render profile shadows must be a boolean.")
    fog = profile.get("fog_cm")
    if fog is not None and (not isinstance(fog, list) or len(fog) != 2 or not all(map(finite, fog))
                            or not 0 <= fog[0] < fog[1]):
        raise ValueError("Render profile fog_cm expects two increasing distances.")
    background=profile.get("background_color")
    if background is not None and (not isinstance(background,str) or not re.fullmatch(r"#[0-9a-fA-F]{6}",background)):raise ValueError("Use a simple RGB background color.")
    water = profile.get("water_color")
    if water is not None and (not isinstance(water, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", water)):
        raise ValueError("Render profile water_color expects a six-digit hex color.")
    return profile


def framing_bounds(scene, ids, frame):
    rows = scene.manifest["instances"]
    selected = [row for row in rows if ids is None or row["id"] in ids]
    bounds = None if frame == "island" else instance_bounds(scene.manifest, selected)
    environment = scene.manifest["environment"]
    if environment and (frame in {"island", "all"} or (bounds is None and ids is None)):
        x0, y0, x1, y1 = environment["island_bounds_m"]
        low, high = environment["island_z_range_m"]
        island = [[x0, low, y0], [x1, high, y1]]
        bounds = np.asarray(island) if bounds is None else [np.minimum(island[0], bounds[0]),
                                                          np.maximum(island[1], bounds[1])]
    if bounds is None:
        if ids is not None or frame == "island":
            raise ValueError("No geometry is available for the requested frame.")
        bounds = [[-8, -2, -8], [8, 4, 8]]
    return np.asarray(bounds, dtype=float)


def _fit_pose(bounds, direction, size, margin, *, perspective):
    center = bounds.mean(axis=0)
    points = corners(*bounds) - center
    back = np.asarray(direction, dtype=float)
    back /= np.linalg.norm(back)
    axis = [0, 0, -1] if abs(back[1]) > .999 else [0, 1, 0]
    right = np.cross(axis, back)
    right /= np.linalg.norm(right)
    up = np.cross(back, right)
    aspect = size[0] / size[1]
    fraction = 1 - 2 * margin
    screen = np.maximum(abs(points @ up), abs(points @ right) / aspect)
    depth = points @ back
    if perspective:
        distance = max(1., float(np.max(depth + screen / (tan(radians(25)) * fraction)))) + .1
        projection = {"fov_deg": 50}
    else:
        distance = max(10., float(np.ptp(depth)) * 2)
        projection = {"ortho_height_cm": max(20., 200 * float(max(screen)) / fraction)}
    eye = center + distance * back
    return {"eye_cm": list(view_to_game(eye)), "target_cm": list(view_to_game(center)), **projection,
            "clip_cm": [1., max(10000., 100 * (distance - float(min(depth)) + 5))]}


def fitted_camera(scene, preset, size, ids, frame, margin):
    bounds = framing_bounds(scene, ids, frame)
    directions = [VIEWS[preset]]
    if preset == "approach" and ids:
        directions.extend([(-.85, .17, 1), (.85, .17, -1), (-.85, .17, -1), VIEWS["iso"]])
    indices = {}
    for direction in directions:
        pose = _fit_pose(bounds, direction, size, margin, perspective=preset == "approach")
        record, settings = camera_record(pose, size)
        if len(directions) == 1 or not sight_obstruction(scene, record, bounds.mean(axis=0), set(ids), indices):
            break
    return record, settings, bounds


def sight_obstruction(scene, camera, target, excluded, indices=None):
    indices = {} if indices is None else indices
    eye = np.asarray(camera["matrix"])[:3, 3]
    direction = target - eye
    distance = np.linalg.norm(direction)
    if not distance:
        return None
    closest, limit = None, distance
    for item in scene.manifest["instances"]:
        key = item["model"]
        if key is None or item["id"] in excluded:
            continue
        model = scene.models[key]
        transform = np.asarray(item["matrix"])
        bounds = apply_matrix(corners(*model.asset["bounds"]), transform)
        if not intersects(eye, direction / distance, bounds.min(0), bounds.max(0), limit):
            continue
        local_eye, local_target = apply_matrix(np.vstack((eye, target)), np.linalg.inv(transform))
        if key not in indices:
            indices[key] = TriangleIndex(model.vertices, model.triangles)
        local_direction = local_target - local_eye
        factor = np.linalg.norm(local_direction) / distance
        _, _, face, local_distance = indices[key].ray_cast(local_eye, local_direction, limit * factor)
        if face is not None:
            closest = {"instance_id": item["id"], "object_id": item["objectId"],
                       "distance_cm": float(local_distance / factor * 100)}
            limit = local_distance / factor
    return closest


def camera_review(scene, camera, selected):
    view = np.linalg.inv(np.asarray(camera["matrix"]))
    left, right, bottom, top, near, far = camera["planes"]
    cropped, outside, eye_overlap, bounds = [], [], [], {}
    for item in scene.manifest["instances"]:
        key, id_ = item["model"], item["id"]
        if key is None or (selected is not None and id_ not in selected):
            continue
        model = scene.models[key].asset
        transform = np.asarray(item["matrix"])
        local_eye = apply_matrix(np.asarray(camera["matrix"])[:3, 3].reshape(1, 3), np.linalg.inv(transform))[0]
        if np.all((local_eye > model["bounds"][0]) & (local_eye < model["bounds"][1])):
            eye_overlap.append(id_)
        xyz = apply_matrix(corners(*model["bounds"]), view @ transform)
        depth = -xyz[:, 2]
        if np.all(depth < near) or np.all(depth > far):
            outside.append(id_)
            continue
        screen = xyz[:, :2] if camera["type"] == "ORTHO" else xyz[:, :2] * (near / np.maximum(depth, near))[:, None]
        ndc = (screen - [left, bottom]) * 2 / [right - left, top - bottom] - 1
        lo, hi = ndc.min(0), ndc.max(0)
        bounds[id_] = [lo.tolist(), hi.tolist()]
        if np.any((lo > 1) | (hi < -1)):
            outside.append(id_)
        elif np.any((lo < -1) | (hi > 1)) or np.any((depth < near) | (depth > far)):
            cropped.append(id_)
    return {"projected_bounds_ndc": bounds, "outside_frame": outside, "cropped": cropped,
            "eye_overlaps_bounds": eye_overlap}
