"""Scope fix, area nsp (job nl-method-summary): B7, B8 (NSP), B11, B12, B25, B26, B35, A10, A11.

Small hand-built models (a one-bay portal, a four-column box) and hand calculations; every push is a few seconds."""
import copy
import json
import math
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
EX22 = os.path.join(ROOT, "examples", "Ex22_SMF")


def _portal(col="W14X132", beam="W24X76", span=300.0, h=168.0):
    from pushover import package_reader as PR, sections_db as SDB
    m = PR.ElasticModel()
    m.nodes = {1: (0.0, 0.0, 0.0), 2: (span, 0.0, 0.0), 3: (0.0, 0.0, h), 4: (span, 0.0, h), 5: (span / 2, 0.0, h)}
    m.fixes = {1: [1] * 6, 2: [1] * 6, 5: [0, 0, 1, 1, 1, 0]}
    mass = 1.5
    m.masses = {5: [mass, mass, 0.0, 0.0, 0.0, mass * span ** 2 / 12.0]}
    m.transfs = {1: ("PDelta", 0.0, 1.0, 0.0), 2: ("Linear", 0.0, 0.0, 1.0)}
    pc, pb = SDB.props(col), SDB.props(beam)
    E, G = 29000.0, 11200.0
    m.elements = [dict(tag=1, n1=1, n2=3, A=pc["A"], E=E, G=G, J=pc.get("J", 5.0), Iy=pc["Iy"], Iz=pc["Ix"], transf=1, release=None),
                  dict(tag=2, n1=2, n2=4, A=pc["A"], E=E, G=G, J=pc.get("J", 5.0), Iy=pc["Iy"], Iz=pc["Ix"], transf=1, release=None),
                  dict(tag=3, n1=3, n2=4, A=pb["A"], E=E, G=G, J=pb.get("J", 5.0), Iy=pb["Ix"], Iz=pb["Iy"], transf=2, release=None)]
    m.diaphragms = [(3, 5, [3, 4])]
    sched = {1: dict(member="col", section=col), 2: dict(member="col", section=col), 3: dict(member="beam", section=beam)}
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, R=8.0, Cd=5.5, Om0=3.0, Ie=1.0, system="SMF", W_kip=mass * 386.4,
                       V_design_kip=0.125 * mass * 386.4, T_design_s=0.5)
    return PR.Package(root=Path(tempfile.mkdtemp()), name="portal", model=m, schedule=sched, calc={}, basis=b, files={})


def _box(B=240.0, h=144.0, col="W14X90"):
    """Four cantilever columns at the corners of a B x B plan, rigid roof diaphragm, CoM at the centre."""
    from pushover import package_reader as PR, sections_db as SDB
    m = PR.ElasticModel()
    c = [(0.0, 0.0), (B, 0.0), (B, B), (0.0, B)]
    m.nodes = {}
    for i, (x, y) in enumerate(c):
        m.nodes[i + 1] = (x, y, 0.0); m.nodes[i + 11] = (x, y, h)
    m.nodes[20] = (B / 2, B / 2, h)
    m.fixes = {i + 1: [1] * 6 for i in range(4)}
    m.fixes[20] = [0, 0, 1, 1, 1, 0]
    m.masses = {20: [1.0, 1.0, 0.0, 0.0, 0.0, 1.0 * B * B / 6.0]}
    m.transfs = {1: ("Linear", 0.0, 1.0, 0.0)}
    p = SDB.props(col)
    I = p["Ix"]
    m.elements = [dict(tag=i + 1, n1=i + 1, n2=i + 11, A=p["A"], E=29000.0, G=11200.0, J=1e-6, Iy=I, Iz=I, transf=1, release=None)
                  for i in range(4)]
    m.diaphragms = [(3, 20, [11, 12, 13, 14])]
    sched = {i + 1: dict(member="col", section=col) for i in range(4)}
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, W_kip=386.4, system="SMF")
    return PR.Package(root=Path(tempfile.mkdtemp()), name="box", model=m, schedule=sched, calc={}, basis=b, files={})


