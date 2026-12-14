"""RF-32: column-base connections from the HR export (schema steltic.base_conn/1) -- elastic rotational springs in the
nonlinear model, every base action force-controlled (NLRHA: ASCE 7-22 16.4.2.1; NSP: ASCE 41-23 Eq. 7-41 against
Q_CL), open items for the concrete-governed anchorage, redesign targets beside the columns.

The block in tests/fixtures/base_conn_block_3a948bb.json was produced by the HR engine (steltic, steel_engine/
base_connections.py at 3a948bb) on its own test frame (tests/test_base_conn_export.py there); the hand values below are
the HR design numbers of that block."""
import copy, json, math, os, sys, types
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from pushover import base_connections as BC  # noqa: E402

NS = types.SimpleNamespace
FIX = json.load(open(os.path.join(HERE, "fixtures", "base_conn_block_3a948bb.json"), encoding="utf-8"))


def _pkg(block=True, mutate=None):
    """The HR test frame as an SNL package: 4 W14X90 columns (col 4 strong about X), 4 W24X62 beams, one storey."""
    from pushover import package_reader as PR
    from pushover import sections_db as SDB
    import tempfile
    from pathlib import Path
    fm = FIX["model"]
    m = PR.ElasticModel()
    m.nodes = {int(k): tuple(v) for k, v in fm["nodes"].items()}
    m.fixes = {int(k): list(v) for k, v in fm["fixes"].items()}
    m.transfs = {1: ("PDelta", 0.0, 1.0, 0.0), 2: ("PDelta", 1.0, 0.0, 0.0), 3: ("Linear", 0.0, 0.0, 1.0)}
    pc, pb = SDB.props("W14X90"), SDB.props("W24X62")
    E, G = 29000.0, 11200.0
    m.elements, sched = [], {}
    for tag, kind, sec, n1, n2 in fm["ele"]:
        p = pc if kind == "col" else pb
        tr = (2 if tag == 4 else 1) if kind == "col" else 3
        Iy, Iz = (p["Iy"], p["Ix"]) if kind == "col" else (p["Ix"], p["Iy"])
        m.elements.append(dict(tag=tag, n1=n1, n2=n2, A=p["A"], E=E, G=G, J=p.get("J", 5.0), Iy=Iy, Iz=Iz, transf=tr, release=None))
        sched[tag] = dict(member=kind, section=sec)
    m.masses = {}
    m.diaphragms = []
    blk = copy.deepcopy(FIX["block"])
    if mutate:
        mutate(blk)
    calc = {"base_connections": blk} if block else {}
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, R=8.0, Cd=5.5, Om0=3.0, Ie=1.0, system="SMF", W_kip=500.0, V_design_kip=60.0, T_design_s=0.5)
    return PR.Package(root=Path(tempfile.mkdtemp()), name="bc", model=m, schedule=sched, calc=calc, basis=b, files={})


def _strong0():
    return FIX["block"]["by_node"]["0"]["axes"]["strong"]


# --------------------------------------------------------------------------- plan
def test_plan_reads_the_engine_block():
    pl = BC.plan(_pkg())
    assert pl["status"] == "used" and sorted(pl["nodes"]) == [0, 100, 101]
    n0, n100, n101 = pl["nodes"][0], pl["nodes"][100], pl["nodes"][101]
    assert sorted(n0["axes"]) == ["strong", "weak"] and list(n100["axes"]) == ["strong"]
    assert n0["axes"]["strong"]["dof"] == 5 and n101["axes"]["strong"]["dof"] == 4          # column 4 strong about X
    assert n0["axes"]["strong"]["K"] == pytest.approx(_strong0()["K_rot_kipin_per_rad"])
    assert n0["axes"]["strong"]["K_kind"] == "commentary_C-C5-1" and "no design authority" in n0["axes"]["strong"]["K_source"]
    assert n0["column"] == 1 and n0["column_end"] == 1
    # concrete-governed anchorage: open, never a pass
    assert any("anchor_concrete_tension" in t and "OPEN (never a pass)" in t and BC.NOT_IN_CORPUS in t for t in pl["open_items"])
    assert any("anchor_concrete_shear" in t for t in pl["open_items"])
    assert any("C-C5-1" in t and "no design authority" in t for t in pl["notes"])
    assert 1 not in pl["nodes"] and 1 not in pl["rigid"]                                      # pinned base: no rotational restraint


