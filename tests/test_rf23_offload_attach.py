"""RF-23 (Ex8 loop 2, 2026-12-12): memguard killed the local `snl offload run` supervisor for system-wide memory pressure
it did not cause. Two tier-2 VMs kept running with no supervisor. Tested against the fake Colab (no network):

(a) `snl offload attach <job> [--session S]` re-attaches to the launched VMs from the session registry. It resumes the
    poll, checkpoint sync and results download, then finishes the run normally (merge, stop and confirm).
(b) `snl offload recover` never stops a VM because a poll failed or a websocket dropped. It retries with backoff and
    stops only a VM that it has confirmed is finished or idle (never launched), or one the user passes `--stop-only` for.
(c) After an abrupt kill, re-running `snl offload run` with the same arguments attaches instead of allocating new VMs.
    With other inputs it refuses, and it never starts a second supervisor beside a live one.

A kill is emulated: the first poll raises a BaseException that nothing catches, and partial pulls and stops are
disabled during that run. The state is then made identical to what an abrupt kill leaves behind: the VM is still
assigned with its solver running, the registry entry says "running" with the runner's pid gone, and the run's progress
record is not completed."""
import json
import subprocess
import sys

import pytest

from offload_fakes.helpers import PINS, fake_server, make_job, clean_offload_env, no_network  # noqa: F401
from snl.offload import cli as OC
from snl.offload import runner as RN
from snl.offload import settings as S

FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1", "--retry-backoff-s", "0.05", "--retry-backoff-max-s", "0.2"]
PT = ["--n-records", "4"]


class _Killed(BaseException):
    pass


def _dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def _kill_during_poll(job, fake_server, monkeypatch, argv):
    """Run `snl offload run argv` and 'kill' the supervisor at its first poll; leave the state an abrupt kill leaves."""
    from offload_fakes import fake_vm
    orig = fake_vm.FakeColab.exec_code

    def exec_code(self, session, code, **kw):
        if "# VM_POLL" in code:
            raise _Killed("supervisor killed (emulated)")
        return orig(self, session, code, **kw)
    with monkeypatch.context() as m:
        m.setattr(fake_vm.FakeColab, "exec_code", exec_code)
        m.setattr(RN, "stop_and_confirm", lambda *a, **k: {})
        m.setattr(RN, "pull_partial", lambda *a, **k: {})
        try:
            OC.main(argv)
        except _Killed:
            pass
    dead = _dead_pid()
    reg = RN.Registry(job)
    d = reg.load()
    launched = []
    for name, e in d["sessions"].items():
        if e.get("launched"):
            e.update(state="running", pid=dead)
            e.pop("error", None)
            launched.append(name)
    S.write_json(reg.path, d)
    pp = RN._progress_path(job)
    S.write_json(pp, dict(S.read_json(pp, {}), completed=None, pid=dead))
    assert launched and all(n in fake_server.assigned for n in launched)
    return sorted(launched)


def _record(job):
    return json.loads((job / "colab_offload" / "offload_run_record.json").read_text())


def _news(fake_server):
    return [s for s, c in fake_server.calls if c.startswith("new")]


