"""Scope fix "timelimit" (user decisions 2026-12-11, relayed by Admin): a 2 h wall-clock limit per analysis --
one pushover direction, one NLRHA record, one DDM sweep -- never per suite. When the limit is reached (or the analysis
is stuck) the state at that moment is the result and is scored by the normal rules; nothing reached later (e.g. 1.5
delta_t) is reported as not reached. Replaces PR #22's per-direction tail budget (numerics.tail_budget_s).

Plus the partial-result pull (Admin addition under the user's fix authority): before any offload VM is stopped early,
whatever partial results exist come back to the job folder, marked INCOMPLETE; a failed pull never blocks the stop.

No OpenSees model and no network: the pushover ladder runs on a stub `ops` with a fake clock, the NLRHA acceptance on
synthetic records, the offload against the fake Colab."""
import json
import os
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from pushover import nonlinear_model as NM  # noqa: E402
from offload_fakes.helpers import PINS, fake_server, make_job, neutral_kill_switch, no_network  # noqa: E402,F401


# --------------------------------------------------------------------------- pushover: limit per push direction
class _Clock:
    def __init__(self, step_s):
        self.t, self.step_s = 1000.0, step_s

    def time(self):
        return self.t


class _Ops:
    """Every analyze converges and costs `clock.step_s` seconds (or fails when `fail` is set)."""
    def __init__(self, clock, fail=False):
        self.clock, self.calls, self.fail = clock, 0, fail

    def analyze(self, n):
        self.calls += 1
        self.clock.t += self.clock.step_s
        return -3 if self.fail else 0


class _An:
    def set(self, *a, **k):
        pass


def _ladder(monkeypatch, step_s, limit_s, window_s=None, drop_per_step=0.0, fail=False, t_entry_ago=0.0):
    clock = _Clock(step_s)
    ops = _Ops(clock, fail=fail)
    monkeypatch.setattr(NM, "ops", ops)
    monkeypatch.setattr(NM.time, "time", clock.time)
    rec = {"u": [10.0], "V": [100.0]}

    def snapshot():
        rec["u"].append(rec["u"][-1] + 0.01)
        rec["V"].append(rec["V"][-1] - drop_per_step)
    guard = NM._Guard(clock.t - t_entry_ago, limit_s, window_s, 0.0, clock=clock.time)
    tail = NM._tail_recovery(_An(), rec, snapshot, roof=1, dof=1, dU0=1.0, umax=1e9, Vmax=100.0,
                             strategies=("fine_step", "arclength"), verbose=False, guard=guard)
    return tail, ops, rec, guard


def test_time_limit_stops_a_crawling_ladder_and_says_where(monkeypatch):
    # Ex8: 5 min per fine step, V/Vmax 1.000 -- the direction has already used 1 h 50 min before the ladder
    tail, ops, rec, guard = _ladder(monkeypatch, step_s=300.0, limit_s=7200.0, t_entry_ago=6600.0)
    assert tail["stopped_by"] == "time_limit" and tail["status"] == "lower_bound" and not tail["captured"]
    assert guard.text.startswith("stopped at the time limit (7200 s) at ") and guard.text.endswith(" in roof")
    assert "%.2f in roof" % rec["u"][-1] in guard.text
    assert ops.calls <= 3                                     # checked before every attempt: one attempt of overrun at most
    assert len(tail["tried"]) == 1 and tail["tried"][0]["stopped_by"] == "time_limit"   # arclength not started after the limit


def test_a_slow_but_advancing_crawl_is_not_stuck(monkeypatch):
    # default stall test: only a push that commits NO converged step for the window is stuck
    tail, ops, rec, guard = _ladder(monkeypatch, step_s=600.0, limit_s=7200.0, window_s=1800.0)
    assert tail["stopped_by"] == "time_limit"                 # ran to the 2 h limit, not cut at 30 min


def test_stuck_push_stops_at_the_stall_window(monkeypatch):
    tail, ops, rec, guard = _ladder(monkeypatch, step_s=400.0, limit_s=7200.0, window_s=1800.0, fail=True)
    assert tail["stopped_by"] == "stalled" and "no converged step in 1800 s" in guard.text


