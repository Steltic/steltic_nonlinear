"""RF-4: streamed NLRHA aggregation and the free-memory preflight that routes it.

(a) Streaming. A saved record (nlrha/records/r<i>.pkl) holds the record's full result. Its viewer frames (the time
    histories every 0.1 s: storey master displacements, brace axial deformation, hinge rotations, ground acceleration)
    are 90-95 % of it in memory (Ex8: 86 MB of a 23 MB file in memory, 4.7 MB without the frames). Nothing in the 16.4
    evaluation, the report or the package reads the frames; only the 3-D viewer plays them. `slim()` therefore keeps
    every peak, envelope, statistic and hinge specification and replaces the frames by a reference to the record file
    and a small summary (dt, PGA, tag lists); the viewer loads the frames of one record at a time (`frames_of()`) and
    writes them straight into the page. The acceptance numbers are those of the full results: the evaluation reads the
    same fields.

(b) Preflight. `preflight()` estimates the peak memory of the aggregation from the record files on disk and compares
    the free physical memory with  floor + estimate:
        estimate = 0.6 GB (model, report figures, viewer page)
                 + 0.25 x (sum of the record files)      the slim records held for the evaluation
                 + 4.0  x (largest record file)          one full record while it is loaded and slimmed
                 + 0.5  x (sum of the record files)      the viewer's frames text (upper bound)
        floor    = SNL_AGG_FLOOR_GB (default 2.8 GB, the memguard stop level of the Steltic memory rules)
    (factors measured on the Ex8 records: in-memory full record 3.7 x its file, slim 0.20 x, frames JSON 0.46 x).
    Route `auto` aggregates here when free >= floor + estimate and otherwise stops with AGG_ROUTE_RC after every record
    is saved, so `snl run` can hand the aggregation to an offload VM (tier 1, NLRHA_RESUME_ONLY=1). `offload` always
    hands it over; `local` never checks. Where the free memory cannot be read the run aggregates here (disclosed).
"""
from __future__ import annotations

import ctypes
import json
import os
import pickle
import sys
import time

AGG_ROUTE_RC = 75                       # nlrha run: the aggregation is to run elsewhere (every record is saved)
ROUTES = ("auto", "local", "offload")
FLOOR_GB_DEFAULT = 2.8
BASE_GB = 0.6
SLIM_FACTOR = 0.25
FULL_FACTOR = 4.0
VIEWER_FACTOR = 0.5
ROUTE_FILE = "agg_route.json"


# ------------------------------------------------------------------------------------------------ (a) streaming
def frames_meta(F):
    """What the viewer needs from a record's frames without the histories: the frame step, the PGA used for the
    playback scale and the brace / hinge tag lists (same expressions as viewer3d)."""
    t = F.get("t") or []
    ag = F.get("ag") or []
    pga = max((max(abs(a[0]), abs(a[1])) for a in ag), default=1.0) or 1.0
    return dict(dt=(t[1] - t[0]) if len(t) > 1 else 0.1, pga=pga, n=len(t), brace_tags=list(F.get("brace_tags") or []),
                hinge_tags=list(F.get("hinge_tags") or []), has_hinge=bool(F.get("hinge")))


def slim(result, rel_file=None, key=None):
    """The record result without its frames (a shallow copy; the input is not changed). rel_file: the record file
    relative to the NLRHA output folder; key: the resume key it was saved with (checked when the frames are read
    back). Results without frames (failed records, older tests) come back unchanged."""
    if not isinstance(result, dict) or "frames" not in result:
        return result
    r = {k: v for k, v in result.items() if k != "frames"}
    r["frames_ref"] = dict(file=(rel_file.replace(os.sep, "/") if rel_file else None), key=key, **frames_meta(result["frames"] or {}))
    return r


def has_frames(r):
    return bool(r) and ("frames" in r or bool((r.get("frames_ref") or {}).get("file")))


