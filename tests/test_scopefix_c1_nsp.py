"""Scope fix 2026-12, C1 NSP items: C1-19 (alpha_P-Delta from the governing storey). Synthetic capacity curves only."""
import copy, os, sys
import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


def _run(soft_top=True):
    u = np.linspace(0, 40.0, 400); V = np.minimum(200.0 * u, 500.0 + 4.0 * u)
    f1 = 0.2 if soft_top else 0.5
    return dict(rec=dict(u=list(u), V=list(V), story_u=[[x * f1, x] for x in u]), H=240.0, heights=[120.0, 120.0],
                pattern=dict(T1=0.8, phi={1: 0.5, 2: 1.0}, masses={1: 1.0, 2: 1.0}, F={1: 1.0 / 3.0, 2: 2.0 / 3.0}),
                gravity_table_QG=[100.0, 100.0])


def test_c1_19_storey_thetas_hand_values():
    from pushover import postprocess as PP
    run = _run()
    i = 100; x = run["rec"]["u"][i]; Vb = run["rec"]["V"][i]
    th = PP.storey_thetas(run, i)
    assert th[0] == pytest.approx(200.0 * 0.2 * x / (Vb * 120.0))
    assert th[1] == pytest.approx(100.0 * 0.8 * x / (Vb * 2.0 / 3.0 * 120.0))
    assert PP.storey_thetas(dict(rec=dict(story_u=[[1.0]], V=[0.0]), heights=[1.0]), 0) == []


def test_c1_19_governing_storey_lowers_mu_max_and_first_restores():
    from pushover import postprocess as PP, package_reader as PR, hinge_models as HM
    prm = copy.deepcopy(HM.load_params())
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, W_kip=1000.0, system="SMF")
    run = _run()
    n = PP.nsp_target(run, b, prm, 1.5)
    assert n["alpha_PDelta_storey"] == 2 and n["alpha_PDelta"] < -n["theta_story1_elastic"]
    prm1 = copy.deepcopy(prm); prm1["nsp"]["alpha_pdelta_storey"] = "first"
    m = PP.nsp_target(run, b, prm1, 1.5)
    assert m["alpha_PDelta"] == pytest.approx(-m["theta_story1_elastic"]) and m["alpha_PDelta_storey"] == 1
    assert n["mu_max"] <= m["mu_max"] and n["target_disp_in"] == pytest.approx(m["target_disp_in"])
    prm2 = copy.deepcopy(prm); prm2["nsp"]["alpha_pdelta_storey"] = "middle"
    with pytest.raises(ValueError):
        PP.validate_nsp_params(prm2)


def test_c1_22_dc_rule_option():
    from pushover import performance as PF, postprocess as PP, hinge_models as HM
    assert PF.dc_limit(0.01, 0.03, 0.015) == pytest.approx(0.015)                  # default: lower of both
    assert PF.dc_limit(0.01, 0.03, 0.025) == pytest.approx(0.02)
    assert PF.dc_limit(0.01, 0.03, 0.025, "a_point") == pytest.approx(0.025)       # a point alone
    assert PF.dc_limit(0.01, 0.03, None, "a_point") == pytest.approx(0.02)         # no a point: half-way
    prm = copy.deepcopy(HM.load_params())
    assert PF.dc_rule(prm) == "lower_of_both"
    prm["nsp"]["dc_rule"] = "a_point"; assert PF.dc_rule(prm) == "a_point"
    prm["nsp"]["dc_rule"] = "halfway"
    with pytest.raises(ValueError):
        PP.validate_nsp_params(prm)


def test_c1_21_bpon_scope_note():
    from pushover import report_supplement as RS
    assert "structural performance levels" in RS.BPON_SCOPE_NOTE and "nonstructural" in RS.BPON_SCOPE_NOTE


def test_c1_24_ebf_brace_lower_gamma_chi_governs_when_seismic_unloads():
    """ASCE 41-23 7.5.3.2.3: gravity compression 300 kip, seismic action reducing it to 100 kip -> gamma chi = 1.0
    gives the larger compression (100) than gamma chi 1.3 (40)."""
    from pushover import postprocess as PP, hinge_models as HM
    from nlrha import acceptance as AC
    prm = HM.load_params(); prm.setdefault("brace_axial", {})["Fy_ksi"] = 50.0
    run = dict(ebf_brace_tags=[6], ebf_braces={6: dict(section="HSS8X8X1/2", Lc_in=220.0, z=144.0)},
               rec=dict(ebf_N=[[-300.0], [-100.0]]))
    f = PP.ebf_brace_fc_nsp(run, 1, prm)
    Pn = AC.column_Pn("HSS8X8X1/2", 220.0, Fy=50.0)[0]
    assert f["worst_DC"]["CP"] == pytest.approx(100.0 / Pn)
    assert f["rows"][0]["gamma_chi_governing"]["CP"] == 1.0 and "C1-24" in f["basis"]
    # seismic increasing the compression: the factored gamma chi still governs
    run["rec"]["ebf_N"] = [[-10.0], [-400.0]]
    g = PP.ebf_brace_fc_nsp(run, 1, prm)
    assert g["worst_DC"]["CP"] == pytest.approx((1.3 * 390.0 + 10.0) / Pn) and g["rows"][0]["gamma_chi_governing"]["CP"] == pytest.approx(1.3)
