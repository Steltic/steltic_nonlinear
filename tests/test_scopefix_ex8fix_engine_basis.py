"""ex8-nl-r1 fixes: B-2 (offload: the HR engine on the VM whenever cfg.py needs it), B-3 (structured R / Cd / Omega0 before
report.html text; the rain-load "R = 5.2 (ds + dh + dp)" is never the seismic R) and the stop on a non-executable cfg.py
(`snl run` / `snl inspect`, opt-out --allow-cfg-fallback, disclosed). Synthetic packages only; no specification text."""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from offload_fakes.helpers import HR_SHA, SNL_SHA, make_job, neutral_kill_switch, no_network  # noqa: F401,E402
from pushover import cfg_values as CV, package_reader as PR  # noqa: E402
from snl import cli as SC  # noqa: E402
from snl.offload import bundle as B, pins as P, runner as RN  # noqa: E402

RAIN = ("<p>Rain load, R (ASCE 7-22 Ch. 8) 22.2 psf; R = 5.2 (ds + dh + dp) = 5.2 x (2.0 + 0.50 + 1.78) = 22.2 psf</p>"
        "<p>the web shear R = 80 kip through the fillets</p>")
CALC_DIRS = {"framework_screen": {"seismic_by_direction": {
    "X": {"V": 1145.5, "Cs": 0.072, "T": 1.04, "Tu": 1.04, "R": 8.0, "Cd": 4.0, "Om0": 2.0, "Ie": 1.0, "system": "EBF"},
    "Y": {"V": 1166.5, "Cs": 0.0733, "T": 1.02, "Tu": 1.02, "R": 8.0, "Cd": 4.0, "Om0": 2.0, "Ie": 1.0, "system": "EBF"}}}}


# ------------------------------------------------------------------------------------------------ B-2 (offload) ----
def test_hr_package_needs_engine_for_pushover_nlrha_only(tmp_path):
    job = make_job(tmp_path)
    (job / "cfg.py").write_text("import engine3d as eng\ncfg = dict(system='EBF')\n", encoding="utf-8")
    need, why = P.hr_engine_need(job, ["pushover", "nlrha"])
    assert need and "cfg.py" in why and "engine3d" in why
    assert P.hr_engine_need(job, ["ddm"])[0]


def test_cfs_package_does_not_ask_for_the_hr_engine(tmp_path):
    job = make_job(tmp_path)
    (job / "design" / "calc_package_cfs.json").write_text("{}", encoding="utf-8")
    assert P.hr_engine_need(job, ["pushover"]) == (False, "")


def test_missing_steltic_pin_is_refused_for_pushover_nlrha(tmp_path):
    job = make_job(tmp_path)
    with pytest.raises(P.PinError, match="cfg.py"):
        B.build_plan(job, steps=["pushover", "nlrha"], cli_pins=["steltic_nonlinear=" + SNL_SHA])


def test_steltic_pin_and_engine_reach_the_vm_for_pushover_nlrha(tmp_path):
    job = make_job(tmp_path)
    plan = B.build_plan(job, steps=["pushover", "nlrha"], cli_pins=["steltic_nonlinear=" + SNL_SHA, "steltic=" + HR_SHA])
    assert plan["pins"]["steltic"]["sha"] == HR_SHA and plan["hr_engine"]["needed"]
    for steps in (["pushover", "nlrha"], ["pushover"], ["nlrha"]):              # tier 1, tier-2 po and shard / aggregation VMs
        argv = RN._snl_argv(plan, steps, True)
        assert argv[argv.index("--steltic-engine") + 1].endswith("/steltic/steel_engine")
    assert "HR engine on the VM: yes" in B.summary_text(plan)


# ------------------------------------------------------------------------------------------------ B-3 (basis) ------
def test_structured_factors_beat_a_rain_R_in_report(tmp_path):
    (tmp_path / "report.html").write_text("<html>%s</html>" % RAIN, encoding="utf-8")
    b = PR.read_basis(tmp_path, CALC_DIRS)
    assert (b.R, b.Cd, b.Om0, b.Ie) == (8.0, 4.0, 2.0, 1.0)
    assert "seismic_by_direction" in b.sources["R"]


