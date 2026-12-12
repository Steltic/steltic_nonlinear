"""column_fc.py -- NSP check of columns in compression with concurrent flexure (scope item B7).

At the first recorded step whose roof displacement reaches the target displacement delta_t, every column end is checked
with the concurrent axial force and end moments recorded during the push (nonlinear_model.pushover, rec["col_PM"]):

  * AISC 342-22 C3.4a.2.b (nonlinear procedures; grounded: plan nlfix-nsp-001 q01, PDF reading q1b, pdf 77): a column
    in compression whose flexure is deformation-controlled must also meet Eqs. C3-9, C3-10 and C3-11 (paraphrase),
    with mx = my = 1. Columns with P_G/P_ye > 0.6 remain elastic for flexure (force-controlled flexure): the same
    three equations are evaluated with the lower-bound flexural strengths (MCx = MCLx, MCy = MCLy).
  * Eq. C3-9: MUx/MCx + MUy/MCy <= kappa; Eq. C3-10: |PUF|/Pye <= 0.75 kappa; Eq. C3-11: |PUF|/PCL <= kappa
    (grounded: nlfix-nsp-001 q02-q04, PDF reading q1, pdf 74-75).
  * MCx: C3-12 / C3-13 on the lateral-torsional buckling strength MCxLTB (Chapter F of AISC 360 with Fye, Mp cap
    removed) where Lb > Lp, and on the local-buckling strength MCxLB where the flange is noncompact; otherwise the
    section strength at PUF by C3-5 / C3-6. Ruling 7 (user decision; kept 2026-12-11, ruling B removed): MCx = the
    smaller of Mpcex at PUF and the LTB / FLB strengths where those limit states apply. ONE INTERPRETIVE STEP, disclosed:
    the where-list's "flexural strength about the major axis at PUF ... MCx = MCEx" (grounded hr20-r12-HR-C39-w1 q2,
    pdf 74, printed 42) is read as the axial-reduced expected plastic moment Mpcex of C3-5 / C3-6 (grounded
    hr20-r12-HR-C39-w2 q3, SNL-hr20-D-002 q2/q3), not as the unreduced MCEx of an H1-1-type equation. MCy: Mpcey by
    C3-7 / C3-8 for wide-flange shapes (C3-5 / C3-6 with Mpey otherwise), C3-12 / C3-13 with MCyLB where the flange is
    noncompact (grounded: nlfix-nsp-001 q05-q09).
  * PCL: AISC 360 Chapter E nominal strength with FyL in place of Fy (AISC 342-22 C3.3b.1, grounded nlfix-nsp-001
    q12r1); FyL = Fy for a specification listed in AISC 342-22 Table A5.2 (A5.2 Exception, grounded nlfix-nsp-002 q02)
    -> material.FyL_ksi, else material.Fy_ksi. Per-axis lengths from the HR design (nlrha.acceptance.design_column_lengths).
  * PUF: the axial force is force-controlled -- ASCE 41-23 7.5.3.2.3 Eq. 7-41 (grounded: nlfix-nsp-001 q13/q14):
    PUF = gamma chi (QUF - QG) + QG, gamma from Table 7-8 (critical 1.3 / noncritical 1.0, q16), chi = 1.0 for CP and
    1.3 for LS / IO, gamma chi capped at 1.5 (Exception 2), and the check repeated with gamma chi = 1.0 where that is
    more severe (the paragraph after the Exceptions). QG = the recorded gravity state (first snapshot).
  * Out-of-plane permission (AISC 342-22 C3.4a.2.a.2, grounded nlfix-nsp-001 q11 / PDF reading q1): when the
    out-of-plane term MU/MC is below 0.15 it is permitted to neglect it in C3-9. Option nsp.column_oop_015_permission
    (default false); BOTH values are always reported. "Out-of-plane" = the column axis that does not bend in the
    plane of the push (from the element's local axes), as recorded in the Ex20 job.
  * Multidirectional (ASCE 41-23 7.2.6.1, grounded nlfix-nsp-001 q19r1): where concurrent effects are required, the
    forces (not the deformations) at 30 % of the orthogonal push's target are added to the primary forces.

Not evaluated (disclosed): columns in net tension (C3.4a.2.b checks columns in compression), Exception 1 of 7.5.3.2.3
(mechanism-limited demand), slender-element sections (AISC 360 E7), non-W/HSS shapes beyond the plastic-moment
fallback of nlrha.acceptance.column_Mn.
"""
from __future__ import annotations

