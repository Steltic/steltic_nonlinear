"""material_map.py -- per-section material (Fy, Ry) for the NSP, the NLRHA and the DDM (scope fix B5, 2026-12).

Before this module one W-shape Fy x Ry (hinge_params `material`) served every W shape, rectangular / round HSS and pipe
took fixed A500 / A53 values by shape type (sections_db.HSS_MATERIALS) and every welded built-up box was hard-coded
ASTM A572 Gr. 50, Ry 1.1 (builtup_box.MATERIAL). A588 box plates (Fy 42 / 46 ksi) were then modelled up to 19 % too
strong, and an A913 Gr. 65 member up to 23 % too weak.

The material of a member is now resolved, in this order:
  1. `material_map.by_tag`      -- the parameter file, by element tag (the member, not its section: one label may be
                                   used by members of different grades);
  2. `material_map.by_section`  -- the parameter file, by section label;
  3. the HR package, by label   -- cfg['materials'] rows that name the section label (e.g. "ASTM A588 plate ... for
                                   BOX84X7 ... Fy = 42 ksi"); a label recorded with two different grades is NOT mapped
                                   (the package does not say which member) and is reported, so the engineer gives by_tag;
  4. the HR package, by class   -- cfg['materials'] rows for "Wide-flange shapes", "Rectangular / square HSS",
                                   "Round HSS", "Pipe", "Built-up box ..." (grade and Fy as recorded);
  5. the previous defaults      -- W: hinge_params `material`; HSS / pipe: the consumer's own group (column_flexure_hss,
                                   brace_axial) or sections_db.HSS_MATERIALS; built-up box: builtup_box.MATERIAL
                                   (A572 Gr. 50) -- each consumer keeps its previous code for this level.
`material_map.package_defaults: false` switches levels 3-4 off (previous behaviour unless the map has entries).

Fy is never taken from a table here: it is the value the package records (or the parameter file gives). ASTM minimum
yield stresses are not in the specification corpus; an entry with a grade but no Fy keeps the previous default Fy and is
flagged. Ry: the entry's own `Ry` when the parameter file gives one, otherwise RY_TABLE below by grade and product,
otherwise the previous default Ry (flagged). The DDM uses the nominal Fy only (Ry = 1, unchanged).

RY_TABLE: AISC 341-22 Table A3.2, Ry column (grounded: plan nlfix-model-b-001 q1, pdf 60 / printed 9.1-6; AISC 341-22
A3.2 (q2): other values only by testing; AISC 342-22 A5.2a and Table A5.2 (q3): for steel to the 2017-2022
specifications Fye = Ry Fy with Table A3.2). Grades not listed there (e.g. A572 Gr. 65) have no Ry here.
"""
from __future__ import annotations

import re

GROUNDING = "AISC 341-22 Table A3.2 (grounded: plan nlfix-model-b-001 q1)"

# (grade key, product) -> Ry. Products: "shape" (hot-rolled structural shapes and bars), "hss" (HSS incl. pipe),
# "plate" (plates, strips and sheets -- welded built-up boxes and I-sections). Grade keys: "A992", "A572-50", ...
RY_TABLE = {
    # hot-rolled structural shapes and bars
    ("A36", "shape"): 1.5, ("A529-50", "shape"): 1.2, ("A529-55", "shape"): 1.1,
    ("A572-50", "shape"): 1.1, ("A572-55", "shape"): 1.1, ("A588", "shape"): 1.1,
    ("A709-36", "shape"): 1.5, ("A709-50", "shape"): 1.1, ("A709-50S", "shape"): 1.1, ("A709-50W", "shape"): 1.1,
    ("A709-QST50", "shape"): 1.1, ("A709-QST50S", "shape"): 1.1, ("A709-QST65", "shape"): 1.1, ("A709-QST70", "shape"): 1.1,
    ("A913-50", "shape"): 1.1, ("A913-60", "shape"): 1.1, ("A913-65", "shape"): 1.1, ("A913-70", "shape"): 1.1,
    ("A992", "shape"): 1.1, ("A1043-36", "shape"): 1.3, ("A1043-50", "shape"): 1.2,
    # hollow structural sections (pipe = A53)
    ("A53", "hss"): 1.6, ("A500-B", "hss"): 1.4, ("A500-C", "hss"): 1.3, ("A501", "hss"): 1.4, ("A1085", "hss"): 1.25,
    ("A1085-A", "hss"): 1.25,
    # plates, strips and sheets
    ("A36", "plate"): 1.3, ("A572-42", "plate"): 1.3, ("A572-50", "plate"): 1.1, ("A572-55", "plate"): 1.1,
    ("A588", "plate"): 1.1, ("A709-36", "plate"): 1.3, ("A709-50", "plate"): 1.1, ("A709-50W", "plate"): 1.1,
    ("A1011-55", "plate"): 1.1, ("A1043-36", "plate"): 1.3, ("A1043-50", "plate"): 1.2,
}

