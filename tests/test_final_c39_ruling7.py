"""Final 2026-12-11, item A: AISC 342-22 C3.4a.2.b Eqs. C3-9 / C3-10 / C3-11 by the ruling-7 reading as a COUNTED
verdict check (user decision: "keep ruling 7 and remove ruling B").

Ruling 7: MCx = min(Mpcex at PUF by C3-5 / C3-6, C3-12 / C3-13 on MCxLTB / MCxLB where those limit states apply),
MCy = Mpcey at PUF, mx = my = 1 (grounded: hr20-r12-HR-C39-w1 q1-q6, pdf 74; C3-5 hr20-r12-HR-C39-w2 q3,
SNL-hr20-D-002 q2-q5). NLRHA: judged on the 16.4 suite mean at the B29 precision (2 dp default); per-record values
disclosed, not counted; the H1-1-form envelope (ruling B) informative only. Synthetic columns only (no OpenSees)."""
import importlib.util
import math
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from nlrha import acceptance as AC  # noqa: E402
from pushover import column_fc as CFC  # noqa: E402
from pushover import sections_db as SDB  # noqa: E402

_spec = importlib.util.spec_from_file_location("_x2fix", os.path.join(HERE, "test_nl_r2_16_exception2.py"))
X2 = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(X2)


def _ch16(mode=None, exc2=False, per_record=False):
    ch = X2._ch16(None)                                     # repository default (ruling7)
    ch["force_controlled"]["exception_2"]["apply"] = exc2
    ch["force_controlled"]["per_record_unacceptable"]["apply"] = per_record
    if mode:
        ch["force_controlled"]["column_flexure_interaction"] = mode
    return ch


def _recs(n=11, Pc=300.0, M=3000.0, Mmin=0.0):
    rs = X2._recs(n=n, Pc=Pc, M=M)
    for r in rs:
        for ev in r["col_env"].values():
            ev["Mmin"] = Mmin; ev["conc_c"] = (Pc, M, Mmin); ev["conc_t"] = (ev["Pt"], M, Mmin)
    return rs


def _puf(Pc, Pns=200.0, frac_D=1000.0 / 1250.0, SMS=1.5):
    D = Pns * frac_D
    return (1.2 + 0.12 * SMS) * D + (Pns - D) + 1.3 * max(Pc - Pns, 0.0)          # Eq. (16.4-1), Ie = 1


def _cap():
    return AC._column_caps(X2._frame()[0], 101, X2.PRM, 0.9, 1.0)[5]


def test_repository_default_is_ruling7_and_old_options_remain():
    assert AC.interaction_mode(X2._ch16(None)) == "ruling7" and AC.DEFAULT_INTERACTION == "ruling7"
    for m in ("informative", "verdict", "ruling7"):
        assert AC.interaction_mode({"force_controlled": {"column_flexure_interaction": m}}) == m
    with pytest.raises(ValueError):
        AC.interaction_mode({"force_controlled": {"column_flexure_interaction": "ruling_b"}})


def test_ruling7_c3_9_above_one_fails_the_nlrha_verdict_on_the_mean():
    Pc, M = 300.0, 9000.0
    acc = _evaluate_r7(_recs(Pc=Pc, M=M))
    cap = _cap(); P = _puf(Pc)
    MCx, MCy, basis = CFC.member_strengths(dict(cap["r7"], force_controlled_flexure=False), P, 1.0)
    c39 = M / MCx
    assert c39 > 1.05
    v = acc["verdict"]
    assert v["column_flexure_interaction"] == "ruling7" and v["force_controlled_ok"] is False
    for r in acc["force_controlled_columns"]:
        if r["z_in"] == 0.0:
            assert r["DC_C3_9"] == pytest.approx(c39) and r["DC"] == pytest.approx(c39)
            assert "C3-9 ruling 7" in r["governing"] and "Mean governs" in r["governing"]
            assert r["C3_9_per_record"] == [pytest.approx(c39)] * 11
    assert v["worst_C3_9"] == pytest.approx(c39, rel=1e-6)
    # the same records under the old default ('informative') pass: the change makes the verdict stricter
    inf = X2._evaluate(_recs(Pc=Pc, M=M), ch16=_ch16("informative"))
    assert inf["verdict"]["force_controlled_ok"] is True


