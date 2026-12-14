"""RF-A (user decision 2026-12-14): the NSP runs concurrently with the NLRHA, its push directions in parallel.

- `snl run` starts the pushover beside the NLRHA (after the RF-12 pre-check, which is kept and disclosed). When the
  NLRHA verdict is NOT ACCEPTABLE the NSP result is discarded, "run concurrently, discarded: NLRHA failed (RF-12)", and
  never used as a pass; when the NLRHA passes the NSP keeps its own verdict.
- `snl offload run` tier 2 starts the "po" VM with the NLRHA shards and applies the same discard after the aggregation.
- `pushover run` pushes its directions in parallel, one process each.
`--nsp-mode sequential` keeps the earlier RF-12 order (tests/test_rf11_rf12.py, tests/test_rf21_offload_rf12_order.py)."""
import json
import os
import subprocess
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from offload_fakes.helpers import PINS, fake_server, make_job, clean_offload_env, no_network  # noqa: F401,E402
from snl import workflow as WF                                                                # noqa: E402
from snl.offload import cli as OC                                                             # noqa: E402
from snl.offload import runner as RN                                                          # noqa: E402

DISCARDED = "run concurrently, discarded: NLRHA failed (RF-12)"


# ------------------------------------------------------------------------------------------------ worker split
def test_worker_split():
    s = WF.worker_split(8, cpu_count=8)                       # an 8-vCPU VM: 4 + 4
    assert (s["nsp_workers"], s["nlrha_parallel"]) == (4, 4) and "do not starve" in s["basis"]
    s = WF.worker_split(8, cpu_count=14)                      # this PC: both fit
    assert (s["nsp_workers"], s["nlrha_parallel"]) == (4, 8)
    s = WF.worker_split(2, cpu_count=2)
    assert (s["nsp_workers"], s["nlrha_parallel"]) == (4, 1)
    s = WF.worker_split(8, cpu_count=8, nsp_workers=2)
    assert (s["nsp_workers"], s["nlrha_parallel"]) == (2, 6)
    s = WF.worker_split(8, cpu_count=8, concurrent=False)     # NSP alone (tier-2 "po" VM)
    assert (s["nsp_workers"], s["nlrha_parallel"]) == (4, 8)
    assert WF.worker_split(2, cpu_count=14, concurrent=False)["nsp_workers"] == 2


def test_discard_rule():
    pre = dict(status="not_significant", nlrha_first=False, max_ratio=1.1)
    d = WF.rf12_discard("", pre, {"returncode": 0}, nl={"verdict": {"status": "NOT ACCEPTABLE"}})
    assert d["discard"] and d["text"] == DISCARDED and d["rule"] == "RF-12" and "never used as a pass" in d["why"]
    assert "not_significant" in d["why"]                       # applies whatever the pre-check found
    assert not WF.rf12_discard("", pre, {"returncode": 0}, nl={"verdict": {"status": "ACCEPTABLE"}})["discard"]
    assert not WF.rf12_discard("", pre, {"returncode": 1}, nl={"verdict": {"status": "NOT ACCEPTABLE"}})["discard"]


# ------------------------------------------------------------------------------------------------ snl run (local)
def _fakes(job, nl_status, calls):
    import test_rf11_rf12 as T

    def fake_run(cmd, log, env=None, cwd=None):
        calls.append(["run"] + cmd[2:4] + (["--precheck"] if "--precheck" in cmd else []) +
                     (["--parallel", cmd[cmd.index("--parallel") + 1]] if "--parallel" in cmd else []))
        return T._fake(job, True, nl_status, [])(cmd, log, env, cwd)

    def fake_start(cmd, log, env=None, cwd=None):
        calls.append(["start"] + cmd[2:4] + ["--direction-workers", cmd[cmd.index("--direction-workers") + 1]])
        return dict(log=log)

    def fake_finish(h, stop=False):
        calls.append(["finish", stop])
        return dict(returncode=None if stop else 0, seconds=0, log=h["log"], **({"stopped": "stopped"} if stop else {}))
    return fake_run, fake_start, fake_finish


def _snl(tmp_path, monkeypatch, nl_status, calls, extra=()):
    import test_rf11_rf12 as T
    from snl import cli
    job = T._snl_job(tmp_path)
    r, s, f = _fakes(job, nl_status, calls)
    monkeypatch.setattr(cli, "_run", r); monkeypatch.setattr(cli, "_start", s); monkeypatch.setattr(cli, "_finish", f)
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    rc = cli.main(["run", job, "--only", "pushover", "nlrha", "--no-criteria", "--parallel", "8", *extra])
    return job, rc, json.load(open(os.path.join(job, "snl_run.json")))


