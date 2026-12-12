"""RF-19 -- rotation capacity of the gravity-beam shear connections for ASCE 7-22 16.4.1.1 item 4 (per record) and the
16.4.2.3 gravity-system check (suite mean), evaluated by default.

Before RF-19 both checks waited for a user-supplied capacity (ch16 gravity_system.connection_rotation_capacity_rad) and
were reported NOT EVALUATED without it, which stopped the workflow (Ex8). Now the capacity comes from AISC 342-22
Table C5.7 (partially restrained connections, nonlinear procedures), the single-plate shear connection rows with and
without a composite slab. ASCE 41-23 9.2 / 9.3 adopt AISC 342 for steel components without modification, so ASCE 41-23
has no rows of its own. Grounded: plan snl-rf18-19-w1 and retry snl-rf18-19-w1-QFMR1, Table C5.7 at pdf 117-118
(printed 85-86), read from the rendered page because the corpus flattens the table's cells. ASCE 7-22 16.4.2.3 gives no
numeric rotation limit.

The table gives each acceptance value as a linear function of the depth of the bolt group dbg (in.). Footnote [a]: no
value is taken below 0. Each IO / LS / CP value is also capped at g / dmax - 0.02, where g is the gap between the beam
end and the support face and dmax is the larger distance from the bolt-group centre to the top or bottom of the beam
(footnote [d]). The CP value is used (the limit at which the connection can no longer be relied on; it equals the
modelling parameter b in both rows). The demand is the storey drift ratio of the storey below the beam level (the B20
measure), a total rotation compared with a plastic-rotation limit -- conservative by the elastic part.

Precedence for each gravity beam (released at both ends):
  1. a user value, ch16 gravity_system.connection_rotation_capacity_rad (one number for every beam);
  2. design/calc_package.json gravity_connection_geometry (schema steltic.gravity_conn/1, written by HR Steel):
     by_element[<beam tag>] end_i / end_j (the governing end), then by_group[<beam section>];
  3. the disclosed conservative default: dbg = beam depth d, dmax = d / 2, g = 0.5 in, the row with a composite slab.
The contract with HR Steel is agreed (2026-12-12); until HR exports the block the default applies and is listed as an
open item. A connection type other than single_plate is reported not evaluated (no Table C5.7 shear-tab row).

This module runs after the records are saved (16.4 acceptance) and is in code_fingerprint.POST_ONLY.
"""
from __future__ import annotations

SCHEMA = "steltic.gravity_conn/1"
GROUNDED = ("AISC 342-22 Table C5.7, single-plate shear connection rows (plan snl-rf18-19-w1 / QFMR1, pdf 117-118, "
            "printed 85-86); ASCE 41-23 9.2 / 9.3 (no modification)")
# Table C5.7 shear-connection rows, acceptance values (plastic rotation, rad) = c0 - c1 * dbg (dbg in in.)
C5_7 = {
    True: {"IO": (0.014, 0.00010), "LS": (0.1125, 0.0027), "CP": (0.15, 0.0036)},       # with composite slab
    False: {"IO": (0.075, 0.0018), "LS": (0.1125, 0.0027), "CP": (0.15, 0.0036)},      # without composite slab
}
GAP_OFFSET = 0.02                       # footnote [d]: each value <= g / dmax - 0.02
PERF = "CP"
DEFAULT_GEOMETRY = dict(dbg="d", dmax="d/2", gap_in=0.5, composite_slab=True)
DEFAULT_TEXT = ("RF-19 disclosed conservative default (no HR gravity_connection_geometry export): dbg = beam depth d, "
                "dmax = d/2, g = 0.5 in, Table C5.7 row with a composite slab")


def limit(composite_slab, dbg, dmax, gap, perf=PERF):
    """Table C5.7 acceptance rotation (rad) of a single-plate shear connection; None when the geometry is incomplete."""
    if dbg is None:
        return None
    c0, c1 = C5_7[bool(composite_slab)][perf]
    v = max(c0 - c1 * float(dbg), 0.0)                              # footnote [a]
    if gap is not None and dmax:
        v = min(v, float(gap) / float(dmax) - GAP_OFFSET)           # footnote [d]
    return max(v, 0.0)


