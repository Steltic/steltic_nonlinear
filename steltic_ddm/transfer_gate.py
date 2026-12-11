"""
transfer_gate.py -- prove the GMNIA rebuild IS the Steltic building before anything nonlinear runs.

Compares, elastic vs elastic (tolerance `tol`, default 5 %):
  * the first three periods (Steltic replay model with its recorded masses vs. the GMNIA model with elastic fibre
    sections, no imperfections, same masses)
  * the roof displacement under the lateral loads of the FIRST (1.2+0.2SDS)D+rhoEX+t+ and (1.2+0.2SDS)D+rhoEY+t+
    combinations of design_pipeline.combos (A19): the rho-scaled ELF story forces at the centre of mass WITH the
    accidental-torsion moment and, where the HR design applies the 100/30 rule, the 30 % orthogonal companion -- not a
    bare ELF pattern.
B14: the GMNIA model compared is the ANALYSED model -- the elastic build of the sweep model with its rigid end stubs,
column bracing, X-brace crossing ties, HR gravity load-path geometry, link shear springs at Ks and panel zones
(GMNIAModel(as_sweep=True)). When those features exist, the plain transfer rebuild (none of them) is compared as well,
so a failure can be traced to the decoding or to a modelling feature; both must pass.
Equilibrium (B14, docs/DDM_AGENT_SCOPE.md 5.6: 0.5 %): on the analysed model, the support reactions must equal the
applied load within `eq_tol` -- horizontally for both lateral patterns (each non-zero component), vertically for the
gravity of the same combination. Load that leaks into an auxiliary restraint (deck-brace nodes, master fixities, column
twist braces) shows as a shortfall.
A mismatch beyond `tol` blocks the run and names the likely cause (orientation, release decoding, diaphragm membership,
section mapping, a modelling feature). Fibre W-sections ignore fillets, so a 1-3 % softer GMNIA model is expected and
reported, not flagged.
"""
import math, os, re
import openseespy.opensees as ops
from .model_gmnia import GMNIAModel

# NL-R2-23: the dense -fullGenLapack fallback needs ~3 n^2 doubles; on a 12k-DOF building that is several GB and
# hours (Ex12: OOM-killed at 6 GB after 1.5 h). Above this limit the fallback is refused and the gate fails.
DENSE_EIGEN_MAX_GB = 2.0
DENSE_EIGEN_ENV = "STELTIC_DDM_DENSE_EIGEN_GB"


class SingularModelError(RuntimeError):
    """ARPACK could not start (singular stiffness) and the dense eigen fallback is too large to attempt."""


def dense_eigen_gb(ndof):
    """Memory estimate of a dense generalized eigen solve: K, M and the work/eigenvector arrays ~ 3 n^2 doubles."""
    return 3.0 * 8.0 * float(ndof) ** 2 / 1e9


def _dense_limit_gb(max_dense_gb=None):
    if max_dense_gb is not None:
        return float(max_dense_gb)
    try:
        return float(os.environ.get(DENSE_EIGEN_ENV) or DENSE_EIGEN_MAX_GB)
    except ValueError:
        return DENSE_EIGEN_MAX_GB


def _system_size():
    try:
        return int(ops.systemSize())
    except Exception:
        return 6 * len(ops.getNodeTags())


def _unconnected_nodes(limit=6):
    """Free nodes that no element connects (diaphragm masters / CoM nodes are constraint-only and are skipped)."""
    used = set()
    for e in ops.getEleTags():
        used.update(ops.eleNodes(e))
    out = []
    for t in ops.getNodeTags():
        if t in used or t % 100000 in (99999, 99998):
            continue
        try:
            if all(ops.nodeDOFs(t)[q] < 0 for q in range(6)):          # fully restrained: harmless
                continue
        except Exception:
            pass
        out.append(t)
        if len(out) >= limit:
            break
    return out


def _replay(path):
    """Execute the recorded ops.* lines. Steltic's export contains the probe build followed by the real
    build, and geomTransf is only recorded in the first one -- so the transforms are re-issued after
    every ops.model(...) line (the standalone file itself fails at its first element for this reason)."""
    ops.wipe()
    ns = {"ops": ops, "math": math}
    transf = []
    for line in open(path):
        s = line.strip()
        if not s.startswith("ops.") or s.startswith(("ops.eigen", "ops.getNodeTags", "ops.getEleTags")):
            continue
        if s.startswith("ops.geomTransf"):
            transf.append(s)
        exec(s, ns)
        if s.startswith("ops.model("):
            for t in transf:
                exec(t, ns)


