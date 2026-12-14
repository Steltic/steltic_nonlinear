"""report.py -- nlrha_report.html (self-contained) + nlrha_package.json: the Chapter 16 supplement to the Steltic
AISC package and the Pushover supplement."""
from __future__ import annotations
import base64, datetime, io, json, os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pushover import package_reader as PR

CSS = """
body{font-family:Georgia,'Times New Roman',serif;max-width:1080px;margin:32px auto;padding:0 20px;color:#1b1b1b;line-height:1.45}
h1{font-size:26px;margin-bottom:2px} h2{font-size:19px;border-bottom:2px solid #333;padding-bottom:3px;margin-top:34px} h3{font-size:15px;margin-bottom:4px}
.sub{color:#555;font-size:14px} table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0 14px} th,td{border:1px solid #bbb;padding:4px 7px;text-align:right}
th{background:#eee} td:first-child,th:first-child{text-align:left} .banner{background:#b3261e;color:#fff;padding:10px 14px;font-weight:bold;margin:14px 0;border-radius:4px}
.ok{background:#2e7d32;color:#fff;padding:2px 6px;border-radius:3px;font-size:12px} .ng{background:#b3261e;color:#fff;padding:2px 6px;border-radius:3px;font-size:12px}
.warn{background:#f0ad4e;color:#000;padding:2px 6px;border-radius:3px;font-size:12px} .note{background:#f6f6f6;border-left:4px solid #999;padding:8px 12px;font-size:13px;margin:10px 0}
figure{margin:12px 0} figcaption{font-size:12.5px;color:#444} img{max-width:100%} code{font-family:Consolas,monospace;font-size:12.5px;background:#f2f2f2;padding:1px 3px}
"""



# NL-R2-16 (round 4, Ch. 16 column check): one sentence of basis for the informative AISC 342 C3-9 (user decision)
C3_9_BASIS = ("ASCE 7-22 16.4.2 takes only the classification of actions from ASCE 41; 16.4.2.1 checks the force-controlled "
              "column axial force and 16.4.2.2 judges deformation-controlled flexure by its valid range of modelling, so "
              "AISC 342-22 C3.4a.2b (C3-9 with m = 1 and M<sub>CE</sub>, C3-10) is not part of the Chapter 16 verdict")


# Final 2026-12-11 (item A): the counted ruling-7 reading (nlrha.acceptance.RULING7_BASIS), the default
C3_9_RULING7 = ("AISC 342-22 C3.4a.2.b C3-9 (m<sub>x</sub> = m<sub>y</sub> = 1) with M<sub>Cx</sub> = min(M<sub>pcex</sub> at P<sub>UF</sub> by C3-5/C3-6, "
                "C3-12/C3-13 on M<sub>CxLTB</sub> / M<sub>CxLB</sub> where those limit states apply) and M<sub>Cy</sub> = M<sub>pcey</sub> at P<sub>UF</sub>, "
                "C3-10 and C3-11, P<sub>UF</sub> = the Eq. (16.4-1) compression -- <b>counted</b> on the 16.4 suite mean at the acceptance precision "
                "(ruling 7; interpretive step: 'M<sub>Cx</sub> at P<sub>UF</sub>' read as M<sub>pcex</sub>); per-record values disclosed, not counted "
                "(16.4.1.1 item 3 names force-controlled actions only); the non-concurrent H1-1-form envelope (ruling B) is informative only, not counted. "
                "Runs at 60c97e20 / c86cb29 scored C3-9 as informative")


def c3_9_setting(v):
    """'ruling7' | 'informative' | 'verdict' (ch16_params force_controlled.column_flexure_interaction) as recorded in the
    verdict; a verdict without the key (older builds) was 'informative'."""
    return (v or {}).get("column_flexure_interaction") or "informative"


def _dc_pass(dc):
    """B29: the acceptance precision (2 dp default) used by the verdict, for the per-row tag."""
    from pushover import acceptance_rounding as _AR
    return bool(_AR.dc_ok(dc)) if dc is not None else None

def _png(fig):
    b = io.BytesIO(); fig.savefig(b, format="png", dpi=130, bbox_inches="tight"); plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode("ascii")


def _tag(ok, a="PASS", b="NG"):
    if ok is None:
        return '<span class="warn">not computed</span>'
    return '<span class="ok">%s</span>' % a if ok else '<span class="ng">%s</span>' % b


def _pct(v, nd=2):
    """'1.23%' -- or 'not computed' for None / NaN (NL-20: never 'nan%' or a fallback '0.00%')."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "not computed"
    return ("%.*f%%" % (nd, 100 * x)) if np.isfinite(x) else "not computed"


def _redesign_html(acc):
    """RF-6: the redesign-target list (every failing 16.4.1.1 item and suite check, located) -- the first rows here,
    the complete list in nlrha_package.json `redesign_targets`."""
    import html as _h
    from . import redesign as RD
    rt = (acc or {}).get("redesign_targets")
    if not rt:
        return ""
    if rt.get("error"):
        return "<h3>Redesign targets</h3><p class='warn'>Not computed: %s</p>" % _h.escape(str(rt["error"]))
    if not rt.get("any"):
        return "<h3>Redesign targets</h3><p>None: no 16.4.1.1 item and no suite check fails.</p>"
    rows = RD.display_rows(rt, limit=0)
    show = rows[:40]
    out = ["<h3>Redesign targets (for the re-design by HR Steel)</h3><p>Every failing 16.4.1.1 item and suite check of this run, located "
           "(placements: %s; governing %s). D/C at 2 decimals; the item-3 groups use the complete per-record list (the table in section 4 shows "
           "the first %d lines per record). %d row(s)%s; the complete list with element tags is <code>redesign_targets</code> in nlrha_package.json.</p>"
           % (_h.escape(", ".join(rt.get("placements") or [])), _h.escape(str(rt.get("governing_placement"))), 3, len(rows),
              (", first %d shown" % len(show)) if len(rows) > len(show) else ""),
           "<table><tr><th>Item</th><th>What</th><th>Where</th><th>Max</th><th>Governing record</th><th>Count</th></tr>"]
    out += ["<tr>%s</tr>" % "".join("<td>%s</td>" % _h.escape(str(c if c is not None else "—")) for c in r) for r in show]
    out.append("</table>")
    return "".join(out)


def _num(v, fmt="%.2f", none="—"):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return none
    return (fmt % x) if np.isfinite(x) else none


def spectrum_route_text(gm):
    """C1-10: the spectrum route of the scaling target, its source and reason, and the ordinates used."""
    r = (gm or {}).get("spectrum_route")
    if not r:
        return ("not recorded (results from a build before C1-10): the target was the two-period code spectrum unless "
                "--target mcer|cs was used; re-run to record the route")
    t = r.get("text") or ""
    if r.get("route") == "multi_period":
        t += " Ordinates (s: g): " + ", ".join("%g: %.3f" % (p, a) for p, a in zip(r.get("periods") or [], r.get("sa_mcer") or [])) + "."
    if r.get("forced_fallback"):
        t = "<b>" + t + "</b>"
    return t


def _route_short(gm):
    r = (gm or {}).get("spectrum_route")
    if not r:
        return "not recorded (older build)"
    if r.get("route") == "multi_period":
        return "multi-period MCE<sub>R</sub> (%s; %d ordinates; T<sub>L</sub> %.1f s)" % (r.get("source"), len(r.get("periods") or []), r.get("TL_s") or 0)
    return "two-period (%s)" % ("ASCE 7-22 11.4.5 Exception 2: no multi-period values available" if not r.get("forced_fallback") else "<b>" + (r.get("reason") or "") + "</b>")


def _selection_16_2_2(gm):
    """C1-25 -- the 16.2.2 selection condition stated in the verdict (reported, not a pass/fail: the tool cannot check
    the tectonic regime). Generic library without a site disaggregation -> OPEN ITEM."""
    gm = gm or {}
    if gm.get("deagg"):
        d = gm["deagg"]
        return ("ranked against the site disaggregation (M %.2f, R %.0f km); tectonic regime and pulse content rest on the "
                "library metadata -- <b>confirm against the project hazard</b> <small>(reported, not judged)</small>" % (d.get("M") or 0, d.get("R_km") or 0))
    return ('<span class="warn">OPEN ITEM</span> -- generic record set selected by spectral shape only; consistency of the '
            "records' tectonic regime, magnitudes and distances with the controlling hazard is <b>not checked</b> "
            "(run <code>nlrha hazard</code> for a located site) <small>(reported, not judged)</small>")


def _verdict_tag(v):
    st = v.get("status") or ("ACCEPTABLE" if v.get("overall") else "NOT ACCEPTABLE")
    cls = {"ACCEPTABLE": "ok", "NOT ACCEPTABLE": "ng"}.get(st, "warn")
    return '<span class="%s">%s</span>' % (cls, st)


def fig_scaling(gm):
    T = np.array(gm["periods"]); tgt = np.array(gm["target"]); mean = np.array(gm["suite_mean_rotd100"])
    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    for r in gm["selected"]:
        ax.plot(T, r["rotd100_scaled"], color="#9db3cc", lw=0.8)
    ax.plot(T, mean, color="#1a3d7c", lw=2.2, label="suite mean of scaled RotD100 (%d pairs)" % len(gm["selected"]))
    ax.plot(T, tgt, color="#b3261e", lw=2, label="target: " + (gm.get("target_label") or "MCE$_R$ (16.2.1.1 / 11.4.6)")[:60])
    ax.plot(T, 0.9 * tgt, color="#b3261e", lw=1, ls="--", label="0.9 × target (16.2.3.2 floor)")
    ax.axvspan(gm["T_lower"], gm["T_upper"], color="#f0ad4e", alpha=0.15, label="period range 16.2.3.1: %.2f–%.2f s" % (gm["T_lower"], gm["T_upper"]))
    ax.set_xscale("log"); ax.set_yscale("log"); ax.set_xlabel("period (s)"); ax.set_ylabel("Sa (g), 5% damped"); ax.grid(alpha=.3, which="both")
    ax.legend(fontsize=8); ax.set_title("Ground-motion selection and amplitude scaling", fontsize=11)
    return _png(fig)


def fig_drift(acc, results):
    n = len(acc["story"]); fig, axs = plt.subplots(1, 2, figsize=(8.4, 4.4), sharey=True)
    for d, ax in enumerate(axs):
        for r in results:
            if r.get("converged") and r.get("peak_story_drift"):
                ax.plot([100 * v[d] for v in r["peak_story_drift"]], range(1, n + 1), color="#9db3cc", lw=0.8)
        means = [s["mean_X" if d == 0 else "mean_Y"] for s in acc["story"]]
        if all(m is not None for m in means):
            ax.plot([100 * m for m in means], range(1, n + 1), color="#1a3d7c", lw=2.2, marker="o", label="suite mean (16.4)")
        else:
            ax.text(0.5, 0.5, "suite statistic not computed\n(no completed acceptable record)", transform=ax.transAxes, ha="center", va="center", color="#b3261e")
        ax.axvline(100 * acc["limits"]["mean_limit"], color="#b3261e", lw=1.5, ls="--", label="mean limit 16.4.1.2 = %.2f%%" % (100 * acc["limits"]["mean_limit"]))
        ax.axvline(100 * acc["limits"]["unacceptable_peak"], color="#b3261e", lw=1, ls=":", label="150% of mean limit (16.4.1.1)")
        ax.set_xlabel("peak transient story drift ratio (%%) — %s" % ("X" if d == 0 else "Y")); ax.grid(alpha=.3); ax.legend(fontsize=7.5)
    axs[0].set_ylabel("story"); fig.suptitle("Story drift: each record (grey) and the suite statistic", fontsize=11)
    return _png(fig)


def fig_brace(results, label):
    r = next((r for r in results if r.get("brace_hist")), None)
    if not r: return None
    h = np.array(r["brace_hist"]); fig, ax = plt.subplots(figsize=(5.2, 4))
    ax.plot(h[:, 0], h[:, 1], color="#1a3d7c", lw=0.9); ax.axhline(0, color="#999", lw=0.6); ax.axvline(0, color="#999", lw=0.6)
    ax.set_xlabel("axial deformation (in)"); ax.set_ylabel("axial force (kip)"); ax.grid(alpha=.3)
    ax.set_title("Sample brace hysteresis — %s, %s" % (label, r["label"][:30]), fontsize=10)
    return _png(fig)


def window_cell(w):
    """NL-R2-18: one record's analysed window and its spectral check, for the suite tables."""
    if not w:
        return "0 – 99.5% Arias + free vibration (not checked: results predate NL-R2-18)"
    c = w.get("check") or {}
    chk = ("not checked" if c.get("ok") is None else "Δ ≤ %.1f%% %s (%s, T %.2f s)%s" % (
        100 * (c.get("max_change") or 0), "ok" if c.get("ok") else "<b>&gt; %.0f%%</b>" % (100 * (c.get("tol") or 0.02)), c.get("at"), c.get("T") or 0,
        (" — widened %d step(s)%s" % (c["n_widened"], " to the full record" if c.get("full_record") else "")) if c.get("n_widened") else ""))
    trim = (" · trimmed (%s, saved %.1f s)" % (w.get("mode"), w.get("saved_s") or 0.0)) if w.get("trimmed") else (" · %s" % w["note"] if w.get("note") else "")
    return "%.2f – %.2f of %.1f + %.0f free vib.%s · %s" % (w["t_start"], w["t_sig"], w.get("record_s") or 0.0, w.get("free_vib_s") or 0.0, trim, chk)


