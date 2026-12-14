"""nonlinear_model.py -- rebuild the Steltic elastic model as a concentrated-plasticity OpenSees model.

Every `elasticBeamColumn` column/beam becomes:  node_i --[zeroLength hinge]-- elastic interior --[zeroLength hinge]-- node_j
with the strong-axis rotational spring a ModIMKPeakOriented material (params from hinge_models) and all other
DOF of the zeroLength rigid. The interior element keeps the ORIGINAL geomTransf (so P-Delta stays on for columns)
and has its hinged-axis inertia scaled by (n+1)/n, the spring K0 = n*6EI/L (Ibarra & Krawinkler, n = 10).
Columns (NL-R2-32) also get an independent uniaxial minor-axis IMK spring on the other rotational DOF of the same
zeroLength (hinge_models.column_hinge_minor: Mpcey per AISC 342-22 C3.4a.2.a.1, Table C3.6 parameters), registered
under key zl + MINOR_KEY_OFF with h["zl"] = the zeroLength; hinge_params column_flexure.minor_axis_hinge = false
keeps the minor axis elastic (no spring, the pre-NL-R2-32 model).
Nodes, fixes, masses and rigid diaphragms are replayed exactly as recorded in model_opensees.py.

Optional panel zones (hinge_params panel_zones.mode): default "rigid" (unchanged). "scissors" inserts a
joint-centerline rotational spring between the column joint node and a coincident FR-beam attachment node
(zeroLength on all 6 DOFs: rigid translations/torsion/unused flexure + PZ spring on active rot DOF(s)).
Do not use equalDOF to an RD slave here — it conflicts with rigidDiaphragm under Transformation.
IMK end hinges stay on member ends; do not also apply a C5.4a PZ ductility modifier when scissors is on
(double-counting). Not a full 8-bar Krawinkler rectangle.
Optional RBS 7-seg (beam_flexure.rbs_segments=7 + rbs_geometry_*): FR beams remeshed into 7
elasticBeamColumn segments with reduced flange props in RBS zones; ModIMK ZL hinges at RBS centres
(offset a+b/2), not at every segment joint. Still ZL architecture by default.

Optional L2 (numerics.element_form=concentrated_plasticity_fbc or
beam_flexure.integration=ConcentratedPlasticity): FR hinged beams/cols become
forceBeamColumn + ConcentratedPlasticity (Uniaxial ModIMK ends + Elastic mid).
Scissors PZ retained; RBS uses elastic stubs + CP midspan at RBS centres when geometry fits.

Default method (HR wave): plasticity="fibre" — forceBeamColumn + Lobatto fibre sections
(see fibre_model.py). IMK / ConcentratedPlasticity remain available via --plasticity imk or
numerics.element_form. Fibre path drops scissors PZ (rigid); it meshes RBS beam ends with the circular
flange cut in the fibres and registers every unreleased beam/column end as a monitored plastic-hinge region
(fibre_model.py, NL-01 / NL-07).

Per-beam geometry (NL-07): beam_params_for() evaluates the supplied beam hinge parameters with the design
package's own RBS cut c (Z_RBS, AISC 358-22 Eq. 5.7-4) and unbraced length Lb per beam section.
Scissors panel zones take HR's per-joint doubler plates (capacity_design.panel_zone.by_joint, NL-28).
The push re-issues analysis objects only when they change (StaticAnalysis, NL-11).
"""
from __future__ import annotations
import math, time
import openseespy.opensees as ops
from . import material_map as MM
from . import hinge_models as HM
from . import sections_db as SDB
from . import rbs_remesh as RBS
from . import fbc_concentrated as FBC
from . import member_gravity as MG                            # RF-20: native-release registry

G_IN = 386.4
N_STIFF = 10.0
def E_KSI_AL(spec):                       # axial stiffness EA/L of a brace (used as 'K0' so the recorder can subtract elastic deformation)
    return 29000.0 * spec.A / spec.L_in
RIGID_T, RIGID_R = 1.0e9, 1.0e11
HN_BASE = 20_000_000          # hinge node tags: HN_BASE + ele*10 + (1|2)
ZL_BASE = 30_000_000          # zeroLength tags: ZL_BASE + ele*10 + (1|2)
MAT_BASE = 40_000_000
PZ_NODE_BASE = 50_000_000     # scissors beam-side node: PZ_NODE_BASE + joint_node
PZ_ZL_BASE = 60_000_000       # scissors PZ zeroLength: PZ_ZL_BASE + joint_node
SEG_NODE_BASE = 70_000_000     # intermediate mesh nodes: SEG_NODE_BASE + ele*100 + i
SEG_ELE_BASE = 80_000_000      # sub-element tags (i>0): SEG_ELE_BASE + ele*100 + i
# NL-02 / NL-03 / NL-10 element families (tags chosen clear of every base above and of fibre_model's 90-93M)
PT_NODE_BASE = 94_000_000      # physical-theory brace nodes: ele*100 + k (k = 99: X-crossing node)
PT_ELE_BASE = 95_000_000       # physical-theory brace fibre segments ele*100 + 1.., rigid end zones ele*100 + 61..
PT_ZL_BASE = 96_000_000        # physical-theory brace pins: ele*100 + k
PT_PINMAT_BASE = 39_000_000    # physical-theory brace pin springs (R5, NL-R2-20): ele*10 + 2*pin - 1 (translation) / 2*pin (torsion)
PT_SEC_BASE = 97_000_000       # physical-theory brace fibre sections / integrations
PT_TRANSF_BASE = 9_000_000     # physical-theory brace corotational transforms: + ele
PT_MAT0 = 47_000_000           # fibre materials of physical-theory braces
LINK_END = 3                   # link shear spring: node HN_BASE + ele*10 + 3, zeroLength ZL_BASE + ele*10 + 3
MINOR_KEY_OFF = 4              # NL-R2-32: column minor-axis spring registry key = ZL_BASE + ele*10 + 4 + end (5|6);
                               # a registry key only -- the spring lives in zeroLength h["zl"] = ZL_BASE + ele*10 + end


def _dir_vec(p1, p2):
    d = [p2[i] - p1[i] for i in range(3)]
    L = math.sqrt(sum(v * v for v in d))
    return [v / L for v in d], L


def member_kind(pkg, e):
    """col/beam/brace from member_schedule.csv, else from geometry (vertical => col)."""
    k = pkg.schedule.get(e["tag"], {}).get("member")
    if k:
        return k
    d, _ = _dir_vec(pkg.model.nodes[e["n1"]], pkg.model.nodes[e["n2"]])
    return "col" if abs(d[2]) > 0.9 else "beam"


def strong_rot_dof(pkg, e, kind):
    """Global rotational DOF (4=RX, 5=RY) whose spring carries the strong-axis moment.
    Beam along X bends about global Y -> 5; along Y -> 4. Column: local z = vecxz-direction of its transf:
    vecxz=(0,1,0) -> strong axis about Y (resists X sway) -> 5; vecxz=(1,0,0) -> 4."""
    if kind == "col":
        ty, vx, vy, vz = pkg.model.transfs[e["transf"]]
        return 5 if abs(vy) > 0.5 else 4
    d, _ = _dir_vec(pkg.model.nodes[e["n1"]], pkg.model.nodes[e["n2"]])
    return 5 if abs(d[0]) > 0.5 else 4


def strong_I_slot(pkg, e, kind):
    """Which elasticBeamColumn inertia argument (Iy or Iz) is the strong-axis one for this member.
    steltic add_column passes (Iy_weak, Ix_strong) -> 'Iz'; add_beam passes (Ix_strong, Iy_weak) -> 'Iy'."""
    return "Iz" if kind == "col" else "Iy"


def beam_params_for(pkg, prm, section, fr=True):
    """hinge_params view for ONE beam section with the design package's own RBS cut and unbraced length (NL-07).

    The component values (Table C5.5 a/b/c expressions, IO/LS/CP) stay exactly as supplied in hinge_params;
    only the member geometry they are evaluated with is taken per beam from the package:
      * RBS cut c (and a, b) -- hinge_params `beam_flexure.rbs_geometry_*[section]` if the engineer gave one,
        else the package's record for this section (package_reader.beam_details), else, for an FR beam of a
        frame the package shows to be RBS, the AISC 358-22 5.7 Step 1 default (package_reader.rbs_default).
        The hinge then uses Z_RBS = Zx - 2 c tf (d - tf) (AISC 358-22 Eq. 5.7-4) through rbs_c_in. A single
        global `rbs_c_in` in hinge_params is only used when the package records no RBS at all.
      * Lb -- the larger of the member's recorded Lb_in and the frame's beam-bracing spacing (D1.2), passed
        as Lb_over_ry = Lb / ry of this section (ry from sections_db); the hinge takes min(span, Lb). Without
        package data the hinge_params Lb rule is kept (and noted).
    Returns (prm_view, info) with info = {rbs: geometry|None, Lb_in, notes: [...]}."""
    from . import package_reader as PR
    from . import sections_db as SDB
    bp0 = prm.get("beam_flexure") or {}
    sec = PR._norm_sec(section)
    cache = getattr(pkg, "_beam_prm_cache", None)
    if cache is None:
        cache = {}
        try:
            pkg._beam_prm_cache = cache
        except Exception:
            pass
    key = (id(prm), sec, bool(fr))
    if key in cache:
        return cache[key]
    det = PR.beam_details(pkg)
    bp = dict(bp0)
    notes = []
    geo = None
    explicit = RBS.rbs_geometry_for_section(section, {k: v for k, v in bp0.items() if str(k).startswith("rbs_geometry")})
    if explicit:
        geo = dict(explicit, source="hinge_params beam_flexure.rbs_geometry_*")
    elif sec in det["rbs"]:
        geo = dict(det["rbs"][sec])
    elif det["rbs_frame"] and fr:
        try:
            geo = PR.rbs_default(SDB.props(section))
            notes.append("%s: RBS frame but no cut recorded for this section -> %s (c = %.3f in)" % (sec, geo["source"], geo["c_in"]))
        except Exception as ex:
            notes.append("%s: RBS frame, no cut recorded and no section properties (%s); full section used" % (sec, ex))
    if det["rbs_frame"] or explicit:
        if (bp0.get("rbs_c_in") or bp0.get("rbs_c_frac_bf")) and geo and not explicit and \
                abs(float(bp0.get("rbs_c_in") or 0) - geo["c_in"]) > 1e-6:
            notes.append("%s: hinge_params global rbs_c_in=%s superseded by the per-beam cut c=%.3f in (%s)"
                         % (sec, bp0.get("rbs_c_in"), geo["c_in"], geo["source"]))
        bp["rbs_c_in"] = float(geo["c_in"]) if (geo and fr) else 0.0
        bp["rbs_c_frac_bf"] = 0.0
        if geo and fr:
            bp["rbs_geometry_pkg"] = {sec: dict(a_in=geo["a_in"], b_in=geo["b_in"], c_in=geo["c_in"])}
        basis = str(bp0.get("basis") or bp0.get("source") or "")
        if geo and fr and bp0.get("mode") == "fr_connection" and basis and not PR._RBS_NAME.search(basis):
            notes.append("%s: the package records an RBS connection but hinge_params beam_flexure is not the RBS row (%s) -- "
                         "check the supplied Table C5.5 row" % (sec, basis[:80]))
    elif geo is None and (bp0.get("rbs_c_in") or bp0.get("rbs_c_frac_bf")):
        geo = None                                      # legacy: global cut from hinge_params, package silent
    # unbraced length
    cands = []
    if det["Lb"].get(sec):
        cands.append((det["Lb"][sec]["Lb_in"], det["Lb"][sec]["source"]))
    if fr and det["Lb_frame"]:
        cands.append((det["Lb_frame"]["Lb_in"], det["Lb_frame"]["source"]))
    Lb_in = None
    if cands:
        Lb_in, src = max(cands)
        try:
            ry = float(SDB.props(section)["ry"])
            bp["Lb_divisor"] = None
            bp["Lb_over_ry"] = Lb_in / ry
            bp["Lb_source"] = src
            if len(cands) > 1 and abs(cands[0][0] - cands[1][0]) > 0.01 * max(cands[0][0], cands[1][0]):
                notes.append("%s: Lb %.1f in (%s) vs %.1f in (%s); larger used" % (sec, cands[0][0], cands[0][1], cands[1][0], cands[1][1]))
        except Exception as ex:
            Lb_in = None
            notes.append("%s: Lb from package not applied (%s)" % (sec, ex))
    elif bp0.get("mode") == "fr_connection":
        notes.append("%s: no unbraced length in the package -> hinge_params rule (%s)"
                     % (sec, ("Lb = span/%s" % bp0["Lb_divisor"]) if bp0.get("Lb_divisor") else ("Lb/ry = %s" % bp0.get("Lb_over_ry"))))
    view = dict(prm)
    view["beam_flexure"] = bp
    # notes only where a hinge exists (an FR beam-to-column end); pinned framing has no hinge to qualify
    out = (view, dict(rbs=(geo if fr else None), Lb_in=Lb_in, notes=(notes if fr else [])))
    cache[key] = out
    return out


def fibre_end_rotation(h):
    """Plastic rotation (rad) of one monitored fibre hinge region (fibre_model, form "fibre_end").

    `plasticDeformation` of a forceBeamColumn is its basic deformation minus the initial-flexibility elastic
    part, i.e. theta_I,p = int (xi - 1) kappa_p dx and theta_J,p = int xi kappa_p dx. Over the region's
    segments the plastic curvature integral is sum (theta_J,p - theta_I,p) ("integral"); a single-segment
    member uses its own end rotation (-theta_I,p at end I, theta_J,p at end J), the concentrated-hinge
    equivalent of the curvature near that end."""
    i, j = h["comp"]
    tot = 0.0
    for et in h["segs"]:
        r = ops.eleResponse(et, "plasticDeformation")
        if not r or len(r) <= j:
            continue
        if h["mode"] == "integral":
            tot += r[j] - r[i]
        elif h["mode"] == "endI":
            tot -= r[i]
        else:
            tot += r[j]
    return tot


def zero_length_spring(tag, dof):
    """(deformation, spring force) of DOF `dof` (1..6) of a zeroLength spring built with all six -dir 1..6 in
    global orientation (every hinge / link / panel-zone spring of this package).

    SIGN: eleResponse(zl, "force") returns the 12 resisting NODAL forces, [node-1 (0:6), node-2 (6:12)]. The
    node-1 entries are MINUS the spring force (a spring k = 100 stretched by +0.05 gives force[0] = -5, force[6] =
    +5). The spring force that goes with eleResponse(zl, "deformation") (= u2 - u1) is therefore force[dof-1+6]
    (= -force[dof-1]). Using force[dof-1] made theta - M/K0 = plastic + 2 x elastic (merge integration fix)."""
    j = int(dof) - 1
    d = ops.eleResponse(tag, "deformation"); f = ops.eleResponse(tag, "force")
    th = d[j] if (d and len(d) > j) else 0.0
    if f and len(f) >= 12:
        M = f[j + 6]
    elif f and len(f) > j:
        M = -f[j]
    else:
        M = 0.0
    return th, M


def hinge_plastic_deformation(tag, h):
    """(plastic deformation, moment|axial force) of any registered hinge `hinges[tag]` at the current state:
    brace total axial deformation (in) and force (hinge_models.brace_axial_force: the truss force, or the first
    fibre segment's basic axial force for a physical-theory brace); fibre end region plastic rotation (rad,
    force None); ConcentratedPlasticity end IP or zeroLength IMK / link spring plastic deformation d - F/K0 and
    the spring force F (zero_length_spring: node-2 force, NOT the node-1 entry)."""
    if h["kind"] == "brace":
        d = ops.eleResponse(tag, "deformation")
        return (d[0] if d else 0.0), HM.brace_axial_force(tag, h)
    if h.get("form") == "fibre_end":
        return fibre_end_rotation(h), None
    if h.get("form") == "fbc_cp":
        ip = h.get("sec_ip", 1); jc = h.get("sec_comp", 0)
        d = ops.eleResponse(h["ele"], "section", ip, "deformation")
        f = ops.eleResponse(h["ele"], "section", ip, "force")
        th = d[jc] if (d and len(d) > jc) else 0.0
        M = f[jc] if (f and len(f) > jc) else 0.0
        return th - M / h["K0"], M
    th, M = zero_length_spring(h.get("zl", tag), h["dof"])          # NL-R2-32: minor-axis key -> its zeroLength
    return th - M / h["K0"], M


def column_nodes(pkg):
    """Nodes a column (with a section) frames into -- where a beam end can be a beam-to-column connection."""
    cached = getattr(pkg, "_column_nodes", None)
    if cached is not None:
        return cached
    out = set()
    for e in pkg.model.elements:
        if "etype" not in e and member_kind(pkg, e) == "col":
            out.update((e["n1"], e["n2"]))
    try:
        pkg._column_nodes = out
    except Exception:
        pass
    return out


def fr_column_ends(pkg, e):
    """(end1, end2) booleans: this beam end is not released about the major axis AND frames into a column,
    i.e. a moment (FR) beam-to-column connection -- the only place an RBS cut belongs."""
    relz = _major_release_code(e, strong_I_slot(pkg, e, "beam"))
    cn = column_nodes(pkg)
    return (relz not in (1, 3) and e["n1"] in cn), (relz not in (2, 3) and e["n2"] in cn)


def moment_frame_members(pkg):
    """Number of FR beams (at least one major-axis end not released at a column) -- members whose flexural
    hinges an NSP of this frame must evaluate."""
    n = 0
    for e in pkg.model.elements:
        if "etype" in e or member_kind(pkg, e) != "beam" or not pkg.schedule.get(e["tag"], {}).get("section"):
            continue
        if any(fr_column_ends(pkg, e)):
            n += 1
    return n


def _major_release_code(e, slot):
    rel = e.get("release") or []
    flag = "-releasey" if slot == "Iy" else "-releasez"
    return int(rel[rel.index(flag) + 1]) if flag in rel else 0


def _end_is_released(relz, end):
    return (end == 1 and relz in (1, 3)) or (end == 2 and relz in (2, 3))