# structural-steel designations the package text is searched for (bolts A325/A490, studs A108, rebar A615/A706,
# toughness A673 are ignored)
_STEEL = ("36", "53", "242", "283", "500", "501", "514", "529", "572", "588", "618", "709", "847", "913", "992",
          "1011", "1043", "1065", "1085")
_GRADE_RX = re.compile(r"\bA\s?(%s)(?:/A\d+M)?\b(?:\s*,?\s*(?:GRADE|GR\.?)\s*(QST\s?\d+S?|HSLAS\s+(?:GR\.?\s*)?\d+|\d+[SW]?|[A-D]\b))?"
                       % "|".join(sorted(_STEEL, key=len, reverse=True)))
_FY_RX = re.compile(r"\bF\s*_?\s*Y\s*=\s*(\d+(?:\.\d+)?)\s*KSI")
_FY_DESIGNED_RX = re.compile(r"DESIGNED\s+AT\s+F\s*_?\s*Y\s*=\s*(\d+(?:\.\d+)?)\s*KSI")
_LABEL_RX = re.compile(r"(?<![A-Z0-9])(W\d{1,2}X\d+(?:\.\d+)?|HP\d{1,2}X\d+(?:\.\d+)?|HSS[0-9][0-9X./\-]*[0-9]|"
                       r"PIPE\d+(?:\.\d+)?(?:STD|XXS|XS)|BOX\d+(?:\.\d+)?X\d+(?:\.\d+)?|PI\d+(?:\.\d+)?(?:X\d+(?:\.\d+)?){2,3})"
                       r"(?![A-Z0-9])")
_CLASS_RX = (
    ("box", re.compile(r"\bBOX")),
    ("pipe", re.compile(r"\bPIPES?\b")),
    ("round", re.compile(r"ROUND.*\bHSS|\bHSS\b.*ROUND")),
    ("rect", re.compile(r"(RECTANGULAR|SQUARE).*\bHSS|\bHSS\b.*(RECTANGULAR|SQUARE)")),
    ("W", re.compile(r"WIDE[- ]?FLANGE|\bW[- ]?SHAPES?\b")),
)


# ----------------------------------------------------------------------------------------------- section / grade
def section_kind(section) -> str:
    """'W' (rolled I / H shapes), 'rect' / 'round' (HSS), 'pipe', 'box' (welded built-up box), 'builtup_i' (welded
    plate I-section registered from nl_sections.json or labelled PI...), 'brb', or 'other'."""
    from . import sections_db as SDB
    from . import builtup_box as BB
    s = str(section or "").strip().upper().replace(" ", "")
    if not s:
        return "other"
    if SDB.is_brb(s):
        return "brb"
    if BB.parse(s):
        return "box"
    if BB.i_section(s) or re.match(r"^PI\d", s):
        return "builtup_i"
    g = SDB.parse_hss_label(s)
    if g:
        return g["kind"]
    if re.match(r"^(W|HP|M|S)\d", s) or s.startswith("CRUC"):
        return "W"
    return "other"


def product_of(kind: str) -> str:
    return {"W": "shape", "rect": "hss", "round": "hss", "pipe": "hss", "box": "plate", "builtup_i": "plate"}.get(kind, "shape")


def grade_key(text: str):
    """'ASTM A572 Grade 50' -> 'A572-50', 'A500 Gr. C' -> 'A500-C', 'ASTM A992/A992M' -> 'A992', 'A913 Gr 65' ->
    'A913-65', 'A1085' -> 'A1085'. None when no structural-steel designation is found."""
    m = _GRADE_RX.search(str(text or "").upper())
    if not m:
        return None
    base = "A" + m.group(1)
    g = (m.group(2) or "").replace(" ", "").replace("GR.", "").replace("GR", "").replace("HSLAS", "")
    return base + ("-" + g if g else "")


def norm_grade(grade):
    """Grade key of a user / package grade string: 'A572-50' stays, 'ASTM A572 Gr. 50' -> 'A572-50', 'a992' -> 'A992'."""
    g = str(grade or "").strip().upper().replace(" ", "")
    if re.match(r"^A\d{2,4}(-[A-Z0-9]+)?$", g):
        return g
    return grade_key(grade) or (g or None)


