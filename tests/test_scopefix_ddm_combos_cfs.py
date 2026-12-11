"""Scope fix, area ddm (2026-12): B13 combination set, B27 CFS wall-path refusal, B28 engine path.

B13 grounding (plan nlfix-ddm-001): ASCE 7-22 2.3.1 combination 3a carries 1.6Lr or 1.0S or 1.6R (q1); 12.8.4.2.2 item 2
displaces the centre of mass each way (q3x); 12.4.3.2 substitutes Ecl for Emh where the material standard requires
capacity-limited design (q5); AISC 341-22 F1.4a OCBF V-beams (q6). No OpenSees model is built here.
"""
import json, os, sys
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


class _Case(tuple):
    """Stand-in for static_model.Case: the legacy 6-tuple plus attributes."""
    def __new__(cls, label, fD, fL, fLr, lat, col_only=False, **attrs):
        o = tuple.__new__(cls, (label, fD, fL, fLr, lat, col_only))
        o.__dict__.update(dict(kind="gravity", applies=None, uplift=None, ecl=None))
        o.__dict__.update(attrs)
        return o


def _hr_like_cases():
    lat = {1: (10.0, 0.0, 5.0)}
    C = _Case
    cs = [C("1.4D", 1.4, 0.0, 0.0, {}),
          C("1.2D+1.6L+0.5Lr", 1.2, 1.6, 0.5, {}),
          C("1.2D+1.6L+0.5R", 1.2, 1.6, 0.5, {}),
          C("1.2D+1.6Lr+0.5L", 1.2, 0.5, 1.6, {}),
          C("1.2D+1.0S+0.5L", 1.2, 0.5, 1.0, {}),
          C("1.2D+1.6R+0.5L", 1.2, 0.5, 1.6, {}),                     # 2.3.1 3a rain branch -- was dropped
          C("1.2D+1.0WX++0.5L+0.5Lr", 1.2, 0.5, 0.5, lat, kind="wind"),
          C("0.9D+1.0WX+ (roof uplift)", 0.9, 0.0, 0.0, lat, kind="wind", uplift=("X", 1))]
    for sgn in "+-":
        for t in "+-":
            for d in "XY":
                cs.append(C("(1.2+0.2SDS)D+rhoE%s%st%s/0.3%s++0.5L" % (d, sgn, t, "Y" if d == "X" else "X"), 1.4, 0.5, 0.0, lat, kind="seismic"))
    cs.append(C("(1.2+0.2SDS)D+Om0*EX++0.5L [col]", 1.4, 0.5, 0.0, lat, True, kind="omega0", applies={"col"}))
    cs.append(C("(1.2+0.2SDS)D+Ecl[X+Y+](a)+0.5L [capacity-limited, AISC 341-22 F2.3]", 1.4, 0.5, 0.0, {}, True, kind="ecl"))
    cs.append(C("(1.2+0.2SDS)D+E[OCBF V-beam X+Y+]+0.5L [AISC 341-22 F1.4a(a), beams]", 1.4, 0.5, 0.0, {}, True, kind="ecl_ocbf"))
    return cs


def test_b13_gravity_set_keeps_every_roof_branch():
    from steltic_ddm import loads
    kept = [c[0] for c in loads.prune(_hr_like_cases())]
    for lab in ("1.4D", "1.2D+1.6L+0.5Lr", "1.2D+1.6L+0.5R", "1.2D+1.6Lr+0.5L", "1.2D+1.0S+0.5L", "1.2D+1.6R+0.5L"):
        assert lab in kept, lab
    assert "1.2D+1.0WX++0.5L+0.5Lr" in kept and "0.9D+1.0WX+ (roof uplift)" in kept


def test_b13_both_torsion_signs_by_default():
    from steltic_ddm import loads
    assert loads.TORSION_DEFAULT == "both"
    seis = [c[0] for c in loads.prune(_hr_like_cases()) if "rhoE" in c[0]]
    assert len(seis) == 8 and sum("t-" in s for s in seis) == 4
    plus = [c[0] for c in loads.prune(_hr_like_cases(), torsion="plus") if "rhoE" in c[0]]
    assert len(plus) == 4 and all("t+" in s for s in plus)
    assert "12.8.4.2.2" in loads.torsion_note("both") and "NOT analysed" in loads.torsion_note("plus")


