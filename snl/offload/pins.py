"""Repository pins and the package constraints for the remote VM (work-list item 2).

Order of precedence for each repository:
  1. an explicit ``--pin name=<sha>`` (recorded as source "cli");
  2. the job's recorded revisions: ``<job>/JOB_RECORD.json`` -> ``repositories.<name>`` (a sha string or
     {"commit": sha}) or ``<job>/offload_pins.json`` -> ``{name: sha}``;
  3. steltic_nonlinear only: the commit of the code running this command, provided the checkout is clean (no tracked
     modification) and that commit is contained in ``origin/main`` as last fetched -- "new jobs on clean main".

steltic (the HR engine; needed only when the DDM runs: it regenerates the load combinations) has no fallback: a DDM
offload without a recorded or explicit steltic pin is refused rather than run on a guessed engine revision.
"""
from __future__ import annotations

import json
import pathlib
import re
import subprocess

from . import settings as S

SHA_RX = re.compile(r"^[0-9a-f]{7,40}$")
DEFAULT_CONSTRAINTS = pathlib.Path(__file__).with_name("constraints.txt")


class PinError(RuntimeError):
    pass


def _git(repo, *args) -> tuple[int, str]:
    try:
        p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as ex:
        return 1, str(ex)
    return p.returncode, (p.stdout or "").strip()


def code_repo_root() -> pathlib.Path:
    import snl
    return pathlib.Path(snl.__file__).resolve().parents[1]


def local_code_pin(repo=None) -> dict:
    """The running steltic_nonlinear checkout as a pin, or raise PinError when it is not clean main."""
    repo = pathlib.Path(repo or code_repo_root())
    rc, sha = _git(repo, "rev-parse", "HEAD")
    if rc != 0 or not SHA_RX.match(sha or ""):
        raise PinError("steltic_nonlinear: cannot read the commit of %s (not a git checkout?); pass --pin steltic_nonlinear=<sha>" % repo)
    rc, dirty = _git(repo, "status", "--porcelain", "--untracked-files=no")
    if rc != 0 or dirty:
        raise PinError("steltic_nonlinear: the checkout %s has local modifications -- the VM installs the pushed commit only, "
                       "so a local edit would not be what runs. Commit and push to main, or use --include-overlay / --pin." % repo)
    rc, _ = _git(repo, "merge-base", "--is-ancestor", sha, "origin/main")
    if rc != 0:
        raise PinError("steltic_nonlinear: commit %s is not on origin/main (as last fetched). Offload runs clean main by default; "
                       "pass --pin steltic_nonlinear=<pushed sha> to choose another pushed commit explicitly." % sha[:12])
    return {"sha": sha, "source": "running checkout %s (clean, on origin/main)" % repo}


def recorded_pins(job) -> dict:
    out = {}
    job = pathlib.Path(job)
    rec = S.read_json(job / "JOB_RECORD.json", {}) or {}
    for name, v in (rec.get("repositories") or {}).items():
        sha = v.get("commit") if isinstance(v, dict) else v
        if isinstance(sha, str) and SHA_RX.match(sha):
            out[name] = {"sha": sha, "source": "JOB_RECORD.json repositories.%s" % name}
    for name, sha in (S.read_json(job / "offload_pins.json", {}) or {}).items():
        if isinstance(sha, str) and SHA_RX.match(sha):
            out[name] = {"sha": sha, "source": "offload_pins.json"}
    return out


def resolve(job, cli_pins: list[str] | None, need_steltic: bool, code_repo=None) -> dict:
    pins = recorded_pins(job)
    for item in cli_pins or []:
        name, _, sha = item.partition("=")
        if name not in S.REPO_URLS or not SHA_RX.match(sha.strip()):
            raise PinError("--pin expects name=<sha> with name in %s, got %r" % (sorted(S.REPO_URLS), item))
        pins[name] = {"sha": sha.strip(), "source": "cli"}
    if "steltic_nonlinear" not in pins:
        pins["steltic_nonlinear"] = local_code_pin(code_repo)
    if need_steltic and "steltic" not in pins:
        raise PinError("steltic: the DDM needs the HR engine (steel_engine) of the revision this job was designed with; no "
                       "repositories.steltic in JOB_RECORD.json / offload_pins.json -- pass --pin steltic=<sha>")
    if not need_steltic:
        pins.pop("steltic", None)
    for name, v in pins.items():
        v["url"] = S.REPO_URLS.get(name)
    return {k: pins[k] for k in sorted(pins) if k in S.REPO_URLS}


def constraints(path=None) -> dict:
    p = pathlib.Path(path) if path else DEFAULT_CONSTRAINTS
    text = p.read_text(encoding="utf-8")
    return {"path": str(p), "text": text, "sha256": S.sha256_bytes(text.encode("utf-8"))}


def describe(pins: dict) -> str:
    return "; ".join("%s @ %s (%s)" % (k, v["sha"][:12], v["source"]) for k, v in pins.items())


def dump(pins) -> str:
    return json.dumps(pins, indent=1)
