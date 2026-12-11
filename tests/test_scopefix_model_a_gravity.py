"""Scope fix B3 / B4 / B30 (area model-a): gravity on the beams, no share lost at the Z-fixed centre-of-mass node,
and the ASCE 41-23 Eq. (7-3) NSP gravity combination (grounded: plan nlfix-model-a-001 q3r1, q4, q7r1, q7r2).

Synthetic package: 2 x 1 bays (360 x 300 in), one storey 168 in, written the way the HR engine writes it -- master
199999 and an OFFSET centre-of-mass node 199998, both fixed (0, 0, 1, 1, 1, 0), the CoM node slaved by its own
rigidDiaphragm call and carrying the level mass."""
import json, math, os, pickle, sys
from pathlib import Path
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
EX22 = os.path.join(ROOT, "examples", "Ex22_SMF")

COL = "38.8, 29000.0, 11200.0, 12.3, 548.0, 1530.0, 1"           # W14X132: Iy 548 (minor), Iz 1530 (major)
BMX = "22.4, 29000.0, 11200.0, 2.68, 2100.0, 82.5, 2"            # W24X76: Iy 2100 (major), Iz 82.5
BMY = "22.4, 29000.0, 11200.0, 2.68, 2100.0, 82.5, 3"


def _model_text(com=True, roof_mass=1.0):
    L = ["import openseespy.opensees as ops", "ops.wipe()", "ops.model('basic', '-ndm', 3, '-ndf', 6)"]
    xs, ys = (0.0, 360.0, 720.0), (0.0, 300.0)
    tag = lambda k, i, j: k * 100000 + i * 100 + j
    for k, z in ((1, 0.0), (2, 168.0)):
        for i, x in enumerate(xs):
            for j, y in enumerate(ys):
                L.append("ops.node(%d, %r, %r, %r)" % (tag(k, i, j), x, y, z))
    for i in range(3):
        for j in range(2):
            L.append("ops.fix(%d, 1, 1, 1, 1, 1, 1)" % tag(1, i, j))
    L += ["ops.node(299999, 360.0, 150.0, 168.0)", "ops.fix(299999, 0, 0, 1, 1, 1, 0)",
          "ops.geomTransf('PDelta', 1, 0.0, 1.0, 0.0)", "ops.geomTransf('Linear', 2, 0.0, 0.0, 1.0)",
          "ops.geomTransf('Linear', 3, 0.0, 0.0, 1.0)"]
    e = 0; sched = ["ele_tag,member,section"]
    for i in range(3):
        for j in range(2):
            e += 1; L.append("ops.element('elasticBeamColumn', %d, %d, %d, %s)" % (e, tag(1, i, j), tag(2, i, j), COL)); sched.append("%d,col,W14X132" % e)
    for j in range(2):
        for i in range(2):
            e += 1; L.append("ops.element('elasticBeamColumn', %d, %d, %d, %s)" % (e, tag(2, i, j), tag(2, i + 1, j), BMX)); sched.append("%d,beam,W24X76" % e)
    for i in range(3):
        e += 1; L.append("ops.element('elasticBeamColumn', %d, %d, %d, %s)" % (e, tag(2, i, 0), tag(2, i, 1), BMY)); sched.append("%d,beam,W24X76" % e)
    sl = [tag(2, i, j) for i in range(3) for j in range(2)]
    L.append("ops.rigidDiaphragm(3, 299999, %s)" % ", ".join(map(str, sl)))
    if com:
        L += ["ops.node(299998, 400.0, 140.0, 168.0)", "ops.fix(299998, 0, 0, 1, 1, 1, 0)", "ops.rigidDiaphragm(3, 299999, 299998)",
              "ops.mass(299998, %r, %r, 0.0, 0.0, 0.0, 50000.0)" % (roof_mass, roof_mass), "ops.mass(299999, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)"]
    else:
        L.append("ops.mass(299999, %r, %r, 0.0, 0.0, 0.0, 50000.0)" % (roof_mass, roof_mass))
    return "\n".join(L) + "\n", "\n".join(sched) + "\n"


def _pkg(tmp_path, com=True, cfg=None):
    from pushover import package_reader as PR
    root = Path(tmp_path)
    (root / "design").mkdir(parents=True, exist_ok=True)
    mt, st = _model_text(com)
    (root / "model_opensees.py").write_text(mt); (root / "design" / "member_schedule.csv").write_text(st)
    if cfg:
        (root / "cfg.py").write_text(cfg)
    m = PR.parse_model_script(root / "model_opensees.py")
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, R=8.0, Cd=5.5, Om0=3.0, Ie=1.0, system="SMF", W_kip=386.4, L_floor_psf=50.0)
    return PR.Package(root=root, name="g", model=m, schedule=PR.read_schedule(root / "design" / "member_schedule.csv"),
                      calc={}, basis=b, files={})


