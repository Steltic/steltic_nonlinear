"""Scope fix B5 (2026-12): per-section material (Fy, Ry) for the NSP, the NLRHA and the DDM (pushover.material_map).

Ry values: AISC 341-22 Table A3.2 (grounded: plan nlfix-model-b-001 q1). Fy is never tabulated: it comes from the
package's cfg['materials'] text or the parameter file.
Run: PYTHONPATH=. python -m pytest tests/test_scopefix_model_b_material.py -q
"""
import copy, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import pytest
from pushover import hinge_models as HM, material_map as MM, sections_db as SDB

# the Ex20 R13-T3d cfg['materials'] rows in the form the HR toolkit writes them (list of [element, specification])
EX20_LIKE = {"materials": [
    ["Wide-flange shapes", "ASTM A992, Fy = 50 ksi, Fu = 65 ksi"],
    ["Rectangular / square HSS", "ASTM A500 Grade C, Fy = 50 ksi, Fu = 62 ksi"],
    ["Round HSS", "ASTM A500 Grade C, Fy = 46 ksi, Fu = 62 ksi"],
    ["Plates and bars", "ASTM A572 Grade 50 (Fy = 50 ksi) up to 4 in thick; base plates over 4 in ASTM A588, designed at Fy = 42 ksi"],
    ["Built-up box columns", "ASTM A588 plate for BOX34X4, Fy = 42 ksi; ASTM A572 Grade 50 plate, Fy = 50 ksi, for BOX30X3"],
    ["Transfer-truss chords", "W14X873 top chord C2-C5 at Level 3: ASTM A913 Grade 65 (Fy = 65 ksi, Fu = 80 ksi; AISC 341-22 "
                              "Table A3.1, Ry = 1.1), designed for the overstrength load (ASCE 7-22 12.3.3.4). Truss diagonals "
                              "and the W14X873 columns ASTM A992."],
    ["High-strength bolts", "ASTM F3125 Grade A325 / A490"],
]}


def _prm(cfg=None, **mm):
    p = copy.deepcopy(HM.load_params())
    if mm:
        p["material_map"] = dict(mm)
    MM.attach(p, cfg=cfg)
    return p


def test_ry_table_grounded_rows():
    assert MM.table_Ry("A992", "shape") == 1.1
    assert MM.table_Ry("ASTM A36", "shape") == 1.5 and MM.table_Ry("A36", "plate") == 1.3
    assert MM.table_Ry("A588", "plate") == 1.1 and MM.table_Ry("A572 Gr. 50", "plate") == 1.1
    assert MM.table_Ry("A913 Grade 65", "shape") == 1.1
    assert MM.table_Ry("A500 Grade C", "hss") == 1.3 and MM.table_Ry("A500-B", "hss") == 1.4
    assert MM.table_Ry("A53 Grade B", "hss") == 1.6 and MM.table_Ry("A1085", "hss") == 1.25
    assert MM.table_Ry("A572-65", "shape") is None                     # not in Table A3.2: honest absence


def test_package_parse_labels_classes_conflicts():
    r = MM.parse_package_materials(EX20_LIKE)
    assert r["by_section"]["BOX34X4"]["grade"] == "A588" and r["by_section"]["BOX34X4"]["Fy_ksi"] == 42.0
    assert r["by_section"]["BOX30X3"]["grade"] == "A572-50" and r["by_section"]["BOX30X3"]["Fy_ksi"] == 50.0
    assert "W14X873" not in r["by_section"]                              # A913 for some members, A992 for others
    assert any(c.startswith("W14X873") and "by_tag" in c for c in r["conflicts"])
    assert r["by_class"]["W"]["grade"] == "A992" and r["by_class"]["round"]["Fy_ksi"] == 46.0
    assert "box" not in r["by_class"]                                    # two grades in the box row: no class default
    assert MM.parse_package_materials(None)["by_section"] == {}
    assert MM.parse_package_materials({"materials": "garbage"})["by_section"] == {}


def test_box_column_takes_package_grade_else_fallback():
    p = _prm(EX20_LIKE)
    h = HM.column_hinge("BOX34X4", 168.0, 500.0, p)
    assert abs(h.Fye_ksi - 42.0 * 1.1) < 1e-9                            # A588 Fy 42, Ry 1.1 (was 50 x 1.1)
    assert abs(HM.column_hinge("BOX30X3", 168.0, 500.0, p).Fye_ksi - 55.0) < 1e-9
    q = _prm(None)                                                       # nothing recorded -> previous default, disclosed
    assert abs(HM.column_hinge("BOX34X4", 168.0, 500.0, q).Fye_ksi - 55.0) < 1e-9
    assert any("FALLBACK" in w and "BOX34X4" in w for w in MM.disclosure_lines(q))


