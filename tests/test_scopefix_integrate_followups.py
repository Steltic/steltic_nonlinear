"""Scope fix 2026-12, integration follow-ups (F1, F4, F5, F7, F8, F11). Synthetic models only (a few elements).

F1  snl collect: template groups copied into a collected file do not inherit the file's top-level verified source.
F3  NLRHA marks numerics used when it builds IMK backbones (post_cap_ratio).
F4  NLRHA member subdivisions: an explicit CLI value wins over the parameter file in the record workers.
F5  DDM legacy two-way gravity loads the rigid end stubs too.
F7  NLRHA proxy strengths use the member's own material (B5 material map).
F8  The optional L2 ConcentratedPlasticity path honours the package's minor-axis end releases.
F11 snl collect FIELDS name keys the engine reads (the four component groups).
"""
import json, os, sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)


def _clean_env(monkeypatch):
    """Unset the SNL_* model overrides AND have pytest restore them afterwards (delenv of an absent variable records
    nothing, so a value a builder sets during the test would otherwise leak into later tests)."""
    for k in ("SNL_PLASTICITY", "SNL_MEMBER_NSEG"):
        monkeypatch.setenv(k, "x")
        monkeypatch.delenv(k)


# ---------------------------------------------------------------- F1
def test_f1_collected_file_flags_template_groups(tmp_path):
    from snl import collect
    from pushover import params_schema as PS, hinge_models as HM
    template = json.load(open(collect._TEMPLATE, encoding="utf-8"))
    filled = {"material": dict(template["material"], source="AISC 341-22 Table A3.2 p. 6", unverified=[])}
    out = collect._merge(template, filled, ["material"])
    out["verified"] = True
    out["source"] = "collected from the standards corpus on this PC by `snl collect` -- material: AISC 341-22 Table A3.2 p. 6"
    p = tmp_path / "collected.json"
    p.write_text(json.dumps(out), encoding="utf-8")
    prm = HM.load_params(str(p))
    unv = prm["_unverified"]
    # the procedure groups came from the template: they are named, not covered by the top-level source
    for g in ("nsp", "gravity_for_pushover", "fema_p695"):
        assert unv.get(g), (g, unv)
    assert unv.get("numerics") == ["post_cap_ratio"]                 # only the value field of numerics (B35)
    assert "material" not in unv                                      # the collected group keeps its own source
    PS.mark_used(prm, "nsp")
    assert prm["verified"] is False and "nsp" in PS.unverified_text(prm)


# ---------------------------------------------------------------- F11
_ROW_GENERIC = r"^(IO|LS|CP|a|b)(_over_thetay|_frac_of_a|_frac_of_b)$"     # params_schema.row_value's suffix forms


def test_f11_collect_fields_are_keys_the_engine_reads():
    """Every field Collect writes (four component groups) is a key the engine reads: named literally in the hinge
    builders / schema / material map, or a table-row value in one of params_schema.row_value's generic suffix forms."""
    import re
    from snl import collect
    assert set(collect.PLAN) == {"material", "beam_flexure", "column_flexure", "brace_axial"}
    src = "".join(open(os.path.join(ROOT, "pushover", f), encoding="utf-8").read()
                  for f in ("hinge_models.py", "params_schema.py", "material_map.py"))
    bad = []
    for variant, fields in collect.FIELDS.items():
        assert variant.split(":")[0] in collect.PLAN
        for f, _w, _k in fields:
            leaf = f.split(".")[-1]
            literal = re.search(r"[\"']%s[\"']" % re.escape(leaf), src)
            generic = f.startswith("rows.") and re.match(_ROW_GENERIC, leaf)
            if not (literal or generic):
                bad.append((variant, f))
    assert not bad, bad


# ---------------------------------------------------------------- F4
def _bare_frame(tmp_path):
    import test_scopefix_model_a_replay as R
    model = "\n".join(l for l in R.MODEL.splitlines() if not l.startswith(("ops.rigidLink", "ops.section", "ops.eigen", "w2", "ops.node(9,",
                                                                            "ops.node(10,", "ops.fix(9,", "ops.node(7,", "ops.node(8,")))
    return R._pkg(tmp_path, model=model), R._prm()


