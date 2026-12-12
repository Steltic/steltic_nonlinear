"""member_gravity.py -- gravity on the beams (scope fix B3) without lost shares (B4), with an equilibrium check.

Earlier builds lumped each level's gravity at nodes: the NSP spread QG equally over EVERY diaphragm slave (including
the Z-fixed centre-of-mass node cmtag(k) the HR engine adds where the master is not at the centre of mass, whose share
went straight into its support -- B4), and the NLRHA lumped each framed bay at its column corners. Either way the beams
carried no gravity moment or shear, so beam-hinge demands in the push and the records missed the gravity moment that
an engineer (and the linear design) expects (B3; Ex20 needed a job-local framed-gravity overlay for it).

Here each level's gravity, with the SAME totals as before (dead = the recorded seismic weight of the level, live per
the analysis' own rule), is distributed bay by bay over the framed floor plate of nlrha/gravity.py (bays whose four
column-line corners exist on the level):
  * each bay's load goes to its four edges by the two-way 45-degree tributary (an edge of length L between bays of
    depth D takes q * min(t, L - t, D/2) per unit length; the four edges sum exactly to the bay load);
  * an edge's load is applied as element loads on the package beam(s) lying on that edge (any beam that runs along
    the edge line, whatever its own span); the parts of an edge with no beam (a missing edge beam, a raw truss chord)
    go to the edge's two corner nodes as statically equivalent nodal loads, and the table says how much;
  * no load ever goes to a diaphragm master or a node fixed in Z (gravity_excluded_nodes, B4);
  * P_G (the column axial gravity of the hinge models) comes from the same loads (column_gravity_axials).
The HR static model's one-way deck / modelled infill load path (steltic_ddm/loads.py, used by the DDM) needs the HR
engine and the executed cfg inside the NSP / NLRHA, which do not depend on the engine; it is not used here, and a
one-way deck building gets the two-way bay distribution (disclosed in `method`).

`mode = "nodal"` keeps the old point-load idealisation (each bay lumped at its column corners) -- an option, disclosed.

Applying the loads (apply_member_loads): the nonlinear models subdivide a package beam (IMK interior element, RBS
7-segment remesh, fibre sub-elements, ConcentratedPlasticity FBC); the loads are therefore mapped onto whatever line
elements of the CURRENT OpenSees domain lie on the package beam (both end nodes on the beam segment), with the global
-Z load projected on each element's own local axes (eleResponse xaxis/yaxis/zaxis). Each element takes the uniform
part of its profile (the lowest of 8 slice intensities) as beamUniform, exact in every formulation, and the rest (the
trapezoid / triangle shape) as point loads at the 8 slice centroids. A beam with no domain element (should not
happen) gets its load as simple-span reactions at its end nodes, reported. After the load steps one zero-increment
step restores equilibrium: forceBeamColumn element loads are not in the first-iteration residual, so a displacement-
increment test can otherwise report convergence before the element loads have acted.

RF-20 (Ex8 loop 1, 2026-12-12): OpenSees 3.8.0's elasticBeamColumn with a NATIVE end release (-releasey / -releasez)
condenses a plain full-length -beamUniform element load, but not a -beamPoint load (nor a partial -beamUniform a/b):
the released end keeps the full fixed-end moment, which goes into the joint. On the IMK path every pinned gravity beam
therefore pushed its fixed-end moments into its columns (Ex8 ele 47: 1137 kip-in minor-axis gravity moment at 38 kip;
0.3 kip-in on the fibre path, which models the pin as a zeroLength). The builders now register every element they
create with a native release (note_native_release); on such an element the point-load part of the profile is applied
as the statically equivalent nodal loads of the RELEASED element (fixed-end forces condensed on the released
rotations), exact for the joint and for any hinge at the other end. The uniform part stays a -beamUniform load.

check_reactions: the vertical reactions at the real supports (fixed nodes that are not diaphragm masters / slaves)
must equal the applied gravity within 1% (B4) -- column_gravity_axials raises otherwise.
"""
from __future__ import annotations
import math

