"""torsion.py -- accidental torsion for the NSP (scope item B8).

ASCE 41-23 7.2.4.2.3 (grounded: plan nlfix-nsp-001, retry q18r1, pdf 109):
  * item 2: the torsional amplification multiplier eta = delta_max / delta_avg of each level x, computed for the applied
    forces, by a linear or a nonlinear analysis;
  * item 3 (NSP, three-dimensional model): accidental torsion SHALL be considered by (a) modal load patterns with the
    centre of mass shifted 5 % of the horizontal dimension perpendicular to the push, or (b) multiplying the target
    displacement at the centre of mass by the ratio of eta with actual + accidental torsion (5 %, the sign giving the
    larger eta) to eta with actual torsion only;
  * the accidental torsion shall not reduce the demands (ratio >= 1);
  * item 7: it is PERMITTED to exclude it when the structure has no torsional strength irregularity (7.3.1.1.4) in both
    directions and the accidental moment is < 25 % of the actual one or eta incl. accidental torsion < 1.2 at every
    level -- a user decision here (nsp.accidental_torsion = "off"), because the torsional strength irregularity is a
    DCR test (7.3.1.1.4, grounded nlfix-nsp-002 q05) that this tool does not run.

Implemented: method (b), default ON (nsp.accidental_torsion = "amplify"). eta comes from a LINEAR static analysis of
the replayed elastic design model (nonlinear_model.build_elastic) under the push's own level forces at the level
centres of mass (actual torsion), then with a torsional moment F_k x 0.05 B_k added at each level, both signs (B_k = plan
dimension of level k perpendicular to the push, from the diaphragm node extents). delta_avg = the mean of the extreme
displacements of the level (the two edges), delta_max = the larger. The amplification applied is the largest ratio over
the levels (conservative; the roof ratio is reported beside it). Method (a), mass-offset pushes, is not implemented.
"""
from __future__ import annotations

ECC = 0.05
MODES = ("amplify", "off")


def mode(prm) -> str:
    m = str(((prm or {}).get("nsp") or {}).get("accidental_torsion", "amplify")).strip().lower()
    if m not in MODES:
        raise ValueError("nsp.accidental_torsion must be one of %s, not %r" % (MODES, m))
    return m


def _eta(lv, dof, nodes_disp):
    rows = []
    for k, z, master, slaves in lv:
        d = [nodes_disp[n] for n in [master] + list(slaves) if n in nodes_disp]
        if not d:
            continue
        dmax, dmin = max(d), min(d)
        avg = 0.5 * (dmax + dmin)
        rows.append(dict(level=k, z_in=z, d_max=dmax, d_min=dmin, d_avg=avg, eta=(dmax / avg) if avg > 0 else None))
    return rows


def eta_analysis(pkg, axis, F):
    """Linear eta for a push along `axis` with level forces F {k: force} (any scale; linear). Returns
    dict(levels=[...], ratio_max, ratio_roof, eta_max_with_accidental, sign) -- wipes the OpenSees domain."""
    import openseespy.opensees as ops
    from . import nonlinear_model as NM
    lv = NM.levels(pkg)
    dof = 1 if axis == "X" else 2
    perp = 1 if axis == "X" else 0                               # coordinate index across the push
    res = {}
    for case, sgn in (("actual", 0.0), ("+5%", 1.0), ("-5%", -1.0)):
        NM.build_elastic(pkg)
        ops.timeSeries("Linear", 901); ops.pattern("Plain", 901, 901)
        for k, z, master, slaves in lv:
            lm = NM.level_mass(pkg, master, slaves)
            node = lm["node"]
            f = [0.0] * 6; f[dof - 1] = float(F.get(k, 0.0))
            ops.load(node, *f)
            if sgn:
                xs = [pkg.model.nodes[n][perp] for n in [master] + list(slaves)]
                B = max(xs) - min(xs)
                mz = [0.0] * 6
                # a force along X shifted by +e in Y gives a moment -F e about Z; along Y shifted +e in X gives +F e
                mz[5] = (-1.0 if axis == "X" else 1.0) * sgn * float(F.get(k, 0.0)) * ECC * B
                ops.load(master, *mz)
        ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("UmfPack")
        ops.test("NormDispIncr", 1e-10, 10, 0); ops.algorithm("Linear"); ops.integrator("LoadControl", 1.0)
        ops.analysis("Static")
        if ops.analyze(1) != 0:
            ops.wipe()
            raise RuntimeError("linear eta analysis failed (%s)" % case)
        disp = {}
        for k, z, master, slaves in lv:
            for n in [master] + list(slaves):
                disp[n] = ops.nodeDisp(n, dof)
        res[case] = _eta(lv, dof, disp)
        ops.wipe()
    levels_out, ratios = [], []
    for a, p, m in zip(res["actual"], res["+5%"], res["-5%"]):
        e0 = a["eta"]
        cands = [(x["eta"], s) for x, s in ((p, "+5%"), (m, "-5%")) if x["eta"] is not None]
        if e0 is None or not cands:
            levels_out.append(dict(level=a["level"], z_in=a["z_in"], eta_actual=e0, eta_accidental=None, ratio=None))
            continue
        ea, s = max(cands)
        r = max(1.0, ea / e0)                                   # never reduce the demand
        ratios.append(r)
        levels_out.append(dict(level=a["level"], z_in=a["z_in"], eta_actual=e0, eta_accidental=ea, sign=s, ratio=r))
    if not ratios:
        return dict(status="not_evaluated", reason="no level with a positive average displacement", levels=levels_out, ratio=1.0)
    roof = next((x["ratio"] for x in reversed(levels_out) if x.get("ratio")), 1.0)
    eta_max = max((x["eta_accidental"] or 0.0) for x in levels_out)
    return dict(status="evaluated", levels=levels_out, ratio=max(ratios), ratio_roof=roof, eta_max_with_accidental=eta_max,
                eta_below_1_2_everywhere=bool(eta_max < 1.2), eccentricity=ECC,
                method="ASCE 41-23 7.2.4.2.3 item 3(b): target x eta(actual+accidental 5%) / eta(actual), linear elastic "
                       "model, push level forces at the centres of mass; largest ratio over the levels")


def for_run(pkg, prm, run):
    """The torsion record for one push (run dict from nonlinear_model.pushover). Never raises: a failure is reported
    as not evaluated and the target is NOT amplified (said in the report)."""
    md = mode(prm)
    if md == "off":
        return dict(status="off", ratio=1.0,
                    reason="nsp.accidental_torsion = off (USER DECISION: ASCE 41-23 7.2.4.2.3 item 7 exclusion claimed -- "
                           "no torsional strength irregularity per 7.3.1.1.4 in both directions and accidental moment < 25% "
                           "of actual or eta < 1.2 at every level)")
    if len(pkg.model.diaphragms or []) == 0:
        return dict(status="not_evaluated", ratio=1.0, reason="no rigid diaphragm in the model (eta undefined)")
    try:
        axis = run.get("axis") or str(run["direction"])[:1]
        return eta_analysis(pkg, axis, (run.get("pattern") or {}).get("F") or {})
    except Exception as ex:                                      # noqa: BLE001
        return dict(status="not_evaluated", ratio=1.0, reason="eta analysis failed: %s" % str(ex)[:160])
