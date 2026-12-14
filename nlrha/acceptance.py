"""acceptance.py -- ASCE 7-22 Section 16.4 evaluation of a suite of response histories (rules in ch16_params.json)."""
from __future__ import annotations
import math, re
import numpy as np
from pushover import sections_db as SDB
from pushover import acceptance_rounding as _AR

E_KSI = 29000.0


def risk_category(pkg, override=None):
    """'I_II' | 'III' | 'IV' -- from --risk-category, else the EXECUTED cfg's risk_category (NL-R2-06 remainder: never the
    text, where 'Risk Category IV' can be a comment about a neighbour), else Ie (ASCE 7-22 Table 1.5-2)."""
    if override:
        o = override.upper().replace(" ", "")
        return "I_II" if o in ("I", "II", "I_II", "I/II") else o
    try:
        from pushover import cfg_values as CV
        v = str(CV.get(CV.executed_cfg(pkg.root)[0], "risk_category") or "").strip().upper().replace(" ", "")
        v = v.replace("RISKCATEGORY", "").replace("RC", "")
        if v in ("I", "II", "I_II", "I/II", "III", "IV"):
            return "I_II" if v in ("I", "II", "I_II", "I/II") else v
    except Exception:                                             # noqa: BLE001
        pass
    Ie = getattr(pkg.basis, "Ie", None) or 1.0
    return "IV" if Ie >= 1.5 - 1e-9 else ("III" if Ie >= 1.25 - 1e-9 else "I_II")


def drift_table_row(ch16, n_story, rc="I_II"):
    """C1-16 (grounded: plan c1-SNL-001a q17, Table 12.12-1; c1-SNL-002a q03/q04 via the c1-check closure): the Table
    12.12-1 row behind the 16.4.1.2 limit. Default the 'all other structures' row. transient_drift.table_12_12_1_row =
    "four_story_partitions" (USER DECISION, opt-in) takes the row for structures of four stories or less above the base
    whose interior walls, partitions, ceilings and exterior walls are designed for the story drifts -- used only where the
    model has at most four stories, else the default row with a note. The 12.12.1.1 division by rho is NOT applied:
    16.4.1.2 cites Table 12.12-1 only (user decision 2026-12-11, "Don't add"). Returns (value, row label, note)."""
    d = ch16["transient_drift"]
    other = d.get("table_12_12_1_all_other", {}).get(rc, d["table_12_12_1_all_other_RC_I_II"])
    row = str(d.get("table_12_12_1_row", "all_other")).lower()
    if row == "four_story_partitions":
        four = (d.get("table_12_12_1_four_story_partitions") or {}).get(rc)
        if four is None:
            return other, "all other structures", "table_12_12_1_four_story_partitions has no value for Risk Category %s: default row used" % rc
        if n_story is not None and n_story <= 4:
            return four, "structures of four stories or less with partitions designed for the drifts (USER DECISION)", \
                "table_12_12_1_row = four_story_partitions: valid only where interior walls, partitions, ceilings and exterior walls are designed for the story drifts -- engineer to confirm"
        return other, "all other structures", "table_12_12_1_row = four_story_partitions requested but the model has %s stories (> 4): default row used" % n_story
    if row != "all_other":
        raise ValueError("transient_drift.table_12_12_1_row = %r: allowed all_other | four_story_partitions" % row)
    return other, "all other structures", None


def drift_limits(ch16, hn_in, H_story_in, rc="I_II", systems=None):
    """16.4.1.2: mean limit = 2 x Table 12.12-1 (the 'all other structures' row for the Risk Category, or the C1-16 opt-in
    row, drift_table_row); for hn > 100 ft also the tall-building cap h_sx(4.71e-2 - 7.14e-5 hn) (as a ratio:
    0.0471 - 7.14e-5 hn_ft), not taken less than 0.03 h_sx. Ratio limits.
    C1-17 (grounded: plan c1-SNL-002a q08, QFM original-PDF check; commentary C16.4.1.2): the standard prints the floor
    as "0.03 hn"; the commentary describes it as 0.03 h_sx, and no errata is available locally. The floor is read as
    0.03 h_sx -- the conservative reading (read literally, 0.03 hn would be far above any storey drift and void the
    formula); the two readings coincide for hn below about 240 ft. User decision 2026-12-11: "Keep 0.03 hsx
    (Recommended)"; the user may check the online ASCE 7-22 errata later.
    systems (NL-R2-17): {"X": system, "Y": system} of a mixed-system building -> the limits are also given per direction
    (`by_dir`), each from the Table 12.12-1 row of that direction's system. 16.4.1.2 sends masonry shear-wall systems to
    the 'other structures' row too, so every system in this tool's scope takes the 'all other structures' row."""
    d = ch16["transient_drift"]
    tab, row, row_note = drift_table_row(ch16, len(H_story_in) if H_story_in is not None else None, rc)
    lim = d["factor_on_table_12_12_1"] * tab
    hn_ft = hn_in / 12.0
    tall = None
    if hn_ft > d["tall_height_ft"]:
        tall = max(d["tall_a"] - d["tall_b"] * hn_ft, d["tall_floor"])
        lim = min(lim, tall)
    out = dict(mean_limit=lim, tall_limit=tall, table_12_12_1=tab, risk_category=rc, table_row=row, table_row_note=row_note,
               tall_floor_reading="0.03 h_sx (C1-17: printed '0.03 hn'; commentary 0.03 h_sx; conservative reading, user decision 2026-12-11)",
               rho_division_12_12_1_1=False,
               unacceptable_peak=ch16["unacceptable_response"]["peak_drift_factor_of_mean_limit"] * lim)
    if systems:
        out["by_dir"] = {d: dict(system=sy, table_row=row, table_12_12_1=tab, mean_limit=lim,
                                 unacceptable_peak=out["unacceptable_peak"]) for d, sy in systems.items()}
    return out


def _dir_limit(lim, j, key="mean_limit"):
    """NL-R2-17: the limit for direction index j (0 = X, 1 = Y) -- per direction for a mixed-system building."""
    bd = lim.get("by_dir") or {}
    return (bd.get("XY"[j]) or {}).get(key, lim[key])


def record_status(r):
    """completed | nonconvergence | incomplete | collapse (B17 option) | not_run. Results written before NL-17 carry no `status`: a
    "crawl abort" there was a run of CONVERGED micro-steps cut short by a wall-time heuristic -> incomplete."""
    st = r.get("status")
    if st:
        return st
    if r.get("converged"):
        return "completed"
    if str(r.get("reason", "")).startswith("crawl abort"):
        return "incomplete"
    return "nonconvergence"


TRUNCATED_POLICIES = ("unacceptable", "score_peaks", "incomplete")


def truncated_record_policy(ch16):
    """timelimit: how a record stopped at the time limit (or the step budget / crawl guard, the record's "stuck" stop) is
    counted -- ch16 unacceptable_response.truncated_record: score_peaks (default; user rule 2026-12-11 "the value it has at
    the time limit is its value": scored on its peaks so far by the normal items, included in the statistics, flagged
    and disclosed as possibly understating the full record) | unacceptable (counted like a non-convergence, 16.4.1.1
    item 1) | incomplete (earlier builds: verdict INCOMPLETE). A genuine non-convergence (status nonconvergence, after the
    dt/2 retry) is not affected: it stays an unacceptable response under item 1."""
    v = str(((ch16 or {}).get("unacceptable_response") or {}).get("truncated_record", "score_peaks")).strip().lower()
    if v not in TRUNCATED_POLICIES:
        raise ValueError("ch16 unacceptable_response.truncated_record must be one of %s, not %r" % (TRUNCATED_POLICIES, v))
    return v


def _f(v):
    """float or None (NaN / inf / None -> None) -- NaN never travels into a report as a number (NL-20)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def column_Pn(section, L_in, Fy=50.0, K=1.0, Lcx=None, Lcy=None):
    """AISC 360-22 E3 nominal compressive strength, flexural buckling about the governing axis: Lc/r = max(Lcx/rx,
    Lcy/ry) with the per-axis effective lengths Lc = KL of E2 when given (NL-R2-25: the HR design's bracing, see
    design_column_lengths), else K x member length about the weaker axis. Slender-element reduction of E7 not
    applied -- W columns in seismic frames are non-slender."""
    p = SDB.props(section)
    if Lcx or Lcy:
        KLr = max((Lcx or K * L_in) / p["rx"], (Lcy or K * L_in) / p["ry"])
    else:
        r = min(p["rx"], p["ry"]); KLr = K * L_in / r
    Fe = math.pi ** 2 * E_KSI / KLr ** 2
    Fcr = (0.658 ** (Fy / Fe)) * Fy if KLr <= 4.71 * math.sqrt(E_KSI / Fy) else 0.877 * Fe
    return Fcr * p["A"], KLr


def column_Mn(section, Lb_in, Fy=50.0, Cb=1.0):
    """AISC 360-22 nominal flexural strengths of a doubly symmetric I-shape column: major axis F2 (yielding, LTB with
    Lb = member length and Cb = 1.0, conservative) and F3 (flange local buckling, noncompact flanges); minor axis F6
    (min(Fy Zy, 1.6 Fy Sy), F6-2 for noncompact flanges). Other shapes: plastic moment with a flag."""
    p = SDB.props(section); E = E_KSI; notes = []
    Mpx = Fy * p["Zx"]; Mpy = min(Fy * p["Zy"], 1.6 * Fy * p["Sy"])
    if str(p.get("Type", "W")).upper() not in ("W", "M", "HP", "S") or not p.get("rts") or not p.get("ho"):
        notes.append("%s: F2/F3/F6 I-shape provisions not applicable; Mn taken as the plastic moment (LTB / local buckling not evaluated)" % section)
        return Mpx, Mpy, notes
    ry, rts, ho, Sx, J = p["ry"], p["rts"], p["ho"], p["Sx"], p["J"]
    Lp = 1.76 * ry * math.sqrt(E / Fy)
    jc = J / (Sx * ho)
    Lr = 1.95 * rts * E / (0.7 * Fy) * math.sqrt(jc + math.sqrt(jc ** 2 + 6.76 * (0.7 * Fy / E) ** 2))
    if Lb_in <= Lp:
        Mnx = Mpx
    elif Lb_in <= Lr:
        Mnx = min(Mpx, Cb * (Mpx - (Mpx - 0.7 * Fy * Sx) * (Lb_in - Lp) / (Lr - Lp)))
    else:
        Fcr = Cb * math.pi ** 2 * E / (Lb_in / rts) ** 2 * math.sqrt(1 + 0.078 * jc * (Lb_in / rts) ** 2)
        Mnx = min(Mpx, Fcr * Sx)
    lam = p.get("bf_2tf") or p["bf"] / (2 * p["tf"]); lpf = 0.38 * math.sqrt(E / Fy); lrf = 1.0 * math.sqrt(E / Fy)
    if lam > lpf:                                                   # F3-1 / F6-2 noncompact flanges
        f = min(1.0, (lam - lpf) / (lrf - lpf))
        Mnx = min(Mnx, Mpx - (Mpx - 0.7 * Fy * Sx) * f)
        Mpy = min(Mpy, Fy * p["Zy"] - (Fy * p["Zy"] - 0.7 * Fy * p["Sy"]) * f)
        if lam > lrf:
            notes.append("%s: slender flanges (bf/2tf %.1f) -- F3-2 / F6-3 not evaluated" % (section, lam))
    return Mnx, Mpy, notes


def _material(prm, section=None, tag=None, pkg=None):
    """(Fy, Ry) of a member. B5 (scope fix 2026-12): the per-section material map first (pushover.material_map: parameter
    file by tag / label, then the grades the HR package records), then HSS / pipe / built-up box by shape type
    (sections_db.hss_material), then hinge_params `material` (the only source before B5)."""
    mt = (prm or {}).get("material") or {}
    Fy = float(mt.get("Fy_ksi", 50.0)); Ry = float(mt.get("Ry_expected", 1.1))
    if section is None or not isinstance(prm, dict):
        return Fy, Ry
    from pushover import material_map as MM
    if pkg is not None:
        MM.attach(prm, pkg)
    hm = SDB.hss_material(section, prm=prm, tag=tag)
    if hm:
        return float(hm["Fy"]), float(hm["Ry"])
    Fy2, Ry2, _src = MM.resolve(prm, section, tag, Fy, Ry)
    return float(Fy2), float(Ry2)


INTERACTION_MODES = ("ruling7", "informative", "verdict")
DEFAULT_INTERACTION = "ruling7"
# Final 2026-12-11 (item A, user decision "keep ruling 7 and remove ruling B"): AISC 342-22 C3.4a.2.b Eqs. C3-9, C3-10
# and C3-11 (grounded: hr20-r12-HR-C39-w1 q1-q6, pdf 74, printed 42; C3-5 / C3-6 hr20-r12-HR-C39-w2 q3, SNL-hr20-D-002
# q2-q5) are a COUNTED verdict check for columns whose flexure is deformation-controlled: MCx = min(Mpcex at PUF by
# C3-5 / C3-6, C3-12 / C3-13 on MCxLTB / MCxLB where those limit states apply), MCy = Mpcey at PUF (C3-7 / C3-8 for
# wide-flange shapes, C3-12 / C3-13 on MCyLB for a noncompact flange), mx = my = 1, kappa = 1; PUF = the Eq. (16.4-1)
# compression. Interpretive step (disclosed): the major-axis strength "at PUF" with "MCx = MCEx" is read as the axial-
# reduced Mpcex. Judged on the 16.4 suite mean (16.4.2: Qu = the suite mean) at the B29 precision (2 dp default).
# Runs at 60c97e20 and c86cb29 scored C3-9 as INFORMATIVE ('informative', the then default). 'verdict' = the a73832b
# H1-1 form (MCx = MCEx with an axial term) -- kept as an explicit option, as is 'informative'.
RULING7_BASIS = ("AISC 342-22 C3.4a.2.b ruling 7: C3-9 MUx/MCx + MUy/MCy <= 1 (mx = my = 1) with MCx = min(Mpcex at PUF "
                 "C3-5/C3-6, C3-12/C3-13 on MCxLTB / MCxLB where applicable) and MCy = Mpcey at PUF; C3-10 |PUF|/Pye <= 0.75; "
                 "C3-11 |PUF|/PCL <= 1; PUF = the Eq. (16.4-1) compression; interpretive step: 'MCx at PUF' read as Mpcex")


def interaction_mode(ch16):
    """force_controlled.column_flexure_interaction -- 'ruling7' (default since the final 2026-12-11 fix: AISC 342-22
    C3-9 / C3-10 / C3-11 counted on the suite mean), 'informative' (the NL-R2-16 round-4 default, 60c97e20 / c86cb29)
    or 'verdict' (the a73832b H1-1 form)."""
    m = str(((ch16 or {}).get("force_controlled") or {}).get("column_flexure_interaction", DEFAULT_INTERACTION)).strip().lower()
    if m not in INTERACTION_MODES:
        raise ValueError("ch16_params force_controlled.column_flexure_interaction must be one of %s, not %r" % (INTERACTION_MODES, m))
    return m


FC_CLASSES = ("critical", "ordinary", "noncritical")


def _sec_key(section):
    return str(section or "").strip().upper().replace(" ", "")


def fc_action_class(ch16, kind, section=None, z_in=None, override=None):
    """B1: the action class (critical | ordinary | noncritical) of a force-controlled action -- ASCE 7-22 16.4.2 /
    16.4.2.1 with the 11.2 definitions (grounded: plan nlfix-nlrha-001 q1, q9r1). The designation is the engineer's
    (USER DECISION): ch16 force_controlled.action_class by_group {"SECTION@z": cls} > by_section {"SECTION": cls} >
    the kind default ("columns", "ebf_braces"); `override` = the same mapping from --fc-class (wins). Defaults: columns
    critical (C1-23: AISC 341-22 Tables A-1.7.1 / A-1.7.2 make column axial force force-controlled and Critical at any
    P_G/P_ye, and column flexure Critical where P_G/P_ye > 0.6 -- the only case in which this tool checks column flexure
    as force-controlled; grounded: plan c1-SNL-002a q01, q02, PDF-checked; see fc_class_basis for OCBF / OMF / IMF),
    EBF braces critical (AISC 341-22 Table A-1.7.3). phi is 0.90 for both Critical and Ordinary, so the default change
    alters labels only."""
    ac = dict(((ch16 or {}).get("force_controlled") or {}).get("action_class") or {})
    for k, v in (override or {}).items():
        if k in ("by_group", "by_section"):
            ac[k] = dict(ac.get(k) or {}, **v)
        else:
            ac[k] = v
    cls = None
    if section is not None:
        sk = _sec_key(section)
        grp = {_sec_key(k.split("@")[0]) + "@" + k.split("@")[1].strip(): v for k, v in (ac.get("by_group") or {}).items() if "@" in k}
        if z_in is not None:
            cls = grp.get("%s@%.0f" % (sk, z_in))
        cls = cls or {_sec_key(k): v for k, v in (ac.get("by_section") or {}).items()}.get(sk)
    cls = str(cls or ac.get(kind) or "critical").strip().lower()
    if cls not in FC_CLASSES:
        raise ValueError("force-controlled action class %r for %s %s is not one of %s" % (cls, kind, section or "", FC_CLASSES))
    return cls


# C1-23 (grounded: plan c1-SNL-002a q01, q02; Appendix 1 table titles pdf 231-233): the AISC 341-22 Appendix 1 table
# behind the column action classes. OCBF, OMF and IMF have no Appendix 1 table; the SCBF rows (Table A-1.7.2) are used
# by analogy -- user decision 2026-12-11, "Use SCBF by analogy (Recommended)".
_FC_TABLE = {"SMF": "AISC 341-22 Table A-1.7.1 (SMF)", "SCBF": "AISC 341-22 Table A-1.7.2 (SCBF)",
             "EBF": "AISC 341-22 Table A-1.7.3 (EBF)"}
_FC_ANALOGY = ("OCBF", "OMF", "IMF")


def fc_class_basis(system):
    """C1-23: the source of the column action classes for `system` (one system, or "X/Y" for a mixed building)."""
    parts = []
    for sy in [x.strip().upper() for x in str(system or "").replace(",", "/").split("/") if x.strip()] or ["?"]:
        if sy in _FC_TABLE:
            t = _FC_TABLE[sy]
        elif sy in _FC_ANALOGY:
            t = "AISC 341-22 Table A-1.7.2 (SCBF) rows applied by analogy (no AISC 341 App. 1 table for this system)"
        else:
            t = "the Appendix 1 table for this system was not checked here; columns Critical as the conservative default"
        parts.append("%s: %s" % (sy, t))
    return ("column axial force Critical at any P_G/P_ye, column flexure Critical where P_G/P_ye > 0.6 (otherwise "
            "deformation-controlled) -- " + "; ".join(dict.fromkeys(parts)))


def fc_phi(ch16, cls):
    """B1: phi of 16.4.2.1 for the action class (grounded: plan nlfix-nlrha-001 q1) -- Critical: the material
    standard's phi (AISC 360-22 for steel, force_controlled.phi_material_standard); Ordinary 0.9; Noncritical 1.0."""
    fc = (ch16 or {}).get("force_controlled") or {}
    if cls == "critical":
        return float(fc.get("phi_material_standard", 0.9))
    if cls == "noncritical":
        return float(fc.get("phi_noncritical", 1.0))
    return float(fc.get("phi_ordinary", 0.9))