def table_Ry(grade, product):
    """Ry of AISC 341-22 Table A3.2 for (grade, product), or None when the table has no such row."""
    g = norm_grade(grade)
    if not g:
        return None
    v = RY_TABLE.get((g, product))
    if v is None and product == "hss" and g.startswith("A53"):
        v = RY_TABLE.get(("A53", "hss"))                           # pipe grades (A53 Gr. B) share the A53 row
    return v


# ----------------------------------------------------------------------------------------- package (cfg) parsing
def _rows(cfg):
    decl = (cfg or {}).get("materials") if isinstance(cfg, dict) else None
    out = []
    if isinstance(decl, dict):
        out = [(str(k), v if isinstance(v, str) else str(v)) for k, v in decl.items()]
    elif isinstance(decl, (list, tuple)):
        for x in decl:
            if isinstance(x, (list, tuple)) and x:
                out.append((str(x[0]), " ".join(str(y) for y in x[1:])))
            elif isinstance(x, dict):
                out.append((str(x.get("item", x.get("element", ""))), str(x.get("spec", x.get("value", ""))) + " " + str(x.get("props", ""))))
    return out


_ABBREV = {"GR", "NO", "EQ", "EQS", "SEC", "FIG", "IN", "FT", "APPROX", "MIN", "MAX", "MM", "E.G", "I.E", "VS", "ST"}


def _clauses(text):
    """Split at top-level ';' and at a sentence end '. X' (X upper case, not after an abbreviation such as 'Gr.'),
    never inside parentheses."""
    out, cur, depth = [], [], 0
    t = str(text)
    for i, ch in enumerate(t):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        cut = False
        if depth == 0 and ch == ";":
            cut = True
        elif depth == 0 and ch == "." and (i + 1 == len(t) or (t[i + 1] == " " and t[i + 2:i + 3].isupper())):
            w = re.search(r"([A-Za-z.]+)$", t[:i])
            cut = not (w and w.group(1).upper() in _ABBREV)
        if cut:
            out.append("".join(cur)); cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return [c.strip() for c in out if c.strip()]


def _fy(text):
    u = str(text).upper()
    d = {float(x) for x in _FY_DESIGNED_RX.findall(u)}
    if len(d) == 1:
        return d.pop(), None
    vals = {float(x) for x in _FY_RX.findall(u)}
    if len(vals) == 1:
        return vals.pop(), None
    if len(vals) > 1:
        return None, "several Fy values (%s ksi)" % ", ".join("%g" % v for v in sorted(vals))
    return None, None


def parse_package_materials(cfg) -> dict:
    """cfg['materials'] -> dict(by_section={LABEL: entry}, by_class={kind: entry}, conflicts=[...], notes=[...]).
    entry = dict(grade, Fy_ksi (or None), text, source). Never raises."""
    res = dict(by_section={}, by_class={}, conflicts=[], notes=[], n_rows=0)
    try:
        rows = _rows(cfg)
    except Exception as ex:                                       # noqa: BLE001
        res["notes"].append("cfg['materials'] not readable (%s)" % str(ex)[:80])
        return res
    res["n_rows"] = len(rows)
    seen = {}
    for elem, spec in rows:
        E = elem.upper()
        for kind, rx in _CLASS_RX:
            if rx.search(E):
                grades = {grade_key(c) for c in _clauses(spec)} - {None}
                fy, why = _fy(spec)
                if len(grades) == 1:
                    res["by_class"].setdefault(kind, dict(grade=grades.pop(), Fy_ksi=fy, text=(elem + ": " + spec)[:240],
                                                          source="cfg.py materials row '%s'" % elem, fy_note=why))
                elif grades:
                    res["notes"].append("cfg materials row '%s' names several grades (%s): not used as the %s default"
                                        % (elem, ", ".join(sorted(grades)), kind))
                break
        for c in _clauses(spec):
            U = c.upper()
            labs = sorted(set(_LABEL_RX.findall(U)))
            g = grade_key(U)
            if not labs or not g:
                continue
            fy, why = _fy(U)
            for lab in labs:
                ent = dict(grade=g, Fy_ksi=fy, text=c[:240], source="cfg.py materials row '%s'" % elem, fy_note=why)
                seen.setdefault(lab, []).append(ent)
    for lab, ents in seen.items():
        keys = {(e["grade"], e["Fy_ksi"]) for e in ents}
        grades = {e["grade"] for e in ents}
        if len(grades) > 1:
            res["conflicts"].append("%s: the package records more than one grade (%s) and does not say which members -- "
                                    "give material_map.by_tag" % (lab, ", ".join(sorted(grades))))
            continue
        fys = {k[1] for k in keys if k[1] is not None}
        e = dict(ents[0])
        if len(fys) > 1:
            res["conflicts"].append("%s: grade %s recorded with several Fy (%s ksi) -- give material_map.by_section"
                                    % (lab, e["grade"], ", ".join("%g" % v for v in sorted(fys))))
            continue
        e["Fy_ksi"] = fys.pop() if fys else None
        res["by_section"][lab] = e
    return res


