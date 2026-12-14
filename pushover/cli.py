"""cli.py -- one command turns a Steltic design package into a pushover supplement.

    python -m pushover run  <package.zip | job folder>  [--out DIR] [--dirs X X- Y Y-] [--max-drift 0.08]
                                                        [--site-class D] [--params hinge_params.json]
    python -m pushover inspect <package.zip | job folder>        # read-only: what is in the package

Outputs (in --out, default <job>/pushover/): pushover_report.html, pushover_package.json, curve_<dir>.csv per push
(curve_X.csv, curve_X-.csv, curve_Y.csv, curve_Y-.csv), hinge_params_used.json, pushover_viewer_3d.html. The console
output is the run log: this command writes no log file of its own (`snl run` keeps it in snl_run.log; redirect stdout
otherwise).

Directions (B8): by default each axis is pushed in BOTH senses (X, X-, Y, Y-) -- ASCE 41-23 7.4.3.2.1 requires the
seismic forces in the positive and the negative direction (grounded: plan nlfix-nsp-001 q20r1); `--dirs X Y` keeps
the former positive-only run and is disclosed in the report.
"""
from __future__ import annotations
import argparse, json, os, shutil, sys, time


def _run(args):
    from . import package_reader as PR, nonlinear_model as NM, hinge_models as HM
    t0 = time.time()
    pkg = PR.load(args.package)
    print(PR.summary(pkg))
    from . import existing as EX                                  # NL-R2-04 (warning only): new-building criteria
    EX.print_warning(EX.existing_structure(getattr(pkg, "root", None)), "the pushover (ASCE 41-23 NSP)")
    from pushover import user_designed as _UD
    _UD.print_warning(_UD.info(getattr(pkg, "root", None)), "the pushover (ASCE 41-23 NSP)")
    if args.system:
        pkg.basis.system = args.system; pkg.basis.sources["system"] = "--system override"
    why = HM.unsupported_system(pkg.basis)                       # NL-R2-13: refuse up front, never model it wrong
    if why:
        sys.exit("pushover NOT EVALUATED -- " + why)
    missing = [k for k in ("SDS", "SD1", "W_kip") if getattr(pkg.basis, k) is None]
    if missing:
        sys.exit("design basis incomplete (%s) -- add cfg.py to the package or pass --sds/--sd1" % missing)
    prm = HM.load_params(args.params)
    from . import postprocess as _PP
    try:                                                          # B25: no silently ignored parameter edit
        prm["_nsp_settings_used"] = _PP.validate_nsp_params(prm)
    except ValueError as ex:
        sys.exit("pushover NOT RUN -- %s" % ex)
    prm["_TL_s"], prm["_TL_source"] = cfg_TL(pkg)                 # B12: long-period branch of the spectrum
    from . import performance as PF
    rc = PF.risk_category(pkg, getattr(args, "risk_category", None))
    prm["_risk_category"] = rc
    print(">> BPON performance levels: " + PF.describe(rc))
    # C1-10: the NSP spectrum route -- multi-period (ASCE 41-23 2.3.2.1) whenever multi-period values are available,
    # else two-period (2.3.2.2) with the reason; a given site that cannot be fetched stops the run (unless the flag)
    from nlrha import spectrum_route as SR
    _hz = getattr(args, "site_hazard", None) or os.path.join(str(pkg.root), "nlrha", "site_hazard.json")
    if getattr(args, "site_hazard", None) and not os.path.exists(_hz):
        sys.exit("--site-hazard %s: file not found" % _hz)
    try:
        _route = SR.resolve(pkg.basis.SDS, pkg.basis.SD1, prm["_TL_s"], spectrum_file=getattr(args, "spectrum_file", None),
                            site_hazard=(_hz if os.path.exists(_hz) else None), lat=getattr(args, "lat", None), lon=getattr(args, "lon", None),
                            site_class=str(args.site_class).upper(), risk_category={"I_II": "II"}.get(rc, rc),
                            allow_two_period_fallback=bool(getattr(args, "allow_two_period_fallback", False)), TL_pkg_source=prm["_TL_source"])
    except SR.SpectrumRouteError as ex:
        sys.exit("pushover NOT RUN -- spectrum route: %s" % ex)
    if getattr(args, "two_period", False) and _route["route"] == "multi_period":
        _route = SR.two_period_route(pkg.basis.SDS, pkg.basis.SD1, prm["_TL_s"], forced=True,
                                     reason="--two-period chosen although multi-period values are available (%s): explicit user choice, "
                                            "not ASCE 41-23 2.3.2.2 / ASCE 7-22 11.4.5 Exception 2" % _route["source"])
    prm["_spectrum_route"] = SR.record(_route)
    print(">> " + SR.summary(_route, short=True))
    from . import acceptance_rounding as AR
    AR.set_decimals(getattr(args, "acceptance_decimals", None))     # B29 (default: 2 decimals; none = unrounded)
    print(">> " + AR.basis())
    if getattr(args, "plasticity", None):
        os.environ["SNL_PLASTICITY"] = str(args.plasticity)
        prm.setdefault("numerics", {})["plasticity"] = args.plasticity
    if getattr(args, "member_nseg", None) is not None:
        os.environ["SNL_MEMBER_NSEG"] = str(args.member_nseg)
        prm.setdefault("numerics", {})["member_nseg"] = int(args.member_nseg)
    if args.post_cap_ratio is not None:
        prm.setdefault("numerics", {})["post_cap_ratio"] = args.post_cap_ratio
        prm["numerics"]["post_cap_ratio_overridden"] = True
        print("!! post_cap_ratio overridden to %.2f -- a MODELLING CHANGE; the report will disclose it" % args.post_cap_ratio)
    if args.tail is None:                                         # B25: numerics.tail_strategies is used, not just shown
        strategies = tuple((prm.get("numerics") or {}).get("tail_strategies", ("fine_step", "arclength")))
        prm["_tail_source"] = "numerics.tail_strategies"
    else:
        strategies = {"auto": ("fine_step", "arclength"), "fine_step": ("fine_step",), "arclength": ("arclength",), "none": ()}[args.tail]
        prm["_tail_source"] = "--tail %s" % args.tail
    prm["_tail_strategies"] = list(strategies)
    if getattr(args, "time_limit_s", None) is not None:           # timelimit: wall-clock limit of one push direction
        prm.setdefault("numerics", {})["time_limit_s"] = float(args.time_limit_s)
        prm["_time_limit_source"] = "--time-limit-s %g" % args.time_limit_s
    else:
        prm["_time_limit_source"] = "numerics.time_limit_s" if "time_limit_s" in (prm.get("numerics") or {}) else "engine default"
    prm["_time_limit_s"] = NM.time_limit(prm)
    prm["_stall_window_s"] = NM.stall_window(prm)
    prm["_site_class"] = str(args.site_class).upper()             # B26: the value actually run
    _dirs = [NM.direction_label(d) for d in args.dirs]
    prm["_dirs"] = _dirs
    if not prm.get("verified"):
        print("!! hinge_params.json is UNVERIFIED -- the report will carry the red banner until the spec lookup is done")
    out = args.out or os.path.join(str(pkg.root), "pushover")
    os.makedirs(out, exist_ok=True)
    loads, gtable = NM.gravity_loads(pkg, prm)
    PG = NM.column_gravity_axials(pkg, loads)
    if getattr(args, "precheck", False):                          # RF-12: higher-mode applicability test only, no push
        from . import nsp_precheck as NP
        axes = sorted({NM.parse_direction(d)[0] for d in _dirs})
        res = NP.check(pkg, prm, loads, PG, axes=axes)
        p = NP.write(out, res)
        for ax, a in res["axes"].items():
            print(">> [RF-12 pre-check] %s: %s%s" % (ax, a.get("status"), (" (max storey-shear ratio %.2f, limit %.2f)" % (a["max_ratio"], res["limit"]))
                                                      if isinstance(a.get("max_ratio"), (int, float)) else (" -- " + str(a.get("reason", "")))))
        print(">> [RF-12 pre-check] higher modes %s -> %s; wrote %s" % (res["status"], "NLRHA first" if res["nlrha_first"] else "default step order", p))
        return
    from . import params_schema as _PS                            # B35: the procedure groups the push uses
    for _g in ("nsp", "fema_p695", "gravity_for_pushover"):
        _PS.mark_used(prm, _g)
    nw = getattr(args, "direction_workers", None)
    workers = len(_dirs) if nw in (None, 0) else max(1, int(nw))   # RF-A: default one worker per direction
    runs, results, stats = run_directions(pkg, prm, _dirs, out, loads, gtable, PG, t0, max_drift=args.max_drift,
                                          site_class=args.site_class, strategies=strategies, workers=workers,
                                          params_src=args.params or os.path.join(os.path.dirname(__file__), "hinge_params.json"))
    if prm.get("_used_unverified"):
        from . import params_schema as PS
        print("!! component parameters NOT supplied/verified by the user (report banner): " + PS.unverified_text(prm))
    html = os.path.join(out, "pushover_report.html")             # NL-R2-14: written by run_directions after each direction
    try:
        from . import viewer3d as V3
        print("viewer", V3.write(out, pkg, prm, runs, results, stats))
    except Exception as ex:
        print("viewer failed:", ex)
    print("wrote", html, "(%.0f s)" % (time.time() - t0))