def _end_limit(end, perf):
    if not isinstance(end, dict):
        return None, "no geometry"
    t = str(end.get("type") or "single_plate")
    if t != "single_plate":
        return None, "connection type %r: no Table C5.7 shear-tab row, not evaluated" % t
    dbg = end.get("dbg_in")
    if dbg is None and end.get("n_bolts") is not None and end.get("bolt_pitch_in") is not None:
        dbg = (float(end["n_bolts"]) - 1.0) * float(end["bolt_pitch_in"])
    d1, d2 = end.get("d1_in"), end.get("d2_in")
    dmax = max(float(d1), float(d2)) if (d1 is not None and d2 is not None) else end.get("dmax_in")
    lim = limit(end.get("composite_slab", True), dbg, dmax, end.get("gap_in"), perf)
    if lim is None:
        return None, "incomplete geometry (dbg missing)"
    return lim, ("dbg %.2f in, dmax %s in, g %s in, %s slab" % (float(dbg), ("%.2f" % float(dmax)) if dmax else "n/a",
                                                                   end.get("gap_in"), "with" if end.get("composite_slab", True) else "without"))


def _depth(section):
    try:
        from pushover import sections_db as SDB
        return float(SDB.props(section)["d"])
    except Exception:                                               # noqa: BLE001 -- unknown section
        return None


def beam_capacities(pkg, beams, ch16, perf=PERF):
    """{tag: dict(cap, source, basis, default_used)} for the gravity beams `beams` ({tag: z}). cap None = not evaluable."""
    gs = (ch16 or {}).get("gravity_system") or {}
    user = gs.get("connection_rotation_capacity_rad")
    calc = getattr(pkg, "calc", None) or {}
    exp = calc.get("gravity_connection_geometry") if isinstance(calc.get("gravity_connection_geometry"), dict) else None
    if exp is not None and exp.get("schema") not in (None, SCHEMA):
        exp = None
    sched = getattr(pkg, "schedule", None) or {}
    out = {}
    for tag in beams:
        sec = (sched.get(tag) or {}).get("section")
        if user:
            out[tag] = dict(cap=float(user), source="user", basis="gravity_system.connection_rotation_capacity_rad (user value)",
                            default_used=False, section=sec)
            continue
        el = ((exp or {}).get("by_element") or {}).get(str(tag)) if exp else None
        if el is not None:
            ends = [el.get("end_i"), el.get("end_j")] if (el.get("end_i") or el.get("end_j")) else [el]
            lims = [_end_limit(e, perf) for e in ends if e is not None]
            ok = [x for x in lims if x[0] is not None]
            if ok:
                lim, why = min(ok, key=lambda x: x[0])
                dflt = sorted({str(f) for e in ends if isinstance(e, dict) for f in (e.get("default_used") or [])})
                out[tag] = dict(cap=lim, source="HR export by_element", basis="Table C5.7 %s: %s" % (perf, why),
                                default_used=False, hr_defaults=dflt, section=sec)
            else:
                out[tag] = dict(cap=None, source="HR export by_element", basis="; ".join(x[1] for x in lims) or "no end geometry",
                                default_used=False, section=sec)
            continue
        grp = ((exp or {}).get("by_group") or {}).get(sec) if (exp and sec) else None
        if grp is not None:
            lim, why = _end_limit(grp, perf)
            out[tag] = dict(cap=lim, source="HR export by_group %s" % sec, basis=("Table C5.7 %s: %s" % (perf, why)) if lim is not None else why,
                            default_used=False, hr_defaults=sorted(str(f) for f in (grp.get("default_used") or [])),
                            records=grp.get("connection_ids") or grp.get("records"), section=sec)
            continue
        d = _depth(sec) if sec else None
        if d is None:
            out[tag] = dict(cap=None, source="default", basis="beam depth unknown (section %r): not evaluated" % sec,
                            default_used=True, section=sec)
            continue
        lim = limit(DEFAULT_GEOMETRY["composite_slab"], d, d / 2.0, DEFAULT_GEOMETRY["gap_in"], perf)
        out[tag] = dict(cap=lim, source="default", basis="Table C5.7 %s with dbg = d = %.2f in, dmax = d/2, g = 0.5 in, with slab" % (perf, d),
                        default_used=True, section=sec)
    return out


def storey_capacities(caps, beams, zs):
    """{storey index: dict(cap = the smallest beam capacity of the storey, n_beams, n_not_evaluable, sources, default_used)}."""
    out = {}
    for t, z in beams.items():
        if not zs:
            break
        i = min(range(len(zs)), key=lambda j: abs(zs[j] - z))
        c = caps.get(t) or {}
        s = out.setdefault(i, dict(cap=None, n_beams=0, n_not_evaluable=0, sources=set(), default_used=False, governing=None))
        s["n_beams"] += 1
        s["sources"].add(c.get("source") or "?")
        s["default_used"] = s["default_used"] or bool(c.get("default_used"))
        if c.get("cap") is None:
            s["n_not_evaluable"] += 1
        elif s["cap"] is None or c["cap"] < s["cap"]:
            s["cap"], s["governing"] = c["cap"], "%s %s: %s" % (c.get("section"), t, c.get("basis"))
    for s in out.values():
        s["sources"] = sorted(s["sources"])
    return out
