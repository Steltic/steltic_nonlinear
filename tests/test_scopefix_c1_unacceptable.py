"""Scope fix 2026-12, C1 items: C1-11 (ASCE 7-22 16.4.1.1 item 4, gravity-beam shear connections per record) and
C1-12 (16.4.1.1 item 6, residual storey drift per record for h_n > 240 ft). Synthetic records only."""
import copy, os, sys

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
from nlrha import acceptance as AC  # noqa: E402
import test_nl_r2_16_exception2 as T16  # noqa: E402
from test_scopefix_nlrha_core import _ch_apply, _gravity_frame  # noqa: E402


def _run(recs, ch, pkg=None, meta=None, specs=None):
    if pkg is None:
        pkg, meta, specs = T16._frame()
    for r in recs:
        r["hinges_meta"] = meta; r["specs"] = specs
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False)
    pg = {c: 200.0 for c in (101, 102, 103, 104, 105)}
    return AC.evaluate(recs, pkg, ch, pg, split, 1.5, Ie=1.0, rc="I_II", prm=T16.PRM,
                       planned=[dict(record="R%d" % i) for i in range(len(recs))], suite_size=len(recs), snow_col={})


def _grav_recs():
    recs = T16._recs(Pc=300.0, M=3000.0)
    for r in recs:
        r["col_env"][105] = dict(Pc=250.0, Pt=150.0, Mmaj=100.0, Mmin=10.0, conc_c=(250.0, 100.0, 10.0), conc_t=None)
        r["peak_colN"][105] = 250.0
        r["col_grav"][105] = dict(P=200.0, Mmaj=0.0, Mmin=0.0)
        r["col_flexure"][105] = dict(major="deformation", minor="deformation", modelled=dict(major="hinge", minor="elastic"))
    return recs


def test_item4_evaluated_by_default_from_table_c5_7():
    """RF-19 (replaces the C1-11 'not evaluated without a user capacity'): with no user value and no HR export the
    item is evaluated with the disclosed Table C5.7 default geometry; a 3 % storey drift exceeds it."""
    from nlrha import gravity_connections as GC
    pkg, meta, specs = _gravity_frame()
    recs = _grav_recs()
    recs[5]["peak_story_drift"] = [[0.03, 0.03], [0.03, 0.03]]
    acc = _run(copy.deepcopy(recs), _ch_apply(True), pkg, meta, specs)
    it = acc["verdict"]["unacceptable_item4"]
    assert it["status"] == "evaluated" and GC.DEFAULT_TEXT in it["basis"] and it["n_records"] >= 1
    assert any("16.4.1.1 item 4" in f for f in next(p for p in acc["per_record"] if p["record"] == "R5")["flags"])


def test_item4_counts_a_record_beyond_the_connection_capacity():
    pkg, meta, specs = _gravity_frame()
    recs = _grav_recs()
    recs[5]["peak_story_drift"] = [[0.03, 0.03], [0.03, 0.03]]
    ch = _ch_apply(True); ch["gravity_system"]["connection_rotation_capacity_rad"] = 0.025
    acc = _run(copy.deepcopy(recs), ch, pkg, meta, specs)
    v = acc["verdict"]
    assert v["unacceptable_item4"]["status"] == "evaluated" and v["unacceptable_item4"]["n_records"] == 1
    p5 = next(p for p in acc["per_record"] if p["record"] == "R5")
    assert p5["unacceptable"] and any("16.4.1.1 item 4" in f for f in p5["flags"])
    assert v["n_unacceptable"] >= 1
    # switched off: reported as off, nothing counted
    ch["unacceptable_response"]["item4_gravity_connections"]["apply"] = False
    acc_off = _run(copy.deepcopy(recs), ch, pkg, meta, specs)
    assert acc_off["verdict"]["unacceptable_item4"]["status"] == "off"
    assert not any("item 4" in f for p in acc_off["per_record"] for f in p["flags"])


def test_item6_residual_drift_only_above_240_ft():
    recs = T16._recs(Pc=300.0, M=3000.0)
    recs[4]["residual_drift"] = [0.02, 0.001]
    low = _run(copy.deepcopy(recs), _ch_apply(True))
    assert low["verdict"]["unacceptable_item6"]["status"] == "not_applicable"
    assert not any("item 6" in f for p in low["per_record"] for f in p["flags"])
    tall = copy.deepcopy(recs)
    for r in tall:
        r["heights"] = [1500.0, 1500.0]                                # h_n = 250 ft
    acc = _run(tall, _ch_apply(True))
    it = acc["verdict"]["unacceptable_item6"]
    assert it["status"] == "evaluated" and it["n_records"] == 1
    p4 = next(p for p in acc["per_record"] if p["record"] == "R4")
    assert p4["unacceptable"] and any("16.4.1.1 item 6" in f and "storey 1" in f for f in p4["flags"])
    # 0.012 h_sx is below the 0.015 limit -> not flagged
    for r in tall:
        r["residual_drift"] = [0.012, 0.001]
    acc2 = _run(tall, _ch_apply(True))
    assert acc2["verdict"]["unacceptable_item6"]["n_records"] == 0