def _prm(**g):
    from pushover import hinge_models as HM
    prm = json.loads(json.dumps(HM.load_params(os.path.join(EX22, "hinge_params_ex22_aisc342.json"))))
    prm["beam_flexure"].pop("modifiers", None)
    prm.setdefault("gravity_for_pushover", {}).update(g)
    return prm


def _end_i_moment(ops, tag):
    f = ops.eleResponse(tag, "localForce")                      # [N V2 V3 T M2 M3] at end i, then end j
    return max(abs(f[4]), abs(f[5]))


# --------------------------------------------------------------------------- B4
def test_com_node_takes_no_gravity_and_reactions_balance(tmp_path):
    import openseespy.opensees as ops
    from pushover import nonlinear_model as NM
    pkg = _pkg(tmp_path)
    assert 299998 in pkg.model.diaphragms[0][2]                     # merged into the slave list (as HR13)
    loads, table = NM.gravity_loads(pkg, _prm(), verbose=False)
    assert 299998 not in loads and 299999 not in loads
    PG = NM.column_gravity_axials(pkg, loads)
    chk = loads.meta["reaction_check"]
    assert chk["ok"] and abs(chk["lost_pct"]) < 1e-6
    assert ops.nodeReaction(299998, 3) == pytest.approx(0.0, abs=1e-9)
    assert sum(PG.values()) == pytest.approx(table[0]["QG_kip"], rel=1e-3)
    ops.wipe()


def test_reaction_check_catches_a_lost_share(tmp_path):
    from pushover import nonlinear_model as NM, member_gravity as MG
    pkg = _pkg(tmp_path)
    loads, _ = NM.gravity_loads(pkg, _prm(), verbose=False)
    loads[299998] = -50.0                                          # what the base code did: a share on the CoM node
    with pytest.raises(RuntimeError, match="equilibrium check failed"):
        NM.column_gravity_axials(pkg, loads)
    with pytest.raises(RuntimeError, match="B4 guard"):
        MG.distribute(pkg, [dict(k=1, z=168.0, bays=[], nodal={299998: 1.0})])


# --------------------------------------------------------------------------- B30
def test_nsp_gravity_is_eq_7_3_and_job_configurable(tmp_path):
    from pushover import nonlinear_model as NM
    pkg = _pkg(tmp_path, cfg="cfg = dict(L_floor=50.0, Lr=20.0)\n")
    WD = 1.0 * 386.4
    prm = _prm()
    loads, t = NM.gravity_loads(pkg, prm, verbose=False)
    assert t[0]["QG_kip"] == pytest.approx(WD, abs=0.05)             # roof level: QD only (roof live excluded, 7.2.3.2)
    assert "Eq. 7-3" in prm["gravity_for_pushover"]["expr_used"] and "QG = QD + QL + QS" in prm["gravity_for_pushover"]["expr_used"]
    # job setting reproducing the old linear-procedure form 1.1(QD + 0.25 QL) with the roof live load
    loads2, t2 = NM.gravity_loads(pkg, _prm(multiplier=1.1, roof_live=True), verbose=False)
    area = 720.0 * 300.0 / 144.0
    assert t2[0]["QG_kip"] == pytest.approx(1.1 * (WD + 0.25 * 20.0 * area / 1000.0), abs=0.1)
    assert loads2.total_kip() == pytest.approx(t2[0]["QG_kip"], abs=0.1)


def test_snow_threshold_7_2_3_3(tmp_path):
    from pushover import nonlinear_model as NM
    area = 720.0 * 300.0 / 144.0
    hi = _pkg(tmp_path / "hi", cfg="cfg = dict(L_floor=50.0, Lr=20.0, snow=60.0)\n")
    _, t = NM.gravity_loads(hi, _prm(), verbose=False)
    assert t[0]["QS_kip"] == pytest.approx(0.15 * 60.0 * area / 1000.0, abs=0.05)
    lo = _pkg(tmp_path / "lo", cfg="cfg = dict(L_floor=50.0, Lr=20.0, snow=30.0)\n")
    _, t = NM.gravity_loads(lo, _prm(), verbose=False)
    assert t[0]["QS_kip"] == 0.0                                    # permitted zero at or below 45 psf
    _, t = NM.gravity_loads(lo, _prm(snow_at_or_below_threshold="include"), verbose=False)
    assert t[0]["QS_kip"] == pytest.approx(0.15 * 30.0 * area / 1000.0, abs=0.05)


