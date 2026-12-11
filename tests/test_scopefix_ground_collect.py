"""Scope fix, area `ground` (2026-12): snl collect -- B31 brace plan, B32 MOCK never verified, B33 the job's
retrieval_log.md is appended to, B34 a passage is used only when its returned id equals the request, B35 (Collect
side) the non-gating nsp group. (The agent-transcription input this branch first added was removed at integration:
the user declined B37 / the Collect adapter.)

Every passage below is SYNTHETIC (invented cells and numbers, not specification text); no network, no model: the
standards server is a monkeypatched rag.search and the model a scripted double of collect.transcribe whose answers
go through the same collect.check_field as a model's.
"""
import io
import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from snl import collect, rag   # noqa: E402

EX22 = os.path.join(ROOT, "examples", "Ex22_SMF")


def _job(tmp_path):
    job = tmp_path / "Ex22"
    shutil.copytree(EX22, job)
    (job / "pushover" / "hinge_params_used.json").unlink()
    return str(job)


def _events(buf):
    return [json.loads(l) for l in buf.getvalue().splitlines() if l.startswith("{")]


# ---------------------------------------------------------------- B31
def test_brace_plan_reads_table_c34_and_a32_not_the_column_table():
    plan = collect.PLAN["brace_axial"]
    assert ("A342", "exact_table", "C3.4", 2) in plan and ("A341", "exact_table", "A3.2", 1) in plan
    assert not any(q == "C3.6" for _d, _h, q, _n in plan)
    # every lookup Collect makes is an exact id (B34 can then check the id it gets back)
    assert all(h in collect._EXACT for g in collect.PLAN.values() for _d, h, _q, _n in g)


# ---------------------------------------------------------------- B34
@pytest.mark.parametrize("hit, why", [
    ({"id": "spec-tbl:ASCE_41_23:standard:7-4:119:2", "section": "7.4.1.3.2"}, ""),
    ({"id": "spec-tbl:ASCE_41_23:standard:17-4:282:3", "section": "17.1.2"}, "returned table 17-4, not 7-4"),
    ({"doc": "ASCE_41_23", "table_id": "7-4", "section_id": "7.4.1.3.2"}, ""),
    ({"doc": "ASCE7", "table_id": "7-4"}, "from ASCE7"),
    ({"source": "", "section": "7-4"}, "an unnamed document"),
    ({"id": "spec-tbl:ASCE_41_23:commentary:7-4:300:1"}, "commentary"),
    ({"source": "ASCE_41_23", "section": ""}, "carries no table id"),
    ({"source": "engineering_standards_ASCE_41_23", "section": "7-4"}, ""),     # an older server: only `section`
])
def test_a_passage_is_used_only_when_its_returned_id_is_the_one_requested(hit, why):
    got = collect.passage_matches(dict(hit, text="x"), "ASCE41", "exact_table", "7-4")
    assert (got == "") if not why else (why in got), got


def test_equation_and_section_ids_are_checked_by_their_own_kind():
    eq = {"id": "spec-eq:ASCE_41_23:standard:7-30:123", "section": "7.4.3.3.2"}
    assert collect.passage_matches(eq, "ASCE41", "exact_equation", "7-30") == ""
    assert "not 7-3" in collect.passage_matches(eq, "ASCE41", "exact_equation", "7-3")
    sec = {"id": "spec:ASCE_41_23:standard:2.3.1:68"}
    assert collect.passage_matches(sec, "ASCE41", "exact_section", "2.3.1") == ""
    assert collect.passage_matches(sec, "ASCE41", "exact_section", "2.3.1.1") != ""
    assert collect._nid("Table C3.4") == "C3.4" and collect._nid("Eq. (7-30)") == "7-30"


def test_prefetch_keeps_matching_passages_and_records_the_rest_as_not_found():
    def search(args, raw=True):
        q = args["query"]
        if q == "A3.2":       # the ladder ended on a neighbouring table
            return {"via": "fts-navigate", "results": [{"source": "AISC_341_22", "table_id": "A3.3", "text": "decoy", "page": 1}]}
        return {"via": "exact_table", "results": [{"source": rag.STEMS[args["document"]], "table_id": q, "section_id": q,
                                                   "text": "cell " + q, "page": 7}]}
    rec = []
    out = collect.prefetch({"needed": ["material", "column_flexure"], "moment_frame": True}, search, rec)
    assert [p["how"] for p in out["material"]] == ["exact_table A5.2"]
    assert [r for r in rec if r["query"] == "A3.2" and not r["found"] and "returned table A3.3, not A3.2" in r["refused"][0]["why"]]
    assert len(out["column_flexure"]) == 2


