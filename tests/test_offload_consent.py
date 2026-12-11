"""snl.offload consent gate, kill switch and pins (items 2, 3): default OFF, bound to the bundle hash, never auto-granted."""
import json
import pathlib
import subprocess

import pytest

from offload_fakes.helpers import PINS, HR_SHA, SNL_SHA, fake_server, make_job, neutral_kill_switch, no_network  # noqa: F401
from snl.offload import cli as OC
from snl.offload import consent as CN
from snl.offload import pins as P


def _dry(job, capsys, extra=()):
    assert OC.main(["pack", str(job), "--dry-run", *PINS, *extra]) == 0
    out = capsys.readouterr().out
    sha = next(ln.split(":")[1].strip() for ln in out.splitlines() if "BUNDLE SHA-256" in ln)
    return sha, out


def test_dry_run_lists_everything_and_uploads_nothing(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    sha, out = _dry(job, capsys)
    assert len(sha) == 64
    for rel in ("cfg.py", "model_opensees.py", "design/calc_package.json", "hinge_params_collected.json"):
        assert rel in out
    assert "retrieval_log.md" in out and "never uploaded" in out and "overlays: none (default)" in out
    assert fake_server.calls == []
    assert not (job / "colab_offload" / "job_bundle.tar.gz").exists()
    assert json.loads((job / "colab_offload" / "pack_plan.json").read_text())["bundle_sha256"] == sha


def test_run_without_consent_refuses_and_contacts_nothing(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    assert OC.main(["run", str(job), *PINS]) == 3
    out = capsys.readouterr().out
    assert "no consent recorded" in out and "snl run" in out
    assert fake_server.calls == []


def test_consent_binds_to_hash(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    sha, _ = _dry(job, capsys)
    # a wrong hash is refused and nothing is recorded
    assert OC.main(["consent", str(job), *PINS, "--bundle-sha", "0" * 64, "--answer", "yes", "--user-said", "yes", "--relayed-by", "Admin"]) == 1
    assert not CN.path(job).exists()
    assert OC.main(["consent", str(job), *PINS, "--bundle-sha", sha, "--answer", "yes", "--user-said", "Yes, full job bundle", "--relayed-by", "Admin"]) == 0
    rec = json.loads(CN.path(job).read_text())
    assert rec["answer"] == "yes" and rec["bundle_sha256"] == sha and rec["user_said"] == "Yes, full job bundle"
    assert CN.check(job, sha)[0]
    # any change of the bundle voids it
    (job / "design" / "member_schedule.csv").write_text("tag,section\nm1,W14X99\n", encoding="utf-8")
    capsys.readouterr()
    assert OC.main(["run", str(job), *PINS]) == 3
    assert "bundle changed since the user consented" in capsys.readouterr().out
    assert fake_server.calls == []


def test_answer_no_and_missing_user_words(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    sha, _ = _dry(job, capsys)
    with pytest.raises(ValueError, match="user-said"):
        CN.record(job, bundle_sha=sha, answer="yes", user_said="  ", relayed_by="Admin", n_files=1)
    assert OC.main(["consent", str(job), *PINS, "--bundle-sha", sha, "--answer", "no", "--user-said", "no", "--relayed-by", "Admin"]) == 0
    capsys.readouterr()
    assert OC.main(["run", str(job), *PINS]) == 3
    assert "answered 'no'" in capsys.readouterr().out
    assert fake_server.calls == []


def test_run_options_are_part_of_the_consent(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    sha, _ = _dry(job, capsys)
    OC.main(["consent", str(job), *PINS, "--bundle-sha", sha, "--answer", "yes", "--user-said", "yes", "--relayed-by", "Admin"])
    capsys.readouterr()
    assert OC.main(["run", str(job), *PINS, "--", "--n-records", "5"]) == 3
    ov = tmp_path / "overlay_probe.py"
    ov.write_text("VALUE = 1\n", encoding="utf-8")
    assert OC.main(["run", str(job), *PINS, "--include-overlay", str(ov)]) == 3
    assert fake_server.calls == []


@pytest.mark.parametrize("how", ["env", "file"])
def test_kill_switch(tmp_path, capsys, fake_server, monkeypatch, how):
    job = make_job(tmp_path)
    sha, _ = _dry(job, capsys)
    OC.main(["consent", str(job), *PINS, "--bundle-sha", sha, "--answer", "yes", "--user-said", "yes", "--relayed-by", "Admin"])
    if how == "env":
        monkeypatch.setenv("SNL_OFFLOAD_DISABLED", "1")
    else:
        kf = tmp_path / "offload.disabled"
        kf.write_text("", encoding="utf-8")
        monkeypatch.setenv("SNL_OFFLOAD_KILL_FILE", str(kf))
    capsys.readouterr()
    assert OC.main(["run", str(job), *PINS]) == 5
    assert "disabled on this computer" in capsys.readouterr().out
    for cmd in (["preflight"], ["recover", str(job)], ["sweep"]):
        assert OC.main(cmd) == 5
    assert fake_server.calls == []
    assert OC.main(["status"]) == 0
    assert "DISABLED" in capsys.readouterr().out


def test_snl_cli_hook_routes_offload(tmp_path, capsys):
    from snl import cli as SC
    assert SC.main(["offload", "status"]) == 0
    assert '"offload"' in capsys.readouterr().out


# ----------------------------------------------------------------------------------------------- pins -----------
def test_recorded_pins_and_cli_precedence(tmp_path):
    job = make_job(tmp_path)
    (job / "JOB_RECORD.json").write_text(json.dumps({"repositories": {"steltic_nonlinear": "a" * 40, "steltic": {"commit": "b" * 40}}}))
    p = P.resolve(job, None, need_steltic=True)
    assert p["steltic_nonlinear"]["sha"] == "a" * 40 and p["steltic"]["sha"] == "b" * 40
    assert "JOB_RECORD.json" in p["steltic"]["source"]
    p = P.resolve(job, ["steltic=" + "c" * 40], need_steltic=True)
    assert p["steltic"] == {"sha": "c" * 40, "source": "cli", "url": "https://github.com/Steltic/steltic.git"}
    assert "steltic" not in P.resolve(job, None, need_steltic=False)
    with pytest.raises(P.PinError, match="name=<sha>"):
        P.resolve(job, ["other=" + "a" * 40], need_steltic=False)


def test_ddm_needs_a_steltic_pin(tmp_path):
    job = make_job(tmp_path)
    with pytest.raises(P.PinError, match="steltic"):
        P.resolve(job, ["steltic_nonlinear=" + SNL_SHA], need_steltic=True)


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


def test_local_pin_requires_clean_main(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "c1")
    (repo / "f.py").write_text("x = 1\n")
    _git(repo, "add", "f.py")
    _git(repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", "c2")
    with pytest.raises(P.PinError, match="not on origin/main"):
        P.local_code_pin(repo)
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    pin = P.local_code_pin(repo)
    assert len(pin["sha"]) == 40 and "clean" in pin["source"]
    (repo / "f.py").write_text("x = 2\n")
    with pytest.raises(P.PinError, match="local modifications"):
        P.local_code_pin(repo)


def test_constraints_file_pins_numeric_stack():
    c = P.constraints()
    pkgs = {ln.split("==")[0] for ln in c["text"].splitlines() if "==" in ln and not ln.startswith("#")}
    assert {"openseespy", "numpy", "scipy", "matplotlib"} <= pkgs
    assert len(c["sha256"]) == 64
