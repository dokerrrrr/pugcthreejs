"""glTF 2.0 base color, attribute and PBR declaration adapter."""
from __future__ import annotations

import base64
import binascii
from dataclasses import replace
import math

from . import refmesh as mesh
from .appearance_source_models import SurfaceMaterial, SurfaceTexture
from .appearance_source_resources import (
    IMAGE_MIMES, MAX_IMAGE_BYTES, SurfaceResourceError,
)

# These extensions can affect appearance, but do not replace core geometry.
VISUAL_EXTENSIONS = {
    "KHR_texture_transform", "KHR_materials_unlit", "KHR_materials_pbrSpecularGlossiness",
    "KHR_materials_clearcoat", "KHR_materials_sheen", "KHR_materials_specular",
    "KHR_materials_transmission", "KHR_materials_volume", "KHR_materials_ior",
    "KHR_materials_iridescence", "KHR_materials_anisotropy", "KHR_materials_dispersion",
    "KHR_materials_emissive_strength", "KHR_materials_variants", "KHR_texture_basisu",
    "EXT_texture_webp", "MSFT_texture_dds", "EXT_texture_avif",
}
ALTERNATE_TEXTURES = (
    "KHR_texture_basisu", "EXT_texture_avif", "MSFT_texture_dds", "EXT_texture_webp"
)
WRAPS = {10497: "repeat", 33071: "clamp", 33648: "mirror"}
MINS = {9728, 9729, 9984, 9985, 9986, 9987}
MAGS = {9728, 9729}


def _unit_number(value):
    if type(value) not in {int, float} or not 0 <= value <= 1:
        raise ValueError("Expected finite glTF scalar in [0,1].")
    return float(value)


def _index_hint(value):
    return value if type(value) is int and value >= 0 else None


