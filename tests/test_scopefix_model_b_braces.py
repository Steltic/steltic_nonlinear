"""Scope fix B9 (2026-12): NLRHA physical-theory braces beyond rectangular HSS, and gusset out-of-plane springs.

The Fatigue eps0 expression the repository cites (Hsiao et al. 2012) is for rectangular HSS. Round HSS / pipe and W
braces become physical-theory braces only with user-supplied Fatigue parameters (the values below are TEST INPUTS, not
literature values); otherwise they stay Hysteretic trusses and the run says so. Gusset springs are OFF by default.
Run: PYTHONPATH=. python -m pytest tests/test_scopefix_model_b_braces.py -q
"""
import copy, os, sys, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import pytest
import openseespy.opensees as ops
from pushover import hinge_models as HM, nonlinear_model as NM

TEST_FATIGUE = {"eps0": 0.09, "m": -0.5, "source": "unit-test input (not a literature value)"}


def _prm(**pt):
    p = copy.deepcopy(HM.load_params())
    p["_analysis"] = "nlrha"
    p["brace_axial"]["nlrha_element"] = "physical_theory"
    p["brace_axial"].setdefault("physical_theory", {}).update(pt)
    return p


def test_support_by_shape():
    p = _prm()
    assert HM.brace_physical_theory_support("HSS6X6X3/8", p)[0] is True
    ok, shape, why = HM.brace_physical_theory_support("HSS6.625X0.280", p)
    assert not ok and shape == "round" and "rectangular HSS only" in why
    ok, shape, why = HM.brace_physical_theory_support("W10X49", p)
    assert not ok and shape == "W"
    assert HM.brace_physical_theory_support("BOX34X4", p)[0] is False       # built-up box braces: no fibre brace
    q = _prm(round_hss=dict(TEST_FATIGUE), w_shape=dict(TEST_FATIGUE))
    assert HM.brace_physical_theory_support("HSS6.625X0.280", q)[0] and HM.brace_physical_theory_support("PIPE5STD", q)[0]
    assert HM.brace_physical_theory_support("W10X49", q)[0]
    fp = HM.brace_fatigue_params("HSS6.625X0.280", 80.0, 59.8, q)
    assert fp["eps0"] == 0.09 and fp["m"] == -0.5 and fp["shape"] == "round"
    r = _prm(w_shape={"eps0_expr": "0.1*KLr**-0.1*bf_2tf**-0.2", "m": -0.4, "source": "test"})
    fw = HM.brace_fatigue_params("W10X49", 100.0, 55.0, r)
    assert abs(fw["eps0"] - 0.1 * 100 ** -0.1 * HM.SDB.props("W10X49")["bf_2tf"] ** -0.2) < 1e-12


def test_rect_hss_fatigue_unchanged():
    p = _prm()
    fp = HM.brace_fatigue_params("HSS6X6X3/8", 80.0, 65.0, p)
    B, t = HM._hss_outside_and_tdes("HSS6X6X3/8")
    wt = (B - 3 * t) / t
    assert abs(fp["eps0"] - 0.291 * 80.0 ** -0.484 * wt ** -0.613 * (29000.0 / 65.0) ** 0.303) < 1e-12 and fp["m"] == -0.3


def test_gusset_spring_default_on_but_pinned_without_geometry_and_formula():
    K0, why = HM.gusset_spring("HSS6X6X3/8", 5, _prm())          # default mode springs (2026-12-11), no geometry given
    assert K0 is None and "ON (default)" in why and "kept pinned" in why
    assert HM.gusset_spring("HSS6X6X3/8", 5, _prm(gusset=dict(mode="off")))[0] is None
    g = dict(mode="springs", by_section={"HSS6X6X3/8": {"t_in": 0.75, "Ww_in": 12.0, "L_ave_in": 8.0, "source": "test"}})
    K, basis = HM.gusset_spring("HSS6X6X3/8", 5, _prm(gusset=g))
    assert abs(K - 29000.0 * 12.0 * 0.75 ** 3 / 12.0 / 8.0) < 1e-9 and "Whitmore" not in basis
    K2, _ = HM.gusset_spring("HSS6X6X3/8", 5, _prm(gusset=dict(mode="springs", by_tag={"5": {"K_rot_kip_in_per_rad": 1234.0, "source": "t"}})))
    assert K2 == 1234.0
    with pytest.raises(ValueError):
        HM.gusset_spring("HSS6X6X3/8", 5, _prm(gusset=dict(mode="maybe")))