def window_text(t):
    """NL-R2-18: the suite-level disclosure of the record windows (report section 3, 16.1.4 document)."""
    head = ("<b>Record trimming %s</b> (%s end%s): each record is integrated over %s %s of the Arias intensity of both components together, "
            "starting / stopping at a zero crossing with a %.1f s cosine taper outside that window, then %.0f s of free vibration (zero ground motion)."
            % (t["mode"].upper(), t["ends"], "s" if t["ends"] == "both" else "", "the window holding", {"standard": "0.1–99.5 %", "aggressive": "0.5–99 %"}.get(t["mode"], ""),
               t.get("taper_s") or 0.0, t.get("free_vib_s") or 0.0)) if t.get("mode") not in (None, "off") else \
           ("<b>Record window (no trimming):</b> each record is integrated from its start to the 99.5 %% Arias point of both components plus %.0f s." % (t.get("free_vib_s") or 0.0))
    return ("%s The end cut%s is checked: the 5 %%-damped spectra of the motion the analysis sees, up to the end of the analysis (both components and the maximum direction), "
            "stay within %.0f %% of the spectra of the full record followed by %.0f s of free vibration over the scaling range %.2f–%.2f s (16.2.3.2), or the window is widened step by "
            "step back to the full record and the free vibration lengthened (%d record(s) widened, %d still outside). Scale factors are those of the full records. Integrated %.0f s in all%s. Histories are plotted on the record's own time axis. "
            "Disclosed as a modification of the motions under 16.1.4."
            % (head, " (and any trimmed head)" if t.get("mode") not in (None, "off") else "", 100 * t["tol"], t.get("fv_ref_s", 30.0), t["period_range"][0], t["period_range"][1], t["n_widened"], t["n_check_failed"],
               t["integrated_s"], (" against %.0f s untrimmed (%.0f s, %.0f %% saved)" % (t["untrimmed_s"], t["saved_s"], 100 * t["saved_s"] / max(t["untrimmed_s"], 1e-9))) if t.get("mode") not in (None, "off") else ""))


def _fc_phi_heading(acc):
    """B1: the action classes and phi / B actually used for the columns."""
    rows = acc.get("force_controlled_columns") or []
    cl = sorted({(r.get("action_class") or "critical", r.get("phi", 0.9)) for r in rows})
    bs = sorted({str(r.get("B", 1.0)) for r in rows}) or ["1.0"]
    return "%s, B = %s" % (" · ".join("%s φ = %.2f" % (c, p) for c, p in cl) or "critical φ = 0.90", "/".join(bs))


def model_settings_html(st):
    """F4 (integration 2026-12): the element form and member subdivisions the RECORDS were built with (the record
    workers' own model statistics) and where each setting came from (argument / CLI-env / parameter file / default)."""
    import html as _h
    if not st or st.get("plasticity") is None:
        return ""
    def _src(k):
        return (" (%s)" % _h.escape(str(st[k]))) if st.get(k) else ""
    return ('<div class="note"><b>Model settings of the records:</b> element form %s%s; member subdivisions %s%s.</div>'
            % (_h.escape(str(st["plasticity"])), _src("plasticity_source"), _h.escape(str(st.get("member_nseg"))), _src("member_nseg_source")))


def stage_banner_html(outdir):
    """B6: the mesh-ladder stage of THIS analysis and its gate results, from <outdir>/ladder_stage.json (written by
    mesh_convergence.driver), else from the analysis-of-record pointer <outdir>/analysis_of_record.json; a run outside
    the ladder says so (results are then not mesh-converged)."""
    import html as _h
    st = None
    for f in ("ladder_stage.json", "analysis_of_record.json"):
        pth = os.path.join(str(outdir), f)
        if os.path.exists(pth):
            try:
                st = json.load(open(pth, encoding="utf-8")); break
            except Exception:                                       # noqa: BLE001
                st = None
    if not st:
        return ('<div class="note"><b>Model stage:</b> single <code>nlrha run</code> — not part of a <code>snl mesh-converge</code> ladder; the results are not mesh-converged '
                '(docs/FIBRE_MESH_CONVERGENCE.md).</div>')
    ga = st.get("gate_a") or {}; gb = st.get("gate_b") or {}
    return ('<div class="%s"><b>Model stage (mesh ladder):</b> %s%s · locked: %s · Gate A (suite): %s · Gate B (force-controlled): %s%s</div>'
            % ("note" if st.get("locked") else "banner", _h.escape(str(st.get("stage") or st.get("rung") or "?")),
               (" (%s)" % _h.escape(str(st["label"]))) if st.get("label") else "", "yes" if st.get("locked") else "NO — " + _h.escape(str(st.get("status") or "ladder not converged")),
               _h.escape(str(ga.get("reason") or ga.get("pass"))), _h.escape(str(gb.get("reason") or gb.get("pass"))),
               (" · ladder status: %s" % _h.escape(str(st["status"]))) if st.get("status") else ""))


def _ch16_source(ch16):
    src = (ch16 or {}).get("_source") or {}
    if not src:
        return "repository nlrha/ch16_params.json"
    return "%s %s (sha256 %s)%s" % (src.get("kind"), src.get("path"), str(src.get("sha256") or "")[:12], (" — " + src["note"]) if src.get("note") else "")


def _damping_text(results, ch16):
    """B16: what the Rayleigh stiffness term was applied to (from the run records; older runs: the legacy wording)."""
    d = next((r.get("damping") for r in results if isinstance(r.get("damping"), dict) and r["damping"].get("text")), None)
    xi = 100 * ch16["damping"]["xi_used"]
    if d:
        return d["text"]
    return ("%.1f%% Rayleigh at T<sub>1</sub> and 0.2 T<sub>1</sub>: mass term on all nodes, a1 × initial stiffness on the damping region of the model "
            "(results predate the B16 record — in fibre stages of earlier builds that region was every fibre element)" % xi)


def _torsion_text(acc):
    t = (acc or {}).get("accidental_torsion") or {}
    if not t:
        return "not applied (results predate the 16.3.4 option)"
    s = "%s — placements run: %s" % (t.get("note") or "", ", ".join(t.get("placements_run") or ["centre"]))
    if t.get("governing") and len(t.get("placements_run") or []) > 1:
        s += "; governing placement %s (centre of mass shifted %.0f%% of the plan dimension, one direction at a time)" % (t["governing"], 100 * float(t.get("eccentricity_ratio") or 0.05))
    if t.get("required") and len(t.get("placements_run") or []) <= 1:
        s += " — <b>REQUIRED but not run: verdict INCOMPLETE</b>"
    return s


def _torsion_open_item(acc):
    t = (acc or {}).get("accidental_torsion") or {}
    if not t:
        return "Accidental torsion (16.3.4) was not considered by this run (results predate the option); confirm the package has no Type 1 torsional irregularity."
    if len(t.get("placements_run") or []) > 1:
        return ("Accidental torsion (16.3.4) applied by five mass placements (centre, ±%.0f%% in X and in Y); the verdict is that of the governing placement %s (section 1a)."
                % (100 * float(t.get("eccentricity_ratio") or 0.05), t.get("governing")))
    return "Accidental torsion (16.3.4): %s; only the centre-of-mass placement was run%s." % (
        t.get("note"), " — 16.3.4 requires the shifted placements, so the verdict is INCOMPLETE" if t.get("required") else "")


def _collapse_text(ch16, acc):
    c = (ch16 or {}).get("collapse_drift_stop") or {}
    if not (c.get("apply") and c.get("drift")):
        return "off (default): a record runs to its end; collapse shows as non-convergence or drift beyond the valid range"
    n = ((acc or {}).get("verdict") or {}).get("n_collapse", 0)
    return "on: a record is stopped when a storey drift exceeds %.3f and counted as an unacceptable response (%d record(s) stopped)" % (float(c["drift"]), n)


def _fc_class_text(ch16, acc):
    v = ((acc or {}).get("verdict") or {})
    used = v.get("fc_action_classes") or {}
    cfg = ((ch16 or {}).get("force_controlled") or {}).get("action_class") or {}
    parts = []
    if isinstance(used.get("columns"), dict) and used["columns"]:
        parts.append("column elements: " + ", ".join("%d %s" % (n, k) for k, n in used["columns"].items()))
    else:
        parts.append("columns %s" % cfg.get("columns", "critical"))
    if used.get("table_basis"):
        parts.append("class basis (C1-23): %s" % used["table_basis"])
    for key in ("by_section", "by_group"):
        for k, x in (cfg.get(key) or {}).items():
            parts.append("%s %s" % (k, x))
    if used.get("ebf_braces"):
        parts.append("EBF braces %s" % used["ebf_braces"])
    if used.get("source"):
        parts.append("source: %s" % used["source"])
    if used.get("B_mode") is not None:
        parts.append("B = %s" % used["B_mode"])
    pr = v.get("fc_per_record") or {}
    s = "; ".join(parts)
    if pr:
        s += "; per-record exceedance counted as unacceptable: %s (%d record(s) exceed)" % ("yes" if pr.get("apply") else "NO (reported only)", pr.get("n_records_exceeding", 0))
    return s


