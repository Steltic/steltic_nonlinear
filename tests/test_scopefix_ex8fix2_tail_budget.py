"""Scope fix ex8fix2 item (1): wall-clock budget of the pushover descending-branch escalation ladder.

Ex8 (fibre, EBF links at capping) spent 3-13 min per fine_step step with no end in sight; the ladder had a step cap
(4000) but no time bound. The budget is a runtime guard (numerics.tail_budget_s, default 1800 s per direction, 0 = none):
hitting it leaves the tail `lower_bound` and is disclosed. No OpenSees model is built here: the ladder is driven with a
stub `ops` and a fake clock."""
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from pushover import nonlinear_model as NM  # noqa: E402


class _Clock:
    def __init__(self, step_s):
        self.t, self.step_s = 1000.0, step_s

    def time(self):
        return self.t


class _Ops:
    """Every analyze converges and costs `clock.step_s` seconds; the caller's snapshot moves the curve."""
    def __init__(self, clock):
        self.clock, self.calls = clock, 0

    def analyze(self, n):
        self.calls += 1
        self.clock.t += self.clock.step_s
        return 0


class _An:
    def set(self, *a, **k):
        pass


def _ladder(monkeypatch, step_s, budget_s, drop_per_step=0.0, n_target=None):
    clock = _Clock(step_s)
    ops = _Ops(clock)
    monkeypatch.setattr(NM, "ops", ops)
    monkeypatch.setattr(NM.time, "time", clock.time)
    rec = {"u": [10.0], "V": [100.0]}

    def snapshot():
        rec["u"].append(rec["u"][-1] + 0.01)
        rec["V"].append(rec["V"][-1] - drop_per_step)
    tail = NM._tail_recovery(_An(), rec, snapshot, roof=1, dof=1, dU0=1.0, umax=1e9, Vmax=100.0,
                             strategies=("fine_step", "arclength"), verbose=False, budget_s=budget_s)
    return tail, ops, rec


def test_budget_stops_a_crawling_ladder_and_says_so(monkeypatch):
    tail, ops, rec = _ladder(monkeypatch, step_s=300.0, budget_s=1800.0)       # 5 min per step, no strength loss
    assert tail["budget_hit"] is True and tail["status"] == "lower_bound" and not tail["captured"]
    assert "tail_budget_s = 1800" in tail["message"] and "lower bounds" in tail["message"]
    assert ops.calls <= 7                                                        # checked before every attempt: one step of overrun at most
    assert tail["tried"] and tail["tried"][0]["stopped_by_budget"] is True
    assert len(tail["tried"]) == 1                                               # the arclength rung is not started after the budget ran out
    assert tail["budget_s"] == 1800.0 and tail["elapsed_s"] >= 1800.0


def test_no_budget_keeps_the_pre_fix_behaviour(monkeypatch):
    tail, ops, rec = _ladder(monkeypatch, step_s=300.0, budget_s=None, drop_per_step=1.0)
    assert tail["budget_hit"] is False and tail["captured"] is True and tail["status"] == "captured"
    assert ops.calls == 20                                                       # 100 -> 80 kip (= 0.8 Vmax) in 20 steps


def test_budget_not_hit_when_the_branch_is_captured_in_time(monkeypatch):
    tail, ops, rec = _ladder(monkeypatch, step_s=1.0, budget_s=1800.0, drop_per_step=1.0)
    assert tail["captured"] is True and tail["budget_hit"] is False


def test_tail_budget_parsing():
    assert NM.tail_budget({}) == NM.TAIL_BUDGET_S == 1800.0
    assert NM.tail_budget({"numerics": {"tail_budget_s": 600}}) == 600.0
    assert NM.tail_budget({"numerics": {"tail_budget_s": 0}}) is None
    assert NM.tail_budget({"numerics": {"tail_budget_s": None}}) is None
    with pytest.raises(ValueError):
        NM.tail_budget({"numerics": {"tail_budget_s": -5}})


def test_validator_reports_the_budget_and_rejects_a_negative_one():
    from pushover import postprocess as PP
    used = PP.validate_nsp_params({"nsp": {}, "numerics": {}})
    assert any(k == "numerics.tail_budget_s" and v == 1800.0 for k, v, how in used)
    with pytest.raises(Exception) as ei:
        PP.validate_nsp_params({"nsp": {}, "numerics": {"tail_budget_s": -1}})
    assert "tail_budget_s" in str(ei.value)


def test_cli_options_exist_and_snl_run_forwards_them():
    import inspect
    from pushover import cli as PC
    from snl import cli as SC
    assert "--tail-budget-s" in inspect.getsource(PC.main) or "--tail-budget-s" in inspect.getsource(PC)
    src = inspect.getsource(SC)
    assert '"--tail-budget-s"' in src and "a.tail_budget_s" in src
