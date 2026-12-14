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
# RF-23 (Ex8 loop 2, 2026-12-12): memguard killed the local supervisor for system-wide memory pressure it did not cause;
# two tier-2 VMs kept running unsupervised. A supervisor can now be re-attached (`snl offload attach`, or the same
# `snl offload run` again), and a failed poll or a dropped websocket never stops a VM: polls back off and retry.
DEFAULT_LOST_CONTACT_MIN = 60.0     # a supervisor stops polling (VM left running, re-attach later) after this long unreachable
DEFAULT_RETRY_BACKOFF_S = 30.0
DEFAULT_RETRY_BACKOFF_MAX_S = 600.0
DEFAULT_RECOVER_POLL_ATTEMPTS = 6
PROGRESS_NAME = "run_in_progress.json"   # RF-23: the run being supervised (run id, bundle, tier, options); kept after the end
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


class LostContact(RuntimeError):
    """RF-23: no poll reached the VM within the lost-contact budget. The VM is LEFT RUNNING (its solver does not depend
    on this computer) and `snl offload attach` picks it up again; it is never stopped because a poll failed."""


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


def colab_client(config, opts):
    """The real Colab CLI wrapper with this run's RF-26(c) watchdog bounds (None = $SNL_COLAB_IDLE_MIN / defaults)."""
    return C.ColabCLI(config=config, auth=getattr(opts, "auth", "oauth2"), idle_min=getattr(opts, "colab_idle_min", None),
                      transfer_idle_min=getattr(opts, "colab_transfer_idle_min", None))


# ---------------------------------------------------------------------------------------- RF-23 re-attach --------
class VMGone(C.ColabError):
    """RF-23: a poll failed and `colab sessions` no longer lists the VM (stopped from outside, e.g. `snl offload stop`)."""


def poll_with_backoff(cli, session, poll_code, timeout, echo=print, budget_s=DEFAULT_LOST_CONTACT_MIN * 60,
                      backoff_s=DEFAULT_RETRY_BACKOFF_S, backoff_max_s=DEFAULT_RETRY_BACKOFF_MAX_S, cancel=None,
                      max_attempts=None, endpoint=None) -> dict:
    """RF-23: one POLL_STATUS from the VM. A failed exec (dropped websocket, transient CLI error) or a missing marker is
    retried with exponential backoff; after `budget_s` seconds (or `max_attempts`) without an answer LostContact is
    raised. The caller never stops the VM for that. Only when `colab sessions` is read and no longer lists the VM is
    VMGone raised at once (it was stopped from outside: nothing is left to supervise)."""
    t0, delay, n, last = time.time(), float(backoff_s), 0, None
    while True:
        n += 1
        try:
            cp = cli.exec_code(session, poll_code, timeout=timeout)
            st = R.parse_marker(cp.stdout, "POLL_STATUS:")
            if st is not None:
                return st
            last = "no POLL_STATUS marker in the poll output"
        except Exception as ex:                                   # noqa: BLE001 -- a dropped websocket; the solver keeps running
            last = "%s: %s" % (type(ex).__name__, ex)
        try:
            listing = cli.assignments()
        except Exception:                                         # noqa: BLE001
            listing = None
        if listing is not None and not any(a.get("name") == session or (endpoint and a.get("endpoint") == endpoint) for a in listing):
            raise VMGone("lost contact with %s: `colab sessions` no longer lists it (stopped from outside?); last poll error: %s" % (session, last))
        if (max_attempts and n >= max_attempts) or time.time() + delay - t0 > budget_s:
            raise LostContact("no poll of %s answered in %d attempt(s) over %.0f s (last: %s)" % (session, n, time.time() - t0, last))
        echo("[offload] poll of %s failed (attempt %d): %s -- retrying in %.0f s (the VM is not stopped)" % (session, n, last, delay))
        if cancel is not None:
            if cancel.wait(delay):
                raise Cancelled("cancelled on this computer while %s was unreachable" % session)
        else:
            time.sleep(delay)
        delay = min(delay * 2.0, float(backoff_max_s))


