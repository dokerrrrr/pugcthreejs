"""Audit archived Dot artifacts without running the map validators or editing submissions."""
from collections import Counter, defaultdict
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "results"
WORK = ROOT / "work/dot"
os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(ROOT / "work/tiktoken"))
import tiktoken

ENCODERS = {k: tiktoken.get_encoding(k + "_base") for k in ("o200k", "cl100k")}
KEYS = ("utf8", *ENCODERS)
T_D_SHA = "d93e7b2bcf0390923d202c94041700aa5966138c030163abdccfc9699350b319"
KINDS = ("archived_wire", "minified_wire", "authored", "authored_minified_wire")
SECTION = dict(X="square", Y="square", XE="square", YE="square",
               O="garden", L="garden", W="garden", T="gallery")
NEEDED = dict(square=({"X", "XE"}, {"Y", "YE"}), garden=({"O", "L", "W"},), gallery=({"T"},))


def count(s):
    return {"utf8": len(s.encode("utf-8")),
            **{k: len(v.encode_ordinary(s)) for k, v in ENCODERS.items()}}


def plus(*pieces):
    return {k: sum(p[k] for p in pieces) for k in KEYS}


def delta(a, b):
    return {k: a[k] - b[k] for k in KEYS}


def total_text(*pieces):
    return plus(*(count(p) for p in pieces))


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def reject_duplicate_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON keys")
    return obj


def minify(s, phase, form):
    if form not in ("B", "G"):
        return s, False
    chunks = re.split(r"(?m)^---[ \t]*$", s) if phase in ("X", "Y", "T") else [s]
    try:
        j = [json.loads(c, object_pairs_hook=reject_duplicate_keys) for c in chunks]
        if not all(isinstance(c, (dict, list)) for c in j):
            return s, False
        new = "\n---\n".join(compact(c) for c in j)
    except (ValueError, TypeError):
        return s, False
    if s.endswith("\n"):
        new += "\n"
    assert [json.loads(c) for c in new.split("\n---\n")] == j
    return new, True


def format_block(s, phase):
    """Identify formatting instruction lines only; keep task, coordinates and state."""
    lines = s.splitlines(keepends=True)
    if phase in ("X", "Y"):
        i = next(i for i, p in enumerate(lines) if p.startswith("Каждый план"))
        idx = [i - 1, i] if lines[i - 1].startswith("Имена id") else [i]
    elif phase in ("XE", "YE"):
        i = next(i for i, p in enumerate(lines) if p.startswith("Новая сессия"))
        idx = [i - 1]
    else:
        idx = [len(lines) - 1]
    block = "".join(lines[i] for i in idx).removesuffix("\n")
    rest = "".join(p for i, p in enumerate(lines) if i not in idx)
    return block, rest.removesuffix("\n")


def replay(row):
    """Replay only the exact trusted generator pinned by digest, never archive code in general."""
    src = row["author_source"].encode("utf-8")
    sha = hashlib.sha256(src).hexdigest()
    assert sha == T_D_SHA, "refusing to run a changed generator"
    archived = row["answer"].encode("utf-8")
    process = subprocess.run([sys.executable, "-I", "-B", "-"], input=src,
                             capture_output=True, check=True, timeout=5)
    result = process.stdout
    local = WORK / "log/D/T/1.txt"
    assert not process.stderr and result == archived
    assert not local.exists() or result == local.read_bytes()
    api = ROOT / "docs/API.md"
    excerpt = "".join(api.read_text(encoding="utf-8").splitlines(keepends=True)[114:202])
    return dict(source_sha256=sha, archived_sha256=hashlib.sha256(archived).hexdigest(),
                replay_sha256=hashlib.sha256(result).hexdigest(), byte_equal=True,
                local_submission_checked=local.exists(), source=count(src.decode()),
                generated=count(result.decode()), stdout_only_doc_excerpt=count(excerpt),
                json_blocks=len(result.decode().split("\n---\n")))


def controls_report():
    """Positive control fixtures; reproduce the formatting of controls.py, not model traffic."""
    rows = [
        ["p0",12088,38800,50500,1058.59375,0,1,1,.9],
        ["p1",12088,39900,50500,1058.59375,0,1,1,1.1],
        ["p2",12088,41100,50500,1058.59375,0,1,1,1.4],
        ["p3",12088,38900,51500,1058.59375,0,1,1,.8],
        ["p4",12088,39900,51500,1058.59375,0,1,1,1.2],
        ["beacon",12088,41100,51500,1058.59375,0,1,1,1.7],
        ["turn",16052,39500,50300,1058.59375,24,1,1,1],
        ["s",16052,40500,51700,1058.59375,0,1,1,1],
    ]
    ops = [dict(op="add", id=k, fields=dict(objectId=m, at_cm=[x,y,z],
                yaw_deg=a, scale=[sx,sy,sz])) for k,m,x,y,z,a,sx,sy,sz in rows]
    args = [",".join(map(repr, r)) for r in rows]
    o = dict(B=json.dumps(ops), P="\n".join("a("+r+")" for r in args),
             H="\n".join("part("+r+")" for r in args),
             Q="INSERT INTO p VALUES "+",".join("("+r+")" for r in args)+";",
             G=json.dumps({"out":"final","nodes":{"batch":{"rows":rows},"final":{"join":["batch"]}}}))
    l = dict(B='[{"op":"update","id":"turn","fields":{"yaw_deg":41}}]',
             P="rotate('turn',17)", Q="UPDATE p SET yaw=yaw+17 WHERE id='turn';",
             G='{"from":"@saved","where":{"id":"turn"},"dyaw":17}',
             H="select(id='turn').one().rotate(dyaw=17)")
    w = dict(B=json.dumps([{"op":"update","id":r[0],"fields":{"at_cm":[r[2]+70,r[3],r[4]]}}
                          for r in rows if r[1]==16052]),
             P="for r in rows:\n    if r[1]==16052: move(r[0],70,0)",
             Q="UPDATE p SET x=x+70 WHERE oid=16052;",
             G='{"from":"@saved","where":{"oid":16052},"dx":70}',
             H="select(oid=16052).move(dx=70)")
    tables = {}
    for f in "BPQGH":
        stages = dict(O=o[f], L=l[f], W=w[f])
        tables[f] = dict(raw=total_text(*stages.values()),
                         normalized=total_text(*(minify(s,k,f)[0] for k,s in stages.items())),
                         stages={k: count(s) for k,s in stages.items()})
    log = WORK / "controls/controls.json"
    evidence = None
    if log.exists():
        records = json.loads(log.read_bytes())
        by = Counter((f, phase, expected, observed) for f,phase,expected,observed,*_ in records)
        assert len(by)==30 and all(k[2]==k[3] and n==1 for k,n in by.items())
        evidence = dict(cases=len(records), accepted=sum(r[3] for r in records),
                        rejected=sum(not r[3] for r in records))
    return dict(metrics=tables, local_evidence=evidence)