def cfg_TL(pkg, default=8.0):
    """(T_L in s, source): the executed cfg's seis TL, else `default` with a USER DECISION note (B12)."""
    try:
        from . import cfg_values as CV
        v = CV.number(CV.seis_value(CV.executed_cfg(pkg.root)[0], "TL"))
    except Exception:                                             # noqa: BLE001
        v = None
    if v is not None and v > 0:
        return float(v), "cfg.py seis TL"
    return float(default), "USER DECISION: T_L not in the package; %.0f s assumed (the NLRHA default) -- confirm from ASCE 7-22 Figs. 22-14 to 22-17" % default


def column_fc_levels(pkg, prm, run, acc, companions=None):
    """B7: AISC 342-22 C3-9 / C3-10 / C3-11 at delta_t of each hazard level, for the BPON performance level of that
    hazard (column_fc.evaluate). companions: {level: [(label, forces)]} of the orthogonal pushes (7.2.6.1)."""
    from . import column_fc as CFC, performance as PF, postprocess as PP
    rc = prm.get("_risk_category") or "I_II"
    for lvl, a in acc.items():
        if a.get("status") != PP.EVALUATED:
            a["column_fc"] = None
            continue
        try:
            a["column_fc"] = CFC.evaluate(pkg, run, a["step"], prm, PF.level_for(rc, lvl), (companions or {}).get(lvl))
        except Exception as ex:                                   # noqa: BLE001 -- said, never silently a pass
            a["column_fc"] = dict(n=0, worst=None, mode="error", error=str(ex)[:200], perf=PF.level_for(rc, lvl))
        try:                                                      # RF-32: base connections, ASCE 41-23 Eq. 7-41
            a["base_connections"] = base_connections_nsp(pkg, prm, run, a["step"], PF.level_for(rc, lvl))
        except Exception as ex:                                   # noqa: BLE001 -- said, never silently a pass
            a["base_connections"] = dict(rows=[], worst=None, error=str(ex)[:200])


