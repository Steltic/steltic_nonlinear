"""RF-29 (user decision 2026-12-14): the offload fleet -- goal, target workers, allocate-and-keep in priority order with
per-type caps, refusal handling (precondition failed / HTTP 503 / hang), background top-up, one flat dynamic queue
(longest first, late join, lost VM), the aggregation on a kept VM and the RF-12 discard. Against the fake Colab only."""
import json
import os
import pathlib
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from offload_fakes.helpers import PINS, fake_server, make_job, clean_offload_env, no_network  # noqa: F401,E402
from snl.offload import cli as OC                                                             # noqa: E402
from snl.offload import fleet as F                                                            # noqa: E402
from snl.offload import fleet_run as FR                                                       # noqa: E402
from snl.offload import slots as SL                                                           # noqa: E402

FAST = ["--fleet-poll-s", "0.5", "--topup-s", "3", "--retry-503-s", "0.5", "--vm-lost-min", "0.05", "--retry-backoff-s", "0.2"]
PLACEMENTS5 = ["centre", "+X", "-X", "+Y", "-Y"]


def _plan(n, placements=("centre",), done=()):
    def sfx(pl):
        return "" if pl == "centre" else "_m%s%s" % (pl[1], "p" if pl[0] == "+" else "m")
    items = [dict(record=i, placement=pl, files=["records/r%d%s.pkl" % (i, sfx(pl))], done=(i, pl) in done, label="rec %d" % i)
             for pl in placements for i in range(1, n + 1)]
    return dict(schema="nlrha-plan-1", suite_size=n, records=list(range(1, n + 1)), placements=list(placements),
                torsion=dict(mode="auto", required=len(placements) > 1), no_live=False, items=items, records_dir="records")


@pytest.fixture
def fleet_env(monkeypatch, fake_server, tmp_path):
    def setup(n=4, placements=("centre",), done=()):
        monkeypatch.setattr(FR, "local_nlrha_plan", lambda job, plan, echo=print: _plan(n, placements, done))
        fake_server.extra_env = dict(fake_server.extra_env, STUB_PLACEMENTS=",".join(placements))
        return make_job(tmp_path)
    return setup


def _rec(job):
    return json.loads((pathlib.Path(job) / "colab_offload" / "offload_run_record.json").read_text())


def _run(job, *extra, pt=("--n-records", "4"), only=("nlrha",)):
    return OC.main(["run", str(job), *PINS, *FAST, "--only", *only, *extra, "--", *pt])


# ------------------------------------------------------------------------------------------------ pure planning ----
def test_plan_requests_priority_and_caps():
    full = {k: v["cap"] for k, v in F.SHAPES.items()}
    assert F.plan_requests("fastest", 59, full) == ["g4", "hm", "hm"]                         # 64 vCPU, about 12.9 CU/h
    no_big = dict(full, g4=0, v5e1=0)
    req = F.plan_requests("fastest", 59, no_big)
    assert sorted(req) == sorted(["l4", "t4hm", "t4", "hm", "hm", "hm", "std", "std", "std"])  # everything left: 52 vCPU
    assert F.plan_requests("fastest", 15, full) == ["hm", "hm"]                               # centre placement only
    assert F.plan_requests("cost", 59, full) == ["hm", "hm", "hm", "std", "std", "std"]       # CPU only, about 30 workers
    assert F.plan_requests("fastest", 40, full)[0] == "l4"                                    # the smallest accelerator that closes the gap
    assert F.plan_requests("fastest", 0, full) == []
    assert F.plan_requests("throughput", 59, full) == F.plan_requests("fastest", 59, full)


def test_target_workers_and_speed_table():
    assert F.target_workers(55, True) == 59 and F.target_workers(11, True) == 15 and F.target_workers(55, False) == 55
    assert F.speed_factor("hm", "AMD EPYC 7B12")[0] == 1.0
    assert F.speed_factor("hm", "Intel(R) Xeon(R) CPU @ 2.20GHz")[:3:2] == (0.60, True)        # measured at full load (smoke)
    g4 = F.speed_factor("g4", "AMD EPYC 9B45")
    assert g4[0] == 1.5 and g4[2] is True and "light load" in g4[1]                           # measured; full load not
    assert F.speed_factor("t4")[2] is False and F.speed_factor("std", "AMD EPYC 7B12")[2] is False   # still flagged
    assert all({"vcpu", "cu_h", "cap", "flags", "speed", "speed_verified"} <= set(v) for v in F.SHAPES.values())


