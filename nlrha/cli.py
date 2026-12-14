"""cli.py -- Non Linear Dynamic Bot tool.

    python -m nlrha scale   <steltic package>  [--site-class D] [--n 11] [--out DIR]      # select + scale only (fast)
    python -m nlrha run     <steltic package>  [--pushover-dir DIR] [--n 11] [--dt 0.01] [--records 1-11] [--only-records 4] [--out DIR] [--resume]
                                               [--xi 0.025] [--params hinge_params.json] [--free-vib 5]
Outputs (default <job>/nlrha/): nlrha_report.html, nlrha_package.json, gm_scaling.json, per-record peaks in the package;
records/r<i>.pkl, one per finished record (NL-R2-26: `run --resume` continues an interrupted suite from them).
"""
from __future__ import annotations
import argparse, json, os, sys, time


def _load(args):
    from pushover import package_reader as PR, hinge_models as HM, nonlinear_model as NM
    from . import model as MD
    pkg = PR.load(args.package); print(PR.summary(pkg))
    from pushover import existing as EX                           # NL-R2-04 (warning only): new-building criteria
    EX.print_warning(EX.existing_structure(getattr(pkg, "root", None)), "the NLRHA (ASCE 7-22 Chapter 16)")
    from pushover import user_designed as _UD
    _UD.print_warning(_UD.info(getattr(pkg, "root", None)), "the NLRHA (ASCE 7-22 Chapter 16)")
    prm = HM.load_params(args.params)
    from . import ch16 as C16                                     # B36: job copy of the Chapter 16 rules (--ch16)
    try:
        ch16 = C16.load(getattr(args, "ch16", None))
    except ValueError as ex:
        sys.exit(str(ex))
    print("[16] Chapter 16 rules:", C16.source_text(ch16))
    tr = getattr(args, "truncated_record", None)                  # timelimit: how a record stopped at the time limit counts
    if tr:
        ch16["unacceptable_response"]["truncated_record"] = tr
        ch16["unacceptable_response"]["truncated_record_source"] = "--truncated-record %s" % tr
    from . import acceptance as _AC
    print("[16] a record stopped at the time limit / step budget:", _AC.truncated_record_policy(ch16),
          "(ch16 unacceptable_response.truncated_record%s)" % ((" <- --truncated-record") if tr else ""))
    b = pkg.basis
    if b.SDS is None or b.SD1 is None:
        sys.exit("design basis incomplete (SDS/SD1) -- add cfg.py to the package")
    TL = cfg_TL(pkg)
    return pkg, prm, ch16, TL


def cfg_TL(pkg, default=8.0):
    """Long-period transition period T_L (s): the EXECUTED cfg's seis TL (NL-R2-06 remainder -- never regexed out of the
    text), else `default` (8.0 s, the value this tool has always used when the package gives none)."""
    from pushover import cfg_values as CV
    v = CV.number(CV.seis_value(CV.executed_cfg(pkg.root)[0], "TL"))
    return v if v is not None and v > 0 else default


def _refuse_unsupported(pkg):
    """NL-R2-13: a system the nonlinear builder has no model for (STMF) is refused before any analysis."""
    from pushover import hinge_models as HM
    why = HM.unsupported_system(pkg.basis)
    if why:
        sys.exit("NLRHA NOT EVALUATED -- " + why)


def _library(args):
    """The record library: the shipped set, or the sets / user folders named by --records-set (several allowed)."""
    dirs = getattr(args, "records_set", None) or []
    if isinstance(dirs, str):
        dirs = [dirs]
    if not dirs:
        from . import ground_motions as GM
        idx, recs = GM.library(None)
        return [dict(dir=None, set=idx.get("set"), n=len(recs))], recs
    from . import site_hazard as SH
    return SH.library_from([os.path.abspath(d) for d in dirs])


def _target(args, pkg, TL=None):
    """C1-10: (target tuple or None, deagg or None, pulse_fraction, hazard dict or None, spectrum route) from --target /
    --spectrum-file / --lat --lon / --site-hazard.

    --target auto (default): the multi-period MCE_R route whenever multi-period values are available (a job spectrum
    file, a site latitude / longitude fetched now from the USGS service, or the package's site_hazard.json), else the
    two-period spectrum under ASCE 7-22 11.4.5 Exception 2 (the report states the route and the reason).
    code: the two-period spectrum (an explicit choice where multi-period values exist: disclosed as such).
    mcer: the multi-period route, required. cs: the conditional spectrum of the site hazard (Method 2, 16.2.1.2).
    A site that is given but cannot be fetched stops the run unless --allow-two-period-fallback (disclosed)."""
    from . import spectrum_route as SR, acceptance as AC
    kind = getattr(args, "target", None) or "auto"
    path = getattr(args, "site_hazard", None) or os.path.join(str(pkg.root), "nlrha", "site_hazard.json")
    hz = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else None
    if getattr(args, "site_hazard", None) and hz is None:
        sys.exit("--site-hazard %s: file not found" % path)
    TL = TL if TL is not None else cfg_TL(pkg)
    try:
        rc = AC.risk_category(pkg, getattr(args, "risk_category", None))
    except Exception:                                               # noqa: BLE001
        rc = "II"
    try:
        route = SR.resolve(pkg.basis.SDS, pkg.basis.SD1, TL, spectrum_file=getattr(args, "spectrum_file", None),
                           site_hazard=(path if hz is not None else None), lat=getattr(args, "lat", None), lon=getattr(args, "lon", None),
                           site_class=str(getattr(args, "site_class", "D") or "D").upper(), risk_category={"I_II": "II"}.get(rc, rc),
                           allow_two_period_fallback=bool(getattr(args, "allow_two_period_fallback", False)), TL_pkg_source="cfg.py seis TL")
    except SR.SpectrumRouteError as ex:
        sys.exit("NLRHA NOT RUN -- spectrum route: %s" % ex)
    if kind == "code" and route["route"] == "multi_period":
        route = SR.two_period_route(pkg.basis.SDS, pkg.basis.SD1, TL, forced=True,
                                    reason="--target code chosen although multi-period values are available (%s): explicit user choice, "
                                           "not ASCE 7-22 11.4.5 Exception 2" % route["source"])
    if kind == "mcer" and route["route"] != "multi_period":
        sys.exit("--target mcer needs multi-period values: supply --spectrum-file, --lat/--lon or run `python -m nlrha hazard <package> --lat .. --lon ..` first")
    print("[target] " + SR.summary(route, short=True))
    tgt, deagg, pf = None, None, float(getattr(args, "pulse_fraction", 0) or 0)
    if kind in ("auto", "mcer") and route["route"] == "multi_period":
        tgt = SR.target_tuple(route)
    if kind == "cs":
        from . import site_hazard as SH
        if hz is None:
            sys.exit("--target cs needs a site hazard file: run `python -m nlrha hazard <package> --lat .. --lon ..` first (looked for %s)" % path)
        cs_i = 0
        if getattr(args, "cs_period", None):
            cs_i = min(range(len(hz["targets"]["cs"])), key=lambda i: abs(hz["targets"]["cs"][i]["T_star"] - float(args.cs_period)))
        tgt = SH.target_from_hazard(hz, "cs", cs_i)
    if hz is not None and kind != "code":
        cs = hz["targets"].get("cs") or []
        key = "%.3f" % cs[0 if kind != "cs" else cs_i]["T_star"] if cs else None
        deagg = (hz.get("deagg") or {}).get(key) if key else None
        pf = getattr(args, "pulse_fraction", None)
        pf = float(pf) if pf is not None else float((hz.get("near_fault") or {}).get("pulse_fraction") or 0.0)
    if tgt is not None or deagg is not None:
        print("[target] %s; disaggregation %s; pulse share %.0f%%" % (tgt[2] if tgt else "two-period code spectrum",
              ("M %.2f R %.0f km eps %.2f" % (deagg["mean"]["M"], deagg["mean"]["R_km"], deagg["mean"]["eps"])) if deagg else "none", 100 * pf))
    route["target_kind"] = kind if kind != "auto" else ("mcer" if route["route"] == "multi_period" else "code")
    return tgt, deagg, pf, hz, route


def _route_record(route):
    from . import spectrum_route as SR
    return SR.record(route)


def _hazard_file(args, pkg):
    """The site hazard written by `nlrha hazard` (--site-hazard, else <package>/nlrha/site_hazard.json), or None."""
    path = getattr(args, "site_hazard", None) or os.path.join(str(pkg.root), "nlrha", "site_hazard.json")
    if not os.path.exists(path):
        return None
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception as ex:                                         # noqa: BLE001 -- a broken file must not pass silently
        sys.exit("site hazard file %s cannot be read: %s" % (path, ex))


def near_fault_record(hz, ch16):
    """C1-13 -- ASCE 7-22 16.2.4 (grounded: plan nlfix-nlrha-001 q11; c1-SNL-001a q08): at a near-fault site the pairs from
    a nearby source are to be rotated to the fault-normal / fault-parallel directions. The tool does not apply that
    rotation. When the site hazard's near-fault screen says YES the suite is recorded as near-fault with the rotation NOT
    applied: ch16 orientation.near_fault_rotation.on_near_fault = "incomplete" (default) -> the verdict is INCOMPLETE
    (suite check, acceptance.suite_checks); "stop" -> the run stops before analysis. None where there is no hazard file
    or the screen says no."""
    nf = (hz or {}).get("near_fault") or {}
    if not nf.get("near_fault"):
        return None
    pol = str((((ch16 or {}).get("orientation") or {}).get("near_fault_rotation") or {}).get("on_near_fault", "incomplete")).lower()
    src = ", ".join("%s (M %.1f, %.0f km)" % (x.get("name"), x.get("M") or 0, x.get("R_km") or 0) for x in (nf.get("sources") or [])[:4])
    text = ("16.2.4: near-fault site (site hazard screen: %s) -- fault-normal / fault-parallel rotation of the pairs NOT applied by this tool"
            % (src or "near-fault sources found"))
    if pol == "stop":
        sys.exit(text + " (orientation.near_fault_rotation.on_near_fault = stop)")
    return dict(near_fault=True, rotation_applied=False, policy=pol, sources=(nf.get("sources") or [])[:4], text=text)