def base_connections_nsp(pkg, prm, run, step, perf):
    """RF-32: every modelled base connection at delta_t, force-controlled by ASCE 41-23 7.5.3.2.3 Eq. 7-41 against Q_CL
    (gamma chi as for the columns, pushover.column_fc: Table 7-8, chi, cap 1.5, repeated with 1.0). None when the run has
    no base springs."""
    from . import base_connections as BCN, column_fc as CFC
    bf = (run.get("rec") or {}).get("base_F") or []
    if not bf or step is None or step >= len(bf):
        return None
    conv = lambda d: {int(n): (v[0], v[1], v[2]) for n, v in d.items()}
    s = CFC.settings(prm)
    gchi = s["gamma"] * CFC.CHI.get(perf, 1.3)
    gchi = min(gchi, CFC.GAMMA_CHI_CAP) if s["cap_gamma_chi"] else gchi
    rows = BCN.nsp_rows(pkg, prm, conv(bf[step]), conv(bf[0]), sorted({gchi, 1.0}))
    pl = BCN.plan(pkg, prm)
    return dict(rows=rows, worst=max((r["DC"] for r in rows), default=None), perf=perf, gamma_chi=sorted({gchi, 1.0}),
                clause="ASCE 41-23 7.5.3.2.3 Eq. 7-41 (Q_UF <= Q_CL), AISC 342-22 C5.4b.1", open_items=pl["open_items"],
                basis=BCN.CLASS_BASIS, notes=pl["notes"])


def _direction_results(pkg, prm, run, hinges, site_class):
    from . import postprocess as PP, performance as PF
    nsp = {lvl: PP.nsp_target(run, pkg.basis, prm, f, site_class) for lvl, f in prm["nsp"]["hazard_levels"].items()}
    p695 = PP.p695_factors(run, pkg.basis, nsp["BSE-1N"])
    acc = {lvl: PF.augment(PP.acceptance(run, hinges, n["target_disp_in"], lvl, prm=prm), run, hinges, prm) for lvl, n in nsp.items()}
    column_fc_levels(pkg, prm, run, acc)                          # B7 (companions added after all pushes, 7.2.6.1)
    sle = PP.strength_loss_events(run, hinges)                    # NL-R2-35: what made the curve drop
    return dict(nsp=nsp, p695=p695, acc=acc, hinges=hinges, strength_loss=sle)