def _evaluate_r7(recs, **kw):
    return X2._evaluate(recs, ch16=_ch16(**kw))


@pytest.mark.parametrize("target, ok", [(1.004, True), (0.999, True), (1.006, False)])
def test_ruling7_judged_at_two_decimals_on_the_mean(target, ok):
    """B29: a suite-mean C3-9 of 1.004 passes (1.00 at 2 dp), 1.006 fails."""
    Pc = 300.0
    cap = _cap(); P = _puf(Pc)
    MCx, _, _ = CFC.member_strengths(dict(cap["r7"], force_controlled_flexure=False), P, 1.0)
    acc = _evaluate_r7(_recs(Pc=Pc, M=target * MCx))
    rows = [r for r in acc["force_controlled_columns"] if r["z_in"] == 0.0]
    assert rows and all(r["DC"] == pytest.approx(target) for r in rows)
    assert acc["verdict"]["force_controlled_ok"] is ok


def test_ltb_governed_column_uses_c3_12():
    """W24X76 column, Lb 300 in > Lp: MCx = C3-12 on MCxLTB (no Mp cap, Cb = 1) < Mpcex."""
    sec, Fy, Ry, Lb = "W24X76", 50.0, 1.1, 300.0
    p = SDB.props(sec)
    PCL, KLr = AC.column_Pn(sec, Lb, Fy=Fy)
    r7 = CFC.strength_table(sec, Fy=Fy, FyL=Fy, Fye=Ry * Fy, Lb=Lb, PCL=PCL, KLr=KLr)
    assert r7["MCExLTB"] is not None and r7["MCExLB"] is None                 # compact flange: LTB is the limit state
    P = 0.1 * PCL                                                             # |PUF| / PCL < 0.2 -> C3-12
    MCx, MCy, basis = CFC.member_strengths(r7, P, 1.0)
    assert MCx == pytest.approx((1 - P / (2 * PCL)) * CFC._ltb_uncapped(p, Lb, Ry * Fy))
    b = P / r7["Pye"]
    assert MCx < (1 - b / 2) * r7["MpEx"] and basis[0] == "MCx = C3-12/C3-13 on MCxLTB"
    cap = dict(r7=r7, phiPn=0.9 * PCL, phiTn=0.9 * Fy * p["A"], phiMnx=1.0, phiMny=1.0, MCEx=r7["MpEx"], MCEy=r7["MpEy"], Pye=r7["Pye"])
    flex = dict(major="deformation", minor="deformation", modelled={})
    # Qns = 0, frac_D = 1: PUF = 1.3 x Pc
    c = AC._fc_column_check(dict(Pc=P / 1.3, Pt=None, Mmaj=0.9 * MCx, Mmin=0.0), dict(P=0.0, Mmaj=0.0, Mmin=0.0), cap, flex,
                            1.0, 1.5, 1.0, 1.3, "ruling7")
    assert c["DC_C3_9"] == pytest.approx(0.9) and c["C3_9_strengths"]["basis"][0] == "MCx = C3-12/C3-13 on MCxLTB"
    assert c["DC_C3_11"] == pytest.approx(P / PCL) and c["DC_C3_10"] == pytest.approx(P / (0.75 * r7["Pye"]))
    assert c["C3_9_in_verdict"] and c["DC"] == pytest.approx(max(0.9, c["DC_axial"], c["DC_C3_10"], c["DC_C3_11"]))
    # ruling B (H1-1 form, MCx = MCEx with the axial term) is returned, labelled, not counted
    assert c["DC_H1_info"] is not None and "not counted" in c["DC_H1_info_label"]


def test_h1_envelope_is_informative_and_per_record_c3_9_is_not_counted():
    """Ruling B removed: the non-concurrent H1-1-form envelope is labelled informative only; the per-record 16.4.1.1
    item 3 screen keeps the axial checks (C3-9 values disclosed, not counted)."""
    acc = _evaluate_r7(_recs(Pc=300.0, M=9000.0), per_record=True)
    v = acc["verdict"]
    assert "informative only, not counted" in v["column_flexure_interaction_basis"]
    assert v["force_controlled_ok"] is False and v["n_fc_unacceptable"] == 0 and v["n_unacceptable"] == 0
    for r in acc["force_controlled_columns"]:
        assert r["envelope_counted"] is False
        assert "non-concurrent envelope of mean peaks" in r["governing"] and "informative only, not counted" in r["governing"]
        assert r["DC_H1_info"] is not None
    assert v["worst_H1_info"] is not None


