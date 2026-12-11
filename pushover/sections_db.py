"""sections_db.py -- AISC Shapes Database v16 lookups (aisc_shapes.csv, same file steltic ships)."""
import csv, os, re
from functools import lru_cache

_HERE = os.path.dirname(os.path.abspath(__file__))
_CSV = os.path.join(_HERE, "aisc_shapes.csv")


@lru_cache(maxsize=1)
def _table():
    out = {}
    with open(_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            lab = row["AISC_Manual_Label"].strip().upper().replace(" ", "")
            rec = {}
            for k, v in row.items():
                if k == "AISC_Manual_Label":
                    continue
                try:
                    rec[k] = float(v)
                except (TypeError, ValueError):
                    # NL-R2-28: HSS / pipe rows carry "–" (or blank) in the W-shape columns d, tw, bf, tf, Cw, rts, ho:
                    # a non-numeric property is None, never a string that later arithmetic trips over.
                    rec[k] = v if k == "Type" else None
            out[lab] = rec
    return out


# ATC-114 cruciform approx (cfg.py eng.SEC CRUC_LO/UP = W+WT). Not in AISC manual.
# Geometry (d,tw,bf,tf) and plastic moduli from PRIMARY W for scissors PZ + IMK hinges;
# A/Ix/Iy/J match elastic pack combined properties. DISCLOSE vs true cruciform PZ/hinge.
_CUSTOM = {
    "CRUC_LO": {  # W24X229 + WT12X88
        "alias_primary": "W24X229",
        "A": 93.0, "Ix": 7890.0, "Iy": 970.0, "J": 63.2,
        "note": "ATC114 cruciform approx: primary W24X229 geo/Z; combined A/I/J",
    },
    "CRUC_UP": {  # W24X176 + WT12X51.5
        "alias_primary": "W24X176",
        "A": 66.8, "Ix": 5739.7, "Iy": 683.0, "J": 27.43,
        "note": "ATC114 cruciform approx: primary W24X176 geo/Z; combined A/I/J",
    },
}


_BRB_RE = re.compile(r"^BRB[-_ ]*(?:A\s*SC|ASC|CORE|A)?[-_ =]*([0-9]+(?:\.[0-9]+)?)", re.I)


def is_brb(section) -> bool:
    """True for a buckling-restrained-brace label (HR writes "BRB-Asc22.5"; also "BRB22.5", "BRB-A22.5")."""
    return bool(section) and str(section).strip().upper().replace(" ", "").startswith("BRB")


def parse_brb_label(section):
    """Core area Asc (in^2) encoded in a BRB label, or None when the label carries no number.

    NL-02: the HR package labels BRBs "BRB-Asc22.5" (steel-core area Asc = 22.5 in^2). That number is the
    YIELDING core area. The HR elastic truss area is KF*Asc (KF ~ 1.5, the stiffness modification factor for the
    stiffer non-yielding ends) and must never be used as the yielding area."""
    if not is_brb(section):
        return None
    m = _BRB_RE.match(str(section).strip())
    return float(m.group(1)) if m else None


def link_shear_props(section: str, Fye: float) -> dict:
    """EBF link section quantities (kip, in).

    Vp = 0.6*Fye*Alw with Alw = (d - 2tf)*tw  -- AISC 341-22 F3.5b.2 (Eq. F3-2) with Fye in place of Fy, which is
    AISC 342-22 C2.3a.2 (expected shear strength of a shear-yielding beam = Vpe of Seismic Provisions F3).
    Mp = Zx*Fye -- AISC 342-22 C2.3a.1 (no lateral-torsional buckling reduction for a link of length e).
    As = d*tw  -- effective shear area of AISC 342-22 Commentary Eq. C-E2-2 (link elastic shear stiffness)."""
    p = props(section)
    Alw = (p["d"] - 2.0 * p["tf"]) * p["tw"]
    return dict(d=p["d"], tw=p["tw"], tf=p["tf"], bf=p["bf"], Zx=p["Zx"], Ix=p["Ix"], A=p["A"],
                Alw=Alw, As=p["d"] * p["tw"], Vp=0.6 * Fye * Alw, Mp=p["Zx"] * Fye)


_DIM = r"(\d+(?:\.\d+)?(?:-\d+/\d+)?|\d+/\d+)"


def _dim(tok: str) -> float:
    """'5-1/2' -> 5.5, '3/8' -> 0.375, '0.500' -> 0.5, '10' -> 10.0 (AISC Manual label dimensions)."""
    whole, _, frac = tok.partition("-")
    if "/" in whole:                                   # pure fraction, e.g. 3/8
        a, b = whole.split("/"); return float(a) / float(b)
    v = float(whole)
    if frac:
        a, b = frac.split("/"); v += float(a) / float(b)
    return v


def parse_hss_label(section) -> dict | None:
    """Geometry encoded in an HSS / pipe label (NL-R2-28). AISC Manual labels:
      rectangular / square HSS  'HSS10X10X5/16', 'HSS5-1/2X5-1/2X3/8', 'HSS12X8X1/2'  -> kind 'rect', H, B, t_nom
      round HSS                 'HSS6.625X0.280', 'HSS5.563X.258'                     -> kind 'round', OD, t_nom
      pipe                      'Pipe5STD', 'Pipe8XS', 'Pipe4XXS'                     -> kind 'pipe' (no dims in the label)
    t_des = 0.93 t_nom (AISC 360-22 B4.2: HSS to standards other than A1065 / A1085, e.g. A500). None for other shapes."""
    s = str(section or "").strip().upper().replace(" ", "")
    from . import builtup_box as BB                       # NL-R2-37: welded built-up box BOX<B>X<t> (plates, t_des = t)
    box = BB.parse(s)
    if box:
        return box
    if s.startswith("PIPE"):
        return dict(kind="pipe", label=s)
    if not s.startswith("HSS"):
        return None
    body = s[3:].replace("X.", "X0.")
    m = re.fullmatch(_DIM + "X" + _DIM + "X" + _DIM, body)
    if m:
        H, B, t = (_dim(g) for g in m.groups())
        return dict(kind="rect", H=H, B=B, t_nom=t, t_des=0.93 * t)
    m = re.fullmatch(_DIM + "X" + _DIM, body)
    if m:
        D, t = (_dim(g) for g in m.groups())
        return dict(kind="round", OD=D, t_nom=t, t_des=0.93 * t)
    return None


# NL-R2-28 (review D3): HSS / pipe material by shape type. Ry: AISC 341-22 Table A3.2 (RAG spec:AISC_341_22 A3.2:
# A500 Gr. C 1.3, A53 1.6). Fy: ASTM A500 Gr. C 50 ksi shaped (rectangular / square) and 46 ksi round, ASTM A53 Gr. B
# 35 ksi (AISC 360-22 B4.2 User Note: pipe designed as round HSS when it conforms to A53 Gr. B) -- the Fy values are the
# ASTM minimums as tabulated in the AISC Manual (Table 2-4); they are not in the RAG corpus.
HSS_MATERIALS = {
    "rect": dict(Fy=50.0, Ry=1.3, spec="ASTM A500 Gr. C (rectangular / square HSS)"),
    "round": dict(Fy=46.0, Ry=1.3, spec="ASTM A500 Gr. C (round HSS)"),
    "pipe": dict(Fy=35.0, Ry=1.6, spec="ASTM A53 Gr. B (pipe)"),
}


def hss_material(section, prm=None, tag=None) -> dict | None:
    """Material of an HSS / pipe / built-up box label: dict(Fy, Ry, Fye, spec, kind[, built_up][, mapped]); None for
    other shapes. B5 (scope fix 2026-12): with `prm`, the per-section material map (pushover.material_map: parameter
    file by tag / label, then the grades the HR package records) comes first and the result carries mapped=True; without
    a mapped entry, the defaults by shape type (HSS_MATERIALS; built-up box builtup_box.MATERIAL, A572 Gr. 50) as
    before."""
    g = parse_hss_label(section)
    if not g:
        return None
    if g.get("built_up"):                                 # NL-R2-37: A572 Gr. 50 plates, not A500 (fallback, see B5)
        from . import builtup_box as BB
        m = dict(BB.MATERIAL)
        m.update(kind=g["kind"], built_up=True)
    else:
        m = dict(HSS_MATERIALS[g["kind"]])
        m.update(kind=g["kind"])
    if prm is not None:
        from . import material_map as MM
        mm = MM.lookup(prm, section, tag)
        if mm:
            m.update(Fy=mm["Fy"] if mm["Fy"] is not None else m["Fy"], Ry=mm["Ry"] if mm["Ry"] is not None else m["Ry"],
                     spec=mm["spec"], mapped=True, grade=mm["grade"], flags=list(mm["flags"]))
        elif g.get("built_up"):                           # B5: disclosed -- the fallback grade, not a recorded one
            fb = prm.setdefault("_material_box_fallback", [])
            if str(section).upper() not in fb:
                fb.append(str(section).upper())
    m["Fye"] = m["Fy"] * m["Ry"]
    return m


def hss_wall_slenderness(section) -> dict | None:
    """Rectangular HSS wall slenderness with the design wall thickness (AISC 360-22 B4.1b / B4.2: b = B - 3t,
    h = H - 3t when the corner radius is not known, t = 0.93 t_nom). -> dict(b_t, h_t, lam = max, t_des)."""
    g = parse_hss_label(section)
    if not g or g["kind"] != "rect":
        return None
    t = g["t_des"]
    off = 2.0 if g.get("built_up") else 3.0               # NL-R2-37: built-up box -> clear distance between plates B - 2t
    b_t, h_t = (g["B"] - off * t) / t, (g["H"] - off * t) / t
    return dict(b_t=b_t, h_t=h_t, lam=max(b_t, h_t), t_des=t, H=g["H"], B=g["B"])


def props(section: str) -> dict:
    """Section properties (in, in^2, in^4). Adds h/tw and bf/2tf compactness ratios (h ~ d - 2tf here;
    the tabulated h/tw is not in this csv, so the ratio is approximate and flagged as such).
    BRB labels are not rolled shapes: they raise a KeyError that names the BRB path (hinge_models.brb_spec)."""
    t = _table()
    key = section.strip().upper().replace(" ", "")
    if is_brb(key):
        raise KeyError(f"section {section!r} is a buckling-restrained brace (core area label), not an AISC shape -- "
                       "build it with hinge_models.brb_spec (NL-02)")
    if key in _CUSTOM:
        cust = _CUSTOM[key]
        prim = cust["alias_primary"].strip().upper().replace(" ", "")
        if prim not in t:
            raise KeyError(f"custom section {section!r} primary {prim!r} not in aisc_shapes.csv")
        p = dict(t[prim])
        for k in ("A", "Ix", "Iy", "J"):
            if k in cust:
                p[k] = float(cust[k])
        p["custom_section"] = key
        p["custom_note"] = cust.get("note", "")
        # fall through to compactness ratios below
    elif key not in t:
        from . import builtup_box as BB                   # NL-R2-37: built-up box columns (toolkit box_props)
        p = BB.props(key) or BB.i_section(key)           # NL-R2-38: + built-up I-sections declared in nl_sections.json
        if p is None:
            raise KeyError(f"section {section!r} not in aisc_shapes.csv")
    else:
        p = dict(t[key])
    hss = parse_hss_label(key)
    if hss:
        p["hss"] = hss                                    # NL-R2-28: HSS / pipe geometry from the label
    if all(k in p and isinstance(p[k], float) for k in ("d", "tw", "bf", "tf")):
        p["h_tw"] = (p["d"] - 2.0 * p["tf"]) / p["tw"]        # approx: clear web ~ d - 2tf (no fillets)
        p["bf_2tf"] = p["bf"] / (2.0 * p["tf"])
        p["h_tw_approx"] = True
    return p


def find_by_props(A: float, Ix: float, tol=0.02):
    """Reverse lookup (elasticBeamColumn args -> W-shape) when member_schedule.csv is missing."""
    best = None
    for lab, p in _table().items():
        if not isinstance(p.get("A"), float) or not isinstance(p.get("Ix"), float):
            continue
        if abs(p["A"] - A) <= tol * A and abs(p["Ix"] - Ix) <= tol * Ix:
            best = lab
            break
    return best