def download_with_retry(cli, session, remote, local, echo=print, attempts=5, backoff_s=DEFAULT_RETRY_BACKOFF_S,
                        backoff_max_s=DEFAULT_RETRY_BACKOFF_MAX_S):
    delay, last = float(backoff_s), None
    for i in range(1, attempts + 1):
        try:
            cli.download(session, remote, local)
            return
        except Exception as ex:                                   # noqa: BLE001
            last = ex
            if i < attempts:
                echo("[offload] download of %s from %s failed (attempt %d/%d): %s -- retrying in %.0f s" % (remote, session, i, attempts, ex, delay))
                time.sleep(delay)
                delay = min(delay * 2.0, float(backoff_max_s))
    raise C.ColabError("download of %s from %s failed %d time(s): %s" % (remote, session, attempts, last))


def _progress_path(job) -> pathlib.Path:
    return S.offload_dir(job) / PROGRESS_NAME


def _opts_dict(opts) -> dict:
    return {k: v for k, v in vars(opts).items() if isinstance(v, (str, int, float, bool, list, type(None)))}


def prior_run(job: pathlib.Path) -> dict:
    """RF-23: the recorded run of this job and its sessions. {record, sessions: {name: entry}, live, reusable,
    supervised} -- live = launched VMs not confirmed stopped whose runner is gone; supervised = the same with a runner
    still alive on this computer; reusable = results downloaded but the run never finished (killed before the merge)."""
    rec = S.read_json(_progress_path(job), None)
    if not rec:
        return {}
    reg = Registry(job).load()["sessions"]
    mine = {n: e for n, e in reg.items() if e.get("run_id") == rec.get("run_id")}
    def alive(e):
        return pid_alive(e.get("pid")) and e.get("host") == socket.gethostname() and int(e.get("pid") or 0) != os.getpid()
    live = sorted(n for n, e in mine.items() if e.get("state") == "running" and not alive(e))
    supervised = sorted(n for n, e in mine.items() if e.get("state") == "running" and alive(e))
    reusable = sorted(n for n, e in mine.items() if e.get("state") == "results_downloaded" and not rec.get("completed"))
    return dict(record=rec, sessions=mine, live=live, supervised=supervised, reusable=reusable)


def _attach_slice(ctx, session, role, att, rep, sdir):
    """RF-23: take over a launched VM of an earlier, killed supervisor (no allocation, bootstrap, upload or launch)."""
    ctx.reg.update(session, state="running", pid=os.getpid(), host=socket.gethostname(), attached=S.utc_now(),
                   attached_by="snl offload (RF-23)")
    rep.update(attached=S.utc_now(), endpoint=att.get("endpoint"), launched=att.get("launched") or "earlier run (attached)",
               shape=att.get("shape"))
    ctx.echo("[offload] RF-23: re-attached to %s (%s, launched %s by an earlier supervisor)" % (session, role, att.get("launched")))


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
        self.attach: dict = {}                                 # RF-23: {session: registry entry} of an earlier, killed run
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
    att = ctx.attach.get(session)
    if att and att.get("state") == "results_downloaded" and (sdir / "results").is_dir():
        # RF-23: the earlier supervisor downloaded this VM's results, then was killed before the merge -- reuse them
        rep.update(reused=S.utc_now(), remote_returncode=att.get("remote_returncode"),
                   returned_files=sorted(p.relative_to(sdir / "results").as_posix() for p in (sdir / "results").rglob("*") if p.is_file()))
        ctx.echo("[offload] RF-23: %s (%s) finished under the earlier supervisor; its downloaded results are reused" % (session, role))
        try:
            rep.update(stop_and_confirm(cli, session, att.get("endpoint"), ctx.reg, ctx.echo))
        finally:
            rep["sdir"] = str(sdir)
            S.write_json(sdir / "slice_report.json", rep)
            ctx.reports.append(rep)
        return rep
    attached = bool(att and att.get("state") == "running")
    if not attached:
        ctx.reg.update(session, run_id=run_id, role=role, state="allocating", config=str(sdir / "colab_config.json"), argv=argv,
                       bundle_sha256=ctx.plan.get("bundle_sha256"), pid=os.getpid(), host=socket.gethostname())
    allocated = False
    t0 = time.time()
    slot_held = False
    try:
        if attached:                                              # RF-23
            cli.snapshot_config()
            allocated = True
            _attach_slice(ctx, session, role, att, rep, sdir)
        else:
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
            # RF-23: a failed poll is retried with backoff; after the lost-contact budget the VM is LEFT RUNNING
            st = poll_with_backoff(cli, session, poll, o.checkpoint_interval_s + 300, ctx.echo,
                                   budget_s=60.0 * float(getattr(o, "lost_contact_min", DEFAULT_LOST_CONTACT_MIN) or DEFAULT_LOST_CONTACT_MIN),
                                   backoff_s=float(getattr(o, "retry_backoff_s", DEFAULT_RETRY_BACKOFF_S) or DEFAULT_RETRY_BACKOFF_S),
                                   backoff_max_s=float(getattr(o, "retry_backoff_max_s", DEFAULT_RETRY_BACKOFF_MAX_S) or DEFAULT_RETRY_BACKOFF_MAX_S),
                                   cancel=ctx.cancel, endpoint=rep.get("endpoint"))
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
        download_with_retry(cli, session, S.REMOTE_ROOT + "/results_bundle.tar.gz", res, ctx.echo,
                            backoff_s=float(getattr(o, "retry_backoff_s", DEFAULT_RETRY_BACKOFF_S) or DEFAULT_RETRY_BACKOFF_S))
        rep["returned_files"] = _extract(res, sdir / "results")
        rep["timings"]["download_s"] = round(time.time() - t, 1)
        ctx.reg.update(session, state="results_downloaded", remote_returncode=rep.get("remote_returncode"))
        return rep
    except LostContact as ex:                                     # RF-23: left running for `snl offload attach`
        rep["error"] = "%s: %s" % (type(ex).__name__, ex)
        rep["left_running"] = True
        ctx.reg.update(session, state="running", pid=None, lost_contact=S.utc_now(), error=rep["error"][:400])
        ctx.echo("[offload] WARNING: %s is unreachable; it is LEFT RUNNING (not stopped). Re-attach with `snl offload attach %s` "
                 "(or `snl offload recover`, which also retries; `snl offload stop` stops it)." % (session, ctx.job))
        raise
    except BaseException as ex:
        rep["error"] = "%s: %s" % (type(ex).__name__, ex)
        ctx.reg.update(session, state="failed", error=rep["error"][:400])
        raise
    finally:
        if rep.get("left_running"):
            allocated = False                                     # RF-23: never stop a VM because a poll failed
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


