"""RF-11 (analysis-only code fingerprint + job-input hash in the record key) and RF-12 (NLRHA first when the NSP is not
permitted alone; the NSP is not run when the NLRHA fails). Synthetic data and a one-bay portal; no network."""
import json
import os
import re
import shutil
import subprocess
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EX22 = os.path.join(ROOT, "examples", "Ex22_SMF")


# ------------------------------------------------------------------------------------------------ RF-11
def _copy_pkgs(tmp_path):
    for k in ("pushover", "nlrha"):
        shutil.copytree(os.path.join(ROOT, k), os.path.join(str(tmp_path), k), ignore=shutil.ignore_patterns("__pycache__", "vendor", "*.json", "*.html", "*.csv"))
    return str(tmp_path)


def test_fingerprint_covers_the_analysis_code_only(tmp_path, monkeypatch):
    from nlrha import code_fingerprint as CF
    root = _copy_pkgs(tmp_path)
    monkeypatch.setattr(CF, "_package_dirs", lambda: [("pushover", os.path.join(root, "pushover")), ("nlrha", os.path.join(root, "nlrha"))])
    def fp():
        CF._CACHE.clear(); return CF.fingerprint(), CF.fingerprint_all()
    a0, all0 = fp()
    covered = {rel for rel, _ in CF.files("analysis")}
    assert "nlrha/run.py" in covered and "pushover/nonlinear_model.py" in covered and "nlrha/model.py" in covered
    assert not covered & {"nlrha/acceptance.py", "nlrha/report.py", "nlrha/cli.py", "nlrha/redesign.py", "pushover/postprocess.py"}
    with open(os.path.join(root, "nlrha", "acceptance.py"), "a", encoding="utf-8") as f:   # acceptance edit: records stay usable
        f.write("\n# edit\n")
    a1, all1 = fp()
    assert a1 == a0 and all1 != all0
    with open(os.path.join(root, "nlrha", "run.py"), "a", encoding="utf-8") as f:          # analysis edit: records are run again
        f.write("\n# edit\n")
    a2, _ = fp()
    assert a2 != a0
    with open(os.path.join(root, "nlrha", "new_module.py"), "w", encoding="utf-8") as f:   # a new module is in by default
        f.write("x = 1\n")
    a3, _ = fp()
    assert a3 != a2
    CF._CACHE.clear()


def test_record_worker_imports_no_post_only_module():
    from nlrha import code_fingerprint as CF
    code = ("import sys; import nlrha.run, nlrha.model, nlrha.ground_motions, nlrha.gravity, nlrha.drift; "
            "print('\\n'.join(sorted(m for m in sys.modules if m.split('.')[0] in ('nlrha', 'pushover'))))")
    env = dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    mods = set(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True).stdout.split())
    post = {"%s.%s" % (k, f[:-3]) for k, fs in CF.POST_ONLY.items() for f in fs if f != "__main__.py"}
    assert "nlrha.run" in mods and not (mods & post), sorted(mods & post)


def test_analysis_modules_read_only_the_hashed_ch16_sections():
    from nlrha import cli, code_fingerprint as CF
    rx = re.compile(r'ch16(?:\.get\(|\[)"([a-z_0-9]+)"')
    seen = set()
    for rel, p in CF.files("analysis"):
        if rel == "nlrha/ch16.py":
            continue
        seen |= set(rx.findall(open(p, encoding="utf-8").read()))
    assert seen <= set(cli.ANALYSIS_CH16), seen - set(cli.ANALYSIS_CH16)


def _job(**over):
    from nlrha import ch16 as C16
    ch16 = C16.load(None); ch16["damping"]["xi_used"] = 0.025
    rec = dict(id="R1", sf=1.2345678901, x_comp=1, dt=0.01, a1=np.linspace(0, 1, 50), a2=np.linspace(1, 0, 50),
               window=dict(t_start=0.0, t_end_rel=5.0), earthquake="EQ", station="ST", year=1999, dir="C:/somewhere/records")
    j = dict(pkg="C:/job", params=None, ch16=ch16, PG={1: 10.0}, loads={3: -5.0, 4: -5.0}, rec=rec, xi=0.025, dt=0.01, fv=5.0,
             sb=None, integ="hht", budget=dict(step_budget_factor=40.0, wall_budget_s=None, mass_placement=None))
    j.update(over)
    return (j["pkg"], j["params"], j["ch16"], j["PG"], j["loads"], j["rec"], j["xi"], j["dt"], j["fv"], j["sb"], j["integ"], j["budget"])


