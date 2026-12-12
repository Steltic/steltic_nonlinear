"""RF-18 (Ex8 loop 1, NSP Y, W14X342 base column): with PUF >= PCL the C3-12 / C3-13 strength reaches zero, the old
1e-9 floor of member_strengths turned it into C3-9 = 1.87e12. AISC 342-22 C3.4a.2b (plan snl-rf18-19-w1 q7-q9, pdf
74 / 77): C3-9, C3-10 and C3-11 in compression with m = 1; at PUF >= PCL C3-11 is not met and the flexural strength is
exhausted. Now: an AXIAL FAILURE is reported, C3-9 is not evaluable (None) and the D/C is the axial term, in the NSP
check (pushover.column_fc) and in the NLRHA ruling-7 and Exception-2 paths (nlrha.acceptance).

RF-19: see the tests further down (gravity shear-tab rotation limits, AISC 342-22 Table C5.7)."""
import importlib.util
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from nlrha import acceptance as AC  # noqa: E402
from pushover import column_fc as CFC  # noqa: E402

_spec = importlib.util.spec_from_file_location("_x2fix_rf18", os.path.join(HERE, "test_nl_r2_16_exception2.py"))
X2 = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(X2)


def _ltb_column():
    """W24X76, Lb = 300 in: LTB-governed, so MCx = C3-12 / C3-13 on MCxLTB, which reaches 0 at PUF = PCL."""
    sec, Fy, Ry, Lb = "W24X76", 50.0, 1.1, 300.0
    PCL, KLr = AC.column_Pn(sec, Lb, Fy=Fy)
    r7 = CFC.strength_table(sec, Fy=Fy, FyL=Fy, Fye=Ry * Fy, Lb=Lb, PCL=PCL, KLr=KLr)
    assert r7["MCExLTB"] is not None
    return r7, PCL


@pytest.mark.parametrize("ratio", [1.0, 1.05, 1.3])
def test_rf18_nsp_end_check_reports_axial_failure_not_c3_9_1e12(ratio):
    r7, PCL = _ltb_column()
    cap = dict(r7, force_controlled_flexure=False)
    P = ratio * PCL
    MCx, MCy, _ = CFC.member_strengths_raw(cap, P, 1.0)
    assert MCx <= 0.0 and CFC.axial_failure(MCx, MCy)
    assert CFC.member_strengths(cap, P, 1.0)[0] == pytest.approx(1e-9)          # the floored strength stays for readers
    r = CFC._end_check(P, 500.0, 50.0, cap, 1.0, "major", oop_permission=True)
    assert r["axial_failure"] is True and r["C3_9"] is None and r["C3_9_with_permission"] is None
    assert r["C3_11"] == pytest.approx(ratio) and r["DC_axial_failure"] == pytest.approx(max(ratio, P / r7["Pye"]))
    assert r["DC"] == pytest.approx(max(r["C3_10"], r["C3_11"], r["DC_axial_failure"])) and 1.0 <= r["DC"] < 10.0
    assert r["MCx"] == 0.0 and "axial failure (RF-18)" in r["axial_failure_text"]


def test_rf18_nsp_below_pcl_keeps_c3_9():
    r7, PCL = _ltb_column()
    cap = dict(r7, force_controlled_flexure=False)
    P = 0.9 * PCL
    MCx, MCy, _ = CFC.member_strengths_raw(cap, P, 1.0)
    r = CFC._end_check(P, 0.5 * MCx, 0.0, cap, 1.0, "major", oop_permission=False)
    assert r["axial_failure"] is False and r["C3_9"] == pytest.approx(0.5) and r["C3_11"] == pytest.approx(0.9)


def test_rf18_nsp_report_and_summary_show_the_axial_failure():
    from pushover import report_supplement as RS
    r7, PCL = _ltb_column()
    cap = dict(r7, force_controlled_flexure=False)
    rows = []
    for tag, ratio in ((11, 1.05), (12, 0.6)):
        P = ratio * PCL
        r = CFC._end_check(P, 400.0, 20.0, cap, 1.0, "major", oop_permission=True)
        rows.append(dict(r, tag=tag, section="W24X76", z_in=0.0, end="i", gamma_chi=1.3, combo="primary", in_compression=True))
    worst = dict(DC=max(r["DC"] for r in rows), C3_9=max(r["C3_9"] for r in rows if r["C3_9"] is not None),
                 C3_9_without_permission=None, C3_9_with_permission=None, C3_10=max(r["C3_10"] for r in rows),
                 C3_11=max(r["C3_11"] for r in rows), n_axial_failure=1, axial_failure_columns=["W24X76 11"])
    cf = dict(n=2, n_tension=0, rows=rows, worst=worst, governing=rows[0], mode="verdict", perf="CP", basis="b", permission="p")
    html = RS._column_fc_html(cf, "CP")
    assert "AXIAL FAILURE (C3-9 not evaluable)" in html and "Axial failure at 1 column(s) (W24X76 11)" in html
    assert "e+" not in html                                                     # no 1e12-style C3-9


