"""Explicit diffuse-proxy bindings for compiled BSP world draw surfaces."""
from __future__ import annotations

from .appearance_source_models import SurfaceMaterial, SurfaceTexture
from .appearance_source_resources import MAX_IMAGE_BYTES, SurfaceResourceError

# Original Q3 surfaceflags.h: SKY, NODRAW, HINT and SKIP. These flags
# describe special/nonstandard draw behavior, not texture content.
_Q3_CONTROL = ((0x4, "sky"), (0x80, "nodraw"), (0x100, "hint"), (0x200, "skip"))


class LevelAppearance:
    def __init__(self, path, resources):
        self.path = path
        self.resources = resources
        self.materials = {}
        self.notes = {
            "Compiled BSP supports only explicitly mapped local diffuse images; no implicit search or archive lookup.",
            "BSP matched images are user-supplied diffuse proxies, not reconstructed game shaders or verified originals.",
            "BSP diffuse proxy previews are two-sided independent of the original shader; top-left UV and repeat wrapping.",
            "BSP software source samples use level-zero linear filtering; no shader, palette, lightmap or vertex modulation.",
        }

    def attrs(self, part):
        source = part["_level_surface"]
        material = self.material(part["material"], source)
        return material, part["faces"], source["uv"]

    def material(self, label, source):
        mode, idx = source["mode"], source["index"]
        id_ = f"{mode}:{idx}"
        if mode == "quake29":
            # A single miptex slot can appear on regular and SPECIAL faces.
            id_ += ":special" if source["texture_flags"] & 1 else ""
        if id_ in self.materials:
            return self.materials[id_]
        hints = {
            "bsp_variant": mode,
            "source_material_label": label,
            "source_material_index": idx,
            "source_shader_model": "not reconstructed",
            "source_alpha_mode": "unknown",
            "source_sidedness": "unknown",
            "texture_provenance": "not_resolved",
            "color_space": "explicit image RGB interpreted as sRGB",
        }
        status, reason, texture, alpha, color_source = "unknown", None, None, None, None
        dims = None
        if mode == "ibsp46":
            flags = source["surface_flags"]
            hints["source_surface_flags"] = flags
            hints["source_contents_flags"] = source["contents_flags"]
            hints["source_uv"] = "IBSP46 drawVert base ST (not lightmap ST)"
            controls = [name for mask, name in _Q3_CONTROL if flags & mask]
        elif mode == "vbsp21":
            dims = source.get("texture_dimensions")
            hints["declared_texdata_size"] = dims
            hints["source_reflectivity_rgb_metadata_not_albedo"] = source.get("source_reflectivity_rgb")
            hints["source_uv"] = ("Source 1 texinfo projected in the brush model basis / declared texdata dimensions; "
                                  "displacement UVs use the undeformed Source grid")
            controls = []
        else:
            flags = source["texture_flags"]
            hints["source_texture_flags"] = flags
            dims = source["texture_dimensions"]
            hints["declared_miptex_size"] = dims
            hints["source_uv"] = "BSP29 face texinfo projected in source coordinates / declared miptex width and height"
            controls = ["tex_special"] if flags & 1 else []
        try:
            if controls:
                hints["source_control_flags"] = controls
                raise SurfaceResourceError("unsupported", "bsp_special_or_control_surface")
            if source.get("kind") in {"explicit_prop_mesh", "packed_prop_mesh"}:
                raise SurfaceResourceError("unknown", "source_prop_mesh_surface_unavailable")
            if mode in {"quake29", "vbsp21"} and dims is None:
                raise SurfaceResourceError("unknown", "bsp_texinfo_dimensions_unavailable" if mode == "vbsp21"
                                           else "bsp29_miptex_dimensions_unavailable")
            raw, origin, name = self.resources.local(label, self.path.parent, kind="image", cap=MAX_IMAGE_BYTES,
                                                     explicit_only=True)
            image = self.resources.decode(raw, origin, name, allowed_formats={"PNG", "JPEG"})
            if dims is not None and (image.rgba.shape[1], image.rgba.shape[0]) != dims:
                hints["mapped_image_size"] = (image.rgba.shape[1], image.rgba.shape[0])
                raise SurfaceResourceError("unsupported", "vbsp21_texdata_image_size_mismatch" if mode == "vbsp21"
                                           else "bsp29_miptex_image_size_mismatch")
            texture = SurfaceTexture(image.rgba, image.sha256, image.origin, image.name)
            hints["texture_provenance"] = "explicit_user_diffuse_proxy"
            # Treat this supplied image as a two-sided diagnostic overlay. The
            # source geometry keeps its original winding; no renderer-facing
            # cull policy can be inferred from the missing BSP shader script.
            hints["preview_sidedness"] = "two_sided_diffuse_proxy_only"
            color_source = (1., 1., 1., 1.)
            status = "textured"
            if (image.rgba[:, :, 3] < 255).any():
                hints["alpha_status"] = "unknown_source_shader_alpha"
            else:
                alpha = "OPAQUE"
                hints["alpha_status"] = "opaque_diffuse_proxy_only"
        except SurfaceResourceError as exc:
            status = "unsupported" if exc.status == "unsupported" else "unknown"
            reason = ("bsp_diffuse_proxy_not_supplied"
                      if exc.reason == "external_resource_requires_explicit_local_input" else exc.reason)
            hints["resource_status"] = exc.status
        mat = SurfaceMaterial(id_, label, status, color_source, texture, alpha, None,
                              True if texture is not None else None, reason, hints)
        self.materials[id_] = mat
        return mat
