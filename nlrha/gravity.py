"""gravity.py -- floor areas, tributaries and live loads for the Chapter 16 gravity case (ASCE 7-22 16.3.2 / 16.3.3).

Earlier builds took each level's area as the bounding box of its diaphragm slaves and a hard-coded 20 psf roof live
load on the top level only. On stepped plans that over-counts (Ex16 L2: 21,952 ft2 against 10,976 ft2 framed; Ex8:
+35%), puts the floor live load on lower roofs (Ex16's gym and link roofs at L2), and spreads the level load equally
over every slave -- including chevron apex nodes held only by braces (Ex1).

Here the framed floor plate is rebuilt from the package's own geometry, the same way the HR engine builds it
(engine3d.floor_area_ft2: bays whose four grid corners exist on the level):
  * grid nodes = diaphragm slaves lying on a column line of that level (an x and a y shared with a column node), so
    mid-span nodes (chevron apexes, link ends) never become bay corners;
  * a bay = a grid node, its nearest grid neighbours in +x and +y, and the diagonal corner -- all present;
  * a bay is ROOF on the top level, on a level listed in cfg roof_levels, or when no bay of ANY higher level covers
    its centroid (NL-R2-06: the HR engine's rule, static_model._finish_model -- split levels: Ex13's office L2 at 14 ft
    is covered by the office L3, not by the workshop mezzanine, the next level up), else FLOOR;
  * live load per bay: floor -> cfg L_by_level[k] or L_floor; roof -> cfg Lr (default 20 psf);
  * each bay's area, live load and dead load are lumped in equal shares to the bay corners that sit on a COLUMN
    (a quarter each when all four do), so the spatial distribution 16.3.3 asks for follows the floor plate and the
    column axial forces follow the tributary areas; nodes that carry no floor, and beam-only grid nodes (Ex16's 7/D,
    a column omitted under a long-span girder), carry no nodal gravity. Loading a beam-only node with the level-average
    dead load would put the floor density on a light roof girder as a point load (Ex16: the 56-ft gym girder yields
    under gravity alone, because the level's seismic weight averages the 75 psf classroom floors with the 24 psf gym
    roof); the girders' own gravity moments are not part of this nodal idealisation (as before).
The level dead load D is the recorded seismic weight of the level (mass x g: D + cladding + the cfg's extra mass) less
the HR seismic-weight-only inputs (C1-15, dead_load_adjustment), distributed in proportion to the tributary floor area.

Roof live load Lr is NOT "L" in ASCE 7 terms; 16.3.2 speaks of L only (C1-14). nlrha/model.py leaves it out of the
16.3.2 case by default (gravity.include_roof_live = false); occupiable roofs (cfg occupied_roof_levels) are L. The
roof live load is still tabulated here so the engineer can see it. A level without detectable bays (skewed or non-orthogonal grids) falls back to the convex
hull of its slaves, loaded on its column nodes only, and says so in the table (`method`).
"""
from __future__ import annotations

_R = 1


def _k(x):
    return round(float(x), _R)


