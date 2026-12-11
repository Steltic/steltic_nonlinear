"""
cli.py -- `python -m steltic_ddm run <job_dir> [options]`

Runs the whole DDM flow on a finished Steltic job folder:
  ingest -> transfer gate -> combination set -> GMNIA sweeps (parallel workers) -> phi_s policy
  -> sensitivity (optional) -> ddm_report.html + ddm_results.json + ddm_analysis block + model_gmnia.py
  python -m steltic_ddm report <job>   re-applies the current phi_s policy to ddm_results.json and rebuilds report, block, viewer
"""
import argparse, json, multiprocessing as mp, os, sys, time

from . import ingest, loads, phi_s, report_ddm, solver, transfer_gate, imperfections
from pushover import acceptance_rounding as _AR      # B29
from .model_gmnia import GMNIAModel


def _worker(args):
    """One sweep in its own process (openseespy is a process singleton). NL-R2-11: never raises -- a sweep that
    fails (e.g. 'elastic probe failed', Ex30 1.4D) comes back as dict(failed=True, error=...) so the other
    sweeps of the run are kept and the combination is reported NOT EVALUATED."""
    t0 = time.time()
    try:
        return _sweep_one(args)
    except Exception as ex:                                            # noqa: BLE001
        job, engine_dir, combo_label, imp, opts = args
        return dict(label=combo_label, imp=imp["tag"], failed=True, error="%s: %s" % (type(ex).__name__, ex),
                    seconds=round(time.time() - t0, 1))


def _done_line(r):
    if r.get("failed"):
        return "   FAILED %-38s imp %-3s -- %s (%.0f s) -> NOT EVALUATED" % (r["label"][:38], r["imp"], r["error"][:90], r["seconds"])
    t = r["res"].get("termination") or {}
    cap = r["res"].get("lambda_cap")
    capt = (" (cap %s reached; peak %.3f)" % (cap.get("by"), r["res"].get("lambda_u_peak")) if cap and cap.get("reached") else
            " (cap not reached)" if cap else "")
    return "   done %-40s imp %-3s lambda_u %.3f%s  (%d steps, %.0f s) %s [end: %s]" % (r["label"][:40], r["imp"], r["res"]["lambda_u"], capt, r["res"]["steps"], r["res"]["seconds"], r["cls"]["mechanism"][:60], t.get("kind", "?"))


def not_evaluated(kept, results):
    """NL-R2-11: combinations with at least one failed sweep. The failed imperfection case may be the governing
    one, so the combination is NOT EVALUATED (conservative) even when other cases finished; their lambda_u is
    kept for information. -> list of dict(label, kind, failed, reasons, completed)."""
    out = []
    for c in kept:
        rs = [r for r in results if r["label"] == c[0]]
        bad = [r for r in rs if r.get("failed")]
        if not bad and rs:
            continue
        out.append(dict(label=c[0], kind=loads.combo_summary(c)["kind"], failed=[r["imp"] for r in bad],
                        reasons=sorted({r["error"] for r in bad}) or ["no sweep result"],
                        completed={r["imp"]: round(r["res"]["lambda_u"], 3) for r in rs if not r.get("failed")}))
    return out


CFS_PKG_NAMES = (os.path.join("design", "calc_package_cfs.json"), "calc_package_cfs.json")


def cfs_package_refusal(job, cfg=None):
    """B27: a CFS stud-wall / wall-path package is outside the DDM (no wall model; phi_s for CFS stud-wall buildings is
    uncalibrated -- docs/DDM_AGENT_SCOPE.md 5.5, skills/Skill_ddm_PACKAGED.md). -> the reason, or None.
    A CFS package (calc_package_cfs.json) is accepted only when it is a portal frame (package kind 'cfs_portal' /
    structure_kind 'portal...', or the executed cfg says portal -- portal_adapter.is_portal); a wall-path package
    (wall_lines / studs / holddowns slots, structure_kind 'wall' or any other non-portal kind) is refused. Called before
    the ingest (from the package JSON alone) and again after it with the executed cfg."""
    from . import portal_adapter as PA
    path = next((os.path.join(job, n) for n in CFS_PKG_NAMES if os.path.exists(os.path.join(job, n))), None)
    kind_cfg = str((cfg or {}).get("structure_kind") or "").lower()
    if path is None:
        if cfg is not None and kind_cfg and not PA.is_portal(cfg) and kind_cfg in ("wall", "platform", "mezzanine", "canopy", "component"):
            return ("CFS %s package (cfg structure_kind '%s'): the DDM covers hot-rolled frames and CFS portal frames only; "
                    "a CFS stud-wall / wall-path building has no GMNIA model and no calibrated phi_s" % (kind_cfg, kind_cfg))
        return None
    try:
        pkg = json.load(open(path, encoding="utf-8"))
    except Exception as ex:                                            # noqa: BLE001
        return "CFS package %s unreadable (%s) -- a CFS package is analysed only when it is a portal frame" % (path, ex)
    sk = str(pkg.get("structure_kind") or "").lower()
    if pkg.get("kind") == "cfs_portal" or sk.startswith("portal") or (cfg is not None and PA.is_portal(cfg)):
        return None
    wall = [k for k in ("wall_lines", "studs", "holddowns") if k in pkg]
    return ("CFS %s package (%s%s): the DDM covers hot-rolled frames and CFS portal frames only; a CFS stud-wall / "
            "wall-path building has no GMNIA model and no calibrated phi_s (Phase 2) -- not analysed"
            % ("wall-path" if (wall or sk == "wall") else "non-portal", os.path.relpath(path, job),
               (", " + "/".join(wall) + " slots") if wall else (", structure_kind '%s'" % sk if sk else "")))


