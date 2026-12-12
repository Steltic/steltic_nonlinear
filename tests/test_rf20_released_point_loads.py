"""RF-20 (Ex8 loop 1, 2026-12-12): member gravity on a natively released elasticBeamColumn.

OpenSees 3.8.0 condenses a full-length -beamUniform load at a -releasey / -releasez end but not a -beamPoint load, so
on the IMK path every pinned gravity beam pushed its fixed-end moments into its columns (Ex8 ele 47: 1137 kip-in of
minor-axis gravity moment at P = 38 kip). member_gravity now applies the point-load part on such elements as the
statically equivalent nodal loads of the released element. Reference: the same frame with the pin modelled as a
zeroLength element (no native release), loaded with the plain element loads, which is exact."""
import math

import pytest

ops = pytest.importorskip("openseespy.opensees")

from pushover import member_gravity as MG  # noqa: E402

H, LY, LX = 156.0, 360.0, 300.0
E, G = 29000.0, 11200.0
COL = (15.6, 1.94, 57.7, 541.0)          # A, J, Iy, Iz  (W14X53-like; strong axis in Iz)
BEAM = (14.7, 1.14, 984.0, 24.9)         # A, J, Iy, Iz  (W21X50-like; strong axis in Iy, transf vecxz = Z)
PROFILE = [("u", 0.0, 0.4, 0.04), ("u", 0.4, 1.0, 0.12), ("pt", 0.3, 7.0)]      # fractions of L; non-uniform + a point


def _profile(L):
    out = []
    for pc in PROFILE:
        out.append(("u", pc[1] * L, pc[2] * L, pc[3]) if pc[0] == "u" else ("pt", pc[1] * L, pc[2]))
    return out


def _frame(code_a, code_b, reference):
    """Two columns' tops joined by beam A (along Y) and beam B (along X), both 'pinned' by release codes."""
    ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
    MG.clear_native_releases()
    pts = {1: (0, 0, 0), 2: (0, LY, 0), 3: (LX, 0, 0), 11: (0, 0, H), 12: (0, LY, H), 13: (LX, 0, H)}
    for n, p in pts.items():
        ops.node(n, *p)
    for n in (1, 2, 3):
        ops.fix(n, 1, 1, 1, 1, 1, 1)
    ops.geomTransf("Linear", 2, 0.0, 1.0, 0.0)
    ops.geomTransf("Linear", 3, 0.0, 0.0, 1.0)
    for t, (i, j) in {101: (1, 11), 102: (2, 12), 103: (3, 13)}.items():
        ops.element("elasticBeamColumn", t, i, j, COL[0], E, G, COL[1], COL[2], COL[3], 2)
    ops.uniaxialMaterial("Elastic", 900, 1.0e10)        # 1e12 is ill-conditioned (~1e-5 noise)
    geom = {}
    nd = 50
    for tag, (n1, n2), code, rot in ((201, (11, 12), code_a, 4), (202, (11, 13), code_b, 5)):
        a, b = n1, n2
        if reference:
            # pin by zeroLength: rigid on every DOF except the beam's strong-axis rotation (global X for the Y beam,
            # global Y for the X beam); the beam itself carries no release
            for end, node in ((1, n1), (2, n2)):
                if code in (end, 3):
                    nd += 1
                    ops.node(nd, *pts[node])
                    dirs = [d for d in range(1, 7) if d != rot]
                    ops.element("zeroLength", 300 + nd, node, nd, "-mat", *([900] * len(dirs)), "-dir", *dirs)
                    if end == 1:
                        a = nd
                    else:
                        b = nd
            ops.element("elasticBeamColumn", tag, a, b, BEAM[0], E, G, BEAM[1], BEAM[2], BEAM[3], 3)
        else:
            rel = ["-releasey", code] if code else []
            ops.element("elasticBeamColumn", tag, a, b, BEAM[0], E, G, BEAM[1], BEAM[2], BEAM[3], 3, *rel)
            MG.note_native_release(tag, a, b, rel)
        L = math.dist(pts[n1], pts[n2])
        geom[tag] = (list(pts[n1]), list(pts[n2]), n1, n2)
    loads = MG.GravityLoads(members={201: _profile(LY), 202: _profile(LX)}, geom=geom)
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1)
    rep = MG.apply_member_loads(ops, loads)
    ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("BandGeneral")
    ops.test("NormDispIncr", 1e-12, 20); ops.algorithm("Linear"); ops.integrator("LoadControl", 1.0); ops.analysis("Static")
    assert ops.analyze(1) == 0
    ops.reactions()
    out = dict(rep=rep, cols={t: list(ops.eleResponse(t, "localForce")) for t in (101, 102, 103)},
               disp={n: list(ops.nodeDisp(n)) for n in (11, 12, 13)}, Rz=sum(ops.nodeReaction(n, 3) for n in (1, 2, 3)))
    return out


