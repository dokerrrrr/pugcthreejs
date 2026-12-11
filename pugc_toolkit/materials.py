"""Resolve material slots against native indices, archived evidence, and user bindings."""
from collections import Counter
from functools import cached_property
import gzip
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
from zipfile import ZipFile, is_zipfile

from . import cli_protocol as cli
from .resources import CATALOG, TEXTURES

MANIFEST_ENTRY = "pugc-assets.json"
ALIASES_ENTRY = "_material_texture_aliases.json"
FLAGS_ENTRY = "_material_render_flags.json"
EDITOR_REVISION = "3bd69a10c3ad9ebe8f9aa44964a36784b7bce29b"
IMAGE_SUFFIXES = {".webp", ".png", ".jpg", ".jpeg"}
BINDING_POLICIES = ("strict", "suggest", "best-effort")


def archive_item(name, archives):
    for archive in archives:
        if name in archive.NameToInfo:
            return archive.read(name)
    return None


def archive_manifest(archive):
    if MANIFEST_ENTRY not in archive.NameToInfo:
        return {}
    manifest = json.loads(archive.read(MANIFEST_ENTRY))
    if not isinstance(manifest, dict) or manifest.get("schema") != 1:
        raise ValueError("Unsupported PUGC asset pack schema")
    return manifest


def source_revisions(archives):
    """Read the recorded editor revision from raw and selective packs."""
    revisions = set()
    for archive in archives:
        if "pack_info.json" in archive.NameToInfo:
            info = json.loads(archive.read("pack_info.json"))
            if not isinstance(info, dict):
                raise ValueError("Invalid pack_info.json in the asset archive.")
            revision = info.get("source_commit")
        else:
            revision = archive_manifest(archive).get("source_revision")
        if isinstance(revision, str) and revision:
            revisions.add(EDITOR_REVISION if EDITOR_REVISION.startswith(revision) else revision)
    return revisions


def open_asset_archives(stack, *paths):
    return [stack.enter_context(ZipFile(path)) for path in dict.fromkeys(
        Path(path).resolve() for path in paths if path is not None)]


def fallback_textures(textures):
    return TEXTURES if textures is None and is_zipfile(TEXTURES) else None


def normal_material(name):
    path = re.sub(r"^/?game/", "TslGame/Content/", name.strip().replace("\\", "/"), flags=re.I)
    parent, _, leaf = path.rpartition("/")
    return (parent + "/" if parent else "") + leaf.split(".", 1)[0]


def _name_tokens(name):
    leaf = name.rsplit("/", 1)[-1].split(".", 1)[0]
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", leaf).casefold()
    return set(re.findall(r"[a-z]+[0-9]*", words)) - {
        "m", "mi", "t", "sm", "proxy", "texture", "tex", "d", "a", "diffuse", "basecolor", "albedo", "color",
    }


def _binding_rows(rows):
    if not isinstance(rows, dict):
        raise ValueError("Expected an object mapping material paths to texture entries.")
    result = {}
    for name, value in rows.items():
        row = {"texture": value} if isinstance(value, str) else value
        if (not isinstance(row, dict) or row.keys() - {"texture", "alpha_mask", "alpha_test", "reviewed"}
                or not isinstance(row.get("texture"), str) or not row["texture"]
                or ("alpha_mask" in row and (not isinstance(row["alpha_mask"], str) or not row["alpha_mask"]))
                or ("reviewed" in row and type(row["reviewed"]) is not bool)):
            raise ValueError(f"Invalid binding for {name!r}.")
        if "alpha_test" in row:
            cutoff = row["alpha_test"]
            if type(cutoff) not in (int, float) or not 0 <= cutoff <= 1:
                raise ValueError(f"Expected alpha_test from 0 to 1 for {name!r}.")
        key = normal_material(name).casefold() if isinstance(name, str) else ""
        if not key or key in result:
            raise ValueError(f"Empty or duplicate material path {name!r}.")
        result[key] = row
    return result


