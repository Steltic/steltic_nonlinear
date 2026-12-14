"""RF-6: the redesign-target list of an NLRHA verdict, for the hand-off back to HR Steel.

Every failing ASCE 7-22 16.4.1.1 item and every failing suite check becomes a list of targets with its location, the
largest demand-to-capacity value, the governing record and the number of records (record x mass placement) concerned:

  item 1  records that failed to converge (numerical or dynamic instability; read with the report)
  item 2  elements deformed beyond the valid modelling range b, grouped by member kind, section, frame line and storey
          (max theta_p / b, or Delta / b for braces)
  item 3  force-controlled actions above their capacity in a record (Critical / Ordinary), grouped by kind, section and
          storey (max D/C, at 2 decimals for display, from the complete per-record list -- not the 3-line display list)
  item 4  gravity-beam connection rotation above capacity, by storey
  item 5  record peak storey drift above 150 % of the mean limit, by storey and direction
  item 6  record residual storey drift above the item-6 limit, by storey
  suite   16.4 suite statistics over 1.00 (B29 basis): mean storey drift / limit, deformation-controlled groups (CP and
          valid range), force-controlled columns and EBF braces (16.4.2.1), the 16.4.2.3 gravity-system check, the
          residual-drift check (> 240 ft), and the 16.2 suite conditions (scaling floor, orientation, near-fault).

The list reads the evaluation (acceptance.evaluate) and the slim record results; it changes no number and no verdict.
"""
from __future__ import annotations

import re

import numpy as np

SCHEMA = "snl.nlrha.redesign_targets/1"
_LEVEL_TOL_IN = 1.0


def _r2(x):
    try:
        return round(float(x), 2)
    except (TypeError, ValueError):
        return None


class Geometry:
    """Element locations: storey (1-based) and frame line from the package model."""

    def __init__(self, pkg, heights):
        self.nodes = getattr(getattr(pkg, "model", None), "nodes", None) or {}
        self.eles = {e["tag"]: e for e in (getattr(getattr(pkg, "model", None), "elements", None) or [])}
        self.schedule = getattr(pkg, "schedule", None) or {}
        self.levels = [0.0] + [float(x) for x in np.cumsum(heights or [])]

    def storey_of_z(self, z_lo, z_hi=None):
        """Storey whose span contains the element: the highest level at or below z_lo (+tol) is its floor."""
        if z_hi is not None and z_hi < z_lo:
            z_lo, z_hi = z_hi, z_lo
        k = max((i for i, zl in enumerate(self.levels[:-1]) if zl <= z_lo + _LEVEL_TOL_IN), default=0)
        if z_hi is not None and abs(z_hi - z_lo) < _LEVEL_TOL_IN:          # horizontal member: storey below its level
            k = max((i for i, zl in enumerate(self.levels) if zl <= z_lo + _LEVEL_TOL_IN), default=1) - 1
        return k + 1

    def storey_of_top(self, z_top):
        """Storey whose top level is z_top (braces and beams recorded by their upper elevation)."""
        j = min(range(len(self.levels)), key=lambda i: abs(self.levels[i] - z_top)) if self.levels else 0
        return max(1, j)

    def where(self, ele):
        e = self.eles.get(int(ele)) if ele is not None else None
        if not e or e.get("n1") not in self.nodes or e.get("n2") not in self.nodes:
            return dict(ele=(int(ele) if ele is not None else None), line=None, storey=None)
        a, b = self.nodes[e["n1"]], self.nodes[e["n2"]]
        dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
        if dx < 1e-6 and dy < 1e-6:
            line = "column line X=%.1f ft, Y=%.1f ft" % (a[0] / 12, a[1] / 12)
        elif dy < 1e-6:
            line = "X-direction line Y=%.1f ft" % (a[1] / 12)
        elif dx < 1e-6:
            line = "Y-direction line X=%.1f ft" % (a[0] / 12)
        else:
            line = "skew line (%.1f, %.1f)-(%.1f, %.1f) ft" % (a[0] / 12, a[1] / 12, b[0] / 12, b[1] / 12)
        span = None
        if dy < 1e-6 and dx > 1e-6:
            span = "X %.1f-%.1f ft" % (min(a[0], b[0]) / 12, max(a[0], b[0]) / 12)
        elif dx < 1e-6 and dy > 1e-6:
            span = "Y %.1f-%.1f ft" % (min(a[1], b[1]) / 12, max(a[1], b[1]) / 12)
        z_lo, z_hi = min(a[2], b[2]), max(a[2], b[2])
        return dict(ele=int(ele), line=line, span=span, z_lo_in=z_lo, z_hi_in=z_hi,
                    storey=(self.storey_of_top(z_hi) if z_hi - z_lo > _LEVEL_TOL_IN else self.storey_of_top(z_hi)),
                    section=(self.schedule.get(int(ele), {}) or {}).get("section"),
                    member=(self.schedule.get(int(ele), {}) or {}).get("member"))


