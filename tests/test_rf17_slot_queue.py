"""RF-17 (Ex8 route C attempt 3, 2026-12-12): a refused Colab allocation ("precondition failed") waits for a slot instead of
failing, and concurrent jobs share the account's session limit through one slot queue. Fake Colab; no network."""
import json
import os
import socket
import threading
import time

from offload_fakes.helpers import PINS, clean_offload_env, fake_server, make_job, no_network  # noqa: F401
from snl.offload import cli as OC
from snl.offload import runner as RN
from snl.offload import slots as SL

FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1", "--slot-poll-s", "0.2", "--alloc-backoff-s", "0.5",
        "--alloc-backoff-max-s", "1"]
REFUSAL = ("Allocation refused (precondition failed). This can mean too many active sessions, or a temporary usage or "
           "capacity limit for the requested runtime.")


def _record(job):
    return json.loads((job / "colab_offload" / "offload_run_record.json").read_text())


def _slots_file():
    return json.loads(open(os.environ["SNL_OFFLOAD_SLOTS"], encoding="utf-8").read())


def test_refusal_markers():
    assert SL.is_refusal(REFUSAL) and SL.is_refusal("ERROR: PRECONDITION FAILED")
    assert not SL.is_refusal("no high-mem capacity") and not SL.is_refusal("")


def test_refused_allocation_waits_and_then_runs(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    fake_server.session_limit = 1
    fake_server.foreign = {"other": "ep-other"}                  # another job's VM holds the only slot
    threading.Timer(2.5, lambda: fake_server.foreign.clear()).start()
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover"])
    out = capsys.readouterr().out
    assert rc == RN.RC_OK, out
    assert "refused (account session limit now 1, 1 active); retrying" in out
    sl = _record(job)["slices"][0]["slot"]
    assert sl["refusals"] >= 1 and sl["limit_detected"] == 1 and sl["wait_s"] > 0
    d = _slots_file()
    assert d["limit"] == 1 and d["limit_source"].startswith("refusal") and d["holders"] == {} and d["waiters"] == {}


def test_wait_cap_reached_fails_cleanly(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    fake_server.session_limit = 2
    fake_server.foreign = {"a": "ep-a", "b": "ep-b"}             # never freed
    t0 = time.time()
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "--alloc-wait-min", "0.05"])
    out = capsys.readouterr().out
    assert rc == RN.RC_ERROR, out
    assert time.time() - t0 < 60
    rec = _record(job)
    assert rec["status"] == "failed" and any("allocation wait cap" in w for w in rec["warnings"])
    assert fake_server.max_assigned == 0 and fake_server.refusals >= 1
    assert _slots_file()["limit"] == 2                           # detected from the refusal, not hard-coded
    assert _slots_file()["holders"] == {} and _slots_file()["waiters"] == {}


def test_zero_cap_fails_on_first_refusal(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    fake_server.session_limit = 3
    fake_server.foreign = {"a": "ep-a", "b": "ep-b", "c": "ep-c"}
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "--alloc-wait-min", "0"])
    capsys.readouterr()
    assert rc == RN.RC_ERROR and fake_server.refusals == 1
    assert _slots_file()["limit"] == 3