def test_f4_cli_member_nseg_wins_over_the_parameter_file(tmp_path, monkeypatch):
    """60c97e20: `snl run` passes `--member-nseg 1` to nlrha; the record workers reload the parameter file and
    build_nonlinear took numerics.member_nseg (template: 4) before SNL_MEMBER_NSEG, so the records ran nseg 4 while
    the main process (modes, report) used 1. Now argument > CLI/env > parameter file > default, disclosed in stats."""
    import openseespy.opensees as ops
    from pushover import hinge_models as HM, nonlinear_model as NM
    assert int(HM.load_params(None)["numerics"]["member_nseg"]) == 4
    _clean_env(monkeypatch)
    pkg, prm = _bare_frame(tmp_path)
    prm.setdefault("numerics", {})["member_nseg"] = 4
    monkeypatch.setenv("SNL_MEMBER_NSEG", "1")                       # what the parent nlrha CLI exports to its workers
    _h, st = NM.build_nonlinear(pkg, prm, {1: 10.0, 2: 10.0}, verbose=False, plasticity="imk")
    assert int(st["member_nseg"]) == 1 and st["member_nseg_source"].startswith("CLI")
    monkeypatch.delenv("SNL_MEMBER_NSEG")                            # no CLI value: the parameter file applies
    _h, st = NM.build_nonlinear(pkg, prm, {1: 10.0, 2: 10.0}, verbose=False, plasticity="imk")
    assert int(st["member_nseg"]) == 4 and st["member_nseg_source"].startswith("parameter file")
    _h, st = NM.build_nonlinear(pkg, prm, {1: 10.0, 2: 10.0}, verbose=False, plasticity="imk", member_nseg=2)
    assert int(st["member_nseg"]) == 2 and st["member_nseg_source"] == "argument"
    # a build no longer leaves its resolved settings in the environment for later builds
    assert "SNL_MEMBER_NSEG" not in os.environ and "SNL_PLASTICITY" not in os.environ
    ops.wipe()


def test_f4_nlrha_report_discloses_the_record_settings():
    from nlrha import report as RP
    html = RP.model_settings_html({"plasticity": "imk", "member_nseg": 1, "plasticity_source": "CLI / env SNL_PLASTICITY",
                                   "member_nseg_source": "CLI / env SNL_MEMBER_NSEG"})
    assert "member subdivisions 1 (CLI / env SNL_MEMBER_NSEG)" in html and "element form imk" in html
    assert RP.model_settings_html({}) == ""


# ---------------------------------------------------------------- F3
def test_f3_nlrha_build_marks_numerics_used(tmp_path, monkeypatch):
    import openseespy.opensees as ops
    from nlrha import model as MD
    _clean_env(monkeypatch)
    from pushover import params_schema as PS
    pkg, prm = _bare_frame(tmp_path)
    prm["numerics"] = {"post_cap_ratio": 0.15, "source": "TEMPLATE -- repository default"}
    prm.pop("_annotated", None); prm.pop("_used_unverified", None); PS.annotate(prm)
    assert prm["_unverified"].get("numerics") == ["post_cap_ratio"]
    prm["verified"] = True
    MD.build(pkg, prm, {"damping": {}}, {1: 10.0, 2: 10.0}, member_nseg=1, plasticity="imk")
    assert prm["verified"] is False and "numerics" in prm.get("_used_unverified", {})
    ops.wipe()


