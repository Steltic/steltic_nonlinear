"""Final 2026-12-11, item B: the deformation measure of AISC 342-22 Table C3.4 (buckling braces).

Grounding (plan nlfinal-002, Query file manager, PDF-verified 2026-12-11): Table C3.4 (pdf 70-71, printed 38-39) gives the
modelling parameter d = n Delta as a TOTAL axial deformation and IO / LS / CP as PLASTIC axial deformations; C3.4a.1.b
(pdf 66-67, printed 34-35) bounds the analysed plastic axial deformation by them, with Delta_y = Delta_C (Eq. C3-2) in
compression and Delta_T (Eq. C3-1) in tension; Fig. C3.1 (pdf 62) dimensions d from the origin. The monitors record the
total deformation, so the limits are stored as Delta_y + the table value; the range d stays total and the NSP keeps it in
the BPON verdict (the old CP-on-total check was that range). Synthetic brace only (no OpenSees)."""
import copy
import json
import math
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from pushover import hinge_models as HM, postprocess as PP, sections_db as SDB  # noqa: E402

SEC, L = "HSS8X8X1/2", 240.0


def _prm(measure=None, **nsp):
    prm = json.load(open(os.path.join(ROOT, "pushover", "hinge_params.json"), encoding="utf-8"))
    if measure:
        prm["brace_axial"]["acceptance_measure"] = measure
    if nsp:
        prm["nsp"] = dict(prm.get("nsp") or {}, **nsp)
    return prm


def test_limits_are_delta_y_plus_table_plastic_values_range_stays_total():
    plastic = HM.brace_spec(SEC, L, _prm())
    total = HM.brace_spec(SEC, L, _prm("total"))
    assert plastic.acceptance_measure == "plastic" and total.acceptance_measure == "total"
    # Eqs. C3-2 / C3-1 with P_CE = Fcre Ag (AISC 360 E3 with Fye, C3.3a.1) and T_CE = Fye Ag, Lc = K L
    bp = _prm()["brace_axial"]; Fye = bp["Fy_ksi"] * bp["Ry_expected"]
    p = SDB.props(SEC); r = min(p["rx"], p["ry"]); Lc = bp["K_effective"] * L; KLr = Lc / r
    Fe = math.pi ** 2 * HM.E_KSI / KLr ** 2
    Fcre = (0.658 ** (Fye / Fe)) * Fye if KLr <= 4.71 * math.sqrt(HM.E_KSI / Fye) else 0.877 * Fe
    assert plastic.dy_c_acc == pytest.approx(Fcre * Lc / HM.E_KSI)
    assert plastic.dy_t_acc == pytest.approx(Fye * Lc / HM.E_KSI)
    for k, dy in (("IO", plastic.dy_c_acc), ("LS", plastic.dy_c_acc), ("CP", plastic.dy_c_acc),
                  ("IO_t", plastic.dy_t_acc), ("LS_t", plastic.dy_t_acc), ("CP_t", plastic.dy_t_acc)):
        assert getattr(plastic, k) == pytest.approx(getattr(total, k) + dy), k
    # the modelling parameters (d = n Delta, total) and the backbone are not touched
    for k in ("a_c", "b_c", "c_c", "a_t", "b_t", "c_t", "dc", "dT", "Pye_kip", "Pcre_kip"):
        assert getattr(plastic, k) == pytest.approx(getattr(total, k)), k
    # CP (plastic, n Delta) shifted by Delta_y lies beyond the range d = n Delta: the range governs before CP
    assert plastic.CP > plastic.b_c and total.CP == pytest.approx(total.b_c)
    with pytest.raises(ValueError):
        HM.brace_spec(SEC, L, _prm("elastic"))


def _run(total_def):
    """One brace at delta_t with the recorded TOTAL axial deformation `total_def` (shortening < 0)."""
    return dict(rec=dict(u=[0.0, 1.0, 2.0], V=[0.0, 50.0, 100.0], story_u=[[0.0], [1.0], [2.0]],
                         hinge_pl=[[0.0], [0.5 * total_def], [total_def]], col_N=[]),
                hinge_tags=[7], heights=[120.0], n_moment_frame_members=0)


