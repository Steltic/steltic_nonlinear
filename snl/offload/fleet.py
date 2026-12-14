"""RF-29 (user decision 2026-12-14): the offload fleet -- as many Colab CPUs as the loop has analyses, one flat queue.

* **Goal** (asked once per job, recorded in JOB_RECORD.json): ``fastest`` (one job, cost not a factor; the documented
  default), ``throughput`` (several jobs at once, cost not a factor; the per-type caps are shared through the slot
  registry) or ``cost`` (CPU VMs only, cheapest per vCPU: 3 High-RAM + 3 standard, about 30 workers). Without a goal
  `snl offload run` exits with RC_GOAL_NEEDED (7) and names the three options -- it never prompts.
* **Target workers** = the analyses still to run: NLRHA records x 16.3.4 mass placements (11 x 5 = 55, or 11 with the
  centre placement only) plus the NSP's 4 push directions (concurrent, RF-12). One worker per vCPU; RAM is never the
  limit (about 165 MB per worker).
* **Allocate and keep** (no separate probe): at the start and as a background top-up, ask for machine types in priority
  order, keep every VM granted, stop asking once the target is covered. Accelerator VMs only while the target needs more
  workers than the CPU VMs can supply (the smallest accelerator that closes the gap, else the largest), then High-RAM
  and standard CPU VMs, rounded up to whole VMs. "precondition failed" = that type's hard cap (skipped; retried by a
  later top-up only after a VM of that type was released); HTTP 503 = a passing shortage (one retry after 60 s); a
  request that hangs past the watchdog = unavailable (skipped; `colab sessions` is checked for a late assignment).
* **One flat queue** across the mixed fleet: every record x placement is its own item, the NSP (with the DDM when asked
  for) one item 4 slots wide; longest first (prior durations), the longest on the fastest slot type; a VM that joins
  late takes work at once; the items of a lost VM go back to the queue. Every finished item's records are merged into
  the job immediately (a killed run loses only the items in flight). The aggregation runs on one kept VM.

Nothing here contacts Colab by itself: the caller passes a client factory (the real CLI wrapper or the test fake)."""
from __future__ import annotations

import concurrent.futures
import json
import math
import os
import pathlib
import socket
import subprocess
import threading
import time

from . import colab as C
from . import remote as R
from . import settings as S
from . import slots as SL

GOALS = {
    "fastest": "fastest single job, cost not a factor (recommended default): as many workers as the loop has analyses, "
               "accelerator VMs included",
    "throughput": "several jobs at once, maximum total throughput, cost not a factor: the same machine order, the "
                  "per-type caps shared between the jobs through the slot registry",
    "cost": "lowest cost: CPU VMs only, cheapest per vCPU first (3 High-RAM + 3 standard, about 30 workers)",
}
RC_GOAL_NEEDED = 7
GOAL_HELP = ("snl offload needs a provisioning goal for this job (asked once per job, then recorded in JOB_RECORD.json "
             "under offload.goal): pass --goal fastest | throughput | cost.\n"
             + "\n".join("  %-10s %s" % (k, v) for k, v in GOALS.items())
             + "\nAgents: ask Admin (who asks the user); do not choose for the user.")

# Measured with colab CLI 0.8.1 (2026-12-12 / 2026-12-14). vcpu = cores x 2 threads. cap = concurrent VMs of the type
# seen at the trial (the allocator only EXPECTS these; the real cap is discovered from refusals). speed = per-worker
# speed of one NLRHA analysis at one worker per VM, relative to a High-RAM VM on an AMD EPYC 7B12 = 1.00.
SHAPES = {
    "g4":   dict(label="G4 GPU", flags=["--gpu", "G4"], vcpu=48, ram_gb=177, cu_h=12.35, cap=1, accel=True,
                 speed=1.50, speed_basis="measured 2026-12-14 (AMD EPYC 9B45) at light load: 1.44-1.59 x the High-RAM AMD on the "
                 "same record and placement (n=5); at full load (48 workers) not measured, about 1.2 expected", speed_verified=True),
    "v5e1": dict(label="TPU v5e1", flags=["--tpu", "v5e1"], vcpu=24, ram_gb=47, cu_h=3.43, cap=1, accel=True,
                 speed=1.04, speed_basis="measured (AMD EPYC 7B13, k=1)", speed_verified=True),
    "l4":   dict(label="L4 GPU", flags=["--gpu", "L4"], vcpu=12, ram_gb=53, cu_h=2.73, cap=1, accel=True,
                 speed=0.95, speed_basis="measured (Xeon 2.20 GHz, k=1)", speed_verified=True),
    "hm":   dict(label="High-RAM CPU", flags=["--high-mem"], vcpu=8, ram_gb=51, cu_h=0.26, cap=3, accel=False,
                 speed=1.00, speed_basis="measured (AMD EPYC 7B12 = reference; a Xeon host is about 0.80)", speed_verified=True),
    "t4hm": dict(label="T4 GPU High-RAM", flags=["--gpu", "T4", "--high-mem"], vcpu=8, ram_gb=51, cu_h=2.17, cap=1, accel=True,
                 speed=0.75, speed_basis="NOT MEASURED (Xeon 2.00 GHz; estimated)", speed_verified=False),
    "std":  dict(label="standard CPU", flags=[], vcpu=2, ram_gb=12.7, cu_h=0.08, cap=3, accel=False,
                 speed=0.80, speed_basis="measured (Xeon 2.20 GHz, k=1; an AMD host is about 1.00)", speed_verified=True),
    "t4":   dict(label="T4 GPU", flags=["--gpu", "T4"], vcpu=2, ram_gb=12.7, cu_h=1.32, cap=1, accel=True,
                 speed=0.75, speed_basis="NOT MEASURED (Xeon 2.00 GHz; estimated)", speed_verified=False),
}
PRIORITY = ["g4", "v5e1", "l4", "hm", "t4hm", "std", "t4"]       # most vCPU per VM first (cheaper first at equal size)
CPU_TYPES = ["hm", "std"]                                        # cheapest per vCPU first
# per-host refinement (the host CPU differs within a shape): (shape, substring of the CPU model) -> (speed, basis)
CPU_SPEED = [("hm", "Xeon", 0.60, "Xeon host, measured 2026-12-14 at full load (8 of 8 busy): 0.55-0.65 x the High-RAM AMD "
                                  "on the same record", True),
             ("std", "AMD", 1.00, "AMD host (estimated from the High-RAM AMD, k=1)", False)]

