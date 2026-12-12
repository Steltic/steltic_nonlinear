"""Scope fix 2026-12 (area nlrha): B1 force-controlled classes / per-record counting, B36 job copy of the Chapter 16
rules, B16 Rayleigh term on fibre elements, B17 collapse stop, B18 suite checks in the verdict, B19 records per event,
B8 mass placements, B20 gravity-system check. Synthetic models only (no building package is analysed)."""
import copy, json, math, os, sys, types
import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
from nlrha import acceptance as AC, ch16 as C16  # noqa: E402
import test_nl_r2_16_exception2 as T16  # noqa: E402

NS = types.SimpleNamespace
REPO_CH16 = os.path.join(ROOT, "nlrha", "ch16_params.json")


def _ch16():
    return json.load(open(REPO_CH16, encoding="utf-8"))


# --------------------------------------------------------------------------- B36
def test_ch16_loader_repository_and_job_copy(tmp_path):
    d = C16.load()
    assert d["_source"]["kind"] == "repository" and len(d["_source"]["sha256"]) == 64
    job = _ch16(); job["force_controlled"]["action_class"]["columns"] = "critical"
    p = tmp_path / "ch16_params.json"; p.write_text(json.dumps(job), encoding="utf-8")
    j = C16.load(str(p))
    assert j["_source"]["kind"] == "job copy" and j["force_controlled"]["action_class"]["columns"] == "critical"
    assert "job copy" in C16.source_text(j)
    bad = _ch16(); del bad["gravity_system"]
    p2 = tmp_path / "bad.json"; p2.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError):
        C16.load(str(p2))


def test_placeholders_stay_placeholders():
    """The repository rule file keeps its verified flags as they were (no verified=true added by the fix)."""
    d = _ch16()
    assert d["component_models"]["verified"] is False


# --------------------------------------------------------------------------- B1
def test_action_class_phi_and_overrides():
    ch = _ch16()
    assert AC.fc_action_class(ch, "columns") == "critical"           # C1-23: AISC 341-22 Tables A-1.7.1 / A-1.7.2 (was ordinary)
    assert AC.fc_phi(ch, "ordinary") == pytest.approx(0.9)
    assert AC.fc_phi(ch, "critical") == pytest.approx(ch["force_controlled"]["phi_material_standard"]) == pytest.approx(0.9)
    assert AC.fc_phi(ch, "noncritical") == pytest.approx(1.0)
    assert AC.fc_action_class(ch, "ebf_braces") == "critical"
    ov = {"columns": "critical", "by_section": {"W14X90": "noncritical"}, "by_group": {"W14X90@144": "ordinary"}}
    assert AC.fc_action_class(ch, "columns", "W14X90", 0.0, override=ov) == "noncritical"
    assert AC.fc_action_class(ch, "columns", "W14X90", 144.0, override=ov) == "ordinary"
    assert AC.fc_action_class(ch, "columns", "W14X120", 0.0, override=ov) == "critical"
    with pytest.raises(ValueError):
        AC.fc_action_class(ch, "columns", override={"columns": "important"})


def test_fc_class_cli_parser():
    from nlrha.cli import fc_class_arg
    out = fc_class_arg(["columns=Critical", "W14X90=noncritical", "W14X90@180=ordinary"])
    assert out == {"columns": "critical", "by_section": {"W14X90": "noncritical"}, "by_group": {"W14X90@180": "ordinary"}}
    assert fc_class_arg(None) is None
    with pytest.raises(SystemExit):
        fc_class_arg(["columns=maybe"])


def _ch_apply(apply=True, mode=None):
    ch = T16._ch16(mode)
    ch["force_controlled"]["per_record_unacceptable"]["apply"] = apply
    ch["force_controlled"]["exception_2"]["apply"] = False
    return ch


