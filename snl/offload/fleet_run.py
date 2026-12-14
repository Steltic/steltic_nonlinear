"""RF-29: `snl offload run --tier fleet` (the default when the NLRHA is in the steps) -- see snl/offload/fleet.py.

Order of a run:
1. the goal (--goal or JOB_RECORD.json offload.goal; none -> exit 7, nothing allocated);
2. the bundle without NLRHA records (they are never uploaded: an item that is done is not dispatched), so a re-run of
   the same inputs re-attaches the VMs of an interrupted run;
3. on this computer: the RF-12 pre-check (disclosed) and the item list (`snl run --only nlrha` with
   SNL_NLRHA_PLAN_ONLY: records x placements and which saved records still match their keys);
4. the allocator starts (background) and the flat queue runs: NLRHA items and the NSP item; each finished NLRHA item's
   records are merged into <job>/nlrha/records at once;
5. once every NLRHA item is done, the aggregation runs on one kept VM (NLRHA_RESUME_ONLY=1, every record uploaded);
   RF-12: a concurrent NSP is discarded when the NLRHA is NOT ACCEPTABLE (a push still running is stopped);
6. every VM stopped and confirmed; the run record holds the fleet (types, vCPU, CPU models, CU/h), every allocation
   attempt and every item."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import threading
import time

from . import bundle as B
from . import colab as C
from . import fleet as F
from . import settings as S

PLAN_TIMEOUT_S = 3600


def local_nlrha_plan(job: pathlib.Path, plan: dict, echo=print) -> dict | None:
    """The NLRHA work items on THIS computer (`snl run --only nlrha <pass-through>` with SNL_NLRHA_PLAN_ONLY): model,
    gravity, modal analysis and record selection only. None when it fails (the fallback items are disclosed)."""
    od = S.offload_dir(job)
    out = od / "nlrha_plan.json"
    if out.exists():
        out.unlink()
    cmd = [sys.executable, "-m", "snl", "run", str(job), "--only", "nlrha", "--no-criteria", *list(plan.get("passthrough") or [])]
    env = dict(os.environ, SNL_NLRHA_PLAN_ONLY=str(out))
    env.pop("SNL_NLRHA_ONLY_RECORDS", None)
    echo("[offload] fleet: listing the NLRHA items on this computer (records x placements; no analysis)")
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=PLAN_TIMEOUT_S,
                            stdin=subprocess.DEVNULL, env=env)
        (od / "nlrha_plan.log").write_text((cp.stdout or "") + (cp.stderr or ""), encoding="utf-8")
    except (OSError, subprocess.TimeoutExpired) as ex:
        echo("[offload] fleet: the item list could not be made here (%s)" % ex)
        return None
    return S.read_json(out, None)


def _n_records(args) -> int:
    from . import runner as RN
    return RN._n_records(args)


def build_items(job, plan, nl_plan, other_steps, known) -> tuple[list, dict]:
    """NLRHA items (record x placement, those not yet saved), the NSP/DDM item and the aggregation item."""
    items, info = [], {}
    if nl_plan and nl_plan.get("items"):
        info = dict(source="plan", suite_size=nl_plan.get("suite_size"), placements=nl_plan.get("placements"),
                    no_live=nl_plan.get("no_live"), torsion=nl_plan.get("torsion"))
        done = [q for q in nl_plan["items"] if q.get("done")]
        info["already_saved"] = [F.item_id(q["record"], q["placement"]) for q in done]
        for q in nl_plan["items"]:
            if q.get("done"):
                continue
            env = {"SNL_NLRHA_ONLY_RECORDS": str(q["record"]), "SNL_NLRHA_COMPUTE_ONLY": "1"}
            if q["placement"] and len(nl_plan.get("placements") or []) > 1:
                env["SNL_NLRHA_ONLY_PLACEMENTS"] = q["placement"]
            items.append(F.Item(F.item_id(q["record"], q["placement"]), "nlrha", 1, record=q["record"], placement=q["placement"],
                                files=["nlrha/" + f for f in q.get("files") or []], label=q.get("label", ""), env=env, steps=["nlrha"]))
    else:
        n = _n_records(plan["remote_args"])
        info = dict(source="fallback: the item list could not be made on this computer -- one item per record, every placement "
                           "in it (coarser; no saved record is reused)", suite_size=n)
        for i in range(1, n + 1):
            items.append(F.Item("r%d_all" % i, "nlrha", 1, record=i, placement=None, files=[], env={
                "SNL_NLRHA_ONLY_RECORDS": str(i), "SNL_NLRHA_COMPUTE_ONLY": "1"}, steps=["nlrha"]))
    if other_steps:
        items.append(F.Item("po", "po", F.NSP_WIDTH, label="NSP %s" % " + ".join(other_steps), steps=list(other_steps)))
    agg = F.Item("agg", "agg", 1, label="NLRHA aggregation (NLRHA_RESUME_ONLY=1)", env={"NLRHA_RESUME_ONLY": "1"}, steps=["nlrha"])
    agg.state = "blocked"
    items.append(agg)
    for it in items:
        it.est_s = F.estimate(it, known)
    return items, info


def _trap_termination() -> dict:
    """SIGTERM (and SIGBREAK on Windows) become a cancel (KeyboardInterrupt), so the run's `finally` stops every VM and
    writes offload_run_record.json. A hard kill (TerminateProcess, SIGKILL) cannot be caught: then
    colab_offload/run_in_progress.json is the partial record, and `snl offload attach` / `recover` take over."""
    import signal
    old = {}
    if threading.current_thread() is not threading.main_thread():
        return old

    def _raise(signum, frame):                                    # noqa: ARG001
        raise KeyboardInterrupt("signal %s" % signum)
    for name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            old[sig] = signal.signal(sig, _raise)
        except (ValueError, OSError):
            pass
    return old


def _restore_signals(old: dict) -> None:
    import signal
    for sig, h in (old or {}).items():
        try:
            signal.signal(sig, h)
        except (ValueError, OSError, TypeError):
            pass


def run_fleet(job, opts, client_factory, echo, goal_info, base_plan) -> int:
    from . import runner as RN
    from .. import workflow as WF
    job = pathlib.Path(job).resolve()
    goal = goal_info["goal"]
    steps = base_plan["steps"]
    # (2) no NLRHA records in the bundle: the items that are done are simply not dispatched
    plan = B.build_plan(job, steps=steps, passthrough=opts.passthrough, overlays=opts.include_overlay, resume=False,
                        cli_pins=opts.pin, constraints_path=opts.constraints)
    echo("[offload] fleet bundle %s: %d file(s) uploaded as they are (no NLRHA records; no scanning, no consent gate)"
         % (plan["bundle_sha256"][:12], len(plan["files"])))
    man = B.pack(plan)
    tar_path = pathlib.Path(man["bundle_path"])
    uploaded = {f["rel"]: f["sha256"] for f in plan["files"]}
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + RN.uuid.uuid4().hex[:4]
    slug = "".join(c if c.isalnum() else "-" for c in job.name.lower()).strip("-")[:12] or "job"
    reg = RN.Registry(job)
    slots = RN.SL.SlotRegistry(override_limit=int(getattr(opts, "session_limit", 0) or 0) or None)
    # RF-23 for the fleet: the live VMs of an interrupted run with the same inputs are taken over, not duplicated
    pr = RN.prior_run(job)
    prec = pr.get("record") or {}
    if pr.get("supervised"):
        echo("[offload] VM(s) %s of run %s are still supervised by a live runner on this computer: not starting another supervisor"
             % (", ".join(pr["supervised"]), prec.get("run_id")))
        return RN.RC_ERROR
    adopt = [n for n in (pr.get("live") or []) if str((pr["sessions"][n] or {}).get("role", "")).startswith("fleet:")]
    if adopt and prec.get("bundle_sha256") != plan["bundle_sha256"]:
        echo("[offload] live VM(s) %s belong to run %s with OTHER inputs (bundle %s, now %s): `snl offload stop %s` first"
             % (", ".join(adopt), prec.get("run_id"), str(prec.get("bundle_sha256"))[:12], plan["bundle_sha256"][:12], job))
        return RN.RC_ERROR
    if adopt:
        run_id = prec["run_id"]
        echo("[offload] RF-23: fleet run %s was interrupted; taking over %s" % (run_id, ", ".join(adopt)))
    base_cli = client_factory(config=None)
    usage_before = base_cli.usage()
    rf12 = {"applies": "fleet: local pre-check (RF-21)", "mode": RN.nsp_mode(plan)}
    other = [s for s in steps if s != "nlrha"]
    progress = dict(run_id=run_id, bundle_sha256=plan["bundle_sha256"], tier="fleet", tier_reason="RF-29 fleet (goal %s)" % goal,
                    steps=steps, goal=goal_info, started=prec.get("started") if adopt else S.utc_now(), pid=os.getpid(),
                    host=socket.gethostname(), opts=RN._opts_dict(opts), rf12=rf12, completed=None)
    S.write_json(RN._progress_path(job), progress)
    t0 = time.time()
    status, rc, warnings = "complete", RN.RC_OK, []
    old_sig = _trap_termination()                                 # smoke finding: a SIGTERM / Ctrl-Break still writes the record
    fleet = alloc = None
    merged = {"po": None, "agg": None}
    try:
        if "pushover" in steps and "nlrha" in steps:              # RF-21 / RF-12: the pre-check here (disclosed)
            rf12["precheck"] = RN.local_rf12_precheck(job, plan, echo)
            rf12["nlrha_first"] = bool(rf12["precheck"].get("nlrha_first"))
        nl_plan = local_nlrha_plan(job, plan, echo)
        known = F.load_durations(job)
        items, item_info = build_items(job, plan, nl_plan, other, known)
        po = next((it for it in items if it.kind == "po"), None)
        if po is not None and rf12["mode"] != "concurrent" and rf12.get("nlrha_first"):
            po.state = "blocked"                                  # RF-21 (--nsp-mode sequential): after the NLRHA verdict
        n_nl = sum(1 for it in items if it.kind == "nlrha")
        target = F.target_workers(n_nl, po is not None and po.state == "pending")
        echo("[offload] fleet (goal %s): %d NLRHA item(s)%s%s -> target %d worker(s), one per vCPU"
             % (goal, n_nl, " (%d already saved)" % len(item_info.get("already_saved") or []) if item_info.get("already_saved") else "",
                " + the NSP (%d directions)" % F.NSP_WIDTH if po is not None else "", target))
        progress.update(items_info=item_info, target_workers=target)
        S.write_json(RN._progress_path(job), progress)

        def on_item_done(fl, it, vm, folder):
            return _item_done(job, plan, fl, it, vm, folder, merged, echo)

        def on_progress(fl):
            try:
                S.write_json(RN._progress_path(job), dict(progress, fleet=fl.snapshot()))
            except Exception:                                     # noqa: BLE001
                pass

        fleet = F.Fleet(job=job, plan=plan, tar_path=tar_path, uploaded=uploaded, opts=opts, client_factory=client_factory, reg=reg,
                        slots=slots, run_id=run_id, goal=goal, items=items, echo=echo, on_item_done=on_item_done, on_progress=on_progress)
        caps = {}
        for kv in getattr(opts, "type_cap", None) or []:
            k, _, v = str(kv).partition("=")
            if k in F.SHAPES and v.isdigit():
                caps[k] = int(v)
        alloc = F.Allocator(goal=goal, job_name=slug, run_tag=run_id[-4:], client_factory=client_factory, slots=slots,
                            sessions_dir=S.offload_dir(job) / "sessions", need_fn=fleet.need_vcpu, provision_fn=fleet.provision,
                            echo=echo, topup_s=float(getattr(opts, "topup_s", F.DEFAULT_TOPUP_S) or F.DEFAULT_TOPUP_S),
                            retry_503_s=float(getattr(opts, "retry_503_s", F.DEFAULT_RETRY_503_S) or F.DEFAULT_RETRY_503_S),
                            max_vms=int(getattr(opts, "max_vms", 0) or 0), type_caps=caps, types=getattr(opts, "fleet_types", None) or None,
                            cancel=fleet.cancel, reg=reg, run_id=run_id, new_timeout_s=float(getattr(opts, "new_timeout_s", 300) or 300))
        fleet.allocator = alloc
        for name in adopt:
            _adopt(fleet, alloc, name, pr["sessions"][name], prec, client_factory, echo)
        alloc.start()
        _loop(job, plan, fleet, alloc, rf12, merged, warnings, echo, opts, tar_path)
        counts = fleet.counts()
        failed = [it.id for it in fleet.items.values() if it.state == "failed"]
        if fleet.fatal:
            status, rc = "failed", RN.RC_ERROR
        elif failed or counts.get("pending") or counts.get("running"):
            status, rc = "incomplete", RN.RC_INCOMPLETE
            warnings.append("fleet run INCOMPLETE: item(s) %s did not finish (failed twice, or no VM could run them); "
                            "every finished record is merged in nlrha/records -- a re-run of the same command runs only the rest"
                            % ", ".join(failed or [it.id for it in fleet.items.values() if it.state in ("pending", "running")]))
    except KeyboardInterrupt:
        if fleet:
            fleet.cancel.set()
        status, rc = "cancelled", RN.RC_CANCELLED
        warnings.append("cancelled on this computer; every VM was stopped (the items in flight are lost; finished ones are merged)")
    except Exception as ex:                                       # noqa: BLE001
        status, rc = "failed", RN.RC_ERROR
        warnings.append("%s: %s" % (type(ex).__name__, ex))
    finally:
        _restore_signals(old_sig)
        if fleet is not None:
            fleet.closed.set()
        if alloc is not None:
            alloc.close()
        if fleet is not None:
            fleet.stop_all()
        snap = fleet.snapshot() if fleet is not None else {}
        slices = [v["report"] | {"session": v["session"]} for v in snap.get("vms", [])]
        unconfirmed = [s["session"] for s in slices if s.get("stop_confirmed") is False]
        if unconfirmed:
            warnings.append("no stop confirmation for %s: run `snl offload sweep` or `colab stop -s <session>` now" % ", ".join(unconfirmed))
        usage_after = base_cli.usage()
        cu = _cu_used(snap)
        record = {
            "schema": "snl-offload-run-1", "run_id": run_id, "completed": S.utc_now(), "status": status, "job": str(job),
            "tier": "fleet", "tier_reason": "RF-29 fleet", "goal": goal_info, "steps": steps, "bundle_sha256": plan["bundle_sha256"],
            "pins": plan["pins"], "constraints_sha256": plan["constraints"]["sha256"], "overlays": plan["overlays"],
            "upload_scan": plan.get("upload_scan", "none"), "remote_args": plan["remote_args"], "wall_s": round(time.time() - t0, 1),
            "usage_before": C.parse_usage(usage_before), "usage_after": C.parse_usage(usage_after),
            "fleet": dict(target_workers=progress.get("target_workers"), items_info=progress.get("items_info"),
                          vms=[{k: v for k, v in vm.items() if k != "report"} for vm in snap.get("vms", [])],
                          vcpu_granted=sum(v["vcpu"] for v in snap.get("vms", [])), cu_estimate=cu,
                          allocator=snap.get("allocator"), items=snap.get("items"), events=snap.get("events"),
                          prepare_failures=snap.get("prepare_failures") or [], fatal=snap.get("fatal")),
            "slices": slices, "stop_confirmed_all": not unconfirmed, "warnings": warnings, "rf12": rf12,
            "merged": {k: (len(v) if isinstance(v, list) else v) for k, v in merged.items()},
            "left_running": [], "attached": adopt,
        }
        if rc == RN.RC_OK and unconfirmed:
            rc = RN.RC_STOP_UNCONFIRMED
        record["exit_code"] = rc
        try:
            S.write_json(RN._progress_path(job), dict(S.read_json(RN._progress_path(job), {}) or {}, completed=status, finished=S.utc_now()))
        except Exception:                                         # noqa: BLE001
            pass
        try:
            record["disclosed_in"] = RN.disclose(job, record) if (status == "complete" or merged.get("agg")) else []
        except Exception as ex:                                   # noqa: BLE001
            record["disclosed_in"] = ["failed: %s" % ex]
        od = S.offload_dir(job)
        S.write_json(od / "offload_run_record.json", record)
        with open(od / "offload_history.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
        for w in warnings:
            echo("[offload] WARNING: " + w)
        echo("[offload] %s (exit %d); fleet %s; about %.2f CU; record: %s" % (
            status, rc, ", ".join("%s %s" % (v["type"], v["session"]) for v in snap.get("vms", [])) or "none", cu, od / "offload_run_record.json"))
    return rc


def _cu_used(snap) -> float:
    tot = 0.0
    for v in snap.get("vms", []):
        secs = (v.get("report") or {}).get("timings", {}).get("vm_s")
        if secs:
            tot += float(v["cu_h"]) * secs / 3600.0
    return round(tot, 3)


def _adopt(fleet, alloc, name, entry, prec, client_factory, echo):
    """RF-23: a ready VM of the interrupted run joins this fleet with the items it was running."""
    key = entry.get("shape_key")
    if key not in F.SHAPES:
        return
    sdir = S.offload_dir(fleet.job) / "sessions" / name
    cli = client_factory(config=sdir / "colab_config.json")
    cli.snapshot_config()
    vm = F.VM(name, key, cli, sdir)
    vm.vcpu = int(entry.get("vcpu") or vm.vcpu)
    vm.endpoint = entry.get("endpoint")
    vm.state, vm.t_ready = "ready", time.time()
    vm.report["attached"] = S.utc_now()
    fleet.vms[name] = vm
    alloc.granted[key] = alloc.granted.get(key, 0) + 1
    fleet.slots.hold(name, job=fleet.job.name, shape_key=key, vcpu=vm.vcpu)
    fleet.reg.update(name, state="running", pid=os.getpid(), host=socket.gethostname(), attached=S.utc_now())
    prev = ((prec.get("fleet") or {}).get("items")) or {}
    for iid, d in prev.items():
        it = fleet.items.get(iid)
        if it is not None and d.get("state") == "running" and d.get("vm") == name and it.state == "pending":
            it.state, it.vm, it.attempts, it.t_start, it.width = "running", name, max(1, int(d.get("attempts") or 1)), time.time(), int(d.get("width") or 1)
            it.history.append(dict(vm=name, type=key, start="earlier run (attached)"))
            vm.running[iid] = it
    echo("[offload] RF-23: %s re-attached (%s, %d vCPU) with %s" % (name, F.SHAPES[key]["label"], vm.vcpu, ", ".join(vm.running) or "no running item"))


def recover_fleet_vm(job, name, entry, cli, sdir, uploaded, echo, force_stop=False, attempts=3, backoff_s=30.0):
    """`snl offload recover` / `stop` for a fleet VM whose runner is gone. The items it was running come from the run's
    progress record. Every finished item is downloaded into sessions/<vm>/items/<id>/ and its NLRHA records are copied
    to nlrha/records/ (keyed resume checkpoints: a later run or the aggregation re-checks their keys).
    Returns (rc, stop): stop False = an item is still running or the VM is unreachable -> LEFT RUNNING (unless
    force_stop, the user's explicit stop, which goes ahead after the pull)."""
    from . import remote as R, runner as RN
    job = pathlib.Path(job)
    prec = S.read_json(RN._progress_path(job), {}) or {}
    items = ((prec.get("fleet") or {}).get("items")) or {}
    ids = sorted(i for i, d in items.items() if d.get("vm") == name and d.get("state") == "running")
    if not ids:
        return RN.RC_OK, True                                    # nothing of the run left on it: idle, stop it
    code = R.fleet_poll_script(job.name, ids, uploaded, S.REMOTE_ROOT + "/fleet_out.tar.gz")
    st = None
    for k in range(max(1, int(attempts))):
        try:
            st = R.parse_marker(cli.exec_code(name, code, timeout=900, stream=False).stdout, "FLEET_STATUS:")
            if st is not None:
                break
        except Exception as ex:                                   # noqa: BLE001
            echo("[offload] %s: fleet poll failed (%s)" % (name, str(ex)[:200]))
        if k + 1 < attempts:
            time.sleep(backoff_s)
    if st is None:
        echo("[offload] %s: unreachable -- %s" % (name, "stopping it anyway (explicit stop)" if force_stop else
             "LEFT RUNNING, not stopped (recover again later, `snl offload attach`, or `recover --stop-only`)"))
        return RN.RC_INCOMPLETE, bool(force_stop)
    stat = st.get("items") or {}
    alive = [i for i in ids if (stat.get(i) or {}).get("alive")]
    done = [i for i in ids if (stat.get(i) or {}).get("packed")]
    got = []
    if done and st.get("tar"):
        try:
            RN.download_with_retry(cli, name, S.REMOTE_ROOT + "/fleet_out.tar.gz", sdir / "fleet_out.tar.gz", echo,
                                   attempts=attempts, backoff_s=backoff_s)
            tmp = sdir / "_fleet_in"
            shutil.rmtree(tmp, ignore_errors=True)
            RN._extract(sdir / "fleet_out.tar.gz", tmp)
            for iid in done:
                dest = sdir / "items" / iid
                shutil.rmtree(dest, ignore_errors=True)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if (tmp / iid).exists():
                    (tmp / iid).replace(dest)
                for f in sorted(dest.glob("nlrha/records/*.pkl")):
                    (job / "nlrha" / "records").mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, job / "nlrha" / "records" / f.name)
                got.append(iid)
        except Exception as ex:                                   # noqa: BLE001
            echo("[offload] %s: finished item(s) %s could not be downloaded (%s)%s" % (name, ", ".join(done), str(ex)[:200],
                 "; stopping anyway (explicit stop)" if force_stop else " -- LEFT RUNNING so they are not lost"))
            return RN.RC_INCOMPLETE, bool(force_stop)
    if got:
        echo("[offload] %s: fleet item(s) %s recovered into %s; their NLRHA records are in nlrha/records (a new `snl offload "
             "run` or `attach` uses them)" % (name, ", ".join(got), sdir / "items"))
    if alive and not force_stop:
        echo("[offload] %s: item(s) %s still running on the VM; not stopped (`snl offload attach %s` supervises them again)"
             % (name, ", ".join(alive), job))
        return RN.RC_INCOMPLETE, False
    return (RN.RC_INCOMPLETE if alive else RN.RC_OK), True


