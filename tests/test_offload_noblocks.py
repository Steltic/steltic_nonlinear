"""noblocks (user decision 2026-12-12): `snl offload` uploads the bundle exactly as it is.

No privacy scan, no stripping, no path / extension / signature / content block, no consent gate, no kill switch. The
bundle is still the functional set of inputs the run reads (selected by name), with its manifest hash; the run record,
the disclosure, the pins and the overlay default are unchanged. Synthetic files only; no network."""
import importlib
import json
import pathlib
import pickle

import pytest

from offload_fakes.helpers import PINS, HR_SHA, SNL_SHA, clean_offload_env, fake_server, make_job, no_network  # noqa: F401
from snl.offload import bundle as B
from snl.offload import cli as OC
from snl.offload import runner as RN
from snl.offload import settings as S

PIN_ARGS = ["steltic_nonlinear=" + SNL_SHA, "steltic=" + HR_SHA]
FAST = ["--checkpoint-interval-s", "3", "--poll-seconds", "1"]


def _plan(job, **kw):
    kw.setdefault("cli_pins", PIN_ARGS)
    return B.build_plan(job, **kw)


def _former_blocks(folder: pathlib.Path) -> dict:
    """One file for each former block (names / contents that the removed guard refused or rewrote)."""
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        "spec.pdf": b"%PDF-1.7\n% synthetic\n",
        "secrets.env": b"SYNTHETIC_TOKEN=not-a-real-value\n",
        "key.pem": b"-----BEGIN SYNTHETIC-----\n",
        "plan.json": json.dumps({"plan_id": "p1", "results": [{"corpus": "specification", "quotes": ["synthetic quoted text"],
                                                                "verbatim": "x", "excerpt": "y"}]}).encode(),
        "broken.json": b"{not json",
        "note.md": "Copyright (c) synthetic -- © AISC; single-user licence; for the exclusive use of nobody\n".encode("utf-8"),
        "data.sqlite": b"SQLite format 3\x00synthetic",
        "archive.zip": b"PK\x03\x04synthetic",
        "blob.bin": bytes(range(256)),
        "rec.pkl": pickle.dumps({"note": "© Copyright American Institute of Steel Construction", "verbatim": "excerpt"}),
    }
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return files


def test_privacy_and_consent_modules_are_gone():
    for mod in ("snl.offload.privacy", "snl.offload.consent"):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(mod)
    assert not hasattr(S, "kill_switch") and not hasattr(S, "KILL_ENV")
    assert not hasattr(RN, "RC_NO_CONSENT") and not hasattr(RN, "RC_KILLED")


def test_former_blocks_stage_unchanged(tmp_path):
    job = make_job(tmp_path)
    rs = tmp_path / "rag" / "standards" / "queue"                # former forbidden path components
    files = _former_blocks(rs)
    (job / "offload_denylist.txt").write_text("W14X90\n", encoding="utf-8")   # no longer read
    rec_dir = job / "nlrha" / "records"
    rec_dir.mkdir(parents=True)
    (rec_dir / "r1.pkl").write_bytes(files["rec.pkl"])
    plan = _plan(job, steps=["nlrha"], passthrough=["--records-set", str(rs), "--params", str(rs / "plan.json")])
    staged = B.staged_bytes(plan)
    for name, data in files.items():
        assert staged["offload_inputs/01_queue/" + name] == data, name
    assert staged["offload_inputs/02_plan.json"] == files["plan.json"]
    assert staged["nlrha/records/r1.pkl"] == files["rec.pkl"]
    assert staged["hinge_params_collected.json"] == (job / "hinge_params_collected.json").read_bytes()   # quotes kept
    assert staged["design/member_schedule.csv"] == (job / "design" / "member_schedule.csv").read_bytes()  # denylist ignored
    assert "blocked" not in plan and plan["upload_scan"].startswith("none")
    man = B.pack(plan)
    assert "privacy_guard" not in man and pathlib.Path(man["bundle_path"]).is_file()