NSP_WIDTH = 4                    # RF-12 concurrent: the 4 push directions, one worker each
DEFAULT_ITEM_S = 1800.0          # an NLRHA analysis with no prior duration (measured median 1460-1925 s, 8-vCPU High-RAM)
DEFAULT_PO_S = 7200.0            # the NSP item with no prior duration (starts first)
DEFAULT_TOPUP_S = 600.0
DEFAULT_RETRY_503_S = 60.0
DEFAULT_FLEET_POLL_S = 60.0
DEFAULT_VM_LOST_MIN = 15.0
MAX_ITEM_ATTEMPTS = 2
MAX_RECEIVE_FAILURES = 5          # polls in a row whose results could not be downloaded -> the VM is treated as lost
DURATIONS = "item_durations.json"


# ------------------------------------------------------------------------------------------------------ goal -------
def _record_paths(job: pathlib.Path):
    """JOB_RECORD.json candidates from the job (or loop) folder upwards, within $SNL_JOBS when set (else 3 levels)."""
    job = pathlib.Path(job).resolve()
    root = pathlib.Path(os.environ["SNL_JOBS"]).resolve() if os.environ.get("SNL_JOBS") else None
    out, p = [], job
    for _ in range(6):
        out.append(p / "JOB_RECORD.json")
        if root is not None and (p == root or root not in p.parents):
            break
        if root is None and len(out) >= 3:
            break
        if p.parent == p:
            break
        p = p.parent
    if root is not None:
        out = [q for q in out if q.parent != root]               # never the jobs root itself
    return out


def find_goal(job) -> tuple[str | None, pathlib.Path | None]:
    for p in _record_paths(job):
        if p.is_file():
            g = ((S.read_json(p, {}) or {}).get("offload") or {}).get("goal")
            if g in GOALS:
                return g, p
    return None, None


def record_goal(job, goal: str, source: str) -> pathlib.Path:
    """Write offload.goal into the nearest existing JOB_RECORD.json (the job's, for a loop folder), else the job's."""
    cands = _record_paths(job)
    path = next((p for p in cands if p.is_file()), pathlib.Path(job).resolve() / "JOB_RECORD.json")
    rec = S.read_json(path, {}) or {}
    off = rec.setdefault("offload", {})
    if off.get("goal") != goal:
        off.update(goal=goal, goal_recorded=S.utc_now(), goal_source=source)
        S.write_json(path, rec)
    return path


def resolve_goal(job, cli_goal: str | None) -> dict:
    """{goal, source, record} or {goal: None, message} -- never prompts."""
    if cli_goal:
        if cli_goal not in GOALS:
            return {"goal": None, "message": "unknown --goal %r.\n%s" % (cli_goal, GOAL_HELP)}
        path = record_goal(job, cli_goal, "--goal on `snl offload run` (%s)" % S.utc_now())
        return {"goal": cli_goal, "source": "--goal", "record": str(path)}
    g, p = find_goal(job)
    if g:
        return {"goal": g, "source": "JOB_RECORD.json offload.goal", "record": str(p)}
    return {"goal": None, "message": GOAL_HELP}


# ------------------------------------------------------------------------------------------- target and plan ------
def target_workers(n_nlrha_items: int, nsp: bool) -> int:
    """The analyses still to run: one worker each (NLRHA record x placement), plus the NSP's 4 directions."""
    return int(n_nlrha_items) + (NSP_WIDTH if nsp else 0)


def plan_requests(goal: str, need_vcpu: int, avail: dict) -> list[str]:
    """Machine types to ask for now (one entry per VM) to cover `need_vcpu`, given `avail` = {type: VMs that may still
    be asked for}. cost: CPU types only, cheapest per vCPU first. fastest / throughput: accelerators while the need
    exceeds what the CPU types can still supply (the smallest accelerator that closes the gap, else the largest), then
    CPU types cheapest per vCPU first; whole VMs, so the last one may overshoot."""
    avail = {k: max(0, int(v)) for k, v in avail.items() if k in SHAPES}
    out, rem = [], int(need_vcpu)
    if rem <= 0:
        return out
    cpu = sorted([t for t in CPU_TYPES if avail.get(t)], key=lambda t: SHAPES[t]["cu_h"] / SHAPES[t]["vcpu"])
    if goal != "cost":
        while True:
            supply = sum(avail.get(t, 0) * SHAPES[t]["vcpu"] for t in cpu)
            if rem <= supply:
                break
            acc = [t for t in PRIORITY if SHAPES[t]["accel"] and avail.get(t)]
            if not acc:
                break
            gap = rem - supply
            fit = [t for t in acc if SHAPES[t]["vcpu"] >= gap]
            t = min(fit, key=lambda k: (SHAPES[k]["vcpu"], SHAPES[k]["cu_h"])) if fit else max(acc, key=lambda k: SHAPES[k]["vcpu"])
            out.append(t)
            avail[t] -= 1
            rem -= SHAPES[t]["vcpu"]
    for t in cpu:
        while rem > 0 and avail.get(t, 0) > 0:
            out.append(t)
            avail[t] -= 1
            rem -= SHAPES[t]["vcpu"]
    return out


def speed_factor(key: str, cpu_model: str | None = None) -> tuple[float, str, bool]:
    sh = SHAPES.get(key) or {}
    for k, sub, sp, basis, verified in CPU_SPEED:
        if k == key and cpu_model and sub.lower() in cpu_model.lower():
            return sp, basis, verified
    return float(sh.get("speed", 1.0)), sh.get("speed_basis", "unknown type"), bool(sh.get("speed_verified"))


def example_fleets() -> dict:
    """The fleets plan_requests chooses for the documented cases (all types at their measured caps)."""
    full = {k: v["cap"] for k, v in SHAPES.items()}
    no_big = dict(full, g4=0, v5e1=0)
    out = {}
    for name, goal, need, av in (("fastest, 59 workers, all types", "fastest", 59, full),
                                 ("fastest, 59 workers, no G4 / v5e1", "fastest", 59, no_big),
                                 ("fastest, centre placement only (15)", "fastest", 15, full),
                                 ("cost, 59 workers", "cost", 59, full)):
        req = plan_requests(goal, need, av)
        out[name] = dict(types=req, vcpu=sum(SHAPES[t]["vcpu"] for t in req), cu_h=round(sum(SHAPES[t]["cu_h"] for t in req), 2))
    return out