def fr_joint_plan(pkg):
    """FR moment-frame joints for scissors PZ: nodes with ≥1 unreleased column end and ≥1 unreleased beam end.

    Returns {joint_node: {dof: {"col_section", "beam_sections": [...], "beam_ends": [(ele, end), ...]}}}.
    Pin-released ends are excluded. One rotational spring per active strong-axis DOF (4 and/or 5).
    """
    from collections import defaultdict
    from . import sections_db as SDB
    cols_at = defaultdict(list)   # joint -> list of (sec, dof)
    beams_at = defaultdict(list)  # joint -> list of (ele, end, sec, dof)
    for e in pkg.model.elements:
        if "etype" in e:
            continue
        kind = member_kind(pkg, e)
        if kind not in ("col", "beam"):
            continue
        sec = pkg.schedule.get(e["tag"], {}).get("section")
        if not sec:
            continue
        slot = strong_I_slot(pkg, e, kind)
        relz = _major_release_code(e, slot)
        dof = strong_rot_dof(pkg, e, kind)
        for end, n in ((1, e["n1"]), (2, e["n2"])):
            if _end_is_released(relz, end):
                continue
            if kind == "col":
                cols_at[n].append((sec, dof))
            else:
                beams_at[n].append((e["tag"], end, sec, dof))
    plan = {}
    for n, beams in beams_at.items():
        if n not in cols_at:
            continue
        best_col = max(cols_at[n], key=lambda sd: SDB.props(sd[0])["d"] * SDB.props(sd[0])["tw"])
        col_sec = best_col[0]
        by_dof = {}
        for ele, end, sec, dof in beams:
            slot = by_dof.setdefault(dof, {"col_section": col_sec, "beam_sections": [], "beam_ends": []})
            slot["beam_sections"].append(sec)
            slot["beam_ends"].append((ele, end))
        plan[n] = by_dof
    return plan


def levels(pkg):
    """Diaphragm levels: [(k, z, master, [slave nodes])] sorted by z (k = 1..NF)."""
    out = []
    for perp, master, slaves in pkg.model.diaphragms:
        z = pkg.model.nodes[master][2]
        out.append((z, master, slaves))
    out.sort()
    return [(k + 1, z, m, s) for k, (z, m, s) in enumerate(out)]


def level_mass(pkg, master, slaves):
    """R2 patch (NL-R2-01): the level's seismic mass is wherever the engine put it -- on the master or on
    the centre-of-mass node cmtag(k) slaved to it (HR-19). Returns dict(m, J (about the CoM), xc, yc,
    xm, ym, node) where `node` is the single mass-carrying node (load point) or the master."""
    xm, ym = pkg.model.nodes[master][0], pkg.model.nodes[master][1]
    pts = []
    for t in [master] + list(slaves):
        mv = pkg.model.masses.get(t)
        if mv and mv[0] > 0:
            pts.append((t, mv))
    M = sum(mv[0] for t, mv in pts)
    if M <= 0:
        return dict(m=0.0, J=0.0, xc=xm, yc=ym, xm=xm, ym=ym, node=master)
    xc = sum(mv[0] * pkg.model.nodes[t][0] for t, mv in pts) / M
    yc = sum(mv[0] * pkg.model.nodes[t][1] for t, mv in pts) / M
    J = sum(mv[5] + mv[0] * ((pkg.model.nodes[t][0] - xc) ** 2 + (pkg.model.nodes[t][1] - yc) ** 2) for t, mv in pts)
    node = pts[0][0] if len(pts) == 1 else master
    return dict(m=M, J=J, xc=xc, yc=yc, xm=xm, ym=ym, node=node)


def com_eigvec(lm, master, mode):
    """(ux, uy, rz) of mode `mode` at the level centre of mass (rigid diaphragm kinematics)."""
    ux = ops.nodeEigenvector(master, mode, 1); uy = ops.nodeEigenvector(master, mode, 2)
    rz = ops.nodeEigenvector(master, mode, 6)
    return ux - rz * (lm["yc"] - lm["ym"]), uy + rz * (lm["xc"] - lm["xm"]), rz


GRAVITY_NSP_DEFAULTS = dict(
    # B30 (scope fix 2026-12): ASCE 41-23 7.2.3 (grounded: plan nlfix-model-a-001 q3r1/q4): for NONLINEAR procedures one
    # gravity case, Eq. (7-3) QG = QD + QL + QS; the 1.1(..) / 0.9 QD pair of Eqs. (7-1)/(7-2) is for linear procedures.
    multiplier=1.0,            # on QD + QL + QS; 1.1 reproduces the old (linear-procedure) Eq. 7-1 form -- disclosed
    live_fraction=0.25,        # 7.2.3.2 (q7r1): 25% of the unreduced live load (not less than the actual live load)
    roof_live=False,           # 7.2.3.2: roof live load not included (occupiable roofs, cfg occupied_roof_levels, are L)
    snow_threshold_psf=45.0,   # 7.2.3.3 (q7r2): flat roof snow above 45 psf -> 15% of it; at or below -> permitted zero
    snow_effective_fraction=0.15,
    snow_at_or_below_threshold="zero",     # "zero" (permitted) | "include" (15% anyway)
    distribution="members",    # B3: "members" (beam element loads) | "nodal" (bay corners, the old idealisation)
)


def gravity_settings(prm):
    """The NSP gravity settings: GRAVITY_NSP_DEFAULTS overridden by the params file's gravity_for_pushover block
    (job-configurable), then SNL_GRAVITY_DISTRIBUTION for the distribution."""
    import os
    g = dict(GRAVITY_NSP_DEFAULTS)
    blk = (prm or {}).get("gravity_for_pushover") or {}
    for k in GRAVITY_NSP_DEFAULTS:
        if k in blk and blk[k] is not None:
            g[k] = blk[k]
    if os.environ.get("SNL_GRAVITY_DISTRIBUTION"):
        g["distribution"] = os.environ["SNL_GRAVITY_DISTRIBUTION"]
    g["distribution"] = "nodal" if str(g["distribution"]).lower() == "nodal" else "members"
    return g


def gravity_expression(g, snow_note="", qd_basis=None):
    m = float(g["multiplier"])
    head = "QG = %sQD + QL + QS%s" % ("%.3g*(" % m if m != 1.0 else "", ")" if m != 1.0 else "")
    qd = qd_basis or "dead load of the level (recorded seismic weight less the HR seismic-weight-only partition allowance, C1-15)"
    return ("%s (ASCE 41-23 Eq. 7-3%s); QD = %s; QL = %.3g x unreduced floor live%s; "
            "QS = %s; distribution: %s"
            % (head, "" if m == 1.0 else ", x%.3g multiplier (job setting; Eq. 7-3 has none)" % m, qd, float(g["live_fraction"]),
               " (roof live load included -- job setting)" if g["roof_live"] else " (roof live load excluded, 7.2.3.2)",
               snow_note or "%.3g x flat roof snow where it exceeds %g psf, else 0" % (float(g["snow_effective_fraction"]), float(g["snow_threshold_psf"])),
               "beam element loads (two-way bay tributary)" if g["distribution"] == "members" else "nodal at the bay column corners"))


def gravity_loads(pkg, prm, verbose=True):
    """NSP gravity QG per ASCE 41-23 Eq. (7-3) (B30), distributed on the beams of the framed floor plate (B3) and
    never on the diaphragm masters or the Z-fixed centre-of-mass nodes (B4).

    Per level: QD = the recorded seismic mass x g (D + cladding + the cfg's extra mass, as before); QL = live_fraction x
    the unreduced floor live load of the framed floor bays (nlrha/gravity.py: cfg L_by_level / L_floor; occupiable roof
    levels, cfg occupied_roof_levels, at their Lr_by_level / Lr as L); roof live load excluded unless roof_live; QS =
    snow_effective_fraction x the roof snow on the roof bays where the snow exceeds snow_threshold_psf. QD is spread
    over the bays in proportion to area. A level with no detectable bays falls back to its column nodes (as the NLRHA).
    Returns (GravityLoads {node: Pz kip, -ve down} + .members, per-level table). The expression actually used is in
    prm['gravity_for_pushover']['expr_used'] and in every table row."""
    from nlrha import gravity as GR
    from . import member_gravity as MG
    g = gravity_settings(prm)
    trib, info = GR.tributary(pkg)
    occ = set(info.get("occupied_roof_levels") or [])
    lr_by = info.get("Lr_by_level") or {}
    mult, fL = float(g["multiplier"]), float(g["live_fraction"])
    lv_all = levels(pkg)
    excl = MG.gravity_excluded_nodes(pkg)
    table, dist_levels, snow_notes = [], [], []
    # C1-15 (grounded: plan c1-SNL-001b q26, ASCE 41-23 7.2.3.1): QD is the dead load -- the recorded seismic weight less
    # the HR seismic-weight-only partition allowance; gravity_for_pushover.dead_load_basis = "seismic_weight" restores W
    _d_basis = str(((prm or {}).get("gravity_for_pushover") or {}).get("dead_load_basis") or "dead").lower()
    _d_parts, _d_items = [], []
    for lv in trib:
        k = lv["k"]
        slaves = [s for (_k, _z, _m, s) in lv_all if _m == lv["master"]][0]
        WD = level_mass(pkg, lv["master"], slaves)["m"] * G_IN
        _adj = GR.dead_load_adjustment(info, lv, _d_basis)                 # C1-15: QD = dead load (7.2.3.1)
        WD = max(WD - _adj["remove_kip"], 0.0); _d_parts += _adj["parts"]; _d_items += [x for x in _adj["open_items"] if x not in _d_items]
        S_psf = float((info.get("snow_by_level") or {}).get(k, info.get("snow") or 0.0) or 0.0)
        if S_psf > float(g["snow_threshold_psf"]) or (S_psf > 0 and str(g["snow_at_or_below_threshold"]).lower() == "include"):
            fS = float(g["snow_effective_fraction"])
        else:
            fS = 0.0
        if S_psf > 0:
            snow_notes.append("L%d %g psf -> %s" % (k, S_psf, "%.3g x S" % fS if fS else "0 (<= %g psf, permitted zero)" % float(g["snow_threshold_psf"])))
        bays = lv.get("bay_list") or []
        A = sum(b["area_ft2"] for b in bays)
        QL = QS = 0.0
        out_bays = []
        for b in bays:
            if b["roof"]:
                Lr_k = float(lr_by.get(k, b["Lr_psf"]) or 0.0)
                live = fL * Lr_k * b["area_ft2"] / 1000.0 if (k in occ or g["roof_live"]) else 0.0
                snow = fS * S_psf * b["area_ft2"] / 1000.0
            else:
                live = fL * b["L0_psf"] * b["area_ft2"] / 1000.0
                snow = 0.0
            QL += live; QS += snow
            out_bays.append(dict(b, W_kip=mult * (WD * b["area_ft2"] / A + live + snow)))
        nodal = {}
        if not bays:                                            # no orthogonal bays: column nodes (Z-fixed excluded)
            tgt = [n for n in lv["node_area"] if n not in excl] or [n for n in slaves if n not in excl]
            Lk = fL * (lv["L0_kip"] + (lv["Lr_kip"] if (k in occ or g["roof_live"]) else 0.0))
            Sk = fS * S_psf * lv["roof_ft2"] / 1000.0
            QL, QS = Lk, Sk
            for n in tgt:
                nodal[n] = mult * (WD + Lk + Sk) / len(tgt)
        QG = mult * (WD + QL + QS)
        dist_levels.append(dict(k=k, z=lv["z"], bays=out_bays, nodal=nodal))
        table.append(dict(level=k, z_in=lv["z"], WD_kip=round(WD, 1), QL25_kip=round(QL, 1), QS_kip=round(QS, 1),
                          QG_kip=round(QG, 1), nodes=len(lv["node_area"]) or len(nodal), area_ft2=round(lv["area_ft2"]),
                          method=lv["method"]))
    loads = MG.distribute(pkg, dist_levels, mode=g["distribution"])
    for row, dl in zip(table, dist_levels):
        row.update(members_kip=round(dl["members_kip"], 1), nodal_kip=round(dl["nodal_kip"], 1),
                   edge_nodal_kip=round(dl["edge_nodal_kip"], 1))
    _qd = (("dead load of the level (C1-15): recorded seismic weight less the HR seismic-weight-only partition allowance"
            + (" (" + "; ".join(_d_parts) + ")" if _d_parts else " (none in cfg)")) if _d_basis == "dead"
           else "recorded seismic weight of the level (dead_load_basis = seismic_weight, earlier builds)")
    expr = gravity_expression(g, "; ".join(snow_notes), _qd)
    if _d_items:
        expr += "; open: " + "; ".join(_d_items)
    blk = prm.setdefault("gravity_for_pushover", {}) if isinstance(prm, dict) else {}
    if blk.get("expr") and "1.1" in str(blk.get("expr")) and float(g["multiplier"]) == 1.0:
        loads.meta["expr_mismatch"] = ("params gravity_for_pushover.expr %r is display text from an older template; the applied "
                                       "combination is ASCE 41-23 Eq. 7-3 (set multiplier = 1.1 to reproduce the old form)" % blk["expr"])
        if verbose:
            print("[gravity] NOTE: " + loads.meta["expr_mismatch"])
    blk["expr_used"] = expr
    loads.meta.update(expr=expr, settings=g, table=table)
    tot = sum(r["QG_kip"] for r in table)
    if abs(loads.total_kip() - tot) > 1e-3 * max(tot, 1.0):
        raise RuntimeError("NSP gravity distribution lost load: %.1f kip distributed vs %.1f kip QG" % (loads.total_kip(), tot))
    if verbose:
        print("[gravity] %s" % expr)
        print("[gravity] QG = %.0f kip: %.0f kip as beam element loads, %.0f kip nodal (%.0f kip of it on bay edges without a beam)"
              % (tot, loads.member_total_kip(), loads.nodal_total_kip(), sum(r["edge_nodal_kip"] for r in table)))
    return loads, table


def build_elastic(pkg):
    """Replay the recorded elastic model 1:1 (used to get gravity column axials PG)."""
    m = pkg.model
    ops.wipe(); ops.model("basic", "-ndm", m.ndm, "-ndf", m.ndf)
    MG.clear_native_releases()                                 # RF-20
    for t, xyz in m.nodes.items():
        ops.node(t, *xyz)
    for t, fl in m.fixes.items():
        ops.fix(t, *fl)
    for t, (ty, vx, vy, vz) in m.transfs.items():
        ops.geomTransf(ty, t, vx, vy, vz)
    for t, a in m.materials.items():
        ops.uniaxialMaterial(*a)
    for e in m.elements:
        if "etype" in e:
            ops.element(*e["raw"]); continue
        args = [e["A"], e["E"], e["G"], e["J"], e["Iy"], e["Iz"], e["transf"]] + (e["release"] or [])
        ops.element("elasticBeamColumn", e["tag"], e["n1"], e["n2"], *args)
        MG.note_native_release(e["tag"], e["n1"], e["n2"], e["release"])     # RF-20
    for perp, master, slaves in m.diaphragms:
        ops.rigidDiaphragm(perp, master, *slaves)
    _equal_dofs(m)                                             # NL-R2-36: the model's own equalDOF ties


def _equal_dofs(m, stats=None):
    """NL-R2-36: replay the recorded equalDOF ties (pushover.constraints) after the rigid diaphragms.
    B10 (scope fix 2026-12): then the recorded rigidLink constraints (a link whose constrained node is already
    constrained becomes a stiff element, reported), and every model command of model_opensees.py that no rebuild
    replays is reported as an ERROR in the model warnings (package_reader.unreplayed_errors)."""
    from . import constraints as CN
    from . import package_reader as PR
    rd = [s for _, _, sl in m.diaphragms for s in sl]
    n, skipped = CN.apply(ops, getattr(m, "equal_dofs", None), rd)
    cons = set(rd) | {slv for _mst, slv, _d in CN.normalise(getattr(m, "equal_dofs", None))}
    n_rl, n_conv, rl_msgs = CN.apply_rigid_links(ops, getattr(m, "rigid_links", None), cons, {mst for _, mst, _ in m.diaphragms})
    errs = PR.unreplayed_errors(m)
    if stats is not None:
        stats["equal_dofs"] = n
        stats["rigid_links"] = dict(constraints=n_rl, converted=n_conv)
        if skipped or rl_msgs or errs:
            stats.setdefault("model_warnings", []).extend(list(skipped) + list(rl_msgs) + errs)
    elif errs or rl_msgs:
        for w in errs + rl_msgs:
            print("  !! " + w)
    return n, skipped


def _apply_gravity(loads, nsteps=10):
    """Gravity stage (NSP and, through nlrha.run, NLRHA): nodal loads plus the beam element loads of a GravityLoads
    (B3, pushover.member_gravity), then one zero-increment equilibrium step when element loads are present (a
    forceBeamColumn's element loads are not in the first-iteration residual). The applied-vs-support reaction check
    (B4) is recorded in loads.meta['checks']."""
    from . import member_gravity as MG
    ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1)
    for n, pz in loads.items():
        ops.load(n, 0.0, 0.0, pz, 0.0, 0.0, 0.0)
    mrep = MG.apply_member_loads(ops, loads)
    ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("UmfPack")
    ops.test("NormDispIncr", 1e-8, 50); ops.algorithm("Newton")
    ops.integrator("LoadControl", 1.0 / nsteps); ops.analysis("Static")
    ok = ops.analyze(nsteps)
    if ok == 0 and getattr(loads, "members", None):
        ops.integrator("LoadControl", 0.0)
        ok = ops.analyze(1)
    ops.loadConst("-time", 0.0)
    if isinstance(loads, MG.GravityLoads) and ok == 0:
        chk = MG.check_reactions(ops, loads)
        chk.update(member_elements=mrep["elements"], unmapped_beams=mrep["unmapped"], fallback_nodal_kip=round(mrep["fallback_nodal_kip"], 3))
        loads.meta.setdefault("checks", []).append(chk)
        if not chk["ok"] or mrep["unmapped"]:
            print("  !! gravity check: applied %.1f kip, supports %.1f kip (%.2f%% not at the supports)%s"
                  % (chk["applied_kip"], chk["support_kip"], chk["lost_pct"],
                     ("; %d beam(s) not found in the model, loaded at their end nodes" % len(mrep["unmapped"])) if mrep["unmapped"] else ""))
    return ok


def column_gravity_axials(pkg, loads):
    """PG (compression positive, kip) for every column element under the pushover gravity load."""
    from . import member_gravity as MG
    build_elastic(pkg)
    ok = _apply_gravity(loads)
    if ok != 0:
        raise RuntimeError("elastic gravity analysis failed (%d)" % ok)
    # B4: every kip of gravity must reach the real supports (not a diaphragm master / Z-fixed centre-of-mass node)
    chk = MG.check_reactions(ops, loads, MG.support_nodes(pkg))
    if hasattr(loads, "meta"):
        loads.meta["reaction_check"] = chk
    if not chk["ok"]:
        raise RuntimeError("gravity equilibrium check failed: %.1f kip applied, %.1f kip at the supports (%.2f%% lost; reactions "
                           "at other fixed nodes: %s) -- a load share is going into a non-foundation support"
                           % (chk["applied_kip"], chk["support_kip"], chk["lost_pct"], dict(list(chk["other_supports"].items())[:6])))
    PG = {}
    for e in pkg.model.elements:
        if "etype" in e or member_kind(pkg, e) != "col":
            continue
        f = ops.eleResponse(e["tag"], "localForce")
        PG[e["tag"]] = max(0.0, f[0]) if f else 0.0     # local N at end i: +ve = compression in OpenSees local force
    return PG