# --------------------------------------------------------------------------- cfg.py (executed values, NL-R2-06)
def cfg_loads(pkg):
    """Live-load inputs from the package's EXECUTED cfg (pushover.cfg_values; NL-R2-06 remainder -- the text is never
    regexed, so a docstring / comment can no longer supply a load). Keys: L_floor, Lr, L_by_level {k: psf}, snow,
    snow_by_level, source notes. Missing keys -> None / {}; L_floor then falls back to the package basis as before."""
    from pushover import cfg_values as CV
    out = dict(L_floor=None, Lr=None, L_by_level={}, sources={})
    path = getattr(pkg, "root", None)
    cfg, why = CV.executed_cfg(path) if path is not None else (None, "no package root")
    for key in ("L_floor", "Lr"):
        v = CV.number(CV.get(cfg, key))
        if v is not None:
            out[key] = v; out["sources"][key] = "cfg.py"
    lbl = CV.num_map(CV.get(cfg, "L_by_level"))
    if lbl:
        out["L_by_level"] = lbl; out["sources"]["L_by_level"] = "cfg.py"
    # NL-R2-16: roof snow S (psf) for Eq. (16.4-3) of 16.4.2.1 Exception 2 (cfg `snow`, per level `snow_by_level`)
    out["snow"] = CV.number(CV.get(cfg, "snow"))
    if out["snow"] is not None:
        out["sources"]["snow"] = "cfg.py"
    out["snow_by_level"] = CV.num_map(CV.get(cfg, "snow_by_level"))
    # NL-R2-06 (gravity roof levels): the levels the HR design declares as roofs (cfg `roof_levels`), the same flag the
    # HR engine's static model uses (static_model._finish_model: roof bay when k is the top level, k in roof_levels, or
    # the bay is framed at no level above)
    rl = CV.get(cfg, "roof_levels")
    try:
        out["roof_levels"] = sorted({int(x) for x in rl}) if isinstance(rl, (list, tuple, set)) else []
    except (TypeError, ValueError):
        out["roof_levels"] = []
    if out["roof_levels"]:
        out["sources"]["roof_levels"] = "cfg.py"
    if out["snow_by_level"]:
        out["sources"]["snow_by_level"] = "cfg.py"
    # B30 (scope fix 2026-12): occupiable roofs (HR static_model.occupied_roof_levels): their roof-bay live load
    # (cfg Lr_by_level / Lr) is an occupancy live load L, not a roof live load Lr (ASCE 41-23 7.2.3.2)
    orl = CV.get(cfg, "occupied_roof_levels")
    try:
        out["occupied_roof_levels"] = sorted({int(x) for x in (orl.keys() if isinstance(orl, dict) else orl)}) if orl else []
    except (TypeError, ValueError, AttributeError):
        out["occupied_roof_levels"] = []
    out["Lr_by_level"] = CV.num_map(CV.get(cfg, "Lr_by_level"))
    # C1-15: the HR engine's seismic-weight-only inputs (engine3d.floor_w: added to W, never to gravity) and the 12.7.2
    # live / snow shares that W can carry -- read so that D can be the dead load, not the seismic weight
    out["seismic_mass_only"] = _level_values(CV.get(cfg, "seismic_mass_only"))
    out["seismic_weight_kip"] = _level_values(CV.get(cfg, "seismic_weight_kip"))
    out["storage_in_W"] = bool(CV.get(cfg, "storage") or CV.get(cfg, "storage_levels"))
    if cfg is None:
        out["sources"]["cfg"] = why
    if out["L_floor"] is None and getattr(pkg.basis, "L_floor_psf", None) is not None:
        out["L_floor"] = float(pkg.basis.L_floor_psf); out["sources"]["L_floor"] = pkg.basis.sources.get("L_floor_psf", "package basis")
    return out


def _level_values(v):
    """{int level: value} or {"all": value} from a cfg per-level input (a number applies to every level)."""
    from pushover import cfg_values as CV
    n = CV.number(v)
    if n is not None:
        return {"all": n}
    return CV.num_map(v)


def _lvl(m, k):
    return float(m.get(k, m.get("all", 0.0)) or 0.0)