def _rec_label(p):
    return p.get("label") or str(p.get("record"))


class _Groups:
    """Accumulates (key) -> worst value, governing record / placement, record set, element set."""

    def __init__(self):
        self.g = {}

    def add(self, key, base, value, rec, label, placement, elements=(), extra=None):
        row = self.g.get(key)
        if row is None:
            row = self.g[key] = dict(base, max=None, governing_record=None, governing_label=None, governing_placement=None,
                                     _recs=set(), _rp=set(), _eles=set())
        if value is not None and (row["max"] is None or value > row["max"]):
            row.update(max=float(value), governing_record=rec, governing_label=label, governing_placement=placement)
            if extra:
                row.update(extra)
        row["_recs"].add(str(rec)); row["_rp"].add((str(rec), placement)); row["_eles"].update(e for e in elements if e is not None)

    def rows(self, value_key):
        out = []
        for row in self.g.values():
            r = {k: v for k, v in row.items() if not k.startswith("_")}
            r[value_key] = r.pop("max")
            r[value_key + "_2dp"] = _r2(r[value_key])
            r["n_records"] = len(row["_recs"])
            r["n_record_placements"] = len(row["_rp"])
            r["elements"] = sorted(row["_eles"])
            r["n_elements"] = len(row["_eles"])
            out.append(r)
        return out


_RX_STOREY = re.compile(r"storey (\d+)")