def _periods(n=3, max_dense_gb=None, which="model"):
    ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("UmfPack")
    try:
        w2 = ops.eigen("-genBandArpack", n)
        if not w2 or len(w2) < n:
            raise RuntimeError("ARPACK returned %d of %d eigenvalues" % (len(w2 or []), n))
    except Exception as ex:
        # NL-R2-23: ARPACK fails ("starting vector is zero") when K is singular -- a model defect, not a solver issue.
        # The dense fallback is only attempted when it is small enough; otherwise the gate fails with the reason.
        ndof = _system_size()
        gb, lim = dense_eigen_gb(ndof), _dense_limit_gb(max_dense_gb)
        if gb > lim:
            free = _unconnected_nodes()
            raise SingularModelError(
                "%s: stiffness matrix singular -- ARPACK eigen solve failed (%s); the dense -fullGenLapack fallback would "
                "need ~%.1f GB for %d DOF (limit %.1f GB, param max_dense_gb / env %s) and is refused. Check the model, "
                "e.g. unconnected nodes%s, a lost rigid-diaphragm membership or a missing restraint."
                % (which, str(ex).strip() or type(ex).__name__, gb, ndof, lim, DENSE_EIGEN_ENV,
                   (" (%s)" % ", ".join(str(t) for t in free)) if free else ""))
        print("   note %s: ARPACK eigen failed (%s) -- dense -fullGenLapack fallback, %d DOF (~%.2f GB); a singular "
              "stiffness usually means a model defect" % (which, str(ex).strip() or type(ex).__name__, ndof, gb), flush=True)
        w2 = ops.eigen("-fullGenLapack", n)
    return [2 * math.pi / math.sqrt(max(w, 1e-12)) for w in w2]


EQ_TOL = 0.005    # B14: support reactions = applied load within 0.5 % (docs/DDM_AGENT_SCOPE.md 5.6)


def support_nodes(nm):
    """B14: the building's supports -- the nodes fixed in model_opensees.py (diaphragm masters, which are restrained only
    out of plane, excluded)."""
    return {t: fl for t, fl in nm.fixes.items() if t % 100000 != 99999}


def reaction_sums(supports):
    """Sum of the support reactions (Rx, Ry, Rz) over the fixed DOFs of `supports` after ops.reactions()."""
    ops.reactions()
    out = [0.0, 0.0, 0.0]
    for t, fl in supports.items():
        try:
            r = ops.nodeReaction(t)
        except Exception:                                 # noqa: BLE001 -- node not in the model
            continue
        for q in range(3):
            if len(fl) > q and fl[q]:
                out[q] += r[q]
    return out


def _static_solve():
    """One load step solved TO EQUILIBRIUM (B14): the GMNIA elements are Corotational (geometrically nonlinear), so a single
    'Linear' step leaves an out-of-balance residual that would show up as a reaction shortfall; Newton on the relative
    unbalance removes it (the linear Steltic replay converges in one iteration). -> 0 if converged."""
    ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("UmfPack")
    ops.algorithm("Newton"); ops.integrator("LoadControl", 1.0); ops.analysis("Static")
    ok = -1
    for test, tol in (("RelativeNormUnbalance", 1e-6), ("NormDispIncr", 1e-12)):     # the stiff pin / stub penalty
        ops.test(test, tol, 50, 0)                                                   # springs limit the round-off floor
        ok = ops.analyze(1)
        if ok == 0:
            break
    return ok


def _lateral_disp(masters, lat, dirn, supports=None):
    ops.wipe_analysis() if hasattr(ops, "wipe_analysis") else ops.wipeAnalysis()
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1)
    for k, (fx, fy, mz) in lat.items():
        ops.load(k * 100000 + 99999, fx, fy, 0.0, 0.0, 0.0, mz)
    ok = _static_solve()
    d = ops.nodeDisp(masters[-1], 1 if dirn == "X" else 2)
    R = reaction_sums(supports) if (supports is not None and ok == 0) else None
    ops.remove("loadPattern", 1)
    return ok, d, R


def _eq_row(name, applied, reaction, eq_tol):
    """B14 equilibrium row: steltic = applied load (kip), gmnia = support reaction sum (kip, sign-reversed)."""
    r = (-reaction / applied) if abs(applied) > 1e-12 else float("nan")
    return dict(quantity=name, steltic=applied, gmnia=-reaction, ratio=r, ok=bool(r == r and abs(r - 1) <= eq_tol), tol=eq_tol,
                kind="equilibrium")