def multidirectional(pkg, prm):
    """B8 / ASCE 41-23 7.2.6 (grounded nlfix-nsp-001 q19r1): concurrent effects are required for plan irregularities
    (7.3.1.1) or primary columns that are part of two or more intersecting frames. nsp.multidirectional = auto (default:
    on when such shared columns are found; plan irregularity is not read -- USER DECISION, set 'on'), on, off."""
    md = str((prm.get("nsp") or {}).get("multidirectional", "auto")).strip().lower()
    if md not in ("auto", "on", "off"):
        raise ValueError("nsp.multidirectional must be auto, on or off, not %r" % md)
    shared = shared_frame_columns(pkg)
    if md == "on":
        return dict(required=True, mode=md, shared_columns=len(shared), reason="nsp.multidirectional = on")
    if md == "off":
        return dict(required=False, mode=md, shared_columns=len(shared),
                    reason="nsp.multidirectional = off (USER DECISION: no 7.3.1.1 plan irregularity and no column shared by intersecting frames)")
    return dict(required=bool(shared), mode=md, shared_columns=len(shared),
                reason=("%d column(s) belong to frames in both X and Y (7.2.6 item 2)" % len(shared)) if shared else
                       "no column belongs to frames in both directions; 7.3.1.1 plan irregularity NOT read (USER DECISION: set "
                       "nsp.multidirectional = on if the building has one)")


def shared_frame_columns(pkg):
    """Columns that form part of lateral frames in both plan directions: a moment-connected beam (major axis not
    released at that end) or a brace framing into the column line along X and another along Y."""
    from . import nonlinear_model as NM
    m = pkg.model
    by_node = {}
    for e in m.elements:
        kind = NM.member_kind(pkg, e)
        if kind not in ("beam", "brace"):
            continue
        n1, n2 = e.get("n1"), e.get("n2")
        if n1 is None or n2 is None:
            continue
        p1, p2 = m.nodes[n1], m.nodes[n2]
        dx, dy = abs(p2[0] - p1[0]), abs(p2[1] - p1[1])
        if dx < 1e-6 and dy < 1e-6:
            continue
        ax = "X" if dx >= dy else "Y"
        rel = e.get("release") or []
        relc = int(rel[rel.index("-releasey") + 1]) if (kind == "beam" and "-releasey" in rel) else 0
        for end, n in ((1, n1), (2, n2)):
            if kind == "beam" and relc in (end, 3):
                continue
            by_node.setdefault(n, set()).add(ax)
    out = []
    for e in m.elements:
        if "etype" in e or NM.member_kind(pkg, e) != "col":
            continue
        axes = by_node.get(e["n1"], set()) | by_node.get(e["n2"], set())
        if {"X", "Y"} <= axes:
            out.append(e["tag"])
    return out


def companion_forces(runs, results, d, lvl):
    """7.2.6.1 NSP: the forces of the orthogonal pushes at 30 % of their own target at hazard `lvl` (both senses)."""
    from . import nonlinear_model as NM, postprocess as PP, column_fc as CFC
    axis, _ = NM.parse_direction(d)
    out = []
    for c, run in runs.items():
        if NM.parse_direction(c)[0] == axis:
            continue
        dt = results[c]["nsp"][lvl]["target_disp_in"]
        i = PP.step_at(run, 0.3 * dt)
        F = CFC._step_forces(run, i)
        if F is not None:
            out.append((c, F))
    return out


