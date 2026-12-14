"""RF-13 (Ex8 loop 0, 2026-12-12): `colab upload` of a 29.5 MB bundle failed three times with a write timeout. Bundles
larger than --upload-chunk-mb go up in parts, are joined on the VM and checked (bytes + sha256). Fake Colab; no network."""
import hashlib
import json
import os
import pathlib
import tarfile

import pytest

from offload_fakes.helpers import PINS, clean_offload_env, fake_server, make_job, no_network  # noqa: F401
from snl.offload import cli as OC
from snl.offload import colab as C
from snl.offload import remote as R
from snl.offload import runner as RN

FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1"]


def _job_with_big_records(tmp_path, mb=3):
    job = make_job(tmp_path)
    rec = job / "nlrha" / "records"
    rec.mkdir(parents=True)
    for i in (1, 2):
        (rec / ("r%d.pkl" % i)).write_bytes(os.urandom(mb * 1024 * 1024))   # incompressible, so the tar stays large
    return job


def test_large_bundle_goes_in_parts_and_is_joined_and_checked(tmp_path, capsys, fake_server):
    job = _job_with_big_records(tmp_path)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--tier", "1", "--only", "nlrha", "--upload-chunk-mb", "1", "--", "--n-records", "2"])
    out = capsys.readouterr().out
    assert rc == RN.RC_OK, out
    ups = [c for _, c in fake_server.calls if c.startswith("upload ")]
    assert len(ups) >= 6 and all(".part" in c for c in ups)
    vm = next(fake_server.root.iterdir())
    bundle = vm / "job_bundle.tar.gz"
    assert bundle.is_file() and not list(vm.glob("job_bundle.tar.gz.part*"))
    with tarfile.open(bundle) as tf:
        assert "nlrha/records/r1.pkl" in tf.getnames()
    local = job / "colab_offload" / "job_bundle.tar.gz"
    assert hashlib.sha256(bundle.read_bytes()).hexdigest() == hashlib.sha256(local.read_bytes()).hexdigest()
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    up = rec["slices"][0]["upload"]
    assert up["mode"] == "chunked" and up["parts"] == len(ups) and up["bytes"] == local.stat().st_size
    assert not (job / "colab_offload" / "_upload_parts").exists() or not any((job / "colab_offload" / "_upload_parts").rglob("*.part*"))
    assert "in %d part(s)" % len(ups) in out


def test_small_bundle_and_chunking_off_use_one_upload(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    assert OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover"]) == RN.RC_OK
    ups = [c for _, c in fake_server.calls if c.startswith("upload ")]
    assert ups == ["upload /content/job_bundle.tar.gz"]
    job2 = _job_with_big_records(tmp_path / "b")
    fake_server.calls.clear()
    assert OC.main(["run", str(job2), *PINS, *FAST, "--tier", "1", "--only", "nlrha", "--upload-chunk-mb", "0", "--", "--n-records", "2"]) == RN.RC_OK
    assert [c for _, c in fake_server.calls if c.startswith("upload ")] == ["upload /content/job_bundle.tar.gz"]
    capsys.readouterr()


def test_join_failure_is_an_error_and_the_vm_is_still_stopped(tmp_path, capsys, fake_server):
    job = _job_with_big_records(tmp_path)

    def drop_one(session, local, remote):                    # a part that never arrives
        if remote.endswith(".part001"):
            raise C.ColabError("simulated: part lost")
    fake_server.on_upload = drop_one
    rc = OC.main(["run", str(job), *PINS, *FAST, "--tier", "1", "--only", "nlrha", "--upload-chunk-mb", "1", "--", "--n-records", "2"])
    out = capsys.readouterr().out
    assert rc == RN.RC_ERROR, out
    assert [c for _, c in fake_server.calls][-1] == "stop" and fake_server.assigned == {}


def test_join_script_detects_a_corrupt_part(tmp_path):
    dst = tmp_path / "b.tar.gz"
    data = os.urandom(5000)
    for i, k in enumerate(range(0, 5000, 2000)):
        (tmp_path / ("b.tar.gz.part%03d" % i)).write_bytes(data[k:k + 2000])
    code = R.join_script(dst.as_posix(), 3, hashlib.sha256(data).hexdigest(), len(data))
    ns = {}
    exec(compile(code, "join", "exec"), ns)                      # runs locally on the temp folder
    assert dst.read_bytes() == data and not list(tmp_path.glob("*.part*"))
    for i, k in enumerate(range(0, 5000, 2000)):
        (tmp_path / ("c.tar.gz.part%03d" % i)).write_bytes(data[k:k + 2000] if i != 1 else b"x" * 2000)
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(compile(R.join_script((tmp_path / "c.tar.gz").as_posix(), 3, hashlib.sha256(data).hexdigest(), len(data)), "join", "exec"), {})
    st = R.parse_marker(buf.getvalue(), "JOIN_STATUS:")
    assert st["ok"] is False and "differs" in st["why"] and not (tmp_path / "c.tar.gz").exists()