# ---------------------------------------------------------------- synthetic standards server + scripted model
def _hit(doc, kind, ident, text, page="9", part="standard"):
    pre = {"table": "spec-tbl", "eq": "spec-eq", "section": "spec"}[kind]
    return {"text": text, "source": doc, "section": ident, "title": "SYNTHETIC " + ident, "page": page, "score": 10,
            "authoritative": True, "id": "%s:%s:%s:%s:%s" % (pre, doc, part, ident, int(page) + 30), "part": part,
            "section_id": ident if kind == "section" else "X.1", "eq_id": ident if kind == "eq" else "",
            "table_id": ident if kind == "table" else ""}


ROW_A32 = "| SYNTHETIC A992 row | 1.2 | 1.1 |"
ROW_BEAM = "| SYNTHETIC RBS row | X 2 <= 0.08 | 0.09 | 0.35 | 0.5 a | 0.75 b | b |"
FN_BEAM = "X_2 = 0.4 (h/tw)^-0.5 (bf/2tf)^-0.7 (Lb/ry)^-0.5 (L/d)^0.8"
ROW_COL = "| SYNTHETIC line 1 | a = 0.6 (h/tw)^-0.9 (L/ry)^-0.5 (1 - PG/Pye)^2 <= 0.08 | b = 9 (h/tw)^-0.8 (L/ry)^-0.5 (1 - PG/Pye)^3 <= 0.09 | c = 0.3 - 0.3 PG/Pye | 0.5 a | 0.75 b | b |"
TAB_CM = "| SYNTHETIC Cm | 1 to 2 | 3+ |\n| steel MF | 1.0 | 0.85 |\n| steel CBF | 1.0 | 0.95 |\n| steel EBF | 1.0 | 0.75 |\n| other | 1.0 | 1.0 |"
EQ_C1 = "SYNTHETIC where a = 140 for Site Class A or B; 95 for Site Class C; 65 for Site Class D, E or F"


def _hits(decoy=False, nsp=False):
    h = {("exact_table", "A3.2"): [_hit("AISC_341_22", "table", "A3.2", ROW_A32, "6")]
                                  + ([_hit("AISC_341_22", "table", "A3.3", "| DECOY | 1.7 |", "7")] if decoy else []),
         ("exact_table", "A5.2"): [],
         ("exact_table", "C5.5"): [_hit("AISC_342_22", "table", "C5.5", ROW_BEAM + "\n" + FN_BEAM, "83")],
         ("exact_table", "C3.6"): [_hit("AISC_342_22", "table", "C3.6", ROW_COL, "47")],
         ("exact_section", "C3.4a"): [_hit("AISC_342_22", "section", "C3.4a", "SYNTHETIC prose", "34")]}
    if nsp:
        h[("exact_table", "7-4")] = [_hit("ASCE_41_23", "table", "17-4", "| DECOY 17-4 | 0.5 |", "235"), _hit("ASCE_41_23", "table", "7-4", TAB_CM, "72")]
        h[("exact_equation", "7-30")] = [_hit("ASCE_41_23", "eq", "7-30", EQ_C1, "76")]
    return h


def _q(v, quote):
    return {"value": v, "quote": quote}


ANSWERS = {"material": {"Ry_expected": _q(1.1, ROW_A32)},
           "beam_flexure": {"a_expr": _q("0.4*(h/tw)**-0.5*(bf/(2*tf))**-0.7*(Lb/ry)**-0.5*(L/d)**0.8", FN_BEAM),
                            "a_max": _q(0.08, "X 2 <= 0.08"), "b_abs": _q(0.09, "0.09"), "c_residual": _q(0.35, "0.35"),
                            "IO_frac_of_a": _q(0.5, "0.5 a"), "LS_frac_of_b": _q(0.75, "0.75 b"), "CP_frac_of_b": _q(1.0, "b")},
           "column_flexure": {"rows.highly_ductile." + k: v for k, v in {
               "a_expr": _q("0.6*(h/tw)**-0.9*(L/ry)**-0.5*(1-PG/Pye)**2", "a = 0.6 (h/tw)^-0.9 (L/ry)^-0.5 (1 - PG/Pye)^2 <= 0.08"),
               "a_max": _q(0.08, "<= 0.08"),
               "b_expr": _q("9*(h/tw)**-0.8*(L/ry)**-0.5*(1-PG/Pye)**3", "b = 9 (h/tw)^-0.8 (L/ry)^-0.5 (1 - PG/Pye)^3 <= 0.09"),
               "b_max": _q(0.09, "<= 0.09"), "c_expr": _q("0.3-0.3*PG/Pye", "c = 0.3 - 0.3 PG/Pye"),
               "IO_frac_of_a": _q(0.5, "0.5 a"), "LS_frac_of_b": _q(0.75, "0.75 b"), "CP_frac_of_b": _q(1.0, "b")}.items()}}