def _hinges(spec):
    return {7: dict(kind="brace", section=SEC, z=120.0, spec=spec)}


def test_nsp_ls_judged_on_plastic_deformation():
    s = HM.brace_spec(SEC, L, _prm())
    t = HM.brace_spec(SEC, L, _prm("total"))
    d = -0.5 * (t.LS + s.LS)                      # between the old (total) LS and the new (Delta_y + plastic) LS
    a_new = PP.acceptance(_run(d), _hinges(s), 2.0, "BSE-1N", _prm())
    a_old = PP.acceptance(_run(d), _hinges(t), 2.0, "BSE-1N", _prm("total"))
    assert a_old["worst_DC"]["LS"] > 1.0 and a_new["worst_DC"]["LS"] < 1.0
    assert a_new["worst_DC"]["LS"] == pytest.approx(abs(d) / (s.dy_c_acc + t.LS))
    assert PP.level_verdict(a_old, "LS") is False and PP.level_verdict(a_new, "LS") is True
    assert "Delta_y + plastic limit" in a_new["groups"][0]["monitor"]
    assert a_new["brace_range"]["worst"] == pytest.approx(abs(d) / s.b_c) and a_new["brace_range"]["in_verdict"]
    assert "brace_range" not in a_old                              # the legacy measure: CP on total is the range


def test_nsp_range_d_keeps_the_verdict_as_strict_as_before():
    s = HM.brace_spec(SEC, L, _prm())
    d = -0.5 * (s.b_c + s.CP)                    # beyond d = n Delta (total) but below Delta_y + CP
    a = PP.acceptance(_run(d), _hinges(s), 2.0, "BSE-2N", _prm())
    assert a["worst_DC"]["CP"] < 1.0 and a["brace_range"]["worst"] > 1.0
    assert a["brace_range"]["governing"]["sense"] == "shortening"
    assert PP.level_verdict(a, "CP") is False and PP.level_verdict(a, "LS") is False
    off = PP.acceptance(_run(d), _hinges(s), 2.0, "BSE-2N", _prm(brace_range_check=False))
    assert off["brace_range"]["in_verdict"] is False and PP.level_verdict(off, "CP") is True
    # elongation: tension limits and b_t
    e = PP.acceptance(_run(0.5 * (s.b_t + s.CP_t)), _hinges(s), 2.0, "BSE-2N", _prm())
    assert e["brace_range"]["governing"]["sense"] == "elongation" and e["brace_range"]["worst"] == pytest.approx(0.5 * (s.b_t + s.CP_t) / s.b_t)


def test_tension_only_divides_the_table_values_not_delta_y():
    prm = _prm(); prm["brace_axial"]["tension_only"] = True
    s2 = HM.brace_spec(SEC, L, prm)
    s1 = HM.brace_spec(SEC, L, _prm())
    assert s2.CP - s2.dy_c_acc == pytest.approx((s1.CP - s1.dy_c_acc) / 2.0)   # Table C3.4 note [d]
    assert s2.dy_c_acc == pytest.approx(s1.dy_c_acc)


# ---------------------------------------------------------------------------------------------------------------------
# Final 2026-12-11, user decision (verbatim): "Yes, use Eq. C3-2" -- Delta_C = P_CE Lc / (E Ag) with P_CE from AISC 360
# Chapter E at Fye (C3.3a.1) and Delta_T = T_CE Lc / (E Ag) are the Table C3.4 unit for d, the plateau and IO / LS / CP;
# Pcr_expected_factor no longer drives any deformation; the work-point element keeps E Ag / L and its elastic part.
def _fcre(Fye, KLr):
    Fe = math.pi ** 2 * HM.E_KSI / KLr ** 2
    return (0.658 ** (Fye / Fe)) * Fye if KLr <= 4.71 * math.sqrt(HM.E_KSI / Fye) else 0.877 * Fe


def _n(prm, sec, Lc):
    """Table C3.4 rect-HSS n (compression, tension) for this Lc/r: the TOTAL-measure L = Lc spec gives CP = n Delta."""
    s = HM.brace_spec(sec, Lc, _prm("total"))
    return s.CP / s.DeltaC, s.CP_t / s.DeltaT