# --------------------------------------------------------------------------- B3
def test_two_way_tributary_conserves_bay_load_and_loads_the_beams(tmp_path):
    from pushover import nonlinear_model as NM
    pkg = _pkg(tmp_path)
    loads, t = NM.gravity_loads(pkg, _prm(), verbose=False)
    assert loads.nodal_total_kip() == pytest.approx(0.0, abs=1e-9)
    assert loads.member_total_kip() == pytest.approx(t[0]["QG_kip"], abs=0.05)
    # interior Y girder (tag 12, x = 360) takes two triangles; the edge Y girders (11, 13) one each
    tot = {tag: sum(pc[3] * (pc[2] - pc[1]) for pc in pcs) for tag, pcs in loads.members.items()}
    assert tot[12] == pytest.approx(tot[11] + tot[13], rel=1e-9)
    q = t[0]["QG_kip"] / (720.0 * 300.0)
    assert tot[11] == pytest.approx(q * 300.0 * 150.0 / 2.0, rel=1e-6)     # triangle, height 150 in (bay 360 x 300)


def test_member_loads_give_beam_gravity_moments_elastic_and_nonlinear(tmp_path, monkeypatch):
    import openseespy.opensees as ops
    from pushover import nonlinear_model as NM
    pkg = _pkg(tmp_path)
    prm = _prm()
    loads, _ = NM.gravity_loads(pkg, prm, verbose=False)
    PG = NM.column_gravity_axials(pkg, loads)
    M_el = _end_i_moment(ops, 7)                                      # X beam, bay 1, y = 0, exterior end
    assert M_el > 100.0                                              # kip-in: the beam carries gravity moment now
    nodal, _ = NM.gravity_loads(pkg, _prm(distribution="nodal"), verbose=False)
    NM.column_gravity_axials(pkg, nodal)
    assert _end_i_moment(ops, 7) < 0.05 * M_el                    # the old idealisation: essentially none
    assert nodal.total_kip() == pytest.approx(loads.total_kip(), rel=1e-6)
    for plasticity, nseg in (("imk", 1), ("fibre", 4), ("fibre", 1)):
        for k in ("SNL_PLASTICITY", "SNL_MEMBER_NSEG"):
            monkeypatch.delenv(k, raising=False)
        hinges, stats = NM.build_nonlinear(pkg, prm, PG, verbose=False, plasticity=plasticity, member_nseg=nseg)
        assert NM._apply_gravity(loads) == 0
        chk = loads.meta["checks"][-1]
        assert chk["ok"] and not chk["unmapped_beams"], chk
        ops.reactions()
        Rz = sum(ops.nodeReaction(n, 3) for n in loads.meta["support_nodes"])
        assert Rz == pytest.approx(loads.total_kip(), rel=1e-4)
        # beam hinge (or fibre end) moment within 10% of the elastic replay at gravity (hinges elastic at this load)
        M_nl = _end_i_moment(ops, 7)                                  # IMK interior element / first fibre segment
        assert M_nl == pytest.approx(M_el, rel=0.05), (plasticity, nseg, M_nl, M_el)
        ops.wipe()


def test_ch16_gravity_members_keep_totals_and_pickle(tmp_path):
    from nlrha import model as MD
    pkg = _pkg(tmp_path, cfg="cfg = dict(L_floor=50.0, Lr=20.0)\n")
    ch16 = json.load(open(os.path.join(ROOT, "nlrha", "ch16_params.json")))
    loads, tab, split = MD.ch16_gravity(pkg, ch16)
    assert 299998 not in loads and loads.total_kip() == pytest.approx(sum(r["QG_kip"] for r in tab), abs=0.1)
    assert loads.member_total_kip() > 0.99 * loads.total_kip()
    ch16n = json.loads(json.dumps(ch16)); ch16n["gravity"]["distribution"] = "nodal"
    ln, tabn, _ = MD.ch16_gravity(pkg, ch16n)
    assert ln.member_total_kip() == 0.0 and ln.total_kip() == pytest.approx(loads.total_kip(), rel=1e-9)
    rt = pickle.loads(pickle.dumps(loads))
    assert rt.members == loads.members and dict(rt) == dict(loads) and rt.total_kip() == pytest.approx(loads.total_kip())