def cmd_hazard(args):
    """Site-specific hazard: USGS design maps + disaggregation -> nlrha/site_hazard.json (+ site_hazard.html)."""
    from . import site_hazard as SH, model as MD
    pkg, prm, ch16, TL = _load(args)
    if args.t1:
        T1x = T1y = float(args.t1); T90 = None
    else:
        loads, gtab, split = MD.ch16_gravity(pkg, ch16)
        PG, modal, lo, hi = _modal_and_range(pkg, prm, ch16, loads)
        T1x, T1y, T90 = modal["T1x"], modal["T1y"], modal["T90"]
    from . import ground_motions as GM
    lo, hi = GM.period_range(T1x, T1y, T90, ch16["period_range"]["upper_factor"])
    from . import acceptance as AC
    rc = AC.risk_category(pkg, args.risk_category)
    design = json.load(open(args.design_json)) if args.design_json else None
    deaggs = json.load(open(args.deagg_json)) if args.deagg_json else None
    sigma = json.load(open(args.sigma)) if args.sigma else None
    cps = [float(x) for x in (args.cs_period or [])] or None
    hz = SH.build_site_hazard(args.lat, args.lon, T1x, T1y, site_class=args.site_class, risk_category={"I_II": "II"}.get(rc, rc), vs30=args.vs30,
                              return_period=args.return_period, T_lower=lo, T_upper=hi, conditioning_periods=cps, sigma_model=sigma,
                              design=design, deaggs=deaggs, fetch=not args.offline)
    out = args.out or os.path.join(str(pkg.root), "nlrha"); os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "site_hazard.json")
    json.dump(hz, open(path, "w", encoding="utf-8"), indent=1)
    print("wrote", path)
    d = hz["design"]
    print("[hazard] SDS %.3f SD1 %.3f (package %.3f / %.3f) SMS %.3f SM1 %.3f TL %s SDC %s" % (d["sds"], d["sd1"], pkg.basis.SDS, pkg.basis.SD1, d["sms"], d["sm1"], d["tl"], d["sdc"]))
    for c in hz["targets"]["cs"]:
        print("[hazard] CS at T* %.2f s: M %.2f R %.1f km eps %.2f (%s, %d yr)" % (c["T_star"], c["M"] or 0, c["R_km"] or 0, c["eps"], c["imt"], c["return_period"]))
    if hz.get("envelope"):
        print("[hazard] CS envelope / MCE_R over %.2f-%.2f s: min %.2f, >= MCE_R over %.0f%% of the range" % (lo, hi, hz["envelope"]["min_ratio_to_mcer"], 100 * hz["envelope"]["covered_share"]))
    nf = hz["near_fault"]
    print("[hazard] near-fault: %s" % ("YES -- %s, pulse share %.0f%%" % (", ".join("%s (M %.1f, %.0f km, %.0f%%)" % (x["name"], x["M"], x["R_km"], x["contribution_pct"]) for x in nf["sources"][:4]), 100 * nf["pulse_fraction"]) if nf["near_fault"] else "no"))
    if abs(d["sds"] - (pkg.basis.SDS or 0)) > 0.05 or abs(d["sd1"] - (pkg.basis.SD1 or 0)) > 0.05:
        print("!! the package's SDS/SD1 differ from the USGS values for this site -- the linear design basis needs a second look")
    try:
        _hazard_html(out, hz, lo, hi)
    except Exception as ex:                                            # noqa: BLE001
        print("[hazard] figure skipped:", ex)


def _hazard_html(out, hz, lo, hi):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from . import site_hazard as SH, report as RP
    import numpy as np
    fig, ax = plt.subplots(figsize=(7.4, 4.6))
    t = hz["targets"]; mp = t["mcer_multi_period"]
    ax.plot([max(x, 0.01) for x in mp["periods"]], mp["sa"], color="#b3261e", lw=2.2, label="multi-period MCE$_R$ (USGS, 16.2.1.1)")
    d = hz["design"]
    if d.get("tl") and d.get("sds"):
        from . import ground_motions as GM
        T = np.geomspace(0.02, 10, 120); ax.plot(T, GM.target_mcer(T, d["sds"], d["sd1"], d["tl"]), color="#b3261e", lw=1, ls="--", label="1.5 x two-period design spectrum (11.4.6)")
    for c in t["cs"]:
        ax.plot(c["periods"], c["sa"], lw=1.8, label="CS at T* = %.2f s (M %.1f, R %.0f km, ε %.2f)" % (c["T_star"], c["M"] or 0, c["R_km"] or 0, c["eps"]))
        ax.axvline(c["T_star"], color="#999", lw=0.7, ls=":")
    ax.axvspan(lo, hi, color="#f0ad4e", alpha=0.15, label="period range 16.2.3.1: %.2f–%.2f s" % (lo, hi))
    ax.set_xscale("log"); ax.set_yscale("log"); ax.set_xlabel("period (s)"); ax.set_ylabel("Sa (g), 5% damped, maximum direction"); ax.grid(alpha=.3, which="both"); ax.legend(fontsize=7.5)
    ax.set_title("Site-specific targets for the Chapter 16 suite", fontsize=11)
    png = RP._png(fig)
    html = ("<style>%s</style><title>Site hazard</title><h1>Site-specific hazard for the Chapter 16 suite</h1>%s<figure><img src='%s'><figcaption>Targets: the USGS multi-period MCE<sub>R</sub> spectrum (Method 1) and the conditional spectra at the conditioning period(s) (Method 2, 16.2.1.2).</figcaption></figure>"
            "<p>Sources: %s.</p><p class='note'>The conditional spectra use a constant-ε reading of the disaggregation and the σ<sub>ln</sub>(T) curve recorded in site_hazard.json (%s); at T* the CS equals the MCE<sub>R</sub> regardless of σ.</p>"
            % (RP.CSS, SH.hazard_summary_html(hz), png, "; ".join(hz["sources"]), hz["sigma_model"]["source"]))
    open(os.path.join(out, "site_hazard.html"), "w", encoding="utf-8").write(html)
    print("wrote", os.path.join(out, "site_hazard.html"))


def cmd_criteria(args):
    from . import design_criteria as DC
    docx, html = DC.write(args.package, out=args.out, project=args.project, engineer=args.engineer, reviewer=args.reviewer, params_path=args.params, risk_category=args.risk_category,
                          ch16_path=getattr(args, "ch16", None))
    print("wrote", docx); print("wrote", html)


def cmd_library(args):
    from . import site_hazard as SH
    idx = SH.scan_folder(args.folder, write_index=True)
    known = sum(1 for r in idx["records"] if r.get("M") is not None)
    print("%s: %d pairs indexed (%d with M / R metadata, %d flagged pulse) -> %s" % (args.folder, len(idx["records"]), known, sum(1 for r in idx["records"] if r.get("pulse")), os.path.join(args.folder, "index.json")))


def _modal_and_range(pkg, prm, ch16, loads):
    from pushover import nonlinear_model as NM
    from . import model as MD, ground_motions as GM
    PG = NM.column_gravity_axials(pkg, loads)
    hinges, stats, elastic = MD.build(pkg, prm, ch16, PG)
    modal = MD.modal(pkg, 12)
    lo, hi = GM.period_range(modal["T1x"], modal["T1y"], modal["T90"], ch16["period_range"]["upper_factor"])
    print("[modal] T1x=%.3f T1y=%.3f T90=%s  cum mass X %.2f Y %.2f -> period range %.2f-%.2f s" % (modal["T1x"], modal["T1y"], modal["T90"], modal["cum_x"], modal["cum_y"], lo, hi))
    return PG, modal, lo, hi


def cmd_scale(args):
    from . import ground_motions as GM, model as MD
    pkg, prm, ch16, TL = _load(args)
    _refuse_unsupported(pkg)
    loads, gtab, split = MD.ch16_gravity(pkg, ch16)
    PG, modal, lo, hi = _modal_and_range(pkg, prm, ch16, loads)
    sets, recs = _library(args)
    tgt, deagg, pf, hz, route = _target(args, pkg, TL)
    gm, chosen = GM.select_and_scale(recs, pkg.basis.SDS, pkg.basis.SD1, TL, lo, hi, n_select=args.n, target=tgt, deagg=deagg, pulse_fraction=pf, sf_bounds=_sf_bounds(args), sets=sets,
                                     max_per_event=_max_per_event(args, ch16))
    gm["near_fault"] = near_fault_record(hz if hz is not None else _hazard_file(args, pkg), ch16)   # C1-13
    gm["spectrum_route"] = _route_record(route)                                                     # C1-10
    if route["route"] == "two_period" and tgt is None:
        gm["target_label"] = "MCE_R = 1.5 x two-period design spectrum (16.2.1.1 / 11.4.6 / 11.4.5.2; %s)" % (
            "11.4.5 Exception 2" if not route.get("forced_fallback") else "two-period by explicit choice or forced fallback -- see the route")
    _attach_windows(gm, chosen, 5.0, args.trim_records, args.trim_ends)              # NL-R2-18
    out = args.out or os.path.join(str(pkg.root), "nlrha"); os.makedirs(out, exist_ok=True)
    json.dump(dict(modal=modal, gm={k: v for k, v in gm.items()}), open(os.path.join(out, "gm_scaling.json"), "w"), indent=1, default=str)
    print("wrote", os.path.join(out, "gm_scaling.json"))