def test_rf18_nlrha_ruling7_reports_axial_failure():
    r7, PCL = _ltb_column()
    cap = dict(r7=r7, phiPn=0.9 * PCL, phiTn=1000.0, phiMnx=1.0, phiMny=1.0, MCEx=r7["MpEx"], MCEy=r7["MpEy"], Pye=r7["Pye"])
    flex = dict(major="deformation", minor="deformation", modelled={})
    # Qns = 0, frac_D = 1: PUF = 1.3 x Pc
    c = AC._fc_column_check(dict(Pc=1.1 * PCL / 1.3, Pt=None, Mmaj=2000.0, Mmin=0.0), dict(P=0.0, Mmaj=0.0, Mmin=0.0), cap, flex,
                            1.0, 1.5, 1.0, 1.3, "ruling7")
    assert c["axial_failure"] is True and c["DC_C3_9"] is None
    assert c["DC_C3_11"] == pytest.approx(1.1) and 1.0 < c["DC"] < 10.0
    assert c["DC"] == pytest.approx(max(c["DC_axial"], c["DC_C3_10"], c["DC_C3_11"], c["DC_axial_failure"]))
    ok = AC._fc_column_check(dict(Pc=0.5 * PCL / 1.3, Pt=None, Mmaj=2000.0, Mmin=0.0), dict(P=0.0, Mmaj=0.0, Mmin=0.0), cap, flex,
                             1.0, 1.5, 1.0, 1.3, "ruling7")
    assert ok["axial_failure"] is False and ok["DC_C3_9"] is not None


def _ch16(exc2=False):
    ch = X2._ch16(None)
    ch["force_controlled"]["exception_2"]["apply"] = exc2
    ch["force_controlled"]["per_record_unacceptable"]["apply"] = False
    return ch


def _recs(Pc, M=3000.0, n=11):
    rs = X2._recs(n=n, Pc=Pc, M=M)
    for r in rs:
        for ev in r["col_env"].values():
            ev["Mmin"] = 0.0; ev["conc_c"] = (Pc, M, 0.0); ev["conc_t"] = (ev["Pt"], M, 0.0)
    return rs


def _pcl():
    cap = AC._column_caps(X2._frame()[0], 101, X2.PRM, 0.9, 1.0)[5]
    return cap["r7"]["PCL"], cap["r7"]["Pye"]


@pytest.mark.parametrize("exc2", [False, True])
def test_rf18_nlrha_suite_lists_the_axial_failure_and_fails(exc2):
    PCL, Pye = _pcl()
    acc = X2._evaluate(_recs(Pc=1.2 * PCL), ch16=_ch16(exc2))
    v = acc["verdict"]
    assert v["force_controlled_ok"] is False
    assert v["columns_axial_failure"], v.get("columns_axial_failure")
    dcs = [r["DC"] for r in acc["force_controlled_columns"]]
    assert max(dcs) < 100.0                                                     # no 1e12
    base = [r for r in acc["force_controlled_columns"] if r.get("axial_failure")]
    assert base and all(r["DC"] >= 1.0 and r.get("DC_C3_9") is None for r in base)
    if not exc2:
        assert all(r["n_records_axial_failure"] == 11 and "axial failure (RF-18)" in r["axial_failure_note"] for r in base)
    if v.get("worst_C3_9") is not None:
        assert v["worst_C3_9"] < 100.0


# --------------------------------------------------------------------------- RF-19
import copy  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from nlrha import gravity_connections as GC  # noqa: E402

sys.path.insert(0, HERE)
from test_scopefix_c1_unacceptable import _grav_recs, _run  # noqa: E402
from test_scopefix_nlrha_core import _ch_apply, _gravity_frame  # noqa: E402


def test_rf19_table_c5_7_hand_values():
    # with slab, dbg 12 in, dmax 11.85 in, g 0.5 in: min(0.15 - 0.0036 x 12, 0.5 / 11.85 - 0.02)
    assert GC.limit(True, 12.0, 11.85, 0.5) == pytest.approx(0.5 / 11.85 - 0.02)
    # without slab, a wide gap: the dbg expression governs
    assert GC.limit(False, 12.0, 6.0, 3.0) == pytest.approx(0.15 - 0.0036 * 12.0)
    assert GC.limit(True, 12.0, 6.0, 3.0, perf="IO") == pytest.approx(0.014 - 0.0001 * 12.0)
    assert GC.limit(False, 12.0, 6.0, 3.0, perf="IO") == pytest.approx(0.075 - 0.0018 * 12.0)
    assert GC.limit(True, 50.0, 6.0, 3.0) == 0.0                                 # footnote [a]: not below 0
    assert GC.limit(True, 12.0, 40.0, 0.5) == 0.0                                # g / dmax - 0.02 < 0 -> 0
    assert GC.limit(True, None, 6.0, 0.5) is None


