"""RF-22: AISC 342-22 C5.4a.1.a.1 (a), (b), (d) modifiers per FR hinge end (pushover.joint_modifiers).

Grounded: plans rf-c3-SNL-001 (C5.4a.1, Eq. C5-21, C4.3a, J10.6) and rf-c3-SNL-002 (LCL, Lcf, C5-15..C5-19, tp).
Frame: one storey, two bays along X; W14X730 columns (strong axis resisting X) at x = 0, 360, 720 in; FR beams at
z = 180 in. The end joints are one-sided, the middle joint two-sided."""
import copy
import math
import os
import sys
from types import SimpleNamespace

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from pushover import hinge_models as HM, joint_modifiers as JM, sections_db as SDB  # noqa: E402

COL, BEAM = "W14X730", "W36X194"
FYE = 50.0 * 1.1


def _el(tag, n1, n2, transf, kind):
    return dict(tag=tag, n1=n1, n2=n2, A=1.0, E=29000.0, G=11200.0, J=1.0, Iy=1.0, Iz=1.0, transf=transf, release=[])


def _pkg(pz=None, cp=None, col_transf=1):
    nodes = {1: (0.0, 0.0, 0.0), 2: (360.0, 0.0, 0.0), 3: (720.0, 0.0, 0.0),
             11: (0.0, 0.0, 180.0), 12: (360.0, 0.0, 180.0), 13: (720.0, 0.0, 180.0)}
    els = [_el(101, 1, 11, col_transf, "col"), _el(102, 2, 12, col_transf, "col"), _el(103, 3, 13, col_transf, "col"),
           _el(201, 11, 12, 3, "beam"), _el(202, 12, 13, 3, "beam")]
    sched = {101: dict(section=COL, member="col"), 102: dict(section=COL, member="col"), 103: dict(section=COL, member="col"),
             201: dict(section=BEAM, member="beam"), 202: dict(section=BEAM, member="beam")}
    model = SimpleNamespace(nodes=nodes, elements=els, diaphragms=[],
                            transfs={1: ("PDelta", 0.0, 1.0, 0.0), 2: ("PDelta", 1.0, 0.0, 0.0), 3: ("Linear", 0.0, 0.0, 1.0)})
    cd = {}
    if pz is not None:
        cd["panel_zone"] = dict(by_joint=pz)
    if cp is not None:
        cd["continuity_plates"] = dict(by_joint=cp)
    return SimpleNamespace(model=model, schedule=sched, calc=dict(capacity_design=cd))


def _prm(mods=(), mode=None):
    bf = dict(mode="fr_connection", a_expr="0.55*(h/tw)**-0.5*(bf/(2*tf))**-0.7*(Lb/ry)**-0.5*(L/d)**0.8", a_max=0.07,
              b_abs=0.07, c_residual=0.3, IO_frac_of_a=0.5, LS_frac_of_b=0.75, CP_frac_of_b=1.0, Lb_over_ry=40.0,
              Mc_over_My=1.1, modifiers=list(mods))
    if mode:
        bf["joint_modifiers"] = mode
    return dict(material=dict(Fy_ksi=50.0, Ry_expected=1.1), beam_flexure=bf)


_PZ0 = [dict(joint="L1 interior joint, column W14X730, beams W36X194 + W36X194", doubler_in=0.0),
        dict(joint="L1 frame-end joint, column W14X730, beams W36X194", doubler_in=0.0)]


def _vpz_ratio(n_beams, span=360.0, h=180.0):
    """Eq. C5-21 / C4.3a by hand (PG = 0)."""
    pc, pb = SDB.props(COL), SDB.props(BEAM)
    vpz = (n_beams * pb["Sx"] * FYE / pb["d"]) * (span / (span - pc["d"])) * ((h - pb["d"]) / h)
    vye = 0.60 * FYE * pc["d"] * pc["tw"]
    return vpz / vye


