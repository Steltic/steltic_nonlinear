"""Scope fix 2026-12, C1-14 (16.3.2 names L, not the roof live load Lr) and C1-15 (D / QD = dead load, not the seismic
weight: the HR seismic-weight-only partition allowance is removed). Synthetic one-storey package of the model-a tests."""
import json, os, sys
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
from test_scopefix_model_a_gravity import _pkg, _prm  # noqa: E402

AREA = 720.0 * 300.0 / 144.0          # ft2, the one roof level
WD = 386.4                            # kip, recorded seismic weight (mass 1.0 x g)


def _ch16(**g):
    ch = json.load(open(os.path.join(ROOT, "nlrha", "ch16_params.json"), encoding="utf-8"))
    ch["gravity"].update(g)
    return ch


def test_ch16_roof_live_excluded_by_default(tmp_path):
    from nlrha import model as MD
    pkg = _pkg(tmp_path, cfg="cfg = dict(L_floor=50.0, Lr=20.0)\n")
    _, tab, split = MD.ch16_gravity(pkg, _ch16())
    assert tab[0]["Lexp_roof_kip"] == 0.0 and tab[0]["QG_kip"] == pytest.approx(WD, abs=0.1)
    assert "not included" in split["basis"]["roof_live_in_L"]
    _, tab2, split2 = MD.ch16_gravity(pkg, _ch16(include_roof_live=True))
    assert tab2[0]["Lexp_roof_kip"] == pytest.approx(0.5 * 0.4 * 20.0 * AREA / 1000.0, abs=0.1)
    assert "INCLUDED" in split2["basis"]["roof_live_in_L"]


def test_ch16_occupiable_roof_is_L(tmp_path):
    from nlrha import model as MD
    pkg = _pkg(tmp_path, cfg="cfg = dict(L_floor=50.0, Lr=20.0, occupied_roof_levels=[1], Lr_by_level={1: 100.0})\n")
    _, tab, split = MD.ch16_gravity(pkg, _ch16())
    assert tab[0]["level"] == 1 and "occupiable" in split["basis"]["roof_live_in_L"]
    assert tab[0]["Lexp_roof_kip"] == pytest.approx(0.5 * 0.4 * 100.0 * AREA / 1000.0, abs=0.2)
    pkg2 = _pkg(tmp_path / "heavy", cfg="cfg = dict(L_floor=50.0, Lr=20.0, occupied_roof_levels=[1], Lr_by_level={1: 125.0})\n")
    _, tab2, _ = MD.ch16_gravity(pkg2, _ch16())
    assert tab2[0]["Lexp_roof_kip"] == pytest.approx(0.5 * 0.8 * 125.0 * AREA / 1000.0, abs=0.2)     # > 100 psf: 80 %


def test_dead_load_removes_the_partition_allowance(tmp_path):
    from nlrha import model as MD
    from pushover import nonlinear_model as NM
    pkg = _pkg(tmp_path, cfg="cfg = dict(L_floor=50.0, Lr=20.0, seismic_mass_only={1: 10.0, 2: 10.0})\n")
    part = 10.0 * AREA / 1000.0
    _, tab, split = MD.ch16_gravity(pkg, _ch16())
    assert tab[0]["D_kip"] == pytest.approx(WD - part, abs=0.1)
    assert "partition" in split["basis"]["dead_load"]["text"]
    _, tab0, _ = MD.ch16_gravity(pkg, _ch16(dead_load_basis="seismic_weight"))
    assert tab0[0]["D_kip"] == pytest.approx(WD, abs=0.1)
    prm = _prm()
    _, t = NM.gravity_loads(pkg, prm, verbose=False)
    assert t[0]["WD_kip"] == pytest.approx(WD - part, abs=0.1)
    assert "QD = dead load of the level (C1-15)" in prm["gravity_for_pushover"]["expr_used"]
    assert "QD = recorded seismic weight" not in prm["gravity_for_pushover"]["expr_used"]
    _, t0 = NM.gravity_loads(pkg, _prm(dead_load_basis="seismic_weight"), verbose=False)
    assert t0[0]["WD_kip"] == pytest.approx(WD, abs=0.1)


def test_dead_load_open_items_for_storage_and_heavy_snow(tmp_path):
    from nlrha import gravity as GR
    info = dict(seismic_mass_only={}, seismic_weight_kip={"all": 5.0}, storage_in_W=True, snow=60.0, snow_by_level={})
    adj = GR.dead_load_adjustment(info, dict(k=1, area_ft2=1000.0))
    assert adj["remove_kip"] == 0.0 and len(adj["open_items"]) == 2 and any("kept" in p for p in adj["parts"])