def _item_done(job, plan, fleet, it, vm, folder: pathlib.Path, merged, echo) -> bool:
    from . import runner as RN
    folder = pathlib.Path(folder)
    if it.kind == "nlrha":
        rec = folder / "nlrha" / "records"
        want = [pathlib.Path(f).name for f in it.files] if it.files else None
        have = sorted(p.name for p in rec.glob("*.pkl")) if rec.is_dir() else []
        if want is not None and not set(want) <= set(have):
            return False
        if want is None and not have:
            return False
        dst = job / "nlrha" / "records"
        dst.mkdir(parents=True, exist_ok=True)
        for n in (want or have):
            shutil.copy2(rec / n, dst / n)
        return True
    if it.kind == "po":
        if merged.get("agg"):                                     # the aggregation is merged: only the po step outputs
            merged["po"] = RN._merge_into_job(job, folder, only_prefixes=RN.PO_OWN_OUTPUTS)
            fleet.po_after_agg = True
        else:
            merged["po"] = RN._merge_into_job(job, folder)
        merged["po_changed_inputs"] = RN.merge_changed_inputs(job, folder, plan, echo)
        fleet.po_folder = folder
        return True
    if it.kind == "agg":
        step = ((S.read_json(folder / "snl_run.json", {}) or {}).get("steps") or {}).get("nlrha") or {}
        if step.get("returncode") != 0:
            fleet.agg_failed = "the aggregation's nlrha step returned rc %s (see %s/remote_solver.log)" % (step.get("returncode"), folder)
            return False
        merged["agg"] = RN._merge_into_job(job, folder)
        fleet.agg_folder = folder
        return True
    return False