def _fr_params():
    from pushover import hinge_models as HM
    prm = json.loads(json.dumps(HM.load_params(os.path.join(EX22, "hinge_params_ex22_aisc342.json"))))
    prm["beam_flexure"].pop("modifiers", None)
    return prm


def _push(d="X", plasticity="fibre", drift=0.03, prm=None, pkg=None):
    from pushover import nonlinear_model as NM
    pkg = pkg or _portal(); prm = prm or _fr_params()
    loads, table = NM.gravity_loads(pkg, prm, verbose=False)
    PG = NM.column_gravity_axials(pkg, loads)
    hinges, stats = NM.build_nonlinear(pkg, prm, PG, verbose=False, plasticity=plasticity, member_nseg=2)
    run = NM.pushover(pkg, hinges, d, loads, prm, max_roof_drift=drift, verbose=False, gravity_table=table, tail_strategies=())
    return pkg, prm, hinges, stats, run, table


# --------------------------------------------------------------------------- A10 / A11 wording
def test_a10_a11_docstrings_match_the_code():
    from pushover import nonlinear_model as NM, cli
    assert "does NOT stop at 20%" in NM.pushover.__doc__ and "0.2 Vmax" in NM.pushover.__doc__
    assert "run_log.txt" not in cli.__doc__


# --------------------------------------------------------------------------- B11 consecutive halvings
def test_b11_halving_counter_resets_on_recovery(monkeypatch):
    """Failures alternating with converged steps (12 halvings in total, never 2 in a row) no longer end the push; the
    disclosure names where the pre-fix total-count rule would have stopped."""
    from pushover import nonlinear_model as NM
    real = NM._try_analyze
    calls = {"n": 0}

    def flaky(an, dU, ctrl, dof, algos=NM.ALGOS):
        calls["n"] += 1
        if calls["n"] % 2 == 0 and calls["n"] <= 24:
            return False
        return real(an, dU, ctrl, dof, algos)
    monkeypatch.setattr(NM, "_try_analyze", flaky)
    pkg, prm, hinges, stats, run, _ = _push(drift=0.01)
    hv = run["halvings"]
    assert hv["total"] == 12 and hv["consecutive_peak"] == 1
    assert run["stop_reason"].startswith("reached max roof drift")
    assert hv["legacy_stop_u_in"] is not None and hv["legacy_stop_u_in"] < run["rec"]["u"][-1]


def test_b11_consecutive_failures_still_stop(monkeypatch):
    from pushover import nonlinear_model as NM
    real = NM._try_analyze
    calls = {"n": 0}

    def dead_after_5(an, dU, ctrl, dof, algos=NM.ALGOS):
        calls["n"] += 1
        return False if calls["n"] > 5 else real(an, dU, ctrl, dof, algos)
    monkeypatch.setattr(NM, "_try_analyze", dead_after_5)
    pkg, prm, hinges, stats, run, _ = _push(drift=0.02)
    assert run["stop_reason"].startswith("solver non-convergence") and "9 consecutive" in run["stop_reason"]
    assert run["halvings"]["consecutive_peak"] == 9


# --------------------------------------------------------------------------- B8 both senses
def test_b8_negative_push_mirrors_positive_on_a_symmetric_portal():
    from pushover import nonlinear_model as NM
    assert NM.parse_direction("X-") == ("X", -1) and NM.parse_direction("+y") == ("Y", 1) and NM.direction_label("-X") == "X-"
    with pytest.raises(ValueError):
        NM.parse_direction("Z")
    r = {}
    for d in ("X", "X-"):
        r[d] = _push(d=d, drift=0.02)[4]
    assert r["X-"]["direction"] == "X-" and r["X-"]["sense"] == -1
    assert min(r["X-"]["rec"]["u"][1:]) > 0 and max(r["X-"]["rec"]["V"]) > 0           # positive in the push sense
    assert max(r["X-"]["rec"]["V"]) == pytest.approx(max(r["X"]["rec"]["V"]), rel=0.02)


