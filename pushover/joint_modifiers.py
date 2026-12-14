"""joint_modifiers.py -- RF-22: AISC 342-22 C5.4a.1.a.1 modifiers per FR hinge end, from the package joints.

AISC 342-22 C5.4a.1.a.2 (nonlinear procedures; grounded plan rf-c3-SNL-001 q5, PDF reading pdf 108, printed 76):
the Table C5.5 deformations are modified by the conditions of C5.4a.1.a.1 (a), (b), (c) and (d), and "The
modifications shall be cumulative" (no 1.0 floor in the nonlinear clause). The conditions belong to a JOINT (a, b) or
to a beam span (d), so one beam section can frame into joints that meet a condition and joints that do not (typically
one-sided and two-sided panel zones). Before RF-22 a modifier could target a section only, so a job file had to apply
the reduction to every FR hinge of the section.

This module computes, for every FR beam end (beam end not released about the major axis, framing into a column):

  (a) continuity plates, Eqs. C5-15 to C5-19 (grounded rf-c3-SNL-001 q5, rf-c3-SNL-002 q3, pdf 106): met if
      (i) tcf >= bbf/5.2, or (ii) bbf/7 <= tcf < bbf/5.2 and t >= tbf/2, or (iii) tcf < bbf/7 and t > tbf;
      else x0.8. tcf = column flange thickness, bbf / tbf = beam flange width / thickness, t = continuity-plate
      thickness from HR's capacity_design.continuity_plates.by_joint (matched like the panel-zone doublers).
  (b) panel zone, Eq. C5-20: met if 0.6 <= VPZ/Vye <= 0.9, else x0.8 (grounded rf-c3-SNL-001 q5/q6/q7/q8).
      VPZ by Eq. C5-21 (PDF reading of the rendered page, pdf 106-107):
          VPZ = (sum My(beam) / db) (LCL / (LCL - dc)) ((havg - db) / havg)
      My(beam) = S Fye of each FR beam framing into the panel zone about the same axis (My at the column face);
      db = the mean depth of those beams; dc = column depth; havg = mean storey height of the columns above and
      below. LCL: AISC 342-22 does not define it for C5-21 (rf-c3-SNL-002 q1); the Symbols-list entry of Chapter C5
      (C5.2a.2, "centerline length of the beam taken between joints") is used -- an INTERPRETIVE STEP, disclosed; with
      two beams the mean of their centre-line spans.
      Vye by C4.3a -> AISC 360-22 J10.6(a) with Fye for Fy, PUF for alpha Pr and tp for tw (q7/q8):
          Vye = 0.60 Fye dc tp                      for PUF <= 0.4 Pye
          Vye = 0.60 Fye dc tp (1.4 - PUF / Pye)    for PUF >  0.4 Pye
      tp = column web + HR doubler plates (rf-c3-SNL-002 q4); PUF = the gravity axial force of the column below the
      joint (the model's P_G) -- the panel zone at the seismic peak is not known when the hinge is built.
  (c) beam slenderness -- unchanged: applied per section by pushover.hinge_models.beam_hinge (ductility class).
  (d) Lcf/db < 8: x 0.5^((8 - Lcf/db)/3), Lcf = clear span between column flanges (rf-c3-SNL-002 q2): the centre-line
      span less half the column dimension along the beam at each end (d/2 for a flange connection, tw/2 for a web
      connection).

Settings (hinge_params beam_flexure):
  joint_modifiers  "computed" (default, RF-22) | "section" (the earlier behaviour: only the file's modifiers).
  modifiers[]      each entry may carry "condition" ("a" | "b" | "c" | "d"; read from a "C5.4a.1.a.1(x)" citation in
                   "why" when absent) and may target "sections", "elements" (beam tags, optional "end": "i" | "j"),
                   "joints" / "end_nodes" (node tags). With "computed", a file modifier of condition a, b or d is
                   REPLACED at every end where the joint data give the computed value, and used only where they do not
                   (the fallback). Where neither exists for (a) or (b) the conservative x0.8 is applied. Every end records
                   which source it used (HingeSpec flags and the per-end table of plan()).
"""
from __future__ import annotations

