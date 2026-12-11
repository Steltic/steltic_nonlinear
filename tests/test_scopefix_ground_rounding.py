"""Scope fix, area `ground` (2026-12), item B29: configurable acceptance rounding. Default 2 decimals (user default
decision 2026-12-11); `none` = unrounded; --acceptance-decimals N judges the pushover level verdict, the NLRHA 16.4 suite checks and the DDM
phi_s*lambda_u check at N decimals, half-up, and prints computed beside judged values. Synthetic numbers only."""
import io
import os
import sys
from contextlib import redirect_stdout

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pushover import acceptance_rounding as AR        # noqa: E402
from pushover import postprocess as PP                # noqa: E402
from steltic_ddm import phi_s                         # noqa: E402


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(AR.ENV, raising=False)


def test_default_is_two_decimals_user_decision_2026_12_11():
    """User default decision 2026-12-11, "Default 2 decimals (Recommended)": unset = 2 dp, half-up."""
    assert AR.decimals() == 2 == AR.DEFAULT_DECIMALS and AR.judged(1.004) == 1.0
    assert AR.dc_ok(1.0049) and not AR.dc_ok(1.005) and AR.capacity_ok(0.995) and not AR.capacity_ok(0.9949)
    assert "2 decimals" in AR.basis() and "none" in AR.basis() and AR.describe(1.0042) == "1.004 (judged 1.00 at 2 dp)"


def test_unrounded_stays_available_explicitly(monkeypatch):
    for v in ("none", "unrounded", "off"):
        assert AR.decimals(v) is None
    monkeypatch.setenv(AR.ENV, "none")
    assert AR.decimals() is None and AR.judged(1.004) == 1.004
    assert not AR.dc_ok(1.0000001) and AR.dc_ok(1.0) and not AR.capacity_ok(0.9999)
    assert AR.ratio_ok(0.02, 0.02) and not AR.ratio_ok(0.0200001, 0.02)
    assert AR.basis() == "acceptance judged unrounded" and AR.describe(1.0042) == "1.004"


def test_two_decimals_half_up():
    assert AR.judged(1.004, 2) == 1.0 and AR.judged(1.005, 2) == 1.01 and AR.judged(0.995, 2) == 1.0
    assert AR.dc_ok(1.001, override=2) and AR.dc_ok(1.0049, override=2) and not AR.dc_ok(1.005, override=2)
    assert AR.capacity_ok(0.995, override=2) and not AR.capacity_ok(0.9949, override=2)
    assert AR.ratio_ok(0.02009, 0.02, override=2) and not AR.ratio_ok(0.0201, 0.02, override=2)    # 1.0045 / 1.005
    assert AR.describe(1.0042, 2) == "1.004 (judged 1.00 at 2 dp)"
    with pytest.raises(ValueError):
        AR.decimals(-1)


def test_cli_flag_sets_the_environment_for_sub_processes(monkeypatch):
    import argparse
    ap = argparse.ArgumentParser(); AR.add_argument(ap)
    a = ap.parse_args(["--acceptance-decimals", "2"])
    AR.set_decimals(a.acceptance_decimals)
    assert os.environ[AR.ENV] == "2" and AR.decimals() == 2
    AR.set_decimals(None)                                   # an inner CLI without the flag keeps the outer setting
    assert AR.decimals() == 2
    for argv in (["--acceptance-decimals", "none"], ["--acceptance-unrounded"]):
        a = ap.parse_args(argv)
        AR.set_decimals(a.acceptance_decimals)
        assert os.environ[AR.ENV] == "none" and AR.decimals() is None
        AR.set_decimals(None)                               # inherited by inner CLIs / sub-processes
        assert AR.decimals() is None


def _acc(dc, fcb=None):
    a = {"status": PP.EVALUATED, "groups": [{"x": 1}], "worst_DC": {"IO": dc, "LS": dc, "CP": dc}}
    if fcb is not None:
        a["ebf_brace_fc"] = {"worst_DC": {"IO": fcb, "LS": fcb, "CP": fcb}}
    return a