def _attach_windows(gm, chosen, free_vib_s=5.0, mode="off", ends="both"):
    """NL-R2-18: the analysed window of every selected record (record_window: checked end cut, optional trimming),
    checked against the spectra that set its scale factor over the scaling period range. Stored on the record (the
    run uses it) and in gm (report, package, 16.1.4 document). Returns the suite summary."""
    import numpy as np
    from . import run as RN, ground_motions as GM
    P = np.asarray(gm["periods"], float); m = (P >= gm["T_lower"] - 1e-9) & (P <= gm["T_upper"] + 1e-9)
    tot = dict(mode=mode, ends=ends if mode != "off" else "none", tol=RN.SPECTRAL_TOL, taper_s=RN.TAPER_S if mode != "off" else 0.0,
               free_vib_s=free_vib_s, fv_ref_s=RN.FV_REF_S, period_range=[gm["T_lower"], gm["T_upper"]], integrated_s=0.0, untrimmed_s=0.0, record_s=0.0,
               n_widened=0, n_check_failed=0, n_trimmed=0)
    for r, g in zip(chosen, gm["selected"]):
        nz = int(round(RN.FV_REF_S / r["dt"]))                          # reference: full record + free vibration
        ref = GM.pair_spectra(np.concatenate([r["a1"], np.zeros(nz)]), np.concatenate([r["a2"], np.zeros(nz)]), r["dt"], P[m])
        w = RN.record_window(r["a1"], r["a2"], r["dt"], free_vib_s, periods=P[m], ref=ref, mode=mode, ends=ends)
        r["window"] = w; g["window"] = w
        tot["integrated_s"] += w["t_end_rel"]; tot["untrimmed_s"] += w["untrimmed_s"]; tot["record_s"] += w["record_s"]
        tot["n_widened"] += int(bool((w.get("check") or {}).get("n_widened"))); tot["n_check_failed"] += int((w.get("check") or {}).get("ok") is False)
        tot["n_trimmed"] += int(bool(w["trimmed"]))
        c = w.get("check") or {}
        print("[window] %-34s %6.2f-%6.2f s of %6.1f s (+%.0f s free vib.)%s; spectra vs full record max %.1f%% (%s, T %.2f s)%s"
              % (("%s %s" % (r.get("earthquake") or r["id"], r.get("station") or ""))[:34], w["t_start"], w["t_sig"], w["record_s"], w["free_vib_s"],
                 " trimmed" if w["trimmed"] else "", 100 * (c.get("max_change") or 0), c.get("at"), c.get("T") or 0,
                 (" -- widened %d step(s)" % c["n_widened"]) if c.get("n_widened") else ""))
    tot["saved_s"] = tot["untrimmed_s"] - tot["integrated_s"]
    gm["record_window"] = tot
    print("[window] record trimming %s%s: %.0f s integrated (untrimmed %.0f s, saved %.0f s); %d record(s) widened by the %.0f%% spectral check"
          % (mode, (" (%s)" % ends) if mode != "off" else "", tot["integrated_s"], tot["untrimmed_s"], tot["saved_s"], tot["n_widened"], 100 * RN.SPECTRAL_TOL))
    return tot


def _fmt_pct(v, nd=2):
    """'1.23%' or 'not computed' -- NaN / None never printed as a number (NL-20)."""
    from .acceptance import _f
    x = _f(v)
    return ("%.*f%%" % (nd, 100 * x)) if x is not None else "not computed"


def _legacy_drift_fix(pkg, results):
    """Results written before NL-12 hold drifts from two (x, y)-sorted corner nodes per level. Recompute them at
    vertically aligned points from the recorded master frames (rigid-body kinematics; frame sampling, so a peak can
    be slightly below the per-step value). Returns the number of records corrected."""
    from . import drift as DR
    n = 0
    pts = None
    for r in results:
        if r.get("drift_method") or not (r.get("frames") or {}).get("story"):
            continue
        pts = pts or DR.drift_points(pkg)
        peak, resid = DR.drifts_from_master_frames(pkg, r["frames"]["story"], pts)
        r["peak_story_drift_legacy"] = r.get("peak_story_drift")
        r["peak_story_drift"] = peak.tolist()
        r["residual_drift"] = resid.tolist()
        r["drift_method"] = "aligned_points"
        r["drift_note"] = "recomputed from master frames at vertically aligned points (results predate NL-12)"
        n += 1
    return n


def cmd_report(args):
    """Rebuild the report from raw_results.pkl (after a report-code fix; no re-analysis). Results from builds before
    NL-12 get their drifts recomputed at vertically aligned points from the recorded master frames."""
    import pickle
    from . import acceptance as AC, report as RP
    pkg, prm, ch16, TL = _load(args)
    out = args.out or os.path.join(str(pkg.root), "nlrha")
    d = pickle.load(open(os.path.join(out, "raw_results.pkl"), "rb"))
    if getattr(args, "ch16", None):
        # B36: re-evaluate the saved suite with the acceptance rules of a job copy (no re-analysis); the analysis settings
        # actually used (damping, integrator, time step) stay those recorded with the results
        ch_new = dict(ch16, damping=dict(d["ch16"].get("damping") or ch16["damping"]))
        ch_new["_source"] = dict(ch16.get("_source") or {}, note="acceptance rules re-applied by `nlrha report`; analysis settings from the run")
        d["ch16"] = ch_new
    n_fix = _legacy_drift_fix(pkg, d["results"]) + _legacy_drift_fix(pkg, d.get("results_no_live") or [])
    if n_fix:
        print("[16.4.1.2] %d record(s) predate the aligned-point drift: recomputed from the master frames" % n_fix)
    rc = AC.risk_category(pkg, args.risk_category); print("[16.4] Risk Category", rc.replace("_", "/"))
    SMS = 1.5 * pkg.basis.SDS; Ie = pkg.basis.Ie or 1.0
    meta = d.get("meta") or {}
    fcc = fc_class_arg(getattr(args, "fc_class", None)) or meta.get("fc_class")          # B1
    required = d["split"].get("no_live_case_needed")
    if "share_L0_lt_100" not in d["split"]:
        # results analysed with the pre-NL-13 bounding-box gravity: decide the 16.3.2 requirement from the framed areas
        from . import model as MD
        _, _, split_now = MD.ch16_gravity(pkg, d["ch16"])
        required = split_now["no_live_case_needed"]
        meta = dict(meta, legacy_gravity=dict(split_analysed=d["split"], split_framed=split_now))
        print("[gravity 16.3.2] these results used the pre-NL-13 bounding-box gravity (ratio %.2f); framed areas give ratio %.2f -> no-live case %s"
              % (d["split"]["ratio"], split_now["ratio"], "REQUIRED" if required else "not required"))
    from . import model as MD
    tplan = meta.get("torsion_plan") or MD.torsion_plan(pkg, d["ch16"], "off")      # results before B8: the centre placement only
    if not meta.get("torsion_plan"):
        tplan = dict(tplan, mode="not recorded (results before the accidental-torsion option)", placements=["centre"])
    runs = d.get("placements") or {"centre": dict(results=d["results"], early=meta.get("early_abort"), results_no_live=d.get("results_no_live"),
                                                  early_no_live=meta.get("early_abort_no_live"))}
    acc, d["results"] = _evaluate_placements(runs, tplan, pkg, d["ch16"], prm, d["PG"], d["split"], d.get("PG_no_live") or d["PG"], d.get("split_no_live"),
                                             SMS, Ie, rc, meta.get("planned"), meta.get("suite_size", len(d["gm"].get("selected") or [])), fcc, d.get("gm"), required)
    acc.setdefault("meta", {}).update(meta)
    if meta.get("legacy_gravity"):
        acc["verdict"].setdefault("not_evaluated", [])
        acc["verdict"]["notes"] = ["gravity of these results: pre-NL-13 bounding-box areas and a 20 psf top-roof live load -- re-run for the framed-area loads"]
    pdir = args.pushover_dir or os.path.join(str(pkg.root), "pushover"); pp = None
    if os.path.exists(os.path.join(pdir, "pushover_package.json")):
        pp = json.load(open(os.path.join(pdir, "pushover_package.json")))
    _print_verdict(acc)
    print("wrote", RP.write(out, pkg, d["ch16"], prm, d["gm"], d["results"], acc, d["gtab"], d["split"], d["modal"], sum((r.get("seconds") or 0) for r in d["results"]), pushover_pkg=pp))
    _viewer(out, pkg, prm, d["ch16"], d["gm"], d["results"], acc, d["modal"], d["ch16"]["damping"].get("xi_used", 0.025), pp)


def _only_placements(arg, placements):
    """RF-29: the --only-placements subset (None = all). Unknown names, or placements this suite does not run, exit."""
    if not arg:
        return None
    want = [t.strip() for t in str(arg).split(",") if t.strip()]
    bad = [t for t in want if t not in placements]
    if bad:
        sys.exit("--only-placements %s not among this suite's placements %s" % (",".join(bad), ",".join(placements)))
    return want


