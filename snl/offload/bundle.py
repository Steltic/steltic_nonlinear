"""The offload bundle: what is staged, what is left out and why, and the bundle hash the consent binds to.

Staged (the job inputs `snl run` reads, item 1/5):
  * top level: cfg.py, model_opensees.py, model_static.py, report.html, viewer_3d.html, provenance.json, nl_basis.json,
    hinge_params_collected.json (quotes stripped);
  * design/: calc_package(_cfs).json, member_schedule.csv, connection_demands.csv, design_report.md, member_demands.md,
    pipeline_results.json, consistency_result.json, design_of_record.json;
  * nlrha/site_hazard.json; with --resume and the NLRHA in the steps: nlrha/records/*.pkl and nlrha/gm_scaling.json;
  * every file or folder named by a pass-through `snl run` option (--params, --ch16, --spectrum-file, --site-hazard,
    --records-set folders) under offload_inputs/, with the option rewritten to the VM path;
  * opt-in overlays (--include-overlay, repeatable) under overlays/<k>/, prepended to PYTHONPATH on the VM in the order
    given. NONE by default (user decision 2026-12-11: offload suits new jobs on clean main).
Every staged file passes privacy.prepare_file. The bundle hash covers every staged path and sha256, the pins, the
constraints, the overlays, the steps and the remote arguments: any change needs a new consent.
"""
from __future__ import annotations

import io
import os
import pathlib
import tarfile

from . import pins as P
from . import privacy as PV
from . import settings as S

TOP_FILES = ("cfg.py", "model_opensees.py", "model_static.py", "report.html", "viewer_3d.html", "provenance.json",
             "nl_basis.json", "hinge_params_collected.json")
DESIGN_FILES = ("calc_package.json", "calc_package_cfs.json", "member_schedule.csv", "connection_demands.csv", "design_report.md",
                "member_demands.md", "pipeline_results.json", "consistency_result.json", "design_of_record.json")
REQUIRED = ("cfg.py", "model_opensees.py")
FILE_OPTS = ("--params", "--ch16", "--spectrum-file", "--site-hazard")
MULTI_PATH_OPTS = ("--records-set",)
REFUSED_OPTS = {"--out": "the VM writes into its own copy of the job folder",
                "--steltic-engine": "set by offload from the pinned steltic checkout",
                "--only": "use `snl offload run --only` (the tier plan needs it)",
                "--skip": "use `snl offload run --only`",
                "--resume": "offload passes --resume itself (disable with --no-resume)"}
STEPS = ("pushover", "nlrha", "ddm")


class BundleError(RuntimeError):
    pass


def _rewrite_passthrough(args: list[str]) -> tuple[list[str], list[tuple[pathlib.Path, str]]]:
    """(remote args with __JOB_DIR__ paths, [(local path, bundle rel)]) for the pass-through `snl run` options."""
    out, staged, k = [], [], 0
    toks = list(args or [])
    i = 0
    while i < len(toks):
        t = toks[i]
        opt, eq, val = t.partition("=")
        if opt in REFUSED_OPTS:
            raise BundleError("pass-through option %s is not accepted: %s" % (opt, REFUSED_OPTS[opt]))
        if opt in FILE_OPTS:
            if not eq:
                if i + 1 >= len(toks):
                    raise BundleError("%s needs a file" % opt)
                val = toks[i + 1]; i += 1
            p = pathlib.Path(val)
            if not p.is_file():
                raise BundleError("%s %s: file not found" % (opt, val))
            k += 1
            rel = "offload_inputs/%02d_%s" % (k, p.name)
            staged.append((p.resolve(), rel))
            out += [opt, "__JOB_DIR__/" + rel]
        elif opt in MULTI_PATH_OPTS:
            out.append(opt)
            vals = [val] if eq else []
            while not eq and i + 1 < len(toks) and not toks[i + 1].startswith("--"):
                vals.append(toks[i + 1]); i += 1
            for v in vals:
                p = pathlib.Path(v)
                if p.is_dir():
                    k += 1
                    base = "offload_inputs/%02d_%s" % (k, p.name)
                    for f in sorted(x for x in p.rglob("*") if x.is_file()):
                        staged.append((f.resolve(), base + "/" + f.relative_to(p).as_posix()))
                    out.append("__JOB_DIR__/" + base)
                else:
                    out.append(v)                                # a shipped / indexed set name, passed as is
        else:
            out.append(t)
        i += 1
    return out, staged