def test_estimate_longest_first_uses_prior_durations():
    known = {"r1": 900.0, "r2_xp": 4000.0, "po": 5000.0}
    a, b, c, d = (F.Item("r1", "nlrha", record=1), F.Item("r2", "nlrha", record=2), F.Item("r3", "nlrha", record=3), F.Item("po", "po", 4))
    assert F.estimate(a, known) == 900.0 and F.estimate(b, known) == 4000.0                   # same record, other placement
    assert F.estimate(c, known) == 4000.0 or F.estimate(c, known) == 900.0                    # the median of the known
    assert F.estimate(d, known) == 5000.0 and F.estimate(F.Item("po", "po", 4), {}) == F.DEFAULT_PO_S


# ------------------------------------------------------------------------------------------------ goal --------------
def test_missing_goal_exits_7_and_names_the_options(tmp_path, capsys, fleet_env, fake_server):
    job = fleet_env()
    rc = _run(job)
    out = capsys.readouterr().out
    assert rc == F.RC_GOAL_NEEDED == 7
    assert "GOAL NEEDED" in out and all(g in out for g in ("fastest", "throughput", "cost")) and "ask Admin" in out
    assert fake_server.calls == []                                                            # nothing allocated


def test_goal_recorded_once_per_job_and_reused_by_a_loop_folder(tmp_path, monkeypatch, fleet_env):
    monkeypatch.setenv("SNL_JOBS", str(tmp_path))
    job = fleet_env()
    (job / "JOB_RECORD.json").write_text(json.dumps({"repositories": {}}))
    assert _run(job, "--goal", "cost") == 0
    rec = json.loads((job / "JOB_RECORD.json").read_text())
    assert rec["offload"]["goal"] == "cost" and rec["repositories"] == {}
    loop = job / "loop2"
    loop.mkdir()
    for f in ("cfg.py", "model_opensees.py", "report.html"):
        (loop / f).write_text((job / f).read_text())
    (loop / "design").mkdir()
    for f in ("calc_package.json", "member_schedule.csv"):
        (loop / "design" / f).write_text((job / "design" / f).read_text())
    g = F.resolve_goal(loop, None)
    assert g["goal"] == "cost" and g["record"] == str(job / "JOB_RECORD.json")               # asked once per job, not per loop


# ------------------------------------------------------------------------------------------------ allocation -------
def test_fastest_allocates_in_priority_order_and_runs_every_item(capsys, fleet_env, fake_server):
    job = fleet_env(n=6, placements=PLACEMENTS5)                                              # 30 items
    fake_server.type_caps = {"g4": 0, "v5e1": 0}                                              # not granted today (hard cap)
    # CPU supply limited to one High-RAM VM (8): the gap of 22 asks for the smallest accelerator that closes it
    rc = _run(job, "--goal", "fastest", "--type-cap", "hm=1", "--type-cap", "std=0", pt=("--n-records", "6"))
    out = capsys.readouterr().out
    assert rc == 0, out
    rec = _rec(job)
    att = rec["fleet"]["allocator"]["attempts"]
    rounds = {}
    for a in att:
        rounds.setdefault(a["round"], set()).add((a["type"], a["outcome"]))
    assert rounds[1] == {("v5e1", "capped"), ("hm", "granted")}                              # 24 >= 22: the smallest that closes the gap
    assert rounds[2] == {("g4", "capped")}                                                    # then the next that closes it
    assert rounds[3] == {("l4", "granted"), ("t4hm", "granted"), ("t4", "granted")}          # then the largest first
    granted = sorted(a["type"] for a in att if a["outcome"] == "granted")
    assert granted == sorted(["l4", "t4hm", "t4", "hm"])                                      # then largest first + the CPU VM
    assert rec["fleet"]["vcpu_granted"] == 30
    recs = sorted(p.name for p in (job / "nlrha" / "records").glob("*.pkl"))
    assert len(recs) == 30                                                                    # 6 records x 5 placements, all merged
    assert rec["status"] == "complete" and rec["merged"]["agg"] and rec["stop_confirmed_all"]
    assert json.loads((job / "nlrha" / "nlrha_package.json").read_text())["from"] == "resume-only"
    vms = rec["fleet"]["vms"]
    assert all(v["cpu_model"] and v["threads_per_core"] == 2 for v in vms)                    # VM_FACTS: CPU model + threads
    assert all(v["state"] == "stopped" for v in vms) and fake_server.assigned == {}
    caps = SL.SlotRegistry().types()
    assert caps["g4"]["held"] == 0 and caps["hm"]["held"] == 0                                # every slot given back