def run(path):
    archive = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]
    selection = {r["who"]: r for r in archive if r.get("phase")=="select"}
    attempts = [r for r in archive if r.get("case") in SECTION]
    assert len(selection)==5
    groups, efforts = defaultdict(list), []
    for r in attempts:
        assert count(r["prompt"])["utf8"] == r["input_utf8"]
        assert count(r["answer"])["utf8"] == r["output_utf8"]
        c, f = r["case"], r["form"]
        normalized, is_json = minify(r["answer"], c, f)
        author = r["author_source"]
        words = r["answer"] if author is None else author
        sources = dict(archived_wire=r["answer"], minified_wire=normalized,
                       authored=words, authored_minified_wire=normalized if author is None else words)
        static, task = format_block(r["prompt"], c)
        groups[SECTION[c], f].append(dict(record=r, sources=sources, syntax=static, task=task))
        efforts.append(dict(who=r["who"], case=c, form=f, attempt=r["attempt"], ok=r["ok"],
                            output={k:count(v) for k,v in sources.items()},
                            card=count(r["prompt"]), feedback=count(r["feedback"]),
                            syntax_standalone=count(static), task_without_syntax=count(task),
                            json_normalized=is_json, has_generator=author is not None))
    totals = defaultdict(dict)
    for (section,f), group in groups.items():
        input_cold, input_once, input_warm = [], [], []
        syntax_blocks, chains, attributions = set(), defaultdict(dict), []
        for g in group:
            r, syntax, task = g["record"], g["syntax"], g["task"]
            c, phase_attempt = r["case"], r["attempt"]
            key = (r["author"], c[0]) if section=="square" else (r["author"], "-")
            chains[key][c] = r["ok"]
            if phase_attempt != 1:
                continue
            input_cold.append(r["prompt"])
            input_once.append(task if syntax in syntax_blocks else r["prompt"])
            input_warm.append(task)
            syntax_blocks.add(syntax)
            if c in ("X", "Y"):
                attributions.append(r["author"])
        selection_in = [selection[w]["prompt"] for w in attributions]
        selection_out = [selection[w]["answer"] for w in attributions]
        modes = {}
        for kind in KINDS:
            output = total_text(*selection_out, *(g["sources"][kind] for g in group))
            modes[kind] = dict(
                output=output,
                cold=plus(total_text(*input_cold, *selection_in), output,
                          total_text(*(g["record"]["feedback"] for g in group))),
                once=plus(total_text(*input_once, *selection_in), output,
                          total_text(*(g["record"]["feedback"] for g in group))),
                learned=plus(total_text(*input_warm, *selection_in), output,
                             total_text(*(g["record"]["feedback"] for g in group))),
            )
        in_counts = {k:total_text(*s, *selection_in) for k,s in
                     dict(cold=input_cold, once=input_once, learned=input_warm).items()}
        ok = sum(set(r) in NEEDED[section] and all(r.values()) for r in chains.values())
        totals[section][f] = dict(
            input=in_counts, visible_syntax_once=delta(in_counts["once"],in_counts["learned"]),
            visible_syntax_repeated=delta(in_counts["cold"],in_counts["once"]),
            distinct_syntax_blocks=len(syntax_blocks), modes=modes,
            submitted=len(group), chains=len(chains), verified=ok,
            attributions=len(attributions),
            cli_calls=sum(len(g["record"]["cli"]) for g in group),
            cli_stdout_utf8=sum(e["bytes"] for g in group for e in g["record"]["cli"]))
    gallery = totals["gallery"]
    return dict(
        archive_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), tiktoken=tiktoken.__version__,
        counts=dict(selection=len(selection), submissions=len(attempts),
                    rejected=sum(not a["ok"] for a in attempts),
                    cli_calls=sum(len(a["cli"]) for a in attempts),
                    cli_stdout_utf8=sum(e["bytes"] for a in attempts for e in a["cli"])),
        selection_physical=total_text(*(r["prompt"] for r in selection.values()),
                                      *(r["answer"] for r in selection.values())),
        controls=controls_report(), attempts=efforts, totals=totals,
        gallery_authored_B_minus_P={k:delta(gallery["B"]["modes"]["authored"][k],
                                             gallery["P"]["modes"]["authored"][k])
                                   for k in ("output","cold","learned")},
        replay_D_T=replay(next(a for a in attempts if a["case"]=="T" and a["who"]=="D")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempts", type=Path, default=OUT / "attempts.jsonl")
    args = parser.parse_args()
    print(json.dumps(run(args.attempts), ensure_ascii=False, indent=2))