def test_b8_cli_default_pushes_both_senses():
    import argparse
    from pushover import cli
    src = open(cli.__file__, encoding="utf-8").read()
    assert 'default=["X", "X-", "Y", "Y-"]' in src


# --------------------------------------------------------------------------- B8 accidental torsion
def test_b8_eta_ratio_hand_calculation_on_a_square_box():
    """Four equal cantilever columns at the corners of a B x B plan: eta(actual) = 1; a 5 % B eccentricity gives
    theta = F e / (sum k r^2) = F 0.05 B / (2 k B^2) -> edge u = F/4k + theta B/2 -> eta = 1 + 0.0125/0.25 = 1.05
    (column torsion J ~ 0)."""
    from pushover import torsion as TOR
    pkg = _box()
    t = TOR.eta_analysis(pkg, "X", {1: 10.0})
    lv = t["levels"][0]
    assert lv["eta_actual"] == pytest.approx(1.0, abs=1e-6)
    assert lv["eta_accidental"] == pytest.approx(1.05, rel=2e-3)
    assert t["ratio"] == pytest.approx(1.05, rel=2e-3) and t["eta_below_1_2_everywhere"]


def test_b8_target_amplified_by_torsion_ratio_and_off_switch():
    from pushover import postprocess as PP, package_reader as PR, hinge_models as HM, torsion as TOR
    u = np.linspace(0, 40.0, 400); V = np.minimum(200.0 * u, 500.0 + 4.0 * u)
    run = dict(rec=dict(u=list(u), V=list(V), story_u=[[x * 0.5, x] for x in u]), H=240.0, heights=[120.0, 120.0],
               pattern=dict(T1=0.8, phi={1: 0.5, 2: 1.0}, masses={1: 1.0, 2: 1.0}), gravity_table_QG=[100.0, 100.0])
    prm = copy.deepcopy(HM.load_params())
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, W_kip=1000.0, system="SMF")
    n0 = PP.nsp_target(run, b, prm, 1.5)
    run["torsion"] = dict(status="evaluated", ratio=1.08)
    n1 = PP.nsp_target(run, b, prm, 1.5)
    assert n1["target_disp_cm_in"] == pytest.approx(n0["target_disp_in"], rel=1e-9)
    assert n1["target_disp_in"] == pytest.approx(1.08 * n0["target_disp_in"], rel=1e-9)
    run["torsion"] = dict(status="evaluated", ratio=0.9)                 # never reduces (7.2.4.2.3)
    assert PP.nsp_target(run, b, prm, 1.5)["target_disp_in"] == pytest.approx(n0["target_disp_in"], rel=1e-9)
    prm["nsp"]["accidental_torsion"] = "off"
    assert TOR.for_run(_box(), prm, dict(direction="X"))["status"] == "off"


def test_b8_shared_frame_columns_and_multidirectional_switch():
    from pushover import cli
    pkg = _portal()
    assert cli.shared_frame_columns(pkg) == []
    md = cli.multidirectional(pkg, {"nsp": {}})
    assert md["required"] is False and "USER DECISION" in md["reason"]
    assert cli.multidirectional(pkg, {"nsp": {"multidirectional": "on"}})["required"] is True
    with pytest.raises(ValueError):
        cli.multidirectional(pkg, {"nsp": {"multidirectional": "maybe"}})


