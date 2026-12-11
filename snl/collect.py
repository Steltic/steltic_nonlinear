"""collect.py -- read the component modelling parameters out of the standards, BEFORE the analyses run.

    python -m snl collect <job folder> [--out hinge_params_collected.json]

The analyses need a component parameter file (pushover/hinge_params.json's shape): the backbone a, b, c
and the IO / LS / CP acceptance criteria for every hinge kind the building has, and the expected
material. The repository copy is a PLACEHOLDER written from memory, and its own _README says what must
happen instead: retrieve the tables, copy the printed values into the file, set verified=true, cite.

That is this step, and the division of labour is the whole point:
  * RETRIEVAL IS DETERMINISTIC. Collect knows which table each group is read from (PLAN) and fetches
    it from the Query file manager itself, as exact lookups. No model chooses what to search.
  * THE ROW IS DECIDED FROM THE BUILDING. RBS connections -> the RBS row of Table C5.5; an SMF -> the
    highly ductile row of Table C3.6 (row_for). No model chooses the row.
  * THE MODEL ONLY TRANSCRIBES. Per group, one short call with the passages and the named fields; it
    answers {value, quote} per field, reasoning effort LOW. Every quote must occur verbatim in the
    passages and every number in a value must be among the digits of its quote (check_field) -- so a
    number the model remembers, with no cell to quote, is rejected. Up to two retries naming exactly
    what was rejected; then the group is missing. No tools, no searching, no loop.
  * THE SOURCE IS BUILT BY THE PROGRAM from the passages' own document / section / page.
  * A TABLE THE PROGRAM CAN READ, IT READS (DECODERS, snl/flattened.py). Table C3.6's equation cells come out
    of the converter as symbols, signs and digits in print order; the program regroups the digits by the
    cell's known form and accepts the reading only when exactly one grouping fits. The model is asked only
    when that fails. Line 2 (non-moderately ductile) is optional and taken whole: a line 2 that is partly
    read or does not validate is dropped with a note, and never closes Run analyses.
  * A TRANSCRIPTION CALL THAT REASONS PAST REASONING_CAP WITHOUT ANSWERING IS STOPPED.
The first two live runs are why: given the passages and a free hand, a reasoning model spent its time
weighing the converted text against its memory (68 identical searches; then pages of deliberation). A later
run on the Table C3.6 line 2 cell did the same ("Let me parse print order with symbols ...") until it was
cancelled, and another handed back a line 2 that evaluated to -98 rad and closed Run analyses.

Every group is then validated (shape, ranges, ordering, expressions that evaluate, a source naming a
table and a page) and `hinge_params_collected.json` is written only when every needed group passed;
otherwise `hinge_params_collected.partial.json`, the missing fields named, and the hub's Run analyses
stays closed. collect_transcript.jsonl holds every prompt, answer and reasoning as it streams, so a
cancelled run still shows what the model did. Model MOCK (tests) takes the values from the Ex22
corpus-read example instead of a provider.
"""
from __future__ import annotations

import datetime
import json
import math
import os
import re
import sys
import time

from . import flattened, llm, rag
from .review import Emitter, _tool_title

OUT_NAME = "hinge_params_collected.json"
PARTIAL_NAME = "hinge_params_collected.partial.json"
EVIDENCE_NAME = "collect_evidence.json"
TRANSCRIPT_NAME = "collect_transcript.jsonl"    # every prompt, answer and reasoning, as it streams
MAX_TURNS = 80                     # a safety ceiling on the agent loop, not a search budget
MAX_SEARCHES = 60                  # a backstop against a runaway: the guard below is what actually stops one
REPEAT_LIMIT = 3                   # the same search this many times without moving on = the corpus does not hold it

_HERE = os.path.dirname(os.path.abspath(__file__))
_TEMPLATE = os.path.join(os.path.dirname(_HERE), "pushover", "hinge_params.json")
_EX22 = os.path.join(os.path.dirname(_HERE), "examples", "Ex22_SMF", "pushover", "hinge_params_used.json")

# The groups a file can carry, and when a building needs each. `material` is always needed; the
# others follow what the package actually contains.
GROUP_ORDER = ("material", "beam_flexure", "column_flexure", "brace_axial")
# B35 (Collect side): groups Collect also tries to read, WITHOUT closing the gate when they cannot be read --
# their template values then stay in the file and the run-time provenance check names them. Keys are the ones
# the engine reads (pushover/postprocess.py: _cm, nsp_target).
EXTENDED = ("nsp",)


# ---------------------------------------------------------------- the building
def gather(job: str) -> dict:
    """What the model is told about the building, read from the design package -- nothing invented."""
    from pushover import package_reader as PR
    pkg = PR.load(job)
    basis = {k: v for k, v in vars(pkg.basis).items() if k != "sources"} if pkg.basis else {}
    beams, cols, braces = {}, {}, {}
    for m in (pkg.calc or {}).get("members") or []:
        i = m.get("inputs") or {}
        kind, sec, role = (i.get("kind") or "").lower(), i.get("section") or "", i.get("role") or ""
        if not sec:
            continue
        if kind == "beam":
            b = beams.setdefault(sec, {"roles": set(), "Lb_over_ry": None, "d": None})
            b["roles"].add(role)
            if i.get("Lb_in") and i.get("ry"):
                b["Lb_over_ry"] = round(float(i["Lb_in"]) / float(i["ry"]), 1)
        elif kind in ("col", "column"):
            cols.setdefault(sec, {"roles": set()})["roles"].add(role)
        elif kind == "brace":
            braces.setdefault(sec, {"roles": set()})["roles"].add(role)
    conns = [c.get("type") or "" for c in (pkg.calc or {}).get("connections") or []]
    # the RBS flange cut is a design fact from HR Steel's connection design ("RBS a=9.9 b=29.8 c=4.0 in")
    rbs_c_in, rbs_detail = None, ""
    for c in (pkg.calc or {}).get("connections") or []:
        comp = str(c.get("components") or "")
        m = re.search(r"\bc\s*=\s*([0-9.]+)\s*in", comp) if "rbs" in (c.get("type") or "").lower() else None
        if m:
            rbs_c_in, rbs_detail = float(m.group(1)), comp[:120]
            break
    system = str(basis.get("system") or "").upper()
    ft = frame_type(system, (pkg.calc or {}), braces)
    moment, braced = ft["moment_frame"], ft["braced"]
    rbs = any("rbs" in c.lower() for c in conns)
    needed = ["material"]
    if moment or beams:
        needed.append("beam_flexure")
    needed.append("column_flexure")
    if braced:
        needed.append("brace_axial")
    return {"job": os.path.abspath(job), "name": pkg.name, "basis": basis, "system": system, "extended": list(EXTENDED),
            "connections": conns, "rbs": rbs, "rbs_c_in": rbs_c_in, "rbs_detail": rbs_detail,
            "moment_frame": moment, "braced": braced, "frame_type": ft,
            "beams": {k: {"roles": sorted(v["roles"]), "Lb_over_ry": v["Lb_over_ry"]} for k, v in beams.items()},
            "columns": {k: {"roles": sorted(v["roles"])} for k, v in cols.items()},
            "braces": {k: {"roles": sorted(v["roles"])} for k, v in braces.items()},
            "needed": needed}


# Moment-frame and braced-frame systems by their ASCE 7-22 Table 12.2-1 / AISC 341-22 names (the cfg's
# `system`); a dual system names both. Free text is NOT used to decide this (register item NL-08: the word
# "moment" in "pinned (model releases major-axis moment)" made a BRBF an FR moment frame).
_MF_SYSTEMS = re.compile(r"\b(SMF|IMF|OMF|STMF|C-SMF|C-IMF|C-OMF|MOMENT[ -]FRAME|DUAL)\b")
_BRACED_SYSTEMS = re.compile(r"\b(SCBF|OCBF|EBF|BRBF|SPSW|C-SCBF|C-OCBF|C-EBF|C-BRBF|CBF|BRACED|DUAL)\b")
# A connection type naming a prequalified / FR moment connection (AISC 358 or a named type), NOT one that
# merely mentions a released moment.
_MOMENT_CONN = re.compile(r"(AISC\s*358|prequalified|\bRBS\b|reduced beam section|\bWUF|\bBFP\b|end[- ]plate moment|"
                          r"moment connection|\b(SMF|IMF|OMF)\b[^,;]*beam-to-column)", re.I)
_SIMPLE_CONN = re.compile(r"(pinned|simple shear|shear tab|single-plate|releases?\b[^,;]*moment)", re.I)


def frame_type(system: str, calc: dict, braces: dict | None = None) -> dict:
    """The lateral system from the cfg's `system` and the HR package's structure -- braces, EBF links, BRBs,
    moment connections, the capacity-design checks HR ran -- never from free text alone.
    -> {"kind", "moment_frame", "braced", "links", "brb", "basis"}"""
    sysname = str(system or "").upper().strip()
    cd = calc.get("capacity_design") if isinstance(calc.get("capacity_design"), dict) else {}
    conns = [str(c.get("type") or "") for c in (calc.get("connections") or []) if isinstance(c, dict)]
    members = [m for m in (calc.get("members") or []) if isinstance(m, dict)]
    has_braces = bool(braces) or any(str((m.get("inputs") or {}).get("kind") or "").lower() == "brace" for m in members)
    links = sysname.startswith("EBF") or "links" in cd or "link_rotation" in cd or any(
        "link" in str((m.get("inputs") or {}).get("member_type") or "").lower() for m in members)
    brb = "BRBF" in sysname or any(str((m.get("inputs") or {}).get("section") or "").upper().startswith("BRB") for m in members)
    mf_conns = [c for c in conns if _MOMENT_CONN.search(c) and not _SIMPLE_CONN.search(c)]
    mf_checks = [k for k in ("SCWB", "panel_zone", "moment_connection") if k in cd]
    basis = []
    if sysname:
        moment = bool(_MF_SYSTEMS.search(sysname))
        braced = bool(_BRACED_SYSTEMS.search(sysname)) or has_braces
        basis.append("system %s (cfg)" % sysname)
        if not moment and (mf_conns and mf_checks):
            moment = True                                        # a braced system with real FR moment frames (dual by structure)
            basis.append("FR moment connections + %s checks in the HR package" % "/".join(mf_checks))
    else:
        moment = bool(mf_conns) or bool(mf_checks)
        braced = has_braces
        basis.append("no system in cfg: from the HR package (%s)" % ", ".join(
            x for x in (("moment connections" if mf_conns else ""), ("capacity checks " + "/".join(mf_checks) if mf_checks else ""),
                        ("braces" if has_braces else "")) if x) or "nothing identifiable")
    kind = ("dual" if moment and braced else "moment" if moment else
            "brbf" if brb else "ebf" if links else "braced" if braced else "unknown")
    return {"kind": kind, "moment_frame": moment, "braced": braced, "links": links, "brb": brb, "basis": "; ".join(basis)}