def test_503_retried_once_hang_skipped_and_checked(capsys, fleet_env, fake_server):
    job = fleet_env(n=20)
    fake_server.type_caps = {"g4": 0}
    fake_server.type_hang = {"v5e1"}
    fake_server.hang_assigns = True                                                           # the hung request was assigned after all
    fake_server.type_503 = {"l4": 1}
    # CPU supply 8 (one High-RAM): the gap of 12 asks for the L4 first (503, retried once), then v5e1 (hangs), then G4 (capped)
    rc = _run(job, "--goal", "fastest", "--type-cap", "hm=1", "--type-cap", "std=0", pt=("--n-records", "20"))
    out = capsys.readouterr().out
    assert rc == 0, out
    att = _rec(job)["fleet"]["allocator"]["attempts"]
    l4 = [a["outcome"] for a in att if a["type"] == "l4"]
    assert l4[:2] == ["http_503", "granted"]                                                  # one retry after the wait
    v5 = [a for a in att if a["type"] == "v5e1"]
    assert v5[0]["outcome"] == "hung" and v5[0]["sessions_check"] == "listed" and "late_assignment_stopped_rc" in v5[0]
    assert len(v5) == 1                                                                       # skipped after the hang
    g4 = [a["outcome"] for a in att if a["type"] == "g4"]
    assert g4 == ["capped"]                                                                    # hard cap: not retried while held
    assert fake_server.assigned == {}


def test_wall_clock_timeout_is_timed_out_and_a_late_vm_is_stopped(capsys, fleet_env, fake_server):
    job = fleet_env(n=20)
    fake_server.type_caps = {"g4": 0, "l4": 0}
    fake_server.type_timeout = {"v5e1"}
    fake_server.hang_assigns = True
    rc = _run(job, "--goal", "fastest", "--type-cap", "hm=1", "--type-cap", "std=0", pt=("--n-records", "20"))
    assert rc == 0, capsys.readouterr().out
    v5 = [a for a in _rec(job)["fleet"]["allocator"]["attempts"] if a["type"] == "v5e1"]
    assert v5[0]["outcome"] == "timed_out" and v5[0]["sessions_check"] == "listed" and "late_assignment_stopped_rc" in v5[0]
    assert fake_server.assigned == {}


def test_deterministic_bootstrap_failure_stops_the_fleet_and_writes_the_record(capsys, fleet_env, fake_server):
    """Smoke finding: every VM failed the bootstrap (pin fetch, exit 128) and the run then waited with no VM. Now a
    command failure in the bootstrap stops the run at once: status failed, exit 1, every VM stopped, record written."""
    job = fleet_env(n=20)
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0, "t4hm": 0, "t4": 0}
    fake_server.fail_bootstrap = "git"
    t0 = time.time()
    rc = _run(job, "--goal", "fastest", pt=("--n-records", "20"))
    out = capsys.readouterr().out
    assert rc == 1, out
    assert time.time() - t0 < 60 and "STOPPING" in out and "bootstrap" in out
    rec = _rec(job)
    assert rec["status"] == "failed" and rec["fleet"]["fatal"] and rec["fleet"]["prepare_failures"][0]["phase"] == "bootstrap"
    assert any("fleet stopped" in w for w in rec["warnings"])
    rounds = {a["round"] for a in rec["fleet"]["allocator"]["attempts"]}
    assert rounds == {1}                                                                      # never asked again
    assert fake_server.assigned == {} and rec["stop_confirmed_all"]


def test_repeated_prepare_failure_of_one_class_stops_and_type_is_not_asked_again(capsys, fleet_env, fake_server):
    job = fleet_env(n=10)
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0, "t4hm": 0, "t4": 0}
    fake_server.fail_bootstrap = True                                                         # not a command failure
    rc = _run(job, "--goal", "fastest", "--type-cap", "hm=1", pt=("--n-records", "10"))
    out = capsys.readouterr().out
    assert rc == 1, out
    rec = _rec(job)
    pf = rec["fleet"]["prepare_failures"]
    assert len(pf) == 2 and pf[0]["type"] != pf[1]["type"]                                    # hm, then std: the second stops it
    assert rec["fleet"]["allocator"]["status"]["hm"]["state"] == "prep_failed"
    assert fake_server.assigned == {}


def test_sigterm_is_a_cancel_that_writes_the_record():
    import signal
    from snl.offload import fleet_run as FR
    old = FR._trap_termination()
    try:
        with pytest.raises(KeyboardInterrupt):
            signal.raise_signal(signal.SIGTERM)
    finally:
        FR._restore_signals(old)
    assert signal.getsignal(signal.SIGTERM) == old.get(signal.SIGTERM, signal.getsignal(signal.SIGTERM))