def _lower_bound(res):
    """NL-R2-27 lower bound, except when a deformation cap (B22) was reached: lambda_u is then defined by the cap."""
    if ((res or {}).get("lambda_cap") or {}).get("reached"):
        return False
    return phi_s.is_lower_bound(res)


def apply_cap(res):
    """B22: with a deformation cap, lambda_u (judged) = the capped value; the peak is kept as lambda_u_peak."""
    cap = res.get("lambda_cap")
    if cap:
        res["lambda_u_peak"] = res["lambda_u"]
        res["lambda_u"] = cap["lambda_u_capped"]
    return res


def _sweep_one(args):
    job, engine_dir, combo_label, imp, opts = args
    if engine_dir and engine_dir not in sys.path:
        sys.path.insert(0, engine_dir)
    import io, contextlib
    nm = ingest.load_package(job, engine_dir)
    cfg = nm.cfg
    from pushover import existing as EX                           # NL-R2-04 (warning only): new-building criteria
    EX.print_warning(EX.existing_structure(cfg=cfg), "the DDM (design by GMNIA)", EX.DDM_CRITERIA)
    from types import SimpleNamespace
    from pushover import hinge_models as HM
    why = HM.unsupported_system(SimpleNamespace(**{k: (cfg or {}).get(k) for k in ("system", "system_X", "system_Y")}), engine="ddm")
    if why:                                                       # NL-R2-L2: refuse up front, never crash in the model build
        sys.exit("DDM NOT EVALUATED -- " + why)
    cases = loads.steltic_combos(cfg, nm=nm)
    combo = [c for c in cases if c[0] == combo_label][0]
    if opts.get("wind_G") and not cfg.get("_wind_G"):             # the member design's roof-suction G (26.11.5),
        cfg["_wind_G"] = dict(opts["wind_G"])                     # resolved once in run() before any model is built
    from . import portal_adapter as PA
    if PA.is_portal(cfg):
        lab = combo[0]
        if "S_bal" in lab or "S_unb" in lab or "+0.3S" in lab or lab.endswith("+0.3S"):
            cfg["_portal_roof_psf"] = PA._snow_ps(cfg)
            if "S_unb_L" in lab: cfg["_portal_snow_case"] = "S_unb_L"
            elif "S_unb_R" in lab: cfg["_portal_snow_case"] = "S_unb_R"
            else: cfg["_portal_snow_case"] = "S_bal"
        else:
            cfg["_portal_roof_psf"] = float(cfg.get("Lr", 20.0))
            cfg["_portal_snow_case"] = None
    pres = loads.present_sets(nm)
    g = GMNIAModel(nm, cfg, nsub=tuple(opts["nsub"]), residual=opts["residual"], Fy=opts.get("Fy"),
                   hardening=opts["hardening"], fast=opts["fast"], nip=opts["nip"],
                   out_of_plumb=(imp["dir"], imp["psi"]), bow=opts["bow"], bow_sign=imp["bow_sign"], brace_bow=opts["bow"],
                   rigid_end_offset=opts.get("rigid_end_offset", False), panel_zones=opts.get("panel_zones"),
                   material_map=opts.get("material_map"))
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        res = solver.sweep(g, combo, pres, dlam=opts["dlam"], max_steps=opts["max_steps"], verbose=True, time_limit=opts["time_limit"],
                           caps=opts.get("lambda_caps"))
    cls = solver.classify(res, g)                                  # on the peak state
    apply_cap(res)                                                 # B22 (option): lambda_u defined by the cap
    # per-role/section member state at the peak
    yr = res["snapshot"].get("yield_ratio", {})
    per_member = {}
    for e in g.elems:
        per_member[e["mtag"]] = max(per_member.get(e["mtag"], 0.0), yr.get(e["tag"], 0.0))
    state = {}
    for m in nm.members:
        key = "%s|%s" % (m.role, m.section)
        d = state.setdefault(key, dict(role=m.role, section=m.section, n=0, ratio=0.0, yielded=0, hinges=0, buckled=0))
        d["n"] += 1
        r = per_member.get(m.tag, 0.0)
        d["ratio"] = max(d["ratio"], r); d["yielded"] += int(r >= 1.0); d["hinges"] += int(r >= 3.0)
        if m.kind == "brace" and m.tag in cls["buckled_braces"]:
            d["buckled"] += 1
    res_small = {k: v for k, v in res.items() if k != "snapshot"}
    snap = res["snapshot"]
    # viewer data at the peak: master displacements (rigid-diaphragm shape), per-member yield ratio, brace states
    res_small["snapshot"] = {"drifts": snap.get("drifts"), "step": snap.get("step"),
                             "disp": {str(t): [round(v, 4) for v in d] for t, d in (snap.get("disp") or {}).items()},
                             "member_ratio": {str(t): round(r, 3) for t, r in per_member.items() if r > 0.05},
                             "braces": {str(t): dict(N=round(b["N"], 1), offset=round(b["offset"], 3), buckled=bool(b["buckled"]))
                                        for t, b in (snap.get("braces") or {}).items()}}
    res_small["hist"] = [(round(a, 4), round(b, 4)) for a, b in res["hist"]]
    res_small["frames"] = [dict(step=f["step"], lam=round(f["lam"], 4), d=round(f["d"], 3),
                                disp={str(t): [round(v, 4) for v in dd] for t, dd in f["disp"].items()},
                                mem={str(m): [round(r, 2), round(fr, 2)] for m, (r, fr) in f["mem"].items()},
                                buckled=[int(t) for t in f["buckled"]]) for f in res.get("frames", [])]
    return dict(label=combo_label, imp=imp["tag"], res=res_small, cls=cls, state=state, section_log=g.builder.log)