def test_b13_capacity_limited_cases_never_swept_and_listed_with_reason():
    from steltic_ddm import loads
    cases = _hr_like_cases()
    for om0 in (False, True):
        for pol in ("default", "all"):
            kept = loads.prune(cases, policy=pol, include_om0=om0)
            assert not any(loads.is_capacity_limited(c) for c in kept), (om0, pol)
    with_om0 = [c[0] for c in loads.prune(cases, include_om0=True)]
    assert "(1.2+0.2SDS)D+Om0*EX++0.5L [col]" in with_om0             # Omega0 cases stay available as the supplement
    assert "(1.2+0.2SDS)D+Om0*EX++0.5L [col]" not in [c[0] for c in loads.prune(cases)]
    ex = loads.excluded_cases(cases, include_om0=True)
    assert len(ex) == 2 and all("12.4.3.2" in x["reason"] for x in ex)
    assert loads.excluded_cases(cases, include_om0=False) == []
    # plain tuples (no Case.kind) are recognised by their label
    assert loads.is_capacity_limited(("(0.9-0.2SDS)D+Ecl[X-Y+] [capacity-limited]", 0.7, 0, 0, {}, True))


def test_b13_portal_labels_unchanged():
    from steltic_ddm import loads
    lat = {11: (1.0, 0.0, 0.0)}
    cases = [("1.4D", 1.4, 0, 0, {}, False), ("1.2D+1.6Lr", 1.2, 0, 1.6, {}, False), ("1.2D+1.0S_unb_L", 1.2, 0, 1.0, {}, False),
             ("1.2D+1.0W1+0.5Lr", 1.2, 0, 0.5, lat, False), ("0.9D+1.0W1", 0.9, 0, 0, lat, False),
             ("(1.2+0.2SDS)D+E", 1.3, 0, 0, lat, False)]
    assert [c[0] for c in loads.prune(cases)] == [c[0] for c in cases]


# ------------------------------------------------------------------------------------------------------- B27 CFS wall path
def _job(tmp_path, pkg, where="design"):
    d = tmp_path / "job"
    (d / "design").mkdir(parents=True)
    tgt = d / where / "calc_package_cfs.json" if where else d / "calc_package_cfs.json"
    tgt.write_text(json.dumps(pkg))
    return str(d)


def test_b27_wall_package_refused_portal_accepted(tmp_path):
    from steltic_ddm import cli
    wall = _job(tmp_path, dict(building="w", wall_lines=[], studs=[], holddowns=[]))
    why = cli.cfs_package_refusal(wall)
    assert why and "wall-path" in why and "wall_lines" in why
    portal = _job(tmp_path / "p", dict(building="p", kind="cfs_portal", structure_kind="portal"))
    assert cli.cfs_package_refusal(portal) is None
    root = _job(tmp_path / "r", dict(building="w", structure_kind="wall"), where=None)
    assert "wall-path" in cli.cfs_package_refusal(root)
    hr = tmp_path / "hr"; hr.mkdir()
    assert cli.cfs_package_refusal(str(hr)) is None
    assert cli.cfs_package_refusal(str(hr), {"structure_kind": "wall"})
    assert cli.cfs_package_refusal(str(hr), {"heights": [144.0]}) is None


def test_b27_run_exits_not_evaluated_before_ingest(tmp_path, capsys):
    """No model_opensees.py at all: the refusal comes first, in the 'DDM NOT EVALUATED -- reason' form snl parses."""
    from steltic_ddm import cli
    import snl.cli as SC
    wall = _job(tmp_path, dict(building="w", wall_lines=[], studs=[]))
    with pytest.raises(SystemExit) as e:
        cli.main(["run", wall, "--no-block"])
    msg = str(e.value.code)
    assert msg.startswith("DDM NOT EVALUATED -- ") and "stud-wall" in msg
    assert SC._NOT_EVALUATED_RX.search(msg)


# ------------------------------------------------------------------------------------------------------- B28 engine path
def test_b28_no_hardcoded_engine_paths(monkeypatch, tmp_path):
    from steltic_ddm import portal_adapter as PA
    src = open(PA.__file__, encoding="utf-8").read()
    assert "/home/box" not in src
    monkeypatch.setenv("STELTIC_ENGINE_DIR", str(tmp_path / "nowhere"))
    with pytest.raises(PA.EngineNotFound, match="not a folder"):
        PA.ensure_engine()
    empty = tmp_path / "empty_engine"; empty.mkdir()
    monkeypatch.setenv("STELTIC_ENGINE_DIR", str(empty))
    monkeypatch.setitem(sys.modules, "cfs_frame", None)                 # not importable
    with pytest.raises(PA.EngineNotFound, match="cfs_frame"):
        PA.ensure_engine()
    monkeypatch.delenv("STELTIC_ENGINE_DIR")
    with pytest.raises(PA.EngineNotFound, match="not set"):
        PA.ensure_engine()