def test_no_vm_deadline_counts_time_with_slow_503_requests_in_flight(capsys, fleet_env, fake_server):
    """Smoke finding: each 503 is in flight about 200 s, and the no-VM deadline was reset while a request was in
    flight, so --alloc-wait-min never fired. It now runs from the last usable VM (or the start)."""
    job = fleet_env(n=3)
    fake_server.type_503 = {"g4": 999}
    fake_server.type_503_delay_s = 1.0
    t0 = time.time()
    rc = _run(job, "--goal", "fastest", "--fleet-types", "g4", "--alloc-wait-min", "0.05", "--topup-s", "0.5",
              pt=("--n-records", "3"))
    out = capsys.readouterr().out
    assert rc == 6, out
    assert time.time() - t0 < 30
    rec = _rec(job)
    assert any("no usable VM" in w for w in rec["warnings"]) and rec["status"] == "incomplete"
    assert "capacity shortage (HTTP 503)" in out and fake_server.assigned == {}


def test_vm_record_names_and_times_and_agg_kept_on_the_faster_equal_cost_vm():
    class O:
        fleet_poll_s = 1; vm_lost_min = 1
    items = [F.Item("agg", "agg", 8, est_s=10)]
    fl = F.Fleet(job=pathlib.Path("."), plan={"job_name": "j", "remote_args": [], "pins": {}, "pythonpath": []}, tar_path="x",
                 uploaded={}, opts=O(), client_factory=None, reg=None, slots=None, run_id="r", goal="fastest", items=items)
    xeon, amd = F.VM("xeon", "hm", None, "."), F.VM("amd", "hm", None, ".")
    xeon.speed, amd.speed = 0.8, 1.0
    for v in (xeon, amd):
        v.state, v.t_ready = "ready", v.t_granted + 5
        fl.vms[v.name] = v
    fl._launch = lambda vm, its: len(its)
    fl.dispatch()
    assert fl.items["agg"].vm == "amd"
    d = amd.describe()
    assert d["session"] == "amd" and d["granted"] and d["ready_after_grant_s"] == 5.0


def test_cost_goal_uses_cpu_types_only(fleet_env, fake_server, capsys):
    job = fleet_env(n=12)
    assert _run(job, "--goal", "cost", pt=("--n-records", "12")) == 0, capsys.readouterr().out
    types = {t for _, t, o in fake_server.new_log if o == "granted"}
    assert types <= {"hm", "std"} and "hm" in types


def test_type_cap_and_max_vms_bound_the_fleet(fleet_env, fake_server, capsys):
    job = fleet_env(n=30)
    rc = _run(job, "--goal", "fastest", "--type-cap", "g4=0", "--type-cap", "v5e1=0", "--type-cap", "l4=0", "--max-vms", "2",
              pt=("--n-records", "30"))
    assert rc == 0, capsys.readouterr().out
    assert fake_server.max_assigned <= 2
    assert {t for _, t, o in fake_server.new_log} <= {"hm", "t4hm", "std", "t4"}


# ------------------------------------------------------------------------------------------------ queue -------------
def test_lost_vm_items_requeued_and_late_join_by_topup(capsys, fleet_env, fake_server):
    job = fleet_env(n=8)
    fake_server.extra_env = dict(fake_server.extra_env, STUB_SLEEP_ITEM_S="1.5")
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0, "t4hm": 0, "t4": 0, "std": 0}
    fake_server.lose = {"hm": 1}                                                              # the first High-RAM VM vanishes
    rc = _run(job, "--goal", "fastest", pt=("--n-records", "8"))
    out = capsys.readouterr().out
    assert rc == 0, out
    rec = _rec(job)
    ev = rec["fleet"]["events"]
    lost = [e for e in ev if e["event"] == "vm_lost"]
    assert lost and lost[0]["requeued"]                                                       # its running items went back
    ready = [e for e in ev if e["event"] == "vm_ready"]
    assert len(ready) >= 2 and ev.index(ready[-1]) > ev.index(lost[0])                       # a VM joined after the loss (top-up)
    assert len(list((job / "nlrha" / "records").glob("*.pkl"))) == 8 and rec["status"] == "complete"
    requeued = {i for e in lost for i in e["requeued"]}
    for iid in requeued:
        hist = rec["fleet"]["items"][iid]["history"]
        assert any(h.get("requeued") for h in hist) and rec["fleet"]["items"][iid]["state"] == "done"


def test_type_refused_at_zero_held_is_asked_again_and_joins_late(capsys, fleet_env, fake_server):
    """Availability changes: a G4 refused at the start (none held) is asked for again by the background top-up and,
    once granted, joins the running fleet and takes queued items."""
    job = fleet_env(n=24)
    fake_server.extra_env = dict(fake_server.extra_env, STUB_SLEEP_ITEM_S="1.5")
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0, "t4hm": 0, "t4": 0}
    threading.Timer(2.0, lambda: fake_server.type_caps.pop("g4")).start()
    rc = _run(job, "--goal", "fastest", "--type-cap", "hm=1", "--type-cap", "std=0", pt=("--n-records", "24"))
    assert rc == 0, capsys.readouterr().out
    rec = _rec(job)
    g4 = [a["outcome"] for a in rec["fleet"]["allocator"]["attempts"] if a["type"] == "g4"]
    assert g4[0] == "capped" and g4[-1] == "granted"
    ev = rec["fleet"]["events"]
    t_g4 = next(e["t_s"] for e in ev if e["event"] == "vm_ready" and "-g4-" in e["vm"])
    t_first = next(e["t_s"] for e in ev if e["event"] == "start")
    assert t_g4 > t_first                                                                     # joined a running fleet
    assert any(e["event"] == "start" and "-g4-" in e["vm"] for e in ev)                       # and took queued work
    assert len(list((job / "nlrha" / "records").glob("*.pkl"))) == 24


