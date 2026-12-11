"""Scope fix B10 (area model-a): model replay omissions.

* rigidLink lines of model_opensees.py (the HR engine records them, engine3d.export_model) are replayed; a link whose
  constrained node is already constrained (a rigid-diaphragm slave) becomes a stiff element instead, reported;
* any other model command no rebuild replays is reported as an ERROR in the model warnings (not silently kept in
  ElasticModel.other);
* minor-axis end releases are honoured on the fibre path (they were on the IMK path through the native -release)."""
import json, os, sys, tempfile
from pathlib import Path
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
EX22 = os.path.join(ROOT, "examples", "Ex22_SMF")


def _prm():
    from pushover import hinge_models as HM
    prm = json.loads(json.dumps(HM.load_params(os.path.join(EX22, "hinge_params_ex22_aisc342.json"))))
    prm["beam_flexure"].pop("modifiers", None)
    return prm


MODEL = """import openseespy.opensees as ops
ops.wipe()
ops.model('basic', '-ndm', 3, '-ndf', 6)
ops.node(1, 0.0, 0.0, 0.0)
ops.node(2, 300.0, 0.0, 0.0)
ops.node(3, 0.0, 0.0, 168.0)
ops.node(4, 300.0, 0.0, 168.0)
ops.node(6, 150.0, 0.0, 168.0)
ops.node(7, 0.0, 0.0, 190.0)
ops.node(8, 300.0, 0.0, 190.0)
ops.fix(1, 1, 1, 1, 1, 1, 1)
ops.fix(2, 1, 1, 1, 1, 1, 1)
ops.fix(6, 0, 0, 1, 1, 1, 0)
ops.geomTransf('PDelta', 1, 0.0, 1.0, 0.0)
ops.geomTransf('Linear', 2, 0.0, 0.0, 1.0)
ops.element('elasticBeamColumn', 1, 1, 3, 38.8, 29000.0, 11200.0, 12.3, 548.0, 1530.0, 1)
ops.element('elasticBeamColumn', 2, 2, 4, 38.8, 29000.0, 11200.0, 12.3, 548.0, 1530.0, 1)
ops.element('elasticBeamColumn', 3, 3, 4, 22.4, 29000.0, 11200.0, 2.68, 2100.0, 82.5, 2)
ops.rigidDiaphragm(3, 6, 3, 4)
ops.mass(6, 1.0, 1.0, 0.0, 0.0, 0.0, 10000.0)
ops.node(9, 150.0, 0.0, 0.0)
ops.node(10, 150.0, 0.0, -20.0)
ops.fix(9, 1, 1, 1, 1, 1, 1)
ops.rigidLink('beam', 9, 10)
ops.rigidLink('beam', 3, 7)
ops.rigidLink('beam', 8, 4)
ops.section('Elastic', 99, 29000.0, 10.0, 100.0, 100.0, 11200.0, 1.0)
w2 = ops.eigen('-fullGenLapack', 1)
ops.eigen('-fullGenLapack', 1)
"""
SCHED = "ele_tag,member,section\n1,col,W14X132\n2,col,W14X132\n3,beam,W24X76\n"


def _pkg(root, model=MODEL, sched=SCHED):
    from pushover import package_reader as PR
    root = Path(root); (root / "design").mkdir(parents=True, exist_ok=True)
    (root / "model_opensees.py").write_text(model); (root / "design" / "member_schedule.csv").write_text(sched)
    m = PR.parse_model_script(root / "model_opensees.py")
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, R=8.0, Cd=5.5, Om0=3.0, Ie=1.0, system="SMF", W_kip=386.4)
    return PR.Package(root=root, name="r", model=m, schedule=PR.read_schedule(root / "design" / "member_schedule.csv"),
                      calc={}, basis=b, files={})


def test_parse_records_rigid_links_and_unreplayed_commands(tmp_path):
    from pushover import package_reader as PR
    pkg = _pkg(tmp_path)
    assert [tuple(a) for a in pkg.model.rigid_links] == [("beam", 9, 10), ("beam", 3, 7), ("beam", 8, 4)]
    assert [c for c, _ in pkg.model.unreplayed] == ["section"]               # eigen: an analysis command, not an error
    errs = PR.unreplayed_errors(pkg.model)
    assert any("ops.section" in e and e.startswith("ERROR") for e in errs)