def test_missing_block_keeps_the_rigid_base_and_says_so():
    pkg = _pkg(block=False)
    pl = BC.plan(pkg)
    assert pl["status"] == "missing" and not pl["nodes"] and pl["rigid"] == [0, 100, 101]
    assert "RIGID" in pl["notes"][0] and "C3-9" in pl["notes"][0]
    assert BC.fix_flags(pkg, pl) == {n: list(f) for n, f in pkg.model.fixes.items()}


def test_unsupported_schema_rigid_mode_and_mismatches():
    pl = BC.plan(_pkg(mutate=lambda b: b.update(schema="steltic.base_conn/9")))
    assert pl["status"] == "unsupported_schema" and not pl["nodes"]
    pl = BC.plan(_pkg(), {"base_connections": {"mode": "rigid"}})
    assert pl["status"] == "rigid_by_setting" and not pl["nodes"] and "rigid" in pl["notes"][0]
    with pytest.raises(ValueError):
        BC.plan(_pkg(), {"base_connections": {"mode": "springy"}})

    def moved(b):
        b["by_node"]["0"]["xyz_in"] = [5.0, 0.0, 0.0]
    pl = BC.plan(_pkg(mutate=moved))
    assert 0 not in pl["nodes"] and 0 in pl["rigid"] and any("does not match the model node" in t for t in pl["notes"])

    def wrong_fix(b):
        b["by_node"]["100"]["fixity"]["weak"] = "fixed"
    pl = BC.plan(_pkg(mutate=wrong_fix))
    assert 100 not in pl["nodes"] and any("disagrees with the model restraint" in t for t in pl["notes"])

    def incomplete(b):
        b["by_node"]["101"]["status"] = "incomplete_record"
    pl = BC.plan(_pkg(mutate=incomplete))
    assert 101 not in pl["nodes"] and any("incomplete_record" in t for t in pl["notes"])


def test_fix_flags_release_only_the_spring_dofs():
    pkg = _pkg()
    fl = BC.fix_flags(pkg, BC.plan(pkg))
    assert fl[0] == [1, 1, 1, 0, 0, 1] and fl[100] == [1, 1, 1, 0, 0, 1] and fl[101] == [1, 1, 1, 0, 0, 1]
    assert fl[1] == [1, 1, 1, 0, 0, 0]


# --------------------------------------------------------------------------- springs in OpenSees
def test_springs_carry_the_base_moment_K_theta():
    import openseespy.opensees as ops
    pkg = _pkg(); m = pkg.model
    ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
    for n, xyz in m.nodes.items():
        ops.node(n, *xyz)
    pl = BC.apply_fixes(ops, pkg, None)
    for t, tr in m.transfs.items():
        ops.geomTransf(tr[0], t, *tr[1:])
    for e in m.elements:
        ops.element("elasticBeamColumn", e["tag"], e["n1"], e["n2"], e["A"], e["E"], e["G"], e["J"], e["Iy"], e["Iz"], e["transf"])
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1)
    for n in (100000, 100001, 100100, 100101):
        ops.load(n, 10.0, 6.0, -100.0, 0.0, 0.0, 0.0)
    ops.system("UmfPack"); ops.numberer("RCM"); ops.constraints("Transformation"); ops.integrator("LoadControl", 1.0)
    ops.algorithm("Linear"); ops.analysis("Static")
    assert ops.analyze(1) == 0
    F = BC.forces(ops, pl)
    for n, info in pl["nodes"].items():
        P, M, V = F[n]
        assert P == pytest.approx(100.0, rel=0.15)                                    # gravity share, compression +
        for a, ax in info["axes"].items():
            th = ops.nodeDisp(n, ax["dof"])
            assert M[a] == pytest.approx(abs(ax["K"] * th), rel=1e-6) and M[a] > 1.0
        assert V["resultant"] == pytest.approx(math.hypot(*(ops.nodeReaction(n, d) for d in (1, 2))))
    # the plan summary the builders put into stats
    s = BC.summary(pl)
    assert s["n_springs"] == 5 and s["nodes"] == [0, 100, 101] and s["open_items"]
    ops.wipe()


