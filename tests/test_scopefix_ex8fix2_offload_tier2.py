"""Scope fix ex8fix2 items (2) and (3), against the fake Colab (no network).

(2) Tier 2 starts the aggregation VM as soon as both NLRHA shards have finished, without waiting for the "po" VM. On Ex8,
    a stuck pushover tail held a finished NLRHA suite unmerged for hours. When po finishes later, only its own step
    outputs are merged and the comparison sheet is rebuilt locally (snl report, render only, recorded).
(3) A run in which any VM errored or was stopped is "incomplete" (exit 6), never "complete". The steps that did finish
    are still merged and disclosed."""
import json

from offload_fakes.helpers import PINS, fake_server, make_job, neutral_kill_switch, no_network  # noqa: F401
from snl.offload import cli as OC
from snl.offload import runner as RN

FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1"]


def _consent(job, capsys, *run_opts, passthrough=()):
    pt = ["--", *passthrough] if passthrough else []
    assert OC.main(["pack", str(job), "--dry-run", *PINS, *run_opts, *pt]) == 0
    out = capsys.readouterr().out
    sha = next(ln.split(":")[1].strip() for ln in out.splitlines() if "BUNDLE SHA-256" in ln)
    assert OC.main(["consent", str(job), *PINS, *run_opts, "--bundle-sha", sha, "--answer", "yes",
                    "--user-said", "Yes, full job bundle", "--relayed-by", "Admin", *pt]) == 0
    capsys.readouterr()


def _record(job):
    return json.loads((job / "colab_offload" / "offload_run_record.json").read_text())


def test_aggregation_does_not_wait_for_a_slow_po_vm(tmp_path, capsys, fake_server, monkeypatch):
    calls = []
    monkeypatch.setattr(RN, "rebuild_sheet", lambda job, echo=print: calls.append(str(job)) or {"ok": True, "rc": 0, "detail": "", "code": "test"})
    job = make_job(tmp_path)
    pt = ["--n-records", "4"]
    _consent(job, capsys, "--only", "pushover", "nlrha", passthrough=pt)
    fake_server.extra_env = {"STUB_SLEEP_PUSHOVER_S": "8"}
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", *pt])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "aggregating now without waiting for the po VM" in out
    i_agg = out.index("aggregating now without waiting")
    po_stop = out.index("VM snl-job-a-po-")
    assert i_agg < po_stop                                       # the aggregation was started while po was still running
    rec = _record(job)
    agg = next(s for s in rec["slices"] if s["role"] == "agg")
    assert agg["po_outputs_included"] is False
    assert not any(f.startswith("pushover/") for f in agg["derived_files_uploaded"])
    assert agg["sheet_rebuilt_locally"]["ok"] is True and calls == [str(job)]
    # both results are in the job: the NLRHA from the aggregation, the pushover from po (own outputs only)
    assert json.loads((job / "nlrha" / "nlrha_package.json").read_text())["from"] == "resume-only"
    assert json.loads((job / "pushover" / "pushover_package.json").read_text()) == {"stub": "pushover"}
    po = next(s for s in rec["slices"] if s["role"] == "po")
    assert po["n_merged"] >= 1
    run = json.loads((job / "snl_run.json").read_text())
    assert set(run["steps"]) == {"pushover", "nlrha"}
    summ = json.loads((job / "snl_summary.json").read_text())
    assert summ["steps"] == ["nlrha"]                            # the po VM's summary (written without the NLRHA) did not replace it
    assert rec["status"] == "complete" and all(s["stop_confirmed"] for s in rec["slices"]) and fake_server.assigned == {}


def test_po_first_keeps_the_earlier_flow(tmp_path, capsys, fake_server, monkeypatch):
    calls = []
    monkeypatch.setattr(RN, "rebuild_sheet", lambda job, echo=print: calls.append(job) or {"ok": True})
    job = make_job(tmp_path)
    pt = ["--n-records", "4"]
    _consent(job, capsys, "--only", "pushover", "nlrha", passthrough=pt)
    fake_server.extra_env = {"STUB_SLEEP_NLRHA_S": "3"}
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", *pt])
    out = capsys.readouterr().out
    assert rc == 0, out
    agg = next(s for s in _record(job)["slices"] if s["role"] == "agg")
    assert agg["po_outputs_included"] is True and "pushover/pushover_package.json" in agg["derived_files_uploaded"]
    assert "sheet_rebuilt_locally" not in agg and calls == []
    assert "aggregating now without waiting" not in out


def test_failed_po_is_incomplete_but_the_nlrha_is_merged_and_disclosed(tmp_path, capsys, fake_server, monkeypatch):
    monkeypatch.setattr(RN, "rebuild_sheet", lambda job, echo=print: {"ok": True})
    job = make_job(tmp_path)
    pt = ["--n-records", "4"]
    _consent(job, capsys, "--only", "pushover", "nlrha", passthrough=pt)
    fake_server.extra_env = {"STUB_FAIL_PUSHOVER": "1", "STUB_SLEEP_PUSHOVER_S": "6"}
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", *pt])
    out = capsys.readouterr().out
    rec = _record(job)
    assert json.loads((job / "nlrha" / "nlrha_package.json").read_text())["from"] == "resume-only"
    assert not (job / "pushover" / "pushover_package.json").exists()
    # the po VM ran and returned rc 1: the run is not OK (remote step failed), and the NLRHA part is disclosed
    assert rc == RN.RC_REMOTE_FAILED, out
    assert rec["disclosed_in"]


def test_stopped_po_vm_makes_the_run_incomplete(tmp_path, capsys, fake_server, monkeypatch):
    """The Ex8 case: the po VM was stopped from outside (its poll then fails); before ex8fix2 the run said 'complete'."""
    monkeypatch.setattr(RN, "rebuild_sheet", lambda job, echo=print: {"ok": True})
    real = RN.run_slice

    def po_lost(ctx, role, session, *a, **k):
        if role == "po":
            rep = {"session": session, "role": role, "error": "ColabError: lost contact with %s (stopped from outside)" % session,
                   "stop_confirmed": True, "warnings": []}
            ctx.reports.append(rep)
            raise RuntimeError(rep["error"])
        return real(ctx, role, session, *a, **k)
    monkeypatch.setattr(RN, "run_slice", po_lost)
    job = make_job(tmp_path)
    pt = ["--n-records", "4"]
    _consent(job, capsys, "--only", "pushover", "nlrha", passthrough=pt)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", *pt])
    out = capsys.readouterr().out
    rec = _record(job)
    assert rc == RN.RC_INCOMPLETE, out
    assert rec["status"] == "incomplete" and any("INCOMPLETE" in w and "-po-" in w for w in rec["warnings"])
    assert json.loads((job / "nlrha" / "nlrha_package.json").read_text())["from"] == "resume-only"
    assert rec["disclosed_in"]                                   # the merged NLRHA still carries the offload disclosure
