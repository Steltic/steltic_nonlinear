"""`snl offload run / recover / sweep`: the VM life cycle, the result merge and the run record (items 1, 5-9).

Tier 1: one VM runs `snl run` with the steps asked for.
Tier 2 (auto when the NLRHA is in the steps and the package has >= --tier2-member-threshold members, or --tier 2):
  VM "po" runs the other steps (pushover / DDM); VMs "n1"/"n2" each run half of the NLRHA suite (`snl run --only
  nlrha` with SNL_NLRHA_ONLY_RECORDS); every VM's results go to its own folder colab_offload/sessions/<session>/results;
  only when both shards finished cleanly does an aggregation VM ("agg") rebuild the suite from the record files with
  NLRHA_RESUME_ONLY=1 -- a missing or stale record stops it, nothing is computed there or on this computer. The
  aggregation starts as soon as both shards finish, without waiting for "po" (ex8fix2); a "po" that finishes later
  merges its own step outputs and the comparison sheet is re-rendered locally (`snl report`, recorded). A run in which
  any VM errored or was stopped is "incomplete" (exit 6).
No silent fallbacks: a failed --high-mem allocation stops unless --allow-standard-shape (then disclosed).
Every VM is stopped in `finally`, and the stop is confirmed against `colab sessions`; an unconfirmed stop is a
WARNING in the console, the run record and the exit code (4). `recover` and `sweep` handle VMs whose local runner died.
"""
from __future__ import annotations

import concurrent.futures
import ctypes
import json
import os
import pathlib
import shutil
import socket
import tarfile
import threading
import time
import uuid

from . import bundle as B
from . import colab as C
from . import remote as R
from . import settings as S
from . import slots as SL

RC_OK, RC_ERROR, RC_REMOTE_FAILED, RC_STOP_UNCONFIRMED, RC_INCOMPLETE, RC_CANCELLED = 0, 1, 2, 4, 6, 130
# noblocks (2026-12-12): exit codes 3 (no consent) and 5 (kill switch) are retired with the consent gate and the kill switch
LOG_NAMES = ("remote_solver.log",)
# ex8fix2 (2): what the "po" VM produces for its own steps (merged after an aggregation that ran without it)
PO_OWN_OUTPUTS = ("pushover/", "ddm_", "model_gmnia.py")


