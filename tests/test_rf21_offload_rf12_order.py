"""RF-21 (Ex8): `snl offload run` tier 2 applies the RF-12 order, checked against the fake Colab (no network).

The order is:
- the NSP higher-mode pre-check runs on this computer;
- then the NLRHA shards and their aggregation;
- then the "po" VM, but only after the NLRHA verdict.

When higher modes are significant and the NLRHA is NOT ACCEPTABLE, the NSP is superseded (rule RF-12):
- no po VM is allocated when the pushover is the only other step;
- otherwise the po VM runs the remaining steps (the DDM).
In both cases the job's snl_run.json records the NSP as superseded and the sheet is rebuilt locally.

When higher modes are not significant, the earlier flow (po next to the shards) is kept.

Since RF-12 concurrent (2026-12-14) this order is the `--nsp-mode sequential` option; these tests pass it. The default
(concurrent) is tested in tests/test_rf_a_nsp_concurrent.py."""
import json
import os
import sys

from offload_fakes.helpers import PINS, fake_server, make_job, clean_offload_env, no_network  # noqa: F401
from snl.offload import cli as OC
from snl.offload import runner as RN

FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1"]
PT = ["--n-records", "4", "--nsp-mode", "sequential"]
ORIG_PRECHECK = RN.local_rf12_precheck                   # the real one (the offload fixtures replace it per test)


def _record(job):
    return json.loads((job / "colab_offload" / "offload_run_record.json").read_text())


def _setup(monkeypatch, significant, calls):
    pre = dict(status="significant" if significant else "not_significant", nlrha_first=significant,
               max_ratio=1.47 if significant else 1.12, axes={})
    monkeypatch.setattr(RN, "local_rf12_precheck", lambda job, plan, echo=print: calls.append(("precheck", list(plan["passthrough"]))) or dict(pre, where="local"))
    monkeypatch.setattr(RN, "rebuild_sheet", lambda job, echo=print: calls.append(("rebuild", str(job))) or {"ok": True, "rc": 0, "detail": "", "code": "test"})


def _roles(rec):
    return [s["role"] for s in rec["slices"]]


def test_nlrha_not_acceptable_supersedes_the_nsp_and_no_po_vm(tmp_path, capsys, fake_server, monkeypatch):
    calls = []
    _setup(monkeypatch, True, calls)
    fake_server.extra_env = {"STUB_NLRHA_VERDICT": "NOT ACCEPTABLE"}
    job = make_job(tmp_path)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", *PT])
    out = capsys.readouterr().out
    assert rc == 0, out
    rec = _record(job)
    assert "po" not in _roles(rec) and sorted(_roles(rec)) == ["agg", "n1", "n2"]      # the po VM was never allocated
    news = [sess for sess, c in fake_server.calls if c.startswith("new")]
    assert len(news) == 3 and not any("-po-" in sess for sess in news)
    assert calls[0] == ("precheck", PT) and ("rebuild", str(job)) in calls
    r = rec["rf12"]
    assert r["nlrha_first"] and r["decision"]["skip"] and r["po_allocated"] is False and r["po_steps"] == []
    run = json.loads((job / "snl_run.json").read_text())
    assert run["steps"]["pushover"]["superseded"]["rule"] == "RF-12"
    assert run["steps"]["pushover"]["superseded"]["text"] == "not run, superseded by the NLRHA failure"
    assert run["steps"]["nlrha"]["returncode"] == 0 and run["nsp_precheck_rf12"]["nlrha_first"]
    assert not (job / "pushover" / "pushover_package.json").exists()
    assert "no po VM is allocated" in out
    assert rec["status"] == "complete" and all(s["stop_confirmed"] for s in rec["slices"]) and fake_server.assigned == {}


def test_nlrha_not_acceptable_with_ddm_runs_only_the_ddm_on_po(tmp_path, capsys, fake_server, monkeypatch):
    calls = []
    _setup(monkeypatch, True, calls)
    fake_server.extra_env = {"STUB_NLRHA_VERDICT": "NOT ACCEPTABLE"}
    job = make_job(tmp_path)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "ddm", "--tier", "2", "--", *PT])
    out = capsys.readouterr().out
    assert rc == 0, out
    rec = _record(job)
    roles = _roles(rec)
    assert roles.index("po") > roles.index("agg")                                  # po only after the NLRHA verdict
    assert rec["rf12"]["po_steps"] == ["ddm"] and rec["rf12"]["po_allocated"]
    stub = json.loads((job / "stub_argv.json").read_text()) if (job / "stub_argv.json").exists() else []
    po_argv = [c["argv"] for c in stub if "ddm" in c["argv"]]
    assert all("pushover" not in a for a in po_argv)
    run = json.loads((job / "snl_run.json").read_text())
    assert run["steps"]["pushover"]["superseded"]["rule"] == "RF-12" and run["steps"]["ddm"]["returncode"] == 0
    assert [c for c in calls if c[0] == "rebuild"] == [("rebuild", str(job))]      # one local sheet rebuild
    assert rec["status"] == "complete" and fake_server.assigned == {}