def _print_direction(pkg, d, run, R):
    from . import postprocess as PP
    nsp, p695, acc = R["nsp"], R["p695"], R["acc"]

    def _dc(v):
        return "%.2f" % v if isinstance(v, (int, float)) else "n/a"
    for lvl, n in nsp.items():
        a = acc[lvl]
        print("  [%s %s] Te=%.2fs Sa=%.3fg C0=%.2f C1=%.2f C2=%.2f -> dt=%.2f in (%.2f%% H) mu_str=%.2f mu_max=%.2f NSP=%s reached dt=%s reached1.5=%s | %s worst D/C IO %s LS %s CP %s (monitored %s)"
              % (d, lvl, n["Te"], n["Sa"], n["C0"], n["C1"], n["C2"], n["target_disp_in"], 100 * n["target_over_H"], n["mu_strength"],
                 n["mu_max"], n["nsp_status"], n["reached_target"], n["reached_150pct"], a["status"].upper(),
                 _dc(a["worst_DC"]["IO"]), _dc(a["worst_DC"]["LS"]), _dc(a["worst_DC"]["CP"]), a["monitored"]))
        if a["status"] != PP.EVALUATED:
            print("  !! [%s %s] %s" % (d, lvl, a["note"]))
        from . import acceptance_rounding as AR
        if AR.decimals() is not None:                               # B29: computed and judged values side by side
            print("  [%s %s] %s: worst D/C %s" % (d, lvl, AR.basis(), " ".join(
                "%s %s" % (p, AR.describe((a.get("worst_DC") or {}).get(p))) for p in ("IO", "LS", "CP"))))
        cf = a.get("column_fc")                                     # B7
        if cf and cf.get("worst"):
            w = cf["worst"]; g = cf["governing"]
            f2 = lambda v: "n/a" if v is None else "%.2f" % v                              # RF-18: C3-9 None at an axial failure
            print("  [%s %s] column C3-9/C3-10/C3-11 (%s, %d columns in compression, %s): worst D/C %.2f -- C3-9 %s (without the 0.15 "
                  "permission %s / with %s), C3-10 %.2f, C3-11 %.2f; governing %s col %s end %s (%s)%s"
                  % (d, lvl, cf["perf"], cf["n"], cf["mode"].upper(), w["DC"], f2(w["C3_9"]), f2(w["C3_9_without_permission"]),
                     f2(w["C3_9_with_permission"]), w["C3_10"], w["C3_11"], g["section"], g["tag"], g["end"], g["combo"],
                     (" -- AXIAL FAILURE at %d column(s) (%s): C3-9 not evaluable, D/C from the axial term (RF-18)"
                      % (w["n_axial_failure"], ", ".join(w["axial_failure_columns"]))) if w.get("n_axial_failure") else ""))
        elif cf and cf.get("error"):
            print("  !! [%s %s] column C3-9 check NOT EVALUATED: %s" % (d, lvl, cf["error"]))
        bc = a.get("base_connections")                              # RF-32
        if bc and bc.get("error"):
            print("  !! [%s %s] base connections NOT EVALUATED: %s" % (d, lvl, bc["error"]))
        elif bc:
            print("  [%s %s] base connections (Eq. 7-41 vs Q_CL, %d bases): worst D/C %s%s"
                  % (d, lvl, len(bc["rows"]), _dc(bc["worst"]) if bc.get("worst") is not None else "n/a",
                     (" -- %d OPEN force-controlled item(s), never a pass" % len(bc["open_items"])) if bc.get("open_items") else ""))
        if a.get("ebf_brace_fc"):                                   # NL-R2-22
            w = a["ebf_brace_fc"]["worst_DC"]
            print("  [%s %s] force-controlled EBF braces (%d, critical): worst D/C CP %.2f LS %.2f IO %.2f -- %s"
                  % (d, lvl, a["ebf_brace_fc"]["n"], w["CP"], w["LS"], w["IO"], a["ebf_brace_fc"]["basis"]))
    tor = run.get("torsion") or {}                                 # B8
    print("  [%s 7.2.4.2.3 accidental torsion] %s: target x %.3f%s" % (d, tor.get("status", "not_evaluated"), float(tor.get("ratio") or 1.0),
          (" (roof %.3f, max eta incl. accidental %.3f)" % (tor["ratio_roof"], tor["eta_max_with_accidental"])) if tor.get("status") == "evaluated"
          else (" -- " + str(tor.get("reason", "")))))
    hv = run.get("halvings") or {}                                 # B11
    if hv.get("total"):
        print("  [%s solver] %d step halvings in total (max %d in a row)%s" % (d, hv["total"], hv.get("consecutive_peak", 0),
              ("; the pre-fix rule (9th halving in total) would have ended this push at roof u = %.2f in" % hv["legacy_stop_u_in"])
              if hv.get("legacy_stop_u_in") is not None else ""))
    pl = run.get("plateau") or {}                                  # RF-B
    if pl.get("accepted"):
        print("  [%s plateau] %s" % (d, pl.get("text")))
        for lvl, n in nsp.items():
            if n.get("plateau_note"):
                print("  %s[%s %s plateau] %s" % ("!! " if (n.get("plateau") or {}).get("short_of_required") else "", d, lvl, n["plateau_note"]))
    hm = nsp["BSE-1N"]["higher_modes"]                             # NL-R2-12: same ratios at both hazard levels (same shape)
    print("  [%s NSP 7.3.2.1] higher modes %s: %s; story shear ratio (90%%-mass CQC / mode 1) by story: %s -> %s"
          % (d, hm["status"].upper(), hm.get("reason", ""), " ".join("%d:%.2f" % (r["story"], r["ratio"]) for r in hm["ratios"]) or "-",
             nsp["BSE-1N"]["nsp_status_text"]))
    print("  [%s P-695] Vmax=%.0f kip Omega=%s (Om0=%s) mu_T=%.2f (%s)" % (d, p695["Vmax_kip"], "%.2f" % p695["Omega"] if p695["Omega"] else "n/a",
                                                                      p695.get("Omega0_design", pkg.basis.Om0), p695["mu_T"], p695["delta_u_basis"]))     # NL-R2-17: per direction
    sle = R.get("strength_loss") or {}
    for line in sle.get("text") or []:                             # NL-R2-35
        print("  [%s DROP] %s" % (d, line))
    t = run["tail"]
    print("  [%s TAIL] status=%s tried=%s max(theta_pl/a)=%.2f max(theta_pl/b)=%.2f -- %s" % (d, t["status"], [x["strategy"] for x in t["tried"]],
          run["rec"]["a_ratio"][-1], run["rec"]["b_ratio"][-1], t["message"]))
    if t["status"] in ("lower_bound", "max_drift"):
        print("  >> ACTION FOR THE BOT: descending branch not captured. Ask the user before rung 3 "
              "(--post-cap-ratio 0.5 = modelling change) or a larger --max-drift; see the skill's descending-branch protocol.")