def _build_rbs7_beam(pkg, e, prm, sec, spec, slot, dof, p1, p2, L, geo, beam_side, mat, hinges, stats, spec_ends=None):
    """Remesh one FR SMF beam into 7 elastic segments + 2 ModIMK ZL at RBS centres.

    Returns updated mat tag counter. Populates hinges/stats like the single-span path.
    """
    a, b, c = geo["a_in"], geo["b_in"], geo["c_in"]
    RBS.segment_stations(L, a, b)  # validate fit
    inode, seg_ele = RBS.remesh_tags(e["tag"])
    I_strong = e[slot]
    I_weak = e["Iz"] if slot == "Iy" else e["Iy"]
    red = RBS.reduced_props(sec, c, e["A"], I_strong, I_weak, e["J"])

    attach_i = beam_side[e["n1"]] if e["n1"] in beam_side else e["n1"]
    attach_j = beam_side[e["n2"]] if e["n2"] in beam_side else e["n2"]

    # Coincident hinge-split nodes at RBS centres (offset a+b/2 from each joint)
    xyz_i = RBS.xyz_along(p1, p2, a + 0.5 * b, L)
    xyz_j = RBS.xyz_along(p1, p2, L - (a + 0.5 * b), L)
    n_out_i = inode(1)
    n_in_i = HN_BASE + e["tag"] * 10 + 1
    n_in_j = HN_BASE + e["tag"] * 10 + 2
    n_out_j = inode(2)
    for nt, xyz in ((n_out_i, xyz_i), (n_in_i, xyz_i), (n_in_j, xyz_j), (n_out_j, xyz_j)):
        ops.node(nt, *xyz)

    # Continuum nodes at s = a, a+b, L-(a+b), L-a
    s_cont = (a, a + b, L - (a + b), L - a)
    n_cont = []
    for k, s in enumerate(s_cont):
        nt = inode(3 + k)
        ops.node(nt, *RBS.xyz_along(p1, p2, s, L))
        n_cont.append(nt)
    n1, n3, n4, n6 = n_cont  # names match station sketch

    # seg endpoints: (idx, ni, nj, kind)
    ends = [
        (1, attach_i, n1, "full"),
        (2, n1, n_out_i, "rbs"),
        (3, n_in_i, n3, "rbs"),
        (4, n3, n4, "full"),
        (5, n4, n_in_j, "rbs"),
        (6, n_out_j, n6, "rbs"),
        (7, n6, attach_j, "full"),
    ]
    I_mid = I_strong * (N_STIFF + 1.0) / N_STIFF
    seg_tags = []
    for idx, ni, nj, kind in ends:
        A, J = e["A"], e["J"]
        Iy, Iz = e["Iy"], e["Iz"]
        if kind == "rbs":
            A, J = red["A"], red["J"]
            if slot == "Iy":
                Iy, Iz = red["I_strong"], red["I_weak"]
            else:
                Iz, Iy = red["I_strong"], red["I_weak"]
        elif idx == 4:
            if slot == "Iy":
                Iy = I_mid
            else:
                Iz = I_mid
        et = seg_ele(idx)
        ops.element("elasticBeamColumn", et, ni, nj, A, e["E"], e["G"], J, Iy, Iz, e["transf"])
        seg_tags.append(et)
        stats.setdefault("elastic_ele_tags", []).append(et)

    K0 = N_STIFF * 6.0 * e["E"] * I_strong / L
    post = prm.get("numerics", {}).get("post_cap_ratio", 0.15)
    other_rot = 4 if dof == 5 else 5
    for end, n_a, n_b, joint in (
        (1, n_out_i, n_in_i, e["n1"]),
        (2, n_out_j, n_in_j, e["n2"]),
    ):
        spec_e = (spec_ends or (spec, spec))[end - 1]      # RF-22: per-end spec (joint modifiers)
        mat += 1
        HM.make_imk_material(mat, spec_e, K0, post_cap_ratio=post)
        mats = {1: 1, 2: 1, 3: 1, other_rot: 2, 6: 2, dof: mat}
        zl = ZL_BASE + e["tag"] * 10 + end
        ops.element("zeroLength", zl, n_a, n_b, "-mat", *[mats[k] for k in (1, 2, 3, 4, 5, 6)],
                    "-dir", 1, 2, 3, 4, 5, 6)
        hinges[zl] = dict(ele=e["tag"], end=end, kind="beam", section=sec, dof=dof, K0=K0, mat=mat,
                          node=joint, z=p1[2] if end == 1 else p2[2], spec=spec_e,
                          rbs_offset_in=a + 0.5 * b)
    stats["beam"] += 1
    stats["rbs_remesh_beams"] = stats.get("rbs_remesh_beams", 0) + 1
    stats.setdefault("rbs_formula", red.get("formula"))
    stats.setdefault("rbs_seg_tags_sample", seg_tags[:3] + [seg_tags[-1]])
    return mat


# --------------------------------------------------------------------------- NL-02 / NL-03 / NL-10 element builders
def package_cfg(pkg):
    """The executed cfg of the package (steltic_ddm.ingest.load_cfg, HR engine importable), cached on the package;
    (None, reason) when cfg.py is absent or cannot be executed."""
    c = getattr(pkg, "_cfg_exec", None)
    if c is None:
        try:
            from steltic_ddm.ingest import load_cfg
            c = (load_cfg(str(pkg.root)), "cfg.py")
        except Exception as ex:                                 # noqa: BLE001
            c = (None, "cfg.py not executable (%s)" % str(ex)[:80])
        try:
            pkg._cfg_exec = c
        except Exception:                                       # noqa: BLE001
            pass
    return c


def element_context(pkg, prm):
    """Per-build data for the special elements: BRB package data (NL-02; NL-R2-10: also the HR engine's cfg['brb'] and
    capacity_design.BRB_adjusted_strengths) and the EBF link census (NL-03; NL-R2-13: links only in a declared EBF)."""
    notes = []
    links = HM.find_links_pkg(pkg, prm, member_kind, notes=notes)
    cfg = package_cfg(pkg)[0] if any(SDB.is_brb(str(v.get("section") or "")) for v in (pkg.schedule or {}).values()) else None
    return dict(brb=HM.brb_package_data(pkg.calc, cfg), links=links, link_notes=notes, pt_secs={}, pt_builder=None, pt_count=0)


def _note(stats, msg):
    w = stats.setdefault("model_warnings", [])
    if msg not in w:
        w.append(msg)


def _brace_hinge(e, sec, p1, p2, spec, mat, K0, **extra):
    return dict(ele=e["tag"], end=0, kind="brace", section=sec, dof=0, K0=K0, mat=mat, node=e["n1"], z=max(p1[2], p2[2]),
                spec=spec, **extra)


def build_brace(pkg, e, sec, prm, mat, hinges, stats, ctx):
    """Nonlinear brace for element e (a raw Truss or an elasticBeamColumn tagged 'brace'). Returns the material counter.

    BRB label (NL-02)          -> corotTruss with the C3.3 BRB material (hinge_models.brb_spec / make_brb_material);
                                  stiffness area = the HR truss area (KF*Asc), yielding area = Asc.
    buckling brace, NSP        -> corotTruss + Hysteretic on the Table C3.4 (or placeholder) backbone (unchanged).
    buckling brace, NLRHA with brace_axial.nlrha_element = physical_theory (NL-10) -> cambered corotational fibre brace,
                                  Steel02 + Fatigue (rectangular HSS only; other shapes keep the truss and are flagged)."""
    m = pkg.model
    p1, p2 = m.nodes[e["n1"]], m.nodes[e["n2"]]; _, L = _dir_vec(p1, p2)
    if SDB.is_brb(sec):
        A_model = float(e["raw"][4]) if "etype" in e else float(e["A"])
        spec = HM.brb_spec(sec, L, prm, A_model=A_model, pkg_data=ctx["brb"])
        mat += 1; name = HM.make_brb_material(mat, spec, prm)
        ops.element("corotTruss", e["tag"], e["n1"], e["n2"], spec.A_model, mat)
        hinges[e["tag"]] = _brace_hinge(e, sec, p1, p2, spec, mat, spec.K_axial, brb=True, material=name)
        stats["brb"] = stats.get("brb", 0) + 1; stats["brace_nonlinear"] += 1
        for f in spec.flags:
            if f.startswith("WARNING") or "FALLBACK" in f or "TEMPLATE" in f:
                _note(stats, "BRB %s: %s" % (sec, f))
        return mat
    if ebf_brace_force_controlled(pkg, ctx, prm, e):             # NL-R2-22: EBF brace = force-controlled, elastic
        return _build_ebf_brace(pkg, e, sec, prm, mat, stats, ctx, p1, p2, L)
    Lc, lc_src = brace_Lc(pkg, ctx, prm, e, L)                   # NL-R2-19: the design's buckling length
    spec = HM.brace_spec(sec, L, prm, Lc_in=Lc, tag=e["tag"])                # B5: per-member material
    _note(stats, "buckling braces: buckling length from %s" % lc_src.split(" x ")[0] if " x " in lc_src else "buckling braces: " + lc_src)
    if HM.brace_element_form(prm) == "physical_theory":
        ok, shape, why = HM.brace_physical_theory_support(sec, prm)     # B9: rectangular / round HSS, pipe, W
        if ok:
            mat = _build_physical_theory_brace(pkg, e, sec, prm, spec, L, p1, p2, mat, hinges, stats, ctx)
            stats["brace_nonlinear"] += 1
            if shape != "rect":
                stats["brace_physical_theory_%s" % shape] = stats.get("brace_physical_theory_%s" % shape, 0) + 1
            return mat
        stats["brace_truss_not_physical"] = stats.get("brace_truss_not_physical", 0) + 1
        _note(stats, "physical-theory brace not built for %s (%s): kept as Hysteretic truss on the Table C3.4 backbone -- no "
                     "cyclic degradation and no fracture for this brace (ASCE 7-22 16.3.1 degradation NOT modelled for it)"
              % (sec, why))
    mat += 1; HM.make_brace_material(mat, spec, prm)
    ops.element("corotTruss", e["tag"], e["n1"], e["n2"], spec.A, mat)
    hinges[e["tag"]] = _brace_hinge(e, sec, p1, p2, spec, mat, E_KSI_AL(spec))
    stats["brace_nonlinear"] += 1
    return mat


def ebf_brace_force_controlled(pkg, ctx, prm, e):
    """NL-R2-22: True for a buckling (non-BRB) brace of a declared eccentrically braced frame that frames into an EBF
    link end. AISC 341-22 Appendix 1 Table A-1.7.3 designates the EBF 'Brace / Axial' action Force-controlled,
    Critical, and AISC 342-22 E2.4a(b) makes every action of EBF components other than link shear / flexure
    force-controlled (the braces are capacity-designed for the link overstrength, AISC 341-22 F3.5b). Such a brace is
    modelled ELASTIC (ASCE 41-23 7.5.1.1: an action modelled linear elastic is treated as force-controlled) and its
    axial force is checked by ASCE 7-22 16.4.2.1 (nlrha.acceptance). brace_axial.ebf_brace_model = "buckling" keeps
    the previous buckling-brace model. Braces of any other system, and braces not framing into a link, are unchanged."""
    mode = str(((prm or {}).get("brace_axial") or {}).get("ebf_brace_model", "elastic")).lower()
    if mode not in ("elastic", "force_controlled"):
        return False
    if not HM.is_ebf_system(" / ".join(HM.declared_systems(getattr(pkg, "basis", None)))):
        return False
    ln = ctx.get("ebf_link_nodes")
    if ln is None:
        tags = {t for t, v in (ctx.get("links") or {}).items() if not v.get("skipped")}
        ln = set()
        for el in getattr(pkg.model, "elements", None) or []:
            if el["tag"] in tags:
                ln.update((el["n1"], el["n2"]))
        ctx["ebf_link_nodes"] = ln
    return e["n1"] in ln or e["n2"] in ln


def ebf_brace_meta(pkg, prm):
    """NL-R2-22: {brace tag: dict(section, L_in, Lc_in, Lc_source, z)} of the EBF braces build_brace models elastic
    (same gate, no OpenSees calls) -- the pushover records their axial force for the force-controlled check. {} for any
    package that is not a declared EBF (no work, nothing recorded)."""
    if not HM.is_ebf_system(" / ".join(HM.declared_systems(getattr(pkg, "basis", None)))) or not hasattr(pkg.model, "elements"):
        return {}
    ctx = dict(links=HM.find_links_pkg(pkg, prm, member_kind))
    out = {}
    for e in pkg.model.elements:
        sec = pkg.schedule.get(e["tag"], {}).get("section")
        if member_kind(pkg, e) != "brace" or not sec or str(sec).upper() == "GHOST" or SDB.is_brb(str(sec)):
            continue
        if "etype" in e and e["etype"] not in ("Truss", "truss", "corotTruss"):
            continue
        if ebf_brace_force_controlled(pkg, ctx, prm, e):
            p1, p2 = pkg.model.nodes[e["n1"]], pkg.model.nodes[e["n2"]]
            L = math.dist(p1, p2)
            Lc, src = brace_Lc(pkg, ctx, prm, e, L)
            out[e["tag"]] = dict(section=sec, L_in=L, Lc_in=Lc, Lc_source=src, z=max(p1[2], p2[2]))
    return out


def _build_ebf_brace(pkg, e, sec, prm, mat, stats, ctx, p1, p2, L):
    """NL-R2-22: elastic pin-ended EBF brace (corotTruss, E x the HR model's area -- the stiffness of the elastic
    model), registered in stats['ebf_braces'] for the 16.4.2.1 force-controlled check (critical: phi of AISC 360-22,
    Pn per AISC 360-22 E3 on the design buckling length brace_Lc). Not a hinge: it has no deformation acceptance."""
    A = float(e["raw"][4]) if "etype" in e else float(e["A"])
    mat += 1
    ops.uniaxialMaterial("Elastic", mat, HM.E_KSI)
    ops.element("corotTruss", e["tag"], e["n1"], e["n2"], A, mat)
    Lc, lc_src = brace_Lc(pkg, ctx, prm, e, L)
    stats.setdefault("ebf_braces", {})[e["tag"]] = dict(section=sec, A_model=A, L_in=L, Lc_in=Lc, Lc_source=lc_src,
                                                        n1=e["n1"], n2=e["n2"], z=max(p1[2], p2[2]))
    stats["brace_ebf_elastic"] = stats.get("brace_ebf_elastic", 0) + 1
    return mat


BRACE_LC_KEY = "brace_effective_length"            # RF-7: the HR package's brace buckling-length export (calc_package.json)


def brace_lc_export(pkg):
    """RF-7: the HR design's brace buckling lengths, design/calc_package.json["brace_effective_length"] (contract agreed
    with HR Steel 2026-12-12, schema steltic.brace_Lc/1): by_element {ele_tag: {Lc_in, L_wp_in, K, basis, x_crossing,
    default_used}}, by_group {section: {Lc_in (group max), n_braces, basis}}, source {engine, rev, rule}. None when
    the package has no export (then the fallback K_effective x work-point length is used and disclosed)."""
    calc = getattr(pkg, "calc", None) or {}
    ex = calc.get(BRACE_LC_KEY) if isinstance(calc, dict) else None
    if not isinstance(ex, dict):
        return None
    src = ex.get("source") or {}
    rev = src.get("rev") if isinstance(src, dict) else None
    norm = lambda s: str(s).upper().replace(" ", "")
    by_el = {}
    for k, v in (ex.get("by_element") or {}).items():
        try:
            by_el[int(k)] = v
        except (TypeError, ValueError):
            continue
    by_gr = {norm(k): v for k, v in (ex.get("by_group") or {}).items()}
    return dict(by_element=by_el, by_group=by_gr, rev=rev, schema=ex.get("schema"),
                tag="HR design export %s%s" % (BRACE_LC_KEY, (" (steltic %s)" % rev) if rev else ""))