# ---------------------------------------------------------------- what is read from where
# The tables each group is read from. Collect fetches these itself, before any model is involved: the
# first live run spent 68 searches asking AISC 342 to confirm four numbers the model remembered, while
# the row it needed had come back on its second search. Retrieval is deterministic; the model only
# transcribes what came back.
PLAN = {
    "material":       [("A341", "exact_table", "A3.2", 1), ("A342", "exact_table", "A5.2", 1)],
    "beam_flexure":   [("A342", "exact_table", "C5.5", 2), ("A342", "exact_table", "C2.2", 1)],
    "column_flexure": [("A342", "exact_table", "C3.6", 2), ("A342", "exact_section", "C3.4a", 1)],
    # B31: the brace fields and row text are AISC 342-22 Table C3.4 (buckling braces); the brace Ry is read from
    # AISC 341-22 Table A3.2. (Before: Table C3.6 -- the column table -- plus an ASCE 41 full-text search.)
    # Grounded: plan nlfix-ground-001 q1 (C3.4) and q2 (A3.2) resolve by exact id.
    "brace_axial":    [("A342", "exact_table", "C3.4", 2), ("A341", "exact_table", "A3.2", 1)],
    # B35: ASCE 41-23 Table 7-4 (effective mass factor Cm) and Eq. 7-30 with its where-list (site class factor a
    # of C1). Grounded: plan nlfix-ground-001 q3 (returns Table 7-4 by id; an exact lookup can also return Table
    # 17-4 -- refused by passage_matches) and q4 (Eq. 7-30, Sec. 7.4.3.3.2).
    "nsp":            [("ASCE41", "exact_table", "7-4", 0), ("ASCE41", "exact_equation", "7-30", 1)],
}
_EXACT = ("exact_table", "exact_equation", "exact_section")
_KIND = {"exact_table": "table", "exact_equation": "eq", "exact_section": "section"}


# ---------------------------------------------------------------- B34: is the passage the provision asked for?
_ID_PREFIX = re.compile(r"^(?:table|tbl\.?|eq(?:uation)?\.?|sec(?:tion)?\.?|§)\s*", re.I)
_HIT_ID = re.compile(r"^spec(-tbl|-eq)?:([^:]+):([^:]+):([^:]+)")


def _nid(s) -> str:
    """'Table C3.4' / ' c3.4 ' / 'Eq. (7-30)' -> 'C3.4' / 'C3.4' / '7-30'."""
    s = _ID_PREFIX.sub("", str(s or "").strip())
    return re.sub(r"\s+", "", s).strip("()").upper()


def returned_ids(hit: dict) -> dict:
    """The ids a passage carries, by kind: {"table", "eq", "section", "any", "doc", "part"}. `any` is the
    server's generic `section` field (rag_server.py fills it with the section id, else the eq / table id)."""
    out = {"table": set(), "eq": set(), "section": set(), "any": set(), "doc": "", "part": str(hit.get("part") or "")}
    m = _HIT_ID.match(str(hit.get("id") or ""))
    if m:
        out[{"-tbl": "table", "-eq": "eq"}.get(m.group(1) or "", "section")].add(_nid(m.group(4)))
        out["doc"], out["part"] = m.group(2), out["part"] or m.group(3)
    for k, kind in (("table_id", "table"), ("eq_id", "eq"), ("section_id", "section")):
        if hit.get(k):
            out[kind].add(_nid(hit[k]))
    if hit.get("section"):
        out["any"].add(_nid(hit["section"]))
    return out


def _doc_key(name: str):
    """A document name / stem / collection -> rag.DOCUMENTS key, including a stem converted under another
    spelling (ASCE_7_22 -> ASCE7), as rag.corpus_map recognises it."""
    k = rag.resolve(name)
    if k is None and name:
        n = name[len("engineering_standards_"):] if name.lower().startswith("engineering_standards_") else name
        k = next((key for key, rx in rag._STEM_RE.items() if re.match(rx, n, re.I)), None)
    return k


def passage_matches(hit: dict, doc: str, how: str, query: str) -> str:
    """'' when the passage is the provision requested -- same document, standard part, and (for an exact
    lookup) a returned table / equation / section id EQUAL to the request; else the reason it is refused.
    A search ladder may end on another id or another document (rag.search rungs 2-5); such a passage is
    recorded as not found, never transcribed."""
    ids = returned_ids(hit)
    src = ids["doc"] or str(hit.get("source") or hit.get("doc") or "")
    if _doc_key(src) != _doc_key(doc):
        return "from %s, not %s" % (src or "an unnamed document", rag.TITLES.get(rag.resolve(doc) or "", doc))
    if ids["part"].lower() == "commentary":
        return "a commentary passage (the standard was requested)"
    if how not in _EXACT:
        return ""
    want, kind = _nid(query), _KIND[how]
    got = ids[kind] or ids["any"]
    if not got:
        return "the passage carries no %s id to check against %s" % (kind, query)
    if want not in got:
        return "returned %s %s, not %s" % (kind, "/".join(sorted(got)), query)
    return ""


def _hit_label(hit: dict) -> str:
    ids = returned_ids(hit)
    kid = "/".join(sorted(ids["table"] | ids["eq"])) or "/".join(sorted(ids["section"] | ids["any"]))
    return "%s %s p. %s" % (ids["doc"] or hit.get("source") or "?", kid or "?", hit.get("page") or "?")


def prefetch(facts: dict, search, record: list | None = None) -> dict:
    """The passages for every needed group, up front. -> {group: [{"source","section","page","text"}, ...]}
    B34: a passage is kept only when passage_matches() accepts it; every refused passage, and every lookup
    left with none, is appended to `record` (written to collect_evidence.json as `not_found`)."""
    groups = list(facts["needed"]) + [g for g in facts.get("extended") or [] if g not in facts["needed"]]
    out: dict = {g: [] for g in groups}
    for gid in groups:
        for doc, how, q, nb in PLAN.get(gid, []):
            if gid == "beam_flexure" and q == "C5.5" and not facts.get("moment_frame"):
                continue                                   # member hinges: Table C2.2 alone
            if gid == "beam_flexure" and q == "C2.2" and facts.get("moment_frame"):
                continue                                   # FR connections: Table C5.5 alone
            res = search({"document": doc, "type": how, "query": q, "context_neighbors": nb, "top_k": 8,
                          "purpose": "table for %s" % gid}, raw=True)
            kept, refused = 0, []
            for h in (res.get("results") or []):
                why = passage_matches(h, doc, how, q)
                if why:
                    refused.append({"returned": _hit_label(h), "why": why})
                    continue
                if kept >= 6:
                    continue
                kept += 1
                out[gid].append({"document": doc, "how": "%s %s" % (how, q), "source": h.get("source") or doc,
                                 "section": h.get("section") or "", "page": h.get("page") or "",
                                 "text": (h.get("text") or "")[:rag.EXACT_MAX_CHARS]})
            if record is not None and (refused or not kept):
                record.append({"group": gid, "document": doc, "type": how, "query": q, "found": bool(kept),
                               "via": res.get("via") or "", "refused": refused,
                               "why": "" if kept else ("no passage with the requested id was returned" if refused
                                                       else "no passage was returned")})
    return out