def _one_direction(job):
    """RF-12 concurrent / RF-A: one push direction in its own process (OpenSees keeps one model per process): model,
    push, accidental torsion and the per-direction results. Returns what the parent needs to write the outputs."""
    pkg, prm, d, loads, gtable, PG, max_drift, site_class, strategies, push = job
    from . import nonlinear_model as NM, torsion as TOR            # (acceptance rounding etc. reach the worker through os.environ)
    try:
        push = push or NM.pushover
        hinges, stats = NM.build_nonlinear(pkg, prm, PG)
        NM.mark_imk_numerics(prm, stats)
        run = push(pkg, hinges, d, loads, prm, max_roof_drift=max_drift, gravity_table=gtable, tail_strategies=strategies)
        d2 = run.get("direction", d)
        run["torsion"] = TOR.for_run(pkg, prm, run)
        R = _direction_results(pkg, prm, run, hinges, site_class)
        return d, d2, run, R, stats, {k: v for k, v in prm.items() if k.startswith("_") or k == "numerics"}
    finally:
        for st in (sys.stdout, sys.stderr):                       # RF-F: a pool worker's buffered console is lost at exit
            try:
                st.flush()
            except (OSError, ValueError, AttributeError):
                pass


def _merge_prm(prm, w):
    """RF-A: fold a direction worker's run-time records into the parent's parameters (dicts merged, lists extended
    without repeats, numerics replaced, anything else set when missing)."""
    for k, v in (w or {}).items():
        if k == "numerics":
            prm[k] = v
        elif isinstance(v, dict) and isinstance(prm.get(k), dict):
            for kk, vv in v.items():
                if isinstance(vv, list) and isinstance(prm[k].get(kk), list):
                    prm[k][kk] = prm[k][kk] + [x for x in vv if x not in prm[k][kk]]
                else:
                    prm[k].setdefault(kk, vv)
        elif isinstance(v, list) and isinstance(prm.get(k), list):
            prm[k] = prm[k] + [x for x in v if x not in prm[k]]
        else:
            prm.setdefault(k, v)


