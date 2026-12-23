"""One independent recipient's three actual deliveries. Uses only an installed pugc."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pugc", default="pugc")
    args = parser.parse_args()
    exe = shutil.which(args.pugc)
    if not exe:
        raise SystemExit("Install pugc or pass --pugc PATH.")
    exe = str(Path(exe).absolute())  # the child CLI runs outside the checkout
    source = HERE.parent / "island_review/reference/before.pugc"
    with TemporaryDirectory() as work:
        def cli(*argv, expect=0):
            p = subprocess.run([exe, "--agent", *map(str, argv)], capture_output=True, cwd=work)
            if p.returncode != expect:
                raise SystemExit(f"{argv[0]}: expected {expect}, got {p.returncode}: {p.stdout!r} {p.stderr!r}")
            report = json.loads(p.stdout)
            if report["exit_code"] != expect:
                raise SystemExit("CLI exit and envelope disagree")
            return report
        root = HERE / "pairs"
        observed = {}
        for label in ("correct", "wrong", "drift"):
            path = root / f"{label}.pugc"
            actual = cli("verify", path, root/"checks.json")["data"]
            if not actual["valid"] or actual["check_status"] != {"pass":1}:
                raise SystemExit(f"{label}: expected a valid map with the requested bench position")
            diff = cli("map-diff", source, path, "--only-translate", "bench-s-2", 50, 0, 0,
                       expect=0 if label == "correct" else 2)["data"]
            if diff["order_passed"] != (label == "correct"):
                raise SystemExit("Change order result differs")
            observed[label] = diff["after"]
            print(f"{label}: position passes; complete edit order {diff['order_passed']}")
        if (observed["correct"]["pugc_sha256"] != observed["drift"]["pugc_sha256"] or
                observed["correct"]["pair_sha256"] == observed["drift"]["pair_sha256"]):
            raise SystemExit("Invalid receipt-only control")
        output = Path(work)/"pinned.json"
        refused = cli("import", root/"drift.pugc", output, "--expect-pair-sha256",
                      observed["correct"]["pair_sha256"], expect=5)
        if refused["diagnostics"][0]["code"] != "pair_revision_conflict" or output.exists():
            raise SystemExit("Wrong receipt was not rejected before writing")
        print("Wrong companion refused without creating a project.")


if __name__ == "__main__":
    main()