import math

import numpy as np

E_KSI = 29000.0
GAMMA = {"critical": 1.3, "noncritical": 1.0}          # ASCE 41-23 Table 7-8 (grounded nlfix-nsp-001 q16)
CHI = {"CP": 1.0, "LS": 1.3, "IO": 1.3}                # ASCE 41-23 7.5.3.2.3 (grounded nlfix-nsp-001 q13)
# Damage Control / Limited Safety (RC III) are not listed with chi: 1.3 is taken (the larger listed value; the check is also
# run with gamma chi = 1.0 and the larger D/C kept) and disclosed as a USER DECISION in the basis text.
GAMMA_CHI_CAP = 1.5                                    # 7.5.3.2.3 Exception 2 (permitted cap)
OOP_LIMIT = 0.15                                       # AISC 342-22 C3.4a.2.a.2 permission
MODES = ("verdict", "informative")


# --------------------------------------------------------------------------- recording (OpenSees, during the push)
def _unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n > 0 else [0.0, 0.0, 0.0]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def column_meta(pkg, axis):
    """Per column element of the package (order = record order): the element tags carrying its i and j ends (the first
    and last sub-segment of a meshed member), the localForce indices of the major / minor moments, and which axis
    bends IN the plane of a push along `axis` ('X' | 'Y'). Needs the built OpenSees model (element tags)."""
    import openseespy.opensees as ops
    from . import nonlinear_model as NM
    try:
        tags = set(ops.getEleTags())
    except Exception:                                                # noqa: BLE001
        tags = set()
    d = [1.0, 0.0, 0.0] if axis == "X" else [0.0, 1.0, 0.0]
    out = []
    for e in pkg.model.elements:
        if "etype" in e or NM.member_kind(pkg, e) != "col":
            continue
        c = e["tag"]
        tj = c
        for i in range(99, 0, -1):
            t = NM.SEG_ELE_BASE + c * 100 + i
            if t in tags:
                tj = t
                break
        slot = NM.strong_I_slot(pkg, e, "col")
        maj = (5, 11) if slot == "Iz" else (4, 10)
        mnr = (4, 10) if slot == "Iz" else (5, 11)
        p1, p2 = pkg.model.nodes[e["n1"]], pkg.model.nodes[e["n2"]]
        x = _unit([p2[k] - p1[k] for k in range(3)])
        tr = pkg.model.transfs.get(e["transf"])
        vxz = list(tr[1:4]) if tr else [1.0, 0.0, 0.0]
        y = _unit(_cross(vxz, x)); z = _cross(x, y)               # OpenSees CrdTransf: y = vecxz x x, z = x x y
        # moment about local z (index 5) comes from bending with deflection along local y
        inplane_idx = 5 if abs(sum(y[k] * d[k] for k in range(3))) >= abs(sum(z[k] * d[k] for k in range(3))) else 4
        out.append(dict(tag=c, ti=c, tj=tj, maj=maj, mnr=mnr, n1=e["n1"], n2=e["n2"], z1=p1[2], z2=p2[2],
                        L=math.dist(p1, p2), section=pkg.schedule.get(c, {}).get("section"),
                        inplane="major" if inplane_idx == maj[0] else "minor"))
    return out


def record(meta):
    """float32 array (n_columns, 2 ends, 3) of (P compression +, |M major|, |M minor|) -- NaN where unavailable.
    Sign convention as nlrha.run._column_forces: end-i local N +ve = compression, end j -N."""
    import openseespy.opensees as ops
    a = np.full((len(meta), 2, 3), np.nan, dtype=np.float32)
    for k, m in enumerate(meta):
        try:
            fi = ops.eleResponse(m["ti"], "localForce") or []
            fj = fi if m["tj"] == m["ti"] else (ops.eleResponse(m["tj"], "localForce") or [])
        except Exception:                                            # noqa: BLE001
            continue
        if len(fi) >= 12:
            a[k, 0] = (fi[0], abs(fi[m["maj"][0]]), abs(fi[m["mnr"][0]]))
        if len(fj) >= 12:
            a[k, 1] = (-fj[6], abs(fj[m["maj"][1]]), abs(fj[m["mnr"][1]]))
    return a