def test_no_limit_keeps_the_earlier_behaviour(monkeypatch):
    tail, ops, rec, guard = _ladder(monkeypatch, step_s=300.0, limit_s=None, drop_per_step=1.0)
    assert tail["stopped_by"] is None and tail["captured"] is True and ops.calls == 20


def test_time_limit_parsing_and_old_key_refused():
    assert NM.time_limit({}) == NM.TIME_LIMIT_S == 7200.0
    assert NM.time_limit({"numerics": {"time_limit_s": 600}}) == 600.0
    assert NM.time_limit({"numerics": {"time_limit_s": 0}}) is None
    with pytest.raises(ValueError):
        NM.time_limit({"numerics": {"time_limit_s": -5}})
    with pytest.raises(ValueError, match="replaced by numerics.time_limit_s"):
        NM.time_limit({"numerics": {"tail_budget_s": 1800}})
    assert NM.stall_window({}) == 1800.0 and NM.stall_window({"numerics": {"stall_window_s": 0}}) is None


def test_validator_lists_the_limit_and_the_shortfall_policy():
    from pushover import postprocess as PP
    used = PP.validate_nsp_params({"nsp": {}, "numerics": {}})
    keys = {k: v for k, v, how in used}
    assert keys["numerics.time_limit_s"] == 7200.0 and keys["numerics.stall_window_s"] == 1800.0
    assert keys["numerics.time_limit_shortfall"] == "fail"
    with pytest.raises(Exception):
        PP.validate_nsp_params({"nsp": {}, "numerics": {"time_limit_shortfall": "maybe"}})


def _run(stopped_by, u_end=18.07, V=(0.0, 3000.0, 3612.0, 3612.0)):
    u = [0.0, 5.0, 12.0, u_end]
    return dict(rec=dict(u=u, V=list(V)), tail=dict(status="lower_bound", stopped_by=stopped_by),
                stop_reason="solver non-convergence at roof u=%.2f in; tail ladder stopped at the time limit" % u_end)


def test_target_not_reached_at_the_time_limit_is_a_failure_by_default():
    from pushover import postprocess as PP
    sf = PP.target_shortfall(_run("time_limit"), 24.3)
    assert sf["kind"] == PP.SHORT_TIME_LIMIT and PP.shortfall_is_failure(sf)
    assert "stopped at the time limit at 18.07 in roof" in sf["text"] and "target not reached" in sf["text"]
    assert PP.target_shortfall(_run("time_limit"), 16.2) is None          # delta_t reached before the limit: scored normally
    sf2 = PP.target_shortfall(_run("time_limit"), 24.3, "not_evaluated")  # config: as a numerical stop
    assert sf2["kind"] == PP.SHORT_NUMERICAL and not PP.shortfall_is_failure(sf2)
    assert PP.target_shortfall(_run("stalled"), 24.3)["text"].startswith("stopped as stuck")


def test_cli_options_exist_and_snl_run_forwards_one_limit_to_all_three_methods():
    import inspect
    from pushover import cli as PC
    from snl import cli as SC
    from nlrha import cli as NC
    assert "--time-limit-s" in inspect.getsource(PC) and "--tail-budget-s" not in inspect.getsource(PC)
    src = inspect.getsource(SC)
    assert '"--time-limit-s"' in src and "--tail-budget-s" not in src
    assert "--record-budget-s" in src and "--time-limit" in src
    assert '"--time-limit-s"' in inspect.getsource(NC) and '"--truncated-record"' in inspect.getsource(NC)


# --------------------------------------------------------------------------- NLRHA: limit per record
def test_record_limit_defaults_to_two_hours(monkeypatch):
    from nlrha import run as RN
    monkeypatch.delenv("SNL_NLRHA_RECORD_BUDGET_S", raising=False)
    s, basis = RN.record_wall_budget(None, 30.0, 0.01, 500)
    assert s == 7200.0 and "time limit" in basis
    assert RN.record_wall_budget(None, 30.0, 0.01, 500, prm={"numerics": {"time_limit_s": 900}})[0] == 900.0
    assert RN.record_wall_budget(None, 30.0, 0.01, 500, prm={"numerics": {"time_limit_s": 0}})[0] == 0.0
    assert RN.record_wall_budget("auto", 30.0, 0.01, 500)[1].startswith("auto")


def test_record_stopped_at_the_time_limit_is_not_retried(monkeypatch):
    from nlrha import run as RN
    import inspect
    src = inspect.getsource(RN.run_record_worker)
    assert 'out.get("truncated_by") != "time_limit"' in src


