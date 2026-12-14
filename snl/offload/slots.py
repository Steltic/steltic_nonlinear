"""RF-17: an account-wide Colab slot queue shared by every `snl offload run` on this computer.

Ex8 (2026-12-12): the loop 0 aggregation was refused ("Allocation refused (precondition failed)") while the three loop 1
VMs held the account's concurrent-session limit, and Ex12 / Ex13 will run at the same time. This module keeps one shared
registry so that concurrent jobs queue for the session limit instead of failing:

* the registry file -- $SNL_OFFLOAD_SLOTS, else $SNL_JOBS/_colab_offload/slots.json, else ~/.steltic/colab_offload_slots.json
  -- holds the VMs that hold a slot ("holders"), the slices waiting for one ("waiters", served in ticket order) and the
  detected session limit;
* when the registry lives under $SNL_JOBS, VMs recorded in the per-job registries (<job>/colab_offload/sessions.json) by
  runners that do not use this queue (an older checkout) also count as holders while their runner is alive;
* the session limit is never hard-coded: it is unknown until the first refusal, and is then the number of active
  assignments on the account at that refusal (`colab sessions`; the registry count when the listing fails). An
  allocation that succeeds above the recorded limit raises it. --session-limit / $SNL_COLAB_SESSION_LIMIT overrides.

RF-29 (2026-12-14, measured): Colab's concurrency caps are PER MACHINE TYPE (standard CPU 3, High-RAM CPU 3, each
accelerator 1 at the time of the trial), not one account-wide number. The registry therefore also keeps, per type, the
cap discovered from a "precondition failed" refusal of that type (`types`), and fleet VMs hold a slot under their type.
A fleet VM stays counted after its runner dies until it is confirmed stopped (or 24 h pass), so a second job does not
ask for a type that is still taken by VMs left running.

No network here; the caller passes the counts it read from `colab sessions`."""
from __future__ import annotations

import os
import pathlib
import socket
import threading
import time

from . import settings as S

SLOTS_ENV = "SNL_OFFLOAD_SLOTS"
LIMIT_ENV = "SNL_COLAB_SESSION_LIMIT"
REFUSAL_MARKERS = ("precondition failed", "allocation refused", "too many active sessions")
LOCK_STALE_S = 30.0
OTHER_HOST_TTL_S = 24 * 3600.0
_tlock = threading.Lock()


class SlotWaitTimeout(RuntimeError):
    pass


def is_refusal(text: str) -> bool:
    t = (text or "").lower()
    return any(m in t for m in REFUSAL_MARKERS)


def registry_path() -> pathlib.Path:
    if os.environ.get(SLOTS_ENV):
        return pathlib.Path(os.environ[SLOTS_ENV])
    if os.environ.get("SNL_JOBS"):
        return pathlib.Path(os.environ["SNL_JOBS"]) / "_colab_offload" / "slots.json"
    return pathlib.Path.home() / ".steltic" / "colab_offload_slots.json"


def _jobs_root() -> pathlib.Path | None:
    """Per-job registries are scanned only when the slot registry is the $SNL_JOBS one (not an explicit file)."""
    if os.environ.get(SLOTS_ENV) or not os.environ.get("SNL_JOBS"):
        return None
    return pathlib.Path(os.environ["SNL_JOBS"])


def _alive(pid) -> bool:
    from .runner import pid_alive                     # lazy: runner imports this module
    return pid_alive(pid)


DEAD_RUNNER_HOLD_S = 24 * 3600.0     # S8: a dead runner's unconfirmed VM counts as a holder for this long (VM lifetime)


def _recent(stamp, within_s) -> bool:
    import datetime as _dt
    if not stamp:
        return False
    try:
        t = _dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return False
    if t.tzinfo is None:
        t = t.replace(tzinfo=_dt.timezone.utc)
    return (_dt.datetime.now(_dt.timezone.utc) - t).total_seconds() <= within_s