def _pos(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def brace_lc_from_export(ex, tag, sec, L):
    """(Lc, source) from the HR export for one brace, or None. by_element first; by_group: K (if given) times this
    brace's work-point length, else the group Lc_in capped at the brace's own work-point length (disclosed)."""
    if not ex:
        return None
    e = ex["by_element"].get(int(tag))
    if isinstance(e, dict):
        lc = _pos(e.get("Lc_in"))
        if lc is None and _pos(e.get("K")):
            lc = float(e["K"]) * L
        if lc is not None:
            dflt = bool(e.get("default_used"))
            return lc, "%s.by_element%s" % (ex["tag"], " -- default_used: the HR design used its own default (work-point length)" if dflt else "")
    g = ex["by_group"].get(str(sec).upper().replace(" ", ""))
    if isinstance(g, dict):
        if _pos(g.get("K")):
            return float(g["K"]) * L, "%s.by_group[%s] K" % (ex["tag"], sec)
        lc = _pos(g.get("Lc_in"))
        if lc is not None:
            if lc > L + 0.05:
                return L, "%s.by_group[%s] Lc %.1f in capped at this brace's work-point length" % (ex["tag"], sec, lc)
            return lc, "%s.by_group[%s]" % (ex["tag"], sec)
    return None


def brace_geometry(pkg, ctx):
    """NL-R2-19: the buckling length of every buckling brace, and X-brace crossings, from the HR design.

    * Lc (in): cfg['brace_length'] (number, or {section: in}) or cfg['brace_length_factor'] x work-point length --
      the end-to-end length the HR design used for the expected compression (AISC 341 F2.3); else (RF-7) the HR
      package's export design/calc_package.json["brace_effective_length"] (by_element, then by_group); otherwise
      brace_axial.K_effective x work-point length (the disclosed fallback, flagged).
    * crossings: two brace diagonals whose work lines intersect inside both spans (not at a shared node) are an X
      connected at the crossing (the HR contract's "crossing X-brace diagonals" case).
    Cached in ctx['brace_geom']."""
    if ctx.get("brace_geom") is not None:
        return ctx["brace_geom"]
    cfg, src_cfg = package_cfg(pkg)
    if not hasattr(pkg.model, "elements"):                      # minimal test packages: no element list
        ctx["brace_geom"] = dict(lc={}, cross={}, cfg_source=src_cfg, factor=None)
        return ctx["brace_geom"]
    fac = None; bl = None
    if isinstance(cfg, dict):
        fac = cfg.get("brace_length_factor")
        bl = cfg.get("brace_length")
    braces = []
    for e in pkg.model.elements:
        if member_kind(pkg, e) != "brace":
            continue
        sec = str(pkg.schedule.get(e["tag"], {}).get("section") or "")
        if SDB.is_brb(sec):
            continue
        braces.append((e["tag"], e["n1"], e["n2"], sec.upper().replace(" ", "")))
    nodes = pkg.model.nodes
    lc, cross = {}, {}
    hr_export = brace_lc_export(pkg)
    for tag, n1, n2, sec in braces:
        L = math.dist(nodes[n1], nodes[n2])
        if isinstance(bl, (int, float)) and bl > 0:
            lc[tag] = (float(bl), "cfg brace_length")
        elif isinstance(bl, dict) and bl:
            v = {str(k).upper().replace(" ", ""): x for k, x in bl.items()}.get(sec)
            if isinstance(v, (int, float)) and v > 0:
                lc[tag] = (float(v), "cfg brace_length[%s]" % sec)
        if tag not in lc and isinstance(fac, (int, float)) and fac > 0:
            lc[tag] = (float(fac) * L, "cfg brace_length_factor %.3g x work-point length" % fac)
        if tag not in lc:                                        # RF-7: the HR design's exported buckling length
            v = brace_lc_from_export(hr_export, tag, sec, L)
            if v:
                lc[tag] = v
    # crossings: closest points of two segments, both strictly inside, distance < 1 in
    for i in range(len(braces)):
        ti, a1, a2, _ = braces[i]
        P, Q = nodes[a1], nodes[a2]
        for j in range(i + 1, len(braces)):
            tj, b1, b2, _ = braces[j]
            if len({a1, a2, b1, b2}) < 4:
                continue
            R, S = nodes[b1], nodes[b2]
            u = [Q[k] - P[k] for k in range(3)]; v = [S[k] - R[k] for k in range(3)]; w0 = [P[k] - R[k] for k in range(3)]
            a = sum(x * x for x in u); b = sum(u[k] * v[k] for k in range(3)); c = sum(x * x for x in v)
            d = sum(u[k] * w0[k] for k in range(3)); e_ = sum(v[k] * w0[k] for k in range(3))
            den = a * c - b * b
            if den < 1e-9 * a * c:
                continue                                         # parallel
            s = (b * e_ - c * d) / den; t = (a * e_ - b * d) / den
            if not (0.05 < s < 0.95 and 0.05 < t < 0.95):
                continue
            X1 = [P[k] + s * u[k] for k in range(3)]; X2 = [R[k] + t * v[k] for k in range(3)]
            if math.dist(X1, X2) > 1.0:
                continue
            X = [(X1[k] + X2[k]) / 2 for k in range(3)]
            cross[ti] = dict(partner=tj, s=s, X=X); cross[tj] = dict(partner=ti, s=t, X=X)
    ctx["brace_geom"] = dict(lc=lc, cross=cross, cfg_source=src_cfg, factor=fac, hr_export=bool(hr_export))
    return ctx["brace_geom"]


def brace_Lc(pkg, ctx, prm, e, L):
    """(Lc, source) for buckling brace e (see brace_geometry); falls back to K_effective x L, and for an X crossing
    without a design length to K x the longer half."""
    g = brace_geometry(pkg, ctx)
    if e["tag"] in g["lc"]:
        return g["lc"][e["tag"]]
    K = float((prm.get("brace_axial") or {}).get("K_effective", 1.0))
    miss = ("brace_effective_length export missing from design/calc_package.json" if not g.get("hr_export")
            else "brace not in the HR brace_effective_length export")
    if e["tag"] in g["cross"]:
        s = g["cross"][e["tag"]]["s"]
        return K * max(s, 1 - s) * L, "K_effective x longer half of the X (fallback: no design brace length in cfg; %s)" % miss
    return K * L, "K_effective x work-point length (fallback: no design brace length in cfg; %s -- check)" % miss


def _pt_unit(tag, c, gA, pA, gB, pB, eA, eB, sign, w, cam, nseg, st, tr, tr_rigid, etype, mL, pinA, pinB, ax, yv):
    """One buckling unit of a physical-theory brace between attach nodes gA (at pA) and gB (at pB):
    gA -[rigid end zone eA]- a -[pin if pinA]- chain (nseg cambered segments over the clear length) -[pin if pinB]- b
    -[rigid end zone eB]- gB. c = per-brace tag counters {n, e, z, s}. Returns (segments, chain nodes)."""
    Lu = math.dist(pA, pB); d = [(pB[q] - pA[q]) / Lu for q in range(3)]
    Lcl = Lu - eA - eB
    def pt(sx):
        return [pA[q] + d[q] * sx for q in range(3)]
    def new_node(xyz):
        c["n"] += 1; t = PT_NODE_BASE + tag * 100 + c["n"]; ops.node(t, *xyz); return t
    def rigid(n_from, n_to):
        c["e"] += 1
        ops.element("elasticBeamColumn", PT_ELE_BASE + tag * 100 + 60 + c["e"], n_from, n_to,
                    c["A"], 29000.0, 11200.0, 1.0e5, 1.0e5, 1.0e5, tr_rigid)   # gusset zone: brace EA (axial
                                                                              # stiffness as in the HR model), rigid in bending
    def pin(n_frame, n_chain):
        # B9: with brace_axial.physical_theory.gusset.mode = "springs" the pin also carries the gusset's out-of-plane
        # rotational stiffness c["K_gusset"] on its local dir 6 (rotation about local z: local y = yv is the out-of-plane
        # direction, so this is the rotation of out-of-plane buckling); in-plane bending (dir 5) stays released.
        # NL-R2-20 (R5): pin springs scaled to the brace -- pin_factor x E A / L_clear on the translations, 100 x that on
        # torsion -- instead of the global RIGID_T / RIGID_R (1e9 / 1e11). Next to a buckled chain whose lateral stiffness
        # is ~0, the 1e9 penalty made the effective tangent numerically singular (Ex24 Gilroy #3: one Newton
        # iteration -> 1e26). At 1000 x EA/L the added axial flexibility is 0.1 % of the brace's.
        c["z"] += 1
        kt = c.get("pin_factor", 1000.0) * 29000.0 * c["A"] / max(Lcl, 1.0)
        mt, mr = PT_PINMAT_BASE + tag * 10 + 2 * c["z"] - 1, PT_PINMAT_BASE + tag * 10 + 2 * c["z"]
        ops.uniaxialMaterial("Elastic", mt, kt); ops.uniaxialMaterial("Elastic", mr, 100.0 * kt)
        c.setdefault("pin_k", []).append(kt)
        if c.get("K_gusset"):
            mg = PT_PINMAT_BASE + tag * 10 + 4 + c["z"]           # same 10-tag block as the pin springs (z <= 2 -> 5, 6)
            ops.uniaxialMaterial("Elastic", mg, float(c["K_gusset"]))
            ops.element("zeroLength", PT_ZL_BASE + tag * 100 + c["z"], n_frame, n_chain, "-mat", mt, mt, mt, mr, mg,
                        "-dir", 1, 2, 3, 4, 6, "-orient", *ax, *yv)   # + gusset out-of-plane rotational spring
        else:
            ops.element("zeroLength", PT_ZL_BASE + tag * 100 + c["z"], n_frame, n_chain, "-mat", mt, mt, mt, mr, "-dir", 1, 2, 3, 4,
                        "-orient", *ax, *yv)                    # translations + torsion; bending released
    startA = gA
    if eA > 1e-6:
        startA = new_node(pt(eA)); rigid(gA, startA)
    a = new_node(pt(eA)) if pinA else startA
    if pinA:
        pin(startA, a)
    endB = gB
    if eB > 1e-6:
        endB = new_node(pt(Lu - eB)); rigid(endB, gB)
    b = new_node(pt(Lu - eB)) if pinB else endB
    if pinB:
        pin(endB, b)
    chain = [a]
    for i in range(1, nseg):
        f = i / nseg
        off = sign * cam * Lcl * math.sin(math.pi * f)
        base = pt(eA + f * Lcl)
        chain.append(new_node([base[q] + w[q] * off for q in range(3)]))
    chain.append(b)
    segs = []
    for i in range(nseg):
        c["s"] += 1
        et = PT_ELE_BASE + tag * 100 + c["s"]
        if etype == "dispBeamColumn":
            ops.element("dispBeamColumn", et, chain[i], chain[i + 1], tr, st)
        else:
            ops.element("forceBeamColumn", et, chain[i], chain[i + 1], tr, st, "-iter", 50, 1e-6)
        segs.append(et)
    seg = Lcl / nseg                                              # own mass: clear length on the chain, end zones on its ends
    for k_, nd in enumerate(chain):
        mt = mL * seg * (0.5 if k_ in (0, len(chain) - 1) else 1.0)
        if k_ == 0:
            mt += mL * eA
        if k_ == len(chain) - 1:
            mt += mL * eB
        ri = mL * seg ** 3 / 12.0
        cur = list(ops.nodeMass(nd)) if nd in ops.getNodeTags() else [0.0] * 6
        ops.mass(nd, *[cur[q] + v for q, v in enumerate((mt, mt, mt, ri, ri, ri))])
    return segs, chain


def _build_physical_theory_brace(pkg, e, sec, prm, spec, L, p1, p2, mat, hinges, stats, ctx):
    """NL-10 physical-theory brace for the NLRHA (Uriz & Mahin 2008), with the R2 corrections:

    * NL-R2-09: the brace's own steel mass on its nodes (balanced off the floors in _pt_mass_balance) -- without it the
      buckling snap had no inertia and Newton diverged at the first large excursion;
    * NL-R2-19: the clear buckling length of the HR design (brace_Lc): stiff gusset end zones take the rest of the
      work-point length; an X connected at the crossing is modelled as two continuous diagonals sharing translations
      at the crossing, each half pinned at its gusset and cambered in opposite directions (full-sine shape);
    * element: dispBeamColumn by default (no element-level iteration; brace_axial.physical_theory.element overrides).
    Fibre section = rectangular HSS (0.93 t_nom) of Steel02 (Fye, b, R0) wrapped in Fatigue (eps0, m). The registered
    tag e['tag'] is a zero-stiffness corotTruss n1-n2 that measures the end-to-end deformation for the monitors; the
    force comes from the first fibre segment (hinge_models.brace_axial_force via hinges[tag]['force_ele'])."""
    from steltic_ddm.sections_fiber import FiberSectionBuilder
    tag = e["tag"]
    fp = HM.brace_fatigue_params(sec, spec.KL_r, spec.Fye_ksi, prm)
    if ctx.get("pt_builder") is None:
        ctx["pt_builder"] = FiberSectionBuilder(ops, Fy=spec.Fye_ksi, hardening=fp["b"], residual="none", elastic=False, mat_tag0=PT_MAT0)
    bld = ctx["pt_builder"]
    key = (str(sec).upper(), round(spec.Fye_ksi, 3), round(fp["eps0"], 5), fp["m"])
    if key not in ctx["pt_secs"]:
        st = PT_SEC_BASE + len(ctx["pt_secs"]) + 1
        fmat = dict(kind="Steel02", Fy=spec.Fye_ksi, b=fp["b"], R0=fp["R0"], fatigue=(fp["eps0"], fp["m"]))
        shape = fp.get("shape", "rect")
        if shape in ("round", "pipe"):                           # B9: ring matching the tabulated A and I
            bld.hss_round(st, str(sec).upper(), n_circ=16, n_thick=2, material=fmat)
        elif shape == "W":
            # B9: depth along local y, flange width along local z (= the out-of-plane camber direction w): the camber
            # bends the W about its WEAK axis, out of the frame plane (web assumed in the frame plane -- disclosed)
            bld.w_shape(st, str(sec).upper(), axis="y", nf_flange=(8, 2), nf_web=(8, 1), residual="none", material=fmat)
        else:
            bld.hss_rect(st, str(sec).upper(), n_per_side=8, n_thick=2, residual="none", material=fmat)
        ops.beamIntegration("Lobatto", st, st, max(3, fp["nip"]))
        ctx["pt_secs"][key] = st
    st = ctx["pt_secs"][key]
    ax = [(p2[i] - p1[i]) / L for i in range(3)]
    w = [ax[1], -ax[0], 0.0]                                   # horizontal, perpendicular to the brace: out of the frame plane
    nw = math.sqrt(w[0] ** 2 + w[1] ** 2)
    w = [1.0, 0.0, 0.0] if nw < 1e-9 else [v / nw for v in w]
    tr = PT_TRANSF_BASE + tag
    ops.geomTransf("Corotational", tr, *w)
    tr_rigid = PT_TRANSF_BASE + 500_000 + tag
    ops.geomTransf("Linear", tr_rigid, *w)
    ref = (0.0, 0.0, 1.0) if abs(ax[2]) < 0.9 else (1.0, 0.0, 0.0)
    yv = (ref[1] * ax[2] - ref[2] * ax[1], ref[2] * ax[0] - ref[0] * ax[2], ref[0] * ax[1] - ref[1] * ax[0])
    nseg = max(2, min(fp["nseg"], 8))
    etype = fp.get("element", "dispBeamColumn")
    A_in2 = SDB.props(sec)["A"]
    mL = A_in2 * STEEL_DENSITY_KIP_IN3 / G_IN                     # kip-s2/in per inch of brace
    Lc, lc_src = brace_Lc(pkg, ctx, prm, e, L)
    g = brace_geometry(pkg, ctx)
    cr = g["cross"].get(tag)
    ptp = (prm.get("brace_axial") or {}).get("physical_theory") or {}
    c = dict(n=0, e=0, z=0, s=0, A=A_in2, pin_factor=float(ptp.get("pin_stiffness_factor", 1000.0)))
    K_g, g_basis = HM.gusset_spring(sec, tag, prm)                # B9: gusset out-of-plane springs (default mode springs; pinned without geometry)
    if K_g:
        c["K_gusset"] = K_g
        stats["brace_gusset_springs"] = stats.get("brace_gusset_springs", 0) + 1
    _note(stats, "physical-theory braces: " + g_basis)
    units = []                                                    # NL-R2-20 (round 4): what a through-fracture removes

    def unit(gA, pA, gB, pB, eA, eB, sign, pinA, pinB):
        z0 = c["z"]
        sg, ch = _pt_unit(tag, c, gA, pA, gB, pB, eA, eB, sign, w, fp["camber"], nseg, st, tr, tr_rigid, etype, mL,
                          pinA, pinB, ax, yv)
        # the chain's own nodes (an unpinned chain end is the X-crossing node, shared with the other half): removed
        # with the segments and the pin springs; the gusset end zones (rigid stubs on the frame) stay
        own = ch[(0 if pinA else 1):(len(ch) if pinB else len(ch) - 1)]
        units.append(dict(segs=list(sg), pins=[PT_ZL_BASE + tag * 100 + k for k in range(z0 + 1, c["z"] + 1)],
                          nodes=list(own), ends=(gA, gB)))
        return sg, ch

    cross = None
    if cr is None:
        Lcl = min(Lc, L); ez = 0.5 * (L - Lcl)
        segs, chain = unit(e["n1"], p1, e["n2"], p2, ez, ez, 1.0, True, True)
        geom = "single: clear length %.0f in of %.0f in (%s), end zones %.0f in" % (Lcl, L, lc_src, ez)
    else:
        # X connected at the crossing: this diagonal's own crossing node, translations tied to the partner's
        X = cr["X"]
        xn = PT_NODE_BASE + tag * 100 + 99
        ops.node(xn, *X)
        ctx.setdefault("pt_cross_nodes", {})[tag] = xn
        pn = ctx["pt_cross_nodes"].get(cr["partner"])
        if pn is not None:
            ops.equalDOF(pn, xn, 1, 2, 3)
        # NL-R2-20 (round 4): what a fracture of both halves leaves at the crossing (nlrha.brace_fracture.remove_unit)
        cross = dict(node=xn, partner=cr["partner"], constrained=pn is not None, frame=(e["n1"], e["n2"]))
        s = cr["s"]; L1 = s * L; L2 = (1 - s) * L
        e1 = max(0.0, L1 - min(Lc, L1)); e2 = max(0.0, L2 - min(Lc, L2))
        segs1, ch1 = unit(e["n1"], p1, xn, X, e1, 0.0, 1.0, True, False)
        segs2, ch2 = unit(xn, X, e["n2"], p2, 0.0, e2, -1.0, False, True)
        segs, chain = segs1 + segs2, ch1 + ch2[1:]
        geom = "X crossing at s=%.2f with brace %d: halves %.0f / %.0f in, clear %.0f / %.0f in (%s)" % (
            s, cr["partner"], L1, L2, L1 - e1, L2 - e2, lc_src)
    ctx.setdefault("pt_mass", []).append((e["n1"], e["n2"], mL * L))
    mat += 1
    ops.uniaxialMaterial("Elastic", mat, 1.0e-6)
    ops.element("corotTruss", tag, e["n1"], e["n2"], 1.0, mat)  # deformation monitor (no stiffness)
    hinges[tag] = _brace_hinge(e, sec, p1, p2, spec, mat, E_KSI_AL(spec), form="physical_theory", force_ele=segs[0],
                               segments=segs, fatigue=dict(eps0=fp["eps0"], m=fp["m"]), camber=fp["camber"], geometry=geom, Lc=Lc,
                               pt_units=units, nip=max(3, fp["nip"]), **({"pt_cross": cross} if cross else {}))
    stats["brace_physical_theory"] = stats.get("brace_physical_theory", 0) + 1
    stats.setdefault("pt_ele_tags", []).extend(segs)
    stats.setdefault("pt_geometry", []).append(geom + "; pin springs %s kip/in" % "/".join("%.3g" % k for k in c.get("pin_k", [])))
    for f in fp["flags"]:
        _note(stats, "physical-theory brace %s: %s" % (sec, f))
    if fp.get("shape") == "W":
        _note(stats, "physical-theory W braces: web taken in the frame plane, camber and buckling out of plane about the weak "
                     "axis (B9; the HR model's brace orientation is not read)")
    return mat


def build_link_imk(pkg, e, sec, prm, mat, hinges, stats, ctx, beam_side=None):
    """NL-03 EBF link, concentrated-plasticity form:
        n1 -[zeroLength: shear spring on global Z (link shear), rigid elsewhere]- s -[IMK flexural spring]- ni
           == elastic interior (I x (n+1)/n) == nj -[IMK flexural spring]- n2
    Shear spring: hinge_models.link_specs / make_link_shear_material (Table C2.4 backbone, Vp = 0.6 Fye Alw; residual
    c Vp kept beyond b, NL-R2-22 round 4), registered
    as kind 'link' (deformation = transverse displacement; limits = gamma x e). Flexural springs: Table C2.2 values,
    registered as kind 'beam' with section '<sec> link'."""
    m = pkg.model
    tag = e["tag"]; p1, p2 = m.nodes[e["n1"]], m.nodes[e["n2"]]; _, L = _dir_vec(p1, p2)
    shear, flex, info = HM.link_specs(sec, L, prm, tag=e["tag"])
    sn = HN_BASE + tag * 10 + LINK_END
    ops.node(sn, *p1)
    mat += 1; HM.make_link_shear_material(mat, shear, prm)
    mats = {1: 1, 2: 1, 3: mat, 4: 2, 5: 2, 6: 2}
    zl = ZL_BASE + tag * 10 + LINK_END
    n1_attach = beam_side.get(e["n1"], e["n1"]) if beam_side else e["n1"]
    ops.element("zeroLength", zl, n1_attach, sn, "-mat", *[mats[k] for k in (1, 2, 3, 4, 5, 6)], "-dir", 1, 2, 3, 4, 5, 6)
    hinges[zl] = dict(ele=tag, end=0, kind="link", section=sec, dof=3, K0=shear.Ks, mat=mat, node=e["n1"], z=p1[2], spec=shear, link=info)
    slot = strong_I_slot(pkg, e, "beam"); dof = strong_rot_dof(pkg, e, "beam")
    I = e[slot]
    ni, nj = HN_BASE + tag * 10 + 1, HN_BASE + tag * 10 + 2
    ops.node(ni, *p1); ops.node(nj, *p2)
    if str(prm.get("_analysis", "")).lower() == "nlrha":
        # NL-R2-22: the link's own steel mass on its three internal nodes (taken off the floor mass, _link_mass_balance).
        # Massless, they made the link a quasi-static island: at the Table C2.4 capping point (C -> D drop of the shear
        # spring) Newton chattered and halving dt could not help (no inertia at those DOFs) -- Ex8 Duzce stopped at
        # t = 8.35 s with one link at gamma = a. With the mass the step halving resolves the drop.
        mlk = SDB.props(sec)["A"] * L * STEEL_DENSITY_KIP_IN3 / G_IN
        for nd in (sn, ni, nj):
            ops.mass(nd, *([mlk / 3.0] * 3 + [mlk / 3.0 * L * L / 12.0] * 3))
        ctx.setdefault("link_mass", []).append((e["n1"], mlk))
    args = dict(A=e["A"], E=e["E"], G=e["G"], J=e["J"], Iy=e["Iy"], Iz=e["Iz"])
    args[slot] = I * (N_STIFF + 1.0) / N_STIFF
    ops.element("elasticBeamColumn", tag, ni, nj, args["A"], args["E"], args["G"], args["J"], args["Iy"], args["Iz"], e["transf"])
    stats.setdefault("elastic_ele_tags", []).append(tag)
    K0 = N_STIFF * 6.0 * e["E"] * I / L
    post = prm.get("numerics", {}).get("post_cap_ratio", 0.15)
    other_rot = 4 if dof == 5 else 5
    n2_attach = beam_side.get(e["n2"], e["n2"]) if beam_side else e["n2"]
    for end, attach, nn, z in ((1, sn, ni, p1[2]), (2, n2_attach, nj, p2[2])):
        mat += 1
        HM.make_imk_material(mat, flex, K0, post_cap_ratio=post)
        mz = {1: 1, 2: 1, 3: 1, other_rot: 2, 6: 2, dof: mat}
        zt = ZL_BASE + tag * 10 + end
        ops.element("zeroLength", zt, attach, nn, "-mat", *[mz[k] for k in (1, 2, 3, 4, 5, 6)], "-dir", 1, 2, 3, 4, 5, 6)
        hinges[zt] = dict(ele=tag, end=end, kind="beam", section="%s link" % sec, dof=dof, K0=K0, mat=mat,
                          node=e["n1"] if end == 1 else e["n2"], z=z, spec=flex, link=info)
    stats["links"] = stats.get("links", 0) + 1
    return mat


def link_shear_spring(e, p1, p2, sec, prm, mat, hinges, stats, tiny=None):
    """NL-03 shear spring only (fibre path): n1 -[zeroLength shear on global Z]- s. Returns (s, mat); the caller runs
    the fibre chain from s to n2 (flexural yielding is distributed in the fibres)."""
    tag = e["tag"]
    L = math.dist(p1, p2)
    shear, flex, info = HM.link_specs(sec, L, prm, tag=e["tag"])
    sn = HN_BASE + tag * 10 + LINK_END
    ops.node(sn, *p1)
    if tiny:
        ops.mass(sn, *([tiny] * 6))
    mat += 1; HM.make_link_shear_material(mat, shear, prm)
    mats = {1: 1, 2: 1, 3: mat, 4: 2, 5: 2, 6: 2}
    zl = ZL_BASE + tag * 10 + LINK_END
    ops.element("zeroLength", zl, e["n1"], sn, "-mat", *[mats[k] for k in (1, 2, 3, 4, 5, 6)], "-dir", 1, 2, 3, 4, 5, 6)
    hinges[zl] = dict(ele=tag, end=0, kind="link", section=sec, dof=3, K0=shear.Ks, mat=mat, node=e["n1"], z=p1[2], spec=shear, link=info)
    stats["links"] = stats.get("links", 0) + 1
    return sn, mat


STEEL_DENSITY_KIP_IN3 = 490.0 / 1000.0 / 1728.0                # 490 pcf


def _pt_mass_balance(pkg, ctx, stats):
    """NL-R2-09: remove the physical-theory braces' own mass from the floor masses (half of each brace to the level of
    each end node that sits on a diaphragm; base ends go to the ground), so the total seismic mass is unchanged.
    Taken from the level's mass-carrying nodes in proportion to their translational mass."""
    items = ctx.get("pt_mass") or []
    if not items:
        return
    lv = levels(pkg)
    zlev = [(z, master, slaves) for k, z, master, slaves in lv]
    take = {}
    for n1, n2, mb in items:
        for n in (n1, n2):
            z = pkg.model.nodes[n][2]
            hit = next(((master, slaves) for zz, master, slaves in zlev if abs(zz - z) < 1.0), None)
            if hit is None:
                continue
            take[hit[0]] = take.get(hit[0], 0.0) + 0.5 * mb
    moved = 0.0
    for master, dm in take.items():
        slaves = next(s for zz, m, s in zlev if m == master)
        carriers = [(t, pkg.model.masses[t][0]) for t in [master] + list(slaves) if pkg.model.masses.get(t) and pkg.model.masses[t][0] > 0]
        tot = sum(m for t, m in carriers)
        if tot <= 0:
            continue
        for t, m in carriers:
            cur = list(ops.nodeMass(t))
            d = min(dm * m / tot, 0.5 * cur[0])
            cur[0] -= d; cur[1] -= d
            ops.mass(t, *cur)
        moved += dm
    stats["pt_brace_mass_kip_s2_in"] = round(moved, 6)
    _note(stats, "physical-theory braces: own mass %.4f kip-s2/in (%.1f kip) placed on the brace nodes and taken off the floor masses"
          % (moved, moved * G_IN))


def _link_mass_balance(pkg, ctx, stats):
    """NL-R2-22: take the EBF links' own mass (placed on their internal nodes in the NLRHA) off the floor mass of the
    link's level, in proportion to the translational mass of the level's mass-carrying nodes: total mass unchanged."""
    items = ctx.get("link_mass") or []
    if not items:
        return
    zlev = [(z, master, slaves) for k, z, master, slaves in levels(pkg)]
    moved = 0.0
    for n1, mb in items:
        z = pkg.model.nodes[n1][2]
        hit = next(((master, slaves) for zz, master, slaves in zlev if abs(zz - z) < 1.0), None)
        if hit is None:
            continue
        carriers = [(t, pkg.model.masses[t][0]) for t in [hit[0]] + list(hit[1]) if pkg.model.masses.get(t) and pkg.model.masses[t][0] > 0]
        tot = sum(m for t, m in carriers)
        if tot <= 0:
            continue
        for t, m in carriers:
            cur = list(ops.nodeMass(t))
            d = min(mb * m / tot, 0.5 * cur[0])
            cur[0] -= d; cur[1] -= d
            ops.mass(t, *cur)
        moved += mb
    stats["link_mass_kip_s2_in"] = round(moved, 6)
    _note(stats, "EBF links: own mass %.4f kip-s2/in (%.1f kip) placed on the link nodes and taken off the floor masses" % (moved, moved * G_IN))


def fibre_strength_loss_sources(stats, n_buckling=None):
    """NL-R2-35: the components of a FIBRE model that do lose strength (the fibre beams/columns never do):
    BRBs -- strength lost beyond b (AISC 342-22 E3.2b(c): Figure C1.1 with the C3 parameters, post-peak beyond b down to a
    near-zero residual; here MinMax at Delta_y + b, Table C3.3); EBF link shear springs (Table C2.4: strength falls from
    the capping point a to the residual c Vp, kept beyond b -- NL-R2-22 round 4, no MinMax);
    buckling braces (post-buckling loss on the Table C3.4 backbone, or Steel02 + Fatigue fracture)."""
    nb = (stats.get("brace_nonlinear", 0) - stats.get("brb", 0)) if n_buckling is None else n_buckling
    out = []
    if stats.get("brb"):
        out.append("BRBs (%d) reaching deformation b (AISC 342-22 Table C3.3, E3.2b(c); removed by their MinMax wrapper)" % stats["brb"])
    if stats.get("links"):
        out.append("EBF link shear springs (%d) past the capping deformation a (AISC 342-22 Table C2.4; strength falls to the residual c Vp, kept beyond b)" % stats["links"])
    if nb > 0:
        out.append("buckling braces (%d) after buckling (AISC 342-22 Table C3.4 backbone)" % nb)
    return out


def finish_stats(stats, ctx, prm, plasticity):
    """Census + degradation disclosure common to both builders (NL-02 / NL-03 / NL-10)."""
    for w in MM.disclosure_lines(prm):   # B5: per-section material census
        _note(stats, w)
    stats["materials"] = MM.census(prm)
    links = ctx.get("links") or {}
    stats["link_census"] = HM.link_census_summary(links)
    for n in ctx.get("link_notes") or []:                       # NL-R2-13: brace-point beam segments kept as beams
        _note(stats, n)
    for v in links.values():
        if v.get("skipped"):
            _note(stats, "link %s (%s): %s" % (v["tag"], v["section"], v["skipped"]))
    if stats["link_census"]["n"]:
        _note(stats, "EBF links (%d): link axial force (AISC 342-22 E2.4c, PUF/Pye > 0.6 -> elastic) is NOT checked" % stats["link_census"]["n"])
    if stats.get("brace_ebf_elastic"):                           # NL-R2-22
        _note(stats, "EBF braces (%d): modelled ELASTIC (pin-ended truss, EA of the design model) -- brace axial force is "
                     "force-controlled, Critical (AISC 341-22 Table A-1.7.3; AISC 342-22 E2.4a(b)); NLRHA: checked by ASCE 7-22 "
                     "16.4.2.1 against phi Pn (AISC 360-22 E3, design buckling length) / phi Fy Ag" % stats["brace_ebf_elastic"])
    deg = dict(plasticity=plasticity)
    lam_mode = str((HM.param_group(prm, "cyclic_deterioration")[0]).get("mode", "none")).lower()
    nb = stats.get("brace_nonlinear", 0) - stats.get("brb", 0)
    if plasticity == "fibre":
        # NL-R2-35: the fibre beams/columns never lose strength, but BRBs (MinMax at b), EBF link springs (to c Vp past a) and buckling braces
        # (Table C3.4 backbone) do -- the curve can drop, and each drop is attributed (postprocess.strength_loss_events).
        losers = fibre_strength_loss_sources(stats, nb)
        if losers:
            deg["members"] = ("beams / columns: NONE -- fibre forceBeamColumn sections are Steel01 with 1%% hardening (no local "
                              "buckling, no in-cycle or cyclic strength degradation, no fracture). The capacity curve CAN still lose "
                              "strength, through %s and P-Delta; every single-step drop is attributed in the report (strength-loss "
                              "events). Without beam/column degradation, Vmax and Omega are upper bounds and delta_u / mu_T may be "
                              "overestimated" % "; ".join(losers))
            _note(stats, "FIBRE NSP: beam/column strength degradation is NOT modelled (no local buckling / fracture in the fibres); "
                         "the capacity curve still loses strength through %s -- each drop is attributed in the report (strength-loss "
                         "events); use --plasticity imk for the AISC 342 beam/column backbones with post-capping strength loss"
                  % "; ".join(losers))
        else:
            deg["members"] = ("NONE: fibre forceBeamColumn sections are Steel01 with 1% hardening -- no local buckling, no in-cycle or "
                              "cyclic strength degradation, no fracture; the capacity curve has no member-level strength loss, so Vmax, "
                              "Omega and mu_T are upper/lower bounds respectively")
            _note(stats, "FIBRE NSP: member strength degradation is NOT modelled (no local buckling / fracture in the fibres); "
                         "use --plasticity imk for the AISC 342 backbones with post-capping strength loss")
    else:
        deg["members"] = ("IMK hinges: in-cycle post-capping strength loss to c*My per the AISC 342 backbone; cyclic (energy-based) "
                          "deterioration %s" % ("ON (cyclic_deterioration.mode=%s)" % lam_mode if lam_mode not in ("none", "off") else "OFF"))
    if nb > 0:
        deg["braces"] = ("physical-theory fibre braces with Steel02 + Fatigue: buckling, cyclic degradation and low-cycle-fatigue "
                         "fracture (%d braces)" % stats.get("brace_physical_theory", 0)) if stats.get("brace_physical_theory") else \
            "Hysteretic truss on the Table C3.4 backbone: in-cycle post-buckling loss only, NO cyclic degradation (damage = 0)"
        if stats.get("brace_physical_theory") and stats.get("brace_truss_not_physical"):     # B9: mixed brace models
            deg["braces"] += ("; %d other brace(s) kept as Hysteretic trusses on the Table C3.4 backbone (no cyclic degradation, no "
                              "fracture) -- see the model warnings for the shape and the reason" % stats["brace_truss_not_physical"])
    if stats.get("brb"):
        deg["brb"] = ("BRB (%d): no cyclic degradation modelled -- AISC 342-22 Commentary E3: BRBs 'are expected to withstand significant "
                      "inelastic deformations without strength or stiffness degradation'; strength is lost beyond b (Table C3.3)" % stats["brb"])
    if stats.get("links"):
        deg["links"] = ("EBF link shear springs (%d): Table C2.4 backbone with post-capping loss to the residual c*Vp, KEPT beyond b "
                        "(b = end of the valid modelling range in the acceptance, not a loss of strength in the model); cyclic damage "
                        "per ebf_link.shear.damage1/2" % stats["links"])
    stats["degradation"] = deg
    return stats


def mark_imk_numerics(prm, stats) -> bool:
    """B35 / F3: numerics.post_cap_ratio shapes every (Mod)IMK backbone (member springs, FBC ends, EBF link flexure).
    A build that made any IMK material therefore USES the group: record it so the UNVERIFIED banner names the
    template value. Called by the pushover CLI and by the NLRHA model build. Returns True when marked."""
    if not isinstance(stats, dict):
        return False
    if stats.get("plasticity") == "imk" or stats.get("links") or stats.get("fbc_cp_members"):
        from . import params_schema as _PS
        _PS.mark_used(prm, "numerics")
        return True
    return False


def build_nonlinear(pkg, prm, PG, verbose=True, member_nseg=None, plasticity=None,
                    fibre_nip=5, fibre_nf_flange=(8, 4), fibre_nf_web=(16, 2), fibre_residual="none"):
    """Build the nonlinear model. Returns (hinges, stats).

    plasticity: "fibre" (default; distributed forceBeamColumn) or "imk" (concentrated ModIMK /
    optional L2 ConcentratedPlasticity FBC / RBS remesh). Override via arg, numerics.plasticity,
    or SNL_PLASTICITY.
    member_nseg: fibre/IMK member subdivisions (default 4 for fibre, 1 for imk). SNL_MEMBER_NSEG.
    """
    import os
    why = HM.unsupported_system(pkg.basis)                       # NL-R2-13: refuse, never model an STMF as an EBF
    if why:
        raise HM.UnsupportedSystem("NOT EVALUATED -- " + why)
    prm.setdefault("_system", getattr(pkg.basis, "system", None) or "")   # web case of AISC 341-22 Table D1.1b (params_schema)
    MM.attach(prm, pkg)                                          # B5: grades the HR package records (cfg['materials'])
    num = prm.get("numerics") or {}
    # F4 (integration 2026-12): one precedence for both settings -- argument > CLI/env (SNL_PLASTICITY,
    # SNL_MEMBER_NSEG) > parameter file numerics > default. Before, member_nseg read the parameter file BEFORE the
    # env, so the NLRHA record workers (which reload the parameter file) built the template's member_nseg 4 although
    # `--member-nseg 1` was given (the main process, modes and report used 1). The resolved values are no longer
    # written back to os.environ (os.environ.setdefault), which turned one build's default into an override of the
    # parameter file for every later build in the process.
    plasticity_source = "argument"
    if plasticity is None:
        if os.environ.get("SNL_PLASTICITY"):
            plasticity, plasticity_source = os.environ["SNL_PLASTICITY"], "CLI / env SNL_PLASTICITY"
        elif num.get("plasticity"):
            plasticity, plasticity_source = num["plasticity"], "parameter file numerics.plasticity"
        else:
            plasticity, plasticity_source = "fibre", "default"
    plasticity = str(plasticity).lower()
    if plasticity in ("fiber", "distributed"):
        plasticity = "fibre"
    nseg_source = "argument"
    if member_nseg is None:
        if os.environ.get("SNL_MEMBER_NSEG"):
            member_nseg, nseg_source = os.environ["SNL_MEMBER_NSEG"], "CLI / env SNL_MEMBER_NSEG"
        elif num.get("member_nseg"):
            member_nseg, nseg_source = num["member_nseg"], "parameter file numerics.member_nseg"
        else:
            member_nseg, nseg_source = (4 if plasticity == "fibre" else 1), "default (4 fibre / 1 imk)"
    member_nseg = int(member_nseg)
    if plasticity == "fibre":
        from . import fibre_model as FM
        def _pair(env_key, default):
            raw = os.environ.get(env_key)
            if not raw:
                return default
            parts = [int(x.strip()) for x in raw.replace("x", ",").split(",") if x.strip()]
            if len(parts) != 2:
                raise ValueError("%s expects two ints, got %r" % (env_key, raw))
            return tuple(parts)
        nip = int(os.environ.get("SNL_FIBRE_NIP", fibre_nip) or fibre_nip)
        nf_flange = _pair("SNL_FIBRE_NF_FLANGE", fibre_nf_flange)
        nf_web = _pair("SNL_FIBRE_NF_WEB", fibre_nf_web)
        residual = str(os.environ.get("SNL_FIBRE_RESIDUAL", fibre_residual) or fibre_residual)
        # allow numerics overrides
        if num.get("fibre_nip") is not None:
            nip = int(num["fibre_nip"])
        if num.get("fibre_nf_flange"):
            nf_flange = tuple(num["fibre_nf_flange"])
        if num.get("fibre_nf_web"):
            nf_web = tuple(num["fibre_nf_web"])
        if num.get("fibre_residual"):
            residual = str(num["fibre_residual"])
        hinges, stats = FM.build_fibre(pkg, prm, PG, verbose=verbose, nseg=max(1, member_nseg),
                                       nip=nip, nf_flange=nf_flange, nf_web=nf_web, residual=residual)
        if isinstance(stats, dict):                              # F4: disclose where the settings came from
            stats.update(plasticity_source=plasticity_source, member_nseg_source=nseg_source)
        return hinges, stats
    m = pkg.model
    ops.wipe(); ops.model("basic", "-ndm", m.ndm, "-ndf", m.ndf)
    MG.clear_native_releases()                                 # RF-20
    for t, xyz in m.nodes.items():
        ops.node(t, *xyz)
    from . import base_connections as BCN                  # RF-32: fixed bases of the HR block -> elastic rotational springs
    _bc_plan = BCN.apply_fixes(ops, pkg, prm)
    tiny = 1e-8 * min((v[0] for v in m.masses.values() if v[0] > 0), default=1.0)   # R2 patch (NL-R2-01b): masters carry explicit 0.0 masses when the CoM node holds the mass
    for t in m.nodes:
        ops.mass(t, *([tiny] * 6))
    for t, mv in m.masses.items():
        ops.mass(t, *[mv[i] + tiny for i in range(6)])
    for t, (ty, vx, vy, vz) in m.transfs.items():
        ops.geomTransf(ty, t, vx, vy, vz)
    for t, a in m.materials.items():                        # recorded materials (e.g. the elastic brace material)
        if t not in (1, 2):
            ops.uniaxialMaterial(*a)
    ops.uniaxialMaterial("Elastic", 1, RIGID_T)
    ops.uniaxialMaterial("Elastic", 2, RIGID_R)
    FBC._SOFT_READY = False  # recreate soft Uniaxial after wipe (L2 FBC)
    hinges = {}          # zl_tag -> dict(ele, end, kind, section, dof, K0, spec) ; braces: tag -> dict(kind='brace', ...)
    mat = MAT_BASE
    stats = dict(col=0, beam=0, brace=0, brace_nonlinear=0, force_controlled=0, released_ends=0,
                 panel_zones=0, panel_zone_mode="rigid", rbs_remesh_beams=0, elastic_ele_tags=[],
                 plasticity="imk", member_nseg=member_nseg,
                 plasticity_source=plasticity_source, member_nseg_source=nseg_source)   # F4: disclosed
    pz_mode = HM.panel_zone_mode(prm)
    stats["panel_zone_mode"] = pz_mode
    beam_side = {}       # joint_node -> scissors FR-beam attachment node
    pz_plan = {}
    if pz_mode == "scissors":
        pz_plan = fr_joint_plan(pkg)
        for nj in pz_plan:
            bn = PZ_NODE_BASE + nj
            beam_side[nj] = bn
            ops.node(bn, *m.nodes[nj])
            ops.mass(bn, *([tiny] * 6))
    stats["base_connections"] = BCN.summary(_bc_plan)      # RF-32
    ctx = element_context(pkg, prm)
    from . import joint_modifiers as JM                     # RF-22: C5.4a.1.a.1 (a), (b), (d) per FR hinge end
    jplan = JM.plan(pkg, prm, PG)
    stats["joint_modifiers"] = dict(mode=JM.mode(prm), n_ends=len(jplan), grounded=JM.GROUNDED,
                                    fallback_ends=sum(1 for v in jplan.values() if v.get("missing")))
    for e in m.elements:
        if "etype" in e:                                    # raw (non-elasticBeamColumn) element
            kind = member_kind(pkg, e); sec = pkg.schedule.get(e["tag"], {}).get("section")
            if e["etype"] in ("Truss", "truss", "corotTruss") and kind == "brace" and sec and str(sec).upper() != "GHOST":
                mat = build_brace(pkg, e, sec, prm, mat, hinges, stats, ctx)
            else:
                ops.element(*e["raw"])
            stats["brace"] += 1; continue
        kind = member_kind(pkg, e)
        sec = pkg.schedule.get(e["tag"], {}).get("section")
        p1, p2 = m.nodes[e["n1"]], m.nodes[e["n2"]]
        d, L = _dir_vec(p1, p2)
        if kind == "brace" and sec:                          # elasticBeamColumn brace (steltic default builder) -> pin-ended nonlinear truss
            mat = build_brace(pkg, e, sec, prm, mat, hinges, stats, ctx)
            stats["brace"] += 1
            continue
        lk = ctx["links"].get(e["tag"])
        if lk and not lk.get("skipped") and kind == "beam" and sec:                 # NL-03 EBF link
            mat = build_link_imk(pkg, e, sec, prm, mat, hinges, stats, ctx, beam_side=beam_side)
            continue
        if sec is None or kind not in ("col", "beam"):
            args = [e["A"], e["E"], e["G"], e["J"], e["Iy"], e["Iz"], e["transf"]] + (e["release"] or [])
            ops.element("elasticBeamColumn", e["tag"], e["n1"], e["n2"], *args); stats["brace"] += 1
            MG.note_native_release(e["tag"], e["n1"], e["n2"], e["release"])     # RF-20
            continue
        slot = strong_I_slot(pkg, e, kind); dof = strong_rot_dof(pkg, e, kind)
        I = e[slot]
        rel = e["release"] or []
        # major-axis release code: steltic beams carry the strong axis in the element's Iy slot (-releasey),
        # columns in Iz (-releasez). code 0 none / 1 I-end / 2 J-end / 3 both
        flag = "-releasey" if slot == "Iy" else "-releasez"
        relz = int(rel[rel.index(flag) + 1]) if flag in rel else 0
        hinge_i = relz not in (1, 3); hinge_j = relz not in (2, 3)
        prm_m = prm
        if kind == "col":
            spec = HM.column_hinge(sec, L, PG.get(e["tag"], 0.0), prm, tag=e["tag"])      # B5: per-member material
            spec_ends = (spec, spec)
        else:                                               # per-beam RBS cut and Lb from the package (NL-07)
            prm_m, binfo = beam_params_for(pkg, prm, sec, fr=any(fr_column_ends(pkg, e)))
            spec = HM.beam_hinge(sec, L, prm_m, tag=e["tag"], end=1, joint_info=jplan.get((e["tag"], 1)))
            spec_j = HM.beam_hinge(sec, L, prm_m, tag=e["tag"], end=2, joint_info=jplan.get((e["tag"], 2)))
            spec_ends = (spec, spec_j)                      # RF-22: the two ends can differ (joint modifiers)
            for note in binfo.get("notes", ()):
                if note not in stats.setdefault("beam_detail_notes", []):
                    stats["beam_detail_notes"].append(note)
        if spec.force_controlled:
            hinge_i = hinge_j = False; stats["force_controlled"] += 1
        stats["released_ends"] += (0 if hinge_i else 1) + (0 if hinge_j else 1)
        # L2: ConcentratedPlasticity + forceBeamColumn (gated). Skips ZL / RBS7-ZL path.
        if FBC.want_fbc(prm) and (hinge_i or hinge_j) and not spec.force_controlled:
            mat = FBC.build_fbc_member(
                pkg, e, prm_m, sec, spec, slot, dof, p1, p2, L, kind,
                hinge_i, hinge_j, beam_side, mat, hinges, stats, verbose=verbose, spec_ends=spec_ends,
            )
            continue
        # NL-R2-32: minor-axis column springs (AISC 342-22 C3.4a.2: Mpcey, Table C3.6), unless the column's flexure is
        # force-controlled or column_flexure.minor_axis_hinge = false. Columns carry the minor axis in the Iy slot
        # (-releasey); a minor-axis release at an end means no minor spring there.
        spec_mn, mn_i, mn_j, mslot = None, False, False, None
        if kind == "col" and not spec.force_controlled:
            spec_mn = HM.column_hinge_minor(sec, L, PG.get(e["tag"], 0.0), prm, major=spec, tag=e["tag"])
            if spec_mn is not None:
                mslot = "Iy" if slot == "Iz" else "Iz"
                mflag = "-releasey" if mslot == "Iy" else "-releasez"
                rely = int(rel[rel.index(mflag) + 1]) if mflag in rel else 0
                mn_i = rely not in (1, 3); mn_j = rely not in (2, 3)
        geo = RBS.want_rbs_remesh(kind, sec, hinge_i, hinge_j, prm_m)
        if geo is not None:
            try:
                mat = _build_rbs7_beam(pkg, e, prm_m, sec, spec, slot, dof, p1, p2, L, geo, beam_side, mat, hinges, stats,
                                       spec_ends=spec_ends)
                continue
            except Exception as ex:
                # Fall through to single-span path if remesh cannot fit / fails
                stats.setdefault("rbs_remesh_errors", []).append(dict(ele=e["tag"], section=sec, err=str(ex)))
                if verbose:
                    print("[nonlinear_model] RBS 7-seg fallback ele %s (%s): %s" % (e["tag"], sec, ex))
        # interior elastic element between hinge nodes (or original nodes where no hinge)
        ni, nj = e["n1"], e["n2"]
        if hinge_i or mn_i:
            ni = HN_BASE + e["tag"] * 10 + 1; ops.node(ni, *p1)
        if hinge_j or mn_j:
            nj = HN_BASE + e["tag"] * 10 + 2; ops.node(nj, *p2)
        args = dict(A=e["A"], E=e["E"], G=e["G"], J=e["J"], Iy=e["Iy"], Iz=e["Iz"])
        if hinge_i or hinge_j:
            args[slot] = I * (N_STIFF + 1.0) / N_STIFF
        if mn_i or mn_j:                                     # NL-R2-32: same (n+1)/n stiffness split for the minor axis
            args[mslot] = e[mslot] * (N_STIFF + 1.0) / N_STIFF
        ops.element("elasticBeamColumn", e["tag"], ni, nj, args["A"], args["E"], args["G"], args["J"],
                    args["Iy"], args["Iz"], e["transf"], *rel)
        MG.note_native_release(e["tag"], ni, nj, rel)                       # RF-20: pinned gravity beams etc.
        stats.setdefault("elastic_ele_tags", []).append(e["tag"])
        K0 = N_STIFF * 6.0 * e["E"] * I / L
        K0m = N_STIFF * 6.0 * e["E"] * e[mslot] / L if mslot else None
        pcr = prm.get("numerics", {}).get("post_cap_ratio", 0.15)
        for end, on, onm, no, nn in ((1, hinge_i, mn_i, e["n1"], ni), (2, hinge_j, mn_j, e["n2"], nj)):
            if not (on or onm):
                continue
            other_rot = 4 if dof == 5 else 5
            mats = {1: 1, 2: 1, 3: 1, other_rot: 2, 6: 2, dof: 2}
            spec_e = spec_ends[end - 1]                     # RF-22: per-end spec (joint modifiers)
            if on:
                mat += 1
                HM.make_imk_material(mat, spec_e, K0, post_cap_ratio=pcr)
                mats[dof] = mat; mat_maj = mat
            if onm:
                # NL-R2-32: independent uniaxial minor-axis spring in the same zeroLength (no biaxial interaction)
                mat += 1
                HM.make_imk_material(mat, spec_mn, K0m, post_cap_ratio=pcr)
                mats[other_rot] = mat
            zl = ZL_BASE + e["tag"] * 10 + end
            # Scissors: FR beam ends attach to beam-side node; columns stay on the joint (column continuity).
            attach = beam_side[no] if (kind == "beam" and no in beam_side) else no
            ops.element("zeroLength", zl, attach, nn, "-mat", *[mats[k] for k in (1, 2, 3, 4, 5, 6)], "-dir", 1, 2, 3, 4, 5, 6)
            if on:
                hinges[zl] = dict(ele=e["tag"], end=end, kind=kind, section=sec, dof=dof, K0=K0, mat=mat_maj,
                                  node=no, z=p1[2] if end == 1 else p2[2], spec=spec_e)
            if onm:
                hinges[zl + MINOR_KEY_OFF] = dict(ele=e["tag"], end=end, kind=kind, section=sec, dof=other_rot, K0=K0m, mat=mat,
                                                  node=no, z=p1[2] if end == 1 else p2[2], spec=spec_mn, axis="minor", zl=zl)
                stats["col_minor_hinges"] = stats.get("col_minor_hinges", 0) + 1
        stats[kind] += 1
    # Scissors panel-zone springs at FR joints (after member hinges, before diaphragms).
    # Use a single 6-DOF zeroLength (rigid on non-PZ DOFs + spring on active rot) — NOT equalDOF.
    # equalDOF(nj, bn, ...) with nj already a rigidDiaphragm slave breaks Transformation modes/push
    # (short spurious T1, collapsed base shear). Beam-side nodes stay out of RD slave lists; they
    # inherit in-plane motion through the rigid translational DOFs of this zeroLength.
    pz_registry = {}
    if pz_mode == "scissors" and pz_plan:
        # Per-joint doubler plates from HR (capacity_design.panel_zone.by_joint[].doubler_in, NL-28) instead of
        # one global panel_zones.doubler_t_in; `panel_zones.doublers = "global"` keeps the old behaviour.
        from . import package_reader as PR
        pz_blk = prm.get("panel_zones") or {}
        pz_records = PR.pz_doublers(pkg) if str(pz_blk.get("doublers", "per_joint")).lower() != "global" else []
        z_level = {round(z, 3): k for k, z, _m, _s in levels(pkg)}
        stats["pz_doublers"] = dict(per_joint=0, global_fallback=0, records=len(pz_records))
        for nj, by_dof in pz_plan.items():
            bn = beam_side[nj]
            active = sorted(by_dof)
            # mats 1=RIGID_T, 2=RIGID_R already defined above
            zl_mats = {1: 1, 2: 1, 3: 1, 4: 2, 5: 2, 6: 2}
            mat_tags, dirs, specs = [], [], []
            for dof in active:
                info = by_dof[dof]
                prm_pz, dbl_note = prm, "hinge_params panel_zones.doubler_t_in (global)"
                if pz_records:
                    lvl = z_level.get(round(m.nodes[nj][2], 3))
                    t_dbl, why = PR.doubler_for_joint(pz_records, lvl, info["col_section"], info["beam_sections"])
                    if t_dbl is not None:
                        prm_pz = dict(prm, panel_zones=dict(pz_blk, doubler_t_in=t_dbl))
                        dbl_note = why; stats["pz_doublers"]["per_joint"] += 1
                    else:
                        dbl_note = why + " -> global panel_zones.doubler_t_in"; stats["pz_doublers"]["global_fallback"] += 1
                pz_spec = HM.panel_zone_spec(nj, dof, info["col_section"], info["beam_sections"], prm_pz)
                pz_spec.flags = tuple(pz_spec.flags) + ("doubler: " + dbl_note,)
                mat += 1
                HM.make_panel_zone_material(mat, pz_spec)
                zl_mats[dof] = mat
                mat_tags.append(mat); dirs.append(dof); specs.append(pz_spec)
            zl = PZ_ZL_BASE + nj
            ops.element("zeroLength", zl, nj, bn,
                        "-mat", *[zl_mats[k] for k in (1, 2, 3, 4, 5, 6)],
                        "-dir", 1, 2, 3, 4, 5, 6)
            pz_registry[zl] = dict(joint=nj, beam_node=bn, dofs=dirs, mats=mat_tags,
                                   specs=[s.as_dict() for s in specs], kind="panel_zone")
            stats["panel_zones"] += 1
    stats["panel_zone_registry"] = pz_registry
    for perp, master, slaves in m.diaphragms:
        ops.rigidDiaphragm(perp, master, *slaves)
    _equal_dofs(m, stats)                                        # NL-R2-36
    _pt_mass_balance(pkg, ctx, stats)
    _link_mass_balance(pkg, ctx, stats)                          # NL-R2-22
    # NL-R2-32: how the minor axis of the concentrated-hinge columns is modelled (reports / 16.1.4 text)
    stats["column_minor_axis"] = ("elastic (column_flexure.minor_axis_hinge = false)" if not HM.minor_axis_hinge_on(prm) else
                                  "elastic (L2 ConcentratedPlasticity FBC path: major-axis hinges only)" if FBC.want_fbc(prm) else "hinge")
    stats.setdefault("col_minor_hinges", 0)
    finish_stats(stats, ctx, prm, "imk")
    if verbose:
        print("[nonlinear_model] hinges: %d  (cols %d, beams %d, brace elements %d of which nonlinear %d [BRB %d, physical-theory %d], "
              "EBF links %d, force-controlled cols %d, released ends %d, panel_zones %s=%d, rbs7=%d, fbc_cp=%d, elastic_eles=%d, "
              "column minor-axis springs %d [%s])"
              % (len(hinges), stats["col"], stats["beam"], stats["brace"], stats["brace_nonlinear"], stats.get("brb", 0),
                 stats.get("brace_physical_theory", 0), stats.get("links", 0), stats["force_controlled"], stats["released_ends"],
                 stats["panel_zone_mode"], stats["panel_zones"], stats.get("rbs_remesh_beams", 0),
                 stats.get("fbc_cp_members", 0), len(stats.get("elastic_ele_tags") or []),
                 stats["col_minor_hinges"], stats["column_minor_axis"].split(" ")[0]))
        for w in stats.get("model_warnings") or []:
            print("  !! " + w)
    return hinges, stats


def modal_pattern(pkg, direction, nmodes=12, mass_target=0.90, max_modes=96):
    """First translational mode in `direction` ('X'|'Y') from the current (nonlinear, initial-stiffness) model:
    returns (T1, {level_k: F_k normalised to sum 1}, {level_k: phi_k}) using the diaphragm masters.

    NL-R2-12: also returns `modes` -- every computed mode's period, participation factor Gamma_n = L_n / M_n in
    `direction` and level ordinates at the level centres of mass -- for the ASCE 41-23 7.3.2.1 higher-mode test. L_n,
    M_n and the effective mass come from the FULL lumped mass matrix of the model (as nlrha.model.modal, NL-R2-09):
    the eigenvectors are orthogonal with respect to it, and a level-mass-only M_n gives the member-local modes of the
    seeded node masses a spurious, unit participation (seen on a 1-storey portal once more than 3 modes are asked).
    The mode count doubles from `nmodes` (capped by the mass DOFs) until the cumulative effective mass in `direction`
    reaches `mass_target` (90 %) or `max_modes`."""
    dof = 1 if direction.upper() == "X" else 2
    lv = levels(pkg)
    LM = {k: level_mass(pkg, master, s) for k, z, master, s in lv}          # R2 patch (NL-R2-01)
    md = []
    for n in ops.getNodeTags():
        try:
            mv = list(ops.nodeMass(n))
        except Exception:                                                   # noqa: BLE001
            continue
        if any(v > 0.0 for v in mv):
            md.append((n, mv))
    n_mass_dof = sum(1 for n, mv in md for v in mv[:6] if v > 0.0)
    Mtot = sum(mv[dof - 1] for n, mv in md) or sum(LM[k]["m"] for k in LM)
    n_try, modes, eig_err = max(1, min(nmodes, n_mass_dof - 1 if n_mass_dof > 1 else 1)), [], None
    while True:
        ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("UmfPack")
        try:
            w2 = ops.eigen("-genBandArpack", n_try)
        except Exception as ex:                                 # more modes than the solver can give: keep the last set
            eig_err = str(ex)[:120]
            if modes:
                break
            raise
        if not w2:
            if modes:
                break
            raise RuntimeError("eigen analysis returned no modes")
        modes = []
        for i, w in enumerate(w2):
            T = 2 * math.pi / math.sqrt(max(w, 1e-12))
            cv = {k: com_eigvec(LM[k], master, i + 1) for k, z, master, s in lv}
            phi = {k: cv[k][dof - 1] for k in cv}
            Mn = Ln = Lp = 0.0
            for n, mv in md:                                    # full mass matrix (all mass-carrying nodes, 6 DOFs)
                ev = ops.nodeEigenvector(n, i + 1)
                Mn += sum(mv[d] * ev[d] * ev[d] for d in range(min(6, len(ev), len(mv))))
                Ln += mv[dof - 1] * ev[dof - 1]; Lp += mv[2 - dof] * ev[2 - dof]
            meff = Ln ** 2 / Mn if Mn > 0 else 0
            modes.append(dict(mode=i + 1, T=T, gamma=(Ln / Mn if Mn > 0 else 0.0), meff=meff, Lp=Lp, Ln=Ln,
                              meff_frac=(meff / Mtot if Mtot > 0 else 0.0), phi=phi))
        cum = sum(m["meff_frac"] for m in modes)
        if cum >= mass_target or n_try >= max_modes or n_try >= n_mass_dof - 1:
            break
        n_try = min(2 * n_try, max_modes, max(1, n_mass_dof - 1))
    best = None
    for m in modes:
        if best is None or (m["meff"] > best[0] and abs(m["Ln"]) > abs(m["Lp"])):
            best = (m["meff"], m["T"], m["phi"], m["mode"])
    meff, T, phi, mode = best
    sgn = 1.0 if phi[max(phi)] >= 0 else -1.0
    phi = {k: sgn * v / abs(phi[max(phi)]) for k, v in phi.items()}         # roof ordinate = +1
    F = {k: LM[k]["m"] * phi[k] for k in LM}
    s = sum(F.values()); F = {k: v / s for k, v in F.items()}
    return dict(T1=T, mode=mode, meff_frac=meff / Mtot, phi=phi, F=F,
                masses={k: LM[k]["m"] for k in LM}, load_node={k: LM[k]["node"] for k in LM},
                modes=[dict(mode=m["mode"], T=m["T"], gamma=m["gamma"], meff_frac=m["meff_frac"], phi=m["phi"]) for m in modes],
                modes_cum_frac=sum(m["meff_frac"] for m in modes), modes_eigen_note=eig_err)


class StaticAnalysis:
    """Owns the OpenSees static-analysis objects of one push and re-issues them ONLY when they change (NL-11).

    Re-issuing `ops.integrator` replaces the integrator without freeing the old one's ndof-sized work vectors
    (measured: 4.5k DOF, 800 steps, 35 -> 192 MB; re-issuing test/algorithm alone is flat). The old loop re-issued
    test + algorithm + integrator on EVERY step, which OOM-killed the Ex8 pushover after 51 min. Here:
      * test / algorithm are issued only when their arguments differ from the current ones;
      * an integrator change (step halving, speed-up, arc-length) wipes the analysis (`ops.wipeAnalysis`, which
        frees every analysis object) and rebuilds constraints/numberer/system/test/algorithm/integrator/analysis,
        so memory stays flat however often the step changes. The domain state (displacements, load factor,
        committed material state) is untouched by wipeAnalysis.
    `issued` counts the calls actually made (the regression test checks it stays bounded)."""

    def __init__(self, constraints=("Transformation",), numberer=("RCM",), system=("UmfPack",)):
        self.base = (tuple(constraints), tuple(numberer), tuple(system))
        self.cur = dict(test=None, algorithm=None, integrator=None)
        self.built = False
        self.issued = dict(test=0, algorithm=0, integrator=0, rebuild=0)

    def set(self, test, algorithm, integrator):
        test, algorithm, integrator = tuple(test), tuple(algorithm), tuple(integrator)
        if self.built and integrator != self.cur["integrator"]:
            ops.wipeAnalysis()
            self.built = False
        if not self.built:
            ops.constraints(*self.base[0]); ops.numberer(*self.base[1]); ops.system(*self.base[2])
            ops.test(*test); ops.algorithm(*algorithm); ops.integrator(*integrator); ops.analysis("Static")
            self.cur = dict(test=test, algorithm=algorithm, integrator=integrator)
            self.built = True
            self.issued["rebuild"] += 1; self.issued["integrator"] += 1
            self.issued["test"] += 1; self.issued["algorithm"] += 1
            return
        if test != self.cur["test"]:
            ops.test(*test); self.cur["test"] = test; self.issued["test"] += 1
        if algorithm != self.cur["algorithm"]:
            ops.algorithm(*algorithm); self.cur["algorithm"] = algorithm; self.issued["algorithm"] += 1

    def wipe(self):
        ops.wipeAnalysis(); self.built = False


ALGOS = (("Newton",), ("ModifiedNewton", "-initial"), ("KrylovNewton",), ("NewtonLineSearch",))


def _try_analyze(an, dU, ctrl, dof, algos=ALGOS):
    """One displacement-controlled step of size dU, trying the algorithms in order (objects reused, NL-11)."""
    integ = ("DisplacementControl", ctrl, dof, dU)
    for i, alg in enumerate(algos):
        an.set(("NormDispIncr", 1e-5, 100 if i == 0 else 40, 0), alg, integ)
        if ops.analyze(1) == 0:
            return True
    return False


class _Progress:
    """NL-R2-14 (user decision: no time limit on the pushover): a progress line -- step, roof drift, V/Vmax, elapsed --
    at most every `every_s` seconds of wall clock (0 = every step), so a long push is visibly alive."""

    def __init__(self, direction, H, every_s=60.0, verbose=True):
        import time as _t
        self._time = _t.time
        self.d, self.H, self.every, self.verbose = direction, H, float(every_s), verbose
        self.t0 = self.last = self._time()
        self.lines = 0

    def elapsed(self):
        e = int(self._time() - self.t0)
        return "%dh%02dm%02ds" % (e // 3600, e % 3600 // 60, e % 60) if e >= 3600 else "%dm%02ds" % (e // 60, e % 60)

    def __call__(self, phase, step, u, V, Vmax, extra="", force=False):
        now = self._time()
        if not self.verbose or (not force and now - self.last < self.every):
            return
        self.last = now; self.lines += 1
        print("[pushover %s %s] step %d  roof u %.2f in (drift %.2f%% H)  V/Vmax %s  V %.0f kip  elapsed %s%s"
              % (self.d, phase, step, u, 100.0 * u / self.H if self.H else 0.0,
                 ("%.3f" % (V / Vmax)) if Vmax > 0 else "-", V, self.elapsed(), ("  " + extra) if extra else ""), flush=True)


TIME_LIMIT_S = 7200.0       # timelimit: wall-clock limit of ONE push direction (gravity + main push + tail), user decision 2026-12-11
STALL_WINDOW_S = 1800.0     # timelimit: a push with no converged step (roof advance > STALL_MIN_ADVANCE_FRAC x dU0) for this long is stuck
STALL_MIN_ADVANCE_FRAC = 0.0  # 0 = any converged step is progress: a slow but advancing crawl runs to the 2 h limit (the user's rule);
                              # only a push that commits nothing for the window is "stuck"


def time_limit(prm):
    """timelimit (user decision 2026-12-11: 'time limit for a run = 2 hours'; 'per record'): the wall-clock limit (s) of one
    push direction -- the tool pushes each direction as its own run (gravity, eigen, main push, tail ladder), so 'a run'
    is one direction. numerics.time_limit_s, default TIME_LIMIT_S; 0 or null = no limit. When it is reached the state at
    that moment is the result (scored by the normal rules; a target not reached is reported as not reached). Replaces
    the per-direction tail budget of PR #22 (numerics.tail_budget_s is refused with a pointer here)."""
    num = (prm or {}).get("numerics") or {}
    if "tail_budget_s" in num:
        raise ValueError("numerics.tail_budget_s was replaced by numerics.time_limit_s (wall-clock limit of one push direction, "
                         "default %.0f s)" % TIME_LIMIT_S)
    v = num.get("time_limit_s", TIME_LIMIT_S)
    if v in (None, 0, 0.0, "none", "off"):
        return None
    v = float(v)
    if v < 0:
        raise ValueError("numerics.time_limit_s must be >= 0 (0 or null = no limit), not %r" % (v,))
    return v


def stall_window(prm):
    """timelimit: the no-progress window (s) -- numerics.stall_window_s, default STALL_WINDOW_S; 0 or null = off. A push
    (main push or tail ladder) whose roof displacement has not advanced by STALL_MIN_ADVANCE_FRAC x dU0 within the window
    is stuck: it stops there and the state reached is the result, exactly as at the time limit. With the default
    STALL_MIN_ADVANCE_FRAC = 0 any converged step is progress, so only a push that commits no step for the whole window
    is stuck; a slow crawl (Ex8: 3-13 min per fine step) is not cut short and runs to the time limit."""
    v = ((prm or {}).get("numerics") or {}).get("stall_window_s", STALL_WINDOW_S)
    if v in (None, 0, 0.0, "none", "off"):
        return None
    v = float(v)
    if v < 0:
        raise ValueError("numerics.stall_window_s must be >= 0 (0 or null = off), not %r" % (v,))
    return v


class _Guard:
    """timelimit: the time limit and the no-progress (stall) test of one push direction, checked before every analysis
    attempt (an OpenSees call in progress is not interrupted, so the stop can come one attempt late)."""
    def __init__(self, t_entry, limit_s, window_s, min_advance_in, clock=None):
        self.clock = clock or time.time
        self.t_entry, self.limit_s, self.window_s, self.min_adv = t_entry, limit_s, window_s, abs(min_advance_in)
        self.t_prog, self.u_prog = self.clock(), None
        self.kind, self.text = None, None

    def seen(self, u):
        if self.u_prog is None or abs(u - self.u_prog) > self.min_adv or (self.min_adv == 0.0):
            self.u_prog, self.t_prog = u, self.clock()

    def stop(self, u):
        now = self.clock()
        if self.u_prog is None:
            self.u_prog, self.t_prog = u, now
        if self.limit_s is not None and now - self.t_entry > self.limit_s:
            self.kind = "time_limit"
            self.text = "stopped at the time limit (%.0f s) at %.2f in roof" % (self.limit_s, u)
        elif self.window_s is not None and now - self.t_prog > self.window_s:
            self.kind = "stalled"
            self.text = (("stopped as stuck (no converged step in %.0f s) at %.2f in roof" % (self.window_s, u)) if self.min_adv == 0.0 else
                         ("stopped as stuck (roof advanced no more than %.3g in in %.0f s) at %.2f in roof" % (self.min_adv, self.window_s, u)))
        return self.kind is not None


def _tail_recovery(an, rec, snapshot, roof, dof, dU0, umax, Vmax, strategies, verbose, progress=None, guard=None):
    """Descending-branch escalation ladder. Called only when the main push stopped on non-convergence
    BEFORE the curve fell to 0.8*Vmax. Each rung restarts from the last converged state:
      fine_step  -- displacement control with dU0/100 and a relaxed tolerance (1e-4, 200 iters)
      arclength  -- cylindrical arc-length integrator (handles the snap-through of the steep drop)
    timelimit: `guard` (the direction's time limit and stall test) is checked before every analysis attempt; when it
    stops the ladder the tail stays `lower_bound` with stopped_by = time_limit | stalled.
    Returns a dict the bot can act on: needed / tried / captured / status / message."""
    tail = dict(needed=True, tried=[], captured=False, status="lower_bound", stopped_by=None,
                message="curve did not lose 20% of Vmax; delta_u and mu_T are lower bounds")
    t_start = time.time()
    def out_of_time():
        if guard is not None and guard.stop(rec["u"][-1]):
            tail["stopped_by"] = guard.kind
            return True
        return False
    def reached():
        return rec["V"][-1] <= 0.8 * Vmax or rec["u"][-1] >= umax
    tst = ("NormDispIncr", 1e-4, 200, 0)
    for strat in strategies:
        if reached() or out_of_time():
            break
        start_u, steps, fails = rec["u"][-1], 0, 0
        if strat == "fine_step":
            dU = dU0 / 100.0
            while not reached() and fails < 6 and steps < 4000 and not out_of_time():
                integ = ("DisplacementControl", roof, dof, dU)
                an.set(tst, ("KrylovNewton",), integ)
                if ops.analyze(1) != 0:
                    an.set(tst, ("ModifiedNewton", "-initial"), integ)
                    if ops.analyze(1) != 0:
                        fails += 1; dU /= 2.0; continue
                fails = 0; steps += 1; snapshot()
                if guard is not None:
                    guard.seen(rec["u"][-1])
                if progress:
                    progress("tail fine_step", steps, rec["u"][-1], rec["V"][-1], Vmax)
        elif strat == "arclength":
            s_arc = abs(dU0) / 20.0; back = 0          # B8: dU0 carries the push sense; the arc length is positive
            while not reached() and fails < 6 and steps < 4000 and back < 20 and not out_of_time():
                integ = ("ArcLength", s_arc, 0.0)
                an.set(tst, ("KrylovNewton",), integ)
                if ops.analyze(1) != 0:
                    an.set(tst, ("ModifiedNewton", "-initial"), integ)
                    if ops.analyze(1) != 0:
                        fails += 1; s_arc /= 2.0; continue
                fails = 0; steps += 1
                u_prev = rec["u"][-1]; snapshot()
                if guard is not None:
                    guard.seen(rec["u"][-1])
                if progress:
                    progress("tail arclength", steps, rec["u"][-1], rec["V"][-1], Vmax)
                back = back + 1 if rec["u"][-1] < u_prev else 0      # arc-length may walk backwards: give up if it keeps doing so
        else:
            continue
        tail["tried"].append(dict(strategy=strat, steps=steps, u_from=round(start_u, 2), u_to=round(rec["u"][-1], 2),
                                  V_end=round(rec["V"][-1]), V_end_over_Vmax=round(rec["V"][-1] / Vmax, 3),
                                  stopped_by=tail["stopped_by"]))
        if verbose:
            print("[tail %s] %d steps, u %.2f -> %.2f in, V/Vmax %.3f" % (strat, steps, start_u, rec["u"][-1], rec["V"][-1] / Vmax))
    if rec["V"][-1] <= 0.8 * Vmax:
        tail.update(captured=True, status="captured", message="descending branch captured to 0.8*Vmax (delta_u valid)")
    elif rec["u"][-1] >= umax:
        tail.update(status="max_drift", message="reached the max roof drift before losing 20%; raise --max-drift to capture delta_u")
    elif tail["stopped_by"]:
        tail["message"] = ("descending-branch escalation %s before the curve lost 20%% of Vmax; delta_u and mu_T are lower bounds"
                           % guard.text)
    tail["elapsed_s"] = round(time.time() - t_start, 1)
    return tail


PUSH_MAX_CONSECUTIVE_HALVINGS = 8     # B11: a 9th consecutive halving (no converged step in between) ends the push
PUSH_MAX_TOTAL_HALVINGS = 200         # B11: runaway guard only (disclosed); far above what a recovering push needs
PUSH_MIN_STEP_FRACTION = 2.0 ** -16   # B11: absolute floor on the step, dU0 / 65536 (runaway guard)
LEGACY_TOTAL_HALVINGS = 8             # B11: the pre-fix rule stopped at the 9th halving counted over the WHOLE push


# RF-B (user request 2026-12-14): plateau-accepted maximum. Ex8 loop 3 +X spent ~37 of its 64 min halving the step at
# the peak (u 24.30 -> 24.31 in, V/Vmax 0.999-1.000) and gained nothing. Once the curve is at its maximum, a stalled
# solver is given at most PLATEAU_MAX_HALVINGS consecutive halvings, then the push stops and the maximum is accepted
# (disclosed; the descending-branch ladder and every shortfall rule are unchanged; nothing is extrapolated).
# Values: Admin proposed 5 % K0; 10 % K0 is used because all four Ex8 loop 3 pushes stalled on a hardening tangent of
# 7.5-9 % K0 at V/Vmax >= 0.998 (the IMK hardening up to the capping point, where the solver stops), so 5 % would never
# have fired there. The slope window reaches back at least PLATEAU_MIN_STEPS converged steps AND at least one nominal
# step dU0, because three tiny steps after a halving gave slopes of -259 % to +61 % K0 (round-off noise) on that curve.
PLATEAU_V_FRAC = 0.98            # V >= 0.98 Vmax
PLATEAU_SLOPE_FRAC_K0 = 0.10     # secant tangent <= 10 % of the initial elastic stiffness K0
PLATEAU_MIN_STEPS = 3            # over the last >= 3 converged steps (and >= dU0 of roof displacement)
PLATEAU_MAX_HALVINGS = 3         # at most 3 consecutive halvings on the plateau, then stop and accept the maximum


def plateau_settings(prm) -> dict:
    """RF-B: numerics.push_plateau (default true), push_plateau_v_frac, push_plateau_slope_frac_k0, push_plateau_steps,
    push_plateau_max_halvings -- validated, never silently ignored."""
    num = (prm or {}).get("numerics") or {}
    cfg = dict(on=bool(num.get("push_plateau", True)), v_frac=float(num.get("push_plateau_v_frac", PLATEAU_V_FRAC)),
               slope_frac_k0=float(num.get("push_plateau_slope_frac_k0", PLATEAU_SLOPE_FRAC_K0)),
               steps=int(num.get("push_plateau_steps", PLATEAU_MIN_STEPS)), max_halvings=int(num.get("push_plateau_max_halvings", PLATEAU_MAX_HALVINGS)))
    if not (0.5 <= cfg["v_frac"] <= 1.0):
        raise ValueError("numerics.push_plateau_v_frac must be within 0.5-1.0, not %r" % cfg["v_frac"])
    if not (0.0 <= cfg["slope_frac_k0"] < 1.0):
        raise ValueError("numerics.push_plateau_slope_frac_k0 must be within 0-1, not %r" % cfg["slope_frac_k0"])
    if cfg["steps"] < 1 or cfg["max_halvings"] < 0:
        raise ValueError("numerics.push_plateau_steps must be >= 1 and push_plateau_max_halvings >= 0")
    cfg["rule"] = ("plateau-accepted maximum: V >= %.2f Vmax and secant tangent <= %.0f%% K0 over the last >= %d converged steps "
                   "(and >= one nominal step dU0); at most %d consecutive step halvings there, then the push stops"
                   % (cfg["v_frac"], 100 * cfg["slope_frac_k0"], cfg["steps"], cfg["max_halvings"]))
    return cfg


def initial_stiffness_K0(u, V):
    """RF-B: K0 = slope of the first converged push step from the gravity state (elastic), or None."""
    if len(u) < 2 or u[1] - u[0] <= 0:
        return None
    return (V[1] - V[0]) / (u[1] - u[0])


def plateau_check(u, V, Vmax, K0, dU0, cfg):
    """RF-B: the plateau measurements at the last converged point, or None when the curve is not on its plateau
    (still rising faster than the cutoff, below v_frac * Vmax -- e.g. a softening branch past the peak -- or too few
    points). Pure function of the recorded curve."""
    n = len(u)
    if not cfg.get("on") or not K0 or K0 <= 0 or Vmax <= 0 or n < cfg["steps"] + 1:
        return None
    if V[-1] < cfg["v_frac"] * Vmax:
        return None
    j = n - 1 - cfg["steps"]
    while j > 0 and u[-1] - u[j] < dU0:
        j -= 1
    du = u[-1] - u[j]
    if du <= 0:
        return None
    slope = (V[-1] - V[j]) / du
    if slope > cfg["slope_frac_k0"] * K0:
        return None
    return dict(u_in=round(float(u[-1]), 5), V_kip=round(float(V[-1]), 3), Vmax_kip=round(float(Vmax), 3), V_over_Vmax=round(float(V[-1] / Vmax), 5),
                slope_kip_per_in=round(float(slope), 3), K0_kip_per_in=round(float(K0), 3), slope_over_K0=round(float(slope / K0), 5),
                window_steps=n - 1 - j, window_u_in=round(float(du), 5))


def parse_direction(direction):
    """B8: push label -> (axis 'X'|'Y', sense +1|-1). 'X', 'X+', '+X' -> ('X', 1); 'X-', '-X' -> ('X', -1).
    ASCE 41-23 7.4.3.2.1 (grounded: plan nlfix-nsp-001 q20r1) requires the seismic forces in both the positive and the
    negative sense; the canonical labels are 'X', 'X-', 'Y', 'Y-'."""
    s = str(direction or "").strip().upper()
    sgn = -1 if ("-" in s) else 1
    axis = s.replace("+", "").replace("-", "")
    if axis not in ("X", "Y"):
        raise ValueError("push direction %r: expected X, X-, Y or Y-" % (direction,))
    return axis, sgn


def direction_label(direction):
    axis, sgn = parse_direction(direction)
    return axis if sgn > 0 else axis + "-"


def pushover(pkg, hinges, direction, loads, prm, max_roof_drift=0.08, dU0=None, verbose=True, gravity_table=None,
             tail_strategies=("fine_step", "arclength"), progress_s=None):
    """Gravity (load control) then displacement-controlled push at the roof master in `direction`
    ('X', 'Y', or 'X-' / 'Y-' for the negative sense, B8) with the first-mode force pattern. Records the capacity curve
    (u and V positive in the push sense), story displacements, every hinge's plastic rotation and the concurrent column
    end forces (P, |M major|, |M minor|; B7, column_fc) at each step.
    The push continues until the roof reaches max_roof_drift*H, until the base shear falls below 0.2 Vmax once the roof
    is beyond 0.3 x that cap, or until the solver gives up after step-halving (A10: the push does NOT stop at 20%
    strength loss; delta_u is read at 0.8 Vmax afterwards, postprocess.p695_factors). On a solver stop above 0.8 Vmax
    the descending-branch escalation ladder (`tail_strategies`, in order) is tried. Pass () to disable.
    B11: the solver stop counts CONSECUTIVE step halvings (reset on every converged step): more than
    numerics.push_max_consecutive_halvings (default 8) in a row ends the push; runaway guards (disclosed in the stop
    reason): more than numerics.push_max_total_halvings (default 200) in total, or a step below dU0 / 65536. The total
    number of halvings is disclosed (run["halvings"]), with the roof displacement at which the pre-fix rule (9th
    halving counted over the whole push) would have stopped.

    The analysis objects are created once and changed only when the step or algorithm changes
    (StaticAnalysis, NL-11). `run["n_moment_frame_members"]` and `run["monitored"]` let the acceptance
    check refuse to call a frame acceptable when none of its moment-frame members was evaluated (NL-01).

    NL-R2-14: no time limit (user decision); a progress line (step, roof drift, V/Vmax, elapsed) is printed at most
    every `progress_s` seconds (default numerics.progress_interval_s, else 60 s; 0 = every step) when verbose."""
    t_entry = time.time()
    ok = _apply_gravity(loads)
    if ok != 0:
        raise RuntimeError("gravity stage failed in nonlinear model (%d)" % ok)
    ops.wipeAnalysis()                                      # free the gravity analysis before the eigen solve
    axis, sgn = parse_direction(direction)                  # B8: signed push (both senses, ASCE 41-23 7.4.3.2.1)
    direction = direction_label(direction)
    pat = modal_pattern(pkg, axis)
    lv = levels(pkg); dof = 1 if axis == "X" else 2
    roof = lv[-1][2]; H = lv[-1][1]
    dU0 = dU0 or H / 1500.0
    ops.timeSeries("Linear", 2); ops.pattern("Plain", 2, 2)
    for k, z, master, s in lv:
        f = [0.0] * 6; f[dof - 1] = sgn * pat["F"][k]
        ops.load(pat.get("load_node", {}).get(k, master), *f)       # R2 patch: at the level CoM (ASCE 41 7.4.3.2.3)
    ops.wipeAnalysis()                                      # drop the gravity / eigen analysis objects
    an = StaticAnalysis()
    an.set(("NormDispIncr", 1e-5, 100, 0), ("Newton",), ("DisplacementControl", roof, dof, sgn * dU0))
    fixed = [t for t, fl in pkg.model.fixes.items() if fl[dof - 1] == 1]
    cols = [e["tag"] for e in pkg.model.elements if "etype" not in e and member_kind(pkg, e) == "col"]
    from . import column_fc as CFC                                # B7: concurrent column end forces at every step
    col_meta = CFC.column_meta(pkg, axis)
    rec = dict(u=[], V=[], story_u=[], hinge_pl=[], hinge_M=[], col_N=[], col_PM=[])
    from . import base_connections as BCN                         # RF-32: elastic base springs of the HR block
    bplan = BCN.plan(pkg, prm)
    if bplan["nodes"]:
        rec["base_F"] = []
    hz = sorted(hinges)
    B = [max(hinges[t]["spec"].b_pl, 1e-9) for t in hz]
    A = [max(hinges[t]["spec"].a_pl, 1e-9) for t in hz]
    grav = [hinges[t]["kind"] != "brace" for t in hz]      # only gravity-carrying members define the b (collapse) limit
    rec["b_ratio"] = []; rec["a_ratio"] = []; rec["brace_b_ratio"] = []
    ebf = ebf_brace_meta(pkg, prm)                                # NL-R2-22: elastic force-controlled EBF braces
    ebf_tags = sorted(ebf)
    if ebf_tags:
        rec["ebf_N"] = []
    def snapshot():
        ops.reactions()
        V = -sgn * sum(ops.nodeReaction(t, dof) for t in fixed)          # B8: positive in the push sense
        rec["u"].append(sgn * ops.nodeDisp(roof, dof)); rec["V"].append(V)
        rec["story_u"].append([sgn * ops.nodeDisp(m, dof) for k, z, m, s in lv])
        pl, MM = [], []
        for t in hz:
            v, M = hinge_plastic_deformation(t, hinges[t])
            pl.append(v); MM.append(M)
        rec["hinge_pl"].append(pl); rec["hinge_M"].append(MM)
        rec["b_ratio"].append(max([abs(pl[i]) / B[i] for i in range(len(pl)) if grav[i]] or [0.0]))
        rec["a_ratio"].append(max([abs(pl[i]) / A[i] for i in range(len(pl)) if grav[i]] or [0.0]))
        rec["brace_b_ratio"].append(max([abs(pl[i]) / B[i] for i in range(len(pl)) if not grav[i]] or [0.0]))
        rec["col_N"].append([ops.eleResponse(c, "localForce")[0] for c in cols])
        rec["col_PM"].append(CFC.record(col_meta))
        if bplan["nodes"]:                                        # RF-32: base connection forces (reactions already formed)
            rec["base_F"].append({str(n): [P, M, V] for n, (P, M, V) in BCN.forces(ops, bplan, reactions=False).items()})
        if ebf_tags:                                              # axial force, + tension (first entry = gravity state)
            rec["ebf_N"].append([(ops.eleResponse(b, "axialForce") or [0.0])[0] for b in ebf_tags])
    snapshot()
    dU, umax, Vmax, step = dU0, max_roof_drift * H, 0.0, 0
    num = prm.get("numerics") or {}
    max_consec = int(num.get("push_max_consecutive_halvings", PUSH_MAX_CONSECUTIVE_HALVINGS))
    max_total = int(num.get("push_max_total_halvings", PUSH_MAX_TOTAL_HALVINGS))
    dU_floor = dU0 * PUSH_MIN_STEP_FRACTION
    halv = dict(consecutive=0, consecutive_peak=0, total=0, max_consecutive=max_consec, max_total=max_total, dU0_in=dU0, dU_floor_in=dU_floor,
                legacy_stop_u_in=None, legacy_rule="pre-fix rule: stop at the %dth halving counted over the whole push" % (LEGACY_TOTAL_HALVINGS + 1))
    if progress_s is None:
        progress_s = float(num.get("progress_interval_s", 60.0))
    progress = _Progress(direction, H, progress_s, verbose)
    progress.t0 = t_entry                                       # elapsed counts gravity + eigen too
    stop_reason = "reached max roof drift %.1f%% of H" % (100 * max_roof_drift)
    guard = _Guard(t_entry, time_limit(prm), stall_window(prm), STALL_MIN_ADVANCE_FRAC * dU0)     # timelimit
    guard.seen(rec["u"][-1])
    plat_cfg = plateau_settings(prm)                            # RF-B
    plateau = dict(accepted=False, settings={k: v for k, v in plat_cfg.items()})
    while rec["u"][-1] < umax * (1.0 - 1e-6):                  # relative tolerance: a step landing on the cap within round-off stops there
        if guard.stop(rec["u"][-1]):                             # timelimit: the state reached is the result
            stop_reason = guard.text
            break
        if not _try_analyze(an, sgn * dU, roof, dof):
            halv["consecutive"] += 1; halv["total"] += 1; dU /= 2.0       # B11: consecutive counter + disclosed total
            halv["consecutive_peak"] = max(halv["consecutive_peak"], halv["consecutive"])
            if halv["total"] == LEGACY_TOTAL_HALVINGS + 1 and halv["legacy_stop_u_in"] is None:
                halv["legacy_stop_u_in"] = rec["u"][-1]
            progress("push", step, rec["u"][-1], rec["V"][-1], Vmax, "not converged: step halved (%d in a row, %d in total), dU %.3g in"
                     % (halv["consecutive"], halv["total"], dU))
            if plat_cfg["on"] and halv["consecutive"] > plat_cfg["max_halvings"]:     # RF-B: stalled at the maximum
                pl = plateau_check(rec["u"], rec["V"], Vmax, initial_stiffness_K0(rec["u"], rec["V"]), dU0, plat_cfg)
                if pl is not None:
                    plateau.update(pl, accepted=True, halvings_at_stop=halv["consecutive"], elapsed_s=round(time.time() - t_entry, 1),
                                   text=("plateau-accepted maximum (slope %.1f%% K0 <= %.0f%% K0 over the last %d converged steps, %.3f in; "
                                         "V/Vmax %.3f): stopped after %d consecutive step halvings at roof u = %.2f in"
                                         % (100 * pl["slope_over_K0"], 100 * plat_cfg["slope_frac_k0"], pl["window_steps"], pl["window_u_in"],
                                            pl["V_over_Vmax"], halv["consecutive"], pl["u_in"])))
                    stop_reason = ("solver non-convergence at roof u=%.2f in (after %d consecutive step halvings, %d in total); %s"
                                   % (rec["u"][-1], halv["consecutive"], halv["total"], plateau["text"]))
                    break
            if halv["consecutive"] > max_consec or halv["total"] > max_total or dU < dU_floor * (1.0 - 1e-9):
                why = ("total halvings above the %d runaway cap" % max_total) if halv["total"] > max_total else \
                      ("step below dU0/65536" if dU < dU_floor * (1.0 - 1e-9) else "consecutive limit %d" % max_consec)
                stop_reason = ("solver non-convergence at roof u=%.2f in (after %d consecutive step halvings, %d in total; %s; "
                               "smallest step %.3g in)" % (rec["u"][-1], halv["consecutive"], halv["total"], why, 2.0 * dU))
                break
            continue
        halv["consecutive"] = 0                              # B11: recovery resets the consecutive count
        step += 1
        snapshot()
        guard.seen(rec["u"][-1])
        Vmax = max(Vmax, rec["V"][-1])
        progress("push", step, rec["u"][-1], rec["V"][-1], Vmax)
        if rec["V"][-1] < 0.2 * Vmax and rec["u"][-1] > 0.3 * umax:
            stop_reason = "strength dropped below 20%% of Vmax at u=%.2f in" % rec["u"][-1]; break
        if step % 20 == 0 and dU < dU0:
            dU = min(2.0 * dU, dU0)                          # try to speed back up
    if verbose:
        print("[pushover %s] T1=%.3fs (mode %d, %.0f%% mass) steps=%d Vmax=%.0f kip u_end=%.2f in  -- %s  [analysis objects: %s] elapsed %s"
              % (direction, pat["T1"], pat["mode"], 100 * pat["meff_frac"], step, Vmax, rec["u"][-1], stop_reason, an.issued,
                 progress.elapsed()), flush=True)
    captured_main = rec["V"][-1] <= 0.8 * Vmax
    # NL-22: "captured" only when the main push itself fell to 0.8 Vmax; a stop above 0.8 Vmax is never "captured"
    tail = dict(needed=not captured_main, tried=[], captured=captured_main,
                status="captured" if captured_main else "lower_bound",
                message="the main push fell to 0.8*Vmax (delta_u valid)" if captured_main else
                        "curve did not lose 20% of Vmax; delta_u and mu_T are lower bounds")
    if rec["b_ratio"] and rec["b_ratio"][-1] >= 0.95 and rec["V"][-1] > 0.8 * Vmax:
        # hinges have reached rotation b (loss of gravity-load capacity): a NON-SIMULATED collapse point.
        # FEMA P-695 takes delta_u at the earlier of 20% strength loss and such a point, so this is a valid end.
        i_b = next(i for i, r in enumerate(rec["b_ratio"]) if r >= 0.95)
        tail = dict(needed=False, tried=[], captured=True, status="component_limit", u_component_limit=rec["u"][i_b],
                    message="hinge plastic rotation reached b (loss of gravity capacity) at roof u=%.2f in before 20%% strength loss; "
                            "delta_u taken there (P-695 non-simulated collapse rule) -- not a solver problem" % rec["u"][i_b])
        stop_reason += "; component rotation limit b reached (max theta_pl/b = %.2f)" % rec["b_ratio"][-1]
    elif stop_reason.startswith("solver") and not captured_main:
        if tail_strategies:
            tail = _tail_recovery(an, rec, snapshot, roof, dof, sgn * dU0, umax, Vmax, tail_strategies, verbose, progress,
                                  guard=guard)
            Vmax = max(Vmax, max(rec["V"]))
            if tail["captured"]:
                stop_reason += "; descending branch recovered by %s" % "+".join(t["strategy"] for t in tail["tried"])
            elif tail.get("stopped_by"):
                stop_reason += "; tail ladder " + guard.text
        else:
            tail["message"] = ("solver stopped above 0.8*Vmax and the descending-branch escalation is disabled (--tail none); "
                               "delta_u and mu_T are lower bounds")
    elif guard.kind and not captured_main:                      # timelimit: main push stopped by the limit / stall test
        tail = dict(needed=True, tried=[], captured=False, status="lower_bound", stopped_by=guard.kind,
                    message="main push %s before the curve lost 20%% of Vmax; delta_u and mu_T are lower bounds" % guard.text)
    elif stop_reason.startswith("reached max") and not captured_main:
        tail = dict(needed=True, tried=[], captured=False, status="max_drift",
                    message="reached the max roof drift before losing 20%; raise --max-drift to capture delta_u")
    kinds = {}
    for t in hz:
        kinds[hinges[t]["kind"]] = kinds.get(hinges[t]["kind"], 0) + 1
    ops.wipeAnalysis()
    if verbose:
        print("[pushover %s] done: %d steps, roof u %.2f in, elapsed %s" % (direction, len(rec["u"]) - 1, rec["u"][-1], progress.elapsed()), flush=True)
    return dict(direction=direction, axis=axis, sense=sgn, halvings=halv, plateau=plateau, col_fc_meta=col_meta, H=H, col_tags=cols, tail=tail, elapsed_s=round(time.time() - progress.t0, 1),
                gravity_table_QG=[r["QG_kip"] for r in (gravity_table or [])], heights=[lv[0][1]] + [lv[i][1] - lv[i - 1][1] for i in range(1, len(lv))],
                pattern=pat, rec=rec, hinge_tags=hz, stop_reason=stop_reason, Vmax=Vmax, roof_node=roof,
                n_moment_frame_members=moment_frame_members(pkg), monitored=kinds, analysis_objects=dict(an.issued),
                ebf_brace_tags=ebf_tags, ebf_braces=ebf)
