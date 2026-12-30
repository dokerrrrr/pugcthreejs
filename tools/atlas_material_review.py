"""Apply source-catalog material reviews to the pinned offline editor atlas only.

The underlying NativeAppearance API still needs mask evidence for a cutout. The
atlas may sample an individually reviewed RGB alias in the narrower editor
domain: that renderer uses the map's alpha only with alphaTest, not an
unavailable game shader. In either case source and thumbnail reviews are required.
"""

from dataclasses import replace
import json
import re

from pugc_toolkit.materials import EDITOR_REVISION, normal_material
from pugc_toolkit.resources import CATALOG

REVIEW_FILE = CATALOG / "atlas_material_reviews.json"
INDEX_FILES = tuple(CATALOG / f"_material_{name}.json.gz" for name in ("texture_aliases", "render_flags"))
NO_ALPHA = "Verified cutout lacks alpha or mask."
NO_MODE = "Transparency is present but native alpha mode is unknown."
RGB_MASKED = "editor_rgb_keeps_alpha_test"
RGBA_NO_CUTOFF = "editor_no_cutoff_uses_map_rgb"


def load_reviews(path=REVIEW_FILE):
    raw = json.loads(path.read_bytes())
    if (
        not isinstance(raw, dict)
        or type(raw.get("schema")) is not int
        or raw["schema"] != 1
        or raw.get("source_revision") != EDITOR_REVISION
        or not isinstance(entries := raw.get("materials"), dict)
    ):
        raise ValueError(f"Invalid atlas material reviews: {path}")
    for slot, evidence in entries.items():
        if (
            normal_material(slot) != slot
            or not slot.startswith("TslGame/Content/")
            or not isinstance(evidence, dict)
            or evidence.get("policy") not in (RGB_MASKED, RGBA_NO_CUTOFF)
            or not evidence.get("texture", "").endswith(".webp")
            or not re.fullmatch(r"[0-9a-f]{64}", evidence.get("texture_sha256", ""))
            or not isinstance(checked := evidence.get("checked_objects"), list)
            or not checked
            or len(checked) != len(set(checked))
            or any(type(oid) is not int or oid < 1 for oid in checked)
            or not evidence.get("observation")
        ):
            raise ValueError(f"Incomplete atlas material review: {slot}")
    return entries


def apply_review(native, material, review):
    """Keep the real threshold and verify the exact canonical source before sampling RGB."""
    proof = material.evidence
    slot = proof["slot"]
    policy = review["policy"]
    key = normal_material(slot).casefold()
    original_cutout = (policy == RGB_MASKED and material.alpha_mode == "mask"
                       and material.alpha_cutoff == 0.5 and proof.get("reason") == NO_ALPHA)
    original_no_cutoff = (policy == RGBA_NO_CUTOFF and material.alpha_mode == "unknown"
                          and material.alpha_cutoff == 0 and proof.get("reason") == NO_MODE
                          and key not in native.resolver.flags and key.rsplit("/", 1)[-1] not in native.resolver.flags)
    if (
        not native.identity["canonical_mesh_pack"]
        or not native.identity["canonical_texture_pack"]
        or proof.get("source_revision") != EDITOR_REVISION
        or proof.get("binding") != "source_alias"
        or proof.get("alias_match") != "full_path"
        or key not in native.resolver.aliases
        or proof.get("texture_entry") != review["texture"]
        or proof.get("texture_sha256") != review["texture_sha256"]
        or material.texture is not None
        or not (original_cutout or original_no_cutoff)
    ):
        raise ValueError(f"Stale atlas material review: {slot}. Recheck the source and thumbnail.")
    rgba, digest, has_alpha = native._image(review["texture"])
    has_non_opaque = (rgba[..., 3] != 255).any()
    if (digest != review["texture_sha256"] or has_alpha != original_no_cutoff
            or bool(has_non_opaque) != original_no_cutoff):
        raise ValueError(f"Stale WebP channel review: {slot}.")
    restored = {k: v for k, v in proof.items() if k != "reason"}
    restored.update(
        alpha_source="editor_rgb_implicit_one" if original_cutout else "editor_zero_cutoff_rgb_only",
        client_alpha="not_verified",
        atlas_review=review["policy"],
        checked_objects=review["checked_objects"],
    )
    return replace(material, status="textured", texture=rgba, evidence=restored)


def gap_reason(native, material):
    why = material.evidence.get("reason")
    entry = material.entry
    if why == "mesh_section_has_no_material":
        return "no_material_slot"
    if why == "atlas_opacity_mask_only":
        return "opacity_mask_has_no_base_color"
    if why == NO_ALPHA:
        return "cutout_alpha_missing"
    if why == "Separate cutout mask has a different texture grid.":
        return "cutout_alpha_grid_mismatch"
    if why == NO_MODE:
        return "alpha_mode_unverified"
    if why == "mixed_editor_revisions":
        return why
    if not entry and material.evidence["slot"].startswith("Engine/Content/"):
        return "engine_material_shader_unavailable"
    if not entry or (material.evidence.get("binding") == "material_path" and not native.resolver.exists(entry)):
        return "no_base_color_binding"
    if not native.resolver.exists(entry):
        return "texture_entry_missing"
    if why == "binding_unverified":
        return why
    # Retain the decoder's explanation in the audit, not as a grouping key.
    return "texture_decode_failed"