def _overlays(paths) -> tuple[list[tuple[pathlib.Path, str]], list[str], list[dict]]:
    staged, pypath, info = [], [], []
    for k, raw in enumerate(paths or [], 1):
        p = pathlib.Path(raw)
        if not p.exists():
            raise BundleError("--include-overlay %s: not found" % raw)
        base = "overlays/%02d" % k
        if p.is_dir():
            files = sorted(x for x in p.rglob("*") if x.is_file() and "__pycache__" not in x.parts)
            staged += [(f.resolve(), "%s/%s/%s" % (base, p.name, f.relative_to(p).as_posix())) for f in files]
            pypath.append("%s/%s" % (base, p.name))
            info.append({"source": str(p.resolve()), "kind": "folder", "pythonpath": "%s/%s" % (base, p.name), "n_files": len(files)})
        else:
            staged.append((p.resolve(), "%s/%s" % (base, p.name)))
            pypath.append(base)
            info.append({"source": str(p.resolve()), "kind": "file", "pythonpath": base, "n_files": 1})
    return staged, pypath, info


def _job_inputs(job: pathlib.Path, steps, resume: bool) -> list[tuple[pathlib.Path, str]]:
    out = [(job / f, f) for f in TOP_FILES if (job / f).is_file()]
    out += [(job / "design" / f, "design/" + f) for f in DESIGN_FILES if (job / "design" / f).is_file()]
    if (job / "nlrha" / "site_hazard.json").is_file():
        out.append((job / "nlrha" / "site_hazard.json", "nlrha/site_hazard.json"))
    if resume and "nlrha" in steps:
        out += [(p, "nlrha/records/" + p.name) for p in sorted((job / "nlrha" / "records").glob("*.pkl"))]
        if (job / "nlrha" / "gm_scaling.json").is_file():
            out.append((job / "nlrha" / "gm_scaling.json", "nlrha/gm_scaling.json"))
    return out


def _not_staged(job: pathlib.Path, staged_src: set) -> list[dict]:
    """Every other file of the job folder, with the reason it stays here (forbidden ones named one by one)."""
    out, counts = [], {}
    for root, dirs, files in os.walk(job):
        r = pathlib.Path(root)
        dirs[:] = [d for d in dirs if not (r == job and d == S.OFFLOAD_DIR) and d != "__pycache__"]
        for fn in files:
            p = r / fn
            if p.resolve() in staged_src:
                continue
            rel = p.relative_to(job).as_posix()
            why = PV.path_reason(pathlib.PurePosixPath(rel))
            if why:
                out.append({"rel": rel, "reason": "never uploaded: " + why})
            else:
                top = rel.split("/", 1)[0] if "/" in rel else "(job folder)"
                counts[top] = counts.get(top, 0) + 1
    out += [{"rel": "%s/*" % k if k != "(job folder)" else "*", "reason": "not an input of the run (%d file(s))" % n}
            for k, n in sorted(counts.items())]
    return out


def build_plan(job, *, steps=None, passthrough=None, overlays=None, resume=True, cli_pins=None,
               constraints_path=None, code_repo=None) -> dict:
    """Everything `pack --dry-run` shows; raises BundleError / PinError, or returns a plan whose `blocked` list
    must be empty before anything can be packed."""
    job = pathlib.Path(job).resolve()
    if not job.is_dir():
        raise BundleError("job folder not found: %s" % job)
    for f in REQUIRED:
        if not (job / f).is_file():
            raise BundleError("required package file %s missing in %s" % (f, job))
    steps = [s for s in STEPS if s in (steps or STEPS)]
    remote_args, pt_staged = _rewrite_passthrough(passthrough)
    ov_staged, pypath, ov_info = _overlays(overlays)
    need_hr, why_hr = P.hr_engine_need(job, steps)                # B-2 (ex8-nl-r1): cfg.py needs the HR engine on the VM
    pins = P.resolve(job, cli_pins, need_steltic=need_hr, code_repo=code_repo, why_steltic=why_hr)
    cons = P.constraints(constraints_path)
    deny = PV.load_denylist(job)
    files, blocked, seen = [], [], set()
    for kind, items in (("input", _job_inputs(job, steps, resume)), ("pass-through", pt_staged), ("overlay", ov_staged)):
        for src, rel in items:
            if rel in seen:
                continue
            seen.add(rel)
            if rel.startswith("nlrha/records/"):
                kind_f = "checkpoint"
            else:
                kind_f = kind
            try:
                data, info = PV.prepare_file(src, rel, deny)
            except PV.PrivacyBlocked as ex:
                blocked.append({"rel": rel, "src": str(src), "reason": str(ex)})
                continue
            files.append({"rel": rel, "src": str(src), "kind": kind_f, "bytes": len(data), "sha256": S.sha256_bytes(data),
                          "src_sha256": S.sha256_file(src), "stripped": info["stripped"], "scan": info["scan"]})
    staged_src = {pathlib.Path(f["src"]).resolve() for f in files} | {pathlib.Path(b["src"]).resolve() for b in blocked}
    plan = {
        "schema": "snl-offload-bundle-1",
        "job": str(job), "job_name": job.name, "created": S.utc_now(),
        "steps": steps, "resume": bool(resume), "passthrough": list(passthrough or []), "remote_args": remote_args,
        "pins": pins, "hr_engine": {"needed": need_hr, "why": why_hr}, "constraints": {"path": cons["path"], "sha256": cons["sha256"]},
        "overlays": ov_info, "pythonpath": pypath,
        "files": files, "blocked": blocked, "not_staged": _not_staged(job, staged_src),
        "stripped_total": sum(len(f["stripped"]) for f in files),
    }
    plan["bundle_sha256"] = S.canonical_sha({
        "files": sorted((f["rel"], f["sha256"]) for f in files), "pins": {k: v["sha"] for k, v in pins.items()},
        "constraints": cons["sha256"], "overlays": [(o["pythonpath"], o["source"]) for o in ov_info],
        "steps": steps, "remote_args": remote_args, "resume": bool(resume)})
    return plan