# --------------------------------------------------------------------------- settings
def settings(prm):
    """The nsp.* switches of this check, validated. USER DECISION items carry conservative defaults."""
    n = (prm or {}).get("nsp") or {}
    mode = str(n.get("column_fc_check", "verdict")).strip().lower()
    if mode not in MODES:
        raise ValueError("nsp.column_fc_check must be one of %s, not %r" % (MODES, mode))
    crit = str(n.get("column_axial_criticality", "critical")).strip().lower()
    if crit not in GAMMA:
        raise ValueError("nsp.column_axial_criticality must be 'critical' or 'noncritical', not %r" % crit)
    kappa = float(n.get("knowledge_factor", 1.0))
    if not 0.0 < kappa <= 1.0:
        raise ValueError("nsp.knowledge_factor must be in (0, 1], not %r" % kappa)
    return dict(mode=mode, criticality=crit, gamma=GAMMA[crit], kappa=kappa,
                oop_permission=bool(n.get("column_oop_015_permission", False)),
                cap_gamma_chi=bool(n.get("gamma_chi_cap_1_5", True)))


# --------------------------------------------------------------------------- capacities
def _ltb_uncapped(p, Lb, Fy, Cb=1.0):
    """AISC 360-22 F2 lateral-torsional buckling Mn WITHOUT the Mp upper bound (AISC 342-22 C3-9 where-list: MCxLTB
    is taken with no Mp cap, paraphrased), Cb = 1 (conservative). None when Lb <= Lp (the
    limit state does not apply)."""
    if not p.get("rts") or not p.get("ho"):
        return None
    E = E_KSI
    Lp = 1.76 * p["ry"] * math.sqrt(E / Fy)
    if Lb <= Lp:
        return None
    Mp, Sx = Fy * p["Zx"], p["Sx"]
    jc = p["J"] / (Sx * p["ho"])
    Lr = 1.95 * p["rts"] * E / (0.7 * Fy) * math.sqrt(jc + math.sqrt(jc ** 2 + 6.76 * (0.7 * Fy / E) ** 2))
    if Lb <= Lr:
        return Cb * (Mp - (Mp - 0.7 * Fy * Sx) * (Lb - Lp) / (Lr - Lp))
    return Cb * math.pi ** 2 * E / (Lb / p["rts"]) ** 2 * math.sqrt(1 + 0.078 * jc * (Lb / p["rts"]) ** 2) * Sx


def _flb(p, Fy, M_p, S):
    """AISC 360-22 F3-1 / F6-2 noncompact-flange local buckling strength with Fy, or None for a compact flange."""
    lam = p.get("bf_2tf") or (p["bf"] / (2 * p["tf"]) if p.get("bf") and p.get("tf") else None)
    if lam is None:
        return None
    lpf, lrf = 0.38 * math.sqrt(E_KSI / Fy), 1.0 * math.sqrt(E_KSI / Fy)
    if lam <= lpf:
        return None
    f = min(1.0, (lam - lpf) / (lrf - lpf))
    return M_p - (M_p - 0.7 * Fy * S) * f