def test_longest_first_on_the_fastest_slot(fleet_env, fake_server, capsys, tmp_path):
    job = fleet_env(n=6)
    (job / "colab_offload").mkdir(exist_ok=True)
    (job / "colab_offload" / F.DURATIONS).write_text(json.dumps({"r1": 100, "r2": 100, "r3": 5000, "r4": 100, "r5": 3000, "r6": 100}))
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0, "t4hm": 0, "t4": 0, "hm": 1}
    rc = _run(job, "--goal", "fastest", "--max-vms", "1", pt=("--n-records", "6"))
    assert rc == 0, capsys.readouterr().out
    starts = [e["item"] for e in _rec(job)["fleet"]["events"] if e["event"] == "start" and e["item"].startswith("r")]
    assert starts[:2] == ["r3", "r5"]                                                         # longest first


def test_dispatch_prefers_fast_slots_for_long_items():
    class O:
        fleet_poll_s = 1; vm_lost_min = 1
    items = [F.Item("long", "nlrha", record=1, est_s=5000), F.Item("short", "nlrha", record=2, est_s=100)]
    fl = F.Fleet(job=pathlib.Path("."), plan={"job_name": "j", "remote_args": [], "pins": {}, "pythonpath": []}, tar_path="x",
                 uploaded={}, opts=O(), client_factory=None, reg=None, slots=None, run_id="r", goal="fastest", items=items)
    slow, fast = F.VM("slow", "std", None, "."), F.VM("fast", "hm", None, ".")
    slow.vcpu, fast.vcpu = 1, 1
    slow.speed, fast.speed = 0.8, 1.0
    for v in (slow, fast):
        v.state = "ready"
        fl.vms[v.name] = v
    fl._launch = lambda vm, its: len(its)
    assert fl.dispatch() == 2
    assert fl.items["long"].vm == "fast" and fl.items["short"].vm == "slow"


def test_failed_item_retried_once(fleet_env, fake_server, capsys, tmp_path):
    job = fleet_env(n=3)
    fake_server.extra_env = dict(fake_server.extra_env, STUB_FAIL_ITEM="2", STUB_FAIL_ITEM_ONCE=str(tmp_path / "failed_once"))
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0}
    rc = _run(job, "--goal", "fastest", pt=("--n-records", "3"))
    assert rc == 0, capsys.readouterr().out
    it = _rec(job)["fleet"]["items"]["r2"]
    assert it["state"] == "done" and it["attempts"] == 2 and it["history"][0]["ok"] is False


def test_item_failing_twice_leaves_the_run_incomplete(fleet_env, fake_server, capsys):
    job = fleet_env(n=3)
    fake_server.extra_env = dict(fake_server.extra_env, STUB_FAIL_ITEM="2")
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0}
    rc = _run(job, "--goal", "fastest", pt=("--n-records", "3"))
    out = capsys.readouterr().out
    assert rc == 6, out
    rec = _rec(job)
    assert rec["status"] == "incomplete" and rec["fleet"]["items"]["r2"]["state"] == "failed"
    assert rec["fleet"]["items"]["agg"]["state"] == "failed" and not (job / "nlrha" / "nlrha_package.json").exists()
    assert sorted(p.name for p in (job / "nlrha" / "records").glob("*.pkl")) == ["r1.pkl", "r3.pkl"]   # the others are home
    assert fake_server.assigned == {}


def test_saved_records_are_not_dispatched(fleet_env, fake_server, capsys):
    job = fleet_env(n=4, done={(1, "centre"), (2, "centre")})
    rd = job / "nlrha" / "records"
    rd.mkdir(parents=True)
    for i in (1, 2):
        (rd / ("r%d.pkl" % i)).write_bytes(b"saved")
    assert _run(job, "--goal", "fastest") == 0, capsys.readouterr().out
    rec = _rec(job)
    assert sorted(i for i in rec["fleet"]["items"] if i.startswith("r")) == ["r3", "r4"]
    assert rec["fleet"]["target_workers"] == 2