def _record_matches(path, key):
    """RF-29 --plan-only: a saved record file exists and was run with these inputs (the --resume test)."""
    import pickle
    if not os.path.exists(path):
        return False
    try:
        with open(path, "rb") as f:
            return pickle.load(f).get("key") == key
    except Exception:                                              # noqa: BLE001
        return False


def _placement_suffix(pl):
    """B8: record-file suffix of a mass placement ('' for the centre)."""
    return "" if pl in (None, "centre", "center") else "_m%s%s" % (pl[1], "p" if pl[0] == "+" else "m")


def _evaluate_placements(runs, tplan, pkg, ch16, prm, PG, split, PG_nl, split_nl, SMS, Ie, rc, planned, suite_size, fcc, gm, required):
    """B8: evaluate the suite of every mass placement (16.4 with the 16.3.2 no-live case), pick the governing placement
    and attach the per-placement statistics. Returns (acc of the governing placement, its results)."""
    from . import acceptance as AC
    per = []; res_of = {}; extra = []
    for pl, r in runs.items():
        a = AC.evaluate(r["results"], pkg, ch16, PG, split, SMS, Ie=Ie, rc=rc, prm=prm, planned=planned, suite_size=suite_size,
                        early_abort=r.get("early"), fc_class=fcc, gm=gm)
        a_nl = None
        if r.get("results_no_live") is not None:
            a_nl = AC.evaluate(r["results_no_live"], pkg, ch16, PG_nl, split_nl, SMS, Ie=Ie, rc=rc, prm=prm, planned=planned, suite_size=suite_size,
                               early_abort=r.get("early_no_live"), fc_class=fcc, gm=gm)
        if a_nl is not None:
            extra.append(("%s no-live" % pl, a_nl, r["results_no_live"]))          # RF-6: its failures are targets too
        AC.combine_no_live(a, a_nl, required)
        a.setdefault("meta", {})["n_nc"] = sum(1 for x in r["results"] if AC.record_status(x) == "nonconvergence")
        a["meta"]["n_incomplete"] = sum(1 for x in r["results"] if AC.record_status(x) == "incomplete")
        per.append((pl, a)); res_of[pl] = r["results"]
    gov_pl, acc = AC.governing_placement(per) if len(per) > 1 else per[0]
    AC.apply_torsion(acc, tplan, per)
    from . import redesign as RD                                  # RF-6: the redesign-target list for HR Steel
    try:
        runs_t = [(pl, a, res_of[pl]) for pl, a in per] + extra
        acc["redesign_targets"] = RD.package(acc, RD.targets(runs_t, pkg), [x[0] for x in runs_t], gov_pl)
    except Exception as ex:                                         # noqa: BLE001 -- never lose the verdict over the list
        acc["redesign_targets"] = dict(schema=RD.SCHEMA, error="%s: %s" % (type(ex).__name__, ex))
    for _, a in per:
        a.pop("_fc_record_hits", None)
    for _, a, _r in extra:
        a.pop("_fc_record_hits", None)
    _print_targets(acc.get("redesign_targets"))
    if len(per) > 1:
        print("[16.3.4] per placement: " + "; ".join("%s %s (unacceptable %s, mean drift max %s, FC D/C %s)" % (
            p, a["verdict"]["status"], a["verdict"]["n_unacceptable"], _fmt_pct(a["verdict"].get("mean_drift_max")),
            "%.2f" % a["verdict"]["worst_FC_DC"] if a["verdict"].get("worst_FC_DC") is not None else "-") for p, a in per) + " -> governing " + gov_pl)
    return acc, res_of[gov_pl]


def _print_targets(rt):
    """RF-6: one console line per item with targets."""
    if not rt:
        return
    if rt.get("error"):
        print("[16.4] redesign targets NOT computed: %s" % rt["error"]); return
    c = rt.get("counts") or {}
    if any(c.values()):
        print("[16.4] redesign targets: " + ", ".join("%s %d" % (k, n) for k, n in c.items() if n) + " (nlrha_package.json redesign_targets)")


def _print_verdict(acc):
    v = acc["verdict"]
    print("[16.4] unacceptable %d/%d (allowed %d) | mean drift max %s vs %s -> %s | deformation CP ok %s valid-range ok %s | force-controlled ok %s | OVERALL %s"
          % (v["n_unacceptable"], v["n_records"], v["unacceptable_allowed"], _fmt_pct(v.get("mean_drift_max")), _fmt_pct(acc["limits"]["mean_limit"]),
             v["mean_drift_ok"], v["deformation_ok"], v["valid_range_ok"], v["force_controlled_ok"], v.get("status") or ("ACCEPTABLE" if v["overall"] else "NOT ACCEPTABLE")))
    from pushover import acceptance_rounding as AR
    if (v.get("acceptance_rounding") or {}).get("decimals") is not None:      # B29: computed and judged values
        n = v["acceptance_rounding"]["decimals"]
        lim = acc["limits"].get("mean_limit")
        print("[16.4]   %s: mean drift/limit %s | deformation D/C CP %s, valid range %s | force-controlled D/C %s"
              % (v["acceptance_rounding"]["basis"],
                 AR.describe(v["mean_drift_max"] / lim, n) if v.get("mean_drift_max") is not None and lim else "n/a",
                 AR.describe(v.get("worst_DC_CP"), n), AR.describe(v.get("worst_DC_valid"), n), AR.describe(v.get("worst_FC_DC"), n)))
    for why in v.get("not_evaluated") or []:
        print("[16.4]   not evaluated: %s" % why)
    nr = acc.get("records_not_run") or []
    if nr:
        print("[16.4]   records NOT run (%d): %s" % (len(nr), "; ".join(str(x.get("label")) for x in nr)))


def _indexed_call(arg):
    """multiprocessing entry (NL-R2-26): (k, worker, job) -> (k, worker(job)), so results can be saved as they finish."""
    k, fn, job = arg
    try:
        return k, fn(job)
    finally:
        # RF-F (Ex8 loop 1 n1: 2 of 30 record lines missing from snl_run.log although the record files existed): a spawn
        # worker's stdout is block-buffered when it goes to a file, and the Pool context exit terminates the workers,
        # discarding whatever the last record printed. Flush before the result reaches the parent.
        for st in (sys.stdout, sys.stderr):
            try:
                st.flush()
            except (OSError, ValueError, AttributeError):
                pass


def record_done_line(tag, n_done, n_jobs, i, suffix, out, rec_dir=None) -> str:
    """RF-F: the parent's own line for each finished record, written when the result is collected (independent of the
    worker's console output): suite index, label, status, peak drifts, seconds and the record file."""
    out = out or {}
    try:
        import numpy as _np
        pd = _np.asarray(out.get("peak_story_drift") or [[0.0, 0.0]], dtype=float)
        dx, dy = 100 * float(pd[:, 0].max()), 100 * float(pd[:, 1].max())
        drift = "max drift X %.2f%% Y %.2f%%" % (dx, dy)
    except Exception:                                              # noqa: BLE001 -- a malformed result still gets its line
        drift = "max drift n/a"
    sec = out.get("seconds")
    return "[nlrha]%s record done %d/%d: r%d%s %s  %s  %s  (%s s)%s" % (
        tag, n_done, n_jobs, i, suffix, str(out.get("label") or out.get("record") or "?")[:40], out.get("status") or "?", drift,
        "%.0f" % sec if isinstance(sec, (int, float)) else "?", "  saved" if rec_dir else "")


def _record_file(rec_dir, i, suffix=""):
    return os.path.join(rec_dir, "r%d%s.pkl" % (i, suffix))


def _save_record(path, key, result):
    """NL-R2-26: one finished record -> <out>/records/r<i>.pkl, written atomically (a restart mid-write leaves no torn file)."""
    import pickle
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump(dict(key=key, result=result, saved=time.strftime("%Y-%m-%dT%H:%M:%S")), f)
    os.replace(tmp, path)


def _load_record(path, key):
    """The saved result of one record, or None when there is none, it cannot be read, or it was run with other inputs
    (record, scale factor, time step, window, parameters ... -- `key`): such a record is run again."""
    import pickle
    if not os.path.exists(path):
        return None
    try:
        d = pickle.load(open(path, "rb"))
    except Exception as ex:                                            # noqa: BLE001
        print("[nlrha] resume: %s unreadable (%s) -- the record is run again" % (path, ex), flush=True); return None
    if key is not None and d.get("key") != key:
        print("[nlrha] resume: %s was run with other inputs -- the record is run again" % path, flush=True); return None
    return d.get("result")