TOL = 1.0                  # in: geometric tolerance (a node on a beam line / at a level)
NSLICE = 16                # slices per bay edge for the tributary profile
NPT_ELASTIC = 8            # slices per element for the non-uniform part of a profile (point loads)
REACTION_TOL = 0.01        # 1% of the applied gravity


# RF-20: elements built with a native moment release, {domain tag: (n1, n2, {"y": code, "z": code})}; cleared by every
# model build (clear_native_releases) and checked against the element's current end nodes before use.
NATIVE_RELEASES = {}


def clear_native_releases():
    NATIVE_RELEASES.clear()


def note_native_release(tag, n1, n2, rel):
    """Register an elasticBeamColumn built with `rel` (OpenSees -releasey / -releasez flags, code 1 = I, 2 = J, 3 = both)."""
    codes = {}
    rel = list(rel or [])
    for flag, ax in (("-releasey", "y"), ("-releasez", "z")):
        if flag in rel:
            try:
                c = int(rel[rel.index(flag) + 1])
            except (ValueError, IndexError):
                c = 0
            if c in (1, 2, 3):
                codes[ax] = c
    if codes:
        NATIVE_RELEASES[int(tag)] = (int(n1), int(n2), codes)
    else:
        NATIVE_RELEASES.pop(int(tag), None)


def native_release(ops, t):
    """The release codes of domain element t if it was built with a native release and still has those end nodes."""
    r = NATIVE_RELEASES.get(int(t))
    if not r:
        return None
    try:
        nodes = list(ops.eleNodes(t))
    except Exception:                                            # noqa: BLE001
        return None
    return r[2] if nodes[:2] == [r[0], r[1]] else None


def _condensed_fixed_end(Q, a, L, code):
    """Fixed-end forces (on the element, in the (v, theta) convention of a load Q in +v at a from end i) of a prismatic
    Euler-Bernoulli member, condensed on the released end rotations (code 1 = i, 2 = j, 3 = both; 0 = none).
    Returns [V_i, M_i, V_j, M_j]."""
    b = L - a
    q = [-Q * b * b * (3 * a + b) / L ** 3, -Q * a * b * b / L ** 2, -Q * a * a * (a + 3 * b) / L ** 3, Q * a * a * b / L ** 2]
    K = [[12.0, 6 * L, -12.0, 6 * L], [6 * L, 4 * L * L, -6 * L, 2 * L * L], [-12.0, -6 * L, 12.0, -6 * L], [6 * L, 2 * L * L, -6 * L, 4 * L * L]]
    r = {1: [1], 2: [3], 3: [1, 3]}.get(code, [])
    if not r:
        return q
    if len(r) == 1:
        k = r[0]
        f = q[k] / K[k][k]
        return [q[m] - K[m][k] * f for m in range(4)]
    # both rotations released: solve the 2x2 system K_rr x = q_r
    a11, a12, a21, a22 = K[1][1], K[1][3], K[3][1], K[3][3]
    det = a11 * a22 - a12 * a21
    x1 = (a22 * q[1] - a12 * q[3]) / det
    x3 = (-a21 * q[1] + a11 * q[3]) / det
    return [q[m] - K[m][1] * x1 - K[m][3] * x3 for m in range(4)]