def run_directions(pkg, prm, dirs, out, loads, gtable, PG, t0, max_drift=0.08, site_class="D", strategies=("fine_step", "arclength"),
                   params_src=None, push=None, workers=1):
    """Push each direction. NL-R2-14 (user decision: no time limit): as soon as a direction finishes, its results are
    written (pushover_report.html, pushover_package.json, curve_<d>.csv) with the directions still to run marked
    pending, so a long or stuck direction never holds back -- or loses -- the finished ones.
    RF-A (user decision 2026-12-14): workers > 1 runs that many directions at once, one process each (spawn); the
    results are collected as they finish and written in the order of `dirs`. workers = 1 is the earlier serial run."""
    from . import nonlinear_model as NM, report_supplement as RS, torsion as TOR
    push_fn = push or NM.pushover
    prm.setdefault("_site_class", str(site_class).upper())        # B26
    runs, results, stats = {}, {}, None
    workers = max(1, min(int(workers or 1), len(dirs)))
    prm["_direction_workers"] = workers

    def written(d, i_done):
        order = {NM.direction_label(x): k for k, x in enumerate(dirs)}
        ordered_runs = dict(sorted(runs.items(), key=lambda kv: order.get(kv[0], 99)))
        ordered_res = {k: results[k] for k in ordered_runs}
        pending = [NM.direction_label(x) for x in dirs if NM.direction_label(x) not in runs]
        html = RS.write(out, pkg, prm, ordered_runs, ordered_res, gtable, stats, time.time() - t0, pending=pending)
        print(">> [%s] results written (%s, pushover_package.json, curve_%s.csv)%s -- %.0f s elapsed"
              % (d, html, d, ("; still to run: %s" % ", ".join(pending)) if pending else "", time.time() - t0), flush=True)
        if i_done == 0 and params_src:
            _copy_params(params_src, os.path.join(out, "hinge_params_used.json"))

    if workers > 1:
        import multiprocessing as mp
        print(">> RF-A: %d push directions in parallel (%d worker processes, one direction each)" % (len(dirs), workers), flush=True)
        jobs = [(pkg, prm, d, loads, gtable, PG, max_drift, site_class, strategies, push) for d in dirs]
        with mp.get_context("spawn").Pool(workers) as pool:
            for i, (d0, d, run, R, stats, prm_w) in enumerate(pool.imap_unordered(_one_direction, jobs)):
                _merge_prm(prm, prm_w)                            # what the worker recorded in prm (B35 numerics, used params)
                runs[d] = run; results[d] = R
                _print_direction(pkg, d, run, R)
                written(d, i)
        runs = dict(sorted(runs.items(), key=lambda kv: [NM.direction_label(x) for x in dirs].index(kv[0])))
        results = {k: results[k] for k in runs}
    for i, d in enumerate(dirs if workers == 1 else []):
        hinges, stats = NM.build_nonlinear(pkg, prm, PG)
        NM.mark_imk_numerics(prm, stats)                          # B35: numerics.post_cap_ratio shapes the IMK backbones
        run = push_fn(pkg, hinges, d, loads, prm, max_roof_drift=max_drift, gravity_table=gtable, tail_strategies=strategies)
        d = run.get("direction", d)
        run["torsion"] = TOR.for_run(pkg, prm, run)               # B8: ASCE 41-23 7.2.4.2.3 item 3(b) (wipes the domain)
        runs[d] = run; results[d] = _direction_results(pkg, prm, run, hinges, site_class)
        _print_direction(pkg, d, run, results[d])
        written(d, i)
    md = multidirectional(pkg, prm)                               # B8: 7.2.6.1 concurrent forces (after all pushes)
    prm["_multidirectional"] = md
    axes = {NM.parse_direction(d)[0] for d in runs}
    if md["required"] and len(axes) == 2:
        for d, run in runs.items():
            comp = {lvl: companion_forces(runs, results, d, lvl) for lvl in results[d]["acc"]}
            column_fc_levels(pkg, prm, run, results[d]["acc"], comp)
        md["applied"] = True
    else:
        md["applied"] = False
        if md["required"]:
            md["reason"] += " -- NOT applied: only one axis was pushed"
    print("  [7.2.6 multidirectional] required=%s applied=%s: %s" % (md["required"], md["applied"], md["reason"]))
    if runs:
        RS.write(out, pkg, prm, runs, results, gtable, stats, time.time() - t0, pending=[])
    return runs, results, stats