def frames_of(r, outdir):
    """The frames of a record: inline (results written before RF-4), else read from its record file under `outdir`.
    None when the file is missing, unreadable or was overwritten by a run with other inputs (the viewer then skips the
    record and says so)."""
    if "frames" in r:
        return r["frames"]
    ref = r.get("frames_ref") or {}
    if not ref.get("file") or not outdir:
        return None
    p = os.path.join(outdir, ref["file"])
    try:
        with open(p, "rb") as f:
            d = pickle.load(f)
    except Exception:                                              # noqa: BLE001
        return None
    if ref.get("key") is not None and d.get("key") != ref["key"]:
        return None
    return (d.get("result") or {}).get("frames")


# ------------------------------------------------------------------------------------------------ (b) preflight
class _MEMSTAT(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def free_memory_gb():
    """Free physical memory in GB (2**30): SNL_FREE_MEM_GB (tests / a fixed figure) > Windows GlobalMemoryStatusEx >
    Linux /proc/meminfo MemAvailable; None when it cannot be read."""
    v = os.environ.get("SNL_FREE_MEM_GB")
    if v:
        try:
            return float(v)
        except ValueError:
            pass
    if sys.platform == "win32":
        try:
            m = _MEMSTAT(); m.dwLength = ctypes.sizeof(_MEMSTAT)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return m.ullAvailPhys / 2 ** 30
        except Exception:                                          # noqa: BLE001
            return None
        return None
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024 / 2 ** 30
    except OSError:
        return None
    return None


def floor_gb():
    try:
        return float(os.environ.get("SNL_AGG_FLOOR_GB") or FLOOR_GB_DEFAULT)
    except ValueError:
        return FLOOR_GB_DEFAULT


def estimate_gb(file_sizes):
    """Peak memory (GB) of an aggregation over record files of these sizes (bytes); see the module text."""
    s = [float(x) for x in file_sizes if x]
    tot, big = sum(s), max(s, default=0.0)
    return (BASE_GB * 2 ** 30 + SLIM_FACTOR * tot + FULL_FACTOR * big + VIEWER_FACTOR * tot) / 2 ** 30


def route_arg(value=None):
    """--agg-route value, else SNL_AGG_ROUTE, else auto."""
    v = str(value or os.environ.get("SNL_AGG_ROUTE") or "auto").strip().lower()
    if v not in ROUTES:
        raise ValueError("--agg-route must be one of %s, not %r" % (", ".join(ROUTES), v))
    return v


def preflight(route, file_sizes, stage="aggregation"):
    """dict(route, decision: local|offload, free_gb, need_gb, floor_gb, estimate_gb, n_files, files_gb, reason, stage)."""
    est = estimate_gb(file_sizes); fl = floor_gb(); need = fl + est
    free = free_memory_gb() if route != "local" else None
    d = dict(route=route, stage=stage, n_files=len([x for x in file_sizes if x]), files_gb=round(sum(file_sizes) / 2 ** 30, 3),
             estimate_gb=round(est, 2), floor_gb=fl, need_gb=round(need, 2), free_gb=(round(free, 2) if free is not None else None),
             at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    if route == "local":
        d.update(decision="local", reason="--agg-route local: no memory check")
    elif route == "offload":
        d.update(decision="offload", reason="--agg-route offload: the aggregation runs on an offload VM")
    elif free is None:
        d.update(decision="local", reason="free memory could not be read on this computer: aggregating here (disclosed)")
    elif free >= need:
        d.update(decision="local", reason="free %.2f GB >= floor %.2f GB + estimate %.2f GB" % (free, fl, est))
    else:
        d.update(decision="offload", reason="free %.2f GB < floor %.2f GB + estimate %.2f GB: local memory is short" % (free, fl, est))
    return d


def record_route(outdir, d):
    """Write <out>/agg_route.json (read by snl run and the report)."""
    os.makedirs(outdir, exist_ok=True)
    p = os.path.join(outdir, ROUTE_FILE)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    return p


def read_route(outdir):
    try:
        with open(os.path.join(outdir, ROUTE_FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
