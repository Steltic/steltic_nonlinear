"""RF-26(c): every local `colab` call runs under a watchdog. Ex12 loop 1: an RF-13 join exec printed "RuntimeError:
Connection was lost." and colab.exe then stayed alive with no I/O, so the transient-drop retry (which fires only when the
exec exits) never ran. The watchdog kills the local colab process tree on that print or after N minutes of silence and
goes through the existing retry / backoff path; it never stops the VM.

These tests drive the real ColabCLI wrapper against tests/offload_fakes/fake_colab_cli.py (no network)."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import time

import pytest

from snl.offload import cli as OCLI
from snl.offload import colab as C
from snl.offload import remote as R
from snl.offload import runner as RN

FAKE_EXE = pathlib.Path(__file__).resolve().parent / "offload_fakes" / "fake_colab_cli.py"
SESSION = "snl-job-a-1234"                       # listed by the fake `colab sessions`


def _cli(tmp_path, monkeypatch, mode, idle_min=10.0, lost_grace_s=0.5):
    log = tmp_path / "colab_argv.jsonl"
    monkeypatch.setenv("FAKE_COLAB_LOG", str(log))
    monkeypatch.setenv("FAKE_COLAB_MODE", mode)
    echoed = []
    cli = C.ColabCLI(cmd=[sys.executable, str(FAKE_EXE)], config=tmp_path / "cfg" / "s.json", echo=echoed.append,
                     idle_min=idle_min, transfer_idle_min=idle_min, lost_grace_s=lost_grace_s)
    cli.tick_s = 0.05
    cli.retry_sleep_s = 0.0
    return cli, log, echoed


def _cmds(log):
    out = []
    for ln in log.read_text(encoding="utf-8").splitlines():
        argv = json.loads(ln)
        out.append(next((a for a in argv if not a.startswith("-") and not a.endswith(".json")), ""))
    return out


def _pids(log):
    p = pathlib.Path(str(log) + ".pid")
    return [int(x) for x in p.read_text().split()] if p.is_file() else []


def _gone(pid, wait_s=10.0):
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if not RN.pid_alive(pid):
            return True
        time.sleep(0.1)
    return False


def test_connection_lost_print_then_hang_is_killed_and_retried(tmp_path, monkeypatch):
    cli, log, echoed = _cli(tmp_path, monkeypatch, "lost_once")
    t0 = time.time()
    cp = cli.exec_code(SESSION, "print('JOIN')\n", timeout=None)
    assert time.time() - t0 < 30
    assert "POLL_STATUS:" in cp.stdout                                  # the retried exec answered
    assert _cmds(log) == ["exec", "exec"]                                # one hung exec, one retry; never a stop
    assert any("transient drop" in e for e in echoed)
    assert any("Connection was lost" in e for e in echoed)              # the CLI's print was streamed before the kill
    hung = _pids(log)
    assert len(hung) == 1 and _gone(hung[0])                             # the hung local colab process is dead


def test_silent_exec_is_killed_after_the_idle_bound_and_retried(tmp_path, monkeypatch):
    cli, log, echoed = _cli(tmp_path, monkeypatch, "hang_once", idle_min=1.0 / 60)
    cp = cli.exec_code(SESSION, "print('x')\n", timeout=None)
    assert "POLL_STATUS:" in cp.stdout
    assert _cmds(log) == ["exec", "exec"]
    assert _gone(_pids(log)[0])


def test_watchdog_kills_the_whole_local_process_tree(tmp_path, monkeypatch):
    cli, log, _ = _cli(tmp_path, monkeypatch, "hang_child_once", idle_min=1.0 / 60)
    cli.exec_code(SESSION, "print('x')\n", timeout=None)
    child = int(pathlib.Path(str(log) + ".child").read_text())
    assert _gone(_pids(log)[0]) and _gone(child)


def test_a_chatty_call_is_not_killed(tmp_path, monkeypatch):
    cli, log, echoed = _cli(tmp_path, monkeypatch, "beat", idle_min=1.0 / 60)   # silent bound 1 s, a line every 0.2 s for 2 s
    cp = cli.invoke(["exec", "-s", SESSION, "-f", "x.py"], timeout=None, stream=True)
    assert cp.returncode == 0 and _cmds(log) == ["exec"]
    assert sum("[vm alive]" in e for e in echoed) == 10


def test_a_call_that_always_hangs_raises_colabhung_after_the_retries(tmp_path, monkeypatch):
    cli, log, _ = _cli(tmp_path, monkeypatch, "lost")
    with pytest.raises(C.ColabHung, match="Connection was lost"):
        cli.exec_code(SESSION, "print('x')\n", timeout=None)
    assert _cmds(log) == ["exec", "exec", "exec"] and "stop" not in _cmds(log)
    assert all(_gone(p) for p in _pids(log))


def test_poll_backoff_keeps_rf23_lost_contact_semantics(tmp_path, monkeypatch):
    """A poll that hangs every time ends in LostContact (the VM is left running), never in a stop."""
    cli, log, _ = _cli(tmp_path, monkeypatch, "lost")
    with pytest.raises(RN.LostContact):
        RN.poll_with_backoff(cli, SESSION, "# VM_POLL\n", timeout=None, echo=lambda *_: None, backoff_s=0.0, backoff_max_s=0.0,
                             max_attempts=2)
    cmds = _cmds(log)
    assert "stop" not in cmds and cmds.count("exec") == 6 and cmds.count("sessions") == 2


def test_poll_recovers_after_a_hung_exec(tmp_path, monkeypatch):
    cli, log, _ = _cli(tmp_path, monkeypatch, "lost_once")
    st = RN.poll_with_backoff(cli, SESSION, "# VM_POLL\n", timeout=None, echo=lambda *_: None, backoff_s=0.0, max_attempts=2)
    assert st == {"alive": False, "returncode": 0}
    assert "stop" not in _cmds(log)


def test_a_hung_stop_does_not_escape_the_wrapper(tmp_path, monkeypatch):
    """stop -> rc 124; stop_and_confirm then reads `colab sessions` to confirm (nothing raised mid-cleanup)."""
    cli, log, _ = _cli(tmp_path, monkeypatch, "hang", idle_min=1.0 / 60)
    cp = cli.stop(SESSION, endpoint="ep-abc")
    assert cp.returncode == 124 and "watchdog" in cp.stderr
    assert _cmds(log) == ["stop", "stop"]


def test_wall_clock_timeout_still_applies(tmp_path, monkeypatch):
    cli, log, _ = _cli(tmp_path, monkeypatch, "beat", idle_min=10.0)
    with pytest.raises(C.ColabError, match="timed out"):
        cli.invoke(["exec", "-s", SESSION, "-f", "x.py"], timeout=0.5, stream=True)
    assert _gone(_pids(log)[0])


def test_lost_regex_matches_the_cli_error_lines_only():
    assert C.LOST_RX.search("RuntimeError: Connection was lost.")
    assert C.LOST_RX.search('|   raise RuntimeError("Connection was lost.")   |')
    assert not C.LOST_RX.search("[heartbeat 32s] Connection was lost to the past")


def test_join_is_idempotent_after_a_lost_connection(tmp_path):
    """The watchdog retries the RF-13 join exec; if the first one had already joined on the VM, the retry still verifies."""
    data = b"abc" * 1000
    dst = tmp_path / "bundle.tar.gz"
    for i, k in enumerate((0, 1500)):
        (tmp_path / ("bundle.tar.gz.part%03d" % i)).write_bytes(data[k:k + 1500])
    import hashlib
    code = R.join_script(dst.as_posix(), 2, hashlib.sha256(data).hexdigest(), len(data))
    first = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    again = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    s1, s2 = R.parse_marker(first.stdout, "JOIN_STATUS:"), R.parse_marker(again.stdout, "JOIN_STATUS:")
    assert s1["ok"] and not s1.get("already_joined")
    assert s2["ok"] and s2["already_joined"] and dst.read_bytes() == data


def test_long_silent_vm_scripts_print_a_heartbeat():
    for code in (R.bootstrap_script({}, ""), R.join_script("/content/x", 2, "0" * 64, 1), R.poll_script("j", {}, 5, 2),
                 R.partial_script("j", {})):
        assert "_hb_beat" in code and "[vm alive]" in code
        compile(code, "<vm>", "exec")


def test_options_reach_the_client(monkeypatch):
    seen = {}
    monkeypatch.setattr(RN, "attach", lambda job, a: seen.update(attach=a.colab_idle_min) or 0)
    monkeypatch.setattr(RN, "recover", lambda job, a: seen.update(recover=a.colab_transfer_idle_min) or 0)
    monkeypatch.setattr(RN, "stop", lambda job, a: seen.update(stop=a.colab_idle_min) or 0)
    OCLI.main(["attach", "J", "--colab-idle-min", "3"])
    OCLI.main(["recover", "J", "--colab-transfer-idle-min", "30"])
    OCLI.main(["stop", "J", "--colab-idle-min", "2"])
    assert seen == {"attach": 3.0, "recover": 30.0, "stop": 2.0}
    import argparse
    c = RN.colab_client(None, argparse.Namespace(auth="oauth2", colab_idle_min=3.0, colab_transfer_idle_min=None))
    assert c.idle_s == 180.0 and c.transfer_idle_s == 60.0 * C.DEFAULT_TRANSFER_IDLE_MIN


def test_env_default_idle(monkeypatch):
    monkeypatch.setenv("SNL_COLAB_IDLE_MIN", "7")
    monkeypatch.delenv("SNL_COLAB_TRANSFER_IDLE_MIN", raising=False)
    c = C.ColabCLI(cmd=[sys.executable, str(FAKE_EXE)])
    assert c.idle_s == 420.0 and c.transfer_idle_s == 1200.0


def test_no_colab_call_bypasses_the_wrapper():
    """Every local colab process is started by ColabCLI.invoke (the watchdog). No other module under snl/ spawns it."""
    root = pathlib.Path(RN.__file__).resolve().parents[1]
    offenders = []
    for p in root.rglob("*.py"):
        if p.name == "colab.py" and p.parent.name == "offload":
            continue
        if p.name == "remote.py" and p.parent.name == "offload":
            continue                                             # code that runs ON the VM
        txt = p.read_text(encoding="utf-8", errors="replace")
        if "resolve_cmd()" in txt and "subprocess" in txt:
            offenders.append(str(p))
        for ln in txt.splitlines():
            if ("subprocess." in ln or "Popen" in ln) and ("colab" in ln.lower() and "colab_" not in ln.lower()):
                offenders.append("%s: %s" % (p, ln.strip()))
    assert offenders == []
