"""Thin subprocess wrapper around the user's google-colab-cli (`colab`). No Google API is called from Python here.

The executable is `$COLAB_EXE` or `colab` on PATH -- never a hard-coded user path. Sign-in is the CLI's own
copy-paste flow, done by the user in their own terminal (`colab whoami`); this wrapper never answers a prompt
(stdin is closed) so an unsigned CLI fails instead of waiting.

Each VM session gets its own `--config` file under <job>/colab_offload/sessions/<session>/ so concurrent sessions do not
share local CLI state. `colab sessions` lists the server-side assignments as
``[name] endpoint | Hardware: .. | Shape: .. | Variant: ..`` (google-colab-cli 0.8.1), which is how a stop is confirmed.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from . import settings as S

LINE_RX = re.compile(r"^\[(?P<name>[^\]]*)\]\s+(?P<endpoint>\S+)\s+\|")
TRANSIENT = ("Connection was lost", "ConnectionResetError", "WebSocket", "timed out", "TimeoutError", "RemoteDisconnected")


LOST_RX = re.compile(r"(?:Error|Exception)\W{1,3}Connection was lost")   # the CLI's own error line / traceback source line
DEFAULT_IDLE_MIN = 5.0             # RF-26(c): kill a local colab call that prints nothing for this long ($SNL_COLAB_IDLE_MIN)
DEFAULT_TRANSFER_IDLE_MIN = 20.0   # upload / download print nothing until done (one HTTP request): separate bound ($SNL_COLAB_TRANSFER_IDLE_MIN)
DEFAULT_LOST_GRACE_S = 15.0        # after "Connection was lost", time the CLI gets to exit by itself


class ColabError(RuntimeError):
    pass


class ColabHung(ColabError):
    """RF-26(c): the watchdog killed a hung local colab process ("Connection was lost" without exiting, or silent too long).
    A transient drop: retried / backed off by the callers; the VM is never stopped for it."""


def _env_min(name, default) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return float(default)


def _tree_kw() -> dict:
    return {} if os.name == "nt" else {"start_new_session": True}


def kill_tree(proc) -> None:
    """Kill a local colab process and its children (Windows: the uv tool shim colab.exe and its python child)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def resolve_cmd() -> list[str]:
    exe = os.environ.get(S.COLAB_EXE_ENV)
    if exe:
        if not pathlib.Path(exe).is_file():
            raise ColabError("%s=%s does not exist" % (S.COLAB_EXE_ENV, exe))
        return [exe]
    w = shutil.which("colab")
    if not w:
        raise ColabError("the Colab CLI (`colab`) is not installed or not on PATH. The user installs it themselves, e.g. "
                         "`uv tool install google-colab-cli` (PyPI), then signs in with `colab whoami` in their own terminal.")
    return [w]


