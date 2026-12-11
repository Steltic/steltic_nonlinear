"""Scope fix 2026-12, C1-13: a near-fault site (site hazard screen YES) without the 16.2.4 fault-normal / fault-parallel
rotation is not ACCEPTABLE -- INCOMPLETE by default, or the run stops (policy "stop"). Synthetic data only."""
import copy, os, sys
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
from nlrha import acceptance as AC, cli as CLI  # noqa: E402
import test_nl_r2_16_exception2 as T16  # noqa: E402
from test_scopefix_nlrha_core import _ch_apply  # noqa: E402

HZ = dict(near_fault=dict(near_fault=True, pulse_fraction=0.3, sources=[dict(name="Fault A", M=7.1, R_km=8.0, contribution_pct=40.0)]))


def test_near_fault_record_policy():
    ch = _ch_apply(True)
    assert CLI.near_fault_record(None, ch) is None
    assert CLI.near_fault_record(dict(near_fault=dict(near_fault=False)), ch) is None
    nf = CLI.near_fault_record(HZ, ch)
    assert nf["near_fault"] and nf["rotation_applied"] is False and "16.2.4" in nf["text"] and "Fault A" in nf["text"]
    ch["orientation"]["near_fault_rotation"]["on_near_fault"] = "stop"
    with pytest.raises(SystemExit):
        CLI.near_fault_record(HZ, ch)


def test_near_fault_suite_is_incomplete():
    recs = T16._recs(Pc=300.0, M=3000.0)
    p, m, s = T16._frame()
    for r in recs:
        r["hinges_meta"] = m; r["specs"] = s
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False)
    kw = dict(Ie=1.0, rc="I_II", prm=T16.PRM, planned=[dict(record="R%d" % i) for i in range(11)], suite_size=11, snow_col={})
    pg = {c: 200.0 for c in (101, 102, 103, 104)}
    gm = dict(passes_90pct=True, min_ratio_in_range=0.95, orientation_ok=True, orientation_dev_x=0.02, orientation_dev_y=0.02)
    ok = AC.evaluate(copy.deepcopy(recs), p, _ch_apply(True), pg, split, 1.5, gm=dict(gm, near_fault=None), **kw)
    assert ok["verdict"]["status"] == "ACCEPTABLE"
    nf = CLI.near_fault_record(HZ, _ch_apply(True))
    bad = AC.evaluate(copy.deepcopy(recs), p, _ch_apply(True), pg, split, 1.5, gm=dict(gm, near_fault=nf), **kw)
    assert bad["verdict"]["status"] == "INCOMPLETE"
    assert any("16.2.4" in w and "NOT applied" in w for w in bad["verdict"]["not_evaluated"])