# --------------------------------------------------------------------------- B7 column check
def test_b7_member_strengths_and_equations_hand_calc():
    """W14X132 (compact; Lb = 120 in < Lp = 1.76 ry sqrt(E/Fye) = 152 in): MCx = Mpcex(PUF) by C3-5/C3-6, MCy by
    C3-7/C3-8; C3-10 = P/(0.75 Pye); C3-11 = P/PCL; the 0.15 permission drops the out-of-plane term only when it is
    below 0.15."""
    from pushover import column_fc as CFC, sections_db as SDB
    pkg = _portal()
    m = dict(section="W14X132", L=120.0, z1=0.0, z2=120.0)
    prm = _fr_params()
    cap = CFC.capacities(pkg, m, prm, 100.0)
    p = SDB.props("W14X132"); Fye = 55.0
    assert cap["Pye"] == pytest.approx(Fye * p["A"]) and cap["MCExLTB"] is None
    P = 0.3 * cap["Pye"]
    MCx, MCy, basis = CFC.member_strengths(cap, P, 1.0)
    assert MCx == pytest.approx(9 / 8 * (1 - 0.3) * Fye * p["Zx"], rel=1e-9)          # C3-6
    assert MCy == pytest.approx((1 - 0.3 / 4) * Fye * min(p["Zy"], 1.6 * p["Sy"]), rel=1e-9)   # C3-7
    r = CFC._end_check(P, 0.5 * MCx, 0.10 * MCy, cap, 1.0, "major", oop_permission=False)
    assert r["C3_9_without_permission"] == pytest.approx(0.60) and r["C3_9_with_permission"] == pytest.approx(0.50)
    assert r["C3_9"] == pytest.approx(0.60) and r["C3_10"] == pytest.approx(0.3 / 0.75) and r["C3_11"] == pytest.approx(P / cap["PCL"])
    r2 = CFC._end_check(P, 0.5 * MCx, 0.10 * MCy, cap, 1.0, "major", oop_permission=True)
    assert r2["C3_9"] == pytest.approx(0.50) and r2["permission_applies"]
    r3 = CFC._end_check(P, 0.5 * MCx, 0.20 * MCy, cap, 1.0, "major", oop_permission=True)     # 0.20 >= 0.15: kept
    assert r3["C3_9"] == pytest.approx(0.70)
    assert CFC._end_check(-10.0, 1.0, 1.0, cap, 1.0, "major", False) is None              # tension: not this check


def test_b7_ltb_strength_uncapped_and_c3_12():
    from pushover import column_fc as CFC, sections_db as SDB
    p = SDB.props("W14X90")
    Mltb = CFC._ltb_uncapped(p, 30 * 12.0, 55.0)
    assert Mltb is not None and Mltb < 55.0 * p["Zx"]
    assert CFC._c312(0.1 * 1000.0, 1000.0, Mltb, 1.0) == pytest.approx((1 - 0.05) * Mltb)
    assert CFC._c312(0.5 * 1000.0, 1000.0, Mltb, 1.0) == pytest.approx(9 / 8 * 0.5 * Mltb)


def test_b7_evaluate_on_a_real_push_and_gamma_chi():
    from pushover import column_fc as CFC, postprocess as PP
    pkg, prm, hinges, stats, run, table = _push(drift=0.02)
    assert len(run["rec"]["col_PM"]) == len(run["rec"]["u"]) and run["rec"]["col_PM"][0].shape == (2, 2, 3)
    i = len(run["rec"]["u"]) - 1
    cp = CFC.evaluate(pkg, run, i, prm, "CP")
    ls = CFC.evaluate(pkg, run, i, prm, "LS")
    assert cp["n"] == 2 and cp["worst"]["DC"] > 0 and cp["gamma_chi_used"] == pytest.approx(1.3)
    assert ls["gamma_chi"] == pytest.approx(1.69) and ls["gamma_chi_used"] == pytest.approx(1.5)
    assert ls["worst"]["C3_10"] >= cp["worst"]["C3_10"] - 1e-12
    g = cp["governing"]
    assert g["PUF"] > 0 and g["inplane_axis"] == "major" and "C3-9" in cp["basis"] and "0.15" in cp["permission"]
    # verdict integration: a failing block in the verdict makes the level NOT acceptable
    acc = dict(status=PP.EVALUATED, groups=[dict(x=1)], worst_DC=dict(CP=0.5), column_fc=dict(cp, worst=dict(cp["worst"], DC=1.2)))
    assert PP.level_verdict(acc, "CP") is False
    acc["column_fc"]["mode"] = "informative"
    assert PP.level_verdict(acc, "CP") is True