def _material_map_arg(args):
    """B5: material_map of the --params file (None when absent). Only Fy is used by the DDM (nominal strength)."""
    p = getattr(args, "params", None)
    if not p:
        return None
    with open(p, encoding="utf-8") as f:
        mm = (json.load(f) or {}).get("material_map")
    if mm:
        print(">> material map from %s: %d by_section, %d by_tag entr(ies) (nominal Fy; Ry not applied)"
              % (p, len(mm.get("by_section") or {}), len(mm.get("by_tag") or {})))
    return mm


def run(args):
    t0 = time.time()
    job = os.path.abspath(args.job_dir)
    engine_dir = args.steltic_engine or os.environ.get("STELTIC_ENGINE_DIR")
    out_dir = args.out or job
    os.makedirs(out_dir, exist_ok=True)
    why = cfs_package_refusal(job)                                # B27: before the ingest (a wall package has no frame model)
    if why:
        sys.exit("DDM NOT EVALUATED -- " + why)
    print(">> ingest", job)
    nm = ingest.load_package(job, engine_dir)
    cfg = nm.cfg
    why = cfs_package_refusal(job, cfg)                           # B27: and with the executed cfg
    if why:
        sys.exit("DDM NOT EVALUATED -- " + why)
    from pushover import existing as EX                           # NL-R2-04 (warning only): new-building criteria
    EX.print_warning(EX.existing_structure(cfg=cfg), "the DDM (design by GMNIA)", EX.DDM_CRITERIA)
    from types import SimpleNamespace
    from pushover import hinge_models as HM
    why = HM.unsupported_system(SimpleNamespace(**{k: (cfg or {}).get(k) for k in ("system", "system_X", "system_Y")}), engine="ddm")
    if why:                                                       # NL-R2-L2: refuse up front, never crash in the model build
        sys.exit("DDM NOT EVALUATED -- " + why)
    stand = loads.stand_in_members(getattr(nm, "calc_package", None))
    if stand:                                                     # a GMNIA of a stand-in checks the stand-in, not the member
        sys.exit("DDM NOT EVALUATED -- the HR analysis model represents %s by an analysis stand-in section (%s); a GMNIA "
                 "of the stand-in does not check the members it replaces (they are designed by hand from its forces)"
                 % ("/".join(sorted({str(i) for i, _ in stand})), "; ".join(sorted({s for _, s in stand}))))
    print("   ", json.dumps(ingest.summary(nm), default=str)[:400])
    from . import portal_adapter as PA
    portal = PA.is_portal(cfg)
    cases = loads.steltic_combos(cfg, nm=nm)
    kept = loads.prune(cases, policy=args.combos, torsion=args.torsion, include_om0=args.om0)
    excluded = loads.excluded_cases(cases, include_om0=(args.om0 or args.combos == "all"))     # B13
    if args.only:
        kept = [c for c in kept if any(s in c[0] for s in args.only)]
    print(">> %d combinations from Steltic, %d selected%s" % (len(cases), len(kept), " [portal CFS-P]" if portal else ""))
    tnote = None if portal else loads.torsion_note(args.torsion)
    if tnote and any("rhoE" in c[0] for c in kept):
        print("   " + tnote)
    for x in excluded:
        print("   not swept: %s -- %s" % (x["label"][:70], x["reason"][:160]))
    wind_G = None if portal else loads.wind_gust_factors(cfg)     # the member design's roof-suction G, once per run
    if wind_G:
        print(">> roof suction of the (roof uplift) cases with the member design's MWFRS gust factor: %s (ASCE 7-22 26.11)"
              % ", ".join("G_%s = %.3f" % (d, g) for d, g in sorted(wind_G.items())))

    # CFS DDM Tier-2 fidelity gate (product rule 2) — portal entry hard-fail <2 unless --force
    if portal:
        from .cfs_fidelity import cfs_ddm_fidelity_gate
        fg = cfs_ddm_fidelity_gate(cfg, force=bool(args.force))
        print(">> CFS fidelity:", fg["message"])
        if not fg["ok"]:
            print("!! CFS DDM fidelity gate FAILED --", fg.get("error") or fg["message"])
            sys.exit(3)

    # HR DDM: rigid end offsets ON by default (Liu continuity); portal CFS: off
    if getattr(args, "rigid_end_offset", None) is not None:
        rigid_off = args.rigid_end_offset
    elif getattr(args, "no_rigid_end_offset", False):
        rigid_off = False
    else:
        rigid_off = (False if portal else 0.05)

    # transfer gate
    pz = None if portal else ({"mode": args.panel_zones, "material": args.pz_material} if args.panel_zones == "scissors" else None)
    if portal:
        gate = PA.transfer_gate_portal(nm, cfg, tol=args.gate_tol, nsub=tuple(args.nsub))
    else:
        cx = [c for c in cases if "EX+t+" in c[0] and c[1] > 1.0][0]
        latx = cx[4]
        laty = [c for c in cases if "EY+t+" in c[0] and c[1] > 1.0][0][4]
        # B14: the ANALYSED model (stubs, column bracing, X ties, panel zones as swept) + equilibrium within 0.5 %
        gate = transfer_gate.run(nm, cfg, latx, laty, tol=args.gate_tol, max_dense_gb=args.dense_eigen_gb, nsub=tuple(args.nsub),
                                 rigid_end_offset=rigid_off, panel_zones=pz, gravity=(cx[1], cx[2], cx[3]),
                                 pres=loads.present_sets(nm))
    if gate.get("features"):
        print("   gate model = the analysed model with: %s" % "; ".join(gate["features"]))
    for r in gate["rows"]:
        print("   gate %-36s steltic %.4f gmnia %.4f ratio %.3f %s" % (r["quantity"], r["steltic"], r["gmnia"], r["ratio"], "ok" if r["ok"] else "FAIL"))
    if gate.get("singular"):                          # NL-R2-23: a singular model is never analysed, --force or not
        print("!! transfer gate FAILED --", gate["hint"]); sys.exit(2)
    if not gate["ok"] and not args.force:
        print("!! transfer gate FAILED --", gate["hint"]); sys.exit(2)

    if getattr(args, "time_limit_lower_bound", False):            # timelimit: earlier treatment of a time-limited shortfall
        phi_s.TIME_LIMIT_VALUE_FINAL = False
    caps = {k: v for k, v in (("drift", args.lambda_cap_drift), ("strain", args.lambda_cap_strain)) if v}
    material_map = _material_map_arg(args)                        # B5: per-section nominal Fy (--params material_map)
    opts = dict(nsub=list(args.nsub), residual=args.residual, Fy=args.fy, hardening=args.hardening, fast=args.fast, nip=args.nip,
                bow=args.bow, psi=args.psi, dlam=args.dlam, max_steps=args.max_steps, time_limit=args.time_limit,
                rigid_end_offset=rigid_off, wind_G=wind_G, panel_zones=pz, lambda_caps=(caps or None),
                material_map=material_map)
    # task list: (combo, imperfection case)
    tasks = []
    for c in kept:
        for imp in imperfections.cases_for(c, gravity_dirs=args.gravity_dirs, psi=args.psi):
            tasks.append((job, engine_dir, c[0], imp, opts))
    print(">> %d GMNIA sweeps on %d worker(s)" % (len(tasks), args.workers), flush=True)
    results = []
    if args.workers > 1:
        with mp.get_context("spawn").Pool(args.workers) as pool:
            for r in pool.imap_unordered(_worker, tasks):
                results.append(r)
                print(_done_line(r), flush=True)
    else:
        for t in tasks:
            r = _worker(t); results.append(r)
            print(_done_line(r), flush=True)

    # NL-R2-11: a combination with a failed sweep is NOT EVALUATED (recorded with its reason), the rest carry on
    nev = not_evaluated(kept, results)
    nev_labels = {n["label"] for n in nev}
    # keep the governing imperfection case per combination
    by_label = {}
    for r in results:
        if r.get("failed") or r["label"] in nev_labels:
            continue
        if r["label"] not in by_label or r["res"]["lambda_u"] < by_label[r["label"]]["res"]["lambda_u"]:
            by_label[r["label"]] = r
    R = cfg.get("seis", {}).get("R")
    hss = any(m.section.upper().startswith("HSS") for m in nm.members if m.kind == "brace")
    rc = _rc(cfg, args.risk_category)
    print(">> Risk Category %s -> phi_s target-reliability rows (gravity beta_T %.2f, lateral %.2f)" % (rc, phi_s.BETA_TARGET["gravity"][rc], phi_s.BETA_TARGET["lateral"][rc]))
    runs = []
    for c in kept:
        r = by_label.get(c[0])
        if not r:
            continue
        summ = loads.combo_summary(c)
        gov_braces = bool(r["cls"]["buckled_braces"]) or (r["cls"]["mechanism"].startswith("brace"))
        mat = "CFS-P" if portal else "HR"
        ph = phi_s.choose(summ["kind"], phi_s.system_R(cfg, summ.get("lateral_dir")), r["cls"]["cls"], governed_by_braces=gov_braces, hss_braces=hss, material=mat, risk_category=rc)   # NL-R2-17
        runs.append(dict(combo=c, summary=summ, res=r["res"], cls=r["cls"], phi=ph,
                         check=phi_s.check(ph["phi_s"], r["res"]["lambda_u"], r["cls"]["cls"], lower_bound=_lower_bound(r["res"]), time_limited=phi_s.is_time_limited(r["res"])),   # NL-R2-27 / B22
                         imp=r["imp"], state=r["state"]))
    # member table from the governing strength combination per group
    member_table = []
    groups = sorted({(m.role, m.section) for m in nm.members})
    dcmap = {}
    for m in (nm.calc_package or {}).get("members", []):
        if "inputs" in m:
            dcmap[(m["inputs"].get("role"), m["inputs"].get("section", "").upper())] = m.get("DC")
        else:
            role = m.get("role") or m.get("member") or m.get("id")
            sec = (m.get("section") or "").upper()
            dcmap[(role, sec)] = m.get("DC")
    for role, sec in groups:
        best = None
        for r in runs:
            st = r["state"].get("%s|%s" % (role, sec))
            if st and (best is None or st["ratio"] > best[0]["ratio"]):
                best = (st, r["combo"][0])
        if best:
            st, lab = best
            member_table.append(dict(role=role, section=sec, n=st["n"], DC=dcmap.get((role, sec.upper())), combo=lab,
                                     ratio=round(st["ratio"], 2), yielded=st["yielded"], hinges=st["hinges"], buckled=st["buckled"]))

    # sensitivity on the governing strength combination
    sens = []
    if args.sensitivity and runs:
        strength = [r for r in runs if r["phi"]["phi_s"] is not None and r["check"][0] is not None]
        gov = min(strength, key=lambda r: r["phi"]["phi_s"] * r["res"]["lambda_u"]) if strength else runs[0]
        lab, ref = gov["combo"][0], gov["res"]["lambda_u"]
        variants = []
        o2 = dict(opts, residual="none"); variants.append(("no residual stress", dict(dir=gov["res"]["lateral"][0] or "X", psi=(gov["res"]["lateral"][1] or 1) * args.psi, bow_sign=gov["res"]["lateral"][1] or 1, tag="nom"), o2))
        o3 = dict(opts, bow=0.0); variants.append(("no member bow (L/1000 -> 0)", dict(dir=gov["res"]["lateral"][0] or "X", psi=(gov["res"]["lateral"][1] or 1) * args.psi, bow_sign=gov["res"]["lateral"][1] or 1, tag="nom"), o3))
        ldir, lsgn = gov["res"]["lateral"]
        if ldir:
            variants.append(("out-of-plumb AGAINST the lateral load", dict(dir=ldir, psi=-lsgn * args.psi, bow_sign=-lsgn, tag="opp"), opts))
        else:
            variants.append(("out-of-plumb -X", dict(dir="X", psi=-args.psi, bow_sign=-1, tag="-X"), opts))
        stasks = [(job, engine_dir, lab, imp, o) for _, imp, o in variants]
        sres = []
        if args.workers > 1:
            with mp.get_context("spawn").Pool(min(args.workers, len(stasks))) as pool:
                sres = list(pool.imap(_worker, stasks))
        else:
            sres = [_worker(t) for t in stasks]
        for (case, _, _), r in zip(variants, sres):
            if r.get("failed"):                                        # NL-R2-11
                sens.append(dict(case=case, combo=lab, lambda_u=None, ref=ref, mechanism="FAILED -- " + r["error"]))
                print("   sensitivity %-34s FAILED -- %s" % (case, r["error"][:90]), flush=True)
                continue
            sens.append(dict(case=case, combo=lab, lambda_u=round(r["res"]["lambda_u"], 3), ref=ref, mechanism=r["cls"]["mechanism"]))
            print("   sensitivity %-34s lambda_u %.3f (ref %.3f)" % (case, r["res"]["lambda_u"], ref), flush=True)

    # exports
    ok_results = [r for r in results if not r.get("failed")]
    opts_rep = dict(opts, nsub=tuple(opts["nsub"]), section_log=(ok_results[0]["section_log"] if ok_results else []), Fy=(args.fy or cfg.get("Fy", 50.0)),
                    gravity_dirs={"one": "+X only", "two": "+X and +Y", "all": "±X and ±Y"}[args.gravity_dirs], risk_category=rc, n_cases=len(cases),
                    torsion=args.torsion, torsion_note=tnote, excluded_cases=excluded, forced_gate=bool(args.force and not gate["ok"]))
    rep, block = _finish(job, out_dir, nm, cfg, gate, runs, sens, opts_rep, member_table, t0, not_evaluated=nev)
    for n in nev:
        print("!! NOT EVALUATED %-40s failed sweep(s) %s -- %s" % (n["label"][:40], ",".join(n["failed"]) or "-", "; ".join(n["reasons"])[:160]))
    print(">> DDM verdict: %s (%d combination(s) checked, %d NOT EVALUATED)" % (block["verdict"], len(runs), len(nev)))
    if not args.no_block:
        report_ddm.write_block(job, block)
    # model export (nominal, +X lean)
    try:
        g = GMNIAModel(nm, cfg, nsub=tuple(args.nsub), residual=args.residual, out_of_plumb=("X", args.psi), bow=args.bow, brace_bow=args.bow, fast=args.fast,
                       rigid_end_offset=rigid_off, panel_zones=pz, material_map=material_map)
        g.export_py(os.path.join(out_dir, "model_gmnia.py"), header="%s (out-of-plumb +X H/%d, L/%d bows, %s residual)" % (nm.name, round(1 / args.psi), round(1 / args.bow), args.residual))
    except Exception as ex:
        print("   model export skipped:", ex)
    print(">> report:", rep)
    _viewer(out_dir, nm, gate, runs)
    print(">> elapsed %.0f s" % (time.time() - t0))
    return rep


