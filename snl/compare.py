"""compare.py -- the four-analyses sheet: Steltic design package + Pushover + NLRHA + DDM outputs of one building, side by side.

Reads what exists in the job folder (report.html, design/calc_package.json, pushover/pushover_package.json,
nlrha/nlrha_package.json, ddm_results.json) and writes <job>/four_analyses.html plus <job>/snl_summary.json. Every
number comes from those files; the "readings" are rule-based sentences. A package that was not run is shown as
'not run', never invented. The SNL bot's engineering narrative supplements this sheet in the chat; it does not
replace the figures here.
"""
from __future__ import annotations
import datetime, html, json, os, re

_HERE = os.path.dirname(os.path.abspath(__file__))
from pushover import performance as _PF                                          # noqa: E402
# ASCE 41-23 Table 2-5 structural levels at BSE-1N / BSE-2N; RC III = Damage Control / Limited Safety, the
# intermediate levels of Table 2-1 (and Section 7.5.3.2.2) -- the same mapping the pushover report uses.
RC_BPON = dict(_PF.RC_LEVELS)
RC_BPON_NOTE = {k: "%s at BSE-1N, %s at BSE-2N" % (_PF.LEVEL_NAMES[a], _PF.LEVEL_NAMES[b]) for k, (a, b) in RC_BPON.items()}