CONN = {"model": "scripted-test-model", "mock": False}


@pytest.fixture
def offline(monkeypatch):
    """A synthetic standards server (rag.search) and a scripted model (collect.transcribe) -- call offline(...)."""
    rag._status_cache = None
    monkeypatch.setattr(collect, "DECODERS", {})               # the synthetic cells are not the converter's layout

    def setup(decoy=False, with_nsp=False, **over):
        hits = _hits(decoy, with_nsp)
        answers = dict(ANSWERS, **over)

        def search(query, document="ASCE7", top_k=5, clause="", chapter="", timeout=60.0, qtype="", want_commentary=False, neighbors=None):
            res = list(hits.get((qtype, query), []))[:top_k]
            return {"ok": True, "results": res, "collection": document, "via": qtype, "note": "" if res else "not found", "ms": 0}

        def transcribe(gid, facts, passages, conn, em, trace):
            variant, _row = collect.row_for(gid, facts)
            fields = collect.FIELDS[variant]
            if not passages:
                return {}, {f: "no passage" for f, _w, _k in fields if f not in collect.OPTIONAL_FIELDS}
            pn = collect._norm("\n".join(p["text"] for p in passages))
            got, probs = {}, {}
            for f, _w, kind in fields:
                a = (answers.get(gid) or {}).get(f)
                if a is None:
                    if f not in collect.OPTIONAL_FIELDS:
                        probs[f] = "not read"
                    continue
                why = collect.check_field(kind, a["value"], a["quote"], pn)
                if why:
                    probs[f] = why
                else:
                    got[f] = a["value"]
                    got.setdefault("_quotes", {})[f] = a["quote"]
            return got, probs

        monkeypatch.setattr(collect.rag, "configured", lambda: True)
        monkeypatch.setattr(collect.rag, "status", lambda force=False: {})
        monkeypatch.setattr(collect.rag, "corpus_map", lambda st: {"known": False})
        monkeypatch.setattr(collect.rag, "describe_corpus", lambda cm: "synthetic")
        monkeypatch.setattr(collect.rag, "search", search)
        monkeypatch.setattr(collect, "transcribe", transcribe)
    return setup


def test_retrieval_log_is_appended_and_refused_passages_are_recorded(tmp_path, offline):
    offline(decoy=True)
    job = _job(tmp_path)
    open(os.path.join(job, "retrieval_log.md"), "w", encoding="utf-8").write("# analyst log\n- ANALYST PLAN LINE\n")
    r = collect.run(job, emit=collect.Emitter(io.StringIO()), conn=CONN)
    assert r["ok"] and r["verified"] and r["missing"] == [], r
    d = json.load(open(r["path"], encoding="utf-8"))
    assert os.path.basename(r["path"]) == collect.OUT_NAME and d["verified"] is True
    assert d["material"]["Ry_expected"] == 1.1 and d["beam_flexure"]["b_abs"] == 0.09
    # B33: the analyst's own log is kept, Collect's section appended
    log = open(os.path.join(job, "retrieval_log.md"), encoding="utf-8").read()
    assert log.startswith("# analyst log\n- ANALYST PLAN LINE") and "snl collect" in log and "NOT FOUND exact_table `A5.2`" in log
    # B34: the decoy table A3.3 returned for A3.2 is recorded, not used
    ev = json.load(open(os.path.join(job, collect.EVIDENCE_NAME), encoding="utf-8"))
    assert ev["model"] == "scripted-test-model" and "transcription" not in ev
    assert any(nf["query"] == "A3.2" and nf["found"] and "A3.3" in nf["refused"][0]["returned"] for nf in ev["not_found"])
    assert any(nf["query"] == "A5.2" and not nf["found"] for nf in ev["not_found"])


def test_a_value_whose_quote_is_only_in_a_refused_passage_is_rejected(tmp_path, offline):
    offline(decoy=True, material={"Ry_expected": _q(1.7, "| DECOY | 1.7 |")})
    job = _job(tmp_path)
    r = collect.run(job, emit=collect.Emitter(io.StringIO()), conn=CONN)
    assert not r["ok"] and r["missing"] == ["material"]
    assert os.path.basename(r["path"]) == collect.PARTIAL_NAME and not os.path.exists(os.path.join(job, collect.OUT_NAME))
    ev = json.load(open(os.path.join(job, collect.EVIDENCE_NAME), encoding="utf-8"))
    assert any("the quote does not occur in the passages" in p for p in ev["problems"]["material"])