def test_limit_is_raised_when_an_allocation_succeeds_above_it(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    p = os.environ["SNL_OFFLOAD_SLOTS"]
    os.makedirs(os.path.dirname(p), exist_ok=True)
    reg = SL.SlotRegistry()
    reg._locked(lambda d: d.update(limit=1, limit_source="test"))
    reg._locked(lambda d: d["holders"].update(x={"session": "x", "pid": os.getpid(), "host": socket.gethostname()}))
    reg._locked(lambda d: d["holders"].update(y={"session": "y", "pid": os.getpid(), "host": socket.gethostname()}))
    reg.note_allocated("y")
    assert _slots_file()["limit"] == 2 and _slots_file()["limit_source"].startswith("allocation succeeded")


def test_two_concurrent_jobs_share_the_limit(tmp_path, capsys, fake_server):
    """Ex12 / Ex13: two tier-2 jobs (po + n1 + n2 + agg each) against a limit of 2 both complete; never more than 2 VMs."""
    fake_server.session_limit = 2
    jobs = [make_job(tmp_path, name) for name in ("job_x", "job_y")]
    rcs = {}

    def go(j):
        rcs[j.name] = OC.main(["run", str(j), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", "--n-records", "4"])

    ts = [threading.Thread(target=go, args=(j,)) for j in jobs]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=600)
    out = capsys.readouterr().out
    assert rcs == {"job_x": RN.RC_OK, "job_y": RN.RC_OK}, out
    assert fake_server.max_assigned <= 2
    for j in jobs:
        rec = _record(j)
        assert rec["status"] == "complete" and {s["role"] for s in rec["slices"]} == {"po", "n1", "n2", "agg"}
        assert rec["stop_confirmed_all"]
    d = _slots_file()
    assert d["limit"] == 2 and d["holders"] == {} and d["waiters"] == {}


def _preset_limit(n):
    p = os.environ["SNL_OFFLOAD_SLOTS"]
    os.makedirs(os.path.dirname(p), exist_ok=True)
    SL.SlotRegistry()._locked(lambda d: d.update(limit=n, limit_source="test preset"))


def test_auto_tier_falls_back_to_tier1_when_slots_are_short(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    _preset_limit(3)
    fake_server.foreign = {"a": "ep-a", "b": "ep-b"}             # 1 of 3 slots free
    fake_server.session_limit = 3
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "classic", "--tier2-member-threshold", "1",
                  "--", "--n-records", "2"])
    out = capsys.readouterr().out
    assert rc == RN.RC_OK, out
    rec = _record(job)
    assert rec["tier"] == "1" and "tier 1 because only 1 Colab slot(s) free of 3" in rec["tier_reason"]
    assert rec["slots"]["free_at_start"] == 1 and [s["role"] for s in rec["slices"]] == ["single"]


def test_explicit_tier2_with_one_slot_runs_its_vms_one_after_another(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    _preset_limit(1)
    fake_server.session_limit = 1
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", "--n-records", "4"])
    out = capsys.readouterr().out
    assert rc == RN.RC_OK, out
    rec = _record(job)
    assert rec["tier"] == "2" and "run sequentially" in rec["tier_reason"]
    assert fake_server.max_assigned == 1 and fake_server.refusals == 0
    assert {s["role"] for s in rec["slices"]} == {"po", "n1", "n2", "agg"}


def test_vms_of_runners_without_the_queue_count_as_holders(tmp_path, monkeypatch):
    """Per-job registries under $SNL_JOBS (an older runner, e.g. the Ex8 loop 1 runner) hold slots while their runner lives."""
    monkeypatch.delenv("SNL_OFFLOAD_SLOTS", raising=False)
    root = tmp_path / "jobs"
    monkeypatch.setenv("SNL_JOBS", str(root))
    me = {"pid": os.getpid(), "host": socket.gethostname()}
    sess = {"old-n1": dict(me, endpoint="ep1", state="running"),
            "old-po": dict(me, endpoint="ep2", state="stop_confirmed"),
            "old-dead": dict(endpoint="ep3", state="running", pid=2 ** 22 + 7, host=socket.gethostname()),
            "old-alloc": dict(me, state="allocating")}
    (root / "j1" / "colab_offload").mkdir(parents=True)
    (root / "j1" / "colab_offload" / "sessions.json").write_text(json.dumps({"sessions": sess}))
    reg = SL.SlotRegistry()
    assert reg.path == root / "_colab_offload" / "slots.json"
    snap = reg.snapshot()
    assert snap["foreign_holders"] == ["old-n1"] and snap["held"] == 1 and snap["limit"] is None
    reg._locked(lambda d: d.update(limit=2))
    assert reg.free_now() == 1 and reg.free_now(n_server=2) == 0


def test_dead_holders_are_pruned_and_slots_cli(tmp_path, capsys):
    p = os.environ["SNL_OFFLOAD_SLOTS"]
    os.makedirs(os.path.dirname(p), exist_ok=True)
    reg = SL.SlotRegistry()
    reg._locked(lambda d: d["holders"].update(z={"session": "z", "pid": 2 ** 22 + 7, "host": socket.gethostname()}))
    assert reg.snapshot()["held"] == 0
    assert OC.main(["slots"]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == p