def _copy_params(src, dst):
    """Copy the parameters the run used into the job folder, keeping any grounding already recorded.

    This copy is what used to erase `snl revise`'s work: the engineer ran Revise, was told to re-run
    the analyses to "pick the citation up", and the re-run put the un-annotated file straight back --
    a loop with no exit. The record itself lives in revise_evidence.json at the job root, which the
    run never writes, so it is simply re-applied here when it was taken against these same numbers.
    """
    import shutil as _sh
    from snl import grounding as _G
    _sh.copy(src, dst)
    try:
        prm = json.load(open(dst, encoding="utf-8"))
        st, ev = _G.state(prm, os.path.dirname(dst))
        if st == _G.GROUNDED and ev:
            prm["grounding"] = (prm.get("grounding") or {}) | {
                "asked": ev.get("asked"),
                "groups": {g: {k: r.get(k) for k in ("document", "citation", "section", "page")}
                           for g, r in (ev.get("groups") or {}).items() if r.get("grounded")},
                "clauses": {c: (r.get("citation") if isinstance(r, dict) else r)
                            for c, r in (ev.get("clauses") or {}).items()
                            if (r.get("grounded") if isinstance(r, dict) else r)},
                "evidence": _G.EVIDENCE, "reapplied_by": "pushover run"}
            cites = "; ".join(_G.citations(ev))
            prm["source"] = ("cited from the corpus on this PC %s -- %s. The numeric backbone values in this "
                             "file were NOT read out of those tables; `verified` stays false until "
                             "they are." % (ev.get("asked") or "", cites))
            json.dump(prm, open(dst, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
            print("params: grounding from %s re-applied (%d groups)" % (_G.EVIDENCE, len(_G.citations(ev))))
    except Exception as ex:                       # never fail a completed run over a provenance note
        print("params: could not re-apply grounding:", ex)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pushover")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("package"); r.add_argument("--out"); r.add_argument("--dirs", nargs="+", default=["X", "X-", "Y", "Y-"],
                                                                                                     help="pushes: X, X-, Y, Y- (default all four: ASCE 41-23 7.4.3.2.1 both senses)")
    r.add_argument("--max-drift", type=float, default=0.08); r.add_argument("--site-class", default="D"); r.add_argument("--params")
    # C1-10: the spectrum route (multi-period default whenever available; see nlrha/spectrum_route.py)
    r.add_argument("--spectrum-file", help="job file with the multi-period MCE_R ordinates {periods, sa_mcer, TL_s, site_class, vs30_m_s, source}, or a site_hazard.json")
    r.add_argument("--site-hazard", help="site_hazard.json written by `nlrha hazard` (default <package>/nlrha/site_hazard.json when present)")
    r.add_argument("--lat", type=float, help="site latitude: fetch the multi-period values now (USGS ASCE 7-22 service; with --lon and --site-class)")
    r.add_argument("--lon", type=float, help="site longitude")
    r.add_argument("--allow-two-period-fallback", action="store_true",
                   help="where a site is given but its USGS values cannot be fetched, proceed on the two-period spectrum (disclosed) instead of stopping")
    r.add_argument("--two-period", action="store_true", help="use the two-period spectrum even where multi-period values are available (explicit choice, disclosed)")
    from . import acceptance_rounding as _AR
    _AR.add_argument(r)                                                                     # B29
    r.add_argument("--system")
    r.add_argument("--risk-category", choices=["I", "II", "III", "IV"],
                   help="ASCE 7 Risk Category -> BPON performance levels, ASCE 41-23 Table 2-5 (default: the executed cfg.py risk_category, else Ie)")
    r.add_argument("--tail", default=None, choices=["auto", "fine_step", "arclength", "none"],
                   help="descending-branch escalation: auto (fine_step then arclength) | fine_step | arclength | none (default: numerics.tail_strategies of the parameter file)")
    r.add_argument("--time-limit-s", type=float, default=None,
                   help="wall-clock limit (s) of ONE push direction: gravity, main push and tail ladder (default numerics.time_limit_s, "
                        "else 7200; 0 = none). At the limit -- or when the push is stuck (numerics.stall_window_s) -- the state "
                        "reached is the result, scored by the normal rules; disclosed in the report")
    r.add_argument("--post-cap-ratio", type=float, help="RUNG 3 (modelling change, user consent): fraction of `a` over which hinges descend to residual (default 0.15; try 0.5)")
    r.add_argument("--plasticity", default="fibre", choices=["fibre", "fiber", "imk"], help="fibre=distributed forceBeamColumn (default); imk=concentrated ModIMK")
    r.add_argument("--member-nseg", type=int, default=4, help="member subdivisions (default 4 for fibre)")
    r.add_argument("--direction-workers", type=int, default=0,
                   help="RF-A: push directions run at once, one process each (default 0 = one per direction; 1 = one after another)")
    r.add_argument("--precheck", action="store_true", help="RF-12: only the ASCE 41-23 7.3.2.1 higher-mode test on the pushover model "
                   "(gravity + eigen, no push) -> <out>/nsp_precheck.json; `snl run` uses it to order the NSP and the NLRHA")
    i = sub.add_parser("inspect"); i.add_argument("package")
    args = ap.parse_args(argv)
    if args.cmd == "inspect":
        from . import package_reader as PR
        print(PR.summary(PR.load(args.package)))
    else:
        _run(args)


if __name__ == "__main__":
    main()