def test_b7_settings_validation():
    from pushover import column_fc as CFC
    s = CFC.settings({"nsp": {}})
    assert s["mode"] == "verdict" and s["gamma"] == 1.3 and s["kappa"] == 1.0 and s["oop_permission"] is False
    assert CFC.settings({"nsp": {"column_axial_criticality": "noncritical"}})["gamma"] == 1.0
    for bad in ({"column_fc_check": "x"}, {"column_axial_criticality": "ordinary"}, {"knowledge_factor": 1.2}):
        with pytest.raises(ValueError):
            CFC.settings({"nsp": bad})


# --------------------------------------------------------------------------- B12 spectrum, site factor, floor
def test_b12_spectrum_tl_branch_and_site_factor():
    from pushover import postprocess as PP, hinge_models as HM
    assert PP.spectrum_sa(10.0, 1.0, 0.6, TL=8.0) == pytest.approx(0.6 * 8.0 / 100.0)
    assert PP.spectrum_sa(10.0, 1.0, 0.6) == pytest.approx(0.06)
    assert PP.spectrum_sa(2.0, 1.0, 0.6, TL=8.0) == pytest.approx(0.3)
    prm = HM.load_params()
    assert PP.c1_site_factor(prm, "C")[:2] == (90.0, "Eq. 7-30 a for site class C")
    a, why, user = PP.c1_site_factor(prm, "BC")
    assert a == 90.0 and user and "USER DECISION" in why
    assert PP.c1_site_factor(prm, "CD")[0] == 60.0
    with pytest.raises(ValueError):
        PP.c1_site_factor(prm, "Q")
    prm2 = copy.deepcopy(prm); prm2["nsp"]["C1_site_factor_a"]["CD"] = 75
    assert PP.c1_site_factor(prm2, "CD") == (75.0, "Eq. 7-30 a for site class CD", False)


def test_b12_c1_c2_floor_is_an_option():
    from pushover import postprocess as PP, package_reader as PR, hinge_models as HM
    u = np.linspace(0, 40.0, 400); V = np.minimum(200.0 * u, 4000.0 + 4.0 * u)     # strong: mu_strength < 1
    run = dict(rec=dict(u=list(u), V=list(V), story_u=[[x * 0.5, x] for x in u]), H=240.0, heights=[120.0, 120.0],
               pattern=dict(T1=0.4, phi={1: 0.5, 2: 1.0}, masses={1: 1.0, 2: 1.0}), gravity_table_QG=[100.0, 100.0])
    prm = copy.deepcopy(HM.load_params())
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, W_kip=200.0, system="SMF")        # light: Vy/W well above Sa
    n = PP.nsp_target(run, b, prm, 1.0, site_class="D")
    assert n["mu_strength"] < 1 and n["C1"] < 1.0 and n["C1_C2_floor_1"] is False and n["site_class"] == "D"
    prm["nsp"]["C1_C2_floor_1"] = True
    m = PP.nsp_target(run, b, prm, 1.0, site_class="D")
    assert m["C1"] == 1.0 and m["C2"] >= 1.0 and m["C1_unfloored"] < 1.0 and m["target_disp_in"] > n["target_disp_in"]


# --------------------------------------------------------------------------- B25 display-only keys
@pytest.mark.parametrize("path,val", [(("nsp", "Ke_at_fraction_of_Vy"), 0.5), (("nsp", "load_pattern"), "uniform"),
                                      (("nsp", "push_to_fraction_of_target"), 1.2), (("fema_p695", "delta_u_at_strength_fraction"), 0.7),
                                      (("numerics", "tail_strategies"), ["newton"])])
def test_b25_non_default_display_keys_are_rejected(path, val):
    from pushover import postprocess as PP, hinge_models as HM
    prm = copy.deepcopy(HM.load_params())
    prm[path[0]][path[1]] = val
    with pytest.raises(ValueError):
        PP.validate_nsp_params(prm)