def rebuild_sheet(job: pathlib.Path, echo=print) -> dict:
    """ex8fix2 (2): rebuild four_analyses.html / snl_summary.json / the viewer hub on this computer from the merged outputs
    (`python -m snl report <job>`: a render, no analysis). Used only when the aggregation VM ran before the po VM
    finished. Returns {ok, rc, detail, code} for the run record."""
    import subprocess
    import sys
    code = None
    try:
        import snl as _snl
        code = str(pathlib.Path(_snl.__file__).resolve().parent.parent)
    except Exception:                                            # noqa: BLE001
        pass
    try:
        cp = subprocess.run([sys.executable, "-m", "snl", "report", str(job)], capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=900, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as ex:
        return {"ok": False, "rc": None, "detail": str(ex)[:300], "code": code}
    ok = cp.returncode == 0
    echo("[offload] comparison sheet rebuilt on this computer with the pushover/DDM outputs (snl report): %s" % ("ok" if ok else "FAILED rc %s" % cp.returncode))
    return {"ok": ok, "rc": cp.returncode, "detail": ((cp.stdout or "") + (cp.stderr or "")).strip()[-300:], "code": code}
# RF-4 (b): an offload VM aggregates where it runs (high-mem shape) -- it never hands the aggregation over again
VM_ENV = {"SNL_AGG_ROUTE": "local"}
RUN_OUTPUT_INPUTS = ("nlrha/records/", "nlrha/gm_scaling.json")   # uploaded for --resume, rewritten by the run: merged as outputs


class Cancelled(RuntimeError):
    pass


class SliceTimeLimit(RuntimeError):
    pass


# ---------------------------------------------------------------------------------------------- session registry --
class Registry:
    """<job>/colab_offload/sessions.json: every VM this job allocated, its state and the local runner that owns it."""

    def __init__(self, job):
        self.path = S.offload_dir(job) / "sessions.json"
        self.lock = threading.Lock()

    def load(self) -> dict:
        return S.read_json(self.path, {"sessions": {}}) or {"sessions": {}}

    def update(self, session, **kw) -> None:
        with self.lock:
            d = self.load()
            e = d["sessions"].setdefault(session, {"session": session, "created": S.utc_now(), "host": socket.gethostname(), "pid": os.getpid()})
            e.update(kw)
            e["updated"] = S.utc_now()
            S.write_json(self.path, d)


def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if os.name == "nt":
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259                # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# ------------------------------------------------------------------------------------------------- helpers --------
def _extract(tar_path, dest) -> list[str]:
    dest = pathlib.Path(dest).resolve()
    out = []
    with tarfile.open(tar_path, "r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            rel = m.name.lstrip("/\\")
            if not rel or ".." in pathlib.PurePosixPath(rel).parts:
                continue
            target = (dest / rel).resolve()
            if dest not in target.parents:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with tf.extractfile(m) as src, open(target, "wb") as f:
                shutil.copyfileobj(src, f)
            out.append(rel)
    return out


def _count_members(job: pathlib.Path) -> int:
    s = job / "design" / "member_schedule.csv"
    if s.is_file():
        return max(0, len([ln for ln in s.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]) - 1)
    return 0


def _n_records(args: list[str]) -> int:
    for i, t in enumerate(args):
        if t == "--n-records" and i + 1 < len(args):
            return int(args[i + 1])
        if t.startswith("--n-records="):
            return int(t.split("=", 1)[1])
    return 11


def _snl_argv(plan, steps, resume) -> list[str]:
    a = [S.REMOTE_PY, "-m", "snl", "run", "__JOB_DIR__", "--only", *steps]
    if "steltic" in plan["pins"]:
        a += ["--steltic-engine", S.REMOTE_REPOS + "/steltic/steel_engine"]
    if not any(t == "--parallel" or t.startswith("--parallel=") for t in plan["remote_args"]):
        a += ["--parallel", "__AUTO_PARALLEL__"]
    a += list(plan["remote_args"])
    if resume and "nlrha" in steps:
        a.append("--resume")
    return a


# --------------------------------------------------------------------------------------------------- one VM -------
class Ctx:
    def __init__(self, job, plan, opts, client_factory, echo=print):
        self.job = pathlib.Path(job)
        self.plan = plan
        self.opts = opts
        self.client_factory = client_factory
        self.cancel = threading.Event()
        self.reg = Registry(job)
        self.echo = echo
        self.reports: list[dict] = []                          # every slice report, also of a slice that raised
        self.constraints_text = pathlib.Path(plan["constraints"]["path"]).read_text(encoding="utf-8")
        # RF-17: the account-wide Colab slot queue (shared by every job on this computer) and the allocation wait cap
        self.slots = SL.SlotRegistry(override_limit=int(getattr(opts, "session_limit", 0) or 0) or None)
        self.run_epoch = time.time()                           # queue ticket: earlier runs first, then priority, then arrival
        self.alloc_wait_s = 60.0 * float(getattr(opts, "alloc_wait_min", DEFAULT_ALLOC_WAIT_MIN) or 0)
        self.alloc_backoff_s = float(getattr(opts, "alloc_backoff_s", DEFAULT_ALLOC_BACKOFF_S) or DEFAULT_ALLOC_BACKOFF_S)
        self.alloc_backoff_max_s = float(getattr(opts, "alloc_backoff_max_s", DEFAULT_ALLOC_BACKOFF_MAX_S) or DEFAULT_ALLOC_BACKOFF_MAX_S)
        self.slot_poll_s = float(getattr(opts, "slot_poll_s", DEFAULT_SLOT_POLL_S) or DEFAULT_SLOT_POLL_S)


# RF-17 (Ex8 route C attempt 3, 2026-12-12): "Allocation refused (precondition failed)" while another job held the account's
# concurrent-session limit. A refused allocation now waits (slot queue + exponential backoff) up to a configurable cap.
DEFAULT_ALLOC_WAIT_MIN = 360.0      # cap on the wait for a slot / after refusals, per VM (0 = fail on the first refusal)
DEFAULT_ALLOC_BACKOFF_S = 60.0
DEFAULT_ALLOC_BACKOFF_MAX_S = 900.0
DEFAULT_SLOT_POLL_S = 30.0
SLICE_PRIORITY = {"n1": 0, "n2": 0, "agg": 0, "single": 0, "po": 1}   # with few slots the NLRHA shards go before "po"
DEFAULT_UPLOAD_CHUNK_MB = 8.0      # RF-13: Ex8 loop 0 -- a 29.5 MB bundle failed `colab upload` three times (write timeout)


def upload_bundle(cli, session, tar_path, remote, chunk_mb=DEFAULT_UPLOAD_CHUNK_MB, echo=print) -> dict:
    """RF-13: upload the bundle in parts of at most `chunk_mb` MB (each part with the CLI's own retries), then join them
    on the VM and check the byte count and sha256 there. A bundle no larger than one part, or chunk_mb <= 0, goes in one
    `colab upload` as before. Returns {mode, parts, bytes, sha256}; raises ColabError when the join check fails."""
    tar_path = pathlib.Path(tar_path)
    n = tar_path.stat().st_size
    chunk = int(chunk_mb * 1024 * 1024) if chunk_mb and chunk_mb > 0 else 0
    if not chunk or n <= chunk:
        cli.upload(session, tar_path, remote)
        return {"mode": "single", "parts": 1, "bytes": n}
    sha = S.sha256_file(tar_path)
    pdir = tar_path.parent / "_upload_parts" / session
    if pdir.exists():
        shutil.rmtree(pdir, ignore_errors=True)
    pdir.mkdir(parents=True, exist_ok=True)
    parts = []
    try:
        with open(tar_path, "rb") as f:
            i = 0
            while True:
                b = f.read(chunk)
                if not b:
                    break
                pp = pdir / ("%s.part%03d" % (tar_path.name, i))
                pp.write_bytes(b)
                parts.append(pp)
                i += 1
        echo("[offload] uploading %s in %d part(s) of <= %.0f MB (RF-13)" % (tar_path.name, len(parts), chunk_mb))
        for i, pp in enumerate(parts):
            cli.upload(session, pp, "%s.part%03d" % (remote, i))
        cp = cli.exec_code(session, R.join_script(remote, len(parts), sha, n), timeout=900)
        st = R.parse_marker(cp.stdout, "JOIN_STATUS:") or {}
        if not st.get("ok"):
            raise C.ColabError("chunked upload of %s to %s did not verify on the VM: %s" % (tar_path.name, session, st.get("why") or "no JOIN_STATUS"))
    finally:
        shutil.rmtree(pdir, ignore_errors=True)
    return {"mode": "chunked", "parts": len(parts), "chunk_mb": chunk_mb, "bytes": n, "sha256": sha}


def run_slice(ctx: Ctx, role: str, session: str, tar_path, uploaded: dict, argv: list[str], env_extra: dict, run_id: str) -> dict:
    sdir = S.offload_dir(ctx.job) / "sessions" / session
    sdir.mkdir(parents=True, exist_ok=True)
    cli = ctx.client_factory(config=sdir / "colab_config.json")
    o = ctx.opts
    rep = {"session": session, "role": role, "argv": argv, "env": env_extra, "timings": {}, "warnings": []}
    ctx.reg.update(session, run_id=run_id, role=role, state="allocating", config=str(sdir / "colab_config.json"), argv=argv)
    allocated = False
    t0 = time.time()
    slot_held = False
    try:
        # RF-17: queue for an account-wide slot, then allocate; a refusal ("precondition failed") records the detected
        # session limit, gives the slot back and waits (exponential backoff, same ticket) up to --alloc-wait-min
        deadline = t0 + ctx.alloc_wait_s
        ticket = [ctx.run_epoch, SLICE_PRIORITY.get(role, 1), time.time()]
        rep["slot"] = {"registry": str(ctx.slots.path), "wait_s": 0.0, "refusals": 0}
        delay = ctx.alloc_backoff_s
        while True:
            ctx.reg.update(session, state="queued")
            rep["slot"]["wait_s"] += ctx.slots.acquire(session, job=ctx.job.name, role=role, ticket=ticket, deadline=deadline,
                                                       cancel=ctx.cancel, poll_s=ctx.slot_poll_s, echo=ctx.echo)
            slot_held = True
            ctx.reg.update(session, state="allocating")
            cp = cli.new(session, high_mem=not o.standard_shape)
            detail = ((cp.stdout or "") + (cp.stderr or "")).strip()[-400:]
            if cp.returncode == 0 or not SL.is_refusal(detail):
                break
            listing = cli.assignments()
            got = ctx.slots.record_refusal(session, None if listing is None else len(listing))
            rep["slot"]["refusals"] += 1
            rep["slot"]["limit_detected"] = got["limit"]
            ctx.slots.release(session)
            slot_held = False
            if ctx.alloc_wait_s <= 0 or time.time() + delay > deadline:
                raise C.ColabError("allocation of %s refused %d time(s) (account session limit %s; %s active) and the allocation "
                                   "wait cap (--alloc-wait-min %.0f) is reached: %s"
                                   % (session, rep["slot"]["refusals"], got["limit"], got["active"], ctx.alloc_wait_s / 60, detail))
            ctx.echo("[offload] allocation of %s refused (account session limit now %s, %s active); retrying in %.0f s"
                     % (session, got["limit"], got["active"], delay))
            ctx.reg.update(session, state="refused_waiting")
            w0 = time.time()
            if ctx.cancel.wait(delay):
                raise Cancelled("cancelled on this computer while %s waited after an allocation refusal" % session)
            rep["slot"]["wait_s"] += round(time.time() - w0, 1)
            delay = min(delay * 2, ctx.alloc_backoff_max_s)
        rep["slot"]["wait_s"] = round(rep["slot"]["wait_s"], 1)
        shape = "standard" if o.standard_shape else "high-mem"
        if cp.returncode != 0:
            detail = ((cp.stdout or "") + (cp.stderr or "")).strip()[-400:]
            if o.standard_shape or not o.allow_standard_shape:
                raise C.ColabError("could not allocate a %s CPU VM for %s (no fallback; pass --allow-standard-shape to accept a "
                                   "standard VM, which has less memory): %s" % (shape, session, detail))
            ctx.echo("[offload] WARNING: high-mem allocation failed for %s; --allow-standard-shape given: using a standard CPU VM" % session)
            rep["warnings"].append("high-mem allocation failed; standard CPU VM used (--allow-standard-shape): " + detail)
            cp = cli.new(session, high_mem=False)
            if cp.returncode != 0:
                raise C.ColabError("could not allocate a standard CPU VM for %s: %s" % (session, ((cp.stdout or "") + (cp.stderr or ""))[-400:]))
            shape = "standard (fallback)"
        allocated = True
        ctx.slots.note_allocated(session)
        rep["shape"] = shape
        rep["endpoint"] = cli.endpoint(session)
        ctx.reg.update(session, state="allocated", endpoint=rep["endpoint"], shape=shape)
        rep["timings"]["alloc_s"] = round(time.time() - t0, 1)

        t = time.time()
        boot = cli.exec_code(session, R.bootstrap_script(ctx.plan["pins"], ctx.constraints_text), timeout=o.bootstrap_timeout_s)
        rep["vm_facts"] = R.parse_marker(boot.stdout, "VM_FACTS:")
        rep["vm_freeze"] = R.parse_marker(boot.stdout, "VM_FREEZE:")
        rep["vm_code"] = R.parse_marker(boot.stdout, "VM_CODE:")
        rep["timings"]["bootstrap_s"] = round(time.time() - t, 1)
        ctx.reg.update(session, state="bootstrapped", vm_code=rep["vm_code"])

        t = time.time()
        rep["upload"] = upload_bundle(cli, session, tar_path, S.REMOTE_ROOT + "/job_bundle.tar.gz",
                                      float(getattr(o, "upload_chunk_mb", DEFAULT_UPLOAD_CHUNK_MB) or 0), ctx.echo)
        rep["timings"]["upload_s"] = round(time.time() - t, 1)
        rep["bundle_bytes"] = pathlib.Path(tar_path).stat().st_size
        cli.exec_code(session, R.launch_script(ctx.plan["job_name"], argv, env_extra, ctx.plan["pythonpath"]), timeout=600)
        rep["launched"] = S.utc_now()
        ctx.reg.update(session, state="running", launched=rep["launched"])

        t = time.time()
        poll = R.poll_script(ctx.plan["job_name"], uploaded, o.checkpoint_interval_s, o.poll_seconds)
        slice_limit = float(getattr(o, "slice_time_limit_s", 0) or 0)
        while True:
            if ctx.cancel.is_set():
                raise Cancelled("cancelled on this computer")
            if slice_limit and time.time() - t > slice_limit:     # timelimit: runner-level backstop of one VM's solver time
                raise SliceTimeLimit("slice time limit %.0f s reached on this VM (--slice-time-limit-s)" % slice_limit)
            st, last = None, None
            for attempt in range(1, 5):
                try:
                    cp = cli.exec_code(session, poll, timeout=o.checkpoint_interval_s + 300)
                    st = R.parse_marker(cp.stdout, "POLL_STATUS:")
                    break
                except Exception as ex:                          # noqa: BLE001 -- a dropped websocket; the solver keeps running
                    last = ex
                    ctx.echo("[offload] poll of %s failed (attempt %d/4): %s" % (session, attempt, ex))
                    time.sleep(o.poll_seconds)
            if st is None:
                raise C.ColabError("lost contact with %s: %s (the VM is stopped below; `snl offload recover` cannot reach it either)" % (session, last))
            if st.get("has_ckpt_tar"):
                try:
                    ck = sdir / "checkpoints.tar.gz"
                    cli.download(session, S.REMOTE_ROOT + "/checkpoints_sync.tar.gz", ck)
                    _extract(ck, sdir / "checkpoints")
                except Exception as ex:                          # noqa: BLE001
                    ctx.echo("[offload] checkpoint sync of %s skipped: %s" % (session, ex))
            if not st.get("alive"):
                rep["remote_returncode"] = st.get("returncode")
                if st.get("finished_without_exit_code"):
                    rep["warnings"].append("the remote solver process ended without an exit code (killed on the VM?)")
                break
        rep["timings"]["solver_s"] = round(time.time() - t, 1)

        t = time.time()
        res = sdir / "results.tar.gz"
        cli.download(session, S.REMOTE_ROOT + "/results_bundle.tar.gz", res)
        rep["returned_files"] = _extract(res, sdir / "results")
        rep["timings"]["download_s"] = round(time.time() - t, 1)
        ctx.reg.update(session, state="results_downloaded", remote_returncode=rep.get("remote_returncode"))
        return rep
    except BaseException as ex:
        rep["error"] = "%s: %s" % (type(ex).__name__, ex)
        ctx.reg.update(session, state="failed", error=rep["error"][:400])
        raise
    finally:
        if allocated and "returned_files" not in rep and rep.get("launched"):
            # timelimit: an early stop (slice time limit, cancel, lost poll, error) -- pull what exists first
            rep["partial"] = pull_partial(cli, session, ctx.plan["job_name"], uploaded, sdir, rep.get("error") or "stopped early", ctx.echo)
            ctx.reg.update(session, partial=rep["partial"])
            _log_partial(ctx.job, session, rep["partial"])
        if allocated:
            rep.update(stop_and_confirm(cli, session, rep.get("endpoint"), ctx.reg, ctx.echo))
            rep["timings"]["vm_s"] = round(time.time() - t0, 1)
        if slot_held:
            ctx.slots.release(session)
        rep["sdir"] = str(sdir)
        S.write_json(sdir / "slice_report.json", rep)
        ctx.reports.append(rep)


def _reached(pdir: pathlib.Path) -> dict:
    """timelimit: what the partial set shows was reached -- the last pushover progress line (direction, roof u) and the
    NLRHA record checkpoints present."""
    out = {}
    log = pdir / "remote_solver.log"
    if log.is_file():
        import re
        last = None
        for ln in log.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\[pushover (\S+) ([^\]]+)\] step (\d+)\s+roof u ([-0-9.]+) in", ln)
            if m:
                last = dict(direction=m.group(1), phase=m.group(2), step=int(m.group(3)), roof_in=float(m.group(4)))
        if last:
            out["pushover_last_progress"] = last
    recs = sorted(p.name for p in (pdir / "nlrha" / "records").glob("*.pkl")) if (pdir / "nlrha" / "records").is_dir() else []
    if recs:
        out["nlrha_record_checkpoints"] = recs
    if (pdir / "pushover" / "pushover_package.json").is_file():
        out["pushover_package"] = "pushover/pushover_package.json (finished directions; pending ones marked)"
    return out


def pull_partial(cli, session, job_name: str, uploaded: dict, sdir: pathlib.Path, reason: str, echo=print) -> dict:
    """timelimit / partial pull (Admin addition under the user's fix authority, 2026-12-11): before a VM is stopped early,
    bring home whatever it has written (solver log, record checkpoints, finished pushover directions, recorders) into
    colab_offload/sessions/<session>/partial/. Never raises: a failed pull is recorded (what was lost) and the stop goes
    ahead -- VM cost safety wins. The partial set is NOT merged into the job outputs (review it; it is incomplete)."""
    out = {"pulled": False, "reason": reason, "dir": str(sdir / "partial"), "when": S.utc_now()}
    try:
        cp = cli.exec_code(session, R.partial_script(job_name, uploaded), timeout=900, stream=False)
        st = R.parse_marker(cp.stdout, "PARTIAL_STATUS:") or {}
        cli.download(session, S.REMOTE_ROOT + "/partial_bundle.tar.gz", sdir / "partial.tar.gz")
        files = _extract(sdir / "partial.tar.gz", sdir / "partial")
        out.update(pulled=True, n_files=len(files), remote=st, reached=_reached(sdir / "partial"))
        echo("[offload] %s: partial results pulled before the stop (%d file(s), %s) into %s -- INCOMPLETE, not merged"
             % (session, len(files), reason, sdir / "partial"))
    except Exception as ex:                                       # noqa: BLE001 -- the stop must still happen
        out["lost"] = ("partial pull failed (%s: %s); whatever the VM held is lost when it stops"
                       % (type(ex).__name__, str(ex)[:300]))
        echo("[offload] WARNING: %s: %s" % (session, out["lost"]))
    return out


def stop_and_confirm(cli, session, endpoint, reg: Registry, echo=print) -> dict:
    cp = cli.stop(session, endpoint)
    listing = cli.assignments()
    if listing is None:
        ok, why = False, "`colab sessions` could not be read after the stop"
    else:
        hit = [a for a in listing if a["name"] == session or (endpoint and a["endpoint"] == endpoint)]
        ok, why = (not hit), ("still listed by `colab sessions`" if hit else "absent from `colab sessions`")
    state = "stop_confirmed" if ok else "stop_unconfirmed"
    reg.update(session, state=state, stopped=S.utc_now(), stop_rc=cp.returncode, stop_check=why)
    if not ok:
        echo("[offload] WARNING: no stop confirmation for VM %s (%s). It may still be billing compute units: run "
             "`snl offload sweep` or `colab stop -s %s` now." % (session, why, endpoint or session))
    else:
        echo("[offload] VM %s stopped (%s)" % (session, why))
    return {"stop_confirmed": ok, "stop_check": why}


# --------------------------------------------------------------------------------------------------- merge --------
def _merge_into_job(job: pathlib.Path, results: pathlib.Path, only_prefix: str | None = None,
                    only_prefixes: tuple | None = None) -> list[str]:
    """Copy returned outputs into the job folder. Never touches _changed_inputs/ (inputs are merged explicitly) and
    leaves the remote solver log in the session folder."""
    written = []
    if not results.is_dir():
        return written
    for p in sorted(results.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(results).as_posix()
        if rel.startswith("_changed_inputs/") or rel in LOG_NAMES or rel.startswith("offload_inputs/") or rel.startswith("overlays/"):
            continue
        if only_prefix and not rel.startswith(only_prefix):
            continue
        if only_prefixes is not None and not rel.startswith(tuple(only_prefixes)):
            continue
        dst = job / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
        written.append(rel)
    return written


def merge_changed_inputs(job: pathlib.Path, results: pathlib.Path, plan: dict, echo=print) -> dict:
    """Item 6: the DDM writes its ddm_analysis block into design/calc_package.json on the VM. Bring exactly that block
    into the local package (steltic_ddm.report_ddm.write_block, which keeps calc_package.json.pre_ddm.bak), and only if
    the local file is still the one that was uploaded. Every other changed input is left in the session folder."""
    out = {"ddm_block": None, "other_changed_inputs": []}
    ch = results / "_changed_inputs"
    if not ch.is_dir():
        return out
    for p in sorted(ch.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ch).as_posix()
        if rel.startswith(RUN_OUTPUT_INPUTS):                    # uploaded only so --resume can reuse them; the run rewrote them
            dst = job / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
            out.setdefault("run_outputs_updated", []).append(rel)
            continue
        if rel != "design/calc_package.json":
            out["other_changed_inputs"].append(rel)
            continue
        try:
            block = json.loads(p.read_text(encoding="utf-8")).get("ddm_analysis")
        except ValueError:
            block = None
        if not block:
            out["other_changed_inputs"].append(rel)
            continue
        entry = next((f for f in plan["files"] if f["rel"] == rel), None)
        local = job / rel
        if entry is None or not local.is_file() or S.sha256_file(local) != entry["sha256"]:
            out["ddm_block"] = {"merged": False, "why": "the local design/calc_package.json changed after upload; the block is in %s" % p}
            echo("[offload] WARNING: DDM block NOT merged: " + out["ddm_block"]["why"])
            continue
        from steltic_ddm import report_ddm
        report_ddm.write_block(str(job), block)
        out["ddm_block"] = {"merged": True, "verdict": block.get("verdict"),
                            "next": "HR Steel re-renders report.html (Steltic report.build_report) so the DDM block appears there"}
        echo("[offload] DDM ddm_analysis block merged into design/calc_package.json (backup calc_package.json.pre_ddm.bak)")
    return out


def disclose(job: pathlib.Path, record: dict) -> list[str]:
    """Write the offload facts into the outputs: snl_run.json and snl_summary.json get an `offload` key, and the
    comparison sheet a one-line banner."""
    d = {"where": "Google Colab CPU VM(s) via the user's google-colab-cli sign-in", "run_id": record["run_id"],
         "tier": record["tier"], "pins": {k: v["sha"] for k, v in record["pins"].items()},
         "constraints_sha256": record["constraints_sha256"], "overlays": record["overlays"] or "none",
         "upload_scan": record.get("upload_scan", "none"), "shapes": sorted({s.get("shape", "?") for s in record["slices"]}),
         "vm_code": sorted({json.dumps(s.get("vm_code"), sort_keys=True) for s in record["slices"] if s.get("vm_code")}),
         "stop_confirmed_all": record["stop_confirmed_all"], "record": "colab_offload/offload_run_record.json"}
    done = []
    for name in ("snl_run.json", "snl_summary.json"):
        p = job / name
        if p.is_file():
            try:
                obj = json.loads(p.read_text(encoding="utf-8"))
                obj["offload"] = d
                S.write_json(p, obj)
                done.append(name)
            except ValueError:
                pass
    fa = job / "four_analyses.html"
    if fa.is_file():
        html = fa.read_text(encoding="utf-8", errors="replace")
        i = html.find("<body")
        j = html.find(">", i) if i >= 0 else -1
        if j > 0 and 'id="snl-offload-banner"' not in html:
            ov = "; ".join(o["source"] for o in record["overlays"]) if record["overlays"] else "none"
            banner = ('<div id="snl-offload-banner" style="background:#eef3fb;border:1px solid #9bb;padding:6px 10px;font:13px sans-serif">'
                      "Computed on Google Colab CPU VM(s) (tier %s) at steltic_nonlinear %s%s; overlays: %s; stop confirmed for every VM: %s. "
                      "Details: colab_offload/offload_run_record.json.</div>"
                      % (record["tier"], d["pins"].get("steltic_nonlinear", "?")[:12],
                         (", steltic %s" % d["pins"]["steltic"][:12]) if "steltic" in d["pins"] else "", ov,
                         "yes" if record["stop_confirmed_all"] else "NO"))
            fa.write_text(html[:j + 1] + banner + html[j + 1:], encoding="utf-8")
            done.append("four_analyses.html")
    return done


def _merge_snl_run(job: pathlib.Path, parts: list[pathlib.Path]) -> None:
    """Tier 2: one snl_run.json with the steps of every VM (each VM wrote its own)."""
    steps, base = {}, None
    for p in parts:
        d = S.read_json(p / "snl_run.json")
        if d:
            base = base or d
            steps.update(d.get("steps") or {})
    if base:
        base = dict(base, steps=steps)
        S.write_json(job / "snl_run.json", base)


# ----------------------------------------------------------------------------------------------------- run --------
# RF-21 (Ex8): tier 2 ran the NSP ("po" VM) next to the NLRHA shards, so the RF-12 order (NLRHA first when higher modes
# are significant, NSP not run when that NLRHA is NOT ACCEPTABLE) did not hold on offload. Tier 1 runs `snl run` on one
# VM, which applies RF-12 itself.
RF21_PRECHECK_TIMEOUT_S = 3600


def local_rf12_precheck(job: pathlib.Path, plan: dict, echo=print) -> dict:
    """RF-21: the RF-12 NSP higher-mode pre-check on THIS computer (`snl run --only pushover nlrha <pass-through>
    --rf12-precheck-only <json>`: model, gravity and modal analysis only, no push, snl_run.json untouched). Any failure
    returns status not_evaluated with nlrha_first False (the default order, disclosed), never a reason to stop."""
    import subprocess
    import sys
    od = S.offload_dir(job)
    out = od / "rf12_precheck.json"
    if out.exists():
        out.unlink()
    cmd = [sys.executable, "-m", "snl", "run", str(job), "--only", "pushover", "nlrha", *list(plan.get("passthrough") or []),
           "--rf12-precheck-only", str(out)]
    echo("[offload] RF-21: NSP higher-mode pre-check on this computer (no push) to order the tier-2 VMs")
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=RF21_PRECHECK_TIMEOUT_S,
                            stdin=subprocess.DEVNULL)
        (od / "rf12_precheck.log").write_text((cp.stdout or "") + (cp.stderr or ""), encoding="utf-8")
        rc = cp.returncode
    except (OSError, subprocess.TimeoutExpired) as ex:
        return dict(status="not_evaluated", nlrha_first=False, reason="local pre-check did not run: %s" % str(ex)[:200], where="local")
    pre = S.read_json(out, None)
    if not pre:
        return dict(status="not_evaluated", nlrha_first=False, where="local", returncode=rc,
                    reason="local pre-check wrote no result (rc %s; colab_offload/rf12_precheck.log): default order" % rc)
    return dict(pre, where="local", returncode=rc)


def _rf12_supersede(job: pathlib.Path, pre: dict, decision: dict) -> None:
    """RF-21: record the NSP as superseded (rule RF-12) in the job's snl_run.json, as `snl run` does."""
    p = job / "snl_run.json"
    d = S.read_json(p, {}) or {}
    d.setdefault("steps", {})["pushover"] = dict(returncode=None, seconds=0, skipped=decision["text"],
                                                  superseded=dict(text=decision["text"], why=decision["why"], rule="RF-12"))
    d["nsp_precheck_rf12"] = pre
    d.setdefault("rf12", {})["decision"] = decision
    S.write_json(p, d)


def run(job, opts, client_factory=None, echo=print) -> int:
    job = pathlib.Path(job).resolve()
    plan = B.build_plan(job, steps=opts.only, passthrough=opts.passthrough, overlays=opts.include_overlay,
                        resume=not opts.no_resume, cli_pins=opts.pin, constraints_path=opts.constraints)
    echo("[offload] bundle %s: %d file(s) uploaded as they are (no scanning, no consent gate)" % (plan["bundle_sha256"][:12], len(plan["files"])))
    man = B.pack(plan)
    tar_path = pathlib.Path(man["bundle_path"])
    uploaded = {f["rel"]: f["sha256"] for f in plan["files"]}
    client_factory = client_factory or (lambda config=None: C.ColabCLI(config=config, auth=opts.auth))
    ctx = Ctx(job, plan, opts, client_factory, echo)
    steps = plan["steps"]
    n_members = _count_members(job)
    tier = opts.tier
    resume_only = bool(getattr(opts, "resume_only", False))       # RF-10: tier-1 aggregation only
    tier_reason = "--tier %s" % tier
    if tier == "auto":
        tier = "1" if resume_only else ("2" if ("nlrha" in steps and n_members >= opts.tier2_member_threshold) else "1")
        tier_reason = "auto: " + ("--resume-only" if resume_only else "member count %d vs threshold %d" % (n_members, opts.tier2_member_threshold))
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    slug = "".join(c if c.isalnum() else "-" for c in job.name.lower()).strip("-")[:14] or "job"
    base_cli = client_factory(config=None)
    usage_before = base_cli.usage()
    # RF-17: tier 2 needs two slots for the NLRHA shards to run side by side. With fewer free slots an automatic choice
    # falls back to tier 1 (one VM); an explicit --tier 2 keeps its shards, which then queue and run one after another.
    listing0 = base_cli.assignments()
    free0 = ctx.slots.free_now(None if listing0 is None else len(listing0))
    slots_info = dict(ctx.slots.snapshot(), free_at_start=free0)
    if tier == "2" and free0 is not None and free0 < 2:
        if opts.tier == "auto":
            tier = "1"
            tier_reason += "; tier 1 because only %d Colab slot(s) free of %s (RF-17)" % (free0, slots_info["limit"])
            echo("[offload] only %d Colab slot(s) free (account limit %s): tier 1 instead of tier 2" % (free0, slots_info["limit"]))
        else:
            tier_reason += "; only %d slot(s) free of %s: the shards queue and run sequentially" % (free0, slots_info["limit"])
            echo("[offload] only %d Colab slot(s) free (account limit %s): the tier-2 VMs queue for slots and run one after another"
                 % (free0, slots_info["limit"]))
    slots_info["tier_reason"] = tier_reason
    resume = not opts.no_resume
    rf12 = {"applies": "tier 2: local pre-check (RF-21)" if tier == "2" else "tier 1: the remote `snl run` applies RF-12 itself"}
    t0 = time.time()
    slices, status, warnings = ctx.reports, "complete", []
    rc = RC_OK
    try:
        if tier == "1":
            argv = _snl_argv(plan, steps, resume)
            env1 = dict(VM_ENV, **({"NLRHA_RESUME_ONLY": "1"} if resume_only else {}))
            if resume_only:
                echo("[offload] --resume-only: the VM assembles the NLRHA suite from the uploaded records (NLRHA_RESUME_ONLY=1); nothing is recomputed")
            rep = run_slice(ctx, "single", "snl-%s-%s" % (slug, run_id[-4:]), tar_path, uploaded, argv, env1, run_id)
            rep["resume_only"] = resume_only
            res = pathlib.Path(rep["sdir"]) / "results"
            if rep.get("remote_returncode") not in (0, None):
                # RF-16 (Ex8 route C): a remote `snl run` that failed a step is not merged -- its snl_run.json, sheet and
                # logs overwrote the job's files and the run was recorded "complete". They stay in the session folder.
                status, rc = "remote_failed", RC_REMOTE_FAILED
                rep["merged"] = []
                warnings.append("the remote `snl run` failed a step (rc %s): nothing merged into the job; the outputs and logs are in %s "
                                "(review them; `snl offload merge %s --session %s` merges them on purpose)"
                                % (rep.get("remote_returncode"), res, job, rep.get("session")))
            else:
                rep["merged"] = _merge_into_job(job, res)
                rep["changed_inputs"] = merge_changed_inputs(job, res, plan, echo)
        else:
            n = _n_records(plan["remote_args"])
            half = (n + 1) // 2
            shards = [("n1", ",".join(map(str, range(1, half + 1)))), ("n2", ",".join(map(str, range(half + 1, n + 1))))]
            jobs = []
            other = [s for s in steps if s != "nlrha"]
            if "pushover" in steps and "nlrha" in steps:            # RF-21: the RF-12 order on offload
                rf12["precheck"] = local_rf12_precheck(job, plan, echo)
                rf12["nlrha_first"] = bool(rf12["precheck"].get("nlrha_first"))
                echo("[offload] RF-21: higher modes %s -> %s" % (rf12["precheck"].get("status"),
                     "the NLRHA shards run first; the po VM (%s) is allocated only after the NLRHA verdict" % " ".join(other)
                     if rf12["nlrha_first"] else "default order (po VM next to the NLRHA shards)"))
            if other and not rf12.get("nlrha_first"):
                jobs.append(("po", "snl-%s-po-%s" % (slug, run_id[-4:]), _snl_argv(plan, other, resume), dict(VM_ENV)))
            for role, recs in shards:
                if recs:
                    jobs.append((role, "snl-%s-%s-%s" % (slug, role, run_id[-4:]), _snl_argv(plan, ["nlrha"], resume), dict(VM_ENV, SNL_NLRHA_ONLY_RECORDS=recs)))
            # ex8fix2 (2): the aggregation VM starts as soon as BOTH NLRHA shards have finished, without waiting for the "po"
            # VM (pushover / DDM). On Ex8 a stuck pushover tail held a finished NLRHA suite unmerged for hours. When "po" is
            # already done the flow is the earlier one (po merged first, its derived files go to the aggregation, which
            # rewrites the sheet); when it finishes later only its pushover/ / DDM outputs are merged afterwards and the
            # comparison sheet is rebuilt on this computer (`snl report`, render only, disclosed in the run record).
            po_merged, agg = False, None
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(opts.max_concurrent_vms, len(jobs)))) as pool:
                futs = {pool.submit(run_slice, ctx, role, sn, tar_path, uploaded, argv, env, run_id): role for role, sn, argv, env in jobs}
                shard_futs = [f for f, r in futs.items() if r in ("n1", "n2")]
                po_fut = next((f for f, r in futs.items() if r == "po"), None)
                try:
                    concurrent.futures.wait(shard_futs)
                    by_role = {s["role"]: s for s in list(slices)}
                    bad = []
                    for role, _ in shards:
                        s = by_role.get(role)
                        if s is None:
                            continue
                        run_json = S.read_json(pathlib.Path(s.get("sdir", "")) / "results" / "snl_run.json", {}) if s.get("sdir") else {}
                        nl_rc = ((run_json.get("steps") or {}).get("nlrha") or {}).get("returncode")
                        if s.get("error") or s.get("remote_returncode") != 0 or nl_rc != 0:
                            bad.append("%s (%s)" % (role, s.get("error") or "remote rc %s, nlrha rc %s" % (s.get("remote_returncode"), nl_rc)))
                    if bad:
                        status, rc = "incomplete", RC_INCOMPLETE
                        warnings.append("NLRHA shard(s) did not finish cleanly: %s. No aggregation was run and no NLRHA result was merged; "
                                        "the shard outputs are in colab_offload/sessions/<session>/results." % "; ".join(bad))
                    else:
                        po = by_role.get("po")
                        po_ready = po_fut is None or (po_fut.done() and po is not None)
                        po_ok = bool(po_ready and po is not None and not po.get("error"))
                        if po_ok:                                 # the earlier order: po first, the aggregation rewrites the sheet
                            res = pathlib.Path(po["sdir"]) / "results"
                            po["merged"] = _merge_into_job(job, res)
                            po["changed_inputs"] = merge_changed_inputs(job, res, plan, echo)
                            po_merged = True
                        elif po_fut is not None and not po_fut.done():
                            echo("[offload] both NLRHA shards finished; aggregating now without waiting for the po VM (pushover/DDM still running)")
                        members = B.staged_bytes(plan)
                        extra = {}
                        sources = [(r, pathlib.Path(by_role[r]["sdir"]) / "results") for r in ("po", "n1", "n2")
                                   if r in by_role and (r != "po" or po_ok)]
                        for role, src_root in sources:
                            for p in sorted(src_root.rglob("*")):
                                rel = p.relative_to(src_root).as_posix() if p.is_file() else None
                                if not rel or rel.startswith("_changed_inputs/") or rel in LOG_NAMES or rel in members:
                                    continue
                                if role != "po" and not rel.startswith("nlrha/records/"):
                                    continue                     # from the shards only the record files
                                extra[rel] = p.read_bytes()          # staged as it is (noblocks)
                        agg_tar = B.write_tar(S.offload_dir(job) / "agg_bundle.tar.gz", dict(members, **extra))
                        # inputs and record files that come back unchanged are not returned; the files derived on the "po" VM
                        # (pushover outputs, snl_run.json, the sheet) are, because the aggregation run rewrites some of them
                        agg_uploaded = {k: S.sha256_bytes(v) for k, v in dict(members, **extra).items()
                                        if k in members or k.startswith("nlrha/records/")}
                        argv = _snl_argv(plan, ["nlrha"], True)
                        try:
                            agg = run_slice(ctx, "agg", "snl-%s-agg-%s" % (slug, run_id[-4:]), agg_tar, agg_uploaded, argv, dict(VM_ENV, NLRHA_RESUME_ONLY="1"), run_id)
                        except Exception:                        # noqa: BLE001 -- recorded in ctx.reports; the po VM still finishes below
                            agg = next((s for s in slices if s.get("role") == "agg"), None)
                        if agg is not None:
                            agg["derived_files_uploaded"] = sorted(extra)
                            agg["po_outputs_included"] = po_ok
                            if agg.get("error") or agg.get("remote_returncode") != 0:
                                status, rc = "incomplete", RC_INCOMPLETE
                                warnings.append("aggregation VM returned rc %s%s (see its remote_solver.log); NLRHA not merged"
                                                % (agg.get("remote_returncode"), (" / " + agg["error"]) if agg.get("error") else ""))
                            else:
                                agg["merged"] = _merge_into_job(job, pathlib.Path(agg["sdir"]) / "results")
                    for f in futs:                               # the po VM (if still running) finishes here
                        try:
                            f.result()                           # the report is in ctx.reports either way
                        except Exception:                        # noqa: BLE001
                            pass
                    if rf12.get("nlrha_first") and other:        # RF-21: the NSP (po VM) only after the NLRHA verdict
                        agg_done = bool(agg and not agg.get("error") and agg.get("remote_returncode") == 0 and agg.get("merged") is not None)
                        nl_step = None
                        if agg_done:
                            nl_step = ((S.read_json(pathlib.Path(agg["sdir"]) / "results" / "snl_run.json", {}) or {}).get("steps") or {}).get("nlrha")
                        from .. import workflow as WF
                        dec = WF.rf12_skip(str(job), rf12["precheck"], nl_step)
                        rf12["decision"] = dec
                        po_steps = [s for s in other if not (s == "pushover" and dec.get("skip"))]
                        rf12["po_steps"] = po_steps
                        rf12["po_allocated"] = bool(po_steps)
                        if dec.get("skip"):
                            echo("[offload] RF-21/RF-12: the NLRHA is NOT ACCEPTABLE -> NSP %s%s" % (dec["text"],
                                 ("; the po VM runs %s" % " ".join(po_steps)) if po_steps else "; no po VM is allocated"))
                        else:
                            echo("[offload] RF-21: %s -> the po VM runs %s" % (dec.get("why"), " ".join(po_steps)))
                        if po_steps:
                            try:
                                run_slice(ctx, "po", "snl-%s-po-%s" % (slug, run_id[-4:]), tar_path, uploaded,
                                          _snl_argv(plan, po_steps, resume), dict(VM_ENV), run_id)
                            except Exception:                    # noqa: BLE001 -- recorded in ctx.reports (error -> incomplete)
                                pass
                except KeyboardInterrupt:
                    ctx.cancel.set()
                    raise
            by_role = {s["role"]: s for s in slices}
            po = by_role.get("po")
            agg_ok = bool(agg and agg.get("merged") is not None and not agg.get("error"))
            if po and not po.get("error") and not po_merged:
                res = pathlib.Path(po["sdir"]) / "results"
                # after an aggregation that ran without it, only the po VM's own step outputs are merged: its sheet,
                # snl_summary.json and viewer hub were written without the NLRHA and must not replace the aggregated ones
                po["merged"] = _merge_into_job(job, res, only_prefixes=PO_OWN_OUTPUTS) if agg_ok else _merge_into_job(job, res)
                po["changed_inputs"] = merge_changed_inputs(job, res, plan, echo)
            if agg_ok:
                parts = ([pathlib.Path(po["sdir"]) / "results"] if po and not po.get("error") else []) + [pathlib.Path(agg["sdir"]) / "results"]
                _merge_snl_run(job, parts)
                if (rf12.get("decision") or {}).get("skip"):        # RF-21: the run record and the sheet show the NSP superseded
                    _rf12_supersede(job, rf12["precheck"], rf12["decision"])
                    rf12["sheet_rebuilt_locally"] = rebuild_sheet(job, echo)
                    if not rf12["sheet_rebuilt_locally"].get("ok"):
                        warnings.append("RF-21: the comparison sheet could not be rebuilt with the NSP superseded (%s): run `snl report %s`"
                                        % (rf12["sheet_rebuilt_locally"].get("detail"), job))
                if not agg.get("po_outputs_included") and po and not po.get("error") and "sheet_rebuilt_locally" not in rf12:
                    agg["sheet_rebuilt_locally"] = rebuild_sheet(job, echo)
                    if not agg["sheet_rebuilt_locally"].get("ok"):
                        warnings.append("the comparison sheet could not be rebuilt with the pushover/DDM outputs (%s): run `snl report %s`"
                                        % (agg["sheet_rebuilt_locally"].get("detail"), job))
    except KeyboardInterrupt:
        ctx.cancel.set()
        status, rc = "cancelled", RC_CANCELLED
        warnings.append("cancelled on this computer; every allocated VM was stopped in its finally block")
    except SliceTimeLimit as ex:                                  # timelimit: stopped at the runner's backstop; partial results pulled
        status, rc = "incomplete", RC_INCOMPLETE
        warnings.append("run INCOMPLETE: %s -- the VM was stopped after its partial results were pulled (not merged)" % ex)
    except Cancelled as ex:                                       # timelimit: cancel while a VM was running
        status, rc = "cancelled", RC_CANCELLED
        warnings.append("run stopped (%s); partial results were pulled before every stop (not merged)" % ex)
    except Exception as ex:                                       # noqa: BLE001
        status, rc = "failed", RC_ERROR
        warnings.append("%s: %s" % (type(ex).__name__, ex))
    finally:
        for s in slices:
            warnings += ["%s: %s" % (s.get("session", s.get("role")), w) for w in s.get("warnings", [])]
            if s.get("error"):
                warnings.append("%s: %s" % (s.get("session", s.get("role")), s["error"]))
            if s.get("partial"):                                  # timelimit: what came home from an early stop
                pt = s["partial"]
                warnings.append("%s: stopped early -- %s" % (s.get("session", s.get("role")),
                                ("partial results pulled (%d file(s), INCOMPLETE, not merged) into %s; reached: %s"
                                 % (pt.get("n_files", 0), pt.get("dir"), json.dumps(pt.get("reached") or {}, default=str)[:300]))
                                if pt.get("pulled") else pt.get("lost", "partial pull failed")))
        errored = [s.get("session", s.get("role")) for s in slices if s.get("error")]
        if status == "complete" and errored:                     # ex8fix2 (3): a VM that errored or was stopped is not "complete"
            status, rc = "incomplete", RC_INCOMPLETE
            warnings.append("run INCOMPLETE: VM(s) %s errored or were stopped before returning results; their steps were not "
                            "merged (the steps of the other VMs were)" % ", ".join(errored))
        usage_after = base_cli.usage()
        stop_all = all(s.get("stop_confirmed", False) for s in slices if "stop_confirmed" in s) and \
            not any(s.get("stop_confirmed") is False for s in slices)
        record = {
            "schema": "snl-offload-run-1", "run_id": run_id, "completed": S.utc_now(), "status": status, "job": str(job),
            "tier": tier, "tier_reason": tier_reason, "slots": slots_info, "resume_only": resume_only, "member_count": n_members, "steps": steps, "bundle_sha256": plan["bundle_sha256"],
            "pins": plan["pins"], "constraints_sha256": plan["constraints"]["sha256"],
            "overlays": plan["overlays"], "upload_scan": plan.get("upload_scan", "none"),
            "remote_args": plan["remote_args"], "wall_s": round(time.time() - t0, 1),
            "usage_before": C.parse_usage(usage_before), "usage_after": C.parse_usage(usage_after),
            "slices": [{k: v for k, v in s.items() if k not in ("returned_files", "merged")} | {"n_returned": len(s.get("returned_files") or []), "n_merged": len(s.get("merged") or [])} for s in slices],
            "stop_confirmed_all": bool(stop_all), "warnings": warnings, "rf12": rf12,
        }
        remote_rcs = [s.get("remote_returncode") for s in slices if "remote_returncode" in s]
        if rc == RC_OK and any(r not in (0, None) for r in remote_rcs):
            rc = RC_REMOTE_FAILED
            warnings.append("the remote `snl run` reported failed steps (rc %s); see snl_run.json / snl_run.log" % remote_rcs)
        if rc == RC_OK and not stop_all:
            rc = RC_STOP_UNCONFIRMED
        record["exit_code"] = rc
        try:
            merged_any = any(s.get("merged") for s in slices)
            record["disclosed_in"] = disclose(job, record) if (status == "complete" or (status == "incomplete" and merged_any)) else []
        except Exception as ex:                                   # noqa: BLE001
            record["disclosed_in"] = ["failed: %s" % ex]
        od = S.offload_dir(job)
        S.write_json(od / "offload_run_record.json", record)
        with open(od / "offload_history.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
        for w in warnings:
            echo("[offload] WARNING: " + w)
        echo("[offload] %s (exit %d); record: %s" % (status, rc, od / "offload_run_record.json"))
    return rc


# ------------------------------------------------------------------------------------------ recover / sweep ------
def recover(job, opts, client_factory=None, echo=print) -> int:
    """For every VM of this job that is not confirmed stopped: if its local runner is gone, look at it; when its
    solver has finished, download the results into its session folder; then stop it and confirm the stop."""
    job = pathlib.Path(job).resolve()
    reg = Registry(job)
    client_factory = client_factory or (lambda config=None: C.ColabCLI(config=config, auth=opts.auth))
    plan = S.read_json(S.offload_dir(job) / "job_bundle_manifest.json", {}) or {}
    rc = RC_OK
    for name, e in sorted(reg.load()["sessions"].items()):
        if e.get("state") == "stop_confirmed":
            continue
        if pid_alive(e.get("pid")) and e.get("host") == socket.gethostname() and not opts.force:
            echo("[offload] %s: its runner (pid %s) is still alive here -- leaving it (use --force to take over)" % (name, e.get("pid")))
            continue
        cli = client_factory(config=pathlib.Path(e["config"]))
        cli.snapshot_config()
        sdir = pathlib.Path(e["config"]).parent
        if not opts.stop_only and e.get("state") in ("running", "bootstrapped", "allocated") and plan:
            uploaded = {f["rel"]: f["sha256"] for f in plan.get("files", [])}
            try:
                cp = cli.exec_code(name, R.poll_script(job.name, uploaded, 5, 2), timeout=600)
                st = R.parse_marker(cp.stdout, "POLL_STATUS:") or {}
            except Exception as ex:                              # noqa: BLE001
                st = {}
                echo("[offload] %s: cannot reach the VM (%s)" % (name, ex))
            if st.get("alive"):
                echo("[offload] %s: the solver is still running on the VM; not stopped (run recover again later, or --stop-only)" % name)
                rc = max(rc, RC_INCOMPLETE)
                continue
            if st:
                try:
                    cli.download(name, S.REMOTE_ROOT + "/results_bundle.tar.gz", sdir / "results.tar.gz")
                    n = _extract(sdir / "results.tar.gz", sdir / "results")
                    reg.update(name, state="results_downloaded", remote_returncode=st.get("returncode"), recovered=S.utc_now())
                    echo("[offload] %s: %d result file(s) recovered into %s (not merged into the job: review, then "
                         "`snl offload merge %s --session %s`)" % (name, len(n), sdir / "results", job, name))
                except Exception as ex:                          # noqa: BLE001
                    echo("[offload] %s: results not recovered (%s)" % (name, ex))
        elif opts.stop_only and e.get("state") in ("running", "bootstrapped") and plan:
            # timelimit: stopping a live session -- pull its partial results first; the stop goes ahead either way
            uploaded = {f["rel"]: f["sha256"] for f in plan.get("files", [])}
            part = pull_partial(cli, name, job.name, uploaded, sdir, "recover --stop-only on a live session", echo)
            reg.update(name, partial=part)
            _log_partial(job, name, part)
            rc = max(rc, RC_INCOMPLETE)
        r = stop_and_confirm(cli, name, e.get("endpoint"), reg, echo)
        if not r["stop_confirmed"]:
            rc = max(rc, RC_STOP_UNCONFIRMED)
    return rc


def _log_partial(job: pathlib.Path, session: str, part: dict) -> None:
    """timelimit: colab_offload/partial_pulls.jsonl -- one line per partial pull (pulled or lost), for the run record."""
    with open(S.offload_dir(job) / "partial_pulls.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(session=session, **part), default=str) + "\n")


def stop(job, opts, client_factory=None, echo=print) -> int:
    """timelimit: `snl offload stop <job> [--session S]` -- stop this job's live VM(s) now: pull the partial results first
    (marked INCOMPLETE, not merged), then stop and confirm. Works while the local runner is alive (that runner then loses
    its VM and records the slice as stopped / incomplete). A failed pull never blocks the stop."""
    job = pathlib.Path(job).resolve()
    reg = Registry(job)
    client_factory = client_factory or (lambda config=None: C.ColabCLI(config=config, auth=opts.auth))
    plan = S.read_json(S.offload_dir(job) / "job_bundle_manifest.json", {}) or {}
    uploaded = {f["rel"]: f["sha256"] for f in plan.get("files", [])}
    rc, n = RC_OK, 0
    for name, e in sorted(reg.load()["sessions"].items()):
        if e.get("state") == "stop_confirmed" or (getattr(opts, "session", None) and name != opts.session):
            continue
        n += 1
        cli = client_factory(config=pathlib.Path(e["config"]))
        cli.snapshot_config()
        sdir = pathlib.Path(e["config"]).parent
        if e.get("state") in ("running", "bootstrapped") and plan:
            part = pull_partial(cli, name, job.name, uploaded, sdir, "snl offload stop (live session)", echo)
            reg.update(name, partial=part, stopped_by="snl offload stop")
            _log_partial(job, name, part)
        r = stop_and_confirm(cli, name, e.get("endpoint"), reg, echo)
        if not r["stop_confirmed"]:
            rc = max(rc, RC_STOP_UNCONFIRMED)
    if not n:
        echo("[offload] no live session of this job%s" % ((" named " + opts.session) if getattr(opts, "session", None) else ""))
    return rc


def merge_session(job, session, echo=print) -> int:
    """Merge one recovered single-VM ('single' / 'po') session into the job (outputs + DDM block) and disclose it."""
    job = pathlib.Path(job).resolve()
    e = Registry(job).load()["sessions"].get(session)
    if not e:
        echo("[offload] no session %s in this job's registry" % session); return RC_ERROR
    if e.get("role") not in ("single", "po"):
        echo("[offload] %s is an NLRHA shard / aggregation VM: its records are in %s; re-run the offload to "
             "aggregate them -- nothing merged" % (session, pathlib.Path(e["config"]).parent / "results")); return RC_INCOMPLETE
    plan = S.read_json(S.offload_dir(job) / "job_bundle_manifest.json", {}) or {}
    res = pathlib.Path(e["config"]).parent / "results"
    w = _merge_into_job(job, res)
    ci = merge_changed_inputs(job, res, plan, echo) if plan else {}
    echo("[offload] merged %d file(s) from %s; DDM block: %s" % (len(w), session, (ci or {}).get("ddm_block")))
    return RC_OK


def sweep(opts, client_factory=None, echo=print) -> int:
    """List every Colab assignment of this account and match it to the session registries of the jobs given (or under
    $SNL_JOBS). Registry VMs whose local runner is gone are stopped with --stop; unknown assignments are only listed."""
    client_factory = client_factory or (lambda config=None: C.ColabCLI(config=config, auth=opts.auth))
    jobs = [pathlib.Path(j) for j in (opts.job or [])]
    root = opts.jobs_root or os.environ.get("SNL_JOBS")
    if not jobs and root:
        jobs = [p.parent.parent for p in pathlib.Path(root).glob("*/%s/sessions.json" % S.OFFLOAD_DIR)]
    known = {}
    for j in jobs:
        for name, e in Registry(j).load()["sessions"].items():
            known[name] = (j, e)
            if e.get("endpoint"):
                known[e["endpoint"]] = (j, e)
    listing = client_factory(config=None).assignments()
    if listing is None:
        echo("[offload] WARNING: `colab sessions` could not be read; nothing can be confirmed")
        return RC_STOP_UNCONFIRMED
    if not listing:
        echo("[offload] no active Colab assignments for this account")
    rc = RC_OK
    for a in listing:
        hit = known.get(a["name"]) or known.get(a["endpoint"])
        if not hit:
            echo("[offload] %s %s: not started by snl offload in the jobs searched -- listed only (stop it yourself with `colab stop -s %s` if it is yours)"
                 % (a["name"], a["endpoint"], a["endpoint"]))
            continue
        j, e = hit
        live = pid_alive(e.get("pid")) and e.get("host") == socket.gethostname()
        echo("[offload] %s (job %s, role %s, state %s, runner %s)" % (e["session"], j.name, e.get("role"), e.get("state"), "alive" if live else "gone"))
        if opts.stop and not live:
            cli = client_factory(config=pathlib.Path(e["config"]))
            cli.snapshot_config()
            r = stop_and_confirm(cli, e["session"], e.get("endpoint") or a["endpoint"], Registry(j), echo)
            if not r["stop_confirmed"]:
                rc = RC_STOP_UNCONFIRMED
        elif not live:
            echo("[offload]   stray VM (its runner is gone): `snl offload recover %s` or `snl offload sweep --stop`" % j)
    return rc
