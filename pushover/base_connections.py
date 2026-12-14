"""RF-32: column-base connections of the HR package (calc_package 'base_connections', schema steltic.base_conn/1, RF-31)
in the nonlinear model and in the force-controlled acceptance of the NSP and the NLRHA.

Classification (grounded: QFM plans rf-c3-SNL-003, -004, -005 with their PDF readings; reader contract
RF31_base_conn_contract.json r2d, agreed with HR Steel 2026-12-14):
  * AISC 342-22 gives NO nonlinear modelling parameters or acceptance criteria for column-to-base connections: Section
    C5.4a has nonlinear tables for FR (Table C5.5) and PR (Table C5.7) beam-to-column connections only, and C5.5 sends
    base-plate yielding, bolt yielding and weld failure to the PR end-plate m of the LINEAR procedures only.
  * ASCE 41-23 7.5.1.1: actions without specified acceptance criteria are force-controlled; ASCE 7-22 16.4.2 takes the
    classification from ASCE 41. Every base-connection action is therefore FORCE-controlled, checked against the
    lower-bound strength QCL (AISC 342-22 C5.4b.1, C5.3b.2; C5.5: anchor-rod limit states governed by the concrete are
    force-controlled). The base is NOT a fuse: the column keeps its own hinge and AISC 342-22 C3-9 to C3-11 count at the
    column base exactly as printed (nlrha.acceptance, pushover.column_fc -- unchanged by this module).
Model: each fixed column axis becomes a LINEAR ELASTIC rotational spring (no strength cap) between the base node and a
fixed ground node, stiffness K_rot_kipin_per_rad of the block. AISC 342-22 C5.2b (standard): K_theta by testing or
analysis, base deformation included in the frame displacements. The block's value is a tested / user-supplied value
with its source, else AISC 342-22 commentary Eq. C-C5-1 (K_theta = MCE / 0.005), labelled "commentary, no design
authority" in every output. No block (or a base the block does not cover) -> the package's rigid restraint, disclosed.

Checks (force-controlled, the demand quantities read at the base node: P = vertical reaction (compression +), the global
shears and the spring moments):
  * flexure, per fixed axis: M demand vs the connection's lower-bound moment at the concurrent axial force, M_lower(P)
    interpolated in the block's M_P grid (the minimum over all flexural limit states of the HR stress block);
  * anchor-rod shear: resultant base shear vs the anchor_rod_shear component (J3.7 / Table J3.2);
  * combined tension and shear per rod, AISC 360-22 J3.8 (Eq. J3-2, J3-3a as printed): rod tension from the
    contract's stress block (bearing stress at the strength level of the check), summed over the two axes
    (conservative: biaxial bending puts the corner rods in both groups), shear shared equally by all rods;
  * components the block marks not_evaluated (concrete-governed anchorage, ACI 318 not in the local corpus) are OPEN
    force-controlled items: never a pass (the NLRHA verdict cannot be ACCEPTABLE while one is open).
NLRHA (ASCE 7-22 16.4.2.1, as printed): Eqs. (16.4-1) / (16.4-2) on the suite mean of the record instants against
phi B R_n, R_n = the NOMINAL strength of the material standard (AISC 360-22 equations with the specified material
properties -- the block's lower level, AISC 342-22 A5.2a), B = 1.0 (the permitted value). phi by action class:
Critical = the material standard's phi of each limit state (AISC 360-22 J8 bearing 0.65, F1/F11 plate flexure 0.90,
J3.7 rods 0.75, J2 weld 0.75; the HR export's components[].Q_design.phi), applied component by component inside the
stress block (`conn_moment`, the same printed equations as the HR design, re-evaluated at the concurrent axial force);
Ordinary 0.9 and Noncritical 1.0 times R_n = M_nominal(P) (the block's M_P lower column). Exception 2 (Eqs. 16.4-3 /
16.4-4) for the flexure of an axis whose column end above has a flexural hinge (the base moment is limited by that
yield mechanism): E_mc = 1.1 Ry Fy Z of the column (AISC 341-22 D2.6c(b)(1), alpha_s = 1.0), and the check takes the
lower of the two.
NSP (ASCE 41-23 7.5.3.2.3 Eq. 7-41): Q_UF = gamma chi (Q_E - Q_G) + Q_G <= Q_CL (no phi), gamma chi as in
pushover.column_fc (Table 7-8, chi, cap 1.5, repeated with 1.0).
"""
from __future__ import annotations

import math

SCHEMA = "steltic.base_conn/1"
GND_NODE_BASE = 99_000_000       # ground node of a base spring: GND_NODE_BASE + base node * 10
ZL_BASE = 99_000_000             # base spring zeroLength: ZL_BASE + base node * 10 + DOF (4 | 5)
MAT_BASE = 38_000_000            # spring material: MAT_BASE + base node * 10 + DOF
AXES = ("strong", "weak")
XYZ_TOL_IN = 1.0
K_COMMENTARY = "commentary C-C5-1, no design authority"
CLASS_BASIS = ("AISC 342-22 C5.4a (no nonlinear table for column bases), C5.5 (linear m only; concrete-governed anchor "
               "modes force-controlled), C5.4b.1 / C5.3b.2 (QCL); ASCE 41-23 7.5.1.1 (no criteria -> force-controlled)")
GROUNDED = ("QFM plans rf-c3-SNL-003, rf-c3-SNL-004, rf-c3-SNL-005 (PDF readings); contract RF-31 r2d; ASCE 7-22 "
            "16.4.2.1 strength term phi B R_n (R_n nominal per the material standard, phi by class, B = 1.0): plan "
            "nlfix-nlrha-001 q1 (pdf 250-251); AISC 360-22 phi: the component phi of the HR export")
