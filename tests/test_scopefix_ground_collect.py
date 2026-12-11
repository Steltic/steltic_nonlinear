"""Scope fix, area `ground` (2026-12): snl collect -- B31 brace plan, B32 MOCK never verified, B33 the job's
retrieval_log.md is appended to, B34 a passage is used only when its returned id equals the request, and the
AGENT TRANSCRIPTION input (no model call, same quote checks and validation).

Every passage below is SYNTHETIC (invented cells and numbers, not specification text); no network, no model.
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


# ---------------------------------------------------------------- synthetic QFM out-file + agent transcription
def _hit(doc, kind, ident, text, page="9", part="standard"):
    pre = {"table": "spec-tbl", "eq": "spec-eq", "section": "spec"}[kind]
    return {"found": True, "kind": kind, "doc": doc, "part": part, "pdf_page": int(page) + 30, "printed_label": page,
            "section_id": ident if kind == "section" else "X.1", "table_id": ident if kind == "table" else None,
            "eq_id": None, "id": "%s:%s:%s:%s:%s" % (pre, doc, part, ident, int(page) + 30), "title": "SYNTHETIC " + ident,
            "text": text, "neighbors": []}


ROW_A32 = "| SYNTHETIC A992 row | 1.2 | 1.1 |"
ROW_BEAM = "| SYNTHETIC RBS row | X 2 <= 0.08 | 0.09 | 0.35 | 0.5 a | 0.75 b | b |"
FN_BEAM = "X_2 = 0.4 (h/tw)^-0.5 (bf/2tf)^-0.7 (Lb/ry)^-0.5 (L/d)^0.8"
ROW_COL = "| SYNTHETIC line 1 | a = 0.6 (h/tw)^-0.9 (L/ry)^-0.5 (1 - PG/Pye)^2 <= 0.08 | b = 9 (h/tw)^-0.8 (L/ry)^-0.5 (1 - PG/Pye)^3 <= 0.09 | c = 0.3 - 0.3 PG/Pye | 0.5 a | 0.75 b | b |"


TAB_CM = "| SYNTHETIC Cm | 1 to 2 | 3+ |\n| steel MF | 1.0 | 0.85 |\n| steel CBF | 1.0 | 0.95 |\n| steel EBF | 1.0 | 0.75 |\n| other | 1.0 | 1.0 |"
EQ_C1 = "SYNTHETIC where a = 140 for Site Class A or B; 95 for Site Class C; 65 for Site Class D, E or F"


def _outfile(tmp_path, decoy=False, nsp=False):
    res = [
        {"qid": "q1", "type": "exact_table", "query": "A3.2", "found": True,
         "hits": [_hit("AISC_341_22", "table", "A3.2", ROW_A32, "6")]
                 + ([_hit("AISC_341_22", "table", "A3.3", "| DECOY | 1.7 |", "7")] if decoy else [])},
        {"qid": "q2", "type": "exact_table", "query": "A5.2", "found": False, "hits": []},
        {"qid": "q3", "type": "exact_table", "query": "C5.5", "found": True,
         "hits": [_hit("AISC_342_22", "table", "C5.5", ROW_BEAM + "\n" + FN_BEAM, "83")]},
        {"qid": "q4", "type": "exact_table", "query": "C3.6", "found": True, "hits": [_hit("AISC_342_22", "table", "C3.6", ROW_COL, "47")]},
        {"qid": "q5", "type": "exact_section", "query": "C3.4a", "found": True, "hits": [_hit("AISC_342_22", "section", "C3.4a", "SYNTHETIC prose", "34")]},
    ]
    if nsp:
        eq = _hit("ASCE_41_23", "section", "7.4.3.3.2", EQ_C1, "76")
        eq.update(id="spec-eq:ASCE_41_23:standard:7-30:123", eq_id="7-30")
        res += [{"qid": "q6", "type": "exact_table", "query": "7-4", "found": True,
                 "hits": [_hit("ASCE_41_23", "table", "17-4", "| DECOY 17-4 | 0.5 |", "235"), _hit("ASCE_41_23", "table", "7-4", TAB_CM, "72")]},
                {"qid": "q7", "type": "exact_equation", "query": "7-30", "found": True, "hits": [eq]}]
    p = tmp_path / "plan.out.json"
    p.write_text(json.dumps({"plan_id": "t-001", "complete": True, "results": res}), encoding="utf-8")
    return str(p)


def _q(v, quote):
    return {"value": v, "quote": quote}


def _transcription(tmp_path, **over):
    g = {"material": {"Ry_expected": _q(1.1, ROW_A32)},
         "beam_flexure": {"a_expr": _q("0.4*(h/tw)**-0.5*(bf/(2*tf))**-0.7*(Lb/ry)**-0.5*(L/d)**0.8", FN_BEAM),
                          "a_max": _q(0.08, "X 2 <= 0.08"), "b_abs": _q(0.09, "0.09"), "c_residual": _q(0.35, "0.35"),
                          "IO_frac_of_a": _q(0.5, "0.5 a"), "LS_frac_of_b": _q(0.75, "0.75 b"), "CP_frac_of_b": _q(1.0, "b")},
         "column_flexure": {"rows.highly_ductile." + k: v for k, v in {
             "a_expr": _q("0.6*(h/tw)**-0.9*(L/ry)**-0.5*(1-PG/Pye)**2", "a = 0.6 (h/tw)^-0.9 (L/ry)^-0.5 (1 - PG/Pye)^2 <= 0.08"),
             "a_max": _q(0.08, "<= 0.08"),
             "b_expr": _q("9*(h/tw)**-0.8*(L/ry)**-0.5*(1-PG/Pye)**3", "b = 9 (h/tw)^-0.8 (L/ry)^-0.5 (1 - PG/Pye)^3 <= 0.09"),
             "b_max": _q(0.09, "<= 0.09"), "c_expr": _q("0.3-0.3*PG/Pye", "c = 0.3 - 0.3 PG/Pye"),
             "IO_frac_of_a": _q(0.5, "0.5 a"), "LS_frac_of_b": _q(0.75, "0.75 b"), "CP_frac_of_b": _q(1.0, "b")}.items()}}
    for k, v in over.items():
        g[k] = v
    p = tmp_path / "transcription.json"
    p.write_text(json.dumps({"transcribed_by": "test agent", "groups": g}), encoding="utf-8")
    return str(p)


@pytest.fixture
def no_model_no_server(monkeypatch):
    for k in ("RAG_API_URL", "STELTIC_LLM_MODEL", "STELTIC_LLM_BASE_URL", "STELTIC_LLM_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    rag._status_cache = None

    def _no_model(*a, **k):
        raise AssertionError("the agent-transcription path must never call a model")
    monkeypatch.setattr(collect.llm, "chat_with_retry", _no_model)
    monkeypatch.setattr(collect.llm, "connection", lambda: (_ for _ in ()).throw(AssertionError("no model connection is read")))


def test_agent_transcription_writes_a_verified_file_through_the_same_checks(tmp_path, no_model_no_server):
    job = _job(tmp_path)
    open(os.path.join(job, "retrieval_log.md"), "w", encoding="utf-8").write("# agent log\n- AGENT PLAN LINE\n")
    buf = io.StringIO()
    r = collect.run(job, emit=collect.Emitter(buf), transcription=_transcription(tmp_path), passages=_outfile(tmp_path, decoy=True))
    assert r["ok"] and r["verified"] and r["missing"] == [], r
    d = json.load(open(r["path"], encoding="utf-8"))
    assert os.path.basename(r["path"]) == collect.OUT_NAME and d["verified"] is True
    assert d["material"]["Ry_expected"] == 1.1 and d["beam_flexure"]["b_abs"] == 0.09
    assert d["column_flexure"]["rows"]["highly_ductile"]["a_max"] == 0.08
    assert all("Transcribed by an agent" in d[g]["basis"] for g in ("material", "beam_flexure", "column_flexure"))
    assert all(d[g]["quotes"] for g in ("material", "beam_flexure", "column_flexure"))
    # B33: the agent's log is kept, Collect's section appended
    log = open(os.path.join(job, "retrieval_log.md"), encoding="utf-8").read()
    assert log.startswith("# agent log\n- AGENT PLAN LINE") and "snl collect" in log and "NOT FOUND exact_table `A5.2`" in log
    # B34: the decoy table A3.3 returned for A3.2 is recorded, not used
    ev = json.load(open(os.path.join(job, collect.EVIDENCE_NAME), encoding="utf-8"))
    assert ev["model"].startswith("agent transcription") and ev["transcription"]
    assert any(nf["query"] == "A3.2" and nf["found"] and "A3.3" in nf["refused"][0]["returned"] for nf in ev["not_found"])
    assert any(nf["query"] == "A5.2" and not nf["found"] for nf in ev["not_found"])


def test_an_agent_value_whose_quote_is_only_in_a_refused_passage_is_rejected(tmp_path, no_model_no_server):
    job = _job(tmp_path)
    t = _transcription(tmp_path, material={"Ry_expected": _q(1.7, "| DECOY | 1.7 |")})
    r = collect.run(job, emit=collect.Emitter(io.StringIO()), transcription=t, passages=_outfile(tmp_path, decoy=True))
    assert not r["ok"] and r["missing"] == ["material"]
    assert os.path.basename(r["path"]) == collect.PARTIAL_NAME and not os.path.exists(os.path.join(job, collect.OUT_NAME))
    ev = json.load(open(os.path.join(job, collect.EVIDENCE_NAME), encoding="utf-8"))
    assert any("the quote does not occur in the passages" in p for p in ev["problems"]["material"])


def test_an_agent_number_not_in_its_quote_is_rejected_and_a_missing_group_is_never_mocked(tmp_path, no_model_no_server):
    job = _job(tmp_path)
    t = _transcription(tmp_path, beam_flexure={"a_max": _q(0.07, "X 2 <= 0.08")})       # a remembered number
    r = collect.run(job, emit=collect.Emitter(io.StringIO()), transcription=t, passages=_outfile(tmp_path))
    assert not r["ok"] and r["missing"] == ["beam_flexure"]
    d = json.load(open(r["path"], encoding="utf-8"))
    assert d["verified"] is False and "MOCK" not in json.dumps(d["beam_flexure"])
    ev = json.load(open(os.path.join(job, collect.EVIDENCE_NAME), encoding="utf-8"))
    assert any("a_max: the number 007 is not in the quote" in p for p in ev["problems"]["beam_flexure"])
    assert any("a_expr: not in the agent transcription" in p for p in ev["problems"]["beam_flexure"])


def test_print_plan_writes_one_qfm_plan_and_an_empty_template(tmp_path, no_model_no_server):
    from snl import cli
    job = _job(tmp_path)
    assert cli.main(["collect", job, "--print-plan", "t-plan-001"]) == 0
    plan = json.load(open(os.path.join(job, "collect_plan.json"), encoding="utf-8"))
    assert plan["plan_id"] == "t-plan-001"
    got = {(q["doc"], q["type"], q["query"]) for q in plan["queries"]}
    assert got == {("AISC_341_22", "exact_table", "A3.2"), ("AISC_342_22", "exact_table", "A5.2"), ("AISC_342_22", "exact_table", "C5.5"),
                   ("AISC_342_22", "exact_table", "C3.6"), ("AISC_342_22", "exact_section", "C3.4a"),
                   ("ASCE_41_23", "exact_table", "7-4"), ("ASCE_41_23", "exact_equation", "7-30")}     # B35 extension
    assert len({q["qid"] for q in plan["queries"]}) == len(plan["queries"])
    tpl = json.load(open(os.path.join(job, "collect_transcription_template.json"), encoding="utf-8"))
    assert set(tpl["groups"]) == {"material", "beam_flexure", "column_flexure", "nsp"}
    assert tpl["groups"]["beam_flexure"]["a_max"]["value"] is None and "RBS" in tpl["groups"]["beam_flexure"]["_row"]
    assert not os.path.exists(os.path.join(job, collect.OUT_NAME))


# ---------------------------------------------------------------- B35, Collect side: the nsp group (never gating)
NSP_GOOD = {"C1_site_factor_a.A": _q(140, "a = 140 for Site Class A or B"), "C1_site_factor_a.B": _q(140, "a = 140 for Site Class A or B"),
            "C1_site_factor_a.C": _q(95, "95 for Site Class C"), "C1_site_factor_a.D": _q(65, "65 for Site Class D, E or F"),
            "C1_site_factor_a.E": _q(65, "65 for Site Class D, E or F"), "C1_site_factor_a.F": _q(65, "65 for Site Class D, E or F"),
            "Cm_1_2_stories": _q(1.0, "| steel MF | 1.0 |"), "Cm_steel_MF_3plus_stories": _q(0.85, "| steel MF | 1.0 | 0.85 |"),
            "Cm_steel_CBF_3plus_stories": _q(0.95, "| steel CBF | 1.0 | 0.95 |"), "Cm_steel_EBF_3plus_stories": _q(0.75, "| steel EBF | 1.0 | 0.75 |"),
            "Cm_other_3plus_stories": _q(1.0, "| other | 1.0 | 1.0 |")}


def test_nsp_group_is_collected_with_quotes_when_it_reads_cleanly(tmp_path, no_model_no_server):
    job = _job(tmp_path)
    r = collect.run(job, emit=collect.Emitter(io.StringIO()), transcription=_transcription(tmp_path, nsp=NSP_GOOD),
                    passages=_outfile(tmp_path, nsp=True))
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


def test_an_nsp_group_that_fails_keeps_the_template_and_does_not_close_the_gate(tmp_path, no_model_no_server):
    job = _job(tmp_path)
    bad = dict(NSP_GOOD, Cm_steel_MF_3plus_stories=_q(0.9, "| steel MF | 1.0 | 0.85 |"))      # 0.9 is not in the quote
    r = collect.run(job, emit=collect.Emitter(io.StringIO()), transcription=_transcription(tmp_path, nsp=bad),
                    passages=_outfile(tmp_path, nsp=True))
    assert r["ok"] and r["verified"] and os.path.basename(r["path"]) == collect.OUT_NAME
    d = json.load(open(r["path"], encoding="utf-8"))
    tpl = json.load(open(os.path.join(ROOT, "pushover", "hinge_params.json"), encoding="utf-8"))
    assert d["nsp"] == tpl["nsp"]
    ev = json.load(open(os.path.join(job, collect.EVIDENCE_NAME), encoding="utf-8"))
    assert ev["extended"]["nsp"]["collected"] is False and any("not in the quote" in p for p in ev["extended"]["nsp"]["problems"])
    assert any("Extended groups" in l and "NOT collected" in l for l in d["_README"])