def _cycle(sec, prm, amps=(1, -1, 2, -2, 4, -4), L=200.0):
    pkg = types.SimpleNamespace(model=types.SimpleNamespace(nodes={1: (0., 0., 0.), 2: (L, 0., 0.)}))
    A = HM.SDB.props(sec)["A"]
    e = dict(tag=5, n1=1, n2=2, etype="Truss", raw=["Truss", 5, 1, 2, A, 1])
    ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
    ops.node(1, 0., 0., 0.); ops.node(2, L, 0., 0.)
    ops.fix(1, 1, 1, 1, 1, 1, 1); ops.fix(2, 0, 1, 1, 1, 1, 1)
    ops.uniaxialMaterial("Elastic", 1, NM.RIGID_T); ops.uniaxialMaterial("Elastic", 2, NM.RIGID_R)
    hinges, stats = {}, dict(brace_nonlinear=0)
    NM.build_brace(pkg, e, sec, prm, NM.MAT_BASE, hinges, stats, dict(brb={}, links={}, pt_secs={}, pt_builder=None))
    h = hinges[5]; s = h["spec"]
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1); ops.load(2, 1.0, 0, 0, 0, 0, 0)
    ops.constraints("Plain"); ops.numberer("RCM"); ops.system("UmfPack")
    u, P = 0.0, {}
    for a in amps:
        tgt = a * s.dT; n = 30; du = (tgt - u) / n; seg = []
        for _ in range(n):
            ok = -1
            for sub in (1, 4, 16):
                ops.integrator("DisplacementControl", 2, 1, du / sub); ops.analysis("Static")
                for alg in (("Newton",), ("KrylovNewton",), ("ModifiedNewton", "-initial")):
                    ops.algorithm(*alg); ops.test("NormDispIncr", 1e-6, 200, 0)
                    ok = ops.analyze(sub)
                    if ok == 0:
                        break
                if ok == 0:
                    break
            if ok != 0:
                break
            u = ops.nodeDisp(2, 1); seg.append(HM.brace_axial_force(5, h))
        P[a] = (max(seg) if a > 0 else min(seg)) if seg else 0.0
    return h, s, stats, P


@pytest.mark.parametrize("sec,key", [("HSS6.625X0.280", "round_hss"), ("W8X31", "w_shape")])
def test_round_and_w_physical_theory_brace_buckles(sec, key):
    h, s, stats, P = _cycle(sec, _prm(**{key: dict(TEST_FATIGUE)}), amps=(1, -1, 2, -2))
    assert h.get("form") == "physical_theory" and stats["brace_physical_theory"] == 1
    assert stats["brace_physical_theory_%s" % ("round" if key == "round_hss" else "W")] == 1
    assert 0.9 < P[2] / s.Pye_kip < 1.15                                   # tension yield at Fye A
    assert 0.8 < -P[-1] / s.Pcre_kip < 1.15                                # first buckling near P_CE = Fcre A (weak axis)
    assert -P[-2] < 0.9 * -P[-1]                                           # post-buckling compression strength degrades


def test_round_without_fatigue_stays_truss_and_says_so():
    ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
    h, s, stats, P = _cycle("HSS6.625X0.280", _prm(), amps=(1,))
    assert h.get("form") != "physical_theory" and stats.get("brace_truss_not_physical") == 1
    assert any("rectangular HSS only" in w and "16.3.1" in w for w in stats["model_warnings"])


def test_gusset_springs_raise_buckling_load():
    base = _cycle("HSS6X6X3/8", _prm(), amps=(1, -1))[3]
    g = dict(mode="springs", default={"K_rot_kip_in_per_rad": 1.0e6, "source": "unit-test input"})
    h, s, stats, stiff = _cycle("HSS6X6X3/8", _prm(gusset=g), amps=(1, -1))
    assert stats.get("brace_gusset_springs") == 1
    assert -stiff[-1] > -base[-1] * 1.05                                   # rotational end restraint -> higher buckling load