def fc_B_mode(ch16):
    """B1: '1.0' (default) or 'expected' (B = 0.9 Rne / Rn, Rne with Fye = Ry Fy) -- 16.4.2.1 permits both."""
    m = str(((ch16 or {}).get("force_controlled") or {}).get("B_mode", "1.0")).strip().lower()
    if m in ("1", "1.0", "one"):
        return "1.0"
    if m != "expected":
        raise ValueError("ch16_params force_controlled.B_mode must be '1.0' or 'expected', not %r" % m)
    return m


def _ruling7(Puf, Mux, Muy, cap, flex):
    """AISC 342-22 C3.4a.2.b at one instant (item A, ruling 7): dict(C3_9, C3_10, C3_11, MCx, MCy, basis, DC) for a
    column in compression (Puf > 0), else None. Strengths from pushover.column_fc.member_strengths on cap['r7']
    (expected strengths for a deformation-controlled axis, lower-bound for a force-controlled one); kappa = 1; both
    C3-9 terms kept (the 0.15 out-of-plane permission is not applied in the NLRHA)."""
    r7 = (cap or {}).get("r7")
    if r7 is None or Mux is None or Muy is None or not (Puf > 0.0):
        return None
    from pushover import column_fc as CFC
    MCxE, MCyE, bE = CFC.member_strengths_raw(dict(r7, force_controlled_flexure=False), Puf, 1.0)   # RF-18: no 1e-9 floor
    if "force" in (flex.get("major"), flex.get("minor")):
        MCxL, MCyL, bL = CFC.member_strengths_raw(dict(r7, force_controlled_flexure=True), Puf, 1.0)
    else:
        MCxL, MCyL, bL = MCxE, MCyE, bE
    MCx, bx = (MCxE, bE[0]) if flex.get("major") == "deformation" else (MCxL, bL[0] + " (lower bound, force-controlled)")
    MCy, by = (MCyE, bE[1]) if flex.get("minor") == "deformation" else (MCyL, bL[1] + " (lower bound, force-controlled)")
    c310 = Puf / (0.75 * r7["Pye"]) if r7.get("Pye") else None
    c311 = Puf / r7["PCL"] if r7.get("PCL") else None
    if CFC.axial_failure(MCx, MCy):                                 # RF-18: axial failure, C3-9 not evaluable
        fl = dict(r7, force_controlled_flexure=("force" in (flex.get("major"), flex.get("minor"))))
        ax = max(CFC.axial_failure_ratio(dict(r7, force_controlled_flexure=False), Puf), CFC.axial_failure_ratio(fl, Puf))
        return dict(PUF=Puf, Mux=abs(Mux), Muy=abs(Muy), MCx=max(MCx, 0.0), MCy=max(MCy, 0.0), basis=[bx, by], C3_9=None,
                    C3_10=c310, C3_11=c311, axial_failure=True, DC_axial_failure=ax, axial_failure_text=CFC.AXIAL_FAILURE_TEXT,
                    DC=max(v for v in (ax, c310, c311) if v is not None))
    c39 = abs(Mux) / MCx + abs(Muy) / MCy
    return dict(PUF=Puf, Mux=abs(Mux), Muy=abs(Muy), MCx=MCx, MCy=MCy, basis=[bx, by], C3_9=c39, C3_10=c310, C3_11=c311,
                axial_failure=False, DC=max(v for v in (c39, c310, c311) if v is not None))


def _fc_column_check(Q, Qns, cap, flex, frac_D, SMS, Ie, gamma, mode="informative"):     # callers pass interaction_mode(ch16) (default ruling7)
    """16.4.2.1 for one column with concurrent flexure (NL-18).

    Q   : dict(Pc, Pt, Mmaj, Mmin) -- mean (suite) or record peak demands; Pc compression +, Pt most tensile (signed)
    Qns : dict(P, Mmaj, Mmin) gravity-only demands of the same model (16.3.2 gravity state)
    cap : dict(phiPn, phiTn, phiMnx, phiMny, MCEx, MCEy, Pye)
    flex: dict(major/minor = "force" | "deformation", modelled=dict(major/minor = "hinge" | "elastic" | "fibre"))
    Eq. (16.4-1): (1.2 + 0.12 SMS) D + 0.5 L + 1.3 Ie (Qu - Qns)  [compression]
    Eq. (16.4-2): (0.9 - 0.12 SMS) D + 1.3 Ie (Qu - Qns)           [counteracting gravity: tension / uplift]
    (cited by content: in the converted corpus these numbers collide with the drift equation 16.4-1.)
    Flexure is classified per AISC 342-22 C3.4 (ASCE 41-23 7.5): deformation-controlled for P_G/P_ye <= 0.6, else
    force-controlled. Force-controlled flexure is transformed the same way as the axial force and resisted by phi Mn
    (AISC 360 F2/F3/F6) in both equations, combined with the axial force by the H1-1 interaction -- a force-controlled
    action of 16.4.2.1 (both settings of `mode`).
    Deformation-controlled flexure (NL-R2-16 round 4, user decision): ASCE 7-22 16.4.2 takes only the CLASSIFICATION of
    actions from ASCE 41; 16.4.2.1 checks the force-controlled action -- the column AXIAL force, Eqs. 16.4-1 vs phi Pn
    and 16.4-2 (net tension) vs phi Fy Ag -- and 16.4.2.2 judges the deformation-controlled flexure by the valid range
    of modelling only (hinge rotation). Chapter 16 adopts no P-M interaction for such a column, so with
    mode = "informative" (default, ch16_params force_controlled.column_flexure_interaction) the verdict D/C is axial
    only and AISC 342-22 C3.4a.2b (paraphrase: a column or brace whose flexure is deformation-controlled also meets
    Eqs. C3-9, C3-10 and C3-11 when in compression, with mx and my taken as 1) is reported as INFORMATIVE: DC_C3_9_info = the 16.4-1 compression with the analysed
    moment over M_CE (MCx = MCEx, C3-9 with C3-12 / C3-13 = H1-1 form), DC_C3_10_info = |P| / (0.75 Pye); in tension the
    moment is not combined (NL-R2-30). mode = "verdict": those two enter the verdict (the a73832b behaviour).
    mode = "ruling7" (DEFAULT since the final 2026-12-11 fix, see RULING7_BASIS): the axial checks above PLUS AISC 342-22
    C3-9 / C3-10 / C3-11 by the ruling-7 reading (_ruling7) at the Eq. (16.4-1) compression, all counted; the H1-1-form
    value (MCx = MCEx with an axial term, ruling B) is returned as DC_H1_info, informative only, not counted.
    A deformation-controlled axis MODELLED elastic (e.g. the minor axis of concentrated-hinge columns) whose demand
    exceeds M_CE is flagged: yielding the model cannot represent (16.3.1)."""
    k1 = 1.2 + 0.12 * SMS; k2 = 0.9 - 0.12 * SMS
    def split(qns):
        D = qns * frac_D
        return D, qns - D                                         # (D, 0.5 L) parts of the gravity demand
    Pns = Qns.get("P", 0.0) or 0.0
    D, hL = split(Pns)
    Pc_u = Q.get("Pc"); Pt_u = Q.get("Pt")
    Pr1 = k1 * D + hL + gamma * Ie * max((Pc_u if Pc_u is not None else Pns) - Pns, 0.0)
    Pr2 = k2 * D - gamma * Ie * max(Pns - (Pt_u if Pt_u is not None else Pns), 0.0)     # compression +; < 0 = net tension
    def mdem(axis, eq):
        Mu = Q.get(axis); Mns = abs(Qns.get(axis) or 0.0)
        if Mu is None:
            return None
        if flex[{"Mmaj": "major", "Mmin": "minor"}[axis]] == "deformation":
            # deformation-controlled: analysed moment, not amplified, only with compression (C3.4a.2b, NL-R2-30) --
            # used by the informative C3-9 (or the verdict with mode 'verdict'), NL-R2-16 round 4
            return Mu if eq == 1 else 0.0
        Dm, hLm = split(Mns)
        return (k1 * Dm + hLm if eq == 1 else k2 * Dm) + gamma * Ie * max(Mu - Mns, 0.0)
    def mcap(axis):
        if flex[{"Mmaj": "major", "Mmin": "minor"}[axis]] == "deformation":
            return cap["MCEx"] if axis == "Mmaj" else cap["MCEy"]
        return cap["phiMnx"] if axis == "Mmaj" else cap["phiMny"]
    def h1(Pr, Pc, mx, my):
        if mx is None or my is None:
            return None
        m = mx / mcap("Mmaj") + my / mcap("Mmin")
        r = Pr / Pc if Pc else float("inf")
        if m == 0.0:
            return r                                               # no flexure: plain axial ratio (H1-1b's r/2 needs moments)
        return r + 8.0 / 9.0 * m if r >= 0.2 else r / 2.0 + m
    mx1, my1 = mdem("Mmaj", 1), mdem("Mmin", 1); mx2, my2 = mdem("Mmaj", 2), mdem("Mmin", 2)
    flags = []
    mod = flex.get("modelled") or {}
    for axis, key, ce in (("major", "Mmaj", "MCEx"), ("minor", "Mmin", "MCEy")):
        if flex[axis] == "deformation" and mod.get(axis) == "elastic" and Q.get(key) is not None and Q[key] > cap[ce]:
            flags.append("%s-axis moment %.0f k-in > M_CE %.0f k-in but that axis is modelled ELASTIC: yielding not represented (16.3.1) -- model a %s-axis hinge or the column is NG"
                         % (axis, Q[key], cap[ce], axis))
    dc_axial = Pr1 / cap["phiPn"]
    dc_c = h1(max(Pr1, 0.0), cap["phiPn"], mx1, my1)
    dc_t = h1(-Pr2, cap["phiTn"], mx2, my2) if Pr2 < 0 else None
    dc_310 = (max(Pr1, 0.0) / (0.75 * cap["Pye"])) if (flex["major"] == "deformation" or flex["minor"] == "deformation") else None
    deform = "deformation" in (flex["major"], flex["minor"])
    axial_only = deform and mode == "informative"                # NL-R2-16 (round 4, Ch. 16 column check)
    t_lbl = ("H1-1 tension, Eq. (0.9-0.12SMS)D+1.3Ie(Qu-Qns)" if (mx2 or my2) else
             "axial tension, Eq. (0.9-0.12SMS)D+1.3Ie(Qu-Qns)" + (" (deformation-controlled flexure not combined in tension)" if deform else ""))
    if deform and mode == "ruling7":                             # final 2026-12-11, item A: ruling 7 counted
        r7 = _ruling7(max(Pr1, 0.0), mx1, my1, cap, flex)
        force_axis = "force" in (flex["major"], flex["minor"])
        cands = [(dc_axial, "axial compression, Eq. (1.2+0.12SMS)D+0.5L+1.3Ie(Qu-Qns) <= phi Pn"),
                 (dc_t, t_lbl if dc_t is not None else None)]
        if force_axis:
            cands.append((dc_c, "H1-1 compression (force-controlled axis), Eq. (1.2+0.12SMS)D+0.5L+1.3Ie(Qu-Qns)"))
        if r7:
            cands += [(r7["C3_9"], "AISC 342 C3-9 ruling 7 (%s; %s) at PUF = Eq. (16.4-1) compression" % tuple(r7["basis"])),
                      (r7["C3_10"], "AISC 342 C3-10 |PUF|/Pye <= 0.75"), (r7["C3_11"], "AISC 342 C3-11 |PUF|/PCL <= 1"),
                      (r7.get("DC_axial_failure"), r7.get("axial_failure_text"))]
        cands = [c for c in cands if c[0] is not None]
        rec_m = mx1 is not None and my1 is not None
        if cands and rec_m:
            DC, gov = max(cands, key=lambda c: c[0])
        else:
            DC, gov = dc_axial, "axial only (column moments not recorded by this run: C3-9 not evaluated)"
        return dict(demand=Pr1, demand_tension=(-Pr2 if Pr2 < 0 else 0.0), Mr_maj=mx1, Mr_min=my1, DC=DC, DC_axial=dc_axial,
                    DC_H1_comp=dc_c, DC_H1_tens=dc_t, DC_C3_10=(r7 or {}).get("C3_10", dc_310), DC_C3_11=(r7 or {}).get("C3_11"),
                    DC_C3_9=(r7 or {}).get("C3_9"), C3_9_strengths=(dict(MCx=r7["MCx"], MCy=r7["MCy"], basis=r7["basis"], PUF=r7["PUF"]) if r7 else None),
                    governing=gov, moments_recorded=rec_m, moments_needed=True, flags=flags,
                    DC_C3_9_info=None, DC_C3_10_info=None, DC_H1_info=(dc_c if not force_axis else None),
                    DC_H1_info_label="H1-1 form (MCx = MCEx with an axial term, ruling B) -- informative only, not counted",
                    interaction=mode, C3_9_in_verdict=True, axial_failure=bool((r7 or {}).get("axial_failure")),
                    DC_axial_failure=(r7 or {}).get("DC_axial_failure"))
    if axial_only:
        dc_ta = (-Pr2 / cap["phiTn"]) if Pr2 < 0 else None
        cands = [(dc_axial, "axial compression, Eq. (1.2+0.12SMS)D+0.5L+1.3Ie(Qu-Qns) <= phi Pn (flexure deformation-controlled: 16.4.2.2)"),
                 (dc_ta, "axial tension, Eq. (0.9-0.12SMS)D+1.3Ie(Qu-Qns) <= phi Fy Ag")]
    else:
        cands = [(dc_c, ("AISC 342 C3-9 (m = 1, M_CE) with " if deform else "H1-1 compression, ") + "Eq. (1.2+0.12SMS)D+0.5L+1.3Ie(Qu-Qns)"), (dc_t, t_lbl),
                 (dc_310, "AISC 342 C3-10 |P|/Pye <= 0.75")]
    cands = [c for c in cands if c[0] is not None]
    rec_m = mx1 is not None and my1 is not None
    if cands and (axial_only or rec_m):
        DC, gov = max(cands, key=lambda c: c[0])
    else:
        DC, gov = dc_axial, "axial only (column moments not recorded by this run)"
    return dict(demand=Pr1, demand_tension=(-Pr2 if Pr2 < 0 else 0.0), Mr_maj=mx1, Mr_min=my1, DC=DC, DC_axial=dc_axial, DC_H1_comp=dc_c,
                DC_H1_tens=dc_t, DC_C3_10=dc_310, governing=gov, moments_recorded=rec_m, moments_needed=not axial_only, flags=flags,
                DC_C3_9_info=(dc_c if deform else None), DC_C3_10_info=(dc_310 if deform else None), interaction=mode,
                C3_9_in_verdict=bool(deform and not axial_only))


def _record_column_dcs(ev, Qns, cap, flex, frac_D, SMS, Ie, gamma, mode="informative"):     # callers pass interaction_mode(ch16) (default ruling7)
    """One record, one column: dict(DC = the verdict D/C, C3_9 = AISC 342 C3-9 at the concurrent compression instant
    (deformation-controlled flexure; None otherwise), C3_10). The 16.4.2.1 interaction at the most utilised CONCURRENT
    (P, Mmaj, Mmin) instants (compression and tension) and the pure-axial checks at the record's axial peaks; for a
    column with deformation-controlled flexure and mode 'informative' the verdict is the axial checks only (NL-R2-16
    round 4, Ch. 16 column check). None if the run did not record concurrent forces (older build)."""
    if not ev or ev.get("conc_c") is None:
        return None
    cc = ev["conc_c"]; ct = ev.get("conc_t")
    deform = "deformation" in (flex["major"], flex["minor"])
    if deform and mode == "ruling7":
        # Final 2026-12-11 (item A): ruling-7 C3-9 / C3-10 / C3-11 at each recorded concurrent compression instant
        # (conc_c: most utilised; conc_m: largest concurrent moment pair while in compression) -- the worst of them --
        # plus the axial checks at the record's axial peaks (C3-10 / C3-11 there too).
        insts = [t for t in (cc, ev.get("conc_m")) if t is not None]
        cks = [_fc_column_check(dict(Pc=t[0], Pt=None, Mmaj=t[1], Mmin=t[2]), Qns, cap, flex, frac_D, SMS, Ie, gamma, mode) for t in insts]
        c3 = _fc_column_check(dict(Pc=ev.get("Pc"), Pt=ev.get("Pt"), Mmaj=0.0, Mmin=0.0), Qns, cap, flex, frac_D, SMS, Ie, gamma, mode)
        w = max(cks, key=lambda c: c["DC"]) if cks else None
        out = [c["DC"] for c in cks] + [c3["DC_axial"], c3["DC_H1_tens"], c3.get("DC_C3_10"), c3.get("DC_C3_11")]
        if ct is not None and "force" in (flex["major"], flex["minor"]):
            out.append(_fc_column_check(dict(Pc=None, Pt=ct[0], Mmaj=ct[1], Mmin=ct[2]), Qns, cap, flex, frac_D, SMS, Ie, gamma, mode)["DC_H1_tens"])
        vals = [v for v in out if v is not None]
        c39 = [c["DC_C3_9"] for c in cks if c.get("DC_C3_9") is not None]
        c310 = [v for v in [c.get("DC_C3_10") for c in cks] + [c3.get("DC_C3_10")] if v is not None]
        c311 = [v for v in [c.get("DC_C3_11") for c in cks] + [c3.get("DC_C3_11")] if v is not None]
        h1 = [c["DC_H1_info"] for c in cks if c.get("DC_H1_info") is not None]
        return dict(DC=(max(vals) if vals else None), C3_9=(max(c39) if c39 else None), C3_10=(max(c310) if c310 else None),
                    C3_11=(max(c311) if c311 else None), H1_info=(max(h1) if h1 else None),
                    screen_DC=max([v for v in (c3["DC_axial"], c3["DC_H1_tens"]) if v is not None] or [0.0]),
                    governing=(w["governing"] if w else None), axial_failure=any(c.get("axial_failure") for c in cks))
    c1 = _fc_column_check(dict(Pc=cc[0], Pt=None, Mmaj=cc[1], Mmin=cc[2]), Qns, cap, flex, frac_D, SMS, Ie, gamma, mode)
    c3 = _fc_column_check(dict(Pc=ev.get("Pc"), Pt=ev.get("Pt"), Mmaj=0.0, Mmin=0.0), Qns, cap, flex, frac_D, SMS, Ie, gamma, mode)
    if deform and mode != "verdict":
        out = [c3["DC_axial"], c3["DC_H1_tens"]]                   # H1_tens without moment = the axial tension ratio
    else:
        out = [c1["DC_H1_comp"]]
        if ct is not None:
            c2 = _fc_column_check(dict(Pc=None, Pt=ct[0], Mmaj=ct[1], Mmin=ct[2]), Qns, cap, flex, frac_D, SMS, Ie, gamma, mode)
            out.append(c2["DC_H1_tens"])
        out += [c3["DC_axial"], c3["DC_H1_tens"], c3["DC_C3_10"]]
    vals = [v for v in out if v is not None]
    return dict(DC=(max(vals) if vals else None), C3_9=(c1["DC_H1_comp"] if deform else None), C3_10=(c3["DC_C3_10"] if deform else None))


