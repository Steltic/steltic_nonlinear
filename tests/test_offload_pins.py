"""snl.offload pins, constraints and the `snl offload` hook (kept from the removed consent test module, noblocks):
pins and clean-main provenance are unchanged."""
import json
import subprocess

import pytest

from offload_fakes.helpers import HR_SHA, SNL_SHA, clean_offload_env, make_job, no_network  # noqa: F401
from snl.offload import pins as P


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