def _run_suite(jobs, labels, early_nc, allowed, parallel, tag="", rec_dir=None, idx=None, keys=None, resume=False, suffix="", worker=None):
    """Run the record jobs. Early abort (off by default) only once the verdict is decided: genuine non-convergence
    (16.4.1.1 item 1) on more records than 16.4.1.1 permits for the Risk Category -- the remaining records cannot
    change NOT ACCEPTABLE. Incomplete (time-out) records never trigger it. Returns (results in job order, early abort
    info|None); the records not run are listed by the caller (`planned` minus results).
    NL-R2-26: with `rec_dir` each record's result is written to <rec_dir>/r<i><suffix>.pkl as soon as it finishes (i =
    the 1-based suite index from `idx`; also in the parallel path); `resume` loads the records whose file exists and
    whose `keys` entry matches, and runs only the others."""
    from . import run as RN, acceptance as AC
    worker = worker or RN.run_record_worker
    idx = list(idx) if idx is not None else list(range(1, len(jobs) + 1))
    keys = list(keys) if keys is not None else [None] * len(jobs)
    done = {}
    from . import streaming as ST                                  # RF-4 (a): hold slim records, frames stay in the files

    def keep(k, result):
        if not rec_dir:
            return result
        path = _record_file(rec_dir, idx[k], suffix)
        return ST.slim(result, os.path.relpath(path, os.path.dirname(os.path.abspath(rec_dir))), keys[k])
    if resume and rec_dir:
        for k in range(len(jobs)):
            r = _load_record(_record_file(rec_dir, idx[k], suffix), keys[k])
            if r is not None:
                done[k] = keep(k, r)
                del r
        print("[nlrha]%s resume: %d of %d record(s) loaded from %s; %d to run" % (tag, len(done), len(jobs), rec_dir, len(jobs) - len(done)), flush=True)
    thr = max(int(early_nc), int(allowed) + 1) if early_nc and early_nc > 0 else 0
    def finished(k, out):
        if rec_dir:
            _save_record(_record_file(rec_dir, idx[k], suffix), keys[k], out)
        done[k] = keep(k, out)
        print(record_done_line(tag, len(done), len(jobs), idx[k], suffix, out, rec_dir), flush=True)   # RF-F: written by the parent
    def check():
        n_nc = sum(1 for r in done.values() if AC.record_status(r) == "nonconvergence")
        if thr and n_nc >= thr and len(done) < len(jobs):
            return dict(n_nc=n_nc, threshold=thr, n_run=len(done), n_skipped=len(jobs) - len(done),
                        basis=("ASCE 7-22 16.4.1.1: %d record(s) failed to converge (item 1) > %d unacceptable permitted for this Risk Category; "
                               "the verdict is NOT ACCEPTABLE whatever the remaining %d record(s) give" % (n_nc, allowed, len(jobs) - len(done))))
        return None
    early = check()
    pending = [k for k in range(len(jobs)) if k not in done]
    if pending and resume and os.environ.get("NLRHA_RESUME_ONLY", "").strip().lower() in ("1", "true", "yes", "on"):
        # offload item 7 (tier-2 aggregation): assemble the suite from saved records only -- a missing or stale record
        # stops the run instead of being computed here without anyone asking for it
        raise SystemExit("[nlrha]%s NLRHA_RESUME_ONLY: %d of %d record(s) missing or saved with other inputs/code (suite indices %s); "
                         "nothing was computed" % (tag, len(pending), len(jobs), ",".join(str(idx[k]) for k in pending)))
    if pending and not early:
        if parallel > 1:
            import multiprocessing as mp
            with mp.get_context("spawn").Pool(min(parallel, len(pending))) as pool:
                for k, out in pool.imap_unordered(_indexed_call, [(k, worker, jobs[k]) for k in pending]):
                    finished(k, out)
                    early = check()
                    if early:
                        pool.terminate(); break
        else:
            for k in pending:
                finished(k, worker(jobs[k]))
                early = check()
                if early:
                    break
    results = [done[k] for k in sorted(done)]
    if early:
        ids = {r.get("record") for r in results}
        early["records_not_run"] = [lab for rid, lab in labels if rid not in ids]
        print("[nlrha]%s early abort: %s. Records NOT run: %s" % (tag, early["basis"], "; ".join(early["records_not_run"])), flush=True)
    return results, early


