"""Shared fixtures for tests/test_offload_*.py: a synthetic job, an in-process no-network guard, a clean
environment, and the fake Colab server. Nothing here reads a licensed document or contacts a network."""
from __future__ import annotations

import json
import pathlib
import socket

import pytest

SNL_SHA = "c86cb29d0a21524ccc705a54bf8f62dfae466028"
HR_SHA = "8acfdac3273cc262090fc1e7b8009c71aaf20b9e"
PINS = ["--pin", "steltic_nonlinear=" + SNL_SHA, "--pin", "steltic=" + HR_SHA]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*a, **k):
        raise OSError("snl offload tests: network access is blocked")
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.fixture(autouse=True)
def clean_offload_env(monkeypatch, tmp_path):
    monkeypatch.delenv("SNL_NLRHA_ONLY_RECORDS", raising=False)
    # RF-17: every test gets its own account-wide slot registry (never the real $SNL_JOBS one)
    monkeypatch.setenv("SNL_OFFLOAD_SLOTS", str(tmp_path / "_slots" / "slots.json"))
    monkeypatch.delenv("SNL_COLAB_SESSION_LIMIT", raising=False)
    monkeypatch.delenv("NLRHA_RESUME_ONLY", raising=False)
    # RF-21: the tier-2 RF-12 pre-check runs a real `snl run` on this computer; the fake jobs have no model, so the
    # tests get "not evaluated" (default order) without a subprocess. tests/test_rf21_offload_rf12_order.py sets its own.
    from snl.offload import runner as RN
    monkeypatch.setattr(RN, "local_rf12_precheck", lambda job, plan, echo=print: dict(
        status="not_evaluated", nlrha_first=False, reason="offload test fixture: no model", where="local"))


def make_job(root: pathlib.Path, name="job_a", members=12) -> pathlib.Path:
    """A synthetic Steltic job folder (made-up content; no specification text)."""
    j = root / name
    (j / "design").mkdir(parents=True)
    (j / "cfg.py").write_text("STORIES = 2\n", encoding="utf-8")
    (j / "model_opensees.py").write_text("# synthetic model\n", encoding="utf-8")
    (j / "report.html").write_text("<html><body>synthetic report</body></html>", encoding="utf-8")
    (j / "design" / "calc_package.json").write_text(json.dumps({"members": [], "basis": {"R": 8}}), encoding="utf-8")
    (j / "design" / "member_schedule.csv").write_text("tag,section\n" + "".join("m%d,W14X90\n" % i for i in range(members)), encoding="utf-8")
    (j / "hinge_params_collected.json").write_text(json.dumps({
        "groups": [{"id": "beam_rbs", "a": 0.03, "quotes": ["synthetic quoted cell text"], "source": {"clause": "X.1"}}]}), encoding="utf-8")
    (j / "retrieval_log.md").write_text("synthetic retrieval log\n", encoding="utf-8")
    (j / "rag").mkdir()
    (j / "rag" / "plan.json").write_text("{}", encoding="utf-8")
    (j / "params_job.json").write_text(json.dumps({"beam": {"a": 0.03}, "verified": False}), encoding="utf-8")
    return j


@pytest.fixture
def fake_server(tmp_path, monkeypatch):
    from offload_fakes import fake_vm
    from snl.offload import colab as C
    srv = fake_vm.Server(tmp_path / "vms")
    fake_vm.FakeColab.server = srv
    monkeypatch.setattr(C, "ColabCLI", fake_vm.FakeColab)
    return srv