def released_point_nodal(ops, t, Qx, Qy, Qz, xL, codes, xa, ya, za):
    """RF-20: a point load (local components Qx, Qy, Qz at xL of element t) on an element with native releases, applied
    as the statically equivalent nodal loads of the released element (ops.load at its two end nodes, global axes)."""
    n1, n2 = list(ops.eleNodes(t))[:2]
    c1, c2 = ops.nodeCoord(n1), ops.nodeCoord(n2)
    L = math.dist(c1, c2)
    a = min(max(xL, 0.0), 1.0) * L
    F = {n1: [0.0] * 6, n2: [0.0] * 6}
    def add(node, vec, val, off):
        for i in range(3):
            F[node][off + i] -= val * vec[i]                     # nodal load = - fixed-end force
    # local y load: bending about local z (release code "z"); (v, theta_z) convention
    qy = _condensed_fixed_end(Qy, a, L, codes.get("z", 0))
    add(n1, ya, qy[0], 0); add(n1, za, qy[1], 3); add(n2, ya, qy[2], 0); add(n2, za, qy[3], 3)
    # local z load: bending about local y (release code "y"); theta_y = -dw/dx, so M_y = -M' of the (w, theta') convention
    qz = _condensed_fixed_end(Qz, a, L, codes.get("y", 0))
    add(n1, za, qz[0], 0); add(n1, ya, -qz[1], 3); add(n2, za, qz[2], 0); add(n2, ya, -qz[3], 3)
    # axial component: lever rule (axial is never released)
    add(n1, xa, -Qx * (L - a) / L, 0); add(n2, xa, -Qx * a / L, 0)
    for n, f in F.items():
        ops.load(n, *f)


class GravityLoads(dict):
    """{node: Pz kip (negative = down)} -- the nodal part, so every caller that iterates the dict as before still works --
    plus `members` {package element tag: [("u", s0, s1, w kip/in), ("pt", s, P kip)]} (downward positive, s in inches
    from the element's n1) and `geom` {tag: (p1, p2)} for the mapping, and `meta` (method, per-level split, checks)."""

    def __init__(self, nodal=None, members=None, geom=None, meta=None):
        super().__init__(nodal or {})
        self.members = members or {}
        self.geom = geom or {}
        self.meta = meta or {}

    def nodal_total_kip(self):
        return -sum(self.values())

    def member_total_kip(self):
        tot = 0.0
        for pcs in self.members.values():
            for pc in pcs:
                tot += pc[3] * (pc[2] - pc[1]) if pc[0] == "u" else pc[2]
        return tot

    def total_kip(self):
        return self.nodal_total_kip() + self.member_total_kip()

    def __reduce__(self):                                    # pickles into the NLRHA worker processes
        return (GravityLoads, (dict(self), self.members, self.geom, self.meta))


def gravity_excluded_nodes(pkg):
    from nlrha import gravity as GR
    return GR.gravity_excluded_nodes(pkg)


def support_nodes(pkg):
    """Real supports: fixed nodes that are neither diaphragm masters nor diaphragm slaves (the CoM node is a slave)."""
    dia = set()
    for _p, master, slaves in pkg.model.diaphragms:
        dia.add(master); dia.update(slaves)
    return sorted(t for t, fl in pkg.model.fixes.items() if t not in dia and any(int(v) for v in fl[:3]))


# --------------------------------------------------------------------------- distribution
def _level_beams(pkg, z):
    from pushover import nonlinear_model as NM
    nodes = pkg.model.nodes
    out = []
    for e in pkg.model.elements:
        if "etype" in e or NM.member_kind(pkg, e) != "beam":
            continue
        p1, p2 = nodes[e["n1"]], nodes[e["n2"]]
        if abs(p1[2] - z) > TOL or abs(p2[2] - z) > TOL:
            continue
        out.append((e["tag"], p1, p2))
    return out


def _edge_beams(beams, a, b):
    """Beams lying on the edge line a->b (plan), with the edge parameter range [t0, t1] they cover and the map t -> s
    (s measured from the beam's n1)."""
    ax, ay = a; bx, by = b
    L = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / L, (by - ay) / L
    out = []
    for tag, p1, p2 in beams:
        d1 = abs((p1[0] - ax) * uy - (p1[1] - ay) * ux); d2 = abs((p2[0] - ax) * uy - (p2[1] - ay) * ux)
        if d1 > TOL or d2 > TOL:
            continue
        t1 = (p1[0] - ax) * ux + (p1[1] - ay) * uy; t2 = (p2[0] - ax) * ux + (p2[1] - ay) * uy
        lo, hi = max(min(t1, t2), 0.0), min(max(t1, t2), L)
        if hi - lo <= 1e-6:
            continue
        out.append((tag, lo, hi, t1, 1.0 if t2 >= t1 else -1.0))
    return L, out