def strength_table(sec, Fy, FyL, Fye, Lb, PCL, KLr=None, length_source=""):
    """The AISC 342-22 C3.4a.2.b strengths of one column section (shared by the NSP check here and the NLRHA ruling-7
    check, nlrha.acceptance, scope item A of the final 2026-12-11 brief): Pye; PCL (Chapter E with FyL, C3.3b.1);
    expected (E, Fye) and lower-bound (L, FyL) plastic moments Mpx, Mpy (minor axis min(Zy, 1.6 Sy) for wide-flange
    shapes); MCxLTB (F2 without the Mp cap, Cb = 1) and the noncompact-flange strengths MCxLB / MCyLB where those limit
    states apply (None otherwise). member_strengths() turns these into MCx / MCy at PUF."""
    from . import sections_db as SDB
    p = SDB.props(sec)
    W = str(p.get("Type", "W")).upper() in ("W", "M", "HP", "S")
    out = dict(section=sec, Fy=Fy, FyL=FyL, Fye=Fye, Pye=Fye * p["A"], PCL=PCL, KLr=KLr, Lb=Lb, wide_flange=W,
               length_source=length_source, force_controlled_flexure=False)
    for tag, F in (("E", Fye), ("L", FyL)):                         # expected (deformation-controlled) / lower bound
        Mpx = F * p["Zx"]
        Mpy = F * min(p["Zy"], 1.6 * p["Sy"]) if W else F * p["Zy"]
        out["Mp%sx" % tag] = Mpx; out["Mp%sy" % tag] = Mpy
        out["MC%sxLTB" % tag] = _ltb_uncapped(p, Lb, F) if W else None
        out["MC%sxLB" % tag] = _flb(p, F, Mpx, p["Sx"]) if W else None
        out["MC%syLB" % tag] = _flb(p, F, Mpy, p["Sy"]) if W else None
    return out


def capacities(pkg, m, prm, PG):
    """Expected and lower-bound strengths of one column (dict). PG = gravity axial (compression +)."""
    from . import sections_db as SDB
    from nlrha import acceptance as AC
    from . import hinge_models as HM
    sec = m["section"]
    p = SDB.props(sec)
    mt = (prm or {}).get("material") or {}
    Fy = float(mt.get("Fy_ksi", 50.0)); Ry = float(mt.get("Ry_expected", 1.1))
    FyL = float(mt.get("FyL_ksi", Fy)); Fye = Ry * Fy
    L = m["L"]
    dl = AC.design_column_lengths(pkg, sec, m["z1"], m["z2"], L)
    if dl:
        PCL, KLr = AC.column_Pn(sec, L, Fy=FyL, Lcx=dl["Lcx"], Lcy=dl["Lcy"]); Lb = dl["Lb"]
    else:
        PCL, KLr = AC.column_Pn(sec, L, Fy=FyL); Lb = L
    out = strength_table(sec, Fy=Fy, FyL=FyL, Fye=Fye, Lb=Lb, PCL=PCL, KLr=KLr,
                         length_source=(dl or {}).get("source", "member length, K = 1 (no per-axis bracing in the package)"))
    try:
        out["force_controlled_flexure"] = bool(HM.column_hinge(sec, L, PG, prm).force_controlled)
    except Exception:                                                # noqa: BLE001
        out["force_controlled_flexure"] = (PG / out["Pye"]) > 0.6 if out["Pye"] else False
    return out


def _c312(P, PCL, M0, kappa):
    """C3-12 / C3-13 applied to strength M0 at axial P."""
    r = abs(P) / PCL if PCL else float("inf")
    return (1.0 - r / 2.0) * M0 if r < 0.2 * kappa else 9.0 / 8.0 * (1.0 - r) * M0


AXIAL_FAILURE_TEXT = ("axial failure (RF-18): PUF reaches the axial strength (PUF >= PCL or PUF >= Pye), so no flexural "
                      "strength is left (MCx or MCy <= 0 by C3-5..C3-8 / C3-12, C3-13); C3-9 is not evaluable and the D/C is "
                      "the axial term")


def axial_failure(MCx, MCy):
    """RF-18: True where the strengths of member_strengths_raw leave no flexural strength at this PUF."""
    return not (MCx > 0.0 and MCy > 0.0)


def axial_failure_ratio(cap, P, kappa=1.0):
    """RF-18: the axial term that exhausts the flexural strength, max(PUF / PCL, PUF / Pye of the basis) / kappa
    (>= 1 wherever axial_failure is True)."""
    t = "L" if cap.get("force_controlled_flexure") else "E"
    Pye_t = (cap["FyL"] if t == "L" else cap["Fye"]) / cap["Fye"] * cap["Pye"] if cap.get("Pye") else None
    r = [abs(P) / v for v in (cap.get("PCL"), Pye_t) if v]
    return (max(r) / kappa) if r else float("inf")