def dead_load_adjustment(info, lv, basis="dead"):
    """C1-15 -- the dead load D (ASCE 7-22 16.3.2; ASCE 41-23 7.2.3.1 QD) of level lv from its recorded seismic weight
    (grounded: plans c1-SNL-001a q09, c1-SNL-001b q26: D / QD is the dead load). The recorded mass is the HR seismic
    weight W (12.7.2): dead + cladding + member self-weight + the cfg's seismic-weight-only inputs (engine3d.floor_w:
    cfg seismic_mass_only {k: psf} -- e.g. the 12.7.2 item-2 partition allowance, which the floor live load already
    carries as L -- and seismic_weight_kip {k: kip}, lumped equipment), which the HR engine never applies as gravity.
    basis "dead" (default) removes seismic_mass_only (psf x the level's framed area); lumped equipment is dead load
    physically and is kept (stated); "seismic_weight" keeps W unchanged (earlier builds, disclosed). Storage live (12.7.2 item 1) and roof snow
    (item 4) shares that W may also carry are NOT removed: they are listed as open items. Returns
    dict(remove_kip, parts [text], open_items [text])."""
    k = lv["k"]
    parts, items, rem = [], [], 0.0
    if str(basis).lower() == "dead":
        psf = _lvl(info.get("seismic_mass_only") or {}, k)
        if psf:
            kip = psf * lv["area_ft2"] / 1000.0
            rem += kip; parts.append("L%d: seismic-weight-only %.3g psf x %.0f ft2 = %.1f kip removed" % (k, psf, lv["area_ft2"], kip))
    kip = _lvl(info.get("seismic_weight_kip") or {}, k)
    if kip:                                                         # lumped equipment: physically dead load -> kept
        parts.append("L%d: cfg seismic_weight_kip %.1f kip (lumped equipment) kept in D" % (k, kip))
    if info.get("storage_in_W"):
        items.append("cfg declares storage: the 12.7.2 item-1 storage live share in the recorded seismic weight is not removed from D (open item)")
    sn = max([float(info.get("snow") or 0.0)] + [float(x) for x in (info.get("snow_by_level") or {}).values()])
    if sn > 45.0:
        items.append("roof snow %.0f psf: the 12.7.2 item-4 snow share in the recorded seismic weight is not removed from D (open item)" % sn)
    return dict(remove_kip=rem, parts=parts, open_items=items)


# --------------------------------------------------------------------------- geometry
def _column_nodes(pkg):
    from pushover import nonlinear_model as NM
    s = set()
    for e in pkg.model.elements:
        if "etype" in e:
            continue
        if NM.member_kind(pkg, e) == "col":
            s.add(e["n1"]); s.add(e["n2"])
    return s


def _hull_area(pts):
    P = sorted(set(pts))
    if len(P) < 3:
        return 0.0
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, up = [], []
    for p in P:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(P):
        while len(up) >= 2 and cross(up[-2], up[-1], p) <= 0:
            up.pop()
        up.append(p)
    h = lo[:-1] + up[:-1]
    return abs(sum(h[i][0] * h[(i + 1) % len(h)][1] - h[(i + 1) % len(h)][0] * h[i][1] for i in range(len(h)))) / 2.0


def gravity_excluded_nodes(pkg):
    """B4 (scope fix 2026-12): nodes that must never take a gravity share -- the rigid-diaphragm masters and every node
    whose vertical translation is fixed (the HR centre-of-mass node cmtag(k) and the masters are written with
    fix(0, 0, 1, 1, 1, 0)): a load there goes straight into its support instead of down the columns."""
    out = {master for _p, master, _s in pkg.model.diaphragms}
    out.update(t for t, fl in pkg.model.fixes.items() if len(fl) > 2 and int(fl[2]) == 1)
    return out


def level_bays(pkg):
    """Per diaphragm level: dict(k, z, master, slaves, bays=[dict(corners=(n00, n10, n01, n11), x0, x1, y0, y1, area_in2)],
    grid_nodes, column_nodes). Z-fixed nodes (centre-of-mass nodes) and masters never become grid nodes (B4)."""
    from pushover import nonlinear_model as NM
    nodes = pkg.model.nodes
    cols = _column_nodes(pkg)
    excl = gravity_excluded_nodes(pkg)
    out = []
    for k, z, master, slaves in NM.levels(pkg):
        slaves = [n for n in slaves if n not in excl]
        xy = {}
        for n in slaves:
            xy.setdefault((_k(nodes[n][0]), _k(nodes[n][1])), n)
        cxy = [(_k(nodes[n][0]), _k(nodes[n][1])) for n in slaves if n in cols]
        colX = {p[0] for p in cxy}; colY = {p[1] for p in cxy}
        G = {p: n for p, n in xy.items() if p[0] in colX and p[1] in colY}
        rows, colsx = {}, {}
        for (x, y) in G:
            rows.setdefault(y, []).append(x); colsx.setdefault(x, []).append(y)
        for v in rows.values(): v.sort()
        for v in colsx.values(): v.sort()
        bays = []
        for (x, y), n in G.items():
            r = rows[y]; c = colsx[x]
            ix = r.index(x); iy = c.index(y)
            if ix + 1 >= len(r) or iy + 1 >= len(c):
                continue
            x1 = r[ix + 1]; y1 = c[iy + 1]
            if (x1, y1) not in G:
                continue
            bays.append(dict(corners=(n, G[(x1, y)], G[(x, y1)], G[(x1, y1)]), x0=x, x1=x1, y0=y, y1=y1, area_in2=(x1 - x) * (y1 - y)))
        out.append(dict(k=k, z=z, master=master, slaves=list(slaves), bays=bays, grid_nodes=G, column_nodes=[n for n in slaves if n in cols]))
    return out