class ColabCLI:
    def __init__(self, cmd: list[str] | None = None, config: pathlib.Path | None = None, auth: str = "oauth2", echo=None,
                 idle_min: float | None = None, transfer_idle_min: float | None = None, lost_grace_s: float | None = None):
        self.cmd = list(cmd or resolve_cmd())
        self.idle_s = 60.0 * (idle_min if idle_min is not None else _env_min("SNL_COLAB_IDLE_MIN", DEFAULT_IDLE_MIN))
        self.transfer_idle_s = 60.0 * (transfer_idle_min if transfer_idle_min is not None
                                       else _env_min("SNL_COLAB_TRANSFER_IDLE_MIN", DEFAULT_TRANSFER_IDLE_MIN))
        self.lost_grace_s = float(DEFAULT_LOST_GRACE_S if lost_grace_s is None else lost_grace_s)
        self.tick_s = 0.5
        self.retry_sleep_s = 5.0
        self.config = pathlib.Path(config) if config else None
        self.auth = auth
        self.echo = echo or (lambda s: (sys.stdout.write(s), sys.stdout.flush()))
        self._snapshot: bytes | None = None

    # -- plumbing -----------------------------------------------------------------------------------------------
    def _base(self) -> list[str]:
        out = self.cmd + ["--auth=%s" % self.auth]
        if self.config is not None:
            self.config.parent.mkdir(parents=True, exist_ok=True)
            out += ["--config", str(self.config)]
        return out

    def invoke(self, args, *, timeout=600, check=True, stream=False, idle_s=None) -> subprocess.CompletedProcess:
        """Run one `colab` command under the RF-26(c) watchdog. The local colab process TREE is killed (never the VM) when
        (a) it prints the CLI's "Connection was lost" error and has not exited `lost_grace_s` later, (b) it is silent for
        `idle_s` seconds (default self.idle_s), or (c) the wall-clock `timeout` passes. (a) and (b) raise ColabHung, which
        the callers treat as a transient drop (retry / backoff; a VM is never stopped for it); (c) raises ColabError."""
        cmd = self._base() + list(args)
        idle = self.idle_s if idle_s is None else idle_s
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if stream else subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, **_tree_kw())
        t0 = time.monotonic()
        mon = {"last": t0, "lost": None}
        out, err = [], []

        def pump(pipe, buf, echo):
            try:
                for ln in pipe:
                    mon["last"] = time.monotonic()
                    if mon["lost"] is None and LOST_RX.search(ln):
                        mon["lost"] = mon["last"]
                    buf.append(ln)
                    if echo:
                        self.echo(ln)
            except (OSError, ValueError):
                pass

        th = [threading.Thread(target=pump, args=(proc.stdout, out, stream), daemon=True)]
        if not stream:
            th.append(threading.Thread(target=pump, args=(proc.stderr, err, False), daemon=True))
        for t in th:
            t.start()
        why = None
        while proc.poll() is None:
            now = time.monotonic()
            if timeout and now - t0 > float(timeout):
                why = "timeout"
            elif mon["lost"] is not None and now - mon["lost"] > self.lost_grace_s:
                why = "lost"
            elif idle and now - mon["last"] > float(idle):
                why = "silent"
            if why:
                kill_tree(proc)
                break
            time.sleep(self.tick_s)
        try:
            rc = proc.wait(timeout=60)
        except subprocess.TimeoutExpired:            # pragma: no cover -- kill_tree failed; leave it, never block the runner
            rc = None
        for t in th:
            t.join(timeout=10)
        text = "".join(out)
        tail = (text + "".join(err)).strip()[-800:]
        if why == "timeout":
            raise ColabError("colab %s timed out after %ss (local colab process tree killed; the VM is not stopped)" % (args[0], timeout))
        if why == "lost":
            raise ColabHung("colab %s: Connection was lost and the CLI did not exit within %.0f s; watchdog killed the local colab "
                            "process tree (the VM is not stopped)" % (args[0], self.lost_grace_s))
        if why == "silent":
            raise ColabHung("colab %s: no output for %.0f s; watchdog killed the local colab process tree (the VM is not stopped)"
                            % (args[0], float(idle)))
        cp = subprocess.CompletedProcess(cmd, rc, text, "".join(err))
        if check and cp.returncode != 0:
            raise ColabError("colab %s failed (rc=%s): %s" % (" ".join(map(str, args[:3])), cp.returncode, tail))
        return cp

    def _retry(self, session, args, **kw) -> subprocess.CompletedProcess:
        last = None
        for attempt in range(1, 4):
            self.restore_config(session)
            try:
                return self.invoke(args, **kw)
            except (ColabError, subprocess.TimeoutExpired) as ex:
                last = ex
                if attempt == 3 or not (isinstance(ex, ColabHung) or any(t in str(ex) for t in TRANSIENT)):
                    raise
                self.echo("[offload] transient drop on %s (%s, attempt %d/3); retrying in 5 s\n" % (session, args[0], attempt))
                time.sleep(self.retry_sleep_s)
        raise last  # pragma: no cover

    # -- session config (the CLI may prune an entry after a dropped websocket; restore our snapshot) -------------
    def snapshot_config(self) -> None:
        if self.config is not None and self.config.is_file():
            self._snapshot = self.config.read_bytes()

    def restore_config(self, session) -> None:
        if not self._snapshot or self.config is None:
            return
        try:
            cur = json.loads(self.config.read_text(encoding="utf-8")) if self.config.is_file() else {}
        except ValueError:
            cur = {}
        if not isinstance(cur, dict) or session not in cur:
            self.config.write_bytes(self._snapshot)

    def endpoint(self, session) -> str | None:
        if self.config is None or not self.config.is_file():
            return None
        try:
            d = json.loads(self.config.read_text(encoding="utf-8"))
            ep = (d.get(session) or {}).get("endpoint")
            return ep if isinstance(ep, str) and ep else None
        except (ValueError, AttributeError):
            return None

    # -- commands -----------------------------------------------------------------------------------------------
    def new(self, session, high_mem=True, flags=None, timeout=300) -> subprocess.CompletedProcess:
        """Allocate a VM. `flags` (RF-29: the machine-type flags, e.g. ["--gpu", "L4"]) replace the high_mem choice.
        A silent request is killed by the RF-26(c) watchdog after the idle bound (ColabHung); the caller then checks
        `colab sessions` for a late assignment."""
        args = ["new", "-s", session] + (list(flags) if flags is not None else (["--high-mem"] if high_mem else []))
        cp = self.invoke(args, timeout=timeout, check=False)
        if cp.returncode == 0:
            self.snapshot_config()
        return cp

    def stop(self, session, endpoint=None) -> subprocess.CompletedProcess:
        self.restore_config(session)
        cp = self._invoke_soft(["stop", "-s", session], timeout=180)
        if cp.returncode != 0 and endpoint:
            cp = self._invoke_soft(["stop", "-s", endpoint], timeout=180)
        return cp

    def _invoke_soft(self, args, timeout):
        """A watchdog kill / timeout becomes rc 124 (the caller confirms the outcome from `colab sessions`)."""
        try:
            return self.invoke(args, timeout=timeout, check=False)
        except (ColabError, subprocess.TimeoutExpired) as ex:
            return subprocess.CompletedProcess(self._base() + list(args), 124, "", str(ex))

    def assignments(self) -> list[dict] | None:
        """Server-side assignments [{name, endpoint}], or None when the listing itself failed."""
        try:
            cp = self.invoke(["sessions"], timeout=120, check=False)
        except (ColabError, subprocess.TimeoutExpired):
            return None
        if cp.returncode != 0:
            return None
        out = []
        for ln in (cp.stdout or "").splitlines():
            m = LINE_RX.match(ln.strip())
            if m:
                out.append(m.groupdict())
        return out

    def upload(self, session, local, remote) -> None:
        self._retry(session, ["upload", "-s", session, str(local), remote], timeout=1800, check=True, idle_s=self.transfer_idle_s)

    def download(self, session, remote, local) -> None:
        pathlib.Path(local).parent.mkdir(parents=True, exist_ok=True)
        self._retry(session, ["download", "-s", session, remote, str(local)], timeout=1800, check=True, idle_s=self.transfer_idle_s)

    def exec_code(self, session, code: str, *, timeout=None, stream=True, check=True) -> subprocess.CompletedProcess:
        fd, path = tempfile.mkstemp(suffix=".py", prefix="snl_offload_")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(code)
        try:
            return self._retry(session, ["exec", "-s", session, "--timeout", "0", "-f", path], timeout=timeout, check=check, stream=stream)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def usage(self) -> str:
        try:
            cp = self.invoke(["usage"], timeout=120, check=False)
            return ((cp.stdout or "") + (cp.stderr or "")).strip()
        except (ColabError, subprocess.TimeoutExpired) as ex:
            return "usage unavailable: %s" % ex


def parse_usage(text: str) -> dict:
    bal = re.search(r"Current balance:\s*([0-9]+(?:\.[0-9]+)?)\s*compute units", text or "", re.I)
    rate = re.search(r"Usage rate:\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*hr", text or "", re.I)
    return {"balance_cu": float(bal.group(1)) if bal else None, "rate_cu_per_hr": float(rate.group(1)) if rate else None}