import math
import re

COND_RE = re.compile(r"C5\.4a\.1\.a\.1\s*\(\s*([a-d])\s*\)", re.I)
FALLBACK_FACTOR = 0.8
GROUNDED = ("AISC 342-22 C5.4a.1.a.1 (a)-(d) / C5.4a.1.a.2 (plans rf-c3-SNL-001 q5-q8, rf-c3-SNL-002 q1-q4; PDF readings "
            "pdf 85, 106-108)")
LCL_NOTE = ("LCL: not defined for Eq. C5-21 in AISC 342-22 (rf-c3-SNL-002 q1); the Chapter C5 Symbols entry (C5.2a.2, "
            "centre-line length of the beam between joints) is used -- interpretive step")


def condition_of(mod):
    """'a' | 'b' | 'c' | 'd' | None for one file modifier."""
    c = str(mod.get("condition") or "").strip().lower()
    if c in ("a", "b", "c", "d"):
        return c
    m = COND_RE.search(str(mod.get("why") or ""))
    return m.group(1).lower() if m else None


def mode(prm):
    bp = (prm or {}).get("beam_flexure") or {}
    if bp.get("mode") != "fr_connection":
        return "off"
    v = str(bp.get("joint_modifiers", "computed")).strip().lower()
    if v not in ("computed", "section"):
        raise ValueError("beam_flexure.joint_modifiers must be 'computed' or 'section', not %r" % v)
    return v


def targets(mod, section, tag=None, end=None, node=None):
    """True when the file modifier applies to this hinge end (all given filters must match)."""
    if mod.get("sections") and str(section).strip().upper() not in [str(x).strip().upper() for x in mod["sections"]]:
        return False
    if mod.get("elements") is not None:
        if tag is None or int(tag) not in [int(x) for x in mod["elements"]]:
            return False
        e = str(mod.get("end") or "").strip().lower()
        if e in ("i", "j") and end is not None and e != {1: "i", 2: "j"}.get(int(end)):
            return False
    nodes = mod.get("joints") if mod.get("joints") is not None else mod.get("end_nodes")
    if nodes is not None and (node is None or int(node) not in [int(x) for x in nodes]):
        return False
    return True


# --------------------------------------------------------------------------- HR joint records
def continuity_records(pkg):
    """HR capacity_design.continuity_plates.by_joint normalised to [{level, column, beams, t_in, label}]."""
    from . import package_reader as PR
    cp = ((getattr(pkg, "calc", None) or {}).get("capacity_design") or {}).get("continuity_plates") or {}
    out = []
    for j in cp.get("by_joint") or []:
        if not isinstance(j, dict):
            continue
        t = j.get("continuity_plates_in", j.get("t_in", j.get("thickness_in")))
        try:
            t = float(t or 0.0)
        except (TypeError, ValueError):
            continue
        label = str(j.get("joint") or "")
        lvl = j.get("level")
        if lvl is None:
            mo = re.search(r"\b(?:L|level|floor|storey|story)\s*-?\s*(\d+)\b", label, re.I)
            lvl = int(mo.group(1)) if mo else None
        col = PR._norm_sec(j.get("column")) or None
        beams = []
        for mo in re.finditer(r"(?:(\d+)\s*[x×]\s*)?(W\d+(?:\.\d+)?X\d+(?:\.\d+)?)", str(j.get("beams") or ""), re.I):
            beams += [PR._norm_sec(mo.group(2))] * int(mo.group(1) or 1)
        if col is None or not beams:                    # "L1 interior joint, column W14X730, beams W36X302 + W36X302"
            mc = re.search(r"column\s+(W\d+X[\d.]+)", label, re.I)
            mb = re.search(r"beams?\s+(.+)$", label, re.I)
            if mc:
                col = col or PR._norm_sec(mc.group(1))
            if mb and not beams:
                beams = [PR._norm_sec(s) for s in PR._shapes_in(mb.group(1))]
        out.append(dict(level=int(lvl) if lvl is not None else None, column=col, beams=beams, doubler_in=t, label=label))
    return out