def member_strengths(cap, P, kappa):
    """(MCx, MCy, basis) at PUF = P, floored at 1e-9 (kept for callers that only read strengths). A C3-9 check uses
    member_strengths_raw and axial_failure instead (RF-18: the floor turned an axial failure into C3-9 ~ 1e12)."""
    MCx, MCy, basis = member_strengths_raw(cap, P, kappa)
    return max(MCx, 1e-9), max(MCy, 1e-9), basis


def member_strengths_raw(cap, P, kappa):
    """(MCx, MCy, basis) at PUF = P for this column (expected strengths for deformation-controlled flexure, lower bound
    for force-controlled flexure); <= 0 where the axial load leaves no flexural strength (RF-18)."""
    t = "L" if cap["force_controlled_flexure"] else "E"
    Pye_t = (cap["FyL"] if t == "L" else cap["Fye"]) / cap["Fye"] * cap["Pye"]
    b = abs(P) / Pye_t if Pye_t else float("inf")
    Mpcx = (1.0 - b / 2.0) * cap["Mp%sx" % t] if b < 0.2 * kappa else 9.0 / 8.0 * (1.0 - b) * cap["Mp%sx" % t]   # C3-5/C3-6
    if cap["wide_flange"]:
        Mpcy = (1.0 - b / 4.0) * cap["Mp%sy" % t] if b < 0.4 * kappa else 1.5 * (1.0 - b) * cap["Mp%sy" % t]     # C3-7/C3-8
    else:
        Mpcy = (1.0 - b / 2.0) * cap["Mp%sy" % t] if b < 0.2 * kappa else 9.0 / 8.0 * (1.0 - b) * cap["Mp%sy" % t]
    MCx, basis = Mpcx, ["MCx = Mpcex(PUF) C3-5/C3-6"]
    if cap.get("MC%sxLTB" % t) is not None:
        v = _c312(P, cap["PCL"], cap["MC%sxLTB" % t], kappa)
        if v < MCx:
            MCx, basis[0] = v, "MCx = C3-12/C3-13 on MCxLTB"
    if cap.get("MC%sxLB" % t) is not None:
        v = _c312(P, cap["PCL"], cap["MC%sxLB" % t], kappa)
        if v < MCx:
            MCx, basis[0] = v, "MCx = C3-12/C3-13 on MCxLB"
    MCy = Mpcy; basis.append("MCy = Mpcey(PUF) " + ("C3-7/C3-8" if cap["wide_flange"] else "C3-5/C3-6 with Mpey"))
    if cap.get("MC%syLB" % t) is not None:
        v = _c312(P, cap["PCL"], cap["MC%syLB" % t], kappa)
        if v < MCy:
            MCy, basis[1] = v, "MCy = C3-12/C3-13 on MCyLB"
    return MCx, MCy, basis


def _end_check(Puf, Mmaj, Mmin, cap, kappa, inplane, oop_permission):
    """C3-9 (with and without the 0.15 permission), C3-10, C3-11 for one end at one instant. None in tension."""
    if not (Puf > 0.0):
        return None
    MCx, MCy, basis = member_strengths_raw(cap, Puf, kappa)
    c310 = Puf / (0.75 * kappa * cap["Pye"])
    c311 = Puf / (kappa * cap["PCL"])
    if axial_failure(MCx, MCy):                                      # RF-18: report the axial failure, not C3-9 ~ 1e12
        ax = axial_failure_ratio(cap, Puf, kappa)
        return dict(PUF=Puf, Mmaj=Mmaj, Mmin=Mmin, MCx=max(MCx, 0.0), MCy=max(MCy, 0.0), basis=basis, term_major=None,
                    term_minor=None, oop_term=None, C3_9=None, C3_9_without_permission=None, C3_9_with_permission=None,
                    permission_applies=False, C3_10=c310, C3_11=c311, axial_failure=True, DC_axial_failure=ax,
                    axial_failure_text=AXIAL_FAILURE_TEXT, DC=max(c310, c311, ax))
    tx, ty = Mmaj / MCx, Mmin / MCy
    oop = ty if inplane == "major" else tx
    c39_full = (tx + ty) / kappa
    c39_perm = ((tx if inplane == "major" else ty) / kappa) if oop < OOP_LIMIT else c39_full
    c39 = c39_perm if oop_permission else c39_full
    return dict(PUF=Puf, Mmaj=Mmaj, Mmin=Mmin, MCx=MCx, MCy=MCy, basis=basis, term_major=tx, term_minor=ty,
                oop_term=oop, C3_9=c39, C3_9_without_permission=c39_full, C3_9_with_permission=c39_perm,
                permission_applies=bool(oop < OOP_LIMIT), C3_10=c310, C3_11=c311, axial_failure=False, DC=max(c39, c310, c311))