# ------------------------------------------------------------------------------------------------ NSP + RF-12 -------
@pytest.mark.parametrize("verdict,discarded", [("NOT ACCEPTABLE", True), ("ACCEPTABLE", False)])
def test_nsp_item_concurrent_and_rf12_discard(fleet_env, fake_server, capsys, monkeypatch, verdict, discarded):
    from snl.offload import runner as RN
    monkeypatch.setattr(RN, "rebuild_sheet", lambda job, echo=print: {"ok": True, "rc": 0, "detail": "", "code": "test"})
    job = fleet_env(n=4)
    fake_server.extra_env = dict(fake_server.extra_env, STUB_NLRHA_VERDICT=verdict)
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0}
    rc = _run(job, "--goal", "fastest", only=("pushover", "nlrha"))
    out = capsys.readouterr().out
    assert rc == 0, out
    rec = _rec(job)
    assert rec["fleet"]["target_workers"] == 8                                                # 4 NLRHA + 4 NSP directions
    po = rec["fleet"]["items"]["po"]
    assert po["width"] == 4
    starts = [e for e in rec["fleet"]["events"] if e["event"] == "start"]
    assert starts[0]["item"] == "po"                                                          # the longest item starts first
    run = json.loads((job / "snl_run.json").read_text())
    sup = (run["steps"].get("pushover") or {}).get("superseded")
    assert bool(sup and sup.get("discarded")) is discarded
    assert rec["rf12"]["decision"]["discard"] is discarded


def test_registry_per_type_caps():
    reg = SL.SlotRegistry()
    reg.hold("a", job="j", shape_key="hm", vcpu=8)
    reg.hold("b", job="j", shape_key="hm", vcpu=8)
    got = reg.type_refusal("hm")
    assert got == {"cap": 2, "held": 2}
    t = reg.types()
    assert t["hm"]["cap"] == 2 and t["hm"]["held"] == 2
    reg.release("a")
    assert reg.types()["hm"]["held"] == 1
    reg.hold("c", job="j", shape_key="hm")
    reg.hold("d", job="j", shape_key="hm")                                                    # above the recorded cap -> raised
    assert reg.types()["hm"]["cap"] == 3


# ------------------------------------------------------------------------------------------------ killed runner -----
def _kill_fleet_at_first_poll(job, fake_server, monkeypatch, argv):
    """The RF-23 kill emulation for a fleet run: the supervisor dies at its first poll; the VMs keep their items."""
    from test_rf23_offload_attach import _Killed, _dead_pid
    from offload_fakes import fake_vm
    from snl.offload import runner as RN, settings as S
    orig = fake_vm.FakeColab.exec_code

    def exec_code(self, session, code, **kw):
        if "# VM_POLL" in code:
            raise _Killed("supervisor killed (emulated)")
        return orig(self, session, code, **kw)
    with monkeypatch.context() as m:
        m.setattr(fake_vm.FakeColab, "exec_code", exec_code)
        m.setattr(RN, "stop_and_confirm", lambda *a, **k: {"stop_confirmed": False, "emulated_kill": True})
        m.setattr(F.Allocator, "close", lambda self, wait_s=0: None)
        try:
            OC.main(argv)
        except _Killed:
            pass
    dead = _dead_pid()
    reg = RN.Registry(job)
    d = reg.load()
    live = []
    for name, e in d["sessions"].items():
        if e.get("launched"):
            e.update(state="running", pid=dead)
            live.append(name)
    S.write_json(reg.path, d)
    pp = RN._progress_path(job)
    S.write_json(pp, dict(S.read_json(pp, {}), completed=None, pid=dead))
    assert live and all(n in fake_server.assigned for n in live)
    return sorted(live)


