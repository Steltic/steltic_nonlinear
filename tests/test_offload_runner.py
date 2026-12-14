"""snl.offload runner against a fake Colab (items 1, 5-9): pass-through, DDM block, tier-2 merge, stop confirmation,
no silent fallback, recover / sweep. The "VM" is a temp folder and `snl run` there is a stub; no network."""
import json
import os
import pathlib
import subprocess
import sys
import tarfile

import pytest

from offload_fakes.helpers import PINS, fake_server, make_job, clean_offload_env, no_network  # noqa: F401
from snl.offload import cli as OC
from snl.offload import colab as C
from snl.offload import runner as RN
from snl.offload import settings as S

FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1"]


def _preview(job, capsys, *run_opts, passthrough=()):
    """noblocks: the dry-run is an optional preview (no consent step); returns the bundle hash it shows."""
    pt = ["--", *passthrough] if passthrough else []
    assert OC.main(["pack", str(job), "--dry-run", *PINS, *run_opts, *pt]) == 0
    out = capsys.readouterr().out
    return next(ln.split(":")[1].strip() for ln in out.splitlines() if "BUNDLE SHA-256" in ln)


def _vm_calls(srv, session_part=""):
    return [c for s, c in srv.calls if session_part in s]


def _stub_calls(srv, role_part):
    for d in srv.root.iterdir():
        if role_part in d.name:
            p = next(d.glob("work/*/stub_argv.json"), None)
            if p:
                return json.loads(p.read_text())
    return None


def test_tier1_end_to_end(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    pt = ["--params", str(job / "params_job.json"), "--n-records", "3"]
    sha = _preview(job, capsys, passthrough=pt)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--tier", "1", "--", *pt])
    out = capsys.readouterr().out
    assert rc == 0, out
    # VM life cycle: high-mem asked, bootstrap, upload, launch, poll(s), download, stop
    calls = [c for _, c in fake_server.calls]
    assert calls[0] == "new --high-mem" and calls[1] == "exec bootstrap" and calls[-1] == "stop"
    assert fake_server.assigned == {}
    # what reached the VM: the package as it is (noblocks: no stripping), the pass-through params at the rewritten path;
    # files the run does not read (retrieval log, rag/) are simply not part of the bundle
    vm = next(fake_server.root.iterdir())
    with tarfile.open(vm / "job_bundle.tar.gz") as tf:
        names = set(tf.getnames())
        hp = tf.extractfile("hinge_params_collected.json").read()
    assert "offload_inputs/01_params_job.json" in names and "retrieval_log.md" not in names and not any(n.startswith("rag/") for n in names)
    assert hp == (job / "hinge_params_collected.json").read_bytes()          # staged byte for byte, quotes included
    stub = _stub_calls(fake_server, "snl-")[0]
    assert stub["--params"]["exists"] and '"verified": false' in stub["--params"]["text"]
    argv = stub["argv"]
    assert argv[argv.index("--only") + 1:argv.index("--only") + 4] == ["pushover", "nlrha", "ddm"]
    assert "--resume" in argv and "--steltic-engine" in argv and argv[argv.index("--parallel") + 1].isdigit()
    assert stub["PYTHONPATH"].split(os.pathsep)[0].endswith("guard")         # no overlay first on the path
    # outputs merged; DDM block merged through report_ddm.write_block (with its backup); inputs not overwritten
    assert json.loads((job / "pushover" / "pushover_package.json").read_text()) == {"stub": "pushover"}
    assert (job / "nlrha" / "records" / "r3.pkl").is_file()
    pkg = json.loads((job / "design" / "calc_package.json").read_text())
    assert pkg["ddm_analysis"]["verdict"] == "STUB PASS" and pkg["basis"] == {"R": 8}
    assert (job / "design" / "calc_package.json.pre_ddm.bak").is_file()
    assert not (job / "_changed_inputs").exists() and not (job / "remote_solver.log").exists()
    # disclosure in the outputs and the run record
    summ = json.loads((job / "snl_summary.json").read_text())
    assert summ["offload"]["overlays"] == "none" and summ["offload"]["stop_confirmed_all"] is True
    assert summ["offload"]["pins"]["steltic_nonlinear"].startswith("c86cb29")
    assert summ["offload"]["upload_scan"].startswith("none") and "stripped_fields" not in summ["offload"]
    assert 'id="snl-offload-banner"' in (job / "four_analyses.html").read_text()
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    assert rec["status"] == "complete" and rec["exit_code"] == 0 and rec["bundle_sha256"] == sha and rec["tier"] == "1"
    assert "consent" not in rec and rec["upload_scan"].startswith("none")
    assert rec["slices"][0]["vm_code"] == {"code": "fakecode", "opensees": "3.8.0.0"}
    assert rec["usage_before"]["balance_cu"] == 100.0
    reg = json.loads((job / "colab_offload" / "sessions.json").read_text())
    assert all(e["state"] == "stop_confirmed" for e in reg["sessions"].values())


def test_overlay_opt_in_reaches_pythonpath_and_is_disclosed(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    ov = tmp_path / "overlay_probe.py"
    ov.write_text("VALUE = 'overlay-on'\n", encoding="utf-8")
    _preview(job, capsys, "--only", "pushover", "--include-overlay", str(ov))
    assert OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "--include-overlay", str(ov)]) == 0
    stub = _stub_calls(fake_server, "snl-")[0]
    assert stub["overlay_probe"] == "overlay-on"
    assert "overlays" in stub["PYTHONPATH"].split(os.pathsep)[0]
    summ = json.loads((job / "snl_summary.json").read_text())
    assert summ["offload"]["overlays"][0]["source"] == str(ov.resolve())
    assert str(ov.resolve()) in (job / "four_analyses.html").read_text()
    # ex8-nl-r1 B-2: an HR package's cfg.py is executed through the HR engine in every step, so the steltic pin (and
    # --steltic-engine) is needed on the VM even without the DDM
    assert summ["offload"]["pins"]["steltic"] == PINS[3].split("=", 1)[1]