class GltfAppearance:
    def __init__(self, data, path, resources):
        self.g = data["_gltf_parser"]
        self.doc = self.g.doc
        self.path, self.resources = path, resources
        self.materials, self.attr_cache, self.image_refs = {}, {}, {}
        self.attribute_budget = 4_500_000
        self.notes = set()

    def material(self, key):
        key_str = "gltf:default" if key is None else f"gltf:{key}"
        if key_str in self.materials:
            return self.materials[key_str]
        source = {} if key is None else mesh._at(self.doc.get("materials", []), key, "material")
        label = "(glTF default material)" if key is None else mesh._named(source.get("name"), f"material_{key}")
        pbr = source.get("pbrMetallicRoughness", {})
        hints = {"base_color_space": "linear-srgb material/vertex factors; sRGB image RGB; linear alpha",
                 "shading_model": "glTF metallic-roughness (declarations only)",
                 "source_material_index": key}
        status, reason, factor, texture, alpha, cutoff, double, slot = "factor_only", None, None, None, None, None, None, 0
        uv = ((0., 0.), (1., 1.), 0.)
        try:
            ext = source.get("extensions", {})
            if not isinstance(ext, dict):
                raise ValueError("Invalid glTF material extension table.")
            factor = tuple(_unit_number(x) for x in mesh._json_numbers(pbr.get("baseColorFactor", [1, 1, 1, 1]), 4))
            alpha = source.get("alphaMode", "OPAQUE")
            if alpha not in {"OPAQUE", "MASK", "BLEND"}:
                raise ValueError("Invalid glTF alphaMode.")
            double = source.get("doubleSided", False)
            if type(double) is not bool:
                raise ValueError("Invalid glTF doubleSided.")
            if alpha == "MASK":
                cutoff = source.get("alphaCutoff", 0.5)
                if type(cutoff) not in {int, float} or not (math.isfinite(cutoff) and cutoff >= 0):
                    raise ValueError("Invalid glTF alphaCutoff.")
                cutoff = float(cutoff)
            hints["metallic_factor"] = _unit_number(pbr.get("metallicFactor", 1))
            hints["roughness_factor"] = _unit_number(pbr.get("roughnessFactor", 1))
            hints["emissive_factor_linear"] = tuple(
                _unit_number(x) for x in mesh._json_numbers(source.get("emissiveFactor", [0, 0, 0]), 3)
            )
            if "KHR_materials_unlit" in ext:
                hints["shading_model"] = "KHR_materials_unlit"
            hints["material_extensions"] = sorted(ext)
            hints["shading_extensions_not_evaluated"] = sorted(set(ext) - {"KHR_materials_unlit"})
            for field in ("metallicRoughnessTexture", "normalTexture", "occlusionTexture", "emissiveTexture"):
                hint = (pbr if field == "metallicRoughnessTexture" else source).get(field)
                if isinstance(hint, dict):
                    hints[field] = {
                        "status": "declared_not_sampled",
                        "index": _index_hint(hint.get("index")),
                        "tex_coord": _index_hint(hint.get("texCoord", 0)),
                    }
                    if field in {"normalTexture", "occlusionTexture"}:
                        param = "scale" if field == "normalTexture" else "strength"
                        value = hint.get(param, 1)
                        if type(value) in (int, float) and math.isfinite(value):
                            hints[field][param] = value
            if "KHR_materials_pbrSpecularGlossiness" in ext:
                hints["shading_model"] = "KHR_materials_pbrSpecularGlossiness (unsupported)"
                raise SurfaceResourceError("unsupported", "noncore_glTF_diffuse_model")
            if "baseColorTexture" in pbr:
                info = pbr["baseColorTexture"]
                slot = mesh._integer(info.get("texCoord", 0), "texCoord")
                trans = info.get("extensions", {})
                unknown = sorted(set(trans) - {"KHR_texture_transform"})
                if unknown:
                    hints["base_color_texture_extensions"] = unknown
                    raise SurfaceResourceError("unsupported", "unknown_base_color_texture_transform")
                if "KHR_texture_transform" in trans:
                    tf = trans["KHR_texture_transform"]
                    slot = mesh._integer(tf.get("texCoord", slot), "transform texCoord")
                    offset = mesh._json_numbers(tf.get("offset", [0, 0]), 2)
                    scale = mesh._json_numbers(tf.get("scale", [1, 1]), 2)
                    rotation = mesh._json_numbers([tf.get("rotation", 0)], 1)[0]
                    uv = (offset, scale, rotation)
                texture_index = mesh._integer(info["index"], "base color texture index")
                hints["base_color_texture_index"] = texture_index
                texture = self.texture(texture_index, hints)
                status = "textured"
        except SurfaceResourceError as exc:
            status = "unsupported" if exc.status == "unsupported" else "unknown"
            reason = exc.reason
            hints["resource_status"] = exc.status
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            status, reason = "unknown", "invalid_material_metadata"
        mat = SurfaceMaterial(key_str, label, status, factor, texture, alpha, cutoff,
                              double, reason, hints, slot, uv)
        self.materials[key_str] = mat
        return mat

    def texture(self, i, hints):
        tex = mesh._at(self.doc.get("textures", []), i, "base color texture")
        extensions = tex.get("extensions", {})
        required = set(self.doc.get("extensionsRequired", []))
        core_image = tex.get("source")
        use_alt = None
        alternatives = [x for x in ALTERNATE_TEXTURES if x in extensions]
        for alt in alternatives:
            if alt in required or core_image is None:
                if alt != "EXT_texture_webp":
                    hints["texture_extension"] = alt
                    raise SurfaceResourceError("unsupported", "compressed_or_alternate_texture_encoding")
                use_alt = alt
                break
        if use_alt:
            idx = extensions[use_alt]["source"]
            hints["texture_extension"] = use_alt
        else:
            idx = core_image
            if alternatives:
                hints["texture_variant_not_used"] = alternatives
        if idx is None:
            raise SurfaceResourceError("unsupported", "texture_has_no_supported_image_source")
        hints["image_index"] = idx
        img = self.image(idx, webp=use_alt == "EXT_texture_webp")
        sampler = (mesh._at(self.doc.get("samplers", []), tex["sampler"], "sampler")
                   if "sampler" in tex else {})
        s, t = sampler.get("wrapS", 10497), sampler.get("wrapT", 10497)
        min_, mag = sampler.get("minFilter"), sampler.get("magFilter")
        if s not in WRAPS or t not in WRAPS or (min_ is not None and min_ not in MINS) or (mag is not None and mag not in MAGS):
            raise SurfaceResourceError("unsupported", "invalid_sampler")
        filt = "nearest" if mag == 9728 else "linear"
        hints["texture_filter_preview"] = "level-0 magnification; no derivative/mipmap selection"
        return SurfaceTexture(img.rgba, img.sha256, img.origin, img.name, WRAPS[s], WRAPS[t], filt, min_, mag)

    def image(self, i, *, webp):
        key = (i, webp)
        if key in self.image_refs:
            got = self.image_refs[key]
            if isinstance(got, SurfaceResourceError):
                raise got
            return got
        try:
            img = self._image(i, webp=webp)
        except SurfaceResourceError as exc:
            self.image_refs[key] = exc
            raise
        self.image_refs[key] = img
        return img

    def _image(self, i, *, webp):
        img = mesh._at(self.doc.get("images", []), i, "image")
        allowed = {"WEBP"} if webp else {"PNG", "JPEG"}
        name = f"glTF image {i}"
        expected = IMAGE_MIMES.get(img.get("mimeType"))
        if img.get("mimeType") is not None and expected not in allowed:
            raise SurfaceResourceError("unsupported", "unsupported_texture_media_type")
        if ("bufferView" in img) == ("uri" in img):
            raise SurfaceResourceError("unsupported", "image_requires_single_source")
        if "bufferView" in img:
            if expected is None:
                raise SurfaceResourceError("unsupported", "image_buffer_view_requires_mime_type")
            view = mesh._at(self.doc.get("bufferViews", []), img["bufferView"], "image bufferView")
            start = mesh._integer(view.get("byteOffset", 0), "image byteOffset")
            length = mesh._integer(view["byteLength"], "image byteLength", 1)
            if length > MAX_IMAGE_BYTES or "byteStride" in view:
                raise SurfaceResourceError("blocked", "invalid_or_oversize_image_buffer_view")
            raw = self.g.buffer(view["buffer"])
            if start + length > len(raw):
                raise SurfaceResourceError("unsupported", "image_buffer_view_out_of_bounds")
            raw, origin = raw[start:start + length], "buffer_view"
        elif isinstance(img["uri"], str) and img["uri"].startswith("data:"):
            prefix, sep, data = img["uri"].partition(",")
            image_type = IMAGE_MIMES.get(prefix[5:-7]) if prefix.endswith(";base64") else None
            if not sep or image_type not in allowed or expected not in {None, image_type}:
                raise SurfaceResourceError("unsupported", "unsupported_image_data_uri")
            if len(data) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
                raise SurfaceResourceError("blocked", "texture_byte_limit")
            try:
                raw = base64.b64decode(data, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise SurfaceResourceError("unsupported", "invalid_image_data_uri") from exc
            origin, expected = "data_uri", image_type
        else:
            raw, origin, name = self.resources.local(img["uri"], self.path.parent, kind="image",
                                                     cap=MAX_IMAGE_BYTES, uri=True)
        return self.resources.decode(raw, origin, name, expected_format=expected, allowed_formats=allowed)

    def attrs(self, part, mat):
        attrs = part["_gltf_attrs"]
        position = self.g.accessor(attrs["POSITION"], True)
        uv, colors = None, None
        if "base_color_texture_index" in mat.hints:
            field = f"TEXCOORD_{mat.uv_set}"
            if field not in attrs:
                self.notes.add(f"{mat.id}: texture's {field} missing for at least one primitive")
            else:
                try:
                    uv = self.attr(attrs[field], "uv", len(position))
                except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
                    self.notes.add(f"{mat.id}: {field} invalid or exceeds attribute budget")
        if "COLOR_0" in attrs:
            try:
                colors = self.attr(attrs["COLOR_0"], "color", len(position))
            except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
                self.notes.add(f"{mat.id}: COLOR_0 invalid or exceeds attribute budget")
                key = mat.id + ":invalid_color_0"
                mat = self.materials.setdefault(
                    key, replace(mat, id=key, status="unsupported", reason="invalid_vertex_color")
                )
        return mat, uv, colors

    def attr(self, idx, kind, positions):
        key = (idx, kind)
        a = mesh._at(self.doc.get("accessors", []), idx, f"{kind} accessor")
        n = mesh._integer(a["count"], f"{kind} count", 1, mesh._MAX_ITEMS)
        typ = a["type"]
        c = mesh._integer(a["componentType"], f"{kind} componentType")
        norm = a.get("normalized", False)
        allowed = {"VEC2"} if kind == "uv" else {"VEC3", "VEC4"}
        if (n != positions or typ not in allowed or type(norm) is not bool
                or not (c == 5126 and not norm or c in {5121, 5123} and norm)):
            raise ValueError(f"Invalid {kind} attribute.")
        if key in self.attr_cache:
            return self.attr_cache[key]
        width = int(typ[-1])
        budget = n * width
        if budget > self.attribute_budget:
            raise ValueError("Decoded attribute budget exceeded.")
        self.attribute_budget -= budget
        offset = mesh._integer(a.get("byteOffset", 0), f"{kind} byteOffset")
        if "bufferView" in a:
            out = self.g.read_view(a["bufferView"], offset, n, width, c, interleaved=True)
        else:
            if offset:
                raise ValueError("Attribute offset requires a buffer view.")
            out = [(0,) * width] * n
        if "sparse" in a:
            patch = a["sparse"]
            m = mesh._integer(patch["count"], "sparse attribute count", 1, n)
            ix, vx = patch["indices"], patch["values"]
            k = mesh._integer(ix["componentType"], "sparse attribute index component type")
            if k not in self.g._uint:
                raise ValueError("Sparse indices must be unsigned.")
            ids = self.g.read_view(ix["bufferView"], mesh._integer(ix.get("byteOffset", 0), "sparse index offset"), m, 1, k)
            vs = self.g.read_view(vx["bufferView"], mesh._integer(vx.get("byteOffset", 0), "sparse value offset"), m, width, c)
            prev = -1
            for (j,), row in zip(ids, vs):
                if not prev < j < n:
                    raise ValueError("Unordered or out of range sparse attribute.")
                out[j] = row
                prev = j
        if norm:
            divisor = 255 if c == 5121 else 65535
            out = [tuple(v / divisor for v in row) for row in out]
        if not all(math.isfinite(v) for row in out for v in row):
            raise ValueError("Non-finite vertex attribute.")
        if kind == "color":
            if not all(0 <= c <= 1 for row in out for c in row):
                raise ValueError("Out of range vertex color.")
            if width == 3:
                out = [(*row, 1.) for row in out]
        self.attr_cache[key] = out
        return out