def test_exception_2_with_ruling7_keeps_the_c3_9_terms():
    """A qualifying column under Exception 2: the Eq. (16.4-3) compression is the PUF of the ruling-7 C3-9 / C3-10 /
    C3-11, all counted (Exception 2 relaxes the axial demand only)."""
    acc = X2._evaluate(_recs(Pc=600.0, M=3000.0), ch16=_ch16(exc2=True))
    cap = _cap()
    base = next(r for r in acc["force_controlled_columns"] if r["z_in"] == 0.0)
    e = base["exception_2"]
    assert e["qualifies"] and e["C3_9_in_verdict"] and e["DC_C3_9"] is not None
    MCx, _, _ = CFC.member_strengths(dict(cap["r7"], force_controlled_flexure=False), e["Pr_16_4_3"], 1.0)
    assert e["DC_C3_9"] == pytest.approx(3000.0 / MCx)
    assert e["DC_C3_11"] == pytest.approx(e["Pr_16_4_3"] / cap["r7"]["PCL"])
    assert e["DC"] == pytest.approx(max(e["DC_C3_9"], e["DC_16_4_3"], e["DC_C3_10"], e["DC_C3_11"]))


def test_nsp_column_check_counted_at_two_decimals():
    blk = lambda dc: dict(worst=dict(DC=dc), mode="verdict")
    assert CFC.fails(blk(1.004)) is False and CFC.fails(blk(1.006)) is True
    assert CFC.fails(dict(worst=dict(DC=1.5), mode="informative")) is None
    assert CFC.settings({})["mode"] == "verdict"                              # NSP default: counted


def test_nlrha_report_states_ruling7_counted_and_h1_informative(tmp_path):
    import copy, pathlib, types
    sys.path.insert(0, HERE)
    import test_scopefix_nlrha_core as T  # noqa: E402
    from nlrha import report as RP, ground_motions as GM
    pkg, meta, specs = T._gravity_frame()
    pkg.name = "synthetic"; pkg.root = pathlib.Path(str(tmp_path))
    pkg.basis = types.SimpleNamespace(SDS=1.0, SD1=0.6, R=8, Cd=5.5, Om0=3, Ie=1.0, system="SMF", sources={}, by_dir={}, L_floor_psf=None)
    gm, chosen = GM.select_and_scale(T._lib(), 1.0, 0.6, 8.0, 0.2, 2.0, n_select=11, verbose=False, sf_bounds=None)
    recs = T.T16._recs(Pc=300.0, M=9000.0)
    for i, r in enumerate(recs):
        r["hinges_meta"] = meta; r["specs"] = specs; r["record"] = chosen[i]["id"]; r["sf"] = chosen[i]["sf"]
    ch = T._ch_apply(True); ch["damping"].update(xi_used=0.025, integrator="hht", dt_s=0.01)
    assert AC.interaction_mode(ch) == "ruling7"
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False, ratio=0.25, share_L0_lt_100=1.0, basis={})
    acc = AC.evaluate(recs, pkg, ch, {c: 200.0 for c in (101, 102, 103, 104)}, split, 1.5, Ie=1.0, rc="I_II", prm=T.T16.PRM,
                      planned=[dict(record=c["id"]) for c in chosen], suite_size=11, snow_col={}, gm=gm)
    AC.combine_no_live(acc, None, False)
    html = open(RP.write(str(tmp_path), pkg, ch, T.T16.PRM, gm, recs, acc, [], split, dict(T1x=1.0, T1y=0.9), 1.0), encoding="utf-8").read()
    for s in ("ruling 7", "<b>counted</b> on the 16.4 suite mean", "informative only, not counted",
              "Runs at 60c97e20 / c86cb29 scored C3-9 as informative", "column_flexure_interaction = ruling7"):
        assert s in html, s