def test_report_never_reads_the_rain_R_but_reads_the_named_factors(tmp_path):
    (tmp_path / "report.html").write_text("<html>%s</html>" % RAIN, encoding="utf-8")
    assert PR.read_basis(tmp_path, {}).R is None                                # rain / reaction R are not R
    (tmp_path / "report.html").write_text("<html>%s<p>system steel EBF, R = 8, Cd = 4, Ω₀ = 2 (Table 12.2-1)</p></html>" % RAIN,
                                          encoding="utf-8")
    b = PR.read_basis(tmp_path, {})
    assert (b.R, b.Cd, b.Om0) == (8.0, 4.0, 2.0) and b.sources["R"] == "report.html"
    (tmp_path / "report.html").write_text("<html>%s<p>Seismic R=8.0, Cd=5.5, Ω 0 =3.0, Ie=1.5</p></html>" % RAIN, encoding="utf-8")
    b = PR.read_basis(tmp_path, {})
    assert (b.R, b.Cd, b.Om0, b.Ie) == (8.0, 5.5, 3.0, 1.5)


def test_mixed_system_keeps_building_value_from_other_sources(tmp_path):
    calc = json.loads(json.dumps(CALC_DIRS))
    calc["framework_screen"]["seismic_by_direction"]["Y"].update(R=6.0, Cd=5.0, Om0=2.5)
    (tmp_path / "report.html").write_text("<html>%s</html>" % RAIN, encoding="utf-8")
    b = PR.read_basis(tmp_path, calc)
    assert b.R is None and b.by_dir["Y"]["R"] == 6.0 and b.by_dir["X"]["R"] == 8.0


# ------------------------------------------------------------------------------------------------ cfg gate ---------
def _pkg(tmp_path, cfg_text):
    (tmp_path / "cfg.py").write_text(cfg_text, encoding="utf-8")
    (tmp_path / "report.html").write_text("<html></html>", encoding="utf-8")
    (tmp_path / "model_opensees.py").write_text("# synthetic\n", encoding="utf-8")
    return tmp_path


class _A:
    allow_cfg_fallback = False


def test_non_executable_cfg_names_the_missing_import(tmp_path, monkeypatch):
    monkeypatch.setenv("STELTIC_ENGINE_DIR", os.environ.get("STELTIC_ENGINE_DIR") or str(tmp_path / "no_engine"))
    job = _pkg(tmp_path, "import no_such_toolkit_xyz\ncfg = dict()\n")
    prob = CV.cfg_problem(job)
    if "engine3d" in str(prob.get("missing_import")):                        # no HR engine in this environment
        pytest.skip("STELTIC_ENGINE_DIR not available: the engine import fails first")
    assert prob["missing_import"] == "no_such_toolkit_xyz"
    assert "missing import 'no_such_toolkit_xyz'" in CV.problem_text(prob)


def test_gate_stops_by_default_and_discloses_the_opt_out(tmp_path, capsys, monkeypatch):
    job = _pkg(tmp_path, "import no_such_toolkit_xyz\ncfg = dict()\n")
    st = {}
    assert SC._cfg_gate(str(job), _A(), st) is False
    out = capsys.readouterr().out
    assert "NOT RUN" in out and "--allow-cfg-fallback" in out and st["cfg_gate"]["stopped"]
    assert not (job / CV.FALLBACK_MARKER).exists()
    a = _A(); a.allow_cfg_fallback = True
    st = {}
    assert SC._cfg_gate(str(job), a, st) is True
    rec = json.loads((job / CV.FALLBACK_MARKER).read_text(encoding="utf-8"))
    assert "FALLBACK" in rec["statement"] and st["cfg_fallback"]["problem_text"] == rec["problem_text"]


def test_snl_run_and_inspect_stop_with_exit_4(tmp_path, capsys, monkeypatch):
    job = _pkg(tmp_path, "import no_such_toolkit_xyz\ncfg = dict()\n")
    assert SC.main(["inspect", str(job)]) == 4
    assert SC.main(["run", str(job), "--only", "pushover"]) == 4
    st = json.loads((job / "snl_run.json").read_text())
    assert st["cfg_gate"]["stopped"] and st["steps"] == {}
    assert "NOT RUN" in capsys.readouterr().out


def test_executable_cfg_passes_and_clears_an_old_marker(tmp_path, monkeypatch):
    job = _pkg(tmp_path, "cfg = dict()\n")
    (job / CV.FALLBACK_MARKER).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(CV, "cfg_problem", lambda root: None)
    assert SC._cfg_gate(str(job), _A(), {}) is True
    assert not (job / CV.FALLBACK_MARKER).exists()