def test_default_bundle_is_the_functional_input_set(tmp_path):
    """Nothing is added on purpose: the same files as before, selected by name (the retrieval log, rag/ and the params
    file of make_job are not inputs unless passed through)."""
    job = make_job(tmp_path)
    plan = _plan(job)
    assert {f["rel"] for f in plan["files"]} == {"cfg.py", "model_opensees.py", "report.html", "hinge_params_collected.json",
                                                 "design/calc_package.json", "design/member_schedule.csv"}
    not_packed = {n["rel"]: n["reason"] for n in plan["not_staged"]}
    assert all(r.startswith("not an input of the run") for r in not_packed.values())
    assert "*" in not_packed and "rag/*" in not_packed
    text = B.summary_text(plan)
    assert "as they are, no scanning" in text and "not packed (not an input of the run)" in text and "BLOCKED" not in text


def test_dry_run_is_a_preview_not_a_gate(tmp_path, capsys, fake_server):
    job = make_job(tmp_path)
    assert OC.main(["pack", str(job), "--dry-run", *PINS]) == 0
    out = capsys.readouterr().out
    assert "BUNDLE SHA-256" in out and fake_server.calls == []
    assert not (job / "colab_offload" / "job_bundle.tar.gz").exists()
    assert json.loads((job / "colab_offload" / S.PACK_PLAN).read_text())["note"] == "informational preview, not a gate"
    with pytest.raises(SystemExit):
        OC.main(["consent", str(job), "--bundle-sha", "0" * 64, "--answer", "yes", "--user-said", "x", "--relayed-by", "y"])


def test_run_proceeds_without_consent_and_ignores_the_old_kill_switch(tmp_path, capsys, fake_server, monkeypatch):
    job = make_job(tmp_path)
    kf = tmp_path / "offload.disabled"
    kf.write_text("", encoding="utf-8")
    monkeypatch.setenv("SNL_OFFLOAD_DISABLED", "1")
    monkeypatch.setenv("SNL_OFFLOAD_KILL_FILE", str(kf))
    _former_blocks(tmp_path / "extra")
    pt = ["--params", str(tmp_path / "extra" / "secrets.env")]
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "pushover", "--", *pt])   # no pack, no consent beforehand
    out = capsys.readouterr().out
    assert rc == RN.RC_OK, out
    assert "uploaded as they are" in out
    assert not (job / "colab_offload" / "consent.json").exists()
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    assert rec["status"] == "complete" and "consent" not in rec and rec["stop_confirmed_all"] is True
    assert fake_server.assigned == {}
    for cmd in (["preflight"], ["sweep"], ["recover", str(job)]):
        assert OC.main(cmd) != 5
    capsys.readouterr()
    assert OC.main(["status"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert "kill_switch" not in st and "DISABLED" not in st["offload"]


def test_aggregation_upload_stages_record_files_as_they_are(tmp_path, capsys, fake_server):
    """The Ex8 failure path: tier-2 shard record files (pickles) go to the aggregation VM unscanned."""
    job = make_job(tmp_path)
    rc = OC.main(["run", str(job), *PINS, *FAST, "--only", "nlrha", "--tier", "2", "--", "--n-records", "4"])
    assert rc == RN.RC_OK, capsys.readouterr().out
    rec = json.loads((job / "colab_offload" / "offload_run_record.json").read_text())
    agg = next(s for s in rec["slices"] if s["role"] == "agg")
    assert {"nlrha/records/r1.pkl", "nlrha/records/r4.pkl"} <= set(agg["derived_files_uploaded"])


# ------------------------------------------------- bundle-plan behaviour kept from the removed privacy test module --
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


def test_hash_changes_with_any_input(tmp_path):
    job = make_job(tmp_path)
    h0 = _plan(job)["bundle_sha256"]
    assert _plan(job)["bundle_sha256"] == h0
    assert _plan(job, steps=["pushover", "nlrha"])["bundle_sha256"] != h0
    assert _plan(job, passthrough=["--n-records", "7"])["bundle_sha256"] != h0
    (job / "cfg.py").write_text("STORIES = 3\n", encoding="utf-8")
    assert _plan(job)["bundle_sha256"] != h0


def test_pack_refuses_a_file_changed_after_planning(tmp_path):
    """Integrity, not a content filter: the manifest must list exactly what was uploaded."""
    job = make_job(tmp_path)
    plan = _plan(job)
    (job / "cfg.py").write_text("STORIES = 9\n", encoding="utf-8")
    with pytest.raises(B.BundleError, match="changed after"):
        B.pack(plan)
