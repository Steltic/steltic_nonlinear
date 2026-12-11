"""ch16.py -- load the ASCE 7-22 Chapter 16 rule file (B36).

The repository file nlrha/ch16_params.json is the default. A job copy (`--ch16 <file>`) replaces it for one job, so a
Chapter 16 value can be corrected (or a job decision recorded, e.g. the force-controlled action classes of B1) without
editing the repository. The copy must contain every rule of the repository file (a partial copy is refused, so a rule
can never silently fall back to a default); extra keys are allowed. The copy used is recorded in ch16["_source"]
(kind, path, sha256, verified) and printed in nlrha_report.html, nlrha_package.json and the 16.1.4 criteria document.
"""
from __future__ import annotations
import hashlib, json, os

_HERE = os.path.dirname(os.path.abspath(__file__))
REPO_PATH = os.path.join(_HERE, "ch16_params.json")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def missing_rules(copy, base, prefix=""):
    """Keys of `base` (and of its dict-valued entries, recursively) that `copy` lacks. Keys starting with '_' (notes,
    the recorded source) are not rules."""
    out = []
    for k, v in base.items():
        if str(k).startswith("_"):
            continue
        if k not in copy:
            out.append(prefix + k)
        elif isinstance(v, dict) and isinstance(copy.get(k), dict):
            out += missing_rules(copy[k], v, prefix + k + ".")
    return out


def load(path=None):
    """The Chapter 16 rules: the job copy at `path` when given, else the repository file. Raises ValueError for a job
    copy that lacks a rule of the repository file."""
    repo = json.load(open(REPO_PATH, encoding="utf-8"))
    if not path or os.path.abspath(path) == os.path.abspath(REPO_PATH):
        d = repo
        src = dict(kind="repository", path=REPO_PATH)
    else:
        if not os.path.isfile(path):
            raise ValueError("--ch16 %s: file not found" % path)
        d = json.load(open(path, encoding="utf-8"))
        miss = missing_rules(d, repo)
        if miss:
            raise ValueError("--ch16 %s is not a complete copy of nlrha/ch16_params.json: missing %s -- copy them from "
                             "nlrha/ch16_params.json (rules added by later builds included), or start from a copy of the "
                             "repository file and edit the values (never delete a rule)." % (path, ", ".join(miss)))
        src = dict(kind="job copy", path=os.path.abspath(path))
    src.update(sha256=_sha256(src["path"]), verified=bool(d.get("verified")))
    d["_source"] = src
    return d


def source_text(ch16):
    """One line for reports: which rule file the analysis used."""
    s = (ch16 or {}).get("_source") or {}
    if not s:
        return "nlrha/ch16_params.json (repository; source not recorded by this build)"
    return "%s: %s (sha256 %s…)%s" % (s.get("kind"), s.get("path"), str(s.get("sha256") or "")[:12],
                                      "" if s.get("verified") else " -- verified=false")
