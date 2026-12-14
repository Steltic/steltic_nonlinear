"""Repository pins and the package constraints for the remote VM (work-list item 2).

Order of precedence for each repository:
  1. an explicit ``--pin name=<sha>`` (recorded as source "cli");
  2. the job's recorded revisions: ``<job>/JOB_RECORD.json`` -> ``repositories.<name>`` (a sha string or
     {"commit": sha}) or ``<job>/offload_pins.json`` -> ``{name: sha}``;
  3. steltic_nonlinear only: the commit of the code running this command, provided the checkout is clean (no tracked
     modification) and that commit is contained in ``origin/main`` as last fetched -- "new jobs on clean main".

steltic (the HR engine) has no fallback: an offload that needs it without a recorded or explicit steltic pin is refused
rather than run on a guessed engine revision. It is needed (``hr_engine_need``) when the DDM runs (it regenerates the
load combinations) AND whenever the job is an HR package with a cfg.py: every step executes cfg.py through
steltic_ddm.ingest.load_cfg, which imports the HR engine (engine3d). Without the engine on the VM the cfg could not be
executed there and the pushover / NLRHA design basis would come from fallbacks (ex8-nl-r1 finding B-2).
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


def local_checkout(name, code_repo=None):
    """The local checkout used to expand an abbreviated pin: steltic_nonlinear = the running code, steltic = the HR
    engine of $STELTIC_ENGINE_DIR (a folder inside that repository)."""
    import os
    if name == "steltic_nonlinear":
        return pathlib.Path(code_repo or code_repo_root())
    if name == "steltic" and os.environ.get("STELTIC_ENGINE_DIR"):
        return pathlib.Path(os.environ["STELTIC_ENGINE_DIR"])
    return None


def full_sha(name, sha, code_repo=None, repo=None) -> str:
    """RF-29 smoke finding: the VM fetches the pinned commit by sha (`git fetch --depth 1 origin <sha>`), which needs the
    full 40-character sha -- an abbreviated one fails there with exit 128. An abbreviated pin is expanded here from the
    local checkout (`git rev-parse --verify <sha>^{commit}`), or refused when it does not resolve."""
    sha = sha.strip().lower()
    if len(sha) == 40:
        return sha
    repo = repo or local_checkout(name, code_repo)
    if repo is not None:
        rc, out = _git(repo, "rev-parse", "--verify", "--quiet", sha + "^{commit}")
        if rc == 0 and re.match(r"^[0-9a-f]{40}$", out or ""):
            return out
    raise PinError("%s: the abbreviated commit %r could not be expanded to a full sha%s; the VM can fetch a commit only by its "
                   "full 40-character sha -- pass --pin %s=<full sha>" % (name, sha, (" in %s" % repo) if repo else "", name))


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


def hr_engine_need(job, steps) -> tuple[bool, str]:
    """(needed, why) -- whether the VM needs the HR engine (the steltic pin) for these steps.

    * the DDM is a step: it regenerates the load combinations with the engine;
    * the job is an HR package (design/calc_package.json, no design/calc_package_cfs.json) with a cfg.py: the
      pushover, the NLRHA and the DDM all execute cfg.py through steltic_ddm.ingest.load_cfg, which imports the HR
      engine before the cfg runs (and the cfg itself imports engine modules), so cfg.py is executable on the VM only
      with the engine there.
    CFS packages (calc_package_cfs.json) are executed with the CFS engine, which offload does not install: not needed
    here (disclosed by the caller's run record, unchanged behaviour)."""
    job = pathlib.Path(job)
    steps = list(steps or [])
    if "ddm" in steps:
        return True, "the DDM step regenerates the load combinations with the HR engine"
    cfg = job / "cfg.py"
    hr_pkg = (job / "design" / "calc_package.json").is_file() and not (job / "design" / "calc_package_cfs.json").is_file()
    if cfg.is_file() and hr_pkg:
        mods = sorted(_cfg_imports(cfg))
        return True, ("the job's cfg.py is executed through the HR engine (steltic_ddm.ingest.load_cfg imports engine3d)%s"
                      % ("; cfg.py imports %s" % ", ".join(mods) if mods else ""))
    return False, ""


def _cfg_imports(cfg_path) -> set:
    """Top-level module names that cfg.py imports (parsed, never executed); empty set when it does not parse."""
    import ast
    try:
        tree = ast.parse(pathlib.Path(cfg_path).read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError, OSError):
        return set()
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            out.add(n.module.split(".")[0])
    return out


def resolve(job, cli_pins: list[str] | None, need_steltic: bool, code_repo=None, why_steltic: str = "") -> dict:
    pins = recorded_pins(job)
    for item in cli_pins or []:
        name, _, sha = item.partition("=")
        if name not in S.REPO_URLS or not SHA_RX.match(sha.strip()):
            raise PinError("--pin expects name=<sha> with name in %s, got %r" % (sorted(S.REPO_URLS), item))
        pins[name] = {"sha": sha.strip(), "source": "cli"}
    if "steltic_nonlinear" not in pins:
        pins["steltic_nonlinear"] = local_code_pin(code_repo)
    if need_steltic and "steltic" not in pins:
        raise PinError("steltic: the VM needs the HR engine (steel_engine) of the revision this job was designed with (%s); no "
                       "repositories.steltic in JOB_RECORD.json / offload_pins.json -- pass --pin steltic=<sha>"
                       % (why_steltic or "the DDM regenerates the load combinations"))
    if not need_steltic:
        pins.pop("steltic", None)
    for name, v in pins.items():
        if name in S.REPO_URLS and len(v["sha"]) != 40:
            v["given"] = v["sha"]
            v["sha"] = full_sha(name, v["sha"], code_repo)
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