def bundle_members(tar_path) -> dict:
    """RF-A: {rel: bytes} of an uploaded bundle (the inputs as uploaded, whatever happened to the local files since)."""
    import tarfile
    out = {}
    with tarfile.open(tar_path, "r:gz") as tf:
        for ti in tf.getmembers():
            if ti.isfile():
                out[ti.name] = tf.extractfile(ti).read()
    return out


def nsp_mode(plan: dict) -> str:
    """RF-12: 'concurrent' (default since 2026-12-14) unless the pass-through asks `--nsp-mode sequential`."""
    pt = list(plan.get("passthrough") or plan.get("remote_args") or [])
    for i, t in enumerate(pt):
        if t == "--nsp-mode" and i + 1 < len(pt):
            return str(pt[i + 1])
        if t.startswith("--nsp-mode="):
            return t.split("=", 1)[1]
    return "concurrent"


def _rf12_supersede(job: pathlib.Path, pre: dict, decision: dict) -> None:
    """RF-21: record the NSP as superseded (rule RF-12) in the job's snl_run.json, as `snl run` does."""
    p = job / "snl_run.json"
    d = S.read_json(p, {}) or {}
    if decision.get("discard"):                                       # RF-12 concurrent: the NSP ran; its result is discarded
        step = d.setdefault("steps", {}).setdefault("pushover", {})
        step["superseded"] = dict(text=decision["text"], why=decision["why"], rule="RF-12", discarded=True)
        step["concurrent"] = True
    else:
        d.setdefault("steps", {})["pushover"] = dict(returncode=None, seconds=0, skipped=decision["text"],
                                                      superseded=dict(text=decision["text"], why=decision["why"], rule="RF-12"))
    d["nsp_precheck_rf12"] = pre
    d.setdefault("rf12", {})["decision"] = decision
    S.write_json(p, d)


