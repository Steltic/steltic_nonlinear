"""Workflow rules of `snl run` that decide how a step is reported or ordered (RF-5, RF-9, RF-12).

RF-5 -- NSP superseded by an NLRHA failure. Where the NLRHA governs the nonlinear verdict because the NSP is not
permitted on its own (ASCE 41-23 7.3.2.1: mu_strength >= mu_max, or higher-mode effects significant -- a storey-shear
ratio above 1.30), and the NLRHA verdict is NOT ACCEPTABLE, an NSP that did not complete in this loop is reported as
"not completed, superseded by the NLRHA failure". It is not re-run for this design: the design is already rejected
by the governing method, and the NSP runs again on the next design. The rule never works the other way: an NSP
failure (or an NSP that did not complete) never skips or replaces the NLRHA, which always runs when it is asked for.

RF-12 -- NLRHA first. Before any analysis, `snl run` runs the higher-mode part of the NSP applicability test
(`pushover run --precheck`, pushover/nsp_precheck.py). Where higher modes are significant (ratio above 1.30 in
either direction) the NSP is not permitted alone, so the NLRHA runs first; when its verdict is NOT ACCEPTABLE the NSP
is not run for this design ("not run, superseded by the NLRHA failure"). When the NLRHA passes, or the pre-check
says not significant or cannot be evaluated, the NSP runs as before (RF-5 still applies to it).

RF-12 concurrent (user decision 2026-12-14, the default since then; `snl run --nsp-mode sequential` keeps the order
above). The NSP starts at the same time as the NLRHA, its four push directions in parallel (one worker each), so it
finishes inside the NLRHA window instead of after it. The pre-check still runs first and is disclosed. When the NLRHA
verdict is NOT ACCEPTABLE the NSP result is discarded -- "run concurrently, discarded: NLRHA failed (RF-12)" -- and is
never used as a pass (a push still running then is stopped). When the NLRHA passes, or did not finish cleanly, the NSP
keeps its own verdict (RF-5 still applies to it). On a shared machine the NSP takes `nsp_workers` cores (default 4)
and the NLRHA pool keeps --parallel only when both fit in the CPU count; otherwise it gets the CPU count minus the NSP
workers (an 8-vCPU VM: 4 + 4).

"Did not complete" = the pushover step returned an error, wrote no pushover_package.json, left a direction pending,
or stopped before the target displacement at the time limit / as stuck (stopped_before_target, time_limit). A
completed NSP keeps its own verdict (a completed NSP that fails is a failure, not superseded).
"""
from __future__ import annotations

import json
import os

SUPERSEDED_TEXT = "not completed, superseded by the NLRHA failure"
SKIPPED_TEXT = "not run, superseded by the NLRHA failure"         # RF-12
DISCARDED_TEXT = "run concurrently, discarded: NLRHA failed (RF-12)"   # RF-12 concurrent (2026-12-14)
NSP_DIRECTIONS = 4                                                   # X, X-, Y, Y- (ASCE 41-23 7.4.3.2.1 both senses)
DEFAULT_NSP_WORKERS = 4
HM_LIMIT = 1.30
NOT_ALONE = ("permitted_with_LDP", "not_permitted")


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def nsp_governance(po):
    """(nlrha_governs: bool | None, why) from a pushover package (None when it cannot be read)."""
    if not po:
        return None, "no pushover_package.json: NSP applicability unknown"
    sts, ratios = [], []
    for d, dd in (po.get("directions") or {}).items():
        for lvl, n in (dd.get("nsp") or {}).items():
            st = n.get("nsp_status") or ("not_permitted" if n.get("nsp_permitted") is False else None)
            if st:
                sts.append((d, lvl, st))
            hm = n.get("higher_modes") or {}
            if isinstance(hm.get("max_ratio"), (int, float)):
                ratios.append((d, float(hm["max_ratio"])))
    not_alone = [x for x in sts if x[2] in NOT_ALONE]
    high = [x for x in ratios if x[1] > HM_LIMIT]
    if not_alone or high:
        parts = []
        if any(x[2] == "not_permitted" for x in not_alone):
            parts.append("mu_strength >= mu_max (ASCE 41-23 7.3.2.1 item 1)")
        if high or any(x[2] == "permitted_with_LDP" for x in not_alone):
            parts.append("higher-mode storey-shear ratio %s > %.2f (ASCE 41-23 7.3.2.1 item 2)"
                         % (", ".join("%s %.2f" % (d, r) for d, r in sorted(set(high))) or "above the limit", HM_LIMIT))
        return True, "NSP not permitted alone: " + "; ".join(parts) + " -- the NLRHA governs"
    if sts:
        return False, "NSP permitted (ASCE 41-23 7.3.2.1)"
    return None, "NSP applicability not recorded in pushover_package.json"