STRENGTH_BASIS = ("NLRHA: phi B R_n of ASCE 7-22 16.4.2.1 as printed -- R_n nominal (AISC 360-22, specified properties), "
                  "B = 1.0; Critical: each limit state at its own AISC 360-22 phi (J8 bearing, F11 plate, J3.7 rods, J2 weld) "
                  "inside the stress block at the concurrent axial force; Ordinary 0.9 R_n, Noncritical 1.0 R_n. "
                  "NSP: Q_CL (lower bound = specified properties, AISC 342-22 A5.2a), no phi")
PHI_ROD = 0.75                   # AISC 360-22 J3.7 / J3-3a (the HR export: components[].Q_design.phi)
NOT_IN_CORPUS = "ACI 318 not in corpus"


# ------------------------------------------------------------------------------------------------ reading
def block(pkg):
    """The base_connections block of the package (calc_package; the BIM package mirrors it), or None."""
    calc = getattr(pkg, "calc", None) or {}
    b = calc.get("base_connections") if isinstance(calc, dict) else None
    if b is None and isinstance(calc, dict):
        b = ((calc.get("design_context") or {}).get("base_connections"))
    return b if isinstance(b, dict) else None


def mode(prm):
    """'spring' (default: model the block's bases as elastic springs and check them) | 'rigid' (package restraint,
    no base checks, disclosed). hinge_params / job file: base_connections.mode."""
    m = str((((prm or {}).get("base_connections") or {}).get("mode") or "spring")).strip().lower()
    if m not in ("spring", "rigid"):
        raise ValueError("base_connections.mode must be 'spring' or 'rigid', not %r" % m)
    return m


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _col_at(pkg, node):
    """(element, end) of the column whose lower node is `node`."""
    from . import nonlinear_model as NM
    m = pkg.model
    for e in m.elements:
        if "etype" in e or NM.member_kind(pkg, e) != "col":
            continue
        z1, z2 = m.nodes[e["n1"]][2], m.nodes[e["n2"]][2]
        if e["n1"] == node and z1 <= z2:
            return e, 1
        if e["n2"] == node and z2 < z1:
            return e, 2
    return None, None


def plan(pkg, prm=None):
    """{status, nodes: {base node: info}, notes, open_items, rigid: [...]} -- which bases get springs and the check
    data of each. Cached on the package per mode."""
    md = mode(prm)
    key = ("_rf32_plan", md)
    cached = getattr(pkg, "_rf32_plan", None)
    if cached and cached[0] == key:
        return cached[1]
    out = dict(status="none", mode=md, nodes={}, notes=[], open_items=[], rigid=[], schema=SCHEMA, grounded=GROUNDED,
               classification=CLASS_BASIS)
    blk = block(pkg)
    m = pkg.model
    fixed_rot = [n for n, fl in (m.fixes or {}).items() if len(fl) >= 5 and (fl[3] or fl[4])]
    if blk is None:
        out["status"] = "missing"
        if fixed_rot:
            out["notes"].append("no base_connections block in the package: the %d rotationally restrained bases keep the "
                                "package's RIGID restraint (no flexible base, no base-connection checks); C3-9 to C3-11 at "
                                "the column bases drive the redesign as before" % len(fixed_rot))
            out["rigid"] = sorted(fixed_rot)
    elif blk.get("schema") != SCHEMA:
        out["status"] = "unsupported_schema"
        out["notes"].append("base_connections schema %r is not %s: rigid bases kept, block not used" % (blk.get("schema"), SCHEMA))
        out["rigid"] = sorted(fixed_rot)
    elif md == "rigid":
        out["status"] = "rigid_by_setting"
        out["notes"].append("base_connections.mode = rigid: the package's rigid restraint is kept and the base connections are "
                            "not checked (disclosed setting)")
        out["rigid"] = sorted(fixed_rot)
    else:
        out["status"] = "used"
        by_node = blk.get("by_node") or {}
        for n in fixed_rot:
            ent = by_node.get(str(n))
            why = _reject(pkg, n, ent)
            if why:
                out["rigid"].append(n)
                out["notes"].append("base node %s: rigid restraint kept (%s)" % (n, why))
                continue
            info = _node_info(pkg, n, ent)
            out["nodes"][n] = info
            for c in info["not_evaluated"]:
                out["open_items"].append("base node %s (%s): %s (%s) -- %s, force-controlled, OPEN (never a pass)"
                                         % (n, info["section"], c["name"], c.get("axis"), c.get("reason") or "not evaluated"))
            for t in ent.get("not_evaluated") or []:
                if "anchorage" not in str(t):
                    out["open_items"].append("base node %s (%s): %s (not evaluated by the HR export)" % (n, info["section"], t))
        kinds = sorted({a["K_kind"] for i in out["nodes"].values() for a in i["axes"].values()})
        if out["nodes"]:
            out["notes"].append("%d base(s) modelled with elastic rotational springs (%s); stiffness basis: %s"
                                % (len(out["nodes"]), ", ".join("%s %s" % (n, "/".join(i["axes"])) for n, i in sorted(out["nodes"].items())),
                                   "; ".join(_kind_text(k) for k in kinds)))
    pkg._rf32_plan = (key, out)
    return out


def _kind_text(k):
    return {"commentary_C-C5-1": "K_theta = MCE/0.005 by AISC 342-22 commentary Eq. C-C5-1 (commentary, no design authority)",
            "tested": "tested K_theta with its source (AISC 342-22 C5.2b)",
            "user_supplied": "user-supplied K_theta with its source (AISC 342-22 C5.2b analysis)"}.get(k, k)