def _pkg(calc=None, sched=None):
    return SimpleNamespace(calc=calc or {}, schedule=sched or {1: {"section": "W24X62"}, 2: {"section": "W24X62"}, 3: {"section": "W16X26"}})


def test_rf19_precedence_user_export_group_default():
    from pushover import sections_db as SDB
    beams = {1: 120.0, 2: 120.0, 3: 240.0}
    end = lambda **k: dict(dict(type="single_plate", composite_slab=True, n_bolts=5, bolt_pitch_in=3.0, d1_in=10.0, d2_in=13.7, gap_in=0.5), **k)
    exp = dict(schema=GC.SCHEMA, by_element={"1": dict(end_i=end(), end_j=end(gap_in=0.75))},
               by_group={"W24X62": end(default_used=["gap_in"], connection_ids=["conn-floor-W24X62"])})
    caps = GC.beam_capacities(_pkg(dict(gravity_connection_geometry=exp)), beams, {})
    assert caps[1]["source"] == "HR export by_element" and caps[1]["cap"] == pytest.approx(min(0.15 - 0.0036 * 12, 0.5 / 13.7 - 0.02))
    assert caps[2]["source"].startswith("HR export by_group") and caps[2]["hr_defaults"] == ["gap_in"]
    d = SDB.props("W16X26")["d"]
    assert caps[3]["source"] == "default" and caps[3]["default_used"] and caps[3]["cap"] == pytest.approx(GC.limit(True, d, d / 2, 0.5))
    user = GC.beam_capacities(_pkg(dict(gravity_connection_geometry=exp)), beams, {"gravity_system": {"connection_rotation_capacity_rad": 0.03}})
    assert all(c["cap"] == 0.03 and c["source"] == "user" for c in user.values())
    other = GC.beam_capacities(_pkg(dict(gravity_connection_geometry=dict(schema=GC.SCHEMA, by_element={"1": dict(end_i=dict(type="double_angle"))}))), {1: 0.0}, {})
    assert other[1]["cap"] is None and "double_angle" in other[1]["basis"]
    st = GC.storey_capacities(caps, beams, [120.0, 240.0])
    assert st[0]["cap"] == pytest.approx(min(caps[1]["cap"], caps[2]["cap"])) and st[1]["default_used"]


def test_rf19_item4_and_gravity_check_use_the_export_and_disclose_the_default():
    pkg, meta, specs = _gravity_frame()
    recs = _grav_recs()
    for r in recs:
        r["peak_story_drift"] = [[0.01, 0.01], [0.01, 0.01]]
    recs[5]["peak_story_drift"] = [[0.03, 0.03], [0.03, 0.03]]
    # default geometry: evaluated, R5 flagged, the default listed as an open item of 16.4.2.3
    acc = _run(copy.deepcopy(recs), _ch_apply(True), pkg, meta, specs)
    it = acc["verdict"]["unacceptable_item4"]
    assert it["status"] == "evaluated" and GC.DEFAULT_TEXT in it["basis"]
    g = acc["gravity_system"]
    assert g["beams"] and all(b["capacity_rad"] is not None and b["default_geometry"] for b in g["beams"])
    assert g["beams"][0]["capacity_rad"] == pytest.approx(GC.limit(True, 23.9, 23.9 / 2, 0.5), rel=1e-3)   # W24X76
    assert any("RF-19" in o for o in g["open_items"])
    # an HR export with a generous geometry (no slab, wide gap): 3 % is within 0.15 - 0.0036 x 6 = 0.128 -> no flag
    beams = AC.gravity_system_beams(pkg)
    e = dict(type="single_plate", composite_slab=False, dbg_in=6.0, d1_in=5.0, d2_in=5.0, gap_in=2.0)
    pkg.calc = dict(getattr(pkg, "calc", None) or {}, gravity_connection_geometry=dict(
        schema=GC.SCHEMA, by_element={str(t): dict(end_i=e, end_j=e) for t in beams}))
    acc2 = _run(copy.deepcopy(recs), _ch_apply(True), pkg, meta, specs)
    it2 = acc2["verdict"]["unacceptable_item4"]
    assert it2["status"] == "evaluated" and it2["n_records"] == 0 and "HR export by_element" in it2["basis"]
    assert GC.DEFAULT_TEXT not in it2["basis"]