def _covered(bay, bays_above):
    cx = 0.5 * (bay["x0"] + bay["x1"]); cy = 0.5 * (bay["y0"] + bay["y1"])
    return any(b["x0"] - 1e-6 <= cx <= b["x1"] + 1e-6 and b["y0"] - 1e-6 <= cy <= b["y1"] + 1e-6 for b in bays_above)


def tributary(pkg, live_psf=None, roof_live_psf=None):
    """Floor plate, tributaries and unreduced live load per level.

    Returns (levels, info): levels = [dict(k, z, master, slaves, area_ft2, floor_ft2, roof_ft2, L0_floor_psf, Lr_psf,
    L0_kip (unreduced live, floors), Lr_kip (unreduced roof live), node_area {node: ft2}, node_L0 {node: kip floor live},
    node_Lr {node: kip roof live}, method, bays)], info = cfg_loads(..) plus defaults used."""
    cl = cfg_loads(pkg)
    Lf_default = live_psf if live_psf is not None else (cl["L_floor"] if cl["L_floor"] is not None else 50.0)
    Lr = roof_live_psf if roof_live_psf is not None else (cl["Lr"] if cl["Lr"] is not None else 20.0)
    info = dict(cl, L_floor_used=Lf_default, Lr_used=Lr,
                L_floor_basis=("argument" if live_psf is not None else cl["sources"].get("L_floor", "default 50 psf (no cfg L_floor)")),
                Lr_basis=("argument" if roof_live_psf is not None else cl["sources"].get("Lr", "default 20 psf (no cfg Lr)")))
    LB = level_bays(pkg)
    nodes = pkg.model.nodes
    rl = set(cl.get("roof_levels") or [])
    out = []
    for i, lb in enumerate(LB):
        k = lb["k"]; top = (i == len(LB) - 1)
        Lf = cl["L_by_level"].get(k, Lf_default) if live_psf is None else live_psf
        # NL-R2-06 (gravity roof levels): coverage by the union of ALL higher levels (a split-level building's next
        # level up can be the other wing: Ex13 office L2 at k=1 vs workshop mezzanine k=2 -- every office bay of k=1..3
        # read as roof, 20 psf Lr instead of 65 psf and snow on it), and the cfg's declared roof levels
        above = [b for lb2 in LB[i + 1:] for b in lb2["bays"]] if not top else []
        roof_level = top or (k in rl)
        node_area, node_L0, node_Lr, node_roof = {}, {}, {}, {}
        bay_list = []                                            # B3: per-bay records for the member-load distribution
        colset = set(lb["column_nodes"])
        floor_in2 = roof_in2 = 0.0
        if lb["bays"]:
            method = "bays"
            for b in lb["bays"]:
                roof = roof_level or not _covered(b, above)
                a_ft2 = b["area_in2"] / 144.0
                if roof:
                    roof_in2 += b["area_in2"]
                else:
                    floor_in2 += b["area_in2"]
                tgt = [n for n in b["corners"] if n in colset] or list(b["corners"])
                bay_list.append(dict(b, area_ft2=a_ft2, roof=bool(roof), L0_psf=(0.0 if roof else Lf), Lr_psf=(Lr if roof else 0.0),
                                     column_corners=tgt))
                sh = a_ft2 / len(tgt)
                for n in tgt:
                    node_area[n] = node_area.get(n, 0.0) + sh
                    if roof:
                        node_Lr[n] = node_Lr.get(n, 0.0) + Lr * sh / 1000.0
                        node_roof[n] = node_roof.get(n, 0.0) + sh
                    else:
                        node_L0[n] = node_L0.get(n, 0.0) + Lf * sh / 1000.0
        else:
            method = "convex-hull fallback (no orthogonal bays found)"
            pts = [(nodes[n][0], nodes[n][1]) for n in lb["slaves"]]
            a_in2 = _hull_area(pts)
            tgt = lb["column_nodes"] or lb["slaves"]                  # (Z-fixed / master nodes already excluded, B4)
            if roof_level or not any(lb2["slaves"] for lb2 in LB[i + 1:]):
                roof_in2 = a_in2
            else:
                floor_in2 = a_in2
            for n in tgt:
                node_area[n] = a_in2 / 144.0 / len(tgt)
                if roof_in2:
                    node_Lr[n] = Lr * a_in2 / 144.0 / len(tgt) / 1000.0
                    node_roof[n] = a_in2 / 144.0 / len(tgt)
                else:
                    node_L0[n] = Lf * a_in2 / 144.0 / len(tgt) / 1000.0
        out.append(dict(k=k, z=lb["z"], master=lb["master"], slaves=lb["slaves"], area_ft2=(floor_in2 + roof_in2) / 144.0,
                        floor_ft2=floor_in2 / 144.0, roof_ft2=roof_in2 / 144.0, L0_floor_psf=Lf, Lr_psf=Lr,
                        L0_kip=sum(node_L0.values()), Lr_kip=sum(node_Lr.values()), node_area=node_area, node_L0=node_L0, node_Lr=node_Lr, node_roof_ft2=node_roof,
                        method=method, bays=len(lb["bays"]), bay_list=bay_list))
    return out, info