def cmd_run(args):
    from . import ground_motions as GM, model as MD, run as RN, acceptance as AC, report as RP
    from pushover import nonlinear_model as NM
    t0 = time.time()
    if getattr(args, "member_nseg", None) is not None:
        os.environ["SNL_MEMBER_NSEG"] = str(args.member_nseg)
    if getattr(args, "plasticity", None):
        os.environ["SNL_PLASTICITY"] = str(args.plasticity)
    pkg, prm, ch16, TL = _load(args)
    _refuse_unsupported(pkg)
    if getattr(args, "plasticity", None):
        prm.setdefault("numerics", {})["plasticity"] = args.plasticity
    if getattr(args, "member_nseg", None) is not None:
        prm.setdefault("numerics", {})["member_nseg"] = int(args.member_nseg)
    if args.xi > ch16["damping"]["xi_max"]:
        sys.exit("xi %.3f exceeds the 16.3.5 cap of %.3f" % (args.xi, ch16["damping"]["xi_max"]))
    ch16["damping"]["xi_used"] = args.xi
    loads, gtab, split = MD.ch16_gravity(pkg, ch16)
    nl_mode = getattr(args, "no_live_case", "auto") or "auto"
    run_nl = (nl_mode == "run") or (nl_mode == "auto" and split["no_live_case_needed"])
    print("[gravity 16.3.2] framed area %.0f ft2; sum D %.0f kip, sum 0.5L %.0f kip, ratio %.2f (<= 0.25: %s), L0 < 100 psf over %.0f%% of the area (>= 75%%: %s) "
          "-> no-live case %s%s"
          % (sum(t["area_ft2"] for t in gtab), split["sum_D"], split["sum_Lexp"], split["ratio"], split["ratio"] <= ch16["gravity"]["exception_live_over_dead"],
             100 * split["share_L0_lt_100"], split["share_L0_lt_100"] >= 0.75, "REQUIRED" if split["no_live_case_needed"] else "not required (exception)",
             {"run": " -- will be run", "skip": " -- SKIPPED (--no-live-case skip): verdict cannot be ACCEPTABLE" if split["no_live_case_needed"] else "", "auto": " -- will be run" if run_nl else ""}[nl_mode]))
    PG, modal, lo, hi = _modal_and_range(pkg, prm, ch16, loads)
    sets, recs = _library(args)
    tgt, deagg, pf, hz, route = _target(args, pkg, TL)
    gm, chosen = GM.select_and_scale(recs, pkg.basis.SDS, pkg.basis.SD1, TL, lo, hi, n_select=args.n, target=tgt, deagg=deagg, pulse_fraction=pf, sf_bounds=_sf_bounds(args), sets=sets,
                                     max_per_event=_max_per_event(args, ch16))
    gm["near_fault"] = near_fault_record(hz if hz is not None else _hazard_file(args, pkg), ch16)   # C1-13
    gm["spectrum_route"] = _route_record(route)                                                     # C1-10
    if route["route"] == "two_period" and tgt is None:
        gm["target_label"] = "MCE_R = 1.5 x two-period design spectrum (16.2.1.1 / 11.4.6 / 11.4.5.2; %s)" % (
            "11.4.5 Exception 2" if not route.get("forced_fallback") else "two-period by explicit choice or forced fallback -- see the route")
    _attach_windows(gm, chosen, args.free_vib, getattr(args, "trim_records", "off") or "off", getattr(args, "trim_ends", "both") or "both")   # NL-R2-18
    sel = range(1, len(chosen) + 1)
    only = getattr(args, "only_records", None)
    if only:
        sel = [int(x) for x in str(only).replace(" ", "").split(",") if x]
        bad = [i for i in sel if i < 1 or i > len(chosen)]
        if bad:
            sys.exit("--only-records out of range for --n %d suite: %s" % (args.n, bad))
    elif args.records:
        a, b = args.records.split("-"); sel = range(int(a), int(b) + 1)
    sample_brace = next((t for t, e in ((e["tag"], e) for e in pkg.model.elements) if pkg.schedule.get(t, {}).get("member") == "brace"), None)
    budget = dict(step_budget_factor=float(getattr(args, "step_budget", 40.0)), wall_budget_s=_wall_budget_arg(getattr(args, "record_budget_s", None)))
    planned = [dict(record=chosen[i - 1]["id"], label="%s %s" % (chosen[i - 1].get("earthquake") or chosen[i - 1]["id"], chosen[i - 1].get("station") or "")) for i in sel]
    labels = [(q["record"], q["label"]) for q in planned]
    jobs = [(str(pkg.root), args.params, ch16, PG, loads, chosen[i - 1], args.xi, args.dt, args.free_vib, sample_brace, args.integrator, budget) for i in sel]
    ch16["damping"]["integrator"] = args.integrator; ch16["damping"]["dt_s"] = args.dt
    early_nc = int(getattr(args, "early_abort_nc", 0) or 0)
    rc = AC.risk_category(pkg, args.risk_category); print("[16.4] Risk Category", rc.replace("_", "/"))
    allowed = ch16["unacceptable_response"].get("max_unacceptable", {}).get(rc, ch16["unacceptable_response"]["max_unacceptable_RC_I_II"])
    # NL-R2-26: every finished record is saved to <out>/records/r<i>.pkl at once (a restarted container / PC loses only the
    # records in flight); --resume loads those whose inputs match and runs the rest. raw_results.pkl and the report as before.
    out = args.out or os.path.join(str(pkg.root), "nlrha"); os.makedirs(out, exist_ok=True)
    rec_dir = os.path.join(out, "records"); resume = bool(getattr(args, "resume", False))
    if getattr(args, "resume_only", False):                       # RF-4 (c): an aggregation-only run never computes a record
        os.environ["NLRHA_RESUME_ONLY"] = "1"; resume = True
        print("[nlrha] --resume-only: the suite is assembled from the saved records only (NLRHA_RESUME_ONLY=1)", flush=True)
    from . import streaming as ST
    try:
        agg_route = ST.route_arg(getattr(args, "agg_route", None))
    except ValueError as ex:
        sys.exit(str(ex))
    keys = [_record_key(args, chosen[i - 1]) for i in sel]
    # B8 (16.3.4; grounded: plan nlfix-nlrha-001 q10): the suite runs once per mass placement -- the centre only, or the
    # centre and the centre of mass shifted +-5 % of the plan dimension in X and in Y (one at a time, not simultaneously)
    tplan = MD.torsion_plan(pkg, ch16, getattr(args, "accidental_torsion", None))
    print("[16.3.4] accidental torsion (%s): %s -> placements %s" % (tplan["mode"], tplan["note"], ", ".join(tplan["placements"])), flush=True)
    ch16.setdefault("torsion", {})["plan"] = dict(mode=tplan["mode"], required=tplan["required"], placements=tplan["placements"], note=tplan["note"])
    loads_nl = gtab_nl = split_nl = PG_nl = None
    if run_nl:
        loads_nl, gtab_nl, split_nl = MD.ch16_gravity(pkg, ch16, with_live=False)
        PG_nl = NM.column_gravity_axials(pkg, loads_nl)
    runs = {}
    # RF-29 (offload fleet): one work item = one record at one mass placement. --only-placements runs a subset of the
    # placements (the record keys are those of the full suite), --compute-only saves the records and stops before the
    # aggregation, --plan-only lists the items and which saved records still match their keys, then stops.
    only_pl = _only_placements(getattr(args, "only_placements", None), tplan["placements"])
    plan_only = getattr(args, "plan_only", None)
    compute_only = bool(getattr(args, "compute_only", False))
    plan_items = []
    for pl in tplan["placements"]:
        if only_pl is not None and pl not in only_pl:
            continue
        sfx = _placement_suffix(pl); ptag = "" if pl == "centre" else " [mass %s]" % pl
        jobs_p = [j[:11] + (dict(j[11], mass_placement=None if pl == "centre" else pl),) for j in jobs]
        keys_p = [dict(k if pl == "centre" else dict(k, mass_placement=pl), inputs=_job_inputs_hash(j)) for k, j in zip(keys, jobs_p)]   # RF-11
        if plan_only:
            keys_nl = None
            if run_nl:
                jobs_nl = [j[:3] + (PG_nl, loads_nl) + j[5:] for j in jobs_p]
                keys_nl = [dict(k, gravity="no_live", inputs=_job_inputs_hash(j)) for k, j in zip(keys_p, jobs_nl)]
            for k, i in enumerate(sel):
                files = [(_record_file(rec_dir, i, sfx), keys_p[k])] + ([(_record_file(rec_dir, i, "_nolive" + sfx), keys_nl[k])] if run_nl else [])
                plan_items.append(dict(record=i, placement=pl, files=[os.path.relpath(f, out).replace(os.sep, "/") for f, _ in files],
                                       done=all(_record_matches(f, key) for f, key in files), label=planned[k]["label"]))
            continue
        res_p, early_p = _run_suite(jobs_p, labels, early_nc, allowed, args.parallel, tag=ptag, rec_dir=rec_dir, idx=list(sel), keys=keys_p, resume=resume, suffix=sfx)
        res_nl = early_pnl = None
        if run_nl:
            print("[gravity 16.3.2] analysis WITHOUT live load (1.0 D) on the same %d record(s)%s" % (len(jobs), ptag), flush=True)
            jobs_nl = [j[:3] + (PG_nl, loads_nl) + j[5:] for j in jobs_p]
            res_nl, early_pnl = _run_suite(jobs_nl, labels, early_nc, allowed, args.parallel, tag=" [no-live]" + ptag, rec_dir=rec_dir, idx=list(sel),
                                           keys=[dict(k, gravity="no_live", inputs=_job_inputs_hash(j)) for k, j in zip(keys_p, jobs_nl)],
                                           resume=resume, suffix="_nolive" + sfx)
        runs[pl] = dict(results=res_p, early=early_p, results_no_live=res_nl, early_no_live=early_pnl)
    if plan_only:                                                  # RF-29: the work items, nothing computed
        with open(plan_only, "w", encoding="utf-8") as f:
            json.dump(dict(schema="nlrha-plan-1", suite_size=len(chosen), records=list(sel), placements=tplan["placements"],
                           torsion=dict(mode=tplan["mode"], required=tplan["required"]), no_live=bool(run_nl), items=plan_items,
                           records_dir=os.path.relpath(rec_dir, out).replace(os.sep, "/")), f, indent=1)
        print("[nlrha] --plan-only: %d item(s) (%d record(s) x %d placement(s)), %d already saved with matching keys -> %s"
              % (len(plan_items), len(list(sel)), len(tplan["placements"]) if only_pl is None else len(only_pl),
                 sum(1 for q in plan_items if q["done"]), plan_only), flush=True)
        return
    if compute_only:                                               # RF-29: the records are saved; no aggregation here
        print("[nlrha] --compute-only: %d placement(s) x %d record(s) saved in %s; no aggregation (offload fleet item)"
              % (len(runs), len(list(sel)), rec_dir), flush=True)
        return
    # RF-4 (b): every record is saved; before the aggregation, check the free memory (route auto) or hand the aggregation
    # over (route offload) -- `snl run` then runs it on an offload VM with NLRHA_RESUME_ONLY=1 (exit code AGG_ROUTE_RC)
    files = []
    for pl in tplan["placements"]:
        sfx0 = _placement_suffix(pl)
        for sfx in [sfx0] + (["_nolive" + sfx0] if run_nl else []):
            files += [_record_file(rec_dir, i, sfx) for i in sel]
    _agg_gate(out, rec_dir, agg_route, "aggregation", files=files)
    r0 = runs[tplan["placements"][0]]
    results, early, results_nl, early_nl = r0["results"], r0["early"], r0["results_no_live"], r0["early_no_live"]
    meta = dict(planned=planned, suite_size=len(chosen), early_abort=early, fc_class=fc_class_arg(getattr(args, "fc_class", None)), early_abort_no_live=early_nl, early_aborted=any(bool(r["early"] or r["early_no_live"]) for r in runs.values()),
                early_abort_nc=early_nc, budget=budget, no_live_mode=nl_mode, resumed=resume, records_dir=rec_dir, torsion_plan=tplan)
    import pickle
    with open(os.path.join(out, "raw_results.pkl"), "wb") as f:            # never lose a 30-minute suite to a report bug
        pickle.dump(dict(results=results, gm=gm, modal=modal, gtab=gtab, split=split, PG=PG, ch16=ch16, meta=meta,
                         results_no_live=results_nl, gtab_no_live=gtab_nl, split_no_live=split_nl, PG_no_live=PG_nl,
                         placements={pl: r for pl, r in runs.items()} if len(runs) > 1 else None), f)
    SMS = 1.5 * pkg.basis.SDS; Ie = pkg.basis.Ie or 1.0
    fcc = fc_class_arg(getattr(args, "fc_class", None))                                     # B1
    acc, results = _evaluate_placements(runs, tplan, pkg, ch16, prm, PG, split, PG_nl, split_nl, SMS, Ie, rc, planned, len(chosen), fcc, gm,
                                        split["no_live_case_needed"])
    acc.setdefault("meta", {}).update(meta)
    _print_verdict(acc)
    pp = None
    pdir = args.pushover_dir or os.path.join(str(pkg.root), "pushover")
    if os.path.exists(os.path.join(pdir, "pushover_package.json")):
        pp = json.load(open(os.path.join(pdir, "pushover_package.json")))
    html = RP.write(out, pkg, ch16, prm, gm, results, acc, gtab, split, modal, time.time() - t0, pushover_pkg=pp)
    print("wrote", html, "(%.0f s)" % (time.time() - t0))
    _viewer(out, pkg, prm, ch16, gm, results, acc, modal, args.xi, pp)


def _agg_gate(out, rec_dir, route, stage, files=None):
    """RF-4 (b): the free-memory preflight of the aggregation (nlrha.streaming.preflight). Writes <out>/agg_route.json;
    returns the decision dict when the aggregation runs here, else exits with streaming.AGG_ROUTE_RC (every record is
    saved; `snl run` hands the aggregation to an offload VM)."""
    import glob
    from . import streaming as ST
    if files is None:
        files = glob.glob(os.path.join(rec_dir, "*.pkl"))
    sizes = [os.path.getsize(f) for f in files if os.path.isfile(f)]
    d = ST.preflight(route, sizes, stage=stage)
    ST.record_route(out, d)
    print("[nlrha] aggregation route %s -> %s: %s (estimate %.2f GB over %d record file(s), %.2f GB on disk)"
          % (route, d["decision"].upper(), d["reason"], d["estimate_gb"], d["n_files"], d["files_gb"]), flush=True)
    if d["decision"] == "offload":
        print("[nlrha] AGG_ROUTE_OFFLOAD: every record is saved in %s; the aggregation is handed over (exit %d)" % (rec_dir, ST.AGG_ROUTE_RC), flush=True)
        raise SystemExit(ST.AGG_ROUTE_RC)
    return d


