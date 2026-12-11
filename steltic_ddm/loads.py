"""
loads.py -- factored load combinations and their application to the GMNIA model.

Combinations come from Steltic's own design_pipeline.combos(cfg) so the DDM sweeps scale EXACTLY the
ASCE 7-22 §2.3 cases the member design used: (label, fD, fL, fLr, lateral{k:(fx,fy,mz)}, col_only).
Gravity (NL-R2-03) is distributed by Steltic's own static_model (hr_gravity_geometry + _case_pieces): bay by bay
with the package's floor_system / deck_span / infill_dir / infill_spacing (one-way strips onto the lines
perpendicular to the deck span, modelled infill beams, virtual-infill reactions as point loads on the girders),
roof bays from roof_levels / setbacks, level live/roof factors and cladding exactly as the member design; each
GMNIA beam element takes the pieces over its own range on the parent span. beam_udl (two-way 45-degree
tributary) is the fallback when the static model cannot be built (portal frames, synthetic cfgs). Lateral forces
and accidental-torsion moments go to the rigid-diaphragm master nodes, as in Steltic.

Pruning (default, B13): EVERY gravity combination the member design used (1.4D and all 2a / 3a roof branches:
Lr, S and R -- ASCE 7-22 2.3.1 combination 3a carries 1.6Lr or 1.0S or 1.6R, grounded: plan nlfix-ddm-001 q1); every
wind case (strength 1.2D and uplift 0.9D, Fig. 27.3-8 Cases 1-4); the rho*E seismic cases in +/-X and +/-Y with BOTH
accidental-torsion signs by default (ASCE 7-22 12.8.4.2.2 item 2: the centre of mass is displaced EACH WAY, grounded:
plan nlfix-ddm-001 q3x; --torsion plus / minus runs one sign and the report says so -- there is no elastic-envelope
selection of the sign). Omega0 [col] cases are optional (--om0, seismic supplement). The capacity-limited Ecl cases
(ASCE 7-22 12.4.3.2: Ecl substituted for Emh where the material standard requires capacity-limited design, grounded:
plan nlfix-ddm-001 q5; AISC 341-22 F2.3 / F3.3 / F4.3 / F5.3) and the OCBF V-beam cases (AISC 341-22 F1.4a, grounded:
q6) are NEVER swept: they carry no lateral pattern in the combination tuple (the HR engine analyses them by replacing
the yielding elements with their expected strengths), so a lambda sweep of them would be a duplicate gravity case. In
the GMNIA the braces and links are explicit members whose strength limits the rho*E sweeps directly. excluded_cases()
lists them with that reason for the console and the report.
"""
import re
from .ingest import decode_tag


def steltic_combos(cfg, nm=None):
    from . import portal_adapter as PA
    if PA.is_portal(cfg):
        return PA.portal_combos(cfg, nm=nm)
    import design_pipeline as DP
    return DP.combos(cfg)


def wind_gust_factors(cfg):
    """The MWFRS gust-effect factor per direction that the HR member design puts on the roof suction of the
    "(roof uplift)" cases: static_model.demand_envelope resolves cfg['_wind_G'] = {d: engine3d.wind_detail(cfg, d)['G']}
    (the flexible-building Gf of ASCE 7-22 26.11.5, else G) once per run, before any analysis, because wind_detail can
    run a modal solve. The DDM does the same before its sweeps and hands the value to every worker, so the GMNIA roof
    suction is the member design's. None when the package has no wind or the factor cannot be resolved (the HR
    static model then uses cfg['wind']['G'], as before)."""
    if not cfg.get("wind"):
        return None
    if cfg.get("_wind_G"):
        return dict(cfg["_wind_G"])
    try:
        import engine3d as E
        if not hasattr(E, "wind_detail"):
            return None
        return {d: float(E.wind_detail(cfg, d)["G"]) for d in ("X", "Y")}
    except Exception:                                                 # noqa: BLE001 -- as demand_envelope: keep G
        return None


