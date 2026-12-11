"""Scope fix, area ddm (2026-12): B14 transfer gate on the analysed model + equilibrium, B21 optional scissors panel
zones, B22 optional deformation cap on lambda_u. Tiny synthetic model only: one storey, one bay each way, four W14X90
columns (fixed), four moment-connected W18X35 beams, a rigid diaphragm. The "Steltic" replay file is the recorded
elastic GMNIA transfer rebuild of that frame, so the plain rebuild matches it exactly and every difference of the
analysed model comes from its modelling features.
"""
import math, os, sys
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

H, S = 144.0, 300.0
MASTER = 199999
LAT_X = {1: (20.0, 0.0, 30.0)}                 # with a torsion moment, as the gate combinations carry
LAT_Y = {1: (6.0, 20.0, -30.0)}                # with a 30 % companion


def _frame(job_dir="."):
    from steltic_ddm.ingest import NeutralModel, Member, _assign_roles
    nm = NeutralModel(job_dir=job_dir, name="t")
    for k in (0, 1):
        for i in (1, 2):
            for j in (1, 2):
                t = k * 100000 + i * 100 + j
                nm.nodes[t] = ((i - 1) * S, (j - 1) * S, k * H)
                if k == 0:
                    nm.fixes[t] = (1, 1, 1, 1, 1, 1)
    nm.nodes[MASTER] = (S / 2, S / 2, H)
    nm.diaphragms[MASTER] = [100101, 100102, 100201, 100202]
    nm.masses[MASTER] = (0.5, 0.5, 0.0, 0.0, 0.0, 0.5 * (S * S) / 6.0)
    tg = 1
    for i in (1, 2):
        for j in (1, 2):
            nm.members.append(Member(tg, "col", "W14X90", i * 100 + j, 100000 + i * 100 + j, transf=1 + (i + j) % 2, dirn="Z")); tg += 1
    for j in (1, 2):
        nm.members.append(Member(tg, "beam", "W18X35", 100100 + j, 100200 + j, transf=3, dirn="X")); tg += 1
    for i in (1, 2):
        nm.members.append(Member(tg, "beam", "W18X35", 100000 + i * 100 + 1, 100000 + i * 100 + 2, transf=3, dirn="Y")); tg += 1
    nm.levels = [0.0, H]
    _assign_roles(nm)
    cfg = dict(heights=[H], NX=1, NY=1, SX=S, SY=S, D_floor=80.0, D_roof=30.0, L_floor=50.0, snow=20.0, Fy=50.0)
    nm.cfg = cfg
    return nm, cfg


def _write_replay(nm, cfg, path):
    """Record the elastic transfer rebuild (with masses) as a model_opensees.py-style replay file."""
    import openseespy.opensees as ops
    from steltic_ddm.model_gmnia import GMNIAModel
    g = GMNIAModel(nm, cfg, nsub=(2, 2, 4), elastic=True, residual="none", out_of_plumb=(None, 0.0), bow=0.0, brace_bow=0.0)
    rec, funcs = [], ["wipe", "model", "node", "fix", "mass", "geomTransf", "uniaxialMaterial", "section", "fiber",
                      "beamIntegration", "element", "rigidDiaphragm"]
    orig = {f: getattr(ops, f) for f in funcs}
    def shim(fn, real):
        def w(*a):
            rec.append((fn, a)); return real(*a)
        return w
    for f, real in orig.items():
        setattr(ops, f, shim(f, real))
    try:
        g.build(with_mass=True)
    finally:
        for f, real in orig.items():
            setattr(ops, f, real)
    with open(path, "w") as fh:
        fh.write("import openseespy.opensees as ops\n")
        for fn, a in rec:
            fh.write("ops.%s(%s)\n" % (fn, ", ".join(repr(x) for x in a)))


@pytest.fixture
def job(tmp_path):
    nm, cfg = _frame(str(tmp_path))
    _write_replay(nm, cfg, os.path.join(str(tmp_path), "model_opensees.py"))
    return nm, cfg


def _rows(g, kind):
    return [r for r in g["rows"] if r.get("kind") == kind]


