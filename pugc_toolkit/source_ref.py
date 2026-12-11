"""Identify records in an observed PUGC and resolve them after import."""
from hashlib import sha256
import json
from pathlib import Path
import re

from . import cli_protocol as cli
from .pugc_codec import decode_raw, read_pugc_bytes
from .ugc_storage import require_no_transaction

SOURCE_INDEX = "source_record_index"


def is_sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None


def source_ref(digest, index):
    return {"pugc_sha256": digest, "record_index": index}


def read_source_ref(path):
    try:
        ref = json.loads(Path(path).read_bytes())
        if isinstance(ref, dict) and "data" in ref:
            data = ref["data"]
            if (ref.get("schema") != cli.SCHEMA_VERSION or ref.get("exit_code") != 0
                    or not isinstance(data, dict) or data.get("kind") != "placement"
                    or data.get("coverage") != "complete"):
                raise ValueError("Expected a successful pick of a placement with complete coverage.")
            ref = data.get("source_ref")
        if (not isinstance(ref, dict) or ref.keys() != {"pugc_sha256", "record_index"}
                or not is_sha256(ref["pugc_sha256"])
                or type(ref["record_index"]) is not int or ref["record_index"] < 0):
            raise ValueError("Expected a PUGC SHA-256 and a nonnegative integer record_index.")
    except ValueError as exc:
        raise cli.CliError(cli.INVALID, "invalid_source_ref", str(exc),
                           "Pass a successful saved-map pick response or a source_ref object from verify.",
                           path=path) from exc
    return source_ref(ref["pugc_sha256"].lower(), ref["record_index"])


def _unconfirmed(path, message):
    return cli.CliError(cli.RESOURCE, "source_ref_unconfirmed", message,
                        "Restore the original binary at the import path or import it into a fresh project.",
                        path=path, field="import_source")


def _match_digest(actual, expected, path):
    if actual != expected:
        raise cli.CliError(cli.FINDINGS, "source_ref_map_mismatch",
                           "The observation and the project import refer to different PUGC bytes.",
                           "Use the matching imported project or obtain an observation of its source map.",
                           path=path, field="import_source", expected_sha256=expected, current_sha256=actual)


def _legacy_matches(path, source, entries, ref):
    """Earlier imports saved the untouched game record and an absolute source path."""
    try:
        if not isinstance(source, str) or not source:
            raise ValueError("The project has no recorded import path.")
        source = Path(source)
        require_no_transaction(source)
        data = read_pugc_bytes(source)
        digest = sha256(data).hexdigest()
        if digest != ref["pugc_sha256"]:
            _match_digest(digest, ref["pugc_sha256"], path)
        originals = decode_raw(data)["objects"]
    except cli.CliError:
        raise
    except cli.INPUT_ERRORS as exc:
        raise _unconfirmed(path, f"The original PUGC could not be checked: {exc}") from exc
    index = ref["record_index"]
    if index >= len(originals):
        return []
    original = originals[index]
    matches = [row for row in entries if row.get("game_original") == original]
    if matches and originals.count(original) > 1:
        raise _unconfirmed(path, "Multiple source records are identical and this import has no saved record indices.")
    return matches


def resolve_source_ref(project, ref, path):
    provenance = project.get("import_source")
    if not isinstance(provenance, dict):
        raise _unconfirmed(path, "The project has no saved import provenance.")
    entries = project["instances"]
    if "pugc_sha256" in provenance:
        digest = provenance["pugc_sha256"]
        if not is_sha256(digest):
            raise _unconfirmed(path, "The saved import hash is invalid.")
        _match_digest(digest.lower(), ref["pugc_sha256"], path)
        matches = [row for row in entries if type(row.get(SOURCE_INDEX)) is int
                   and row[SOURCE_INDEX] == ref["record_index"] and "game_original" in row]
    else:
        matches = _legacy_matches(path, provenance.get("pugc"), entries, ref)
    if len(matches) > 1:
        raise _unconfirmed(path, "Multiple placements claim the same source record.")
    if not matches:
        raise cli.CliError(cli.FINDINGS, "source_ref_not_found", "The source record has no placement in this project.",
                           "Inspect the project's current placements or import the original PUGC again.",
                           path=path, field="instances")
    return matches[0]["id"]
