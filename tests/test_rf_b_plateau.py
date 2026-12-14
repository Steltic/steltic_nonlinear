"""RF-B: plateau-accepted maximum of the pushover.

Once V >= 0.98 Vmax and the secant tangent over the last >= 3 converged steps (and >= one nominal step dU0) is at most
10 % of the initial elastic stiffness K0, a stalled solver gets at most 3 consecutive step halvings, then the push
stops and the maximum is accepted (disclosed). A still-rising curve and a softening branch past the peak keep the
existing rules (up to 8 consecutive halvings)."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import test_nl_pushover_fixes as T                     # noqa: E402  (the portal package + parameters)

from pushover import nonlinear_model as NM, postprocess as PP   # noqa: E402


def _setup(numerics=None):
    pkg = T._portal(); prm = T._fr_params()
    if numerics:
        prm.setdefault("numerics", {}).update(numerics)
    loads, table = NM.gravity_loads(pkg, prm, verbose=False)
    PG = NM.column_gravity_axials(pkg, loads)
    hinges, _ = NM.build_nonlinear(pkg, prm, PG, verbose=False, plasticity="fibre", member_nseg=2)
    return pkg, prm, loads, table, hinges


def _stall_beyond(monkeypatch, u_stall):
    """The solver fails every step once the roof is at or beyond u_stall (a stall at that point of the curve)."""
    import openseespy.opensees as ops
    real = NM._try_analyze
    calls = {"failed": 0}

    def fake(an, dU, ctrl, dof, *a, **k):
        if abs(ops.nodeDisp(ctrl, dof)) >= u_stall:
            calls["failed"] += 1
            return False
        return real(an, dU, ctrl, dof, *a, **k)
    monkeypatch.setattr(NM, "_try_analyze", fake)
    return calls


def _push(numerics=None, drift=0.06):
    pkg, prm, loads, table, hinges = _setup(numerics)
    return pkg, prm, NM.pushover(pkg, hinges, "X", loads, prm, max_roof_drift=drift, verbose=False, gravity_table=table, tail_strategies=())


def test_plateauing_curve_stops_after_three_halvings(monkeypatch):
    calls = _stall_beyond(monkeypatch, 8.0)                 # portal plateau: V/Vmax > 0.99, tangent ~1 % K0 there
    pkg, prm, run = _push()
    pl = run["plateau"]
    assert pl["accepted"] is True
    assert run["halvings"]["consecutive"] == 4 and calls["failed"] == 4          # 3 halvings allowed, the 4th failure stops
    assert "plateau-accepted maximum (slope" in run["stop_reason"] and run["stop_reason"].startswith("solver non-convergence")
    assert pl["V_over_Vmax"] >= 0.98 and pl["slope_over_K0"] <= 0.10 and pl["window_steps"] >= 3 and pl["window_u_in"] >= run["H"] / 1500.0 - 1e-9
    assert pl["u_in"] == pytest.approx(run["rec"]["u"][-1]) and pl["Vmax_kip"] == pytest.approx(run["Vmax"])
    assert pl["settings"]["slope_frac_k0"] == 0.10 and pl["settings"]["max_halvings"] == 3 and "plateau-accepted maximum" in pl["settings"]["rule"]


def test_same_stall_without_the_plateau_rule_uses_eight_halvings(monkeypatch):
    calls = _stall_beyond(monkeypatch, 8.0)
    pkg, prm, run = _push({"push_plateau": False})
    assert run["plateau"]["accepted"] is False
    assert run["halvings"]["consecutive"] == 9 and calls["failed"] == 9          # the B11 rule as before
    assert "plateau" not in run["stop_reason"]


@pytest.mark.parametrize("u_stall", [0.8, 1.9])          # elastic (slope = K0) and early post-yield (~45 % K0): still rising
def test_still_rising_curve_is_not_cut_short(monkeypatch, u_stall):
    calls = _stall_beyond(monkeypatch, u_stall)
    pkg, prm, run = _push()
    assert run["plateau"]["accepted"] is False
    assert run["halvings"]["consecutive"] == 9 and calls["failed"] == 9


def test_unstalled_push_is_unchanged():
    pkg, prm, run = _push()
    assert run["plateau"]["accepted"] is False and run["stop_reason"].startswith("reached max roof drift")


def test_plateau_check_on_synthetic_curves():
    cfg = NM.plateau_settings({})
    K0, dU0 = 1000.0, 1.0
    u = [0.0] + [float(i) for i in range(1, 31)]
    # elastic to u = 5 (V = 5000), then a hardening of 8 % K0 (the Ex8 loop 3 stall tangent: 7.5-9 % K0)
    V = [0.0] + [1000.0 * x if x <= 5 else 5000.0 + 80.0 * (x - 5) for x in u[1:]]
    pl = NM.plateau_check(u, V, max(V), NM.initial_stiffness_K0(u, V), dU0, cfg)
    assert pl and pl["slope_over_K0"] == pytest.approx(0.08) and pl["V_over_Vmax"] == 1.0
    assert NM.plateau_check(u, V, max(V), K0, dU0, dict(cfg, slope_frac_k0=0.05)) is None      # the proposed 5 % would not fire
    # still rising: 30 % K0
    Vr = [0.0] + [1000.0 * x if x <= 5 else 5000.0 + 300.0 * (x - 5) for x in u[1:]]
    assert NM.plateau_check(u, Vr, max(Vr), K0, dU0, cfg) is None
    # softening branch past the peak: V = 0.95 Vmax -> not a plateau (the existing rules apply)
    Vs = V[:20] + [V[19] * (1 - 0.005 * k) for k in range(1, 12)]
    assert Vs[-1] < 0.98 * max(Vs) and NM.plateau_check(u, Vs, max(Vs), K0, dU0, cfg) is None
    # just past the peak and still within 2 %: the maximum is accepted (the secant over the window is below the hardening)
    Vp = V[:28] + [V[27] * 0.995, V[27] * 0.99]
    pl = NM.plateau_check(u[:30], Vp, max(Vp), K0, dU0, cfg)
    assert pl is not None and pl["V_over_Vmax"] < 1.0 and pl["slope_over_K0"] < 0.08


def test_slope_window_reaches_back_at_least_one_nominal_step():
    """Three tiny steps after a halving give round-off slopes; the window reaches back to >= dU0."""
    cfg = NM.plateau_settings({})
    u = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 5.0005, 5.0010, 5.0015]
    V = [0.0, 1000.0, 2000.0, 3000.0, 3080.0, 3160.0, 3159.0, 3161.5, 3160.0]     # tiny-step noise of +-2500 kip/in
    pl = NM.plateau_check(u, V, max(V), 1000.0, 1.0, cfg)
    assert pl and pl["window_steps"] == 4 and pl["window_u_in"] == pytest.approx(1.0015) and abs(pl["slope_over_K0"]) < 0.1


def test_settings_are_validated():
    with pytest.raises(ValueError):
        NM.plateau_settings({"numerics": {"push_plateau_slope_frac_k0": 1.5}})
    with pytest.raises(ValueError):
        NM.plateau_settings({"numerics": {"push_plateau_v_frac": 0.2}})
    with pytest.raises(ValueError):
        NM.plateau_settings({"numerics": {"push_plateau_max_halvings": -1}})


def test_shortfall_is_said_plainly_and_never_extrapolated(monkeypatch):
    _stall_beyond(monkeypatch, 8.0)
    pkg, prm, run = _push()
    sf = PP.target_shortfall(run, run["rec"]["u"][-1] + 10.0)
    assert sf["kind"] == PP.SHORT_NUMERICAL and sf["plateau"] is True and "not extrapolated" in sf["text"]
    prm.setdefault("nsp", {})["push_to_fraction_of_target"] = 50.0                 # make the required push exceed the stop
    n = PP.nsp_target(run, pkg.basis, prm, prm["nsp"]["hazard_levels"]["BSE-2N"])
    assert n["plateau"]["short_of_required"] is True and "SHORT of the 50.00 x delta_t" in n["plateau_note"]
    assert "not extrapolated" in n["plateau_note"] and n["reached_150pct"] is False
    prm["nsp"]["push_to_fraction_of_target"] = 1.5
    n = PP.nsp_target(run, pkg.basis, prm, prm["nsp"]["hazard_levels"]["BSE-1N"])
    assert n["plateau"]["short_of_required"] is (run["rec"]["u"][-1] < 1.5 * n["target_disp_in"])


def test_report_and_package_disclose_the_plateau(monkeypatch, tmp_path):
    from pushover import performance as PF, report_supplement as RS
    _stall_beyond(monkeypatch, 8.0)
    pkg = T._portal(); prm = T._fr_params()
    loads, table = NM.gravity_loads(pkg, prm, verbose=False)
    PG = NM.column_gravity_axials(pkg, loads)
    hinges, stats = NM.build_nonlinear(pkg, prm, PG, verbose=False, plasticity="fibre", member_nseg=2)
    run = NM.pushover(pkg, hinges, "X", loads, prm, max_roof_drift=0.06, verbose=False, gravity_table=table, tail_strategies=())
    nsp = {lvl: PP.nsp_target(run, pkg.basis, prm, f) for lvl, f in prm["nsp"]["hazard_levels"].items()}
    acc = {lvl: PF.augment(PP.acceptance(run, hinges, n["target_disp_in"], lvl), run, hinges) for lvl, n in nsp.items()}
    R = dict(nsp=nsp, p695=PP.p695_factors(run, pkg.basis, nsp["BSE-1N"]), acc=acc, hinges=hinges)
    html = open(RS.write(str(tmp_path), pkg, prm, {"X": run}, {"X": R}, table, stats, 1.0), encoding="utf-8").read()
    assert "Plateau acceptance (RF-B)" in html and "Applied" in html and "plateau-accepted maximum (slope" in html
    import json
    po = json.load(open(tmp_path / "pushover_package.json"))
    d = po["directions"]["X"]
    assert d["plateau"]["accepted"] is True and d["plateau"]["slope_over_K0"] <= 0.10
    assert all("plateau_note" in n for n in d["nsp"].values())