def targets(runs, pkg, hits_of=None):
    """Redesign targets over the evaluated suites of every mass placement.
    runs: [(placement, acc, results)] -- acc from acceptance.evaluate (it carries '_fc_record_hits', the complete
    per-record item-3 list), results the (slim) record results of that placement. Groups are shared over the
    placements: n_records counts distinct records, n_record_placements the (record, placement) pairs."""
    first_res = next((res for _, _, res in runs if res), [])
    heights = next((r["heights"] for r in first_res if r.get("heights")), None)
    if heights is None:
        hn = (runs[0][1] if runs else {}).get("hn_in")
        heights = [hn] if hn else []
    geo = Geometry(pkg, heights)
    out = dict(item1=[], item2=[], item3=[], item4=[], item5=[], item6=[], suite=[])
    g2, g3, g4, g5, g6 = _Groups(), _Groups(), _Groups(), _Groups(), _Groups()
    for placement, acc, results in runs:
        per = acc.get("per_record") or []
        by_rec = {str(r.get("record")): r for r in results}
        lim = acc.get("limits") or {}
        # ---- item 1
        for p in per:
            if p.get("status") == "nonconvergence":
                out["item1"].append(dict(record=p.get("record"), label=_rec_label(p), placement=placement, reason=p.get("reason")))
        # ---- item 2 (beyond b), from the record results: the same test as acceptance._evaluate_core
        for p in per:
            r = by_rec.get(str(p.get("record")))
            if not r or p.get("status") not in ("completed", "incomplete", "collapse") or not r.get("peak_def"):
                continue
            for t, v in r["peak_def"].items():
                s = r["specs"][t]; meta = r["hinges_meta"][t]
                pp, nn = r["signed_def"][t]
                if meta["kind"] == "brace":
                    if not ((-nn) > s.b_c or pp > s.b_t):
                        continue
                    ratio = max(((-nn) / s.b_c) if s.b_c else float("inf"), (pp / s.b_t) if s.b_t else float("inf"))
                else:
                    if not v > s.b_pl:
                        continue
                    ratio = (v / s.b_pl) if s.b_pl else float("inf")
                w = geo.where(meta.get("ele"))
                storey = w.get("storey") or geo.storey_of_top(float(meta.get("z") or 0.0))
                key = (meta["kind"], meta.get("section"), w.get("line"), w.get("span"), storey, meta.get("axis"))
                g2.add(key, dict(kind=meta["kind"], section=meta.get("section"), line=w.get("line"), span=w.get("span"), storey=storey,
                                 **({"axis": meta["axis"]} if meta.get("axis") else {})),
                       ratio, p.get("record"), _rec_label(p), placement, elements=[meta.get("ele")])
        # ---- item 3 (force-controlled, the complete per-record list)
        hits = (hits_of or {}).get(placement) if hits_of else acc.get("_fc_record_hits")
        for rec, hl in (hits or {}).items():
            p = next((x for x in per if str(x.get("record")) == str(rec)), {"record": rec})
            for h in hl or []:
                elements = list(h.get("elements") or ([h["ele"]] if h.get("ele") is not None else []))
                if h.get("kind") == "column":
                    storey = geo.where(h.get("ele")).get("storey") if h.get("ele") is not None else None
                    if storey is None:
                        storey = geo.storey_of_z(float(h.get("z_in") or 0.0))
                else:
                    storey = geo.storey_of_top(float(h.get("z_in") or 0.0))
                key = (h.get("kind"), h.get("section"), storey, h.get("cls"))
                g3.add(key, dict(kind=h.get("kind"), section=h.get("section"), storey=storey, action_class=h.get("cls"), z_in=h.get("z_in")),
                       h.get("DC"), p.get("record"), _rec_label(p), placement, elements=elements)
        # ---- items 4 / 5 / 6 (storeys)
        lim_u = lim.get("unacceptable_peak"); by_dir = lim.get("by_dir")
        for p in per:
            r = by_rec.get(str(p.get("record")))
            flags = p.get("flags") or []
            for f in flags:
                if "(16.4.1.1 item 4)" in f:
                    m = _RX_STOREY.search(f)
                    try:
                        val = float(f.split(" rad")[0].split()[-1])
                    except (ValueError, IndexError):
                        val = None
                    st = int(m.group(1)) if m else None
                    g4.add((st,), dict(storey=st), val, p.get("record"), _rec_label(p), placement)
            if any("150% of mean limit" in f for f in flags) and r and r.get("peak_story_drift") is not None:
                pk = np.asarray(r["peak_story_drift"], float).reshape(len(r["peak_story_drift"]), -1)
                for i in range(pk.shape[0]):
                    for j in range(min(2, pk.shape[1])):
                        u = ((by_dir.get("XY"[j]) or {}).get("unacceptable_peak") if by_dir else None) or lim_u
                        if u and pk[i, j] > u:
                            g5.add((i + 1, "XY"[j]), dict(storey=i + 1, direction="XY"[j], limit=float(u)), float(pk[i, j] / u),
                                   p.get("record"), _rec_label(p), placement, extra=dict(peak_drift=float(pk[i, j])))
            f6 = next((f for f in flags if "(16.4.1.1 item 6)" in f), None)
            if f6 and r:
                try:
                    lim6 = float(f6.split("> ")[1].split("%")[0]) / 100.0
                except (IndexError, ValueError):
                    lim6 = None
                for i, x in enumerate(r.get("residual_drift") or []):
                    if x is not None and lim6 and x > lim6:
                        g6.add((i + 1,), dict(storey=i + 1, limit=lim6), float(x / lim6), p.get("record"), _rec_label(p), placement,
                               extra=dict(residual_drift=float(x)))
        out["suite"] += suite_targets(acc, placement)
    out["item2"] = sorted(g2.rows("ratio_to_b"), key=lambda r: (-(r["ratio_to_b"] or 0), r["storey"] or 0))
    rows3 = g3.rows("DC")
    for r in rows3:
        r["lines"] = sorted({geo.where(e).get("line") for e in r["elements"] if geo.where(e).get("line")})
    out["item3"] = sorted(rows3, key=lambda r: (r["storey"] or 0, str(r["kind"] or ""), str(r["section"] or "")))
    out["item4"] = sorted(g4.rows("rotation_rad"), key=lambda r: r["storey"] or 0)
    out["item5"] = sorted(g5.rows("ratio_to_limit"), key=lambda r: (r["storey"], r["direction"]))
    out["item6"] = sorted(g6.rows("ratio_to_limit"), key=lambda r: r["storey"])
    return out


