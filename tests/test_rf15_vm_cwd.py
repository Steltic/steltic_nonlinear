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
