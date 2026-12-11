"""Scope fix 2026-12 (area nlrha): mesh-ladder items B15 (Gate A by Risk Category, incomplete = not accepted), B23
(rung settings take precedence, NSP both directions with Te, DDM minima), B24 (ModIMK refine = dt halving), B6
(analysis of record pointer, stage banner, compare). No analysis is run."""
import json, os, sys, types
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from mesh_convergence import metrics as MX, stop_rule as SR, driver as DR  # noqa: E402
from mesh_convergence.rungs import DEFAULT_RUNGS, rung_knobs  # noqa: E402


# --------------------------------------------------------------------------- B15
def test_gate_a_uses_the_risk_category_allowance():
    row = dict(n_records=11, n_suite=11, n_unacceptable=1, n_accepted=10, unacceptable_allowed=1, risk_category="I_II")
    assert SR.gate_a_suite(row)["passed"]
    row3 = dict(row, unacceptable_allowed=0, risk_category="III")
    g = SR.gate_a_suite(row3)
    assert not g["passed"] and g["unacceptable_allowed"] == 0 and "RC III" in g["rule"]
    assert SR.gate_a_suite(dict(row3, n_unacceptable=0, n_accepted=11))["passed"]


def test_gate_a_incomplete_records_are_not_accepted():
    # 0 unacceptable but 2 incomplete (time-out): only 9 accepted
    row = dict(n_records=11, n_suite=11, n_unacceptable=0, n_incomplete=2, unacceptable_allowed=1)
    assert not SR.gate_a_suite(row)["passed"]
    assert not SR.gate_a_suite(dict(row, n_records=10, n_incomplete=0, n_not_run=1, n_unacceptable=1))["passed"]


def test_from_nlrha_counts_accepted_records(tmp_path):
    per = [dict(record="R%d" % i, status="completed", unacceptable=False) for i in range(9)]
    per += [dict(record="R9", status="incomplete", unacceptable=False), dict(record="R10", status="nonconvergence", unacceptable=True)]
    pkg = dict(verdict=dict(n_records=11, n_suite=11, n_unacceptable=1, n_incomplete=1, n_not_run=0, unacceptable_allowed=1, status="INCOMPLETE"),
               limits=dict(risk_category="I_II"), per_record=per, force_controlled_columns=[dict(DC=0.8)], story=[dict(mean_X=0.01, mean_Y=0.01)])
    (tmp_path / "nlrha_package.json").write_text(json.dumps(pkg), encoding="utf-8")
    m = MX.from_nlrha(str(tmp_path))
    assert m["n_accepted"] == 9 and m["n_incomplete"] == 1 and m["n_nc"] == 1 and m["unacceptable_allowed"] == 1
    assert not SR.gate_a_suite(m)["passed"]


# --------------------------------------------------------------------------- B23
def test_rung_settings_written_into_the_params_copy(tmp_path):
    base = os.path.join(ROOT, "pushover", "hinge_params.json")
    for r in DEFAULT_RUNGS:
        kn = rung_knobs(r, "nlrha")
        p = DR._write_temp_params(base, "rigid", str(tmp_path), r["level"], kn)
        num = json.load(open(p, encoding="utf-8"))["numerics"]
        assert num["member_nseg"] == r["nseg"] and num["fibre_nip"] == r["nip"]
        assert num["fibre_nf_flange"] == list(r["nf_flange"]) and num["fibre_nf_web"] == list(r["nf_web"])
    p = DR._write_temp_params(base, "scissors", str(tmp_path), "pz", dict(plasticity="imk", member_nseg=1))
    d = json.load(open(p, encoding="utf-8"))
    assert d["numerics"]["member_nseg"] == 1 and d["numerics"]["plasticity"] == "imk" and d["panel_zones"]["mode"] == "scissors"
    # the repository file itself is untouched
    assert json.load(open(base, encoding="utf-8"))["numerics"]["member_nseg"] == 4