# ------------------------------------------------------------------------------------------------- items ----------
class Item:
    def __init__(self, iid, kind, width=1, record=None, placement=None, files=(), label="", est_s=None, env=None, steps=None):
        self.id, self.kind, self.width = iid, kind, int(width)
        self.record, self.placement, self.files, self.label = record, placement, list(files), label
        self.est_s = est_s
        self.env = dict(env or {})
        self.steps = list(steps or [])
        self.state = "pending"            # pending | blocked | running | done | failed
        self.vm = None
        self.attempts = 0
        self.t_start = self.t_end = None
        self.returncode = None
        self.history = []

    def as_dict(self):
        return dict(id=self.id, kind=self.kind, width=self.width, record=self.record, placement=self.placement, label=self.label,
                    est_s=self.est_s, state=self.state, vm=self.vm, attempts=self.attempts, returncode=self.returncode,
                    history=self.history[-6:])


def item_id(record, placement) -> str:
    return "r%d%s" % (record, {"centre": "", "+X": "_xp", "-X": "_xm", "+Y": "_yp", "-Y": "_ym"}.get(placement, "_" + str(placement)))


def load_durations(job) -> dict:
    return S.read_json(S.offload_dir(job) / DURATIONS, {}) or {}


def estimate(item: Item, known: dict) -> float:
    """Reference seconds (normalised to speed 1.00) from earlier runs of the same item, else of the same record at another
    placement, else the median of all known NLRHA items, else the default."""
    if item.id in known:
        return float(known[item.id])
    if item.kind == "po":
        return float(known.get("po", DEFAULT_PO_S))
    same = [v for k, v in known.items() if item.record is not None and (k == "r%d" % item.record or k.startswith("r%d_" % item.record))]
    if same:
        return sum(same) / len(same)
    nl = sorted(v for k, v in known.items() if k.startswith("r"))
    return nl[len(nl) // 2] if nl else DEFAULT_ITEM_S


# ------------------------------------------------------------------------------------------------- VMs ------------
class VM:
    def __init__(self, name, key, cli, sdir):
        self.name, self.key, self.cli, self.sdir = name, key, cli, pathlib.Path(sdir)
        sh = SHAPES[key]
        self.vcpu = sh["vcpu"]
        self.cu_h = sh["cu_h"]
        self.speed, self.speed_basis, self.speed_verified = speed_factor(key)
        self.state = "provisioning"       # provisioning | ready | lost | stopped | failed
        self.endpoint = None
        self.facts = None
        self.running: dict[str, Item] = {}
        self.unreceived: set[str] = set()     # finished on the VM, results not home yet
        self.cleanup: list[str] = []
        self.recv_failures = 0
        self.t_granted = time.time()
        self.t_ready = None
        self.report: dict = {"session": name, "role": "fleet", "type": key, "timings": {}, "warnings": []}
        self.lock = threading.Lock()

    def free(self) -> int:
        return self.vcpu - sum(it.width for it in self.running.values())

    def describe(self):
        return dict(session=self.name, type=self.key, label=SHAPES[self.key]["label"], vcpu=self.vcpu, cu_h=self.cu_h,
                    speed=self.speed, speed_basis=self.speed_basis, speed_verified=self.speed_verified,
                    cpu_model=(self.facts or {}).get("cpu_model"), threads_per_core=(self.facts or {}).get("threads_per_core"),
                    ram_gb=(self.facts or {}).get("ram_gb"), state=self.state, endpoint=self.endpoint,
                    granted=_iso(self.t_granted), ready=_iso(self.t_ready),
                    ready_after_grant_s=round(self.t_ready - self.t_granted, 1) if self.t_ready else None)


def _iso(t):
    import datetime as _dt
    return _dt.datetime.fromtimestamp(t, _dt.timezone.utc).isoformat(timespec="seconds") if t else None


def _short(rec) -> str:
    """The console line of a refused request: its first sentence (the full text stays in the attempts log). A 503 is
    named a capacity shortage -- the CLI's longer advice (new accounts, terms of service) reads like a different fault."""
    text = " ".join((rec.get("text") or "").replace("[colab]", " ").split())
    first = text.split(". ")[0].rstrip(".")[:200]
    return ("capacity shortage (HTTP 503): " + first) if rec.get("outcome") == "http_503" else first


# --------------------------------------------------------------------------------------------- the allocator ------
class Allocator:
    """Asks for VMs in parallel, keeps every VM granted, and tops up in the background while the fleet is short.
    `need_fn()` -> vCPU still wanted; `provision_fn(name, key, cli)` bootstraps a granted VM (in this thread) and adds it
    to the fleet. Every attempt is logged in `attempts` (type, rc, seconds, outcome, text)."""

    def __init__(self, *, goal, job_name, run_tag, client_factory, slots: SL.SlotRegistry, sessions_dir, need_fn, provision_fn,
                 echo=print, topup_s=DEFAULT_TOPUP_S, retry_503_s=DEFAULT_RETRY_503_S, max_vms=0, type_caps=None,
                 types=None, cancel=None, reg=None, run_id=None, new_timeout_s=300.0):
        self.goal, self.job_name, self.run_tag = goal, job_name, run_tag
        self.client_factory, self.slots, self.sessions_dir = client_factory, slots, pathlib.Path(sessions_dir)
        self.need_fn, self.provision_fn, self.echo = need_fn, provision_fn, echo
        self.topup_s, self.retry_503_s = float(topup_s), float(retry_503_s)
        self.max_vms = int(max_vms or 0)
        self.type_caps = dict(type_caps or {})               # smoke-test / user cap per type (<= the measured cap)
        allowed = list(types) if types else list(PRIORITY)
        if goal == "cost":
            allowed = [t for t in allowed if t in CPU_TYPES]
        self.allowed = [t for t in PRIORITY if t in allowed]
        self.cancel = cancel or threading.Event()
        self.reg, self.run_id = reg, run_id
        self.new_timeout_s = float(new_timeout_s)
        self.kick = threading.Event()
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.status: dict[str, dict] = {t: {"state": "ok"} for t in self.allowed}   # ok | capped | retry_at | unavailable
        self.granted: dict[str, int] = {t: 0 for t in SHAPES}   # VMs of this run per type (held now)
        self.inflight: dict[str, str] = {}                       # session -> type (requested or provisioning)
        self.attempts: list[dict] = []
        self.n = 0
        self.rounds = 0
        self.thread = None
        self.prov_threads: list[threading.Thread] = []
        self.initial_done = threading.Event()

    # -- what may still be asked for -------------------------------------------------------------------------------
    def available(self, now=None) -> dict:
        now = time.time() if now is None else now
        reg_types = self.slots.types()
        out = {}
        for t in self.allowed:
            st = self.status[t]
            if st["state"] == "capped":
                held_now = (reg_types.get(t) or {}).get("held", 0)
                if held_now >= st.get("held_at_refusal", 0):
                    continue                                     # hard cap: retried only after a VM of the type was released
                st.update(state="ok")
            if st["state"] in ("unavailable", "prep_failed"):
                continue
            if st["state"] == "retry_at" and now < st["at"]:
                continue
            cap = SHAPES[t]["cap"]
            disc = (reg_types.get(t) or {}).get("cap")
            if disc is not None:
                cap = int(disc)
            if t in self.type_caps:
                cap = min(cap, int(self.type_caps[t]))
            held_all = (reg_types.get(t) or {}).get("held", 0)      # every job's VMs of this type (throughput: shared caps)
            mine_inflight = sum(1 for k in self.inflight.values() if k == t)
            out[t] = max(0, cap - max(held_all, self.granted.get(t, 0)) - mine_inflight)
        if self.max_vms:
            room = self.max_vms - sum(self.granted.values()) - len(self.inflight)
            if room <= 0:
                return {}
        return out

    def prep_failed(self, t, rec):
        """A VM of type t was granted but could not be prepared: the type is not asked for again in this run (the
        top-up never resets prep_failed)."""
        with self.lock:
            self.status[t] = {"state": "prep_failed", "since": S.utc_now(), "why": rec.get("error", "")[-200:]}

    def start(self):
        self.thread = threading.Thread(target=self._loop, name="fleet-allocator", daemon=True)
        self.thread.start()

    def close(self, wait_s=900.0):
        """Stop asking; wait for in-flight requests and provisioning (a VM granted after the close is stopped by the
        provisioning callback)."""
        self.closed.set()
        self.kick.set()
        if self.thread:
            self.thread.join(timeout=wait_s)
        for th in list(self.prov_threads):
            th.join(timeout=wait_s)

    def _loop(self):
        last_topup = time.time()
        while not self.closed.is_set() and not self.cancel.is_set():
            if self.round():
                continue
            self.initial_done.set()
            due = [st["at"] for st in self.status.values() if st["state"] == "retry_at"]
            next_topup = last_topup + self.topup_s
            wake = min([next_topup] + due)
            if self.kick.wait(max(0.5, wake - time.time())):
                self.kick.clear()
                continue
            if time.time() >= next_topup:                        # top-up: passing shortages / hung types are tried again
                last_topup = time.time()
                with self.lock:
                    for st in self.status.values():
                        if st["state"] == "unavailable":
                            st.update(state="ok", retried_by_topup=S.utc_now(), retried_503=False)
                        elif st["state"] == "capped" and not st.get("held_at_refusal"):
                            # refused while none of the type was held: an account-wide or temporary limit, not a
                            # per-type cap -- availability changes, so the top-up asks again (a refusal costs seconds)
                            st.update(state="ok", retried_by_topup=S.utc_now())

    def round(self) -> bool:
        """One round: plan what the need still asks for and request it in parallel. True if anything was requested."""
        need = int(self.need_fn() or 0)
        if need <= 0:
            return False
        with self.lock:
            reqs = plan_requests(self.goal, need, self.available())
            if self.max_vms:
                reqs = reqs[:max(0, self.max_vms - sum(self.granted.values()) - len(self.inflight))]
            names = []
            for t in reqs:
                self.n += 1
                name = "snl-%s-%s-%s-%d" % (self.job_name, t, self.run_tag, self.n)
                self.inflight[name] = t
                names.append((name, t))
        if not names:
            return False
        self.rounds += 1
        self.echo("[offload] fleet round %d (goal %s): %d vCPU wanted -> asking for %s" % (
            self.rounds, self.goal, need, ", ".join("%s (%d vCPU)" % (SHAPES[t]["label"], SHAPES[t]["vcpu"]) for _, t in names)))
        rnd = self.rounds
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(names)) as pool:
            list(pool.map(lambda nt: self._request(*nt, rnd=rnd), names))
        return True

    def _request(self, name, t, rnd=None):
        sdir = self.sessions_dir / name
        sdir.mkdir(parents=True, exist_ok=True)
        cli = self.client_factory(config=sdir / "colab_config.json")
        if self.reg is not None:
            self.reg.update(name, run_id=self.run_id, role="fleet:%s" % t, state="allocating", config=str(sdir / "colab_config.json"),
                            pid=os.getpid(), host=socket.gethostname(), shape=SHAPES[t]["label"], shape_key=t)
        t0 = time.time()
        rec = {"session": name, "type": t, "flags": SHAPES[t]["flags"], "at": S.utc_now(), "round": rnd}
        try:
            cp = cli.new(name, flags=SHAPES[t]["flags"], timeout=max(self.new_timeout_s, 60.0))
            text = ((cp.stdout or "") + (cp.stderr or "")).strip()
            rec.update(rc=cp.returncode, seconds=round(time.time() - t0, 1), text=text[-300:])
            if cp.returncode == 0:
                rec["outcome"] = "granted"
            elif SL.is_refusal(text):
                rec["outcome"] = "capped"
            elif "503" in text:
                rec["outcome"] = "http_503"
            elif "timed out" in text.lower():
                rec["outcome"] = "timed_out"
            else:
                rec["outcome"] = "failed"
        except C.ColabHung as ex:
            rec.update(rc=None, seconds=round(time.time() - t0, 1), outcome="hung", text=str(ex)[-300:])
        except subprocess.TimeoutExpired as ex:                   # the wall-clock bound (--new-timeout-s)
            rec.update(rc=None, seconds=round(time.time() - t0, 1), outcome="timed_out", text=("TimeoutExpired: %s" % ex)[-300:])
        except Exception as ex:                                   # noqa: BLE001
            rec.update(rc=None, seconds=round(time.time() - t0, 1), outcome="failed", text=("%s: %s" % (type(ex).__name__, ex))[-300:])
        self.attempts.append(rec)
        self.echo("[offload] fleet: %s %s -> %s (%.0f s)%s" % (SHAPES[t]["label"], name, rec["outcome"].upper(), rec["seconds"],
                                                              "" if rec["outcome"] == "granted" else ": " + _short(rec)))
        with self.lock:
            st = self.status.get(t, {"state": "ok"})
            if rec["outcome"] == "granted":
                self.granted[t] = self.granted.get(t, 0) + 1
            elif rec["outcome"] == "capped":
                got = self.slots.type_refusal(t)
                st.update(state="capped", held_at_refusal=got["held"], cap=got["cap"], since=S.utc_now())
            elif rec["outcome"] == "http_503":
                if st.get("retried_503"):
                    st.update(state="unavailable", why="HTTP 503 twice", since=S.utc_now())
                else:
                    st.update(state="retry_at", at=time.time() + self.retry_503_s, retried_503=True)
            else:
                st.update(state="unavailable", why=rec["outcome"], since=S.utc_now())
            self.status[t] = st
        if rec["outcome"] in ("hung", "timed_out", "failed"):     # an unexplained end: was it assigned after all?
            self._late_assignment(cli, name, rec)
        if rec["outcome"] != "granted":
            with self.lock:
                self.inflight.pop(name, None)
            if self.reg is not None:
                self.reg.update(name, state="not_allocated", outcome=rec["outcome"])
            return
        th = threading.Thread(target=self._provision, args=(name, t, cli), name="provision-" + name, daemon=True)
        self.prov_threads.append(th)
        th.start()

    def _provision(self, name, t, cli):
        try:
            self.provision_fn(name, t, cli)
        finally:
            with self.lock:
                self.inflight.pop(name, None)

    def _late_assignment(self, cli, name, rec):
        """A hung / timed-out `new`: did the server assign it after all? Then it is stopped (never billed unseen)."""
        try:
            listing = cli.assignments()
        except Exception:                                         # noqa: BLE001
            listing = None
        rec["sessions_check"] = "unreadable" if listing is None else ("listed" if any(a.get("name") == name for a in listing) else "not listed")
        if listing is not None and any(a.get("name") == name for a in listing):
            try:
                cp = cli.stop(name)
                rec["late_assignment_stopped_rc"] = cp.returncode
            except Exception as ex:                               # noqa: BLE001
                rec["late_assignment_stop_error"] = str(ex)[:200]
            self.echo("[offload] fleet: %s was assigned after the hung request; stopped (check `snl offload sweep`)" % name)

    def note_released(self, t):
        with self.lock:
            self.granted[t] = max(0, self.granted.get(t, 0) - 1)

    def summary(self) -> dict:
        return dict(goal=self.goal, allowed=self.allowed, type_caps=self.type_caps, max_vms=self.max_vms, rounds=self.rounds,
                    status={t: dict(st) for t, st in self.status.items()}, attempts=list(self.attempts))