def _reject(pkg, n, ent):
    m = pkg.model
    if not isinstance(ent, dict):
        return "the block has no entry for this node"
    if ent.get("status") != "designed":
        return "block status %s%s" % (ent.get("status"), (": " + str(ent.get("reason"))) if ent.get("reason") else "")
    xyz = ent.get("xyz_in")
    if not xyz or any(abs(float(a) - float(b)) > XYZ_TOL_IN for a, b in zip(xyz, m.nodes[n])):
        return "block xyz %s does not match the model node %s" % (xyz, list(m.nodes[n]))
    e, end = _col_at(pkg, n)
    if e is None:
        return "no column element has its lower end at this node"
    if ent.get("column_tag") is not None and int(ent["column_tag"]) != int(e["tag"]):
        return "block column %s is not the model column %s" % (ent.get("column_tag"), e["tag"])
    dm = ent.get("dof_map") or {}
    fl = m.fixes[n]
    for a, f in (ent.get("fixity") or {}).items():
        d = dm.get(a)
        if d not in (4, 5):
            return "dof_map %s" % dm
        if (f == "fixed") != bool(fl[d - 1]):
            return "fixity %s %s disagrees with the model restraint of DOF %d" % (a, f, d)
        if f == "fixed" and not _num(((ent.get("axes") or {}).get(a) or {}).get("K_rot_kipin_per_rad")):
            return "no K_rot for the fixed %s axis" % a
    if not any(f == "fixed" for f in (ent.get("fixity") or {}).values()):
        return "no fixed axis in the block"
    return None


def _node_info(pkg, n, ent):
    e, end = _col_at(pkg, n)
    comps = list(ent.get("components") or [])
    axes = {}
    for a in AXES:
        if (ent.get("fixity") or {}).get(a) != "fixed":
            continue
        ax = ent["axes"][a]
        grid = sorted([[float(r[0]), float(r[1]), float(r[2]), float(r[3])] for r in (ax.get("M_P") or []) if None not in r[:2]])
        mech = _mech(ent, a, ent.get("column_section") or pkg.schedule.get(e["tag"], {}).get("section"))
        phm = _phi_map(comps, a)
        axes[a] = dict(dof=int(ent["dof_map"][a]), K=float(ax["K_rot_kipin_per_rad"]), K_kind=ax.get("K_basis_kind"),
                       K_source=ax.get("K_source"), K_basis=ax.get("K_basis"), P_ref=_num(ax.get("P_ref_kip")),
                       M_lower_ref=_num(ax.get("M_lower_kipin")), M_upper=_num(ax.get("M_upper_kipin")),
                       governing=ax.get("governing_component"), grid=grid, stress_block=dict(ax.get("stress_block") or {}),
                       mech=mech, phi_map=phm, design_DC=_num((ax.get("design_check") or {}).get("DC")),
                       Mu_basis=(ax.get("design_check") or {}).get("Mu_basis"))
    shear = next((c for c in comps if c.get("action") == "anchor_shear" and c.get("status") == "evaluated"), None)
    j38 = next((c for c in comps if c.get("action") == "anchor_tension_shear" and c.get("status") == "evaluated"), None)
    j = None
    if j38:
        Ab = _num(j38.get("Ab_in2")); nt = _num(j38.get("n_total"))
        Fnt = _num((j38.get("Fnt_kip_per_rod") or {}).get("lower_bound")); Fnv = _num((j38.get("Fnv_kip_per_rod") or {}).get("lower_bound"))
        if None not in (Ab, nt, Fnt, Fnv) and Ab > 0:
            j = dict(Ab=Ab, n_total=nt, Fnt=Fnt / Ab, Fnv=Fnv / Ab, phi=_num(j38.get("phi")) or PHI_ROD, clause=j38.get("clause"))
    return dict(node=n, column=e["tag"], column_end=end, section=ent.get("column_section") or pkg.schedule.get(e["tag"], {}).get("section"),
                connection_id=ent.get("connection_id"), xyz=list(pkg.model.nodes[n]), axes=axes,
                shear=(dict(Q_lower=_num((shear.get("Q_lower_bound") or {}).get("value")), phi=_num((shear.get("Q_design") or {}).get("phi")) or PHI_ROD,
                            clause=shear.get("clause")) if shear else None),
                j38=j, components=comps,
                not_evaluated=[c for c in comps if c.get("status") == "not_evaluated"]
                + [dict(name="connection_flexure_design_strength", axis=a, status="not_evaluated",
                        reason="geometry incomplete in the export: phi R_n of the Critical connection flexure (ASCE 7-22 "
                               "16.4.2.1, component phi of AISC 360-22) not computable")
                   for a, ax in axes.items() if not ax.get("mech")])


# ------------------------------------------------------------------------------------------------ printed strength
PHI_CRITICAL = {"bearing": 0.65, "flexure": 0.90, "rod": 0.75, "weld": 0.75}   # AISC 360-22 J8, F1, J3.7, J2 (fallback)
_PHI_OF = {"concrete_bearing": "bearing", "plate_flexure_compression_side": "flexure", "plate_flexure_tension_side": "flexure",
           "anchor_rod_tension": "rod", "weld": "weld"}


def _phi_map(comps, axis):
    """{bearing, flexure, rod, weld: phi} of one axis from the export's components[].Q_design.phi (material standard)."""
    out = dict(PHI_CRITICAL)
    for c in comps:
        k = _PHI_OF.get(c.get("name"))
        ph = _num((c.get("Q_design") or {}).get("phi"))
        if k and c.get("axis") == axis and ph:
            out[k] = ph
    return out