def _nl():
    from test_nlrha_fixes import _ch16, _eval, _rec
    return _ch16, _eval, _rec


def _suite(policy, drift_trunc=0.012, rc="I_II"):
    _ch16, _eval, _rec = _nl()
    ch = _ch16()
    if policy:
        ch["unacceptable_response"]["truncated_record"] = policy
    r = _rec(10, status="incomplete", drift=drift_trunc)
    r.update(truncated_by="time_limit", t_reached=31.4, reason="incomplete (time limit) -- stopped at t = 31.40 s")
    res = [_rec(i) for i in range(10)] + [r]
    return _eval(res, planned=[dict(record="R%d" % i) for i in range(11)], rc=rc, ch16=ch)


def test_default_policy_scores_a_time_limited_record_on_its_peaks_so_far():
    from nlrha import acceptance as AC
    _ch16, _, _ = _nl()
    assert AC.truncated_record_policy(_ch16()) == "score_peaks" == AC.truncated_record_policy({})
    acc = _suite(None, drift_trunc=0.012)
    p = acc["per_record"][-1]
    assert p["truncated"] and p["truncated_by"] == "time_limit" and p["t_reached"] == pytest.approx(31.4)
    assert p["scored_on_peaks_so_far"] and not p["unacceptable"] and not p["incomplete"]
    assert p["peak_drift"] == pytest.approx(0.012)                                   # its value at the limit is its value
    assert "stopped at the time limit at t = 31.40 s" in p["truncated_note"] and "understate" in p["truncated_note"]
    v = acc["verdict"]
    assert v["n_unacceptable"] == 0 and v["n_incomplete"] == 0 and v["status"] == "ACCEPTABLE"
    assert v["truncated_record_policy"] == "score_peaks" and len(v["truncated_records"]) == 1
    assert "understate" in v["truncated_records"][0]["note"]
    big = _suite(None, drift_trunc=0.09)                                              # peaks so far beyond 150 % of the mean limit
    assert big["per_record"][-1]["unacceptable"]                                      # ... fail on that value
    assert _suite(None, drift_trunc=0.09, rc="III")["verdict"]["status"] == "NOT ACCEPTABLE"


def test_genuine_nonconvergence_stays_unacceptable_under_the_default():
    _ch16, _eval, _rec = _nl()
    res = [_rec(i) for i in range(10)] + [_rec(10, status="nonconvergence")]
    acc = _eval(res, planned=[dict(record="R%d" % i) for i in range(11)], rc="III", ch16=_ch16())
    p = acc["per_record"][-1]
    assert p["unacceptable"] and not p["truncated"] and acc["verdict"]["status"] == "NOT ACCEPTABLE"


def test_unacceptable_policy_counts_a_truncated_record_like_a_nonconvergence():
    acc = _suite("unacceptable")
    p = acc["per_record"][-1]
    assert p["unacceptable"] and not p["incomplete"] and any("16.4.1.1 item 1" in f and "31.40" in f for f in p["flags"])
    assert acc["verdict"]["n_unacceptable"] == 1 and acc["verdict"]["status"] == "ACCEPTABLE"      # RC II: one allowed
    assert _suite("unacceptable", rc="III")["verdict"]["status"] == "NOT ACCEPTABLE"              # RC III: none allowed


def test_incomplete_policy_keeps_the_earlier_verdict():
    acc = _suite("incomplete")
    assert acc["per_record"][-1]["incomplete"] and acc["verdict"]["status"] == "INCOMPLETE"


def test_unknown_policy_is_refused():
    from nlrha import acceptance as AC
    with pytest.raises(ValueError):
        AC.truncated_record_policy({"unacceptable_response": {"truncated_record": "ignore"}})