def nsp_completed(po, step=None):
    """(completed: bool, why). step: the snl_run.json entry of the pushover step (returncode / not_evaluated)."""
    if step and step.get("not_evaluated"):
        return True, "system not supported by the pushover (NOT EVALUATED, a valid outcome)"
    if step and step.get("returncode") not in (0, None):
        return False, "pushover step returned rc %s" % step.get("returncode")
    if not po:
        return False, "no pushover_package.json"
    pend = po.get("directions_pending") or []
    if pend:
        return False, "direction(s) %s not finished" % ", ".join(pend)
    for d, dd in (po.get("directions") or {}).items():
        for lvl, a in (dd.get("acceptance") or {}).items():
            a = a or {}
            sf = a.get("shortfall") or {}
            if a.get("reason") == "stopped_before_target" or sf.get("stopped_by") in ("time_limit", "stalled") or sf.get("kind") == "time_limit":
                return False, "%s %s: stopped before the target displacement (%s)" % (d, lvl, sf.get("stopped_by") or a.get("reason"))
    return True, "completed"


def nlrha_failed(nl):
    v = (nl or {}).get("verdict") or {}
    st = v.get("status") or (("ACCEPTABLE" if v.get("overall") else "NOT ACCEPTABLE") if v else None)
    return st == "NOT ACCEPTABLE", st


def nsp_superseded(job, po=None, nl=None, step=None):
    """RF-5: dict(superseded=True, text, why) when the rule applies, else dict(superseded=False, why)."""
    if po is None:
        po = _load(os.path.join(job, "pushover", "pushover_package.json"))
    if nl is None:
        from . import compare as _C
        nl, _ = _C.nlrha_of_record(job)
    if step is None:
        step = ((_load(os.path.join(job, "snl_run.json")) or {}).get("steps") or {}).get("pushover")
    done, why_done = nsp_completed(po, step)
    if done:
        return dict(superseded=False, why="NSP " + why_done)
    gov, why_gov = nsp_governance(po)
    failed, st = nlrha_failed(nl)
    if not failed:
        return dict(superseded=False, why="NSP not completed (%s); NLRHA verdict %s -- the NSP result is still required" % (why_done, st or "not available"))
    if not gov:
        return dict(superseded=False, why="NSP not completed (%s); %s -- the NSP is not superseded" % (why_done, why_gov))
    return dict(superseded=True, text=SUPERSEDED_TEXT, rule="RF-5",
                why="NSP %s; %s; NLRHA verdict NOT ACCEPTABLE. The NSP is not re-run for this design and runs again on the next design."
                    % (why_done, why_gov))


def rf12_order(steps, pre):
    """RF-12: the step order -- the NLRHA before the pushover when the pre-check says higher modes are significant."""
    if not (pre and pre.get("nlrha_first")) or "pushover" not in steps or "nlrha" not in steps:
        return list(steps)
    rest = [s for s in steps if s not in ("pushover", "nlrha")]
    return ["nlrha", "pushover"] + rest


