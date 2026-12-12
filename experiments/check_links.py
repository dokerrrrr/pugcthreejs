"""Check inline Markdown targets in the committed research tree and optional GitHub issue snapshot.

This is deliberately offline. Repository links use actual Git objects, never a file from work/.
Other sites are inventoried separately and are not treated as verified by this program.
"""
from __future__ import annotations

import argparse
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import posixpath
import re
import subprocess
import unicodedata
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BRANCH = "research/ai-native-v2"
REPO = "/dokerrrrr/pugcthreejs"
SCOPE = ("docs/research/", "docs/architecture/", "experiments/")
LINKS = re.compile(r"\]\(([^\s)]+)\)")
COMMIT = re.compile(r"[0-9a-f]{40}")


def require(test, message):
    if not test:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


@lru_cache(maxsize=None)
def tree(rev):
    require(COMMIT.fullmatch(rev), rev)
    require(git("cat-file", "-t", rev).strip() == b"commit", rev)
    files = {}
    for item in git("ls-tree", "-rz", "-t", rev).split(b"\0"):
        if item:
            meta, path = item.decode().split("\t", 1)
            files[path] = meta.split()[1]
    return files


def blob(rev, path):
    return git("show", f"{rev}:{path}").decode()


@lru_cache(maxsize=None)
def headings(rev, path):
    """GitHub-style slugs for the plain ATX titles used in this study."""
    used = set()
    fence = False
    for line in blob(rev, path).splitlines():
        if line.startswith(("```", "~~~")):
            fence = not fence
        m = re.fullmatch(r"#{1,6} +(.+)", line)
        if fence or not m:
            continue
        title = m.group(1).strip().lower()
        base = "".join(c for c in title if c in " -_" or unicodedata.category(c)[0] in "LMN")
        base = base.replace(" ", "-")
        key, i = base, 0
        while key in used:
            i += 1
            key = f"{base}-{i}"
        used.add(key)
    return used


def target(rev, path, fragment, kind=None):
    entry = tree(rev).get(path, "tree" if not path else None)
    require(entry and (not kind or entry == kind), f"{rev}:{path} ({kind or 'file or folder'})")
    if fragment:
        if re.fullmatch(r"L\d+(-L\d+)?", fragment):
            lines = [int(n) for n in re.findall(r"\d+", fragment)]
            require(entry == "blob" and 1 <= lines[0] <= lines[-1] <= len(blob(rev, path).splitlines()),
                    f"line range {path}#{fragment}")
        else:
            require(path.endswith(".md") and fragment in headings(rev, path), f"{path}#{fragment}")


def examine(head, origin, link, issues):
    url = urlsplit(link)
    path = unquote(url.path)
    fragment = unquote(url.fragment)
    if not url.scheme:
        require(origin and not url.netloc and not path.startswith("/"), "Relative link outside docs")
        file = posixpath.normpath(posixpath.join(posixpath.dirname(origin), path)) if path else origin
        target(head, file, fragment)
        return "relative"
    if url.hostname != "github.com" or not (path == REPO or path.startswith(REPO + "/")):
        return "external"
    require(url.scheme == "https", link)
    rel = path[len(REPO):].strip("/")
    if not rel:
        return "repository"
    op, _, rest = rel.partition("/")
    if op == "issues":
        require(rest.isdecimal() and int(rest) in issues, link)
        return "issues"
    require(op in ("commit", "commits", "tree", "blob"), link)
    if rest == BRANCH or rest.startswith(BRANCH + "/"):
        rev, file = head, rest[len(BRANCH):].lstrip("/")
    else:
        rev, _, file = rest.partition("/")
    if op in ("commit", "commits"):
        require(not file and not fragment, link)
        target(rev, "", "", "tree")
    else:
        target(rev, file, fragment, op)
    return "git"


def audit(issue_file=None):
    head = git("rev-parse", "HEAD").decode().strip()
    sources = [(path, path, blob(head, path)) for path in tree(head)
               if path.startswith(SCOPE) and path.endswith(".md")]
    baseline = json.loads(blob(head, "docs/research/baseline.json"))
    if issue_file:
        records = [json.loads(line) for line in issue_file.read_text().splitlines()]
        sources.extend((f"Issue {r['issue_number']}", None, r["body"]) for r in records
                       if r["title"].startswith("[AI V2]"))
    else:
        records = baseline["issues"]
    issues = {r["issue_number"] for r in records}
    require(len(issues) == len(records), "Duplicate issue in snapshot")
    counts = Counter()
    external = set()
    errors = []
    for label, base, text in sources:
        for m in LINKS.finditer(text):
            link = m.group(1)
            try:
                category = examine(head, base, link, issues)
            except (ValueError, subprocess.CalledProcessError) as exc:
                errors.append(f"{label} {link} → {exc}")
                continue
            counts[category] += 1
            if category == "external":
                external.add(link)
            elif urlsplit(link).fragment:
                counts["fragments"] += 1
    require(not errors, "\n".join(errors))
    return dict(head=head, sources=len(sources), counts=counts, external_unchecked=len(external))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issues", type=Path, help="GitHub search snapshot as in audit_evidence.py")
    print(json.dumps(audit(parser.parse_args().issues), ensure_ascii=False, indent=2))