def test_builders_use_the_springs_and_record_the_summary():
    from pushover import nonlinear_model as NM, hinge_models as HM
    pkg = _pkg()
    prm = json.loads(json.dumps(HM.load_params()))
    PG = {e["tag"]: 100.0 for e in pkg.model.elements if pkg.schedule[e["tag"]]["member"] == "col"}
    import openseespy.opensees as ops
    _, stats = NM.build_nonlinear(pkg, prm, PG, verbose=False)
    assert stats["base_connections"]["status"] == "used" and stats["base_connections"]["n_springs"] == 5
    assert BC.ZL_BASE + 0 * 10 + 5 in ops.getEleTags() and BC.ZL_BASE + 101 * 10 + 4 in ops.getEleTags()
    ops.wipe()
    _, stats = NM.build_nonlinear(_pkg(block=False), prm, PG, verbose=False)
    assert stats["base_connections"]["status"] == "missing" and stats["base_connections"]["n_springs"] == 0
    ops.wipe()


# --------------------------------------------------------------------------- strengths (hand checks vs the HR design)
def test_rod_tension_matches_the_hr_stress_block():
    ax = _strong0(); sb = ax["stress_block"]
    q = 0.65 * sb["q_lower_kip_per_in"]                                               # HR design: phi_bearing (J8) x q
    for case in ax["design_check"]["cases"]:
        T = BC.rod_tension(sb, ax["design_check"]["Mu_kipin"], case["Pu_kip"], q=q)
        assert T == pytest.approx(case["rod_group_tension_kip"], abs=0.6)
    assert BC.rod_tension(sb, 100.0, 300.0) == 0.0                                    # small moment: no uplift
    assert BC.rod_tension(sb, 1e7, 300.0) == math.inf                                  # beyond the bearing capacity


def test_j38_capacity_per_rod_matches_the_hr_design():
    info = BC.plan(_pkg())["nodes"][0]
    j = info["j38"]
    row = FIX["block"]["by_node"]["0"]["components"][-1]["design_check"]["strong"]["rows"][0]
    assert BC.j38_capacity_per_rod(j, row["frv_ksi"], j["phi"]) == pytest.approx(row["phiRn_per_rod_kip"], abs=0.02)
    assert BC.j38_capacity_per_rod(j, 0.0, 1.0) == pytest.approx(j["Fnt"] * j["Ab"])     # no shear: Fnt Ab (Q_CL, no phi)


def test_m_lower_interpolation_and_clamp():
    grid = BC.plan(_pkg())["nodes"][0]["axes"]["strong"]["grid"]
    ML, cl = BC.m_lower(grid, 300.0)
    assert ML == pytest.approx(7967.7) and not cl
    lo, hi = grid[0], grid[1]
    mid = 0.5 * (lo[0] + hi[0])
    assert BC.m_lower(grid, mid)[0] == pytest.approx(0.5 * (lo[1] + hi[1]))
    assert BC.m_lower(grid, grid[-1][0] + 500.0) == (grid[-1][1], True)


def test_printed_strength_reproduces_the_hr_design_and_nominal_grid():
    """16.4.2.1 phi B R_n of a Critical connection flexure: R_n by AISC 360-22 with the specified properties, each limit
    state at its own phi (J8 0.65, F11 0.90, J3.7 0.75, J2 0.75), re-evaluated at the concurrent P. Reproduces the HR
    design strength phiMn at every HR design axial load and, with phi = 1, the nominal (lower) M_P grid."""
    pl = BC.plan(_pkg())
    for n, info in pl["nodes"].items():
        for a, ax in info["axes"].items():
            src = FIX["block"]["by_node"][str(n)]["axes"][a]
            assert ax["phi_map"] == {"bearing": 0.65, "flexure": 0.9, "rod": 0.75, "weld": 0.75}
            for c in src["design_check"]["cases"]:
                M, gov = BC.conn_moment(ax["mech"], c["Pu_kip"], ax["phi_map"])
                assert M == pytest.approx(c["phiMn_kipin"], abs=0.2) and gov == c["governing_component"]
                T = BC.rod_tension_block(ax["mech"], src["design_check"]["Mu_kipin"], c["Pu_kip"], ax["phi_map"])
                assert T == pytest.approx(c["rod_group_tension_kip"], abs=0.1)
            one = {k: 1.0 for k in BC.PHI_CRITICAL}
            for P, ML, *_ in src["M_P"]:
                assert BC.conn_moment(ax["mech"], P, one)[0] == pytest.approx(ML, abs=0.2)
    # the weak axis at Pu = 300 is weld-governed: a single back-calculated factor could not represent it
    assert BC.conn_moment(pl["nodes"][0]["axes"]["weak"]["mech"], 300.0, pl["nodes"][0]["axes"]["weak"]["phi_map"])[1] == "weld"