def test_nsp_starts_with_the_nlrha_and_is_kept_when_it_passes(tmp_path, monkeypatch):
    calls = []
    job, rc, st = _snl(tmp_path, monkeypatch, "ACCEPTABLE", calls)
    assert rc == 0
    assert calls[0][-1] == "--precheck"                                         # the pre-check is kept
    assert calls[1] == ["start", "pushover", "run", "--direction-workers", "4"]   # NSP started first, 4 directions at once
    assert calls[2][:2] == ["run", "nlrha"] and calls[2][-2:] == ["--parallel", "4"]   # 8 vCPUs: 4 NSP + 4 NLRHA
    assert calls[3] == ["finish", False]
    po = st["steps"]["pushover"]
    assert po["concurrent"] is True and po["returncode"] == 0 and "superseded" not in po
    assert st["rf12"]["mode"] == "concurrent" and st["rf12"]["decision"]["discard"] is False
    assert st["nsp_workers"]["nsp_workers"] == 4 and st["nsp_precheck_rf12"]["status"] == "significant"


def test_nsp_discarded_when_the_nlrha_fails(tmp_path, monkeypatch):
    calls = []
    job, rc, st = _snl(tmp_path, monkeypatch, "NOT ACCEPTABLE", calls)
    assert rc == 0 and calls[-1] == ["finish", True]                            # still running: stopped, its result is not used
    sp = st["steps"]["pushover"]["superseded"]
    assert sp["text"] == DISCARDED and sp["discarded"] is True and sp["rule"] == "RF-12"
    summ = json.load(open(os.path.join(job, "snl_summary.json"), encoding="utf-8"))
    assert summ["pushover"]["status"] == DISCARDED
    html = open(os.path.join(job, "four_analyses.html"), encoding="utf-8").read()
    assert DISCARDED in html
    from snl import compare                                                     # `snl report` keeps the decision
    compare.build(job)
    assert json.load(open(os.path.join(job, "snl_summary.json"), encoding="utf-8"))["pushover"]["status"] == DISCARDED


def test_sequential_mode_keeps_the_earlier_order(tmp_path, monkeypatch):
    calls = []
    job, rc, st = _snl(tmp_path, monkeypatch, "ACCEPTABLE", calls, extra=("--nsp-mode", "sequential"))
    assert [c[0] for c in calls] == ["run", "run", "run"] and [c[1] for c in calls[1:]] == ["nlrha", "pushover"]
    assert calls[1][-2:] == ["--parallel", "8"]


def test_background_step_start_and_stop(tmp_path):
    from snl import cli
    log = str(tmp_path / "bg.log")
    h = cli._start([sys.executable, "-c", "import time; print('started', flush=True); time.sleep(120)"], log)
    time.sleep(1.5)
    t0 = time.time()
    r = cli._finish(h, stop=True)
    assert time.time() - t0 < 30 and r["returncode"] is None and r["stopped"]
    h = cli._start([sys.executable, "-c", "print('done')"], log)
    r = cli._finish(h)
    assert r["returncode"] == 0 and "done" in open(log, encoding="utf-8").read()


# ------------------------------------------------------------------------------------------------ pushover directions
def slow_push(pkg, hinges, d, loads, prm, **kw):
    """Top-level (picklable) push: the real portal push, then a pause so the parallel workers overlap measurably."""
    from pushover import nonlinear_model as NM
    t0 = time.time()
    kw.update(max_roof_drift=0.03, tail_strategies=())
    run = NM.pushover(pkg, hinges, d, loads, prm, progress_s=0, verbose=False, **kw)
    time.sleep(2.0)
    run["_probe"] = dict(pid=os.getpid(), t0=t0, t1=time.time())
    return run


def test_push_directions_run_in_parallel(tmp_path):
    import test_nl_pushover_fixes as T
    from pushover import cli, nonlinear_model as NM
    pkg = T._portal(); prm = T._fr_params()
    loads, table = NM.gravity_loads(pkg, prm, verbose=False)
    PG = NM.column_gravity_axials(pkg, loads)
    t0 = time.time()
    runs, results, stats = cli.run_directions(pkg, json.loads(json.dumps(prm)), ["X", "X-"], str(tmp_path / "par"), loads, table, PG, t0,
                                              push=slow_push, workers=2)
    assert list(runs) == ["X", "X-"]
    p = [runs[d]["_probe"] for d in runs]
    assert p[0]["pid"] != p[1]["pid"] and p[0]["pid"] != os.getpid()                # one process per direction
    assert max(x["t0"] for x in p) < min(x["t1"] for x in p)                          # they overlapped
    po = json.load(open(tmp_path / "par" / "pushover_package.json"))
    assert list(po["directions"]) == ["X", "X-"] and po["complete"] is True and po["directions_pending"] == []
    ser, _, _ = cli.run_directions(pkg, json.loads(json.dumps(prm)), ["X", "X-"], str(tmp_path / "ser"), loads, table, PG, time.time(),
                                   push=slow_push, workers=1)
    for d in ("X", "X-"):                                                             # same curves as one after another
        assert runs[d]["rec"]["u"] == pytest.approx(ser[d]["rec"]["u"]) and runs[d]["rec"]["V"] == pytest.approx(ser[d]["rec"]["V"])


