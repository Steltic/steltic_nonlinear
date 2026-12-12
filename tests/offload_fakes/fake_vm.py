"""A fake Colab for the offload tests: same interface as snl.offload.colab.ColabCLI, no network, no real CLI.

Each "VM" is a folder; `exec_code` runs the generated VM script locally with /content mapped to that folder, the VM's
venv python mapped to this interpreter, and PYTHONPATH = [no-network guard, stub snl] so `python -m snl run` is the
stub in tests/offload_fakes/stub. Knobs on the shared Server object drive the failure cases."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
GUARD = HERE / "guard"
STUB = HERE / "stub"
REMOTE_PY = "/content/snl_venv/bin/python"


class Server:
    def __init__(self, root):
        self.root = pathlib.Path(root)
        self.assigned = {}                # session -> endpoint
        self.calls = []                   # (session, command)
        self.fail_high_mem = False
        self.session_limit = None         # RF-17: refuse `new` ("precondition failed") when this many VMs are assigned
        self.refusals = 0
        self.max_assigned = 0
        self.foreign = {}                 # RF-17: assignments not started by this runner (counted toward the limit)
        self.fail_listing = False
        self.stop_noop = False
        self.fail_bootstrap = False
        self.on_upload = None             # callback(session, local, remote)
        self.extra_env = {}
        self.uploads = []
        self.fail_partial = False         # timelimit: the partial-pull exec fails
        self.fail_poll = 0                # RF-23: the next N poll execs raise (a dropped websocket); -1 = every poll

    def vm(self, session):
        d = self.root / session
        d.mkdir(parents=True, exist_ok=True)
        return d


class FakeColab:
    server: Server = None

    def __init__(self, config=None, auth="oauth2", **_):
        self.config = pathlib.Path(config) if config else None
        self.s = FakeColab.server

    def _cp(self, rc=0, out=""):
        return subprocess.CompletedProcess(["colab"], rc, out, "")

    def new(self, session, high_mem=True):
        self.s.calls.append((session, "new" + (" --high-mem" if high_mem else "")))
        if self.s.session_limit is not None and len(self.s.assigned) + len(self.s.foreign) >= self.s.session_limit:
            self.s.refusals += 1
            return self._cp(1, "Allocation refused (precondition failed). This can mean too many active sessions, or a "
                               "temporary usage or capacity limit for the requested runtime.")
        if high_mem and self.s.fail_high_mem:
            return self._cp(1, "no high-mem capacity")
        self.s.assigned[session] = "ep-" + session
        self.s.max_assigned = max(self.s.max_assigned, len(self.s.assigned))
        self.s.vm(session)
        if self.config:
            self.config.parent.mkdir(parents=True, exist_ok=True)
            self.config.write_text('{"%s": {"endpoint": "ep-%s"}}' % (session, session))
        return self._cp(0, "assigned")

    def endpoint(self, session):
        return self.s.assigned.get(session)

    def snapshot_config(self):
        pass

    def stop(self, session, endpoint=None):
        self.s.calls.append((session, "stop"))
        if not self.s.stop_noop:
            self.s.assigned.pop(session, None)
        return self._cp(0, "terminated")

    def assignments(self):
        if self.s.fail_listing:
            return None
        return [{"name": "?", "endpoint": ep} for ep in list(self.s.assigned.values()) + list(self.s.foreign.values())]

    def usage(self):
        return "Current balance: 100.00 compute units\nUsage rate: 0.26 / hr"

    def _map(self, session, remote):
        assert remote.startswith("/content/"), remote
        return self.s.vm(session) / remote[len("/content/"):]

    def upload(self, session, local, remote):
        self.s.calls.append((session, "upload " + remote))
        self.s.uploads.append((session, str(local)))
        if self.s.on_upload:
            self.s.on_upload(session, local, remote)
        dst = self._map(session, remote)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(local, dst)

    def download(self, session, remote, local):
        self.s.calls.append((session, "download " + remote))
        pathlib.Path(local).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self._map(session, remote), local)

    def exec_code(self, session, code, *, timeout=None, stream=True, check=True):
        if session not in self.s.assigned:
            raise RuntimeError("exec on a session that is not assigned: %s" % session)
        if "# VM_BOOTSTRAP" in code:
            self.s.calls.append((session, "exec bootstrap"))
            if self.s.fail_bootstrap:
                raise RuntimeError("bootstrap failed on the fake VM")
            return self._cp(0, 'VM_FACTS:{"vcpus": 8, "ram_gb": 51.0}\nVM_FREEZE:["openseespy==3.8.0.0"]\n'
                               'VM_CODE:{"code": "fakecode", "opensees": "3.8.0.0"}\n')
        if "# VM_PARTIAL" in code:
            self.s.calls.append((session, "exec partial"))
            if self.s.fail_partial:
                raise RuntimeError("partial pull failed on the fake VM")
        else:
            self.s.calls.append((session, "exec " + ("launch" if "# VM_LAUNCH" in code else "poll")))
            if "# VM_POLL" in code and self.s.fail_poll:
                if self.s.fail_poll > 0:
                    self.s.fail_poll -= 1
                raise RuntimeError("websocket connection dropped (fake)")
        vm = self.s.vm(session).as_posix()
        code = code.replace(REMOTE_PY, sys.executable.replace("\\", "/")).replace("/content", vm)
        fd, path = tempfile.mkstemp(suffix=".py")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(code)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(GUARD), str(STUB)]), **self.s.extra_env)
        try:
            cp = subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=120, env=env)
        finally:
            os.unlink(path)
        if check and cp.returncode != 0:
            raise RuntimeError("fake exec failed: %s" % cp.stderr[-2000:])
        return self._cp(cp.returncode, cp.stdout)