def test_incomplete_geometry_is_an_open_item_for_the_critical_flexure():
    def strip(b):
        b["by_node"]["0"]["geometry"]["axes"]["weak"].pop("t")
    info = BC.plan(_pkg(mutate=strip))["nodes"][0]
    assert info["axes"]["weak"]["mech"] is None and info["axes"]["strong"]["mech"]
    assert any(c["name"] == "connection_flexure_design_strength" and c["axis"] == "weak" for c in info["not_evaluated"])
    M = {"strong": 1000.0, "weak": 500.0}
    rows = BC.check_instant(info, 300.0, 250.0, M, M, 10.0)
    assert "flexure_strong" in rows and "flexure_weak" not in rows
    assert "flexure_weak" in BC.check_instant(info, 300.0, 250.0, M, M, 10.0, phi=1.0)        # Q_CL from the grid


# --------------------------------------------------------------------------- checks
def test_check_instant_critical_vs_qcl():
    info = BC.plan(_pkg())["nodes"][0]
    M = {"strong": 3000.0, "weak": 1000.0}
    crit = BC.check_instant(info, 300.0, 250.0, M, M, 20.0)
    qcl = BC.check_instant(info, 300.0, 250.0, M, M, 20.0, phi=1.0)
    ax = info["axes"]["strong"]
    P = crit["flexure_strong"]["P"]
    assert crit["flexure_strong"]["cap"] == pytest.approx(BC.conn_moment(ax["mech"], P, ax["phi_map"])[0])
    assert qcl["flexure_strong"]["cap"] == pytest.approx(BC.m_lower(ax["grid"], qcl["flexure_strong"]["P"])[0])
    ordn = BC.check_instant(info, 300.0, 250.0, M, M, 20.0, phi=0.9)
    assert ordn["flexure_strong"]["DC"] == pytest.approx(qcl["flexure_strong"]["DC"] / 0.9)
    assert crit["anchor_rod_shear"]["DC"] == pytest.approx(20.0 / (0.75 * info["shear"]["Q_lower"]))
    assert qcl["anchor_rod_shear"]["DC"] == pytest.approx(20.0 / info["shear"]["Q_lower"])
    # the counteracting state (less axial force) governs the flexure when M_lower falls with P
    assert crit["flexure_strong"]["eq"] == "gravity counteracting"
    # J3.8: the rod tension of both axes adds up on the shared rods
    j = crit["anchor_rod_tension_shear_J3_8"]
    big = {"strong": 6000.0, "weak": 3000.0}
    jb = BC.check_instant(info, 50.0, 50.0, big, big, 20.0)["anchor_rod_tension_shear_J3_8"]
    sbS, sbW = info["axes"]["strong"]["stress_block"], info["axes"]["weak"]["stress_block"]
    aS, aW = info["axes"]["strong"], info["axes"]["weak"]
    T = (BC.rod_tension_block(aS["mech"], 6000.0, 50.0, aS["phi_map"]) / sbS["n_tension"]
         + BC.rod_tension_block(aW["mech"], 3000.0, 50.0, aW["phi_map"]) / sbW["n_tension"])
    assert jb["T_rod"] == pytest.approx(T) and jb["DC"] > j["DC"]
    k, dc = BC.governing(crit)
    assert dc == max(v["DC"] for v in crit.values())