# The fields each group is transcribed into: (field, what to read, kind). kind: number | expr | fraction.
# `fraction` cells read "0.5 a" / "0.75 b" / "b"; `expr` cells are flattened digits or a LaTeX footnote.
FIELDS = {
    "material": [
        ("Ry_expected", "Ry for ASTM A992 in Table A3.2 (the 'W-shapes' / 'A992' row, Ry column)", "number"),
    ],
    "beam_flexure:fr_connection": [
        ("a_expr", "the X expression the FOOTNOTE EQUATIONS block defines for THIS row's `a` cell (X1 for a row marked [d], X2 for a row marked [e]), as Python in h, tw, bf, tf, Lb, ry, L, d -- the pattern is C*(h/tw)**p1*(bf/(2*tf))**p2*(Lb/ry)**p3*(L/d)**p4 with C and the p's from the LaTeX", "expr"),
        ("a_max", "the cap in this row's `a` cell ('X 2 0 07 <= .' -> 0.07)", "number"),
        ("b_abs", "this row's `b` cell (plastic rotation, rad)", "number"),
        ("c_residual", "this row's residual strength ratio `c`", "number"),
        ("IO_frac_of_a", "this row's IO cell as a fraction of a ('0.5 a' -> 0.5)", "fraction"),
        ("LS_frac_of_b", "this row's LS cell as a fraction of b ('0.75 b' -> 0.75)", "fraction"),
        ("CP_frac_of_b", "this row's CP cell as a fraction of b ('b' -> 1.0)", "fraction"),
    ],
    # AISC 342-22 Table C2.2: line 1 (highly ductile) and line 2 (non-moderately ductile); the engine picks /
    # interpolates per section (params_schema). Line 2 is optional here (OPTIONAL_FIELDS): without it the
    # engine flags a flat reduction for a section that is not highly ductile.
    "beam_flexure:member": [
        ("rows.highly_ductile.a_over_thetay", "line '1. Highly ductile': `a` as a multiple of theta_y ('a = 9 θy' -> 9)", "number"),
        ("rows.highly_ductile.b_over_thetay", "line 1: `b` as a multiple of theta_y", "number"),
        ("rows.highly_ductile.c", "line 1: residual strength ratio `c`", "number"),
        ("rows.highly_ductile.IO_frac_of_a", "line 1: IO as a fraction of a ('0.25 a' -> 0.25)", "fraction"),
        ("rows.highly_ductile.LS_frac_of_a", "line 1: LS as a fraction of a ('a' -> 1.0)", "fraction"),
        ("rows.highly_ductile.CP_frac_of_b", "line 1: CP as a fraction of b ('b' -> 1.0)", "fraction"),
        ("rows.non_moderately_ductile.a_over_thetay", "line '2. Non-moderately ductile': `a` as a multiple of theta_y", "number"),
        ("rows.non_moderately_ductile.b_over_thetay", "line 2: `b` as a multiple of theta_y", "number"),
        ("rows.non_moderately_ductile.c", "line 2: residual strength ratio `c`", "number"),
        ("rows.non_moderately_ductile.IO_frac_of_a", "line 2: IO as a fraction of a", "fraction"),
        ("rows.non_moderately_ductile.LS_frac_of_a", "line 2: LS as a fraction of a ('0.75 a' -> 0.75)", "fraction"),
        ("rows.non_moderately_ductile.CP_frac_of_a", "line 2: CP as a fraction of a ('a' -> 1.0)", "fraction"),
    ],
    # AISC 342-22 Table C3.6, columns in compression: lines 1 and 2 (line 2 optional, as above). The program
    # reads this table itself when the cells have the converter's usual form (snl/flattened.py, DECODERS);
    # these descriptions are for the model, which is asked only when that reading fails.
    "column_flexure": [
        ("rows.highly_ductile.a_expr", "line '1. Highly ductile': the `a` cell, as Python in h, tw, L, ry, PG, Pye -- the pattern is C*(h/tw)**p1*(L/ry)**p2*(1-PG/Pye)**p3 with C and the p's read from the flattened digits in print order", "expr"),
        ("rows.highly_ductile.a_max", "line 1: the cap on `a` in the same cell (the '<= 0.07')", "number"),
        ("rows.highly_ductile.b_expr", "line 1: the `b` cell, same symbols and pattern", "expr"),
        ("rows.highly_ductile.b_max", "line 1: the cap on `b` in the same cell", "number"),
        ("rows.highly_ductile.c_expr", "line 1: the `c` cell as Python in PG, Pye (the pattern is C1 - C2*PG/Pye)", "expr"),
        ("rows.highly_ductile.IO_frac_of_a", "line 1: IO as a fraction of a", "fraction"),
        ("rows.highly_ductile.LS_frac_of_b", "line 1: LS as a fraction of b", "fraction"),
        ("rows.highly_ductile.CP_frac_of_b", "line 1: CP as a fraction of b", "fraction"),
        ("rows.non_moderately_ductile.a_expr", "line '2. Non-moderately ductile': the `a` cell as Python in PG, Pye, L, ry, h, tw, bf, tf -- the pattern is "
                                               "C*(1-PG/Pye)**e*(k1*L/ry+k2*h/tw+k3*bf/(2*tf))**-1-k0; the flattened digits print C, the 1, k1, k2, k3, the 2 of 2tf, k0, "
                                               "then the exponents e and 1 (a decimal prints as two digit groups, the dots come last). Not legible? answer null -- this line is optional", "expr"),
        ("rows.non_moderately_ductile.a_min", "line 2: the floor on `a` (the '>= 0' after its digits)", "number"),
        ("rows.non_moderately_ductile.b_expr", "line 2: the `b` cell, same symbols and pattern as line 2's `a`", "expr"),
        ("rows.non_moderately_ductile.b_min", "line 2: the floor on `b` (the '>= 0' after its digits)", "number"),
        ("rows.non_moderately_ductile.c_expr", "line 2: the `c` cell as Python in PG, Pye", "expr"),
        ("rows.non_moderately_ductile.IO_frac_of_a", "line 2: IO as a fraction of a", "fraction"),
        ("rows.non_moderately_ductile.LS_frac_of_b", "line 2: LS as a fraction of b", "fraction"),
        ("rows.non_moderately_ductile.CP_frac_of_b", "line 2: CP as a fraction of b", "fraction"),
    ],
    # AISC 342-22 Table C3.4 (buckling braces), the row for the brace shape; the engine's table_C3_4 mode
    "brace_axial": [
        ("compression.n_expr", "braces in compression, this shape's row: n as Python in slend = (Lc/r)/sqrt(E/Fye) and lam_ratio = lambda/lambda_hd", "expr"),
        ("compression.f", "compression: strength ratio at maximum deformation f", "number"),
        ("compression.IO_over_dc", "compression: IO as a multiple of delta_c ('1.5 Δc' -> 1.5)", "number"),
        ("compression.LS_frac_of_n", "compression: LS as a fraction of n delta_c ('0.7 n Δc' -> 0.7)", "fraction"),
        ("compression.CP_frac_of_n", "compression: CP as a fraction of n delta_c ('n Δc' -> 1.0)", "fraction"),
        ("tension.n_expr", "braces in tension, this shape's row: n as Python in slend and lam_ratio", "expr"),
        ("tension.f", "tension: strength ratio at maximum deformation f", "number"),
        ("tension.IO_over_dT", "tension: IO as a multiple of delta_T", "number"),
        ("tension.LS_frac_of_n", "tension: LS as a fraction of n delta_T", "fraction"),
        ("tension.CP_frac_of_n", "tension: CP as a fraction of n delta_T", "fraction"),
        ("Ry_expected", "Ry for the brace material (A500 Gr. C round/rectangular HSS) in AISC 341-22 Table A3.2", "number"),
    ],
    # B35: ASCE 41-23 Table 7-4 and the where-list of Eq. 7-30 (C1). Only the cells the engine reads.
    "nsp": [
        ("C1_site_factor_a.A", "Eq. 7-30 where-list: the site class factor `a` for Site Class A", "number"),
        ("C1_site_factor_a.B", "Eq. 7-30 where-list: `a` for Site Class B", "number"),
        ("C1_site_factor_a.C", "Eq. 7-30 where-list: `a` for Site Class C", "number"),
        ("C1_site_factor_a.D", "Eq. 7-30 where-list: `a` for Site Class D", "number"),
        ("C1_site_factor_a.E", "Eq. 7-30 where-list: `a` for Site Class E", "number"),
        ("C1_site_factor_a.F", "Eq. 7-30 where-list: `a` for Site Class F", "number"),
        ("Cm_1_2_stories", "Table 7-4: Cm in the 1-2 stories column for the steel frame rows", "number"),
        ("Cm_steel_MF_3plus_stories", "Table 7-4: Cm, steel moment frame row, 3 or more stories", "number"),
        ("Cm_steel_CBF_3plus_stories", "Table 7-4: Cm, steel concentrically braced frame row, 3 or more stories", "number"),
        ("Cm_steel_EBF_3plus_stories", "Table 7-4: Cm, steel eccentrically braced frame row, 3 or more stories", "number"),
        ("Cm_other_3plus_stories", "Table 7-4: Cm, the 'other' row, 3 or more stories", "number"),
    ],
}

# Fields a table may legitimately not yield in the converted corpus (line 2 of Tables C2.2 / C3.6 is
# damaged there); their absence does not hold the group back -- the engine reports the fallback it uses.
# Line 2 is taken whole or not at all: a line 2 that is partly read, or read and then failing validation,
# is dropped with a note instead of closing Run analyses (see _line2_only / _guard_line2).
LINE2 = "rows.non_moderately_ductile."
OPTIONAL_FIELDS = {f for v in ("beam_flexure:member", "column_flexure") for f, _w, _k in FIELDS[v]
                   if f.startswith(LINE2)}

# Tables the PROGRAM reads, without a model, when the converted cells have the form it knows (per variant).
# A table it cannot read (another converter, a damaged cell, digits that read two ways) goes to the model.
DECODERS = {"column_flexure": flattened.read_c36}

# Transcription is copying. A model that has reasoned this long without answering is deriving, not copying
# (the live symptom: "Let me parse print order with symbols ... Known from AISC 41-17 ..."): stop the call.
REASONING_CAP = 16000                 # characters of reasoning in one transcription call


def row_for(gid: str, facts: dict) -> tuple[str, str]:
    """(variant, the row the model transcribes), decided from the building -- not by the model."""
    if gid == "material":
        return "material", "AISC 341-22 Table A3.2, the ASTM A992 row (W-shapes): Ry"
    if gid == "beam_flexure":
        if facts.get("moment_frame"):
            row = ("'RBS moment connection in conformance with ANSI/AISC 358' [e]" if facts.get("rbs")
                   else "'All ANSI/AISC 358 conforming connections, with the exception of the RBS moment connection' [d]")
            return "beam_flexure:fr_connection", "AISC 342-22 Table C5.5 (continued), row %s" % row
        # NL-14: both printed lines, never a 'moderately ductile' row (Table C2.2 has none); the row of each
        # member is chosen by its own slenderness in the engine, not by the system
        return "beam_flexure:member", ("AISC 342-22 Table C2.2, 'Beams -- flexure', lines '1. Highly ductile' and "
                                       "'2. Non-moderately ductile' (both; the engine interpolates per section)")
    if gid == "column_flexure":
        return "column_flexure", ("AISC 342-22 Table C3.6, 'Columns and Braces in Compression', lines '1. Highly ductile' and "
                                  "'2. Non-moderately ductile' (a, b, c and IO/LS/CP of both; the engine interpolates per section)")
    if gid == "nsp":
        return "nsp", ("ASCE 41-23 Table 7-4 (effective mass factor Cm) and Eq. 7-30 (C1: site class factor a) -- "
                       "the steel frame rows, the other row and every site class of the where-list")
    if gid == "brace_axial":
        if (facts.get("frame_type") or {}).get("brb"):
            return "brace_axial", ("AISC 342-22 Table C3.3, buckling-restrained braces -- modelled from the `brb_axial` group, which "
                                   "Collect does not fill: the user supplies it manually (else the TEMPLATE values, flagged UNVERIFIED); "
                                   "the buckling-brace Table C3.4 does not apply to a BRBF")
        return "brace_axial", ("AISC 342-22 Table C3.4, buckling braces in compression and in tension, the row for the "
                               "brace shape (rectangular HSS: row 3); AISC 341-22 Table A3.2 for Ry")
    return gid, gid


# ---------------------------------------------------------------- transcription (the only thing the model does)
TRANSCRIBE = """You are transcribing values from PASSAGES of a converted standard into named fields. This is copying, not engineering judgement, and nothing you remember about the standard counts.

For every field answer {"value": ..., "quote": "..."} where `quote` is the VERBATIM text from the passages the value was read from -- copy it exactly, converter artefacts included. The program that reads your answer rejects any value whose quote does not occur in the passages, and any number in a value that does not appear among the digits of its quote. A value you cannot quote: {"value": null, "quote": null, "why": "what is missing"}.

How the converted text reads:
- A table cell that held an expression is flattened to its digits in print order. "5 5 1 0 07 0 95 0 5 2 4" after the symbols "a h t L r P P w y G ye" is  a = 5.5 (h/tw)^-0.95 (L/ry)^-0.5 (1 - PG/Pye)^2.4 <= 0.07 : the coefficient, the 1 of (1 - PG/Pye), the cap, then the exponents in the order the symbols appear. Read the digits back in that order and no other; every number you write must be one of the digit groups in the quote.
- "X 2 0 07 <= ." is the printed "X2 <= 0.07": the cap is 0.07, and X2 is defined in the FOOTNOTE EQUATIONS block after the table, in LaTeX. Read the coefficient and exponents from that LaTeX line; quote the LaTeX line.
- In an IO / LS / CP column, "0.5 a" is the fraction 0.5 (of a) and a bare "b" is the fraction 1.0 (of b). Quote the cell as written.
- LaTeX: \\frac{h}{t_{w}} is h/tw, \\frac{b_{f}}{2t_{f}} is bf/(2*tf), ^{-0.5} is **-0.5. Write expressions as Python with exactly the symbol names the field asks for.

Reply with ONE JSON object -- field name -> {"value", "quote"} -- and nothing else."""


