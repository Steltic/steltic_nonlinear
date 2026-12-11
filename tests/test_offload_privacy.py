"""snl.offload privacy guard and bundle plan (work-list items 2, 4, 5): what is staged, stripped, blocked, left here."""
import json
import pathlib
import pickle
import shutil

import pytest

from offload_fakes.helpers import PINS, SNL_SHA, HR_SHA, make_job, neutral_kill_switch, no_network  # noqa: F401
from snl.offload import bundle as B
from snl.offload import privacy as PV

REPO = pathlib.Path(__file__).resolve().parents[1]
PIN_ARGS = ["steltic_nonlinear=" + SNL_SHA, "steltic=" + HR_SHA]


def _plan(job, **kw):
    kw.setdefault("cli_pins", PIN_ARGS)
    return B.build_plan(job, **kw)


def test_quotes_are_stripped_and_recorded(tmp_path):
    job = make_job(tmp_path)
    plan = _plan(job)
    f = next(x for x in plan["files"] if x["rel"] == "hinge_params_collected.json")
    assert f["stripped"] == ["$.groups[0].quotes"]
    data = B.staged_bytes(plan)["hinge_params_collected.json"]
    obj = json.loads(data)
    assert "quotes" not in obj["groups"][0] and obj["groups"][0]["a"] == 0.03
    assert b"synthetic quoted cell text" not in data
    assert plan["stripped_total"] == 1


def test_retrieval_artefacts_never_staged(tmp_path):
    job = make_job(tmp_path)
    plan = _plan(job)
    rels = {f["rel"] for f in plan["files"]}
    assert "retrieval_log.md" not in rels and not any(r.startswith("rag/") for r in rels)
    reasons = {n["rel"]: n["reason"] for n in plan["not_staged"]}
    assert reasons["retrieval_log.md"].startswith("never uploaded")
    assert reasons["rag/plan.json"].startswith("never uploaded")


@pytest.mark.parametrize("rel,content,why", [
    ("x.pdf", b"anything", "extension"),
    ("notes.json", b"%PDF-1.7 binary", "PDF signature"),
    ("engineering_rag/a.json", b"{}", "path component"),
    ("standards/t.csv", b"a,b", "path component"),
    ("retrieval_log_2.md", b"x", "retrieval"),
    ("collect_evidence.json", b"{}", "retrieval"),
    ("out.json", json.dumps({"plan_id": "p1", "results": [{"qid": "q1"}]}).encode(), "queue"),
    ("hits.json", json.dumps({"corpus": "specification", "section": "1"}).encode(), "specification-labelled"),
    ("note.md", "Copyright 2022 American Institute of Steel Construction".encode(), "copyright"),
    ("bad.json", b"{not json", "cannot be parsed"),
    ("blob.bin", bytes(range(256)) * 4, "binary"),
])
def test_blocked(tmp_path, rel, content, why):
    p = tmp_path / "src" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    with pytest.raises(PV.PrivacyBlocked, match=why):
        PV.prepare_file(p, rel)


def test_compact_hits_stripped_not_passed(tmp_path):
    p = tmp_path / "derived.json"
    p.write_text(json.dumps({"value": 1, "hits": [{"text": "x"}], "nested": {"excerpt": "y", "keep": 2}}), encoding="utf-8")
    data, info = PV.prepare_file(p, "derived.json")
    assert json.loads(data) == {"value": 1, "nested": {"keep": 2}}
    assert sorted(info["stripped"]) == ["$.hits", "$.nested.excerpt"]


def test_unchanged_json_keeps_bytes(tmp_path):
    p = tmp_path / "a.json"
    p.write_bytes(b'{"a":1}')
    data, info = PV.prepare_file(p, "a.json")
    assert data == b'{"a":1}' and info["stripped"] == []


def test_pickles_scanned_not_unpickled(tmp_path):
    ok = tmp_path / "r1.pkl"
    ok.write_bytes(pickle.dumps({"key": {"record": 1}, "result": {"drift": 0.01}}))
    data, info = PV.prepare_file(ok, "nlrha/records/r1.pkl")
    assert data == ok.read_bytes() and "not unpickled" in info["scan"]
    bad = tmp_path / "r2.pkl"
    bad.write_bytes(pickle.dumps({"verbatim": "cell text"}))
    with pytest.raises(PV.PrivacyBlocked, match="pickle"):
        PV.prepare_file(bad, "nlrha/records/r2.pkl")