def test_the_agent_transcription_input_is_not_offered():
    """Integration (user declined B37 / the Collect adapter): no --transcription / --passages / --print-plan."""
    from snl import cli
    for flag in ("--transcription", "--passages", "--print-plan"):
        with pytest.raises(SystemExit):
            cli.main(["collect", "JOB", flag, "x"])
    for name in ("load_transcription", "transcribe_supplied", "queue_backend", "plan_for", "transcription_template", "add_agent_args"):
        assert not hasattr(collect, name), name


# ---------------------------------------------------------------- B35, Collect side: the nsp group (never gating)
NSP_GOOD = {"C1_site_factor_a.A": _q(140, "a = 140 for Site Class A or B"), "C1_site_factor_a.B": _q(140, "a = 140 for Site Class A or B"),
            "C1_site_factor_a.C": _q(95, "95 for Site Class C"), "C1_site_factor_a.D": _q(65, "65 for Site Class D, E or F"),
            "C1_site_factor_a.E": _q(65, "65 for Site Class D, E or F"), "C1_site_factor_a.F": _q(65, "65 for Site Class D, E or F"),
            "Cm_1_2_stories": _q(1.0, "| steel MF | 1.0 |"), "Cm_steel_MF_3plus_stories": _q(0.85, "| steel MF | 1.0 | 0.85 |"),
            "Cm_steel_CBF_3plus_stories": _q(0.95, "| steel CBF | 1.0 | 0.95 |"), "Cm_steel_EBF_3plus_stories": _q(0.75, "| steel EBF | 1.0 | 0.75 |"),
            "Cm_other_3plus_stories": _q(1.0, "| other | 1.0 | 1.0 |")}


def test_nsp_group_is_collected_with_quotes_when_it_reads_cleanly(tmp_path, offline):
    offline(with_nsp=True, nsp=NSP_GOOD)
    job = _job(tmp_path)
    r = collect.run(job, emit=collect.Emitter(io.StringIO()), conn=CONN)
    assert r["ok"], r
    d = json.load(open(r["path"], encoding="utf-8"))
    n = d["nsp"]
    assert n["C1_site_factor_a"] == {"A": 140, "B": 140, "C": 95, "D": 65, "E": 65, "F": 65}
    assert n["Cm_steel_MF_3plus_stories"] == 0.85 and n["Cm_steel_EBF_3plus_stories"] == 0.75 and n["quotes"]
    assert "Table 7-4" in n["source"] and "p." in n["source"]
    assert "hazard_levels.BSE-2N" in n["unverified"] and "C1_site_factor_a.D" not in n["unverified"]   # not read -> named
    ev = json.load(open(os.path.join(job, collect.EVIDENCE_NAME), encoding="utf-8"))
    assert ev["extended"]["nsp"]["collected"] is True
    assert any(nf["query"] == "7-4" and "17-4" in nf["refused"][0]["returned"] for nf in ev["not_found"])   # B34 on the real trap
    # the engine reads the collected keys
    from pushover import postprocess as PP
    import types
    assert PP._cm(types.SimpleNamespace(system="SMF"), d, 5, 0.8)[0] == 0.85


def test_an_nsp_group_that_fails_keeps_the_template_and_does_not_close_the_gate(tmp_path, offline):
    bad = dict(NSP_GOOD, Cm_steel_MF_3plus_stories=_q(0.9, "| steel MF | 1.0 | 0.85 |"))      # 0.9 is not in the quote
    offline(with_nsp=True, nsp=bad)
    job = _job(tmp_path)
    r = collect.run(job, emit=collect.Emitter(io.StringIO()), conn=CONN)
    assert r["ok"] and r["verified"] and os.path.basename(r["path"]) == collect.OUT_NAME
    d = json.load(open(r["path"], encoding="utf-8"))
    tpl = json.load(open(os.path.join(ROOT, "pushover", "hinge_params.json"), encoding="utf-8"))
    assert d["nsp"] == tpl["nsp"]
    ev = json.load(open(os.path.join(job, collect.EVIDENCE_NAME), encoding="utf-8"))
    assert ev["extended"]["nsp"]["collected"] is False and any("not in the quote" in p for p in ev["extended"]["nsp"]["problems"])
    assert any("Extended groups" in l and "NOT collected" in l for l in d["_README"])