def _gravity_system_open_item(acc):
    g = (acc or {}).get("gravity_system")
    if not g:
        return "16.4.2.3 gravity-system elements: not checked by this run."
    if g.get("error"):
        return "16.4.2.3 gravity-system check failed to run (%s)." % g["error"]
    items = list(g.get("open_items") or [])
    head = ("16.4.2.3 gravity-system columns: %d element(s), worst H1-1 D/C %s at the mean response (section 5a)." % (
        len(g.get("columns") or []), ("%.2f" % g["worst_DC"]) if g.get("worst_DC") is not None else "—"))
    return " ".join([head] + items)


def _gravity_text(ch16, grav_table, grav_split, acc):
    nlc = acc.get("no_live_case") or {}
    req = nlc.get("required", grav_split.get("no_live_case_needed"))
    if "share_L0_lt_100" not in grav_split:                     # results analysed before NL-13
        lg = ((acc.get("meta") or {}).get("legacy_gravity") or {}).get("split_framed") or {}
        return ("<b>these results used the pre-NL-13 gravity</b>: bounding-box level areas, a 20 psf live load on the top roof only, loads spread equally over every slave "
                "(Σ0.5L/ΣD = %.2f). On the framed floor plate Σ0.5L/ΣD = %s → no-live case %s. Re-run for the framed-area loads."
                % (grav_split["ratio"], _num(lg.get("ratio")), "required" if req else "not required (exception)"))
    return ("1.0 D + 0.5 L, L = %.0f%% of unreduced (≤100 psf) on the framed floor plate (%.0f ft<sup>2</sup>; floors at L<sub>0</sub>, roofs and set-back roofs at L<sub>r</sub> %s psf, "
            "included conservatively); %s · Σ0.5L/ΣD = %.2f, L<sub>0</sub> &lt; 100 psf over %.0f%% of the area → no-live case %s"
            % (100 * ch16["gravity"]["live_factor_le100psf"], sum(t.get("area_ft2", 0) for t in grav_table), (grav_split.get("basis") or {}).get("Lr_psf", "20"),
               _gravity_distribution(grav_split), grav_split["ratio"], 100 * grav_split["share_L0_lt_100"], "required" if req else "not required (exception)"))


def _gravity_distribution(grav_split):
    """Scope fix B3: how the 16.3.2 gravity was placed (results analysed before it: each bay at its column corners)."""
    d = (grav_split.get("basis") or {}).get("distribution")
    if not d or "nodal" in str(d):
        return "each bay lumped to its column corners (girder gravity moments not modelled)"
    return ("each bay's load on its edge beams as element loads (two-way 45-degree tributary; edges without a beam at their "
            "corner nodes), so beam hinges carry their gravity moment")


def _alg_damping_text(results, ch16):
    ad = next((r.get("algorithmic_damping") for r in results if r.get("algorithmic_damping")), None)
    if not ad:
        return "%s (algorithmic damping not quantified for these results)" % (ch16["damping"].get("integrator") or "HHT").upper()
    if ad.get("alpha") is None:
        return "Newmark average acceleration: no algorithmic damping"
    tot = 100 * ch16["damping"]["xi_used"] + 100 * (ad.get("xi_T1") or 0)
    return ("HHT α = %.2f at dt %.4f s: algorithmic damping %.3f%% at T<sub>1</sub>, %.3f%% at 0.2 T<sub>1</sub> (equivalent viscous, from the amplification matrix); "
            "viscous + algorithmic at T<sub>1</sub> = %.2f%% %s"
            % (ad["alpha"], ch16["damping"].get("dt_s", 0.02), 100 * (ad.get("xi_T1") or 0), 100 * (ad.get("xi_02T1") or 0), tot,
               "(≤ 2.5%)" if tot <= 100 * ch16["damping"]["xi_max"] + 1e-9 else '<span class="warn">exceeds the 2.5% of 16.3.5 — reduce dt or use Newmark</span>'))


_MODEL_STAT_KEYS = ("plasticity", "member_nseg", "plasticity_source", "member_nseg_source", "col", "beam", "brace", "brace_nonlinear", "brb", "brace_physical_theory", "links",
                    "force_controlled", "released_ends", "panel_zone_mode", "panel_zones", "rbs_remesh_beams", "degradation", "lambda_summary",
                    "col_minor_hinges", "column_minor_axis")                     # NL-R2-32


def _model_stats(results):
    """NL-R2-05: the element census of the model the records ran on (what the 16.1.4 criteria document reports)."""
    st = next((r.get("stats") for r in results if isinstance(r.get("stats"), dict) and r["stats"]), None) or {}
    return {k: st[k] for k in _MODEL_STAT_KEYS if k in st}


