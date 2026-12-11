"""Scope fix 2026-12, C1-16 / C1-17: the Table 12.12-1 row behind the 16.4.1.2 drift limit (default 'all other
structures'; opt-in four-storey row) and the documented 0.03 h_sx floor reading. No rho division."""
import copy, os, sys
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from nlrha import acceptance as AC, ch16 as C16  # noqa: E402


def _ch16():
    return copy.deepcopy(C16.load())


def test_default_row_all_other_and_no_rho():
    ch = _ch16()
    assert ch["transient_drift"]["table_12_12_1_row"] == "all_other"
    lim = AC.drift_limits(ch, 4 * 156.0, [156.0] * 4, "I_II")
    assert lim["table_12_12_1"] == pytest.approx(0.020) and lim["mean_limit"] == pytest.approx(0.040)
    assert lim["table_row"] == "all other structures" and lim["table_row_note"] is None
    assert lim["rho_division_12_12_1_1"] is False and "0.03 h_sx" in lim["tall_floor_reading"]


def test_four_story_row_opt_in():
    ch = _ch16(); ch["transient_drift"]["table_12_12_1_row"] = "four_story_partitions"
    for rc, v in (("I_II", 0.025), ("III", 0.020), ("IV", 0.015)):
        lim = AC.drift_limits(ch, 4 * 156.0, [156.0] * 4, rc)
        assert lim["table_12_12_1"] == pytest.approx(v) and lim["mean_limit"] == pytest.approx(2 * v)
        assert "USER DECISION" in lim["table_row"] and "designed for the story drifts" in lim["table_row_note"]
    lim = AC.drift_limits(ch, 5 * 156.0, [156.0] * 5, "I_II")                     # 5 storeys: default row, with a note
    assert lim["table_12_12_1"] == pytest.approx(0.020) and "> 4" in lim["table_row_note"]
    ch["transient_drift"]["table_12_12_1_row"] = "rho"
    with pytest.raises(ValueError):
        AC.drift_limits(ch, 4 * 156.0, [156.0] * 4, "I_II")


def test_tall_floor_is_003_hsx_ratio():
    ch = _ch16()
    lim = AC.drift_limits(ch, 300 * 12.0, [156.0] * 23, "I_II")                    # hn 300 ft: the floor governs
    assert lim["tall_limit"] == pytest.approx(0.03) and lim["mean_limit"] == pytest.approx(0.03)
    lim = AC.drift_limits(ch, 161 * 12.0, [156.0] * 12, "I_II")                    # Ex20-like: formula above the floor
    assert lim["tall_limit"] == pytest.approx(0.0471 - 7.14e-5 * 161) and lim["mean_limit"] == pytest.approx(0.0471 - 7.14e-5 * 161)
    assert "errata" in ch["transient_drift"]["tall_floor_note"] and "Keep 0.03 hsx" in ch["transient_drift"]["tall_floor_note"]


# --------------------------------------------------------------------------- C1-23 (same Chapter 16 rule file)
def test_c1_23_columns_critical_and_analogy_label():
    ch = _ch16()
    assert ch["force_controlled"]["action_class"]["columns"] == "critical"
    assert AC.fc_action_class(ch, "columns") == "critical" and AC.fc_phi(ch, "critical") == pytest.approx(AC.fc_phi(ch, "ordinary"))
    ch["force_controlled"]["action_class"].pop("columns")
    assert AC.fc_action_class(ch, "columns") == "critical"                         # code fallback agrees
    assert "Table A-1.7.1" in AC.fc_class_basis("SMF") and "Table A-1.7.2 (SCBF)" in AC.fc_class_basis("SCBF")
    for sy in ("OCBF", "OMF", "IMF"):
        assert "applied by analogy (no AISC 341 App. 1 table for this system)" in AC.fc_class_basis(sy)
    b = AC.fc_class_basis("SMF/OCBF")
    assert "SMF: AISC 341-22 Table A-1.7.1" in b and "OCBF: AISC 341-22 Table A-1.7.2 (SCBF) rows applied by analogy" in b
