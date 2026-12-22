"""Publish a selected, independently rechecked candidate, never a mutable 'latest'."""
from argparse import Namespace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import cli_protocol as cli
from .source_ref import is_sha256
from .pair_identity import pair_digest
from .ugc_storage import lock_outputs, publish_outputs, require_no_transaction


def _fail(code, message, action, *, status=cli.FAILED, **kw):
    raise cli.CliError(status, code, message, action, **kw)


def _hash(path):
    from hashlib import file_digest
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def pair_state(paths, *, staged_transaction=False):
    """An observed pair digest identifies both files. This is not a client test."""
    binary, receipt = paths
    if not staged_transaction:
        require_no_transaction(binary)
    if not any(p.exists() for p in paths):
        return {"state": "absent", "pair_sha256": None}
    if not all(p.is_file() for p in paths):
        _fail("incomplete_pair", "One part of the destination pair is absent or not a file.",
              "Inspect the pair or recover an interrupted publication; do not replace it blindly.", path=binary)
    b = _hash(binary)
    receipt_bytes = receipt.read_bytes()
    r = sha256(receipt_bytes).hexdigest()
    try:
        meta = json.loads(receipt_bytes)
    except (ValueError, UnicodeError):
        _fail("mixed_pair", "The existing receipt is not valid JSON.", "Restore the matching pair.", path=receipt)
    if not isinstance(meta, dict) or meta.get("pugc_sha256") != b:
        _fail("mixed_pair", "The existing receipt does not name the current map bytes.",
              "Restore the matching pair or choose another output.", path=receipt)
    if not staged_transaction:
        require_no_transaction(binary)
    digest = pair_digest(b, r)
    return {"state": "observed", "pair_sha256": digest, "pugc_sha256": b, "receipt_sha256": r}


def _check_existing(state, expected, intended):
    if state["state"] == "absent":
        if expected not in (None, "absent"):
            _fail("release_conflict", "The previously observed destination does not exist.",
                  "Inspect the output with release-status and reconsider the destination.")
    elif expected != state["pair_sha256"]:
        if expected is None and (state["pugc_sha256"], state["receipt_sha256"]) == intended:
            return
        _fail("release_conflict", "The output already contains a different or unapproved map/receipt pair.",
              "Inspect it with release-status; approve both files by their current pair SHA if replacement is intended.",
              current_sha256=state["pair_sha256"])