def read_bindings(path):
    return json.loads(Path(path).read_bytes()) if path is not None else {}


def _material_index(name, archives, diagnostics, value_type, *, allow_bundled):
    try:
        raw = archive_item(name, archives)
        if raw is None:
            if not allow_bundled:
                return {}, None
            raw = gzip.decompress((CATALOG / f"{name}.gz").read_bytes())
            provenance = "pugc_editor"
        else:
            provenance = "archive_index"
        index = json.loads(raw)
        if not isinstance(index, dict) or not all(isinstance(value, value_type) for value in index.values()):
            raise ValueError(f"Invalid material index: {name}")
        return {key.casefold(): value for key, value in index.items()}, provenance
    except (*cli.INPUT_ERRORS, EOFError, RuntimeError) as exc:
        diagnostics.append(cli.diagnostic("material_index_unavailable", str(exc),
                                          "Supply a valid asset ZIP or reinstall the toolkit.", field=name))
        return {}, None


class MaterialBindings:
    def __init__(self, archives, candidates, bindings, diagnostics, *, policy="best-effort"):
        self.archives = archives
        self.candidates = candidates
        revisions = source_revisions(archives)
        self.revision = next(iter(revisions)) if len(revisions) == 1 else None
        self.policy = policy
        if not isinstance(bindings, dict):
            raise ValueError("--bindings expects an object.")
        if "schema" in bindings:
            if type(bindings["schema"]) is not int or bindings["schema"] != 1 or bindings.keys() - {
                    "schema", "materials", "models", "source_revision"}:
                raise ValueError("Expected a schema 1 binding file with materials and/or models.")
            expected = bindings.get("source_revision")
            if expected is not None and (not isinstance(expected, str) or len(expected) < 7
                                         or not self.revision or not self.revision.startswith(expected)):
                raise ValueError("Binding source_revision does not match the selected asset archive.")
            per_model = bindings.get("models", {})
            if not isinstance(per_model, dict) or any(not key.isascii() or not key.isdecimal()
                                                       or key.startswith("0") for key in per_model):
                raise ValueError("Binding models must be keyed by positive object IDs.")
            self.overrides = {int(oid): _binding_rows(rows) for oid, rows in per_model.items()}
            self.overrides[None] = _binding_rows(bindings.get("materials", {}))
        else:
            self.overrides = {None: _binding_rows(bindings)}
        self.used = set()
        self.matched = set()
        allow_bundled = not revisions or revisions == {EDITOR_REVISION}
        self.aliases, self.alias_source = _material_index(ALIASES_ENTRY, archives, diagnostics, str,
                                                         allow_bundled=allow_bundled)
        self.flags, self.flag_source = _material_index(FLAGS_ENTRY, archives, diagnostics, dict,
                                                      allow_bundled=allow_bundled)
        if not allow_bundled and not (self.alias_source and self.flag_source):
            diagnostics.append(cli.diagnostic(
                "material_index_revision_mismatch", "The selected archive uses a different editor revision.",
                "Supply the alias and render-flag indices for this archive.", field="source_revision"))
        self.saved = {}
        for archive in reversed(archives):
            manifest = archive_manifest(archive)
            if len(revisions) > 1 and manifest.get("source_revision"):
                continue
            for model in manifest.get("models", []):
                self.saved.setdefault(model["objectId"], {}).update(
                    (row["material"], row) for row in model["materials"])

    def _override(self, object_id, key):
        scopes = [scope for scope in (object_id, None) if key in self.overrides.get(scope, {})]
        if scopes:
            self.matched.update((scope, key) for scope in scopes)
            self.used.add((scopes[0], key))
            return self.overrides[scopes[0]][key]
        return {}

    def binding_report(self, ids):
        scopes = {None, *ids}
        requested = {(scope, key) for scope, rows in self.overrides.items()
                     if scope in scopes for key in rows}
        unused = sorted(requested - self.matched, key=lambda row: (row[0] or 0, row[1]))
        return {"used": len(requested & self.used), "unused": len(unused),
                "shadowed": len(requested & (self.matched - self.used)),
                "unmatched": [{"objectId": scope, "material": key} for scope, key in unused]}

    def exists(self, entry):
        return bool(entry) and any(entry in archive.NameToInfo for archive in self.archives)

    @cached_property
    def candidate_images(self):
        images = {}
        for archive in self.archives:
            for entry in archive.NameToInfo:
                tokens = _name_tokens(entry)
                if (not image_entry(entry) or "/thumbnail/" in entry.casefold() or "/masks/" in entry.casefold()
                        or tokens & {"mask", "normal", "metalness", "roughness", "specular", "orm"}
                        or re.search(r"_(?:n|m|r|s|orm|mask)\.", entry, re.I)):
                    continue
                images[entry] = tokens
        return images

    def suggestions(self, name):
        terms = _name_tokens(name)
        if not terms:
            return []
        matches = []
        for entry, tokens in self.candidate_images.items():
            shared = terms & tokens
            score = len(shared) / len(terms | tokens) if shared else 0
            if score >= .25 and (len(shared) >= 2 or terms == tokens):
                matches.append((score, entry, sorted(shared)))
        return [{"texture": path, "score": round(score, 3), "matched_tokens": shared,
                 "evidence_type": "heuristic_candidate"}
                for score, path, shared in sorted(matches, key=lambda row: (-row[0], row[1]))[:5]]

    def _resolve(self, object_id, name, candidate, saved):
        path = normal_material(name)
        key, base = path.casefold(), path.rsplit("/", 1)[-1].casefold()
        alias = self.aliases.get(key) or self.aliases.get(base)
        if not alias and base.endswith("_wind_branch"):
            stem = base.removesuffix("_wind_branch")
            alias = self.aliases.get(stem + "_wind_trunk") or next(
                (value for item, value in self.aliases.items() if item.startswith(stem) and "trunk" in item),
                self.aliases.get(stem + "_wind_leaf"))
        override = self._override(object_id, key)
        saved_texture = saved.get("texture")
        saved_binding = saved.get("binding")
        if self.policy != "best-effort" and saved_binding == "name_similarity":
            saved_texture = None
        if override or (saved_texture and saved_binding == "confirmed"):
            texture, binding = override.get("texture") or saved_texture, "confirmed"
        else:
            options = (
                (saved_texture if not saved.get("image_issue") else None, saved_binding),
                (alias + ".webp" if alias else None, "source_alias"),
                (candidate.get("diffuse_guess") if self.policy == "best-effort" else None, "name_similarity"),
                (path + ".webp" if key.startswith("tslgame/content/") else None, "material_path"),
                (saved_texture, saved_binding),
            )
            available = next(((entry, kind) for entry, kind in options if self.exists(entry)), None)
            texture, binding = available or next(((entry, kind) for entry, kind in options if entry),
                                                 (None, "missing_binding"))
        source_flags = self.flags.get(key) or self.flags.get(base)
        native_cutout = source_flags and (source_flags.get("AlphaTest") or source_flags.get("alphaTest"))
        reuse = not override and texture == saved.get("texture")
        cutoff = override.get("alpha_test", (saved.get("alpha_test", 0) if reuse else 0) or
                              (0.5 if native_cutout or override.get("alpha_mask") else 0))
        if override:
            evidence = "user_reviewed" if override.get("reviewed") else "user_supplied"
        elif reuse and "evidence_type" in saved:
            evidence = saved["evidence_type"]
        else:
            evidence = {"confirmed": "user_supplied", "source_alias": self.alias_source or "archive_index",
                        "name_similarity": "heuristic_candidate", "material_path": "material_path"}.get(binding, "missing")
        mask = override.get("alpha_mask") or (saved.get("alpha_mask") if reuse else None)
        row = {"material": name, "texture": texture, "binding": binding, "evidence_type": evidence,
               "alpha_test": cutoff, "alpha_mode": "cutout" if cutoff else
               "opaque" if source_flags is not None or "alpha_test" in override else "unknown"}
        if mask:
            row["alpha_mask"] = mask
        row["confidence"] = candidate.get("confidence") if binding == "name_similarity" else None
        if self.policy == "suggest" and not self.exists(texture):
            row["candidates"] = self.suggestions(name)
            if candidate:
                row["catalog_candidate"] = candidate
        return row

    def rows(self, object_id, names):
        candidates = {row["source_material"]: row for row in self.candidates.get(str(object_id), ())}
        saved = self.saved.get(object_id, {})
        return [self._resolve(object_id, name, candidates.get(name, {}), saved.get(name, {}))
                for name in dict.fromkeys(names) if name.strip().casefold() not in {"", "none"}]