def test_exception_2_takes_the_lower_of_the_standard_and_the_emc_moments():
    info = BC.plan(_pkg())["nodes"][0]
    M = {"strong": 6000.0, "weak": 500.0}
    lowE = ({"strong": 2000.0, "weak": 500.0}, {"strong": 2000.0, "weak": 500.0}, ["strong"])
    r = BC.check_instant(info, 300.0, 250.0, M, M, 20.0, M_exc=lowE)["flexure_strong"]
    assert r["DC_exception_2"] < r["DC_standard"] and r["DC"] == r["DC_exception_2"] and "Exception 2" in r["basis"]
    hiE = ({"strong": 9e4, "weak": 500.0}, {"strong": 9e4, "weak": 500.0}, ["strong"])
    r = BC.check_instant(info, 300.0, 250.0, M, M, 20.0, M_exc=hiE)["flexure_strong"]
    assert r["DC"] == r["DC_standard"] and "basis" not in r
    # qualification: a column hinge at the base end, matched by axis
    meta = {7: dict(kind="col", ele=1, end=1, axis=None), 8: dict(kind="col", ele=1, end=2, axis="minor")}
    assert BC.exception2_axes(info, meta, True) == ["strong"]
    assert BC.exception2_axes(info, meta, False) == []
    meta[9] = dict(kind="col", ele=1, end=1, axis="minor")
    assert BC.exception2_axes(info, meta, True) == ["strong", "weak"]


def test_factored_16_4_hand_calc():
    info = BC.plan(_pkg())["nodes"][100]
    Q = dict(P=180.0, M={"strong": 2500.0}, V=40.0)
    G = dict(P=100.0, M={"strong": 200.0}, V=5.0)
    P1, P2, M1, M2, V, exc = BC.factored_16_4(Q, G, info, 0.8, 1.5, 1.0, 1.3)
    k1, k2 = 1.2 + 0.18, 0.9 - 0.18
    assert P1 == pytest.approx(k1 * 80.0 + 20.0 + 1.3 * 80.0) and P2 == pytest.approx(k2 * 80.0 + 1.3 * 80.0)
    assert M1["strong"] == pytest.approx(k1 * 160.0 + 40.0 + 1.3 * 2300.0) and M2["strong"] == pytest.approx(k2 * 160.0 + 1.3 * 2300.0)
    assert V == pytest.approx(k1 * 4.0 + 1.0 + 1.3 * 35.0) and exc is None
    *_, exc = BC.factored_16_4(Q, G, info, 0.8, 1.5, 1.0, 1.3, Emc={"strong": 9000.0})
    assert exc[0]["strong"] == pytest.approx(k1 * 160.0 + 40.0 + 9000.0) and exc[2] == ["strong"]


# --------------------------------------------------------------------------- NLRHA acceptance and redesign targets
def _frame_pkg():
    """The NL-R2-16 synthetic two-storey frame with an HR base block on its two bases (nodes 1 and 2)."""
    import test_nl_r2_16_exception2 as X
    pkg, meta, specs = X._frame()
    by = {}
    for n, col in ((1, 101), (2, 102)):
        e = copy.deepcopy(FIX["block"]["by_node"]["0"])
        e.update(column_tag=col, column_section="W14X90", xyz_in=list(pkg.model.nodes[n]))
        by[str(n)] = e
    pkg.calc = {"base_connections": dict(copy.deepcopy(FIX["block"]), by_node=by)}
    return X, pkg, meta, specs


def _base_recs(X, M=1500.0, V=20.0, n=11):
    recs = X._recs(n=n, Pc=300.0, Pt=-80.0, M=3000.0)
    for r in recs:
        inst = dict(P=250.0, M={"strong": M, "weak": 0.3 * M}, V=V)
        r["base_env"] = {nd: dict(Pc=300.0, Pt=150.0, inst=dict(flexure=inst, shear=inst, j38=inst)) for nd in (1, 2)}
        r["base_grav"] = {nd: dict(P=200.0, M={"strong": 100.0, "weak": 30.0}, V=2.0) for nd in (1, 2)}
    return recs


def _eval(X, pkg, recs, ch16=None):
    ch = ch16 or X._ch16()
    for r in recs:
        r["specs"] = {}
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False)
    from nlrha import acceptance as AC
    return AC.evaluate(recs, pkg, ch, {c: 200.0 for c in (101, 102, 103, 104)}, split, 1.5, Ie=1.0, rc="I_II", prm=X.PRM,
                       planned=[dict(record=r["record"]) for r in recs], suite_size=len(recs), snow_col={})


