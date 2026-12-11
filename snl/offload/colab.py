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


class ColabError(RuntimeError):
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
    def __init__(self, cmd: list[str] | None = None, config: pathlib.Path | None = None, auth: str = "oauth2", echo=None):
        self.cmd = list(cmd or resolve_cmd())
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

    def invoke(self, args, *, timeout=600, check=True, stream=False) -> subprocess.CompletedProcess:
        cmd = self._base() + list(args)
        if not stream:
            cp = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=timeout, stdin=subprocess.DEVNULL)
        else:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace", stdin=subprocess.DEVNULL)
            killed = []
            timer = threading.Timer(float(timeout), lambda: (killed.append(1), proc.kill())) if timeout else None
            if timer:
                timer.daemon = True; timer.start()
            lines = []
            try:
                for ln in proc.stdout:
                    self.echo(ln); lines.append(ln)
                rc = proc.wait(timeout=60)
            finally:
                if timer:
                    timer.cancel()
            if killed:
                raise ColabError("colab %s timed out after %ss" % (args[0], timeout))
            cp = subprocess.CompletedProcess(cmd, rc, "".join(lines), "")
        if check and cp.returncode != 0:
            raise ColabError("colab %s failed (rc=%s): %s" % (" ".join(map(str, args[:3])), cp.returncode,
                                                               ((cp.stdout or "") + (cp.stderr or "")).strip()[-800:]))
        return cp

    def _retry(self, session, args, **kw) -> subprocess.CompletedProcess:
        last = None
        for attempt in range(1, 4):
            self.restore_config(session)
            try:
                return self.invoke(args, **kw)
            except (ColabError, subprocess.TimeoutExpired) as ex:
                last = ex
                if attempt == 3 or not any(t in str(ex) for t in TRANSIENT):
                    raise
                self.echo("[offload] transient drop on %s (%s, attempt %d/3); retrying in 5 s\n" % (session, args[0], attempt))
                time.sleep(5)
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
    def new(self, session, high_mem=True) -> subprocess.CompletedProcess:
        cp = self.invoke(["new", "-s", session] + (["--high-mem"] if high_mem else []), timeout=300, check=False)
        if cp.returncode == 0:
            self.snapshot_config()
        return cp

    def stop(self, session, endpoint=None) -> subprocess.CompletedProcess:
        self.restore_config(session)
        cp = self.invoke(["stop", "-s", session], timeout=180, check=False)
        if cp.returncode != 0 and endpoint:
            cp = self.invoke(["stop", "-s", endpoint], timeout=180, check=False)
        return cp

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
        self._retry(session, ["upload", "-s", session, str(local), remote], timeout=1800, check=True)

    def download(self, session, remote, local) -> None:
        pathlib.Path(local).parent.mkdir(parents=True, exist_ok=True)
        self._retry(session, ["download", "-s", session, remote, str(local)], timeout=1800, check=True)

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
