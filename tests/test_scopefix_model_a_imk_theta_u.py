"""Scope fix B2 (area model-a): the IMK ultimate-rotation argument.

A single zeroLength spring under monotonic displacement-controlled rotation shows that OpenSees reads the theta_u
argument of IMKPeakOriented (and the legacy ModIMKPeakOriented) as a TOTAL rotation: the strength falls to zero at
theta_u itself. The hinge builder must therefore pass b + My/K0 so the spring loses strength at a PLASTIC rotation b
(the AISC 342 / ASCE 41 b, read by the monitors as d - M/K0). Evidence: jobs/nl-method-summary/fix/evidence/model-a/B2.
"""
import openseespy.opensees as ops
import pytest

from pushover import hinge_models as HM


def _spring_curve(make, umax, du=2.5e-4):
    ops.wipe(); ops.model("basic", "-ndm", 1, "-ndf", 1)
    ops.node(1, 0.0); ops.node(2, 0.0); ops.fix(1, 1)
    make(1)
    ops.element("zeroLength", 1, 1, 2, "-mat", 1, "-dir", 1)
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1); ops.load(2, 1.0)
    ops.constraints("Plain"); ops.numberer("Plain"); ops.system("BandGeneral")
    ops.test("NormDispIncr", 1e-10, 50); ops.algorithm("Newton")
    ops.integrator("DisplacementControl", 2, 1, du); ops.analysis("Static")
    rows = []
    for _ in range(int(umax / du)):
        if ops.analyze(1) != 0:
            ops.algorithm("ModifiedNewton", "-initial"); ok = ops.analyze(1); ops.algorithm("Newton")
            if ok != 0:
                break
        rows.append((ops.nodeDisp(2, 1), ops.eleForce(1)[-1]))
    ops.wipe()
    return rows


def _zero_at(rows, My, after):
    return next((u for u, m in rows if u > after and abs(m) < 0.02 * My), None)


def test_opensees_reads_theta_u_as_total_rotation():
    K0, My, tp, tpc, res, tu = 1.0e5, 1000.0, 0.02, 0.50, 0.4, 0.05      # theta_y = 0.01
    def mk(tag):
        ops.uniaxialMaterial("IMKPeakOriented", tag, K0, tp, tpc, tu, My, 1.1, res, tp, tpc, tu, My, 1.1, res,
                             0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0)
    z = _zero_at(_spring_curve(mk, 0.08), My, My / K0)
    assert z is not None
    assert z == pytest.approx(tu, abs=1e-3)             # total: 0.050, not theta_y + theta_u = 0.060


def _spec(b_pl):
    return HM.HingeSpec(member="beam", section="W24X76", L_in=360.0, Fye_ksi=55.0, Mpe_kipin=1000.0, theta_y=0.01,
                        a_pl=0.02, b_pl=b_pl, c_res=0.4, Mc_over_My=1.1, IO=0.005, LS=0.03, CP=0.04)


@pytest.mark.parametrize("b_pl", [0.03, 0.05])
def test_hinge_material_loses_strength_at_plastic_rotation_b(b_pl):
    K0 = 1.0e5                                          # spring My/K0 = 0.01 rad, deliberately large
    h = _spec(b_pl)
    assert HM.imk_theta_u(h, K0) == pytest.approx(b_pl + h.Mpe_kipin / K0)
    rows = _spring_curve(lambda tag: HM.make_imk_material(tag, h, K0, post_cap_ratio=10.0), b_pl + 0.03)
    # plastic deformation at the first zero-strength step = d - M/K0 of the last step still carrying load
    loaded = [(u, m) for u, m in rows if abs(m) >= 0.02 * h.Mpe_kipin and u > 0.001]
    u_last, m_last = loaded[-1]
    z = _zero_at(rows, h.Mpe_kipin, h.Mpe_kipin / K0)
    assert z is not None
    assert z - h.Mpe_kipin / K0 == pytest.approx(b_pl, abs=1e-3)       # strength lost at plastic rotation b
    assert u_last - m_last / K0 < b_pl + 1e-3


def test_modimk_args_carry_total_theta_u():
    h = _spec(0.05)
    a = HM.modimk_args(h, 2.0e5)
    assert a[19] == a[20] == pytest.approx(0.05 + 1000.0 / 2.0e5)
