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
import time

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
        # RF-29 (per machine type, keyed by snl.offload.fleet.SHAPES): hard caps ("precondition failed"), HTTP 503 answers
        # (count per type), types whose `new` hangs (ColabHung), and VMs that vanish after N polls (lose[session] = N)
        self.type_caps = {}
        self.type_503 = {}
        self.type_hang = set()
        self.type_timeout = set()
        self.type_503_delay_s = 0.0
        self.type_of = {}                 # session -> type key
        self.lose = {}                    # type key -> polls after which the first VM of that type vanishes
        self.lost_by_type = {}
        self.polls = {}
        self.hang_assigns = False         # a hung `new` is assigned on the server after all
        self.new_log = []                 # (session, type key, outcome)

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

    def new(self, session, high_mem=True, flags=None, timeout=300):
        if flags is not None:                                     # RF-29 fleet request
            from snl.offload import colab as C, fleet as F
            key = next((k for k, v in F.SHAPES.items() if list(v["flags"]) == list(flags)), "?")
            self.s.calls.append((session, "new " + " ".join(flags)))
            held = sum(1 for n, t in self.s.type_of.items() if t == key and n in self.s.assigned)
            if key in self.s.type_timeout:                        # the wall-clock bound passes (subprocess.TimeoutExpired)
                import subprocess as _sp
                self.s.new_log.append((session, key, "timeout"))
                if self.s.hang_assigns:
                    self.s.assigned[session] = "ep-" + session
                    self.s.type_of[session] = key
                raise _sp.TimeoutExpired(["colab", "new", "-s", session], timeout)
            if key in self.s.type_hang:
                self.s.new_log.append((session, key, "hung"))
                if self.s.hang_assigns:
                    self.s.assigned[session] = "ep-" + session
                    self.s.type_of[session] = key
                raise C.ColabHung("colab new: no output for 300 s; watchdog killed the local colab process tree (fake)")
            if key in self.s.type_caps and held >= self.s.type_caps[key]:
                self.s.refusals += 1
                self.s.new_log.append((session, key, "capped"))
                return self._cp(1, "[colab] Allocation refused (precondition failed). This can mean too many active sessions, or a "
                                   "temporary usage or capacity limit for the requested runtime.")
            if self.s.type_503.get(key):
                time.sleep(self.s.type_503_delay_s)               # a real 503 answers after about 200 s
                self.s.type_503[key] -= 1
                self.s.new_log.append((session, key, "503"))
                return self._cp(1, "[colab] Backend returned HTTP 503 while allocating %s. Otherwise, capacity for this runtime may be "
                                   "temporarily unavailable; wait and retry." % key.upper())
            self.s.type_of[session] = key
            self.s.new_log.append((session, key, "granted"))
            self.s.assigned[session] = "ep-" + session
            self.s.max_assigned = max(self.s.max_assigned, len(self.s.assigned))
            self.s.vm(session)
            if self.config:
                self.config.parent.mkdir(parents=True, exist_ok=True)
                self.config.write_text('{"%s": {"endpoint": "ep-%s"}}' % (session, session))
            return self._cp(0, "[colab] Creating session '%s'...\n[colab] Session READY." % session)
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
        # RF-29: fleet sessions are listed under their name (as `colab sessions` prints "[name] endpoint | ...")
        return [{"name": n if n in self.s.type_of else "?", "endpoint": ep} for n, ep in self.s.assigned.items()] + \
            [{"name": "?", "endpoint": ep} for ep in self.s.foreign.values()]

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
            if self.s.fail_bootstrap == "git":                       # RF-29 smoke finding: a pin the VM cannot fetch
                from snl.offload import colab as C
                raise C.ColabError("colab exec -s %s failed (rc=1): CalledProcessError: Command '['git', 'fetch', '--depth', '1', "
                                   "'origin', 'abc1234']' returned non-zero exit status 128." % session)
            if self.s.fail_bootstrap:
                raise RuntimeError("bootstrap failed on the fake VM")
            from snl.offload import fleet as F
            key = self.s.type_of.get(session)
            vc = F.SHAPES[key]["vcpu"] if key in F.SHAPES else 8
            cpu = {"hm": "AMD EPYC 7B12", "std": "Intel(R) Xeon(R) CPU @ 2.20GHz", "g4": "AMD EPYC 9B45"}.get(key, "Intel(R) Xeon(R) CPU @ 2.20GHz")
            return self._cp(0, 'VM_FACTS:{"vcpus": %d, "ram_gb": 51.0, "cpu_model": "%s", "threads_per_core": 2}\nVM_FREEZE:["openseespy==3.8.0.0"]\n'
                               'VM_CODE:{"code": "fakecode", "opensees": "3.8.0.0"}\n' % (vc, cpu))
        if "# VM_PARTIAL" in code:
            self.s.calls.append((session, "exec partial"))
            if self.s.fail_partial:
                raise RuntimeError("partial pull failed on the fake VM")
        else:
            self.s.calls.append((session, "exec " + ("launch" if "# VM_LAUNCH" in code else "poll")))
            key = self.s.type_of.get(session)
            if "# VM_POLL" in code and key in self.s.lose and self.s.lost_by_type.get(key) in (None, session):
                self.s.lost_by_type[key] = session                  # RF-29: the first VM of the type vanishes after N polls
                self.s.polls[session] = self.s.polls.get(session, 0) + 1
                if self.s.polls[session] > self.s.lose[key]:
                    self.s.assigned.pop(session, None)
                    raise RuntimeError("websocket connection dropped (fake): VM gone")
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