# --------------------------------------------------------------------------------------------- the supervisor ----
class Fleet:
    """The flat queue over the mixed fleet. `items` are dispatched longest first, the longest to the fastest free slot;
    every VM is polled with one exec; finished items are downloaded and merged at once (`on_item_done`)."""

    def __init__(self, *, job, plan, tar_path, uploaded, opts, client_factory, reg, slots, run_id, goal, items, echo=print,
                 on_item_done=None, on_progress=None, cancel=None):
        self.job = pathlib.Path(job)
        self.plan, self.tar_path, self.uploaded, self.opts = plan, pathlib.Path(tar_path), uploaded, opts
        self.client_factory, self.reg, self.slots, self.run_id, self.goal = client_factory, reg, slots, run_id, goal
        self.items: dict[str, Item] = {it.id: it for it in items}
        self.echo = echo
        self.on_item_done = on_item_done or (lambda fleet, item, vm, folder: True)
        self.on_progress = on_progress or (lambda fleet: None)
        self.cancel = cancel or threading.Event()
        self.vms: dict[str, VM] = {}
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.known = load_durations(job)
        self.poll_s = float(getattr(opts, "fleet_poll_s", DEFAULT_FLEET_POLL_S) or DEFAULT_FLEET_POLL_S)
        self.lost_s = 60.0 * float(getattr(opts, "vm_lost_min", DEFAULT_VM_LOST_MIN) or DEFAULT_VM_LOST_MIN)
        self.keep_for = set()             # item kinds still to come that need a VM after the queue empties (agg)
        self.events: list[dict] = []
        self.allocator: Allocator | None = None
        self.prep_failures: list[dict] = []
        self.fatal: str | None = None                         # the run cannot succeed (a deterministic prepare failure)
        self.t0 = time.time()
        self.po_folder = self.agg_folder = self.agg_tar = self.agg_uploaded = self.agg_failed = None
        self.po_after_agg = self.agg_po_included = False
        for it in self.items.values():
            if it.est_s is None:
                it.est_s = estimate(it, self.known)

    # -- demand ----------------------------------------------------------------------------------------------------
    def demand_vcpu(self) -> int:
        with self.lock:
            return sum(it.width for it in self.items.values() if it.state in ("pending", "running"))

    def need_vcpu(self) -> int:
        """vCPU still wanted: the pending + running items' widths, less the fleet (ready or provisioning) and the
        requests in flight. Never more than the target set at the start (the allocator's cap)."""
        if self.closed.is_set():
            return 0
        with self.lock:
            have = sum(vm.vcpu for vm in self.vms.values() if vm.state in ("provisioning", "ready"))
            infl = 0
            if self.allocator is not None:
                infl = sum(SHAPES[t]["vcpu"] for n, t in list(self.allocator.inflight.items()) if n not in self.vms)
            return max(0, self.demand_vcpu() - have - infl)

    # -- provisioning (allocator thread) -----------------------------------------------------------------------------
    def provision(self, name, key, cli):
        from . import runner as RN
        vm = VM(name, key, cli, pathlib.Path(self.allocator.sessions_dir) / name)
        with self.lock:
            self.vms[name] = vm
        o = self.opts
        phase = "slot"
        try:
            self.slots.hold(name, job=self.job.name, shape_key=key, vcpu=vm.vcpu)
            phase = "endpoint"
            vm.endpoint = cli.endpoint(name)
            self.reg.update(name, state="allocated", endpoint=vm.endpoint, shape=SHAPES[key]["label"], shape_key=key, vcpu=vm.vcpu)
            vm.report["timings"]["alloc_s"] = round(time.time() - vm.t_granted, 1)
            t = time.time()
            phase = "bootstrap"
            boot = cli.exec_code(name, R.bootstrap_script(self.plan["pins"], self._constraints()), timeout=getattr(o, "bootstrap_timeout_s", 1800))
            vm.facts = R.parse_marker(boot.stdout, "VM_FACTS:") or {}
            vm.report.update(vm_facts=vm.facts, vm_freeze=R.parse_marker(boot.stdout, "VM_FREEZE:"), vm_code=R.parse_marker(boot.stdout, "VM_CODE:"))
            if vm.facts.get("vcpus"):
                vm.vcpu = int(vm.facts["vcpus"])
            vm.speed, vm.speed_basis, vm.speed_verified = speed_factor(key, vm.facts.get("cpu_model"))
            vm.report["timings"]["bootstrap_s"] = round(time.time() - t, 1)
            t = time.time()
            phase = "upload"
            vm.report["upload"] = RN.upload_bundle(cli, name, self.tar_path, S.REMOTE_ROOT + "/job_bundle.tar.gz",
                                                   float(getattr(o, "upload_chunk_mb", RN.DEFAULT_UPLOAD_CHUNK_MB) or 0), self.echo)
            vm.report["timings"]["upload_s"] = round(time.time() - t, 1)
            if self.closed.is_set() or self.cancel.is_set():
                raise RuntimeError("the run ended while this VM was being prepared")
            with self.lock:
                vm.state, vm.t_ready = "ready", time.time()
            self.reg.update(name, state="running", launched=S.utc_now(), vcpu=vm.vcpu, cpu_model=vm.facts.get("cpu_model"),
                            vm_code=vm.report.get("vm_code"))
            self._event("vm_ready", vm=name, type=key, vcpu=vm.vcpu, cpu_model=vm.facts.get("cpu_model"),
                        after_s=round(time.time() - self.t0, 1))
            self.echo("[offload] fleet: %s ready -- %s, %d vCPU, %s (speed %.2f, %s)" % (
                name, SHAPES[key]["label"], vm.vcpu, vm.facts.get("cpu_model") or "CPU model n/a", vm.speed, vm.speed_basis))
            self.on_progress(self)
        except BaseException as ex:                               # noqa: BLE001
            vm.report["error"] = "%s: %s" % (type(ex).__name__, ex)
            with self.lock:
                vm.state = "failed"
            self.echo("[offload] fleet: %s could not be prepared (%s); stopping it" % (name, vm.report["error"][:200]))
            self._prepare_failed(vm, key, phase, ex)
            self._stop_vm(vm)

    def _prepare_failed(self, vm, key, phase, ex):
        """Smoke finding (RF-29): a VM that cannot be prepared is not a refusal. A bootstrap that failed in a command
        (pin fetch, pip install: CalledProcessError / non-zero exit status) fails the same way on every VM -> the run
        stops (fatal). So does a second failure of the same phase and error class. The type is never asked for again
        in this run (allocator state prep_failed)."""
        if self.closed.is_set() or self.cancel.is_set():
            return
        text = "%s: %s" % (type(ex).__name__, ex)
        rec = dict(vm=vm.name, type=key, phase=phase, error_class=type(ex).__name__, error=text[-600:], at=S.utc_now())
        deterministic = phase == "bootstrap" and ("CalledProcessError" in text or "non-zero exit status" in text)
        with self.lock:
            self.prep_failures.append(rec)
            same = [r for r in self.prep_failures if (r["phase"], r["error_class"]) == (phase, rec["error_class"])]
            if self.fatal is None and (deterministic or len(same) >= 2):
                self.fatal = ("%s could not be prepared (%s, %s)%s: %s" % (
                    vm.name, phase, rec["error_class"],
                    " -- a command in the VM bootstrap failed, which fails the same way on every VM" if deterministic
                    else " -- %d VMs failed the same way" % len(same), text[-300:]))
        self._event("prepare_failed", vm=vm.name, type=key, phase=phase, error_class=rec["error_class"], deterministic=deterministic)
        if self.allocator is not None:
            self.allocator.prep_failed(key, rec)

    def _constraints(self):
        return pathlib.Path(self.plan["constraints"]["path"]).read_text(encoding="utf-8")

    # -- dispatch ----------------------------------------------------------------------------------------------------
    def _argv(self, item: Item, width: int) -> list[str]:
        a = [S.REMOTE_PY, "-m", "snl", "run", "__JOB_DIR__", "--only", *item.steps]
        if "steltic" in self.plan["pins"]:
            a += ["--steltic-engine", S.REMOTE_REPOS + "/steltic/steel_engine"]
        ra = list(self.plan["remote_args"])
        k, clean = 0, []
        while k < len(ra):                                        # the item's own worker count replaces any --parallel
            if ra[k] == "--parallel":
                k += 2
                continue
            if ra[k].startswith("--parallel="):
                k += 1
                continue
            clean.append(ra[k])
            k += 1
        a += ["--parallel", str(width)] + clean
        if item.kind == "agg":
            a.append("--resume")
        return a

    def dispatch(self) -> int:
        """Start pending items on free slots: longest first; each on the fastest VM with room (ties: most room)."""
        launches: dict[str, list] = {}
        with self.lock:
            ready = [vm for vm in self.vms.values() if vm.state == "ready"]
            if not ready:
                return 0
            free = {vm.name: vm.free() for vm in ready}
            biggest = max(vm.vcpu for vm in ready)
            pend = sorted((it for it in self.items.values() if it.state == "pending"), key=lambda it: (-it.est_s, it.id))
            for it in pend:
                want = it.width if it.kind != "agg" else 1
                if it.kind == "po":
                    want = min(NSP_WIDTH, biggest)
                cands = [vm for vm in ready if free[vm.name] >= want and (it.kind != "agg" or not vm.running)]
                if not cands:
                    continue
                vm = max(cands, key=lambda v: (v.speed, free[v.name], -v.cu_h)) if it.kind != "agg" else \
                    min(cands, key=lambda v: (v.cu_h, -v.speed, -v.vcpu))
                width = vm.vcpu if it.kind == "agg" else want
                it.width = width
                free[vm.name] -= width
                it.state, it.vm, it.attempts, it.t_start = "running", vm.name, it.attempts + 1, time.time()
                it.history.append(dict(vm=vm.name, type=vm.key, start=S.utc_now()))
                vm.running[it.id] = it
                launches.setdefault(vm.name, []).append(it)
        n = 0
        if launches:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(launches)) as pool:
                for k in pool.map(lambda kv: self._launch(self.vms[kv[0]], kv[1]), launches.items()):
                    n += k
            self.on_progress(self)
        return n

    def _launch(self, vm: VM, items: list) -> int:
        specs = [dict(id=it.id, argv=self._argv(it, it.width), env=dict(it.env), width=it.width) for it in items]
        bundle = S.REMOTE_ROOT + ("/agg_bundle.tar.gz" if any(it.kind == "agg" for it in items) else "/job_bundle.tar.gz")
        try:
            if any(it.kind == "agg" for it in items):             # the aggregation bundle (inputs + every record) goes first
                from . import runner as RN
                RN.upload_bundle(vm.cli, vm.name, self.agg_tar, bundle, float(getattr(self.opts, "upload_chunk_mb", RN.DEFAULT_UPLOAD_CHUNK_MB) or 0), self.echo)
            cleanup, vm.cleanup = list(vm.cleanup), []
            cp = vm.cli.exec_code(vm.name, R.fleet_launch_script(self.plan["job_name"], specs, self.plan["pythonpath"], bundle, cleanup), timeout=1800)
            got = R.parse_marker(cp.stdout, "FLEET_LAUNCHED:") or {}
            missing = [it for it in items if it.id not in got]
            if missing:
                raise C.ColabError("launch on %s did not confirm %s" % (vm.name, ", ".join(it.id for it in missing)))
            self.echo("[offload] fleet: %s started %s" % (vm.name, ", ".join("%s%s" % (it.id, "" if it.width == 1 else " (%d workers)" % it.width) for it in items)))
            for it in items:
                self._event("start", item=it.id, vm=vm.name, type=vm.key, width=it.width, est_s=round(it.est_s))
            return len(items)
        except Exception as ex:                                   # noqa: BLE001 -- back to the queue
            self.echo("[offload] fleet: launch on %s failed (%s: %s); the items go back to the queue" % (vm.name, type(ex).__name__, str(ex)[:200]))
            with self.lock:
                for it in items:
                    vm.running.pop(it.id, None)
                    it.state, it.vm = "pending", None
                    it.attempts -= 1
                    it.history.append(dict(vm=vm.name, launch_failed=str(ex)[:200]))
            return 0

    # -- polling -----------------------------------------------------------------------------------------------------
    def poll(self):
        with self.lock:
            busy = [vm for vm in self.vms.values() if vm.state == "ready" and (vm.running or vm.unreceived)]
        if not busy:
            return
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(busy)) as pool:
            list(pool.map(self._poll_vm, busy))
        self.on_progress(self)

    def _poll_vm(self, vm: VM):
        from . import runner as RN
        ids = sorted(set(vm.running) | vm.unreceived)
        is_agg = any((self.items.get(i) is not None and self.items[i].kind == "agg") for i in ids)
        uploaded = self.agg_uploaded if (is_agg and self.agg_uploaded) else self.uploaded   # the records sent up are not returned
        code = R.fleet_poll_script(self.plan["job_name"], ids, uploaded, S.REMOTE_ROOT + "/fleet_out.tar.gz")
        st = self._status(vm, code)
        if st is None:
            return
        items = st.get("items") or {}
        finished = [iid for iid, s in items.items() if s.get("packed")]
        for iid, s in items.items():
            if s.get("missing") and iid in vm.running:            # never started there (a lost launch): back to the queue
                self._requeue(vm, vm.running[iid], "not found on the VM")
        if not finished or not st.get("tar"):
            return
        local = vm.sdir / "fleet_out.tar.gz"
        try:
            RN.download_with_retry(vm.cli, vm.name, S.REMOTE_ROOT + "/fleet_out.tar.gz", local, self.echo, attempts=3,
                                   backoff_s=float(getattr(self.opts, "retry_backoff_s", RN.DEFAULT_RETRY_BACKOFF_S) or RN.DEFAULT_RETRY_BACKOFF_S))
            tmp = vm.sdir / "_fleet_in"
            if tmp.exists():
                import shutil
                shutil.rmtree(tmp, ignore_errors=True)
            RN._extract(local, tmp)
        except Exception as ex:                                   # noqa: BLE001 -- packed again at the next poll
            vm.unreceived.update(finished)
            vm.recv_failures += 1
            if vm.recv_failures >= MAX_RECEIVE_FAILURES:
                self._lose(vm, "results could not be downloaded in %d polls (%s)" % (vm.recv_failures, str(ex)[:160]))
                for iid in finished:                              # finished there but never received: run again elsewhere
                    it = self.items.get(iid)
                    if it is not None and it.state == "running":
                        self._requeue(vm, it, "results not received")
                return
            self.echo("[offload] fleet: results of %s from %s not received yet (%s); retried at the next poll" % (", ".join(finished), vm.name, str(ex)[:200]))
            return
        vm.recv_failures = 0
        for iid in finished:
            it = self.items.get(iid)
            if it is None:
                continue
            s = items[iid]
            dest = vm.sdir / "items" / iid
            src = tmp / iid
            if dest.exists():
                import shutil
                shutil.rmtree(dest, ignore_errors=True)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if src.exists():
                src.replace(dest)
            else:
                dest.mkdir(parents=True, exist_ok=True)
            self._finish(vm, it, s, dest)

    def _status(self, vm: VM, code: str):
        """One FLEET_STATUS (retried with backoff); a VM that stays unreachable, or is no longer listed, is lost."""
        t0, delay, last = time.time(), float(getattr(self.opts, "retry_backoff_s", 30.0) or 30.0), None
        while not self.cancel.is_set():
            try:
                cp = vm.cli.exec_code(vm.name, code, timeout=900, stream=False)
                st = R.parse_marker(cp.stdout, "FLEET_STATUS:")
                if st is not None:
                    return st
                last = "no FLEET_STATUS marker"
            except Exception as ex:                               # noqa: BLE001
                last = "%s: %s" % (type(ex).__name__, ex)
            listing = None
            try:
                listing = vm.cli.assignments()
            except Exception:                                     # noqa: BLE001
                pass
            gone = listing is not None and not any(a.get("name") == vm.name or (vm.endpoint and a.get("endpoint") == vm.endpoint) for a in listing)
            if gone or time.time() + delay - t0 > self.lost_s:
                self._lose(vm, "not listed by `colab sessions`" if gone else "unreachable for %.0f min (%s)" % ((time.time() - t0) / 60, last))
                return None
            self.echo("[offload] fleet: poll of %s failed (%s); retrying in %.0f s" % (vm.name, last, delay))
            if self.cancel.wait(delay):
                return None
            delay = min(delay * 2, 600.0)
        return None

    def _finish(self, vm: VM, it: Item, s: dict, folder: pathlib.Path):
        ok = s.get("returncode") == 0
        why = None if ok else ("exit code %s" % s.get("returncode") if s.get("returncode") is not None else "ended without an exit code")
        if ok:
            try:
                ok = bool(self.on_item_done(self, it, vm, folder))
                if not ok:
                    why = "its results were incomplete (see %s)" % folder
            except Exception as ex:                               # noqa: BLE001
                ok, why = False, "merge failed: %s: %s" % (type(ex).__name__, ex)
        with self.lock:
            vm.running.pop(it.id, None)
            vm.unreceived.discard(it.id)
            vm.cleanup.append(it.id)
            it.t_end = time.time()
            it.returncode = s.get("returncode")
            secs = (s.get("ended") or time.time()) - (s.get("started") or it.t_start or time.time())
            it.history[-1].update(end=S.utc_now(), seconds=round(secs, 1), returncode=it.returncode, ok=ok, why=why)
            if ok:
                it.state = "done"
                self.known[it.id if it.kind != "po" else "po"] = round(secs * vm.speed, 1)    # reference seconds
                S.write_json(S.offload_dir(self.job) / DURATIONS, self.known)
            elif it.attempts < MAX_ITEM_ATTEMPTS:
                it.state, it.vm = "pending", None
            else:
                it.state = "failed"
        self._event("done" if ok else "item_failed", item=it.id, vm=vm.name, seconds=round(secs, 1), why=why)
        self.echo("[offload] fleet: %s on %s %s (%.0f s)%s" % (it.id, vm.name, "done" if ok else "FAILED", secs,
                  "" if ok else ": %s%s" % (why, " -- queued again" if it.state == "pending" else " -- no attempt left")))

    def _requeue(self, vm: VM, it: Item, why: str):
        with self.lock:
            vm.running.pop(it.id, None)
            if it.state == "running":
                it.state, it.vm = "pending", None
                it.attempts = max(0, it.attempts - 1)             # a lost VM is not the item's failure
                it.history[-1].update(requeued=why, at=S.utc_now())
        self._event("requeued", item=it.id, vm=vm.name, why=why)

    def _lose(self, vm: VM, why: str):
        with self.lock:
            vm.state = "lost"
            vm.report["lost"] = why
            items = list(vm.running.values())
        for it in items:
            self._requeue(vm, it, "VM lost: " + why)
        self._event("vm_lost", vm=vm.name, why=why, requeued=[it.id for it in items])
        self.echo("[offload] fleet: %s LOST (%s); %s back to the queue" % (vm.name, why, ", ".join(it.id for it in items) or "no item"))
        if self.allocator is not None:
            self.allocator.note_released(vm.key)
            self.allocator.kick.set()

    # -- release -----------------------------------------------------------------------------------------------------
    def release_idle(self, keep_one: bool):
        """Stop every idle VM no pending item can use. With `keep_one` (the aggregation is still to come) the cheapest
        idle VM is kept."""
        with self.lock:
            pend = [it for it in self.items.values() if it.state == "pending"]
            idle = [vm for vm in self.vms.values() if vm.state == "ready" and not vm.running and not vm.unreceived]
            if pend or not idle:
                return
            idle.sort(key=lambda v: (v.cu_h, -v.speed, -v.vcpu))       # cheapest; among equals the faster host (smoke)
            drop = idle[1:] if keep_one else idle
        for vm in drop:
            self.echo("[offload] fleet: %s idle, no work left for it: stopping" % vm.name)
            self._stop_vm(vm)

    def _stop_vm(self, vm: VM):
        from . import runner as RN
        if vm.state in ("stopped",):
            return
        try:
            res = RN.stop_and_confirm(vm.cli, vm.name, vm.endpoint, self.reg, self.echo)
        except Exception as ex:                                   # noqa: BLE001
            res = {"stop_confirmed": False, "stop_check": "%s: %s" % (type(ex).__name__, ex)}
        vm.report.update(res)
        vm.report["timings"]["vm_s"] = round(time.time() - vm.t_granted, 1)
        with self.lock:
            vm.state = "stopped" if res.get("stop_confirmed") else vm.state
            vm.report["stopped"] = S.utc_now()
        if res.get("stop_confirmed"):
            self.slots.release(vm.name)
            if self.allocator is not None:
                self.allocator.note_released(vm.key)
        self._event("vm_stopped", vm=vm.name, confirmed=bool(res.get("stop_confirmed")))

    def stop_all(self):
        with self.lock:
            vms = [vm for vm in self.vms.values() if vm.state in ("ready", "lost", "provisioning")]
        for vm in vms:
            self._stop_vm(vm)

    # -- records ----------------------------------------------------------------------------------------------------
    def _event(self, kind, **kw):
        with self.lock:
            self.events.append(dict(kw, event=kind, at=S.utc_now(), t_s=round(time.time() - self.t0, 1)))

    def snapshot(self) -> dict:
        with self.lock:
            vms = [vm.describe() | {"running": sorted(vm.running), "report": {k: v for k, v in vm.report.items() if k not in ("vm_freeze",)}}
                   for vm in self.vms.values()]
            return dict(goal=self.goal, vms=vms, items={k: it.as_dict() for k, it in self.items.items()},
                        vcpu_peak=max([0] + [sum(v["vcpu"] for v in vms if v["state"] in ("ready",))]),
                        events=self.events[-400:], allocator=self.allocator.summary() if self.allocator else None,
                        prepare_failures=list(self.prep_failures), fatal=self.fatal)

    def counts(self) -> dict:
        with self.lock:
            out = {}
            for it in self.items.values():
                out[it.state] = out.get(it.state, 0) + 1
            return out