def stand_in_members(calc):
    """Member records whose section is an analysis stand-in for something the model does not represent, e.g. the
    current HR STMF design 'STMF truss X, 6 ft deep (analysis stand-in W44X230)': the elastic analysis model carries a
    W44 for each truss and the chords / diagonals are designed by hand from its forces. -> [(id, section)]."""
    out = []
    for m in (calc or {}).get("members") or []:
        sec = str(((m or {}).get("inputs") or {}).get("section") or "")
        if re.search(r"stand[\s-]?in", sec, re.I):
            out.append((m.get("id"), sec))
    return out


TORSION_DEFAULT = "both"      # B13: ASCE 7-22 12.8.4.2.2 item 2 (each way), grounded: plan nlfix-ddm-001 q3x

ECL_REASON = ("capacity-limited case (ASCE 7-22 12.4.3.2 Ecl / AISC 341-22 F1.4a OCBF V-beam): the HR engine analyses it "
              "by replacing the yielding braces / links with their expected strengths -- the combination carries no lateral "
              "pattern, so a GMNIA lambda sweep of it would only repeat a gravity case; the GMNIA models the braces and links "
              "explicitly, so their strength limits the rho*E sweeps directly. Not swept (B13).")


def is_capacity_limited(c):
    """B13: an Ecl (12.4.3.2) or OCBF V-beam (AISC 341-22 F1.4a) case of design_pipeline.combos -- by its Case.kind, or by
    its label for plain tuples."""
    kind = getattr(c, "kind", None)
    if kind in ("ecl", "ecl_ocbf"):
        return True
    lab = str(c[0])
    return ("Ecl[" in lab) or ("OCBF V-beam" in lab)


def excluded_cases(cases, include_om0=False):
    """B13: the capacity-limited cases that are never swept, with the reason -> [dict(label, reason)]. Listed only when
    --om0 asked for the overstrength supplement (without it every column-only case is outside the default set anyway)."""
    if not include_om0:
        return []
    return [dict(label=c[0], reason=ECL_REASON) for c in cases if is_capacity_limited(c)]


def prune(cases, policy="default", torsion=TORSION_DEFAULT, include_om0=False):
    """The combination set swept by the DDM (see the module docstring). policy 'all' keeps every case except the
    capacity-limited ones (B13: never swept, see excluded_cases)."""
    if policy == "all":
        return [c for c in cases if not is_capacity_limited(c)]
    keep = []
    for c in cases:
        lab = c[0]
        lat, col_only = c[4], c[5]
        if is_capacity_limited(c):
            continue                                          # B13: never swept (excluded_cases gives the reason)
        if col_only and not include_om0:
            continue
        if not col_only and not lat and not getattr(c, "uplift", None):
            keep.append(c); continue                          # B13: every gravity combination (1.4D, 2a, 3a: Lr / S / R)
        if "W" in lab and ("1.2D" in lab or "0.9D" in lab):
            keep.append(c); continue                          # every wind case (strength + uplift, Cases 1-4)
        if "rhoE" in lab:
            if torsion == "both" or ("t+" if torsion == "plus" else "t-") in lab:
                keep.append(c)
            continue
        if lab.endswith("+E") or "D+E" in lab:
            keep.append(c); continue                          # portal seismic labels "(1.2+0.2SDS)D+E"
        if col_only and include_om0:
            keep.append(c)                                    # Omega0 [col] cases (seismic supplement)
    return keep


def torsion_note(torsion):
    """B13 disclosure: which accidental-torsion signs of the rho*E cases were swept."""
    if torsion == "both":
        return ("rho*E cases swept with BOTH accidental-torsion signs (t+ and t-): ASCE 7-22 12.8.4.2.2 item 2 displaces the "
                "centre of mass each way (grounded: plan nlfix-ddm-001 q3x)")
    return ("rho*E cases swept with the accidental-torsion sign t%s ONLY (--torsion %s): the opposite sign that ASCE 7-22 "
            "12.8.4.2.2 item 2 also requires was NOT analysed -- a reduced set, not a selection of the governing sign"
            % ("+" if torsion == "plus" else "-", torsion))