def staged_bytes(plan: dict) -> dict[str, bytes]:
    """Re-read and re-guard every planned file; refuse if anything changed since the plan was made."""
    deny = PV.load_denylist(plan["job"])
    out = {}
    for f in plan["files"]:
        data, _ = PV.prepare_file(f["src"], f["rel"], deny)
        if S.sha256_bytes(data) != f["sha256"]:
            raise BundleError("%s changed after the bundle was planned; plan again (and ask again)" % f["rel"])
        out[f["rel"]] = data
    return out


def write_tar(path, members: dict[str, bytes]) -> pathlib.Path:
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tarfile.open(tmp, "w:gz") as tf:
        for rel in sorted(members):
            ti = tarfile.TarInfo(rel)
            ti.size = len(members[rel]); ti.mtime = 0; ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(members[rel]))
    os.replace(tmp, path)
    return path


def pack(plan: dict, out=None) -> dict:
    if plan["blocked"]:
        raise BundleError("privacy guard blocked %d file(s): %s" % (len(plan["blocked"]), "; ".join(b["reason"] for b in plan["blocked"])))
    members = staged_bytes(plan)
    out = pathlib.Path(out) if out else S.offload_dir(plan["job"]) / "job_bundle.tar.gz"
    write_tar(out, members)
    man = dict(plan, bundle_path=str(out), bundle_bytes=out.stat().st_size, privacy_guard="PASS")
    S.write_json(out.with_name(out.name.replace(".tar.gz", "") + "_manifest.json"), man)
    return man


def summary_text(plan: dict) -> str:
    L = ["Offload bundle for %s" % plan["job"],
         "  steps: %s   resume: %s" % (", ".join(plan["steps"]), plan["resume"]),
         "  pins: %s" % P.describe(plan["pins"]),
         "  HR engine on the VM: %s" % (("yes, --steltic-engine passed (%s)" % plan["hr_engine"]["why"]) if (plan.get("hr_engine") or {}).get("needed")
                                         else "not needed"),
         "  constraints: %s (sha256 %s)" % (plan["constraints"]["path"], plan["constraints"]["sha256"][:12]),
         "  remote snl run arguments: %s" % (" ".join(plan["remote_args"]) or "(none)"),
         "  overlays: %s" % ("; ".join("%s -> PYTHONPATH %s" % (o["source"], o["pythonpath"]) for o in plan["overlays"]) or "none (default)"),
         "  files to upload (%d, %.1f kB):" % (len(plan["files"]), sum(f["bytes"] for f in plan["files"]) / 1024)]
    for f in plan["files"]:
        L.append("    %-11s %-58s %9d B  sha256 %s%s" % (f["kind"], f["rel"], f["bytes"], f["sha256"][:12],
                                                     ("  (stripped: %s)" % ", ".join(f["stripped"][:4]) + (" ..." if len(f["stripped"]) > 4 else "")) if f["stripped"] else ""))
    if plan["blocked"]:
        L.append("  BLOCKED by the privacy guard (nothing can be packed until these are resolved):")
        L += ["    %s" % b["reason"] for b in plan["blocked"]]
    L.append("  stays on this computer:")
    L += ["    %-50s %s" % (n["rel"], n["reason"]) for n in plan["not_staged"]]
    L.append("  BUNDLE SHA-256: %s" % plan["bundle_sha256"])
    return "\n".join(L)
