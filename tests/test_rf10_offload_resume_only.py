"""RF-10: `snl offload run --resume-only` -- tier-1 aggregation with NLRHA_RESUME_ONLY=1 on the VM (fake Colab, no network)."""
import json
import pickle

from offload_fakes.helpers import PINS, fake_server, make_job, clean_offload_env, no_network  # noqa: F401
from snl.offload import cli as OC


def test_offload_tier1_resume_only_sets_the_env(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    (job / "nlrha" / "records").mkdir(parents=True)
    for i in (1, 2, 3):
        (job / "nlrha" / "records" / ("r%d.pkl" % i)).write_bytes(pickle.dumps({"key": None, "result": {"record": i}}))
    rc = OC.main(["run", str(job), *PINS, "--checkpoint-interval-s", "3", "--poll-seconds", "1", "--only", "nlrha", "--resume-only",
                  "--", "--n-records", "3"])
    out = capsys.readouterr().out
    assert rc == 0, out
    stub = next(json.loads(p.read_text()) for d in fake_server.root.iterdir() for p in d.glob("work/*/stub_argv.json"))[0]
    assert stub["NLRHA_RESUME_ONLY"] == "1" and "--resume" in stub["argv"]
    assert OC.main(["run", str(job), *PINS, "--only", "nlrha", "--resume-only", "--no-resume"]) != 0
    assert OC.main(["run", str(job), *PINS, "--only", "nlrha", "--resume-only", "--tier", "2"]) != 0