def test_nlrha_base_rows_open_items_and_verdict():
    X, pkg, meta, specs = _frame_pkg()
    acc = _eval(X, pkg, _base_recs(X))
    rows = acc["force_controlled_base_connections"]
    assert [r["node"] for r in rows] == [1, 2] and rows[0]["action_class"] == "critical"
    r = rows[0]
    assert set(r["checks"]) == {"flexure_strong", "flexure_weak", "anchor_rod_shear", "anchor_rod_tension_shear_J3_8"}
    # hand check of the strong-axis flexure (Eq. 16.4-2 with the counteracting axial force governs here)
    info = BC.plan(pkg)["nodes"][1]
    P1, P2, M1, M2, V, _ = BC.factored_16_4(dict(P=250.0, M={"strong": 1500.0, "weak": 450.0}, V=20.0),
                                            dict(P=200.0, M={"strong": 100.0, "weak": 30.0}, V=2.0), info, 0.8, 1.5, 1.0, 1.3)
    exp = BC.check_instant(info, P1, P2, M1, M2, V)
    assert r["checks"]["flexure_strong"]["DC"] == pytest.approx(exp["flexure_strong"]["DC"])
    v = acc["verdict"]
    assert v["worst_FC_DC_base_connections"] == pytest.approx(max(x["DC"] for x in rows))
    # the concrete anchorage is open: never a pass -> INCOMPLETE while everything else passes
    assert v["base_connections"]["open_items"] and v["status"] == "INCOMPLETE"
    assert any(t.startswith("base connections:") and BC.NOT_IN_CORPUS in t for t in v["not_evaluated"])
    # an over-capacity base decides NOT ACCEPTABLE (and the records count under 16.4.1.1 item 3)
    acc2 = _eval(X, pkg, _base_recs(X, M=9000.0))
    assert not acc2["verdict"]["force_controlled_ok"] and acc2["verdict"]["status"] == "NOT ACCEPTABLE"
    hits = acc2["_fc_record_hits"]
    assert any(h["kind"] == "base connection" for hl in hits.values() for h in hl)


def test_noncritical_base_class_uses_phi_1_and_is_not_counted_per_record():
    """Noncritical: phi = 1.0 and still checked on the suite statistic (16.4.2.1); not an unacceptable response of a
    record (16.4.1.1 item 3 names Critical and Ordinary actions only)."""
    X, pkg, meta, specs = _frame_pkg()
    ch = X._ch16(); ch["force_controlled"]["action_class"]["base_connections"] = "noncritical"
    ch["force_controlled"]["per_record_unacceptable"]["apply"] = True
    acc = _eval(X, pkg, _base_recs(X, M=9000.0), ch16=ch)
    r = acc["force_controlled_base_connections"][0]
    assert r["action_class"] == "noncritical" and acc["verdict"]["force_controlled_ok"] is False
    assert not any(h["kind"] == "base connection" for hl in (acc.get("_fc_record_hits") or {}).values() for h in hl)
    crit = _eval(X, pkg, _base_recs(X, M=9000.0))["force_controlled_base_connections"][0]
    assert r["checks"]["anchor_rod_shear"]["DC"] == pytest.approx(0.75 * crit["checks"]["anchor_rod_shear"]["DC"])


def test_redesign_targets_include_base_connections_and_open_items():
    from nlrha import redesign as RD
    X, pkg, meta, specs = _frame_pkg()
    acc = _eval(X, pkg, _base_recs(X, M=9000.0))
    t = RD.suite_targets(acc)
    bc = [x for x in t if x.get("check") == "force_controlled_base_connection"]
    op = [x for x in t if x.get("check") == "base_connection_not_evaluated"]
    assert bc and all(x["clause"] == "16.4.2.1" and x["DC"] > 1.0 and x["node"] in (1, 2) for x in bc)
    assert op and all("ACI 318 not in corpus" in x["text"] for x in op)


def test_c3_9_columns_unchanged_at_the_base():
    """The column checks at the base are the same with and without the base block (C3-9 to C3-11 as printed)."""
    X, pkg, meta, specs = _frame_pkg()
    a = _eval(X, pkg, _base_recs(X))
    p0, _, _ = X._frame()
    b = _eval(X, p0, _base_recs(X))
    ca = [(r["ele"], r["z_in"], r["DC"]) for r in a["force_controlled_columns"]]
    cb = [(r["ele"], r["z_in"], r["DC"]) for r in b["force_controlled_columns"]]
    assert ca == cb and any(z == 0.0 for _, z, _ in ca)
    assert not b["force_controlled_base_connections"]