def _mech(ent, axis, section):
    """Nominal (specified-property) data of one axis for the stress-block strength, from the export's geometry; None
    when the geometry is incomplete."""
    from . import sections_db as SDB
    g = ent.get("geometry") or {}
    gx = (g.get("axes") or {}).get(axis) or {}
    pl, rd, wd, cc = (g.get(k) or {} for k in ("plate", "rods", "weld", "concrete"))
    vals = dict(L=_num(gx.get("L")), W=_num(gx.get("W")), f=_num(gx.get("f")), n_t=_num(gx.get("n_t")), m=_num(gx.get("m")),
                x=_num(gx.get("x")), b_t=_num(gx.get("b_t")), t=_num(gx.get("t")), Fy_plate=_num(pl.get("Fy_ksi")),
                Fu_rod=_num(rd.get("Fu_ksi")), Ab=_num(g.get("rod_Ab_in2")), fc=_num(cc.get("fc_ksi")),
                A21=_num(g.get("A2_over_A1_used")) or _num(cc.get("A2_over_A1")) or 1.0)
    if any(v is None for v in vals.values()):
        return None
    vals["fp"] = min(0.85 * vals["fc"] * math.sqrt(max(vals["A21"], 1.0)), 1.7 * vals["fc"])     # J8-1 / J8-2
    vals["weld_type"] = str(wd.get("type") or "fillet")
    vals["w"], vals["FEXX"] = _num(wd.get("w_in")), _num(wd.get("FEXX_ksi"))
    try:
        vals["sec"] = SDB.props(section)
    except Exception:                                                     # noqa: BLE001
        vals["sec"] = None
    vals["axis"] = axis
    return vals


def _sigma_plate(mx, R, Fy):
    """Bearing stress (ksi) at which the compression-side plate cantilever m reaches Fy t^2/4 per unit width (F11-1)."""
    mp = Fy * mx["t"] ** 2 / 4.0
    r = R / mx["W"]
    if r * mx["m"] <= mp:
        return math.inf
    s_long = 2.0 * mp / mx["m"] ** 2
    s_short = r * r / (2.0 * (r * mx["m"] - mp))
    return s_long if R / (s_long * mx["W"]) >= mx["m"] else s_short


def _moment(mx, P, T, sigma):
    R = P + T
    if R <= 0:
        return None
    Y = R / (sigma * mx["W"])
    if Y > mx["L"] or (T > 0 and Y > mx["L"] / 2.0 + mx["f"]):
        return None
    return R * (mx["L"] - Y) / 2.0 + T * mx["f"]


def _t_geo(mx, P, sig):
    lim = mx["L"] / 2.0 + mx["f"]

    def Y(T):
        R = P + T
        return R / (sig(R) * mx["W"]) if R > 0 else 0.0
    lo, hi = max(0.0, -P), max(1.0, abs(P)) * 4.0
    for _ in range(60):
        if Y(hi) > lim:
            break
        hi *= 2.0
    else:
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if Y(mid) > lim:
            hi = mid
        else:
            lo = mid
    return lo


def _capacity(mx, P, T_cap, sig):
    """max over 0 <= T <= T_cap of the stress-block moment at axial P (the contract's mechanics)."""
    best = (0.0, 0.0, None)
    T_lo = max(0.0, -P) + 1e-9
    T_geo = _t_geo(mx, P, sig)
    T_hi = min(T_cap, T_geo) if T_geo is not None else T_cap
    if not math.isfinite(T_hi):
        return best
    if T_hi < T_lo:
        if P > 0:
            s = sig(P)
            M0 = _moment(mx, P, 0.0, s)
            return (M0, 0.0, s) if M0 is not None else best
        return best
    pts = [T_lo + (T_hi - T_lo) * i / 120.0 for i in range(121)]
    if P > 0:
        pts = [0.0] + pts
    for T in pts:
        s = sig(P + T)
        M = _moment(mx, P, T, s)
        if M is not None and M > best[0]:
            best = (M, T, s)
    if best[2] is not None and T_hi > T_lo:
        h = (T_hi - T_lo) / 120.0
        a, b = max(T_lo, best[1] - h), min(T_hi, best[1] + h)
        g = (math.sqrt(5) - 1) / 2
        for _ in range(40):
            c, d = b - g * (b - a), a + g * (b - a)
            if (_moment(mx, P, c, sig(P + c)) or 0.0) >= (_moment(mx, P, d, sig(P + d)) or 0.0):
                b = d
            else:
                a = c
        T = (a + b) / 2
        s = sig(P + T)
        M = _moment(mx, P, T, s)
        if M is not None and M > best[0]:
            best = (M, T, s)
    return best


def _weld_moment(mx, P, phi_w=1.0):
    """Fillet weld moment strength (J2.4, Table J2.5 Fnw = 0.60 FEXX, Eq. J2-5 factor 1.5); None for CJP (base metal)."""
    if mx["weld_type"] in ("cjp", "CJP", "cjp_groove", "CJP groove") or mx["FEXX"] is None or mx["w"] is None or not mx["sec"]:
        return None
    sec = mx["sec"]
    d, bf, tf, tw, A = sec["d"], sec["bf"], sec["tf"], sec["tw"], sec["A"]
    q = 0.60 * mx["FEXX"] * phi_w * 0.707 * mx["w"] * 1.5
    up = max(0.0, -P)
    if mx["axis"] == "strong":
        return max(0.0, (q * (2.0 * bf - tw) - up * bf * tf / A) * (d - tf))
    L_tot = 4.0 * bf - 2.0 * tw
    S_w = 2.0 * (bf ** 3 / 12.0 + (bf ** 3 - tw ** 3) / 12.0) / (bf / 2.0)
    return max(0.0, (q - up / L_tot) * S_w)


def _sig_fn(mx, ph):
    fp, Fyp = mx["fp"] * ph["bearing"], mx["Fy_plate"] * ph["flexure"]
    return lambda R: min(fp, _sigma_plate(mx, R, Fyp))


