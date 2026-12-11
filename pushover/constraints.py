"""NL-R2-36: replay the equalDOF ties recorded in model_opensees.py.

The HR engine writes `ops.equalDOF(master, slave, dofs...)` when a custom_build ties two coincident nodes together --
e.g. Ex20 (October 2026 design): the transfer truss's bottom chord is a flexural element whose end nodes are tied in
all six DOFs to the truss nodes, so the truss carries the axial force and the chord element the Level-2 floor
bending. Every model the nonlinear tools rebuild (the elastic replay for the gravity axials, the IMK and fibre
nonlinear models, the DDM GMNIA model) must keep those ties; without them the chord element hangs free and the
gravity solve is singular (`elastic gravity analysis failed (-3)`).

Rules:
  * the LAST build of the export is used (package_reader / ingest clear the list at every `wipe`); repeated ties are
    applied once;
  * a tie is applied only when both nodes exist in the rebuilt model;
  * a tie whose slave (constrained) node is also a rigidDiaphragm slave is NOT applied (a node cannot be constrained
    twice under the Transformation handler; the engine never writes one) -- it is reported instead.
Skipped ties are returned so the caller can put them in its model warnings."""


def normalise(raw_ties):
    """[(master, slave, (dofs...))] from raw `equalDOF` argument lists, duplicates removed, order kept."""
    out, seen = [], set()
    for a in raw_ties or []:
        try:
            mst, slv = int(a[0]), int(a[1])
            dofs = tuple(int(d) for d in a[2:])
        except (TypeError, ValueError, IndexError):
            continue
        if not dofs:
            continue
        key = (mst, slv, dofs)
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


def apply(ops, raw_ties, rd_slaves=()):
    """Apply the ties to the current OpenSees domain. Returns (n_applied, [skipped messages])."""
    ties = normalise(raw_ties)
    if not ties:
        return 0, []
    have = set(ops.getNodeTags())
    rd = set(rd_slaves or ())
    done, skipped = 0, []
    for mst, slv, dofs in ties:
        if mst not in have or slv not in have:
            skipped.append("equalDOF(%d, %d): node %s not in the rebuilt model" % (mst, slv, mst if mst not in have else slv))
            continue
        if slv in rd:
            skipped.append("equalDOF(%d, %d): constrained node is also a rigid-diaphragm slave -- not applied" % (mst, slv))
            continue
        ops.equalDOF(mst, slv, *dofs)
        done += 1
    return done, skipped


# --------------------------------------------------------------------------- B10 (scope fix 2026-12): rigidLink
RL_ELE_BASE = 9_700_000            # element tags of rigid links converted to stiff elements
RL_MAT_BASE = 9_700_000            # their uniaxial materials / geomTransf
RIGID_E = 29000.0 * 1.0e3          # stiff, not infinite: ~1000x steel for a unit section
RIGID_A, RIGID_I = 1.0e3, 1.0e6


def normalise_links(raw_links):
    """[(type, retained, constrained)] from raw `rigidLink` argument lists, duplicates removed, order kept."""
    out, seen = [], set()
    for a in raw_links or []:
        try:
            key = (str(a[0]).lower(), int(a[1]), int(a[2]))
        except (TypeError, ValueError, IndexError):
            continue
        if key[0] in ("beam", "bar") and key not in seen:
            seen.add(key); out.append(key)
    return out


def apply_rigid_links(ops, raw_links, constrained=(), masters=()):
    """Replay the recorded rigidLink constraints. A link cannot be a constraint under the Transformation handler when its
    constrained node is already constrained elsewhere (a rigid-diaphragm slave or master, an equalDOF slave, another
    link's constrained node), nor when its RETAINED node is itself a constrained node (a chained constraint: the
    linked node then does not follow -- tested). Such a link is CONVERTED to a stiff element instead ('beam' -> stiff
    elasticBeamColumn, or a rigid 6-DOF zeroLength between coincident nodes; 'bar' -> stiff truss / 3-DOF zeroLength)
    and reported. `constrained` = nodes constrained by diaphragms / equalDOF; `masters` = diaphragm masters.
    Returns (n_constraints, n_converted, [messages])."""
    links = normalise_links(raw_links)
    if not links:
        return 0, 0, []
    import math
    have = set(ops.getNodeTags())
    slaves = set(constrained or ())
    busy = slaves | set(masters or ())
    n_c = n_e = 0
    msgs = []
    for i, (ty, r, c) in enumerate(links):
        if r not in have or c not in have:
            msgs.append("ERROR: rigidLink(%s, %d, %d): node %s not in the rebuilt model -- NOT replayed" % (ty, r, c, r if r not in have else c))
            continue
        if c not in busy and r not in slaves:
            ops.rigidLink(ty, r, c)
            busy.add(c); slaves.add(c); n_c += 1
            continue
        tag = RL_ELE_BASE + i + 1
        pr, pc = ops.nodeCoord(r), ops.nodeCoord(c)
        L = math.dist(pr, pc)
        if L <= 1e-6:
            mt = RL_MAT_BASE + 1
            try:
                ops.uniaxialMaterial("Elastic", mt, RIGID_E * RIGID_A)
            except Exception:                                    # noqa: BLE001 -- already defined in this domain
                pass
            dirs = [1, 2, 3, 4, 5, 6] if ty == "beam" else [1, 2, 3]
            ops.element("zeroLength", tag, r, c, "-mat", *([mt] * len(dirs)), "-dir", *dirs)
        elif ty == "bar":
            mt = RL_MAT_BASE + 2
            try:
                ops.uniaxialMaterial("Elastic", mt, RIGID_E)
            except Exception:                                    # noqa: BLE001
                pass
            ops.element("Truss", tag, r, c, RIGID_A, mt)
        else:
            d = [(pc[k] - pr[k]) / L for k in range(3)]
            v = (0.0, 0.0, 1.0) if abs(d[2]) < 0.9 else (1.0, 0.0, 0.0)          # vecxz not parallel to the link
            gt = RL_MAT_BASE + 100 + i
            ops.geomTransf("Linear", gt, *v)
            ops.element("elasticBeamColumn", tag, r, c, RIGID_A, RIGID_E, RIGID_E / 2.6, RIGID_I, RIGID_I, RIGID_I, gt)
        n_e += 1
        msgs.append("rigidLink(%s, %d, %d): %s node already constrained (diaphragm / equalDOF / link) -- converted "
                    "to a stiff element %d" % (ty, r, c, "constrained" if c in busy else "retained", tag))
    return n_c, n_e, msgs