def image_entry(name, *, mask=False):
    parts = name.split("/")
    reserved = {"bp-mesh"} if mask else {"bp-mesh", "alpha-masks"}
    return (not any(part in {"", ".", ".."} for part in parts) and "\\" not in name and ":" not in name
            and PurePosixPath(name).suffix.lower() in IMAGE_SUFFIXES and parts[0] not in reserved)


def read_texture(name, archives, *, mask=False):
    from PIL import Image

    try:
        if not image_entry(name, mask=mask):
            raise ValueError(f"Invalid texture entry: {name}")
        data = archive_item(name, archives)
        if data is None:
            return None, False, None
        with Image.open(BytesIO(data)) as image:
            image.verify()
        with Image.open(BytesIO(data)) as image:
            image.load()
            has_alpha = "A" in image.getbands() or "transparency" in image.info
        return data, has_alpha, None
    except (*cli.INPUT_ERRORS, RuntimeError, Image.DecompressionBombError) as exc:
        return None, False, str(exc)


def png_alpha(data, has_alpha):
    from PIL import Image

    output = BytesIO()
    with Image.open(BytesIO(data)) as image:
        plane = image.convert("RGBA").getchannel("A") if has_alpha else image.convert("L")
        plane.save(output, format="PNG")
    return output.getvalue()