# --------------------------------------------------------------------------- NSP (Eq. 7-41)
def test_nsp_rows_eq_7_41_against_qcl():
    pkg = _pkg()
    pl = BC.plan(pkg)
    G = {n: (100.0, {a: 50.0 for a in i["axes"]}, {"resultant": 2.0}) for n, i in pl["nodes"].items()}
    Ft = {n: (160.0, {a: 2050.0 for a in i["axes"]}, {"resultant": 30.0}) for n, i in pl["nodes"].items()}
    rows = BC.nsp_rows(pkg, None, Ft, G, [1.0, 1.3])
    r = next(x for x in rows if x["node"] == 100)
    assert r["gamma_chi"] in (1.0, 1.3) and r["open_items"]
    info = pl["nodes"][100]
    exp = []
    for gx in (1.0, 1.3):
        P = gx * 60.0 + 100.0; M = {"strong": gx * 2000.0 + 50.0}; V = gx * 28.0 + 2.0
        exp.append(BC.governing(BC.check_instant(info, P, P, M, M, V, phi=1.0))[1])
    assert r["DC"] == pytest.approx(max(exp))


def test_nsp_level_hook_and_verdict_open_item():
    from pushover import cli as PC, postprocess as PP
    pkg = _pkg()
    pl = BC.plan(pkg)
    bf = lambda P, M: {str(n): [P, {a: M for a in i["axes"]}, {"resultant": 10.0}] for n, i in pl["nodes"].items()}
    run = {"rec": {"base_F": [bf(100.0, 10.0), bf(140.0, 1500.0)]}}
    out = PC.base_connections_nsp(pkg, {}, run, 1, "CP")
    assert out["rows"] and out["worst"] is not None and out["open_items"] and "7-41" in out["clause"]
    acc = dict(status=PP.EVALUATED, worst_DC={"CP": 0.5}, groups=[1], base_connections=out)
    assert PP.level_verdict(acc, "CP") is None                       # open concrete anchorage: never a pass
    out2 = dict(out, worst=1.4)
    assert PP.level_verdict(dict(acc, base_connections=out2), "CP") is False
    assert PC.base_connections_nsp(pkg, {}, {"rec": {}}, 1, "CP") is None


# --------------------------------------------------------------------------- end to end (OpenSees, short)
def _dyn_pkg():
    pkg = _pkg(); m = pkg.model
    m.nodes[200000] = (180.0, 150.0, 156.0); m.fixes[200000] = [0, 0, 1, 1, 1, 0]
    m.diaphragms = [(3, 200000, [100000, 100001, 100100, 100101])]
    m.masses = {200000: [1.0, 1.0, 0.0, 0.0, 0.0, 1.0 * (360.0 ** 2 + 300.0 ** 2) / 12.0]}
    return pkg


def test_run_record_tracks_the_base_envelope_every_step():
    import numpy as np
    from pushover import nonlinear_model as NM, hinge_models as HM
    from nlrha import run as RN
    pkg = _dyn_pkg()
    prm = json.loads(json.dumps(HM.load_params()))
    ch16 = json.load(open(os.path.join(ROOT, "nlrha", "ch16_params.json"), encoding="utf-8"))
    loads, _ = NM.gravity_loads(pkg, prm, verbose=False)
    PG = NM.column_gravity_axials(pkg, loads)
    t = np.arange(0.0, 2.0, 0.01); a = 0.4 * np.sin(2 * np.pi * 2 * t) * np.exp(-0.3 * t)
    rec = dict(id="S1", sf=1.0, dt=0.01, a1=a.tolist(), a2=(0.5 * a).tolist(), x_comp=1, earthquake="synthetic", station="-", year=0)
    out = RN.run_record(pkg, prm, ch16, PG, loads, rec, 0.025, None, dt_max=0.01, free_vib_s=0.2, verbose=False)
    assert out["status"] == "completed" and out["stats"]["base_connections"]["n_springs"] == 5
    assert sorted(out["base_grav"]) == [0, 100, 101] and sorted(out["base_env"]) == [0, 100, 101]
    for n, e in out["base_env"].items():
        assert set(e["inst"]) == {"flexure", "shear", "j38"}
        assert e["Pc"] >= out["base_grav"][n]["P"] >= e["Pt"]
        assert max(e["inst"]["flexure"]["M"].values()) > max(out["base_grav"][n]["M"].values())


