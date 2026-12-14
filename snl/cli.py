"""snl -- Steltic_nonlinear orchestrator.

    python -m snl collect <job folder>                      # FIRST: read the component parameters out of the standards
    python -m snl run <package.zip | folder> [--out DIR] [--steltic-engine DIR] [--params hinge_params.json]
                                            [--only pushover nlrha ddm] [--skip ...] [--parallel 2] [--dt 0.01] ...
    python -m snl report <job folder>            # rebuild four_analyses.html + snl_summary.json from existing outputs
    python -m snl inspect <package.zip | folder> # read the design basis (the Pushover Analyst's reader)
    python -m snl confirm <job folder> [--check] [--json] [--by NAME] [--note TEXT]
                                                 # user-designed building (HR build-only): check the model and confirm it
                                                 # before the long runs; `run` refuses a build-only package until then
    python -m snl review <job folder> [--focus "..."] [--no-standards] [--max-searches N]
                                                 # the model's engineer's review of the run, grounded in the standards (snl/review.py)
    python -m snl offload {status,preflight,pack,run,recover,stop,merge,sweep} ...
                                                 # optional: `snl run` on Google Colab CPU VMs, only when called; the bundle
                                                 # uploads as it is (docs/README_offload.md)

One command takes the Steltic output package (the Download .zip or the job folder) and runs the three nonlinear
analyses in sequence -- Pushover (ASCE 41 NSP), NLRHA (ASCE 7-22 Chapter 16) and DDM (GMNIA system capacity) --
each in its own process (openseespy is a process singleton), writes every output the three tools define
(pushover/, nlrha/, ddm_*.{html,json}, the four 3-D viewers and their hub), then the four-analyses comparison
sheet. Steps run independently: a failure in one is logged in snl_run.json and the others still run.
"""
from __future__ import annotations
import argparse, json, os, re, shutil, subprocess, sys, time, zipfile

STEPS = ("pushover", "nlrha", "ddm")


def _unpack(src, out):
    """Return the job folder: an existing folder as is, or a zip extracted next to it (or into --out)."""
    src = os.path.abspath(src)
    if os.path.isdir(src):
        return src
    if not zipfile.is_zipfile(src):
        sys.exit("input must be a Steltic job folder or its .zip")
    name = os.path.splitext(os.path.basename(src))[0]
    dest = os.path.abspath(out) if out else os.path.join(os.path.dirname(src), name)
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(src) as z:
        names = z.namelist()
        # a zip that wraps everything in one top folder is flattened so report.html sits in the job root
        tops = {n.split("/")[0] for n in names if "/" in n}
        wrap = len(tops) == 1 and not any(n in ("report.html", "model_opensees.py", "cfg.py") for n in names)
        for n in names:
            rel = n.split("/", 1)[1] if wrap and "/" in n else n
            if not rel or rel.endswith("/"):
                continue
            target = os.path.join(dest, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(n) as f, open(target, "wb") as g:
                shutil.copyfileobj(f, g)
    for req in ("report.html", "model_opensees.py", "cfg.py"):
        if not os.path.exists(os.path.join(dest, req)):
            sys.exit(f"{req} missing after unpacking {src} -- is this a Steltic output package?")
    return dest


_NOT_EVALUATED_RX = re.compile(r"^(?:pushover|NLRHA|nlrha|DDM|steltic_ddm)\s+NOT EVALUATED\s+--\s+(.+)$", re.M)


def _not_evaluated(text):
    """NL-R2-L2 / NL-R2-13 follow-up: the reason an engine refused the package up front ('<engine> NOT EVALUATED --
    system ... not supported: ...'), or None. A refusal is a valid outcome, not a failed step."""
    m = _NOT_EVALUATED_RX.search(text or "")
    return m.group(1).strip() if m else None


def _run(cmd, log, env=None, cwd=None):
    t0 = time.time()
    print(">>", " ".join(cmd), flush=True)
    with open(log, "a", encoding="utf-8") as lf:
        lf.write("\n$ " + " ".join(cmd) + "\n"); lf.flush()
        start = lf.tell()
        p = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, env=env, cwd=cwd)
    out = dict(returncode=p.returncode, seconds=round(time.time() - t0), log=log)
    if p.returncode != 0:
        try:
            with open(log, encoding="utf-8", errors="replace") as lf:
                lf.seek(start); why = _not_evaluated(lf.read())
        except OSError:
            why = None
        if why:
            out["not_evaluated"] = why
    return out


def _start(cmd, log, env=None, cwd=None):
    """RF-12 concurrent: start a step in the background with its own console log; _finish collects it."""
    from .offload import colab as _CO                               # kill_tree / process-group start (also used for colab)
    print(">>", " ".join(cmd), "(concurrent; console in %s)" % os.path.basename(log), flush=True)
    lf = open(log, "a", encoding="utf-8")
    lf.write("\n$ " + " ".join(cmd) + "\n"); lf.flush()
    p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, env=env, cwd=cwd, **_CO._tree_kw())
    return dict(proc=p, lf=lf, log=log, start=lf.tell(), t0=time.time(), cmd=cmd)


def _finish(h, stop=False):
    """Wait for (or, stop=True, stop) a step started by _start; the same result dict as _run (+ stopped)."""
    from .offload import colab as _CO
    p = h["proc"]
    stopped = False
    if stop and p.poll() is None:
        _CO.kill_tree(p)
        stopped = True
    rc = p.wait()
    h["lf"].close()
    out = dict(returncode=None if stopped else rc, seconds=round(time.time() - h["t0"]), log=h["log"])
    if stopped:
        out["stopped"] = "stopped while running (its result was going to be discarded)"
    elif rc != 0:
        try:
            with open(h["log"], encoding="utf-8", errors="replace") as lf:
                lf.seek(h["start"]); why = _not_evaluated(lf.read())
        except OSError:
            why = None
        if why:
            out["not_evaluated"] = why
    return out


