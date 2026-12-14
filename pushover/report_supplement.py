"""report_supplement.py -- write pushover_report.html (self-contained, figures inlined) + pushover_package.json.

The HTML is a SUPPLEMENT to Steltic's report.html: it never restates the AISC 360/341 member checks, it adds
the nonlinear-static evidence (capacity curves, idealisation, ASCE 41 target displacements, component
acceptance, mechanism, FEMA P-695 overstrength/ductility) and a comparison table against the linear design basis.
"""
from __future__ import annotations
import base64, datetime, io, json, math, os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from . import params_schema as _PS, performance as _PF, postprocess as _PP
from . import acceptance_rounding as _AR


def _AXF_TEXT():
    from . import column_fc as _CFC                                 # RF-18 (lazy: column_fc imports the hinge model)
    return _CFC.AXIAL_FAILURE_TEXT

CSS = """
body{font-family:Georgia,'Times New Roman',serif;max-width:1050px;margin:32px auto;padding:0 20px;color:#1b1b1b;line-height:1.45}
h1{font-size:26px;margin-bottom:2px} h2{font-size:19px;border-bottom:2px solid #333;padding-bottom:3px;margin-top:34px}
h3{font-size:15px;margin-bottom:4px} .sub{color:#555;font-size:14px}
table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0 14px} th,td{border:1px solid #bbb;padding:4px 7px;text-align:right}
th{background:#eee} td:first-child,th:first-child{text-align:left}
.banner{background:#b3261e;color:#fff;padding:10px 14px;font-weight:bold;margin:14px 0;border-radius:4px}
.ok{background:#2e7d32;color:#fff;padding:2px 6px;border-radius:3px;font-size:12px} .ng{background:#b3261e;color:#fff;padding:2px 6px;border-radius:3px;font-size:12px}
.warn{background:#f0ad4e;color:#000;padding:2px 6px;border-radius:3px;font-size:12px}
.note{background:#f6f6f6;border-left:4px solid #999;padding:8px 12px;font-size:13px;margin:10px 0}
figure{margin:12px 0} figcaption{font-size:12.5px;color:#444} img{max-width:100%}
code{font-family:Consolas,monospace;font-size:12.5px;background:#f2f2f2;padding:1px 3px}
"""


def _png(fig):
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=130, bbox_inches="tight"); plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def fig_capacity(run, nsp, p695):
    u = np.asarray(run["rec"]["u"]); V = np.asarray(run["rec"]["V"])
    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    ax.plot(u, V, color="#1a3d7c", lw=2, label="pushover (%s)" % run["direction"])
    colors = {"BSE-1N": "#2e7d32", "BSE-2N": "#b3261e"}
    for lvl, n in nsp.items():
        ud = n.get("Delta_d", n["target_disp_in"])
        ax.plot([0, n["uy"], ud], [0, n["Vy"], n["Vy"] + n["alpha1"] * n["Ke"] * (ud - n["uy"])],
                "--", color=colors[lvl], lw=1.2, label="bilinear idealisation (%s)" % lvl)
        ax.axvline(n["target_disp_in"], color=colors[lvl], lw=1, ls=":")
        ax.text(n["target_disp_in"], V.max() * 0.05, " δt %s = %.1f in" % (lvl, n["target_disp_in"]), color=colors[lvl],
                rotation=90, va="bottom", fontsize=8.5)
    if p695["V_design_kip"]:
        ax.axhline(p695["V_design_kip"], color="#777", lw=1, ls="-.", label="ELF design base shear V = %.0f kip" % p695["V_design_kip"])
    ax.axhline(0.8 * p695["Vmax_kip"], color="#999", lw=0.8, ls=":")
    ax.set_xlabel("roof displacement (in)"); ax.set_ylabel("base shear (kip)")
    ax.set_title("Capacity curve — push %s (first-mode pattern, P-Δ on)" % run["direction"], fontsize=11)
    ax.grid(alpha=.3); ax.legend(fontsize=8, loc="lower right")
    return _png(fig)


def fig_drift(acc_by_level, heights):
    fig, ax = plt.subplots(figsize=(4.2, 4.4))
    for lvl, acc in acc_by_level.items():
        d = [r["drift_ratio"] * 100 for r in acc["story_drifts"]]
        ax.plot(d, range(1, len(d) + 1), marker="o", label="at δt %s" % lvl)
    ax.set_xlabel("story drift ratio (%)"); ax.set_ylabel("story"); ax.grid(alpha=.3); ax.legend(fontsize=8)
    ax.set_title("Story drift at target displacement", fontsize=10)
    return _png(fig)


def fig_hinges(run, hinges, acc, lvl):
    """Elevation-style census: yielded beam vs column hinges per level at the target displacement."""
    fig, ax = plt.subplots(figsize=(6.5, 3.8))
    zs = [c["z_in"] / 12 for c in acc["census"]]
    ax.barh([z - 0.9 for z in zs], [c["beam_yielded"] for c in acc["census"]], height=1.7, color="#1a3d7c", label="beam hinges yielded")
    ax.barh([z + 0.9 for z in zs], [c["col_yielded"] for c in acc["census"]], height=1.7, color="#b3261e", label="column hinges yielded")
    if any(c.get("brace_elements") for c in acc["census"]):
        ax.barh([z + 2.7 for z in zs], [c.get("brace_buckled", 0) for c in acc["census"]], height=1.7, color="#e0a100", label="braces buckled (beyond δc)")
        ax.barh([z + 4.5 for z in zs], [c.get("brace_yielded_T", 0) for c in acc["census"]], height=1.7, color="#2f8f7a", label="braces yielded in tension")
    if any(c.get("brb_elements") for c in acc["census"]):         # NL-02: BRBs yield in compression and tension, they do not buckle
        ax.barh([z + 2.7 for z in zs], [c.get("brb_yielded_C", 0) for c in acc["census"]], height=1.7, color="#7a4fa3", label="BRBs yielded in compression")
        ax.barh([z + 4.5 for z in zs], [c.get("brb_yielded_T", 0) for c in acc["census"]], height=1.7, color="#2f8f7a", label="BRBs yielded in tension")
    if any(c.get("link_hinges") for c in acc["census"]):          # NL-03: EBF link shear springs
        ax.barh([z - 2.7 for z in zs], [c.get("link_yielded", 0) for c in acc["census"]], height=1.7, color="#5b8c2a", label="EBF links yielded in shear")
    ax.set_xlabel("number of yielded hinges (θpl > 0.5 θy)"); ax.set_ylabel("hinge elevation (ft)")
    ax.set_title("Mechanism census at δt %s (roof u = %s in)" % (lvl, _f(acc["roof_disp_in"], 1) if acc.get("roof_disp_in") is not None else "— target not reached"), fontsize=10)
    ax.grid(alpha=.3, axis="x"); ax.legend(fontsize=8)
    return _png(fig)


def _fdc(x):
    """D/C with enough digits that a small non-zero ratio never prints as 0.00 (read as 'nothing monitored')."""
    return _f(x, 3) if isinstance(x, (int, float)) and 0 < x < 0.01 else _f(x)


def _f(x, nd=2):
    if x is None: return "—"
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)): return "∞" if x == float("inf") else "—"
    return ("%%.%df" % nd) % x if isinstance(x, (int, float)) else str(x)


def _hm_txt(n):
    """NL-R2-12: the higher-mode test result for one NSP column."""
    hm = n.get("higher_modes") or {}
    if hm.get("max_ratio") is None:
        return '<span class="warn">NOT EVALUATED</span> %s' % hm.get("reason", "no modal data")
    lab = {"significant": '<span class="ng">significant</span>', "not_significant": '<span class="ok">not significant</span>'}.get(
        hm.get("status"), '<span class="warn">NOT EVALUATED</span>')
    return "%.2f (story %d; %d modes, %.0f%% mass, %s) → %s" % (hm["max_ratio"], hm["story_max"], hm["n_modes_used"],
                                                                100 * (hm.get("cum_mass_frac") or 0), hm.get("combination", ""), lab)