def test_no_silent_high_mem_fallback(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    _preview(job, capsys, "--only", "pushover")
    fake_server.fail_high_mem = True
    assert OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover"]) == RN.RC_ERROR
    assert "--allow-standard-shape" in capsys.readouterr().out
    assert [c for _, c in fake_server.calls] == ["new --high-mem"]
    # with the explicit flag the standard VM is used and disclosed
    assert OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "--allow-standard-shape"]) == 0
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    assert rec["slices"][0]["shape"] == "standard (fallback)"
    assert any("standard CPU VM used" in w for w in rec["warnings"])
    assert json.loads((job / "snl_summary.json").read_text())["offload"]["shapes"] == ["standard (fallback)"]


def test_unconfirmed_stop_is_a_warning_and_exit_4(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    _preview(job, capsys, "--only", "pushover")
    fake_server.stop_noop = True
    assert OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover"]) == RN.RC_STOP_UNCONFIRMED
    out = capsys.readouterr().out
    assert "WARNING: no stop confirmation" in out and "snl offload sweep" in out
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    assert rec["stop_confirmed_all"] is False and rec["slices"][0]["stop_confirmed"] is False
    fake_server.stop_noop = False
    fake_server.fail_listing = True
    _preview(job, capsys, "--only", "pushover")
    assert OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover"]) == RN.RC_STOP_UNCONFIRMED
    assert "could not be read" in capsys.readouterr().out


def test_failure_after_allocation_still_stops_and_is_recorded(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    _preview(job, capsys, "--only", "pushover")
    fake_server.fail_bootstrap = True
    assert OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover"]) == RN.RC_ERROR
    assert [c for _, c in fake_server.calls][-1] == "stop" and fake_server.assigned == {}
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    assert rec["status"] == "failed" and rec["slices"][0]["stop_confirmed"] is True
    assert "bootstrap failed" in rec["slices"][0]["error"] and rec["disclosed_in"] == []
    assert not (job / "snl_summary.json").exists()


def test_tier2_shards_then_remote_resume_only_aggregation(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    pt = ["--n-records", "4"]
    _preview(job, capsys, "--only", "pushover", "nlrha", passthrough=pt)
    fake_server.extra_env = {"STUB_SLEEP_NLRHA_S": "3"}       # ex8fix2: po finishes first -> the earlier flow (po files to the aggregation)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "nlrha", "--tier", "2", "--", *pt])
    out = capsys.readouterr().out
    assert rc == 0, out
    n1, n2, agg = _stub_calls(fake_server, "-n1-")[0], _stub_calls(fake_server, "-n2-")[0], _stub_calls(fake_server, "-agg-")[-1]
    assert n1["SNL_NLRHA_ONLY_RECORDS"] == "1,2" and n2["SNL_NLRHA_ONLY_RECORDS"] == "3,4"
    assert agg["NLRHA_RESUME_ONLY"] == "1" and agg["SNL_NLRHA_ONLY_RECORDS"] is None
    assert "--resume" in agg["argv"]
    nl = json.loads((job / "nlrha" / "nlrha_package.json").read_text())
    assert nl == {"stub": "nlrha", "n_records": 4, "from": "resume-only"}
    assert json.loads((job / "pushover" / "pushover_package.json").read_text()) == {"stub": "pushover"}
    run = json.loads((job / "snl_run.json").read_text())
    assert set(run["steps"]) == {"pushover", "nlrha"}
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    assert rec["tier"] == "2" and sorted(s["role"] for s in rec["slices"]) == ["agg", "n1", "n2", "po"]
    assert all(s["stop_confirmed"] for s in rec["slices"]) and fake_server.assigned == {}
    agg_slice = next(s for s in rec["slices"] if s["role"] == "agg")
    assert {"nlrha/records/r1.pkl", "nlrha/records/r4.pkl", "pushover/pushover_package.json"} <= set(agg_slice["derived_files_uploaded"])


def test_tier2_failed_shard_no_aggregation_no_merge(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    pt = ["--n-records", "4"]
    _preview(job, capsys, "--only", "nlrha", passthrough=pt)
    fake_server.extra_env = {"STUB_FAIL_SHARD": "3,4"}
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "2", "--", *pt])
    out = capsys.readouterr().out
    assert rc == RN.RC_INCOMPLETE, out
    assert "did not finish cleanly" in out
    assert not any("-agg-" in s for s, _ in fake_server.calls)
    assert not (job / "nlrha" / "nlrha_package.json").exists() and not (job / "nlrha" / "records").exists()
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    assert rec["status"] == "incomplete" and rec["disclosed_in"] == []
    assert fake_server.assigned == {}


def test_resume_uploads_local_checkpoints(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    (job / "nlrha" / "records").mkdir(parents=True)
    import pickle
    (job / "nlrha" / "records" / "r1.pkl").write_bytes(pickle.dumps({"key": {"record": 1}, "result": {}}))
    _preview(job, capsys, "--only", "nlrha", passthrough=["--n-records", "2"])
    assert OC.main(["run", str(job), *PINS, *FAST, "--tier", "1", "--only", "nlrha", "--", "--n-records", "2"]) == 0
    vm = next(fake_server.root.iterdir())
    with tarfile.open(vm / "job_bundle.tar.gz") as tf:
        assert "nlrha/records/r1.pkl" in tf.getnames()
    plan = json.loads((job / "colab_offload" / "job_bundle_manifest.json").read_text())
    assert any(f["rel"] == "nlrha/records/r1.pkl" and f["kind"] == "checkpoint" for f in plan["files"])
    # the record the run rewrote came back as a run output, not as a stray changed input
    assert pickle.loads((job / "nlrha" / "records" / "r1.pkl").read_bytes())["result"] == {"drift": 0.01}


def _registry_entry(job, session, endpoint, state="allocated"):
    cfg = S.offload_dir(job) / "sessions" / session / "colab_config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    RN.Registry(job).update(session, role="single", state=state, config=str(cfg), endpoint=endpoint, pid=2 ** 22 + 12345)


def test_recover_stops_orphan_and_sweep_lists_unknown(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    fake_server.assigned = {"snl-job-a-1": "ep-snl-job-a-1", "someone-else": "ep-foreign"}
    _registry_entry(job, "snl-job-a-1", "ep-snl-job-a-1")
    # sweep without --stop lists only
    assert OC.main(["sweep", "--job", str(job)]) == 0
    out = capsys.readouterr().out
    assert "runner gone" in out and "ep-foreign: not started by snl offload" in out
    assert len(fake_server.assigned) == 2
    # sweep --stop stops the orphan only, never the unknown assignment
    assert OC.main(["sweep", "--job", str(job), "--stop"]) == 0
    assert fake_server.assigned == {"someone-else": "ep-foreign"}
    # recover: an orphan that cannot be confirmed stopped
    fake_server.assigned["snl-job-a-2"] = "ep-snl-job-a-2"
    _registry_entry(job, "snl-job-a-2", "ep-snl-job-a-2")
    fake_server.stop_noop = True
    assert OC.main(["recover", str(job), "--stop-only"]) == RN.RC_STOP_UNCONFIRMED
    fake_server.stop_noop = False
    assert OC.main(["recover", str(job), "--stop-only"]) == 0
    reg = RN.Registry(job).load()["sessions"]
    assert reg["snl-job-a-2"]["state"] == "stop_confirmed" and "ep-snl-job-a-2" not in fake_server.assigned.values()


def test_recover_leaves_a_live_runner_alone(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    fake_server.assigned = {"snl-live": "ep-live"}
    cfg = S.offload_dir(job) / "sessions" / "snl-live" / "colab_config.json"
    RN.Registry(job).update("snl-live", role="single", state="running", config=str(cfg), endpoint="ep-live")   # pid = this process
    assert OC.main(["recover", str(job)]) == 0
    assert "still alive here" in capsys.readouterr().out and fake_server.assigned == {"snl-live": "ep-live"}


# ------------------------------------------------------------------------------- ColabCLI wrapper (fake exe) -----
FAKE_EXE = pathlib.Path(__file__).resolve().parent / "offload_fakes" / "fake_colab_cli.py"


def _cli(tmp_path, monkeypatch, mode="sessions"):
    log = tmp_path / "colab_argv.jsonl"
    monkeypatch.setenv("FAKE_COLAB_LOG", str(log))
    monkeypatch.setenv("FAKE_COLAB_MODE", mode)
    return C.ColabCLI(cmd=[sys.executable, str(FAKE_EXE)], config=tmp_path / "cfg" / "s.json"), log


def test_wrapper_parses_sessions_and_passes_config(tmp_path, monkeypatch):
    cli, log = _cli(tmp_path, monkeypatch)
    a = cli.assignments()
    assert a == [{"name": "snl-job-a-1234", "endpoint": "ep-abc"}, {"name": "?", "endpoint": "ep-foreign"}]
    argv = json.loads(log.read_text().splitlines()[-1])
    assert argv[:3] == ["--auth=oauth2", "--config", str(tmp_path / "cfg" / "s.json")] and argv[-1] == "sessions"
    assert C.parse_usage(cli.usage()) == {"balance_cu": 99.5, "rate_cu_per_hr": 0.26}


def test_wrapper_empty_listing_and_failures(tmp_path, monkeypatch):
    cli, _ = _cli(tmp_path, monkeypatch, "empty")
    assert cli.assignments() == []
    cli, _ = _cli(tmp_path, monkeypatch, "fail")
    assert cli.assignments() is None
    with pytest.raises(C.ColabError, match="boom"):
        cli.invoke(["whoami"])


def test_wrapper_never_answers_a_prompt(tmp_path, monkeypatch):
    cli, _ = _cli(tmp_path, monkeypatch, "prompt")
    cp = cli.invoke(["whoami"], check=False, timeout=60)
    assert cp.returncode == 2 and "no terminal input" in cp.stderr


def test_resolve_cmd_has_no_hard_coded_path(tmp_path, monkeypatch):
    monkeypatch.delenv("COLAB_EXE", raising=False)
    monkeypatch.setattr(C.shutil, "which", lambda name: None)
    with pytest.raises(C.ColabError, match="uv tool install google-colab-cli"):
        C.resolve_cmd()
    monkeypatch.setenv("COLAB_EXE", str(tmp_path / "missing.exe"))
    with pytest.raises(C.ColabError, match="does not exist"):
        C.resolve_cmd()
    exe = tmp_path / "colab.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv("COLAB_EXE", str(exe))
    assert C.resolve_cmd() == [str(exe)]


def test_no_user_specific_paths_in_the_package():
    root = pathlib.Path(RN.__file__).resolve().parent
    for p in root.glob("*.py"):
        t = p.read_text(encoding="utf-8").lower()
        for bad in ("c:\\usa_nl", "c:/usa_nl", "mikea", "antigravity", "gemini", "bypasssandbox", "ai ultra"):
            assert bad not in t, (p.name, bad)


# ------------------------------------------------------------------------------- NLRHA resume key / resume-only ---
def test_record_key_carries_code_and_opensees(tmp_path):
    from types import SimpleNamespace
    from nlrha import cli as NC
    from nlrha import code_fingerprint as CF
    args = SimpleNamespace(params=None, package=str(tmp_path), dt=0.01, integrator="hht", xi=0.025, free_vib=0.0)
    k = NC._record_key(args, {"id": "R1", "sf": 1.0})
    assert k["code"] == CF.fingerprint() and len(k["code"]) == 16 and k["opensees"] == CF.opensees_version()


def test_resume_only_refuses_to_compute(tmp_path, monkeypatch):
    from nlrha import cli as NC
    rd = str(tmp_path / "records")
    keys = [{"record": 1}, {"record": 2}]
    NC._save_record(NC._record_file(rd, 1), keys[0], {"record": "R1", "status": "completed"})
    ran = []
    monkeypatch.setenv("NLRHA_RESUME_ONLY", "1")
    with pytest.raises(SystemExit, match="NLRHA_RESUME_ONLY: 1 of 2 record"):
        NC._run_suite([("a",), ("b",)], [("R1", "R1"), ("R2", "R2")], 0, 0, 1, rec_dir=rd, idx=[1, 2], keys=keys, resume=True,
                      worker=lambda j: ran.append(j))
    assert ran == []
    NC._save_record(NC._record_file(rd, 2), keys[1], {"record": "R2", "status": "completed"})
    res, early = NC._run_suite([("a",), ("b",)], [("R1", "R1"), ("R2", "R2")], 0, 0, 1, rec_dir=rd, idx=[1, 2], keys=keys,
                               resume=True, worker=lambda j: ran.append(j))
    assert [r["record"] for r in res] == ["R1", "R2"] and ran == [] and early is None


def test_snl_run_passes_shard_selection(monkeypatch):
    src = (pathlib.Path(RN.__file__).resolve().parents[1] / "cli.py").read_text(encoding="utf-8")
    assert 'os.environ.get("SNL_NLRHA_ONLY_RECORDS")' in src and '"--only-records"' in src


def test_fake_vm_subprocesses_have_no_network(tmp_path, fake_server):
    from offload_fakes import fake_vm
    fake_server.assigned["s"] = "ep-s"
    cp = fake_vm.FakeColab().exec_code("s", "import socket\ntry:\n    socket.create_connection(('example.invalid', 80), 1)\n"
                                       "    print('NET OPEN')\nexcept OSError as ex:\n    print('NET BLOCKED', ex)\n")
    assert "NET BLOCKED" in cp.stdout and "network access is blocked" in cp.stdout