def test_rerun_with_the_same_arguments_attaches_instead_of_allocating(tmp_path, capsys, fake_server, monkeypatch):
    job = make_job(tmp_path)
    fake_server.extra_env = {"STUB_SLEEP_NLRHA_S": "2"}
    argv = ["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "1", "--", *PT]
    live = _kill_during_poll(job, fake_server, monkeypatch, argv)
    n_new = len(_news(fake_server))
    rc = OC.main(argv)
    out = capsys.readouterr().out
    assert rc == 0, out
    assert len(_news(fake_server)) == n_new                                   # no new VM
    assert "re-attaching to %s" % live[0] in out
    rec = _record(job)
    assert rec["attached"] == live and rec["status"] == "complete" and rec["slices"][0]["stop_confirmed"]
    assert json.loads((job / "nlrha" / "nlrha_package.json").read_text())["stub"] == "nlrha"
    assert fake_server.assigned == {}
    prog = json.loads((job / "colab_offload" / RN.PROGRESS_NAME).read_text())
    assert prog["completed"] == "complete" and prog["attaches"][-1]["sessions"] == live
    # a further run is a NEW run (nothing left to attach): it allocates
    assert OC.main(argv) == 0 and len(_news(fake_server)) == n_new + 1


def test_attach_command_finishes_a_killed_tier2_run(tmp_path, capsys, fake_server, monkeypatch):
    job = make_job(tmp_path)
    fake_server.extra_env = {"STUB_SLEEP_NLRHA_S": "2"}
    argv = ["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "2", "--", *PT]
    live = _kill_during_poll(job, fake_server, monkeypatch, argv)
    assert {n.split("-")[-2] for n in live} == {"n1", "n2"}
    before = _news(fake_server)
    rc = OC.main(["attach", str(job)])
    out = capsys.readouterr().out
    assert rc == 0, out
    new = _news(fake_server)[len(before):]
    assert len(new) == 1 and "-agg-" in new[0]                                # only the aggregation VM is new
    rec = _record(job)
    assert sorted(rec["attached"]) == live and rec["status"] == "complete"
    assert json.loads((job / "nlrha" / "nlrha_package.json").read_text())["from"] == "resume-only"
    assert fake_server.assigned == {} and all(s.get("stop_confirmed") for s in rec["slices"])


def test_attach_with_nothing_live_does_not_start_a_run(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    assert OC.main(["attach", str(job)]) == RN.RC_ERROR                       # no run recorded
    assert OC.main(["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "1", "--", *PT]) == 0
    n = len(_news(fake_server))
    assert OC.main(["attach", str(job)]) == RN.RC_OK
    assert "nothing to attach" in capsys.readouterr().out and len(_news(fake_server)) == n


def test_rerun_with_other_inputs_refuses_and_leaves_the_vm(tmp_path, capsys, fake_server, monkeypatch):
    job = make_job(tmp_path)
    fake_server.extra_env = {"STUB_SLEEP_NLRHA_S": "2"}
    argv = ["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "1", "--", *PT]
    live = _kill_during_poll(job, fake_server, monkeypatch, argv)
    (job / "cfg.py").write_text("STORIES = 3\n", encoding="utf-8")
    n = len(_news(fake_server))
    assert OC.main(argv) == RN.RC_ERROR
    assert "OTHER inputs" in capsys.readouterr().out
    assert len(_news(fake_server)) == n and live[0] in fake_server.assigned
    RN.stop(job, type("O", (), {"auth": "oauth2", "session": None})())


def test_never_a_second_supervisor_beside_a_live_one(tmp_path, capsys, fake_server, monkeypatch):
    job = make_job(tmp_path)
    fake_server.extra_env = {"STUB_SLEEP_NLRHA_S": "2"}
    argv = ["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "1", "--", *PT]
    live = _kill_during_poll(job, fake_server, monkeypatch, argv)
    runner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        reg = RN.Registry(job)
        reg.update(live[0], pid=runner.pid)
        n = len(_news(fake_server))
        assert OC.main(argv) == RN.RC_ERROR and OC.main(["attach", str(job)]) == RN.RC_ERROR
        assert "still supervised by a live runner" in capsys.readouterr().out and len(_news(fake_server)) == n
    finally:
        runner.kill()
        runner.wait()
    assert OC.main(["attach", str(job)]) == 0 and fake_server.assigned == {}


def test_transient_poll_failures_are_retried(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    fake_server.fail_poll = 3
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "1", "--", *PT])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "retrying in" in out and "the VM is not stopped" in out and fake_server.assigned == {}


def test_lost_contact_leaves_the_vm_running_then_attach_finishes(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    fake_server.fail_poll = -1
    rc = OC.main(["run", str(job), *PINS, *FAST, "--lost-contact-min", "0.005", "--only", "nlrha", "--tier", "1", "--", *PT])
    out = capsys.readouterr().out
    assert rc == RN.RC_INCOMPLETE, out
    rec = _record(job)
    sess = rec["left_running"]
    assert len(sess) == 1 and sess[0] in fake_server.assigned                 # never stopped because a poll failed
    assert not any(c == "stop" for s, c in fake_server.calls if s == sess[0])
    e = RN.Registry(job).load()["sessions"][sess[0]]
    assert e["state"] == "running" and e["pid"] is None
    assert any("LEFT RUNNING" in w and "snl offload attach" in w for w in rec["warnings"])
    fake_server.fail_poll = 0
    assert OC.main(["attach", str(job)]) == 0
    assert fake_server.assigned == {} and _record(job)["attached"] == sess
    assert json.loads((job / "nlrha" / "nlrha_package.json").read_text())["stub"] == "nlrha"


def test_recover_never_stops_an_unreachable_vm(tmp_path, capsys, fake_server, monkeypatch):
    job = make_job(tmp_path)
    argv = ["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "1", "--", *PT]
    live = _kill_during_poll(job, fake_server, monkeypatch, argv)
    fake_server.fail_poll = -1
    rc = OC.main(["recover", str(job), "--poll-attempts", "3", "--retry-backoff-s", "0.05"])
    out = capsys.readouterr().out
    assert rc == RN.RC_INCOMPLETE and "LEFT RUNNING, not stopped" in out
    assert live[0] in fake_server.assigned and not any(c == "stop" for s, c in fake_server.calls if s == live[0])
    assert RN.Registry(job).load()["sessions"][live[0]]["state"] == "running"
    # reachable again and finished: results downloaded, then stopped
    fake_server.fail_poll = 0
    import time
    time.sleep(1.0)
    assert OC.main(["recover", str(job), "--poll-attempts", "3", "--retry-backoff-s", "0.05"]) == 0
    e = RN.Registry(job).load()["sessions"][live[0]]
    assert e["state"] == "stop_confirmed" and e["remote_returncode"] == 0 and fake_server.assigned == {}
    assert (job / "colab_offload" / "sessions" / live[0] / "results").is_dir()


def test_recover_leaves_a_running_solver_and_stops_an_idle_vm(tmp_path, capsys, fake_server, monkeypatch):
    job = make_job(tmp_path)
    fake_server.extra_env = {"STUB_SLEEP_NLRHA_S": "20"}
    argv = ["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "1", "--", *PT]
    live = _kill_during_poll(job, fake_server, monkeypatch, argv)
    # an idle VM of this job that was never launched (allocated, runner gone)
    from offload_fakes import fake_vm
    sdir = job / "colab_offload" / "sessions" / "snl-idle"
    fake_vm.FakeColab(config=sdir / "colab_config.json").new("snl-idle")
    RN.Registry(job).update("snl-idle", state="allocated", config=str(sdir / "colab_config.json"), endpoint="ep-snl-idle", pid=_dead_pid())
    rc = OC.main(["recover", str(job), "--poll-attempts", "2", "--retry-backoff-s", "0.05"])
    out = capsys.readouterr().out
    assert rc == RN.RC_INCOMPLETE and "still running on the VM; not stopped" in out
    assert live[0] in fake_server.assigned and "snl-idle" not in fake_server.assigned
    # the user's explicit --stop-only stops the live one (partial results pulled first)
    assert OC.main(["recover", str(job), "--stop-only"]) == RN.RC_INCOMPLETE
    assert fake_server.assigned == {}


def test_attach_one_session(tmp_path, capsys, fake_server, monkeypatch):
    job = make_job(tmp_path)
    fake_server.extra_env = {"STUB_SLEEP_NLRHA_S": "2"}
    argv = ["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "1", "--", *PT]
    live = _kill_during_poll(job, fake_server, monkeypatch, argv)
    rc = OC.main(["attach", str(job), "--session", live[0]])
    out = capsys.readouterr().out
    assert rc == 0, out
    e = RN.Registry(job).load()["sessions"][live[0]]
    assert e["state"] == "stop_confirmed" and fake_server.assigned == {}
    assert json.loads((job / "nlrha" / "nlrha_package.json").read_text())["stub"] == "nlrha"   # single VM: merged


def test_poll_backoff_unit():
    class Cli:
        def __init__(self, fails, listed=True):
            self.fails, self.n, self.listed = fails, 0, listed

        def exec_code(self, session, code, timeout=None):
            self.n += 1
            if self.n <= self.fails:
                raise RuntimeError("drop")
            return subprocess.CompletedProcess([], 0, 'POLL_STATUS:{"alive": true}\n', "")

        def assignments(self):
            return [{"name": "s", "endpoint": "ep"}] if self.listed else []
    c = Cli(2)
    assert RN.poll_with_backoff(c, "s", "x", 1, echo=lambda *_: None, backoff_s=0.01)["alive"] and c.n == 3
    with pytest.raises(RN.LostContact):
        RN.poll_with_backoff(Cli(99), "s", "x", 1, echo=lambda *_: None, backoff_s=0.01, max_attempts=3)
    with pytest.raises(RN.VMGone):                                            # gone from `colab sessions`: no waiting
        RN.poll_with_backoff(Cli(99, listed=False), "s", "x", 1, echo=lambda *_: None, backoff_s=10)