def _nsp_txt(n):
    st = n.get("nsp_status") or ("not_permitted" if n.get("nsp_permitted") is False else "not_evaluated")
    cls = {"permitted": "ok", "not_permitted": "ng", "permitted_with_LDP": "ng"}.get(st, "warn")
    word = {"permitted": "permitted", "not_permitted": "NOT permitted — NDP required",
            "permitted_with_LDP": "NOT permitted alone — supplementary LDP required", "not_evaluated": "NOT EVALUATED"}[st]
    return '<span class="%s">%s</span>' % (cls, word)


def _hm_table(nsp):
    """Per-story ratios of the higher-mode test (NL-R2-12), one table per direction."""
    hm = (nsp.get("BSE-1N") or next(iter(nsp.values()), {})).get("higher_modes") or {}
    if not hm.get("ratios"):
        return ""
    rows = "".join("<tr><td>%d</td><td>%.0f</td><td>%.0f</td><td>%s</td></tr>"
                   % (r["story"], r["V_modal_kip"], r["V_mode1_kip"], _tag(r["ratio"] <= hm["limit"], "%.2f" % r["ratio"], "%.2f" % r["ratio"]))
                   for r in hm["ratios"])
    return ("<h3>Higher-mode significance — ASCE 41-23 §7.3.2.1 item 2</h3><p>Response-spectrum story shears from the pushover "
            "model's modes (initial stiffness, diaphragm level masses): %d modes in eigen order to %.1f%% mass participation in "
            "this direction, combined by %s, against the first-mode-only shears; spectrum %s. Higher-mode effects are "
            "significant where a ratio exceeds 1.30 (then the NSP must be supplemented by an LDP). Result: <b>%s</b> — %s.</p>"
            "<table><tr><th>Story</th><th>V 90%%-mass MRSA (kip)</th><th>V first mode (kip)</th><th>ratio</th></tr>%s</table>"
            % (hm["n_modes_used"], 100 * (hm.get("cum_mass_frac") or 0), hm.get("combination", ""), hm.get("spectrum", ""),
               hm.get("status", "").replace("_", " ").upper(), hm.get("reason", ""), rows))


def _reached_txt(n):
    """NL-R2-24: a push short of delta_t is NOT ACCEPTABLE only after a genuine strength loss / rotation b; a numerical
    stop (or the drift cap) above 0.8 Vmax is NOT EVALUATED."""
    if n.get("reached_target", True):
        return _tag(True, "yes")
    sf = n.get("target_shortfall") or {}
    if sf and sf.get("kind") in ("numerical", "drift_cap"):
        return '<span class="warn">NO — NOT EVALUATED</span> %s' % sf.get("text", "")
    return _tag(False, txt_ng="NO — TARGET NOT REACHED: NOT ACCEPTABLE") + (" %s" % sf["text"] if sf.get("text") else "")


def _tag(ok, txt_ok="PASS", txt_ng="NG"):
    return '<span class="ok">%s</span>' % txt_ok if ok else '<span class="ng">%s</span>' % txt_ng


def _sle_json(sle):
    """NL-R2-35: the strength-loss events for pushover_package.json (drops with their causes; no per-step arrays)."""
    if not sle:
        return None
    keep = ("step", "u_in", "ele", "kind", "section", "z_in", "brb", "why", "force_before", "force_after", "deformation", "b")
    return dict(drop_frac=sle.get("drop_frac"), loss_frac=sle.get("loss_frac"), n_drops=sle.get("n_drops"),
                n_unattributed=sle.get("n_unattributed"), text=sle.get("text"),
                drops=[{k: v for k, v in d.items() if k != "causes"} | {"causes": [{k: c.get(k) for k in keep} for c in d["causes"]]}
                       for d in sle.get("drops") or []],
                n_component_losses=len(sle.get("losses") or []))


def _strength_loss_html(sle, hinge_stats):
    """NL-R2-35: attribute every single-step drop of the capacity curve (>= 5 % of Vmax) to the components that lost their
    strength in that step, so a fibre run whose beams/columns cannot degrade never shows an unexplained drop."""
    if not sle or not sle.get("drops"):
        return ""
    fibre = (hinge_stats or {}).get("plasticity") == "fibre"
    H = ["<h3>Strength-loss events on the capacity curve</h3>",
         "<p>Every step in which the base shear fell by %.0f%% of V<sub>max</sub> or more, with the components whose force collapsed "
         "(to below %.0f%% of their own peak) in that same step.%s</p>"
         % (100 * sle["drop_frac"], 100 * sle["loss_frac"],
            " Fibre beams and columns cannot lose strength in this model; the drops come from the components listed (BRBs "
            "past b are removed by their MinMax wrapper, AISC 342-22 E3.2b(c) and Table C3.3; EBF links past the capping deformation a fall "
            "to their residual strength c V<sub>p</sub>, kept beyond b, Table C2.4) and from the drift "
            "they concentrate in their storey (P-Δ). Drops past V<sub>max</sub> govern α<sub>2</sub> (Figure 7-3), μ<sub>max</sub> "
            "and δ<sub>u</sub> / μ<sub>T</sub>, not δ<sub>t</sub> or the acceptance checks before them." if fibre else ""),
         "<table><tr><th>Step</th><th>Roof u (in)</th><th>V (kip)</th><th>ΔV / V<sub>max</sub></th><th>Cause</th></tr>"]
    for d in sle["drops"]:
        if d["causes"]:
            cause = "<br>".join("%s %s %s%s: force %s → %s kip" % ("BRB" if c.get("brb") else c.get("kind"), c.get("ele"), c.get("section") or "",
                                                                   (" (top z = %.0f in)" % c["z_in"]) if isinstance(c.get("z_in"), (int, float)) else "",
                                                                   _f(c.get("force_before"), 0), _f(c.get("force_after"), 0))
                                for c in d["causes"][:8]) + ("<br>+%d more" % (len(d["causes"]) - 8) if len(d["causes"]) > 8 else "") \
                + "<br><span class='note'>%s</span>" % d["causes"][0]["why"] \
                + ("<br><span class='warn'>%s</span>" % (_PP.MULTI_LEVEL_NOTE % d["n_levels"]) if d.get("multi_level") else "")
        else:
            cause = ("<span class='warn'>NOT attributed</span> — no component lost its strength in this step: drift concentration "
                     "after an earlier loss, P-Δ, or a numerical jump to another equilibrium branch. Inspect before using α<sub>2</sub> / δ<sub>u</sub>.")
        H.append("<tr><td>%d</td><td>%.2f → %.2f</td><td>%.0f → %.0f</td><td>%.0f%%</td><td>%s</td></tr>"
                 % (d["step"], d["u_from"], d["u_to"], d["V_from"], d["V_to"], 100 * d["frac_Vmax"], cause))
    H.append("</table>")
    return "\n".join(H)