def test_by_tag_beats_label_and_class_and_is_member_specific():
    p = _prm(EX20_LIKE, by_tag={"7": {"grade": "A913 Gr 65", "Fy_ksi": 65, "source": "test"}})
    assert abs(HM.column_hinge("W14X873", 168.0, 100.0, p, tag=7).Fye_ksi - 71.5) < 1e-9
    assert abs(HM.column_hinge("W14X873", 168.0, 100.0, p, tag=8).Fye_ksi - 55.0) < 1e-9   # A992 class record
    assert abs(HM.beam_hinge("W24X94", 300.0, p, tag=7).Fye_ksi - 71.5) < 1e-9


def test_inert_without_map_or_package():
    """No material_map and no cfg: every consumer gives exactly the values it gave before B5."""
    p = _prm(None)
    mt = p["material"]
    assert HM.column_hinge("W14X90", 168.0, 100.0, p).Fye_ksi == mt["Fy_ksi"] * mt["Ry_expected"]
    assert HM.beam_hinge("W24X94", 300.0, p).Fye_ksi == mt["Fy_ksi"] * mt["Ry_expected"]
    ba = p["brace_axial"]
    assert HM.brace_spec("HSS6X6X3/8", 200.0, p).Fye_ksi == ba["Fy_ksi"] * ba["Ry_expected"]
    assert HM.brace_spec("W10X49", 200.0, p).Fye_ksi == ba["Fy_ksi"] * ba["Ry_expected"]
    assert HM.brace_spec("HSS6.625X0.280", 200.0, p).Fye_ksi == SDB.hss_material("HSS6.625X0.280")["Fye"]
    assert p.get("_material_used") == {}


def test_w_brace_takes_its_own_grade():
    p = _prm(EX20_LIKE)
    assert abs(HM.brace_spec("W10X49", 200.0, p).Fye_ksi - 55.0) < 1e-9     # A992 Ry 1.1, not brace_axial's A500 Ry 1.3


def test_map_entry_without_source_is_unverified_and_ry_override_flagged():
    p = _prm(None, by_section={"BOX34X4": {"grade": "A588", "Fy_ksi": 42, "Ry": 1.2}})
    HM.column_hinge("BOX34X4", 168.0, 500.0, p)
    assert p["verified"] is False and "material_map" in p.get("_used_unverified", {})
    assert any("differs" in w for w in MM.disclosure_lines(p))


def test_package_defaults_off():
    p = _prm(EX20_LIKE, package_defaults=False)
    assert abs(HM.column_hinge("BOX34X4", 168.0, 500.0, p).Fye_ksi - 55.0) < 1e-9


def test_nlrha_force_controlled_material_per_section():
    from nlrha import acceptance as AC
    p = _prm(EX20_LIKE)
    assert AC._material(p, "BOX34X4") == (42.0, 1.1)
    assert AC._material(p, "HSS8X8X1/2") == (50.0, 1.3)                  # rectangular HSS: A500 Gr. C, not the W values
    assert AC._material(p) == (p["material"]["Fy_ksi"], p["material"]["Ry_expected"])   # no section: unchanged


def test_ddm_nominal_fy_per_section():
    import openseespy.opensees as ops
    from steltic_ddm.model_gmnia import GMNIAModel
    from steltic_ddm.sections_fiber import FiberSectionBuilder
    g = GMNIAModel.__new__(GMNIAModel)
    g.cfg, g.Fy, g._fy_explicit = EX20_LIKE, 50.0, False
    g.material_map = {"by_tag": {"9": {"grade": "A913 Gr 65", "Fy_ksi": 65, "source": "test"}}}
    g._material_prm()
    M = lambda sec, tag: type("M", (), dict(section=sec, tag=tag))()
    assert g._member_fy(M("BOX34X4", 1)) == 42.0 and g._member_fy(M("W14X873", 9)) == 65.0
    assert g._member_fy(M("W14X873", 3)) == 50.0                          # A992 class record (nominal, no Ry)
    ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
    b = FiberSectionBuilder(ops, Fy=50.0, residual="none", mat_tag0=1000)
    b.build(1, "W14X90", "col", Fy=65.0)
    b.build(2, "BOX34X4", "col", Fy=42.0)
    keys = set(b._mat_cache)
    assert (0.0, 65.0) in keys and (0.0, 42.0) in keys