def suite_targets(acc, placement="centre"):
    """16.4 suite checks over 1.00 (failing on the B29 basis), one row per failing quantity."""
    from pushover import acceptance_rounding as AR
    rows = []
    lim = acc.get("limits") or {}
    for s in acc.get("story") or []:
        for j, d in enumerate("XY"):
            m = s.get("mean_" + d)
            L = ((lim.get("by_dir") or {}).get(d) or {}).get("mean_limit") if lim.get("by_dir") else lim.get("mean_limit")
            if m is None or not L:
                continue
            if AR.ratio_ok(m, L) is False:
                rows.append(dict(check="mean_drift", clause="16.4.1.2", storey=s["story"], direction=d, value=float(m), limit=float(L),
                                 ratio=float(m / L), ratio_2dp=_r2(m / L), placement=placement))
    for g in acc.get("deformation_groups") or []:
        for key, check in (("DC_CP", "deformation_CP"), ("DC_valid", "deformation_valid_range")):
            if g.get(key) is not None and not AR.dc_ok(g[key]):
                rows.append(dict(check=check, clause="16.4.2.2", kind=g["kind"], section=g["section"], z_in=g["z_in"],
                                 **({"axis": g["axis"]} if g.get("axis") else {}), DC=float(g[key]), DC_2dp=_r2(g[key]), placement=placement))
    for c in acc.get("force_controlled_columns") or []:
        if c.get("exempt_exception_1"):
            continue
        if c.get("DC") is not None and not AR.dc_ok(c["DC"]):
            rows.append(dict(check="force_controlled_column", clause="16.4.2.1", section=c["section"], z_in=c["z_in"], ele=c.get("ele"),
                             DC=float(c["DC"]), DC_2dp=_r2(c["DC"]), basis=c.get("fc_basis"), placement=placement))
    for b in acc.get("force_controlled_ebf_braces") or []:
        if b.get("DC") is not None and not AR.dc_ok(b["DC"]):
            rows.append(dict(check="force_controlled_ebf_brace", clause="16.4.2.1", section=b["section"], z_in=b["z_in"], ele=b.get("ele"),
                             DC=float(b["DC"]), DC_2dp=_r2(b["DC"]), Lc_in=b.get("Lc_in"), Lc_source=b.get("Lc_source"), placement=placement))
    for b in acc.get("force_controlled_base_connections") or []:   # RF-32: base connections, targets for HR beside the columns
        for k, c in sorted((b.get("checks") or {}).items()):
            if c.get("DC") is not None and not AR.dc_ok(c["DC"]):
                rows.append(dict(check="force_controlled_base_connection", clause="16.4.2.1", node=b["node"], ele=b.get("ele"),
                                 section=b["section"], z_in=b.get("z_in"), component=k, DC=float(c["DC"]), DC_2dp=_r2(c["DC"]),
                                 demand=c.get("M", c.get("V", c.get("T_rod"))), capacity=c.get("cap", c.get("cap_per_rod")),
                                 required_strength=("phi B Rn >= %.0f (%s)" % (c.get("M", c.get("V", c.get("T_rod"))) or 0.0, k)),
                                 basis=c.get("basis") or "Eqs. (16.4-1)/(16.4-2)", placement=placement))
        for x in b.get("open_items") or []:
            rows.append(dict(check="base_connection_not_evaluated", clause="AISC 342-22 C5.5 (force-controlled)", node=b["node"],
                             ele=b.get("ele"), section=b["section"], component=x, DC=None, DC_2dp=None,
                             text="force-controlled action not evaluated (ACI 318 not in corpus): supply source-backed strengths in the "
                                  "base record (geometry.anchorage) or redesign so it does not govern", placement=placement))
    gs = acc.get("gravity_system") or {}
    for kind in ("columns", "beams"):
        for g in gs.get(kind) or []:
            if g.get("ok") is False:                                # the check's own verdict (B29 basis)
                dc = g.get("DC")
                rows.append(dict(check="gravity_system_" + kind[:-1], clause="16.4.2.3", section=g.get("section"), z_in=g.get("z_in"),
                                 ele=g.get("ele"), storey=g.get("story"), DC=(float(dc) if dc is not None else None), DC_2dp=_r2(dc),
                                 placement=placement))
    v = acc.get("verdict") or {}
    if v.get("residual_applicable") and v.get("residual_ok") is False:
        rows.append(dict(check="mean_residual_drift", clause="16.4.1.3", value=max(acc.get("mean_residual") or [0]), placement=placement))
    for c in v.get("suite_checks") or []:
        if c.get("ok") is False and c.get("in_verdict"):
            rows.append(dict(check="ground_motion_" + c["check"], clause=c.get("clause"), text=c.get("text"), placement=placement))
    return rows