def test_pushover_records_base_forces_and_checks_them_at_the_target():
    from pushover import nonlinear_model as NM, hinge_models as HM, cli as PC
    pkg = _dyn_pkg()
    prm = json.loads(json.dumps(HM.load_params()))
    loads, table = NM.gravity_loads(pkg, prm, verbose=False)
    PG = NM.column_gravity_axials(pkg, loads)
    hinges, stats = NM.build_nonlinear(pkg, prm, PG, verbose=False)
    run = NM.pushover(pkg, hinges, "X", loads, prm, max_roof_drift=0.01, verbose=False, gravity_table=table, tail_strategies=())
    bf = run["rec"]["base_F"]
    assert len(bf) == len(run["rec"]["u"]) and sorted(bf[0]) == ["0", "100", "101"]
    out = PC.base_connections_nsp(pkg, prm, run, len(bf) - 1, "CP")
    assert out and len(out["rows"]) == 3 and out["worst"] > 0.0 and out["open_items"]


# --------------------------------------------------------------------------- live HR engine (STELTIC_ENGINE_DIR)
_GEN = r'''
import json, os, sys
root, out = sys.argv[1], sys.argv[2]
sys.path[:0] = [os.path.join(root, "steel_engine"), root, os.path.join(root, "tests")]
import base_connections as BC
import test_base_conn_export as T
json.dump(BC.base_connection_block(T._pkg(), T._cfg(), bases=BC.model_bases(T._cfg())), open(out, "w"), default=str)
'''


def test_live_engine_block_matches_the_fixture_and_plans(tmp_path):
    """With an HR engine that exports the block (STELTIC_ENGINE_DIR, steel_engine/base_connections.py), the block of
    its own test frame is regenerated in a separate interpreter and read by plan(); skipped for an older engine."""
    import subprocess
    eng = os.environ.get("STELTIC_ENGINE_DIR") or ""
    root = os.path.dirname(os.path.abspath(eng)) if eng else ""
    if not (eng and os.path.isfile(os.path.join(eng, "base_connections.py"))
            and os.path.isfile(os.path.join(root, "tests", "test_base_conn_export.py"))):
        pytest.skip("STELTIC_ENGINE_DIR has no base_connections export (HR engine before RF-31)")
    gen = tmp_path / "gen.py"; gen.write_text(_GEN, encoding="utf-8")
    out = tmp_path / "block.json"
    r = subprocess.run([sys.executable, str(gen), root, str(out)], capture_output=True, text=True, timeout=600, cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr[-2000:]
    live = json.load(open(out, encoding="utf-8"))
    ref = FIX["block"]
    assert live["schema"] == ref["schema"] == BC.SCHEMA
    assert {k: v["status"] for k, v in live["by_node"].items()} == {k: v["status"] for k, v in ref["by_node"].items()}
    for k, v in ref["by_node"].items():
        for a, ax in (v.get("axes") or {}).items():
            lx = live["by_node"][k]["axes"][a]
            assert lx["K_rot_kipin_per_rad"] == pytest.approx(ax["K_rot_kipin_per_rad"], rel=1e-6)
            assert lx["M_lower_kipin"] == pytest.approx(ax["M_lower_kipin"], rel=1e-6)
            assert lx["design_check"]["DC"] == pytest.approx(ax["design_check"]["DC"], rel=1e-6)
    pl = BC.plan(_pkg(mutate=lambda b: b.update(live)))
    assert pl["status"] == "used" and sorted(pl["nodes"]) == [0, 100, 101] and pl["open_items"]


def test_reports_show_the_base_checks_and_the_open_items():
    from nlrha import report as NR
    from pushover import report_supplement as RS, cli as PC
    X, pkg, meta, specs = _frame_pkg()
    acc = _eval(X, pkg, _base_recs(X))
    h = NR._base_connections_html(acc)
    assert "column-base connections" in h and "flexure_strong" in h and "never a pass" in h and "C-C5-1" in h
    assert NR._base_connections_html(dict(verdict={})) == ""
    p = _pkg(); pl = BC.plan(p)
    bf = {str(n): [120.0, {a: 800.0 for a in i["axes"]}, {"resultant": 10.0}] for n, i in pl["nodes"].items()}
    out = PC.base_connections_nsp(p, {}, {"rec": {"base_F": [bf, bf]}}, 1, "CP")
    h = RS._base_connections_html(out, "BSE-2N")
    assert "Column-base connections at BSE-2N" in h and "Open force-controlled items" in h and "anchor_concrete_tension" in h