class SlotRegistry:
    def __init__(self, path=None, override_limit: int | None = None):
        self.path = pathlib.Path(path) if path else registry_path()
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        env = os.environ.get(LIMIT_ENV)
        self.override = override_limit or (int(env) if env and env.isdigit() and int(env) > 0 else None)
        self.host = socket.gethostname()

    # -- file lock (cross-process; the thread lock serialises this process) ----------------------------------------
    def _locked(self, fn):
        with _tlock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            t0 = time.time()
            while True:
                try:
                    fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    os.write(fd, str(os.getpid()).encode())
                    os.close(fd)
                    break
                except FileExistsError:
                    try:
                        if time.time() - self.lock_path.stat().st_mtime > LOCK_STALE_S:
                            os.unlink(self.lock_path)
                            continue
                    except OSError:
                        pass
                    if time.time() - t0 > 120:
                        raise RuntimeError("slot registry lock %s held for over 120 s" % self.lock_path)
                    time.sleep(0.05)
            try:
                d = S.read_json(self.path, None) or {}
                d.setdefault("schema", "snl-offload-slots-1")
                d.setdefault("holders", {})
                d.setdefault("waiters", {})
                d.setdefault("limit", None)
                self._prune(d)
                out = fn(d)
                S.write_json(self.path, d)
                return out
            finally:
                try:
                    os.unlink(self.lock_path)
                except OSError:
                    pass

    def _live(self, e) -> bool:
        if e.get("until_stopped"):                     # RF-29: a fleet VM counts until it is confirmed stopped (TTL 24 h)
            try:
                import datetime
                return time.time() - datetime.datetime.fromisoformat(e.get("since")).timestamp() < OTHER_HOST_TTL_S
            except (TypeError, ValueError):
                return False
        if e.get("host") == self.host:
            return _alive(e.get("pid"))
        try:
            import datetime
            age = time.time() - datetime.datetime.fromisoformat(e.get("updated") or e.get("since")).timestamp()
        except (TypeError, ValueError):
            return False
        return age < OTHER_HOST_TTL_S

    def _prune(self, d) -> None:
        for key in ("holders", "waiters"):
            for s in [s for s, e in d[key].items() if not self._live(e)]:
                d[key].pop(s, None)

    def _foreign(self, d) -> dict:
        """VMs of per-job registries under $SNL_JOBS (runners without this queue) that hold a slot."""
        root = _jobs_root()
        out = {}
        if root is None or not root.is_dir():
            return out
        for p in S.find_offload_registries(root):                 # RF-29: nested loop folders too
            try:
                reg = S.read_json(p, {}) or {}
            except (ValueError, OSError):
                continue
            for name, e in (reg.get("sessions") or {}).items():
                if name in d["holders"] or name in d["waiters"] or not e.get("endpoint") or e.get("state") == "stop_confirmed":
                    continue
                if e.get("host") == self.host and _alive(e.get("pid")):
                    out[name] = {"job": p.parent.parent.name, "state": e.get("state"), "shape_key": e.get("shape_key")}
                elif _recent(e.get("updated") or e.get("created"), DEAD_RUNNER_HOLD_S):
                    # RF-29 / S8: a VM whose runner died (or runs elsewhere) and that was never confirmed stopped may still
                    # be up and holding a Colab slot -- counted until it is stopped (recover / sweep --stop) or its entry
                    # is older than the longest Colab VM lifetime
                    out[name] = {"job": p.parent.parent.name, "state": e.get("state"), "shape_key": e.get("shape_key"),
                                 "runner": "gone"}
        return out

    def _limit(self, d):
        return self.override or d.get("limit")

    # -- public ------------------------------------------------------------------------------------------------------
    def snapshot(self) -> dict:
        def f(d):
            foreign = self._foreign(d)
            lim = self._limit(d)
            held = len(d["holders"]) + len(foreign)
            return {"path": str(self.path), "limit": lim, "limit_source": "override" if self.override else d.get("limit_source"),
                    "held": held, "holders": sorted(d["holders"]), "foreign_holders": sorted(foreign),
                    "waiting": len(d["waiters"]), "free": (None if lim is None else max(0, lim - held))}
        return self._locked(f)

    def free_now(self, n_server: int | None = None) -> int | None:
        """Free slots now (None while the limit is unknown); n_server = assignments listed by `colab sessions`."""
        snap = self.snapshot()
        if snap["limit"] is None:
            return None
        held = max(snap["held"], n_server or 0)
        return max(0, snap["limit"] - held)

    def acquire(self, session, *, job, role, ticket, deadline, cancel=None, poll_s=30.0, echo=print) -> float:
        """Block until this slice may allocate a VM (ticket order across all jobs); returns the seconds waited."""
        t0 = time.time()
        told = [False]

        def f(d):
            d["waiters"].setdefault(session, {"session": session, "job": job, "role": role, "ticket": list(ticket),
                                              "pid": os.getpid(), "host": self.host, "since": S.utc_now()})
            d["waiters"][session]["updated"] = S.utc_now()
            lim = self._limit(d)
            held = len(d["holders"]) + len(self._foreign(d))
            order = sorted(d["waiters"].values(), key=lambda e: (list(e.get("ticket") or []), e["session"]))
            pos = [e["session"] for e in order].index(session)
            if lim is None or pos < lim - held:
                d["waiters"].pop(session, None)
                d["holders"][session] = {"session": session, "job": job, "role": role, "pid": os.getpid(), "host": self.host,
                                         "since": S.utc_now(), "updated": S.utc_now()}
                return None
            return {"limit": lim, "held": held, "ahead": pos}

        while True:
            busy = self._locked(f)
            if busy is None:
                return round(time.time() - t0, 1)
            if not told[0]:
                echo("[offload] %s waits for a Colab slot (account limit %s, %d held, %d ahead in the queue; registry %s)"
                     % (session, busy["limit"], busy["held"], busy["ahead"], self.path))
                told[0] = True
            if time.time() + poll_s > deadline:
                self.release(session)
                raise SlotWaitTimeout("no Colab slot for %s within the allocation wait cap (%.0f min waited; account limit %s, "
                                      "%d held)" % (session, (time.time() - t0) / 60, busy["limit"], busy["held"]))
            if cancel is not None and cancel.wait(poll_s):
                self.release(session)
                from .runner import Cancelled
                raise Cancelled("cancelled on this computer while %s waited for a Colab slot" % session)
            if cancel is None:
                time.sleep(poll_s)

    def release(self, session) -> None:
        def f(d):
            d["holders"].pop(session, None)
            d["waiters"].pop(session, None)
        self._locked(f)

    def record_refusal(self, session, n_server: int | None) -> dict:
        """An allocation was refused: the limit is the number of slots in use at the refusal (excluding this slice)."""
        def f(d):
            others = len([s for s in d["holders"] if s != session]) + len(self._foreign(d))
            n = n_server if n_server is not None else others
            if n and n > 0:
                d["limit"] = int(n)
                d["limit_source"] = "refusal at %s with %d active (%s)" % (S.utc_now(), n, "colab sessions" if n_server is not None else "registry")
            d["refusals"] = int(d.get("refusals", 0)) + 1
            return {"limit": self._limit(d), "active": n}
        return self._locked(f)

    def note_allocated(self, session) -> None:
        """A VM was allocated: raise a recorded limit that this allocation shows to be too low."""
        def f(d):
            if session in d["holders"]:
                d["holders"][session]["updated"] = S.utc_now()
            held = len(d["holders"]) + len(self._foreign(d))
            if d.get("limit") is not None and held > d["limit"]:
                d["limit"] = held
                d["limit_source"] = "allocation succeeded at %s with %d held" % (S.utc_now(), held)
        self._locked(f)

    # -- RF-29: per machine type ---------------------------------------------------------------------------------
    def types(self) -> dict:
        """{type: {"cap": discovered cap or None, "source", "held": VMs holding a slot of this type (all jobs)}}."""
        def f(d):
            out = {k: dict(v, held=0) for k, v in (d.get("types") or {}).items()}
            for e in d["holders"].values():
                t = e.get("shape_key")
                if t:
                    out.setdefault(t, {"cap": None}).setdefault("held", 0)
                    out[t]["held"] = out[t].get("held", 0) + 1
            return out
        return self._locked(f)

    def hold(self, session, *, job, shape_key, vcpu=None, pid=None) -> None:
        """A fleet VM was granted: it holds a slot of its type until release() (after the confirmed stop)."""
        def f(d):
            d["holders"][session] = {"session": session, "job": job, "role": "fleet", "shape_key": shape_key, "vcpu": vcpu,
                                     "pid": pid or os.getpid(), "host": self.host, "since": S.utc_now(), "updated": S.utc_now(),
                                     "until_stopped": True}
            t = d.setdefault("types", {}).setdefault(shape_key, {"cap": None})
            held = sum(1 for e in d["holders"].values() if e.get("shape_key") == shape_key)
            if t.get("cap") is not None and held > t["cap"]:     # an allocation above the recorded cap raises it
                t["cap"] = held
                t["source"] = "allocation succeeded at %s with %d held" % (S.utc_now(), held)
        self._locked(f)

    def type_refusal(self, shape_key) -> dict:
        """A "precondition failed" refusal of this type: its cap is the number of this type's VMs held now (all jobs on
        this computer), never below 1 when VMs are held. Returns {"cap", "held"}."""
        def f(d):
            held = sum(1 for e in d["holders"].values() if e.get("shape_key") == shape_key)
            t = d.setdefault("types", {}).setdefault(shape_key, {"cap": None})
            t["refusals"] = int(t.get("refusals", 0)) + 1
            t["last_refusal"] = S.utc_now()
            if held > 0:
                t["cap"] = held
                t["source"] = "refusal at %s with %d of this type held" % (S.utc_now(), held)
            return {"cap": t.get("cap"), "held": held}
        return self._locked(f)