def publish(args):
    from .candidate import candidate_resources, load_candidate
    from .compose import compose
    from .ugc_project import _import_sources, _map_outputs

    candidate = load_candidate(args.candidate)
    manifest = candidate.manifest
    if args.expect_candidate_sha256 and args.expect_candidate_sha256 != manifest["candidate_sha256"]:
        _fail("candidate_changed", "This is not the selected candidate revision.", "Resume the intended candidate.")
    if manifest["result"]["exit_code"] != 0:
        _fail("candidate_rejected", "The selected candidate did not pass all required checks.",
              "Revise it into a new successful candidate before publishing.")
    if args.expect_existing_pair_sha256 not in (None, "absent") and not is_sha256(args.expect_existing_pair_sha256):
        _fail("invalid_arguments", "Expected 'absent' or the complete current pair SHA.",
              "Inspect the destination with release-status.", status=cli.USAGE)
    base = Path(args.base or manifest["source_project"]).resolve()
    root = Path(args.candidate).resolve()
    if base == root or base.is_relative_to(root):
        _fail("unconfirmed_base", "The candidate's own frozen copy is not proof of the current author project.",
              "Pass --base pointing to the original or an independently retained equivalent project.")
    if not base.is_file():
        _fail("source_unavailable", "The source project cannot be confirmed.",
              "Pass --base pointing to a separate file with the original bytes.", path=base, status=cli.RESOURCE)
    files = manifest["files"]
    def confirm_base():
        if _hash(base) != files["base.json"]:
            _fail("revision_conflict", "The current source project differs from the selected candidate's base.",
                  "Inspect the actual source, revise the candidate and repeat its checks.", path=base)
    confirm_base()
    if args.out.suffix.lower() != ".pugc":
        _fail("invalid_arguments", "Publication needs an explicit .pugc output.",
              "Use --out MAP.pugc.", status=cli.USAGE)
    resources = candidate_resources(candidate, meshes=args.meshes, base_level=args.base_level, profile=args.profile)
    protected = (base, *[candidate.file(n) for n in files], root / "candidate.json",
                 *[resources.get(k) for k in ("meshes", "base_level", "profile")],
                 *_import_sources(json.loads(base.read_bytes())))
    paths = _map_outputs(args.out, inputs=protected)
    if any(p == root or p.is_relative_to(root) for p in paths):
        _fail("immutable_candidate", "Cannot publish inside the selected candidate's directory.",
              "Choose an output outside the candidate.", path=args.out)
    intended = files["map.pugc"], files["map.pugc.json"]
    with lock_outputs((*paths, base)):
        confirm_base()
        previous = pair_state(paths)
        _check_existing(previous, args.expect_existing_pair_sha256, intended)
        with TemporaryDirectory(prefix="pugc-recheck-") as tmp:
            test_map = Path(tmp) / "map.pugc"
            result = compose(Namespace(project=base, recipe=candidate.file("recipe.json"), out=test_map,
                                       expect_pugc_sha256=intended[0], details=True, agent=False, json=True,
                                       save_candidate=None, full_report=None, meshes=resources["meshes"],
                                       base_level=resources["base_level"], profile=resources["profile"],
                                       allowed_ids=resources["allowed_ids"]))
            if result["exit_code"]:
                result["artifacts"] = {}
                result["data"]["publication"] = "rejected"
                return result
            buffers = (test_map.read_bytes(), test_map.with_suffix(".pugc.json").read_bytes())
            if tuple(sha256(data).hexdigest() for data in buffers) != intended:
                _fail("candidate_changed", "The recompiled map/receipt are not both the selected bytes.",
                      "Inspect recipe, receipt and resources, and create a fresh candidate.")
            def verify(staged):
                if tuple(_hash(path) for path in staged) != intended:
                    _fail("staged_pair_mismatch", "Staged bytes do not equal the verified selected pair.", "Retry with a clean output.")
                confirm_base()
                candidate_resources(candidate, meshes=args.meshes, base_level=args.base_level, profile=args.profile)
                if load_candidate(args.candidate).manifest["candidate_sha256"] != manifest["candidate_sha256"]:
                    _fail("candidate_changed", "Candidate changed during verification.", "Resume the intended version.")
                # While staged, this transaction has not yet replaced either destination. Do not
                # mistake its own journal for a previous unfinished transaction.
                if pair_state(paths, staged_transaction=True) != previous:
                    _fail("release_conflict", "The destination changed while the candidate was checked.",
                          "Inspect both live files with release-status before retrying.")
            publish_outputs(paths, buffers, verify)
        verified = pair_state(paths)
    return cli.response({"candidate_sha256": manifest["candidate_sha256"], "pugc_sha256": verified["pugc_sha256"],
                         "receipt_sha256": verified["receipt_sha256"], "pair_sha256": verified["pair_sha256"],
                         "publication": "published", "native_status": "recompiled_and_checked",
                         "client_status": "awaiting_pubg_pc", "checks_count": manifest["result"]["checks_count"]},
                        artifacts={"pugc": paths[0], "receipt": paths[1]}, diagnostics=result["diagnostics"])


def add_arguments(commands):
    p = commands.add_parser("publish", help="Recheck and publish one explicitly selected candidate pair")
    p.add_argument("candidate", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--base", type=Path, help="Independent relocated source project with exactly the expected bytes")
    p.add_argument("--expect-candidate-sha256")
    p.add_argument("--expect-existing-pair-sha256", help="Current destination pair SHA or 'absent'")
    for arg in ("--meshes", "--profile", "--base-level"):
        p.add_argument(arg, type=Path, help="Relocated resource with exactly the original expected content")
    s = commands.add_parser("release-status", help="Read both file hashes without claiming in-game acceptance")
    s.add_argument("pugc", type=Path)


def run(args):
    try:
        if args.command == "publish":
            result = publish(args)
        else:
            path = args.pugc.resolve()
            result = cli.response({**pair_state((path, path.with_suffix(path.suffix + ".json"))),
                                   "client_status": "unverified", "native_status": "not_replayed"})
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=getattr(args, "candidate", None) or getattr(args, "pugc", None),
                                code="invalid_candidate")
    if args.json:
        return result
    print(json.dumps(result["data"] if not result["exit_code"] else result["diagnostics"], ensure_ascii=False, indent=2))
    return result["exit_code"]