def run(job, opts, client_factory=None, echo=print, attach=False) -> int:
    """attach (RF-23): only take over the live VMs of an earlier, killed supervisor (`snl offload attach`); never start a
    new run. Without it a re-run whose bundle matches a killed run's attaches the same way instead of allocating."""
    job = pathlib.Path(job).resolve()
    plan = B.build_plan(job, steps=opts.only, passthrough=opts.passthrough, overlays=opts.include_overlay,
                        resume=not opts.no_resume, cli_pins=opts.pin, constraints_path=opts.constraints)
    # RF-29: the fleet tier (default whenever the NLRHA is in the steps) needs the job's provisioning goal first
    tier0 = getattr(opts, "tier", "auto")
    resume_only0 = bool(getattr(opts, "resume_only", False))
    if tier0 == "fleet" or (tier0 == "auto" and "nlrha" in plan["steps"] and not resume_only0):
        from . import fleet as F
        from . import fleet_run as FR
        gi = F.resolve_goal(job, getattr(opts, "goal", None))
        if not gi.get("goal"):
            echo("[offload] GOAL NEEDED (exit %d): %s" % (F.RC_GOAL_NEEDED, gi["message"]))
            return F.RC_GOAL_NEEDED
        echo("[offload] goal %s (%s; %s)" % (gi["goal"], gi["source"], gi.get("record")))
        return FR.run_fleet(job, opts, client_factory or (lambda config=None: colab_client(config, opts)), echo, gi, plan)
    echo("[offload] bundle %s: %d file(s) uploaded as they are (no scanning, no consent gate)" % (plan["bundle_sha256"][:12], len(plan["files"])))
    man = B.pack(plan)
    tar_path = pathlib.Path(man["bundle_path"])
    uploaded = {f["rel"]: f["sha256"] for f in plan["files"]}
    client_factory = client_factory or (lambda config=None: colab_client(config, opts))
    ctx = Ctx(job, plan, opts, client_factory, echo)
    steps = plan["steps"]
    n_members = _count_members(job)
    tier = "auto" if opts.tier == "classic" else opts.tier      # RF-29: classic = the pre-fleet automatic choice of tier 1 / 2
    resume_only = bool(getattr(opts, "resume_only", False))       # RF-10: tier-1 aggregation only
    tier_reason = "--tier %s" % tier
    if tier == "auto":
        tier = "1" if resume_only else ("2" if ("nlrha" in steps and n_members >= opts.tier2_member_threshold) else "1")
        tier_reason = "auto: " + ("--resume-only" if resume_only else "member count %d vs threshold %d" % (n_members, opts.tier2_member_threshold))
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    slug = "".join(c if c.isalnum() else "-" for c in job.name.lower()).strip("-")[:14] or "job"
    # RF-23: a killed supervisor's VMs are re-attached, never duplicated
    pr = prior_run(job)
    prec = pr.get("record") or {}
    if pr.get("supervised"):
        echo("[offload] VM(s) %s of run %s are still supervised by a live runner on this computer (pid %s): not starting "
             "another supervisor" % (", ".join(pr["supervised"]), prec.get("run_id"), sorted({str(pr["sessions"][n].get("pid")) for n in pr["supervised"]})))
        return RC_ERROR
    attach_names = (pr.get("live") or []) + (pr.get("reusable") or [])
    if attach_names and prec.get("bundle_sha256") != plan["bundle_sha256"]:
        echo("[offload] live or unmerged VM(s) %s belong to run %s with OTHER inputs (bundle %s, now %s): attaching would merge "
             "results of other inputs. Run `snl offload recover %s` (downloads them, stops only finished/idle VMs) or "
             "`snl offload stop %s`, then run again." % (", ".join(attach_names), prec.get("run_id"), str(prec.get("bundle_sha256"))[:12],
                                                         plan["bundle_sha256"][:12], job, job))
        return RC_ERROR
    if attach and not attach_names:
        echo("[offload] nothing to attach: no launched VM of this job's last run (%s) is running without a supervisor, and no "
             "downloaded result waits for its merge" % (prec.get("run_id") or "none recorded"))
        return RC_OK
    if attach_names:
        run_id = prec["run_id"]
        ctx.attach = {n: pr["sessions"][n] for n in attach_names}
        echo("[offload] RF-23: run %s was interrupted; re-attaching to %s instead of allocating new VMs" % (run_id, ", ".join(attach_names)))
    base_cli = client_factory(config=None)
    usage_before = base_cli.usage()
    # RF-17: tier 2 needs two slots for the NLRHA shards to run side by side. With fewer free slots an automatic choice
    # falls back to tier 1 (one VM); an explicit --tier 2 keeps its shards, which then queue and run one after another.
    listing0 = base_cli.assignments()
    free0 = ctx.slots.free_now(None if listing0 is None else len(listing0))
    slots_info = dict(ctx.slots.snapshot(), free_at_start=free0)
    if ctx.attach:                                                # RF-23: the interrupted run's tier and roles
        tier, tier_reason = prec.get("tier", tier), (prec.get("tier_reason") or tier_reason) + "; re-attached (RF-23)"
    elif tier == "2" and free0 is not None and free0 < 2:
        if opts.tier in ("auto", "classic"):
            tier = "1"
            tier_reason += "; tier 1 because only %d Colab slot(s) free of %s (RF-17)" % (free0, slots_info["limit"])
            echo("[offload] only %d Colab slot(s) free (account limit %s): tier 1 instead of tier 2" % (free0, slots_info["limit"]))
        else:
            tier_reason += "; only %d slot(s) free of %s: the shards queue and run sequentially" % (free0, slots_info["limit"])
            echo("[offload] only %d Colab slot(s) free (account limit %s): the tier-2 VMs queue for slots and run one after another"
                 % (free0, slots_info["limit"]))
    slots_info["tier_reason"] = tier_reason
    resume = not opts.no_resume
    rf12 = {"applies": "tier 2: local pre-check (RF-21)" if tier == "2" else "tier 1: the remote `snl run` applies RF-12 itself",
            "mode": nsp_mode(plan)}                                   # RF-12 concurrent (2026-12-14) unless --nsp-mode sequential
    if ctx.attach and prec.get("rf12"):
        rf12 = dict(prec["rf12"])                                 # RF-23: the interrupted run's RF-21 decision
    progress = dict(run_id=run_id, bundle_sha256=plan["bundle_sha256"], tier=tier, tier_reason=tier_reason, steps=steps,
                    started=prec.get("started") if ctx.attach else S.utc_now(), pid=os.getpid(), host=socket.gethostname(),
                    opts=_opts_dict(opts), rf12=rf12, completed=None,
                    attaches=(list(prec.get("attaches") or []) + [dict(at=S.utc_now(), sessions=sorted(ctx.attach))]) if ctx.attach else [])
    S.write_json(_progress_path(job), progress)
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
            nsp_conc = rf12.get("mode") == "concurrent"              # a run recorded before the change re-attaches as it was launched
            if "pushover" in steps and "nlrha" in steps and "precheck" not in rf12:   # RF-21: the pre-check on this computer (disclosed)
                rf12["precheck"] = local_rf12_precheck(job, plan, echo)
                S.write_json(_progress_path(job), dict(progress, rf12=rf12))
                rf12["nlrha_first"] = bool(rf12["precheck"].get("nlrha_first"))
                if nsp_conc:
                    echo("[offload] RF-12 concurrent: higher modes %s -> the po VM (%s) starts with the NLRHA shards; the NSP is discarded "
                         "if the NLRHA is NOT ACCEPTABLE" % (rf12["precheck"].get("status"), " ".join(other)))
                else:
                    echo("[offload] RF-21: higher modes %s -> %s" % (rf12["precheck"].get("status"),
                         "the NLRHA shards run first; the po VM (%s) is allocated only after the NLRHA verdict" % " ".join(other)
                         if rf12["nlrha_first"] else "default order (po VM next to the NLRHA shards)"))
            if other and (nsp_conc or not rf12.get("nlrha_first")):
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
                        # RF-A: the aggregation gets the inputs exactly as they were uploaded (read back from the bundle): a "po" VM
                        # that finished first may already have merged its DDM block into design/calc_package.json here
                        members = bundle_members(tar_path)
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
                    if nsp_conc and "pushover" in other:         # RF-12 concurrent: discard the NSP when the NLRHA fails
                        agg_done = bool(agg and not agg.get("error") and agg.get("remote_returncode") == 0 and agg.get("merged") is not None)
                        nl_step = None
                        if agg_done:
                            nl_step = ((S.read_json(pathlib.Path(agg["sdir"]) / "results" / "snl_run.json", {}) or {}).get("steps") or {}).get("nlrha")
                        from .. import workflow as WF
                        dec = WF.rf12_discard(str(job), rf12.get("precheck"), nl_step)
                        rf12["decision"] = dec
                        echo("[offload] RF-12 concurrent: %s" % (("NLRHA NOT ACCEPTABLE -> NSP " + dec["text"]) if dec.get("discard") else dec["why"]))
                    elif rf12.get("nlrha_first") and other:      # RF-21 (--nsp-mode sequential): the NSP (po VM) only after the NLRHA verdict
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
                if (rf12.get("decision") or {}).get("skip") or (rf12.get("decision") or {}).get("discard"):   # RF-21 / RF-12: the run record and the sheet show the NSP superseded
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
    except LostContact:                                           # RF-23: the VM is left running for `snl offload attach`
        status, rc = "incomplete", RC_INCOMPLETE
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
        left = [s["session"] for s in slices if s.get("left_running")]
        if left:                                                  # RF-23
            warnings.append("VM(s) %s could not be reached and were LEFT RUNNING (never stopped because a poll failed): "
                            "`snl offload attach %s` takes them over again; `snl offload stop %s` stops them" % (", ".join(left), job, job))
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
            "attached": sorted(s["session"] for s in slices if s.get("attached")), "reused": sorted(s["session"] for s in slices if s.get("reused")),
            "left_running": sorted(s["session"] for s in slices if s.get("left_running")),
        }
        remote_rcs = [s.get("remote_returncode") for s in slices if "remote_returncode" in s]
        if rc == RC_OK and any(r not in (0, None) for r in remote_rcs):
            rc = RC_REMOTE_FAILED
            warnings.append("the remote `snl run` reported failed steps (rc %s); see snl_run.json / snl_run.log" % remote_rcs)
        if rc == RC_OK and not stop_all:
            rc = RC_STOP_UNCONFIRMED
        record["exit_code"] = rc
        try:                                                      # RF-23: the supervision ended (VMs left running stay attachable)
            S.write_json(_progress_path(job), dict(S.read_json(_progress_path(job), {}) or {}, completed=status, finished=S.utc_now(),
                                                    left_running=record["left_running"]))
        except Exception:                                         # noqa: BLE001
            pass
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
    """For every VM of this job that is not confirmed stopped and whose local runner is gone:
      * launched (a solver was started): poll it, with retries and backoff (RF-23). Finished -> download the results into
        its session folder (retried), then stop and confirm. Still running -> left alone. Unreachable, or finished but
        the download failed -> LEFT RUNNING (never stopped because a poll or a download failed; run recover or
        `snl offload attach` again later);
      * never launched (queued / allocating / allocated / bootstrapped): idle -> stopped and confirmed;
      * --stop-only: the user's explicit stop -- partial results pulled from a launched VM first, then stopped."""
    job = pathlib.Path(job).resolve()
    reg = Registry(job)
    client_factory = client_factory or (lambda config=None: colab_client(config, opts))
    plan = S.read_json(S.offload_dir(job) / "job_bundle_manifest.json", {}) or {}
    uploaded = {f["rel"]: f["sha256"] for f in plan.get("files", [])}
    attempts = int(getattr(opts, "poll_attempts", DEFAULT_RECOVER_POLL_ATTEMPTS) or DEFAULT_RECOVER_POLL_ATTEMPTS)
    backoff = float(getattr(opts, "retry_backoff_s", DEFAULT_RETRY_BACKOFF_S) or DEFAULT_RETRY_BACKOFF_S)
    backoff_max = float(getattr(opts, "retry_backoff_max_s", DEFAULT_RETRY_BACKOFF_MAX_S) or DEFAULT_RETRY_BACKOFF_MAX_S)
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
        launched = (bool(e.get("launched")) or e.get("state") in ("running", "results_downloaded")) and e.get("state") != "stop_unconfirmed"
        if str(e.get("role") or "").startswith("fleet:"):           # RF-29: a fleet VM (items, not one `snl run`)
            if launched and e.get("state") != "results_downloaded":
                from . import fleet_run as FR
                frc, go = FR.recover_fleet_vm(job, name, e, cli, sdir, uploaded, echo, force_stop=bool(opts.stop_only),
                                              attempts=attempts, backoff_s=backoff)
                rc = max(rc, frc)
                if not go:
                    continue
                reg.update(name, state="results_downloaded" if frc == RC_OK else e.get("state"), recovered=S.utc_now())
        elif opts.stop_only:
            if launched and e.get("state") != "results_downloaded" and plan:
                # timelimit: stopping a live session -- pull its partial results first; the stop goes ahead either way
                part = pull_partial(cli, name, job.name, uploaded, sdir, "recover --stop-only on a live session", echo)
                reg.update(name, partial=part)
                _log_partial(job, name, part)
                rc = max(rc, RC_INCOMPLETE)
        elif launched and e.get("state") != "results_downloaded":
            if not plan:
                echo("[offload] %s: launched, but the bundle manifest is missing -- cannot poll it; LEFT RUNNING "
                     "(`snl offload stop %s --session %s` stops it)" % (name, job, name))
                rc = max(rc, RC_INCOMPLETE)
                continue
            try:
                st = poll_with_backoff(cli, name, R.poll_script(job.name, uploaded, 5, 2), 600, echo, budget_s=float("inf"),
                                       backoff_s=backoff, backoff_max_s=backoff_max, max_attempts=attempts, endpoint=e.get("endpoint"))
            except VMGone as ex:                                 # already gone: the stop below confirms it
                echo("[offload] %s: %s" % (name, ex))
                st = None
            except LostContact as ex:
                reg.update(name, recover_unreachable=S.utc_now())
                echo("[offload] %s: unreachable (%s) -- LEFT RUNNING, not stopped. Run recover again later, `snl offload "
                     "attach %s`, or `snl offload recover %s --stop-only` to stop it" % (name, ex, job, job))
                rc = max(rc, RC_INCOMPLETE)
                continue
            if st is not None:                                    # None: the VM is already gone (VMGone)
                if st.get("alive"):
                    echo("[offload] %s: the solver is still running on the VM; not stopped (`snl offload attach %s` supervises it "
                         "again; recover later, or --stop-only)" % (name, job))
                    rc = max(rc, RC_INCOMPLETE)
                    continue
                try:
                    download_with_retry(cli, name, S.REMOTE_ROOT + "/results_bundle.tar.gz", sdir / "results.tar.gz", echo,
                                        attempts=attempts, backoff_s=backoff, backoff_max_s=backoff_max)
                    n = _extract(sdir / "results.tar.gz", sdir / "results")
                except Exception as ex:                              # noqa: BLE001
                    echo("[offload] %s: finished, but its results could not be downloaded (%s) -- LEFT RUNNING so they are not "
                         "lost; run recover again (or --stop-only)" % (name, ex))
                    rc = max(rc, RC_INCOMPLETE)
                    continue
                reg.update(name, state="results_downloaded", remote_returncode=st.get("returncode"), recovered=S.utc_now())
                echo("[offload] %s: %d result file(s) recovered into %s (not merged into the job: `snl offload attach %s` merges "
                     "an interrupted run; or review, then `snl offload merge %s --session %s`)" % (name, len(n), sdir / "results", job, job, name))
        r = stop_and_confirm(cli, name, e.get("endpoint"), reg, echo)
        if not r["stop_confirmed"]:
            rc = max(rc, RC_STOP_UNCONFIRMED)
    return rc