def lateral_direction(lat):
    """Dominant lateral direction and sign of a combination: ('X'|'Y'|None, +1|-1)."""
    fx = sum(v[0] for v in lat.values()); fy = sum(v[1] for v in lat.values())
    if abs(fx) < 1e-9 and abs(fy) < 1e-9:
        return None, 0
    if abs(fx) >= abs(fy):
        return "X", (1 if fx > 0 else -1)
    return "Y", (1 if fy > 0 else -1)


def present_sets(nm):
    pres = {}
    for t in nm.nodes:
        if t % 100000 == 99999:
            continue
        i, j, k = decode_tag(t)
        pres.setdefault(k, set()).add((i, j))
    return pres


def _bays_adjacent(present_k, i, j, dirn):
    n = 0
    if dirn == "X":
        for jj in (j - 1, j):
            if all(c in present_k for c in ((i, jj), (i + 1, jj), (i, jj + 1), (i + 1, jj + 1))): n += 1
    else:
        for ii in (i - 1, i):
            if all(c in present_k for c in ((ii, j), (ii + 1, j), (ii, j + 1), (ii + 1, j + 1))): n += 1
    return n


def hr_gravity_geometry(cfg):
    """NL-R2-03: the HR static model's load-path geometry -- parent grid spans, framed bays with roof flags,
    modelled infill beams and the per-bay distribution mode (static_model.bay_modes: two-way / one-way with the
    declared deck span and infill lines / default). Builds the static model in OpenSees (wipes the domain), so call
    it BEFORE the GMNIA build. Raises when the HR engine is not importable or the cfg cannot be built."""
    import static_model as SM
    model = SM.build_static(cfg, "Linear", 1)
    return dict(model=model, modes=SM.bay_modes(cfg, model))


def hr_member_location(geo, nm, member):
    """Where a DDM beam member sits in the HR load path: ('span', (k, dir, i, j), sA, sB, Lp) on a parent grid
    span, ('infill', etag, sA, sB, L) for a modelled infill beam, or None (sloped / off-level: no floor load,
    as in HR). sA / sB are the positions of member.n1 / n2 along the span (in)."""
    import static_model as SM
    M = geo["model"]
    if member.n1 not in nm.nodes or member.n2 not in nm.nodes:
        return None
    (x1, y1, z1), (x2, y2, z2) = nm.nodes[member.n1], nm.nodes[member.n2]
    k = SM._level_of(z1, M["z"])
    if k is None or k == 0 or k != SM._level_of(z2, M["z"]):
        return None
    for key, sp in M["spans"].get(k, {}).items():
        sa = SM._on_span(x1, y1, sp)
        if sa is None:
            continue
        sb = SM._on_span(x2, y2, sp)
        if sb is None or abs(sb - sa) < 1e-6:
            continue
        return ("span", (k,) + key, sa, sb, sp[6])
    tol = SM._TOL
    for (kk, _i, _j), lst in M["infill"].items():
        if kk != k:
            continue
        for (_run, _u, bm) in lst:
            A, B = bm["xyzA"], bm["xyzB"]
            near = lambda p, x, y: abs(p[0] - x) <= tol and abs(p[1] - y) <= tol
            Lb = bm["L"]
            if near(A, x1, y1) and near(B, x2, y2):
                return ("infill", bm["etag"], 0.0, Lb, Lb)
            if near(B, x1, y1) and near(A, x2, y2):
                return ("infill", bm["etag"], Lb, 0.0, Lb)
    return None