# --------------------------------------------------------------------------- DDM: limit per sweep
def test_ddm_time_limited_shortfall_fails_and_numerical_stop_stays_not_evaluated(monkeypatch):
    from steltic_ddm import phi_s
    monkeypatch.setattr(phi_s, "TIME_LIMIT_VALUE_FINAL", True)
    assert phi_s.check(0.9, 1.0, lower_bound=True, time_limited=True)[1] == "FAIL"
    assert phi_s.check(0.9, 1.0, lower_bound=True, time_limited=False)[1] == "NOT EVALUATED"
    assert phi_s.check(0.9, 1.2, lower_bound=True, time_limited=True)[1] != "FAIL"     # a pass at the limit stands
    monkeypatch.setattr(phi_s, "TIME_LIMIT_VALUE_FINAL", False)
    assert phi_s.check(0.9, 1.0, lower_bound=True, time_limited=True)[1] == "NOT EVALUATED"
    assert phi_s.is_time_limited({"termination": {"detail": "time limit"}})
    assert not phi_s.is_time_limited({"termination": {"detail": "step budget"}})


def test_ddm_default_time_limit_is_two_hours_per_sweep():
    import inspect
    from steltic_ddm import cli as DC
    src = inspect.getsource(DC)
    assert 'r.add_argument("--time-limit", type=float, default=7200.0' in src and "--time-limit-lower-bound" in src


# --------------------------------------------------------------------------- offload: partial pull before any stop
FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1"]


def _consent(job, capsys, *run_opts):
    from snl.offload import cli as OC
    assert OC.main(["pack", str(job), "--dry-run", *PINS, *run_opts]) == 0
    out = capsys.readouterr().out
    sha = next(ln.split(":")[1].strip() for ln in out.splitlines() if "BUNDLE SHA-256" in ln)
    assert OC.main(["consent", str(job), *PINS, *run_opts, "--bundle-sha", sha, "--answer", "yes",
                    "--user-said", "Yes, full job bundle", "--relayed-by", "Admin"]) == 0
    capsys.readouterr()


def _order(srv, session_part):
    return [c for s, c in srv.calls if session_part in s]


def test_slice_time_limit_pulls_partial_results_then_stops(tmp_path, capsys, fake_server):
    from snl.offload import cli as OC, runner as RN
    job = make_job(tmp_path)
    _consent(job, capsys, "--only", "pushover")
    fake_server.extra_env = {"STUB_SLEEP_PUSHOVER_S": "12", "STUB_PARTIAL_FIRST": "1"}
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "--slice-time-limit-s", "4"])
    out = capsys.readouterr().out
    assert rc == RN.RC_INCOMPLETE, out
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    s = rec["slices"][0]
    calls = _order(fake_server, s["session"])
    assert calls.index("exec partial") < calls.index("stop")             # pull first, then stop
    assert s["stop_confirmed"] and fake_server.assigned == {}
    pt = s["partial"]
    assert pt["pulled"] and "slice time limit" in pt["reason"]
    pdir = job / "colab_offload" / "sessions" / s["session"] / "partial"
    assert (pdir / "pushover" / "recorder_X_partial.csv").is_file()
    assert pt["reached"]["pushover_last_progress"]["roof_in"] == pytest.approx(4.25)
    assert not (job / "pushover" / "recorder_X_partial.csv").exists()  # not merged into the job outputs
    assert rec["status"] == "incomplete" and any("partial results pulled" in w and "INCOMPLETE" in w for w in rec["warnings"])
    lines = (job / "colab_offload" / "partial_pulls.jsonl").read_text().splitlines()
    assert json.loads(lines[-1])["pulled"] is True


def test_failed_pull_still_stops_and_records_what_was_lost(tmp_path, capsys, fake_server):
    from snl.offload import cli as OC, runner as RN
    job = make_job(tmp_path)
    _consent(job, capsys, "--only", "pushover")
    fake_server.extra_env = {"STUB_SLEEP_PUSHOVER_S": "12"}
    fake_server.fail_partial = True
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "--slice-time-limit-s", "4"])
    out = capsys.readouterr().out
    assert rc == RN.RC_INCOMPLETE, out
    s = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())["slices"][0]
    assert s["stop_confirmed"] and fake_server.assigned == {}
    assert s["partial"]["pulled"] is False and "lost" in s["partial"]["lost"]
    assert "exec partial" in _order(fake_server, s["session"]) and "stop" in _order(fake_server, s["session"])


