"""Exact byte identity for a saved native map and its optional companion."""
from hashlib import sha256

from . import cli_protocol as cli
from .source_ref import is_sha256


def pair_digest(map_sha256, receipt_sha256):
    """The same versioned identity used by release-status and publish."""
    return sha256(("pugc-release-pair/1\0" + map_sha256 + "\0" + receipt_sha256).encode("ascii")).hexdigest()


def observed_identity(map_sha256, receipt_bytes):
    receipt_sha256 = None if receipt_bytes is None else sha256(receipt_bytes).hexdigest()
    return {"pugc_sha256": map_sha256, "receipt_sha256": receipt_sha256,
            "pair_sha256": None if receipt_sha256 is None else pair_digest(map_sha256, receipt_sha256)}


def add_expected_pair_argument(parser):
    parser.add_argument("--expect-pair-sha256", help="Require the exact map and companion pair reported by release-status")


def validate_expected_pair(expected, *, ignores_receipt=False):
    if expected is not None and (ignores_receipt or not is_sha256(expected)):
        raise cli.CliError(cli.USAGE, "invalid_arguments",
                           "Expected a complete pair SHA-256 with its receipt.",
                           "Copy pair_sha256 from release-status and do not ignore the receipt.",
                           field="--expect-pair-sha256")


def require_expected_pair(expected, identity, *, path):
    if expected is None:
        return
    if identity["pair_sha256"] is None:
        raise cli.CliError(cli.RESOURCE, "receipt_required",
                           "The expected saved pair has no available companion JSON.",
                           "Restore the matching receipt or supply it with --receipt.",
                           path=path, field="--expect-pair-sha256", expected_sha256=expected)
    if expected.lower() != identity["pair_sha256"]:
        raise cli.CliError(cli.FAILED, "pair_revision_conflict",
                           "The saved map and receipt are not the selected pair.",
                           "Obtain the matching pair; do not substitute a map-only digest.",
                           path=path, field="--expect-pair-sha256",
                           expected_sha256=expected.lower(), current_sha256=identity["pair_sha256"])