def test_component_tokens_not_substrings(tmp_path):
    # 'standards' as a folder is blocked, but a file or folder that merely contains the word is not
    p = tmp_path / "my_standards_notes" / "standards_summary.md"
    p.parent.mkdir(parents=True)
    p.write_text("plain notes", encoding="utf-8")
    PV.prepare_file(p, "offload_inputs/01_standards_summary.md")


def test_job_denylist(tmp_path):
    job = make_job(tmp_path)
    (job / "offload_denylist.txt").write_text("# job-specific\nW14X90\n", encoding="utf-8")
    plan = _plan(job)
    assert any("member_schedule.csv" in b["rel"] and "denylist" in b["reason"] for b in plan["blocked"])
    with pytest.raises(B.BundleError, match="privacy guard blocked"):
        B.pack(plan)


def test_passthrough_files_uploaded_and_rewritten(tmp_path):
    job = make_job(tmp_path)
    plan = _plan(job, passthrough=["--params", str(job / "params_job.json"), "--n-records", "7"])
    assert plan["remote_args"] == ["--params", "__JOB_DIR__/offload_inputs/01_params_job.json", "--n-records", "7"]
    assert any(f["rel"] == "offload_inputs/01_params_job.json" and f["kind"] == "pass-through" for f in plan["files"])
    with pytest.raises(B.BundleError, match="--out"):
        _plan(job, passthrough=["--out", "x"])
    with pytest.raises(B.BundleError, match="not found"):
        _plan(job, passthrough=["--ch16", str(tmp_path / "missing.json")])


def test_records_set_folder_uploaded(tmp_path):
    job = make_job(tmp_path)
    rs = tmp_path / "my_records"
    rs.mkdir()
    (rs / "a.AT2").write_text("synthetic record", encoding="utf-8")
    plan = _plan(job, passthrough=["--records-set", str(rs), "p695_farfield"])
    assert plan["remote_args"] == ["--records-set", "__JOB_DIR__/offload_inputs/01_my_records", "p695_farfield"]
    assert any(f["rel"] == "offload_inputs/01_my_records/a.AT2" for f in plan["files"])


def test_no_overlay_by_default_and_opt_in_changes_hash(tmp_path):
    job = make_job(tmp_path)
    base = _plan(job)
    assert base["overlays"] == [] and base["pythonpath"] == []
    ov = tmp_path / "overlay_probe.py"
    ov.write_text("VALUE = 'overlay-on'\n", encoding="utf-8")
    plan = _plan(job, overlays=[str(ov)])
    assert plan["overlays"][0]["source"] == str(ov.resolve()) and plan["pythonpath"] == ["overlays/01"]
    assert any(f["rel"] == "overlays/01/overlay_probe.py" and f["kind"] == "overlay" for f in plan["files"])
    assert plan["bundle_sha256"] != base["bundle_sha256"]
    assert "overlay_probe.py" in B.summary_text(plan)


def test_hash_changes_with_any_input(tmp_path):
    job = make_job(tmp_path)
    h0 = _plan(job)["bundle_sha256"]
    assert _plan(job)["bundle_sha256"] == h0
    assert _plan(job, steps=["pushover", "nlrha"])["bundle_sha256"] != h0
    assert _plan(job, passthrough=["--n-records", "7"])["bundle_sha256"] != h0
    (job / "cfg.py").write_text("STORIES = 3\n", encoding="utf-8")
    assert _plan(job)["bundle_sha256"] != h0


def test_pack_refuses_changed_file(tmp_path):
    job = make_job(tmp_path)
    plan = _plan(job)
    (job / "cfg.py").write_text("STORIES = 9\n", encoding="utf-8")
    with pytest.raises(B.BundleError, match="changed after"):
        B.pack(plan)


def test_shipped_example_reports_pass_the_scanner(tmp_path):
    """False-positive check on the shipped Ex22 example (a copy; the example itself is not touched)."""
    src = REPO / "examples" / "Ex22_SMF"
    if not (src / "model_opensees.py").is_file():
        pytest.skip("Ex22 example not present")
    job = tmp_path / "Ex22"
    shutil.copytree(src, job, ignore=shutil.ignore_patterns("pushover", "nlrha", "figs", "*.pkl"))
    plan = _plan(job)
    assert plan["blocked"] == [], plan["blocked"]
    assert {"cfg.py", "model_opensees.py", "report.html", "design/calc_package.json"} <= {f["rel"] for f in plan["files"]}