def write(outdir, pkg, ch16, prm, gm, results, acc, grav_table, grav_split, modal, elapsed_s, pushover_pkg=None):
    os.makedirs(outdir, exist_ok=True); b = pkg.basis; ts = datetime.datetime.now().isoformat(timespec="seconds")
    v = acc["verdict"]; H = []
    H.append("<style>%s</style><title>NLRHA supplement — %s</title>" % (CSS, pkg.name))
    H.append("<h1>Nonlinear response history (ASCE 7-22 Chapter 16) supplement — %s</h1>" % pkg.name)
    H.append('<div class="sub">Supplement to the Steltic AISC 360/341 package <code>%s</code> and its pushover supplement · generated %s · Non Linear Dynamic Bot prototype · %.0f s</div>' % (pkg.root.name, ts, elapsed_s))
    deg = next((r.get("stats", {}).get("degradation_16_3_1") for r in results if r.get("stats", {}).get("degradation_16_3_1")), None)
    from pushover import existing as _EX                          # NL-R2-04 (warning only)
    _exist = _EX.existing_structure(getattr(pkg, "root", None))
    H.append(_EX.banner_html(_exist, "the NLRHA (ASCE 7-22 Chapter 16)"))
    from pushover import user_designed as _UD                     # user-designed building (HR build-only)
    _ud = _UD.info(getattr(pkg, "root", None))
    H.append(_UD.banner_html(_ud, "the NLRHA (ASCE 7-22 Chapter 16)"))
    if not prm.get("verified"):
        import html as _html
        from pushover import params_schema as _PSn
        _nc = _PSn.not_collected_note(getattr(pkg, "root", None))
        H.append('<div class="banner">UNVERIFIED COMPONENT PARAMETERS — the hinge and brace backbones come from steltic_pushover/hinge_params.json (verified=false, ASCE 41 / AISC 342 placeholders). '
                 '%s%s</div>'
                 % ((_html.escape(_nc) + " ") if _nc else "",
                    "16.3.1 degradation: %s." % ("modelled for every component family" if deg["demonstrated"] else "NOT demonstrated — see section 1") if deg else
                    "Cyclic deterioration status unknown (results predate the 16.3.1 statement)."))
    import html as _html2
    # A25: the Chapter 16 rules are a one-time check of the converted text, not a run-time one
    H.append('<div class="note">The Chapter 16 rules this tool applies (spectrum, period range, scaling, gravity, damping, acceptance) were checked ONCE against the '
             'converted ASCE 7-22 text (pdf pp. 248–251, 2026-09-04; re-checks 2026-12-11, plans nlms-ADM-001 and nlfix-nlrha-001) — they are not re-read at run time. '
             'Rule file: %s.</div>' % _html2.escape(_ch16_source(ch16)))
    H.append('<div class="note"><b>Not for construction.</b> Prototype output produced by an AI-driven tool. Chapter 16 also requires the Chapter 12 linear analysis (16.1.2 — the Steltic package) and independent design review (16.5). Every result must be independently checked and sealed by a licensed professional engineer.</div>')

    H.append(stage_banner_html(outdir))                              # B6: mesh-ladder stage and gates of this analysis (or "single run")
    H.append(model_settings_html(_model_stats(results)))              # F4: element form and member subdivisions the records ran
    H.append("<h2>1. Verdict</h2><table><tr><th>16.4 criterion</th><th>Result</th><th>Clause · pdf p.</th></tr>")
    _ntr = sum(1 for p in acc["per_record"] if p.get("truncated"))
    H.append("<tr><td>Suite (16.2.2: ≥ 11 motions)</td><td>%d of %d records run · %d completed · %d failed to converge · %d incomplete (time-out) · %d not run%s %s</td><td>16.2.2 · 249</td></tr>"
             % (v["n_records"], v.get("n_suite", v["n_records"]), v.get("n_completed", v["n_records"]), v.get("n_nonconvergence", 0), v.get("n_incomplete", 0), v.get("n_not_run", 0),
                (" · %d stopped at the time limit / step budget (ch16 truncated_record = %s)" % (_ntr, next((p.get("truncated_policy") for p in acc["per_record"] if p.get("truncated")), "?"))) if _ntr else "",
                _tag(not (v.get("n_incomplete") or v.get("n_not_run") or v.get("n_suite", 11) < ch16["n_motions"]["min"]), "complete", "incomplete")))
    fpr = v.get("fc_per_record") or {}
    H.append("<tr><td>Unacceptable responses (16.4.1.1)</td><td>%d of %d records · allowed %d %s</td><td>16.4.1.1 · 250</td></tr>" % (v["n_unacceptable"], v["n_records"], v["unacceptable_allowed"], _tag(v["unacceptable_ok"])))
    if fpr:     # B1 (user default decision 2026-12-11, "ON, alongside mean check"): the PER-RECORD screen, labelled apart from the 16.4.2.1 mean check
        recs = sorted((fpr.get("records") or {}).keys())
        H.append("<tr><td>Force-controlled actions — <b>per record</b> (16.4.1.1 item 3 (B1): a record whose own peak demand on a Critical / Ordinary "
                 "force-controlled action exceeds φBR<sub>n</sub> is an unacceptable response; counts toward the line above)</td><td>%d record(s) exceeding%s — %s</td><td>16.4.1.1 · 250</td></tr>"
                 % (fpr.get("n_records_exceeding", 0), (": " + ", ".join(recs[:8]) + (" …" if len(recs) > 8 else "")) if recs else "",
                    "counted as unacceptable responses (default)" if fpr.get("apply") else "<b>reported, not counted</b> (per_record_unacceptable.apply = false)"))
    for key, what in (("unacceptable_item4", "item 4 (C1-11 / RF-19): gravity-beam shear connections beyond their AISC 342 Table C5.7 rotation capacity, per record"),
                      ("unacceptable_item6", "item 6 (C1-12): residual storey drift above 0.015 h<sub>sx</sub> (h<sub>n</sub> &gt; 240 ft), per record")):
        it = v.get(key)
        if it:
            H.append("<tr><td>Unacceptable responses, %s</td><td>%s</td><td>16.4.1.1 · 250</td></tr>"
                     % (what, ("%d record(s) flagged · %s" % (it.get("n_records", 0), it.get("basis"))) if it.get("status") == "evaluated" else
                        ("<b>NOT EVALUATED</b> — %s" % it.get("basis")) if it.get("status") == "not_evaluated" else
                        ("<b>switched off</b> — %s" % it.get("basis")) if it.get("status") == "off" else ("n/a — %s" % it.get("basis"))))
    H.append("<tr><td>Ground-motion selection (16.2.2: tectonic regime, magnitude, distance)</td><td>%s</td><td>16.2.2 · 249</td></tr>" % _selection_16_2_2(gm))   # C1-25
    for sc in v.get("suite_checks") or []:                          # B18: 16.2.3.2 / 16.2.4 in the verdict
        H.append("<tr><td>Ground-motion suite (%s)</td><td>%s %s</td><td>%s</td></tr>" % (sc["clause"], sc["text"], _tag(sc["ok"]) if sc["in_verdict"] else "<small>(reported only)</small>", sc["clause"]))
    bdl = acc["limits"].get("by_dir") or {}
    if bdl:                                                         # NL-R2-17: mixed systems -- each direction against its own limit
        mx = {d: max([st["mean_%s" % d] for st in acc["story"] if st.get("mean_%s" % d) is not None], default=None) for d in ("X", "Y")}
        H.append("<tr><td>Mean transient story drift ≤ limit (vertically aligned points), per direction (mixed systems, 12.2.2)</td><td>%s %s</td><td>16.4.1.2 · 250</td></tr>"
                 % (" · ".join("%s (%s): max mean %s vs limit %s (2 × Table 12.12-1 '%s')" % (d, x.get("system"), _pct(mx.get(d)), _pct(x["mean_limit"]), x.get("table_row"))
                               for d, x in sorted(bdl.items())), _tag(v["mean_drift_ok"])))
    else:
        H.append("<tr><td>Mean transient story drift ≤ limit (vertically aligned points)</td><td>max mean %s vs limit %s %s</td><td>16.4.1.2 · 250</td></tr>" % (_pct(v.get("mean_drift_max")), _pct(acc["limits"]["mean_limit"]), _tag(v["mean_drift_ok"])))
    H.append("<tr><td>Deformation-controlled elements (mean vs CP · vs valid range b)</td><td>%s · %s</td><td>16.4.2.2 · 251</td></tr>" % (_tag(v["deformation_ok"], "CP ok", "CP exceeded"), _tag(v["valid_range_ok"], "within b", "beyond b")))
    if (v.get("acceptance_rounding") or {}).get("decimals") is not None:        # B29: a practice setting, disclosed
        H.append("<tr><td>Acceptance rounding (practice setting, not a 16.4 rule)</td><td>%s</td><td>--</td></tr>" % v["acceptance_rounding"]["basis"])
    x2 = v.get("FC_exception_2") or {}
    c39 = c3_9_setting(v)
    H.append("<tr><td>Force-controlled columns — <b>suite mean</b> (16.4.2.1; governs element acceptance): " + ("axial force (flexure deformation-controlled: judged by 16.4.2.2); H1-1 with the transformed moments where flexure is force-controlled"
                                                     if c39 == "informative" else
                                                     ("axial force + AISC 342 C3-9 / C3-10 / C3-11 by ruling 7 (counted, Mean governs; column_flexure_interaction = ruling7); H1-1 where flexure is force-controlled"
                                                      if c39 == "ruling7" else "axial + concurrent flexure (H1-1; deformation-controlled flexure by AISC 342 C3-9/C3-10, column_flexure_interaction = verdict)"))
             + ", Eqs. (1.2+0.12S<sub>MS</sub>)D+0.5L+1.3I<sub>e</sub>(Q<sub>u</sub>−Q<sub>ns</sub>) and (0.9−0.12S<sub>MS</sub>)D+1.3I<sub>e</sub>(Q<sub>u</sub>−Q<sub>ns</sub>) ≤ φBR<sub>n</sub>%s</td><td>worst D/C %s %s%s</td><td>16.4.2.1%s · 251</td></tr>"
             % ((";<br><b>Exception 2</b> for %d column group(s) whose axial force is limited by a yield mechanism: (1.2+0.12S<sub>MS</sub>)D+0.5L+0.2S+E<sub>mc</sub> and (0.9−0.12S<sub>MS</sub>)D+E<sub>mc</sub> ≤ φBR<sub>n</sub> (Eqs. 16.4-3 / 16.4-4)%s" % (x2["n_columns"], "" if c39 == "informative" else (", the compression as P<sub>UF</sub> of AISC 342 C3-9 / C3-10 / C3-11 by ruling 7 with the analysed concurrent moments" if c39 == "ruling7" else ", the compression combined with the analysed concurrent moments by AISC 342 C3-9 (m = 1, M<sub>CE</sub>)"))) if x2.get("used") else "",
                _num(v.get("worst_FC_DC")), _tag(v["force_controlled_ok"]),
                ("<br><small>default check without Exception 2: worst D/C %s</small>" % _num(v.get("worst_FC_DC_default"))) if x2.get("used") else "",
                " Exc. 2" if x2.get("used") else ""))
    if c39 == "ruling7":                                            # final 2026-12-11, item A
        H.append("<tr><td>%s</td><td>worst C3-9 %s%s%s%s</td><td>AISC 342 C3.4a.2.b</td></tr>"
                 % (C3_9_RULING7, _num(v.get("worst_C3_9")), (" (%s)" % v["worst_C3_9_column"]) if v.get("worst_C3_9_column") else "",
                    ("<br><b>AXIAL FAILURE</b> (C3-9 not evaluable, D/C from the axial term, RF-18): %s" % ", ".join(v["columns_axial_failure"]))
                    if v.get("columns_axial_failure") else "",
                    ("<br><small>H1-1 form (ruling B), informative only, not counted: worst %s</small>" % _num(v.get("worst_H1_info"))) if v.get("worst_H1_info") is not None else ""))
    elif v.get("worst_C3_9_info") is not None or c39 == "verdict":   # NL-R2-16 (round 4, Ch. 16 column check)
        H.append("<tr><td>AISC 342-22 C3.4a.2b (C3-9, m = 1, M<sub>CE</sub>) on columns with deformation-controlled flexure — %s</td><td>worst %s%s</td><td>AISC 342 C3.4a.2b</td></tr>"
                 % ("<b>informative, not part of the ASCE 7 Chapter 16 verdict</b>" if c39 == "informative" else "<b>in the verdict</b> (column_flexure_interaction = verdict)",
                    _num(v.get("worst_C3_9_info")), (" (%s)" % v["worst_C3_9_info_column"]) if v.get("worst_C3_9_info_column") else ""))
    H.append("<tr><td>Residual drift (> 240 ft only)</td><td>%s</td><td>16.4.1.3 · 250</td></tr>" % ("n/a — h<sub>n</sub> = %.0f ft" % (acc["hn_in"] / 12) if not v["residual_applicable"] else _tag(v["residual_ok"])))
    nlc = acc.get("no_live_case") or {}
    H.append("<tr><td>Gravity without live load, 1.0 D (16.3.2)</td><td>%s</td><td>16.3.2 · 250</td></tr>"
             % ("not required (exception applies)" if not nlc.get("required") and not nlc.get("run") else
                ("run: %s" % _verdict_tag(nlc["verdict"])) if nlc.get("run") else '<span class="ng">REQUIRED, NOT RUN</span>'))
    gsy = acc.get("gravity_system")
    if gsy:                                                         # B20
        H.append("<tr><td>Gravity-system elements at the mean response (columns off the SFRS: H1-1, φ %.2f)</td><td>%d column element(s) · worst D/C %s %s%s</td><td>16.4.2.3 · 251</td></tr>"
                 % (gsy.get("phi", 0.9), len(gsy.get("columns") or []), _num(gsy.get("worst_DC")), _tag(gsy.get("ok")) if gsy.get("ok") is not None else "<small>(not evaluated)</small>",
                    "".join("<br><small>%s</small>" % x for x in gsy.get("open_items") or [])))
    tor = acc.get("accidental_torsion") or {}
    if tor:                                                         # B8
        H.append("<tr><td>Accidental torsion (16.3.4)</td><td>%s</td><td>16.3.4 · 250</td></tr>" % _torsion_text(acc))
    H.append("<tr><td><b>Overall</b></td><td><b>%s</b></td><td>16.4</td></tr></table>" % _verdict_tag(v))
    if len(tor.get("per_placement") or []) > 1:                     # B8: suite statistics per mass placement
        H.append("<h3>1a. Suite statistics per mass placement (16.3.4)</h3><table><tr><th>Placement</th><th>verdict</th><th>unacceptable</th><th>max mean drift</th><th>worst FC D/C</th></tr>")
        for q in tor["per_placement"]:
            H.append("<tr><td>%s%s</td><td>%s</td><td>%s of %s</td><td>%s</td><td>%s</td></tr>" % (q["placement"], " <b>(governing)</b>" if q["placement"] == tor.get("governing") else "",
                     q["status"], q["n_unacceptable"], q["n_records"], _pct(q.get("mean_drift_max")), _num(q.get("worst_FC_DC"))))
        H.append("</table>")
    if x2.get("used"):        # NL-R2-16: the use of 16.4.2.1 Exception 2 is stated on the face of the report
        H.append('<div class="note"><b>ASCE 7-22 16.4.2.1 Exception 2 was used</b> (user decision, 7 Oct 2026) for the axial force of these columns, which is limited by the yield '
                 'mechanism of the beams / braces framing into their column lines: %s. For them the verdict is Eqs. (16.4-3) / (16.4-4) with E<sub>mc</sub> (load factor 1.0) in place of '
                 'Eqs. (16.4-1) / (16.4-2) with 1.3 I<sub>e</sub>(Q<sub>u</sub>−Q<sub>ns</sub>)%s. The default check is reported beside it in section 5 '
                 '(worst default D/C %s). All other columns: default check.</div>' % ("; ".join(x2.get("members") or []),
                 ("; axial only — AISC 342-22 C3-9 with E<sub>mc</sub> and the concurrent moments is reported as informative" if c39 == "informative" else
                  ("; Exception 2 relaxes the axial demand only: the Eq. (16.4-3) compression is the P<sub>UF</sub> of AISC 342-22 C3-9 / C3-10 / C3-11 by ruling 7 with the analysed "
                   "concurrent moments, all counted (column_flexure_interaction = ruling7)" if c39 == "ruling7" else
                   "; Exception 2 relaxes the axial demand only: the Eq. (16.4-3) compression is combined with the analysed concurrent moments over M<sub>CE</sub> by AISC 342-22 C3-9 "
                   "(m = 1, C3.4a.2b), and C3-10 / C3-11 are kept (column_flexure_interaction = verdict)")), _num(v.get("worst_FC_DC_default"))))
    elif x2.get("apply") is False:
        H.append('<div class="note">16.4.2.1 Exception 2 is switched off (ch16_params force_controlled.exception_2.apply = false): every column is checked by Eqs. (16.4-1) / (16.4-2).</div>')
    if v.get("not_evaluated"):
        H.append('<div class="note"><b>Not evaluated / incomplete:</b><ul>%s</ul></div>' % "".join("<li>%s</li>" % w for w in v["not_evaluated"]))
    nr = acc.get("records_not_run") or []
    ea = (acc.get("meta") or {}).get("early_abort")
    if nr:
        H.append('<div class="note"><b>Records not run (%d of %d):</b> %s.%s</div>' % (len(nr), v.get("n_suite", len(nr)), "; ".join(str(x.get("label")) for x in nr),
                 (" Basis: %s." % ea["basis"]) if ea else ""))
    if deg:      # NL-10: ASCE 7-22 16.3.1 statement of the degradation in the hysteretic models (pushover.nonlinear_model / nlrha.model)
        H.append('<div class="%s"><b>16.3.1 Degradation in the hysteretic models — %s.</b><ul>%s</ul></div>'
                 % ("note" if deg["demonstrated"] else "banner", "included for every component family present" if deg["demonstrated"] else "NOT DEMONSTRATED",
                    "".join("<li>%s: %s %s</li>" % (i["component"], i["modelled"], "" if i["ok"] else "<b>[not modelled]</b>") for i in deg["items"])))

    H.append("<h2>2. Design basis and Chapter 16 inputs</h2><table><tr><th>Item</th><th>Value</th><th>Basis</th></tr>")
    SMS, SM1 = 1.5 * b.SDS, 1.5 * b.SD1
    bd = getattr(b, "by_dir", None) or {}                            # NL-R2-17: mixed systems -- the factors of each direction
    for lab, val, src in (("System", b.system if not bd else " · ".join("%s: %s" % (d, x.get("system")) for d, x in sorted(bd.items())), "cfg.py" if not bd else "per direction (12.2.2): " + b.sources.get("by_dir", "")),
                          ("S<sub>DS</sub> / S<sub>D1</sub> (g)", "%.2f / %.3f" % (b.SDS, b.SD1), "cfg.py"),
                          ("S<sub>MS</sub> / S<sub>M1</sub> (g) = 1.5 × design", "%.2f / %.3f" % (SMS, SM1), "16.2.1.1 → 11.4.6 (pdf 248, 107)"),
                          ("Target spectrum route (C1-10)", _route_short(gm), "11.4.5 / 11.4.5.1 / 11.4.5.2"),
                          ("R / C<sub>d</sub> / Ω<sub>0</sub> / I<sub>e</sub>", ("%s / %s / %s / %s" % (b.R, b.Cd, b.Om0, b.Ie)) if not bd else
                           " · ".join("%s: %s / %s / %s / %s" % (d, x.get("R"), x.get("Cd"), x.get("Om0"), b.Ie) for d, x in sorted(bd.items())),
                           "Table 12.2-1 row of the package" + (" for each direction (not used by the Chapter 16 analysis itself)" if bd else "")),
                          ("T<sub>1X</sub> / T<sub>1Y</sub> of hinge model (s)", "%.3f / %.3f" % (modal["T1x"], modal["T1y"]), "eigen, 16.2.3.1"),
                          ("Period range for scaling (s)", "%.2f – %.2f" % (gm["T_lower"], gm["T_upper"]), "16.2.3.1: ≤0.2 T<sub>min</sub> & 90% mass … ≥ 2 T<sub>max</sub>"),
                          ("Viscous damping", _damping_text(results, ch16), "16.3.5 (≤ 2.5%)"),
                          ("Gravity in the analysis", _gravity_text(ch16, grav_table, grav_split, acc), "16.3.2, 16.3.3"),
                          ("Numerical damping of the integrator", _alg_damping_text(results, ch16), "16.3.5 (disclosure)"),
                          ("Story drift", "absolute difference of the deflections of vertically aligned points at the top and bottom of each story (every plan point of the level above paired with the same point on the nearest level below; double-height spaces divided by their own height); maximum over the points"
                           + ("" if not any(r.get("drift_note") for r in results) else " — <b>these results predate it: drifts recomputed from the recorded master frames (rigid-body kinematics, frame sampling)</b>"), "16.4.1.2"),
                          ("P-Δ", "column P-Δ transforms retained from the design model; P-Δ load = the 16.3.2 gravity carried by the columns (%s)" % _gravity_distribution(grav_split), "16.3.3"),
                          ("Accidental torsion", _torsion_text(acc), "16.3.4"),
                          ("Collapse drift stop", _collapse_text(ch16, acc), "16.4.1.1 (option, B17)"),
                          ("Force-controlled action classes", _fc_class_text(ch16, acc), "11.2 / 16.4.2.1 (B1)")):
        H.append("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (lab, val, src))
    H.append("</table>")

    if grav_table and "area_ft2" in grav_table[0]:
        H.append("<h3>Gravity per level (16.3.2, with live load)</h3><table><tr><th>Level</th><th>z (in)</th><th>framed area (ft<sup>2</sup>) floor · roof</th><th>L<sub>0</sub> · L<sub>r</sub> (psf)</th><th>D (kip)</th><th>0.5L floor · roof (kip)</th><th>Q<sub>G</sub> (kip)</th><th>loaded nodes</th><th>area from</th></tr>")
        for t in grav_table:
            H.append("<tr><td>%s</td><td>%.0f</td><td>%s · %s</td><td>%s · %s</td><td>%.1f</td><td>%.1f · %.1f</td><td>%.1f</td><td>%s</td><td>%s</td></tr>"
                     % (t["level"], t["z_in"], t.get("floor_ft2"), t.get("roof_ft2"), _num(t.get("L0_psf"), "%.0f"), _num(t.get("Lr_psf"), "%.0f"), t["D_kip"],
                        t.get("Lexp_floor_kip", 0.0), t.get("Lexp_roof_kip", 0.0), t["QG_kip"], t.get("nodes"), t.get("method", "")))
        H.append("</table>")

    H.append("<h2>3. Ground motions (16.2)</h2>")
    H.append('<div class="note"><b>Target spectrum route (C1-10).</b> %s</div>' % spectrum_route_text(gm))
    H.append('<figure><img src="%s"><figcaption>Selected pairs (grey), suite mean of the maximum-direction spectra (blue) vs the MCE<sub>R</sub> target and its 90%% floor over the scaling range. Suite mean / target: min %.3f, mean %.3f %s. Orientation check 16.2.4 (±10%%): X %.2f, Y %.2f %s.</figcaption></figure>'
             % (fig_scaling(gm), gm["min_ratio_in_range"], gm["mean_ratio_in_range"], _tag(gm["passes_90pct"]), gm["orientation_dev_x"], gm["orientation_dev_y"], _tag(gm["orientation_ok"])))
    H.append("<table><tr><th>#</th><th>Earthquake · station</th><th>M</th><th>R<sub>rup</sub> km</th><th>Site</th><th>dt (s)</th><th>duration (s)</th><th>scale factor</th><th>comp → X</th><th>shape misfit σ<sub>ln</sub></th><th>pulse</th><th>analysed window (s) · spectral check</th></tr>")
    _f = lambda v, fmt: (fmt % v) if isinstance(v, (int, float)) else "—"
    for i, r in enumerate(gm["selected"]):
        H.append("<tr><td>%d</td><td>%s · %s</td><td>%s</td><td>%s</td><td>%s</td><td>%.4g</td><td>%.1f</td><td>%.2f</td><td>%s</td><td>%.2f</td><td>%s</td><td>%s</td></tr>"
                 % (i + 1, r.get("earthquake") or r["id"], r.get("station") or "", _f(r.get("M"), "%.1f"), _f(r.get("r_rup_km"), "%.1f"), r.get("site_class") or "—", r["dt"], r["duration_s"], r["sf"], r["comp1" if r["x_comp"] == 1 else "comp2"], r["shape_misfit"], "yes" if r.get("pulse") else "",
                    window_cell(r.get("window"))))
    sets = "; ".join("%s (%s pairs)" % (x.get("set"), x.get("n")) for x in gm.get("sets") or []) or "FEMA P-695 far-field set (22 pairs, PEER NGA as distributed by ATC-63)"
    if gm.get("deagg"):
        d = gm["deagg"]
        site_note = ("Target: %s. Selection ranked by spectral-shape fit plus a 16.2.2 consistency penalty on M and R against the disaggregation mean (M %.2f, R %.0f km, ε %.2f); %d records from a library of %d."
                     % (gm.get("target_label"), d.get("M") or 0, d.get("R_km") or 0, d.get("eps") or 0, len(gm["selected"]), gm.get("n_library", 0)))
        if gm.get("pulse_fraction"):
            site_note += " Near-fault share: %.0f%% of the suite reserved for pulse-type records (%d selected)%s." % (100 * gm["pulse_fraction"], gm.get("n_pulse", 0), (" — " + gm["pulse_note"]) if gm.get("pulse_note") else "")
    else:
        site_note = ("Target: %s. Selection by spectral-shape fit to the target over the scaling range; site class of the target from the package (S<sub>DS</sub>, S<sub>D1</sub>), not a site-specific study — 16.2.2 consistency of M / R / tectonic regime with the controlling hazard is <b>not</b> verified (open item; run <code>nlrha hazard</code> and <code>--target mcer|cs</code>)."
                     % (gm.get("target_label") or "MCE_R = 1.5 x design spectrum"))
    sfb = gm.get("sf_bounds")
    sf_txt = (" Scale factors bounded to %.2f–%.2f before scaling%s." % (sfb[0], sfb[1], (" — <b>%s</b>" % gm["sf_note"]) if gm.get("sf_note") else "")) if sfb else " Scale factors <b>unbounded</b> (no --sf-bounds)."
    H.append("</table><p>Record set: %s. One amplitude factor per pair; no spectral matching.%s %s</p>" % (sets, sf_txt, site_note))
    if gm.get("record_window"):
        H.append('<div class="note">%s</div>' % window_text(gm["record_window"]))

    H.append("<h2>4. Response per record</h2><table><tr><th>Record</th><th>SF</th><th>status</th><th>peak story drift</th><th>peak roof X / Y (in)</th><th>residual drift</th><th>unacceptable?</th><th>steps · s</th></tr>")
    st_lab = {"completed": "completed", "nonconvergence": "<span class='ng'>NO — failed to converge</span>", "incomplete": "<span class='warn'>incomplete (time-out)</span>"}
    for p in acc["per_record"]:
        st = p.get("status") or ("completed" if p["converged"] else "nonconvergence")
        pk = ("%.2f%%" % (100 * p["peak_drift"])) if p.get("peak_drift") is not None else (("≥ %.2f%% (partial)" % (100 * p["peak_drift_lower_bound"])) if p.get("peak_drift_lower_bound") is not None else "not computed")
        roof = p.get("peak_roof_in")
        H.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%d · %s</td></tr>"
                 % (p["label"], _num(p.get("sf")), st_lab.get(st, st) + (" (retried at dt/2)" if p.get("retry") else "")
                    + ((" — <span class='warn'>stopped at the %s at t = %s s</span> (%s)" % ("time limit" if p.get("truncated_by") == "time_limit" else "step budget",
                        _num(p.get("t_reached"), "%.2f"), {"unacceptable": "counted as an unacceptable response", "score_peaks": "scored on its peaks so far",
                                                          "incomplete": "not decided"}.get(p.get("truncated_policy"), p.get("truncated_policy"))))
                       if p.get("truncated") else ""), pk,
                    ("%.1f / %.1f" % tuple(roof)) if roof else "—", _pct(p.get("residual"), 3) if p.get("residual") is not None else "—",
                    ("<span class='ng'>YES</span> " + "; ".join(p["flags"])) if p["unacceptable"] else ("<span class='warn'>not decided</span> — " + str(p.get("reason") or "")) if p.get("incomplete") else
                    ("no — <span class='warn'>%s</span>" % p["truncated_note"]) if p.get("truncated_note") else "no",
                    p.get("steps") or 0, _num(p.get("seconds"), "%.0f")))
    for x in acc.get("records_not_run") or []:
        H.append("<tr><td>%s</td><td>—</td><td><span class='warn'>NOT RUN</span></td><td>not computed</td><td>—</td><td>—</td><td>—</td><td>—</td></tr>" % x.get("label"))
    H.append("</table>")
    if v.get("truncated_records"):                                # timelimit: every record stopped at the limit, listed and disclosed
        H.append('<div class="note"><b>Records stopped at the time limit (2 h per record) or as stuck (ch16 truncated_record = %s):</b><ul>%s</ul>'
                 'A record stopped at the limit is scored on the peaks it reached (the user\'s rule: the value at the limit is its value); the '
                 'part of the record after the stop was not analysed, so its peaks — and the suite statistics that include them — may '
                 'understate the demand of the full record. A genuine non-convergence is not treated this way: it remains an unacceptable '
                 'response (16.4.1.1 item 1).</div>'
                 % (v.get("truncated_record_policy"), "".join("<li>%s: %s</li>" % (t.get("label") or t["record"], t.get("note")) for t in v["truncated_records"])))
    H.append('<figure><img src="%s"><figcaption>Peak transient story drift per record and the suite statistic per 16.4 (mean, or 120%% of median ≥ mean when one unacceptable record is excluded). Limit = 2 × %.3f (Table 12.12-1 "%s", Risk Category %s%s) and, for h<sub>n</sub> > 100 ft, the 16.4.1.2 height formula, not taken below 0.03 h<sub>sx</sub> (%.2f%%). The printed floor reads 0.03 h<sub>n</sub>; the commentary gives 0.03 h<sub>sx</sub> and no errata is available locally, so the conservative h<sub>sx</sub> reading is used (user decision 2026-12-11; the online errata may be checked later). The 12.12.1.1 ρ division is a Chapter 12 rule not cited by 16.4.1.2 and is not applied.</figcaption></figure>'
             % (fig_drift(acc, results), acc["limits"].get("table_12_12_1", 0.02), acc["limits"].get("table_row") or "all other structures", acc["limits"].get("risk_category", "I_II").replace("_", "/"),
                ("; " + acc["limits"]["table_row_note"]) if acc["limits"].get("table_row_note") else "", 100 * acc["limits"]["mean_limit"]))
    fb = fig_brace(results, pkg.name)
    if fb: H.append('<figure><img src="%s"><figcaption>Axial force–deformation history of one brace under one record (brace model and its degradation: see the 16.3.1 statement in section 1).</figcaption></figure>' % fb)

    H.append("<h2>5. Element acceptance (16.4.2)</h2><h3>Deformation-controlled — mean of the per-record peaks (Q<sub>u</sub>) vs CP and vs the valid modelling range b</h3>")
    if any(r["kind"] == "brace" and not r.get("brb") for r in acc["deformation_groups"]):     # final 2026-12-11, item B
        H.append('<p class="note">Buckling braces (AISC 342-22 Table C3.4): Q<sub>u</sub> is the TOTAL axial deformation the brace monitor records; the CP limit shown is '
                 '&Delta;<sub>y</sub> + the Table C3.4 value because IO / LS / CP are PLASTIC axial deformations (C3.4a.1.b: plastic = total &minus; &Delta;<sub>y</sub>, '
                 '&Delta;<sub>y</sub> = &Delta;<sub>C</sub> / &Delta;<sub>T</sub> by Eqs. C3-2 / C3-1); the valid range b is the modelling parameter d = n&Delta;, a TOTAL '
                 'deformation (brace_axial.acceptance_measure = "total" restores the pre-2026-12-11 comparison). Basis of &Delta; (user decision 2026-12-11): '
                 '&Delta;<sub>C</sub> = P<sub>CE</sub>L<sub>c</sub>/(EA<sub>g</sub>) with P<sub>CE</sub> by AISC 360 Chapter E at F<sub>ye</sub>, the backbone buckling at P<sub>CE</sub>; '
                 'where the work-point element is longer than L<sub>c</sub>, its elastic part P<sub>CE</sub>L/(EA<sub>g</sub>) is subtracted and the plastic '
                 'allowances stay in &Delta;<sub>C</sub> units (not scaled by L/L<sub>c</sub>).</p>')
    H.append("<table><tr><th>Group</th><th>Section</th><th>elev. (in)</th><th>n</th><th>Q<sub>u</sub></th><th>CP limit</th><th>b (valid range)</th><th>D/C CP</th><th>D/C valid</th></tr>")
    for r in acc["deformation_groups"]:
        if r["kind"] == "brace":
            H.append("<tr><td>brace</td><td>%s</td><td>%d</td><td>%d</td><td>%.2f in comp · %.2f in tens</td><td>%.2f · %.2f in</td><td>%.2f · %.2f in</td><td>%.2f</td><td>%.2f</td></tr>"
                     % (r["section"], r["z_in"], r["n"], r["Qu_comp_in"], r["Qu_tens_in"], r["CP_comp"], r["CP_tens"], r["b_comp"], r["b_tens"], r["DC_CP"], r["DC_valid"]))
        elif r["kind"] == "link":         # NL-03: link shear spring -- plastic transverse displacement (in) = gamma_p x e
            H.append("<tr><td>EBF link (shear)</td><td>%s</td><td>%d</td><td>%d</td><td>%.3f in (γ<sub>p</sub>·e)</td><td>%.3f in</td><td>%.3f in</td><td>%.2f</td><td>%.2f</td></tr>"
                     % (r["section"], r["z_in"], r["n"], r["Qu_rad"], r["CP"], r["b"], r["DC_CP"], r["DC_valid"]))
        elif r["Qu_rad"] > 1e-5:
            H.append("<tr><td>%s hinge</td><td>%s</td><td>%d</td><td>%d</td><td>%.4f rad</td><td>%.4f</td><td>%.4f</td><td>%.2f</td><td>%.2f</td></tr>"
                     % (r["kind"] + (" (%s axis)" % r["axis"] if r.get("axis") else ""), r["section"], r["z_in"], r["n"], r["Qu_rad"], r["CP"], r["b"], r["DC_CP"], r["DC_valid"]))
    c39 = c3_9_setting(acc.get("verdict"))
    H.append("</table><h3>Force-controlled — columns: axial; %s (%s; F<sub>y</sub> from the component parameters)</h3>"
             % (("concurrent flexure only where it is force-controlled (AISC 360-22 H1-1 with the 16.4 demand); deformation-controlled flexure: 16.4.2.2" if c39 == "informative"
                else ("deformation-controlled flexure by AISC 342-22 C3-9 / C3-10 / C3-11, ruling 7, counted on the suite mean; force-controlled flexure by H1-1" if c39 == "ruling7"
                      else "with concurrent flexure (AISC 360-22 H1-1 ≡ AISC 342-22 C3-9/C3-12/C3-13; column_flexure_interaction = verdict)")),
                _fc_phi_heading(acc)))
    H.append("<table><tr><th>Section</th><th>elev. (in)</th><th>P<sub>u</sub> / P<sub>ns</sub> (kip)</th><th>P<sub>r</sub> (16.4-1) / T<sub>r</sub> (16.4-2)</th><th>φP<sub>n</sub> (E3) · KL/r</th>"
             "<th>M<sub>u</sub> major · minor (k-in)</th><th>flexure major · minor (class / model)</th><th>M capacity major · minor</th><th>default D/C axial · H1 comp · H1 tens · C3-10 → default D/C</th>"
             "<th>AISC 342-22 C3.4a.2b (C3-9, m = 1) · C3-10 — %s</th>"
             "<th>16.4.2.1 Exception 2: E<sub>mc</sub> comp / tens (kip) · P<sub>r</sub> (16.4-3) / T<sub>r</sub> (16.4-4) · D/C</th><th>verdict D/C · basis · governing</th></tr>"
             % ("informative, not part of the ASCE 7 Chapter 16 verdict" if c39 == "informative" else
                ("ruling 7, counted (suite mean) · C3-11; H1-1 form informative only, not counted" if c39 == "ruling7" else "in the verdict")))
    for r in acc["force_controlled_columns"]:
        e2 = r.get("exception_2")
        if e2 is None:
            x2c = "not evaluated"
        elif e2.get("qualifies"):
            x2c = (("%s / %s · %s / %s · <b>%s</b>" + ("" if e2.get("used", True) else (" <small>(not used: %s)</small>" % (
                        "the default check gives the lower D/C" if e2.get("moments_recorded", True) else "concurrent moments not recorded, C3-9 not evaluated")))
                    + "<br><small>C3-9 (m = 1) with E<sub>mc</sub> and the concurrent moments %s · %s k-in: %s" + (" (informative)" if c39 == "informative" else (" (ruling 7, counted)" if c39 == "ruling7" else "")) + "; axial 16.4-3 %s · 16.4-4 %s · C3-10 %s</small>"
                    + "<br><small>E<sub>mc</sub>: %s (mechanism statics %s / %s, %s; suite max of the analysis %s / %s)%s</small>")
                   % (_num(e2.get("Emc_c"), "%.0f"), _num(e2.get("Emc_t"), "%.0f"), _num(e2.get("Pr_16_4_3"), "%.0f"), _num(e2.get("Tr_16_4_4"), "%.0f"), _num(e2.get("DC")),
                      _num(e2.get("Mu_maj_C3_9"), "%.0f"), _num(e2.get("Mu_min_C3_9"), "%.0f"), _num(e2.get("DC_C3_9")), _num(e2.get("DC_16_4_3")), _num(e2.get("DC_16_4_4")), _num(e2.get("DC_C3_10")),
                      e2.get("Emc_basis", ""), _num(e2.get("Emc_mech_c"), "%.0f"), _num(e2.get("Emc_mech_t"), "%.0f"), e2.get("governing_c") or "", _num(e2.get("analysed_max_c"), "%.0f"),
                      _num(e2.get("analysed_max_t"), "%.0f"), ("; 0.2S = %.0f kip" % (0.2 * e2["S_kip"])) if e2.get("S_kip") else ""))
        else:
            x2c = "<small>not applicable: %s</small>" % (e2.get("reason") or "")
        dfm = "deformation" in (r.get("flexure_major"), r.get("flexure_minor"))
        if dfm and c39 == "ruling7":                               # final 2026-12-11, item A
            inf_c = ("<b>%s</b> · %s · %s%s" % ("AXIAL FAILURE" if r.get("axial_failure") else _num(r.get("DC_C3_9")), _num(r.get("DC_C3_10")), _num(r.get("DC_C3_11")),
                     ("<br><small>H1-1 form %s (informative only, not counted)</small>" % _num(r.get("DC_H1_info"))) if r.get("DC_H1_info") is not None else ""))
        else:
            inf_c = ("%s · %s" % (_num(r.get("DC_C3_9_info")), _num(r.get("DC_C3_10_info")))) if dfm else "— <small>(flexure force-controlled: H1-1 in the verdict)</small>"
        ax_only = dfm and c39 == "informative"
        H.append("<tr><td>%s</td><td>%.0f</td><td>%s / %s</td><td>%s / %s</td><td>%s · %s</td><td>%s · %s</td><td>%s · %s</td><td>%s · %s</td><td>%s · %s · %s · %s → %s</td><td>%s</td><td>%s</td><td>%s %s<br><small>%s</small><br><small>%s</small></td></tr>"
                 % (r["section"], r["z_in"], _num(r.get("Qu"), "%.0f"), _num(r.get("Qns"), "%.0f"), _num(r.get("demand"), "%.0f"), _num(r.get("demand_tension"), "%.0f"),
                    _num(r.get("phiBRn"), "%.0f"), _num(r.get("KLr"), "%.0f"), _num(r.get("Mu_maj"), "%.0f"), _num(r.get("Mu_min"), "%.0f"),
                    "%s / %s" % (r.get("flexure_major", "—"), (r.get("modelled") or {}).get("major", "?")), "%s / %s" % (r.get("flexure_minor", "—"), (r.get("modelled") or {}).get("minor", "?")),
                    ("M<sub>CE</sub> %s" if r.get("flexure_major") == "deformation" else "φM<sub>n</sub> %s") % _num(r.get("MCEx") if r.get("flexure_major") == "deformation" else r.get("phiMnx"), "%.0f"),
                    ("M<sub>CE</sub> %s" if r.get("flexure_minor") == "deformation" else "φM<sub>n</sub> %s") % _num(r.get("MCEy") if r.get("flexure_minor") == "deformation" else r.get("phiMny"), "%.0f"),
                    _num(r.get("DC_axial")), ("—" if ax_only else _num(r.get("DC_H1_comp"))), _num(r.get("DC_H1_tens")), ("—" if ax_only else _num(r.get("DC_C3_10"))),
                    _num(r.get("DC_default", r.get("DC"))), inf_c, x2c,
                    _num(r.get("DC")), _tag(_dc_pass(r["DC"]), "ok", "NG"), r.get("fc_basis", "16.4.2.1 Eqs. (16.4-1)/(16.4-2)"),
                    r.get("governing", "") + "".join("<br><span class='ng'>%s</span>" % f for f in (r.get("flags") or []))))
    H.append("</table>")
    if acc.get("force_controlled_ebf_braces"):                     # NL-R2-22
        _eb = acc["force_controlled_ebf_braces"][0]
        H.append("<h3>Force-controlled — EBF braces: axial (%s, AISC 341-22 Table A-1.7.3; AISC 342-22 E2.4a(b)), modelled elastic; "
                 "φ = %.2f (AISC 360-22 E3 on the design buckling length / D2 tension yielding), B = 1.0</h3>" % (_eb.get("action_class", "critical"), float(_eb.get("phi", 0.9))))
        H.append("<table><tr><th>Section</th><th>elev. (in)</th><th>P<sub>u</sub> comp / tens · P<sub>ns</sub> (kip)</th><th>P<sub>r</sub> (16.4-1) / T<sub>r</sub> (16.4-2)</th>"
                 "<th>φP<sub>n</sub> · L<sub>c</sub> (in) · KL/r</th><th>φF<sub>y</sub>A<sub>g</sub></th><th>D/C · governing</th></tr>")
        for r in acc["force_controlled_ebf_braces"]:
            H.append("<tr><td>%s</td><td>%.0f</td><td>%s / %s · %s</td><td>%s / %s</td><td>%s · %s · %s<br><small>%s</small></td><td>%s</td><td>%s %s<br><small>%s</small></td></tr>"
                     % (r["section"], r["z_in"], _num(r["Qu_comp"], "%.0f"), _num(r["Qu_tens"], "%.0f"), _num(r["Qns"], "%.0f"), _num(r["demand_comp"], "%.0f"),
                        _num(r["demand_tens"], "%.0f"), _num(r["phiPn"], "%.0f"), _num(r["Lc_in"], "%.0f"), _num(r["KLr"], "%.0f"), r.get("Lc_source") or "",
                        _num(r["phiTn"], "%.0f"), _num(r["DC"]), _tag(r["DC"] <= 1.0, "ok", "NG"), r["governing"]))
        H.append("</table>")
    H.append(_base_connections_html(acc))                         # RF-32
    if x2.get("apply", True) and acc["force_controlled_columns"]:
        H.append('<p class="note"><b>16.4.2.1 Exception 2 (Eqs. 16.4-3 / 16.4-4).</b> Applied to the axial force of a column when (1) its flexure is deformation-controlled on both axes '
                 '(AISC 342-22 C3.4) and the model represents that yielding, and (2) every member delivering vertical force to its column line at and above the column is a modelled '
                 'yielding component with a bounded backbone (beam hinges, braces, BRBs) or a beam pinned at that end — then the axial force is limited by the yield mechanism. '
                 'E<sub>mc</sub> = statics of the column line with every such component at its capacity in the model (expected strength F<sub>ye</sub> = R<sub>y</sub>F<sub>y</sub> with strain '
                 'hardening: beam M<sub>c</sub> = (M<sub>c</sub>/M<sub>y</sub>)M<sub>pe</sub> over the clear length between hinges; braces h·P<sub>ye</sub> in tension and P<sub>cre</sub> or 0.3 P<sub>cre</sub> in '
                 'compression = AISC 341-22 F2.3 analyses (a) and (b); BRBs ωQ<sub>CE</sub> / βωQ<sub>CE</sub>), sway in X, in Y and in both together (AISC 341-22 D1.4a, F2.3), and never less '
                 'than the suite maximum the analysis delivered. Load factor 1.0 on E<sub>mc</sub>; φ = 0.9 and B = 1.0 as for 16.4-1; R<sub>n</sub> = P<sub>n</sub> (AISC 360 E3) / F<sub>y</sub>A<sub>g</sub> (D2); '
                 'D and 0.5L from the model\'s gravity state as in the default check; S = roof snow tributary to the column line (%s). %s '
                 'Columns that do not meet (1) and (2) keep the default check (reason in the table).%s</p>'
                 % (x2.get("snow_basis") or "S = 0",
                    ("The Exception-2 verdict is axial (16.4-3 / 16.4-4); AISC 342-22 C3-9 with E<sub>mc</sub> and the analysed concurrent moments (per record the largest concurrent moment pair in "
                     "compression and the most utilised concurrent instant; 16.4 suite statistic) over M<sub>CE</sub>, m = 1, and C3-10 are reported as informative." if c39 == "informative" else
                     "Exception 2 relaxes the axial demand only: the Eq. (16.4-3) compression is the P<sub>UF</sub> of AISC 342-22 C3-9 / C3-10 / C3-11 by ruling 7 with the analysed concurrent "
                     "moments (per record the worse of the largest concurrent moment pair in compression and the most utilised concurrent instant; 16.4 suite statistic over the records), "
                     "all counted (column_flexure_interaction = ruling7); in net tension (16.4-4) the moment is judged by the hinge rotation (16.4.2.2)." if c39 == "ruling7" else
                     "Exception 2 relaxes the axial demand only: the Eq. (16.4-3) compression is combined with the analysed concurrent moments (per record the largest concurrent moment pair "
                     "in compression and the most utilised concurrent instant; 16.4 suite statistic over the records) over M<sub>CE</sub> by AISC 342-22 C3-9 with m<sub>x</sub> = m<sub>y</sub> = 1 "
                     "(column_flexure_interaction = verdict); C3-10 and C3-11 are kept; in net tension (16.4-4) the moment is judged by the hinge rotation (16.4.2.2)."),
                    (" " + x2["note"]) if x2.get("note") else ""))
    H.append('<p class="note">Q<sub>ns</sub> is the gravity state of the nonlinear model itself (16.3.2 loads), split into D and 0.5L by the level totals. '
             'Flexure is classified per AISC 342-22 C3.4 (ASCE 41-23 7.5): deformation-controlled for P<sub>G</sub>/P<sub>ye</sub> ≤ 0.6 — the column\'s 16.4.2.1 check is then its axial force, and its moments are a deformation-controlled action judged by the hinge rotation against the valid range (16.4.2.2); '
             'force-controlled above (moments transformed by the 16.4.2.1 equations, resisted by φM<sub>n</sub>: F2 with C<sub>b</sub> = 1, F3/F6, H1-1 interaction). '
             'AISC 342-22 C3.4a.2b (C3-9 with the analysed moment over the expected strength M<sub>CE</sub>, F<sub>ye</sub> = R<sub>y</sub>F<sub>y</sub>, m = 1, compression only; C3-10): ' + (
                 '<b>informative</b> — %s. Active setting: ch16_params force_controlled.column_flexure_interaction = "informative" ("verdict" puts C3-9 / C3-10 in the verdict). ' % C3_9_BASIS
                 if c39 == "informative" else '%s. Active setting: ch16_params force_controlled.column_flexure_interaction = "ruling7" (options "informative", "verdict"). ' % C3_9_RULING7
                 if c39 == "ruling7" else '<b>in the verdict</b> — active setting ch16_params force_controlled.column_flexure_interaction = "verdict" (default "ruling7"; "informative": %s). ' % C3_9_BASIS) +
             'Unbraced lengths (E2 L<sub>c</sub> per axis, F2 L<sub>b</sub>): the HR design\'s column bracing where design/calc_package.json gives it (brace points or L<sub>cx</sub>/L<sub>cy</sub>/L<sub>b</sub>, listed in the notes), otherwise K = 1 with the column length about both axes and L<sub>b</sub> = column length. '
             'Concentrated-hinge (IMK) columns carry an independent uniaxial spring about each axis (NL-R2-32; minor axis: M<sub>pcey</sub> by AISC 342-22 Eqs. C3-7/C3-8 for W shapes, C3-5/C3-6 with M<sub>pey</sub> for HSS, Table C3.6 a/b/c; switch: column_flexure.minor_axis_hinge), so the minor-axis moment in this check is capped by its spring. '
             'A deformation-controlled axis modelled elastic (the minor axis of concentrated-hinge columns when column_flexure.minor_axis_hinge = false) whose moment exceeds M<sub>CE</sub> is flagged: the model cannot represent that yielding (16.3.1). '
             'Peaks of P, M<sub>major</sub> and M<sub>minor</sub> are taken independently per record (not concurrent) — conservative.%s</p>'
             % ((" Notes: " + "; ".join(acc["fc_notes"])) if acc.get("fc_notes") else ""))
    if gsy and gsy.get("columns"):                                  # B20
        H.append("<h3>5a. Gravity-system elements (16.4.2.3) — mean over the acceptable records of the record-peak concurrent compression state, AISC 360-22 H1-1, φ %.2f, B = 1</h3>" % gsy.get("phi", 0.9))
        H.append("<table><tr><th>Section</th><th>x · y · z (in)</th><th>records</th><th>P mean (kip)</th><th>M major · minor mean (k-in)</th><th>φP<sub>n</sub></th><th>φM<sub>n</sub> major · minor</th><th>D/C</th></tr>")
        for r in sorted(gsy["columns"], key=lambda r: -(r["DC"] or 0))[:40]:
            H.append("<tr><td>%s</td><td>%.0f · %.0f · %.0f</td><td>%d</td><td>%s</td><td>%s · %s</td><td>%s</td><td>%s · %s</td><td>%s %s</td></tr>"
                     % (r["section"], r["x_in"], r["y_in"], r["z_in"], r["n_records"], _num(r["P_mean"], "%.0f"), _num(r["Mmaj_mean"], "%.0f"), _num(r["Mmin_mean"], "%.0f"),
                        _num(r["phiPn"], "%.0f"), _num(r["phiMnx"], "%.0f"), _num(r["phiMny"], "%.0f"), _num(r["DC"]), _tag(r["ok"], "ok", "NG")))
        H.append("</table>")
        if gsy.get("beams"):
            H.append("<p>Gravity beams (released at both ends): mean storey drift as the shear-connection rotation demand — %s.</p>" % "; ".join(
                "storey %d: %d beam(s), %s%s" % (b["story"], b["n_beams"], _pct(b["rotation_demand_rad"]), (" vs %.3f rad %s <small>(%s%s)</small>" % (b["capacity_rad"], _tag(b["ok"]), ", ".join(b.get("capacity_source") or []),
                                                                  "; RF-19 default geometry" if b.get("default_geometry") else "")) if b.get("capacity_rad") is not None else " — no capacity")
                for b in gsy["beams"]))
    if nlc.get("run"):
        vn = nlc["verdict"]
        H.append("<h3>Analysis without live load (1.0 D, 16.3.2)</h3><table><tr><th>Criterion</th><th>Result</th></tr>")
        H.append("<tr><td>Unacceptable responses</td><td>%d of %d (allowed %d) %s</td></tr>" % (vn["n_unacceptable"], vn["n_records"], vn["unacceptable_allowed"], _tag(vn["unacceptable_ok"])))
        H.append("<tr><td>Mean story drift</td><td>max %s %s</td></tr>" % (_pct(vn.get("mean_drift_max")), _tag(vn["mean_drift_ok"])))
        H.append("<tr><td>Deformation-controlled · valid range</td><td>%s · %s</td></tr>" % (_tag(vn["deformation_ok"], "CP ok", "CP exceeded"), _tag(vn["valid_range_ok"], "within b", "beyond b")))
        H.append("<tr><td>Force-controlled columns</td><td>worst D/C %s %s%s</td></tr>" % (_num(vn.get("worst_FC_DC")), _tag(vn["force_controlled_ok"]),
                 (" (16.4.2.1 Exception 2 for %d column group(s); default check %s)" % ((vn.get("FC_exception_2") or {}).get("n_columns", 0), _num(vn.get("worst_FC_DC_default"))))
                 if (vn.get("FC_exception_2") or {}).get("used") else ""))
        H.append("<tr><td>Case verdict</td><td>%s</td></tr></table>" % _verdict_tag(vn))

    H.append(_redesign_html(acc))                                    # RF-6
    H.append("<h2>6. What this adds to the linear and pushover packages</h2>")
    if pushover_pkg:
        H.append("<table><tr><th>Quantity</th><th>Steltic (linear, R-reduced)</th><th>Pushover (ASCE 41 NSP)</th><th>NLRHA (Ch. 16, MCE<sub>R</sub>)</th></tr>")
        for d in ("X", "Y"):
            P = pushover_pkg["directions"].get(d, {})
            n2 = P.get("nsp", {}).get("BSE-2N", {}); a2 = P.get("acceptance", {}).get("BSE-2N", {})
            md = [s["mean_%s" % d] for s in acc["story"] if s.get("mean_%s" % d) is not None]
            mean_d = max(md) if md else None
            roofs = [r["peak_roof_in"][0 if d == "X" else 1] for r in results if r.get("converged") and r.get("peak_roof_in")]
            H.append("<tr><td>MCE<sub>R</sub>-level roof displacement — %s</td><td>C<sub>d</sub>δ<sub>e</sub>: see Ch. 8 of report.html</td><td>δ<sub>t</sub> BSE-2N = %s in</td><td>mean of peaks = %s in</td></tr>"
                     % (d, _num(n2.get("target_disp_in"), "%.1f", "not computed"), _num(float(np.mean(roofs)) if roofs else None, "%.1f", "not computed")))
            H.append("<tr><td>Max story drift at MCE<sub>R</sub> — %s</td><td>—</td><td>%s</td><td>%s (suite statistic)</td></tr>" % (d, _pct(a2.get("max_story_drift")), _pct(mean_d)))
            db = PR.dir_basis(b, d)                                   # NL-R2-17: the direction's own V and R (mixed systems)
            H.append("<tr><td>Overstrength / demand — %s</td><td>V = %s kip (R = %s%s)</td><td>Ω = %.1f, V<sub>max</sub> = %.0f kip</td><td>direct MCE<sub>R</sub> demand; no R, Ω<sub>0</sub>, C<sub>d</sub></td></tr>"
                     % (d, db["V_design_kip"], db["R"], (", %s" % db["system"]) if db["per_direction"] else "", P.get("p695", {}).get("Omega", float("nan")), P.get("p695", {}).get("Vmax_kip", float("nan"))))
        H.append("</table>")
    H.append("<h2>7. Open items before this supplement is issued</h2><ol>")
    for it in ("Component backbones are unverified placeholders (steltic_pushover/hinge_params.json) — retrieve ASCE 41-23 / AISC 342-22 through Query file manager; confirm the cyclic-deterioration parameters (16.3.1).",
               ("Ground-motion selection uses spectral-shape fit to a code spectrum; 16.2.2 consistency with the site's controlling M, R and tectonic regime needs the project hazard (or a site-specific Method 2 spectrum)." if not gm.get("deagg")
                else "Ground motions were ranked against the site disaggregation (16.2.2) and scaled to a site-specific target; the tectonic-regime match and any pulse-type share rest on the library's metadata — confirm them against the project hazard report."),
               "Gravity follows the framed floor plate (bays rebuilt from the package geometry; " + _gravity_distribution(grav_split) + "); the no-live-load case (16.3.2) is %s here%s." % (
                   "required" if nlc.get("required", grav_split["no_live_case_needed"]) else "not required (exception: Σ0.5L ≤ 25% ΣD and L<sub>0</sub> &lt; 100 psf over ≥ 75% of the area)",
                   (" and " + ("was run" if nlc.get("run") else "was NOT run — the verdict cannot be ACCEPTABLE")) if nlc.get("required", grav_split["no_live_case_needed"]) else ""),
               _torsion_open_item(acc),
               "Force-controlled action classes (11.2, 16.4.2.1) are a USER DECISION: %s. The 11.2 definitions make a column whose failure would collapse several bays or storeys a Critical action; phi is 0.90 for the steel strengths either way (AISC 360-22), so the class changes the verdict only where an action is classed Noncritical (phi 1.0, not counted per record)." % _fc_class_text(ch16, acc),
               _gravity_system_open_item(acc),
               ("16.4.2.1 Exception 2 was applied to the axial force of %d column group(s) (%s) on the user's decision (7 Oct 2026); the engineer of record and the 16.5 reviewer must accept that these actions are limited by the yield mechanism and the E<sub>mc</sub> basis (section 5)."
                % (x2["n_columns"], "; ".join(x2.get("members") or [])) if x2.get("used") else "16.4.2.1 Exception 2 was not used for any column (none qualified or it is switched off)."),
               "Force-controlled column check: AISC 360 E3 / F2–F6 / H1-1 nominal strengths computed here (F<sub>y</sub> = %s ksi from the component parameters, unbraced lengths from the HR design's column bracing where design/calc_package.json gives them, otherwise K = 1 and L<sub>b</sub> = column length, C<sub>b</sub> = 1); connections, splices and base plates are not checked." % (((prm.get("material") or {}).get("Fy_ksi")) or 50),
               "16.1.4 documentation and 16.5 independent design review are procedural requirements outside this tool."):
        H.append("<li>%s</li>" % it)
    H.append("</ol>")
    with open(os.path.join(outdir, "nlrha_report.html"), "w", encoding="utf-8") as f:
        f.write("\n".join(H))
    pk = dict(building=pkg.name, generated=ts, ch16=ch16, component_params_verified=bool(prm.get("verified")), basis=vars(b) | {"sources": b.sources},
              modal=modal, ground_motions={k: v for k, v in gm.items() if k not in ("selected",)} | {"selected": [{k: v for k, v in r.items() if k != "rotd100_scaled"} for r in gm["selected"]]},
              gravity=dict(table=grav_table, split=grav_split), per_record=acc["per_record"], story=acc["story"], deformation_groups=acc["deformation_groups"],
              force_controlled_columns=acc["force_controlled_columns"], verdict=acc["verdict"], limits=acc["limits"],
              acceptance=acc, meta=acc.get("meta") or {}, degradation_16_3_1=deg,
              model_stats=_model_stats(results),
              per_record_fc=acc.get("per_record_fc") or [],
              redesign_targets=acc.get("redesign_targets"),                     # RF-6
              governing_fc_records=acc.get("governing_fc_records") or [],
              records_not_run=acc.get("records_not_run") or [], no_live_case=acc.get("no_live_case") or {},
              results=[{"converged": r.get("converged"), "status": r.get("status") or ("completed" if r.get("converged") else ("incomplete" if str(r.get("reason", "")).startswith("crawl abort") else "nonconvergence")),
                        "label": r.get("label"), "record": r.get("record"), "reason": r.get("reason"), "retry": r.get("retry"),
                        "drift_points": r.get("drift_points"), "peak_drift_at": r.get("peak_drift_at"), "algorithmic_damping": r.get("algorithmic_damping"),
                        "window": r.get("window"), "budget": r.get("budget")} for r in results])
    if _exist:                                                       # NL-R2-04: only for a declared existing structure
        pk["existing_structure"] = dict(_exist, statement=_EX.warning_text(_exist, "the NLRHA (ASCE 7-22 Chapter 16)"))
    if _ud:
        pk["user_designed"] = dict(confirmed=_ud["confirmed"], statement=_UD.warning_text(_ud, "the NLRHA (ASCE 7-22 Chapter 16)"))
    with open(os.path.join(outdir, "nlrha_package.json"), "w", encoding="utf-8") as f:
        json.dump(pk, f, indent=1, default=str)
    return os.path.join(outdir, "nlrha_report.html")