def test_job_inputs_hash_tracks_what_a_record_uses(tmp_path):
    from nlrha import cli
    h0 = cli._job_inputs_hash(_job())
    assert h0 == cli._job_inputs_hash(_job())
    j = _job(); j[2]["unacceptable_response"] = {"changed": True}; j[2]["force_controlled"] = None   # acceptance sections: same key
    assert cli._job_inputs_hash(j) == h0
    j = _job(); j[2]["torsion"] = dict(j[2].get("torsion") or {}, plan={"placements": ["centre", "+X"]})  # plan summary: same key
    assert cli._job_inputs_hash(j) == h0
    j = _job(pkg="/content/job"); j[5]["dir"] = "/content/records"                                    # paths: same key on a VM
    assert cli._job_inputs_hash(j) == h0
    j = _job(); j[2]["damping"]["fibre_stiffness_term"] = "initial"                                    # an analysis section
    assert cli._job_inputs_hash(j) != h0
    assert cli._job_inputs_hash(_job(loads={3: -5.0, 4: -6.0})) != h0
    from pushover.member_gravity import GravityLoads                                                    # element loads count
    g1 = GravityLoads({3: -5.0, 4: -5.0}, members={7: [("u", 0.0, 100.0, 0.1)]}, meta={"t": 1})
    g2 = GravityLoads({3: -5.0, 4: -5.0}, members={7: [("u", 0.0, 100.0, 0.2)]}, meta={"t": 2})
    assert cli._job_inputs_hash(_job(loads=g1)) != cli._job_inputs_hash(_job(loads=g2)) != h0
    assert cli._job_inputs_hash(_job(budget=dict(step_budget_factor=40.0, wall_budget_s=None, mass_placement="+X"))) != h0
    p = tmp_path / "prm.json"; p.write_text(json.dumps({"a": 1}))
    hp = cli._job_inputs_hash(_job(params=str(p)))
    assert hp != h0                                                                                     # placeholder vs job copy
    p.write_text(json.dumps({"a": 2}))
    assert cli._job_inputs_hash(_job(params=str(p))) != hp
    j = _job(); j[5]["sf"] = 1.2345678901 * (1 + 1e-14)                                                 # last-bit noise: same key
    assert cli._job_inputs_hash(j) == h0


# ------------------------------------------------------------------------------------------------ RF-12
def test_rf12_order_and_skip():
    from snl import workflow as W
    steps = ["pushover", "nlrha", "ddm"]
    assert W.rf12_order(steps, dict(nlrha_first=True)) == ["nlrha", "pushover", "ddm"]
    assert W.rf12_order(steps, dict(nlrha_first=False)) == steps and W.rf12_order(steps, None) == steps
    assert W.rf12_order(["pushover", "ddm"], dict(nlrha_first=True)) == ["pushover", "ddm"]
    pre = dict(nlrha_first=True, status="significant", max_ratio=1.47)
    fail = {"verdict": {"status": "NOT ACCEPTABLE"}}
    r = W.rf12_skip("", pre, {"returncode": 0}, nl=fail)
    assert r["skip"] and r["text"] == "not run, superseded by the NLRHA failure" and "1.47 > 1.30" in r["why"]
    assert not W.rf12_skip("", pre, {"returncode": 0}, nl={"verdict": {"status": "ACCEPTABLE"}})["skip"]
    assert not W.rf12_skip("", pre, {"returncode": 1}, nl=fail)["skip"]                       # NLRHA crashed: the NSP runs
    assert not W.rf12_skip("", dict(nlrha_first=False), {"returncode": 0}, nl=fail)["skip"]


def _snl_job(tmp_path):
    job = os.path.join(str(tmp_path), "Ex22_SMF")
    shutil.copytree(EX22, job, ignore=shutil.ignore_patterns("*.pkl", "__pycache__"))
    return job


