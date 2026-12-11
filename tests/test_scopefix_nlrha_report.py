"""Scope fix 2026-12 (area nlrha): the NLRHA report shows the new disclosures (A25 one-time check, B6 stage banner,
B1 classes / per-record count, B16 damping, B17 collapse stop, B18 suite checks, B8 placements, B20 gravity system).
Synthetic frame and synthetic records; no building package is analysed."""
import copy, os, pathlib, sys, types
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import test_scopefix_nlrha_core as T  # noqa: E402
from nlrha import acceptance as AC, report as RP, ground_motions as GM  # noqa: E402


def test_report_carries_the_scope_fix_disclosures(tmp_path):
    pkg, meta, specs = T._gravity_frame()
    pkg.name = "synthetic"; pkg.root = pathlib.Path(str(tmp_path))
    pkg.basis = types.SimpleNamespace(SDS=1.0, SD1=0.6, R=8, Cd=5.5, Om0=3, Ie=1.0, system="SMF", sources={}, by_dir={}, L_floor_psf=None)
    gm, chosen = GM.select_and_scale(T._lib(), 1.0, 0.6, 8.0, 0.2, 2.0, n_select=11, verbose=False, sf_bounds=None)
    recs = T.T16._recs(Pc=300.0, M=3000.0)
    for i, r in enumerate(recs):
        r["hinges_meta"] = meta; r["specs"] = specs; r["record"] = chosen[i]["id"]; r["sf"] = chosen[i]["sf"]
        r["col_env"][105] = dict(Pc=250.0, Pt=150.0, Mmaj=2000.0, Mmin=50.0, conc_c=(250.0, 2000.0, 50.0), conc_t=None)
        r["peak_colN"][105] = 250.0; r["col_grav"][105] = dict(P=200.0, Mmaj=0.0, Mmin=0.0)
        r["col_flexure"][105] = dict(major="deformation", minor="deformation", modelled=dict(major="hinge", minor="elastic"))
        r["damping"] = dict(text="Rayleigh 2.5% at T1 and 0.2 T1: nonlinear fibre elements (4): a1 x committed tangent stiffness", xi=0.025)
    ch = T._ch_apply(True); ch["damping"].update(xi_used=0.025, integrator="hht", dt_s=0.01)
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False, ratio=0.25, share_L0_lt_100=1.0, basis={})
    acc = AC.evaluate(recs, pkg, ch, {c: 200.0 for c in (101, 102, 103, 104, 105)}, split, 1.5, Ie=1.0, rc="I_II", prm=T.T16.PRM,
                      planned=[dict(record=c["id"]) for c in chosen], suite_size=11, snow_col={}, gm=gm)
    AC.combine_no_live(acc, None, False)
    AC.apply_torsion(acc, dict(mode="auto", required=True, note="Type 1 declared", ratio=0.05, screen={}), [("centre", acc), ("+X", copy.deepcopy(acc))])
    html = open(RP.write(str(tmp_path), pkg, ch, T.T16.PRM, gm, recs, acc, [], split, dict(T1x=1.0, T1y=0.9), 1.0), encoding="utf-8").read()
    for s in ("checked ONCE", "not re-read at run time", "Model stage:", "item 3 (B1)", "Ground-motion suite (16.2.4)",
              "Gravity-system elements at the mean response", "5a. Gravity-system elements", "1a. Suite statistics per mass placement",
              "Collapse drift stop", "Force-controlled action classes", "committed tangent stiffness", "critical φ = 0.90", "USER DECISION"):
        assert s in html, s
    assert "elastic elements + mass" not in html                      # B16: the old wording is gone
