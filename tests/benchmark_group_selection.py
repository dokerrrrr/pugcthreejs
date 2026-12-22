"""Verify/#21 transport counts through an installed pugc command."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory


def evaluate(pugc):
    import tiktoken

    tokens = tiktoken.get_encoding("o200k_base").encode_ordinary
    metrics = {}

    def read(name, *args, body=None):
        request = "" if body is None else json.dumps(body, separators=(",", ":"), ensure_ascii=False)
        command = ["pugc", "--agent", *args]
        proc = subprocess.run([pugc, *command[1:]], cwd=work, input=request, encoding="utf-8",
                              capture_output=True, timeout=30, check=True)
        metrics[name] = {"stdout": len(tokens(proc.stdout)), "json_request": len(tokens(request)),
                         "command": len(tokens(shlex_join(command)))}
        return json.loads(proc.stdout)["data"]

    from shlex import join as shlex_join

    with TemporaryDirectory(prefix="row-probe-") as tmp:
        work = Path(tmp)
        base = read("init", "init", "base.json", "--name", "Colonnade")["project_sha256"]
        op = {"op": "array", "id": "post", "fields": {"objectId": 12005, "assembly": "Colonnade",
                                                      "at_cm": [50000, 51000, 1200]},
              "axes": [{"count": 2, "step_cm": [0, 600, 0]}, {"count": 50, "step_cm": [200, 0, 0]}]}
        read("create_fixture", "compose", "base.json", "-", "--out", "col.pugc",
             body={"schema": 1, "base_sha256": base, "operations": [op]})
        shutil.copyfile(work / "col.pugc", work / "bare.pugc")
        read("import_without_receipt", "import", "bare.pugc", "bare.json")
        overview = read("discover_unknown_rows", "inspect", "bare.json", "--summary")
        assert [(row["axis"], row["cross_cm"], row["count"], row["step_cm"]) for row in overview["rows"]] == [
            ("X", 51000, 50, 200), ("X", 51600, 50, 200)]
        # The benchmark task supplies a viewpoint on the low-Y side; the
        # CLI itself assigns no "far" role and accepts only the chosen row ID.
        row = max(overview["rows"], key=lambda row: row["cross_cm"])
        read("save_explicit_row", "inspect", "bare.json", "--summary", "--row", row["row"],
             "--expect-project-sha256", overview["project_sha256"], "--save-selection", "far.json")
        snapshot = json.loads((work / "far.json").read_text())
        assert [entry["source_ref"]["record_index"] for entry in snapshot["state"]] == list(range(50, 100))
        request = {"schema": 1, "base_sha256": overview["project_sha256"], "operations": [
            {"op": "transform_set", "selection_file": "far.json", "expect_count": 50, "translate_cm": [0, 100, 0]}]}
        draft = read("dry_run", "edit", "bare.json", "-", "--dry-run", body=request)
        assert draft["changes_count"] == 50
        original = json.loads((work / "bare.json").read_text())
        applied = read("apply", "edit", "bare.json", "-", body=request)
        assert applied["result_sha256"] == draft["result_sha256"]
        confirmed = read("confirmation", "inspect", "bare.json", "--id", snapshot["ids"][-1])
        assert [59800, 51700, 1200] in [*confirmed["shared"].values(), *confirmed["rows"][0]]
        records = json.loads((work / "bare.json").read_text())["instances"]
        assert records[:50] == original["instances"][:50]
        assert all(record["spawnTransform"]["translation"]["z"] == 1200 for record in records)
        inline = {**request, "operations": [{"op": "transform_set", "select": {"assembly": "Colonnade",
                       "bounds_cm": [49000, 51500, 0, 61000, 51700, 3000], "by": "pivot"},
                       "expect_count": 50, "translate_cm": [0, 100, 0]}]}
        explicit = {**request, "operations": [{"op": "update", "id": f"post-1-{i}",
                         "fields": {"at_cm": [50000 + 200 * i, 51700, 1200]}} for i in range(50)]}
        for key, value in (("inline_request_tokens", inline), ("explicit_request_tokens", explicit)):
            metrics[key] = len(tokens(json.dumps(value, separators=(",", ":"))))
    assert metrics["discover_unknown_rows"]["stdout"] <= 500
    assert metrics["inline_request_tokens"] <= 150
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pugc", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.pugc.resolve()), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