def test_recover_pulls_finished_fleet_items_and_stops_the_vm(fleet_env, fake_server, capsys, monkeypatch):
    job = fleet_env(n=3)
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0}
    argv = ["run", str(job), *PINS, *FAST, "--goal", "fastest", "--only", "nlrha", "--", "--n-records", "3"]
    live = _kill_fleet_at_first_poll(job, fake_server, monkeypatch, argv)
    time.sleep(1.0)                                                                           # the stub items finish on the VM
    rc = OC.main(["recover", str(job), "--retry-backoff-s", "0.1"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert sorted(p.name for p in (job / "nlrha" / "records").glob("*.pkl")) == ["r1.pkl", "r2.pkl", "r3.pkl"]
    assert "recovered into" in out and fake_server.assigned == {}
    assert all((job / "colab_offload" / "sessions" / n / "items").is_dir() for n in live)


def test_recover_leaves_running_fleet_items_then_attach_finishes(fleet_env, fake_server, capsys, monkeypatch):
    job = fleet_env(n=3)
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0}
    fake_server.extra_env = dict(fake_server.extra_env, STUB_SLEEP_ITEM_S="4")
    argv = ["run", str(job), *PINS, *FAST, "--goal", "fastest", "--only", "nlrha", "--", "--n-records", "3"]
    live = _kill_fleet_at_first_poll(job, fake_server, monkeypatch, argv)
    rc = OC.main(["recover", str(job), "--retry-backoff-s", "0.1"])
    out = capsys.readouterr().out
    assert rc == 6 and "still running" in out and all(n in fake_server.assigned for n in live)   # never stopped mid-item
    n_new = len([c for _, c in fake_server.calls if c.startswith("new")])
    rc = OC.main(["attach", str(job)])
    out = capsys.readouterr().out
    assert rc == 0, out
    news = [s for s, c in fake_server.calls if c.startswith("new")][n_new:]
    assert news == []                                                                         # the kept VM aggregates; nothing new
    rec = _rec(job)
    assert rec["status"] == "complete" and sorted(p.name for p in (job / "nlrha" / "records").glob("*.pkl")) == ["r1.pkl", "r2.pkl", "r3.pkl"]
    assert fake_server.assigned == {}


def test_stop_pulls_finished_fleet_items_and_stops(fleet_env, fake_server, capsys, monkeypatch):
    job = fleet_env(n=3)
    fake_server.type_caps = {"g4": 0, "v5e1": 0, "l4": 0}
    argv = ["run", str(job), *PINS, *FAST, "--goal", "fastest", "--only", "nlrha", "--", "--n-records", "3"]
    _kill_fleet_at_first_poll(job, fake_server, monkeypatch, argv)
    time.sleep(1.0)
    assert OC.main(["stop", str(job)]) == 0, capsys.readouterr().out
    assert fake_server.assigned == {} and len(list((job / "nlrha" / "records").glob("*.pkl"))) == 3


def test_sweep_finds_nested_loop_folders(tmp_path):
    from snl.offload import settings as S
    for rel in ("jobA", "jobB/loop2", "jobC/loops/l3"):
        d = tmp_path / rel / S.OFFLOAD_DIR
        d.mkdir(parents=True)
        (d / "sessions.json").write_text("{}")
    found = sorted(p.parent.parent.relative_to(tmp_path).as_posix() for p in S.find_offload_registries(tmp_path))
    assert found == ["jobA", "jobB/loop2", "jobC/loops/l3"]


# ------------------------------------------------------------------------------------------------ snl / nlrha items --
def test_snl_maps_fleet_item_env_to_nlrha_and_skips_the_sheet(tmp_path, monkeypatch):
    import test_rf11_rf12 as T
    from snl import cli
    job = T._snl_job(tmp_path)
    seen = []

    def fake_run(cmd, log, env=None, cwd=None):
        seen.append(list(cmd))
        return T._fake(job, True, "ACCEPTABLE", [])(cmd, log, env, cwd)
    monkeypatch.setattr(cli, "_run", fake_run)
    monkeypatch.setenv("SNL_NLRHA_ONLY_RECORDS", "3")
    monkeypatch.setenv("SNL_NLRHA_ONLY_PLACEMENTS", "+X")
    monkeypatch.setenv("SNL_NLRHA_COMPUTE_ONLY", "1")
    rc = cli.main(["run", job, "--only", "nlrha", "--no-criteria", "--parallel", "2"])
    assert rc == 0
    nl = next(c for c in seen if "nlrha" in c)
    i = nl.index("--only-records")
    assert nl[i + 1] == "3" and "--only-placements=+X" in nl and "--compute-only" in nl
    st = json.load(open(os.path.join(job, "snl_run.json")))
    assert st["fleet_item"]["compute_only"] is True
    assert not os.path.exists(os.path.join(job, "four_analyses.html")) or \
        os.path.getmtime(os.path.join(job, "four_analyses.html")) < os.path.getmtime(os.path.join(job, "snl_run.json"))


def test_nlrha_only_placements_validates_names():
    from nlrha import cli as NC
    pls = ["centre", "+X", "-X", "+Y", "-Y"]
    assert NC._only_placements(None, pls) is None and NC._only_placements("+X,-Y", pls) == ["+X", "-Y"]
    with pytest.raises(SystemExit):
        NC._only_placements("+Z", pls)
    with pytest.raises(SystemExit):
        NC._only_placements("+X", ["centre"])                                                 # this suite has no torsion placements


def test_nlrha_record_matches_reads_the_saved_key(tmp_path):
    import pickle
    from nlrha import cli as NC
    f = tmp_path / "r1.pkl"
    f.write_bytes(pickle.dumps({"key": {"a": 1}, "res": None}))
    assert NC._record_matches(str(f), {"a": 1}) and not NC._record_matches(str(f), {"a": 2})
    assert not NC._record_matches(str(tmp_path / "none.pkl"), {"a": 1})
    (tmp_path / "bad.pkl").write_bytes(b"not a pickle")
    assert not NC._record_matches(str(tmp_path / "bad.pkl"), {"a": 1})


# ------------------------------------------------------------------------------------------------ pins --------------
def test_abbreviated_pin_is_expanded_or_refused(tmp_path, monkeypatch):
    """Smoke finding: `git fetch --depth 1 origin <short sha>` fails on the VM (exit 128). Pins are expanded locally."""
    import subprocess
    from snl.offload import pins as P
    repo = tmp_path / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True).stdout.strip()
    g("init", "-q")
    (repo / "f.txt").write_text("x")
    g("add", "f.txt")
    g("-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", "c")
    full = g("rev-parse", "HEAD")
    assert P.full_sha("steltic_nonlinear", full[:9], repo=repo) == full
    assert P.full_sha("steltic", full, repo=None) == full                                     # already full: unchanged
    with pytest.raises(P.PinError, match="full 40-character sha"):
        P.full_sha("steltic", "abcdef1", repo=repo)
    monkeypatch.setenv("STELTIC_ENGINE_DIR", str(repo))
    job = tmp_path / "job"
    job.mkdir()
    got = P.resolve(job, ["steltic_nonlinear=" + full[:8], "steltic=" + full[:10]], need_steltic=True, code_repo=repo)
    assert got["steltic_nonlinear"]["sha"] == full and got["steltic"]["sha"] == full and got["steltic"]["given"] == full[:10]