def _rc(cfg, override=None):
    return override or cfg.get("risk_category") or {1.5: "IV", 1.25: "III"}.get(float(cfg.get("seis", {}).get("Ie", 1.0) or 1.0), "II")


def _notes(runs, n_cases, opts=None):
    used = {r["phi"]["cls"] for r in runs if r["phi"]["cls"] in phi_s.TABLE}
    o = opts or {}
    comb = []
    if o.get("torsion_note"):
        comb.append(o["torsion_note"])
    if o.get("excluded_cases"):
        comb.append("%d capacity-limited case(s) not swept (%s): %s" % (len(o["excluded_cases"]), "; ".join(x["label"] for x in o["excluded_cases"][:4]) + (" ..." if len(o["excluded_cases"]) > 4 else ""), o["excluded_cases"][0]["reason"]))
    return [
        "Design check φ<sub>s</sub>·λ<sub>u</sub> ≥ 1.0 and modelling protocol: Zhang H., Shayan S., Rasmussen K.J.R., Ellingwood B.R., <i>System-based design of planar steel frames I &amp; II</i>, JCSR 123 (2016) 135–143, 154–161; Shayan, Rasmussen &amp; Zhang, JCSR 98 (2014) 167–177 (imperfections) and JCSR 101 (2014) 407–414 (residual stresses).",
        "φ<sub>s</sub> classes used: " + "; ".join("<b>%s</b> = %s at β<sub>T</sub> = %s [%s] — %s" % (k, ("%.2f" % v["phi"]) if v["phi"] is not None else "n/a", v["beta"], v["status"].upper(), v["desc"]) for k, v in phi_s.TABLE.items() if k in used) + ". Sources: " + "; ".join(phi_s.SOURCES[s] for s in sorted({src for k in used for src in phi_s.TABLE[k]["sources"]})) + ".",
        "US-code vehicle for design by inelastic analysis: AISC 360-22 Appendix 1 §1.3 (ductility limits §1.3.2; analysis requirements §1.3.3 — imperfections, residual stress / partial yielding, material). Retrieve the verbatim text through the Query file manager before citing clause numbers in a deliverable; this report does not quote the specification.",
        "Load combinations: ASCE 7-22 §2.3 set regenerated by Steltic <code>design_pipeline.combos(cfg)</code> — identical to the member design's cases (%d cases, %d analysed); every gravity combination (2.3.1 combinations 1a-3a, all roof branches Lr / S / R) is swept (B13)%s." % (n_cases, len(runs), (". " + ". ".join(comb)) if comb else ""),
        "Steltic package conventions decoded: node tag k·10⁵ + i·100 + j; column strong axis from geomTransf 1/2; beam major release = <code>-releasey</code>; masses on diaphragm masters. Older Steltic exports of <code>model_opensees.py</code> hold the probe build followed by the real build (geomTransf recorded only once); current ones hold the final build only — either way the parser reads the last build.",
    ]