def test_not_model_commands_are_not_errors_and_links_normalise():
    from pushover import package_reader as PR, constraints as CN
    assert "eigen" in PR.NOT_MODEL_COMMANDS and "rigidLink" not in PR.NOT_MODEL_COMMANDS
    assert CN.normalise_links([["bar", 1, 2], ("bar", 1, 2), ["Beam", "3", 4], ["x", 1, 2]]) == [("bar", 1, 2), ("beam", 3, 4)]


@pytest.mark.parametrize("plasticity", ["imk", "fibre"])
def test_rigid_links_replayed_or_converted(tmp_path, plasticity, monkeypatch):
    import openseespy.opensees as ops
    from pushover import nonlinear_model as NM
    for k in ("SNL_PLASTICITY", "SNL_MEMBER_NSEG"):
        monkeypatch.delenv(k, raising=False)
    pkg = _pkg(tmp_path)
    hinges, stats = NM.build_nonlinear(pkg, _prm(), {1: 10.0, 2: 10.0}, verbose=False, plasticity=plasticity)
    # 9 -> 10: both free of other constraints -> a true rigidLink; 3 -> 7: retained node 3 is a diaphragm slave (chained)
    # and 8 -> 4: constrained node 4 is a diaphragm slave -> both converted to stiff elastic elements
    assert stats["rigid_links"] == dict(constraints=1, converted=2)
    assert any("converted" in w for w in stats["model_warnings"])
    assert any(w.startswith("ERROR") and "ops.section" in w for w in stats["model_warnings"])
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1); ops.load(6, 10.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("UmfPack"); ops.test("NormDispIncr", 1e-10, 50)
    ops.algorithm("Newton"); ops.integrator("LoadControl", 1.0); ops.analysis("Static")
    assert ops.analyze(1) == 0
    # node 7 follows node 3 as a rigid offset 22 in above it: u7 = u3 + rot_y(3) * 22
    assert ops.nodeDisp(7, 1) == pytest.approx(ops.nodeDisp(3, 1) + ops.nodeDisp(3, 5) * 22.0, rel=1e-3, abs=1e-7)
    assert abs(ops.nodeDisp(10, 1)) + abs(ops.nodeDisp(10, 3)) < 1e-12                  # linked to a fixed node
    assert ops.nodeDisp(8, 1) == pytest.approx(ops.nodeDisp(4, 1) + ops.nodeDisp(4, 5) * 22.0, rel=1e-3, abs=1e-7)   # stiff offset
    ops.wipe()


def test_fibre_path_honours_minor_axis_release(tmp_path, monkeypatch):
    """Beam 3 released about its MINOR axis (Iz slot, -releasez 3) at both ends: under an out-of-plane (Y) push of the
    column tops the beam takes no weak-axis end moment in the fibre model, as in the elastic replay."""
    import openseespy.opensees as ops
    from pushover import nonlinear_model as NM
    for k in ("SNL_PLASTICITY", "SNL_MEMBER_NSEG"):
        monkeypatch.delenv(k, raising=False)
    model = "\n".join(l for l in MODEL.splitlines() if not l.startswith(("ops.rigidLink", "ops.section", "ops.rigidDiaphragm", "ops.mass", "ops.eigen", "w2",
                                                                         "ops.node(6,", "ops.fix(6,", "ops.node(7,", "ops.node(8,", "ops.node(9,", "ops.node(10,", "ops.fix(9,")))
    out = {}
    for rel in ("", ", '-releasez', 3"):
        mt = model.replace("82.5, 2)", "82.5, 2%s)" % rel) + "\nops.mass(3, 0.5, 0.5, 0.0, 0.0, 0.0, 0.0)\n"
        pkg = _pkg(tmp_path / ("r" if rel else "n"), model=mt)
        hinges, stats = NM.build_nonlinear(pkg, _prm(), {1: 10.0, 2: 10.0}, verbose=False, plasticity="fibre", member_nseg=2)
        ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1); ops.load(3, 0.0, 5.0, 0.0, 0.0, 0.0, 0.0)
        ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("UmfPack"); ops.test("NormDispIncr", 1e-10, 50)
        ops.algorithm("Newton"); ops.integrator("LoadControl", 1.0); ops.analysis("Static")
        assert ops.analyze(1) == 0
        f = ops.eleResponse(3, "localForce")                       # first fibre segment of beam 3, end i
        out[bool(rel)] = (abs(f[5]), stats["minor_released_ends"])
        ops.wipe()
    assert out[False][1] == 0 and out[True][1] == 2
    assert out[False][0] > 0.5                                      # continuous: the beam resists in plan
    assert out[True][0] < 1e-6 * max(out[False][0], 1.0) + 1e-6     # released: no weak-axis moment at the end