def test_per_record_exceedance_counts_as_unacceptable():
    """16.4.1.1 item 3: one record whose own peak column demand exceeds the capacity is an unacceptable response.
    Records 0-9 moderate, record 10 with a large axial demand."""
    recs = T16._recs(Pc=300.0, M=3000.0)
    big = recs[10]
    for ev in big["col_env"].values():
        ev["Pc"] = 1500.0; ev["conc_c"] = (1500.0, 3000.0, 100.0)
    big["peak_colN"] = {c: 1500.0 for c in big["peak_colN"]}
    acc_off = T16._evaluate(copy.deepcopy(recs), ch16=_ch_apply(False))
    acc_on = T16._evaluate(copy.deepcopy(recs), ch16=_ch_apply(True))
    v0, v1 = acc_off["verdict"], acc_on["verdict"]
    assert v0["fc_per_record"]["n_records_exceeding"] == 1 and not v0["fc_per_record"]["counted"]
    assert v0["n_unacceptable"] == 0
    assert v1["fc_per_record"]["counted"] and v1["n_unacceptable"] == 1 and v1["n_fc_unacceptable"] == 1
    p10 = next(p for p in acc_on["per_record"] if p["record"] == "R10")
    assert p10["unacceptable"] and any("16.4.1.1 item 3" in f for f in p10["flags"])
    # with one unacceptable record (RC I/II allowance 1) the statistic is 120 % of the median, not less than the mean
    assert v1["unacceptable_ok"] is True


def test_noncritical_columns_are_not_counted_and_use_phi_1():
    recs = T16._recs(Pc=300.0, M=3000.0)
    for ev in recs[10]["col_env"].values():
        ev["Pc"] = 1500.0; ev["conc_c"] = (1500.0, 3000.0, 100.0)
    p, m, s = T16._frame()
    for r in recs:
        r["hinges_meta"] = m; r["specs"] = s
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False)
    acc = AC.evaluate(recs, p, _ch_apply(True), {c: 200.0 for c in (101, 102, 103, 104)}, split, 1.5, Ie=1.0, rc="I_II", prm=T16.PRM,
                      planned=[dict(record="R%d" % i) for i in range(11)], suite_size=11, snow_col={}, fc_class={"columns": "noncritical"})
    assert acc["verdict"]["fc_per_record"]["n_records_exceeding"] == 0 and acc["verdict"]["n_unacceptable"] == 0
    assert all(r["action_class"] == "noncritical" and r["phi"] == pytest.approx(1.0) for r in acc["force_controlled_columns"])


def test_B_expected_mode_raises_capacity():
    p = T16._frame()[0]
    c1 = AC._column_caps(p, 101, T16.PRM, 0.9, 1.0)[5]
    ce = AC._column_caps(p, 101, T16.PRM, 0.9, "expected")[5]
    assert ce["B"] == "expected" and ce["phiTn"] == pytest.approx(c1["phiTn"] * 0.9 * 1.1)
    assert ce["phiMnx"] > c1["phiMnx"] * 0.9


# --------------------------------------------------------------------------- B18
def test_orientation_failure_makes_the_verdict_incomplete():
    recs = T16._recs(Pc=300.0, M=3000.0)
    gm = dict(passes_90pct=True, min_ratio_in_range=0.95, orientation_ok=False, orientation_dev_x=0.14, orientation_dev_y=0.12)
    p, m, s = T16._frame()
    for r in recs:
        r["hinges_meta"] = m; r["specs"] = s
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False)
    kw = dict(Ie=1.0, rc="I_II", prm=T16.PRM, planned=[dict(record="R%d" % i) for i in range(11)], suite_size=11, snow_col={})
    pg = {c: 200.0 for c in (101, 102, 103, 104)}
    a_ok = AC.evaluate(copy.deepcopy(recs), p, _ch_apply(True), pg, split, 1.5, gm=dict(gm, orientation_ok=True), **kw)
    a_bad = AC.evaluate(copy.deepcopy(recs), p, _ch_apply(True), pg, split, 1.5, gm=gm, **kw)
    assert a_ok["verdict"]["status"] == "ACCEPTABLE"
    assert a_bad["verdict"]["status"] == "INCOMPLETE" and any("16.2.4" in w for w in a_bad["verdict"]["not_evaluated"])
    ch = _ch_apply(True); ch["orientation"]["in_verdict"] = False
    a_rep = AC.evaluate(copy.deepcopy(recs), p, ch, pg, split, 1.5, gm=gm, **kw)
    assert a_rep["verdict"]["status"] == "ACCEPTABLE" and a_rep["verdict"]["suite_checks"][-1]["ok"] is False