def test_pushover_level_verdict(monkeypatch):
    assert PP.level_verdict(_acc(1.004), "CP") is True             # default 2 dp
    monkeypatch.setenv(AR.ENV, "none")
    assert PP.level_verdict(_acc(1.004), "CP") is False            # unrounded (explicit)
    monkeypatch.setenv(AR.ENV, "2")
    assert PP.level_verdict(_acc(1.004), "CP") is True
    assert PP.level_verdict(_acc(1.005), "CP") is False
    assert PP.level_verdict(_acc(0.9, fcb=1.004), "LS") is True
    assert PP.level_verdict(_acc(0.9, fcb=1.006), "LS") is False


def test_ddm_phi_s_check(monkeypatch):
    v = 0.8 * 1.2449                                         # 0.99592
    assert phi_s.check(0.8, 1.2449) == (round(v, 3), "PASS")        # default 2 dp
    monkeypatch.setenv(AR.ENV, "none")
    assert phi_s.check(0.8, 1.2449) == (0.996, "FAIL")
    assert phi_s.check(0.8, 1.2449, lower_bound=True) == (None, "NOT EVALUATED")
    monkeypatch.setenv(AR.ENV, "2")
    assert phi_s.check(0.8, 1.2449) == (round(v, 3), "PASS")
    assert phi_s.check(0.8, 1.2430) == (0.994, "FAIL")
    assert phi_s.check(0.8, 1.2449, cls="numerical") == (None, "NOT EVALUATED")


def test_nlrha_verdict_print_shows_computed_and_judged(monkeypatch):
    from nlrha import cli as NC
    v = dict(n_unacceptable=0, n_records=11, unacceptable_allowed=0, mean_drift_max=0.0402, mean_drift_ok=True, deformation_ok=True,
             valid_range_ok=True, force_controlled_ok=True, status="ACCEPTABLE", overall=True, worst_DC_CP=1.004, worst_DC_valid=0.5,
             worst_FC_DC=0.98, acceptance_rounding=AR.record(2))
    buf = io.StringIO()
    with redirect_stdout(buf):
        NC._print_verdict({"verdict": v, "limits": {"mean_limit": 0.04}})
    out = buf.getvalue()
    assert "acceptance judged at 2 decimals" in out and "1.004 (judged 1.00 at 2 dp)" in out and "1.005 (judged 1.01 at 2 dp)" in out
    v["acceptance_rounding"] = AR.record("none")
    buf = io.StringIO()
    with redirect_stdout(buf):
        NC._print_verdict({"verdict": v, "limits": {"mean_limit": 0.04}})
    assert "judged" not in buf.getvalue()


def test_every_entry_point_accepts_the_flag(monkeypatch):
    from snl import cli as SC
    seen = {}
    monkeypatch.setattr("snl.compare.build", lambda job: seen.setdefault("dec", AR.decimals()) or "x")
    monkeypatch.setattr(SC, "_hub", lambda job: None)
    SC.main(["report", ROOT, "--acceptance-decimals", "2"])
    assert seen["dec"] == 2
    import pushover.cli as PC, nlrha.cli as NC, steltic_ddm.cli as DC
    for mod, fn, argv in ((PC, "_run", ["run", ROOT, "--acceptance-decimals", "3"]),
                          (NC, "cmd_report", ["report", ROOT, "--acceptance-decimals", "1"]),
                          (DC, "report", ["report", ROOT, "--acceptance-decimals", "0"])):
        got = {}
        monkeypatch.setattr(mod, fn, lambda a, _g=got: _g.setdefault("a", a))
        monkeypatch.delenv(AR.ENV, raising=False)
        mod.main(argv)
        assert got["a"].acceptance_decimals == int(argv[-1]), mod.__name__