def _close(a, b, tol):
    return all(abs(x - y) <= tol * (1.0 + abs(y)) for x, y in zip(a, b))


@pytest.mark.parametrize("code_a,code_b", [(3, 3), (1, 2), (2, 1), (3, 1)])
def test_released_beam_matches_zero_length_pin_reference(code_a, code_b):
    nat = _frame(code_a, code_b, reference=False)
    ref = _frame(code_a, code_b, reference=True)
    assert nat["rep"]["released_point_nodal"] > 0 and ref["rep"]["released_point_nodal"] == 0
    for t in (101, 102, 103):
        assert _close(nat["cols"][t], ref["cols"][t], 1e-5), (t, nat["cols"][t], ref["cols"][t])
    for n in (11, 12, 13):
        assert _close(nat["disp"][n], ref["disp"][n], 1e-5), (n, nat["disp"][n], ref["disp"][n])
    assert abs(nat["Rz"] - ref["Rz"]) <= 1e-6 * abs(ref["Rz"])


def test_fully_pinned_beams_put_no_gravity_moment_into_the_column():
    """The Ex8 symptom: both beams pinned at both ends -> the corner column carries axial force only."""
    nat = _frame(3, 3, reference=False)
    lf = nat["cols"][101]
    assert lf[0] > 1.0                                             # compression from the two beams
    assert max(abs(lf[4]), abs(lf[5]), abs(lf[10]), abs(lf[11])) < 1e-6 * lf[0] * H


def test_unreleased_beam_keeps_element_point_loads():
    nat = _frame(0, 0, reference=False)
    assert nat["rep"]["released_point_nodal"] == 0 and not MG.NATIVE_RELEASES


def test_registry_is_checked_against_the_current_end_nodes():
    ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
    MG.clear_native_releases()
    ops.node(1, 0, 0, 0); ops.node(2, 0, 100, 0); ops.node(3, 0, 200, 0)
    ops.geomTransf("Linear", 3, 0.0, 0.0, 1.0)
    ops.element("elasticBeamColumn", 7, 1, 2, *BEAM[:1], E, G, *BEAM[1:], 3)
    MG.note_native_release(7, 2, 3, ["-releasey", 3])            # stale entry: other nodes
    assert MG.native_release(ops, 7) is None
    MG.note_native_release(7, 1, 2, ["-releasey", 3])
    assert MG.native_release(ops, 7) == {"y": 3}
    MG.note_native_release(7, 1, 2, [])                           # rebuilt without a release
    assert MG.native_release(ops, 7) is None


def test_opensees_beampoint_on_a_native_release_is_not_condensed():
    """Documents the upstream behaviour RF-20 works around (skipped if a later OpenSees condenses it)."""
    ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
    ops.node(1, 0, 0, 0); ops.node(2, 0, 360, 0); ops.node(11, 0, 0, 0); ops.node(12, 0, 360, 0)
    for n in (11, 12):
        ops.fix(n, 1, 1, 1, 1, 1, 1)
    for n in (1, 2):
        ops.fix(n, 1, 1, 1, 0, 1, 1)
    ops.uniaxialMaterial("Elastic", 1, 1.0e5)
    ops.element("zeroLength", 21, 11, 1, "-mat", 1, "-dir", 4); ops.element("zeroLength", 22, 12, 2, "-mat", 1, "-dir", 4)
    ops.geomTransf("Linear", 3, 0.0, 0.0, 1.0)
    ops.element("elasticBeamColumn", 5, 1, 2, BEAM[0], E, G, BEAM[1], BEAM[2], BEAM[3], 3, "-releasey", 3)
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1)
    ops.eleLoad("-ele", 5, "-type", "-beamPoint", 0.0, -19.2, 0.5, 0.0)
    ops.system("BandGeneral"); ops.numberer("RCM"); ops.constraints("Plain"); ops.integrator("LoadControl", 1.0)
    ops.algorithm("Linear"); ops.analysis("Static"); ops.analyze(1)
    m = abs(ops.eleResponse(21, "force")[3])
    if m < 1e-6:
        pytest.skip("this OpenSees build condenses -beamPoint at a native release; RF-20 stays correct either way")
    assert abs(m - 19.2 * 360 / 8) < 1e-3                         # the full fixed-end moment P L / 8 reaches the joint