def _finish(job, out_dir, nm, cfg, gate, runs, sens, opts_rep, member_table, t0, elapsed=None, not_evaluated=None):
    """ddm_report.html + ddm_analysis block + ddm_results.json from the assembled runs (shared by `run` and `report`).
    not_evaluated: NL-R2-11 combinations whose sweep failed (label, kind, failed, reasons, completed)."""
    nev = list(not_evaluated or [])
    rep = report_ddm.build(out_dir, nm, cfg, gate, runs, sens, opts_rep, member_table, _notes(runs, opts_rep.get("n_cases", len(runs)), opts_rep), not_evaluated=nev)
    block = report_ddm.ddm_block(nm, gate, runs, sens, opts_rep, member_table, not_evaluated=nev)
    opts_json = {k: v for k, v in opts_rep.items() if k != "section_log"}
    opts_json["section_log"] = [list(x) for x in opts_rep.get("section_log", [])]
    json.dump(dict(job=job, options=opts_json, gate=gate, runs=[dict(label=r["combo"][0], imp=r["imp"], kind=r["summary"]["kind"], lambda_u=r["res"]["lambda_u"],
                                                                   first_yield=r["res"]["first_yield"], phi=r["phi"], check=r["check"], cls=r["cls"], hist=r["res"]["hist"],
                                                                   steps=r["res"]["steps"], fails=r["res"].get("fails"), lam_at_1p25d=r["res"].get("lam_at_1p25d"),
                                                                   seconds=r["res"]["seconds"], log=r["res"]["log"], state=r["state"],
                                                                   snapshot=r["res"]["snapshot"], control=r["res"].get("control"), lateral=r["res"].get("lateral"),
                                                                   d_at_max=r["res"].get("d_at_max"), frames=r["res"].get("frames", []),
                                                                   termination=r["res"].get("termination"), bridges=r["res"].get("bridges"),
                                                                   roof_uplift=r["res"].get("roof_uplift"), lambda_u_peak=r["res"].get("lambda_u_peak"),
                                                                   lambda_cap=r["res"].get("lambda_cap")) for r in runs],
                   not_evaluated=nev, verdict=block["verdict"],
                   sensitivity=sens, member_table=member_table, elapsed_s=(elapsed if elapsed is not None else round(time.time() - t0))),
              open(os.path.join(out_dir, "ddm_results.json"), "w"), indent=1, default=str)
    return rep, block