def distribute(pkg, levels, mode="members", nslice=NSLICE):
    """levels: [dict(k, z, bays=[dict(x0, x1, y0, y1, corners, column_corners, W_kip)], nodal={node: kip down})].
    Returns GravityLoads (nodal part negative = down) and fills each level dict with members_kip / nodal_kip /
    edge_nodal_kip (the share of edges without a beam)."""
    excl = gravity_excluded_nodes(pkg)
    nodes = pkg.model.nodes
    nodal, members, geom = {}, {}, {}

    def add_node(n, P):
        if n in excl:
            raise RuntimeError("gravity share assigned to excluded node %s (master / Z-fixed) -- B4 guard" % n)
        nodal[n] = nodal.get(n, 0.0) - P

    for lv in levels:
        lv.setdefault("members_kip", 0.0); lv.setdefault("nodal_kip", 0.0); lv.setdefault("edge_nodal_kip", 0.0)
        for n, P in (lv.get("nodal") or {}).items():
            if P:
                add_node(n, P); lv["nodal_kip"] += P
        if not lv.get("bays"):
            continue
        beams = _level_beams(pkg, lv["z"]) if mode == "members" else []
        for b in lv["bays"]:
            W = float(b.get("W_kip") or 0.0)
            if W <= 0.0:
                continue
            if mode != "members":
                tgt = b.get("column_corners") or list(b["corners"])
                for n in tgt:
                    add_node(n, W / len(tgt))
                lv["nodal_kip"] += W
                continue
            dx, dy = b["x1"] - b["x0"], b["y1"] - b["y0"]
            q = W / (dx * dy)
            n00, n10, n01, n11 = b["corners"]
            edges = (((b["x0"], b["y0"]), (b["x1"], b["y0"]), n00, n10, dy),
                     ((b["x0"], b["y1"]), (b["x1"], b["y1"]), n01, n11, dy),
                     ((b["x0"], b["y0"]), (b["x0"], b["y1"]), n00, n01, dx),
                     ((b["x1"], b["y0"]), (b["x1"], b["y1"]), n10, n11, dx))
            for a, c, na, nc, D in edges:
                L, on = _edge_beams(beams, a, c)
                h = L / nslice
                for i in range(nslice):
                    t0, t1 = i * h, (i + 1) * h
                    # exact integral of q * min(t, L - t, D/2) over [t0, t1] (piecewise linear)
                    P = q * _trib_int(t0, t1, L, D / 2.0)
                    if P <= 0.0:
                        continue
                    left = P
                    for tag, lo, hi, tb, sg in on:
                        ov0, ov1 = max(t0, lo), min(t1, hi)
                        if ov1 - ov0 <= 1e-9:
                            continue
                        Pi = P * (ov1 - ov0) / h
                        s0, s1 = sorted((sg * (ov0 - tb), sg * (ov1 - tb)))
                        members.setdefault(tag, []).append(("u", s0, s1, Pi / (s1 - s0)))
                        left -= Pi
                    if left > 1e-12 * W:
                        tc = 0.5 * (t0 + t1)                     # simple-span reactions of the uncovered slice
                        add_node(na, left * (1.0 - tc / L)); add_node(nc, left * tc / L)
                        lv["edge_nodal_kip"] += left; lv["nodal_kip"] += left
                    lv["members_kip"] += P - left
    for tag in members:
        e = next(x for x in pkg.model.elements if x["tag"] == tag)
        geom[tag] = (tuple(nodes[e["n1"]]), tuple(nodes[e["n2"]]), e["n1"], e["n2"])
    return GravityLoads(nodal, members, geom, dict(mode=mode, support_nodes=support_nodes(pkg)))