# ------------------------------------------------------------------------------------------------------------- B14
def test_b14_plain_model_gate_and_equilibrium(job):
    """No sweep feature: the analysed model IS the transfer rebuild (no duplicate rows); reactions = applied load."""
    from steltic_ddm import transfer_gate as TG, loads
    nm, cfg = job
    g = TG.run(nm, cfg, LAT_X, LAT_Y, nsub=(2, 2, 4), rigid_end_offset=False, gravity=(1.2, 1.6, 0.5), pres=loads.present_sets(nm))
    assert g["model"] == "analysed (as swept)" and g["features"] == [] and not _rows(g, "transfer")
    assert g["ok"], g
    for r in _rows(g, "analysed"):
        assert abs(r["ratio"] - 1) < 1e-6, r                       # the replay is this very rebuild
    eq = _rows(g, "equilibrium")
    # X pattern: Fx only; Y pattern: Fy and the 6-kip companion Fx; gravity
    assert len(eq) == 4 and all(abs(r["ratio"] - 1) < 1e-6 for r in eq), eq
    grav = [r for r in eq if "gravity" in r["quantity"]][0]
    assert grav["steltic"] < -1.0                                  # a real downward load was applied and balanced


def test_b14_analysed_model_includes_rigid_stubs(job):
    """With the sweep's rigid stubs the analysed model is stiffer than the design model; the gate measures exactly that
    (before B14 it compared the plain rebuild and could not see it), and still balances the load."""
    from steltic_ddm import transfer_gate as TG, loads
    nm, cfg = job
    g = TG.run(nm, cfg, LAT_X, LAT_Y, nsub=(2, 2, 4), rigid_end_offset=0.05, gravity=(1.2, 1.6, 0.5), pres=loads.present_sets(nm))
    assert any("rigid end stubs on 4 beams" == f for f in g["features"])
    tr = _rows(g, "transfer"); an = _rows(g, "analysed")
    assert tr and all(abs(r["ratio"] - 1) < 1e-6 for r in tr)     # the decoding is exact
    dx = [r for r in an if r["quantity"].startswith("roof disp X")][0]
    assert dx["ratio"] < 0.99                                      # stubs stiffen the frame: measured, not hidden
    assert all(r["ok"] for r in _rows(g, "equilibrium"))
    if not g["ok"]:                                                # beyond 5 %: the hint names the feature, never the decoding
        assert "ANALYSED model" in g["hint"] and "rigid end stubs" in g["hint"]


def test_b14_equilibrium_rows_catch_a_leak():
    from steltic_ddm import transfer_gate as TG
    ok = TG.lateral_eq_rows("x", {1: (100.0, 0.0, 0.0)}, [-99.6, 0.0, 0.0], 0.005)
    assert len(ok) == 1 and ok[0]["ok"]
    bad = TG.lateral_eq_rows("x", {1: (100.0, 30.0, 0.0)}, [-99.0, -30.0, 0.0], 0.005)
    assert [r["ok"] for r in bad] == [False, True]
    assert TG.lateral_eq_rows("x", {1: (100.0, 0.0, 0.0)}, None, 0.005)[0]["ok"] is False


# ------------------------------------------------------------------------------------------------------------- B21
def _roof_disp(g, fx=20.0):
    import openseespy.opensees as ops
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1)
    ops.load(MASTER, fx, 0.0, 0.0, 0.0, 0.0, 0.0)
    ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("UmfPack")
    ops.test("NormDispIncr", 1e-10, 20, 0); ops.algorithm("Linear")
    ops.integrator("LoadControl", 1.0); ops.analysis("Static")
    assert ops.analyze(1) == 0
    return ops.nodeDisp(MASTER, 1)


def test_b21_panel_zones_default_off_and_softer_with_doublers_stiffer():
    from steltic_ddm.model_gmnia import GMNIAModel
    nm, cfg = _frame()
    common = dict(nsub=(2, 2, 2), elastic=True, residual="none", out_of_plumb=(None, 0.0), bow=0.0, brace_bow=0.0)
    g0 = GMNIAModel(nm, cfg, **common).build()
    assert g0.pz == {} and g0.panel_zones is None
    d0 = _roof_disp(g0)
    gb = GMNIAModel(nm, cfg, panel_zones="scissors", **common).build()
    assert len(gb.pz) == 4 and all(v["dofs"] == [4, 5] for v in gb.pz.values())
    assert all(t == 0.0 for v in gb.pz.values() for _d, t, _w in v["doubler"])      # no HR record -> bare web
    db = _roof_disp(gb)
    nm.calc_package = {"capacity_design": {"panel_zone": {"by_joint": [
        {"joint": "L1 corner", "level": 1, "column": "W14X90", "beams": "W18X35", "doubler_in": 0.5}]}}}
    gd = GMNIAModel(nm, cfg, panel_zones={"mode": "scissors", "material": "elastic"}, **common).build()
    assert all(t == 0.5 for v in gd.pz.values() for _d, t, _w in v["doubler"])
    dd = _roof_disp(gd)
    assert d0 < dd < db, (d0, dd, db)                              # rigid < with doublers < bare web
    notes = [x[4] for x in gd.builder.log if x[1] == "special"]
    assert any("panel zones (B21 option, default OFF)" in n for n in notes)
    with pytest.raises(ValueError):
        GMNIAModel(nm, cfg, panel_zones="krawinkler")