def _ask_message(gid: str, variant: str, row: str, fields: list, passages: list, retry_note: str = "") -> str:
    lines = ["GROUP: %s" % gid, "TABLE AND ROW: %s" % row, "", "FIELDS (name: what to read):"]
    for f, what, kind in fields:
        lines.append("  %s: %s" % (f, what))
    lines += ["", "PASSAGES:"]
    for p in passages:
        lines.append("[%s %s p. %s]" % (p["source"], p["section"], p["page"]))
        lines.append(p["text"])
        lines.append("")
    if retry_note:
        lines += ["YOUR LAST ANSWER WAS NOT ACCEPTED -- these fields again:", retry_note, ""]
    lines.append("Transcribe the fields now. JSON only.")
    return "\n".join(lines)


_NUM = re.compile(r"\d+(?:\.\d+)?")


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").lower())


def _digit_groups(s: str) -> set:
    """Every number-like token in a quote, as bare digits: '0 . 5 5' -> '055', '0 07' -> '007', '5 5' -> '55'."""
    t = re.sub(r"[^0-9.\s]", " ", s or "")
    groups = set()
    for tok in re.findall(r"[0-9][0-9.\s]*", t):
        d = re.sub(r"[^0-9]", "", tok)
        if d:
            groups.add(d)
            # a flattened cell runs its numbers together with single spaces: also offer every
            # contiguous sub-run, so '5 5 1 0 07' yields 55, 1, 007, 5, 51 ...
            parts = tok.split()
            for i in range(len(parts)):
                acc = ""
                for j in range(i, min(len(parts), i + 4)):
                    acc += re.sub(r"[^0-9]", "", parts[j])
                    if acc:
                        groups.add(acc)
    return groups


def _numbers_in(value) -> list:
    return [re.sub(r"[^0-9]", "", n) for n in _NUM.findall(str(value))]


def check_field(kind: str, value, quote: str, passages_norm: str) -> str:
    """'' when the value is backed by the quote and the quote by the passages; else the reason."""
    if value is None:
        return "not read"
    if not quote or not isinstance(quote, str):
        return "no quote"
    if _norm(quote) not in passages_norm:
        return "the quote does not occur in the passages"
    if kind == "fraction":
        q = _norm(quote)
        if q in ("a", "b") and value == 1.0:
            return ""
        if not isinstance(value, (int, float)):
            return "a fraction must be a number"
    if kind == "number" and not isinstance(value, (int, float)):
        return "must be a number"
    if kind == "expr" and not isinstance(value, (str, int, float)):
        return "must be an expression string"
    groups = _digit_groups(quote)
    for d in _numbers_in(value):
        if d and d.lstrip("0") and d not in groups and d.lstrip("0") not in {g.lstrip("0") for g in groups}:
            return "the number %s is not in the quote" % d
    return ""


class _Deliberating(Exception):
    """Raised from the stream when a transcription call has reasoned past REASONING_CAP without answering."""


def _line2_only(probs: dict, got: dict, em, gid: str) -> dict:
    """Line 2 is optional and taken whole: when any of its fields has a problem, every line-2 field read in
    this group is dropped (the engine then flags its fallback for sections that are not highly ductile) and
    the problems of line 2 stop counting against the group. -> the problems that still count."""
    bad = {f: w for f, w in probs.items() if f in OPTIONAL_FIELDS}
    if bad:
        for f in [f for f in got if f.startswith(LINE2)]:
            got.pop(f, None)
            (got.get("_quotes") or {}).pop(f, None)
        real = {f: w for f, w in bad.items() if not w.startswith("not read")}
        if real:
            em.log("   %-15s line 2 (non-moderately ductile) NOT USED: %s -- sections that are not highly ductile get the "
                   "engine's flagged fallback" % (gid, "; ".join("%s (%s)" % (f[len(LINE2):], w) for f, w in real.items())))
    return {f: w for f, w in probs.items() if f not in OPTIONAL_FIELDS}


def decode(gid: str, facts: dict, passages: list, em, trace) -> tuple[dict, dict] | None:
    """The group read by the PROGRAM from the flattened cells (DECODERS), every value held to the same
    quote checks as a model's. -> (fields, problems) like transcribe(), or None: the model is asked instead."""
    variant, row = row_for(gid, facts)
    fn = DECODERS.get(variant)
    if not fn or not passages:
        return None
    try:
        read, why = fn(passages)
    except Exception as e:                                        # noqa: BLE001 -- a reader bug must not end Collect
        read, why = {}, {"*": "%s: %s" % (type(e).__name__, e)}
    passages_norm = _norm("\n".join(p["text"] for p in passages))
    got: dict = {}
    probs: dict = {}
    for f, _w, kind in FIELDS[variant]:
        a = read.get(f)
        if a is None:
            if f not in OPTIONAL_FIELDS:
                probs[f] = "not read by the program"
            continue
        bad = check_field(kind, a.get("value"), a.get("quote"), passages_norm)
        if bad:
            probs[f] = bad
        else:
            got[f] = a["value"]
            got.setdefault("_quotes", {})[f] = a["quote"]
    trace({"type": "decoded", "group": gid, "fields": {k: v for k, v in got.items() if k != "_quotes"},
           "problems": dict(probs, **{"line:" + k: v for k, v in why.items()})})
    if any(f not in OPTIONAL_FIELDS for f in probs):
        em.log("   %-15s the program could not read the table cells (%s) -- asking the model" % (
            gid, "; ".join("%s: %s" % kv for kv in why.items()) or "; ".join("%s (%s)" % kv for kv in probs.items())))
        return None
    lines = sorted({f.split(".")[1] for f in got if f.startswith("rows.")})
    em.event(type="milestone", text="%s read by the program from the table cells (no model call): %s" % (
        gid, ", ".join({"highly_ductile": "line 1", "non_moderately_ductile": "line 2"}.get(x, x) for x in lines) or "all fields"))
    for line, w in why.items():
        if line == "non_moderately_ductile":
            em.log("   %-15s line 2 (non-moderately ductile) not read: %s -- the engine flags its fallback" % (gid, w))
    return got, _line2_only(probs, got, em, gid)


def transcribe(gid: str, facts: dict, passages: list, conn: dict, em, trace) -> tuple[dict, dict]:
    """One group. -> (fields {name: value}, problems {name: why}). At most 3 model calls, no tools."""
    variant, row = row_for(gid, facts)
    fields = FIELDS[variant]
    if not passages:
        return {}, {f: "no passage with the requested id was returned for this table (%s)" % ", ".join("%s %s" % (d, q) for d, h, q, n in PLAN.get(gid, []))
                    for f, _w, _k in fields if f not in OPTIONAL_FIELDS}
    passages_norm = _norm("\n".join(p["text"] for p in passages))
    got: dict = {}
    probs: dict = {}
    retry_note = ""
    # transcription is copying: a reasoning model at "high" deliberates for pages over it
    tconn = dict(conn, reasoning="low", max_tokens=min(int(conn.get("max_tokens") or 4000), 6000))
    for attempt in range(3):
        msg = _ask_message(gid, variant, row, fields, passages, retry_note)
        trace({"type": "prompt", "group": gid, "attempt": attempt + 1, "chars": len(msg)})
        messages = [{"role": "system", "content": TRANSCRIBE}, {"role": "user", "content": msg}]
        pieces: list = []
        reasoned = [0]

        def on_piece(kind, text):
            pieces.append((kind, text))
            em.event(type=kind, text=text)
            if kind == "reasoning":
                reasoned[0] += len(text)
                if reasoned[0] > REASONING_CAP and not any(k == "token" and t.strip() for k, t in pieces):
                    raise _Deliberating()
        try:
            out = llm.chat_with_retry(tconn, messages, None, on_piece)
        except _Deliberating:
            trace({"type": "answer", "group": gid, "attempt": attempt + 1, "stopped": "deliberating",
                   "reasoning": "".join(t for k, t in pieces if k == "reasoning")[:20000], "content": ""})
            why = ("not read -- the model reasoned for more than %d characters without answering and was stopped "
                   "(transcription is copying the cells, not working them out)" % REASONING_CAP)
            em.log("   %-15s the model reasoned for more than %d characters without answering -- stopped" % (gid, REASONING_CAP))
            for f, _w, _k in fields:
                if f not in got:
                    probs[f] = why
            break
        if out.get("usage"):
            em.usage(out["usage"])
        trace({"type": "answer", "group": gid, "attempt": attempt + 1, "reasoning": out.get("reasoning", "")[:20000],
               "content": (out.get("content") or "")[:20000]})
        ans = _parse_json(out.get("content") or "")
        if not isinstance(ans, dict):
            retry_note = "your reply was not a JSON object"
            probs = {f: "not read -- the reply was not a JSON object" for f, _w, _k in fields
                     if f not in got and f not in OPTIONAL_FIELDS}
            continue
        probs = {}
        rejected = {}                       # the model quoted something and the check refused it
        for f, what, kind in fields:
            a = ans.get(f)
            if not isinstance(a, dict):
                if f in OPTIONAL_FIELDS:
                    continue
                probs[f] = "missing from the reply"
                rejected[f] = probs[f]
                continue
            why = check_field(kind, a.get("value"), a.get("quote"), passages_norm)
            if why == "not read" and f in OPTIONAL_FIELDS:
                continue                    # line 2 absent from the corpus: the engine reports its fallback
            if why:
                probs[f] = why + ((" -- " + str(a.get("why"))) if a.get("why") else "")
                if why != "not read" and f not in OPTIONAL_FIELDS:
                    rejected[f] = probs[f]  # line 2 is never asked for again: it is optional, and taken whole
            else:
                got[f] = a["value"]
                got.setdefault("_quotes", {})[f] = a.get("quote")
        if not any(f not in OPTIONAL_FIELDS for f in probs):
            break
        if not rejected and attempt >= 1:
            break                           # asked twice, both times "not in the passages": it is not
        if rejected:
            retry_note = "\n".join("  %s: %s" % (f, w) for f, w in rejected.items()) + \
                "\n(copy the quote EXACTLY from the passage; a number that is not in the quote cannot be used)"
        else:
            # every remaining field was reported absent: one more look, with the size of what was
            # handed over, in case the row sits further down the table than the first reading went
            retry_note = "\n".join("  %s: %s" % (f, w) for f, w in probs.items() if f not in OPTIONAL_FIELDS) + \
                "\n(the passages above run %d characters; the rows of a continued table and the FOOTNOTE EQUATIONS block come AFTER its first page -- read to the end before answering that a cell is absent)" % sum(len(p["text"]) for p in passages)
    return got, _line2_only(probs, got, em, gid)


