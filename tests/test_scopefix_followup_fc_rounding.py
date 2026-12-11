"""Follow-up 2026-12-11: the NLRHA per-record force-controlled screen (ASCE 7-22 16.4.1.1 item 3, B1) is judged
through the B29 acceptance helper -- 2 decimals by default (user standing rule; default decision "Default 2 decimals
(Recommended)"), unrounded with --acceptance-decimals none. Synthetic inputs only (no building package is analysed)."""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from nlrha import acceptance as AC  # noqa: E402
from pushover import acceptance_rounding as AR  # noqa: E402


def _ch16():
    return json.load(open(os.path.join(ROOT, "nlrha", "ch16_params.json"), encoding="utf-8"))


def _fc(cls="ordinary"):
    return [dict(cls=cls, exempt=False, ele=101, Qns={"P": 100.0}, cap={"phiPn": 1000.0}, flex=None,
                 section="W14X90", z_in=0.0)]


def _results(dc):
    return [dict(record="R0", status="completed", col_env={101: {"dc": dc}}, peak_colN={101: 500.0}, col_grav={})]


def _flags(monkeypatch, dc, cls="ordinary"):
    monkeypatch.setattr(AC, "_record_column_dc", lambda ev, *a, **k: (ev or {}).get("dc"))
    return AC._per_record_fc_flags(_results(dc), _fc(cls), 0.8, 1.5, 1.0, 1.3, "informative", _ch16(), {}, 1.0,
                                   "noncritical")


def test_dc_1003_not_counted_at_two_decimals(monkeypatch):
    monkeypatch.delenv(AR.ENV, raising=False)                    # unset = the default, 2 decimals
    assert AR.decimals() == 2
    assert _flags(monkeypatch, 1.003) == {}


def test_dc_1003_counted_when_unrounded(monkeypatch):
    monkeypatch.setenv(AR.ENV, "none")
    out = _flags(monkeypatch, 1.003)
    assert list(out) == ["R0"] and "16.4.1.1 item 3" in out["R0"][0] and "1.003" in out["R0"][0]


def test_dc_1005_counted_at_two_decimals_and_labelled_with_the_judged_value(monkeypatch):
    monkeypatch.delenv(AR.ENV, raising=False)
    out = _flags(monkeypatch, 1.005)
    assert list(out) == ["R0"] and "judged 1.01 at 2 dp" in out["R0"][0]


def test_below_one_never_counted_and_noncritical_never_counted(monkeypatch):
    for v in ("none", "2"):
        monkeypatch.setenv(AR.ENV, v)
        assert _flags(monkeypatch, 0.999) == {}
        assert _flags(monkeypatch, 1.5, cls="noncritical") == {}