def column_snow_axial(pkg):
    """NL-R2-16: roof snow axial force S (kip) of every column for Eq. (16.4-3) of ASCE 7-22 16.4.2.1 Exception 2.
    Snow (cfg `snow`, or `snow_by_level` {k: psf}) on the ROOF bays of each level (the same framed plate and quarter-bay
    lumping as the 16.3.2 gravity), carried down each vertical column line: a column takes the snow lumped on the nodes
    of its line at and above its top. Returns ({col_tag: kip}, basis text); no snow in cfg.py -> ({}, "S = 0 ...")."""
    from pushover import nonlinear_model as NM
    cl = cfg_loads(pkg)
    if not cl.get("snow") and not cl.get("snow_by_level"):
        return {}, "S = 0 (no roof snow load in cfg.py)"
    levels, _ = tributary(pkg)
    nodes = pkg.model.nodes
    node_S = {}
    for lv in levels:
        psf = cl["snow_by_level"].get(lv["k"], cl.get("snow") or 0.0)
        for n, a in (lv.get("node_roof_ft2") or {}).items():
            node_S[n] = node_S.get(n, 0.0) + psf * a / 1000.0
    out = {}
    key = lambda n: (_k(nodes[n][0]), _k(nodes[n][1]))
    for e in pkg.model.elements:
        if "etype" in e or NM.member_kind(pkg, e) != "col" or key(e["n1"]) != key(e["n2"]):
            continue
        z_top = max(nodes[e["n1"]][2], nodes[e["n2"]][2])
        out[e["tag"]] = sum(s for n, s in node_S.items() if key(n) == key(e["n1"]) and nodes[n][2] >= z_top - 1e-6)
    return out, "roof snow %s psf%s on the roof bays (cfg.py), tributary to the column lines" % (
        cl.get("snow"), (" (by level %s)" % cl["snow_by_level"]) if cl.get("snow_by_level") else "")