def test_eq_c3_2_basis_with_known_pce_and_lc():
    prm = _prm(); bp = prm["brace_axial"]; Fye = bp["Fy_ksi"] * bp["Ry_expected"]
    p = SDB.props(SEC); A = p["A"]; r = min(p["rx"], p["ry"])
    Lwp, Lc = 300.0, 220.0                                         # work-point element longer than the buckling length
    s = HM.brace_spec(SEC, Lwp, prm, Lc_in=Lc)
    Pce = _fcre(Fye, Lc / r) * A
    assert s.Pcre_kip == pytest.approx(Pce)                       # backbone buckles at P_CE (no 1.14)
    assert s.DeltaC == pytest.approx(Pce * Lc / (HM.E_KSI * A)) and s.DeltaT == pytest.approx(Fye * A * Lc / (HM.E_KSI * A))
    assert s.Lc_in == pytest.approx(Lc)
    assert s.dc == pytest.approx(Pce * Lwp / (HM.E_KSI * A))      # element elastic part on its own length (stiffness E A / L)
    nc, nt = _n(prm, SEC, Lc)                                     # same Lc/r -> same n
    assert s.b_c == pytest.approx(s.dc + (nc - 1.0) * s.DeltaC)   # d: elastic part + plastic (n - 1) Delta_C
    assert s.b_t == pytest.approx(s.dT + (nt - 1.0) * s.DeltaT)
    assert s.IO == pytest.approx(s.dc + min(1.5, 0.7 * nc) * s.DeltaC)
    assert s.LS == pytest.approx(s.dc + 0.7 * nc * s.DeltaC) and s.CP == pytest.approx(s.dc + nc * s.DeltaC)
    assert s.CP_t == pytest.approx(s.dT + nt * s.DeltaT)
    assert s.a_c == pytest.approx(bp["compression"]["a_plateau_over_dc"] * s.DeltaC)
    assert s.Pc_cl_kip == pytest.approx(min(Fye * A, Pce / 0.877))  # AISC 341-22 F2.3 capacity-limited force only


def test_pcr_expected_factor_no_longer_changes_delta_or_backbone():
    out = []
    for f in (None, 1.0, 1.14, 1.3):
        prm = _prm()
        if f is None:
            prm["brace_axial"].pop("Pcr_expected_factor", None)
        else:
            prm["brace_axial"]["Pcr_expected_factor"] = f
        s = HM.brace_spec(SEC, L, prm)
        out.append(s)
        assert any("Pcr_expected_factor" in x and "IGNORED" in x for x in s.flags) == (f not in (None, 1.0))
    for k in ("Pcre_kip", "dc", "dT", "DeltaC", "DeltaT", "a_c", "b_c", "b_t", "IO", "LS", "CP", "IO_t", "LS_t", "CP_t", "Pc_cl_kip"):
        assert len({round(getattr(s, k), 9) for s in out}) == 1, k
    assert "Pcr_expected_factor" not in _prm()["brace_axial"]     # removed from the template


def test_workpoint_equal_lc_reproduces_the_specification_values():
    """L = Lc: the element's elastic part IS Delta_C, so d = n Delta_C and the limits are Delta_C + Table value."""
    s = HM.brace_spec(SEC, L, _prm())                             # K = 1 -> Lc = L
    nc, nt = _n(_prm(), SEC, L)
    assert s.dc == pytest.approx(s.DeltaC) and s.dT == pytest.approx(s.DeltaT)
    assert s.b_c == pytest.approx(nc * s.DeltaC) and s.b_t == pytest.approx(nt * s.DeltaT)
    assert s.CP == pytest.approx((1.0 + nc) * s.DeltaC) and s.LS == pytest.approx((1.0 + 0.7 * nc) * s.DeltaC)
    # work point longer than Lc: the plastic allowances (in Delta_C units of Lc) are NOT scaled by L / Lc
    s2 = HM.brace_spec(SEC, 1.5 * L, _prm(), Lc_in=L)
    assert s2.DeltaC == pytest.approx(s.DeltaC) and s2.dc == pytest.approx(1.5 * s.dc)
    assert s2.CP - s2.dc == pytest.approx(s.CP - s.dc) and s2.b_c - s2.dc == pytest.approx(s.b_c - s.dc)