def _record_column_dc(ev, Qns, cap, flex, frac_D, SMS, Ie, gamma, mode="informative"):     # callers pass interaction_mode(ch16) (default ruling7)
    """The verdict D/C of _record_column_dcs (None for an older build)."""
    r = _record_column_dcs(ev, Qns, cap, flex, frac_D, SMS, Ie, gamma, mode)
    return r["DC"] if r else None


def screen_mode(mode):
    """The interaction setting of the per-record 16.4.1.1 item 3 screen (force-controlled actions only). Final
    2026-12-11 (item A): with 'ruling7' the AISC 342-22 C3-9 / C3-10 / C3-11 of a column whose flexure is
    deformation-controlled is a requirement on the suite mean (16.4.2: Qu = the suite mean; user: "Mean governs") and is
    not a force-controlled action of 16.4.1.1 item 3 (grounded nlfix-nlrha-001 q15: item 3 names Critical / Ordinary
    force-controlled elements), so the per-record screen keeps the axial checks of 'informative'; single-record C3-9
    values are disclosed (per_record_fc), not counted."""
    return "informative" if mode == "ruling7" else mode


def _len(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x > 0 and math.isfinite(x) else None


def design_column_lengths(pkg, section, z1, z2, L):
    """NL-R2-25: the unbraced lengths the HR design used for this column, per axis (AISC 360-22 E2: Lc = K L for
    buckling about each axis; F2: Lb between points braced against lateral displacement of the compression flange or
    twist of the cross section). Source: design/calc_package.json members[*] with a column role/kind and this section:
      * inputs.brace_points_in (elevations of the column's brace points, e.g. girts / inner-flange braces / crane
        level): the element's span [z1, z2] is cut at the points inside it -> Lcy = Lb = the longest piece, Lcx =
        inputs.Lcx_in or K L (strong axis spans the full member, frame-plane stability by the DAM, K = 1);
      * inputs.Lcx_in / Lcy_in / Lb_in (per-axis lengths), used when the member's length_in equals this element's
        length (a group record of a different length is not this element's bracing).
    Several matching records (e.g. lateral and gravity groups of one section) -> the longest lengths (conservative).
    None when the package gives nothing for this column: the caller keeps K = 1 and the member length about both axes
    and Lb = member length (the previous, conservative default)."""
    calc = getattr(pkg, "calc", None) or {}
    recs = []
    sec_n = str(section or "").strip().upper().replace(" ", "")
    for m in calc.get("members") or []:
        inp = (m or {}).get("inputs") or {}
        role = str(inp.get("role") or "") + " " + str(inp.get("kind") or "")
        # review D4(a): the role as a whole word ("lateral_col", "gravity_col", "col", "column"), never "collector"
        if not ({"col", "column", "columns"} & set(re.split(r"[^a-z]+", role.lower()))) \
                or str(inp.get("section") or "").strip().upper().replace(" ", "") != sec_n:
            continue
        K = _len(inp.get("K")) or 1.0
        Lcx = _len(inp.get("Lcx_in")); Lcy = _len(inp.get("Lcy_in")) or _len(inp.get("Lc_weak_in")); Lb = _len(inp.get("Lb_in"))
        Lm = _len(inp.get("length_in"))
        pts = inp.get("brace_points_in")
        src = "calc_package members[%s].inputs" % m.get("id")
        if isinstance(pts, (list, tuple)) and len(pts) >= 2 and all(_len(x) is not None or x in (0, 0.0) for x in pts):
            pts = sorted(float(x) for x in pts)
            # review D4(b): only an element lying within the record's member (inside its brace-point span, no longer than
            # the member)
            if not (pts[0] - 1.0 <= min(z1, z2) and max(z1, z2) <= pts[-1] + 1.0) or (Lm is not None and L > Lm + 1.0):
                continue
            lo, hi = min(z1, z2), max(z1, z2)
            cuts = [lo] + [x for x in pts if lo + 1e-6 < x < hi - 1e-6] + [hi]
            seg = max(b - a for a, b in zip(cuts[:-1], cuts[1:]))
            # review D4(b): the strong axis spans the whole MEMBER, not this element (an element split at a brace point,
            # Ex33 336 / 120 in of the 456 in column): Lcx = max(Lcx_in, K x member length)
            Lmem = Lm if Lm is not None else (pts[-1] - pts[0])
            recs.append(dict(Lcx=max(Lcx or 0.0, K * Lmem, L), Lcy=seg, Lb=seg, K=K, source="%s.brace_points_in %s (element %.0f-%.0f in)" % (
                src, "/".join("%.0f" % x for x in pts), lo, hi)))
        elif Lcx or Lcy or Lb:
            if Lm is None or abs(Lm - L) > 1.0:
                continue
            recs.append(dict(Lcx=Lcx or K * L, Lcy=Lcy or K * L, Lb=Lb or Lcy or L, K=K,
                             source="%s.%s" % (src, "/".join(k for k in ("Lcx_in", "Lcy_in", "Lb_in") if _len(inp.get(k))))))
    if not recs:
        return None
    if len(recs) == 1:
        return recs[0]
    # review D4(c): several matching records (e.g. lateral and gravity groups of one section) -> the longest length PER
    # AXIS (conservative), as documented
    return dict(Lcx=max(r["Lcx"] for r in recs), Lcy=max(r["Lcy"] for r in recs), Lb=max(r["Lb"] for r in recs),
                K=max(r["K"] for r in recs), source="per-axis maxima of " + "; ".join(r["source"] for r in recs))


def _column_caps(pkg, c, prm, phi_col, B):
    sec = pkg.schedule.get(c, {}).get("section"); e = next(e for e in pkg.model.elements if e["tag"] == c)
    p1, p2 = pkg.model.nodes[e["n1"]], pkg.model.nodes[e["n2"]]
    L = math.dist(p1, p2)
    Fy, Ry = _material(prm, sec, c, pkg)                          # B5: the member's own material
    dl = design_column_lengths(pkg, sec, p1[2], p2[2], L)          # NL-R2-25: the design's per-axis bracing
    if dl:
        Pn, KLr = column_Pn(sec, L, Fy=Fy, Lcx=dl["Lcx"], Lcy=dl["Lcy"])
        Lb = dl["Lb"]
    else:
        Pn, KLr = column_Pn(sec, L, Fy=Fy)
        Lb = L
    Mnx, Mny, notes = column_Mn(sec, Lb, Fy=Fy)
    Mcx, Mcy, _ = column_Mn(sec, Lb, Fy=Ry * Fy)                 # expected strengths M_CE (Fye = Ry Fy), AISC 342 C3.3a.2
    notes = list(notes)
    if dl:
        notes.append("%s: Lcx %.0f / Lcy %.0f / Lb %.0f in from the HR design (%s)" % (sec, dl["Lcx"], dl["Lcy"], dl["Lb"], dl["source"]))
    A = SDB.props(sec)["A"]
    if B == "expected":                                           # B1: B = 0.9 Rne / Rn, Rne with Fye = Ry Fy (16.4.2.1)
        Pne = column_Pn(sec, L, Fy=Ry * Fy, **({"Lcx": dl["Lcx"], "Lcy": dl["Lcy"]} if dl else {}))[0]
        BP, BT = 0.9 * Pne / Pn, 0.9 * Ry
        BMx, BMy = (0.9 * Mcx / Mnx if Mnx else 0.9), (0.9 * Mcy / Mny if Mny else 0.9)
        notes.append("%s: B = 0.9 Rne/Rn (Fye = Ry Fy): %.2f compression, %.2f tension, %.2f / %.2f flexure" % (sec, BP, BT, BMx, BMy))
    else:
        BP = BT = BMx = BMy = float(B)
    # Final 2026-12-11 (item A, ruling 7): the AISC 342-22 C3.4a.2.b strengths at PUF, shared with the NSP check
    # (pushover.column_fc.strength_table). FyL = the member's Fy (AISC 342-22 A5.2 Exception for a Table A5.2
    # specification, grounded nlfix-nsp-002 q02) unless material.FyL_ksi is given for the global material.
    from pushover import column_fc as _CFC
    mt = (prm or {}).get("material") or {}
    FyL = float(mt["FyL_ksi"]) if (mt.get("FyL_ksi") is not None and abs(float(mt.get("Fy_ksi", 50.0)) - Fy) < 1e-9) else Fy
    PCL = Pn if FyL == Fy else column_Pn(sec, L, Fy=FyL, **({"Lcx": dl["Lcx"], "Lcy": dl["Lcy"]} if dl else {}))[0]
    r7 = _CFC.strength_table(sec, Fy=Fy, FyL=FyL, Fye=Ry * Fy, Lb=Lb, PCL=PCL, KLr=KLr,
                             length_source=(dl or {}).get("source", "member length, K = 1 (no per-axis bracing in the package)"))
    return sec, e, L, KLr, notes, dict(r7=r7, phiPn=phi_col * BP * Pn, phiTn=phi_col * BT * Fy * A, phiMnx=phi_col * BMx * Mnx, phiMny=phi_col * BMy * Mny, phi=phi_col,
                                       B=(B if B == "expected" else float(B)),
                                       MCEx=Mcx, MCEy=Mcy, Pye=Ry * Fy * A, Pn=Pn, Fy=Fy,
                                       Lcx=(dl or {}).get("Lcx", L), Lcy=(dl or {}).get("Lcy", L), Lb=Lb,
                                       length_source=(dl or {}).get("source", "member length, K = 1 (no per-axis bracing in the package)"))


# --------------------------------------------------------------------------- NL-R2-16: ASCE 7-22 16.4.2.1 Exception 2
# Exception 2 of 16.4.2.1: a force-controlled action limited by the formation of a yield mechanism (other than shear
# in structural walls) need only satisfy Eqs. (16.4-3) (1.2 + 0.12 SMS) D + 0.5 L + 0.2 S + Emc <= phi B Rn and
# (16.4-4) (0.9 - 0.12 SMS) D + Emc <= phi B Rn -- load factor 1.0 on Emc, the capacity-limited earthquake effect of
# the yielding components developing their plastic capacity (material standard, or rational analysis with expected
# properties and strain hardening). phi and B are those of 16.4.2.1 (unchanged). Implemented for COLUMN AXIAL FORCE:
# Emc = statics of the column line above the column with every yielding component that frames into it at its
# capacity in the model (beam hinges at their capping moment Mc = (Mc/My) Mpe, Fye = Ry Fy; braces at h x Pye in
# tension and Pcre / 0.3 Pcre in compression = AISC 341-22 F2.3 analyses (a) / (b); BRBs at omega Qce / beta omega
# Qce), one sway direction per analysis, X, Y and both together (AISC 341-22 D1.4a / F2.3, columns common to
# intersecting frames). Exception 2 relaxes the axial demand only (NL-R2-16 round 4, user decision): the Eq. (16.4-3)
# compression is combined with the analysed concurrent moments over M_CE by AISC 342-22 C3-9 (m = 1), as C3.4a.2b
# requires of columns deformation-controlled for flexure in compression; the hinge rotation stays a
# deformation-controlled action (16.4.2.2).
_SWAYS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def _released_major(pkg, e, slot="Iy"):
    """(i_released, j_released) for the strong axis, the same reading nonlinear_model uses (beams: -releasey)."""
    rel = e.get("release") or []
    flag = "-releasey" if slot == "Iy" else "-releasez"
    code = int(rel[rel.index(flag) + 1]) if flag in rel else 0
    return code in (1, 3), code in (2, 3)


def mechanism_axial_bounds(pkg, hinges_meta, specs, prm, plasticity=None):
    """NL-R2-16 / 16.4.2.1 Exception 2: capacity-limited seismic axial force Emc of every column.

    Returns {col_tag: dict(qualifies, reason, Emc_c, Emc_t, n_fuses, governing_c, governing_t)}: Emc_c / Emc_t =
    largest compression / tension (kip, seismic part only) delivered to the column by the components framing into
    its column line at and above its top, every component at its capacity in the model. A column does NOT qualify
    (default 16.4-1/16.4-2 check stays) when anything delivering vertical force to that line is not a yielding
    component with a bounded backbone (elastic moment-connected beam end, elastic brace, unknown element, vertical
    equalDOF), when no yielding component delivers seismic force at all (e.g. gravity columns), when the column is
    inclined. Fibre plasticity: the beam capacity is still taken as (Mc/My) Mpe of the AISC 342 backbone; the fibres
    harden without a cap (1 %), so evaluate() never lets Emc fall below the analysed suite maximum."""
    from pushover import nonlinear_model as NM
    nodes = pkg.model.nodes
    beam_end, brace, links = {}, {}, set()
    for t, m in (hinges_meta or {}).items():
        k = m.get("kind")
        if k == "beam":
            beam_end[(m["ele"], m.get("end"))] = (specs[t], float(m.get("rbs_offset_in") or 0.0))
        elif k == "brace":
            brace[m["ele"]] = specs[t]
        elif k == "link":
            links.add(m["ele"])
    bp = (prm or {}).get("beam_flexure") or {}
    old_meta = not any("rbs_offset_in" in m for m in (hinges_meta or {}).values())
    if old_meta and (plasticity == "fibre" or int(bp.get("rbs_segments") or 0) == 7):
        # results recorded before the hinge offset was kept: RBS-centre hinges (fibre RBS / 7-segment remesh) sit at
        # a + b/2 from the joint -> the same package geometry the model builder used (NM.beam_params_for)
        for kk, (s, off) in list(beam_end.items()):
            try:
                geo = NM.beam_params_for(pkg, prm, s.section, fr=True)[1].get("rbs")
            except Exception:                                       # noqa: BLE001
                geo = None
            if geo:
                beam_end[kk] = (s, geo["a_in"] + 0.5 * geo["b_in"])
    h_t = float((((prm or {}).get("brace_axial") or {}).get("tension") or {}).get("hardening_ratio", 1.0) or 1.0)
    kind = {e["tag"]: NM.member_kind(pkg, e) for e in pkg.model.elements}
    at_node = {}
    for e in pkg.model.elements:
        at_node.setdefault(e["n1"], []).append(e); at_node.setdefault(e["n2"], []).append(e)
    vert_tied = set()
    for a in (getattr(pkg.model, "equal_dofs", None) or []):          # equalDOF(master, slave, dofs...) tying vertical DOF 3
        if len(a) > 2 and 3 in [int(x) for x in a[2:] if str(x).lstrip("-").isdigit()]:
            vert_tied.update((int(a[0]), int(a[1])))
    cols = [e for e in pkg.model.elements if "etype" not in e and kind[e["tag"]] == "col"]
    key = lambda n: (round(nodes[n][0], 1), round(nodes[n][1], 1))
    stack_nodes = {}
    for e in cols:
        if key(e["n1"]) == key(e["n2"]):
            stack_nodes.setdefault(key(e["n1"]), set()).update((e["n1"], e["n2"]))

    def contributions(n, line, analysis):
        """[(component tag, f(d) -> downward force on node n under sway d)] for one node; raises ValueError with the
        reason when a component delivering vertical force there is not a bounded yielding component."""
        out = []
        pn = nodes[n]
        for e in at_node.get(n, []):
            t = e["tag"]; m = e["n2"] if e["n1"] == n else e["n1"]; pm = nodes[m]
            k = kind[t]
            if k == "col" and "etype" not in e:
                if m in line and key(m) == key(n):
                    continue                                         # the column line itself
                raise ValueError("inclined or offset column %s frames into the column line" % t)
            L = math.dist(pn, pm)
            u = ((pm[0] - pn[0]) / L, (pm[1] - pn[1]) / L)
            if k == "beam" and "etype" not in e:
                caps = []
                ri, rj = _released_major(pkg, e)
                for end, rel in ((1, ri), (2, rj)):
                    h = beam_end.get((t, end))
                    if h is not None:
                        s, off = h
                        caps.append((s.Mc_over_My * s.Mpe_kipin, off))
                    elif rel:
                        caps.append((0.0, 0.0))
                    else:
                        raise ValueError("beam %s end %d is moment-connected but has no yielding hinge (elastic or force-controlled)" % (t, end))
                Mtot = caps[0][0] + caps[1][0]
                if Mtot <= 0.0:
                    continue                                         # pinned both ends: gravity shear only (in Qns)
                V = Mtot / max(L - caps[0][1] - caps[1][1], 1e-6)   # plastic shear of the beam (hinges at the RBS centres)
                out.append((t, (lambda d, V=V, u=u: -V * float(np.sign(u[0] * d[0] + u[1] * d[1])))))
            elif k == "brace":
                s = brace.get(t)
                if s is None:
                    raise ValueError("brace %s has no nonlinear axial model (elastic brace)" % t)
                bot, top = (n, m) if pn[2] < pm[2] else (m, n)
                p_bt = (nodes[top][0] - nodes[bot][0], nodes[top][1] - nodes[bot][1])
                if hasattr(s, "omega"):                              # BRB: AISC 342 C3.3 adjusted strengths
                    Nt = s.omega * s.Pye_kip; Nc = s.beta * s.omega * s.Pye_kip
                else:                                                # AISC 341-22 F2.3 (a) expected / (b) post-buckling
                    # final 2026-12-11: the F2.3 expected compression min(Ry Fy Ag, Fne Ag / 0.877) (hr-ex30-n1-HR-W1 q97,
                    # pdf 123), no longer the backbone buckling force (now P_CE = Fcre Ag, AISC 342-22 C3.3a.1)
                    Nt = h_t * s.Pye_kip; Nc = (getattr(s, "Pc_cl_kip", 0.0) or s.Pcre_kip) * (0.3 if analysis == "b" else 1.0)
                dz = (pn[2] - pm[2]) / L
                out.append((t, (lambda d, Nt=Nt, Nc=Nc, p=p_bt, dz=dz:
                                (Nt if (p[0] * d[0] + p[1] * d[1]) > 1e-9 else (-Nc if (p[0] * d[0] + p[1] * d[1]) < -1e-9 else 0.0)) * dz)))
            else:
                raise ValueError("element %s (%s) frames into the column line and is not a modelled yielding component" % (t, e.get("etype") or k))
        return out

    res = {}
    for c in cols:
        t = c["tag"]
        if key(c["n1"]) != key(c["n2"]):
            res[t] = dict(qualifies=False, reason="inclined column: no vertical column line to take the mechanism statics on"); continue
        line = stack_nodes[key(c["n1"])]
        z_top = max(nodes[c["n1"]][2], nodes[c["n2"]][2])
        above = sorted(n for n in line if nodes[n][2] >= z_top - 1e-6)
        try:
            if any(n in vert_tied for n in above):
                raise ValueError("a node of the column line carries a vertical equalDOF")
            best_c = (0.0, None); best_t = (0.0, None); fuses = set()
            for analysis in (("a", "b") if brace else ("a",)):
                comps = [cc for n in above for cc in contributions(n, line, analysis)]
                fuses.update(tg for tg, _ in comps)
                for d in _SWAYS:
                    F = sum(f(d) for _, f in comps)
                    lab = "sway %s%s%s" % ("+X" if d[0] > 0 else ("-X" if d[0] < 0 else ""), "+Y" if d[1] > 0 else ("-Y" if d[1] < 0 else ""),
                                           (", F2.3 analysis (%s)" % analysis) if brace else "")
                    if F > best_c[0]:
                        best_c = (F, lab)
                    if -F > best_t[0]:
                        best_t = (-F, lab)
        except ValueError as ex:
            res[t] = dict(qualifies=False, reason=str(ex)); continue
        if not fuses:
            res[t] = dict(qualifies=False, reason="no yielding component delivers seismic axial force to this column line: the action is not limited by a yield mechanism")
            continue
        res[t] = dict(qualifies=True, reason=None, Emc_c=best_c[0], Emc_t=best_t[0], governing_c=best_c[1], governing_t=best_t[1],
                      n_fuses=len(fuses), links=bool(links & fuses))
    return res, None


def _c3_9(Pr, Pc, m):
    """AISC 342-22 C3-9 with C3-11 / C3-12 / C3-13 (identical to AISC 360-22 H1-1): Pr / Pc + 8/9 m for Pr / Pc >= 0.2,
    Pr / (2 Pc) + m below; m = M_ux / M_Cx + M_uy / M_Cy with m_x = m_y = 1."""
    r = Pr / Pc if Pc else float("inf")
    if m == 0.0:
        return r
    return r + 8.0 / 9.0 * m if r >= 0.2 else r / 2.0 + m


def _exc2_column_check(Emc_c, Emc_t, Qns, cap, frac_D, SMS, S_kip=0.0, moments=None, stat=None, mode="informative"):     # callers pass interaction_mode(ch16)
    """16.4.2.1 Exception 2 for a column axial force limited by a yield mechanism (NL-R2-16):
    Eq. (16.4-3): (1.2 + 0.12 SMS) D + 0.5 L + 0.2 S + Emc <= phi B Rn   (compression, Rn = Pn of AISC 360 E3)
    Eq. (16.4-4): (0.9 - 0.12 SMS) D + Emc <= phi B Rn                   (Emc counteracting gravity: net tension vs
                                                                          phi B Fy Ag, AISC 360 D2)
    load factor 1.0 on Emc; phi, B as in 16.4.2.1. D and 0.5 L split from the model's gravity state Qns as in the
    default check. AISC 342-22 C3-10 (|P| / Pye <= 0.75) is kept on the Exception-2 compression (conservative).

    NL-R2-16 (round 4, Ch. 16 column check -- user decision): with mode 'informative' (default) the verdict is the
    axial Eqs. (16.4-3) / (16.4-4) only (the column's flexure is deformation-controlled, a condition of qualifying, and
    Chapter 16 judges it by 16.4.2.2); the C3-9 / C3-10 below are computed and reported as INFORMATIVE. With mode
    'verdict' they enter the verdict: Exception 2 relaxes the AXIAL demand only, and AISC 342-22 C3.4a.2b requires
    (paraphrase) a column or brace with deformation-controlled flexure to meet Eqs. C3-9, C3-10 and C3-11 too when in
    compression, with mx and my taken as 1 -- so
    the Eq. (16.4-3) compression is combined by C3-9 with the analysed concurrent moments over M_CE (MCx = MCEx,
    MCy = MCEy, m = 1). `moments` = per record a list of concurrent (P, |M major|, |M minor|) instants in
    compression (the record's largest concurrent moment pair in compression, run_record col_env conc_m, and the
    record's most utilised concurrent instant conc_c, whatever its sign -- conservative); per record the worst C3-9
    over them, then `stat` (the 16.4
    suite statistic) over the records. The axial force of those instants is replaced by the Eq. (16.4-3) demand.
    In net tension (Eq. 16.4-4) the deformation-controlled moment is not combined (C3.4a.2b: compression only;
    NL-R2-30), as in the default check. moments=None: no moment terms (DC_C3_9 = None, moments_recorded False).
    mode 'ruling7' (default, final 2026-12-11 item A): C3-9 by the ruling-7 reading (_ruling7, PUF = the Eq. (16.4-3)
    compression, the analysed concurrent moments of a qualifying column -- whose flexure is deformation-controlled),
    C3-10 and C3-11 on the Eq. (16.4-3) compression, all counted; the H1-1-form value is DC_H1_info (not counted)."""
    k1 = 1.2 + 0.12 * SMS; k2 = 0.9 - 0.12 * SMS
    Pns = Qns.get("P", 0.0) or 0.0
    D = Pns * frac_D; hL = Pns - D
    Pr3 = k1 * D + hL + 0.2 * (S_kip or 0.0) + Emc_c
    Pr4 = k2 * D - Emc_t                                            # compression +; < 0 = net tension
    dc3 = Pr3 / cap["phiPn"]
    dc4 = (-Pr4 / cap["phiTn"]) if Pr4 < 0 else None
    dc310 = max(Pr3, 0.0) / (0.75 * cap["Pye"])
    dc39, per_rec, Mx, My = None, None, None, None
    dc311, h1_info = None, None
    axf = None                                                       # RF-18: axial-failure D/C (C3-9 not evaluable)
    if mode == "ruling7":
        r7c = (cap or {}).get("r7") or {}
        dc311 = (max(Pr3, 0.0) / r7c["PCL"]) if r7c.get("PCL") else None
        if moments is not None and all(m for m in moments):
            per_rec, h1v = [], []
            flex_d = dict(major="deformation", minor="deformation")
            for trips in moments:
                rr = [(_ruling7(max(Pr3, 0.0), tr[1], tr[2], cap, flex_d), tr) for tr in trips]
                rr = [(r, tr) for r, tr in rr if r is not None]
                if not rr:
                    continue
                if any(r.get("axial_failure") for r, tr in rr):    # RF-18: the record's C3-9 is not evaluable
                    axf = max([axf or 0.0] + [r["DC_axial_failure"] for r, tr in rr if r.get("axial_failure")])
                    continue
                r, tr = max(rr, key=lambda x: x[0]["C3_9"])
                per_rec.append((r["C3_9"], tr[1], tr[2]))
                h1v.append(max(_c3_9(max(Pr3, 0.0), cap["phiPn"], t[1] / cap["MCEx"] + t[2] / cap["MCEy"]) for t in trips))
            if per_rec:
                vals = np.array([v[0] for v in per_rec])
                dc39 = float(stat(vals)) if stat is not None else float(vals.mean())
                h1_info = float(stat(np.array(h1v))) if stat is not None else float(np.mean(h1v))
                worst = max(per_rec, key=lambda v: v[0]); Mx, My = worst[1], worst[2]
        cands = [(dc39, "16.4.2.1 Exception 2: Eq. (16.4-3) compression as PUF with the analysed concurrent moments, AISC 342 C3-9 ruling 7 (MCx = min(Mpcex, C3-12/C3-13), MCy = Mpcey)"),
                 (dc3, "16.4.2.1 Exception 2, Eq. (16.4-3) (1.2+0.12SMS)D+0.5L+0.2S+Emc <= phi B Pn"),
                 (dc4, "16.4.2.1 Exception 2, Eq. (16.4-4) (0.9-0.12SMS)D+Emc (net tension) <= phi B Tn"),
                 (dc310, "AISC 342 C3-10 |P|/Pye <= 0.75 on the Eq. (16.4-3) compression"),
                 (dc311, "AISC 342 C3-11 |P|/PCL <= 1 on the Eq. (16.4-3) compression")]
        if axf is not None:
            from pushover import column_fc as CFC
            cands.append((axf, "on the Eq. (16.4-3) compression: " + CFC.AXIAL_FAILURE_TEXT))
            dc39, per_rec, Mx, My = None, None, None, None             # not evaluable: no C3-9 statistic over the suite
        DC, gov = max([c for c in cands if c[0] is not None], key=lambda c: c[0])
        return dict(Pr_16_4_3=Pr3, Tr_16_4_4=(-Pr4 if Pr4 < 0 else 0.0), DC_16_4_3=dc3, DC_16_4_4=dc4, DC_C3_10=dc310, DC_C3_11=dc311,
                    axial_failure=axf is not None, DC_axial_failure=axf,
                    DC_C3_9=dc39, DC_H1_info=h1_info, Mu_maj_C3_9=Mx, Mu_min_C3_9=My, moments_recorded=(dc39 is not None or axf is not None),
                    C3_9_in_verdict=True, interaction=mode, DC=DC, governing=gov, Emc_c=Emc_c, Emc_t=Emc_t, S_kip=S_kip or 0.0)
    if moments is not None and all(m for m in moments):
        per_rec = []
        for trips in moments:
            best = max(trips, key=lambda tr: tr[1] / cap["MCEx"] + tr[2] / cap["MCEy"])
            per_rec.append((_c3_9(max(Pr3, 0.0), cap["phiPn"], best[1] / cap["MCEx"] + best[2] / cap["MCEy"]), best[1], best[2]))
        vals = np.array([v[0] for v in per_rec])
        dc39 = float(stat(vals)) if stat is not None else float(vals.mean())
        worst = max(per_rec, key=lambda v: v[0]); Mx, My = worst[1], worst[2]
    cands = [(dc39, "16.4.2.1 Exception 2: Eq. (16.4-3) (1.2+0.12SMS)D+0.5L+0.2S+Emc with the analysed concurrent moments, AISC 342 C3-9 (m = 1, M_CE; C3.4a.2b)"),
             (dc3, "16.4.2.1 Exception 2, Eq. (16.4-3) (1.2+0.12SMS)D+0.5L+0.2S+Emc <= phi B Pn"),
             (dc4, "16.4.2.1 Exception 2, Eq. (16.4-4) (0.9-0.12SMS)D+Emc (net tension) <= phi B Tn"),
             (dc310, "AISC 342 C3-10 |P|/Pye <= 0.75 on the Eq. (16.4-3) compression")]
    if mode != "verdict":                                         # NL-R2-16 (round 4, Ch. 16 column check): axial only
        cands = cands[1:3]
    DC, gov = max([c for c in cands if c[0] is not None], key=lambda c: c[0])
    return dict(Pr_16_4_3=Pr3, Tr_16_4_4=(-Pr4 if Pr4 < 0 else 0.0), DC_16_4_3=dc3, DC_16_4_4=dc4, DC_C3_10=dc310, DC_C3_9=dc39,
                Mu_maj_C3_9=Mx, Mu_min_C3_9=My, moments_recorded=dc39 is not None, C3_9_in_verdict=(mode == "verdict"), interaction=mode,
                DC=DC, governing=gov,
                Emc_c=Emc_c, Emc_t=Emc_t, S_kip=S_kip or 0.0)


def _exc2_moments(runs, c):
    """Per record, the concurrent (P, |M major|, |M minor|) instants of column c for the Exception 2 C3-9 check:
    conc_m (largest concurrent moment pair in compression) and conc_c (most utilised concurrent instant). None when a
    record did not record them (older build)."""
    out = []
    for r in runs:
        ev = (r.get("col_env") or {}).get(c) or {}
        trips = [tuple(t) for t in (ev.get("conc_m"), ev.get("conc_c")) if t is not None]
        if not trips:
            return None
        out.append(trips)
    return out or None


def _per_record_fc_and_governing(results, per, col_table, grav_split, SMS, Ie, ch16, caps=None, mode=None):
    """Per-record FC D/C on suite force-controlled columns + ordered governing refine candidates.

    Governing FC refine records = motions behind the suite-worst FC column, ranked by
    per-record D/C on that column. Accepted (converged, not Ch.16-unacceptable) first.
    """
    if not col_table:
        return [], []
    fc = ch16["force_controlled"]
    mode = mode or interaction_mode(ch16)
    denom = grav_split["sum_D"] + grav_split["sum_Lexp"]
    frac_D = grav_split["sum_D"] / denom if denom else 1.0
    by_ele = {r["ele"]: r for r in col_table}
    gov_ele = max(col_table, key=lambda r: r["DC"])["ele"]
    per_record_fc = []
    candidates = []
    for i, (r, p) in enumerate(zip(results, per)):
        suite_index = i + 1
        peak = r.get("peak_colN") or {}
        env = r.get("col_env") or {}
        cols_out = []
        worst = None
        for ele, srow in by_ele.items():
            Qu = peak.get(ele)
            if Qu is None:
                continue
            Qu = float(Qu)
            rdc = _record_column_dc(env.get(ele), srow["_Qns"], caps[ele], srow["_flex"], frac_D, SMS, Ie, fc["gamma"], mode) if (caps and ele in caps) else None
            if rdc is not None:
                DC = rdc
            else:
                Qns = srow["Qns"]
                D = Qns * frac_D
                dem = (1.2 + 0.12 * SMS) * D + (Qns - D) + fc["gamma"] * Ie * max(Qu - Qns, 0.0)
                phiBRn = srow["phiBRn"]
                DC = (dem / phiBRn) if phiBRn else None
            cols_out.append(dict(ele=ele, Qu=Qu, DC=DC))
            if DC is not None:
                worst = DC if worst is None else max(worst, DC)
        gov_dc = next((c["DC"] for c in cols_out if c["ele"] == gov_ele), None)
        gov_qu = peak.get(gov_ele)
        entry = dict(
            suite_index=suite_index,
            record=r.get("record") if r.get("record") is not None else p.get("record"),
            label=r.get("label") or p.get("label"),
            converged=bool(r.get("converged")),
            unacceptable=bool(p.get("unacceptable")),
            columns=cols_out,
            worst_DC=worst,
            governing_ele=gov_ele,
            governing_ele_Qu=(float(gov_qu) if gov_qu is not None else None),
            governing_ele_DC=gov_dc,
        )
        per_record_fc.append(entry)
        if gov_dc is not None:
            candidates.append(dict(
                suite_index=suite_index,
                record=entry["record"],
                label=entry["label"],
                ele=gov_ele,
                DC=float(gov_dc),
                Qu=entry["governing_ele_Qu"],
                unacceptable=entry["unacceptable"],
                converged=entry["converged"],
            ))
    candidates.sort(key=lambda c: (
        0 if (c.get("converged") and not c.get("unacceptable")) else 1,
        -float(c["DC"]),
    ))
    return per_record_fc, candidates


def evaluate(results, pkg, ch16, PG16, grav_split, SMS, Ie=1.0, phi_col=None, B=None, rc="I_II", prm=None, planned=None, suite_size=None,
             early_abort=None, snow_col=None, fc_class=None, gm=None):
    """ASCE 7-22 16.4 scorecard of a suite (see _evaluate_core), with B1: a record whose demand on a Critical or Ordinary
    force-controlled action exceeds its capacity is an unacceptable response (16.4.1.1 item 3; grounded: plan
    nlfix-nlrha-001 q15). The per-record exceedances are found on the first evaluation; when force_controlled.
    per_record_unacceptable.apply is true (default) and a record not already unacceptable exceeds, the suite is evaluated
    again with those records flagged (the 16.4 statistic then becomes 120 % of the median of the acceptable records, not
    less than their mean). apply=false keeps the earlier behaviour: the exceedances are reported, not counted.
    phi_col / B: None = from the action class / B_mode of ch16 (B1); a number = that value for every column (legacy callers).
    fc_class: --fc-class overrides of the action classes ({"columns": "critical", "by_section": {...}, ...})."""
    kw = dict(Ie=Ie, phi_col=phi_col, B=B, rc=rc, prm=prm, planned=planned, suite_size=suite_size, early_abort=early_abort,
              snow_col=snow_col, fc_class=fc_class, gm=gm)
    acc = _evaluate_core(results, pkg, ch16, PG16, grav_split, SMS, fc_flags=None, **kw)
    pr = ((ch16.get("force_controlled") or {}).get("per_record_unacceptable") or {})
    apply = bool(pr.get("apply", True))
    flags = acc.pop("_fc_record_flags", {}) or {}                  # display form (first 3 lines) -> the record's flags
    hits = acc.get("_fc_record_hits") or {}                        # RF-6: the complete list
    already = {p["record"] for p in acc["per_record"] if p["unacceptable"]}
    new = {k: v for k, v in flags.items() if k not in already}
    if apply and new:
        acc = _evaluate_core(results, pkg, ch16, PG16, grav_split, SMS, fc_flags=flags, **kw)
        acc.pop("_fc_record_flags", None)
        hits = acc.get("_fc_record_hits") or hits
    full = fc_full_text(hits)
    v = acc["verdict"]
    v["fc_per_record"] = dict(apply=apply, basis=str(pr.get("basis", "equation")), clause="ASCE 7-22 16.4.1.1 item 3",
                              n_records_exceeding=len(flags), records={str(k): f for k, f in full.items()},
                              display_lines=FC_DISPLAY_LINES,
                              counted=(apply and bool(flags)),
                              note=("per-record force-controlled exceedances counted as unacceptable responses" if apply else
                                    "force_controlled.per_record_unacceptable.apply = false: per-record exceedances REPORTED, NOT COUNTED (earlier behaviour)"))
    for p in acc["per_record"]:
        p["fc_exceedance"] = full.get(p["record"])                # RF-6: complete; p["flags"] carries the display form
    gs = (ch16.get("gravity_system") or {})
    if gs.get("check", True) and prm is not None:                  # B20: 16.4.2.3 (grounded: plan nlfix-nlrha-001 q2)
        try:
            g = gravity_system_check(results, pkg, ch16, prm, acc)
        except Exception as ex:                                     # noqa: BLE001 -- a failed check is reported, never dropped
            g = dict(ok=None, error="%s: %s" % (type(ex).__name__, ex), columns=[], beams=[], open_items=["16.4.2.3 gravity-system check failed to run: %s" % ex])
        acc["gravity_system"] = g
        v["gravity_system_ok"] = g.get("ok")
        if g.get("ok") is False and v.get("status") == "ACCEPTABLE":
            v["status"] = "NOT ACCEPTABLE"                         # same rule as the other criteria: decided once every record ran
        elif g.get("ok") is False and v.get("status") == "INCOMPLETE":
            v["not_evaluated"] = list(v.get("not_evaluated") or []) + ["on the records completed so far the 16.4.2.3 gravity-system check fails"]
        elif g.get("ok") is None and g.get("error") and v.get("status") == "ACCEPTABLE":
            v["status"] = "INCOMPLETE"; v["not_evaluated"] = list(v.get("not_evaluated") or []) + g["open_items"]
        v["decided"] = v["status"] != "INCOMPLETE"; v["overall"] = v["status"] == "ACCEPTABLE"
    return acc


def gravity_system_columns(pkg):
    """B20: column elements that are NOT part of the seismic force-resisting system: the column stack (same plan
    position) has no moment-connected (FR) beam end and no brace at any of its nodes. Returns {tag: (x, y)}."""
    from pushover import nonlinear_model as NM
    nodes = pkg.model.nodes
    cols = [e for e in pkg.model.elements if "etype" not in e and NM.member_kind(pkg, e) == "col"]
    lateral_nodes = set()
    for e in pkg.model.elements:
        if "etype" in e:
            if "truss" in str(e.get("etype", "")).lower():
                lateral_nodes.update((e["n1"], e["n2"]))
            continue
        k = NM.member_kind(pkg, e)
        if k == "brace":
            lateral_nodes.update((e["n1"], e["n2"]))
        elif k == "beam":
            a, b = NM.fr_column_ends(pkg, e)
            if a:
                lateral_nodes.add(e["n1"])
            if b:
                lateral_nodes.add(e["n2"])
    stack = {}
    for e in cols:
        xy = (round(nodes[e["n1"]][0], 1), round(nodes[e["n1"]][1], 1))
        stack.setdefault(xy, []).append(e)
    out = {}
    for xy, es in stack.items():
        if not any(e["n1"] in lateral_nodes or e["n2"] in lateral_nodes for e in es):
            for e in es:
                out[e["tag"]] = xy
    return out


def gravity_system_beams(pkg):
    """B20: beams released about the major axis at both ends (simple-span gravity beams). {tag: level z of the beam}."""
    from pushover import nonlinear_model as NM
    out = {}
    for e in pkg.model.elements:
        if "etype" in e or NM.member_kind(pkg, e) != "beam" or not pkg.schedule.get(e["tag"], {}).get("section"):
            continue
        ri, rj = _released_major(pkg, e, NM.strong_I_slot(pkg, e, "beam"))
        if ri and rj:
            out[e["tag"]] = pkg.model.nodes[e["n1"]][2]
    return out


def _h1(Pr, Mrx, Mry, Pc, Mcx, Mcy):
    """AISC 360-22 H1.1 (Eqs. H1-1a / H1-1b; grounded: plan nlfix-nlrha-002 q4)."""
    p = Pr / Pc if Pc > 0 else float("inf")
    m = (Mrx / Mcx if Mcx > 0 else 0.0) + (Mry / Mcy if Mcy > 0 else 0.0)
    return p + 8.0 / 9.0 * m if p >= 0.2 else p / 2.0 + m


def gravity_system_check(results, pkg, ch16, prm, acc):
    """B20 -- ASCE 7-22 16.4.2.3 (grounded: plan nlfix-nlrha-001 q2): elements not in the seismic force-resisting system
    must be shown to support the gravity loads at the mean building displacements of the suite.

    Columns of the gravity system (gravity_system_columns): the MEAN over the acceptable records of the record's most
    utilised concurrent compression state (P, Mmaj, Mmin) -- gravity axial force of the model (1.0D + 0.5L of 16.3.2)
    plus the moments the record's displacements impose -- against the AISC 360-22 design strengths (phi 0.90, B = 1,
    the design's unbraced lengths) by H1-1. The concurrent state at each record's peak is at least the state at the mean
    displacements of that record, so the check is conservative. Gravity beams (released at both ends): the mean peak
    storey drift of the storey below their level is reported as the shear-connection rotation demand; it is checked only
    where gravity_system.connection_rotation_capacity_rad is supplied (USER DECISION; null -> open item, no verdict
    effect). Returns dict(ok, columns, beams, open_items, note)."""
    gs = ch16.get("gravity_system") or {}
    phi = float((ch16.get("force_controlled") or {}).get("phi_material_standard", 0.9))
    acc_recs = {p["record"] for p in acc["per_record"] if not p["unacceptable"] and (p["status"] in ("completed",) or p.get("scored_on_peaks_so_far"))}
    runs = [r for r in results if r.get("record") in acc_recs]
    gcols = gravity_system_columns(pkg)
    rows = []; open_items = []
    for c, xy in sorted(gcols.items()):
        trips = [((r.get("col_env") or {}).get(c) or {}).get("conc_c") for r in runs]
        trips = [t for t in trips if t is not None]
        if not trips:
            continue
        P = float(np.mean([t[0] for t in trips])); Mx = float(np.mean([t[1] for t in trips])); My = float(np.mean([t[2] for t in trips]))
        sec, e, L, KLr, notes, cap = _column_caps(pkg, c, prm, phi, 1.0)
        dc = _h1(max(P, 0.0), Mx, My, cap["phiPn"], cap["phiMnx"], cap["phiMny"])
        rows.append(dict(ele=c, section=sec, x_in=xy[0], y_in=xy[1], z_in=pkg.model.nodes[e["n1"]][2], n_records=len(trips),
                         P_mean=P, Mmaj_mean=Mx, Mmin_mean=My, phiPn=cap["phiPn"], phiMnx=cap["phiMnx"], phiMny=cap["phiMny"],
                         DC=_f(dc), ok=bool(_AR.dc_ok(dc) or dc <= 1.0 + 1e-9)))   # B29 basis (integration 2026-12)
    if gcols and not rows:
        open_items.append("16.4.2.3: %d gravity-system column element(s) found but no acceptable record recorded their forces" % len(gcols))
    # gravity beams: mean peak storey drift (acceptable records) of the storey below the beam's level
    beams = gravity_system_beams(pkg); brows = []
    from . import gravity_connections as GC                        # RF-19: Table C5.7 capacities by default
    bcaps = GC.beam_capacities(pkg, beams, ch16) if beams else {}
    if beams and runs:
        dr = np.mean([np.asarray(r["peak_story_drift"], float) for r in runs if r.get("peak_story_drift") is not None], axis=0)
        hs = next((r.get("heights") for r in runs if r.get("heights")), None)
        if hs:
            zs = [float(x) for x in np.cumsum(hs)]
        else:
            from pushover import nonlinear_model as NM
            zs = [z for k, z, m, sl in NM.levels(pkg)]
        scap = GC.storey_capacities(bcaps, beams, zs)
        for i, sc in sorted(scap.items()):
            dem = float(np.max(dr[i])) if i < len(dr) else None
            cap_rot = sc["cap"]
            brows.append(dict(story=i + 1, z_in=zs[i], n_beams=sc["n_beams"], rotation_demand_rad=_f(dem), capacity_rad=_f(cap_rot) if cap_rot is not None else None,
                              capacity_source=sc["sources"], capacity_basis=sc["governing"], default_geometry=sc["default_used"],
                              n_not_evaluable=sc["n_not_evaluable"],
                              DC=(_f(dem / float(cap_rot)) if (cap_rot and dem is not None) else None),
                              ok=(_rot_ok(dem, float(cap_rot)) if (cap_rot is not None and dem is not None) else None)))   # B29 basis
        if any(b["capacity_rad"] is None for b in brows):
            open_items.append("16.4.2.3: gravity-beam storey(s) %s without a connection rotation capacity (%s)"
                              % (", ".join(str(b["story"]) for b in brows if b["capacity_rad"] is None),
                                 "; ".join(sorted({c["basis"] for c in bcaps.values() if c.get("cap") is None}))[:300]))
        if any(c.get("default_used") for c in bcaps.values()):
            open_items.append("16.4.2.3 / 16.4.1.1 item 4: " + GC.DEFAULT_TEXT + " for %d of %d gravity beam(s) -- HR export pending (RF-19)"
                              % (sum(1 for c in bcaps.values() if c.get("default_used")), len(bcaps)))
        if any(b["n_not_evaluable"] for b in brows):
            open_items.append("16.4.2.3: %d gravity beam(s) not evaluable (connection type or geometry) -- listed by storey"
                              % sum(b["n_not_evaluable"] for b in brows))
    oks = [r["ok"] for r in rows] + [b["ok"] for b in brows if b["ok"] is not None]
    ok = (all(oks) if oks else None)
    return dict(ok=ok, clause="ASCE 7-22 16.4.2.3", grounded="plan nlfix-nlrha-001 q2", phi=phi, B=1.0,
                n_gravity_columns=len(gcols), n_records=len(runs), columns=rows, worst_DC=_f(max((r["DC"] for r in rows), default=0.0)) if rows else None,
                beams=brows, open_items=open_items,
                connection_capacity_basis=GC.GROUNDED + "; CP value, demand = storey drift ratio (total rotation, conservative)",
                note=("gravity-system columns (no FR beam end and no brace on their column line): mean over the acceptable records of the "
                      "record-peak concurrent compression state (gravity axial + imposed moments), AISC 360-22 H1-1 with phi %.2f, B = 1; "
                      "gravity beams: mean storey drift as connection rotation demand against the AISC 342-22 Table C5.7 shear-connection "
                      "CP rotation (RF-19; a user value overrides)" % phi))


def _evaluate_core(results, pkg, ch16, PG16, grav_split, SMS, Ie=1.0, phi_col=None, B=None, rc="I_II", prm=None, planned=None, suite_size=None,
                   early_abort=None, snow_col=None, fc_class=None, fc_flags=None, gm=None):
    """results: list of run_record outputs. Returns the 16.4 scorecard.
    fc_flags: {record: [flag, ...]} force-controlled exceedances to count as unacceptable (B1, second pass of evaluate()).

    planned    : the records the suite was meant to run (list of dicts with `record`/`id` and `label`); any not in
                 `results` are listed as not run (early abort) -- never silently dropped (NL-17).
    suite_size : number of motions in the scaled suite (16.2.2 needs >= 11).
    early_abort: dict(basis=..) when the CLI stopped the suite early.
    snow_col   : {column tag: roof snow axial S, kip} for Eq. (16.4-3) (NL-R2-16); None -> from cfg.py (gravity.column_snow_axial).
    Verdict status: ACCEPTABLE | NOT ACCEPTABLE | INCOMPLETE. NOT ACCEPTABLE is reported as soon as it is decided
    (more unacceptable records than 16.4.1.1 permits, or a failed criterion over the completed records); otherwise any
    record not completed or not run, a suite below 11 motions or a check that could not be computed gives INCOMPLETE.
    `overall` is True only for ACCEPTABLE."""
    heights = next((r["heights"] for r in results if r.get("heights")), None)
    if heights is None:                                            # no record reached the analysis stage
        from pushover import nonlinear_model as NM
        zs = [z for k, z, m, sl in NM.levels(pkg)]
        heights = [b - a for a, b in zip([0.0] + zs[:-1], zs)]
    hn = sum(heights)
    by_dir = getattr(getattr(pkg, "basis", None), "by_dir", None) or {}          # NL-R2-17: mixed systems (12.2.2)
    lim = drift_limits(ch16, hn, heights, rc, systems=({d: v.get("system") for d, v in by_dir.items()} if by_dir else None))
    n_story = len(heights)
    # ---- per-record unacceptable-response screen (16.4.1.1)
    item4 = _item4_setup(pkg, ch16, heights)                         # C1-11: 16.4.1.1 item 4 (gravity connections)
    item6 = _item6_setup(ch16, hn)                                   # C1-12: 16.4.1.1 item 6 (residual drift, > 240 ft)
    per = []
    trunc_policy = truncated_record_policy(ch16)                     # timelimit: a record stopped at the time limit / step budget
    for r in results:
        st = record_status(r)
        flags = []
        lower = st in ("incomplete", "collapse")
        if st == "incomplete" and trunc_policy == "unacceptable":       # timelimit: optional reading -- as 16.4.1.1 item 1
            flags.append("truncated at the %s -- stopped at t = %s s; counted as an unacceptable response (16.4.1.1 item 1 reading: ch16 "
                         "unacceptable_response.truncated_record = unacceptable); peaks so far are lower bounds"
                         % ("time limit" if r.get("truncated_by", "time_limit") == "time_limit" else "step budget",
                            ("%.2f" % r["t_reached"]) if r.get("t_reached") is not None else "?"))
        has_peaks = "peak_story_drift" in r
        if st == "nonconvergence":
            flags.append("non-convergence (%s)" % r.get("reason"))
        pk = _f(np.max(r["peak_story_drift"])) if (has_peaks and st in ("completed", "incomplete", "collapse")) else None
        if pk is not None and not lim.get("by_dir") and pk > lim["unacceptable_peak"]:
            flags.append("peak story drift %.2f%% > 150%% of mean limit (%.2f%%)%s" % (100 * pk, 100 * lim["unacceptable_peak"], " -- lower bound, record incomplete" if lower else ""))
        elif pk is not None and lim.get("by_dir"):                  # NL-R2-17: each direction against its own limit
            pkd = np.asarray(r["peak_story_drift"], float).reshape(len(r["peak_story_drift"]), -1)
            for j in range(min(2, pkd.shape[1])):
                pj = _f(np.max(pkd[:, j])); uj = _dir_limit(lim, j, "unacceptable_peak")
                if pj is not None and pj > uj:
                    flags.append("peak story drift %.2f%% (%s, %s) > 150%% of mean limit (%.2f%%)%s" % (100 * pj, "XY"[j], lim["by_dir"]["XY"[j]].get("system"), 100 * uj,
                                                                                               " -- lower bound, record incomplete" if lower else ""))
        beyond = []
        if st in ("completed", "incomplete", "collapse") and r.get("peak_def"):
            for t, v in r["peak_def"].items():
                s = r["specs"][t]; meta = r["hinges_meta"][t]
                p, n = r["signed_def"][t]
                if meta["kind"] == "brace":
                    if -n > s.b_c or p > s.b_t: beyond.append(t)
                elif v > s.b_pl:
                    beyond.append(t)
        if beyond:
            flags.append("%d deformation-controlled elements beyond the valid modelling range (b)%s" % (len(beyond), " -- record incomplete" if lower else ""))
        flags += list((fc_flags or {}).get(r["record"]) or [])         # B1: 16.4.1.1 item 3 (counted on the second pass)
        if has_peaks and st in ("completed", "incomplete", "collapse"):
            flags += _item4_flags(item4, r, lower)                     # C1-11
        if st == "completed":
            flags += _item6_flags(item6, r)                            # C1-12
        if r.get("collapse_stop"):                                     # B17: optional drift-based collapse stop
            flags.append("collapse: %s" % r["collapse_stop"].get("text"))
        res = r.get("residual_drift")
        scored = st == "incomplete" and trunc_policy == "score_peaks"   # timelimit (default): the peaks so far are the record's values
        trunc_note = (("stopped at the %s at t = %s s of %s s; scored on its peaks so far (the value at the limit is its value, user rule "
                       "2026-12-11) -- the rest of the record was not analysed, so these peaks may understate the demand of the full record")
                      % ("time limit" if (r.get("truncated_by") or "time_limit") == "time_limit" else "step budget (stuck)",
                         ("%.2f" % r["t_reached"]) if r.get("t_reached") is not None else "?",
                         ("%.2f" % r["t_end"]) if r.get("t_end") is not None else "?")) if scored else None
        per.append(dict(record=r["record"], label=r.get("label"), sf=r.get("sf"), converged=bool(r.get("converged")), status=st,
                        peak_drift=(pk if (st == "completed" or scored) else None), peak_drift_lower_bound=(pk if lower else None),
                        peak_roof_in=(r.get("peak_roof_in") if (st == "completed" or scored) else None),
                        residual=(_f(max(res)) if (st == "completed" and res) else None),
                        truncated=(st == "incomplete"), truncated_by=(r.get("truncated_by") or ("time_limit" if st == "incomplete" else None)),
                        t_reached=r.get("t_reached"), truncated_policy=(trunc_policy if st == "incomplete" else None), scored_on_peaks_so_far=scored,
                        truncated_note=trunc_note,
                        unacceptable=bool(flags), incomplete=(lower and not flags and not scored), flags=flags, reason=r.get("reason"),
                        seconds=r.get("seconds"), steps=r.get("steps", 0), retry=r.get("retry")))
    run_ids = {p["record"] for p in per}
    not_run = []
    for q in (planned or []):
        rid = q.get("record", q.get("id"))
        if rid not in run_ids:
            not_run.append(dict(record=rid, label=q.get("label") or q.get("earthquake") or rid))
    n_unacc = sum(1 for p in per if p["unacceptable"])
    n_incomplete = sum(1 for p in per if p["incomplete"])
    acc_runs = [r for r, p in zip(results, per) if (p["status"] == "completed" or p["scored_on_peaks_so_far"]) and not p["unacceptable"]]
    allowed = ch16["unacceptable_response"].get("max_unacceptable", {}).get(rc, ch16["unacceptable_response"]["max_unacceptable_RC_I_II"])
    # ---- mean drift (16.4): mean of all if none unacceptable; else 120% median (>= mean of acceptable) of the acceptable set
    def suite_stat(values):                       # values: array (n_records, ...) from acceptable runs
        v = np.asarray(values, float)
        if n_unacc == 0:
            return v.mean(axis=0)
        return np.maximum(1.2 * np.median(v, axis=0), v.mean(axis=0))
    drifts = np.array([r["peak_story_drift"] for r in acc_runs]) if acc_runs else None          # (n, story, 2)
    mean_drift = suite_stat(drifts) if acc_runs else None
    story_rows = [dict(story=i + 1, h_in=heights[i],
                       mean_X=(_f(mean_drift[i, 0]) if acc_runs else None), mean_Y=(_f(mean_drift[i, 1]) if acc_runs else None),
                       max_X=(_f(drifts[:, i, 0].max()) if acc_runs else None), max_Y=(_f(drifts[:, i, 1].max()) if acc_runs else None),
                       ok=((bool(all(_AR.ratio_ok(mean_drift[i][j], _dir_limit(lim, j)) for j in range(len(mean_drift[i])))) if lim.get("by_dir") else
                            bool(_AR.ratio_ok(max(mean_drift[i]), lim["mean_limit"]))) if acc_runs else None)) for i in range(n_story)]   # B29
    resid_ok_runs = [r for r in acc_runs if all(_f(x) is not None for x in r.get("residual_drift", []))]
    resid = np.array([r["residual_drift"] for r in resid_ok_runs]); mean_resid = suite_stat(resid) if len(resid_ok_runs) else None
    tall240 = hn / 12.0 > ch16["residual_drift"]["height_ft"]
    # ---- deformation-controlled elements (16.4.2.2): mean peak deformation by group vs CP and vs b
    # Each element is checked against ITS OWN limits: the members of one (kind, section, level) group can carry
    # different CP / b (columns: Table C3.6 a, b vary with P_G/P_ye; beams: span, Lb, RBS cut), so the element
    # with the largest mean deformation is not necessarily the governing one. The row shows the governing
    # element's demand and limits; Qu_*_max is the largest mean deformation in the group.
    groups = {}
    nan = float("nan")
    for r in acc_runs:
        for t, v in r["peak_def"].items():
            meta = r["hinges_meta"][t]; s = r["specs"][t]
            key = (meta["kind"], meta["section"], round(meta["z"]), meta.get("axis"))     # NL-R2-32: column minor-axis springs apart
            g = groups.setdefault(key, dict(kind=meta["kind"], section=meta["section"], z_in=round(meta["z"]), n=0, peaks=[], comp=[], tens=[], lims=[],
                                            **({"axis": meta["axis"]} if meta.get("axis") else {})))
            g["peaks"].append(v)
            g["lims"].append([s.CP, s.b_pl] + [(x if x is not None else nan) for x in (getattr(s, "CP_t", None), getattr(s, "b_t", None))])
            if meta["kind"] == "brace":
                p, n = r["signed_def"][t]; g["comp"].append(-n); g["tens"].append(p)

    def _ratio(q, lim):
        return np.where(lim > 0, q / np.where(lim > 0, lim, 1.0), 0.0)
    rows = []
    for g in groups.values():
        nr = len(acc_runs)
        peaks = np.array(g["peaks"]).reshape(nr, -1)
        lims = np.array(g["lims"], dtype=float).reshape(nr, -1, 4)[0]          # per element: CP, b, CP_t, b_t
        CP, b, CP_t, b_t = lims[:, 0], lims[:, 1], lims[:, 2], lims[:, 3]
        if g["kind"] == "brace":
            comp = suite_stat(np.array(g["comp"]).reshape(nr, -1)); tens = suite_stat(np.array(g["tens"]).reshape(nr, -1))
            dcp_c, dcp_t = _ratio(comp, CP), _ratio(tens, CP_t)
            dcv_c, dcv_t = _ratio(comp, b), _ratio(tens, b_t)
            jc, jt = int(np.argmax(dcp_c)), int(np.argmax(dcp_t))
            rows.append(dict(kind="brace", section=g["section"], z_in=g["z_in"], n=peaks.shape[1],
                             Qu_comp_in=float(comp[jc]), Qu_tens_in=float(tens[jt]),
                             Qu_comp_in_max=float(comp.max()), Qu_tens_in_max=float(tens.max()),
                             CP_comp=float(CP[jc]), CP_tens=float(CP_t[jt]), b_comp=float(b[jc]), b_tens=float(b_t[jt]),
                             DC_CP=float(max(dcp_c.max(), dcp_t.max())), DC_valid=float(max(dcv_c.max(), dcv_t.max()))))
        else:
            means = suite_stat(peaks)                   # per element suite statistic (16.4: mean, or 120% median)
            dcp, dcv = _ratio(means, CP), _ratio(means, b)
            j = int(np.argmax(dcp))
            rows.append(dict(kind=g["kind"], section=g["section"], z_in=g["z_in"], n=peaks.shape[1], Qu_rad=float(means[j]),
                             Qu_rad_max=float(means.max()), CP=float(CP[j]), b=float(b[j]),
                             DC_CP=float(dcp.max()), DC_valid=float(dcv.max()), **({"axis": g["axis"]} if g.get("axis") else {})))
    rows.sort(key=lambda r: (r["kind"], r["z_in"], r.get("axis") or ""))
    # ---- force-controlled columns (16.4.2.1) with concurrent flexure (NL-18)
    fc = ch16["force_controlled"]
    denom = grav_split["sum_D"] + grav_split["sum_Lexp"]
    frac_D = grav_split["sum_D"] / denom if denom else 1.0
    colN = {}
    env_all = {}
    for r in acc_runs:
        for c, v in r["peak_colN"].items():
            colN.setdefault(c, []).append(v)
        for c, ev in (r.get("col_env") or {}).items():
            env_all.setdefault(c, []).append(ev)
    grav0 = {}
    for r in acc_runs:
        for c, gv in (r.get("col_grav") or {}).items():
            grav0.setdefault(c, gv)
    flexmap = {}
    for r in acc_runs:
        for c, fl in (r.get("col_flexure") or {}).items():
            flexmap.setdefault(c, fl)
    col_rows = []; caps = {}; fc_notes = set(); moments_missing = False
    mode = interaction_mode(ch16)                                # NL-R2-16 (round 4, Ch. 16 column check)
    # NL-R2-16: ASCE 7-22 16.4.2.1 Exception 2 for column axial force limited by a yield mechanism (user decision 7 Oct;
    # ch16_params force_controlled.exception_2.apply). Default check (16.4-1/16.4-2 with H1-1) reported beside it.
    ex2_cfg = fc.get("exception_2") or {}
    ex2_on = bool(ex2_cfg.get("apply", True))
    ex2, ex2_note, snow_basis = {}, None, None
    if ex2_on and acc_runs:
        r0 = next((r for r in acc_runs if r.get("hinges_meta") is not None), acc_runs[0])
        try:
            ex2, ex2_note = mechanism_axial_bounds(pkg, r0.get("hinges_meta") or {}, r0.get("specs") or {}, prm, plasticity=(r0.get("stats") or {}).get("plasticity"))
        except Exception as ex:                                     # noqa: BLE001 -- never lose the default check
            ex2, ex2_note = {}, "Exception 2 not evaluated (%s: %s)" % (type(ex).__name__, ex)
        if snow_col is None:
            try:
                from . import gravity as GR
                snow_col, snow_basis = GR.column_snow_axial(pkg)
            except Exception as ex:                                 # noqa: BLE001
                snow_col, snow_basis = {}, "S not computed (%s) -- taken as 0" % ex
        else:
            snow_basis = "S per column supplied by the caller"
    B_used = B if B is not None else ("expected" if fc_B_mode(ch16) == "expected" else float(fc.get("B", 1.0)))
    exc1 = bool(fc.get("noncritical_exception_1", False))
    cls_of = {}
    for c, vals in colN.items():
        e0 = next(e for e in pkg.model.elements if e["tag"] == c)
        sec0 = pkg.schedule.get(c, {}).get("section")
        cls = fc_action_class(ch16, "columns", sec0, pkg.model.nodes[e0["n1"]][2], override=fc_class)        # B1
        cls_of[c] = cls
        sec, e, L, KLr, notes, cap = _column_caps(pkg, c, prm, (phi_col if phi_col is not None else fc_phi(ch16, cls)), B_used)
        fc_notes.update(notes); caps[c] = cap
        evs = env_all.get(c) or []
        Qns = grav0.get(c) or dict(P=PG16.get(c, 0.0), Mmaj=0.0, Mmin=0.0)      # older runs: elastic-model PG, no moments
        flex = flexmap.get(c) or dict(major="force", minor="force", modelled={})
        mean = lambda key: (_f(suite_stat(np.array([ev[key] for ev in evs if ev.get(key) is not None]))) if any(ev.get(key) is not None for ev in evs) else None)
        Q = dict(Pc=(mean("Pc") if evs else _f(suite_stat(np.array(vals)))), Pt=mean("Pt") if evs else None,
                 Mmaj=mean("Mmaj") if evs else None, Mmin=mean("Mmin") if evs else None)
        chk = _fc_column_check(Q, Qns, cap, flex, frac_D, SMS, Ie, fc["gamma"], mode)    # non-concurrent envelope of mean peaks
        axial_only = not chk["moments_needed"]
        rd = [_record_column_dcs((r.get("col_env") or {}).get(c), Qns, cap, flex, frac_D, SMS, Ie, fc["gamma"], mode) for r in acc_runs]
        if rd and all(v is not None and v["DC"] is not None for v in rd):
            dc_conc = _f(suite_stat(np.array([v["DC"] for v in rd])))
            env_info = dict(DC_envelope=chk["DC"], governing_envelope=chk["governing"])
            r7m = mode == "ruling7" and chk.get("C3_9_in_verdict")
            chk = dict(chk, DC=dc_conc, governing=("16.4 mean of the per-record axial peaks (both 16.4.2.1 equations; flexure deformation-controlled -> 16.4.2.2); "
                                                   if axial_only else
                                                   ("16.4 mean of the per-record AISC 342 C3-9 / C3-10 / C3-11 (ruling 7) and axial checks at concurrent (P, M) instants -- Mean governs; "
                                                    if r7m else
                                                    "16.4 mean of the per-record interaction at concurrent (P, M) instants (both 16.4.2.1 equations, H1-1); "))
                       + "non-concurrent envelope of mean peaks: %.2f (%s)%s" % (env_info["DC_envelope"], env_info["governing_envelope"],
                                                                                 " -- informative only, not counted" if r7m else ""), **env_info)
            if r7m:                                               # final 2026-12-11, item A: the counted ruling-7 terms
                for key, src in (("DC_C3_9", "C3_9"), ("DC_C3_10", "C3_10"), ("DC_C3_11", "C3_11")):
                    if all(v.get(src) is not None for v in rd):
                        chk[key] = _f(suite_stat(np.array([v[src] for v in rd])))
                if all(v.get("H1_info") is not None for v in rd):
                    chk["DC_H1_info"] = _f(suite_stat(np.array([v["H1_info"] for v in rd])))
                chk["C3_9_per_record"] = [(_f(v["C3_9"]) if v.get("C3_9") is not None else None) for v in rd]   # disclosed, not counted
                n_axf = sum(1 for v in rd if v.get("axial_failure"))
                if n_axf:                                         # RF-18: disclosed; the record D/C carries the axial term
                    from pushover import column_fc as CFC
                    chk.update(axial_failure=True, n_records_axial_failure=n_axf,
                               axial_failure_note="%d of %d record(s): %s" % (n_axf, len(rd), CFC.AXIAL_FAILURE_TEXT))
                chk["envelope_counted"] = False
            else:
                if all(v["C3_9"] is not None for v in rd):           # informative C3-9 at the concurrent instants
                    chk["DC_C3_9_info"] = _f(suite_stat(np.array([v["C3_9"] for v in rd])))
                if all(v["C3_10"] is not None for v in rd):
                    chk["DC_C3_10_info"] = _f(suite_stat(np.array([v["C3_10"] for v in rd])))
        chk = dict(chk, DC_default=chk["DC"], governing_default=chk["governing"],
                   fc_basis="16.4.2.1 Eqs. (16.4-1)/(16.4-2)" + (" axial (flexure deformation-controlled, 16.4.2.2)" if axial_only else
                                                                 ((" with AISC 342 C3-9/C3-10/C3-11 by ruling 7 (column_flexure_interaction = ruling7, counted on the suite mean)" if mode == "ruling7" else
                                                                   " with AISC 342 C3-9/C3-10 (column_flexure_interaction = verdict)") if chk["C3_9_in_verdict"] else " with H1-1")))
        if ex2_on:
            eb = ex2.get(c) or dict(qualifies=False, reason=ex2_note or "no mechanism bound for this column")
            info = dict(qualifies=bool(eb.get("qualifies")), reason=eb.get("reason"))
            if info["qualifies"] and (flex.get("major") != "deformation" or flex.get("minor") != "deformation"):
                info.update(qualifies=False, reason="flexure is force-controlled (P_G/P_ye > 0.6, AISC 342 C3.4): the moment is not a yielding-component action, the H1-1 interaction stays")
            if info["qualifies"] and chk.get("flags"):
                info.update(qualifies=False, reason="a deformation-controlled axis modelled elastic exceeds M_CE: the yield mechanism is not represented by the model (16.3.1)")
            if info["qualifies"]:
                pns = Qns.get("P", 0.0) or 0.0
                pc_max = max([ev["Pc"] for ev in evs if ev.get("Pc") is not None] or [max(vals)])
                pt_min = min([ev["Pt"] for ev in evs if ev.get("Pt") is not None] or [pns])
                a_c, a_t = max(pc_max - pns, 0.0), max(pns - pt_min, 0.0)
                # Emc: the mechanism statics with the model capacities, never below what the analysis delivered (suite max
                # of the record peaks: dynamic effects, fibre hardening beyond Mc/My) -- conservative.
                info.update(Emc_mech_c=eb["Emc_c"], Emc_mech_t=eb["Emc_t"], governing_c=eb.get("governing_c"), governing_t=eb.get("governing_t"), n_fuses=eb.get("n_fuses"),
                            analysed_max_c=a_c, analysed_max_t=a_t, Emc_c=max(eb["Emc_c"], a_c), Emc_t=max(eb["Emc_t"], a_t),
                            Emc_basis=("mechanism statics" if (a_c <= eb["Emc_c"] + 1e-6 and a_t <= eb["Emc_t"] + 1e-6) else
                                       "analysed suite maximum (above the mechanism statics %.0f / %.0f kip: dynamic effects or hardening beyond Mc/My)" % (eb["Emc_c"], eb["Emc_t"])))
            if info["qualifies"]:
                x = _exc2_column_check(info["Emc_c"], info["Emc_t"], Qns, cap, frac_D, SMS, (snow_col or {}).get(c, 0.0),
                                       moments=_exc2_moments(acc_runs, c), stat=suite_stat, mode=mode)
                info.update(x)
                # An exception RELAXES the requirement ("need only satisfy"): a qualifying column is acceptable when it meets
                # EITHER the default equations or Eqs. (16.4-3)/(16.4-4). Exception 2 is used only where it gives the
                # lower D/C; where the full-mechanism E_mc exceeds the analysed demand (e.g. braces far from their capacity in
                # a low-seismic building) the default check governs and Exception 2 is reported for information.
                # NL-R2-16 (round 4): with column_flexure_interaction = verdict never without the C3-9 moment terms
                need_m = mode in ("verdict", "ruling7")
                info["used"] = bool((x["moments_recorded"] or not need_m) and x["DC"] < chk["DC_default"])
                if info["used"]:
                    chk = dict(chk, DC=x["DC"], governing=x["governing"] + " [default 16.4-1/16.4-2: %.2f]" % chk["DC_default"],
                               fc_basis="16.4.2.1 Exception 2, Eqs. (16.4-3)/(16.4-4)" + ((" with AISC 342 C3-9/C3-10/C3-11 (ruling 7)" if mode == "ruling7" else " with AISC 342 C3-9/C3-10") if need_m else " axial"))
                    if mode == "ruling7":                         # counted terms of the basis used (E_mc pairing)
                        chk.update(DC_C3_9=x.get("DC_C3_9"), DC_C3_10=x.get("DC_C3_10"), DC_C3_11=x.get("DC_C3_11"),
                                   axial_failure=bool(x.get("axial_failure")), DC_axial_failure=x.get("DC_axial_failure"))   # RF-18
                    else:
                        if x.get("DC_C3_9") is not None:          # informative C3-9 of the basis used (E_mc pairing)
                            chk["DC_C3_9_info"] = x["DC_C3_9"]
                        chk["DC_C3_10_info"] = x.get("DC_C3_10")
                elif need_m and not x["moments_recorded"]:
                    chk = dict(chk, governing=chk["governing"] + " [Exception 2 not used: concurrent moments not recorded by this run, C3-9 cannot be evaluated]")
                else:
                    chk = dict(chk, governing=chk["governing"] + " [Exception 2 not needed: 16.4-3/16.4-4%s D/C %.2f >= default]" % (" + C3-9" if need_m else "", x["DC"]))
            chk["exception_2"] = info
        if chk["moments_needed"] and not chk["moments_recorded"]:  # NL-R2-16 (round 4): only where moments enter the verdict
            moments_missing = True
        col_rows.append(dict(ele=c, section=sec, z_in=pkg.model.nodes[e["n1"]][2], Qu=Q["Pc"], Qu_tension=Q["Pt"], Qns=Qns.get("P", 0.0),
                             action_class=cls, phi=cap["phi"], B=cap["B"], exempt_exception_1=bool(exc1 and cls == "noncritical"),
                             Mu_maj=Q["Mmaj"], Mu_min=Q["Mmin"], Mns_maj=Qns.get("Mmaj"), Mns_min=Qns.get("Mmin"),
                             flexure_major=flex["major"], flexure_minor=flex["minor"], modelled=flex.get("modelled") or {}, phiBRn=cap["phiPn"], phiTn=cap["phiTn"],
                             phiMnx=cap["phiMnx"], phiMny=cap["phiMny"], MCEx=cap["MCEx"], MCEy=cap["MCEy"], Fy=cap["Fy"], KLr=KLr,
                             Lcx_in=cap["Lcx"], Lcy_in=cap["Lcy"], Lb_in=cap["Lb"], length_source=cap["length_source"],
                             _Qns=Qns, _flex=flex, **chk))
    # B1: every column's per-record check data (before the grouping below drops the private keys)
    fc_all = [dict(ele=r["ele"], section=r["section"], z_in=r["z_in"], cls=r["action_class"], Qns=r["_Qns"], flex=r["_flex"], cap=caps[r["ele"]],
                   exempt=r["exempt_exception_1"], ex2=((r.get("exception_2") or {}) if (r.get("exception_2") or {}).get("used") else None))
              for r in col_rows]
    # group the worst per (section, z)
    best = {}; dflt = {}
    for r in col_rows:
        k = (r["section"], round(r["z_in"]))
        if k not in best or r["DC"] > best[k]["DC"]:
            best[k] = r
        dflt[k] = max(dflt.get(k, 0.0), r.get("DC_default", r["DC"]))
    info39, cnt39, h1i = {}, {}, {}
    for r in col_rows:
        k = (r["section"], round(r["z_in"]))
        if r.get("DC_C3_9_info") is not None:
            info39[k] = max(info39.get(k, 0.0), r["DC_C3_9_info"])
        if mode == "ruling7" and r.get("DC_C3_9") is not None:
            cnt39[k] = max(cnt39.get(k, 0.0), r["DC_C3_9"])
        if r.get("DC_H1_info") is not None:
            h1i[k] = max(h1i.get(k, 0.0), r["DC_H1_info"])
    for k, r in best.items():
        r["DC_default_group_max"] = dflt[k]                        # NL-R2-16: worst default-check D/C of the group
        if k in info39:
            r["DC_C3_9_info_group_max"] = info39[k]                # NL-R2-16 (round 4): informative AISC 342 C3-9
        if k in cnt39:
            r["DC_C3_9_group_max"] = cnt39[k]                      # final 2026-12-11 item A: counted ruling-7 C3-9
        if k in h1i:
            r["DC_H1_info_group_max"] = h1i[k]                     # H1-1 form (ruling B): informative only, not counted
    col_table = sorted(best.values(), key=lambda r: (r["z_in"], r["section"]))
    per_record_fc, governing_fc_records = _per_record_fc_and_governing(
        results, per, col_table, grav_split, SMS, Ie, ch16, caps=caps, mode=mode)
    for r in col_table:
        r.pop("_Qns", None); r.pop("_flex", None)
    if governing_fc_records:
        primary = next(
            (c for c in governing_fc_records if c.get("converged") and not c.get("unacceptable")),
            governing_fc_records[0],
        )
        # Annotate suite-governing column with the preferred refine suite index.
        gov_row = max(col_table, key=lambda r: r["DC"]) if col_table else None
        if gov_row is not None:
            gov_row["suite_index"] = primary["suite_index"]
            gov_row["governing_record"] = primary.get("record")
            gov_row["governing_record_DC"] = primary.get("DC")
    # ---- verdict
    n_run = len(results)
    n_suite = suite_size if suite_size is not None else (len(planned) if planned else n_run)
    suite_gaps, not_evaluated = [], []
    if n_incomplete:
        suite_gaps.append("%d record(s) incomplete (work budget exhausted; every committed step converged; ch16 "
                          "unacceptable_response.truncated_record = incomplete) -- re-run them" % n_incomplete)
    if not_run:
        suite_gaps.append("%d record(s) of the suite not run%s" % (len(not_run), (" (early abort: %s)" % early_abort.get("basis")) if early_abort else ""))
    if n_suite < ch16["n_motions"]["min"]:
        suite_gaps.append("suite of %d motions < %d required by 16.2.2" % (n_suite, ch16["n_motions"]["min"]))
    elif n_run + len(not_run) < n_suite:
        suite_gaps.append("only %d of the %d suite records were selected for this run" % (n_run + len(not_run), n_suite))
    # B18 (grounded: plan nlfix-nlrha-001 q11 16.2.4; 16.2.3.2 plan nlms-ADM-001 q2): the suite must meet the 90 % floor
    # and the +-10 % orientation condition; a suite that misses either cannot be ACCEPTABLE -> INCOMPLETE (re-select /
    # re-orient). ch16 orientation.in_verdict = false reproduces earlier builds (reported only), disclosed.
    gm_checks = suite_checks(gm, ch16)
    not_evaluated += suite_gaps
    not_evaluated += [c["text"] for c in gm_checks if c["in_verdict"] and c["ok"] is False]   # a failed criterion still decides NOT ACCEPTABLE
    if not acc_runs:
        not_evaluated.append("no completed acceptable record: suite statistics (mean drift, element demands) not computed")
    if moments_missing and col_table:
        not_evaluated.append("column moments not recorded (results from an older build): 16.4.2.1 combined axial + flexure not evaluated -- re-run")
    mean_ok = all(s["ok"] for s in story_rows) if acc_runs else None
    # B1: a Noncritical action modelled with its strength loss is exempt (16.4.2.1 Exception 1, only when declared); B29 rounding
    fc_ok = (bool(col_table) and all(_AR.dc_ok(r["DC"]) for r in col_table if not r.get("exempt_exception_1"))) if acc_runs else None
    # NL-R2-22: EBF braces -- force-controlled, critical (AISC 341-22 Table A-1.7.3), modelled elastic
    B_ebf = 1.0 if (B_used == "expected") else float(B_used)        # EBF braces: B = 1.0 unless a number is given
    cls_ebf = fc_action_class(ch16, "ebf_braces", override=fc_class)                                   # B1
    brace_fc, brace_fc_notes = ebf_brace_fc(acc_runs, results, frac_D, SMS, Ie, fc["gamma"], B_ebf, prm, suite_stat, phi=fc_phi(ch16, cls_ebf), action_class=cls_ebf)
    if brace_fc and fc_ok is not None:
        fc_ok = fc_ok and all(_AR.dc_ok(r["DC"]) for r in brace_fc)
    # RF-32: column-base connections of the HR block (pushover.base_connections) -- every action force-controlled
    # (AISC 342-22 has no nonlinear criteria for column bases; ASCE 41-23 7.5.1.1), Eqs. 16.4-1 / 16.4-2 on the suite
    # statistic, Exception 2 for the flexure of an axis limited by the column hinge above; B = 1.0
    from pushover import base_connections as _BCN
    cls_base = fc_action_class(ch16, "base_connections", override=fc_class)
    base_fc, base_hits, base_notes = _BCN.nlrha_rows(pkg, prm, acc_runs, results, frac_D, SMS, Ie, fc["gamma"], suite_stat,
                                                     cls=cls_base, phi=(None if cls_base == "critical" else fc_phi(ch16, cls_base)),
                                                     ex2_on=ex2_on) if acc_runs else ([], {}, [])
    if base_fc and fc_ok is not None:                               # every class (Exception 1 is not applied to bases)
        fc_ok = fc_ok and all(_AR.dc_ok(r["DC"]) for r in base_fc)
    base_open = sorted({"%s @ node %s: %s" % (r["section"], r["node"], x) for r in base_fc for x in r["open_items"]})
    if base_open:
        not_evaluated.append("base connections: %d force-controlled action(s) not evaluated (%s): %s -- open items, never a pass"
                             % (len(base_open), _BCN.NOT_IN_CORPUS, "; ".join(base_open[:6]) + (" ..." if len(base_open) > 6 else "")))
    if fc_ok and moments_missing:
        fc_ok = None                              # axial-only pass is not a pass of the combined check (an axial-only failure stays decisive)
    verdict = dict(
        n_records=n_run, n_suite=n_suite, n_not_run=len(not_run), n_incomplete=n_incomplete, n_completed=sum(1 for p in per if p["status"] == "completed"),
        n_nonconvergence=sum(1 for p in per if p["status"] == "nonconvergence"),
        n_unacceptable=n_unacc, unacceptable_allowed=allowed, unacceptable_ok=(n_unacc <= allowed),
        n_collapse=sum(1 for p in per if p["status"] == "collapse"),
        n_fc_unacceptable=sum(1 for p in per if any("force-controlled" in f and "16.4.1.1 item 3" in f for f in p["flags"])),
        mean_drift_ok=mean_ok, mean_drift_max=(_f(np.nanmax(mean_drift)) if acc_runs else None),
        deformation_ok=(all(_AR.dc_ok(r["DC_CP"]) for r in rows) if acc_runs else None), valid_range_ok=(all(_AR.dc_ok(r["DC_valid"]) for r in rows) if acc_runs else None),
        worst_DC_CP=(max((r["DC_CP"] for r in rows), default=None) if acc_runs else None),
        worst_DC_valid=(max((r["DC_valid"] for r in rows), default=None) if acc_runs else None),
        acceptance_rounding=_AR.record(),                         # B29: the precision the checks above were judged at
        force_controlled_ok=fc_ok,
        worst_FC_DC=(max((r["DC"] for r in col_table if not r.get("exempt_exception_1")), default=None)),
        fc_action_classes=dict(columns={k: sum(1 for v in cls_of.values() if v == k) for k in FC_CLASSES if any(v == k for v in cls_of.values())},
                               ebf_braces=(cls_ebf if brace_fc else None), B_mode=("expected" if B_used == "expected" else B_used),
                               noncritical_exception_1=exc1,
                               table_basis=fc_class_basis(getattr(getattr(pkg, "basis", None), "system", None)),   # C1-23
                               source=("phi_col override %.2f" % phi_col) if phi_col is not None else "ch16 force_controlled.action_class" + (" + --fc-class" if fc_class else "")),
        worst_FC_DC_ebf_braces=(max((r["DC"] for r in brace_fc), default=None)),
        worst_FC_DC_base_connections=(max((r["DC"] for r in base_fc), default=None)),                      # RF-32
        base_connections=dict(action_class=(cls_base if base_fc else None), n=len(base_fc), open_items=base_open, notes=base_notes,
                              basis=_BCN.CLASS_BASIS, strength_basis=_BCN.STRENGTH_BASIS, grounded=_BCN.GROUNDED),
        worst_FC_DC_default=(max((r.get("DC_default_group_max", r["DC"]) for r in col_table), default=None)),
        FC_exception_2=_exc2_summary(col_table, ex2_on, ex2_note, snow_basis),
        # NL-R2-16 (round 4, Ch. 16 column check): AISC 342-22 C3.4a.2b (C3-9, m = 1) -- informative unless the switch says verdict
        column_flexure_interaction=mode,
        column_flexure_interaction_basis=(RULING7_BASIS + "; counted on the 16.4 suite mean at the B29 precision; per-record values "
                                          "disclosed, not counted (16.4.1.1 item 3 names force-controlled actions only); the H1-1-form "
                                          "envelope is informative only, not counted. Runs at 60c97e20 / c86cb29 scored C3-9 as informative."
                                          if mode == "ruling7" else None),
        worst_C3_9=(max((r.get("DC_C3_9_group_max") for r in col_table if r.get("DC_C3_9_group_max") is not None), default=None)),
        worst_C3_9_column=(lambda rr: ("%s @ z %.0f in" % (rr["section"], rr["z_in"])) if rr else None)(
            max((r for r in col_table if r.get("DC_C3_9_group_max") is not None), key=lambda r: r["DC_C3_9_group_max"], default=None)),
        columns_axial_failure=sorted({"%s @ z %.0f in" % (r["section"], r["z_in"]) for r in col_rows if r.get("axial_failure")}),   # RF-18
        worst_H1_info=(max((r.get("DC_H1_info_group_max") for r in col_table if r.get("DC_H1_info_group_max") is not None), default=None)),
        worst_C3_9_info=(max((r.get("DC_C3_9_info_group_max") for r in col_table if r.get("DC_C3_9_info_group_max") is not None), default=None)),
        worst_C3_9_info_column=(lambda rr: ("%s @ z %.0f in" % (rr["section"], rr["z_in"])) if rr else None)(
            max((r for r in col_table if r.get("DC_C3_9_info_group_max") is not None), key=lambda r: r["DC_C3_9_info_group_max"], default=None)),
        residual_applicable=tall240, residual_ok=(None if not tall240 else (bool(_AR.ratio_ok(np.max(mean_resid), ch16["residual_drift"]["limit"])) if mean_resid is not None else None)),
        unacceptable_item4=_item_summary(item4, per, "16.4.1.1 item 4"), unacceptable_item6=_item_summary(item6, per, "16.4.1.1 item 6"),
        truncated_records=[dict(record=p["record"], label=p.get("label"), truncated_by=p.get("truncated_by"), t_reached=p.get("t_reached"),
                                policy=p.get("truncated_policy"), note=(p.get("truncated_note") or "; ".join(p["flags"]) or p.get("reason")))
                           for p in per if p.get("truncated")],
        truncated_record_policy=trunc_policy)
    crit_fail = [k for k in ("mean_drift_ok", "deformation_ok", "force_controlled_ok") if verdict[k] is False] + (["residual_ok"] if (tall240 and verdict["residual_ok"] is False) else [])
    if not verdict["unacceptable_ok"]:
        status = "NOT ACCEPTABLE"                 # decided: more unacceptable records than 16.4.1.1 permits; the rest cannot change it
    elif crit_fail and not suite_gaps:
        status = "NOT ACCEPTABLE"
    elif not_evaluated:
        status = "INCOMPLETE"
        if crit_fail:
            not_evaluated.append("on the records completed so far these criteria fail: %s" % ", ".join(crit_fail))
    else:
        status = "ACCEPTABLE"
    verdict["status"] = status
    verdict["suite_checks"] = gm_checks
    verdict["not_evaluated"] = not_evaluated
    verdict["decided"] = status != "INCOMPLETE"
    verdict["overall"] = status == "ACCEPTABLE"
    rec_hits = _per_record_fc_hits(results, fc_all, frac_D, SMS, Ie, fc["gamma"], mode, ch16, prm, B_ebf, cls_ebf, snow_col)
    if cls_base != "noncritical":                                   # RF-32: base connections, 16.4.1.1 item 3
        for rec, hl in base_hits.items():
            st = next((record_status(r) for r in results if r.get("record") == rec), None)
            if st not in ("completed", "incomplete", "collapse"):
                continue
            for h in hl:
                if not _AR.dc_ok(h["DC"]):
                    h["text"] = ("force-controlled %s action exceeds capacity: base connection of column %s @ node %s (%s), D/C %s with "
                                 "this record's peak demand (16.4.1.1 item 3)" % (cls_base, h["section"], h["node"], h["check"], _AR.describe(h["DC"])))
                    rec_hits.setdefault(rec, []).append(h)
            if rec in rec_hits:
                rec_hits[rec].sort(key=lambda h: -h["DC"])
    return dict(_fc_record_flags=fc_display(rec_hits), _fc_record_hits=rec_hits, limits=lim, per_record=per, story=story_rows, mean_residual=(mean_resid.tolist() if mean_resid is not None else None),
                deformation_groups=rows, force_controlled_columns=col_table, verdict=verdict, hn_in=hn,
                force_controlled_ebf_braces=brace_fc,
                force_controlled_base_connections=base_fc,                                                  # RF-32
                per_record_fc=per_record_fc, governing_fc_records=governing_fc_records, records_not_run=not_run,
                fc_notes=sorted(fc_notes | set(brace_fc_notes)), drift_method=("aligned_points" if all(r.get("drift_method") == "aligned_points" for r in results if record_status(r) == "completed") else "legacy_corner_nodes"))


# --------------------------------------------------------------------------- C1-11 / C1-12: 16.4.1.1 items 4 and 6 per record
def _item4_setup(pkg, ch16, heights):
    """C1-11 / RF-19 -- ASCE 7-22 16.4.1.1 item 4 (grounded: plan c1-SNL-001a q14): a record is an unacceptable response
    where an element that is not explicitly modelled deforms beyond the limit at which it can no longer carry its
    gravity load. In this tool those elements are the shear (simple) connections of the gravity beams (released at both
    ends, B20): their rotation demand in a record is the record's peak storey drift of the storey below the beam level
    -- the same measure as the B20 mean check. RF-19: the capacity of each storey is the smallest AISC 342-22 Table C5.7
    CP rotation of its gravity-beam connections (nlrha.gravity_connections: user value > HR export > disclosed default),
    so item 4 is evaluated by default. ch16 unacceptable_response.item4_gravity_connections.apply = false switches the
    per-record count off (disclosed)."""
    cfg = ((ch16.get("unacceptable_response") or {}).get("item4_gravity_connections") or {})
    apply = bool(cfg.get("apply", True))
    try:
        beams = gravity_system_beams(pkg)
    except Exception:                                               # noqa: BLE001 -- packages without a schedule/model
        beams = {}
    zs = [float(x) for x in np.cumsum(heights)] if heights else []
    from . import gravity_connections as GC
    caps = GC.beam_capacities(pkg, beams, ch16) if beams else {}
    scap = GC.storey_capacities(caps, beams, zs) if (beams and zs) else {}
    st_caps = {i: s["cap"] for i, s in scap.items() if s["cap"] is not None}
    stories = sorted(st_caps)
    n_def = sum(1 for c in caps.values() if c.get("default_used"))
    srcs = sorted({c.get("source") for c in caps.values() if c.get("cap") is not None})
    if not apply:
        status, why = "off", "unacceptable_response.item4_gravity_connections.apply = false: not counted (disclosed)"
    elif not beams:
        status, why = "not_applicable", "no gravity beam with shear connections at both ends in the model"
    elif not stories:
        status, why = "not_evaluated", ("%d gravity beam(s) with shear connections: no connection rotation capacity could be "
                                        "formed (%s)" % (len(beams), "; ".join(sorted({c["basis"] for c in caps.values()}))[:240]))
    else:
        status, why = "evaluated", ("record peak storey drift at the %d gravity-beam storey(s) vs the connection rotation capacity "
                                    "%.4f-%.4f rad (%s; %s)%s" % (len(stories), min(st_caps.values()), max(st_caps.values()),
                                                                 GC.GROUNDED if "user" not in srcs else "user value", ", ".join(srcs),
                                                                 (" -- " + GC.DEFAULT_TEXT + " for %d of %d beam(s)" % (n_def, len(beams))) if n_def else ""))
    return dict(status=status, why=why, cap=(min(st_caps.values()) if st_caps else None), caps=st_caps, stories=stories,
                n_beams=len(beams), default_used=n_def, sources=srcs)


def _rot_ok(demand, cap):
    """RF-19: rotation demand vs capacity at the B29 precision; a zero capacity (Table C5.7 footnote [a] / [d] floor)
    admits no rotation."""
    if cap <= 0.0:
        return bool(demand <= 0.0)
    return bool(_AR.ratio_ok(demand, cap))


def _item4_flags(it, r, lower=False):
    if it["status"] != "evaluated":
        return []
    pk = np.asarray(r["peak_story_drift"], float).reshape(len(r["peak_story_drift"]), -1)
    caps = it.get("caps") or {i: it["cap"] for i in it["stories"]}
    worst = None
    for i in it["stories"]:
        if i < len(pk):
            v = float(np.nanmax(pk[i])); c = caps[i]
            if not _rot_ok(v, c) and (worst is None or v / max(c, 1e-12) > worst[0] / max(worst[2], 1e-12)):   # B29 rounding
                worst = (v, i, c)
    if worst is None:
        return []
    return ["gravity-beam connection rotation %.4f rad (storey %d drift) > capacity %.4f rad (16.4.1.1 item 4)%s"
            % (worst[0], worst[1] + 1, worst[2], " -- lower bound, record incomplete" if lower else "")]


def _item6_setup(ch16, hn_in):
    """C1-12 -- ASCE 7-22 16.4.1.1 item 6 (grounded: plan c1-SNL-001a q14): for a structure taller than 240 ft, a record
    whose residual drift in any storey exceeds 0.015 h_sx is an unacceptable response. Values from ch16
    unacceptable_response.residual_drift_item6 (height_ft, limit); apply = false switches it off (disclosed)."""
    cfg = ((ch16.get("unacceptable_response") or {}).get("residual_drift_item6") or {})
    h_ft = float(cfg.get("height_ft", 240)); lim = float(cfg.get("limit", 0.015)); apply = bool(cfg.get("apply", True))
    hn_ft = hn_in / 12.0
    if not apply:
        status, why = "off", "unacceptable_response.residual_drift_item6.apply = false: not counted (disclosed)"
    elif hn_ft <= h_ft:
        status, why = "not_applicable", "h_n %.0f ft <= %.0f ft" % (hn_ft, h_ft)
    else:
        status, why = "evaluated", "h_n %.0f ft > %.0f ft: record residual storey drift vs %.3f h_sx" % (hn_ft, h_ft, lim)
    return dict(status=status, why=why, limit=lim, height_ft=h_ft)


def _item6_flags(it, r):
    if it["status"] != "evaluated":
        return []
    res = [_f(x) for x in (r.get("residual_drift") or [])]
    res = [(x, i) for i, x in enumerate(res) if x is not None]
    if not res:
        return []
    x, i = max(res)
    return ["residual storey drift %.2f%% (storey %d) > %.1f%% h_sx (16.4.1.1 item 6)" % (100 * x, i + 1, 100 * it["limit"])] \
        if _AR.ratio_ok(x, it["limit"]) is False else []


def _item_summary(it, per, clause):
    tag = "(%s)" % clause
    n = sum(1 for p in per if any(tag in f for f in p["flags"]))
    return dict(clause="ASCE 7-22 " + clause, status=it["status"], basis=it["why"], n_records=n)


def suite_checks(gm, ch16):
    """B18: the ground-motion suite conditions of the verdict -- 16.2.3.2 (suite mean of the maximum-direction spectra not
    below 90 % of the target in the period range) and 16.2.4 (mean component spectrum applied in each direction within
    +-10 % of the mean of all components). [] when the scaling record is not available (older callers)."""
    if not gm:
        return []
    o = (ch16 or {}).get("orientation") or {}
    tol = float(o.get("tol", 0.10)); inv = bool(o.get("in_verdict", True))
    out = []
    if gm.get("passes_90pct") is not None:
        ok = bool(gm["passes_90pct"])
        out.append(dict(check="scaling_90pct", clause="16.2.3.2", ok=ok, in_verdict=True,
                        text=("16.2.3.2: suite mean / target minimum %.3f %s 0.90 over the period range" % (gm.get("min_ratio_in_range") or float("nan"), ">=" if ok else "<"))))
    if gm.get("orientation_ok") is not None:
        ok = bool(gm["orientation_ok"])
        out.append(dict(check="orientation", clause="16.2.4", ok=ok, in_verdict=inv,
                        text=("16.2.4 orientation: mean component spectrum per direction deviates X %.1f%% / Y %.1f%% from the mean of all components (limit %.0f%%)%s"
                              % (100 * (gm.get("orientation_dev_x") or 0), 100 * (gm.get("orientation_dev_y") or 0), 100 * tol,
                                 "" if ok else (" -- NOT MET: re-orient or re-select the suite" if inv else " -- NOT MET (reported only: orientation.in_verdict = false)")))))
    nf = gm.get("near_fault") or {}
    if nf.get("near_fault") and not nf.get("rotation_applied"):     # C1-13: 16.2.4 near-fault rotation not applied
        out.append(dict(check="near_fault_rotation", clause="16.2.4", ok=False, in_verdict=True,
                        text=nf.get("text") or "16.2.4: near-fault site -- fault-normal / fault-parallel rotation NOT applied"))
    return out


FC_DISPLAY_LINES = 3                                   # RF-6: the per-record item-3 list is displayed to 3 lines, stored in full


def _per_record_fc_flags(results, fc_all, frac_D, SMS, Ie, gamma, mode, ch16, prm, B_ebf, cls_ebf, snow_col=None):
    """The DISPLAY form of the per-record item-3 list ({record: [text, ...]}, the first FC_DISPLAY_LINES exceedances
    and a count of the rest) -- see _per_record_fc_hits for the complete list (RF-6)."""
    return fc_display(_per_record_fc_hits(results, fc_all, frac_D, SMS, Ie, gamma, mode, ch16, prm, B_ebf, cls_ebf, snow_col))


def fc_display(hits, n=FC_DISPLAY_LINES):
    """{record: [hit dict]} -> {record: [text]} truncated for display (unchanged wording)."""
    out = {}
    for rec, hl in hits.items():
        txt = [h["text"] for h in hl[:n]] + (["... and %d more force-controlled exceedance(s)" % (len(hl) - n)] if len(hl) > n else [])
        out[rec] = txt
    return out


def fc_full_text(hits):
    """{record: [hit dict]} -> {record: [text]} complete (RF-6: stored in full)."""
    return {rec: [h["text"] for h in hl] for rec, hl in hits.items()}


def _per_record_fc_hits(results, fc_all, frac_D, SMS, Ie, gamma, mode, ch16, prm, B_ebf, cls_ebf, snow_col=None):
    """B1 / ASCE 7-22 16.4.1.1 item 3 (grounded: plan nlfix-nlrha-001 q15): per record, the Critical and Ordinary
    force-controlled actions whose demand exceeds the capacity. Basis 'equation' (ch16 force_controlled.
    per_record_unacceptable.basis): the 16.4.2.1 check of the suite (Eqs. 16.4-1 / 16.4-2 with the same phi B Rn and the
    same interaction setting) with the record's own peak demands in place of the suite mean; a column accepted under
    Exception 2 takes the lower of that and Eqs. 16.4-3 / 16.4-4 with E_mc = max(mechanism statics, the record's
    analysed peak). Noncritical actions are never counted (item 3 names Critical and Ordinary only). Records that did
    not complete or failed to converge are skipped (incomplete records: their lower-bound peaks count when they
    already exceed). Returns {record: [flag, ...]}.
    Follow-up 2026-12-11 (user standing rule and default decision "Default 2 decimals (Recommended)", B29): a record
    exceeds when its D/C fails the B29 acceptance helper (pushover.acceptance_rounding.dc_ok), i.e. at 2 decimals by
    default (a D/C below 1.005 is not counted) and unrounded with --acceptance-decimals none (any D/C above 1.0 counts),
    the same basis as the suite-mean force-controlled check."""
    pr = ((ch16.get("force_controlled") or {}).get("per_record_unacceptable") or {})
    basis = str(pr.get("basis", "equation")).lower()
    if basis != "equation":
        raise ValueError("force_controlled.per_record_unacceptable.basis must be 'equation', not %r" % basis)
    k1 = 1.2 + 0.12 * SMS
    out = {}
    for r in results:
        if record_status(r) not in ("completed", "incomplete", "collapse"):
            continue
        env = r.get("col_env") or {}; peak = r.get("peak_colN") or {}; grav = r.get("col_grav") or {}
        hits = []
        for f in fc_all:
            if f["cls"] == "noncritical" or f["exempt"]:
                continue
            c = f["ele"]; Qns = grav.get(c) or f["Qns"]; cap = f["cap"]
            dc = _record_column_dc(env.get(c), Qns, cap, f["flex"], frac_D, SMS, Ie, gamma, screen_mode(mode))
            if dc is None and peak.get(c) is not None:                  # older build: axial peak only
                pns = Qns.get("P", 0.0) or 0.0; D = pns * frac_D
                dc = (k1 * D + (pns - D) + gamma * Ie * max(float(peak[c]) - pns, 0.0)) / cap["phiPn"]
            if dc is None:
                continue
            x2 = f.get("ex2")
            if x2:
                ev = env.get(c) or {}
                pns = Qns.get("P", 0.0) or 0.0
                a_c = max((ev.get("Pc") if ev.get("Pc") is not None else (peak.get(c) or pns)) - pns, 0.0)
                a_t = max(pns - (ev.get("Pt") if ev.get("Pt") is not None else pns), 0.0)
                xr = _exc2_column_check(max(x2.get("Emc_mech_c") or 0.0, a_c), max(x2.get("Emc_mech_t") or 0.0, a_t), Qns, cap, frac_D, SMS,
                                        (snow_col or {}).get(c, 0.0), moments=None, stat=None, mode=screen_mode(mode))
                dc = min(dc, xr["DC"])
            if not _AR.dc_ok(dc):                                       # follow-up 2026-12-11: B29 basis (2 dp default)
                hits.append(dict(DC=float(dc), kind="column", section=f["section"], z_in=f["z_in"], ele=c, elements=[c], cls=f["cls"],
                                 text="force-controlled %s action exceeds capacity: column %s @ z %.0f in, D/C %s with this record's peak demand (16.4.1.1 item 3)"
                                      % (f["cls"], f["section"], f["z_in"], _AR.describe(dc))))
        if cls_ebf != "noncritical" and (r.get("ebf_brace_env") or {}):
            rows, _, every = ebf_brace_fc([r], results, frac_D, SMS, Ie, gamma, B_ebf, prm, lambda v: np.asarray(v, float).mean(axis=0),
                                          phi=fc_phi(ch16, cls_ebf), action_class=cls_ebf, with_all=True)
            for b in rows:                                              # one line per (section, level) group, as before
                if not _AR.dc_ok(b["DC"]):                              # follow-up 2026-12-11: B29 basis (2 dp default)
                    over = sorted(x["ele"] for x in every if x["section"] == b["section"] and round(x["z_in"]) == round(b["z_in"]) and not _AR.dc_ok(x["DC"]))
                    hits.append(dict(DC=float(b["DC"]), kind="EBF brace", section=b["section"], z_in=b["z_in"], ele=b["ele"], elements=over, cls=cls_ebf,
                                     Lc_in=b.get("Lc_in"), Lc_source=b.get("Lc_source"),
                                     text="force-controlled %s action exceeds capacity: EBF brace %s @ z %.0f in, D/C %s with this record's peak demand (16.4.1.1 item 3)"
                                          % (cls_ebf, b["section"], b["z_in"], _AR.describe(b["DC"]))))
        if hits:
            hits.sort(key=lambda h: -h["DC"])
            out[r["record"]] = hits
    return out


def ebf_brace_capacity(section, Lc_in, prm, phi=0.9, B=1.0):
    """NL-R2-22: phi B Rn of an EBF brace (critical force-controlled action, ASCE 7-22 16.4.2.1: phi of the material
    standard): compression phi_c Pn, AISC 360-22 E3 flexural buckling on the design buckling length Lc (brace_Lc: the
    HR design's brace length, else K_effective x work-point length); tension phi_t Fy Ag (AISC 360-22 D2(a)); phi = 0.90
    for both. Fy = brace_axial.Fy_ksi (nominal). Rectangular HSS walls are checked against the AISC 360-22 Table B4.1a
    case 6 limit 1.40 sqrt(E/Fy); a slender wall (E7 not applied) is flagged."""
    ba = (prm or {}).get("brace_axial") or {}
    Fy = float(ba.get("Fy_ksi", 50.0))
    hm = SDB.hss_material(section, prm=prm)              # B5: mapped grade first (by section label)
    if hm and (hm.get("mapped") or hm["kind"] != "rect"):   # review D3: round HSS 46 ksi / pipe 35 ksi
        Fy = hm["Fy"]
    elif not hm:
        from pushover import material_map as MM
        Fy = float(MM.resolve(prm, section, None, Fy, 1.0)[0])
    Pn, KLr = column_Pn(section, Lc_in, Fy=Fy)
    A = SDB.props(section)["A"]
    notes = []
    from pushover import hinge_models as HM
    Bo, tdes = HM._hss_outside_and_tdes(section) if str(section).upper().startswith("HSS") else (None, None)
    if Bo and tdes and (Bo - 3.0 * tdes) / tdes > 1.40 * math.sqrt(E_KSI / Fy):
        notes.append("%s: slender HSS wall (b/t > 1.40 sqrt(E/Fy)) -- AISC 360-22 E7 reduction NOT applied" % section)
    return dict(phiPn=phi * B * Pn, phiTn=phi * B * Fy * A, Pn=Pn, Tn=Fy * A, KLr=KLr, Lc_in=Lc_in, Fy=Fy, notes=notes)


def ebf_brace_fc(runs, all_results, frac_D, SMS, Ie, gamma, B, prm, suite_stat, phi=0.9, action_class="critical", with_all=False):
    """NL-R2-22: ASCE 7-22 16.4.2.1 for the axial force of the EBF braces (AISC 341-22 Table A-1.7.3: Brace / Axial =
    Force-controlled, Critical; AISC 342-22 E2.4a(b)), modelled elastic by nonlinear_model.ebf_brace_force_controlled.
    Qu = suite statistic (16.4: mean, or max(1.2 median, mean) with an unacceptable record) of the record peaks, per
    brace, compression and tension separately; Qns = the brace's axial force in the gravity state of the same model.
      (16.4-1) (1.2 + 0.12 SMS) D + 0.5 L + 1.3 Ie (Qu - Qns) <= phi B Pn   [compression +]
      (16.4-2) (0.9 - 0.12 SMS) D - 1.3 Ie (Qns - Qu,t) -> net tension <= phi B Fy Ag
    Returns (rows grouped worst per (section, level), notes). [] when the runs carry no EBF brace envelope."""
    meta = next(((r.get("stats") or {}).get("ebf_braces") for r in all_results if (r.get("stats") or {}).get("ebf_braces")), None)
    if not meta or not runs:
        return ([], [], []) if with_all else ([], [])
    k1 = 1.2 + 0.12 * SMS; k2 = 0.9 - 0.12 * SMS
    rows, notes, caps = [], set(), {}
    for b, m in meta.items():
        envs = [(r.get("ebf_brace_env") or {}).get(b) for r in runs]
        envs = [ev for ev in envs if ev]
        if not envs:
            continue
        key = (m["section"], round(m["Lc_in"], 1))
        if key not in caps:
            caps[key] = ebf_brace_capacity(m["section"], m["Lc_in"], prm, phi=phi, B=B)
        cap = caps[key]; notes.update(cap["notes"])
        Pns = -float(envs[0]["Pg"])                                   # compression + (gravity state of this model)
        D = Pns * frac_D; hL = Pns - D
        Qc = float(suite_stat(np.array([ev["Pc"] for ev in envs])))  # peak compression (+)
        Qt = -float(suite_stat(np.array([ev["Pt"] for ev in envs])))  # most tensile, compression + sign
        Pr1 = k1 * D + hL + gamma * Ie * max(Qc - Pns, 0.0)
        Pr2 = k2 * D - gamma * Ie * max(Pns - Qt, 0.0)
        dc_c = max(Pr1, 0.0) / cap["phiPn"]
        dc_t = (-Pr2 / cap["phiTn"]) if Pr2 < 0 else 0.0
        rows.append(dict(ele=b, section=m["section"], z_in=m["z"], Lc_in=m["Lc_in"], Lc_source=m.get("Lc_source"), KLr=cap["KLr"],
                         Qns=Pns, Qu_comp=Qc, Qu_tens=-Qt, demand_comp=Pr1, demand_tens=(-Pr2 if Pr2 < 0 else 0.0),
                         phiPn=cap["phiPn"], phiTn=cap["phiTn"], DC_comp=dc_c, DC_tens=dc_t, DC=max(dc_c, dc_t),
                         governing=("compression, Eq. (1.2+0.12SMS)D+0.5L+1.3Ie(Qu-Qns) <= phi Pn (AISC 360-22 E3)" if dc_c >= dc_t else
                                    "tension, Eq. (0.9-0.12SMS)D+1.3Ie(Qu-Qns) <= phi Fy Ag (AISC 360-22 D2)"),
                         criticality=("%s (AISC 341-22 Table A-1.7.3 gives critical)" % action_class), action_class=action_class, phi=phi))
    best = {}
    for r in rows:
        k = (r["section"], round(r["z_in"]))
        if k not in best or r["DC"] > best[k]["DC"]:
            best[k] = r
    grouped = sorted(best.values(), key=lambda r: (r["z_in"], r["section"]))
    if with_all:                                                   # RF-6: every brace row as well (redesign targets)
        return grouped, sorted(notes), rows
    return grouped, sorted(notes)


def _exc2_summary(col_table, on, note, snow_basis):
    """NL-R2-16: which columns were accepted under 16.4.2.1 Exception 2, for the verdict, the report and the 16.1.4 document."""
    used = [r for r in col_table if (r.get("exception_2") or {}).get("qualifies") and (r.get("exception_2") or {}).get("used", True)]
    return dict(clause="ASCE 7-22 16.4.2.1 Exception 2, Eqs. (16.4-3)/(16.4-4)", apply=bool(on), used=bool(used), n_columns=len(used),
                members=["%s @ z %.0f in" % (r["section"], r["z_in"]) for r in used],
                not_applied=["%s @ z %.0f in: %s" % (r["section"], r["z_in"], (r.get("exception_2") or {}).get("reason")) for r in col_table
                             if on and not (r.get("exception_2") or {}).get("qualifies")],
                note=note, snow_basis=snow_basis)


def combine_no_live(acc, acc_nl, required):
    """16.3.2: both gravity cases govern. `acc` is the 1.0D + 0.5L evaluation, `acc_nl` the 1.0D one (None if not
    run). Returns acc with acc["no_live_case"] and the verdict updated: NOT ACCEPTABLE if either case fails, INCOMPLETE
    if the no-live case is required but was not run (or is itself incomplete)."""
    v = acc["verdict"]
    info = dict(required=bool(required), run=acc_nl is not None)
    if acc_nl is not None:
        vn = acc_nl["verdict"]
        info.update(verdict=vn, story=acc_nl["story"], per_record=acc_nl["per_record"], force_controlled_columns=acc_nl["force_controlled_columns"],
                    deformation_groups=acc_nl["deformation_groups"], records_not_run=acc_nl.get("records_not_run"))
        for k in ("mean_drift_max", "worst_FC_DC", "worst_FC_DC_default", "worst_DC_CP", "worst_DC_valid"):
            a, b = v.get(k), vn.get(k)
            v[k + "_with_live"] = a
            v[k] = max([x for x in (a, b) if x is not None], default=None)
        for k in ("unacceptable_ok", "mean_drift_ok", "deformation_ok", "valid_range_ok", "force_controlled_ok"):
            a, b = v.get(k), vn.get(k)
            v[k] = (None if (a is None or b is None) else (a and b)) if not (a is False or b is False) else False
        v["n_unacceptable_no_live"] = vn["n_unacceptable"]
        if vn["status"] == "NOT ACCEPTABLE" or v["status"] == "NOT ACCEPTABLE":
            v["status"] = "NOT ACCEPTABLE"
        elif vn["status"] == "INCOMPLETE" or v["status"] == "INCOMPLETE":
            v["status"] = "INCOMPLETE"
            v["not_evaluated"] = list(v.get("not_evaluated") or []) + ["no-live case: " + "; ".join(vn.get("not_evaluated") or [])]
    elif required:
        v["not_evaluated"] = list(v.get("not_evaluated") or []) + ["16.3.2 analysis without live load (1.0 D) is required (the exception does not apply) but was not run"]
        if v["status"] == "ACCEPTABLE":
            v["status"] = "INCOMPLETE"
    v["decided"] = v["status"] != "INCOMPLETE"
    v["overall"] = v["status"] == "ACCEPTABLE"
    v["no_live_case"] = dict(required=info["required"], run=info["run"], status=(info.get("verdict") or {}).get("status"))
    acc["no_live_case"] = info
    return acc


# --------------------------------------------------------------------------- B8: accidental torsion (16.3.4)
_STATUS_RANK = {"NOT ACCEPTABLE": 2, "INCOMPLETE": 1, "ACCEPTABLE": 0}


def placement_summary(placement, acc):
    """B8: the suite statistics of one mass placement (for the per-placement table)."""
    v = acc["verdict"]
    return dict(placement=placement, status=v.get("status"), n_unacceptable=v.get("n_unacceptable"), n_records=v.get("n_records"),
                mean_drift_max=v.get("mean_drift_max"), worst_FC_DC=v.get("worst_FC_DC"), deformation_ok=v.get("deformation_ok"),
                force_controlled_ok=v.get("force_controlled_ok"), suite_stat=v.get("suite_stat"))


def governing_placement(per):
    """B8: the governing placement -- the worst verdict (NOT ACCEPTABLE > INCOMPLETE > ACCEPTABLE), then the most
    unacceptable responses, then the largest mean drift, then the largest force-controlled D/C. `per` = [(placement, acc)]."""
    def key(pa):
        v = pa[1]["verdict"]
        return (_STATUS_RANK.get(v.get("status"), 1), v.get("n_unacceptable") or 0, v.get("mean_drift_max") or 0.0, v.get("worst_FC_DC") or 0.0)
    return max(per, key=key)


def apply_torsion(acc, plan, per=None):
    """B8 (16.3.4; grounded: plan nlfix-nlrha-001 q10): attach the accidental-torsion record to the governing evaluation
    `acc` and withhold ACCEPTABLE (INCOMPLETE) where 16.3.4 requires the eccentricity but only the centre placement was
    run (mode off), or where the package does not establish whether a Type 1 irregularity exists and only the centre was
    run in mode auto -- that last case is disclosed but does not change the verdict (the HR package normally carries the
    screen). `per` = [(placement, acc)] of every placement run."""
    v = acc["verdict"]
    ran = [p for p, _ in (per or [])] or ["centre"]
    info = dict(mode=plan.get("mode"), required=bool(plan.get("required")), screen=plan.get("screen"), note=plan.get("note"),
                eccentricity_ratio=plan.get("ratio"), placements_run=ran,
                per_placement=[placement_summary(p, a) for p, a in (per or [])], governing=(ran[0] if len(ran) == 1 else None))
    if per and len(per) > 1:
        info["governing"] = governing_placement(per)[0]
    if info["required"] and len(ran) == 1:
        v["not_evaluated"] = list(v.get("not_evaluated") or []) + [
            "16.3.4 accidental torsion is required (Type 1 torsional irregularity declared) but only the centre-of-mass placement was run (accidental torsion mode %s)" % plan.get("mode")]
        if v.get("status") == "ACCEPTABLE":
            v["status"] = "INCOMPLETE"
    v["decided"] = v.get("status") != "INCOMPLETE"
    v["overall"] = v.get("status") == "ACCEPTABLE"
    v["accidental_torsion"] = dict(required=info["required"], placements=ran, governing=info["governing"])
    acc["accidental_torsion"] = info
    return acc