# --------------------------------------------------------------------------- B17
def test_collapse_stop_is_unacceptable():
    recs = T16._recs(Pc=300.0, M=3000.0)
    recs[3]["status"] = "collapse"; recs[3]["converged"] = False
    recs[3]["collapse_stop"] = dict(text="collapse: storey 1 drift 0.110 (X) > collapse_drift_stop 0.100")
    acc = T16._evaluate(recs, ch16=_ch_apply(True))
    p3 = next(p for p in acc["per_record"] if p["record"] == "R3")
    assert p3["unacceptable"] and p3["status"] == "collapse" and acc["verdict"]["n_collapse"] == 1


# --------------------------------------------------------------------------- B20
def _gravity_frame():
    """T16 frame plus a gravity column 105 (3 -> 13) carrying a Y beam 203 (12 -> 13) pinned at both ends."""
    pkg, meta, specs = T16._frame(y_beam=True)
    for e in pkg.model.elements:
        if e["tag"] == 203:
            e["release"] = ["-releasey", 3]
    meta = {k: v for k, v in meta.items() if v["ele"] != 203}
    return pkg, meta, specs


def test_gravity_system_members_found():
    pkg, meta, specs = _gravity_frame()
    assert set(AC.gravity_system_columns(pkg)) == {105}
    assert set(AC.gravity_system_beams(pkg)) == {203}


def test_gravity_system_check_at_the_mean_response():
    pkg, meta, specs = _gravity_frame()
    recs = T16._recs(Pc=300.0, M=3000.0)
    for i, r in enumerate(recs):
        r["hinges_meta"] = meta; r["specs"] = specs
        Mx = 2000.0 + 100.0 * i                                       # mean 2500 k-in
        r["col_env"][105] = dict(Pc=250.0, Pt=150.0, Mmaj=Mx, Mmin=50.0, conc_c=(250.0, Mx, 50.0), conc_t=None)
        r["peak_colN"][105] = 250.0
        r["col_grav"][105] = dict(P=200.0, Mmaj=0.0, Mmin=0.0)
        r["col_flexure"][105] = dict(major="deformation", minor="deformation", modelled=dict(major="hinge", minor="elastic"))
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False)
    pg = {c: 200.0 for c in (101, 102, 103, 104, 105)}
    acc = AC.evaluate(recs, pkg, _ch_apply(True), pg, split, 1.5, Ie=1.0, rc="I_II", prm=T16.PRM,
                      planned=[dict(record="R%d" % i) for i in range(11)], suite_size=11, snow_col={})
    g = acc["gravity_system"]
    row = g["columns"][0]
    assert row["ele"] == 105 and row["Mmaj_mean"] == pytest.approx(2500.0) and row["P_mean"] == pytest.approx(250.0)
    cap = AC._column_caps(pkg, 105, T16.PRM, 0.9, 1.0)[5]
    assert row["DC"] == pytest.approx(AC._h1(250.0, 2500.0, 50.0, cap["phiPn"], cap["phiMnx"], cap["phiMny"]))
    assert g["ok"] is (row["DC"] <= 1.0) and acc["verdict"]["gravity_system_ok"] is g["ok"]
    # gravity beam: RF-19 -- checked by default against the AISC 342 Table C5.7 capacity of the disclosed default
    # geometry (no HR export, no user value), listed as an open item
    assert g["beams"] and g["beams"][0]["ok"] is not None and g["beams"][0]["default_geometry"]
    assert any("RF-19" in t for t in g["open_items"])
    # large imposed moment -> NOT ACCEPTABLE
    for r in recs:
        r["col_env"][105]["conc_c"] = (250.0, 3.0 * cap["phiMnx"], 50.0)
    acc2 = AC.evaluate(recs, pkg, _ch_apply(True), pg, split, 1.5, Ie=1.0, rc="I_II", prm=T16.PRM,
                       planned=[dict(record="R%d" % i) for i in range(11)], suite_size=11, snow_col={})
    assert acc2["gravity_system"]["ok"] is False and acc2["verdict"]["status"] == "NOT ACCEPTABLE"