def package(acc, items, placements=None, governing_placement=None):
    """The `redesign_targets` block of nlrha_package.json."""
    n = {k: len(v) for k, v in items.items()}
    return dict(schema=SCHEMA, verdict=(acc.get("verdict") or {}).get("status"), placements=placements or ["centre"],
                governing_placement=governing_placement or "centre", counts=n, any=any(n.values()),
                note=("every failing ASCE 7-22 16.4.1.1 item and suite check of this run, located; D/C shown at 2 decimals, the "
                      "unrounded value beside it; the item-3 list is complete (the report shows the first lines only). "
                      "Read with the report: a non-convergence (item 1) can be numerical rather than a dynamic instability."),
                **items)


def display_rows(rt, limit=12):
    """Short table rows for the report: (item, what, where, value, governing record, records)."""
    rows = []
    for r in rt.get("item3") or []:
        rows.append(("16.4.1.1 item 3", "%s %s (%s)" % (r.get("kind"), r.get("section"), r.get("action_class")),
                     "storey %s; %s" % (r.get("storey"), "; ".join(r.get("lines") or []) or "-"), "D/C %.2f" % (r["DC"] or 0),
                     r.get("governing_label"), "%d record(s), %d record-placement(s), %d element(s)" % (r["n_records"], r["n_record_placements"], r["n_elements"])))
    for r in rt.get("item2") or []:
        rows.append(("16.4.1.1 item 2", "%s %s" % (r.get("kind"), r.get("section")), "storey %s; %s %s" % (r.get("storey"), r.get("line") or "-", r.get("span") or ""),
                     "θp/b %.2f" % (r["ratio_to_b"] or 0), r.get("governing_label"), "%d record(s), %d element(s)" % (r["n_records"], r["n_elements"])))
    for r in rt.get("item5") or []:
        rows.append(("16.4.1.1 item 5", "peak storey drift %s" % r.get("direction"), "storey %s" % r.get("storey"),
                     "drift / (1.5 x mean limit) %.2f" % (r["ratio_to_limit"] or 0), r.get("governing_label"), "%d record(s)" % r["n_records"]))
    for item, what in (("item4", "gravity-beam connection rotation"), ("item6", "residual storey drift")):
        for r in rt.get(item) or []:
            rows.append(("16.4.1.1 " + item.replace("item", "item "), what, "storey %s" % r.get("storey"),
                         "%.2f" % ((r.get("ratio_to_limit") or r.get("rotation_rad") or 0)), r.get("governing_label"), "%d record(s)" % r["n_records"]))
    for r in rt.get("item1") or []:
        rows.append(("16.4.1.1 item 1", "non-convergence", r.get("placement") or "", "-", r.get("label"), "1 record"))
    for r in rt.get("suite") or []:
        val = r.get("DC_2dp") if r.get("DC_2dp") is not None else r.get("ratio_2dp")
        where = ("storey %s %s" % (r.get("storey"), r.get("direction"))) if r.get("storey") else ("%s %s @ z %s in" % (r.get("kind") or "", r.get("section") or "", r.get("z_in")) if r.get("section") else (r.get("text") or ""))
        rows.append(("suite " + str(r.get("clause")), r["check"].replace("_", " "), where, ("%.2f" % val) if val is not None else "fails", "-", r.get("placement") or ""))
    return rows[:limit] if limit else rows
