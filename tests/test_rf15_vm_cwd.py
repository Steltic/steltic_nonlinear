"""RF-15 (Ex8 route C, 2026-12-12): the VM solver must not run with the job folder as its working directory.

With the job folder as cwd, `python -m nlrha` saw the uploaded <job>/nlrha/records first on sys.path and imported
`nlrha` as an empty namespace package (nlrha.__file__ None), so the record-key code fingerprint raised TypeError in
every resume / aggregation run. Fake Colab; no network."""
import json
import os
import pathlib
import pickle
import subprocess
import sys

from offload_fakes.helpers import PINS, clean_offload_env, fake_server, make_job, no_network  # noqa: F401
from snl.offload import cli as OC
from snl.offload import remote as R
from snl.offload import runner as RN

FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1"]


def test_launch_cwd_is_not_the_job_folder(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    (job / "nlrha" / "records").mkdir(parents=True)
    (job / "nlrha" / "records" / "r1.pkl").write_bytes(pickle.dumps({"key": {}, "result": {}}))
    assert OC.main(["run", str(job), *PINS, *FAST, "--only", "nlrha", "--resume-only", "--", "--n-records", "1"]) == RN.RC_OK
    capsys.readouterr()
    vm = next(fake_server.root.iterdir())
    stub = json.loads(next(vm.glob("work/*/stub_argv.json")).read_text())[0]
    job_dir = next(vm.glob("work/*"))
    assert pathlib.Path(stub["cwd"]).resolve() != job_dir.resolve()
    assert pathlib.Path(stub["cwd"]).name == "snl_run_cwd" and not any(pathlib.Path(stub["cwd"]).iterdir())
    meta = json.loads((job_dir / "remote_proc.json").read_text())
    assert meta["cwd"].endswith("snl_run_cwd")


def test_job_folder_as_cwd_would_shadow_a_package(tmp_path):
    """The mechanism itself: a data folder named like a package in the cwd shadows it for `python -m`-style runs."""
    (tmp_path / "pkgx_shadow" / "records").mkdir(parents=True)
    code = "import pkgx_shadow; print(pkgx_shadow.__file__)"
    cp = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True)
    assert cp.stdout.strip() == "None"                         # namespace package from the data folder
    assert "run_cwd = os.path.join(" in R.launch_script("j", ["x"], {}, []) and "cwd=job_dir" not in R.launch_script("j", ["x"], {}, [])


def test_rf16_tier1_failed_remote_step_is_not_merged(tmp_path, capsys, fake_server):
    """RF-16 (Ex8 route C): a tier-1 run whose remote `snl run` failed a step used to merge its outputs (snl_run.json,
    the sheet, logs) over the job's files and record the run as "complete". Now nothing is merged."""
    job = make_job(tmp_path)
    fake_server.extra_env = {"STUB_FAIL_PUSHOVER": "1"}
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover"])
    out = capsys.readouterr().out
    assert rc == RN.RC_REMOTE_FAILED, out
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    assert rec["status"] == "remote_failed" and rec["disclosed_in"] == [] and rec["stop_confirmed_all"]
    assert not (job / "snl_run.json").exists() and not (job / "pushover").exists()
    sess = rec["slices"][0]["session"]
    assert (job / "colab_offload" / "sessions" / sess / "results" / "snl_run.json").is_file()
    assert any("nothing merged" in w for w in rec["warnings"])