# ---------------------------------------------------------------- F5
def test_f5_ddm_legacy_gravity_loads_the_rigid_stubs():
    import openseespy.opensees as ops
    from steltic_ddm.model_gmnia import GMNIAModel
    from steltic_ddm import loads
    import test_ddm_r6 as D
    tot = {}
    for off in (False, 0.05):
        nm, cfg = D._frame()
        g = GMNIAModel(nm, cfg, nsub=(2, 4, 2), rigid_end_offset=off)
        g.build().prepare()
        assert g._grav_geo is False                                    # the legacy two-way path
        ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1)
        tot[off] = g.apply_gravity(1.2, 1.6, 0.5, loads.present_sets(nm))
        if off:
            assert sum(1 for e in g.elems if e.get("rigid_stub")) == 8
        ops.wipe()
    # before F5 the stubbed model lost the stub lengths' share (26.45 vs 28.75 kip, -8.0 % on this frame); now the
    # same total as the model without stubs, which is itself unchanged (28.75 kip before and after)
    assert tot[False] == pytest.approx(28.75, rel=1e-9)
    assert tot[0.05] == pytest.approx(tot[False], rel=1e-9), tot


# ---------------------------------------------------------------- F7
def test_f7_nlrha_proxy_strength_uses_the_member_material():
    from nlrha import run as RN
    from pushover import sections_db as SDB
    prm = {"material": {"Fy_ksi": 50.0, "Ry_expected": 1.1}, "material_map": {"by_section": {"W14X132": {"Fy": 65.0, "Ry": 1.1, "source": "t"}}},
           "_material_pkg": dict(by_section={}, by_class={}, conflicts=[], notes=[], n_rows=0)}
    A = SDB.props("W14X132")["A"]
    assert RN.proxy_strengths("W14X132", 101, prm)[0] == pytest.approx(A * 65.0 * 1.1)
    assert RN.proxy_strengths("W24X76", 102, prm)[0] == pytest.approx(SDB.props("W24X76")["A"] * 50.0 * 1.1)


# ---------------------------------------------------------------- F8
def test_f8_fbc_path_honours_minor_axis_release(tmp_path, monkeypatch):
    """Beam 3 released about its MINOR axis at both ends (-releasez 3): on the L2 ConcentratedPlasticity path the
    beam takes no weak-axis end moment under an out-of-plane push, as in the IMK and fibre paths."""
    import openseespy.opensees as ops
    from pushover import nonlinear_model as NM
    import test_scopefix_model_a_replay as R
    _clean_env(monkeypatch)
    model = "\n".join(l for l in R.MODEL.splitlines() if not l.startswith(("ops.rigidLink", "ops.section", "ops.rigidDiaphragm", "ops.mass", "ops.eigen", "w2",
                                                                         "ops.node(6,", "ops.fix(6,", "ops.node(7,", "ops.node(8,", "ops.node(9,", "ops.node(10,", "ops.fix(9,")))
    out = {}
    for rel in ("", ", '-releasez', 3"):
        mt = model.replace("82.5, 2)", "82.5, 2%s)" % rel) + "\nops.mass(3, 0.5, 0.5, 0.0, 0.0, 0.0, 0.0)\n"
        pkg = R._pkg(tmp_path / ("r" if rel else "n"), model=mt)
        prm = R._prm(); prm.setdefault("numerics", {})["element_form"] = "concentrated_plasticity_fbc"
        hinges, stats = NM.build_nonlinear(pkg, prm, {1: 10.0, 2: 10.0}, verbose=False, plasticity="imk", member_nseg=1)
        assert stats.get("fbc_cp_members")
        ops.timeSeries("Linear", 1); ops.pattern("Plain", 1, 1); ops.load(3, 0.0, 5.0, 0.0, 0.0, 0.0, 0.0)
        ops.constraints("Transformation"); ops.numberer("RCM"); ops.system("UmfPack"); ops.test("NormDispIncr", 1e-10, 50)
        ops.algorithm("Newton"); ops.integrator("LoadControl", 1.0); ops.analysis("Static")
        assert ops.analyze(1) == 0
        f = ops.eleResponse(3, "localForce")                       # the L2 forceBeamColumn of beam 3
        out[bool(rel)] = (abs(f[5]), abs(f[11]), stats.get("fbc_minor_released_ends", 0))
        ops.wipe()
    assert out[False][2] == 0 and out[True][2] == 2
    assert out[False][0] > 0.5 and out[False][1] > 0.5                # continuous: the beam resists in plan
    assert max(out[True][0], out[True][1]) < 1e-6 * max(out[False][0], 1.0) + 1e-6, out   # released: no weak-axis end moments