def cmd_run(a):
    job = _unpack(a.package, a.out)
    from pushover import user_designed as UD                      # user-designed building (HR build-only mode)
    _ud = UD.info(job)
    if _ud and not _ud["confirmed"]:
        why = ("its cfg.py changed after the confirmation" if _ud.get("stale") else "it has not been confirmed")
        print("!! user-designed building: %s. Review the model and the checks, then run `snl confirm %s` "
              "(nothing was run)." % (why, job), flush=True)
        return 3
    UD.print_warning(_ud, "every SNL analysis (pushover, NLRHA, DDM)")
    py = sys.executable
    from pushover import acceptance_rounding as _AR                 # B29: the env carries it to every step (default unrounded)
    _AR.set_decimals(getattr(a, "acceptance_decimals", None))
    print(">> " + _AR.basis())
    env = dict(os.environ)
    if a.steltic_engine:
        env["STELTIC_ENGINE_DIR"] = os.path.abspath(a.steltic_engine)
    steps = [s for s in STEPS if (not a.only or s in a.only) and s not in (a.skip or [])]
    status = dict(job=job, started=time.strftime("%Y-%m-%dT%H:%M:%S"), steps={})
    log = os.path.join(job, "snl_run.log")
    if a.steltic_engine:
        os.environ.setdefault("STELTIC_ENGINE_DIR", os.path.abspath(a.steltic_engine))
    if not _cfg_gate(job, a, status):                             # ex8-nl-r1: never run silently on a fallback basis
        status["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        if not getattr(a, "rf12_precheck_only", None):            # RF-21: a pre-check never rewrites the run record
            json.dump(status, open(os.path.join(job, "snl_run.json"), "w"), indent=1)
        return 4
    from pushover import existing as EX                           # NL-R2-04 (warning only): new-building criteria
    _exist = EX.existing_structure(job)
    EX.print_warning(_exist, "every SNL analysis (pushover, NLRHA, DDM)")
    if _exist:
        status["existing_structure"] = dict(_exist, statement=EX.warning_text(_exist, "every SNL analysis (pushover, NLRHA, DDM)"))
    if _ud:
        status["user_designed"] = dict(confirmed=True, statement=UD.warning_text(_ud, "every SNL analysis (pushover, NLRHA, DDM)"))
    # The component parameters: the file `snl collect` read out of the standards for THIS project when
    # it exists, else what --params names, else the repository placeholder (and the UNVERIFIED banner
    # that goes with it). Collect first is the point: the analyses then run on cited values and the
    # reports need no re-issue.
    from . import collect as _C
    from pushover import params_schema as _PS
    collected = os.path.join(job, _C.OUT_NAME)
    params_path = os.path.abspath(a.params) if a.params else (collected if os.path.exists(collected) else None)
    # --no-collect: the user chose to run WITHOUT collecting the specification values (no standards corpus on
    # this PC, or they prefer not to add one). The run is the same; the reports say why every check that uses
    # the component parameters is UNVERIFIED (the marker file below is what their banners read).
    opted_out = bool(getattr(a, "no_collect", False))
    marker = os.path.join(job, _PS.NOT_COLLECTED_NAME)
    if params_path or not opted_out:
        if os.path.exists(marker):
            os.remove(marker)                                     # a run on cited values: the note no longer applies
    if params_path:
        print(">> component parameters: %s%s" % (params_path, " (collected from the corpus)" if params_path == collected else ""))
        if opted_out and params_path == collected:
            print("   (--no-collect has no effect: the specification values were already collected for this project and are used)")
    elif opted_out:
        print(">> component parameters: repository placeholder -- specification values NOT collected (%s): every specification "
              "check that uses them comes back marked UNVERIFIED in the reports" % _PS.NOT_COLLECTED_WHY)
        json.dump({"opted_out": True, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "statement": _PS.NOT_COLLECTED_STATEMENT},
                  open(marker, "w", encoding="utf-8"), indent=1)
        status["spec_values"] = {"collected": False, "opted_out": True, "statement": _PS.NOT_COLLECTED_STATEMENT}
    else:
        print(">> component parameters: repository placeholder -- run `snl collect` first to read them from the standards")
    params = ["--params", params_path] if params_path else []
    site = ["--site-class", a.site_class]
    route_args = _spectrum_route_args(a, job, status)            # C1-10: one route for the NSP and the NLRHA
    if route_args is None:                                       # a given site whose values could not be fetched: stop
        status["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        if not getattr(a, "rf12_precheck_only", None):            # RF-21
            json.dump(status, open(os.path.join(job, "snl_run.json"), "w"), indent=1)
        return 1
    def _po_cmd():
        cmd = [py, "-m", "pushover", "run", job] + site + params + route_args + (["--two-period"] if a.target == "code" else []) + (["--tail", a.tail] if a.tail else []) + (["--post-cap-ratio", str(a.post_cap_ratio)] if a.post_cap_ratio else []) + (["--time-limit-s", str(a.time_limit_s)] if getattr(a, "time_limit_s", None) is not None else [])
        plast = a.plasticity if a.plasticity else "fibre"
        nseg = a.member_nseg if a.member_nseg is not None else (4 if plast == "fibre" else 1)
        cmd += ["--plasticity", plast, "--member-nseg", str(nseg)]
        if a.risk_category: cmd += ["--risk-category", a.risk_category]     # BPON levels, ASCE 41-23 Table 2-5
        return cmd
    from . import workflow as _WF
    pre = None
    # RF-12 concurrent (user decision 2026-12-14): the NSP runs at the same time as the NLRHA unless --nsp-mode sequential
    concurrent = (getattr(a, "nsp_mode", "concurrent") == "concurrent" and "pushover" in steps and "nlrha" in steps
                  and not os.environ.get("SNL_NLRHA_ONLY_RECORDS") and not getattr(a, "aggregate_only", False))
    split = _WF.worker_split(a.parallel, nsp_workers=getattr(a, "nsp_workers", None), concurrent=concurrent)
    if "pushover" in steps:
        status["nsp_workers"] = split
    if "pushover" in steps and "nlrha" in steps and not os.environ.get("SNL_NLRHA_ONLY_RECORDS"):
        pre = _nsp_precheck(job, _po_cmd() + ["--precheck"], log, env)           # RF-12: order the NSP and the NLRHA
        status["nsp_precheck_rf12"] = pre
        if concurrent:
            status["rf12"] = dict(mode="concurrent", split=split)
            print(">> RF-12 pre-check: higher modes %s -> NSP CONCURRENT with the NLRHA (user decision 2026-12-14; discarded if the NLRHA "
                  "fails). %s" % (pre.get("status"), split["basis"]), flush=True)
        else:
            steps = _WF.rf12_order(steps, pre)
            print(">> RF-12 pre-check: higher modes %s -> step order %s" % (pre.get("status"), " -> ".join(steps)), flush=True)
    if getattr(a, "rf12_precheck_only", None):                     # RF-21: `snl offload run` orders its VMs with this
        out = pre or dict(status="not_applicable", nlrha_first=False,
                          reason="the pre-check needs both the pushover and the NLRHA in the steps")
        with open(a.rf12_precheck_only, "w", encoding="utf-8") as f:
            json.dump(dict(out, order=_WF.rf12_order(steps, pre), nsp_mode="concurrent" if concurrent else "sequential"), f, indent=1, default=str)
        print(">> RF-21: pre-check only, written to %s (no step run)" % a.rf12_precheck_only, flush=True)
        return 0
    po_bg = None
    if concurrent:                                                 # RF-12 concurrent: the NSP starts with the NLRHA
        po_bg = _start(_po_cmd() + ["--direction-workers", str(split["nsp_workers"])], os.path.join(job, "snl_run_pushover.log"), env=env)
        with open(log, "a", encoding="utf-8") as lf:
            lf.write("\n[RF-12 concurrent] pushover started beside the NLRHA; its console is in snl_run_pushover.log (%s)\n" % split["basis"])
    for s in steps:
        if s == "pushover" and concurrent:
            continue                                               # started above; collected right after the NLRHA
        if s == "pushover":
            if pre and pre.get("nlrha_first"):
                sk = _WF.rf12_skip(job, pre, status["steps"].get("nlrha"))
                status.setdefault("rf12", {})["decision"] = sk
                if sk.get("skip"):
                    status["steps"]["pushover"] = dict(returncode=None, seconds=0, skipped=sk["text"], superseded=dict(text=sk["text"], why=sk["why"], rule="RF-12"))
                    print("   pushover -> %s: %s" % (sk["text"].upper(), sk["why"]), flush=True)
                    continue
            cmd = _po_cmd() + ["--direction-workers", str(split["nsp_workers"])]
        elif s == "nlrha":
            cmd = [py, "-m", "nlrha", "run", job, "--parallel", str(split["nlrha_parallel"] if concurrent else a.parallel), "--dt", str(a.dt), "--integrator", a.integrator, "--n", str(a.n_records)] + site + params
            if a.records_set: cmd += ["--records-set"] + list(a.records_set)
            if a.target: cmd += ["--target", a.target]
            cmd += route_args                                                                      # C1-10 (includes --site-hazard)
            if a.pulse_fraction is not None: cmd += ["--pulse-fraction", str(a.pulse_fraction)]
            if a.sf_bounds: cmd += ["--sf-bounds", a.sf_bounds]
            if a.record_budget_s is not None: cmd += ["--record-budget-s", str(a.record_budget_s)]     # NL-R2-15
            if a.trim_records and a.trim_records != "off": cmd += ["--trim-records", a.trim_records, "--trim-ends", a.trim_ends]   # NL-R2-18
            if a.resume or getattr(a, "aggregate_only", False): cmd += ["--resume"]               # NL-R2-26; RF-4 (c)
            from nlrha import streaming as _ST                                                      # RF-4 (b)
            cmd += ["--agg-route", _ST.route_arg(getattr(a, "agg_route", None))]
            # Product rule 1: NLRHA starts ModIMK; fibre via mesh-converge ladder
            plast = a.plasticity if a.plasticity else "imk"
            nseg = a.member_nseg if a.member_nseg is not None else (4 if plast in ("fibre", "fiber") else 1)
            cmd += ["--plasticity", plast, "--member-nseg", str(nseg)]
            if a.risk_category: cmd += ["--risk-category", a.risk_category]
            if getattr(a, "ch16", None): cmd += ["--ch16", os.path.abspath(a.ch16)]                 # B36
            for fc in getattr(a, "fc_class", None) or []: cmd += ["--fc-class", fc]               # B1
            if getattr(a, "accidental_torsion", None): cmd += ["--accidental-torsion", a.accidental_torsion]   # B8
            if getattr(a, "max_records_per_event", None) is not None: cmd += ["--max-records-per-event", str(a.max_records_per_event)]  # B19 (0 = no limit)
            if os.environ.get("SNL_NLRHA_ONLY_RECORDS"): cmd += ["--only-records", os.environ["SNL_NLRHA_ONLY_RECORDS"]]   # offload tier 2: one shard of the suite
            if os.environ.get("SNL_NLRHA_ONLY_PLACEMENTS"): cmd += ["--only-placements=" + os.environ["SNL_NLRHA_ONLY_PLACEMENTS"]]   # RF-29 fleet item; '=' form: "-X" is not an option
            if _env_on("SNL_NLRHA_COMPUTE_ONLY"): cmd += ["--compute-only"]                        # RF-29 fleet item: records only
            if os.environ.get("SNL_NLRHA_PLAN_ONLY"): cmd += ["--plan-only", os.environ["SNL_NLRHA_PLAN_ONLY"]]   # RF-29: the item list
            if getattr(a, "time_limit_s", None) is not None:                                       # timelimit: per record (wins, as before)
                if "--record-budget-s" in cmd: cmd[cmd.index("--record-budget-s") + 1] = str(a.time_limit_s)   # one flag, not two
                else: cmd += ["--record-budget-s", str(a.time_limit_s)]
        else:
            if not env.get("STELTIC_ENGINE_DIR"):
                status["steps"][s] = dict(returncode=None, skipped="STELTIC_ENGINE_DIR / --steltic-engine not set (the DDM regenerates the load combinations with Steltic's design_pipeline)")
                print("!! ddm skipped:", status["steps"][s]["skipped"]); continue
            cmd = [py, "-m", "steltic_ddm", "run", job, "--workers", str(a.parallel)] + (["--no-block"] if a.no_block else []) + params   # B5: material_map
            if a.risk_category: cmd += ["--risk-category", a.risk_category]
            if getattr(a, "time_limit_s", None) is not None: cmd += ["--time-limit", str(a.time_limit_s)]    # timelimit: per sweep
        step_env = env
        if s == "nlrha" and getattr(a, "aggregate_only", False):    # RF-4 (c): aggregation only -- never a silent recompute
            step_env = dict(env, NLRHA_RESUME_ONLY="1")
        status["steps"][s] = _run(cmd, log, env=step_env)
        if s == "nlrha" and getattr(a, "aggregate_only", False):
            status["steps"][s]["aggregate_only"] = True
        if s == "nlrha":
            _agg_route_step(a, job, status["steps"][s], params_path, route_args, log, env)   # RF-4 (b)
        _ne = status["steps"][s].get("not_evaluated")
        print("   %s -> %s (%s s)" % (s, ("NOT EVALUATED: " + _ne) if _ne else "rc %s" % status["steps"][s]["returncode"],
                                     status["steps"][s]["seconds"]), flush=True)
        if s == "nlrha" and po_bg is not None:                     # RF-12 concurrent: collect (or stop) the NSP, then decide
            dec = _WF.rf12_discard(job, pre, status["steps"]["nlrha"])
            po_res = _finish(po_bg, stop=bool(dec.get("discard")))
            po_bg = None
            po_res.update(concurrent=True, workers=split)
            status.setdefault("rf12", {})["decision"] = dec
            if dec.get("discard"):
                po_res["superseded"] = dict(text=dec["text"], why=dec["why"], rule="RF-12", discarded=True,
                                            **({"stopped_early": True} if po_res.get("stopped") else {}))
                print("   pushover -> %s%s: %s" % (dec["text"].upper(), " (stopped while running)" if po_res.get("stopped") else "", dec["why"]), flush=True)
            status["steps"]["pushover"] = po_res
            _ne = po_res.get("not_evaluated")
            print("   pushover -> %s (%s s, concurrent; snl_run_pushover.log)" % (("NOT EVALUATED: " + _ne) if _ne else "rc %s" % po_res["returncode"],
                                                                                po_res["seconds"]), flush=True)
    if po_bg is not None:                                          # the NLRHA was not reached (never expected): collect the NSP
        status["steps"]["pushover"] = dict(_finish(po_bg), concurrent=True, workers=split)
    not_evaluated = {k: v["not_evaluated"] for k, v in status["steps"].items() if v.get("not_evaluated")}
    # RF-5: an NSP that did not complete, where the NLRHA governs and fails, is superseded (not a failure of this loop)
    superseded = None
    if (status["steps"].get("pushover") or {}).get("superseded", {}).get("rule") == "RF-12":
        _sp = status["steps"]["pushover"]["superseded"]                # RF-12: NSP not run, or run concurrently and discarded
        superseded = dict(dict(superseded=True, skipped=not _sp.get("discarded")), **_sp)
    elif "pushover" in status["steps"] and "nlrha" in status["steps"]:
        superseded = _WF.nsp_superseded(job, step=status["steps"]["pushover"])
        status["steps"]["pushover"]["nsp_rule_rf5"] = superseded
        if superseded.get("superseded"):
            status["steps"]["pushover"]["superseded"] = dict(text=superseded["text"], why=superseded["why"])
            print("   pushover -> %s: %s" % (superseded["text"].upper(), superseded["why"]), flush=True)
    if _env_on("SNL_NLRHA_COMPUTE_ONLY") or os.environ.get("SNL_NLRHA_PLAN_ONLY"):
        # RF-29 (offload fleet item / item list): no sheet, hub or criteria -- the aggregation run writes them
        status["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        status["fleet_item"] = {"compute_only": _env_on("SNL_NLRHA_COMPUTE_ONLY"), "plan_only": os.environ.get("SNL_NLRHA_PLAN_ONLY")}
        json.dump(status, open(os.path.join(job, "snl_run.json"), "w"), indent=1)
        bad = [s for s, v in status["steps"].items() if v.get("returncode") not in (0, None)]
        print(">> done (fleet item: no sheet).", ("FAILED steps: " + ", ".join(bad)) if bad else "no step failed.")
        return 1 if bad else 0
    # comparison sheet + summary (whatever ran)
    from . import compare
    try:
        status["four_analyses"] = compare.build(job, not_evaluated=not_evaluated, **({"superseded": superseded} if superseded else {}))
        print(">> four analyses:", status["four_analyses"])
    except Exception as ex:                                            # noqa: BLE001
        status["four_analyses_error"] = repr(ex); print("!! four_analyses failed:", ex)
    _hub(job)
    # the 16.1.4 design criteria draft, refreshed from whatever the run produced (cheap; no physics)
    if not a.no_criteria:
        try:
            from nlrha import design_criteria as DC
            docx, htmlp = DC.write(job, project=a.project, engineer=a.engineer, reviewer=a.reviewer, params_path=(os.path.abspath(a.params) if a.params else None), risk_category=a.risk_category)
            status["design_criteria"] = [docx, htmlp]; print(">> design criteria (16.1.4):", docx)
        except Exception as ex:                                        # noqa: BLE001
            status["design_criteria_error"] = repr(ex); print("!! design criteria failed:", ex)
    status["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    json.dump(status, open(os.path.join(job, "snl_run.json"), "w"), indent=1)
    bad = [s for s, v in status["steps"].items() if v.get("returncode") not in (0, None) and not v.get("not_evaluated") and not v.get("superseded")]
    msg = ("FAILED steps: " + ", ".join(bad) + " (see snl_run.log)") if bad else "no step failed."
    sup_steps = [s for s, v in status["steps"].items() if v.get("superseded")]
    if sup_steps:
        msg += " SUPERSEDED (RF-5/RF-12): " + ", ".join("%s %s" % (s, status["steps"][s]["superseded"]["text"]) for s in sup_steps) + "."
    if not_evaluated:
        msg += " NOT EVALUATED (system not supported): " + ", ".join(not_evaluated) + "."
    print(">> done.", msg, "Outputs in", job)
    return 1 if bad else 0


def _env_on(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _offload_passthrough(a, route_args):
    """RF-4 (b): the `snl run` options that define the NLRHA records (their resume keys) and its acceptance, for the
    tier-1 offload aggregation (`snl offload run ... -- <these>`; file options are uploaded and rewritten there)."""
    pt = ["--site-class", a.site_class, "--dt", str(a.dt), "--integrator", a.integrator, "--n-records", str(a.n_records)]
    if a.params: pt += ["--params", os.path.abspath(a.params)]
    if getattr(a, "no_collect", False): pt += ["--no-collect"]
    if a.records_set: pt += ["--records-set"] + list(a.records_set)
    if a.target: pt += ["--target", a.target]
    pt += list(route_args or [])
    if a.pulse_fraction is not None: pt += ["--pulse-fraction", str(a.pulse_fraction)]
    if a.sf_bounds: pt += ["--sf-bounds", a.sf_bounds]
    if a.record_budget_s is not None: pt += ["--record-budget-s", str(a.record_budget_s)]
    if a.trim_records and a.trim_records != "off": pt += ["--trim-records", a.trim_records, "--trim-ends", a.trim_ends]
    if a.plasticity: pt += ["--plasticity", a.plasticity]
    if a.member_nseg is not None: pt += ["--member-nseg", str(a.member_nseg)]
    if a.risk_category: pt += ["--risk-category", a.risk_category]
    if getattr(a, "ch16", None): pt += ["--ch16", os.path.abspath(a.ch16)]
    for fc in getattr(a, "fc_class", None) or []: pt += ["--fc-class", fc]
    if getattr(a, "accidental_torsion", None): pt += ["--accidental-torsion", a.accidental_torsion]
    if getattr(a, "max_records_per_event", None) is not None: pt += ["--max-records-per-event", str(a.max_records_per_event)]
    if getattr(a, "time_limit_s", None) is not None: pt += ["--time-limit-s", str(a.time_limit_s)]
    if getattr(a, "acceptance_decimals", None) is not None: pt += ["--acceptance-decimals", str(a.acceptance_decimals)]
    if getattr(a, "allow_cfg_fallback", False): pt += ["--allow-cfg-fallback"]
    return pt


def _agg_route_step(a, job, step, params_path, route_args, log, env):
    """RF-4 (b): the NLRHA stopped with streaming.AGG_ROUTE_RC (every record saved; local memory short, or --agg-route
    offload): run the aggregation on a tier-1 offload VM with NLRHA_RESUME_ONLY=1 (`snl offload run --resume-only`,
    RF-10) and record it in the step. No-op for any other return code."""
    from nlrha import streaming as ST
    route = ST.read_route(os.path.join(job, "nlrha"))
    if route:
        step["agg_route"] = route
    if step.get("returncode") != ST.AGG_ROUTE_RC:
        return step
    print("   nlrha -> aggregation handed over: %s" % ((route or {}).get("reason") or "agg route offload"), flush=True)
    cmd = [sys.executable, "-m", "snl", "offload", "run", job, "--only", "nlrha", "--tier", "1", "--resume-only", "--"] + _offload_passthrough(a, route_args)
    res = _run(cmd, log, env=env)
    vm = ((_load_json_quiet(os.path.join(job, "snl_run.json")) or {}).get("steps") or {}).get("nlrha")
    step["aggregation"] = dict(where="offload (tier 1, NLRHA_RESUME_ONLY=1)", offload=res, vm_step=vm, local_returncode=step["returncode"])
    step["returncode"] = res.get("returncode")
    if res.get("returncode") != 0:
        step["workflow_failure"] = ("the offload aggregation returned rc %s (see snl_run.log and colab_offload/); every record is saved in "
                                    "nlrha/records. Recommended fix: `python -m snl offload recover %s`, then re-run `snl run --only nlrha "
                                    "--aggregate-only --agg-route offload` (or --agg-route local on a computer with the free memory shown in "
                                    "nlrha/agg_route.json)" % (res.get("returncode"), job))
        print("!! " + step["workflow_failure"], flush=True)
    return step


def _nsp_precheck(job, cmd, log, env):
    """RF-12: run `pushover run --precheck` and return pushover/nsp_precheck.json (status not_evaluated, default step
    order, on any failure -- disclosed, never a reason to stop)."""
    p = os.path.join(job, "pushover", "nsp_precheck.json")
    if os.path.exists(p):
        os.remove(p)                                               # never read a stale pre-check
    res = _run(cmd, log, env=env)
    pre = _load_json_quiet(p)
    if not pre:
        return dict(status="not_evaluated", nlrha_first=False, returncode=res.get("returncode"),
                    reason="pre-check wrote no nsp_precheck.json (rc %s; see snl_run.log): default step order" % res.get("returncode"))
    pre["returncode"] = res.get("returncode"); pre["seconds"] = res.get("seconds")
    return pre


def _load_json_quiet(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _hub(job):
    try:
        from pushover import viewer_core as VC
        VC.write_hub(job)
    except Exception:
        pass


def cmd_report(a):
    from . import compare
    from pushover import acceptance_rounding as _AR                 # B29
    _AR.set_decimals(getattr(a, "acceptance_decimals", None))
    job = os.path.abspath(a.job)
    print(">> four analyses:", compare.build(job)); _hub(job)


def cmd_revise(a):
    from . import revise
    revise.run(a.job)


def cmd_collect(a):
    from . import collect
    r = collect.run(a.job, out_name=a.out, emit=collect.Emitter())
    return 0 if r["ok"] else 2


def cmd_confirm(a):
    from pushover import user_designed as UD
    job = os.path.abspath(a.job)
    if not UD.is_user_designed(job):
        print("not a user-designed (build-only) package: no provenance.json in %s -- nothing to confirm" % job)
        return 2
    r = UD.checks(job) if a.check else UD.confirm(job, by=a.by, note=a.note)
    if a.json:
        print(json.dumps(r, indent=1))
    else:
        for c in r["checks"]:
            print("  [%s] %-20s %s" % (c["status"].upper(), c["label"], c["detail"]))
        if r.get("accepted_defaults"):
            print("  accepted defaults: " + "; ".join("%s = %s" % (x["item"], x["value"]) for x in r["accepted_defaults"]))
        if a.check:
            print(">> checks %s" % ("pass: ready to confirm" if r["ok"] else "FAIL: cannot be confirmed"))
        else:
            print(">> %s" % ("confirmed: nl_basis.json written; `snl run` may start" if r.get("confirmed") else "NOT confirmed: a hard check fails"))
    return 0 if r["ok"] else 1


def _cfg_gate(job, a, status=None) -> bool:
    """ex8-nl-r1: the package's cfg.py is the design input; when it cannot be executed every analysis would read its
    basis from fallbacks (calc_package.json, report.html, tool defaults such as a 50 psf live load). Stop by default and
    name the missing import / file; --allow-cfg-fallback proceeds on the fallback basis and is disclosed (cfg_fallback.json
    in the job, read by four_analyses.html / snl_summary.json; snl_run.json `cfg_fallback`). True = go on."""
    from pushover import cfg_values as CV
    marker = os.path.join(job, CV.FALLBACK_MARKER)
    prob = CV.cfg_problem(job)
    if prob is None:
        if os.path.exists(marker):
            os.remove(marker)                                     # cfg.py executes now: the old disclosure no longer applies
        return True
    txt = CV.problem_text(prob)
    if not getattr(a, "allow_cfg_fallback", False):
        print("!! NOT RUN -- %s.\n   Every analysis would read its design basis from fallbacks (calc_package.json, report.html, "
              "tool defaults) instead of the design input. Make cfg.py executable (the HR engine on STELTIC_ENGINE_DIR / "
              "--steltic-engine, and every module it imports), or rerun with %s to proceed on the fallback basis "
              "(disclosed in every output)." % (txt, CV.FALLBACK_FLAG), flush=True)
        if status is not None:
            status["cfg_gate"] = dict(stopped=True, problem=prob, problem_text=txt)
        return False
    rec = dict(problem=prob, problem_text=txt, statement=CV.FALLBACK_STATEMENT, at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    print("!! %s -- proceeding on the FALLBACK design basis (%s, disclosed)" % (txt, CV.FALLBACK_FLAG), flush=True)
    if status is not None:
        json.dump(rec, open(marker, "w", encoding="utf-8"), indent=1)
        status["cfg_fallback"] = rec
    return True


def cmd_inspect(a):
    job = _unpack(a.package, a.out)
    if getattr(a, "steltic_engine", None):
        os.environ["STELTIC_ENGINE_DIR"] = os.path.abspath(a.steltic_engine)
    if not _cfg_gate(job, a):
        return 4
    subprocess.run([sys.executable, "-m", "pushover", "inspect", job])
    return 0


def _spectrum_route_args(a, job, status, fetch=None):
    """C1-10: the spectrum-route arguments passed to the pushover and the NLRHA. A site (--lat/--lon) is fetched ONCE
    here (USGS ASCE 7-22 service) and written to <job>/spectrum_multi_period.json, so both analyses use the same
    ordinates; a failed fetch stops the run (status['spectrum_route']) unless --allow-two-period-fallback, which is then
    passed on so each report discloses it. None = stop."""
    args = []
    if getattr(a, "site_hazard", None):
        args += ["--site-hazard", os.path.abspath(a.site_hazard)]
    if getattr(a, "spectrum_file", None):
        return args + ["--spectrum-file", os.path.abspath(a.spectrum_file)]
    lat, lon = getattr(a, "lat", None), getattr(a, "lon", None)
    if lat is None and lon is None:
        return args
    from nlrha import spectrum_route as SR
    rc = {"I": "II", "II": "II"}.get(getattr(a, "risk_category", None) or "II", getattr(a, "risk_category", None) or "II")
    try:
        r = SR.resolve(None, None, None, lat=lat, lon=lon, site_class=str(a.site_class).upper(), risk_category=rc, fetch=fetch)
    except SR.SpectrumRouteError as ex:
        if getattr(a, "allow_two_period_fallback", False):
            print("!! spectrum route: %s -- proceeding on the two-period spectrum (--allow-two-period-fallback, disclosed)" % ex)
            status["spectrum_route"] = dict(route="two_period", forced_fallback=True, reason=str(ex))
            return args + ["--lat", str(lat), "--lon", str(lon), "--allow-two-period-fallback"]
        status["spectrum_route"] = dict(error=str(ex))
        print("!! NOT RUN -- spectrum route: %s" % ex)
        return None
    path = os.path.join(job, "spectrum_multi_period.json")
    json.dump(dict(periods=r["periods"], sa_mcer=r["sa_mcer"], TL_s=r["TL_s"], site_class=r.get("site_class"), vs30_m_s=r.get("vs30_m_s"),
                   source="USGS ASCE 7-22 design-maps service, site %s, %s, risk category %s, fetched %s (%s)"
                          % (lat, lon, rc, r["detail"].get("fetched"), r["detail"].get("url"))),
              open(path, "w", encoding="utf-8"), indent=1)
    status["spectrum_route"] = dict(route="multi_period", source="usgs", file=path)
    print(">> spectrum route: multi-period MCE_R fetched for %s, %s (site class %s) -> %s" % (lat, lon, a.site_class, path))
    return args + ["--spectrum-file", path]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["offload"]:                                    # optional cloud offload (snl/offload; only when called)
        from .offload.cli import main as offload_main
        return offload_main(argv[1:])
    ap = argparse.ArgumentParser(prog="snl", description="Steltic_nonlinear: Pushover + NLRHA + DDM on one Steltic package, then the four-analyses sheet.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("package"); r.add_argument("--out", help="folder to unpack a .zip into (default: next to the zip)")
    r.add_argument("--steltic-engine", help="path to steltic/steel_engine (or set STELTIC_ENGINE_DIR); required by the DDM step")
    r.add_argument("--params", help="job copy of hinge_params.json filled from AISC 342 / ASCE 41 (default: the repository placeholder -> UNVERIFIED banner)")
    r.add_argument("--no-collect", action="store_true",
                   help="run without collected specification values on purpose (no standards corpus, or you prefer not to add one): "
                        "the repository placeholders are used and every report says the specification checks are UNVERIFIED "
                        "because the values were not collected. No effect when `snl collect` has already written them.")
    r.add_argument("--only", nargs="*", choices=STEPS); r.add_argument("--skip", nargs="*", choices=STEPS)
    r.add_argument("--parallel", type=int, default=2); r.add_argument("--dt", type=float, default=0.01); r.add_argument("--integrator", default="hht", choices=["hht", "newmark"])
    r.add_argument("--n-records", type=int, default=11); r.add_argument("--site-class", default="D"); r.add_argument("--risk-category", choices=["I", "II", "III", "IV"])
    from pushover import acceptance_rounding as _AR
    _AR.add_argument(r)                                                                     # B29
    r.add_argument("--tail", choices=["auto", "fine_step", "arclength", "none"]); r.add_argument("--time-limit-s", type=float, help="wall-clock limit (s) of one analysis: one push direction, one NLRHA record, one DDM sweep (default 7200; 0 = none). The state reached at the limit is the result"); r.add_argument("--post-cap-ratio", type=float, help="tail-protocol rung 3 (disclosed modelling change)")
    r.add_argument("--nsp-mode", default="concurrent", choices=["concurrent", "sequential"],
                   help="RF-12 (user decision 2026-12-14): concurrent (default) starts the NSP with the NLRHA and discards it if the NLRHA "
                        "is NOT ACCEPTABLE; sequential = the earlier order (NLRHA first when higher modes are significant, NSP not run on a fail)")
    r.add_argument("--nsp-workers", type=int, default=None,
                   help="push directions run in parallel, one worker each (default 4 = all four; on a shared machine the NLRHA pool is "
                        "reduced only when --parallel + this exceeds the CPU count)")
    r.add_argument("--rf12-precheck-only", metavar="JSON", default=None,
                   help="RF-21: run only the RF-12 NSP higher-mode pre-check, write its result to JSON and stop (used by `snl offload run` tier 2; snl_run.json is not touched)")
    r.add_argument("--no-block", action="store_true", help="DDM: do not write the ddm_analysis block into calc_package.json")
    r.add_argument("--plasticity", default=None, choices=["fibre", "fiber", "imk"], help="override plasticity (defaults: NSP fibre, NLRHA imk)")
    r.add_argument("--member-nseg", type=int, default=None, help="member subdivisions (default 4 fibre / 1 imk)")
    r.add_argument("--ch16", help="NLRHA (B36): job copy of nlrha/ch16_params.json (the Chapter 16 rules; recorded in the package)")
    r.add_argument("--fc-class", action="append", default=None, metavar="KEY=CLASS", help="NLRHA (B1): force-controlled action class, e.g. columns=critical (USER DECISION)")
    r.add_argument("--accidental-torsion", default=None, choices=["auto", "on", "off"], help="NLRHA (B8, 16.3.4): mass placements (default auto)")
    r.add_argument("--max-records-per-event", type=int, default=None, help="NLRHA (B19): at most N pairs from one earthquake (default 4 from ch16_params; 0 = no limit)")
    r.add_argument("--records-set", nargs="*", default=None, help="NLRHA record set folder(s): indexed sets and/or user folders of PEER .AT2 / CSV pairs (default: the shipped P-695 far-field set)")
    r.add_argument("--target", default="auto", choices=["auto", "code", "mcer", "cs"],
                   help="C1-10 spectrum route: auto (default) = multi-period MCE_R whenever multi-period values are available (--spectrum-file, "
                        "--lat/--lon, or <job>/nlrha/site_hazard.json), else two-period under ASCE 7-22 11.4.5 Exception 2; code = two-period by "
                        "choice (NSP too, disclosed); mcer = multi-period required; cs = conditional spectrum (NLRHA; needs `nlrha hazard`)")
    r.add_argument("--spectrum-file", help="C1-10: job file with the multi-period MCE_R ordinates {periods, sa_mcer, TL_s, site_class, vs30_m_s, source}")
    r.add_argument("--lat", type=float, help="C1-10: site latitude -- the multi-period values are fetched once (USGS) and used by the NSP and the NLRHA")
    r.add_argument("--lon", type=float, help="C1-10: site longitude")
    r.add_argument("--allow-two-period-fallback", action="store_true",
                   help="C1-10: where a site is given but its USGS values cannot be fetched, proceed on the two-period spectrum (disclosed) instead of stopping")
    r.add_argument("--site-hazard", help="site_hazard.json from `nlrha hazard` (default <job>/nlrha/site_hazard.json)")
    r.add_argument("--pulse-fraction", type=float, default=None, help="share of the suite reserved for pulse-type records")
    r.add_argument("--sf-bounds", help="NLRHA: keep records whose shape-fit scale factor lies in lo-hi, e.g. 0.25-4")
    r.add_argument("--record-budget-s", default=None, help="NLRHA wall-time budget per record: 'auto' (default: scaled to the record and the model, "
                                                            "at least 4 h) or seconds (0 = none); a record that runs out is 'incomplete (time-out)'")
    r.add_argument("--trim-records", nargs="?", const="standard", default="off", choices=["off", "standard", "aggressive"],
                   help="NLRHA optional record trimming (default off; --trim-records alone = standard 0.1-99.5%% Arias, aggressive = 0.5-99%%); "
                        "2%% spectral check per record, disclosed in the NLRHA report and the 16.1.4 document")
    r.add_argument("--trim-ends", default="both", choices=["both", "head", "tail"], help="which quiet end(s) --trim-records trims")
    r.add_argument("--resume", action="store_true", help="NLRHA: keep the records already finished by an interrupted run (<job>/nlrha/records/r<i>.pkl) and run only the rest")
    r.add_argument("--aggregate-only", action="store_true", help="RF-4 (c): NLRHA aggregation only -- the suite is assembled from the saved records "
                   "(implies --resume; NLRHA_RESUME_ONLY=1): a missing or stale record stops the step, nothing is recomputed")
    r.add_argument("--agg-route", choices=["auto", "local", "offload"], default=None,
                   help="RF-4 (b) where the NLRHA aggregation runs once every record is saved (default auto, or SNL_AGG_ROUTE): auto = here when "
                        "free memory >= SNL_AGG_FLOOR_GB (2.8 GB) + the estimate, else on a tier-1 offload VM (snl offload run --resume-only); "
                        "local = here without a check; offload = always on the offload VM")
    r.add_argument("--no-criteria", action="store_true", help="do not write the 16.1.4 design criteria draft at the end of the run")
    r.add_argument("--allow-cfg-fallback", action="store_true",
                   help="proceed when the package's cfg.py cannot be executed: the design basis then comes from calc_package.json, "
                        "report.html and tool defaults (disclosed in snl_run.json, four_analyses.html and snl_summary.json). "
                        "Default: stop and name the missing import")
    r.add_argument("--project", help="project name for the design criteria document"); r.add_argument("--engineer"); r.add_argument("--reviewer")
    fb = sub.add_parser("feedback", help="the three re-design loops back to HR Steel: plan (and optionally run) one, or promote a verified candidate")
    fb.add_argument("job"); fb.add_argument("--loop", choices=["drift", "resize", "mechanism"], help="which loop to plan / run")
    fb.add_argument("--run", action="store_true", help="send the brief to HR Steel and verify (needs --steltic-url)")
    fb.add_argument("--steltic-url", default=os.environ.get("STELTIC_URL", ""), help="HR Steel server (default $STELTIC_URL)")
    fb.add_argument("--building", help="HR Steel job name of the design of record (default: the job folder name)")
    fb.add_argument("--verify", default="full", choices=["full", "quick", "none"]); fb.add_argument("--parallel", type=int, default=2)
    fb.add_argument("--option", action="append", default=[], help="threshold override key=value (see snl/feedback.py DEFAULTS)")
    fb.add_argument("--promote", help="loop id whose verified candidate becomes the design of record")
    fb.add_argument("--steltic-engine", help="path to steltic/steel_engine for the DDM re-check (or STELTIC_ENGINE_DIR)")
    mc = sub.add_parser("mesh-converge", help="fibre mesh-convergence ladder (NSP/NLRHA/DDM) with JSON scorecard")
    mc.add_argument("package"); mc.add_argument("--analyses", nargs="+", default=["nsp", "nlrha", "ddm"], choices=["nsp", "nlrha", "ddm", "pushover"])
    mc.add_argument("--out"); mc.add_argument("--steltic-engine"); mc.add_argument("--params")
    mc.add_argument("--tol", type=float, default=0.10, help="relative stop band on primary metrics (default 0.10 = 10%%)")
    mc.add_argument("--max-rungs", type=int, default=4); mc.add_argument("--site-class", default="D")
    mc.add_argument("--risk-category", choices=["I", "II", "III", "IV"]); mc.add_argument("--n-records", type=int, default=11)
    mc.add_argument("--parallel", type=int, default=1); mc.add_argument("--dt", type=float, default=0.01)
    mc.add_argument("--dry-run", action="store_true", help="print rung plan + stop-rule only; no OpenSees")
    mc.add_argument("--early-abort-nc", type=int, default=2, help="NLRHA: abandon suite after N NC records (product default 2)")
    mc.add_argument("--rigid-end-offset", type=float, default=None, help="HR DDM rigid end offset fraction")
    mc.add_argument("--no-rigid-end-offset", action="store_true")
    mc.add_argument("--ch16", help="B36: job copy of nlrha/ch16_params.json for every NLRHA run of the ladder")
    mc.add_argument("--fc-class", action="append", default=None, metavar="KEY=CLASS", help="B1: force-controlled action class (nlrha run --fc-class)")
    p = sub.add_parser("report"); p.add_argument("job"); _AR.add_argument(p)
    rs = sub.add_parser("revise", help="re-issue the reports with the standards corpus behind them: needs review.md "
                                       "from the Review tab, re-asks ASCE 7 / ASCE 41 / AISC 342 through RAG_API_URL, "
                                       "records every passage and replaces the placeholder wording with the citation")
    rs.add_argument("job")
    co = sub.add_parser("collect", help="read the component modelling parameters (backbones, acceptance, expected material) out of "
                                        "the standards corpus (RAG_API_URL) for this building and write hinge_params_collected.json; "
                                        "the analyses then run on cited values. Do this BEFORE `run`.")
    co.add_argument("job"); co.add_argument("--out", default="hinge_params_collected.json", help="file name written into the job folder")
    i = sub.add_parser("inspect"); i.add_argument("package"); i.add_argument("--out")
    i.add_argument("--steltic-engine", help="path to steltic/steel_engine (or set STELTIC_ENGINE_DIR): cfg.py is executed with it")
    i.add_argument("--allow-cfg-fallback", action="store_true",
                   help="read the basis even when cfg.py cannot be executed (fallback sources; default: stop and name the missing import)")
    cf = sub.add_parser("confirm", help="user-designed building (HR build-only): run the confirmation checks and, unless --check, "
                                        "write nl_basis.json so `run` may start (warnings on your own T1 / V / W do not block)")
    cf.add_argument("job"); cf.add_argument("--check", action="store_true", help="only run the checks; do not confirm")
    cf.add_argument("--json", action="store_true"); cf.add_argument("--by", help="who confirms (recorded and printed in the reports)")
    cf.add_argument("--note", help="a note recorded with the confirmation and printed in every report")
    rv = sub.add_parser("review", help="the model reads what the run measured, looks the governing clauses up in the standards (RAG_API_URL) and writes review.md / review.html")
    rv.add_argument("job"); rv.add_argument("--focus", default="", help="what the engineer wants the review to concentrate on")
    rv.add_argument("--no-standards", action="store_true", help="do not query the standards server; clauses come from the model's memory, marked UNVERIFIED")
    rv.add_argument("--max-searches", type=int, default=0, help="cap the standards searches the model may make; 0 (the default) is no cap -- it searches as often as the review needs")
    sub.add_parser("offload", add_help=False, help="optional: run `snl run` on Google Colab CPU VMs -- only when called; the job bundle uploads as it is "
                                                  "(see `snl offload -h` and docs/README_offload.md)")
    a = ap.parse_args(argv)
    if a.cmd == "mesh-converge":
        from mesh_convergence.driver import main as mc_main
        return mc_main(a)
    if a.cmd == "review":
        from .review import cmd_review
        return cmd_review(a)
    return {"run": cmd_run, "report": cmd_report, "revise": cmd_revise, "collect": cmd_collect,
            "inspect": cmd_inspect, "feedback": cmd_feedback, "confirm": cmd_confirm}[a.cmd](a)


def cmd_feedback(a):
    from . import feedback as F, loop as L
    job = os.path.abspath(a.job)
    if a.promote:
        st = L.promote(job, a.promote, a.steltic_url, base_building=a.building, on_log=lambda s_: print(">>", s_))
        print(">> design of record:", st["status"], st.get("archived")); return 0
    opts = {}
    for kv in a.option:
        k, v = kv.split("=", 1); opts[k] = float(v)
    jd = F.read_job(job)
    print(json.dumps(F.status(jd), indent=1))
    kinds = [a.loop] if a.loop else list(F.LOOPS)
    for k in kinds:
        p = F.plan(jd, k, opts)
        print("\n== %s: %s" % (k, "ELIGIBLE" if p["eligible"] else "not eligible -- " + "; ".join(p["reasons"])))
        if k == "drift": print(json.dumps(p["numbers"], indent=None))
        if k == "resize": print("\n".join("  %-24s %-9s %-9s %s" % (r["id"], r["verdict"], r["proposed"] or "", r["reason"][:80]) for r in p["rows"]))
        if k == "mechanism": print("  storeys:", [(s_["level"], s_["col_yielded"]) for s_ in p["storeys"]], " panel zone:", bool(p["panel_zone"]))
        print("\n" + (p.get("brief") or ""))                         # NL-R2-08
    if a.run:
        if not a.loop:
            sys.exit("--run needs --loop")
        lp = L.Loop(job, a.loop, options=opts, verify=a.verify, hr_url=a.steltic_url, base_building=a.building, engine_dir=a.steltic_engine,
                    parallel=a.parallel, on_event=lambda ev: print("  [%s] %s" % (ev.get("type"), ev.get("text") or ev.get("status") or (ev.get("step") or {}).get("name", ""))))
        lp.start(); lp.join()
        st = lp.state
        print(">> loop %s: %s (%s)" % (lp.id, st["status"], (st.get("comparison") or {}).get("verdict_text") or st.get("error")))
        return 0 if st.get("passed") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