def _runs_from_results(d):
    runs = []
    for r in d["runs"]:
        res = dict(lambda_u=r["lambda_u"], first_yield=r.get("first_yield"), hist=r["hist"], steps=r["steps"], fails=r.get("fails"), lam_at_1p25d=r.get("lam_at_1p25d"),
                   seconds=r["seconds"], snapshot=r.get("snapshot"), control=r.get("control"), lateral=r.get("lateral"), d_at_max=r.get("d_at_max"),
                   log=r.get("log", []), frames=r.get("frames", []), termination=r.get("termination"), bridges=r.get("bridges"),
                   roof_uplift=r.get("roof_uplift"), lambda_u_peak=r.get("lambda_u_peak"), lambda_cap=r.get("lambda_cap"))
        runs.append(dict(combo=(r["label"],), summary=dict(kind=r["kind"]), res=res, cls=r["cls"], phi=r["phi"], check=r["check"], imp=r["imp"], state=r["state"]))
    return runs


def report(args):
    from . import portal_adapter as PA
    """Rebuild ddm_report.html, the ddm_analysis block, ddm_results.json and the viewer from an existing ddm_results.json,
    re-applying the CURRENT phi_s policy (no re-analysis). Use after a phi_s.py update or to change the Risk Category row."""
    job = os.path.abspath(args.job_dir)
    engine_dir = args.steltic_engine or os.environ.get("STELTIC_ENGINE_DIR")
    out_dir = args.out or job
    why = cfs_package_refusal(job)                                # B27
    if why:
        sys.exit("DDM NOT EVALUATED -- " + why)
    nm = ingest.load_package(job, engine_dir)
    cfg = nm.cfg
    from pushover import existing as EX                           # NL-R2-04 (warning only): new-building criteria
    EX.print_warning(EX.existing_structure(cfg=cfg), "the DDM (design by GMNIA)", EX.DDM_CRITERIA)
    from types import SimpleNamespace
    from pushover import hinge_models as HM
    why = HM.unsupported_system(SimpleNamespace(**{k: (cfg or {}).get(k) for k in ("system", "system_X", "system_Y")}), engine="ddm") or cfs_package_refusal(job, cfg)
    if why:                                                       # NL-R2-L2: refuse up front, never crash in the model build
        sys.exit("DDM NOT EVALUATED -- " + why)
    d = json.load(open(os.path.join(out_dir, "ddm_results.json")))
    runs = _runs_from_results(d)
    R = cfg.get("seis", {}).get("R")
    hss = any(m.section.upper().startswith("HSS") for m in nm.members if m.kind == "brace")
    rc = _rc(cfg, args.risk_category or d.get("options", {}).get("risk_category"))
    print(">> Risk Category %s -> phi_s target-reliability rows (gravity beta_T %.2f, lateral %.2f)" % (rc, phi_s.BETA_TARGET["gravity"][rc], phi_s.BETA_TARGET["lateral"][rc]))
    for r in runs:
        gov_braces = bool(r["cls"]["buckled_braces"]) or (r["cls"]["mechanism"].startswith("brace"))
        mat = "CFS-P" if PA.is_portal(cfg) else "HR"
        r["phi"] = phi_s.choose(r["summary"]["kind"], phi_s.system_R(cfg, r["summary"].get("lateral_dir")), r["cls"]["cls"], governed_by_braces=gov_braces, hss_braces=hss, material=mat, risk_category=rc)   # NL-R2-17
        r["check"] = phi_s.check(r["phi"]["phi_s"], r["res"]["lambda_u"], r["cls"]["cls"], lower_bound=_lower_bound(r["res"]), time_limited=phi_s.is_time_limited(r["res"]))   # NL-R2-27 / B22
        print("   %-40s lambda_u %.3f  %-7s phi_s %s  -> %s%s" % (r["combo"][0][:40], r["res"]["lambda_u"], r["phi"]["cls"], r["phi"]["phi_s"], r["check"][1],
              ("  (phi_s*lambda_u %s)" % _AR.describe(r["check"][0])) if _AR.decimals() is not None and r["check"][0] is not None else ""))   # B29
    opts_rep = dict(d.get("options", {}))
    opts_rep["nsub"] = tuple(opts_rep.get("nsub", (2, 2, 4)))
    opts_rep["section_log"] = [tuple(x) for x in opts_rep.get("section_log", [])]
    if opts_rep.get("Fy") is None: opts_rep["Fy"] = cfg.get("Fy", 50.0)
    opts_rep.setdefault("gravity_dirs", "+X and +Y"); opts_rep["risk_category"] = rc
    opts_rep.setdefault("n_cases", len(loads.steltic_combos(cfg)))
    rep, block = _finish(job, out_dir, nm, cfg, d.get("gate", {}), runs, d.get("sensitivity", []), opts_rep, d.get("member_table", []), None, elapsed=d.get("elapsed_s"),
                         not_evaluated=d.get("not_evaluated", []))
    if not args.no_block:
        report_ddm.write_block(job, block)
    print(">> report:", rep)
    _viewer(out_dir, nm, d.get("gate", {}), runs)
    return rep