def lateral_eq_rows(tag, lat, R, eq_tol):
    """Horizontal equilibrium rows of one lateral pattern: each component with a non-negligible applied resultant."""
    F = [sum(v[0] for v in lat.values()), sum(v[1] for v in lat.values())]
    big = max(abs(F[0]), abs(F[1]))
    rows = []
    for q, ax in ((0, "x"), (1, "y")):
        if big > 0 and abs(F[q]) > 1e-6 * big:
            if R is None:
                rows.append(dict(quantity="equilibrium %s pattern: sum R%s = -sum F%s (kip)" % (tag, ax, ax), steltic=F[q],
                                 gmnia=float("nan"), ratio=float("nan"), ok=False, tol=eq_tol, kind="equilibrium"))
            else:
                rows.append(_eq_row("equilibrium %s pattern: sum R%s = -sum F%s (kip)" % (tag, ax, ax), F[q], R[q], eq_tol))
    return rows


def gravity_eq_row(g, gravity, pres, supports, eq_tol):
    """Vertical equilibrium of the analysed model under the gravity of the gate combination (B14)."""
    fD, fL, fLr = gravity
    g.build(); g.prepare()
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1)
    W = g.apply_gravity(fD, fL, fLr, pres)
    name = "equilibrium gravity %.2fD+%.2fL+%.2fLr: sum Rz = W (kip)" % (float(fD), float(fL), float(fLr))
    if _static_solve() != 0 or not W:
        return dict(quantity=name, steltic=float(W or 0.0), gmnia=float("nan"), ratio=float("nan"), ok=False, tol=eq_tol,
                    kind="equilibrium")
    R = reaction_sums(supports)
    return _eq_row(name, -float(W), R[2], eq_tol)        # gravity acts downward: applied -W, reaction +W