@pytest.mark.parametrize("placement", ["-X", "-Y", "+X", "centre"])
def test_real_nlrha_parser_accepts_every_placement_from_snl(tmp_path, monkeypatch, placement):
    """Smoke finding: `--only-placements -X` is read by argparse as an option (exit 2). snl passes the '=' form; the
    command snl builds is parsed here by the real nlrha parser (the fake VM stub could not catch this)."""
    import test_rf11_rf12 as T
    from snl import cli
    from nlrha import cli as NC
    job = T._snl_job(tmp_path)
    seen = []

    def fake_run(cmd, log, env=None, cwd=None):
        seen.append(list(cmd))
        return T._fake(job, True, "ACCEPTABLE", [])(cmd, log, env, cwd)
    monkeypatch.setattr(cli, "_run", fake_run)
    monkeypatch.setenv("SNL_NLRHA_ONLY_RECORDS", "2")
    monkeypatch.setenv("SNL_NLRHA_ONLY_PLACEMENTS", placement)
    monkeypatch.setenv("SNL_NLRHA_COMPUTE_ONLY", "1")
    assert cli.main(["run", job, "--only", "nlrha", "--no-criteria", "--parallel", "1", "--time-limit-s", "150",
                     "--record-budget-s", "150"]) == 0
    nl = next(c for c in seen if "nlrha" in c)
    assert nl.count("--record-budget-s") == 1 and nl[nl.index("--record-budget-s") + 1] == "150.0"   # one flag; the time limit wins
    got = {}
    monkeypatch.setattr(NC, "cmd_run", lambda args: got.update(vars(args)))
    NC.main(nl[nl.index("nlrha") + 1:])
    assert got["only_placements"] == placement and got["only_records"] == "2" and got["compute_only"] is True


def test_dead_runner_unconfirmed_vm_still_holds_a_slot(tmp_path, monkeypatch):
    """S8: a VM left by a dead runner (never confirmed stopped) is counted as a slot holder until it is stopped or
    its entry is older than a Colab VM lifetime."""
    from test_rf23_offload_attach import _dead_pid
    from snl.offload import settings as S
    monkeypatch.setenv("SNL_JOBS", str(tmp_path))
    monkeypatch.delenv("SNL_OFFLOAD_SLOTS", raising=False)                                    # the $SNL_JOBS registry scans job folders
    now = S.utc_now()
    reg = {"sessions": {
        "left": {"endpoint": "ep-left", "state": "running", "pid": _dead_pid(), "host": "h", "updated": now, "shape_key": "hm"},
        "old": {"endpoint": "ep-old", "state": "running", "pid": _dead_pid(), "host": "h", "updated": "2026-01-01T00:00:00+00:00"},
        "done": {"endpoint": "ep-done", "state": "stop_confirmed", "updated": now}}}
    d = tmp_path / "jobX" / "loop2" / S.OFFLOAD_DIR
    d.mkdir(parents=True)
    (d / "sessions.json").write_text(json.dumps(reg))
    snap = SL.SlotRegistry().snapshot()
    assert snap["foreign_holders"] == ["left"] and snap["held"] == 1