def test_b25_push_fraction_is_wired():
    from pushover import postprocess as PP, package_reader as PR, hinge_models as HM
    u = np.linspace(0, 12.0, 400); V = np.minimum(200.0 * u, 500.0 + 4.0 * u)
    run = dict(rec=dict(u=list(u), V=list(V), story_u=[[x * 0.5, x] for x in u]), H=240.0, heights=[120.0, 120.0],
               pattern=dict(T1=0.8, phi={1: 0.5, 2: 1.0}, masses={1: 1.0, 2: 1.0}), gravity_table_QG=[100.0, 100.0])
    prm = copy.deepcopy(HM.load_params())
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, W_kip=1000.0, system="SMF")
    n = PP.nsp_target(run, b, prm, 1.0)
    prm["nsp"]["push_to_fraction_of_target"] = 12.0 / n["target_disp_in"] + 0.01
    assert PP.nsp_target(run, b, prm, 1.0)["reached_150pct"] is False


# --------------------------------------------------------------------------- B26 + report (portal, both senses)
def test_b26_report_prints_the_site_class_run_and_column_check(tmp_path):
    import time
    from pushover import cli, nonlinear_model as NM
    pkg = _portal(); prm = _fr_params()
    prm["_nsp_settings_used"] = __import__("pushover.postprocess", fromlist=["x"]).validate_nsp_params(prm)
    loads, table = NM.gravity_loads(pkg, prm, verbose=False)
    PG = NM.column_gravity_axials(pkg, loads)

    def push(pkg_, hinges, d, loads_, prm_, **kw):
        kw.update(max_roof_drift=0.06, tail_strategies=())
        return NM.pushover(pkg_, hinges, d, loads_, prm_, verbose=False, **kw)
    runs, results, stats = cli.run_directions(pkg, prm, ["X", "X-"], str(tmp_path), loads, table, PG, time.time(), site_class="C", push=push)
    html = (tmp_path / "pushover_report.html").read_text(encoding="utf-8")
    assert "Site class for C<sub>1</sub>: C" in html and "Eq. 7-38" not in html
    assert "AISC 342-22 C3.4a.2.b" in html and "C3-9 without / with 0.15 permission" in html
    assert "Directions pushed: X, X-" in html
    po = json.load(open(tmp_path / "pushover_package.json"))
    assert set(po["directions"]) == {"X", "X-"}
    n = po["directions"]["X"]["nsp"]["BSE-1N"]
    assert n["site_class"] == "C" and n["C1_site_factor_a"] == 90.0
    ev = [a for a in po["directions"]["X"]["acceptance"].values() if a.get("status") == "evaluated"]
    assert ev, "no hazard level reached on the portal"
    for a in ev:
        dc = a["column_fc"]["worst"]["DC"]
        assert isinstance(dc, float) and dc > 0                              # a number, not a str() fallback
    assert po["directions"]["X-"]["sense"] == -1 and "total" in po["directions"]["X"]["halvings"]
    assert po["site_class_run"] == "C" and po["nsp_settings_used"]
    assert results["X"]["nsp"]["BSE-2N"]["torsion_status"] in ("evaluated", "not_evaluated")


# --------------------------------------------------------------------------- B35 provenance groups
def test_b35_procedure_groups_raise_the_banner_from_template_values():
    from pushover import hinge_models as HM, params_schema as PS
    prm = HM.load_params()
    for g in ("nsp", "gravity_for_pushover", "numerics", "fema_p695"):
        assert g in prm["_unverified"]
    assert prm["_unverified"]["numerics"] == ["post_cap_ratio"]            # solver settings are not spec values
    assert "default_site_class" not in prm["_unverified"]["nsp"]
    job = HM.load_params(os.path.join(EX22, "hinge_params_ex22_aisc342.json"))     # verified job file: cited at the top
    assert "nsp" not in job["_unverified"]
    PS.mark_used(job, "nsp")
    assert job["verified"] is True
    PS.mark_used(prm, "nsp")
    assert prm["verified"] is False and "nsp:" in PS.unverified_text(prm)