def test_nsp_metrics_both_directions_with_Te(tmp_path):
    pk = {"results": {"X": {"nsp": {"BSE-2N": dict(Te=1.2, Vy=500.0, target_disp_in=10.0)}, "p695": dict(Vmax_kip=650.0)},
                      "Y": {"nsp": {"BSE-2N": dict(Te=1.5, Vy=400.0, target_disp_in=12.0)}, "p695": dict(Vmax_kip=520.0)}}}
    (tmp_path / "pushover_package.json").write_text(json.dumps(pk), encoding="utf-8")
    m = MX.from_nsp(str(tmp_path))
    assert m["Te_X"] == 1.2 and m["Te_Y"] == 1.5 and m["Vy_Y"] == 400.0 and m["delta_t_Y"] == 12.0 and m["directions"] == ["X", "Y"]
    prev = dict(m); curr = dict(m, Vy_Y=480.0)                         # only the Y direction moves 20 %
    r = SR.metrics_within_tol(prev, curr, SR.NSP_KEYS, 0.10)
    assert not r["ok"] and r["failures"] == ["Vy_Y"]
    legacy = MX.from_nsp(str(tmp_path), "X")
    assert legacy["T1"] == 1.2 and legacy["Te"] == 1.2 and legacy["Te_source"] == "Te"


def test_ddm_metrics_are_each_a_minimum(tmp_path):
    runs = [dict(label="gravity 1", kind="gravity", lambda_u=3.0, phi=dict(phi_s=0.9)),
            dict(label="gravity 2", kind="gravity", lambda_u=2.5, phi=dict(phi_s=0.9)),
            dict(label="seismic A", lambda_u=1.6, phi=dict(phi_s=0.9)),
            dict(label="seismic B", lambda_u=1.7, phi=dict(phi_s=0.8))]
    (tmp_path / "ddm_results.json").write_text(json.dumps(dict(runs=runs)), encoding="utf-8")
    m = MX.from_ddm(str(tmp_path))
    assert m["lambda_u"] == 1.6 and m["lambda_G"] == 2.5
    assert m["phi_s_lambda_u"] == pytest.approx(1.36) and m["governing_runs"]["phi_s_lambda_u"] == "seismic B"


# --------------------------------------------------------------------------- B6
def test_analysis_of_record_pointer_and_stage_banner(tmp_path):
    job = tmp_path / "job"; job.mkdir()
    out = tmp_path / "mc"; out.mkdir()
    rd = out / "nlrha_modimk"; rd.mkdir()
    pkg = dict(verdict=dict(n_records=11, status="ACCEPTABLE"), per_record=[])
    (rd / "nlrha_package.json").write_text(json.dumps(pkg), encoding="utf-8")
    ladder = dict(status=SR.STATUS_NLRHA_COMPLETE, gate_a=dict(passed=True, rule="accepted >= 10 of 11"), gate_b=dict(passed=True))
    rows = [dict(n_records=11, n_suite=11, n_unacceptable=0, n_accepted=11, worst_FC_DC=0.8, force_controlled_columns=[dict(DC=0.8)], n_fc_columns=1)]
    meta = [dict(stage=dict(id="modimk"), mode="method", rung_dir=str(rd))]
    args = types.SimpleNamespace(risk_category=None, ch16=None)
    ptr = DR.write_analysis_of_record(str(job), str(out), ladder, meta, rows, 0, dict(id="modimk"), scorecard="sc.json", args=args)
    assert ptr["locked"] and ptr["stage"] == "modimk" and ptr["copied_from"] == str(rd)
    assert (job / "nlrha" / "nlrha_package.json").exists() and (job / "nlrha" / "analysis_of_record.json").exists()
    st = json.load(open(rd / "ladder_stage.json", encoding="utf-8"))
    assert st["locked"] and st["gate_a"]["passed"]
    from nlrha import report as RP
    assert "ModIMK" in RP.stage_banner_html(str(rd)) and "locked: yes" in RP.stage_banner_html(str(rd))
    assert "not part of a" in RP.stage_banner_html(str(tmp_path))
    from snl import compare as CP
    nl, stage = CP.nlrha_of_record(str(job))
    assert stage["locked"] and stage["dir"] == str(rd) and "LOCKED" in stage["text"] and nl["verdict"]["status"] == "ACCEPTABLE"


def test_imk_fc_refine_is_a_time_step_refinement():
    """B24: the source of the driver states the ModIMK refine as dt halving (no identical re-run)."""
    src = open(os.path.join(ROOT, "mesh_convergence", "driver.py"), encoding="utf-8").read()
    assert 'kn["dt_factor"] = 0.5 ** n_ref' in src and '"--dt", "%g" % dt_run' in src