def conn_moment(mx, P, ph):
    """Connection flexural strength (kip-in) at axial P (compression +) with every limit state at R_n of AISC 360-22
    (specified properties) times its own phi `ph` ({bearing, flexure, rod, weld}; all 1.0 = R_n). Returns (M, governing)."""
    Ts = {"anchor_rod_tension": mx["n_t"] * 0.75 * mx["Fu_rod"] * mx["Ab"] * ph["rod"],                 # J3-1, Table J3.2
          "plate_flexure_tension_side": mx["Fy_plate"] * ph["flexure"] * mx["t"] ** 2 / 4.0 * mx["b_t"] / mx["x"]}  # F11-1
    Tcap = min(Ts.values())
    M, Tst, s = _capacity(mx, P, Tcap, _sig_fn(mx, ph))
    gov = None
    if s is not None:
        gov = min(Ts, key=Ts.get) if Tst >= Tcap * 0.995 else ("concrete_bearing" if s >= mx["fp"] * ph["bearing"] * 0.999
                                                                 else "plate_flexure_compression_side")
    Mw = _weld_moment(mx, P, ph["weld"])
    if Mw is not None and Mw < M:
        M, gov = Mw, "weld"
    return M, gov


def rod_tension_block(mx, M, P, ph):
    """Rod-group tension (kip) for (M, P) from the stress block with the bearing stress at the level `ph`
    (the contract's closed form, iterated on sigma(R))."""
    if M <= 0:
        return 0.0
    sig = _sig_fn(mx, ph)
    T = 0.0
    for _ in range(60):
        q = sig(max(P + T, 1e-9)) * mx["W"]
        if P > 0 and M <= P * (mx["L"] - P / q) / 2.0:
            return 0.0
        a = mx["L"] / 2.0 + mx["f"]
        disc = a * a - 2.0 * (M + P * mx["f"]) / q
        if disc < 0:
            return math.inf
        Tn = q * (a - math.sqrt(disc)) - P
        if abs(Tn - T) < 1e-6:
            return max(Tn, 0.0)
        T = Tn
    return max(T, 0.0)


def design_moment(ax, P, phi=None):
    """phi B R_n of the connection flexure at P (B = 1.0): phi None (Critical) = each limit state's own phi via
    conn_moment; a number = phi x M_nominal(P) from the block's M_P grid (lower = specified = nominal)."""
    if phi is None:
        key = round(P, 1)
        c = ax.setdefault("_cache", {})
        if key not in c:
            c[key] = conn_moment(ax["mech"], P, ax["phi_map"])[0]
        return c[key], False
    ML, clamped = m_lower(ax["grid"], P)
    return float(phi) * (ML or 0.0), clamped


def m_lower(grid, P):
    """(M_lower at P by linear interpolation in the block's M_P grid, clamped: bool)."""
    if not grid:
        return None, True
    if P <= grid[0][0]:
        return grid[0][1], P < grid[0][0]
    if P >= grid[-1][0]:
        return grid[-1][1], P > grid[-1][0]
    for (p0, m0, *_), (p1, m1, *_) in zip(grid, grid[1:]):
        if p0 <= P <= p1:
            return (m0 + (m1 - m0) * (P - p0) / (p1 - p0)) if p1 > p0 else min(m0, m1), False
    return grid[-1][1], True


def rod_tension(sb, M, P, q=None):
    """Rod-group tension (kip) for base moment M >= 0 and axial force P (compression +) by the contract's closed-form
    stress block: T = 0 if M <= P (N - P/q)/2, else Y = (N/2 + f) - sqrt((N/2 + f)^2 - 2 (M + P f)/q), T = qY - P.
    inf when the block cannot equilibrate M (beyond the bearing capacity)."""
    N, f = float(sb["N_in"]), float(sb["f_in"])
    q = float(q if q is not None else sb["q_lower_kip_per_in"])
    M = abs(M)
    if M <= 0:
        return 0.0
    if P > 0 and M <= P * (N - P / q) / 2.0:
        return 0.0
    a = N / 2.0 + f
    disc = a * a - 2.0 * (M + P * f) / q
    if disc < 0:
        return math.inf
    return max(q * (a - math.sqrt(disc)) - P, 0.0)


def j38_capacity_per_rod(j, frv, phi_outer):
    """AISC 360-22 J3.8: Rn = F'nt Ab (J3-2), F'nt = 1.3 Fnt - Fnt / (phi Fnv) frv <= Fnt (J3-3a, LRFD form as printed,
    phi = 0.75 inside); returns phi_outer * F'nt * Ab (kip per rod)."""
    Fpnt = min(1.3 * j["Fnt"] - j["Fnt"] / (j["phi"] * j["Fnv"]) * frv, j["Fnt"])
    return phi_outer * max(Fpnt, 0.0) * j["Ab"]


# ------------------------------------------------------------------------------------------------ model
def fix_flags(pkg, pl):
    """{node: flags} for ops.fix: the base nodes of the plan lose the restraint of their spring DOFs."""
    out = {}
    for n, fl in pkg.model.fixes.items():
        fl = list(fl)
        info = (pl or {}).get("nodes", {}).get(n)
        if info:
            for a in info["axes"].values():
                fl[a["dof"] - 1] = 0
        out[n] = fl
    return out


def apply_fixes(ops, pkg, prm, stats=None):
    """ops.fix for every restrained node, then the base springs. Returns the plan. Builders call this in place of
    `for t, fl in m.fixes.items(): ops.fix(t, *fl)`."""
    pl = plan(pkg, prm)
    for n, fl in fix_flags(pkg, pl).items():
        ops.fix(n, *fl)
    build_springs(ops, pkg, pl)
    if stats is not None:
        stats["base_connections"] = summary(pl)
    return pl


