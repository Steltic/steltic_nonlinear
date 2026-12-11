"""Scope fix 2026-12, C1 wording items: C1-18 (the 16.1.2 record), C1-25 (16.2.2 open item in the verdict)."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)


def test_ch16_records_the_further_16_1_2_relief():
    ch = json.load(open(os.path.join(ROOT, "nlrha", "ch16_params.json"), encoding="utf-8"))
    t = ch["linear_analysis"]["further_relief"]
    assert "12.12.5" in t and "150%" in t and "Ax" in t and "c1-SNL-001a q25" in t


def test_criteria_section_7_has_the_further_relief_row():
    src = open(os.path.join(ROOT, "nlrha", "design_criteria.py"), encoding="utf-8").read()
    assert "16.1.2 further relief and conditions" in src and "two thirds of the mean drifts" in src


def test_selection_16_2_2_is_an_open_item_without_a_site():
    from nlrha import report as RP
    assert "OPEN ITEM" in RP._selection_16_2_2({}) and "not checked" in RP._selection_16_2_2(None)
    t = RP._selection_16_2_2(dict(deagg=dict(M=7.0, R_km=20.0)))
    assert "disaggregation" in t and "OPEN ITEM" not in t