def _step_forces(run, i):
    pm = (run.get("rec") or {}).get("col_PM") or []
    if i is None or i >= len(pm):
        return None
    return np.asarray(pm[i], dtype=float)


def evaluate(pkg, run, i, prm, perf, companions=None):
    """Check every recorded column at step i (delta_t) of `run` for performance level `perf` ('IO'|'LS'|'CP').
    companions: list of (label, forces array (n,2,3)) of the orthogonal push at 30 % of its target (7.2.6.1) whose
    FORCES are added (P - P_G added to the primary P, |M| added). Returns a dict or None (no recorded forces)."""
    meta = run.get("col_fc_meta") or []
    F = _step_forces(run, i)
    G = _step_forces(run, 0)
    if not meta or F is None or G is None or len(F) != len(meta):
        return None
    s = settings(prm)
    chi = CHI.get(perf, 1.3)
    gchi = s["gamma"] * chi
    gchi_used = min(gchi, GAMMA_CHI_CAP) if s["cap_gamma_chi"] else gchi
    factors = sorted({gchi_used, 1.0})                               # + gamma chi = 1.0 where more severe (7.5.3.2.3)
    rows = []
    cap_cache = {}
    for k, m in enumerate(meta):
        if not m.get("section"):
            continue
        PG = float(np.nanmax(G[k, :, 0])) if np.isfinite(G[k, :, 0]).any() else 0.0
        key = (m["section"], round(m["L"], 1), round(PG, 0), round(m["z1"]), round(m["z2"]))
        try:
            cap = cap_cache.get(key) or capacities(pkg, m, prm, max(PG, 0.0))
        except Exception as ex:                                      # noqa: BLE001
            rows.append(dict(tag=m["tag"], section=m["section"], z_in=min(m["z1"], m["z2"]), error=str(ex)[:160]))
            continue
        cap_cache[key] = cap
        best = None
        for end in (0, 1):
            P, Mx, My = (float(v) for v in F[k, end])
            Pg = float(G[k, end, 0]); Mxg = float(G[k, end, 1]); Myg = float(G[k, end, 2])
            if not all(map(math.isfinite, (P, Mx, My, Pg))):
                continue
            combos = [("primary", P, Mx, My)]
            for lab, C in (companions or []):
                if C is None or k >= len(C):
                    continue
                Pc, Mxc, Myc = (float(v) for v in C[k, end])
                if all(map(math.isfinite, (Pc, Mxc, Myc))):
                    combos.append(("primary + 30%% %s (forces)" % lab, P + (Pc - Pg), Mx + Mxc, My + Myc))
            for lab, Pu, Mxu, Myu in combos:
                for f in factors:
                    Puf = f * (Pu - Pg) + Pg                         # Eq. 7-41 left-hand side
                    if cap["force_controlled_flexure"]:              # MUF: same transformation on the moments
                        Mxu_ = f * (Mxu - Mxg) + Mxg; Myu_ = f * (Myu - Myg) + Myg
                    else:                                            # MUD: the analysed moments, mx = my = 1
                        Mxu_, Myu_ = Mxu, Myu
                    r = _end_check(Puf, max(Mxu_, 0.0), max(Myu_, 0.0), cap, s["kappa"], m["inplane"], s["oop_permission"])
                    if r and (best is None or r["DC"] > best["DC"]):
                        best = dict(r, end="ij"[end], combo=lab, gamma_chi=f, P_analysis=Pu, P_gravity=Pg)
        if best is None:
            rows.append(dict(tag=m["tag"], section=m["section"], z_in=min(m["z1"], m["z2"]), in_compression=False,
                             force_controlled_flexure=cap["force_controlled_flexure"]))
            continue
        rows.append(dict(best, tag=m["tag"], section=m["section"], z_in=min(m["z1"], m["z2"]), inplane_axis=m["inplane"],
                         in_compression=True, force_controlled_flexure=cap["force_controlled_flexure"],
                         Pye=cap["Pye"], PCL=cap["PCL"], KLr=cap["KLr"], Lb=cap["Lb"], length_source=cap["length_source"]))
    chk = [r for r in rows if r.get("in_compression")]
    if not chk:
        return dict(n=0, rows=[], worst=None, mode=s["mode"], settings=s, perf=perf, note="no column in compression")

    def wmax(key):
        v = [r[key] for r in chk if r.get(key) is not None]
        return max(v) if v else None
    worst = dict(DC=wmax("DC"), C3_9=wmax("C3_9"), C3_9_without_permission=wmax("C3_9_without_permission"),
                 C3_9_with_permission=wmax("C3_9_with_permission"), C3_10=wmax("C3_10"), C3_11=wmax("C3_11"),
                 n_axial_failure=sum(1 for r in chk if r.get("axial_failure")),
                 axial_failure_columns=sorted({"%s %s" % (r["section"], r["tag"]) for r in chk if r.get("axial_failure")})[:12])
    gov = max(chk, key=lambda r: r["DC"])
    return dict(n=len(chk), n_tension=sum(1 for r in rows if r.get("in_compression") is False),
                n_errors=sum(1 for r in rows if r.get("error")), rows=sorted(chk, key=lambda r: -r["DC"])[:25],
                errors=[r for r in rows if r.get("error")][:10], worst=worst, governing=gov, mode=s["mode"], settings=s,
                perf=perf, chi=chi, gamma=s["gamma"], gamma_chi=gchi, gamma_chi_used=gchi_used,
                companions=[lab for lab, _ in (companions or [])],
                basis=("AISC 342-22 C3.4a.2.b: Eqs. C3-9 (mx = my = 1), C3-10, C3-11 in compression; PUF by ASCE 41-23 "
                       "Eq. 7-41 (gamma %.1f %s, chi %.1f %s, gamma chi %s%s); kappa %.2f; PCL with FyL (C3.3b.1)"
                       % (s["gamma"], s["criticality"], chi, perf, ("%.2f" % gchi_used),
                          (" capped at 1.5" if gchi_used < gchi else ""), s["kappa"])
                       + ("" if perf in CHI else "; USER DECISION: chi for %s is not listed in 7.5.3.2.3, 1.3 taken" % perf)
                       + "; ruling 7: MCx = min(Mpcex at PUF by C3-5/C3-6, C3-12/C3-13 on MCxLTB / MCxLB where those apply), MCy = Mpcey at "
                         "PUF (interpretive step: 'MCx at PUF' read as Mpcex); %s at the acceptance precision (B29)"
                       % ("counted in the BPON verdict" if s["mode"] == "verdict" else "INFORMATIVE (nsp.column_fc_check = informative)")),
                permission=("0.15 out-of-plane permission (AISC 342-22 C3.4a.2.a.2) %s; C3-9 without it %.2f, with it %.2f"
                            % ("APPLIED" if s["oop_permission"] else "not applied (option nsp.column_oop_015_permission)",
                               worst["C3_9_without_permission"], worst["C3_9_with_permission"])))


def fails(block):
    """True when the check is in the verdict and a column exceeds 1.0, else False / None. Judged at 2 decimals by
    default, unrounded with --acceptance-decimals none (B29, pushover.acceptance_rounding; user default 2026-12-11)."""
    if not block or block.get("worst") is None:
        return None
    if block.get("mode") != "verdict":
        return None
    from . import acceptance_rounding as AR
    return not AR.dc_ok(block["worst"]["DC"])