def _record_key(args, rec):
    """NL-R2-26: what a saved record result depends on; a saved file with another key is not reused by --resume."""
    import hashlib
    def md5(*paths):
        h = hashlib.md5(); n = 0
        for p in paths:
            if p and os.path.isfile(p):
                h.update(open(p, "rb").read()); n += 1
        return h.hexdigest() if n else None
    prm_hash = md5(getattr(args, "params", None))
    root = args.package if os.path.isdir(str(args.package)) else os.path.dirname(str(args.package))
    pkg_hash = md5(*(os.path.join(root, f) for f in ("model_opensees.py", "cfg.py")))
    w = rec.get("window") or {}
    from . import code_fingerprint as CF                           # offload item 7: never merge records of another code / openseespy build
    extra = {}
    blc = _brace_lc_hash(root)                                     # RF-7: the HR brace Lc export enters the model -> the key
    if blc:
        extra["brace_lc"] = blc
    for k, path in (("base_conn", ("base_connections",)),                          # RF-32: the base springs enter the model
                    ("joints_pz", ("capacity_design", "panel_zone")),               # RF-22 follow-up: the joint modifiers read
                    ("joints_cp", ("capacity_design", "continuity_plates"))):       # the HR doubler / continuity-plate records
        hk = _calc_block_hash(root, path)
        if hk:
            extra[k] = hk
    return dict(record=rec["id"], sf=round(float(rec["sf"]), 6), x_comp=rec.get("x_comp"), dt=args.dt, integrator=args.integrator, xi=args.xi,
                free_vib=args.free_vib, window=(round(float(w.get("t_start", 0.0)), 4), round(float(w.get("t_end_rel", 0.0)), 4)) if w else None,
                plasticity=getattr(args, "plasticity", None), member_nseg=getattr(args, "member_nseg", None), params=prm_hash, package=pkg_hash,
                code=CF.fingerprint(), code_scope=CF.SCOPE, opensees=CF.opensees_version(), **extra)


# RF-11: the Chapter 16 sections the record analysis reads (nlrha.run / nlrha.model; tests/test_rf11_rf12.py checks
# that the analysis modules read no other top-level section). The acceptance sections are not in a record's key.
ANALYSIS_CH16 = ("gravity", "damping", "torsion", "collapse_drift_stop")
# the record fields run.run_record reads (the accelerations, scale factor, components, window and labels)
REC_FIELDS = ("id", "sf", "x_comp", "dt", "a1", "a2", "window", "earthquake", "station", "year")