def material_issue(row, object_id, *, available, has_alpha, detail, archive):
    material, texture = row["material"], row["texture"]
    if not available:
        row["image_issue"] = "texture_missing" if texture else "missing_binding"
        message = f"No usable texture for {material}."
        if texture:
            message += f" Expected {texture}."
        if detail:
            message += f" {detail}"
        return cli.diagnostic(row["image_issue"], message, "Supply a texture ZIP or an exact --bindings entry.",
                              path=archive, field=texture or material, object_id=object_id)
    if row["alpha_test"] and not has_alpha:
        row["mask_issue"] = "alpha_mask_missing"
        return cli.diagnostic(row["mask_issue"], f"The cutout {material} has no usable alpha mask for {texture}.",
                              "Supply an RGBA texture or an explicit alpha_mask binding.",
                              path=archive, field=material, object_id=object_id)
    return None


def material_counts(models):
    rows = [row for model in models for row in model["materials"]]
    return {"slots": len(rows), "textured": sum("image_issue" not in row for row in rows),
            "alpha_required": sum(bool(row["alpha_test"]) for row in rows),
            "alpha_mask_missing": sum("mask_issue" in row for row in rows),
            "by_binding": dict(Counter(row["binding"] for row in rows)),
            "by_issue": dict(Counter(row[key] for row in rows for key in ("image_issue", "mask_issue") if key in row))}


def unmatched_binding_diagnostics(report):
    if report["unused"]:
        return [cli.diagnostic("bindings_unmatched", f"{report['unused']} supplied material bindings were unused.",
                               "Use the exact material paths from asset or fetch-assets.",
                               field="--bindings", severity="warning")]
    return []