def _set(d: dict, dotted: str, v):
    cur = d
    keys = dotted.split(".")
    for k in keys[:-1]:
        cur = cur.setdefault(k, {})
    cur[keys[-1]] = v


def assemble(gid: str, facts: dict, template: dict, got: dict, passages: list) -> dict:
    """The group as the engines read it: the template's shape, the transcribed values, a source built
    from the passages' own document / section / page (not from the model)."""
    variant, row = row_for(gid, facts)
    g = json.loads(json.dumps(template.get(gid) or {}))
    quotes = got.pop("_quotes", {})
    g.pop("unverified", None)
    for f, v in got.items():
        _set(g, f, v)
        _drop_printed(g, f)
    l2 = (g.get("rows") or {}).get("non_moderately_ductile") if isinstance(g.get("rows"), dict) else None
    if isinstance(l2, dict) and any(f.startswith(LINE2) for f in got):
        l2.pop("note", None)                       # the template's "line 2 could not be read" note no longer applies
    pages = sorted({str(p["page"]) for p in passages if p.get("page")}, key=lambda x: (len(x), x))
    docs = sorted({p["source"] for p in passages if p.get("source")})
    g["source"] = "%s, pdf p. %s" % (row.split(",")[0] if gid != "material" else "AISC 341-22 Table A3.2",
                                     "-".join(pages[:1] + pages[-1:]) if pages else "?")
    g["quotes"] = quotes
    g["basis"] = row + " -- transcribed by `snl collect` from the converted %s; every value carries the cell it was read from in `quotes`." % ", ".join(docs)
    if variant == "beam_flexure:fr_connection":
        g["mode"] = "fr_connection"
        lbs = [b["Lb_over_ry"] for b in facts.get("beams", {}).values() if b.get("Lb_over_ry")]
        if lbs:
            g["Lb_over_ry"] = round(max(lbs), 1)
            g["Lb_note"] = "Lb/ry from the design package's beam inputs (max over the SMF beams)"
        else:
            g["Lb_divisor"] = 1
            g["Lb_note"] = "no beam bracing length in the package: Lb taken as the full span"
        if facts.get("rbs_c_in"):
            g["rbs_c_in"] = facts["rbs_c_in"]
            g["rbs_note"] = "RBS flange cut c from the HR Steel connection design (%s)" % facts.get("rbs_detail", "")
        g.pop("modifiers", None)
        g["modifier_note"] = ("Table C5.5 footnotes / Sec. C5.4a.1.a.1(a)-(d) modifiers (continuity plates, panel zone "
                              "V_pz/V_ye, clear span to depth, flange slenderness) are NOT evaluated by Collect; none applied.")
        for k in ("a_over_thetay", "b_over_thetay", "IO_over_thetay", "LS_over_thetay", "CP_over_thetay", "rows", "table"):
            g.pop(k, None)
        g["table"] = "AISC 342-22 Table C5.5 (FR moment connections)"
    elif variant == "beam_flexure:member":
        g["mode"] = "member"
    if variant != "beam_flexure:fr_connection" and gid in ("beam_flexure", "column_flexure"):
        _drop_unread_line2(g, got)
    # NL-19: the source cites the transcribed values only. Every value field that was NOT read from a
    # passage (template values such as Mc_over_My, force_controlled_above_P_over_Pye) is named in
    # `unverified`, which the engines turn into the UNVERIFIED banner.
    from pushover import params_schema as _PS
    g["unverified"] = [f for f in _PS.value_fields(g) if f not in quotes]
    if g["unverified"]:
        g["source"] += " (only the fields in `quotes`; those in `unverified` are template values, not read from this table)"
    else:
        g.pop("unverified")
    return g


def _drop_printed(g: dict, dotted: str) -> None:
    """A transcribed field-form value (rows.x.IO_frac_of_a) replaces the template's printed cell (rows.x.IO)."""
    keys = dotted.split(".")
    leaf = keys[-1]
    m = re.match(r"^(a|b|IO|LS|CP)_(over_thetay|frac_of_[ab]|over_dc|over_dT|frac_of_n|expr)$", leaf)
    if not m:
        return
    cur = g
    for k in keys[:-1]:
        cur = cur.get(k) if isinstance(cur, dict) else None
        if cur is None:
            return
    if isinstance(cur, dict) and m.group(1) in cur:
        cur.pop(m.group(1))


def _guard_line2(gid: str, g: dict, em=None) -> list:
    """A line 2 that was read but does not validate (the live failure: a model's 'reading' of the Table C3.6
    line 2 cell that evaluates to -98 rad) is dropped -- with its quotes -- instead of closing Run analyses:
    line 2 is optional, and without it the engine flags its fallback. -> the problems found (empty: kept)."""
    rows = g.get("rows")
    if not isinstance(rows, dict) or not isinstance(rows.get("non_moderately_ductile"), dict):
        return []
    bad = [p for p in _validate_rows(g, gid) if p.startswith("rows.non_moderately_ductile")]
    if not bad:
        return []
    rows.pop("non_moderately_ductile", None)
    for f in [f for f in (g.get("quotes") or {}) if f.startswith(LINE2)]:
        g["quotes"].pop(f)
    from pushover import params_schema as _PS
    unv = [f for f in _PS.value_fields(g) if f not in (g.get("quotes") or {})]
    if unv:
        g["unverified"] = unv
    else:
        g.pop("unverified", None)
    g["line2_note"] = ("line 2 (non-moderately ductile) as read did not pass validation (%s) and is not used; sections "
                       "that are not highly ductile get the engine's flagged fallback" % "; ".join(bad))
    if em is not None:
        em.log("   %-15s %s" % (gid, g["line2_note"]))
    return bad


def _drop_unread_line2(g: dict, got: dict) -> None:
    """Line 2 of the template is only a corpus reading: when Collect did not read it, it is removed rather
    than left to travel under the group's citation (the engine then reports its fallback, loudly)."""
    rows = g.get("rows")
    if isinstance(rows, dict) and not any(f.startswith("rows.non_moderately_ductile.") for f in got):
        rows.pop("non_moderately_ductile", None)


# ---------------------------------------------------------------- validation
_ID_PAGE = re.compile(r"(Table|Tbl\.?|Eq\.?|Equation|Sec(?:tion)?\.?|§)\s*[A-Z]?\d+(?:[.\-]\d+)*[a-z]?", re.I)
_PAGE = re.compile(r"\b(p\.?|pp\.?|page|pdf|printed)\s*\d+", re.I)
_SAMPLE = dict(h=30.0, tw=0.5, L=168.0, ry=4.0, PG=100.0, Pye=1000.0, bf=16.0, tf=1.2, Lb=100.0, d=36.0,
               E=29000.0, Fye=55.0, Fy=50.0, KL=168.0, r=3.0, sqrt=math.sqrt, min=min, max=max, abs=abs,
               slend=1.5, lam_ratio=0.8, KLr=60.0)


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _expr_ok(expr) -> tuple[bool, str]:
    if _num(expr):
        return (expr > 0, "must be > 0")
    if not isinstance(expr, str) or not expr.strip():
        return False, "missing"
    if re.search(r"[^0-9A-Za-z_+\-*/(). ]", expr):
        return False, "characters outside a plain arithmetic expression"
    try:
        v = eval(expr, {"__builtins__": {}}, dict(_SAMPLE))      # noqa: S307 -- whitelisted symbols only
    except Exception as e:                                       # noqa: BLE001
        return False, "does not evaluate: %s" % e
    return (_num(v) and v > 0, "evaluates to %r at sample inputs" % (v,))


def _source_ok(g: dict) -> bool:
    s = str(g.get("source") or "")
    return bool(_ID_PAGE.search(s)) and bool(_PAGE.search(s))


def _ordered(*vals) -> bool:
    vals = [v for v in vals if _num(v)]
    return all(a <= b for a, b in zip(vals, vals[1:]))


def _validate_rows(g: dict, kind: str) -> list:
    """Table C2.2 / C3.6 in the `rows` form: line 1 complete; line 2, when given, complete too. Each line
    must give a <= b, IO <= LS <= CP and 0 < c <= 1 at sample inputs (printed or field form)."""
    from pushover import params_schema as _PS
    p = []
    rows = g.get("rows") or {}
    for name in ("highly_ductile", "non_moderately_ductile"):
        r = rows.get(name)
        if r is None:
            if name == "highly_ductile":
                p.append("rows.highly_ductile missing")
            continue
        if name == "non_moderately_ductile" and _PS.rows_of(g)[1] is None:
            continue                                             # line 2 not supplied: the engine flags its fallback
        try:
            ty = 0.01
            def ev(k):
                e = r.get(k)
                if e is None:
                    return None
                ok, why = _expr_ok(e)
                if not ok:
                    raise ValueError("rows.%s.%s: %s" % (name, k, why))
                return float(eval(e, {"__builtins__": {}}, dict(_SAMPLE))) if isinstance(e, str) else float(e)
            a = ev("a_expr") if r.get("a_expr") is not None else _PS.row_value(r, "a", thetay=ty)
            b = ev("b_expr") if r.get("b_expr") is not None else _PS.row_value(r, "b", thetay=ty)
            c = ev("c_expr") if r.get("c_expr") is not None else _PS.row_value(r, "c")
            if a is None or b is None or c is None:
                p.append("rows.%s: a, b and c are all required" % name)
                continue
            if r.get("a_max") is not None: a = min(a, float(r["a_max"]))
            if r.get("b_max") is not None: b = min(b, float(r["b_max"]))
            lim = [_PS.row_value(r, k, a=a, b=b, thetay=ty) for k in ("IO", "LS", "CP")]
            if any(x is None for x in lim):
                p.append("rows.%s: IO, LS and CP are all required" % name)
                continue
            if not (0 < c <= 1.0):
                p.append("rows.%s.c outside (0, 1]" % name)
            if not _ordered(a, b):
                p.append("rows.%s a <= b" % name)
            if not (0 < lim[0] and _ordered(*lim)):
                p.append("rows.%s IO <= LS <= CP" % name)
        except (ValueError, TypeError, ZeroDivisionError) as e:
            p.append(str(e))
    return p