def test_h1_equations():
    assert AC._h1(500.0, 1000.0, 0.0, 1000.0, 2000.0, 1000.0) == pytest.approx(0.5 + 8.0 / 9.0 * 0.5)
    assert AC._h1(100.0, 1000.0, 0.0, 1000.0, 2000.0, 1000.0) == pytest.approx(0.05 + 0.5)


# --------------------------------------------------------------------------- B19
def _lib():
    rng = np.random.default_rng(3)
    out = []
    for i in range(16):
        n = 2000; dt = 0.01
        t = np.arange(n) * dt
        env = np.exp(-((t - 6.0) / 3.0) ** 2)
        a1 = env * rng.normal(0, 0.2, n); a2 = env * rng.normal(0, 0.2, n)
        out.append(dict(id="R%02d" % i, earthquake=("Quake A" if i < 6 else "Quake %d" % i), year=(1994 if i < 6 else 2000 + i),
                        a1=a1, a2=a2, dt=dt, duration_s=n * dt, comp1="H1", comp2="H2"))
    return out


def test_records_per_event_limit():
    from nlrha import ground_motions as GM
    gm0, ch0 = GM.select_and_scale(_lib(), 1.0, 0.6, 8.0, 0.2, 2.0, n_select=11, verbose=False, sf_bounds=None)
    gm1, ch1 = GM.select_and_scale(_lib(), 1.0, 0.6, 8.0, 0.2, 2.0, n_select=11, verbose=False, sf_bounds=None, max_per_event=2)
    assert gm0["max_per_event"] is None and gm0["event_note"] is None
    assert len(ch1) == 11 and max(gm1["events"].values()) <= 2
    assert sum(1 for r in ch0 if r["earthquake"] == "Quake A") >= sum(1 for r in ch1 if r["earthquake"] == "Quake A")


# --------------------------------------------------------------------------- B16 / B8 (synthetic OpenSees models)
def test_damping_region_terms():
    ops = pytest.importorskip("openseespy.opensees")
    from nlrha import model as MD
    for term, expect in (("committed", (0.0, 1.0)), ("initial", (1.0, 0.0)), ("none", None)):
        ops.wipe(); ops.model("basic", "-ndm", 2, "-ndf", 3)
        ops.node(1, 0.0, 0.0); ops.node(2, 0.0, 144.0); ops.node(3, 0.0, 288.0); ops.fix(1, 1, 1, 1)
        ops.mass(2, 1.0, 1.0, 0.0); ops.mass(3, 1.0, 1.0, 0.0)
        ops.geomTransf("Linear", 1)
        ops.element("elasticBeamColumn", 1, 1, 2, 100.0, 29000.0, 1000.0, 1)
        ops.element("elasticBeamColumn", 2, 2, 3, 100.0, 29000.0, 1000.0, 1)
        d = MD.set_damping(0.025, 1.0, [1], nonlinear_eles=[2], term=term)
        assert d["n_elastic"] == 1 and d["n_nonlinear"] == 1 and d["nonlinear_term"] == term
        assert ("committed" in d["text"]) == (term == "committed")
    with pytest.raises(ValueError):
        MD.set_damping(0.025, 1.0, [1], nonlinear_eles=[2], term="tangent-ish")
    ops.wipe()


