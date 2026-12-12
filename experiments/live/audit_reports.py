"""Reconcile published ledgers, prompts and reports without inference, map writes or CLI replay."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import choice
import choice_report
import compare
import cycle
import cycle_report
import profile_report
import profile_spec
import progress
import resume
from resume import require
import vision_review

RESULTS = resume.RESULTS
COMPARISONS = RESULTS / "comparisons"
RECORD = COMPARISONS / "physical.json"


def read(path):
    return json.loads(resume.read(path))


def same(path, calculated):
    # Reports can include Python tuples, int keys and Counters. Compare their actual JSON forms.
    value = json.loads(json.dumps(calculated, allow_nan=False))
    require(read(path) == value, f"Changed report: {path}")
    return value


def token_meta(model, data):
    require(data["model"] == model and data["gguf_sha256"] == cycle.MODELS[model][3]
            and data["engine"] == "0.3.38", model)


def token_counts(rows, counts, retry):
    """Check aggregate accounting, not tokenization. --tokenizer needs the real GGUF."""
    first = sum(r["prompt_tokens"] for r in rows if not retry(r))
    other = sum(r["prompt_tokens"] for r in rows if retry(r))
    require(counts["verified_prompts"] == len(rows) and counts["first_input"] == first, "First input")
    repeated = counts.get("repeated_prefix", 0)
    require(0 <= repeated <= other and repeated + counts.get("retry_rest", 0) == other, "Retry input")


def physical(rows, retry, calls, prompts):
    """Each line represents an actual call. Do not spread shared costs over alternatives here."""
    for row in rows:
        require(row["prompt_tokens"] > 0 and row["completion_tokens"] >= 0, "Token sign")
        require(row["prompt_tokens"] + row["completion_tokens"] == row["total_tokens"], "Total")
        require(row["seconds"] >= 0 and isinstance(row["text"], str), "Duration/text")
    return dict(
        attempts=len(rows),
        input=sum(r["prompt_tokens"] for r in rows),
        output=sum(r["completion_tokens"] for r in rows),
        tokens=sum(r["total_tokens"] for r in rows),
        retries=sum(retry(r) for r in rows),
        retry_tokens=sum(r["total_tokens"] for r in rows if retry(r)),
        seconds=round(sum(r["seconds"] for r in rows), 5),
        cli_calls=calls,
        final_read_estimate=sum(r.get("final_read_estimate", 0) for r in rows),
        prompts_nul_delimited_sha256=sha256(
            b"".join((text + "\0").encode() for text in prompts)
        ).hexdigest(),
    )


def short(series, model, history):
    path = RESULTS / series / (model + ".jsonl")
    records = compare.load_trials(RESULTS, series, model)
    if history:
        progress.history(path, resume.read(path))
    counts = read(COMPARISONS / (model + ".tokens.json"))
    token_meta(model, counts)
    by_form = defaultdict(list)
    rows, prompts = [], []
    for case in records:
        for index, (prompt, attempt) in enumerate(compare.prompts(series, case)):
            row = dict(attempt, retry=index > 0)
            rows.append(row)
            prompts.append(prompt)
            by_form[case["interface"]].append(row)
    for fmt, group in by_form.items():
        token_counts(group, counts[series]["forms"][fmt], lambda r: r["retry"])
    total = physical(rows, lambda r: r["retry"], sum(r["calls"] for r in rows), prompts)
    require(total["prompts_nul_delimited_sha256"] == counts[series]["prompts_nul_delimited_sha256"],
            f"Changed prompts: {series} {model}")
    return dict(starts=len(records), **total, jsonl_sha256=cycle.file_sha(path))


class Recorded:
    """Rebuild edit prompts from the published placements. No mutable old session state."""

    @staticmethod
    def memory(task, plans):
        state = plans["B"]["rows"]
        occupied = {tuple(r[2:4]) for r in state}
        return state, next(p for p in cycle.COORDS if cycle.allowed(task, p) and p not in occupied)


def check_prompts(rows, cells):
    data = read(RESULTS / "cycle/input.json")
    plans = {}
    for row in rows:
        t, seed, fmt, phase = (row[k] for k in ("task", "seed", "interface", "phase"))
        key = t, seed, fmt
        if row["attempt"] == 1:
            if phase == "reference":
                source = {"B": {"rows": choice.placements(choice.example(t)[1])}}
            else:
                source = plans.get(key)
            if cells:
                system, user = choice.challenge(t, fmt, phase, Recorded, source)
            else:
                system, user = cycle.challenge(data, t, seed, fmt, phase, Recorded, source)
            turns = [("system", system), ("user", user)]
        require(row["prompt"] == cycle.chat(turns), f"Changed prompt: {row['key']}")
        if row["ok"] and phase == "design":
            plans[key] = row["evidence"]
        if not row["ok"]:
            turns += [("assistant", row["text"]), ("user", cycle.RETRY.format(row["error"]))]


def long_text(name, folder, rows, complete):
    model = rows[0]["model"]
    cells, roof = folder.name == "choice", folder.name == "profile"
    limit = profile_spec.LIMIT if roof else cycle.SET["max_tokens"]
    if roof:
        resume.profile_pairs(resume.read(folder / (model + ".jsonl")), RESULTS, None, {})
    else:
        check_prompts(rows, cells)
    for r in rows:
        require(0 <= r["completion_tokens"] <= limit and r["validation_sec"] >= 0, r["key"])
        require(r["finish"] in ("stop", "length"), r["key"])
        for event in r["cli"]:
            require(event["seconds"] >= 0 and event["bytes"] > 0 and event["args"]
                    and re.fullmatch(r"[0-9a-f]{64}", event["reply_sha"]), r["key"])
    retry = (lambda r: r["phase"] != "first") if roof else (lambda r: r["attempt"] == 2)
    total = physical(rows, retry, sum(len(r["cli"]) for r in rows), (r["prompt"] for r in rows))
    report = folder / (model + ".summary.json")
    counted = folder / (model + ".tokens.json")
    if not complete:
        require(not report.exists() and not counted.exists(), f"Reports for incomplete log: {name}")
        return total
    counts = read(counted)
    token_meta(model, counts)
    if cells:
        data = choice_report.report(model, folder)
        for endpoint, steps in choice_report.ENDPOINTS.items():
            token_counts([r for r in rows if r["phase"] in steps], counts[endpoint], retry)
    elif roof:
        cases = profile_report.cases(model, folder)
        data = profile_report.report(model, cases)
        token_counts(rows, counts["actual"], retry)
        for fmt, phases in counts["forms"].items():
            for phase, stats in phases.items():
                subset = [r for (_, _, f), case in cases.items() if f == fmt
                          for r in profile_report.path_for(case, phase)]
                token_counts(subset, stats, retry)
    else:
        data = cycle_report.summarize(model, folder)
        token_counts(rows, counts, retry)
    same(report, data)
    for key in ("attempts", "input", "output", "tokens", "retry_tokens", "seconds",
                "cli_calls", "final_read_estimate"):
        require(total[key] == data["actual"][key], f"Physical discrepancy: {name} {key}")
    return total


def visual(name, folder, rows, complete):
    for row in rows:
        u = row["usage"]
        require(u["prompt_tokens"] + u["completion_tokens"] == u["total_tokens"], row["key"])
        require(row["seconds"] >= 0 and all(n >= 0 for _, n in row["chunks"]), row["key"])
    if complete:
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            vision_review.summarize(name, folder, Path(tmp))
            same(folder / "summary.json", read(Path(tmp) / "summary.json"))
    else:
        require(not (folder / "summary.json").exists(), name)
    return dict(attempts=len(rows), image_presentations=sum(len(r["files"]) for r in rows),
                usage={k: sum(r["usage"][k] for r in rows) for k in
                       ("prompt_tokens", "completion_tokens", "total_tokens")},
                chunks={kind: sum(n for r in rows for k, n in r["chunks"] if k == kind)
                        for kind in sorted({k for r in rows for k, _ in r["chunks"]})},
                seconds=round(sum(r["seconds"] for r in rows), 4))


def reconcile(partial=False, history=False):
    output = {}
    for series in compare.SERIES:
        same(COMPARISONS / (series + ".json"),
             {m: compare.analyze(RESULTS, series, m) for m in cycle.MODELS})
        for model in cycle.MODELS:
            output[series + "-" + model] = short(series, model, history)
    for name, rel in resume.FILES.items():
        path = RESULTS / rel
        saved = resume.read(path)
        stage = progress.inspect(name, saved, b"")
        if history:
            progress.history(path, saved)
        complete = stage["next_key"] is None
        require(complete or partial, f"Incomplete archive: {name} → {stage['next_key']}")
        common = dict(done=stage["done"], total=stage["total"], next_key=stage["next_key"],
                      jsonl_sha256=stage["sha256"])
        if not saved:
            require(not list(path.parent.glob(path.stem + ".*.json")), f"Orphan reports: {name}")
            if name in ("vision", "smol"):
                require(not (path.parent / "summary.json").exists(), f"Orphan report: {name}")
            output[name] = dict(common, attempts=0)
            continue
        rows = cycle.lines(path)
        images = name in ("vision", "smol")
        fn = visual if images else long_text
        summary = path.parent / ("summary.json" if images else path.stem + ".summary.json")
        ready = complete
        if complete and partial and not summary.exists():
            common["awaiting_report"] = True
            ready = False
        output[name] = dict(common, **fn(name, path.parent, rows, ready))
    return output


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="Check committed prefixes in a full clone")
    parser.add_argument("--partial", action="store_true", help="Allow checkpoints with unfinished series")
    parser.add_argument("--verify", action="store_true", help="Match the final physical.json as well")
    args = parser.parse_args()
    result = reconcile(args.partial, args.history)
    if args.verify:
        same(RECORD, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
