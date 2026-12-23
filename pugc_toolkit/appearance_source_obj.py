"""OBJ per-face diffuse evidence; MTL reads are explicit and never use a network."""
from __future__ import annotations

import math
from pathlib import Path
import shlex

from . import refmesh as mesh
from .appearance_source_models import SurfaceMaterial, SurfaceTexture, srgb_to_linear
from .appearance_source_resources import (
    MAX_IMAGE_BYTES, MAX_MTL_BYTES, MAX_RESOURCES, SurfaceResourceError, digest,
)


def _words(value):
    # POSIX-style quotes cover paths with spaces, while keeping unquoted
    # backslashes literal so resource resolution can refuse foreign path forms.
    reader = shlex.shlex(value, posix=True)
    reader.whitespace_split, reader.commenters, reader.escape = True, "", ""
    return list(reader)


def _map_options(value):
    raw = _words(value)
    # Move through the list by index; each vector option accepts 1 to 3 scalars.
    i, options = 0, {}
    while i < len(raw) and raw[i].startswith("-"):
        op = raw[i].lower()
        i += 1
        if op in options:
            raise SurfaceResourceError("unsupported", "repeated_mtl_map_option")
        if op in {"-o", "-s", "-t"}:
            vector = []
            while i < len(raw) - 1 and len(vector) < 3:
                try:
                    n = float(raw[i])
                except ValueError:
                    break
                if not math.isfinite(n):
                    raise SurfaceResourceError("unsupported", "nonfinite_mtl_map_option")
                vector.append(n)
                i += 1
            if not vector:
                raise SurfaceResourceError("unsupported", "invalid_mtl_map_option")
            default = 1. if op == "-s" else 0.
            options[op] = tuple((vector + [default] * 3)[:2])
            if op == "-t" and any(vector):
                raise SurfaceResourceError("unsupported", "mtl_map_turbulence_not_supported")
        elif op in {"-clamp", "-blendu", "-blendv"}:
            if i >= len(raw) - 1 or raw[i].lower() not in {"on", "off"}:
                raise SurfaceResourceError("unsupported", "invalid_mtl_map_option")
            options[op] = raw[i].lower() == "on"
            if op != "-clamp" and not options[op]:
                raise SurfaceResourceError("unsupported", "mtl_map_blend_override_not_supported")
            i += 1
        else:
            raise SurfaceResourceError("unsupported", "mtl_map_option_not_supported")
    if i == len(raw):
        raise SurfaceResourceError("unknown", "mtl_map_filename_missing")
    return " ".join(raw[i:]), options


def _library(raw, locator, name):
    parsed = {}
    cur = None
    for line in mesh._obj_lines(raw):
        words = line.split(maxsplit=1)
        if not words:
            continue
        op, field = words[0], words[1] if len(words) == 2 else ""
        op = op.casefold()
        field = field.strip()
        if op == "newmtl":
            if not field or len(parsed) >= 4096 or field in parsed:
                raise ValueError("Invalid, duplicate or excessive MTL definitions.")
            cur = {"locator": locator, "library": name}
            parsed[field] = cur
        elif cur is not None and op in {
            "kd", "map_kd", "ka", "ks", "ke", "ns", "ni", "illum", "d", "tr",
            "pr", "pm", "map_pr", "map_pm", "map_d", "bump", "map_bump", "norm", "disp", "refl",
        }:
            if op in cur:
                cur.setdefault("duplicate", set()).add(op)
            cur[op] = field
    return parsed