def _trib_int(t0, t1, L, cap):
    """Integral of min(t, L - t, cap) over [t0, t1] (exact: Simpson on each linear piece)."""
    br = sorted({t0, t1} | {x for x in (cap, L - cap, 0.5 * L) if t0 < x < t1})
    f = lambda t: max(0.0, min(t, L - t, cap))
    return sum((b - a) * (f(a) + f(b)) / 2.0 for a, b in zip(br[:-1], br[1:]))


# --------------------------------------------------------------------------- application to the OpenSees domain
def _line_key(p1, p2):
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    if abs(dy) <= TOL and abs(dx) > TOL:
        return ("X", round(p1[1]), round(p1[2]))
    if abs(dx) <= TOL and abs(dy) > TOL:
        return ("Y", round(p1[0]), round(p1[2]))
    return ("S", round(p1[2]))


def _domain_index(ops):
    idx = {}
    for t in ops.getEleTags():
        try:
            nn = ops.eleNodes(t)
        except Exception:                                        # noqa: BLE001
            continue
        if len(nn) != 2:
            continue
        c1, c2 = ops.nodeCoord(nn[0]), ops.nodeCoord(nn[1])
        if math.dist(c1, c2) <= 1e-6:
            continue                                             # zeroLength springs / pins
        try:
            et = str(ops.eleType(t))
        except Exception:                                        # noqa: BLE001 -- older builds: accept
            et = "BeamColumn"
        if "truss" in et.lower() or ("link" in et.lower() and "beam" not in et.lower()):
            continue
        for key in {_line_key(c1, c2)} | {("S", round(c1[2]))}:
            idx.setdefault(key, []).append((t, c1, c2, et))
    return idx


def _on_beam(p1, p2, c):
    L = math.dist(p1, p2)
    u = [(p2[i] - p1[i]) / L for i in range(3)]
    s = sum((c[i] - p1[i]) * u[i] for i in range(3))
    perp = math.dist(c, [p1[i] + s * u[i] for i in range(3)])
    return (s if (perp <= TOL and -TOL <= s <= L + TOL) else None)


def _profile_int(pcs, a, b):
    return sum(pc[3] * max(0.0, min(b, pc[2]) - max(a, pc[1])) for pc in pcs if pc[0] == "u")