def test_pushover_cli_defaults_to_one_worker_per_direction(monkeypatch):
    from pushover import cli
    seen = {}
    monkeypatch.setattr(cli, "_run", lambda args: seen.update(w=args.direction_workers))
    cli.main(["run", "pkg"]); assert seen["w"] == 0                                   # 0 = one per direction
    cli.main(["run", "pkg", "--direction-workers", "1"]); assert seen["w"] == 1


# ------------------------------------------------------------------------------------------------ offload tier 2
FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1"]
PT = ["--n-records", "4"]


def _setup_offload(monkeypatch, calls, significant=False):
    pre = dict(status="significant" if significant else "not_significant", nlrha_first=significant, max_ratio=1.47 if significant else 1.12, axes={})
    monkeypatch.setattr(RN, "local_rf12_precheck", lambda job, plan, echo=print: calls.append("precheck") or dict(pre, where="local"))
    monkeypatch.setattr(RN, "rebuild_sheet", lambda job, echo=print: calls.append("rebuild") or {"ok": True, "rc": 0, "detail": "", "code": "test"})


def _rec(job):
    return json.loads((job / "colab_offload" / "offload_run_record.json").read_text())


@pytest.mark.parametrize("significant", [True, False])
def test_tier2_po_starts_with_the_shards_and_is_discarded_on_fail(tmp_path, capsys, fake_server, monkeypatch, significant):
    calls = []
    _setup_offload(monkeypatch, calls, significant)
    fake_server.extra_env = {"STUB_NLRHA_VERDICT": "NOT ACCEPTABLE", "STUB_SLEEP_NLRHA_S": "2"}
    job = make_job(tmp_path)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", *PT])
    out = capsys.readouterr().out
    assert rc == 0, out
    rec = _rec(job)
    news = [sess for sess, c in fake_server.calls if c.startswith("new")]
    i_po = next(i for i, sname in enumerate(news) if "-po-" in sname)
    i_agg = next(i for i, sname in enumerate(news) if "-agg-" in sname)
    assert i_po < i_agg                                                               # po allocated with the shards, not after
    r = rec["rf12"]
    assert r["mode"] == "concurrent" and r["decision"]["discard"] is True and calls[0] == "precheck" and "rebuild" in calls
    run = json.loads((job / "snl_run.json").read_text())
    sp = run["steps"]["pushover"]["superseded"]
    assert sp["text"] == DISCARDED and sp["discarded"] is True and run["steps"]["pushover"]["returncode"] == 0
    assert rec["status"] == "complete" and fake_server.assigned == {}


def test_tier2_concurrent_nsp_kept_when_the_nlrha_passes_and_ddm_merged(tmp_path, capsys, fake_server, monkeypatch):
    calls = []
    _setup_offload(monkeypatch, calls)
    fake_server.extra_env = {"STUB_NLRHA_VERDICT": "ACCEPTABLE", "STUB_SLEEP_NLRHA_S": "3"}
    job = make_job(tmp_path)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "ddm", "--tier", "2", "--", *PT])
    out = capsys.readouterr().out
    assert rc == 0, out                                                               # po (with its DDM block) merged before the aggregation
    rec = _rec(job)
    assert rec["rf12"]["decision"]["discard"] is False
    run = json.loads((job / "snl_run.json").read_text())
    assert run["steps"]["pushover"]["returncode"] == 0 and "superseded" not in run["steps"]["pushover"]
    assert run["steps"]["ddm"]["returncode"] == 0
    assert json.loads((job / "pushover" / "pushover_package.json").read_text()) == {"stub": "pushover"}
    assert json.loads((job / "design" / "calc_package.json").read_text()).get("ddm_analysis")
    assert rec["status"] == "complete" and fake_server.assigned == {}


def test_nsp_mode_from_the_pass_through():
    assert RN.nsp_mode({"passthrough": ["--n-records", "4"]}) == "concurrent"
    assert RN.nsp_mode({"passthrough": ["--nsp-mode", "sequential"]}) == "sequential"
    assert RN.nsp_mode({"passthrough": ["--nsp-mode=sequential"]}) == "sequential"