def build_springs(ops, pkg, pl):
    for n, info in sorted((pl or {}).get("nodes", {}).items()):
        g = GND_NODE_BASE + n * 10
        ops.node(g, *pkg.model.nodes[n])
        ops.fix(g, 1, 1, 1, 1, 1, 1)
        for a, ax in info["axes"].items():
            d = ax["dof"]
            ops.uniaxialMaterial("Elastic", MAT_BASE + n * 10 + d, ax["K"])
            ops.element("zeroLength", ZL_BASE + n * 10 + d, g, n, "-mat", MAT_BASE + n * 10 + d, "-dir", d)


def summary(pl):
    return dict(status=pl["status"], mode=pl["mode"], n_springs=sum(len(i["axes"]) for i in pl["nodes"].values()),
                nodes=sorted(pl["nodes"]), rigid=list(pl["rigid"]), notes=list(pl["notes"]), open_items=list(pl["open_items"]),
                classification=CLASS_BASIS, grounded=GROUNDED)


def forces(ops, pl, reactions=True):
    """{node: (P compression +, {axis: |M|}, {axis: |V|})} at the current state. P and V from the base node's reaction,
    M from the ground node's reaction on the spring DOF. `reactions`: call ops.reactions() first."""
    if not pl or not pl.get("nodes"):
        return {}
    if reactions:
        ops.reactions()
    out = {}
    for n, info in pl["nodes"].items():
        P = ops.nodeReaction(n, 3)
        M, V = {}, {}
        for a, ax in info["axes"].items():
            d = ax["dof"]
            M[a] = abs(ops.nodeReaction(GND_NODE_BASE + n * 10, d))
            V[a] = abs(ops.nodeReaction(n, 1 if d == 5 else 2))        # rotation about Y (DOF 5) <-> shear along X
        V["resultant"] = math.hypot(ops.nodeReaction(n, 1), ops.nodeReaction(n, 2))
        out[n] = (P, M, V)
    return out


# ------------------------------------------------------------------------------------------------ checks
def check_instant(info, P1, P2, M1, M2, V, phi=None, M_exc=None):
    """Force-controlled D/C of one base at one (factored) demand state.
    P1 / M1: the gravity-adding equation (16.4-1 / Eq. 7-41 with the full gravity), P2 / M2: the counteracting one
    (16.4-2); M1, M2 = {axis: moment}; V = factored resultant shear. phi: None = a Critical action of 16.4.2.1: every
    limit state at its own material-standard phi (flexure through conn_moment, rods 0.75); a number = that factor times
    R_n for every check (Ordinary 0.9, Noncritical 1.0, NSP Q_CL: 1.0). M_exc = (M3, M4, axes): Exception 2 moments for every axis (the qualifying
    `axes` carry E_mc, the others the standard moments) or None. Returns {check: dict(DC, ...)}."""
    def fphi(component_phi):
        return component_phi if phi is None else float(phi)
    def level(ax):
        return ax["phi_map"] if phi is None else {k: float(phi) for k in PHI_CRITICAL}
    rows = {}
    for a, ax in info["axes"].items():
        if phi is None and not ax.get("mech"):
            continue                                                 # open item (_node_info): phi R_n not computable
        best = None
        for P, M, lbl in ((P1, M1, "gravity adding"), (P2, M2, "gravity counteracting")):
            cap, clamped = design_moment(ax, P, phi)
            dc = (M[a] / cap) if cap > 0 else math.inf
            if best is None or dc > best["DC"]:
                best = dict(DC=dc, M=M[a], P=P, cap=cap, clamped=clamped, eq=lbl)
        if M_exc is not None and a in M_exc[2]:
            ex = None
            for P, M in ((P1, M_exc[0]), (P2, M_exc[1])):
                cap, clamped = design_moment(ax, P, phi)
                dc = (M[a] / cap) if cap > 0 else math.inf
                if ex is None or dc > ex["DC"]:
                    ex = dict(DC=dc, M=M[a], P=P, cap=cap, clamped=clamped)
            best["DC_standard"] = best["DC"]; best["DC_exception_2"] = ex["DC"]; best["M_exception_2"] = ex["M"]
            if ex["DC"] < best["DC"]:
                best.update(DC=ex["DC"], basis="16.4.2.1 Exception 2 (E_mc of the column hinge)")
        rows["flexure_" + a] = best
    if info.get("shear") and info["shear"].get("Q_lower"):
        cap = fphi(info["shear"]["phi"]) * info["shear"]["Q_lower"]
        rows["anchor_rod_shear"] = dict(DC=V / cap if cap > 0 else math.inf, V=V, cap=cap)
    j = info.get("j38")
    if j:
        frv = V / (j["n_total"] * j["Ab"])
        cap = j38_capacity_per_rod(j, frv, fphi(j["phi"]))

        def worst(states):
            out = None
            for P, M in states:
                T = 0.0
                for a, ax in info["axes"].items():
                    sb = ax["stress_block"]
                    if a not in M:
                        continue
                    nt = max(int(sb.get("n_tension") or (ax.get("mech") or {}).get("n_t") or 1), 1)
                    if ax.get("mech"):                               # stress block at the strength level of the check
                        T += rod_tension_block(ax["mech"], M[a], P, level(ax)) / nt
                    elif sb.get("N_in"):
                        q = float(sb["q_lower_kip_per_in"]) * level(ax)["bearing"]
                        T += rod_tension(sb, M[a], P, q=q) / nt
                dc = (T / cap) if cap > 0 else math.inf
                if out is None or dc > out["DC"]:
                    out = dict(DC=dc, T_rod=T, P=P)
            return out
        best = worst(((P1, M1), (P2, M2)))
        best.update(frv=frv, cap_per_rod=cap)
        if M_exc is not None and M_exc[2]:
            ex = worst(((P1, M_exc[0]), (P2, M_exc[1])))
            best["DC_standard"] = best["DC"]; best["DC_exception_2"] = ex["DC"]
            if ex["DC"] < best["DC"]:
                best.update(DC=ex["DC"], T_rod=ex["T_rod"], basis="16.4.2.1 Exception 2 (E_mc of the column hinge)")
        rows["anchor_rod_tension_shear_J3_8"] = best
    return rows