def _pz_records(pkg):
    """HR panel_zone.by_joint doublers (package_reader.pz_doublers; RF-22 fixed its reading of the
    'column W14X730, beams W36X302 + W36X302' label form, which had swapped the column and the beams)."""
    from . import package_reader as PR
    return PR.pz_doublers(pkg)


# --------------------------------------------------------------------------- per-end computation
def _col_dim_along(pkg, col_e, beam_dof):
    """Half the column dimension along the beam (d/2 for a flange connection, tw/2 for a web connection)."""
    from . import nonlinear_model as NM, sections_db as SDB
    sec = pkg.schedule.get(col_e["tag"], {}).get("section")
    p = SDB.props(sec)
    flange = NM.strong_rot_dof(pkg, col_e, "col") == beam_dof
    return (p["d"] / 2.0) if flange else (p["tw"] / 2.0), flange


def plan(pkg, prm, PG=None):
    """{(beam tag, end 1|2): dict(factor, computed={cond: dict(factor, met, value, basis)}, conditions=set of the
    conditions computed here, node, text)} for every FR beam end. Empty when joint_modifiers != 'computed'."""
    if mode(prm) != "computed":
        return {}
    cache = getattr(pkg, "_rf22_plan", None)
    key = (id(PG), str(((prm or {}).get("beam_flexure") or {}).get("joint_modifiers", "computed")))
    if cache is not None and cache[0] == key:
        return cache[1]
    from . import nonlinear_model as NM, sections_db as SDB, material_map as MM, package_reader as PR
    m = pkg.model
    lvl_of = {round(z, 3): k for k, z, _ms, _s in NM.levels(pkg)}
    cols_at = {}                                            # node -> {"below": e, "above": e}
    for e in m.elements:
        if "etype" in e or NM.member_kind(pkg, e) != "col" or not pkg.schedule.get(e["tag"], {}).get("section"):
            continue
        lo, hi = (e["n1"], e["n2"]) if m.nodes[e["n1"]][2] <= m.nodes[e["n2"]][2] else (e["n2"], e["n1"])
        cols_at.setdefault(hi, {})["below"] = e
        cols_at.setdefault(lo, {})["above"] = e
    beams_at = {}                                           # (node, dof) -> [(e, end)]
    fr_beams = []
    for e in m.elements:
        if "etype" in e or NM.member_kind(pkg, e) != "beam" or not pkg.schedule.get(e["tag"], {}).get("section"):
            continue
        fi, fj = NM.fr_column_ends(pkg, e)
        if not (fi or fj):
            continue
        dof = NM.strong_rot_dof(pkg, e, "beam")
        fr_beams.append((e, fi, fj, dof))
        for end, on, n in ((1, fi, e["n1"]), (2, fj, e["n2"])):
            if on:
                beams_at.setdefault((n, dof), []).append((e, end))
    from . import hinge_models as HM
    scissors = HM.panel_zone_mode(prm) == "scissors"
    pz_recs = _pz_records(pkg)
    cp_recs = continuity_records(pkg)
    out = {}
    for e, fi, fj, dof in fr_beams:
        sec = pkg.schedule[e["tag"]]["section"]
        pb = SDB.props(sec)
        Fy_b, Ry_b, _ = MM.w_material(prm, sec, e["tag"])
        Fye_b = Fy_b * Ry_b
        L = math.dist(m.nodes[e["n1"]], m.nodes[e["n2"]])
        # (d) per span
        half = []
        for n in (e["n1"], e["n2"]):
            ce = (cols_at.get(n) or {}).get("below") or (cols_at.get(n) or {}).get("above")
            half.append(_col_dim_along(pkg, ce, dof)[0] if ce is not None else 0.0)
        Lcf = L - half[0] - half[1]
        r_d = Lcf / pb["d"]
        f_d = 0.5 ** ((8.0 - r_d) / 3.0) if r_d < 8.0 else 1.0
        for end, on, n in ((1, fi, e["n1"]), (2, fj, e["n2"])):
            if not on:
                continue
            comp = dict(d=dict(factor=f_d, met=r_d >= 8.0, value=r_d,
                               basis="(d) Lcf/db = %.2f (Lcf = %.1f in clear span, db = %.2f in)%s" % (r_d, Lcf, pb["d"], "" if r_d >= 8.0 else
                                     ": x0.5^((8 - %.2f)/3) = %.3f" % (r_d, f_d))))
            cs = cols_at.get(n) or {}
            col = cs.get("below") or cs.get("above")
            flange = col is not None and _col_dim_along(pkg, col, dof)[1]
            if col is None or not flange:
                why = "no column at the joint" if col is None else "beam frames into the column web (weak-axis joint)"
                out[(e["tag"], end)] = dict(node=n, computed=comp, missing={"a": why, "b": why})
                continue
            csec = pkg.schedule[col["tag"]]["section"]
            pc = SDB.props(csec)
            z = m.nodes[n][2]
            level = lvl_of.get(round(z, 3))
            group = beams_at.get((n, dof)) or [(e, end)]
            bsecs = [pkg.schedule[b["tag"]]["section"] for b, _ in group]
            missing = {}
            # (a) continuity plates
            tcf, bbf, tbf = pc["tf"], pb["bf"], pb["tf"]
            if tcf >= bbf / 5.2:
                comp["a"] = dict(factor=1.0, met=True, value=tcf, basis="(a) (i) tcf %.3f >= bbf/5.2 = %.3f in (C5-15)" % (tcf, bbf / 5.2))
            else:
                t, src = PR.doubler_for_joint(cp_recs, level, csec, bsecs)
                if t is None:
                    missing["a"] = "tcf %.3f < bbf/5.2 = %.3f in and %s" % (tcf, bbf / 5.2, src.replace("panel_zone", "continuity_plates"))
                else:
                    ok = (tcf >= bbf / 7.0 and t >= tbf / 2.0) or (tcf < bbf / 7.0 and t > tbf)
                    comp["a"] = dict(factor=1.0 if ok else FALLBACK_FACTOR, met=ok, value=t,
                                     basis="(a) tcf %.3f in, bbf %.3f in, continuity plate t = %.3f in (%s), tbf %.3f in: %s"
                                           % (tcf, bbf, t, src.replace("panel_zone", "continuity_plates"), tbf,
                                              ("(ii) C5-16/C5-17 met" if tcf >= bbf / 7.0 else "(iii) C5-18/C5-19 met") if ok else
                                              "C5-15 to C5-19 not met: x0.8"))
            # (b) panel zone, Eq. C5-21 and C4.3a -- not with an explicit (scissors) panel-zone spring (README_pushover)
            if scissors:
                comp["b"] = dict(factor=1.0, met=None, value=None,
                                 basis="(b) not applied: the panel zone is modelled explicitly (panel_zones.mode = scissors)")
                out[(e["tag"], end)] = dict(node=n, computed=comp, missing=missing, column=csec, level=level)
                continue
            dbl, dsrc = PR.doubler_for_joint(pz_recs, level, csec, bsecs)
            if dbl is None:                                 # HR groups joints: the same column and beams at another level
                dbl, dsrc2 = PR.doubler_for_joint(pz_recs, None, csec, bsecs)
                dsrc = (dsrc2 + " (any level)") if dbl is not None else dsrc
            if dbl is None and pz_recs and all(float(r["doubler_in"] or 0.0) == 0.0 for r in pz_recs):
                dbl, dsrc = 0.0, "no HR panel_zone record for this joint; HR lists no doubler at any joint"
            Fy_c, Ry_c, _ = MM.w_material(prm, csec, col["tag"])
            Fye_c = Fy_c * Ry_c
            tp = pc["tw"] + (dbl or 0.0)
            Pye = pc["A"] * Fye_c
            PUF = max(float((PG or {}).get((cs.get("below") or col)["tag"], 0.0) or 0.0), 0.0)
            Vye = 0.60 * Fye_c * pc["d"] * tp * ((1.4 - PUF / Pye) if PUF > 0.4 * Pye else 1.0)
            sMy, dbs, Ls = 0.0, [], []
            for b, _be in group:
                bs = pkg.schedule[b["tag"]]["section"]; pbb = SDB.props(bs)
                Fy_x, Ry_x, _ = MM.w_material(prm, bs, b["tag"])
                sMy += pbb["Sx"] * Fy_x * Ry_x
                dbs.append(pbb["d"]); Ls.append(math.dist(m.nodes[b["n1"]], m.nodes[b["n2"]]))
            db = sum(dbs) / len(dbs); LCL = sum(Ls) / len(Ls)
            hs = [math.dist(m.nodes[c["n1"]], m.nodes[c["n2"]]) for c in (cs.get("below"), cs.get("above")) if c is not None]
            havg = sum(hs) / len(hs)
            dc = pc["d"]
            if dbl is None:
                missing["b"] = "panel-zone thickness unknown (%s)" % dsrc
            elif LCL <= dc or havg <= db:
                missing["b"] = "Eq. C5-21 not applicable (LCL %.1f <= dc %.1f or havg %.1f <= db %.1f in)" % (LCL, dc, havg, db)
            else:
                VPZ = (sMy / db) * (LCL / (LCL - dc)) * ((havg - db) / havg)
                r = VPZ / Vye
                ok = 0.6 <= r <= 0.9
                comp["b"] = dict(factor=1.0 if ok else FALLBACK_FACTOR, met=ok, value=r,
                                 basis="(b) VPZ/Vye = %.2f (%d-sided joint; VPZ %.0f kip by Eq. C5-21 with sum My %.0f kip-in, db %.2f, "
                                       "LCL %.0f, dc %.2f, havg %.0f in; Vye %.0f kip by C4.3a/J10.6(a), Fye %.1f ksi, tp %.3f in (%s), "
                                       "PUF %.0f kip = P_G)%s"
                                       % (r, len(group), VPZ, sMy, db, LCL, dc, havg, Vye, Fye_c, tp, dsrc, PUF,
                                          "" if ok else ": outside 0.6-0.9, x0.8"))
            out[(e["tag"], end)] = dict(node=n, computed=comp, missing=missing, column=csec, level=level)
    for k, v in out.items():
        v["factor"] = 1.0
        for c in v["computed"].values():
            v["factor"] *= c["factor"]
        v["conditions"] = set(v["computed"])
    try:
        pkg._rf22_plan = (key, out)
    except Exception:                                      # noqa: BLE001
        pass
    return out