def test_f7_criteria_material_row_lists_the_member_materials(tmp_path):
    from nlrha import design_criteria as DC
    import test_scopefix_model_a_replay as R
    pkg = R._pkg(tmp_path)
    prm = {"material": {"Fy_ksi": 50.0, "Ry_expected": 1.1}}
    assert DC.member_materials(pkg, prm) == ""                       # nothing mapped: the row stays as before
    prm["material_map"] = {"by_section": {"W14X132": {"Fy": 65.0, "Ry": 1.1, "source": "t"}}}
    txt = DC.member_materials(pkg, prm)
    assert "W14X132" in txt and "Fy 65" in txt and "W24X76" not in txt
    assert "_material_used" not in prm                                # the caller's parameters are not touched


# ---------------------------------------------------------------- F2
def test_f2_gravity_banner_names_values_not_switches_and_report_prints_expr_used():
    from pushover import params_schema as PS, hinge_models as HM
    import inspect
    from pushover import report_supplement as RS
    f = PS.value_fields(HM.load_params(None)["gravity_for_pushover"])
    assert "multiplier" in f and "live_fraction" in f and "expr" in f
    assert "distribution" not in f and "expr_used" not in f
    src = inspect.getsource(RS.write)
    assert src.count("\"expr_used\"") >= 2                             # table heading and the assumptions item


# ---------------------------------------------------------------- B5 x B21 (DDM panel zones take the column's mapped Fy)
def test_ddm_panel_zone_takes_the_mapped_column_fy():
    from steltic_ddm.model_gmnia import GMNIAModel
    import test_scopefix_ddm_gate_pz_cap as P
    common = dict(nsub=(2, 2, 2), residual="none", out_of_plumb=(None, 0.0), bow=0.0, brace_bow=0.0,
                  panel_zones={"mode": "scissors", "material": "hysteretic"})
    nm, cfg = P._frame()
    My = {}
    for fy in (None, 65.0):
        mm = {"by_section": {"W14X90": {"Fy": fy, "source": "test grade"}}} if fy else None
        g = GMNIAModel(nm, cfg, material_map=mm, **common).build()
        My[fy] = sorted(s["My"] for v in g.pz.values() for s in v["specs"])
    assert My[None] and My[65.0]
    assert My[65.0][0] == pytest.approx(My[None][0] * 65.0 / float(cfg.get("Fy", 50.0)), rel=1e-6)


# ---------------------------------------------------------------- B20 x B29 (gravity-system columns on the acceptance basis)
def test_gravity_system_column_judged_on_the_acceptance_basis(monkeypatch):
    import test_scopefix_nlrha_core as C
    from pushover import acceptance_rounding as AR
    AC, T16 = C.AC, C.T16
    pkg, meta, specs = C._gravity_frame()
    cap = AC._column_caps(pkg, 105, T16.PRM, 0.9, 1.0)[5]
    lo, hi = 0.0, 10.0 * cap["phiMnx"]                               # moment giving D/C = 1.004
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if AC._h1(250.0, mid, 50.0, cap["phiPn"], cap["phiMnx"], cap["phiMny"]) < 1.004 else (lo, mid)
    recs = T16._recs(Pc=300.0, M=3000.0)
    for r in recs:
        r["hinges_meta"] = meta; r["specs"] = specs
        r["col_env"][105] = dict(Pc=250.0, Pt=150.0, Mmaj=lo, Mmin=50.0, conc_c=(250.0, lo, 50.0), conc_t=None)
        r["peak_colN"][105] = 250.0
        r["col_grav"][105] = dict(P=200.0, Mmaj=0.0, Mmin=0.0)
        r["col_flexure"][105] = dict(major="deformation", minor="deformation", modelled=dict(major="hinge", minor="elastic"))
    split = dict(sum_D=1000.0, sum_Lexp=250.0, no_live_case_needed=False)
    pg = {c: 200.0 for c in (101, 102, 103, 104, 105)}

    def run():
        return AC.evaluate(recs, pkg, C._ch_apply(True), pg, split, 1.5, Ie=1.0, rc="I_II", prm=T16.PRM,
                           planned=[dict(record="R%d" % i) for i in range(11)], suite_size=11, snow_col={})["gravity_system"]
    monkeypatch.setenv(AR.ENV, "none")
    g = run()
    assert g["columns"][0]["DC"] == pytest.approx(1.004, abs=1e-6) and g["columns"][0]["ok"] is False   # unrounded (explicit)
    monkeypatch.setenv(AR.ENV, "x"); monkeypatch.delenv(AR.ENV)
    assert run()["columns"][0]["ok"] is True                           # default (2026-12-11): judged at 2 decimals, 1.00