def _base_connections_html(acc):
    """RF-32: force-controlled column-base connections (ASCE 7-22 16.4.2.1) and the base model."""
    rows = acc.get("force_controlled_base_connections") or []
    bc = (acc.get("verdict") or {}).get("base_connections") or {}
    notes = bc.get("notes") or []
    if not rows and not notes:
        return ""
    H = ["<h3>Force-controlled — column-base connections (%s): every action force-controlled, linear elastic base springs</h3>"
         % (bc.get("action_class") or "critical")]
    H.append('<p class="note">%s. %s. Grounded: %s. %s%s</p>' % (bc.get("basis") or "", bc.get("strength_basis") or "", bc.get("grounded") or "", " ".join(notes),
             (" <b>Open force-controlled items (never a pass):</b> %s." % "; ".join(bc["open_items"])) if bc.get("open_items") else ""))
    if rows:
        H.append("<table><tr><th>base node</th><th>column</th><th>K<sub>θ</sub> (kip-in/rad) · basis</th><th>check</th><th>demand</th><th>φB R<sub>n</sub></th>"
                 "<th>D/C</th><th>Exception 2 axes · E<sub>mc</sub></th><th>not evaluated</th></tr>")
        for r in rows:
            ks = "<br>".join("%s %s · %s" % (a, _num(v["K"], "%.0f"), v.get("K_source") or "") for a, v in r["axes"].items())
            for k, c in sorted(r["checks"].items()):
                dem = c.get("M", c.get("V", c.get("T_rod")))
                cap = c.get("cap", c.get("cap_per_rod"))
                H.append("<tr><td>%s</td><td>%s %s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s %s</td><td>%s</td><td>%s</td></tr>"
                         % (r["node"], r["ele"], r["section"], ks, k, _num(dem, "%.0f"), _num(cap, "%.0f"), _num(c["DC"]),
                            _tag(_dc_pass(c["DC"]), "ok", "NG"), ", ".join(r.get("exception_2_axes") or []) or "—",
                            "; ".join(r.get("open_items") or []) or "—"))
        H.append("</table>")
    return "\n".join(H)

