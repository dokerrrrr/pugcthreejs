"""Compare installed command paths; the runtime never imports these descriptive probes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
FROZEN = "94d0a882cb4f4a8b98220f30d049daa2c4c9d146c70a829971c224588cd5b069"


def search(binary, cwd, *args, stdin=None):
    res = run([str(binary), "--json", "atlas", *args], input=stdin, text=True,
              capture_output=True, cwd=cwd, check=True)
    envelope = json.loads(res.stdout)
    if envelope.get("status") != "ok":
        raise ValueError(f"Atlas CLI error: {envelope['diagnostics']}")
    return envelope["data"]


def examine(binary, cases, cwd):
    """Return the published first-hit rank and complete independent ID ranking."""
    brief = {"schema": 1, "roles": [{"id": row["id"], "query": row["q"], "limit": 5} for row in cases]}
    roles = search(binary, cwd, "parts", "-", stdin=json.dumps(brief))["roles"]
    rows = []
    for c in cases:
        direct = search(binary, cwd, "find", c["q"], "--limit", "5")
        result = {"id": c["id"]}
        for field, body in (("find", direct), ("parts", roles[c["id"]])):
            ids = [r["objectId"] for r in body["results"]]
            result[field] = {"ids": ids, "rank": next((n for n,i in enumerate(ids,1) if i in c["accept"]), None)}
        rows.append(result)
    summary = {f: {f"top{k}": sum(r[f]["rank"] is not None and r[f]["rank"] <= k for r in rows)
                   for k in (1, 5)} for f in ("find", "parts")}
    return {"results": rows, "summary": summary, "prompt_count": len(rows)}


def main():
    ap = argparse.ArgumentParser(description="Report exact JSON for the ten independently authored queries.")
    ap.add_argument("binary", type=Path, help="Path to an installed pugc, e.g. /tmp/atlas-venv/bin/pugc")
    args = ap.parse_args()
    contents = (HERE / "queries.json").read_bytes()
    if sha256(contents).hexdigest() != FROZEN:
        raise ValueError("Frozen author review queries or labels changed.")
    with TemporaryDirectory() as d:
        report = examine(args.binary.resolve(), json.loads(contents), d)
    print(json.dumps({"fixture_sha256": FROZEN, **report}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