def test_b21_pinned_beam_end_stays_on_the_joint():
    from steltic_ddm.model_gmnia import GMNIAModel
    nm, cfg = _frame()
    for m in nm.members:
        if m.kind == "beam":
            m.relz = 3                                             # all beams pinned: no moment joint, no panel zone
    g = GMNIAModel(nm, cfg, nsub=(2, 2, 2), elastic=True, residual="none", panel_zones="scissors").build()
    assert g.pz == {}


def test_b21_b14_gate_sees_the_panel_zones(job):
    from steltic_ddm import transfer_gate as TG
    nm, cfg = job
    g = TG.run(nm, cfg, LAT_X, LAT_Y, nsub=(2, 2, 4), panel_zones={"mode": "scissors", "material": "hysteretic"})
    assert any("scissors panel zones" in f for f in g["features"])
    dx = [r for r in _rows(g, "analysed") if r["quantity"].startswith("roof disp X")][0]
    assert dx["ratio"] > 1.0                                       # softer than the centreline design model
    assert all(r["ok"] for r in _rows(g, "equilibrium"))


# ------------------------------------------------------------------------------------------------------------- B22
def test_b22_cap_result_interpolates_and_keeps_the_earlier_peak():
    from steltic_ddm import solver
    hist = [(0.05, 0.1), (0.5, 1.0), (1.0, 2.0), (1.2, 4.0), (1.25, 8.0)]
    met = [dict(drift=0.001), dict(drift=0.01), dict(drift=0.02), dict(drift=0.04), dict(drift=0.08)]
    r = solver.cap_result(hist, met, {"drift": 0.03}, 1.25)
    assert r["reached"] and r["by"] == "drift" and r["hist_i"] == 3
    assert r["lam_at_cap"] == pytest.approx(1.1) and r["lambda_u_capped"] == pytest.approx(1.1)
    assert solver.cap_result(hist, met, {"drift": 0.5}, 1.25)["reached"] is False
    # cap reached on the descending branch: the peak before it stands
    r2 = solver.cap_result([(0.1, 0), (1.3, 1), (1.1, 2)], [dict(drift=0), dict(drift=0.01), dict(drift=0.05)], {"drift": 0.03}, 1.3)
    assert r2["lambda_u_capped"] == pytest.approx(1.3)


def test_b22_sweep_with_drift_cap_reports_both():
    """Lateral sweep of the frame with a small drift cap: lambda_u (judged) is the capped value, the peak is kept beside
    it, and a reached cap is never a 'lower bound'."""
    from steltic_ddm import solver, cli, loads
    from steltic_ddm.model_gmnia import GMNIAModel
    nm, cfg = _frame()
    g = GMNIAModel(nm, cfg, nsub=(2, 2, 2), residual="none")
    combo = ("1.2D+1.0WX+", 1.2, 0.0, 0.0, {1: (20.0, 0.0, 0.0)}, False)
    res = solver.sweep(g, combo, loads.present_sets(nm), dlam=0.25, max_steps=40, verbose=False, caps={"drift": 0.004})
    cap = res["lambda_cap"]
    assert cap["drift"] == 0.004 and cap["max_drift"] > 0.004 and cap["reached"]
    cli.apply_cap(res)
    assert res["lambda_u_peak"] >= res["lambda_u"] == pytest.approx(cap["lambda_u_capped"])
    assert cli._lower_bound(res) is False
    res2 = solver.sweep(g, combo, loads.present_sets(nm), dlam=0.25, max_steps=4, verbose=False)
    assert res2["lambda_cap"] is None                              # default: no cap, lambda_u = the peak