def _fake(job, significant, nl_status, calls):
    def fake_run(cmd, log, env=None, cwd=None):
        calls.append([c for c in cmd[2:4]] + (["--precheck"] if "--precheck" in cmd else []))
        if "--precheck" in cmd:
            json.dump(dict(status="significant" if significant else "not_significant", nlrha_first=significant, max_ratio=1.5 if significant else 1.1,
                           axes={}), open(os.path.join(job, "pushover", "nsp_precheck.json"), "w"))
        elif cmd[2] == "nlrha":
            pk = json.load(open(os.path.join(job, "nlrha", "nlrha_package.json")))
            pk["verdict"]["status"] = nl_status; pk["verdict"]["overall"] = nl_status == "ACCEPTABLE"
            json.dump(pk, open(os.path.join(job, "nlrha", "nlrha_package.json"), "w"))
        return dict(returncode=0, seconds=0, log=log)
    return fake_run


def test_snl_run_nlrha_first_and_nsp_not_run_when_it_fails(tmp_path, monkeypatch):
    from snl import cli
    job = _snl_job(tmp_path); calls = []
    monkeypatch.setattr(cli, "_run", _fake(job, True, "NOT ACCEPTABLE", calls))
    rc = cli.main(["run", job, "--only", "pushover", "nlrha", "--no-criteria", "--nsp-mode", "sequential"])
    st = json.load(open(os.path.join(job, "snl_run.json")))
    assert calls[0][-1] == "--precheck" and [c[0] for c in calls[1:]] == ["nlrha"]           # the push never ran
    assert st["steps"]["pushover"]["superseded"]["rule"] == "RF-12" and st["nsp_precheck_rf12"]["nlrha_first"]
    assert rc == 0
    summ = json.load(open(os.path.join(job, "snl_summary.json"), encoding="utf-8"))
    assert summ["pushover"]["status"] == "not run, superseded by the NLRHA failure"
    html = open(os.path.join(job, "four_analyses.html"), encoding="utf-8").read()
    assert "not run, superseded by the NLRHA failure" in html
    from snl import compare                                                                   # `snl report` keeps the decision
    compare.build(job)
    assert json.load(open(os.path.join(job, "snl_summary.json"), encoding="utf-8"))["pushover"]["status"].startswith("not run")


def test_snl_run_nlrha_first_then_nsp_when_it_passes_and_default_order_otherwise(tmp_path, monkeypatch):
    from snl import cli
    job = _snl_job(tmp_path); calls = []
    monkeypatch.setattr(cli, "_run", _fake(job, True, "ACCEPTABLE", calls))
    monkeypatch.setattr("snl.compare.build", lambda job, **k: "skipped")
    cli.main(["run", job, "--only", "pushover", "nlrha", "--no-criteria", "--nsp-mode", "sequential"])
    assert [c[0] for c in calls[1:]] == ["nlrha", "pushover"]
    job2 = _snl_job(tmp_path / "b"); calls2 = []
    monkeypatch.setattr(cli, "_run", _fake(job2, False, "NOT ACCEPTABLE", calls2))
    cli.main(["run", job2, "--only", "pushover", "nlrha", "--no-criteria", "--nsp-mode", "sequential"])
    assert [c[0] for c in calls2[1:]] == ["pushover", "nlrha"]


def test_precheck_matches_the_push_on_a_portal():
    sys.path.insert(0, HERE)
    import test_nl_pushover_fixes as T
    from pushover import nonlinear_model as NM, nsp_precheck as NP, postprocess as PP
    pkg = T._portal(); prm = T._fr_params()
    loads, table = NM.gravity_loads(pkg, prm, verbose=False)
    PG = NM.column_gravity_axials(pkg, loads)
    pre = NP.check(pkg, prm, loads, PG, axes=("X",))
    hinges, stats = NM.build_nonlinear(pkg, prm, PG, verbose=False)
    run = NM.pushover(pkg, hinges, "X", loads, prm, max_roof_drift=0.01, verbose=False, gravity_table=table, tail_strategies=())
    hm = PP.nsp_target(run, pkg.basis, prm, 1.0)["higher_modes"]
    assert pre["axes"]["X"]["status"] == hm["status"] and pre["axes"]["X"]["max_ratio"] == pytest.approx(hm["max_ratio"], rel=1e-9)
    assert pre["nlrha_first"] is (hm["status"] == "significant")