def test_nlrha_acceptable_then_the_nsp_runs_after_it(tmp_path, capsys, fake_server, monkeypatch):
    calls = []
    _setup(monkeypatch, True, calls)
    fake_server.extra_env = {"STUB_NLRHA_VERDICT": "ACCEPTABLE"}
    job = make_job(tmp_path)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", *PT])
    out = capsys.readouterr().out
    assert rc == 0, out
    rec = _record(job)
    roles = _roles(rec)
    assert roles.index("po") > roles.index("agg") and rec["rf12"]["po_steps"] == ["pushover"]
    assert rec["rf12"]["decision"]["skip"] is False
    run = json.loads((job / "snl_run.json").read_text())
    assert run["steps"]["pushover"]["returncode"] == 0 and "superseded" not in run["steps"]["pushover"]
    assert json.loads((job / "pushover" / "pushover_package.json").read_text()) == {"stub": "pushover"}
    assert rec["status"] == "complete" and fake_server.assigned == {}


def test_not_significant_keeps_po_next_to_the_shards(tmp_path, capsys, fake_server, monkeypatch):
    calls = []
    _setup(monkeypatch, False, calls)
    fake_server.extra_env = {"STUB_NLRHA_VERDICT": "NOT ACCEPTABLE", "STUB_SLEEP_NLRHA_S": "3"}
    job = make_job(tmp_path)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", *PT])
    out = capsys.readouterr().out
    assert rc == 0, out
    rec = _record(job)
    assert rec["rf12"]["nlrha_first"] is False and "decision" not in rec["rf12"]
    agg = next(s for s in rec["slices"] if s["role"] == "agg")
    assert agg["po_outputs_included"] is True                                      # po ran beside the shards (earlier flow)
    run = json.loads((job / "snl_run.json").read_text())
    assert "superseded" not in run["steps"]["pushover"]


def test_tier1_leaves_rf12_to_the_remote_snl_run(tmp_path, capsys, fake_server, monkeypatch):
    calls = []
    _setup(monkeypatch, True, calls)
    job = make_job(tmp_path)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "1", "--", *PT])
    assert rc == 0, capsys.readouterr().out
    rec = _record(job)
    assert not any(c[0] == "precheck" for c in calls) and rec["rf12"]["applies"].startswith("tier 1")


def test_snl_run_precheck_only_writes_the_result_and_runs_nothing(tmp_path, monkeypatch):
    """`snl run --rf12-precheck-only` (what local_rf12_precheck calls): the pre-check JSON is written, no step runs and
    snl_run.json is not touched."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import test_rf11_rf12 as T
    from snl import cli
    job = T._snl_job(tmp_path); calls = []
    monkeypatch.setattr(cli, "_run", T._fake(job, True, "NOT ACCEPTABLE", calls))
    before = open(os.path.join(job, "snl_run.json"), "rb").read() if os.path.exists(os.path.join(job, "snl_run.json")) else None
    out = os.path.join(str(tmp_path), "pre.json")
    assert cli.main(["run", job, "--only", "pushover", "nlrha", "--no-criteria", "--rf12-precheck-only", out]) == 0
    pre = json.load(open(out))
    assert pre["nlrha_first"] and pre["order"][:2] == ["nlrha", "pushover"]
    assert calls == [calls[0]] and calls[0][-1] == "--precheck"                    # only the pre-check ran
    after = open(os.path.join(job, "snl_run.json"), "rb").read() if os.path.exists(os.path.join(job, "snl_run.json")) else None
    assert after == before


def test_local_precheck_command_and_fallback(tmp_path, monkeypatch):
    import subprocess
    job = make_job(tmp_path)
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        out = cmd[cmd.index("--rf12-precheck-only") + 1]
        json.dump(dict(status="significant", nlrha_first=True, max_ratio=1.4), open(out, "w"))
        return subprocess.CompletedProcess(cmd, 0, "ok", "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    pre = ORIG_PRECHECK(job, {"passthrough": PT})
    assert pre["nlrha_first"] and pre["where"] == "local" and pre["returncode"] == 0
    c = seen[0]
    assert c[1:4] == ["-m", "snl", "run"] and c[c.index("--only") + 1:c.index("--only") + 3] == ["pushover", "nlrha"]
    assert c[-2] == "--rf12-precheck-only" and all(x in c for x in PT)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 3, "", "boom"))
    bad = ORIG_PRECHECK(job, {"passthrough": PT})
    assert bad["status"] == "not_evaluated" and bad["nlrha_first"] is False and "rc 3" in bad["reason"]