def validate(params: dict, needed: list) -> tuple[bool, dict]:
    """-> (every needed group passed, {group: [problems]}). An empty list means the group passed."""
    probs: dict = {}
    for gid in needed:
        g = params.get(gid)
        p: list = []
        if not isinstance(g, dict):
            probs[gid] = ["group missing"]
            continue
        if not _source_ok(g):
            p.append("source must name a table/equation/section id AND a printed page")
        if gid == "material":
            if not (_num(g.get("Fy_ksi")) and g["Fy_ksi"] > 0):
                p.append("Fy_ksi")
            if not (_num(g.get("Ry_expected")) and 1.0 <= g["Ry_expected"] <= 2.0):
                p.append("Ry_expected outside 1.0-2.0")
        elif gid == "beam_flexure":
            mode = str(g.get("mode") or "member")
            if mode == "fr_connection":
                ok, why = _expr_ok(g.get("a_expr", g.get("a_abs")))
                if not ok:
                    p.append("a_expr/a_abs: " + why)
                if not (_num(g.get("b_abs")) and g["b_abs"] > 0):
                    p.append("b_abs")
                for k in ("IO_frac_of_a", "LS_frac_of_b", "CP_frac_of_b"):
                    if not (_num(g.get(k)) and 0 < g[k] <= 1.0):
                        p.append(k)
            elif isinstance(g.get("rows"), dict):
                p += _validate_rows(g, "beam")
            else:
                for k in ("a_over_thetay", "b_over_thetay", "IO_over_thetay", "LS_over_thetay", "CP_over_thetay"):
                    if not (_num(g.get(k)) and g[k] > 0):
                        p.append(k)
                if not _ordered(g.get("IO_over_thetay"), g.get("LS_over_thetay"), g.get("CP_over_thetay")):
                    p.append("IO <= LS <= CP")
                if not _ordered(g.get("a_over_thetay"), g.get("b_over_thetay")):
                    p.append("a <= b")
            if not isinstance(g.get("rows"), dict) and not (_num(g.get("c_residual")) and 0 < g["c_residual"] <= 1.0):
                p.append("c_residual outside (0, 1]")
        elif gid == "column_flexure":
            if isinstance(g.get("rows"), dict):
                p += _validate_rows(g, "column")
            else:
                for k in ("a_expr", "b_expr", "c_expr"):
                    ok, why = _expr_ok(g.get(k))
                    if not ok:
                        p.append("%s: %s" % (k, why))
                for k in ("IO_frac_of_a", "LS_frac_of_b", "CP_frac_of_b"):
                    if not (_num(g.get(k)) and 0 < g[k] <= 1.0):
                        p.append(k)
                if not _ordered(g.get("LS_frac_of_b"), g.get("CP_frac_of_b")):
                    p.append("LS <= CP")
                if "a_max" in g and not (_num(g["a_max"]) and g["a_max"] > 0):
                    p.append("a_max")
                if not (_num(g.get("b_max")) and g["b_max"] > 0):
                    p.append("b_max")
        elif gid == "nsp":
            for k, v in ((g.get("C1_site_factor_a") or {}).items() if isinstance(g.get("C1_site_factor_a"), dict) else []):
                if not (_num(v) and v > 0):
                    p.append("C1_site_factor_a.%s must be > 0" % k)
            for k in ("Cm_1_2_stories", "Cm_steel_MF_3plus_stories", "Cm_steel_CBF_3plus_stories",
                      "Cm_steel_EBF_3plus_stories", "Cm_other_3plus_stories"):
                if k in g and not (_num(g[k]) and 0 < g[k] <= 1.0):
                    p.append("%s outside (0, 1]" % k)
        elif gid == "brace_axial":
            if str(g.get("mode") or "") != "table_C3_4":
                p.append("mode must be table_C3_4 (AISC 342-22 Table C3.4); the stocky/slender form is ASCE 41-17")
            for side, base in (("compression", "dc"), ("tension", "dT")):
                blk = g.get(side) or {}
                ok, why = _expr_ok(blk.get("n_expr"))
                if not ok:
                    p.append("%s.n_expr: %s" % (side, why))
                f = blk.get("f", blk.get("f_residual"))
                if not (_num(f) and 0 < f <= 1.0):
                    p.append("%s.f" % side)
                try:
                    from pushover import params_schema as _PS
                    c = _PS.c34_side(blk)
                    if not (c["IO_over"] > 0 and 0 < c["LS_frac_of_n"] <= c["CP_frac_of_n"] <= 1.0):
                        p.append("%s IO > 0, LS <= CP <= n" % side)
                except (ValueError, TypeError) as e:
                    p.append("%s: %s" % (side, e))
            if not (_num(g.get("Ry_expected")) and 1.0 <= g["Ry_expected"] <= 2.0):
                p.append("Ry_expected outside 1.0-2.0")
        probs[gid] = p
    return all(not v for v in probs.values()), probs


# ---------------------------------------------------------------- assembling the file
def _merge(template: dict, filled: dict, needed: list) -> dict:
    """The template with the needed groups replaced by what the model returned. Nothing else moves."""
    out = json.loads(json.dumps(template))
    for gid in needed:
        if isinstance(filled.get(gid), dict):
            out[gid] = filled[gid]
    return out


def _parse_json(text: str) -> dict | None:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        d = json.loads(t[i:j + 1])
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _readme(facts: dict, ok: bool, probs: dict, conn: dict, n_searches: int) -> list:
    when = datetime.datetime.now().isoformat(timespec="seconds")
    lines = ["RUN-SPECIFIC parameter file for %s, collected from the standards corpus on this PC %s by `snl collect`." % (facts["name"], when),
             "Model: %s. Standards searches: %d. Retrieval log: %s. Every group's `source` names the table and page it was read from." % (_model_label(conn), n_searches, EVIDENCE_NAME),
             "Groups this building needs: %s." % ", ".join(facts["needed"])]
    if ok:
        lines.append("verified=true: every needed group was read from a retrieved passage and passed validation (shape, ranges, ordering, expressions).")
    else:
        lines.append("verified=false: " + "; ".join("%s (%s)" % (g, ", ".join(p)) for g, p in probs.items() if p))
    lines.append("Groups not listed above keep the repository values (procedure constants, numerics, panel-zone modelling settings).")
    return lines


RETRIEVAL_LOG = "retrieval_log.md"