def _viewer(out_dir, nm, gate, runs):
    """ddm_viewer_3d.html (Steltic viewer bundle: Pushover / NLRHA / DDM share one core). Never hides the report."""
    try:
        from . import viewer3d
        print(">> viewer:", viewer3d.write(out_dir, nm, gate, runs))
    except Exception as ex:                                            # noqa: BLE001
        print("   viewer skipped:", ex)


def viewer(args):
    """Rebuild ddm_viewer_3d.html from ddm_results.json (no re-analysis)."""
    job = os.path.abspath(args.job_dir)
    engine_dir = args.steltic_engine or os.environ.get("STELTIC_ENGINE_DIR")
    out_dir = args.out or job
    nm = ingest.load_package(job, engine_dir)
    d = json.load(open(os.path.join(out_dir, "ddm_results.json")))
    _viewer(out_dir, nm, d.get("gate", {}), _runs_from_results(d))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="steltic_ddm")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="run the DDM on a Steltic job folder")
    r.add_argument("job_dir")
    r.add_argument("--out", default=None, help="output folder (default: the job folder)")
    r.add_argument("--steltic-engine", default=None, help="path to steltic/steel_engine (or set STELTIC_ENGINE_DIR)")
    r.add_argument("--combos", default="default", choices=["default", "all"])
    r.add_argument("--only", nargs="*", default=None, help="substrings of combination labels to run")
    r.add_argument("--torsion", default=loads.TORSION_DEFAULT, choices=["plus", "minus", "both"],
                   help="accidental-torsion signs of the rho*E cases (default both: ASCE 7-22 12.8.4.2.2 item 2, each way); "
                        "plus / minus run one sign only and the report says the set is reduced")
    r.add_argument("--om0", action="store_true", help="include the Omega0 [col] cases (the capacity-limited Ecl / OCBF V-beam "
                                                      "cases are never swept and are listed with the reason)")
    r.add_argument("--gravity-dirs", default="two", choices=["one", "two", "all"])
    r.add_argument("--nsub", nargs=3, type=int, default=[2, 2, 4], metavar=("COL", "BEAM", "BRACE"))
    r.add_argument("--nip", type=int, default=5)
    r.add_argument("--residual", default="lehigh", choices=["lehigh", "eccs", "none"])
    r.add_argument("--fy", type=float, default=None)
    r.add_argument("--hardening", type=float, default=0.002)
    r.add_argument("--bow", type=float, default=1 / 1000.0)
    r.add_argument("--psi", type=float, default=1 / 500.0)
    r.add_argument("--dlam", type=float, default=0.05)
    r.add_argument("--max-steps", type=int, default=250)
    r.add_argument("--time-limit", type=float, default=7200.0,
                   help="seconds per sweep (timelimit: default 7200, user decision 2026-12-11; per analysis, never per run). A sweep stopped at the "
                        "limit is scored on the lambda it reached (a shortfall is a FAIL); --time-limit-lower-bound restores NOT EVALUATED")
    r.add_argument("--time-limit-lower-bound", action="store_true", help="timelimit: treat a time-limited shortfall as NOT EVALUATED (earlier builds)")
    r.add_argument("--workers", type=int, default=max(1, min(4, (os.cpu_count() or 2))))
    r.add_argument("--fast", action="store_true", help="dispBeamColumn instead of forceBeamColumn")
    r.add_argument("--sensitivity", action="store_true")
    r.add_argument("--gate-tol", type=float, default=0.05)
    r.add_argument("--dense-eigen-gb", type=float, default=None,
                   help="memory limit (GB) for the dense eigen fallback of the transfer gate when ARPACK fails "
                        "(default env STELTIC_DDM_DENSE_EIGEN_GB or 2.0); above it the gate fails: singular stiffness")
    r.add_argument("--risk-category", default=None, choices=["I", "II", "III", "IV"], help="ASCE 7 Risk Category (default: from cfg / Ie)")
    r.add_argument("--force", action="store_true", help="continue even if the transfer / CFS fidelity gate fails")
    r.add_argument("--rigid-end-offset", type=float, default=None, metavar="FRAC",
                   help="HR DDM: rigid beam end offset fraction of L (default 0.05 for HR; off for CFS portal)")
    r.add_argument("--no-rigid-end-offset", action="store_true", help="disable rigid end offsets (Liu continuity stubs)")
    r.add_argument("--no-block", action="store_true", help="do not write ddm_analysis into calc_package.json")
    r.add_argument("--panel-zones", default="scissors", choices=["rigid", "scissors"],
                   help="B21/B14: scissors panel-zone springs at moment-connected joints from the HR doubler data -- the "
                        "default (user default decision 2026-12-11: moment frames = 0.05 L stubs + scissors panel zones, "
                        "gate tolerance 5 %%); rigid = joints rigid at the centreline (earlier builds). Braced frames with "
                        "pinned beams have no moment joint, so no spring is built there")
    r.add_argument("--pz-material", default="elastic", choices=["elastic", "hysteretic"],
                   help="panel-zone spring with --panel-zones scissors: elastic (K = G tp dc db) or the Gupta-Krawinkler "
                        "trilinear with the nominal Fy")
    r.add_argument("--lambda-cap-drift", type=float, default=None, metavar="RATIO",
                   help="B22 option: lambda_u = the load factor where the largest storey drift ratio first reaches RATIO "
                        "(e.g. 0.04), if before the peak; the peak is reported beside it (default off)")
    r.add_argument("--lambda-cap-strain", type=float, default=None, metavar="STRAIN",
                   help="B22 option: lambda_u = the load factor where the largest fibre strain estimate first reaches STRAIN "
                        "(e.g. 0.05), if before the peak; the peak is reported beside it (default off)")
    r.add_argument("--params", default=None, help="job hinge-parameter file: only its material_map is read (per-section "
                                                  "nominal Fy, B5); the grades the HR package records apply without it")
    v = sub.add_parser("viewer", help="rebuild ddm_viewer_3d.html from ddm_results.json")
    v.add_argument("job_dir"); v.add_argument("--out", default=None); v.add_argument("--steltic-engine", default=None)
    p = sub.add_parser("report", help="rebuild ddm_report.html, the ddm_analysis block and the viewer from ddm_results.json with the current phi_s policy (no re-analysis)")
    p.add_argument("job_dir"); p.add_argument("--out", default=None); p.add_argument("--steltic-engine", default=None)
    p.add_argument("--risk-category", default=None, choices=["I", "II", "III", "IV"]); p.add_argument("--no-block", action="store_true")
    s = sub.add_parser("selftest", help="column-curve regression + small frame")
    for sp in (r, p):
        _AR.add_argument(sp)                                     # B29 (default: 2 decimals; none = unrounded)
    a = ap.parse_args(argv)
    _AR.set_decimals(getattr(a, "acceptance_decimals", None))
    if a.cmd in ("run", "report"):
        print(">> phi_s*lambda_u >= 1: " + _AR.basis())
    if a.cmd == "run":
        return run(a)
    if a.cmd == "report":
        return report(a)
    if a.cmd == "viewer":
        return viewer(a)
    if a.cmd == "selftest":
        from .selftest import main as st
        return st()
    ap.print_help()


if __name__ == "__main__":
    main()