def _start_live_run(job, srv):
    """A run whose VM is still computing; returns (thread, result holder) once the session is 'running'."""
    from snl.offload import cli as OC
    srv.extra_env = {"STUB_SLEEP_PUSHOVER_S": "25", "STUB_PARTIAL_FIRST": "1"}
    box = {}
    th = threading.Thread(target=lambda: box.setdefault("rc", OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover"])), daemon=True)
    th.start()
    reg = job / "colab_offload" / "sessions.json"
    t0 = time.time()
    while time.time() - t0 < 60:
        if reg.is_file():
            try:
                d = json.loads(reg.read_text())
                if any(e.get("state") == "running" for e in d["sessions"].values()):
                    time.sleep(2)                                          # let the stub write its first output
                    return th, box
            except (ValueError, KeyError):
                pass
        time.sleep(0.2)
    raise AssertionError("the fake VM never reached 'running'")


@pytest.mark.parametrize("how", ["stop", "recover"])
def test_stop_or_recover_on_a_live_session_pulls_then_stops(tmp_path, capsys, fake_server, how):
    from snl.offload import cli as OC, runner as RN
    job = make_job(tmp_path)
    _consent(job, capsys, "--only", "pushover")
    th, box = _start_live_run(job, fake_server)
    argv = ["stop", str(job)] if how == "stop" else ["recover", str(job), "--stop-only", "--force"]
    rc = OC.main(argv)
    assert rc in (RN.RC_OK, RN.RC_INCOMPLETE)
    th.join(120)
    assert not th.is_alive()
    d = json.loads((job / "colab_offload" / "sessions.json").read_text())
    name, e = next(iter(d["sessions"].items()))
    calls = _order(fake_server, name)
    assert calls.index("exec partial") < calls.index("stop")
    assert e["partial"]["pulled"] or e["partial"].get("lost")              # the run's own late pull may follow; ours came first
    pdir = job / "colab_offload" / "sessions" / name / "partial"
    assert (pdir / "pushover" / "recorder_X_partial.csv").is_file()
    assert fake_server.assigned == {} and e["state"] == "stop_confirmed"
    assert box.get("rc") not in (None, RN.RC_OK)                           # the interrupted run never says complete


def test_nlrha_report_lists_and_discloses_a_time_limited_record(tmp_path):
    import pathlib, types
    import test_scopefix_nlrha_core as T  # noqa: E402
    from nlrha import acceptance as AC, report as RP, ground_motions as GM
    pkg, meta, specs = T._gravity_frame()
    pkg.name = "synthetic"; pkg.root = pathlib.Path(str(tmp_path))
    pkg.basis = types.SimpleNamespace(SDS=1.0, SD1=0.6, R=8, Cd=5.5, Om0=3, Ie=1.0, system="SMF", sources={}, by_dir={}, L_floor_psf=None)
    gm, chosen = GM.select_and_scale(T._lib(), 1.0, 0.6, 8.0, 0.2, 2.0, n_select=11, verbose=False, sf_bounds=None)
    recs = T.T16._recs(Pc=300.0, M=9000.0)
    for i, r in enumerate(recs):
        r["hinges_meta"] = meta; r["specs"] = specs; r["record"] = chosen[i]["id"]; r["sf"] = chosen[i]["sf"]
    recs[-1].update(status="incomplete", converged=False, truncated_by="time_limit", t_reached=31.4, t_end=60.0,
                    reason="incomplete (time limit) -- stopped at t = 31.40 s")
    ch = T._ch_apply(True); ch["damping"].update(xi_used=0.025, integrator="hht", dt_s=0.01)
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False, ratio=0.25, share_L0_lt_100=1.0, basis={})
    acc = AC.evaluate(recs, pkg, ch, {c: 200.0 for c in (101, 102, 103, 104)}, split, 1.5, Ie=1.0, rc="I_II", prm=T.T16.PRM,
                      planned=[dict(record=c["id"]) for c in chosen], suite_size=11, snow_col={}, gm=gm)
    AC.combine_no_live(acc, None, False)
    p = acc["per_record"][-1]
    assert p["scored_on_peaks_so_far"] and not p["unacceptable"]
    html = open(RP.write(str(tmp_path), pkg, ch, T.T16.PRM, gm, recs, acc, [], split, dict(T1x=1.0, T1y=0.9), 1.0), encoding="utf-8").read()
    for s in ("Records stopped at the time limit", "stopped at the time limit at t = 31.40 s", "may understate the demand of the full record",
              "1 stopped at the time limit / step budget (ch16 truncated_record = score_peaks)", "remains an unacceptable response"):
        assert s in html, s