def attach(prm, pkg=None, cfg=None):
    """Parse the package's cfg['materials'] once into prm['_material_pkg'] (idempotent). pkg: pushover Package (its root
    holds cfg.py) or cfg: the executed cfg dict directly (DDM)."""
    if not isinstance(prm, dict) or "_material_pkg" in prm:
        return prm
    prm.setdefault("_material_used", {})                          # shared by the per-beam parameter views
    mm = prm.get("material_map") or {}
    if str(mm.get("package_defaults", True)).strip().lower() in ("false", "0", "no", "off", "none"):
        prm["_material_pkg"] = dict(by_section={}, by_class={}, conflicts=[], notes=["package defaults OFF (material_map.package_defaults = false)"], n_rows=0)
        return prm
    if cfg is None and pkg is not None:
        try:
            from . import cfg_values as CV
            cfg, _src = CV.executed_cfg(getattr(pkg, "root", pkg))
        except Exception:                                         # noqa: BLE001
            cfg = None
    prm["_material_pkg"] = parse_package_materials(cfg) if isinstance(cfg, dict) else dict(
        by_section={}, by_class={}, conflicts=[], notes=["no executed cfg.py: package material records not read"], n_rows=0)
    return prm


# ------------------------------------------------------------------------------------------------------ resolution
def _explicit(entry):
    return bool(str((entry or {}).get("source") or "").strip()) and not re.search(r"PLACEHOLDER|TEMPLATE|\bMOCK\b",
                                                                                  str(entry.get("source")), re.I)


def lookup(prm, section, tag=None):
    """Mapped material of a member, or None when neither the parameter file's material_map nor the package records one
    (the caller then keeps its previous default). Result: dict(Fy, Ry, Fye, grade, kind, product, level, source, flags,
    mapped=True). Ry may come back None only when no Ry can be found -- the caller supplies its default and the flag
    says so (key 'Ry_missing')."""
    if not isinstance(prm, dict):
        return None
    lab = str(section or "").strip().upper().replace(" ", "")
    if not lab or lab == "GHOST":
        return None
    kind = section_kind(lab)
    if kind in ("brb", "other"):
        return None
    prod = product_of(kind)
    mm = prm.get("material_map") or {}
    ent, level = None, None
    if tag is not None:
        bt = mm.get("by_tag") or {}
        ent = bt.get(str(tag)) or bt.get(tag)
        level = "material_map.by_tag[%s]" % tag if ent else None
    if ent is None:
        bs = {str(k).strip().upper().replace(" ", ""): v for k, v in (mm.get("by_section") or {}).items()}
        ent = bs.get(lab)
        level = "material_map.by_section[%s]" % lab if ent else None
    user = ent is not None
    pk = prm.get("_material_pkg") or {}
    if ent is None:
        ent = (pk.get("by_section") or {}).get(lab)
        level = "package label record (%s)" % ent["source"] if ent else None
    if ent is None:
        ck = {"builtup_i": None}.get(kind, kind)
        ent = (pk.get("by_class") or {}).get(ck) if ck else None
        level = "package class record (%s)" % ent["source"] if ent else None
    if ent is None:
        return None
    flags = []
    grade = norm_grade(ent.get("grade")) if ent.get("grade") else (grade_key(ent.get("spec", "")) if ent.get("spec") else None)
    Fy = ent.get("Fy_ksi", ent.get("Fy"))
    Fy = float(Fy) if Fy is not None else None
    if Fy is None:
        flags.append("%s: Fy not recorded for %s -- previous default Fy kept" % (lab, grade or "the entry"))
    Ry = ent.get("Ry", ent.get("Ry_expected")) if user else None
    if Ry is not None:
        Ry = float(Ry); ry_src = "Ry given in %s" % level
        tr = table_Ry(grade, prod)
        if tr is not None and abs(tr - Ry) > 1e-9:
            flags.append("%s: Ry %.2f given differs from %s %s %s row (%.2f)" % (lab, Ry, GROUNDING, grade, prod, tr))
    else:
        Ry = table_Ry(grade, prod)
        ry_src = "%s, %s (%s)" % (GROUNDING, grade, prod) if Ry is not None else None
        if Ry is None:
            flags.append("%s: no Ry for grade %s (%s) in %s -- previous default Ry kept; give material_map Ry"
                         % (lab, grade, prod, GROUNDING))
    if user and not _explicit(ent):
        flags.append("%s: %s has no source" % (lab, level))
    out = dict(Fy=Fy, Ry=Ry, grade=grade, kind=kind, product=prod, level=level, user=user, Ry_source=ry_src,
               spec="%s%s (%s)" % (grade or "material", (" Fy %g ksi" % Fy) if Fy is not None else "", level),
               flags=flags, mapped=True, explicit=_explicit(ent) if user else None)
    out["Fye"] = (Fy * Ry) if (Fy is not None and Ry is not None) else None
    _record(prm, lab, tag, out)
    return out