class ObjAppearance:
    def __init__(self, raw_source, data, path, material_file, resources, color_space):
        self.path, self.resources, self.color_space = path, resources, color_space
        self.uvs = data["_obj_uvs"]
        self.materials, self.notes, self.library = {}, set(), {}
        self.library_read_status = "no_material_library"
        self.explicit_mtl_bytes = None
        if material_file is not None:
            given = Path(material_file)
            if given.suffix.lower() != ".mtl":
                raise ValueError("OBJ material_file must be an explicitly chosen .mtl.")
            raw = mesh._file(given, MAX_MTL_BYTES)
            self.explicit_mtl_bytes = raw
            self.library.update(_library(raw, given.parent, given.name))
            resources.records[("mtl", "explicit_file", given.name)] = {
                "kind": "mtl", "origin": "explicit_file", "name": given.name,
                "sha256": digest(raw), "bytes": len(raw),
            }
            self.library_read_status = "explicit_mtl"
        else:
            names = []
            for line in mesh._obj_lines(raw_source):
                fields = line.split(maxsplit=1)
                if len(fields) == 2 and fields[0] == "mtllib":
                    names.extend(_words(fields[1]))
                if len(names) > min(MAX_RESOURCES, 32):
                    raise ValueError("Too many OBJ material library references; limit 32.")
            if names and resources.root is None:
                self.library_read_status = "mtl_requires_explicit_local_input"
            elif names:
                self.library_read_status = "bundle_mtl"
                for ref in dict.fromkeys(names):
                    self._bundle_mtl(ref)
        if self.library:
            self.notes.add("OBJ diffuse map RGB is interpreted as sRGB; no calibrated OBJ image color space.")
        self.notes.add("OBJ preview uses traditional bottom-left UV; map -s/-o are applied before conversion.")
        if color_space is None:
            self.notes.add("Numeric OBJ Kd transfer is unspecified; supply an explicit linear or sRGB interpretation.")

    def _bundle_mtl(self, ref):
        from .appearance_source_resources import relative_name
        try:
            segments = relative_name(ref)
            if not segments[-1].lower().endswith(".mtl"):
                raise SurfaceResourceError("blocked", "mtl_extension_required")
            raw, _, name = self.resources.local(ref, self.path.parent, kind="mtl", cap=MAX_MTL_BYTES)
            anchor = self.resources.root.joinpath(*name.split("/")[:-1])
            loaded = _library(raw, anchor, name)
        except SurfaceResourceError as err:
            self.notes.add(f"OBJ material library not loaded: {err.reason}")
            return
        except (UnicodeError, ValueError):
            self.notes.add("OBJ material library not loaded: malformed_mtl")
            return
        if len(self.library) + len(loaded) > 4096:
            raise ValueError("More than 4096 OBJ material definitions.")
        for name, material in loaded.items():
            if name in self.library:
                self.library[name] = {"duplicate": {"newmtl"}}
            else:
                self.library[name] = material

    def material(self, name):
        id_ = "obj:" + name
        if id_ in self.materials:
            return self.materials[id_]
        md = self.library.get(name)
        status, reason, factor, texture, alpha = "unknown", None, None, None, None
        uv = ((0., 0.), (1., 1.), 0.)
        hints = {"material_library_status": self.library_read_status}
        try:
            if md is None:
                raise SurfaceResourceError("unknown", "mtl_material_unavailable" if name else "no_material_assigned")
            if md.get("duplicate"):
                raise SurfaceResourceError("unsupported", "duplicate_mtl_declaration")
            hints["material_library"] = md["library"]
            for i in ("ka", "ks", "ke", "ns", "ni", "illum", "pr", "pm"):
                if i in md:
                    hints["mtl_" + i] = md[i][:240]
            for i in ("map_pr", "map_pm", "map_d", "bump", "map_bump", "norm", "disp", "refl"):
                if i in md:
                    hints["mtl_" + i] = {"status": "declared_not_sampled"}
            dissolve = _opacity(md)
            alpha = None if "map_d" in md else ("BLEND" if dissolve < 1 else "OPAQUE")
            if alpha is None:
                hints["alpha_status"] = "unknown_unread_opacity_map"
            if "map_kd" in md:
                try:
                    name_, ops = _map_options(md["map_kd"])
                    uv = (ops.get("-o", (0., 0.)), ops.get("-s", (1., 1.)), 0.0)
                    raw, origin, resource_name = self.resources.local(name_, md["locator"], kind="image",
                                                                     cap=MAX_IMAGE_BYTES)
                    image = self.resources.decode(raw, origin, resource_name)
                    wrap = "clamp" if ops.get("-clamp") else "repeat"
                    texture = SurfaceTexture(image.rgba, image.sha256, image.origin, image.name,
                                             wrap, wrap, "linear")
                    hints["base_color_texture_encoding"] = "sRGB RGB (OBJ image assumption); linear alpha"
                    if (image.rgba[:, :, 3] < 255).any():
                        hints["embedded_image_alpha_present"] = True
                        if alpha == "BLEND":
                            alpha = None
                            hints["alpha_status"] = "unknown_mtl_embedded_alpha_with_dissolve"
                except SurfaceResourceError as err:
                    hints["resource_status"] = err.status
                    reason = err.reason
                    status = "unsupported" if err.status == "unsupported" else "unknown"
            if "kd" in md:
                try:
                    rgb = mesh._numbers(md["kd"].split(), 3)
                except (ValueError, TypeError):
                    raise SurfaceResourceError("unsupported", "invalid_or_non_rgb_mtl_kd") from None
                if not all(0 <= c <= 1 for c in rgb):
                    raise SurfaceResourceError("unsupported", "mtl_kd_outside_unit_range")
                hints["mtl_kd_rgb"] = rgb
                hints["mtl_kd_color_space"] = self.color_space or "unknown_unspecified"
                if self.color_space is None and reason is None:
                    raise SurfaceResourceError("unknown", "mtl_kd_color_space_not_selected")
                if self.color_space is not None:
                    if self.color_space == "srgb":
                        rgb = tuple(srgb_to_linear(c) for c in rgb)
                    factor = (*rgb, dissolve)
            elif "map_kd" in md:
                factor = (1., 1., 1., dissolve)
                hints["mtl_kd_assumption"] = "no numeric Kd authored; texture-only with neutral multiplier"
            elif reason is None:
                raise SurfaceResourceError("unknown", "no_diffuse_evidence")
            if reason is None:
                status = "textured" if texture is not None else "factor_only"
        except SurfaceResourceError as err:
            reason = err.reason
            status = "unsupported" if err.status == "unsupported" else "unknown"
        except (ValueError, TypeError, OverflowError):
            status, reason = "unsupported", "invalid_mtl_metadata"
        mat = SurfaceMaterial(id_, name or "(unassigned OBJ material)", status, factor, texture,
                              alpha, None, None, reason, hints, 0, uv)
        self.materials[id_] = mat
        return mat


def _opacity(md):
    d = float(md["d"]) if "d" in md else None
    tr = 1 - float(md["tr"]) if "tr" in md else None
    if any(not math.isfinite(x) or not 0 <= x <= 1 for x in (d, tr) if x is not None):
        raise SurfaceResourceError("unsupported", "invalid_mtl_opacity")
    if d is not None and tr is not None and not math.isclose(d, tr, abs_tol=1e-6):
        raise SurfaceResourceError("unsupported", "conflicting_mtl_opacity")
    return d if d is not None else tr if tr is not None else 1.