def attach(job, opts, client_factory=None, echo=print) -> int:
    """RF-23: `snl offload attach <job> [--session S]` -- supervise the launched VMs of this job's interrupted run again
    (poll, checkpoint sync, results download), then finish it as `snl offload run` would (merge, aggregation, stop and
    confirm). The run's own options are read from colab_offload/run_in_progress.json. With --session only that VM is
    supervised: its results are downloaded and it is stopped; a single / po VM is merged, a shard waits for the full
    attach (or a run with the same arguments), which aggregates."""
    import argparse
    job = pathlib.Path(job).resolve()
    rec = S.read_json(_progress_path(job), None)
    if not rec:
        echo("[offload] no offload run recorded for %s (%s missing): nothing to attach" % (job, _progress_path(job)))
        return RC_ERROR
    over = {k: getattr(opts, k) for k in ("lost_contact_min", "retry_backoff_s", "retry_backoff_max_s", "auth", "colab_idle_min",
                                          "colab_transfer_idle_min")
            if getattr(opts, k, None) is not None}
    ns = argparse.Namespace(**dict(rec.get("opts") or {}, **over))
    sess = getattr(opts, "session", None)
    if not sess:
        return run(job, ns, client_factory=client_factory, echo=echo, attach=True)
    reg = Registry(job)
    e = reg.load()["sessions"].get(sess)
    if not e or e.get("state") != "running":
        echo("[offload] %s: not a launched VM without a supervisor (state %s)" % (sess, (e or {}).get("state")))
        return RC_ERROR
    if pid_alive(e.get("pid")) and e.get("host") == socket.gethostname() and int(e.get("pid") or 0) != os.getpid():
        echo("[offload] %s: still supervised by a live runner (pid %s)" % (sess, e.get("pid")))
        return RC_ERROR
    client_factory = client_factory or (lambda config=None: colab_client(config, ns))
    plan = S.read_json(S.offload_dir(job) / "job_bundle_manifest.json", {}) or {}
    uploaded = {f["rel"]: f["sha256"] for f in plan.get("files", [])}
    cli = client_factory(config=pathlib.Path(e["config"]))
    cli.snapshot_config()
    sdir = pathlib.Path(e["config"]).parent
    reg.update(sess, pid=os.getpid(), host=socket.gethostname(), attached=S.utc_now(), attached_by="snl offload attach --session")
    poll = R.poll_script(job.name, uploaded, int(getattr(ns, "checkpoint_interval_s", 240) or 240), int(getattr(ns, "poll_seconds", 15) or 15))
    budget = 60.0 * float(getattr(ns, "lost_contact_min", DEFAULT_LOST_CONTACT_MIN) or DEFAULT_LOST_CONTACT_MIN)
    backoff = float(getattr(ns, "retry_backoff_s", DEFAULT_RETRY_BACKOFF_S) or DEFAULT_RETRY_BACKOFF_S)
    try:
        while True:
            st = poll_with_backoff(cli, sess, poll, int(getattr(ns, "checkpoint_interval_s", 240) or 240) + 300, echo,
                                   budget_s=budget, backoff_s=backoff, endpoint=e.get("endpoint"))
            if st.get("has_ckpt_tar"):
                try:
                    cli.download(sess, S.REMOTE_ROOT + "/checkpoints_sync.tar.gz", sdir / "checkpoints.tar.gz")
                    _extract(sdir / "checkpoints.tar.gz", sdir / "checkpoints")
                except Exception as ex:                          # noqa: BLE001
                    echo("[offload] checkpoint sync of %s skipped: %s" % (sess, ex))
            if not st.get("alive"):
                break
        download_with_retry(cli, sess, S.REMOTE_ROOT + "/results_bundle.tar.gz", sdir / "results.tar.gz", echo, backoff_s=backoff)
        files = _extract(sdir / "results.tar.gz", sdir / "results")
    except LostContact as ex:
        reg.update(sess, pid=None, lost_contact=S.utc_now())
        echo("[offload] %s unreachable (%s): LEFT RUNNING; attach again later" % (sess, ex))
        return RC_INCOMPLETE
    reg.update(sess, state="results_downloaded", remote_returncode=st.get("returncode"), recovered=S.utc_now())
    echo("[offload] %s finished (rc %s): %d result file(s) in %s" % (sess, st.get("returncode"), len(files), sdir / "results"))
    r = stop_and_confirm(cli, sess, e.get("endpoint"), reg, echo)
    out = RC_OK if r["stop_confirmed"] else RC_STOP_UNCONFIRMED
    if e.get("role") in ("single", "po") and st.get("returncode") == 0:
        out = max(out, merge_session(job, sess, echo))
    elif e.get("role") in ("n1", "n2", "agg"):
        echo("[offload] %s is part of a tier-2 suite: run `snl offload attach %s` (no --session) to aggregate and merge" % (sess, job))
    return out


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
    client_factory = client_factory or (lambda config=None: colab_client(config, opts))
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
        if str(e.get("role") or "").startswith("fleet:") and e.get("state") == "running":
            from . import fleet_run as FR                          # RF-29: finished items pulled; the stop goes ahead
            frc, _ = FR.recover_fleet_vm(job, name, e, cli, sdir, uploaded, echo, force_stop=True, attempts=1, backoff_s=0)
            reg.update(name, stopped_by="snl offload stop")
            if frc != RC_OK:
                rc = max(rc, RC_INCOMPLETE)
        elif e.get("state") in ("running", "bootstrapped") and plan:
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
    client_factory = client_factory or (lambda config=None: colab_client(config, opts))
    jobs = [pathlib.Path(j) for j in (opts.job or [])]
    root = opts.jobs_root or os.environ.get("SNL_JOBS")
    if not jobs and root:
        jobs = [p.parent.parent for p in S.find_offload_registries(root)]   # RF-29: nested loop folders too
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