# ---------------------------------------------------------------- user default decision (b), 2026-12-11
def test_b1_per_record_on_by_default_and_both_fc_checks_labelled():
    import inspect
    from nlrha import ch16 as C16, report as RP
    ch = C16.load(None)
    pr = ch["force_controlled"]["per_record_unacceptable"]
    assert pr["apply"] is True and "2026-12-11" in pr["note"]
    src = inspect.getsource(RP.write)
    assert "<b>per record</b> (16.4.1.1 item 3 (B1)" in src and "<b>suite mean</b> (16.4.2.1; governs element acceptance)" in src


# ---------------------------------------------------------------- user default decision (c), 2026-12-11
def test_ddm_moment_frame_default_is_stubs_plus_scissors_and_the_gate_passes_at_5pct(tmp_path):
    """User's choice "Stubs + scissors panel zones (Recommended)": the CLI defaults are 0.05 L stubs + scissors panel
    zones (elastic springs), gate tolerance 5 %. On the synthetic one-bay SMF frame stubs alone fail the gate and the
    default combination passes it."""
    import argparse
    from steltic_ddm import cli as DC, transfer_gate as TG, loads
    import test_scopefix_ddm_gate_pz_cap as P
    seen = {}
    real = argparse.ArgumentParser.parse_args
    def grab(self, args=None, namespace=None):
        a = real(self, args, namespace); seen["a"] = a; raise SystemExit(0)
    argparse.ArgumentParser.parse_args = grab
    try:
        with pytest.raises(SystemExit):
            DC.main(["run", str(tmp_path)])
    finally:
        argparse.ArgumentParser.parse_args = real
    a = seen["a"]
    assert a.panel_zones == "scissors" and a.pz_material == "elastic" and a.gate_tol == pytest.approx(0.05)
    assert a.rigid_end_offset is None and not a.no_rigid_end_offset                   # -> 0.05 L stubs for HR packages
    nm, cfg = P._frame(str(tmp_path))
    P._write_replay(nm, cfg, os.path.join(str(tmp_path), "model_opensees.py"))
    kw = dict(nsub=(2, 2, 4), rigid_end_offset=0.05, gravity=(1.2, 1.6, 0.5), pres=loads.present_sets(nm))
    stubs = TG.run(nm, cfg, P.LAT_X, P.LAT_Y, **kw)
    both = TG.run(nm, cfg, P.LAT_X, P.LAT_Y, panel_zones={"mode": a.panel_zones, "material": a.pz_material}, **kw)
    assert not stubs["ok"] and both["ok"], (stubs["rows"], both["rows"])


# ---------------------------------------------------------------- user default decision (d), B19, 2026-12-11
def test_b19_default_four_per_event_from_ch16_and_zero_means_no_limit():
    import types
    from nlrha import ch16 as C16, cli as NC
    ch = C16.load(None)
    assert ch["selection"]["max_records_per_event"] == 4 and "C16.2.2" in ch["selection"]["note"]
    assert NC._max_per_event(types.SimpleNamespace(max_records_per_event=None), ch) == 4
    assert NC._max_per_event(types.SimpleNamespace(max_records_per_event=0), ch) is None      # explicit: no limit
    assert NC._max_per_event(types.SimpleNamespace(max_records_per_event=2), ch) == 2