def end_terms(prm, section, tag, end, info):
    """(multiplier, flags) of the C5.4a.1.a.1 (a), (b), (d) terms and the targeted file modifiers for one hinge end.
    info = plan()[(tag, end)] or None. Section-level (c) stays in hinge_models.beam_hinge."""
    bp = (prm or {}).get("beam_flexure") or {}
    mods = bp.get("modifiers") or []
    node = (info or {}).get("node")
    computed = (info or {}).get("computed") or {}
    missing = (info or {}).get("missing") or {}
    mult, flags = 1.0, []
    for c in ("a", "b", "d"):
        if c in computed:
            x = computed[c]
            mult *= x["factor"]
            flags.append("RF-22 computed %s -> x%.3f" % (x["basis"], x["factor"]))
            continue
        fm = [mm for mm in mods if condition_of(mm) == c and targets(mm, section, tag, end, node)]
        if fm:
            for mm in fm:
                mult *= float(mm["factor"])
                flags.append("RF-22 fallback (%s): file modifier x%.2f: %s" % (missing.get(c, "joint data not available"), float(mm["factor"]), mm.get("why")))
        elif c in ("a", "b") and c in missing:
            mult *= FALLBACK_FACTOR
            flags.append("RF-22 fallback (%s): (%s) not computable from the joint data and no file modifier -> conservative x%.1f"
                         % (missing[c], c, FALLBACK_FACTOR))
    for mm in mods:                                         # modifiers with no condition (or (c)): applied as targeted
        if condition_of(mm) in ("a", "b", "d"):
            continue
        if targets(mm, section, tag, end, node):
            mult *= float(mm["factor"]); flags.append("modifier x%.2f: %s" % (float(mm["factor"]), mm.get("why")))
    if (computed.get("b") or {}).get("value") is not None:
        flags.append(LCL_NOTE)
    return mult, flags