def _stage_agg(job, plan, fleet, tar_path, merged):
    """The aggregation bundle: the inputs as uploaded + the po outputs (when merged) + every record file."""
    from . import runner as RN
    members = RN.bundle_members(tar_path)
    extra = {}
    for p in sorted((job / "nlrha" / "records").glob("*.pkl")):
        extra["nlrha/records/" + p.name] = p.read_bytes()
    po_folder = getattr(fleet, "po_folder", None)
    if po_folder is not None:
        for p in sorted(pathlib.Path(po_folder).rglob("*")):
            if p.is_file():
                rel = p.relative_to(po_folder).as_posix()
                if not rel.startswith("_changed_inputs/") and rel not in RN.LOG_NAMES and rel not in members:
                    extra[rel] = p.read_bytes()
    allm = dict(members, **extra)
    fleet.agg_tar = B.write_tar(S.offload_dir(job) / "agg_bundle.tar.gz", allm)
    fleet.agg_uploaded = {k: S.sha256_bytes(v) for k, v in allm.items() if k in members or k.startswith("nlrha/records/")}
    fleet.agg_po_included = po_folder is not None


def _loop(job, plan, fleet, alloc, rf12, merged, warnings, echo, opts, tar_path):
    from .. import workflow as WF
    from . import runner as RN
    agg = fleet.items["agg"]
    po = fleet.items.get("po")
    poll_s = fleet.poll_s
    deadline_idle = 60.0 * float(getattr(opts, "alloc_wait_min", RN.DEFAULT_ALLOC_WAIT_MIN) or RN.DEFAULT_ALLOC_WAIT_MIN)
    t_usable = time.time()        # smoke finding: the no-VM deadline runs from the last moment a VM was usable (or the
    decided = False               # start); requests in flight do not reset it -- a type that keeps answering 503 slowly
    #                               would otherwise hold the run open indefinitely
    announced = None
    while not fleet.cancel.is_set():
        if fleet.fatal:                                           # smoke finding: a failed prepare that will not heal
            warnings.append("fleet stopped: " + fleet.fatal)
            echo("[offload] fleet: STOPPING -- %s" % fleet.fatal)
            break
        fleet.dispatch()
        fleet.poll()
        nl = [it for it in fleet.items.values() if it.kind == "nlrha"]
        nl_left = [it for it in nl if it.state in ("pending", "running")]
        nl_failed = [it for it in nl if it.state == "failed"]
        if agg.state == "blocked" and not nl_left:
            if nl_failed:
                agg.state = "failed"
                agg.history.append(dict(why="not run: NLRHA item(s) %s failed" % ", ".join(it.id for it in nl_failed)))
                warnings.append("NLRHA item(s) %s failed twice: no aggregation was run; the other records are merged in nlrha/records"
                                % ", ".join(it.id for it in nl_failed))
            else:
                _stage_agg(job, plan, fleet, tar_path, merged)
                agg.state = "pending"
                echo("[offload] fleet: every NLRHA item is done -> aggregation (%d record file(s), NLRHA_RESUME_ONLY=1)" % len(list((job / "nlrha" / "records").glob("*.pkl"))))
                alloc.kick.set()
        if agg.state in ("done", "failed") and not decided:
            decided = True
            nl_step = None
            if agg.state == "done":
                nl_step = ((S.read_json(pathlib.Path(fleet.agg_folder) / "snl_run.json", {}) or {}).get("steps") or {}).get("nlrha")
            elif getattr(fleet, "agg_failed", None):
                warnings.append(fleet.agg_failed)
            if po is not None and rf12["mode"] == "concurrent" and "pushover" in po.steps and "nlrha" in plan["steps"]:
                dec = WF.rf12_discard(str(job), rf12.get("precheck"), nl_step)
                rf12["decision"] = dec
                echo("[offload] RF-12 concurrent: %s" % (("NLRHA NOT ACCEPTABLE -> NSP " + dec["text"]) if dec.get("discard") else dec["why"]))
                if dec.get("discard") and po.state in ("running", "pending", "blocked"):
                    with fleet.lock:
                        vm = fleet.vms.get(po.vm) if po.vm else None
                        if vm is not None:
                            vm.running.pop(po.id, None)
                        po.state = "discarded"
                        po.history.append(dict(discarded=S.utc_now(), why="NLRHA NOT ACCEPTABLE (RF-12); push stopped"))
                    rf12["stopped_early"] = True
            elif po is not None and po.state == "blocked":       # RF-21 (--nsp-mode sequential)
                dec = WF.rf12_skip(str(job), rf12["precheck"], nl_step)
                rf12["decision"] = dec
                if dec.get("skip"):
                    po.state = "skipped"
                    echo("[offload] RF-21/RF-12: the NLRHA is NOT ACCEPTABLE -> NSP %s" % dec["text"])
                else:
                    po.state = "pending"
                    echo("[offload] RF-21: %s -> the NSP item starts now" % dec.get("why"))
                    alloc.kick.set()
        open_items = [it for it in fleet.items.values() if it.state in ("pending", "running", "blocked")]
        if not open_items:
            break
        with fleet.lock:
            usable = [vm for vm in fleet.vms.values() if vm.state in ("ready", "provisioning")]
            infl = len(alloc.inflight)
        if usable:
            t_usable, announced = time.time(), None
        elif alloc.initial_done.is_set() or infl:
            askable = [t for t, st in alloc.status.items() if st.get("state") != "prep_failed" and int(alloc.type_caps.get(t, 1)) != 0]
            if not askable and not infl:
                warnings.append("no machine type is left to ask for (every allowed type failed to prepare): %s"
                                % ", ".join("%s %s" % (t, st["state"]) for t, st in alloc.status.items()))
                break
            if announced != "no_vm" and alloc.initial_done.is_set():   # never silent while waiting with no VM
                announced = "no_vm"
                echo("[offload] fleet: no VM at the moment; the top-up asks again every %.0f s (types: %s); the run gives up "
                     "%.0f min after the last usable VM (--alloc-wait-min)" % (
                         alloc.topup_s, ", ".join("%s %s" % (t, st["state"]) for t, st in alloc.status.items()), deadline_idle / 60))
            if time.time() - t_usable > deadline_idle:
                warnings.append("no usable VM for %.0f min (every type refused, unavailable, hung or still answering; see the "
                                "allocation attempts in the run record)" % (deadline_idle / 60))
                break
        fleet.release_idle(keep_one=agg.state in ("blocked", "pending"))
        if fleet.cancel.wait(poll_s):
            break
    _finalise(job, plan, fleet, rf12, merged, warnings, echo)


def _finalise(job, plan, fleet, rf12, merged, warnings, echo):
    from . import runner as RN
    if not merged.get("agg"):
        return
    parts = ([pathlib.Path(fleet.po_folder)] if getattr(fleet, "po_folder", None) else []) + [pathlib.Path(fleet.agg_folder)]
    RN._merge_snl_run(job, parts)
    dec = rf12.get("decision") or {}
    if dec.get("skip") or dec.get("discard"):
        RN._rf12_supersede(job, rf12.get("precheck"), dec)
        rf12["sheet_rebuilt_locally"] = RN.rebuild_sheet(job, echo)
        if not rf12["sheet_rebuilt_locally"].get("ok"):
            warnings.append("RF-12: the comparison sheet could not be rebuilt with the NSP superseded: run `snl report %s`" % job)
    elif getattr(fleet, "po_after_agg", False) or (getattr(fleet, "po_folder", None) and not getattr(fleet, "agg_po_included", False)):
        r = RN.rebuild_sheet(job, echo)
        rf12["sheet_rebuilt_locally"] = r
        if not r.get("ok"):
            warnings.append("the comparison sheet could not be rebuilt with the pushover/DDM outputs: run `snl report %s`" % job)