def rf12_skip(job, pre, nl_step, nl=None):
    """RF-12: dict(skip=True, text, why) when the NSP is not run for this design (NLRHA first and NOT ACCEPTABLE in
    this run), else dict(skip=False, why). nl: the NLRHA package (default: the job's nlrha_of_record)."""
    if not (pre and pre.get("nlrha_first")):
        return dict(skip=False, why="pre-check: higher modes %s" % ((pre or {}).get("status") or "not checked"))
    if not nl_step or nl_step.get("returncode") != 0:
        return dict(skip=False, why="NLRHA step did not finish cleanly (rc %s): the NSP runs" % (nl_step or {}).get("returncode"))
    if nl is None:
        from . import compare as _C
        nl, _ = _C.nlrha_of_record(job)
    failed, st = nlrha_failed(nl)
    if not failed:
        return dict(skip=False, why="NLRHA verdict %s: the NSP runs (with the LDP check it needs)" % (st or "not available"))
    r = pre.get("max_ratio")
    return dict(skip=True, text=SKIPPED_TEXT, rule="RF-12",
                why="higher modes significant (max storey-shear ratio %s > %.2f, ASCE 41-23 7.3.2.1): the NSP is not permitted alone "
                    "and the governing NLRHA is NOT ACCEPTABLE. The NSP is not run for this design and runs on the next design."
                    % (("%.2f" % r) if isinstance(r, (int, float)) else "?", HM_LIMIT))


def worker_split(parallel, cpu_count=None, nsp_workers=None, n_dirs=NSP_DIRECTIONS, concurrent=True) -> dict:
    """RF-12 concurrent: cores for the NSP push directions and for the NLRHA record pool. Concurrent on one machine: the
    NSP takes min(n_dirs, nsp_workers or 4); the NLRHA keeps `parallel` when parallel + NSP <= CPU count, else gets the CPU
    count minus the NSP workers (never below 1). NSP alone: min(n_dirs, nsp_workers or 4, parallel) directions at once."""
    parallel = max(1, int(parallel or 1))
    cpu = int(cpu_count or os.cpu_count() or parallel)
    want = max(1, min(int(n_dirs), int(nsp_workers or DEFAULT_NSP_WORKERS)))
    if not concurrent:
        nw = max(1, min(want, parallel))
        return dict(concurrent=False, nsp_workers=nw, nlrha_parallel=parallel, cpu_count=cpu,
                    basis="NSP alone: %d push direction(s) at once (min of %d directions, --nsp-workers %d, --parallel %d)" % (nw, n_dirs, want, parallel))
    if parallel + want <= cpu:
        nl = parallel
        why = "--parallel %d + %d NSP workers <= %d CPUs: the NLRHA pool keeps --parallel" % (parallel, want, cpu)
    else:
        nl = max(1, min(parallel, cpu - want))
        why = ("--parallel %d + %d NSP workers > %d CPUs: the NLRHA pool gets %d while the NSP runs beside it (NSP workers do not "
               "starve it)" % (parallel, want, cpu, nl))
    return dict(concurrent=True, nsp_workers=want, nlrha_parallel=nl, cpu_count=cpu,
                basis="NSP concurrent with the NLRHA: %d push direction(s) in parallel, NLRHA pool %d; %s" % (want, nl, why))


def rf12_discard(job, pre, nl_step, nl=None):
    """RF-12 concurrent: dict(discard=True, text, why, rule) when the concurrently run NSP is discarded (the NLRHA verdict
    is NOT ACCEPTABLE), else dict(discard=False, why). Applies whatever the pre-check found (user decision 2026-12-14)."""
    hm = (pre or {}).get("status") or "not checked"
    if not nl_step or nl_step.get("returncode") != 0:
        return dict(discard=False, why="NLRHA step did not finish cleanly (rc %s): the concurrently run NSP keeps its own verdict"
                                       % (nl_step or {}).get("returncode"))
    if nl is None:
        from . import compare as _C
        nl, _ = _C.nlrha_of_record(job)
    failed, st = nlrha_failed(nl)
    if not failed:
        return dict(discard=False, why="NLRHA verdict %s: the concurrently run NSP keeps its own verdict" % (st or "not available"))
    r = (pre or {}).get("max_ratio")
    return dict(discard=True, text=DISCARDED_TEXT, rule="RF-12",
                why=("the NSP ran concurrently with the NLRHA (user decision 2026-12-14) and the NLRHA verdict is NOT ACCEPTABLE: the NSP "
                     "result is discarded and never used as a pass; it runs again on the next design. Pre-check: higher modes %s%s."
                     % (hm, (" (max storey-shear ratio %.2f, limit %.2f)" % (r, HM_LIMIT)) if isinstance(r, (int, float)) else "")))