def write_evidence(job: str, facts: dict, searches: list, probs: dict, ok: bool, conn: dict, out_path: str,
                   not_found: list | None = None, transcription: str = "", extended: dict | None = None) -> str:
    ev = {"asked": datetime.datetime.now().isoformat(timespec="seconds"), "rag_url": rag.url(),
          "model": _model_label(conn), "transcription": transcription or None, "building": facts, "needed": facts["needed"],
          "verified": ok, "problems": {g: p for g, p in probs.items() if p}, "written": out_path,
          "not_found": list(not_found or []),       # B34: lookups whose passages did not carry the requested id
          "extended": extended or {},               # B35: nsp (Table 7-4, Eq. 7-30): collected or not, never gating
          "refused": [x for x in searches if x.get("via") == "refused"], "searches": searches}
    p = os.path.join(job, EVIDENCE_NAME)
    json.dump(ev, open(p, "w", encoding="utf-8"), indent=1, ensure_ascii=False, default=str)
    # the §16.1.4 criteria document reads retrieval_log.md for its "standards consulted" section. B33: the
    # job's retrieval_log.md is also where the analyst (agent route) keeps its own log, so Collect APPENDS a
    # dated section and never truncates the file.
    md = ["", "## Standards consulted -- component parameters (snl collect, %s)" % ev["asked"], ""]
    for s in searches:
        a = s.get("args") or {}
        md.append("- **%s** %s `%s` -> %d passage(s)%s" % (a.get("document") or "?", a.get("type") or "", (a.get("query") or "")[:90],
                                                          s.get("hits") or 0, (" via " + s["via"]) if s.get("via") and s["via"] != "as-asked" else ""))
        for r in (s.get("results") or [])[:3]:
            md.append("    - %s %s p. %s" % (r.get("source") or "", r.get("section") or "", r.get("page") or "?"))
    for nf in not_found or []:
        md.append("- %s %s `%s` (%s): %s%s" % ("FOUND, some passages refused" if nf.get("found") else "NOT FOUND", nf.get("type"),
                                              nf.get("query"), nf.get("document"), nf.get("why") or "",
                                              "; refused: " + "; ".join("%s (%s)" % (r["returned"], r["why"]) for r in nf.get("refused") or [])
                                              if nf.get("refused") else ""))
    with open(os.path.join(job, RETRIEVAL_LOG), "a", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    return p


def _model_label(conn: dict) -> str:
    if conn.get("agent"):
        return "agent transcription (no model call)"
    return conn.get("model") or "MOCK"


# ---------------------------------------------------------------- the step
def run(job: str, out_name: str = OUT_NAME, emit: Emitter | None = None, conn: dict | None = None,
        transcription: str | None = None, passages: str | None = None) -> dict:
    """transcription: an AGENT TRANSCRIPTION file (load_transcription) used instead of any model call.
    passages: a Query file manager queue out-file (engineering_rag/queue/out/<plan_id>.json) answering the
    lookups instead of RAG_API_URL (queue_backend). Both optional; without them nothing changes."""
    em = emit or Emitter()
    job = os.path.abspath(job)
    supplied = None
    if transcription:
        try:
            supplied = load_transcription(transcription)
        except (OSError, ValueError) as e:
            em.event(type="error", text="agent transcription file %s could not be read: %s" % (transcription, e))
            return {"ok": False, "verified": False, "path": "", "missing": ["transcription file"], "searches": [], "usage": {}}
        conn = {"model": "", "agent": True, "mock": False}           # no model is ever called on this path
    conn = conn or llm.connection()
    t0 = time.time()
    em.event(type="status", text="reading the design package")
    try:
        facts = gather(job)
    except Exception as e:                                       # noqa: BLE001
        em.event(type="error", text="no design package in %s -- run HR Steel on this project first (%s)" % (job, e))
        return {"ok": False, "verified": False, "path": "", "missing": ["design package"], "searches": [], "usage": {}}
    template = json.load(open(_TEMPLATE, encoding="utf-8"))
    em.event(type="milestone", text="%s: %s, %s%s; groups to collect: %s" % (
        facts["name"], facts["system"] or "system not stated",
        "RBS moment connections" if facts["rbs"] else ("moment connections" if facts["moment_frame"] else "no moment connections"),
        ", braced" if facts["braced"] else "", ", ".join(facts["needed"])))

    backend = queue_backend(passages) if passages else rag.search
    searching = bool(passages) or rag.configured()
    searches: list = []
    corpus_line = ""
    if passages:
        em.event(type="milestone", text="passages from the Query file manager out-file %s (no standards server)" % passages)
    elif searching:
        st = rag.status(force=True)
        cm = rag.corpus_map(st)
        corpus_line = rag.describe_corpus(cm)
        em.event(type="milestone", text="standards corpus -- " + corpus_line)
        if cm.get("known") and cm.get("absent"):
            em.log("standards corpus: %s absent on this PC -- a group whose table lives there cannot be collected"
                   % ", ".join(rag.TITLES[k] for k in cm["absent"]))
    else:
        em.event(type="error", text="no standards server (RAG_API_URL is empty): nothing can be collected -- start the Query file manager from the hub's Modules page")
        return {"ok": False, "verified": False, "path": "", "missing": facts["needed"], "searches": [], "usage": {}}

    repeats: dict = {}                                       # normalised search -> times the model sent it
    refused: list = []                                       # searches the guard closed, for the record

    def _key(args: dict) -> tuple:
        q = re.sub(r"[^0-9a-z./ -]", " ", (args.get("query") or "").lower())
        return ((args.get("document") or args.get("doc") or "A342").upper(), (args.get("type") or "").lower(),
                " ".join(q.split()), (args.get("clause") or "").upper(), (args.get("chapter") or "").upper())

    def do_search(args: dict, raw: bool = False):
        n = len(searches) + 1
        em.event(type="tool", name="search_engineering_standards", step=n, title=_tool_title(args))
        # The same search again is the model not accepting what it was given. Three times is the
        # limit: after that the corpus is declared not to hold it and the search is refused without
        # a round trip, so the run ends with a missing group instead of 68 identical queries.
        k = _key(args)
        repeats[k] = repeats.get(k, 0) + 1
        if repeats[k] > REPEAT_LIMIT or len(searches) >= MAX_SEARCHES:
            why = ("ABSENT -- this exact search has been made %d times and returned the same passages each time. The "
                   "corpus does not hold what you are looking for in a form this search can find. Do NOT send it again: "
                   "put the group under \"missing\" with what you did find, and move on."
                   % (repeats[k] - 1)) if repeats[k] > REPEAT_LIMIT else \
                  ("ABSENT -- %d searches is the ceiling for this step. Write the file now with what you have; a group "
                   "you could not source goes under \"missing\"." % MAX_SEARCHES)
            refused.append({"n": n, "args": args, "why": why[:80]})
            em.event(type="tool_result", step=n, summary="refused: " + why[:90], ms=0)
            searches.append({"n": n, "args": args, "hits": 0, "note": why, "ms": 0, "via": "refused", "results": [], "passages": []})
            return {"ok": False, "results": [], "note": why, "via": "refused"} if raw else "NO PASSAGES. " + why
        res = backend(args.get("query") or "", args.get("document") or args.get("doc") or "A342",
                         int(args.get("top_k") or 5), args.get("clause") or "", args.get("chapter") or "",
                         qtype=args.get("type") or "", want_commentary=bool(args.get("want_commentary")),
                         neighbors=args.get("context_neighbors"))
        searches.append({"n": n, "args": args, "hits": len(res.get("results") or []), "note": res.get("note"),
                         "ms": res.get("ms"), "via": res.get("via"), "missing_document": res.get("missing_document"),
                         "results": [{k: h.get(k) for k in ("source", "section", "title", "page", "score")} for h in (res.get("results") or [])],
                         "passages": [h.get("text") for h in (res.get("results") or [])]})
        nres = len(res.get("results") or [])
        summ = "%d passage(s)" % nres + ((" via " + str(res["via"]).split(" (")[0]) if res.get("via") not in ("", "as-asked", None) else "")
        if repeats[k] == REPEAT_LIMIT:
            summ += " -- asked %d times now; one more and it is declared absent" % REPEAT_LIMIT
        em.event(type="tool_result", step=n, summary=summ, ms=res.get("ms") or 0)
        return res if raw else rag.render(res)

    usage: dict = {}
    # the trace, written as it happens -- a cancelled run still leaves it on disk
    trace_path = os.path.join(job, TRANSCRIPT_NAME)
    tf = open(trace_path, "w", encoding="utf-8")

    def trace(rec: dict):
        rec = dict(rec, t=time.time())
        tf.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n"); tf.flush()

    em.event(type="status", text="fetching the tables each group is read from")
    not_found: list = []
    fetched = prefetch(facts, do_search, not_found)
    for nf in not_found:
        em.log("   %-15s %s %s %s: %s" % (nf["group"], "id check --" if nf["found"] else "NOT FOUND --", nf["document"], nf["query"],
                                        nf["why"] or "; ".join("%s (%s)" % (r["returned"], r["why"]) for r in nf["refused"])))
    trace({"type": "prefetch", "groups": {g: [(p["how"], p["section"], p["page"], len(p["text"])) for p in ps] for g, ps in fetched.items()}})
    em.event(type="milestone", text="tables fetched -- %s" % "; ".join(
        "%s: %d passage(s)" % (g, len(ps)) for g, ps in fetched.items()))

    filled: dict = {}
    tprobs: dict = {}
    mock = bool(conn.get("mock")) and supplied is None
    if mock:
        # B32: never silent. MOCK values are the Ex22 example's, not read from THIS building's passages: the
        # file is written as the .partial file with verified=false, and Run analyses stays closed.
        loud = ("NO MODEL CONFIGURED (%s) -- snl collect is taking the OFFLINE MOCK values of the Ex22 example, which were NOT "
                "read from this building's passages. Written as %s with verified=false; it never opens Run analyses. "
                "Configure the model connection, or supply an agent transcription (--transcription)."
                % (conn.get("mock_reason") or "model MOCK", PARTIAL_NAME))
        em.event(type="warning", text=loud)
        em.log("!! " + loud)
        sys.stderr.write("!! " + loud + "\n")
        filled = mock_collect(facts, None)
    else:
        em.event(type="status", text=("agent transcription from %s: no model call; every value is held to the same quote checks" % transcription)
                 if supplied is not None else
                 "asking %s to transcribe each group from its table (reasoning low, no searching)" % conn["model"])
        for gid in list(facts["needed"]) + [g for g in facts.get("extended") or [] if g not in facts["needed"]]:
            em.event(type="milestone", text="transcribing %s -- %s" % (gid, row_for(gid, facts)[1]))
            # an agent's transcription of the group is used as supplied; otherwise the tables the program can
            # read itself never go to the model (snl/flattened.py)
            own = supplied_for(supplied, gid, facts) if supplied is not None else None
            dec = None if own is not None else decode(gid, facts, fetched.get(gid) or [], em, trace)
            try:
                if own is not None:
                    got, probs = transcribe_supplied(gid, facts, fetched.get(gid) or [], own, em, trace)
                elif dec is not None:
                    got, probs = dec
                elif supplied is not None:
                    got, probs = {}, {f: "not in the agent transcription file" for f, _w, _k in FIELDS[row_for(gid, facts)[0]]
                                      if f not in OPTIONAL_FIELDS}
                else:
                    got, probs = transcribe(gid, facts, fetched.get(gid) or [], conn, em, trace)
            except llm.LLMError as e:
                em.event(type="error", text=str(e))
                tf.close()
                return {"ok": False, "verified": False, "path": "", "missing": facts["needed"], "searches": searches, "usage": usage}
            read_by = "agent" if own is not None else "program" if dec is not None else "model"
            trace({"type": "group", "group": gid, "fields": {k: v for k, v in got.items() if k != "_quotes"}, "problems": probs,
                   "read_by": read_by})
            if probs:
                tprobs[gid] = probs
                em.log("   %-15s NOT READ: %s" % (gid, "; ".join("%s (%s)" % (f, w) for f, w in probs.items())))
            if got:
                filled[gid] = assemble(gid, facts, template, got, fetched.get(gid) or [])
                if dec is not None:
                    filled[gid]["basis"] += " Read by the program from the flattened table cells (snl/flattened.py), not by the model."
                elif own is not None:
                    filled[gid]["basis"] += (" Transcribed by an agent (file %s), not by a model call; every value passed the same "
                                             "quote checks (check_field) and validation." % os.path.basename(transcription))
                _guard_line2(gid, filled[gid], em)
    tf.close()

    # B35: an extended group is kept only when it was read without a problem and validates; otherwise its
    # template values stay (named at run time by the provenance check) and the gate is NOT closed by it
    extended: dict = {}
    for g in [g for g in facts.get("extended") or [] if g not in facts["needed"]]:
        ep = ["%s: %s" % (f, w) for f, w in (tprobs.pop(g, None) or {}).items()]
        if isinstance(filled.get(g), dict):
            ep += validate({g: filled[g]}, [g])[1].get(g) or []
        if ep or not isinstance(filled.get(g), dict):
            filled.pop(g, None)
            extended[g] = {"collected": False, "problems": ep or ["not read"]}
            em.log("   %-15s NOT COLLECTED (template values kept and flagged at run time; does not close Run analyses): %s"
                   % (g, "; ".join(ep or ["not read"])))
        else:
            extended[g] = {"collected": True, "source": filled[g].get("source"), "unverified": filled[g].get("unverified", [])}
    params = _merge(template, filled, facts["needed"] + [g for g, e in extended.items() if e["collected"]])
    ok, probs = validate(params, facts["needed"])
    for g, tp in tprobs.items():
        probs[g] = (probs.get(g) or []) + ["%s: %s" % (f, w) for f, w in tp.items()]
    if mock:
        for g in facts["needed"]:
            probs[g] = (probs.get(g) or []) + ["MOCK: no model; not read from this building's passages"]
    ok = all(not v for v in probs.values())
    missing = [g for g, p in probs.items() if p]
    params["verified"] = bool(ok)
    params["source"] = ("collected from the standards corpus on this PC by `snl collect` %s -- "
                        % datetime.datetime.now().isoformat(timespec="seconds")
                        + "; ".join("%s: %s" % (g, (params.get(g) or {}).get("source") or "MISSING") for g in facts["needed"]))
    params["_README"] = _readme(facts, ok, probs, conn, len(searches))
    params["_README"].append("Extended groups (do not close Run analyses): " + ("; ".join(
        "%s %s" % (g, "collected -- " + str(e.get("source")) if e["collected"] else "NOT collected (template values, flagged at run time)")
        for g, e in extended.items()) or "none"))
    out_path = os.path.join(job, out_name if ok else PARTIAL_NAME)
    json.dump(params, open(out_path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    write_evidence(job, facts, searches, probs, ok, conn, out_path, not_found, transcription or "", extended)
    for g in facts["needed"]:
        em.log("   %-15s %s" % (g, ("ok -- " + str((params.get(g) or {}).get("source") or ""))[:140] if not probs.get(g)
                                else "NOT COLLECTED -- " + "; ".join(probs[g])))
    if ok:
        em.event(type="milestone", text="collected: %s (%d groups, %d standards searches, %d s) -- Run analyses is now open"
                 % (os.path.basename(out_path), len(facts["needed"]), len(searches), int(time.time() - t0)))
    else:
        em.event(type="error", text="not every group could be read from the corpus: %s. Written as %s; Run analyses stays closed until every group is collected."
                 % (", ".join(missing), PARTIAL_NAME))
    em.log(">> params: " + out_path)
    return {"ok": ok, "verified": ok, "path": out_path, "missing": missing, "searches": searches, "usage": usage}


# ---------------------------------------------------------------- AGENT TRANSCRIPTION (no model call)
# An installation that may not call an external model can still use Collect's code checks: an agent (or an
# engineer) reads the passages and writes, per group, {field: {"value", "quote"}} -- the same answer a model
# gives. Collect then holds every value to check_field (the quote occurs in the passages; every number of the
# value is in the quote) and the group to validate(), exactly as for a model. Format (JSON):
#
#   {"transcribed_by": "who", "groups": {"material": {"Ry_expected": {"value": 1.1, "quote": "..."}}, ...}}
#
# (a bare {group: {...}} object is accepted too). Field names are those of FIELDS for the group's variant
# (`snl collect <job> --print-plan` writes the plan and an empty template). A group left out is read by the
# program where it can be (DECODERS), else it is missing -- never MOCK.
def load_transcription(path: str) -> dict:
    d = json.load(open(path, encoding="utf-8"))
    if not isinstance(d, dict):
        raise ValueError("the transcription must be a JSON object")
    g = d.get("groups", d)
    if not isinstance(g, dict):
        raise ValueError("`groups` must be an object")
    return {k: v for k, v in g.items() if isinstance(v, dict) and not k.startswith("_")}


def supplied_for(supplied: dict, gid: str, facts: dict) -> dict | None:
    """The agent's answer for a group, by group id or by its variant ("beam_flexure:member")."""
    variant = row_for(gid, facts)[0]
    return supplied.get(variant) if isinstance(supplied.get(variant), dict) else supplied.get(gid)


def transcribe_supplied(gid: str, facts: dict, passages: list, ans: dict, em, trace) -> tuple[dict, dict]:
    """One group from an agent transcription: the per-field checks of transcribe(), one pass, no retries."""
    variant, row = row_for(gid, facts)
    fields = FIELDS[variant]
    if not passages:
        return {}, {f: "no passage with the requested id was returned for this table (%s)" % ", ".join("%s %s" % (d, q) for d, h, q, n in PLAN.get(gid, []))
                    for f, _w, _k in fields if f not in OPTIONAL_FIELDS}
    passages_norm = _norm("\n".join(p["text"] for p in passages))
    got: dict = {}
    probs: dict = {}
    for f, _what, kind in fields:
        a = ans.get(f)
        if not isinstance(a, dict):
            if f not in OPTIONAL_FIELDS:
                probs[f] = "not in the agent transcription"
            continue
        why = check_field(kind, a.get("value"), a.get("quote"), passages_norm)
        if why == "not read" and f in OPTIONAL_FIELDS:
            continue
        if why:
            probs[f] = why + ((" -- " + str(a.get("why"))) if a.get("why") else "")
        else:
            got[f] = a["value"]
            got.setdefault("_quotes", {})[f] = a.get("quote")
    unknown = sorted(k for k in ans if k not in {f for f, _w, _k in fields} and not k.startswith("_"))
    if unknown:
        em.log("   %-15s agent transcription: fields not used by this group ignored: %s" % (gid, ", ".join(unknown)))
    trace({"type": "agent_transcription", "group": gid, "row": row, "fields": {k: v for k, v in got.items() if k != "_quotes"},
           "problems": probs, "ignored": unknown})
    return got, _line2_only(probs, got, em, gid)


def queue_backend(path: str):
    """A search function with rag.search's signature that answers from a Query file manager queue out-file
    (plan run by scripts/serve_queue.py) instead of a standards server. A lookup the out-file does not hold
    returns no passages. Every hit still goes through passage_matches() in prefetch (B34)."""
    data = json.load(open(path, encoding="utf-8"))
    results = data.get("results") or []

    def _text(h: dict) -> str:
        sid = h.get("section_id") or h.get("eq_id") or h.get("table_id") or ""
        head = " ".join(x for x in (h.get("doc") or "", sid, "(%s)" % h["part"] if h.get("part") and h["part"] != "n/a" else "") if x)
        parts = ["[%s] %s" % (head, h.get("title") or ""), str(h.get("text") or h.get("snippet") or "")]
        fe = h.get("footnote_equations")
        if fe:
            fe = "\n".join(str(x) for x in fe) if isinstance(fe, list) else str(fe)
            if fe not in parts[1]:
                parts.append(fe)
        for n in h.get("neighbors") or []:
            if isinstance(n, dict) and n.get("text"):
                parts += ["", "-- %s %s" % (n.get("section_id") or "", n.get("title") or ""), str(n["text"])]
        return "\n".join(parts).strip()

    def search(query, document="ASCE7", top_k=5, clause="", chapter="", timeout=60.0, qtype="", want_commentary=False, neighbors=None):
        t = (qtype or "").lower()
        hits = []
        for r in results:
            if (str(r.get("type") or "").lower() == t and _nid(r.get("query")) == _nid(query or clause)):
                hits += [h for h in (r.get("hits") or []) if isinstance(h, dict) and h.get("found", True)]
        res = [{"text": _text(h)[:rag.EXACT_MAX_CHARS], "source": str(h.get("doc") or ""),
                "section": str(h.get("section_id") or h.get("eq_id") or h.get("table_id") or ""), "title": str(h.get("title") or ""),
                "page": h.get("printed_label") or h.get("pdf_page"), "score": h.get("score"), "authoritative": bool(h.get("authoritative")),
                "id": str(h.get("id") or ""), "part": str(h.get("part") or ""), "section_id": str(h.get("section_id") or ""),
                "eq_id": str(h.get("eq_id") or ""), "table_id": str(h.get("table_id") or "")} for h in hits[:max(1, int(top_k or 5))]]
        return {"ok": True, "results": res, "collection": document, "via": "queue-out-file", "counted": True, "attempts": 1, "ms": 0,
                "note": "" if res else "not in the queue out-file %s" % os.path.basename(path), "missing_document": None}
    return search


def plan_for(facts: dict, plan_id: str) -> dict:
    """The lookups Collect makes for this building, as ONE Query file manager plan (canonical stems, exact ids
    alone in `query`) -- for the agent route: send it, then run Collect with --passages <out-file>."""
    qs = []
    for gid in list(facts["needed"]) + [g for g in facts.get("extended") or [] if g not in facts["needed"]]:
        for doc, how, q, nb in PLAN.get(gid, []):
            if gid == "beam_flexure" and ((q == "C5.5") != bool(facts.get("moment_frame"))):
                continue
            if any(x["doc"] == rag.STEMS[doc] and x["type"] == how and x["query"] == q for x in qs):
                continue
            qs.append({"qid": "q%d" % (len(qs) + 1), "doc": rag.STEMS[doc], "type": how, "query": q,
                       "purpose": "snl collect: %s -- %s" % (gid, row_for(gid, facts)[1])[:200],
                       "want_commentary": False, "context_neighbors": nb})
    return {"plan_id": plan_id, "source_job": facts["name"], "queries": qs}


def transcription_template(facts: dict) -> dict:
    """An empty agent-transcription file for the building: every field with what to read, value/quote null."""
    out = {"transcribed_by": "", "groups": {}}
    for gid in list(facts["needed"]) + [g for g in facts.get("extended") or [] if g not in facts["needed"]]:
        variant, row = row_for(gid, facts)
        out["groups"][gid] = {"_row": row, **{f: {"value": None, "quote": None, "_what": what, "_optional": f in OPTIONAL_FIELDS}
                                             for f, what, _k in FIELDS[variant]}}
    return out


# ---------------------------------------------------------------- MOCK
def mock_collect(facts: dict, search=None) -> dict:
    """Offline: the corpus-read Ex22 values, labelled as such. The pre-fetch already made the searches."""
    ex = json.load(open(_EX22, encoding="utf-8"))
    out = {}
    for gid in facts["needed"]:
        g = json.loads(json.dumps(ex.get(gid) or {}))
        if gid == "brace_axial" or "PLACEHOLDER" in str(g.get("basis", "")).upper():
            continue                                             # the example holds no corpus-read brace values
        src = {"material": "AISC 342-22 Table A5.2, pdf 43 -> AISC 341-22 Table A3.2 (Ry)",
               "beam_flexure": "AISC 342-22 Table C5.5, pdf 113-114, row 'RBS moment connection in conformance with ANSI/AISC 358'",
               "column_flexure": "AISC 342-22 Table C3.6, printed p. 46 (pdf 78), 'Columns and braces in compression, highly ductile'"}[gid]
        g["source"] = "MOCK (values from the Ex22 corpus-read example) -- " + src
        out[gid] = g
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="snl collect")
    ap.add_argument("job")
    ap.add_argument("--out", default=OUT_NAME, help="file name written into the job folder (default %s)" % OUT_NAME)
    add_agent_args(ap)
    a = ap.parse_args(argv)
    return cmd(a)


def add_agent_args(ap) -> None:
    ap.add_argument("--transcription", help="AGENT TRANSCRIPTION: a JSON file of {group: {field: {value, quote}}} used instead of "
                                            "any model call; every value still passes the quote checks and validation")
    ap.add_argument("--passages", help="a Query file manager queue out-file (queue/out/<plan_id>.json) answering the lookups "
                                       "instead of the standards server (RAG_API_URL)")
    ap.add_argument("--print-plan", metavar="PLAN_ID", help="write this building's lookups as one Query file manager plan "
                                                             "(collect_plan.json) and an empty transcription template, then stop")


def cmd(a) -> int:
    if getattr(a, "print_plan", None):
        facts = gather(a.job)
        for name, obj in (("collect_plan.json", plan_for(facts, a.print_plan)),
                          ("collect_transcription_template.json", transcription_template(facts))):
            json.dump(obj, open(os.path.join(a.job, name), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
            print(">> " + os.path.join(os.path.abspath(a.job), name))
        return 0
    r = run(a.job, out_name=a.out, emit=Emitter(), transcription=getattr(a, "transcription", None),
            passages=getattr(a, "passages", None))
    return 0 if r["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