def _canon(o):
    """JSON-able canonical form (numpy arrays / scalars, tuples, int dict keys) for hashing."""
    try:
        import numpy as np
        if isinstance(o, np.ndarray):
            return [_canon(x) for x in o.tolist()]
        if isinstance(o, (np.floating, np.integer)):
            return o.item()
    except Exception:                                              # noqa: BLE001
        pass
    if isinstance(o, dict):
        return {str(k): _canon(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_canon(x) for x in o]
    if isinstance(o, float):
        return float("%.9g" % o)                                   # robust to last-bit differences between platforms
    return o


def _job_inputs_hash(job):
    """RF-11: md5 of what the orchestration hands to one record analysis (run.run_record_worker's job tuple):
    the parameter file actually read (the repository placeholder when none is given), the Chapter 16 analysis
    sections (ANALYSIS_CH16; the torsion `plan` summary left out -- the placement itself is in the budget), the
    gravity axials and loads, the record (REC_FIELDS: accelerations, scale factor, components, window), xi, dt, free
    vibration, the sampled brace, the integrator and the budget dict (step budget, wall budget, mass placement).
    With this in the key, the orchestration code (`cli`) need not be in the code fingerprint."""
    import hashlib
    package_path, params_path, ch16, PG, loads, rec, xi, dt, free_vib, sample_brace = job[:10]
    integrator = job[10] if len(job) > 10 else "hht"
    budget = (job[11] if len(job) > 11 else None) or {}
    from pushover import hinge_models as HM
    pfile = params_path or os.path.join(os.path.dirname(os.path.abspath(HM.__file__)), "hinge_params.json")
    try:
        with open(pfile, "rb") as f:
            phash = hashlib.md5(f.read().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        phash = None
    c16 = {k: (ch16 or {}).get(k) for k in ANALYSIS_CH16}
    if isinstance(c16.get("torsion"), dict):
        c16["torsion"] = {k: v for k, v in c16["torsion"].items() if k != "plan"}
    rec_used = {k: rec.get(k) for k in REC_FIELDS}                  # no folder paths: the same key here and on an offload VM
    if hasattr(loads, "members"):                                  # pushover.member_gravity.GravityLoads: the element loads too
        loads = dict(nodal=dict(loads), members=getattr(loads, "members", None), geom=getattr(loads, "geom", None))
    blob = dict(params=phash, ch16=c16, PG=PG, loads=loads, rec=rec_used, xi=xi, dt=dt, free_vib=free_vib, sample_brace=sample_brace,
                integrator=integrator, budget=budget)
    return hashlib.md5(json.dumps(_canon(blob), sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _brace_lc_hash(root):
    """RF-7: md5 of design/calc_package.json["brace_effective_length"] (canonical JSON), or None when the package has no
    export -- records saved before the export existed keep their key (the model then used the fallback length)."""
    import hashlib
    p = os.path.join(str(root), "design", "calc_package.json")
    try:
        with open(p, encoding="utf-8") as f:
            blk = (json.load(f) or {}).get("brace_effective_length")
    except (OSError, ValueError, AttributeError):
        return None
    if not blk:
        return None
    return hashlib.md5(json.dumps(blk, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _calc_block_hash(root, path):
    """RF-32: md5 of one block of design/calc_package.json (canonical JSON; `path` = nested keys), or None when absent --
    records saved before the block existed keep their key."""
    import hashlib
    p = os.path.join(str(root), "design", "calc_package.json")
    try:
        with open(p, encoding="utf-8") as f:
            blk = json.load(f) or {}
        for k in path:
            blk = blk.get(k) if isinstance(blk, dict) else None
    except (OSError, ValueError, AttributeError):
        return None
    if not blk:
        return None
    return hashlib.md5(json.dumps(blk, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _viewer(out, pkg, prm, ch16, gm, results, acc, modal, xi, pp):
    """nlrha_viewer_3d.html (Steltic viewer bundle). Never lets a viewer problem hide the report."""
    try:
        from . import viewer3d as V3
        print("wrote", V3.write(out, pkg, prm, ch16, gm, results, acc, modal, xi, pushover_pkg=pp))
    except Exception as ex:                                            # noqa: BLE001
        print("[viewer] skipped:", ex)


def _wall_budget_arg(v):
    """--record-budget-s / --time-limit-s: None -> SNL_NLRHA_RECORD_BUDGET_S, else numerics.time_limit_s, else 7200 s (timelimit,
    run.record_wall_budget); 'auto' -> NL-R2-15 scaling; a number -> fixed seconds, 0 -> unlimited."""
    if v is None:
        return None
    if str(v).strip().lower() == "auto":
        return "auto"
    try:
        return float(v)
    except ValueError:
        sys.exit("--record-budget-s must be 'auto' or a number of seconds (0 = unlimited), got %r" % v)


def fc_class_arg(values):
    """B1: --fc-class KEY=CLASS (repeatable) -> the action_class override mapping of acceptance.fc_action_class. KEY =
    columns | ebf_braces | a section (W14X90) | a group SECTION@z (W14X90@180, z = element base elevation in inches);
    CLASS = critical | ordinary | noncritical."""
    from .acceptance import FC_CLASSES
    out = {}
    for v in values or []:
        if "=" not in str(v):
            sys.exit("--fc-class expects KEY=CLASS, got %r" % v)
        k, c = [x.strip() for x in str(v).split("=", 1)]
        c = c.lower()
        if c not in FC_CLASSES:
            sys.exit("--fc-class %s: class must be one of %s" % (v, ", ".join(FC_CLASSES)))
        if k.lower() in ("columns", "ebf_braces"):
            out[k.lower()] = c
        elif "@" in k:
            out.setdefault("by_group", {})[k] = c
        else:
            out.setdefault("by_section", {})[k] = c
    return out or None


def _max_per_event(args, ch16):
    """B19: --max-records-per-event N, else ch16 selection.max_records_per_event (default 4 since 2026-12-11, ASCE 7-22
    Commentary C16.2.2; 0 / null = no limit, the standard's 16.2.2 has none)."""
    v = getattr(args, "max_records_per_event", None)
    if v is None:
        v = ((ch16 or {}).get("selection") or {}).get("max_records_per_event")
    return int(v) if v else None


def _sf_bounds(args):
    """--sf-bounds lo-hi | none. Default (option absent): ground_motions.SF_BOUNDS_DEFAULT (0.25-4)."""
    v = getattr(args, "sf_bounds", None)
    if not v:
        return "default"
    if str(v).strip().lower() in ("none", "off", "0"):
        return None
    lo, hi = str(v).split("-") if "-" in str(v) else str(v).split(",")
    return (float(lo), float(hi))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nlrha"); sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("scale", "run", "report", "hazard"):
        p = sub.add_parser(name); p.add_argument("package"); p.add_argument("--out"); p.add_argument("--n", type=int, default=11)
        p.add_argument("--params"); p.add_argument("--site-class", default="D")
        p.add_argument("--records-set", nargs="*", default=None, help="record set folder(s): indexed sets (index.json) and/or user folders of PEER .AT2 / CSV pairs (indexed on the fly); default = the shipped FEMA P-695 far-field set")
        p.add_argument("--risk-category", help="I, II, III or IV (default: read from cfg.py, else from Ie)")
        p.add_argument("--ch16", help="B36: job copy of nlrha/ch16_params.json (must contain every rule of the repository file); "
                                      "default = the repository file. The copy used is recorded in the report and the package")
        p.add_argument("--truncated-record", choices=["unacceptable", "score_peaks", "incomplete"], default=None,
                       help="timelimit: a record stopped at the time limit / step budget (not a non-convergence) -- score_peaks (default from ch16: "
                            "scored on its peaks so far, disclosed), unacceptable (counted like a non-convergence), incomplete (earlier builds)")
        if name == "run":
            p.add_argument("--accidental-torsion", default=None, choices=["auto", "on", "off"],
                           help="B8 (16.3.4): mass placements -- auto (default, ch16 torsion.accidental.mode): centre +-5%% X/Y shifts where the "
                                "package declares a Type 1 torsional irregularity, else the centre only; on: always the five; off: the centre only "
                                "(INCOMPLETE where 16.3.4 requires the shifts)")
        if name in ("run", "report"):
            p.add_argument("--fc-class", action="append", default=None, metavar="KEY=CLASS",
                           help="B1: force-controlled action class (USER DECISION), repeatable: columns=critical, ebf_braces=critical, W14X90=critical, "
                                "W14X90@180=noncritical (section @ element base elevation, in). Overrides ch16 force_controlled.action_class")
        if name in ("scale", "run"):
            p.add_argument("--max-records-per-event", type=int, default=None,
                           help="B19: at most N pairs from one earthquake (name + year); the ranking skips to the next record. Default: ch16 "
                                "selection.max_records_per_event = 4 (user default 2026-12-11; ASCE 7-22 Commentary C16.2.2, non-mandatory); 0 = no limit")
            p.add_argument("--target", default="auto", choices=["auto", "code", "mcer", "cs"],
                           help="scaling target (C1-10): auto (default) = the multi-period MCE_R whenever multi-period values are available "
                                "(--spectrum-file, --lat/--lon, or the package's site_hazard.json), else 1.5 x the two-period design spectrum under "
                                "ASCE 7-22 11.4.5 Exception 2; code = the two-period spectrum (explicit choice, disclosed); mcer = the multi-period "
                                "MCE_R (required); cs = conditional spectrum at T* (needs nlrha hazard)")
            p.add_argument("--spectrum-file", help="C1-10: job file with the multi-period MCE_R ordinates {periods, sa_mcer, TL_s, site_class, vs30_m_s, source}, "
                                                   "or a site_hazard.json")
            p.add_argument("--lat", type=float, help="C1-10: site latitude -- fetch the multi-period values now (USGS ASCE 7-22 service; needs --lon and --site-class)")
            p.add_argument("--lon", type=float, help="C1-10: site longitude")
            p.add_argument("--allow-two-period-fallback", action="store_true",
                           help="C1-10: where a site is given but its USGS values cannot be fetched, proceed on the two-period spectrum (disclosed) instead of stopping")
            p.add_argument("--site-hazard", help="site_hazard.json written by `nlrha hazard` (default <package>/nlrha/site_hazard.json)")
            p.add_argument("--cs-period", type=float, help="which conditioning period of the site hazard to use with --target cs (default: the first)")
            p.add_argument("--pulse-fraction", type=float, default=None, help="share of the suite reserved for pulse-type records (default: the near-fault screen of the site hazard, else 0)")
            p.add_argument("--sf-bounds", help="keep only records whose shape-fit scale factor lies in lo-hi (default 0.25-4; 'none' = unbounded)")
            p.add_argument("--trim-records", default="off", choices=["off", "standard", "aggressive"],
                           help="NL-R2-18 optional record trimming (default off): standard = 0.1-99.5%% Arias, aggressive = 0.5-99%%, both components "
                                "together; zero-crossing ends with a 0.5 s cosine taper; any record whose spectra over the scaling range change by more than "
                                "2%% is widened back towards the full record; scale factors stay those of the full record; disclosed per record")
            p.add_argument("--trim-ends", default="both", choices=["both", "head", "tail"], help="which quiet end(s) --trim-records trims (default both)")
        if name == "hazard":
            p.add_argument("--lat", type=float, required=True); p.add_argument("--lon", type=float, required=True)
            p.add_argument("--vs30", type=float, help="Vs30 for the disaggregation (default: the USGS site-class value)")
            p.add_argument("--return-period", type=int, default=2475, help="disaggregation return period in years (default 2475)")
            p.add_argument("--cs-period", nargs="*", help="conditioning period(s) for the conditional spectra (default: the longer first-mode period)")
            p.add_argument("--t1", type=float, help="skip the model build and use this first-mode period (s)")
            p.add_argument("--sigma", help="JSON {periods:[...], sigma:[...]} overriding the built-in sigma_ln(T) curve")
            p.add_argument("--offline", action="store_true", help="do not call the USGS services; use --design-json / --deagg-json")
            p.add_argument("--design-json", help="saved response of the USGS ASCE 7-22 service (fetch_design output)")
            p.add_argument("--deagg-json", help="saved disaggregations {\"T*\": fetch_disagg output}")
        if name == "report":
            p.add_argument("--pushover-dir")
        if name in ("run", "report"):
            from pushover import acceptance_rounding as _AR
            _AR.add_argument(p)                                          # B29 (default: 2 decimals; none = unrounded)
        if name == "run":
            p.add_argument("--pushover-dir"); p.add_argument("--dt", type=float, default=0.02); p.add_argument("--records")
            p.add_argument("--only-records", help="comma-separated 1-based suite indices to run (e.g. 4 or 4,5); preferred for Gate B FC refine")
            p.add_argument("--only-placements", help="RF-29: comma-separated 16.3.4 mass placements to run (centre,+X,-X,+Y,-Y); default all of the suite's")
            p.add_argument("--compute-only", action="store_true", help="RF-29: save the record results and stop before the aggregation (offload fleet item)")
            p.add_argument("--plan-only", metavar="FILE", help="RF-29: write the work items (record x placement) and which saved records match their keys to FILE; compute nothing")
            p.add_argument("--xi", type=float, default=0.025); p.add_argument("--free-vib", type=float, default=5.0)
            p.add_argument("--parallel", type=int, default=1, help="worker processes (one OpenSees instance each)")
            p.add_argument("--integrator", default="hht", choices=["hht", "newmark"], help="HHT alpha=0.9 (default; damps spurious high modes) or Newmark average acceleration")
            p.add_argument("--member-nseg", type=int, default=None, help="member subdivisions (default: 4 fibre / 1 imk)")
            p.add_argument("--plasticity", default="imk", choices=["fibre", "fiber", "imk"], help="product default imk=ModIMK; fibre=distributed forceBeamColumn (ladder climb)")
            p.add_argument("--early-abort-nc", type=int, default=0,
                           help="abandon the remaining records once at least N records fail to CONVERGE and that already exceeds the 16.4.1.1 "
                                "allowance for the Risk Category (verdict decided). 0 = off (default): the full suite is run. Records not run are listed in the report.")
            p.add_argument("--no-live-case", default="auto", choices=["auto", "run", "skip"],
                           help="16.3.2 analysis without live load (1.0 D): auto = run it when the exception does not apply (default); run = always; "
                                "skip = never (the verdict then cannot be ACCEPTABLE when the case is required)")
            p.add_argument("--record-budget-s", "--time-limit-s", dest="record_budget_s", default=None,
                           help="wall-clock limit per record analysis (timelimit): seconds (default numerics.time_limit_s, else 7200; 0 = none) or "
                                "'auto' (NL-R2-15: max(4 h, 6e-4 s x nominal steps x model nodes)). A record stopped at the limit is scored on its "
                                "peaks so far and handled per ch16 unacceptable_response.truncated_record (default: counted as an unacceptable response)")
            p.add_argument("--step-budget", type=float, default=40.0, help="analyze-call budget per record, as a multiple of its nominal step count (0 = none)")
            p.add_argument("--resume", action="store_true", help="NL-R2-26: reuse the per-record results already saved in <out>/records/r<i>.pkl (each record "
                           "is saved as soon as it finishes) when their inputs match, and run only the missing records -- after a restart of the machine")
            p.add_argument("--resume-only", action="store_true", help="RF-4 (c): aggregation only -- assemble the suite from the saved records "
                           "(implies --resume, sets NLRHA_RESUME_ONLY=1): a missing or stale record stops the run, nothing is computed")
            p.add_argument("--agg-route", choices=["auto", "local", "offload"], default=None,
                           help="RF-4 (b): where the aggregation runs once every record is saved -- auto (default; SNL_AGG_ROUTE): here when the free "
                                "memory >= SNL_AGG_FLOOR_GB (2.8) + the estimate, else exit 75 for `snl run` to aggregate on an offload VM; local: "
                                "here, no check; offload: always exit 75 after the records")
    lib = sub.add_parser("library", help="index a folder of PEER .AT2 / CSV record pairs (writes index.json; reads PEER _SearchResults.csv metadata when present)")
    lib.add_argument("folder")
    cr = sub.add_parser("criteria", help="draft the 16.1.4 design criteria document (docx + html) from the package and whatever analyses exist")
    cr.add_argument("package"); cr.add_argument("--out", help="folder for design_criteria_16_1_4.docx/.html (default: the job folder)")
    cr.add_argument("--project"); cr.add_argument("--engineer"); cr.add_argument("--reviewer"); cr.add_argument("--params"); cr.add_argument("--risk-category")
    cr.add_argument("--ch16", help="B36: job copy of nlrha/ch16_params.json (default: the repository file)")
    args = ap.parse_args(argv)
    from pushover import acceptance_rounding as _AR
    _AR.set_decimals(getattr(args, "acceptance_decimals", None))
    {"scale": cmd_scale, "run": cmd_run, "report": cmd_report, "hazard": cmd_hazard, "library": cmd_library, "criteria": cmd_criteria}[args.cmd](args)


if __name__ == "__main__":
    main()