def apply_member_loads(ops, loads):
    """Apply loads.members as eleLoad on the current domain (call inside an active load pattern). Returns a dict
    (applied_kip, elements, unmapped [tags], fallback_nodal_kip)."""
    rep = dict(applied_kip=0.0, elements=0, unmapped=[], fallback_nodal_kip=0.0, released_point_nodal=0)
    if not getattr(loads, "members", None):
        return rep
    idx = _domain_index(ops)
    for tag, pcs in loads.members.items():
        p1, p2, n1, n2 = loads.geom[tag]
        L = math.dist(p1, p2)
        cands = idx.get(_line_key(p1, p2), []) if _line_key(p1, p2)[0] != "S" else idx.get(("S", round(p1[2])), [])
        segs = []
        for t, c1, c2, et in cands:
            s1, s2 = _on_beam(p1, p2, c1), _on_beam(p1, p2, c2)
            if s1 is None or s2 is None or abs(s2 - s1) <= 1e-6:
                continue
            segs.append((min(s1, s2), max(s1, s2), s1, t, et))
        segs.sort()
        cover = sum(b - a for a, b, *_ in segs)
        if not segs or abs(cover - L) > 2 * TOL:
            W = _profile_int(pcs, 0.0, L) + sum(pc[2] for pc in pcs if pc[0] == "pt")
            M1 = sum(pc[3] * (pc[2] - pc[1]) * 0.5 * (pc[1] + pc[2]) for pc in pcs if pc[0] == "u") + \
                 sum(pc[2] * pc[1] for pc in pcs if pc[0] == "pt")
            R2 = M1 / L; R1 = W - R2
            ops.load(n1, 0.0, 0.0, -R1, 0.0, 0.0, 0.0); ops.load(n2, 0.0, 0.0, -R2, 0.0, 0.0, 0.0)
            rep["unmapped"].append(tag); rep["fallback_nodal_kip"] += W
            continue
        for k, (a, b, si, t, et) in enumerate(segs):
            le = b - a
            xa = ops.eleResponse(t, "xaxis"); ya = ops.eleResponse(t, "yaxis"); za = ops.eleResponse(t, "zaxis")
            if not (xa and ya and za):
                raise RuntimeError("element %s (%s): no local axes from eleResponse -- cannot place member gravity" % (t, et))
            fwd = abs(si - a) <= 1e-6                     # element node i at the low-s end
            rcodes = native_release(ops, t)                # RF-20: native release -> point loads as condensed nodal loads

            def point(P, xL):
                if rcodes:
                    released_point_nodal(ops, t, -P * xa[2], -P * ya[2], -P * za[2], xL, rcodes, xa, ya, za)
                    rep["released_point_nodal"] += 1
                else:
                    ops.eleLoad("-ele", t, "-type", "-beamPoint", -P * ya[2], -P * za[2], xL, -P * xa[2])
            W = _profile_int(pcs, a, b)
            if W > 0.0:
                # uniform part (the lowest slice intensity) as beamUniform -- exact in every element formulation --
                # and the rest of the profile as point loads at the slice centroids (the trapezoid / triangle shape)
                h = le / NPT_ELASTIC
                Ps = [_profile_int(pcs, a + j * h, a + (j + 1) * h) for j in range(NPT_ELASTIC)]
                wu = max(0.0, min(Ps) / h)
                if wu > 0.0:
                    ops.eleLoad("-ele", t, "-type", "-beamUniform", -wu * ya[2], -wu * za[2], -wu * xa[2])
                for j, Pj in enumerate(Ps):
                    P = Pj - wu * h
                    if P <= 1e-9 * W:
                        continue
                    xL = (j + 0.5) / NPT_ELASTIC
                    xL = xL if fwd else 1.0 - xL
                    point(P, xL)
                rep["applied_kip"] += W
            for pc in pcs:
                if pc[0] != "pt":
                    continue
                s = pc[1]
                last = (k == len(segs) - 1)
                if a - 1e-9 <= s < b - 1e-9 or (last and abs(s - b) <= 1e-9):
                    xL = (s - a) / le if fwd else (b - s) / le
                    P = pc[2]
                    point(P, min(max(xL, 0.0), 1.0))
                    rep["applied_kip"] += P
            rep["elements"] += 1
    return rep


# --------------------------------------------------------------------------- equilibrium check (B4)
def check_reactions(ops, loads, supports=None):
    """Vertical reactions at the real supports vs the applied gravity. Call after the gravity analysis.
    Returns dict(applied_kip, support_kip, lost_kip, lost_pct, ok, other_supports {node: kip})."""
    supports = list(supports if supports is not None else (getattr(loads, "meta", {}) or {}).get("support_nodes") or [])
    ops.reactions()
    have = set(ops.getNodeTags())
    Rs = sum(ops.nodeReaction(n, 3) for n in supports if n in have)
    applied = loads.total_kip() if hasattr(loads, "total_kip") else -sum(loads.values())
    other = {}
    for n in have:
        if n in supports:
            continue
        try:
            r = ops.nodeReaction(n, 3)
        except Exception:                                        # noqa: BLE001
            continue
        if abs(r) > 1e-6 * max(abs(applied), 1.0):
            other[n] = round(r, 3)
    lost = applied - Rs
    pct = 100.0 * lost / applied if applied else 0.0
    return dict(applied_kip=round(applied, 3), support_kip=round(Rs, 3), lost_kip=round(lost, 3), lost_pct=round(pct, 3),
                ok=abs(pct) <= 100.0 * REACTION_TOL, other_supports=other)