def test_one_sided_joint_outside_the_band_two_sided_inside():
    r1, r2 = _vpz_ratio(1), _vpz_ratio(2)
    assert r1 < 0.6 and 0.6 <= r2 <= 0.9                         # the frame is chosen so
    pl = JM.plan(_pkg(pz=_PZ0), _prm(), None)
    end_one = pl[(201, 1)]                                       # beam 201 at node 11 (frame end)
    mid = pl[(201, 2)]                                           # beam 201 at node 12 (interior, two beams)
    assert end_one["computed"]["b"]["value"] == pytest.approx(r1, rel=1e-9) and not end_one["computed"]["b"]["met"]
    assert mid["computed"]["b"]["value"] == pytest.approx(r2, rel=1e-9) and mid["computed"]["b"]["met"]
    assert end_one["computed"]["b"]["factor"] == 0.8 and mid["computed"]["b"]["factor"] == 1.0
    # (a): tcf of W14X730 (4.91 in) >= bbf/5.2 of W36X194 -> condition (i) met at both
    assert end_one["computed"]["a"]["met"] and mid["computed"]["a"]["met"]
    # (d): Lcf = 360 - 2 x d_col/2 = 337.6 in, Lcf/db = 9.25 >= 8 -> no modification
    lcf = 360.0 - SDB.props(COL)["d"]
    r = lcf / SDB.props(BEAM)["d"]
    assert r >= 8.0 and end_one["computed"]["d"]["value"] == pytest.approx(r) and end_one["computed"]["d"]["factor"] == 1.0
    # the hinge ends of ONE beam section differ: a and b scaled by the end's own product
    prm = _prm()
    h1 = HM.beam_hinge(BEAM, 360.0, prm, tag=201, end=1, joint_info=end_one)
    h2 = HM.beam_hinge(BEAM, 360.0, prm, tag=201, end=2, joint_info=mid)
    assert h1.a_pl / h2.a_pl == pytest.approx(0.8) and h1.b_pl / h2.b_pl == pytest.approx(0.8)
    assert any("RF-22 computed (b) VPZ/Vye" in f for f in h1.flags) and any(JM.LCL_NOTE == f for f in h1.flags)


def test_computed_value_replaces_the_file_modifier_of_the_same_condition():
    mods = [dict(factor=0.8, why="AISC 342-22 C5.4a.1.a.1(b): x0.8 on every FR hinge (per-section only)"),
            dict(factor=0.98, why="C5.4a.1.a.1(d): Lcf/db 7.9", sections=[BEAM]),
            dict(factor=0.9, why="engineer's extra reduction", sections=[BEAM])]          # no condition: applied as before
    prm = _prm(mods)
    pl = JM.plan(_pkg(pz=_PZ0), prm, None)
    mid = pl[(201, 2)]
    h = HM.beam_hinge(BEAM, 360.0, prm, tag=201, end=2, joint_info=mid)
    base = HM.beam_hinge(BEAM, 360.0, _prm([]), tag=201, end=2, joint_info=mid)
    assert h.a_pl / base.a_pl == pytest.approx(0.9)                   # only the unconditioned modifier on top
    assert not any("file modifier x0.80" in f for f in h.flags)


def test_fallback_when_the_joint_data_are_missing():
    pz = [dict(joint="L1 interior joint, column W14X730, beams W33X141 + W33X141", doubler_in=0.5)]   # no match, not all zero
    mods = [dict(factor=0.8, why="C5.4a.1.a.1(b) global x0.8", condition="b")]
    pl = JM.plan(_pkg(pz=pz), _prm(mods), None)
    v = pl[(201, 2)]
    assert "b" not in v["computed"] and "panel-zone thickness unknown" in v["missing"]["b"]
    h = HM.beam_hinge(BEAM, 360.0, _prm(mods), tag=201, end=2, joint_info=v)
    full = HM.beam_hinge(BEAM, 360.0, _prm(mods), tag=201, end=2, joint_info=dict(v, missing={}, computed=dict(v["computed"], b=dict(factor=1.0, met=True, value=0.7, basis="(b) test"))))
    assert h.a_pl / full.a_pl == pytest.approx(0.8)
    assert any(f.startswith("RF-22 fallback (panel-zone thickness unknown") and "file modifier x0.80" in f for f in h.flags)
    # no file modifier either -> the conservative x0.8, disclosed
    h0 = HM.beam_hinge(BEAM, 360.0, _prm([]), tag=201, end=2, joint_info=v)
    assert h0.a_pl / full.a_pl == pytest.approx(0.8)
    assert any("not computable from the joint data and no file modifier -> conservative x0.8" in f for f in h0.flags)


def test_weak_axis_joint_falls_back():
    pl = JM.plan(_pkg(pz=_PZ0, col_transf=2), _prm(), None)          # columns bend about the other axis: web joints
    v = pl[(201, 1)]
    assert set(v["missing"]) == {"a", "b"} and "web" in v["missing"]["b"]
    assert v["computed"]["d"]["value"] == pytest.approx((360.0 - SDB.props(COL)["tw"]) / SDB.props(BEAM)["d"])