def governing(rows):
    k = max(rows, key=lambda k: rows[k]["DC"]) if rows else None
    return (k, rows[k]["DC"]) if k else (None, None)


def column_Emc(pkg, info, prm):
    """{axis: E_mc} = 1.1 Ry Fy Z of the column about that axis (AISC 341-22 D2.6c(b)(1), alpha_s = 1.0 LRFD) -- the
    capacity-limited base moment when the column hinges above the base (16.4.2.1 Exception 2, Eq. 16.4-3)."""
    from . import sections_db as SDB, material_map as MM
    p = SDB.props(info["section"])
    Fy, Ry, _ = MM.w_material(prm or {}, info["section"], info["column"])
    return {a: 1.1 * float(Ry) * float(Fy) * (p["Zx"] if a == "strong" else p["Zy"]) for a in info["axes"]}


# ------------------------------------------------------------------------------------------------ record envelopes
def _raw_util(info, P, M, V):
    """Unfactored utilisations used only to PICK the concurrent instants of a record (flexure, shear, J3.8)."""
    uf = 0.0
    for a, ax in info["axes"].items():
        ML, _ = m_lower(ax["grid"], P)
        uf = max(uf, (M.get(a, 0.0) / ML) if ML else math.inf)
    sh = info.get("shear") or {}
    uv = (V.get("resultant", 0.0) / sh["Q_lower"]) if sh.get("Q_lower") else 0.0
    uj = 0.0
    j = info.get("j38")
    if j:
        T = sum(rod_tension(ax["stress_block"], M.get(a, 0.0), P) / max(int(ax["stress_block"].get("n_tension") or 1), 1)
                for a, ax in info["axes"].items() if ax["stress_block"].get("N_in"))
        cap = j38_capacity_per_rod(j, V.get("resultant", 0.0) / (j["n_total"] * j["Ab"]), 1.0)
        uj = (T / cap) if cap > 0 else math.inf
    return dict(flexure=uf, shear=uv, j38=uj)


def _state(P, M, V):
    return dict(P=float(P), M={a: float(v) for a, v in M.items()}, V=float(V.get("resultant", 0.0)))


def new_env(pl):
    return {n: dict(Pc=-1e30, Pt=1e30, inst={}, u={}) for n in (pl or {}).get("nodes", {})}


def update_env(env, pl, F):
    """Fold one committed state's base forces (forces()) into the record envelope: the most utilised instant of each
    check (concurrent P, M per axis, V) and the axial extremes."""
    for n, (P, M, V) in F.items():
        ev = env[n]
        ev["Pc"] = max(ev["Pc"], P); ev["Pt"] = min(ev["Pt"], P)
        u = _raw_util(pl["nodes"][n], P, M, V)
        for k, x in u.items():
            if x > ev["u"].get(k, -1.0):
                ev["u"][k] = x; ev["inst"][k] = _state(P, M, V)


def finish_env(env):
    return {n: dict(Pc=(v["Pc"] if v["Pc"] > -1e29 else None), Pt=(v["Pt"] if v["Pt"] < 1e29 else None), inst=v["inst"])
            for n, v in env.items()}


# ------------------------------------------------------------------------------------------------ NLRHA (ASCE 7-22 16.4.2.1)
def _split(q, frac_D):
    D = q * frac_D
    return D, q - D


def factored_16_4(Q, Qns, info, frac_D, SMS, Ie, gamma, Emc=None):
    """(P1, P2, M1, M2, V, M_exc) of Eqs. (16.4-1) / (16.4-2) [and (16.4-3) / (16.4-4) with E_mc] from the demand state Q
    and the gravity-only state Qns (both _state dicts). D and 0.5 L split from Qns by frac_D (as the column check)."""
    k1 = 1.2 + 0.12 * SMS; k2 = 0.9 - 0.12 * SMS
    DP, hLP = _split(Qns["P"], frac_D)
    P1 = k1 * DP + hLP + gamma * Ie * (Q["P"] - Qns["P"])
    P2 = k2 * DP + gamma * Ie * (Q["P"] - Qns["P"])
    M1, M2, M3, M4 = {}, {}, {}, {}
    for a in info["axes"]:
        Mns = abs(Qns["M"].get(a, 0.0)); Mu = abs(Q["M"].get(a, 0.0))
        DM, hLM = _split(Mns, frac_D)
        M1[a] = k1 * DM + hLM + gamma * Ie * max(Mu - Mns, 0.0)
        M2[a] = k2 * DM + gamma * Ie * max(Mu - Mns, 0.0)
        if Emc and a in Emc:
            M3[a] = k1 * DM + hLM + Emc[a]; M4[a] = k2 * DM + Emc[a]
        else:
            M3[a], M4[a] = M1[a], M2[a]
    Vns = abs(Qns["V"]); DV, hLV = _split(Vns, frac_D)
    V = k1 * DV + hLV + gamma * Ie * max(abs(Q["V"]) - Vns, 0.0)
    exc = (M3, M4, sorted(Emc)) if Emc else None
    return P1, P2, M1, M2, V, exc


def exception2_axes(info, hinges_meta, ex2_on):
    """Axes whose base moment is limited by a column flexural hinge right above the base (16.4.2.1 Exception 2)."""
    if not ex2_on:
        return []
    out = []
    for a in info["axes"]:
        want = ("minor",) if a == "weak" else (None, "major")       # major-axis hinges carry no axis label
        for m in (hinges_meta or {}).values():
            if (m.get("kind") == "col" and m.get("ele") == info["column"] and m.get("end") == info["column_end"]
                    and m.get("axis") in want):
                out.append(a); break
    return out