def _plan_pkg(classification):
    """Two-level, 4 x 3 node plan, rigid diaphragm masters with the level mass at the master (synthetic)."""
    nodes, dia, masses = {}, [], {}
    tag = 100
    for k, z in ((1, 144.0), (2, 288.0)):
        sl = []
        for ix in range(4):
            for iy in range(3):
                tag += 1; nodes[tag] = (240.0 * ix, 240.0 * iy, z); sl.append(tag)
        m = 1000 * k + 999; nodes[m] = (360.0, 240.0, z)
        dia.append((3, m, sl)); masses[m] = [2.0, 2.0, 0.0, 0.0, 0.0, 2.0 * (720.0 ** 2 + 480.0 ** 2) / 12.0]
    calc = {"framework_screen": {"torsion": {"classification": classification}}}
    return NS(model=NS(nodes=nodes, diaphragms=dia, masses=masses, elements=[]), calc=calc)


def test_torsion_plan_by_declaration():
    from nlrha import model as MD
    ch = _ch16()
    t1 = MD.torsion_plan(_plan_pkg("Type 1 torsional, TIR 1.31 (1.2 tier)"), ch)
    t0 = MD.torsion_plan(_plan_pkg("none (TIR 1.05 <= 1.2)"), ch)
    assert t1["required"] and t1["placements"] == ["centre", "+X", "-X", "+Y", "-Y"]
    assert not t0["required"] and t0["placements"] == ["centre"]
    assert MD.torsion_plan(_plan_pkg("none (TIR 1.05 <= 1.2)"), ch, "on")["placements"][1:] == ["+X", "-X", "+Y", "-Y"]
    assert MD.torsion_plan(_plan_pkg("Type 1 torsional"), ch, "off")["placements"] == ["centre"]


def test_mass_shift_moves_the_centre_and_keeps_inertia():
    ops = pytest.importorskip("openseespy.opensees")
    from nlrha import model as MD
    pkg = _plan_pkg("Type 1 torsional")
    for pl, ax, sgn in (("+X", 0, 1), ("-Y", 1, -1)):
        ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
        for t, xyz in pkg.model.nodes.items():
            ops.node(t, *xyz)
        for t, m in pkg.model.masses.items():
            ops.mass(t, *m)
        out = MD.shift_level_masses(pkg, pl, ratio=0.05)
        assert len(out) == 2
        for lv, (perp, mst, sl) in zip(out, pkg.model.diaphragms):
            M = J = mx = my = 0.0
            for t in [mst] + sl:
                mv = ops.nodeMass(t)
                M += mv[0]; mx += mv[0] * pkg.model.nodes[t][0]; my += mv[0] * pkg.model.nodes[t][1]
            xc, yc = mx / M, my / M
            for t in [mst] + sl:
                mv = ops.nodeMass(t)
                J += mv[5] + mv[0] * ((pkg.model.nodes[t][0] - xc) ** 2 + (pkg.model.nodes[t][1] - yc) ** 2)
            dim = 720.0 if ax == 0 else 480.0
            assert M == pytest.approx(2.0)
            assert (xc, yc)[ax] == pytest.approx((360.0, 240.0)[ax] + sgn * 0.05 * dim)
            assert (xc, yc)[1 - ax] == pytest.approx((360.0, 240.0)[1 - ax])
            assert J == pytest.approx(pkg.model.masses[mst][5])
    ops.wipe()


def test_governing_placement_and_required_but_off():
    def acc(status, n_un, drift, dc):
        return dict(verdict=dict(status=status, n_unacceptable=n_un, n_records=11, mean_drift_max=drift, worst_FC_DC=dc, not_evaluated=[]))
    per = [("centre", acc("ACCEPTABLE", 0, 0.020, 0.8)), ("+X", acc("ACCEPTABLE", 0, 0.024, 0.7)), ("-Y", acc("ACCEPTABLE", 1, 0.019, 0.7))]
    assert AC.governing_placement(per)[0] == "-Y"
    a = acc("ACCEPTABLE", 0, 0.02, 0.8)
    AC.apply_torsion(a, dict(mode="off", required=True, note="Type 1", ratio=0.05), [("centre", a)])
    assert a["verdict"]["status"] == "INCOMPLETE" and "16.3.4" in a["verdict"]["not_evaluated"][-1]