def write(outdir, pkg, prm, runs, results, gravity_table, hinge_stats, elapsed_s, pending=()):
    """`pending` (NL-R2-14): directions still running -- the files are written after each direction and marked
    PARTIAL until the last one is in (pushover_package.json: complete / directions_pending)."""
    os.makedirs(outdir, exist_ok=True)
    pending = list(pending or [])
    b = pkg.basis
    ts = datetime.datetime.now().isoformat(timespec="seconds")
    H = []
    H.append("<style>%s</style><title>Pushover supplement — %s</title>" % (CSS, pkg.name))
    H.append("<h1>Nonlinear static (pushover) supplement — %s</h1>" % pkg.name)
    H.append('<div class="sub">Supplement to the Steltic AISC 360/341 design package <code>%s</code> · generated %s · '
             'Pushover Analyst prototype · analysis time %.0f s</div>' % (pkg.root.name, ts, elapsed_s))
    from . import existing as _EX                                 # NL-R2-04 (warning only)
    _exist = _EX.existing_structure(getattr(pkg, "root", None))
    H.append(_EX.banner_html(_exist, "the pushover (ASCE 41-23 NSP)"))
    from . import user_designed as _UD                            # user-designed building (HR build-only)
    _ud = _UD.info(getattr(pkg, "root", None))
    H.append(_UD.banner_html(_ud, "the pushover (ASCE 41-23 NSP)"))
    if not prm.get("verified"):
        _which = _PS.unverified_text(prm)
        import html as _html
        _nc = _PS.not_collected_note(getattr(pkg, "root", None))
        H.append('<div class="banner">UNVERIFIED MODELLING PARAMETERS — %s%s Values not supplied and verified by the user: %s. '
                 'Do not rely on any acceptance ratio below until every value the model uses has been checked against the printed '
                 'ASCE 41-23 / AISC 342-22 tables. Source note: %s</div>'
                 % ("the parameter file claims verified=true, but some values the model used are not user-verified."
                    if prm.get("_verified_claimed") else "the parameter file has verified=false.",
                    (" " + _html.escape(_nc)) if _nc else "",
                    _which or "the whole file (no per-field record)", prm.get("source", "")))
    if pending:
        H.append('<div class="banner">PARTIAL RESULTS — direction%s %s still running; finished: %s. This report is rewritten when '
                 'the remaining direction%s finish%s; no overall verdict can be drawn from it yet.</div>'
                 % ("s" if len(pending) > 1 else "", ", ".join(pending), ", ".join(runs) or "none",
                    "s" if len(pending) > 1 else "", "" if len(pending) > 1 else "es"))
    H.append('<div class="note"><b>Not for construction.</b> Prototype output produced by an AI-driven tool from an automatically converted '
             'analysis model. Every result must be independently checked and sealed by a licensed professional engineer.</div>')
    if _AR.decimals() is not None:                             # B29: a practice setting, disclosed
        H.append('<div class="note"><b>Acceptance rounding:</b> %s. D/C values are shown as computed.</div>' % _AR.basis())
    if hinge_stats and hinge_stats.get("model_warnings"):      # NL-02/03/10: element-model disclosures from the builder
        H.append('<div class="banner">MODEL LIMITATIONS / FALLBACKS<ul>%s</ul></div>' % "".join("<li>%s</li>" % w for w in hinge_stats["model_warnings"]))

    # 1 basis
    H.append("<h2>1. Design basis carried over from the linear package</h2>")
    H.append("<table><tr><th>Item</th><th>Value</th><th>Source in package</th></tr>")
    for k, lab in (("system", "Seismic force-resisting system"), ("SDS", "S<sub>DS</sub> (g)"), ("SD1", "S<sub>D1</sub> (g)"), ("R", "R"),
                   ("Cd", "C<sub>d</sub>"), ("Om0", "Ω<sub>0</sub>"), ("Ie", "I<sub>e</sub>"), ("W_kip", "Effective seismic weight W (kip)"),
                   ("V_design_kip", "ELF design base shear V (kip)"), ("T_design_s", "Design period T (s)"), ("L_floor_psf", "Floor live load (psf)")):
        H.append("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (lab, _f(getattr(b, k)), b.sources.get(k, "—")))
    for d, x in sorted((getattr(b, "by_dir", None) or {}).items()):     # NL-R2-17: mixed systems (12.2.2) -- the factors of each direction
        H.append("<tr><td><b>Direction %s</b> (mixed systems, ASCE 7-22 12.2.2): system · R / C<sub>d</sub> / Ω<sub>0</sub> · V · T</td><td>%s · %s / %s / %s · %s kip · %s s</td><td>%s</td></tr>"
                 % (d, x.get("system"), _f(x.get("R")), _f(x.get("Cd")), _f(x.get("Om0")), _f(x.get("V_design_kip")), _f(x.get("T_design_s")),
                    "; ".join(sorted(set((x.get("source") or {}).values())))))
    H.append("</table>")
    if getattr(b, "by_dir", None):
        H.append('<p class="note">Mixed systems: Ω = V<sub>max</sub>/V, Ω<sub>0</sub>, R and C<sub>d</sub> below use the push direction\'s own design (the rows above), not the building headline.</p>')
    _pz = (prm.get("panel_zones") or {}).get("mode", "rigid")
    _npz = hinge_stats.get("panel_zones", 0) if hinge_stats else 0
    if (hinge_stats or {}).get("plasticity") == "fibre":
        H.append("<p>Model converted from <code>model_opensees.py</code>: %d nodes, %d elements → distributed-plasticity forceBeamColumn "
                 "fibre members (%d columns, %d beams, %d released ends kept pinned; %d force-controlled columns, no deformation monitor). "
                 "Monitored plastic-hinge regions for acceptance: %d beam ends and %d column ends (plastic curvature integrated over the "
                 "end region), %d braces. RBS beams: %d (%d ends with the circular flange cut in the fibres%s). Column P-Δ transforms and "
                 "rigid diaphragms retained from the linear model; panel zones <code>rigid</code> on this path.</p>"
                 % (len(pkg.model.nodes), len(pkg.model.elements), hinge_stats["col"], hinge_stats["beam"], hinge_stats["released_ends"],
                    hinge_stats["force_controlled"], hinge_stats.get("monitored_beam_ends", 0), hinge_stats.get("monitored_col_ends", 0),
                    hinge_stats.get("brace_nonlinear", 0), hinge_stats.get("rbs_beams", 0), hinge_stats.get("rbs_ends", 0),
                    ("; %d with the AISC 358-22 5.7 default geometry" % hinge_stats["rbs_default_geometry"]) if hinge_stats.get("rbs_default_geometry") else ""))
        if hinge_stats.get("unmonitored"):
            H.append('<div class="banner">%d beam/column members have NO deformation monitor (no backbone could be built): %s</div>'
                     % (len(hinge_stats["unmonitored"]), "; ".join("%s %s" % (u["section"], u["why"][:60]) for u in hinge_stats["unmonitored"][:6])))
    else:
        H.append("<p>Model converted from <code>model_opensees.py</code>: %d nodes, %d elements → %d concentrated plastic hinges "
                 "(%d columns, %d beams, %d force-controlled columns without hinge, %d released ends kept pinned). Column P-Δ transforms and "
                 "rigid diaphragms retained from the linear model; hinge springs K<sub>0</sub> = 10·6EI/L with interior stiffness ×11/10; "
                 "panel zones <code>%s</code>%s. Column minor axis: %s.</p>"
                 % (len(pkg.model.nodes), len(pkg.model.elements), sum(len(r["hinge_tags"]) for r in runs.values()) // max(len(runs), 1),
                    hinge_stats["col"], hinge_stats["beam"], hinge_stats["force_controlled"], hinge_stats["released_ends"],
                    _pz, (" (%d FR joints)" % _npz) if str(_pz).lower() == "scissors" else "",
                    # NL-R2-32
                    ("%d independent uniaxial minor-axis springs (AISC 342-22 M<sub>pcey</sub> Eqs. C3-7/C3-8 for W shapes, C3-5/C3-6 "
                     "with M<sub>pey</sub> for HSS; Table C3.6 a/b/c; included in the hinge count)" % hinge_stats.get("col_minor_hinges", 0))
                    if str(hinge_stats.get("column_minor_axis", "hinge")).startswith("hinge") else
                    "ELASTIC (column_flexure.minor_axis_hinge = false)"))
    H.append("<h3>Gravity load present during the push: %s</h3><table><tr><th>Level</th><th>z (in)</th><th>Q<sub>D</sub> (kip)</th>"
             "<th>Q<sub>L</sub> (kip)</th><th>Q<sub>G</sub> applied (kip)</th><th>column nodes</th><th>footprint (ft²)</th></tr>"
             % (prm["gravity_for_pushover"].get("expr_used") or prm["gravity_for_pushover"].get("expr", "")))     # scope fix B30: the applied expression
    for r in gravity_table:
        H.append("<tr><td>%d</td><td>%.0f</td><td>%.0f</td><td>%.0f</td><td>%.0f</td><td>%d</td><td>%d</td></tr>"
                 % (r["level"], r["z_in"], r["WD_kip"], r["QL25_kip"], r["QG_kip"], r["nodes"], r["area_ft2"]))
    H.append("</table>")

    # 2 per direction
    for d, run in runs.items():
        R = results[d]
        H.append("<h2>2%s. Push %s — capacity curve and ASCE 41 NSP</h2>" % (d.lower(), d))
        H.append('<figure><img src="%s"><figcaption>Figure. Base shear vs roof displacement, bilinear idealisation to Δ<sub>d</sub> = min(δ<sub>t</sub>, Δ at V<sub>max</sub>) (ASCE 41-23 §7.4.3.2.5, Figure 7-3) '
                 'and target displacements for BSE-1N (design) and BSE-2N (MCE<sub>R</sub>). Run stopped: %s.</figcaption></figure>'
                 % (fig_capacity(run, R["nsp"], R["p695"]), run["stop_reason"]))
        H.append(_strength_loss_html(R.get("strength_loss"), hinge_stats))      # NL-R2-35
        H.append("<p>Load pattern: mode %d of the hinge model (T<sub>1</sub> = %.3f s, %.0f%% of mass in %s); lateral force at each level "
                 "∝ m<sub>k</sub>φ<sub>k</sub> (§7.4.3.2.3). Control node: roof diaphragm master.</p>"
                 % (run["pattern"]["mode"], run["pattern"]["T1"], 100 * run["pattern"]["meff_frac"], d))
        H.append("<table><tr><th>NSP quantity</th>" + "".join("<th>%s</th>" % l for l in R["nsp"]) + "</tr>")
        rows = (("Spectral S<sub>XS</sub> / S<sub>X1</sub> (g)", lambda n: "%.2f / %.2f" % (n["SXS"], n["SX1"])),
                ("Effective period T<sub>e</sub> = T<sub>i</sub>√(K<sub>i</sub>/K<sub>e</sub>) (s), Eq. (7-28)", lambda n: _f(n["Te"], 3)),
                ("K<sub>i</sub> / K<sub>e</sub> (kip/in)", lambda n: "%.0f / %.0f" % (n["Ki"], n["Ke"])),
                ("Idealised V<sub>y</sub> (kip) · Δ<sub>y</sub> (in)", lambda n: "%.0f · %.2f" % (n["Vy"], n["uy"])),
                ("Post-yield slope α<sub>1</sub>", lambda n: _f(n["alpha1"], 3)),
                ("S<sub>a</sub>(T<sub>e</sub>) (g)", lambda n: _f(n["Sa"], 3)),
                ("C<sub>0</sub> (Γ<sub>1</sub>φ<sub>roof</sub>) · C<sub>1</sub> · C<sub>2</sub>", lambda n: "%.3f · %.3f · %.3f" % (n["C0"], n["C1"], n["C2"])),
                ("Strength ratio μ<sub>strength</sub> = S<sub>a</sub>C<sub>m</sub>/(V<sub>y</sub>/W), Eq. (7-32)", lambda n: "%s (C<sub>m</sub> %s, %s)" % (_f(n["mu_strength"], 3), _f(n.get("Cm"), 2), n.get("Cm_basis", ""))),
                ("μ<sub>max</sub> (Eq. 7-33, α<sub>e</sub> Eq. 7-34) → μ<sub>strength</sub> &lt; μ<sub>max</sub> (§7.3.2.1 item 1)?", lambda n: "%s → %s" % (_f(n["mu_max"], 2), _tag(n.get("nsp_strength_ok", n["nsp_permitted"]), "yes", "NO — use NDP"))),
                ("α<sub>P-Δ</sub> in Eq. 7-34 (C1-19: governing storey) · α<sub>2</sub> · λ · α<sub>e</sub>",
                 lambda n: "%s · %s · %s · %s<br><small>%s</small>" % (_f(n.get("alpha_PDelta"), 4), _f(n.get("alpha2"), 4), _f(n.get("lambda_nf"), 1), _f(n.get("alpha_e"), 4),
                                                                   n.get("alpha_PDelta_basis") or "-theta of storey 1")),
                ("Higher modes (§7.3.2.1 item 2): max story shear 90%-mass MRSA / first mode (limit 1.30)", _hm_txt),
                ("<b>NSP applicability (§7.3.2.1)</b>", _nsp_txt),
                ("Site class · a (Eq. 7-30) · T<sub>L</sub> (s)", _site_txt),
                ("Spectrum route (C1-10) · S<sub>XS</sub>/S<sub>X1</sub> basis", lambda n: "%s (%s)<br><small>%s</small>" % (n.get("spectrum_route", "two_period"), n.get("spectrum_source", "—"), n.get("SXS_SX1_basis", "—"))),
                ("λ (Eq. 7-34) from S<sub>X1</sub> at BSE-2N", lambda n: "%s (S<sub>X1</sub> %s g; %s)" % (_f(n.get("lambda_nf"), 1), _f(n.get("SX1_BSE2N"), 3), n.get("lambda_basis", "—"))),
                ("C<sub>1</sub>, C<sub>2</sub> lower bound 1.0 (option; Eqs. 7-30/7-31 print none)", lambda n: ("applied (unfloored %.3f · %.3f)" % (n.get("C1_unfloored", n["C1"]), n.get("C2_unfloored", n["C2"]))) if n.get("C1_C2_floor_1") else "not applied"),
                ("δ<sub>t</sub> at the centre of mass (in), Eq. (7-29)", lambda n: _f(n.get("target_disp_cm_in", n["target_disp_in"]), 2)),
                ("Accidental torsion (§7.2.4.2.3 item 3(b)): η ratio", _tor_txt),
                ("<b>Target displacement δ<sub>t</sub> (in) · /H</b>", lambda n: "<b>%.2f</b> · %.2f%%" % (n["target_disp_in"], 100 * n["target_over_H"])),
                ("Push reached δ<sub>t</sub>? (§7.4.3.3.1)", _reached_txt),
                ("Curve pushed to ≥ %s δ<sub>t</sub>? (§7.4.3.2.1)" % _f(next(iter(R["nsp"].values())).get("push_to_fraction_of_target", 1.5), 1), lambda n: _tag(n["reached_150pct"], "yes", "NO — extend push")))
        for lab, fn in rows:
            H.append("<tr><td>%s</td>%s</tr>" % (lab, "".join("<td>%s</td>" % fn(n) for n in R["nsp"].values())))
        H.append("</table>")
        H.append(_hm_table(R["nsp"]))

        p = R["p695"]
        H.append("<h3>FEMA P-695-style factors from this curve</h3><table><tr><th>Factor</th><th>Value</th><th>Design basis</th><th>Reading</th></tr>")
        H.append("<tr><td>Overstrength Ω = V<sub>max</sub>/V</td><td>%s (V<sub>max</sub> = %.0f kip, V<sub>max</sub>/W = %.2f)</td><td>Ω<sub>0</sub> = %s</td><td>%s</td></tr>"
                 % (_f(p["Omega"]), p["Vmax_kip"], p["Vmax_over_W"], _f(p.get("Omega0_design", b.Om0), 1),
                    "system overstrength far exceeds the tabulated Ω<sub>0</sub> — heavy drift/serviceability-governed sections; capacity-design forces bounded by Ω<sub>0</sub>Q<sub>E</sub> are not an upper bound here"
                    if (p["Omega"] or 0) > 1.5 * (p.get("Omega0_design", b.Om0) or 3) else "within the usual range of the tabulated Ω<sub>0</sub>"))
        H.append("<tr><td>Period-based ductility μ<sub>T</sub> = δ<sub>u</sub>/δ<sub>y,eff</sub></td><td>%s (δ<sub>u</sub> = %.1f in %s; δ<sub>y,eff</sub> = %.2f in, T = %.2f s)</td><td>R = %s, C<sub>d</sub> = %s</td><td>%s</td></tr>"
                 % (_f(p["mu_T"]), p["delta_u_in"], p["delta_u_basis"], p["delta_y_eff_in"], p["T_used_s"], _f(p.get("R_design", b.R), 0), _f(p.get("Cd_design", b.Cd), 1),
                    "μ<sub>T</sub> ≥ 3 is the P-695 threshold for full spectral-shape credit" if p["mu_T"] >= 3 else "limited ductility — review hinge parameters and mechanism"))
        t = run.get("tail", {})
        _st = t.get("status")
        if _st == "not_needed":                         # packages written before NL-22: classify from the curve itself
            _st = "captured" if run["rec"]["V"][-1] <= 0.8 * p["Vmax_kip"] else "lower_bound"
        tail_txt = {"captured": "<span class='ok'>captured</span> the curve fell to 0.8 V<sub>max</sub>",
                    "lower_bound": "<span class='ng'>LOWER BOUND</span> solver stopped before 0.8 V<sub>max</sub>",
                    "max_drift": "<span class='warn'>max drift</span> reached the drift cap before 0.8 V<sub>max</sub>",
                    "component_limit": "<span class='ok'>component limit</span> hinges reached rotation <em>b</em> (loss of gravity capacity) before 0.8 V<sub>max</sub>; δ<sub>u</sub> taken there (P-695 non-simulated collapse rule)"}.get(_st, "—")
        tried = ", ".join("%s (%d steps, u %.1f→%.1f in, V/V<sub>max</sub> %.2f)" % (x["strategy"], x["steps"], x["u_from"], x["u_to"], x["V_end_over_Vmax"]) for x in t.get("tried", [])) \
            or ("none needed" if _st in ("captured", "component_limit") else "none (escalation disabled or not applicable)")
        if t.get("stopped_by"):                         # timelimit: the state at the limit / stall is the result -- disclosed
            tried += (" · <span class='warn'>%s</span> (%s): the state reached is the result; δ<sub>u</sub>, μ<sub>T</sub> and α<sub>2</sub> are lower-bound values"
                      % ("time limit" if t["stopped_by"] == "time_limit" else "stopped as stuck", t.get("message", "")))
        H.append("<tr><td>Descending branch (δ<sub>u</sub> basis)</td><td colspan='3'>%s · escalation tried: %s</td></tr>" % (tail_txt, tried))
        if prm.get("numerics", {}).get("post_cap_ratio_overridden"):
            H.append("<tr><td>Modelling change disclosed</td><td colspan='3'><span class='warn'>post_cap_ratio = %.2f</span> — hinges descend from M<sub>c</sub> to the residual over %.0f%% of <em>a</em> instead of the default 15%% (near-vertical ASCE 41 drop). Approved by the user to capture the descending branch; affects δ<sub>u</sub>/μ<sub>T</sub> and α<sub>2</sub>, not δ<sub>t</sub> or acceptance below capping.</td></tr>"
                     % (prm["numerics"]["post_cap_ratio"], 100 * prm["numerics"]["post_cap_ratio"]))
        H.append("</table>")

        # acceptance
        H.append("<h3>Component acceptance at the target displacements</h3>")
        _rc = prm.get("_risk_category") or "I_II"
        H.append("<p>BPON structural performance levels — %s.</p>" % _PF.describe(_rc))
        H.append('<p class="note">%s</p>' % BPON_SCOPE_NOTE)                                  # C1-21
        if _rc == "III":                                                                    # C1-22
            H.append('<p class="note">Damage Control limit rule: <b>%s</b> (nsp.dc_rule; USER DECISION). %s</p>'
                     % (_PF.dc_rule(prm), "Lower of half-way IO-LS (ASCE 41-23 Table 2-1) and the backbone a point (Section 7.5.3.2.2), the conservative reading"
                        if _PF.dc_rule(prm) == "lower_of_both" else "The backbone a point alone (Section 7.5.3.2.2, the nonlinear-procedure clause); half-way IO-LS where a backbone has no a point (braces)"))
        for lvl, acc in R["acc"].items():
            perf = _PF.level_for(_rc, lvl)                           # ASCE 41-23 Table 2-5 by Risk Category
            st = acc.get("status", "evaluated")
            if st != "evaluated":
                H.append('<p><b>%s → δ<sub>t</sub> = %.2f in · performance level %s (%s): <span class="ng">%s</span></b> — %s</p>'
                         % (lvl, acc.get("target_disp_in", R["nsp"][lvl]["target_disp_in"]), perf, _PF.LEVEL_NAMES[perf],
                            "TARGET NOT REACHED — NOT ACCEPTABLE" if st == "target_not_reached" else "NOT EVALUATED", acc.get("note", "")))
                if acc.get("at_last_converged"):
                    lc = acc["at_last_converged"]
                    H.append('<p class="note">Diagnostic only, NOT at δ<sub>t</sub>: last converged roof u = %.2f in, worst D/C IO %s / LS %s / CP %s.</p>'
                             % (lc["roof_disp_in"], _f(lc["worst_DC"].get("IO")), _f(lc["worst_DC"].get("LS")), _f(lc["worst_DC"].get("CP"))))
                continue
            if perf not in acc["worst_DC"]:
                _PF.augment_groups(acc)
            H.append("<p><b>%s → δ<sub>t</sub> = %.2f in (step %d) · performance level checked: %s (%s) · worst D/C: IO %s, DC %s, LS %s, LtdS %s, CP %s %s · "
                     "max story drift %.2f%% · max column axial %s kip</b> · monitored: %s</p>"
                     % (lvl, acc["roof_disp_in"], acc["step"], perf, _PF.LEVEL_NAMES[perf], _fdc(acc["worst_DC"]["IO"]), _fdc(acc["worst_DC"]["DC"]),
                        _fdc(acc["worst_DC"]["LS"]), _fdc(acc["worst_DC"]["LtdS"]), _fdc(acc["worst_DC"]["CP"]),
                        _tag(_PP.level_verdict(acc, perf)), 100 * acc["max_story_drift"], _f(acc["col_N_max_kip"], 0),
                        ", ".join("%s %d" % (k, v) for k, v in (acc.get("monitored") or {}).items() if v)))
            H.append("<table><tr><th>Hinge group</th><th>Section</th><th>elev. (in)</th><th>hinges</th><th>yielded</th><th>θ<sub>pl,max</sub> (rad) · braces: |Δ|<sub>max</sub> (in) · BRB: total |Δ| (in) · links: γ<sub>p</sub>·e (in)</th>"
                     "<th>IO limit</th><th>LS limit</th><th>CP limit</th><th>%s limit</th><th>D/C IO</th><th>D/C LS</th><th>D/C CP</th><th>D/C %s</th></tr>" % (perf, perf))
            for g in acc["groups"]:
                if g["n_yielded"] == 0 and g["theta_pl_max"] < 1e-4:
                    continue
                H.append("<tr><td>%s</td><td>%s</td><td>%d</td><td>%d</td><td>%d</td><td>%.4f</td><td>%.4f</td><td>%.4f</td><td>%.4f</td><td>%.4f</td><td>%.2f</td><td>%.2f</td><td>%.2f</td><td><b>%.2f</b></td></tr>"
                         % ("BRB" if g.get("brb") else ("link (shear, in)" if g["kind"] == "link" else g["kind"] + (" (%s axis)" % g["axis"] if g.get("axis") else "")), g["section"], g["z_in"], g["n"], g["n_yielded"], g["theta_pl_max"], g["IO"], g["LS"], g["CP"], g.get(perf) or 0.0,
                            g["DC_IO"], g["DC_LS"], g["DC_CP"], g.get("DC_" + perf) or 0.0))
            H.append("</table>")
            H.append(_column_fc_html(acc.get("column_fc"), lvl))                      # B7
            H.append(_base_connections_html(acc.get("base_connections"), lvl))        # RF-32
            brg = acc.get("brace_range")                                               # final 2026-12-11, item B
            if brg:
                gv = brg["governing"]
                H.append('<p class="note"><b>Buckling braces, Table C3.4 modelling range d at %s:</b> worst total / d %s (%s @ z %d in, %s %.3f in vs d %.3f in; %d braces). '
                         'IO / LS / CP above are judged on the plastic axial deformation, total minus &Delta;<sub>y</sub> (AISC 342-22 C3.4a.1.b, Eqs. C3-1 / C3-2); '
                         'the limits shown are &Delta;<sub>y</sub> + the Table C3.4 value because the monitor records the total deformation; &Delta; = P<sub>CE</sub>L<sub>c</sub>/(EA<sub>g</sub>) (Eq. C3-2, user decision 2026-12-11), '
                         'the elastic part over a longer work-point element subtracted, plastic allowances not scaled by L/L<sub>c</sub>. %s.</p>'
                         % (lvl, _tag(_AR.dc_ok(brg["worst"]), "%.2f" % brg["worst"], "%.2f — beyond d" % brg["worst"]), gv["section"], gv["z_in"], gv["sense"],
                            abs(gv["deformation_in"]), gv["b_in"], brg["n"], brg["basis"]))
            H.append('<figure><img src="%s"><figcaption>Mechanism census at %s — a beam-hinging (strong-column) mechanism shows blue bars at every level and red '
                     'only at the base; red bars mid-height indicate column hinging (story mechanism) and must be reconciled with the AISC 341 SCWB check in the '
                     'main report.</figcaption></figure>' % (fig_hinges(run, R["hinges"], acc, lvl), lvl))
        H.append('<figure><img src="%s"><figcaption>Story drift ratios at the target displacements (compare with the C<sub>d</sub>-amplified design drift '
                 'and the 2%% ASCE 7 limit reported in Chapter 8 of the main report).</figcaption></figure>' % fig_drift(R["acc"], run["heights"]))

    # 3 comparison
    H.append("<h2>3. What this adds to the AISC design package</h2>")
    H.append("<table><tr><th>Question the linear package cannot answer</th><th>Pushover evidence</th><th>Where it lands in the main report</th></tr>")
    for d, run in runs.items():
        R = results[d]; n1 = R["nsp"]["BSE-1N"]; n2 = R["nsp"]["BSE-2N"]; p = R["p695"]
        H.append("<tr><td>Actual overstrength vs Ω<sub>0</sub> = %s (%s)</td><td>Ω = %s</td><td>Ch. 9 capacity design — Ω<sub>0</sub>Q<sub>E</sub> column/collector forces</td></tr>"
                 % (_f(p.get("Omega0_design", b.Om0), 1), d, _f(p["Omega"])))
        H.append("<tr><td>Does a ductile (beam-hinging) mechanism form? (%s)</td><td>%d beam / %d column hinges yielded at δ<sub>t</sub> BSE-2N</td><td>Ch. 9 SCWB ratio</td></tr>"
                 % (d, sum(c["beam_yielded"] for c in R["acc"]["BSE-2N"]["census"]), sum(c["col_yielded"] for c in R["acc"]["BSE-2N"]["census"])))
        _md = R["acc"]["BSE-2N"].get("max_story_drift")
        H.append("<tr><td>Inelastic drift demand at MCE<sub>R</sub> (%s)</td><td>roof δ<sub>t</sub>/H = %.2f%%, max story %s</td><td>Ch. 8 drift (C<sub>d</sub>δ<sub>e</sub>/I<sub>e</sub>)</td></tr>"
                 % (d, 100 * n2["target_over_H"], ("%.2f%%" % (100 * _md)) if _md is not None else "— (δ<sub>t</sub> not reached)"))
        def _lvl(a, k):
            return _fdc(a["worst_DC"].get(k)) if a.get("status", "evaluated") == "evaluated" else ("TARGET NOT REACHED" if a.get("status") == "target_not_reached" else "NOT EVALUATED")
        _l1, _l2 = _PF.bpon_levels(prm.get("_risk_category") or "I_II")
        H.append("<tr><td>Component deformation acceptance (%s)</td><td>%s D/C %s at BSE-1N · %s D/C %s at BSE-2N</td><td>Ch. 6 member D/C (strength only)</td></tr>"
                 % (d, _l1, _lvl(R["acc"]["BSE-1N"], _l1), _l2, _lvl(R["acc"]["BSE-2N"], _l2)))
    H.append("</table>")

    # 4 verification list
    H.append("<h2>4. Items the Pushover Analyst must verify before this supplement is issued</h2><ol>")
    pz_mode = (prm.get("panel_zones") or {}).get("mode", "rigid")
    pz_mat = (prm.get("panel_zones") or {}).get("material", "elastic")
    n_pz = (hinge_stats or {}).get("panel_zones", 0)
    if str(pz_mode).lower() == "scissors":
        pz_item = ("Panel zones: scissors-style joint rotational springs (mode=<code>scissors</code>, material=<code>%s</code>, "
                   "%d FR joints) at the centreline between the column node and FR-beam attachment node; "
                   "IMK end hinges retained. Not a full 8-bar Krawinkler model (no geometric rigid offsets). "
                   "Do not also apply the C5.4a PZ ductility modifier. Bare frame, no composite slab — consider NIST GCR 17-917-46v2."
                   % (pz_mat, n_pz))
    else:
        pz_item = ("Panel zones rigid, no composite-slab stiffness, bare centreline model — same idealisation as the linear package; "
                   "set <code>panel_zones.mode=scissors</code> in hinge_params for opt-in flexible PZ (ATC-114); consider NIST GCR 17-917-46v2.")
    items = [("Component parameters: values not supplied and verified by the user — %s. Check them against the printed AISC 342-22 tables "
              "(Tables C2.2 / C3.6 / C3.4 / C5.5, both ductility lines) and remove them from the group's <code>unverified</code> list."
              % (_PS.unverified_text(prm) or "the file has verified=false")) if not prm.get("verified") else
             "Component parameters: every value the model used is user-supplied (%s)." % str(prm.get("source") or "")[:200],
             "NSP per ASCE 41-23: idealisation §7.4.3.2.5 (Figure 7-3), T<sub>e</sub> Eq. (7-28), δ<sub>t</sub> Eq. (7-29), C<sub>1</sub> (7-30), C<sub>2</sub> (7-31), μ<sub>strength</sub> (7-32), μ<sub>max</sub> (7-33), α<sub>e</sub> (7-34), C<sub>m</sub> Table 7-4, C<sub>0</sub> = Γ<sub>1</sub>φ<sub>roof</sub> (§7.4.3.3.2 first option); α<sub>PΔ</sub> approximated by the first-storey stability coefficient.",
             _site_item(prm, results),
             # scope fix B3/B30: the gravity actually applied (pushover.member_gravity), not the pre-2026-12 equal nodal spread
             "Gravity in the push: %s. One-way decks and modelled infill beams (HR static-model load path) are not reproduced; the vertical support reactions were checked against the applied gravity." % (prm.get("gravity_for_pushover") or {}).get("expr_used", "per the parameter file"),
             pz_item,
             _column_fc_item(results),
             _directions_item(prm, runs, results),
             _settings_item(prm, runs),
             "Higher-mode check (ASCE 41-23 §7.3.2.1 item 2), computed here from the pushover model's modes: %s. Where significant, "
             "the NSP is permitted only with a supplementary LDP (not part of this supplement)." % "; ".join(
                 "%s: %s" % (d, (lambda hm: ("max ratio %.2f at story %d → %s" % (hm["max_ratio"], hm["story_max"], hm["status"].replace("_", " ")))
                                 if hm.get("max_ratio") is not None else "NOT EVALUATED (%s)" % hm.get("reason", ""))(
                     (results[d]["nsp"].get("BSE-1N") or {}).get("higher_modes") or {})) for d in runs)]
    H += ["<li>%s</li>" % i for i in items]
    H.append("</ol>")
    html = "\n".join(H)
    with open(os.path.join(outdir, "pushover_report.html"), "w", encoding="utf-8") as f:
        f.write(html)
    # JSON package (no per-step arrays except the curves)
    pk = dict(building=pkg.name, generated=ts, params_verified=bool(prm.get("verified")), params_source=prm.get("source"),
              params_unverified=prm.get("_used_unverified") or {}, params_verified_claimed=bool(prm.get("_verified_claimed")),
              risk_category=prm.get("_risk_category"), bpon_levels=list(_PF.bpon_levels(prm.get("_risk_category") or "I_II")),
              numerics=prm.get("numerics", {}),
              basis=vars(b) | {"sources": b.sources}, hinge_stats=hinge_stats, gravity=gravity_table, directions={},
              complete=not pending, directions_pending=pending, elapsed_s=round(elapsed_s, 1))
    if _exist:                                                       # NL-R2-04: only for a declared existing structure
        pk["existing_structure"] = dict(_exist, statement=_EX.warning_text(_exist, "the pushover (ASCE 41-23 NSP)"))
    if _ud:
        pk["user_designed"] = dict(confirmed=_ud["confirmed"], statement=_UD.warning_text(_ud, "the pushover (ASCE 41-23 NSP)"))
    pk["nsp_settings_used"] = [list(x) for x in (prm.get("_nsp_settings_used") or [])]          # B25
    pk["multidirectional"] = prm.get("_multidirectional")                                      # B8 / 7.2.6
    pk["site_class_run"], pk["TL_s"], pk["TL_source"] = prm.get("_site_class"), prm.get("_TL_s"), prm.get("_TL_source")   # B26 / B12
    pk["spectrum_route"] = prm.get("_spectrum_route")                                          # C1-10: route, source, ordinates
    for d, run in runs.items():
        R = results[d]
        pk["directions"][d] = dict(T1=run["pattern"]["T1"], mode=run["pattern"]["mode"], meff_frac=run["pattern"]["meff_frac"],
                                   stop_reason=run["stop_reason"], tail=run.get("tail"), curve_u_in=[round(x, 4) for x in run["rec"]["u"]],
                                   curve_V_kip=[round(x, 2) for x in run["rec"]["V"]], nsp=R["nsp"], p695=R["p695"],
                                   acceptance={k: {kk: vv for kk, vv in a.items()} for k, a in R["acc"].items()},
                                   strength_loss_events=_sle_json(R.get("strength_loss")),
                                   axis=run.get("axis", d[:1]), sense=run.get("sense", 1), halvings=run.get("halvings"),   # B8 / B11
                                   plateau=run.get("plateau"),                                                            # RF-B
                                   torsion=run.get("torsion"))
        with open(os.path.join(outdir, "curve_%s.csv" % d), "w") as f:
            f.write("roof_disp_in,base_shear_kip\n" + "\n".join("%.5f,%.3f" % (u, V) for u, V in zip(run["rec"]["u"], run["rec"]["V"])))
    tmp = os.path.join(outdir, "pushover_package.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pk, f, indent=1, default=str)
    os.replace(tmp, os.path.join(outdir, "pushover_package.json"))      # atomic: readers never see a half-written file
    return os.path.join(outdir, "pushover_report.html")


# --------------------------------------------------------------------------- B7 / B8 / B12 / B25 / B26 text
def _site_txt(n):
    sc = n.get("site_class")
    if sc is None:
        return "—"
    a = "%s%s" % (_f(n.get("C1_site_factor_a"), 0), " <span class='warn'>USER DECISION</span>" if n.get("C1_site_factor_user_decision") else "")
    return "%s · %s · %s" % (sc, a, _f(n.get("TL_s"), 1) if n.get("TL_s") else "not applied")


def _tor_txt(n):
    st = n.get("torsion_status")
    if st is None:
        return "—"
    if st == "evaluated":
        t = n.get("torsion") or {}
        return "× %.3f (roof %.3f; max η incl. accidental %.2f)" % (n["torsion_ratio"], t.get("ratio_roof", 1.0), t.get("eta_max_with_accidental") or 0.0)
    return '<span class="warn">%s</span> — × 1.000: %s' % (str(st).upper().replace("_", " "), (n.get("torsion") or {}).get("reason", ""))


def _column_fc_html(cf, lvl):
    if cf is None:
        return ""
    if cf.get("error"):
        return '<p class="ng">Columns, AISC 342-22 C3-9/C3-10/C3-11 at %s: NOT EVALUATED — %s</p>' % (lvl, cf["error"])
    if not cf.get("worst"):
        return '<p class="note">Columns, AISC 342-22 C3-9/C3-10/C3-11 at %s: %s.</p>' % (lvl, cf.get("note", "no column in compression"))
    w = cf["worst"]
    f2 = lambda v: "—" if v is None else "%.2f" % v                     # RF-18: C3-9 not evaluable at an axial failure
    c39 = lambda r: ("AXIAL FAILURE (C3-9 not evaluable)" if r.get("axial_failure")
                     else "%s / %s" % (f2(r["C3_9_without_permission"]), f2(r["C3_9_with_permission"])))
    rows = "".join("<tr><td>%s</td><td>%s</td><td>%.0f</td><td>%s</td><td>%.0f</td><td>%.0f · %.0f</td><td>%.0f · %.0f</td><td>%.2f</td><td>%s</td><td>%.2f</td><td>%.2f</td><td><b>%.2f</b></td><td>%s</td></tr>"
                   % (r["tag"], r["section"], r["z_in"], r["end"], r["PUF"], r["Mmaj"], r["Mmin"], r["MCx"], r["MCy"], r["gamma_chi"],
                      c39(r), r["C3_10"], r["C3_11"], r["DC"], r["combo"])
                   for r in cf["rows"][:12])
    axf = (" <b>Axial failure at %d column(s) (%s)</b>: %s (RF-18)." % (w["n_axial_failure"], ", ".join(w.get("axial_failure_columns") or []),
                                                                       _AXF_TEXT()) if w.get("n_axial_failure") else "")
    return ("<p><b>Columns in compression — AISC 342-22 C3.4a.2.b at %s (%s, %s): worst %s</b> (C3-9 %s, C3-10 %.2f, C3-11 %.2f; "
            "%d columns, %d in tension not checked). %s. %s.%s%s</p>"
            "<table><tr><th>col</th><th>section</th><th>z (in)</th><th>end</th><th>P<sub>UF</sub> (kip)</th><th>M<sub>Ux</sub> · M<sub>Uy</sub> (k-in)</th>"
            "<th>M<sub>Cx</sub> · M<sub>Cy</sub> (k-in)</th><th>γχ</th><th>C3-9 without / with 0.15 permission</th><th>C3-10</th><th>C3-11</th><th>D/C</th><th>demand</th></tr>%s</table>"
            % (lvl, cf["perf"], "in the verdict, counted (ruling 7)" if cf["mode"] == "verdict" else "INFORMATIVE (nsp.column_fc_check)",
               _tag(_AR.dc_ok(w["DC"]), "%.2f" % w["DC"], "%.2f — NG" % w["DC"]), f2(w["C3_9"]), w["C3_10"], w["C3_11"], cf["n"], cf.get("n_tension", 0),
               cf["basis"], cf["permission"],
               (" Orthogonal 30%% forces added (7.2.6.1): %s." % ", ".join(cf["companions"])) if cf.get("companions") else "", axf, rows))


def _base_connections_html(bc, lvl):
    """RF-32: force-controlled column-base connections at delta_t (ASCE 41-23 Eq. 7-41 against Q_CL)."""
    if not bc:
        return ""
    if bc.get("error"):
        return '<p class="ng">Base connections at %s: NOT EVALUATED — %s</p>' % (lvl, bc["error"])
    rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%.2f</td><td><b>%.2f</b></td><td>%s</td></tr>"
                   % (r["node"], r["ele"], r["section"], r["governing"], r["gamma_chi"], r["DC"], "; ".join(r["open_items"]) or "—")
                   for r in bc.get("rows") or [])
    w = bc.get("worst")
    head = ("<p><b>Column-base connections at %s (%s): worst D/C %s</b>. Every base action is force-controlled (%s); %s. "
            "Base springs: %s.%s</p>" % (lvl, bc.get("perf"), _tag(_AR.dc_ok(w), "%.2f" % w, "%.2f — NG" % w) if w is not None else "—",
                                         bc.get("basis"), bc.get("clause"), "; ".join(bc.get("notes") or []) or "—",
                                         (" <b>Open force-controlled items (never a pass):</b> %s." % "; ".join(bc["open_items"])) if bc.get("open_items") else ""))
    return head + ("<table><tr><th>base node</th><th>column</th><th>section</th><th>governing check</th><th>γχ</th><th>D/C</th>"
                   "<th>not evaluated</th></tr>%s</table>" % rows if rows else "")


def _column_fc_item(results):
    out = []
    for d, R in results.items():
        for lvl, a in R["acc"].items():
            cf = a.get("column_fc")
            if cf and cf.get("worst"):
                out.append("%s %s %s %.2f (C3-9 %.2f without / %.2f with the 0.15 permission)" % (d, lvl, cf["perf"], cf["worst"]["DC"],
                           cf["worst"]["C3_9_without_permission"], cf["worst"]["C3_9_with_permission"]))
    return ("Force-controlled column axial force and the column member check (ASCE 41-23 Eq. 7-41; AISC 342-22 C3-9/C3-10/C3-11) "
            "evaluated at δ<sub>t</sub> from the concurrent P-M of the push: %s. Confirm the column axial criticality (Table 7-8 γ; "
            "USER DECISION, default critical), the knowledge factor κ (default 1.0) and whether the 0.15 out-of-plane permission is "
            "claimed. Not evaluated: connection welds/bolts, columns in net tension, Exception 1 of 7.5.3.2.3."
            % ("; ".join(out) if out else "no evaluated level"))


def _directions_item(prm, runs, results):
    lab = list(runs)
    both = all(any(x == a + s for x in lab) for a in {d[:1] for d in lab} for s in ("", "-"))
    md = prm.get("_multidirectional") or {}
    tors = ["%s × %.3f" % (d, float(((results[d]["nsp"].get("BSE-2N") or {}).get("torsion_ratio") or 1.0))) for d in runs]
    return ("Directions pushed: %s (%s; ASCE 41-23 7.4.3.2.1 requires both senses). Accidental torsion (7.2.4.2.3 item 3(b)) "
            "target amplification: %s. Multidirectional effects (7.2.6): %s%s."
            % (", ".join(lab), "both senses of each axis" if both else "<span class='ng'>NOT both senses — incomplete</span>",
               ", ".join(tors), ("required, orthogonal 30%% forces in the column check" if md.get("applied") else
                                 ("required but NOT applied" if md.get("required") else "not applied")),
               (" — " + md["reason"]) if md.get("reason") else ""))


def _settings_item(prm, runs):
    used = prm.get("_nsp_settings_used") or []
    hv = ["%s: %d halvings (max %d in a row)%s" % (d, (r.get("halvings") or {}).get("total", 0), (r.get("halvings") or {}).get("consecutive_peak", 0),
          (", the pre-fix total-count rule would have stopped at u = %.2f in" % r["halvings"]["legacy_stop_u_in"]) if (r.get("halvings") or {}).get("legacy_stop_u_in") is not None else "")
          for d, r in runs.items()]
    tb = prm.get("_time_limit_s", "—")
    pls = [(d, r.get("plateau") or {}) for d, r in runs.items()]
    rule = next((p.get("settings", {}).get("rule") for d, p in pls if p.get("settings")), None)
    acc = ["%s: %s" % (d, p.get("text")) for d, p in pls if p.get("accepted")]
    pl_txt = (" Plateau acceptance (RF-B): %s. %s" % (rule, ("Applied — " + "; ".join(acc) + ".") if acc else "Not triggered in any direction.")) if rule else ""
    return ("Procedure settings actually used: %s; tail strategies %s (%s); time limit per push direction %s (%s). Solver step halving: %s (stop after more than %s "
            "consecutive halvings)."
            % ("; ".join("%s = %s (%s)" % (k, v, how) for k, v, how in used) or "—", prm.get("_tail_strategies", "—"),
               prm.get("_tail_source", "—"), ("none" if tb is None else ("%s s" % tb if tb != "—" else tb)),
               prm.get("_time_limit_source", "—"), "; ".join(hv) or "—",
               next(iter(((r.get("halvings") or {}).get("max_consecutive") for r in runs.values())), 8))) + pl_txt


# C1-21 (grounded: plan c1-SNL-001b q48, ASCE 41-23 Table 2-5 and its footnote): only the STRUCTURAL levels are evaluated
BPON_SCOPE_NOTE = ("Scope: only the structural performance levels of the BPON (ASCE 41-23 Table 2-5) are evaluated here. "
                   "The BPON also sets nonstructural performance levels at each hazard level (for BSE-2N they are deemed to be met "
                   "through the ASCE 7 provisions for new nonstructural components); nonstructural components are outside this tool "
                   "and must be addressed by the design of record.")


def _site_item(prm, results):
    """B26: the site class and T_L actually used (never the parameter file's default_site_class)."""
    n = next((R["nsp"].get("BSE-1N") for R in results.values() if R.get("nsp")), None) or {}
    sc = n.get("site_class") or prm.get("_site_class") or (prm.get("nsp") or {}).get("default_site_class")
    return ("Site class for C<sub>1</sub>: %s (%s, a = %s%s); T<sub>L</sub> = %s (%s). %s"
            % (sc, "value passed to this run (--site-class)", _f(n.get("C1_site_factor_a"), 0),
               ("; " + n["C1_site_factor_basis"]) if n.get("C1_site_factor_user_decision") else "",
               (_f(n.get("TL_s"), 1) + " s") if n.get("TL_s") else "not applied", prm.get("_TL_source", "—"), nsp_route_text(prm)))


def nsp_route_text(prm):
    """C1-10: the NSP spectrum route (ASCE 41-23 2.3.2), its source / reason and the ordinates used."""
    r = (prm or {}).get("_spectrum_route")
    if not r:
        return ("Spectrum route: two-period from S<sub>DS</sub>, S<sub>D1</sub> of the package (route not recorded); BSE-2N = 1.5 × "
                "the design spectrum, BSE-1N = the design spectrum.")
    t = r.get("text") or ""
    if r.get("route") == "multi_period":
        t += (" BSE-2N = the MCE<sub>R</sub> ordinates, BSE-1N = 2/3 of them (ASCE 41-23 2.3.1.1 / 2.3.1.2); the near-field factor "
              "λ uses S<sub>X1</sub> at BSE-2N from ASCE 7-22 21.4. Ordinates (s: g): "
              + ", ".join("%g: %.3f" % (p, a) for p, a in zip(r.get("periods") or [], r.get("sa_mcer") or [])) + ".")
    else:
        t += " BSE-2N = 1.5 × the two-period design spectrum, BSE-1N = the design spectrum (ASCE 41-23 2.3.1 / 2.3.2.2)."
    return ("<b>%s</b>" % t) if r.get("forced_fallback") else t