def nlrha_rows(pkg, prm, runs, all_results, frac_D, SMS, Ie, gamma, suite_stat, cls="critical", phi=None, ex2_on=True):
    """16.4.2.1 for every modelled base connection: (rows, record_hits {record: [hit]}, notes).
    runs: the accepted records (suite statistic); all_results: every record (per-record item-3 hits).
    phi: None for Critical (component phi), else the class phi (Ordinary 0.9 / Noncritical 1.0)."""
    pl = plan(pkg, prm)
    if not pl["nodes"]:
        return [], {}, list(pl["notes"])
    import numpy as np
    meta = next((r.get("hinges_meta") for r in all_results if r.get("hinges_meta")), {})
    rows, hits = [], {}
    for n, info in sorted(pl["nodes"].items()):
        grav = next(((r.get("base_grav") or {}).get(n) or (r.get("base_grav") or {}).get(str(n)) for r in all_results
                     if (r.get("base_grav") or {}).get(n) or (r.get("base_grav") or {}).get(str(n))), None)
        envs = [((r.get("base_env") or {}).get(n) or (r.get("base_env") or {}).get(str(n))) for r in runs]
        envs = [e for e in envs if e and e.get("inst")]
        if grav is None or not envs:
            continue
        ex_axes = exception2_axes(info, meta, ex2_on)
        Emc_all = column_Emc(pkg, info, prm) if ex_axes else {}
        Emc = {a: Emc_all[a] for a in ex_axes}
        checks = {}
        for kind in ("flexure", "shear", "j38"):
            sts = [e["inst"].get(kind) for e in envs if e["inst"].get(kind)]
            if not sts:
                continue
            Q = dict(P=float(suite_stat(np.array([s["P"] for s in sts]))), V=float(suite_stat(np.array([s["V"] for s in sts]))),
                     M={a: float(suite_stat(np.array([s["M"].get(a, 0.0) for s in sts]))) for a in info["axes"]})
            P1, P2, M1, M2, V, exc = factored_16_4(Q, grav, info, frac_D, SMS, Ie, gamma, Emc)
            for k, v in check_instant(info, P1, P2, M1, M2, V, phi=phi, M_exc=exc).items():
                if k not in checks or v["DC"] > checks[k]["DC"]:
                    checks[k] = dict(v, instant=kind)
        if not checks:
            continue
        gk, gdc = governing(checks)
        rows.append(dict(node=n, ele=info["column"], section=info["section"], z_in=float(info["xyz"][2]), connection_id=info["connection_id"],
                         axes={a: dict(K=ax["K"], K_kind=ax["K_kind"], K_source=ax["K_source"], phi=(ax["phi_map"] if cls == "critical" else phi),
                                       design_DC=ax["design_DC"]) for a, ax in info["axes"].items()},
                         checks=checks, DC=gdc, governing=gk, action_class=cls, exception_2_axes=ex_axes,
                         Emc=Emc or None, open_items=[c["name"] + " (" + str(c.get("axis")) + ")" for c in info["not_evaluated"]],
                         Qns=grav, n_records=len(envs)))
        for r in all_results:
            ev = (r.get("base_env") or {}).get(n) or (r.get("base_env") or {}).get(str(n))
            if not ev or not ev.get("inst"):
                continue
            worst = None
            for kind, st in ev["inst"].items():
                P1, P2, M1, M2, V, exc = factored_16_4(st, grav, info, frac_D, SMS, Ie, gamma, Emc)
                k2, d2 = governing(check_instant(info, P1, P2, M1, M2, V, phi=phi, M_exc=exc))
                if d2 is not None and (worst is None or d2 > worst[1]):
                    worst = (k2, d2)
            if worst:
                hits.setdefault(r.get("record"), []).append(dict(DC=float(worst[1]), kind="base connection", section=info["section"],
                                                                 z_in=float(info["xyz"][2]), ele=info["column"], node=n,
                                                                 elements=[info["column"]], cls=cls, check=worst[0]))
    return rows, hits, list(pl["notes"])


# ------------------------------------------------------------------------------------------------ NSP (ASCE 41-23 Eq. 7-41)
def nsp_rows(pkg, prm, F_t, F_g, gamma_chi_list):
    """Eq. 7-41 per base at the target-displacement step: Q_UF = gamma chi (Q_E - Q_G) + Q_G <= Q_CL (lower bound, no
    phi), for every gamma chi of `gamma_chi_list` (the larger D/C kept). F_t / F_g: forces() at the step / gravity."""
    pl = plan(pkg, prm)
    rows = []
    for n, info in sorted(pl["nodes"].items()):
        if n not in F_t or n not in F_g:
            continue
        Q, G = _state(*F_t[n]), _state(*F_g[n])
        best = None
        for gx in gamma_chi_list:
            P = gx * (Q["P"] - G["P"]) + G["P"]
            M = {a: gx * max(abs(Q["M"].get(a, 0.0)) - abs(G["M"].get(a, 0.0)), 0.0) + abs(G["M"].get(a, 0.0)) for a in info["axes"]}
            V = gx * max(Q["V"] - G["V"], 0.0) + G["V"]
            ck = check_instant(info, P, P, M, M, V, phi=1.0)
            k, dc = governing(ck)
            if best is None or dc > best["DC"]:
                best = dict(DC=dc, governing=k, gamma_chi=gx, checks=ck)
        rows.append(dict(node=n, ele=info["column"], section=info["section"], open_items=[c["name"] + " (" + str(c.get("axis")) + ")" for c in info["not_evaluated"]],
                         **best))
    return rows
