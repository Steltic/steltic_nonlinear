"""RF-F: every finished NLRHA record leaves its line in the run log.

Ex8 loop 1, shard n1: 2 of 30 per-record result lines were missing from snl_run.log although the record files
r<i>_mXm.pkl / r<i>_mYm.pkl existed. Both missing lines were the last record of a mass placement. The line was printed
inside a spawn pool worker whose stdout goes to a file (block-buffered); leaving the `with Pool()` block terminates
the workers, so whatever the last record had printed was discarded.

Fix: the record line is printed with flush=True, `_indexed_call` flushes the worker's stdout / stderr before the result
returns, and the parent writes its own "record done" line for every collected result."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import textwrap

from nlrha import cli

ROOT = pathlib.Path(__file__).resolve().parents[1]


WORKER_MOD = '''
import time

def worker(job):
    """Emulates run_record: a long console line printed WITHOUT flush (as before RF-F), then the result."""
    k, delay = job
    time.sleep(delay)
    print("[nlrha] worker line for record %d" % k + " " * 200)
    return {"label": "rec %d" % k, "record": "R%d" % k, "status": "completed", "seconds": delay,
            "peak_story_drift": [[0.01 * k, 0.02]]}
'''

DRIVER = '''
import sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import rff_worker
from nlrha import cli
jobs = [(k, 0.05 * (k % 3)) for k in range(1, 9)]
labels = [("R%d" % k, "rec %d" % k) for k in range(1, 9)]
if __name__ == "__main__":
    res, early = cli._run_suite(jobs, labels, 0, 1, 3, tag=" [mass -X]", rec_dir=sys.argv[3], worker=rff_worker.worker, suffix="_mXm")
    assert len(res) == 8 and early is None
'''


def test_every_pool_worker_record_line_reaches_the_log_file(tmp_path):
    (tmp_path / "rff_worker.py").write_text(WORKER_MOD, encoding="utf-8")
    drv = tmp_path / "drive.py"
    drv.write_text(DRIVER, encoding="utf-8")
    rec_dir = tmp_path / "records"
    rec_dir.mkdir()
    log = tmp_path / "snl_run.log"
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(tmp_path), str(ROOT)]), PYTHONUNBUFFERED="")
    env.pop("PYTHONUNBUFFERED", None)
    with open(log, "w", encoding="utf-8") as f:              # stdout to a FILE, as in snl run / the offload VM
        cp = subprocess.run([sys.executable, str(drv), str(tmp_path), str(ROOT), str(rec_dir)], stdout=f, stderr=subprocess.STDOUT,
                            env=env, timeout=300)
    text = log.read_text(encoding="utf-8")
    assert cp.returncode == 0, text[-2000:]
    for k in range(1, 9):
        assert "worker line for record %d " % k in text, "worker line %d lost:\n%s" % (k, text[-3000:])
        assert ("record done" in text) and (": r%d_mXm rec %d  completed" % (k, k)) in text
        assert (rec_dir / ("r%d_mXm.pkl" % k)).is_file()
    assert text.count("[nlrha] [mass -X] record done ") == 8
    assert "record done 8/8" in text


def test_record_done_line_format_and_bad_result():
    ln = cli.record_done_line(" [mass +Y]", 3, 6, 5, "_mYp", {"label": "Kobe, Japan Shin-Osaka (1995)", "status": "nonconvergence",
                                                              "seconds": 1936.4, "peak_story_drift": [[0.0237, 0.0249], [0.01, 0.02]]}, "x")
    assert ln == "[nlrha] [mass +Y] record done 3/6: r5_mYp Kobe, Japan Shin-Osaka (1995)  nonconvergence  max drift X 2.37% Y 2.49%  (1936 s)  saved"
    assert "max drift n/a" in cli.record_done_line("", 1, 1, 1, "", {"peak_story_drift": "garbage"})
    assert cli.record_done_line("", 1, 1, 2, "", None).startswith("[nlrha] record done 1/1: r2 ?  ?")


def test_record_line_in_run_record_is_flushed():
    src = (ROOT / "nlrha" / "run.py").read_text(encoding="utf-8")
    i = src.index('print("[nlrha] %-40s sf=%.2f')
    assert "flush=True" in src[i:i + 900]
    assert "flush()" in textwrap.dedent((ROOT / "nlrha" / "cli.py").read_text(encoding="utf-8").split("def _indexed_call", 1)[1][:900])