def run(nm, cfg, lat_x, lat_y, tol=0.05, nsub=(2, 2, 2), max_dense_gb=None, rigid_end_offset=False, panel_zones=None,
        gravity=None, pres=None, eq_tol=EQ_TOL):
    """lat_x / lat_y: {level: (fx, fy, mz)} lateral loads of the gate combinations (A19: the first rho*EX t+ / EY t+
    cases, accidental torsion and the 30 % companion included).
    rigid_end_offset / panel_zones: the sweep's settings (B14: the analysed model is built with them).
    gravity: (fD, fL, fLr) of the gate combination for the vertical equilibrium row (None: no gravity row);
    pres: loads.present_sets(nm) for the legacy tributary gravity.
    max_dense_gb: memory limit for the dense eigen fallback (default env STELTIC_DDM_DENSE_EIGEN_GB or 2 GB)."""
    replay = nm.job_dir + "/model_opensees.py"
    masters = sorted(t for t in nm.nodes if t % 100000 == 99999)
    supports = support_nodes(nm)
    common = dict(nsub=nsub, elastic=True, residual="none", out_of_plumb=(None, 0.0), bow=0.0, brace_bow=0.0)
    ga = GMNIAModel(nm, cfg, rigid_end_offset=rigid_end_offset, panel_zones=panel_zones, as_sweep=True, **common)
    gt = GMNIAModel(nm, cfg, **common)
    feats = []
    try:
        # --- Steltic elastic model
        _replay(replay)
        T_ref = _periods(3, max_dense_gb, "Steltic replay model")
        # --- the analysed GMNIA model (sweep features), elastic
        ga.build(with_mass=True)
        feats = ga.sweep_features()
        T_new = _periods(3, max_dense_gb, "GMNIA analysed model")
        T_tr = None
        if feats:                                    # --- the plain transfer rebuild (diagnostic, must pass too)
            gt.build(with_mass=True)
            T_tr = _periods(3, max_dense_gb, "GMNIA transfer rebuild")
    except SingularModelError as ex:                 # NL-R2-23: fail the gate with the reason instead of thrashing
        return dict(ok=False, rows=[], tol=tol, eq_tol=eq_tol, hint=str(ex), singular=True, elements_steltic=len(nm.members),
                    elements_gmnia=len(ga.elems), features=feats, model="analysed (as swept)")
    _replay(replay); okx, dx_ref, _ = _lateral_disp(masters, lat_x, "X")
    _replay(replay); oky, dy_ref, _ = _lateral_disp(masters, lat_y, "Y")
    ga.build(); _, dx_new, Rx = _lateral_disp(masters, lat_x, "X", supports)
    ga.build(); _, dy_new, Ry = _lateral_disp(masters, lat_y, "Y", supports)
    rows = []
    def cmp(name, a, b, kind):
        r = b / a if abs(a) > 1e-12 else float("nan")
        rows.append(dict(quantity=name, steltic=a, gmnia=b, ratio=r, ok=bool(r == r and abs(r - 1) <= tol), tol=tol, kind=kind))
    for i, (a, b) in enumerate(zip(T_ref, T_new)):
        cmp("T%d (s)" % (i + 1), a, b, "analysed")
    cmp("roof disp X under the rhoEX t+ gate loads (in)", dx_ref, dx_new, "analysed")
    cmp("roof disp Y under the rhoEY t+ gate loads (in)", dy_ref, dy_new, "analysed")
    if feats:
        gt.build(); _, dx_t, _ = _lateral_disp(masters, lat_x, "X")
        gt.build(); _, dy_t, _ = _lateral_disp(masters, lat_y, "Y")
        pre = "transfer rebuild (without the sweep features): "
        for i, (a, b) in enumerate(zip(T_ref, T_tr)):
            cmp(pre + "T%d (s)" % (i + 1), a, b, "transfer")
        cmp(pre + "roof disp X (in)", dx_ref, dx_t, "transfer")
        cmp(pre + "roof disp Y (in)", dy_ref, dy_t, "transfer")
    rows += lateral_eq_rows("rhoEX t+", lat_x, Rx, eq_tol)
    rows += lateral_eq_rows("rhoEY t+", lat_y, Ry, eq_tol)
    if gravity is not None:
        try:
            rows.append(gravity_eq_row(ga, gravity, pres or {}, supports, eq_tol))
        except Exception as ex:                      # noqa: BLE001 -- a gravity build failure fails the gate, never silent
            rows.append(dict(quantity="equilibrium gravity: %s: %s" % (type(ex).__name__, ex), steltic=float("nan"),
                             gmnia=float("nan"), ratio=float("nan"), ok=False, tol=eq_tol, kind="equilibrium"))
    ok = all(r["ok"] for r in rows)
    hint = None
    if not ok:
        bad = [r for r in rows if not r["ok"]]
        eq_bad = [r for r in bad if r["kind"] == "equilibrium"]
        an_bad = [r for r in bad if r["kind"] == "analysed"]
        tr_bad = [r for r in bad if r["kind"] == "transfer"]
        if eq_bad:
            hint = ("equilibrium FAILED (%s): the support reactions do not balance the applied load within %.1f %% -- load is "
                    "lost into an auxiliary restraint (deck-brace / master / column-brace fixity) or applied to a node outside "
                    "the structure" % ("; ".join(r["quantity"] for r in eq_bad), 100 * eq_tol))
        elif an_bad and feats and not tr_bad:
            worst = max(an_bad, key=lambda r: abs(r["ratio"] - 1))
            hint = ("the transfer rebuild matches the Steltic model, but the ANALYSED model differs by %+.1f %% (%s) because of "
                    "its modelling features: %s. The sweep model is not the design model within %.0f %%. Options: rigid end "
                    "stubs stiffen the frame -- --no-rigid-end-offset removes them; the default scissors panel zones add the "
                    "panel-zone flexibility they leave out (--panel-zones rigid removes them); --force accepts the difference "
                    "(disclosed in the report). The choice is the engineer's" % (100 * (worst["ratio"] - 1), worst["quantity"], "; ".join(feats), 100 * tol))
        else:
            worst = max(an_bad + tr_bad, key=lambda r: abs(r["ratio"] - 1))
            if "disp" in worst["quantity"] and worst["ratio"] > 1.3:
                hint = "GMNIA model much softer in that direction: check column strong_dir decoding (transf 1/2) or a lost brace pin/diaphragm membership"
            elif worst["ratio"] < 0.8:
                hint = "GMNIA model stiffer: a beam release was not decoded (relz -> -releasey) or a pin has no released DOF"
            else:
                hint = "check section-label mapping (member_schedule.csv) and node/element ordering"
    return dict(ok=ok, rows=rows, tol=tol, eq_tol=eq_tol, hint=hint, elements_steltic=len(nm.members), elements_gmnia=len(ga.elems),
                features=feats, model="analysed (as swept)")