def test_continuity_plate_conditions():
    # W14X90 column (tcf 0.71 in) with W36X194 beams (bbf 12.1 in): tcf < bbf/7 -> (iii) needs t > tbf (1.26 in)
    global COL
    col0, COL = COL, "W14X90"
    try:
        pc, pb = SDB.props(COL), SDB.props(BEAM)
        assert pc["tf"] < pb["bf"] / 7.0
        for t, ok in ((pb["tf"], False), (pb["tf"] + 0.125, True), (0.0, False)):
            cp = [dict(joint="L1 frame-end joint, column W14X90, beams W36X194", continuity_plates_in=t),
                  dict(joint="L1 interior joint, column W14X90, beams W36X194 + W36X194", continuity_plates_in=t)]
            pkg = _pkg(pz=[dict(joint=j["joint"], doubler_in=0.0) for j in cp], cp=cp)
            for s in pkg.schedule.values():
                if s["member"] == "col":
                    s["section"] = COL
            a = JM.plan(pkg, _prm(), None)[(201, 1)]["computed"]["a"]
            assert a["met"] is ok and a["factor"] == (1.0 if ok else 0.8), (t, a)
        pkg = _pkg(pz=_PZ0)                                         # no continuity record and tcf < bbf/5.2 -> missing
        for s in pkg.schedule.values():
            if s["member"] == "col":
                s["section"] = COL
        assert "continuity_plates" in JM.plan(pkg, _prm(), None)[(201, 1)]["missing"]["a"]
    finally:
        COL = col0


def test_section_mode_keeps_the_earlier_behaviour_and_new_targets():
    mods = [dict(factor=0.8, why="C5.4a.1.a.1(b) global"), dict(factor=0.5, why="end j of 201 only", elements=[201], end="j"),
            dict(factor=0.7, why="joint 11 only", joints=[11])]
    prm = _prm(mods, mode="section")
    assert JM.plan(_pkg(pz=_PZ0), prm, None) == {}
    ref = HM.beam_hinge(BEAM, 360.0, _prm([], mode="section"), tag=201)
    hi = HM.beam_hinge(BEAM, 360.0, prm, tag=201, end=1, joint_info=dict(node=11))
    hj = HM.beam_hinge(BEAM, 360.0, prm, tag=201, end=2, joint_info=dict(node=12))
    assert hi.a_pl / ref.a_pl == pytest.approx(0.8 * 0.7) and hj.a_pl / ref.a_pl == pytest.approx(0.8 * 0.5)
    with pytest.raises(ValueError):
        JM.mode(_prm(mode="joint"))


def test_condition_read_from_the_citation():
    assert JM.condition_of(dict(why="x0.8 C5.4a.1.a.1(b): panel zone")) == "b"
    assert JM.condition_of(dict(why="anything", condition="D")) == "d"
    assert JM.condition_of(dict(why="no citation")) is None


def test_hr_label_form_column_and_beams_not_swapped():
    from pushover import package_reader as PR
    recs = PR.pz_doublers(_pkg(pz=_PZ0))
    assert recs[0]["column"] == "W14X730" and recs[0]["beams"] == ["W36X194", "W36X194"] and recs[0]["level"] == 1


def test_short_span_modifier_d():
    pkg = _pkg(pz=_PZ0)
    for n, x in ((12, 300.0), (2, 300.0), (13, 600.0), (3, 600.0)):                      # spans of 300 in
        pkg.model.nodes[n] = (x, 0.0, pkg.model.nodes[n][2])
    v = JM.plan(pkg, _prm(), None)[(201, 1)]["computed"]["d"]
    r = (300.0 - SDB.props(COL)["d"]) / SDB.props(BEAM)["d"]
    assert r < 8.0 and v["value"] == pytest.approx(r) and v["factor"] == pytest.approx(0.5 ** ((8.0 - r) / 3.0))


def test_scissors_panel_zone_skips_modifier_b():
    prm = _prm([dict(factor=0.8, why="C5.4a.1.a.1(b) global")]); prm["panel_zones"] = dict(mode="scissors")
    v = JM.plan(_pkg(pz=_PZ0), prm, None)[(201, 1)]
    assert v["computed"]["b"]["factor"] == 1.0 and "scissors" in v["computed"]["b"]["basis"]
    h = HM.beam_hinge(BEAM, 360.0, prm, tag=201, end=1, joint_info=v)
    assert not any("file modifier" in f for f in h.flags) and JM.LCL_NOTE not in h.flags