def _load_json(path, default=None):
    if not os.path.exists(path):
        return default
    s = open(path, encoding="utf-8").read()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return json.loads(re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', s))


def _text(path):
    if not os.path.exists(path):
        return ""
    h = open(path, encoding="utf-8", errors="replace").read()
    t = re.sub(r"<style.*?</style>|<script.*?</script>", "", h, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


# NL-R2-08: the HR report's Chapter 8 drift table. Current HR (October fixes, per-direction C_d / I_e, HR-01/HR-02):
#   "Story δ xe /h X % Δ/h X % δ xe /h Y % Δ/h Y % ≤ limit (X 2.00% / Y 2.00%)", rows "1 0.177 0.974 0.190 1.047 OK"
#   or "2 0.064 0.207 0.091 0.297 exempt: split-level ..." (cfg drift_exempt_stories);
# older HR: "Story δe X % δ X % δe Y % δ Y % ≤2.00%". Both are accepted; columns are the same (story, elastic X, design X,
# elastic Y, design Y).
_DRIFT_HDR_NEW = re.compile(r"Story δ\s*xe\s*/\s*h X % Δ\s*/\s*h X % δ\s*xe\s*/\s*h Y % Δ\s*/\s*h Y % ≤\s*limit \(X ([\d.]+)% / Y ([\d.]+)%\)")
_DRIFT_HDR_OLD = re.compile(r"Story δe X % δ X % δe Y % δ Y % ≤\s*([\d.]+)%")
_DRIFT_ROW = re.compile(r"(\d+) ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) (OK|NG|FAIL|EXCEEDS|exempt)")
_DRIFT_END = re.compile(r"Same analysis as|Wind drift|Story δ")


def _drift_table(t, out):
    m = _DRIFT_HDR_NEW.search(t)
    if m:
        lx, ly = float(m.group(1)), float(m.group(2))
    else:
        m = _DRIFT_HDR_OLD.search(t)
        if not m:
            return
        lx = ly = float(m.group(1))
    out["drift_limit_X_pct"], out["drift_limit_Y_pct"] = lx, ly
    out["drift_limit_pct"] = min(lx, ly)                         # one number for the loops: the tighter direction
    tail = t[m.end():m.end() + 8000]
    e = _DRIFT_END.search(tail)
    tail = tail[:e.start()] if e else tail
    rows, exempt = [], []
    for r in _DRIFT_ROW.finditer(tail):                           # storeys 1, 2, 3 ... in order; anything else is prose
        if int(r.group(1)) != len(rows) + 1:
            continue
        rows.append(r)
        if r.group(6) == "exempt":
            exempt.append(len(rows))
    if rows:
        out["drift_X"] = [float(r.group(3)) for r in rows]; out["drift_Y"] = [float(r.group(5)) for r in rows]
        out["drift_exempt"] = exempt


def design_drift_max(st, dirn=None):
    """NL-R2-08: max design drift (%) over the storeys the HR design checked against the limit (drift-exempt storeys --
    e.g. split-level inter-diaphragm offsets -- are left out), for one direction or both; None when not read."""
    if not st.get("drift_X"):
        return None
    ex = set(st.get("drift_exempt") or [])
    vals = [v for d in ((dirn,) if dirn else ("X", "Y")) for i, v in enumerate(st.get("drift_" + d) or [], start=1) if i not in ex]
    return max(vals) if vals else None


def steltic_facts(job):
    """Design drift table (C_d delta_e / I_e per storey), drift limit, design V and W from report.html; D/C from calc_package."""
    t = _text(os.path.join(job, "report.html"))
    out = dict(drift_limit_pct=None, drift_limit_X_pct=None, drift_limit_Y_pct=None, drift_X=None, drift_Y=None, drift_exempt=[],
               V_kip=None, W_kip=None, Cs=None, wind_X=None, wind_Y=None)
    _drift_table(t, out)
    m = re.search(r"Design base shear V = C s W = ([\d.]+) × ([\d,]+(?:\.\d+)?) = ([\d,]+(?:\.\d+)?) kip", t)
    if m:
        out["Cs"] = float(m.group(1)); out["W_kip"] = float(m.group(2).replace(",", "")); out["V_kip"] = float(m.group(3).replace(",", ""))
    else:   # Oct 2026 HR, a different V in each direction: "Design base shear (Eq. 12.8-1): V X = 0.044 × 16,187 = 712.2 kip ;
        #     V Y = 0.08865 × 16,187 = 1,435 kip" -> the larger direction (as the pushover's design basis takes it)
        n = r"([\d,]+(?:\.\d+)?)"
        m = re.search(r"Design base shear \(Eq\. 12\.8-1\): V X = ([\d.]+) × %s = %s kip ; V Y = ([\d.]+) × %s = %s kip" % (n, n, n, n), t)
        if m:
            f = lambda i: float(m.group(i).replace(",", ""))
            cs, w, v = max(((f(1), f(2), f(3)), (f(4), f(5), f(6))), key=lambda x: x[2])
            out["Cs"], out["W_kip"], out["V_kip"] = cs, w, v
    m = re.search(r"Wind base shear(?: \(frames?\))?: X = ([\d,]+(?:\.\d+)?) kip, Y = ([\d,]+(?:\.\d+)?) kip", t)   # NL-R2-08; "(frames)" in the Oct 2026 HR
    if m:
        out["wind_X"] = float(m.group(1).replace(",", "")); out["wind_Y"] = float(m.group(2).replace(",", ""))
    cp = _load_json(os.path.join(job, "design", "calc_package.json"), {})
    members = [x for x in cp.get("members", []) if isinstance(x.get("DC"), (int, float))]
    out["members"] = members
    out["dc_max"] = max(members, key=lambda x: x["DC"]) if members else None
    out["capacity_design"] = cp.get("capacity_design", {})
    out["connections"] = cp.get("connections", [])
    out["building"] = cp.get("building") or os.path.basename(os.path.abspath(job))
    return out


def fmt(x, n=2):
    return "—" if x is None else (f"{x:,.{n}f}" if isinstance(x, (int, float)) else str(x))


def pct(x, n=2):
    if x is None:
        return "—"
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)
    return f"{100 * v:.{n}f}%" if v == v and abs(v) != float("inf") else "not computed"     # NaN never printed as a number (NL-20)


def pill(cls, txt):
    return f'<span class="pill {cls}">{txt}</span>'


# --------------------------------------------------------------------------------------------- figures
def svg_curves(po, V_design):
    """V_design: one design base shear, or {direction: V} for a mixed-system building (NL-R2-17)."""
    dirs = po["directions"]
    Vd = V_design if isinstance(V_design, dict) else ({"": V_design} if V_design else {})
    W, H = 560, 270; ml, mr, mt, mb = 54, 16, 16, 34; pw, ph = W - ml - mr, H - mt - mb
    umax = max(max(d["curve_u_in"]) for d in dirs.values()) * 1.05; vmax = max(max(max(d["curve_V_kip"]) for d in dirs.values()), max([v or 0 for v in Vd.values()] or [0])) * 1.12
    X = lambda u: ml + u / umax * pw; Y = lambda v: mt + ph - v / vmax * ph
    o = [f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px;display:block">']
    for i in range(5):
        v = vmax * i / 4; o.append(f'<line x1="{ml}" y1="{Y(v):.1f}" x2="{ml+pw}" y2="{Y(v):.1f}" stroke="var(--grid)"/><text class="ax" x="{ml-6}" y="{Y(v)+4:.1f}" text-anchor="end">{v:,.0f}</text>')
        u = umax * i / 4; o.append(f'<text class="ax" x="{X(u):.1f}" y="{H-14}" text-anchor="middle">{u:.0f}</text>')
    o.append(f'<text class="lab" x="{ml+pw}" y="{H-2}" text-anchor="end">roof displacement (in)</text><text class="lab" x="{ml}" y="{mt-4}">base shear (kip)</text>')
    for dn, v in Vd.items():
        if v:
            o.append(f'<line x1="{ml}" y1="{Y(v):.1f}" x2="{ml+pw}" y2="{Y(v):.1f}" stroke="var(--muted)" stroke-dasharray="2,4"/><text class="lab" x="{ml+pw-2}" y="{Y(v)-4:.1f}" text-anchor="end">design V{(" " + dn) if dn else ""} = {v:,.0f} kip (R-reduced)</text>')
    cols = {"X": "var(--hot)", "Y": "var(--steel)", "X-": "var(--warm, #d98b3a)", "Y-": "var(--teal)"}   # B8: both senses
    for k, (name, d) in enumerate(dirs.items()):
        col = cols.get(name, "var(--teal)")
        pts = " ".join(f"{X(u):.1f},{Y(v):.1f}" for u, v in zip(d["curve_u_in"], d["curve_V_kip"])); o.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2"/>')
        for lvl, dash in (("BSE-1N", "3,3"), ("BSE-2N", "7,3")):
            if lvl in d["nsp"]:
                dt = d["nsp"][lvl]["target_disp_in"]; o.append(f'<line x1="{X(dt):.1f}" y1="{mt}" x2="{X(dt):.1f}" y2="{mt+ph}" stroke="{col}" stroke-dasharray="{dash}" opacity=".75"/>')
        o.append(f'<text class="lab" x="{ml+10}" y="{mt+16+14*k}" style="fill:{col}">push {name} · V<tspan font-size="9">max</tspan> {d["p695"]["Vmax_kip"]:,.0f} kip · Ω {fmt(d["p695"].get("Omega"),1)}</text>')
    o.append(f'<text class="lab" x="{ml+10}" y="{mt+16+14*len(dirs)}">δ<tspan font-size="9">t</tspan> BSE-1N dotted · BSE-2N dashed</text>')
    o.append("</svg>"); return "".join(o)


def svg_drifts(st_profile, po_profile, nl_mean, nl_max, lim_mean_pct, lim_design_pct, dirn):
    n = max(len(x) for x in (st_profile or [], po_profile or [], nl_mean or [], nl_max or []) if x) if any((st_profile, po_profile, nl_mean, nl_max)) else 0
    if not n:
        return ""
    W, H = 560, 60 + 32 * n; ml, mr, mt, mb = 40, 16, 18, 30; pw, ph = W - ml - mr, H - mt - mb
    allv = [v for x in (st_profile, po_profile, nl_mean, nl_max) if x for v in x] + [lim_mean_pct or 0, lim_design_pct or 0]
    dmax = max(allv) * 1.25; X = lambda v: ml + v / dmax * pw; Y = lambda i: mt + ph - (i + 0.5) / n * ph
    o = [f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px;display:block">']
    for i in range(6):
        v = dmax * i / 5; o.append(f'<line x1="{X(v):.1f}" y1="{mt}" x2="{X(v):.1f}" y2="{mt+ph}" stroke="var(--grid)"/><text class="ax" x="{X(v):.1f}" y="{H-12}" text-anchor="middle">{v:.1f}%</text>')
    for i in range(n): o.append(f'<text class="ax" x="{ml-6}" y="{Y(i)+4:.1f}" text-anchor="end">S{i+1}</text>')
    if lim_mean_pct:
        o.append(f'<line x1="{X(lim_mean_pct):.1f}" y1="{mt}" x2="{X(lim_mean_pct):.1f}" y2="{mt+ph}" stroke="var(--warn)" stroke-dasharray="5,3"/><text class="lab" x="{X(lim_mean_pct)-4:.1f}" y="{mt+10}" text-anchor="end" style="fill:var(--warn)">Ch. 16 mean limit {lim_mean_pct:.2f}%</text>')
    if lim_design_pct:
        o.append(f'<line x1="{X(lim_design_pct):.1f}" y1="{mt}" x2="{X(lim_design_pct):.1f}" y2="{mt+ph}" stroke="var(--steel)" stroke-dasharray="2,3"/><text class="lab" x="{X(lim_design_pct)-4:.1f}" y="{mt+ph-6}" text-anchor="end" style="fill:var(--steel)">ASCE 7 design limit {lim_design_pct:.2f}%</text>')
    o.append(f'<rect x="{ml+pw-196}" y="{mt+18}" width="194" height="62" fill="var(--sheet)" opacity=".92"/>')
    k = [0]
    def line(vals, col, dash, w, lab):
        if not vals: return
        pts = " ".join(f"{X(v):.1f},{Y(i):.1f}" for i, v in enumerate(vals)); o.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="{w}" stroke-dasharray="{dash}"/>')
        o.append(f'<text class="lab" x="{ml+pw-6}" y="{mt+32+14*k[0]}" text-anchor="end" style="fill:{col}">{lab}</text>'); k[0] += 1
    line(st_profile, "var(--steel)", "", 1.6, f"Steltic C<tspan font-size=\"9\">d</tspan>δ<tspan font-size=\"9\">e</tspan>/I<tspan font-size=\"9\">e</tspan>, {dirn}")
    line(po_profile, "var(--hot)", "", 2, f"Pushover at δ<tspan font-size=\"9\">t</tspan> BSE-2N, {dirn}")
    line(nl_mean, "var(--teal)", "", 2.2, f"NLRHA suite mean, {dirn}")
    line(nl_max, "var(--teal)", "4,3", 1.2, f"NLRHA record maximum, {dirn}")
    o.append("</svg>"); return "".join(o)


def svg_lambda(sel):
    W, H = 560, 260; ml, mr, mt, mb = 44, 16, 16, 34; pw, ph = W - ml - mr, H - mt - mb
    xmax = max(max(abs(p[1]) for p in r["hist"]) for r, _, _ in sel) * 1.05; ymax = max(r["lambda_u"] for r, _, _ in sel) * 1.18
    X = lambda x: ml + x / xmax * pw; Y = lambda y: mt + ph - y / ymax * ph
    o = [f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px;display:block">']
    for i in range(5):
        y = ymax * i / 4; o.append(f'<line x1="{ml}" y1="{Y(y):.1f}" x2="{ml+pw}" y2="{Y(y):.1f}" stroke="var(--grid)"/><text class="ax" x="{ml-6}" y="{Y(y)+4:.1f}" text-anchor="end">{y:.1f}</text>')
        x = xmax * i / 4; o.append(f'<text class="ax" x="{X(x):.1f}" y="{H-14}" text-anchor="middle">{x:.0f}</text>')
    o.append(f'<line x1="{ml}" y1="{Y(1):.1f}" x2="{ml+pw}" y2="{Y(1):.1f}" stroke="var(--muted)" stroke-dasharray="2,4"/><text class="lab" x="{ml+pw-2}" y="{Y(1)-4:.1f}" text-anchor="end">λ = 1.0 · factored ASCE 7 loads</text>')
    o.append(f'<text class="lab" x="{ml+pw}" y="{H-2}" text-anchor="end">control displacement |Δ| (in)</text><text class="lab" x="{ml}" y="{mt-4}">λ</text>')
    for k, (r, col, kind) in enumerate(sel):
        pts = " ".join(f"{X(abs(p[1])):.1f},{Y(p[0]):.1f}" for p in r["hist"]); o.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2"/>')
        px, py = max(r["hist"], key=lambda p: p[0]); o.append(f'<circle cx="{X(abs(py)):.1f}" cy="{Y(px):.1f}" r="3.5" fill="{col}"/>')
        o.append(f'<text class="lab" x="{ml+6}" y="{mt+14+14*k}" style="fill:{col}">{html.escape(r["label"])} · λ<tspan font-size="9">u</tspan> {r["lambda_u"]:.2f} ({kind})</text>')
    o.append("</svg>"); return "".join(o)


def nlrha_of_record(job):
    """B6: (nlrha_package, stage) -- the NLRHA results the sheet reports. <job>/nlrha/analysis_of_record.json (written by
    `snl mesh-converge`) points to the locked ladder stage: its package is used and the stage and gate results are
    printed with it; without a pointer <job>/nlrha/nlrha_package.json is a single `nlrha run` (not mesh-converged)."""
    ptr = _load_json(os.path.join(job, "nlrha", "analysis_of_record.json"))
    if ptr:
        src = ptr.get("rung_dir") or ptr.get("last_full_suite_dir")
        nl = _load_json(os.path.join(src, "nlrha_package.json")) if src else None
        if nl is None:
            nl = _load_json(os.path.join(job, "nlrha", "nlrha_package.json"))
        ga = (ptr.get("gate_a") or {}); gb = (ptr.get("gate_b") or {})
        txt = ("%s mesh-ladder stage %s (%s) -- Gate A %s, Gate B %s; ladder status %s" % (
            "LOCKED" if ptr.get("locked") else "NO STAGE LOCKED -- last full suite of the", ptr.get("label") or ptr.get("stage") or "?",
            src or "?", "passed" if ga.get("passed") else "not passed", "passed" if gb.get("passed") else "not passed", ptr.get("status")))
        return nl, dict(source="mesh-converge", locked=bool(ptr.get("locked")), stage=ptr.get("stage"), dir=src, gate_a=ga, gate_b=gb, text=txt)
    nl = _load_json(os.path.join(job, "nlrha", "nlrha_package.json"))
    return nl, dict(source="single run", locked=False, stage=None, dir=os.path.join(job, "nlrha"),
                    text="single nlrha run (no snl mesh-converge ladder) -- results not mesh-converged")


# --------------------------------------------------------------------------------------------- the sheet
def build(job, out_name="four_analyses.html", title=None, not_evaluated=None, superseded=None):
    """superseded: the RF-5 rule result (snl.workflow.nsp_superseded) from `snl run`; None = evaluated here from the
    job's outputs and snl_run.json (`snl report`)."""
    job = os.path.abspath(job)
    st = steltic_facts(job)
    po = _load_json(os.path.join(job, "pushover", "pushover_package.json"))
    if superseded is None:                                         # `snl report`: the RF-12 decision of the last snl run
        _sp = ((((_load_json(os.path.join(job, "snl_run.json")) or {}).get("steps") or {}).get("pushover") or {}).get("superseded") or {})
        if _sp.get("rule") == "RF-12":
            superseded = dict(dict(superseded=True, skipped=not _sp.get("discarded")), **_sp)
    if superseded and (superseded.get("skipped") or superseded.get("discarded")):   # RF-12: not run / run concurrently and discarded --
        po = None                                                                    # never shown, never used as a pass
    if po:
        _PF.augment_package(po)                                  # DC / LtdS limits for packages written before them
    nl, nl_stage = nlrha_of_record(job)                             # B6: the mesh-ladder analysis of record, when there is one
    dd = _load_json(os.path.join(job, "ddm_results.json"))
    prm = _load_json(os.path.join(job, "pushover", "hinge_params_used.json"), {})
    name = st["building"]
    basis = (po or nl or {}).get("basis", {})
    rc = _PF.normalise_rc((nl or {}).get("limits", {}).get("risk_category") or (po or {}).get("risk_category") or ("IV" if (basis.get("Ie") or 1.0) >= 1.5 else ("III" if (basis.get("Ie") or 1.0) >= 1.25 else "I_II")))
    date = datetime.date.today().isoformat()
    summary = dict(building=name, date=date, risk_category=rc, basis=basis, steltic={}, pushover={}, nlrha={}, ddm={})

    # ---------------- Steltic tile
    if st["dc_max"]:
        dcm = st["dc_max"]; sec = dcm["inputs"].get("section", "")
        st_v = f"D/C {dcm['DC']:.2f}"; st_vl = f"governing member {dcm['id']} ({sec}), {dcm['inputs'].get('governing_combo', '')}"
    else:
        st_v, st_vl = "—", "calc_package.json has no D/C values"
    drift_max_st = design_drift_max(st)                                            # NL-R2-08: exempt storeys left out
    st_foot = []
    if st["V_kip"]: st_foot.append(f"Design base shear V = {st['V_kip']:,.0f} kip (C<sub>s</sub> {st['Cs']:.4f}, W = {st['W_kip']:,.0f} kip)")
    if st["wind_X"]: st_foot.append(f"wind base shear {st['wind_X']:,.0f} / {st['wind_Y']:,.0f} kip")
    if drift_max_st is not None: st_foot.append(f"design drift C<sub>d</sub>δ<sub>e</sub>/I<sub>e</sub> up to {drift_max_st:.2f}% vs the {st['drift_limit_pct']:.2f}% limit")
    if st["members"]: st_foot.append(f"{len(st['members'])} member groups checked, all with cited AISC 360/341 clauses")
    summary["steltic"] = dict(dc_max=st["dc_max"]["DC"] if st["dc_max"] else None, drift_max_pct=drift_max_st, drift_limit_pct=st["drift_limit_pct"], V_kip=st["V_kip"], W_kip=st["W_kip"])

    # ---------------- Pushover
    if po:
        dirs = po["directions"]; lv1, lv2 = RC_BPON[rc]
        def wd(d, lvl, key): return d["acceptance"].get(lvl, {}).get("worst_DC", {}).get(key)
        om = " / ".join(fmt(d["p695"].get("Omega"), 1) for d in dirs.values())
        vmx = " / ".join(f"{d['p695']['Vmax_kip']:,.0f}" for d in dirs.values())
        dt2 = " / ".join(f"{d['nsp']['BSE-2N']['target_disp_in']:.1f}" for d in dirs.values())
        # BPON verdict (NL-01 / NL-09): a level whose push never reached delta_t is NOT ACCEPTABLE; a level with no
        # monitored component (or no monitored beam/column in a moment frame) is NOT EVALUATED -> bpon_ok None.
        # A missing D/C is never read as 0.00 and never as a pass.
        from pushover.postprocess import level_verdict
        def lv_txt(d, lvl, key):
            a = d["acceptance"].get(lvl) or {}
            st = a.get("status")
            if st == "target_not_reached":
                return "target not reached"
            if a.get("reason") == "stopped_before_target":           # NL-R2-24: numerical stop, not a collapse
                return "not evaluated (stopped numerically at V/Vmax %.2f before δ<sub>t</sub>)" % ((a.get("shortfall") or {}).get("V_end_over_Vmax") or float("nan"))
            v = level_verdict(a, key)
            if v is None:
                return "not evaluated"
            x = wd(d, lvl, key)
            return (f"{x:.3f}" if 0 < x < 0.01 else fmt(x)) if isinstance(x, (int, float)) else fmt(x)
        bpon1 = " / ".join(lv_txt(d, "BSE-1N", lv1) for d in dirs.values()); bpon2 = " / ".join(lv_txt(d, "BSE-2N", lv2) for d in dirs.values())
        verdicts = [level_verdict(d["acceptance"].get("BSE-1N"), lv1) for d in dirs.values()] + \
                   [level_verdict(d["acceptance"].get("BSE-2N"), lv2) for d in dirs.values()]
        reached = not any((d["acceptance"].get(l) or {}).get("status") == "target_not_reached" for d in dirs.values() for l in ("BSE-1N", "BSE-2N"))
        bpon_ok = False if any(v is False for v in verdicts) else (None if any(v is None for v in verdicts) else True)
        po_pending = list(po.get("directions_pending") or [])         # NL-R2-14: a partial package (a direction still running)
        if po_pending and bpon_ok is True:
            bpon_ok = None
        stopped = any((d["acceptance"].get(l) or {}).get("reason") == "stopped_before_target" for d in dirs.values() for l in ("BSE-1N", "BSE-2N"))
        bpon_word = {True: "both pass", False: ("NOT satisfied" if reached else "NOT ACCEPTABLE — target displacement not reached after strength loss (ASCE 41-23 7.4.3.3.1)"),
                     None: ("NOT EVALUATED — analysis stopped numerically before the target displacement (V still above 0.8 V<sub>max</sub>; "
                            "not evidence of collapse); no pass can be claimed" if stopped else
                            "NOT EVALUATED (no monitored beam/column components at δ<sub>t</sub>; no pass can be claimed)")}[bpon_ok]
        if po_pending:
            bpon_word = (("NOT EVALUATED" if bpon_ok is None else bpon_word)
                         + " — PARTIAL pushover: direction %s still running, results so far only" % ", ".join(po_pending))
        # NL-R2-12: both tests of ASCE 41-23 7.3.2.1; a package without the higher-mode test is never "permitted"
        def _nst(n):
            return n.get("nsp_status") or ("not_permitted" if n.get("nsp_permitted") is False else "not_evaluated")
        _sts = [_nst(n) for d in dirs.values() for n in d["nsp"].values()]
        nsp_st = next((x for x in ("not_permitted", "not_evaluated", "permitted_with_LDP") if x in _sts), "permitted")
        if po_pending and nsp_st == "permitted":
            nsp_st = "not_evaluated"
        nsp_ok = nsp_st == "permitted"
        _hm = {k: (d["nsp"].get("BSE-1N") or {}).get("higher_modes") or {} for k, d in dirs.items()}
        _hm_txt = ", ".join(f"{k} {h['max_ratio']:.2f}" for k, h in _hm.items() if isinstance(h.get("max_ratio"), (int, float)))
        nsp_word = {"permitted": "permitted (μ<sub>strength</sub> &lt; μ<sub>max</sub>; higher modes not significant, max story-shear ratio %s ≤ 1.30)" % _hm_txt,
                    "permitted_with_LDP": "NOT permitted alone — higher-mode effects significant (story-shear ratio %s > 1.30, ASCE 41-23 7.3.2.1): a supplementary LDP is required" % _hm_txt,
                    "not_permitted": "NOT permitted (μstrength > μmax) — NDP required",
                    "not_evaluated": "applicability NOT EVALUATED (higher-mode test of ASCE 41-23 7.3.2.1 not completed)"}[nsp_st]
        tails = {k: d.get("tail", {}).get("status", "") for k, d in dirs.items()}
        stats = po.get("hinge_stats", {})
        vdes = " / ".join(fmt(d["p695"].get("V_design_kip", po["basis"].get("V_design_kip")), 0) for d in dirs.values())   # NL-R2-17: per direction
        po_v = f"Ω {om}"; po_vl = f"V<sub>max</sub> {vmx} kip vs V = {vdes} kip ({' / '.join(dirs)})"
        mon = {k: (d["acceptance"].get("BSE-2N") or {}).get("monitored") for k, d in dirs.items()}
        mon_txt = "; ".join(f"{k}: " + ", ".join(f"{n} {kind}" for kind, n in (m or {}).items() if n) for k, m in mon.items() if m)
        po_foot = (f"BPON for Risk Category {rc.replace('_', '/')}: {lv1} at BSE-1N D/C {bpon1}; {lv2} at BSE-2N D/C {bpon2} — {bpon_word}. "
                   + (f"Monitored components ({mon_txt}). " if mon_txt else "")
                   + f"δ<sub>t</sub> BSE-2N {dt2} in. NSP {nsp_word}; "
                   f"{'members' if stats.get('plasticity') == 'fibre' else 'hinges'}: {stats.get('col', 0)} column, {stats.get('beam', 0)} beam, {stats.get('brace_nonlinear', 0) - stats.get('brb', 0)} brace"
                   f"{(', %d BRB' % stats['brb']) if stats.get('brb') else ''}{(', %d EBF link' % stats['links']) if stats.get('links') else ''}; descending branch {', '.join(f'{k} {v}' for k, v in tails.items())}. "
                   f"Component parameters {'verified' if po.get('params_verified') else 'UNVERIFIED placeholders'}.")
        summary["pushover"] = dict(Omega={k: d["p695"].get("Omega") for k, d in dirs.items()}, Vmax={k: d["p695"]["Vmax_kip"] for k, d in dirs.items()},
                                   target_disp_BSE2N={k: d["nsp"]["BSE-2N"]["target_disp_in"] for k, d in dirs.items()}, bpon_levels=[lv1, lv2], bpon_ok=bpon_ok, nsp_permitted=nsp_ok, nsp_status=nsp_st,
                                   higher_mode_ratio={k: h.get("max_ratio") for k, h in _hm.items()},
                                   max_story_drift_BSE2N={k: d["acceptance"]["BSE-2N"]["max_story_drift"] for k, d in dirs.items()}, tail=tails, params_verified=po.get("params_verified"),
                                   bpon_status={k: {l: (d["acceptance"].get(l) or {}).get("status", "evaluated" if (d["acceptance"].get(l) or {}).get("groups") else "not_evaluated")
                                                    for l in ("BSE-1N", "BSE-2N")} for k, d in dirs.items()},
                                   bpon_stopped_before_target=stopped, directions_pending=po_pending,
                                   monitored=mon)
    else:
        po_v, po_vl, po_foot = "not run", "", "pushover/pushover_package.json not found in the job folder."
    # RF-5: an NSP that did not complete where the NLRHA governs and fails is reported as superseded, never as a pass
    if superseded is None:
        try:
            from . import workflow as _WF
            superseded = _WF.nsp_superseded(job, po=po, nl=nl) if (po and nl) else None
        except Exception:                                          # noqa: BLE001
            superseded = None
    if superseded and superseded.get("superseded"):
        po_vl = superseded["text"] + ((" · " + po_vl) if po_vl else "")
        if superseded.get("skipped"):
            po_v, po_foot = "not run", ""
        elif superseded.get("discarded"):                          # RF-12 concurrent: the NSP ran, its result is not used
            po_v, po_foot = "discarded", ""
        po_foot = "<b>NSP %s</b> (workflow rule %s): %s " % (html.escape(superseded["text"]), html.escape(superseded.get("rule") or "RF-5"),
                                                            html.escape(superseded["why"])) + po_foot
        summary["pushover"] = dict(summary.get("pushover") or {}, status=superseded["text"], superseded=dict(superseded))

    # ---------------- NLRHA
    if nl:
        V = nl["verdict"]; L = nl["limits"]; recs = nl["per_record"]; story = nl["story"]
        # NL-20: only completed, acceptable records carry peaks; a suite without one has no statistic -- say so.
        ok_recs = [r for r in recs if not r["unacceptable"] and r.get("peak_drift") is not None and r.get("peak_roof_in")]
        have = bool(story) and all(s.get("mean_X") is not None and s.get("mean_Y") is not None for s in story)
        mean_X = [100 * s["mean_X"] for s in story] if have else None; mean_Y = [100 * s["mean_Y"] for s in story] if have else None
        max_X = [100 * (s["max_X"] or 0) for s in story] if have else None; max_Y = [100 * (s["max_Y"] or 0) for s in story] if have else None
        roof_mean = [sum(r["peak_roof_in"][i] for r in ok_recs) / len(ok_recs) for i in (0, 1)] if ok_recs else None
        dg = nl["deformation_groups"]; worst_def = max(dg, key=lambda g: g["DC_CP"]) if dg else None
        fc = nl["force_controlled_columns"]; worst_fc = max(fc, key=lambda c: c["DC"]) if fc else None
        sfs = [r["sf"] for r in nl["ground_motions"]["selected"]]
        nl_verdict = V.get("status") or ("ACCEPTABLE" if V["overall"] else "NOT ACCEPTABLE")
        gaps = []
        if V.get("n_incomplete"): gaps.append(f"{V['n_incomplete']} incomplete (time-out)")
        if V.get("n_not_run"): gaps.append(f"{V['n_not_run']} of {V.get('n_suite', V['n_records'])} NOT run")
        nl_v = nl_verdict; nl_vl = (f"{V['n_unacceptable']} unacceptable of {V['n_records']} (allowed {V['unacceptable_allowed']})" + (" · " + ", ".join(gaps) if gaps else "")
                                    + f" · mean drift {pct(V['mean_drift_max']) if V.get('mean_drift_max') is not None else 'not computed (no acceptable record)'} vs {pct(L['mean_limit'])}")
        damp = nl["ch16"].get("damping", {})
        nl_foot = (f"{V['n_records']} pairs scaled to MCE<sub>R</sub> (SF {min(sfs):.2f}–{max(sfs):.2f}), {damp.get('integrator', 'newmark').upper()} dt {damp.get('dt_s', 0.02)} s, ξ {100*damp.get('xi_used', 0.025):.1f}%. "
                   + (f"Record peak drifts {100*min(r['peak_drift'] for r in ok_recs):.2f}–{100*max(r['peak_drift'] for r in ok_recs):.2f}%. " if ok_recs else "Record peak drifts not computed — no acceptable record. ")
                   + (f"Not evaluated: {'; '.join(V['not_evaluated'])}. " if V.get("not_evaluated") else "")
                   + (f"Deformation-controlled CP D/C {worst_def['DC_CP']:.2f} ({worst_def['kind']} {worst_def['section']}); " if worst_def else "")
                   + (f"force-controlled columns D/C {worst_fc['DC']:.2f}. " if worst_fc else "")
                   + f"Risk Category {rc.replace('_', '/')} rules (Table 12.12-1 row {L.get('table_12_12_1', 0.02):.3f}). "
                   + f"<b>Model stage:</b> {html.escape(nl_stage['text'])}.")
        summary["nlrha"] = dict(stage=nl_stage, verdict=nl_verdict, n_records=V["n_records"], n_unacceptable=V["n_unacceptable"], mean_drift_max=V["mean_drift_max"], mean_limit=L["mean_limit"],
                                roof_mean_in=roof_mean, worst_DC_CP=(worst_def["DC_CP"] if worst_def else None), worst_DC_force_controlled=(worst_fc["DC"] if worst_fc else None), retried=[r["label"] for r in recs if r.get("retry")])
        _rt = nl.get("redesign_targets") or {}                   # RF-6: the hand-off list lives in nlrha_package.json
        if _rt:
            summary["nlrha"]["redesign_targets"] = dict(counts=_rt.get("counts"), any=_rt.get("any"), error=_rt.get("error"),
                                                        where="nlrha/nlrha_package.json redesign_targets")
    else:
        nl_v, nl_vl, nl_foot = "not run", "", "nlrha/nlrha_package.json not found in the job folder."
        mean_X = mean_Y = max_X = max_Y = None; roof_mean = None

    # ---------------- DDM
    if dd:
        runs = dd["runs"]; checked = [r for r in runs if r["check"] and r["check"][0] is not None]
        gov = min(checked, key=lambda r: r["check"][0]) if checked else min(runs, key=lambda r: r["lambda_u"])
        n_pass = sum(1 for r in checked if r["check"][1] == "PASS")
        gate = dd.get("gate", {})
        dd_v = f"φ<sub>s</sub>λ<sub>u</sub> {fmt(gov['check'][0])}" if checked else f"λ<sub>u</sub> {gov['lambda_u']:.2f}"
        dd_vl = f"governing: {html.escape(gov['label'])}, λ<sub>u</sub> = {gov['lambda_u']:.2f}" + (f", φ<sub>s</sub> = {fmt(gov['phi'].get('phi_s'))} ({gov['phi'].get('cls')}{', ' + gov['phi']['status'] if gov['phi'].get('status') else ''})" if checked else "")
        seis_na = [r for r in runs if r["check"] and r["check"][1] == "n/a"]
        dd_foot = (f"{n_pass} of {len(checked)} checked combinations pass" + (f"; {len(seis_na)} seismic cases reported without φ<sub>s</sub> (R &gt; 3, outside the calibrations)" if seis_na else "") + ". "
                   + f"Governing mechanism: {html.escape(gov['cls']['mechanism'][:120])}. Transfer gate {'passed' if gate.get('ok') else 'FAILED'} (worst {max(abs(r['ratio']-1) for r in gate.get('rows', [{'ratio': 1}]))*100:.1f}%).")
        summary["ddm"] = dict(governing=gov["label"], lambda_u=gov["lambda_u"], phi_lambda=gov["check"][0] if gov["check"] else None, n_pass=n_pass, n_checked=len(checked), gate_ok=gate.get("ok"))
    else:
        dd_v, dd_vl, dd_foot = "not run", "", "ddm_results.json not found in the job folder."

    # ---------------- quantities table
    def row(q, a, b, c, d, reading): return f'<tr><td>{q}</td><td class="num">{a}</td><td class="num">{b}</td><td class="num">{c}</td><td class="num">{d}</td><td>{reading}</td></tr>'
    Q = []
    T_st = None
    t_rep = _text(os.path.join(job, "report.html")); m = re.search(r"Mode T \(s\) mX % ΣmX % mY % ΣmY % 1 ([\d.]+) [\d.]+ [\d.]+ [\d.]+ [\d.]+ 2 ([\d.]+)", t_rep)
    if m: T_st = f"{float(m.group(2)):.2f} / {float(m.group(1)):.2f} (modes 2 / 1)"
    Q.append(row("Fundamental periods (s)", T_st or "—", (" / ".join(f"{d['T1']:.2f}" for d in po["directions"].values()) if po else "—"), (f"{nl['modal']['T1x']:.2f} / {nl['modal']['T1y']:.2f}" if nl else "—"),
                 (f"gate {'ok' if dd.get('gate', {}).get('ok') else 'FAIL'}" if dd else "—"), "Independent model builds of the same package; the hinge model is the design model with springs added."))
    if st["V_kip"]:
        # NL-R2-17: a mixed-system building has its own design V per direction (from the pushover package's per-direction basis)
        _pd = {k: d["p695"].get("V_design_kip") for k, d in po["directions"].items()} if (po and any(d["p695"].get("per_direction_basis") for d in po["directions"].values())) else None
        _vd = lambda k: (_pd or {}).get(k) or st["V_kip"]
        Q.append(row("Design lateral force (kip)", (f"{st['V_kip']:,.0f} seismic" if not _pd else " / ".join(f"{v:,.0f}" for v in _pd.values()) + " seismic (" + " / ".join(_pd) + ", per direction)")
                     + (f" · {st['wind_X']:,.0f} / {st['wind_Y']:,.0f} wind" if st["wind_X"] else ""),
                     (" / ".join(f"V<sub>y</sub> {d['nsp']['BSE-2N']['Vy']:,.0f}" for d in po["directions"].values()) if po else "—"), "—", "λ = 1.0 on each combination" if dd else "—",
                     ("Effective yield strength is " + " / ".join(f"{d['nsp']['BSE-2N']['Vy']/_vd(k):.1f}" for k, d in po["directions"].items()) + " × the R-reduced design shear.") if po else ""))
    if po:
        Q.append(row("System strength / overstrength", f"Ω<sub>0</sub> = {fmt(po['basis'].get('Om0'), 1)}", f"V<sub>max</sub> {vmx} kip · Ω {om}", "—",
                     (f"λ<sub>u</sub> {min(r['lambda_u'] for r in dd['runs'] if r['kind'] != 'gravity'):.2f}–{max(r['lambda_u'] for r in dd['runs'] if r['kind'] != 'gravity'):.2f} (lateral cases)" if dd and any(r['kind'] != 'gravity' for r in dd['runs']) else "—"),
                     "Ω is measured at the system level without R, Ω<sub>0</sub> or C<sub>d</sub>. The DDM λ<sub>u</sub> of a lateral case scales gravity with the lateral pattern and is not an overstrength."))
        dt_row = " / ".join(f"{d['nsp']['BSE-2N']['target_disp_in']:.1f}" for d in po["directions"].values())
        nl_roof = (f"mean {roof_mean[0]:.1f} / {roof_mean[1]:.1f}" if roof_mean else ("not computed" if nl else "—"))
        rd = ""
        if nl and roof_mean and len(po["directions"]) == 2:
            devs = [(d["nsp"]["BSE-2N"]["target_disp_in"] - roof_mean[i]) / roof_mean[i] * 100 for i, d in enumerate(po["directions"].values())]
            rd = "The coefficient-method δ<sub>t</sub> sits " + " and ".join(f"{abs(v):.0f}% {'above' if v > 0 else 'below'}" for v in devs) + " the record mean (X, Y); the suite adds the record-to-record scatter."
        Q.append(row("MCE<sub>R</sub>-level roof displacement (in)", "—", f"δ<sub>t</sub> {dt_row}", nl_roof, "—", rd))
    if st["drift_X"] or po or nl:
        Q.append(row("Max storey drift", (f"design {design_drift_max(st, 'X'):.2f}% / {design_drift_max(st, 'Y'):.2f}% (DE, C<sub>d</sub>δ<sub>e</sub>/I<sub>e</sub>)" if design_drift_max(st) is not None else "—"),
                     (" / ".join((f"{100*d['acceptance']['BSE-2N']['max_story_drift']:.2f}%" if d['acceptance']['BSE-2N'].get('max_story_drift') is not None else "δ<sub>t</sub> not reached") for d in po["directions"].values()) + " at δ<sub>t</sub> BSE-2N" if po else "—"),
                     (f"mean {max(mean_X):.2f}% / {max(mean_Y):.2f}% (peaks {max(max_X):.2f}% / {max(max_Y):.2f}%)" if mean_X else ("not computed — no acceptable record" if nl else "—")), "—",
                     (f"Chapter 16 mean limit {pct(nl['limits']['mean_limit'])} for Risk Category {rc.replace('_','/')}" + (f"; ASCE 7 design limit {st['drift_limit_pct']:.2f}%." if st["drift_limit_pct"] else ".") if nl else "")))
    if nl:
        Q.append(row("Deformation-controlled components", "—", (" / ".join(f"CP D/C {lv_txt(d, 'BSE-2N', 'CP')}" for d in po["directions"].values()) if po else "—"),
                     f"mean CP D/C {worst_def['DC_CP']:.2f} · valid-range {worst_def['DC_valid']:.2f}" if worst_def else "—", "—", "Both nonlinear seismic methods use the same hinge and brace backbones; NLRHA checks the mean of the record peaks per group (16.4.2.2)."))
        Q.append(row("Force-controlled columns", (f"D/C ≤ {max(x['DC'] for x in st['members'] if 'col' in x['id']):.2f}" if any('col' in x['id'] for x in st['members']) else "—"), "P<sub>G</sub>/P<sub>ye</sub> screened (> 0.6 → force-controlled)",
                     f"D/C {worst_fc['DC']:.2f} ({worst_fc['section']})" if worst_fc else "—", (f"λ<sub>u</sub> {summary['ddm']['lambda_u']:.2f} ({html.escape(summary['ddm']['governing'])})" if dd else "—"), ("Chapter 16 16.4.2.1 (both equations, γ = 1.3) on the mean column axial force; concurrent flexure (H1-1) only where it is force-controlled (P<sub>G</sub>/P<sub>ye</sub> > 0.6) — deformation-controlled flexure is judged by 16.4.2.2"
                      if (c39 := (nl.get('verdict') or {}).get('column_flexure_interaction') or 'informative') == 'informative' else
                      ("Chapter 16 16.4.2.1 (both equations, γ = 1.3) on the mean column axial force; deformation-controlled flexure by AISC 342-22 C3-9 / C3-10 / C3-11 (ruling 7: M<sub>Cx</sub> = min(M<sub>pcex</sub>, C3-12/C3-13), counted on the suite mean, column_flexure_interaction = ruling7"
                       + (f"; worst C3-9 {nl['verdict']['worst_C3_9']:.2f}" if (nl.get('verdict') or {}).get('worst_C3_9') is not None else "")
                       + "; H1-1-form envelope informative only, not counted)"
                       if c39 == 'ruling7' else
                      "Chapter 16 16.4.2.1 (both equations, γ = 1.3) on the mean column axial force with concurrent flexure (H1-1; AISC 342 C3-9 in the verdict, column_flexure_interaction = verdict)"))
                     + ((f"; 16.4.2.1 Exception 2 (Eqs. 16.4-3/16.4-4, E<sub>mc</sub>, factor 1.0{'' if c39 == 'informative' else (', with AISC 342 C3-9 / C3-10 / C3-11 by ruling 7' if c39 == 'ruling7' else ', with the concurrent moments by AISC 342 C3-9, m = 1')}) for {x2['n_columns']} column group(s) whose axial force is limited by the yield mechanism (default check D/C {nl['verdict'].get('worst_FC_DC_default') or 0:.2f})")
                        if (x2 := (nl.get('verdict') or {}).get('FC_exception_2') or {}).get('used') else "")      # NL-R2-16
                     + ((f"; AISC 342-22 C3.4a.2b (C3-9) — informative, not part of the ASCE 7 Chapter 16 verdict (16.4.2 classifies only; 16.4.2.2 judges deformation-controlled flexure by its valid range): worst {nl['verdict']['worst_C3_9_info']:.2f}"
                         + (f" ({nl['verdict'].get('worst_C3_9_info_column')})" if nl['verdict'].get('worst_C3_9_info_column') else ""))
                        if (c39 == 'informative' and (nl.get('verdict') or {}).get('worst_C3_9_info') is not None) else "")      # NL-R2-16 (round 4)
                     + "; the DDM asks the gravity-system question directly."))
    Q.append(row("Component parameters", "AISC 360/341 cited per member", ("verified · " + html.escape(str(prm.get("source", ""))[:90])) if po and po.get("params_verified") else ("UNVERIFIED placeholders" if po else "—"),
                 ("same file" if nl else "—"), (f"φ<sub>s</sub> {gov['phi'].get('status', '')}" if dd and checked else "—"), "Parameters live with the job outputs (pushover/hinge_params_used.json); the bots query the standards through Query file manager."))

    # ---------------- figures
    figs = []
    if po:
        _vd = {k: d["p695"].get("V_design_kip") for k, d in po["directions"].items()} if any(d["p695"].get("per_direction_basis") for d in po["directions"].values()) else None
        figs.append(f"<figure>{svg_curves(po, _vd or st['V_kip'] or po['basis'].get('V_design_kip'))}<figcaption>Capacity curves with the ASCE 41 target displacements and the R-reduced design base shear.</figcaption></figure>")
    if po or nl or st["drift_X"]:
        # direction with the larger NLRHA mean drift (else pushover, else Y)
        dirn = "Y"
        if nl and mean_X: dirn = "X" if max(mean_X) > max(mean_Y) else "Y"
        elif po: dirn = max(po["directions"], key=lambda k: po["directions"][k]["acceptance"]["BSE-2N"].get("max_story_drift") or 0.0)
        ax = dirn[:1]                                     # B8 (nsp): pushes are X, X-, Y, Y-; the linear and NLRHA drifts are per axis
        if po and dirn not in po["directions"]:           # NLRHA picked the axis: the worse pushover sense of that axis
            _ds = [k for k in po["directions"] if k[:1] == ax]
            dirn = max(_ds, key=lambda k: po["directions"][k]["acceptance"]["BSE-2N"].get("max_story_drift") or 0.0) if _ds else dirn
        stp = (st["drift_X"] if ax == "X" else st["drift_Y"]) if st["drift_X"] else None
        pop = [100 * x["drift_ratio"] for x in po["directions"][dirn]["acceptance"]["BSE-2N"]["story_drifts"]] if po and dirn in po["directions"] else None
        figs.append(f"<figure>{svg_drifts(stp, pop, (mean_X if ax == 'X' else mean_Y) if (nl and mean_X) else None, (max_X if ax == 'X' else max_Y) if (nl and mean_X) else None, 100*nl['limits']['mean_limit'] if nl else None, st['drift_limit_pct'], dirn)}"
                    f"<figcaption>Storey drift profiles, direction {dirn}: design drift, pushover at δ<sub>t</sub> BSE-2N, Chapter 16 suite mean and record maximum, with the ASCE 7 design limit and the Chapter 16 mean limit.</figcaption></figure>")
    if dd:
        grav = [r for r in dd["runs"] if r["kind"] == "gravity"]; lat = [r for r in dd["runs"] if r["kind"] != "gravity"]
        sel = []
        if grav: sel.append((min(grav, key=lambda r: r["lambda_u"]), "var(--gold)", "gravity"))
        for kind, col in (("seismic", "var(--hot)"), ("wind", "var(--steel)")):
            c = [r for r in lat if r["kind"] == kind]
            if c: sel.append((min(c, key=lambda r: r["lambda_u"]), col, kind))
        figs.append(f"<figure>{svg_lambda(sel)}<figcaption>λ–Δ curves of the governing gravity, seismic and wind combinations (peak marked). Proportional λ scales gravity with the lateral pattern.</figcaption></figure>")

    # ---------------- detail tables
    det = []
    if nl:
        det.append(f"<h3>Chapter 16 records (period range {nl['ground_motions']['T_lower']:.2f}–{nl['ground_motions']['T_upper']:.2f} s, suite mean / target ≥ {nl['ground_motions']['min_ratio_in_range']:.3f})</h3><div class=\"tbl\"><table><tr><th>Record</th><th class=\"num\">SF</th><th class=\"num\">peak storey drift</th><th class=\"num\">peak roof X / Y (in)</th><th class=\"num\">residual</th><th>16.4.1.1</th></tr>")
        for r in recs:
            s_ = ("acceptable" if not r["unacceptable"] else pill("warn", "unacceptable") + " " + html.escape("; ".join(r["flags"]))) + (' <span class="k">retried at a finer step</span>' if r.get("retry") else "")
            roofs = (f"{r['peak_roof_in'][0]:.1f} / {r['peak_roof_in'][1]:.1f}") if r["peak_roof_in"] else "—"
            det.append(f'<tr><td>{html.escape(r["label"])}</td><td class="num">{r["sf"]:.2f}</td><td class="num">{pct(r["peak_drift"]) if r["converged"] else "—"}</td><td class="num">{roofs}</td><td class="num">{pct(r["residual"]) if r["residual"] is not None else "—"}</td><td>{s_}</td></tr>')
        det.append("</table></div>")
        det.append('<h3>Element checks (16.4.2) — worst groups</h3><div class="tbl"><table><tr><th>Group</th><th class="num">mean peak deformation</th><th class="num">CP</th><th class="num">D/C CP</th><th class="num">D/C b</th></tr>')
        for g in sorted(dg, key=lambda g: -g["DC_CP"])[:8]:
            if g["kind"] == "brace":
                det.append(f'<tr><td>brace · {g["section"]} · z = {g["z_in"]:.0f} in ({g["n"]})</td><td class="num">{g["Qu_comp_in"]:.3f} / {g["Qu_tens_in"]:.3f} in (c / t)</td><td class="num">{g["CP_comp"]:.3f} / {g["CP_tens"]:.3f}</td><td class="num">{g["DC_CP"]:.2f}</td><td class="num">{g["DC_valid"]:.2f}</td></tr>')
            else:
                det.append(f'<tr><td>{g["kind"]} · {g["section"]} · z = {g["z_in"]:.0f} in ({g["n"]})</td><td class="num">{g["Qu_rad"]:.4f} rad</td><td class="num">{g["CP"]:.4f}</td><td class="num">{g["DC_CP"]:.2f}</td><td class="num">{g["DC_valid"]:.2f}</td></tr>')
        det.append("</table></div>")
    if dd:
        det.append('<h3>DDM sweeps</h3><div class="tbl"><table><tr><th>Combination</th><th>kind</th><th class="num">λ<sub>u</sub></th><th class="num">first yield λ</th><th class="num">φ<sub>s</sub> class</th><th class="num">φ<sub>s</sub>λ<sub>u</sub></th><th>mechanism at the peak</th></tr>')
        for r in dd["runs"]:
            chk = r["check"] or (None, "n/a"); ph = r["phi"]
            det.append(f'<tr><td>{html.escape(r["label"])}</td><td>{r["kind"]}</td><td class="num">{r["lambda_u"]:.2f}</td><td class="num">{fmt(r.get("first_yield"))}</td><td class="num">{ph.get("cls")} · {fmt(ph.get("phi_s"))}</td><td class="num">{fmt(chk[0])} {chk[1]}</td><td>{html.escape(r["cls"]["mechanism"][:95])}</td></tr>')
        det.append("</table></div>")

    # ---------------- disclosures (from the tool outputs)
    disc = []
    # C1-10: the spectrum route of each nonlinear method (route, source / reason) -- recorded in their packages
    _routes = {}
    if po and po.get("spectrum_route"):
        _routes["pushover (NSP)"] = po["spectrum_route"]
    if nl and (nl.get("ground_motions") or {}).get("spectrum_route"):
        _routes["NLRHA target"] = nl["ground_motions"]["spectrum_route"]
    for k, r in _routes.items():
        disc.append("Spectrum route, %s: %s" % (k, html.escape(r.get("text") or r.get("route") or "")))
    if _routes:
        summary["spectrum_route"] = {k: dict(route=r.get("route"), source=r.get("source"), reason=r.get("reason"), TL_s=r.get("TL_s"),
                                             forced_fallback=r.get("forced_fallback", False)) for k, r in _routes.items()}
        if len({r.get("route") for r in _routes.values()}) > 1:
            disc.append("<b>The NSP and the NLRHA used different spectrum routes</b> -- their target demands are not on the same basis.")
    if po:
        pcr = (po.get("numerics") or {}).get("post_cap_ratio")
        if pcr and pcr > 0.2: disc.append(f"Pushover / NLRHA hinge backbones: post-capping descent spread over {pcr:.2f}a (tail-protocol rung 3, default 0.15a).")
        for k, v in tails.items():
            if v and v not in ("captured", "component_limit"): disc.append(f"Push {k}: descending branch {v} — δ<sub>u</sub> and μ<sub>T</sub> are lower bounds.")
        if not po.get("params_verified"):
            disc.append("Pushover / NLRHA component parameters are UNVERIFIED placeholders (red banner in both reports).")
            from pushover import params_schema as _PSn
            _nc = _PSn.not_collected_note(job)
            if _nc:
                disc.append(html.escape(_nc))
                summary["spec_values"] = {"collected": False, "opted_out": True, "statement": _nc}
    if nl:
        d_ = nl["ch16"].get("damping", {})
        disc.append(f"Chapter 16 integration: {d_.get('integrator', 'newmark').upper()}, dt {d_.get('dt_s', 0.02)} s, ξ {100*d_.get('xi_used', 0.025):.1f}%; cyclic deterioration Λ = 0 (16.3.1 open item).")
        for r in recs:
            if r.get("retry"): disc.append(f"Record {html.escape(r['label'])}: re-run at a finer time step after non-convergence ({'converged' if r['converged'] else 'still non-converged'}).")
    if dd:
        provs = sorted({r["phi"].get("status", "") for r in dd["runs"] if r["phi"].get("phi_s") is not None})
        disc.append("DDM φ<sub>s</sub> classes used: " + ", ".join(f"{r['phi']['cls']} = {fmt(r['phi']['phi_s'])} ({r['phi'].get('status', '')})" for r in {r['phi']['cls']: r for r in dd['runs'] if r['phi'].get('phi_s') is not None}.values()) + ".")

    from pushover import existing as _EX                          # NL-R2-04 (warning only)
    _exist = _EX.existing_structure(job)
    exist_banner = _EX.banner_html(_exist, "every nonlinear check on this sheet (pushover, NLRHA, DDM)")
    if _exist:
        summary["existing_structure"] = dict(_exist, statement=_EX.warning_text(_exist, "every nonlinear check on this sheet (pushover, NLRHA, DDM)"))
    from pushover import user_designed as _UD                     # user-designed building (HR build-only)
    _ud = _UD.info(job)
    exist_banner += _UD.banner_html(_ud, "every nonlinear check on this sheet (pushover, NLRHA, DDM)")
    if _ud:
        summary["user_designed"] = dict(confirmed=_ud["confirmed"], accepted_defaults=_ud["accepted_defaults"],
                                        warnings=_ud["warnings"], source=_ud["source"],
                                        statement=_UD.warning_text(_ud, "every nonlinear check on this sheet (pushover, NLRHA, DDM)"))
        disc.insert(0, "USER-DESIGNED building (HR build-only): design basis supplied by the user, not checked by Steltic HR (banner at the top).")
        disc.insert(0, "EXISTING STRUCTURE declared by the package: assessed with NEW-building criteria, not an ASCE 41 evaluation (banner at the top).")
    # ex8-nl-r1: a run made on the FALLBACK design basis because cfg.py could not be executed (--allow-cfg-fallback)
    _cfgfb = None
    try:
        _fbp = os.path.join(job, "cfg_fallback.json")
        if os.path.exists(_fbp):
            _cfgfb = json.load(open(_fbp, encoding="utf-8"))
    except (OSError, ValueError):
        _cfgfb = {"statement": "cfg_fallback.json present but unreadable: the run may have used the fallback design basis"}
    if _cfgfb:
        summary["cfg_fallback"] = _cfgfb
        exist_banner += ('<div class="banner cfg-fallback" style="border:2px solid #b00020;background:#fdecea;color:#5f0010;'
                         'padding:10px 12px;margin:10px 0;font-weight:600">FALLBACK DESIGN BASIS: '
                         + html.escape(str(_cfgfb.get("problem_text") or "")) + " -- " + html.escape(str(_cfgfb.get("statement") or "")) + "</div>")
        disc.insert(0, "FALLBACK DESIGN BASIS (cfg.py not executable, --allow-cfg-fallback): " + html.escape(str(_cfgfb.get("problem_text") or "")))
    # NL-R2-L2 follow-up: an engine that refused the package up front (system not supported) is NOT EVALUATED, said so
    ne_banner = ""
    if not_evaluated:
        summary["not_evaluated"] = dict(not_evaluated)
        for k in not_evaluated:
            if k in summary and not summary[k]:
                summary[k] = dict(status="NOT EVALUATED", reason=not_evaluated[k])
        ne_banner = ('<div class="banner not-evaluated" style="border:2px solid #8a6d00;background:#fff8e1;color:#4a3b00;'
                     'padding:10px 12px;margin:10px 0;font-weight:600">NOT EVALUATED by this module: '
                     + "; ".join(f"<b>{html.escape(k)}</b> -- {html.escape(v)}" for k, v in not_evaluated.items()) + "</div>")
        disc.insert(0, "NOT EVALUATED: " + "; ".join(f"{k}: {v}" for k, v in not_evaluated.items()))
    css = open(os.path.join(_HERE, "four_analyses.css"), encoding="utf-8").read()
    title = title or f"{name} Four Analyses"
    sys_ = basis.get("system") or (st["capacity_design"].get("system") if isinstance(st["capacity_design"], dict) else "") or ""
    hn = None
    if nl and nl["basis"].get("heights_in"): hn = sum(nl["basis"]["heights_in"]) / 12
    elif po and po.get("gravity"): hn = po["gravity"][-1]["z_in"] / 12
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{html.escape(title)}</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Condensed:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&display=swap">
<style>{css}</style></head><body>
<div class="wrap">
<header class="tb">
  <div class="main">
    <div class="eyebrow">Steltic_nonlinear · {html.escape(name)} · four solution packages</div>
    <h1>{html.escape(name)}: the design package and its three nonlinear checks, side by side</h1>
    <p class="lede">The Steltic member design (AISC 360/341 LRFD) and the three SNL analyses run on the same package — the Pushover Analyst (ASCE 41-23 NSP with AISC 342-22 component parameters), the Non Linear Dynamic analysis (ASCE 7-22 Chapter 16) and the DDM system-capacity analysis (GMNIA). Every number on this sheet is read from the package files; the readings are rule-based. The engineering narrative that interprets them is the SNL bot's, delivered with this sheet.</p>
  </div>
  <div class="meta">
    <div>Building</div><div>{html.escape(name)}{f' · h<sub>n</sub> = {hn:.0f} ft' if hn else ''}{f' · W = {basis["W_kip"]:,.0f} kip' if basis.get('W_kip') else ''}</div>
    <div>System</div><div>{html.escape(str(sys_))} · R {fmt(basis.get('R'), 1)} · C<sub>d</sub> {fmt(basis.get('Cd'), 1)} · Ω<sub>0</sub> {fmt(basis.get('Om0'), 1)}</div>
    <div>Site / RC</div><div>S<sub>DS</sub> {fmt(basis.get('SDS'))} g · S<sub>D1</sub> {fmt(basis.get('SD1'))} g · Risk Category {rc.replace('_', '/')} · I<sub>e</sub> {fmt(basis.get('Ie'), 2)}</div>
    <div>Packages</div><div>report.html · pushover/ · nlrha/ · ddm_report.html · steltic_viewer_bundle.html</div>
    <div>Date</div><div>{date} · not for construction</div>
  </div>
</header>
{exist_banner}
{ne_banner}

<section class="sheet">
  <div class="sheet-head"><h2>Four verdicts on the same steel</h2><span class="no">SHEET 1</span></div>
  <div class="tiles">
    <div class="tile"><div class="who">Steltic</div><div class="what">AISC 360/341-22 LRFD · ASCE 7-22 Ch. 12</div><div class="v">{st_v}</div><div class="vl">{st_vl}</div><div class="foot">{'. '.join(st_foot)}.</div></div>
    <div class="tile po"><div class="who">Pushover Analyst</div><div class="what">ASCE 41-23 NSP · AISC 342-22</div><div class="v">{po_v}</div><div class="vl">{po_vl}</div><div class="foot">{po_foot}</div></div>
    <div class="tile nl"><div class="who">Non Linear Dynamic</div><div class="what">ASCE 7-22 Chapter 16 NLRHA</div><div class="v">{nl_v}</div><div class="vl">{nl_vl}</div><div class="foot">{nl_foot}</div></div>
    <div class="tile ddm"><div class="who">DDM (GMNIA)</div><div class="what">system capacity · φ<sub>s</sub>λ<sub>u</sub> ≥ 1</div><div class="v">{dd_v}</div><div class="vl">{dd_vl}</div><div class="foot">{dd_foot}</div></div>
  </div>
</section>

<section class="sheet">
  <div class="sheet-head"><h2>What each package answers</h2><span class="no">SHEET 2</span></div>
  <div class="tbl"><table>
    <tr><th></th><th>Steltic {pill('st','design')}</th><th>Pushover {pill('po','NSP')}</th><th>NLRHA {pill('nl','Ch. 16')}</th><th>DDM {pill('ddm','GMNIA')}</th></tr>
    <tr><td>Question</td><td>Does every member and connection have LRFD strength for every ASCE 7 combination, and does the R-reduced, C<sub>d</sub>-amplified drift meet Table 12.12-1?</td><td>Which mechanism forms, how strong is the system, and does the deformation at the ASCE 41 target displacement satisfy the BPON levels for the Risk Category ({RC_BPON_NOTE[rc]})?</td><td>Under ≥ 11 MCE<sub>R</sub> pairs, are mean storey drifts within 2 × Table 12.12-1, are the responses acceptable, and are elements within their deformation / force limits?</td><td>By how much can each factored combination be scaled before the imperfect, residual-stressed structure loses stability?</td></tr>
    <tr><td>Demand</td><td>Elastic P-Δ analysis, R-reduced seismic, factored wind; the full §2.3 combination set</td><td>First-mode push; δ<sub>t</sub> = C<sub>0</sub>C<sub>1</sub>C<sub>2</sub>S<sub>a</sub>T<sub>e</sub>²/4π² (ASCE 41-23 Eq. 7-29); BSE-2N = MCE<sub>R</sub></td><td>Recorded pairs, both components, RotD100-scaled to 1.5 × the design spectrum, ±10% orientation balance</td><td>The same combinations applied proportionally with a load factor λ</td></tr>
    <tr><td>Capacity</td><td>AISC 360 φR<sub>n</sub>; AISC 341 capacity design; AISC 358 connections</td><td>Concentrated hinges (AISC 342-22 Ch. C tables) and phenomenological braces; F<sub>ye</sub> = R<sub>y</sub>F<sub>y</sub></td><td>Same hinge/brace model; CP and valid range b per group; force-controlled columns by Eq. 16.4-1, γ = 1.3</td><td>Fibre sections with residual stresses, L/1000 bows, H/500 out-of-plumb; peak of the λ–Δ curve</td></tr>
    <tr><td>Uses R, Ω<sub>0</sub>, C<sub>d</sub>?</td><td>Yes</td><td>No — reports Ω and μ<sub>T</sub></td><td>No — direct MCE<sub>R</sub> demand</td><td>No — φ<sub>s</sub> by target reliability</td></tr>
    <tr><td>Cannot see</td><td>Mechanism, hinge rotations, real overstrength, MCE<sub>R</sub>-level drift</td><td>Higher modes, cyclic demand, duration, record scatter, dynamic instability</td><td>Gravity-only and wind limit states; anything beyond the records; foundations</td><td>Dynamic response and cyclic degradation; it scales the code load pattern, gravity included</td></tr>
    <tr><td>Spec authority</td><td>AISC 360-22, 341-22, 358-22; ASCE 7-22 Ch. 11–12</td><td>ASCE 41-23 Ch. 7 → AISC 342-22 Ch. C (via ASCE 7 §1.3.1.3)</td><td>ASCE 7-22 Ch. 16; AISC 342-22 for component models</td><td>AISC 360-22 App. 1 §1.3; φ<sub>s</sub> from the Sydney system-reliability calibrations</td></tr>
  </table></div>
</section>

<section class="sheet">
  <div class="sheet-head"><h2>The same quantities, four ways</h2><span class="no">SHEET 3</span></div>
  <div class="tbl"><table><tr><th>Quantity</th><th class="num">Steltic</th><th class="num">Pushover</th><th class="num">NLRHA</th><th class="num">DDM</th><th>Reading</th></tr>{''.join(Q)}</table></div>
  {''.join(figs)}
</section>

<section class="sheet">
  <div class="sheet-head"><h2>Suite and sweeps in full</h2><span class="no">SHEET 4</span></div>
  {''.join(det) if det else '<p class="na">No NLRHA or DDM results in this job folder.</p>'}
</section>

<section class="sheet">
  <div class="sheet-head"><h2>Disclosures read from the outputs</h2><span class="no">SHEET 5</span></div>
  <ul>{''.join(f'<li>{d}</li>' for d in disc) or '<li class="na">none</li>'}</ul>
  <p class="src">Files: report.html · viewer_3d.html · pushover/ (pushover_report.html, pushover_package.json, hinge_params_used.json, pushover_viewer_3d.html) · nlrha/ (nlrha_report.html, nlrha_package.json, gm_scaling.json, nlrha_viewer_3d.html) · ddm_report.html, ddm_results.json, ddm_viewer_3d.html · steltic_viewer_bundle.html · snl_summary.json · this sheet.</p>
  <div class="disc">Prototype analyses produced by analysis engines and AI agents (Steltic_nonlinear). Not for construction. Every result requires review and sealing by a licensed professional engineer; the ASCE 7-22 Chapter 16 procedure additionally requires project-specific design criteria (16.1.4) and independent design review (16.5). φ<sub>s</sub> is a literature value with no specification clause.</div>
</section>
</div></body></html>"""
    out = os.path.join(job, out_name)
    open(out, "w", encoding="utf-8").write(doc)
    json.dump(summary, open(os.path.join(job, "snl_summary.json"), "w"), indent=1, default=str)
    return out