def _record(prm, lab, tag, m):
    used = prm.setdefault("_material_used", {})
    key = lab if m["level"] and not m["level"].startswith("material_map.by_tag") else "%s@%s" % (lab, tag)
    if key not in used:
        used[key] = {k: m[k] for k in ("Fy", "Ry", "grade", "level", "Ry_source", "flags")}
    if m["user"] and not m.get("explicit"):
        from . import params_schema as PS
        PS.mark_used(prm, "material_map", ["%s (no source)" % m["level"]])


def resolve(prm, section, tag=None, Fy_default=None, Ry_default=None, default_src=""):
    """(Fy, Ry, source text) for a member: the mapped values where present, each missing piece from the defaults."""
    m = lookup(prm, section, tag)
    if m is None:
        return Fy_default, Ry_default, default_src
    Fy = m["Fy"] if m["Fy"] is not None else Fy_default
    Ry = m["Ry"] if m["Ry"] is not None else Ry_default
    src = "%s; Ry %s" % (m["spec"], m["Ry_source"] or ("previous default (%s)" % default_src))
    return Fy, Ry, src


def w_material(prm, section, tag=None):
    """(Fy, Ry, source) of a W / built-up I member: mapped, else hinge_params `material` (previous behaviour)."""
    mt = (prm or {}).get("material") or {}
    return resolve(prm, section, tag, float(mt.get("Fy_ksi", 50.0)), float(mt.get("Ry_expected", 1.1)),
                   "hinge_params material")


def nominal_fy(prm, section, tag=None):
    """Nominal Fy of the mapped material (DDM, force-controlled capacities), or None (caller keeps its default)."""
    m = lookup(prm, section, tag)
    return m["Fy"] if m else None


def census(prm) -> dict:
    """What the run used: {'used': {label or label@tag: {...}}, 'conflicts': [...], 'notes': [...]} for disclosure."""
    pk = (prm or {}).get("_material_pkg") or {}
    return dict(used=dict((prm or {}).get("_material_used") or {}), conflicts=list(pk.get("conflicts") or []),
                notes=list(pk.get("notes") or []), package_rows=pk.get("n_rows", 0))


def disclosure_lines(prm, limit=12) -> list:
    """Model-warning lines: every mapped material that differs from the previous default kinds is listed."""
    c = census(prm)
    out = []
    items = sorted(c["used"].items())
    if items:
        txt = "; ".join("%s %s Fy %s Ry %s [%s]" % (k, v.get("grade") or "", ("%g" % v["Fy"]) if v.get("Fy") is not None else "default",
                                                     ("%g" % v["Ry"]) if v.get("Ry") is not None else "default",
                                                     (v.get("level") or "").split(" (")[0]) for k, v in items[:limit])
        out.append("per-section material (B5): %d section(s) take a mapped / package-recorded grade: %s%s"
                   % (len(items), txt, " ..." if len(items) > limit else ""))
    for k, v in items:
        for f in v.get("flags") or []:
            out.append("material map: " + f)
    for x in c["conflicts"]:
        out.append("material map: " + x)
    fb = list((prm or {}).get("_material_box_fallback") or [])
    if fb:
        out.append("material map: built-up box %s -- no grade recorded by the package or the parameter file: FALLBACK ASTM "
                   "A572 Gr. 50 plates, Fy 50 ksi, Ry 1.1 (previous default); give material_map.by_section if the plates "
                   "are another grade (e.g. A588)" % ", ".join(sorted(fb)[:10]))
    return out