def roof_uplift_pressures(cfg, model, uplift):
    """NL-R2-L3 (disclosure): the MWFRS roof pressure (psf, negative = upward) the HR engine adds to each roof bay of
    a "(roof uplift)" case -- p = qh (G Cp - GCpi), ASCE 7-22 Eq. 27.3-1 with the roof Cp of Fig. 27.3-1 at the bay
    centre's distance from the windward edge -- computed with the HR functions (static_model._wind_qh / _roof_cp) the
    same way static_model._case_pieces does. -> (qh_psf, {(k, i, j): p_psf}).
    uplift = (dirn, sgn[, scale]): the current HR engine adds the ASCE 7-22 Fig. 27.3-8 wind load Cases 2-4, whose
    roof suction is scaled by 0.75 / 0.563 (the returned qh carries that scale), and takes G from cfg['_wind_G'] (the
    flexible-building Gf of 26.11.5 per direction, resolved by static_model.demand_envelope) where present."""
    import static_model as SM
    qh, h = SM._wind_qh(cfg)
    dirn, sgn = uplift[0], uplift[1]
    qh *= float(uplift[2]) if len(uplift) > 2 else 1.0
    w = cfg.get("wind") or {}
    GCpi = float(w.get("GCpi", 0.18))
    G = (cfg.get("_wind_G") or {}).get(dirn)
    if G is None:
        G = float(w.get("G", 0.85))
    pts = [c for t, c in model["coord"].items() if t < SM._SUB0]
    q = 0 if dirn == "X" else 1
    lo, hi = min(c[q] for c in pts), max(c[q] for c in pts)
    out = {}
    for (k, i, j), b in model["bays"].items():
        if not b["roof"]:
            continue
        cen = (b["x0"] + 0.5 * b["dx"]) if dirn == "X" else (b["y0"] + 0.5 * b["dy"])
        dist = ((cen - lo) if sgn > 0 else (hi - cen)) / 12.0
        out[(k, i, j)] = qh * (G * SM._roof_cp(cfg, dist, h, (hi - lo) / 12.0) - GCpi)
    return qh, out


def beam_udl(cfg, nm, pres, member, seg_index, nseg, fD, fL, fLr, s_frac=None):
    """kip/in on sub-element seg_index (0..nseg-1) of a grid beam -- LEGACY two-way 45-degree tributary, used only
    when hr_gravity_geometry is unavailable (NL-R2-03: it ignores one-way decks / infill and overloads such beams).
    s_frac (F5, integration 2026-12): the element's mid-point as a fraction of the member length; when given it replaces
    the equal-division position from seg_index / nseg (rigid end stubs and unequal fibre segments)."""
    from . import portal_adapter as PA
    if PA.is_portal(cfg):
        return PA.portal_beam_udl(cfg, nm, member, seg_index, nseg, fD, fL, fLr)
    i, j, k = decode_tag(member.n1)
    NF = len(cfg["heights"])
    if not (1 <= k <= NF):
        return 0.0
    roof = (k == NF)
    extra = cfg.get("extra_mass_floors", {})
    byD = cfg.get("D_by_level") or {}
    pD = (byD.get(k) if k in byD else (cfg["D_roof"] if roof else cfg["D_floor"])) + extra.get(k, 0.0)
    byL = cfg.get("L_by_level") or {}
    pL = 0.0 if roof else (byL.get(k) if k in byL else cfg["L_floor"])
    pLr = (cfg.get("snow") or 20.0) if roof else 0.0
    p = fD * pD + fL * pL + fLr * pLr
    nb = _bays_adjacent(pres.get(k, set()), i, j, member.dirn)
    SX, SY = cfg["SX"], cfg["SY"]
    other = SY if member.dirn == "X" else SX
    wcap = other / 2.0
    th = cfg["heights"][k - 1] / 12.0
    th = th / 2.0 if roof else th
    clad = cfg.get("clad", 0.0)
    wclad = fD * clad * th / 12000.0 if (clad and nb == 1) else 0.0
    x1, y1, _ = nm.nodes[member.n1]; x2, y2, _ = nm.nodes[member.n2]
    L = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
    if s_frac is not None:
        smid = L * min(max(float(s_frac), 0.0), 1.0)
    else:
        s0 = L * seg_index / nseg; s1 = L * (seg_index + 1) / nseg; smid = 0.5 * (s0 + s1)
    width_in = min(smid, L - smid, wcap)
    return nb * p * (width_in / 12.0) / 12000.0 + wclad


def combo_summary(c):
    label, fD, fL, fLr, lat, col_only = c
    d, s = lateral_direction(lat)
    V = sum(abs(v[0]) + abs(v[1]) for v in lat.values())
    return dict(label=label, fD=fD, fL=fL, fLr=fLr, lateral_dir=d, sign=s, base_shear_kip=round(V, 1),
                col_only=col_only, kind=("gravity" if d is None else ("wind" if "W" in label else "seismic")))
