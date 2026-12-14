"""Python scripts executed ON the Colab VM through `colab exec -f` (generated here; nothing runs locally).

* bootstrap: Python 3.12 venv (uv), the pinned repositories at their exact commits, `uv pip install -c constraints`,
  then one line each of VM facts, the frozen package list and the NLRHA code fingerprint;
* launch:   unpack the bundle into /content/work/<job> and start the solver detached (it survives a dropped exec);
* poll:     stream new log text for up to N seconds; tar new NLRHA record checkpoints; when the solver has finished,
            tar the results -- files that were uploaded and are unchanged are left out, uploaded files that the run
            changed (e.g. design/calc_package.json with the DDM block) are returned under _changed_inputs/ so the local
            copy is never overwritten.
Markers printed for the local side: VM_FACTS:, VM_FREEZE:, VM_CODE:, LAUNCHED:, POLL_STATUS:.
"""
from __future__ import annotations

import json

from . import settings as S


# RF-26(c): the local watchdog kills a colab call that prints nothing for $SNL_COLAB_IDLE_MIN (default 5 min). Scripts that can
# be silent for long (pip install, tar of a large job folder, joining a large bundle) print a line every 60 s.
HEARTBEAT = """import threading as _hb_t, time as _hb_time
def _hb_beat():
    while True:
        _hb_time.sleep(60); print("[vm alive]", flush=True)
_hb_t.Thread(target=_hb_beat, daemon=True).start()
"""


def bootstrap_script(pins: dict, constraints_text: str) -> str:
    repos = [(name, v["url"], v["sha"]) for name, v in sorted(pins.items())]
    return f"""import json, os, platform, shutil, subprocess, sys
# VM_BOOTSTRAP (snl.offload)
{HEARTBEAT}def run(cmd, cwd=None):
    print("[vm-bootstrap] $", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)

mem_gb = 0.0
cpu_model, tpc = None, None                                       # RF-29: the host CPU (per-core speed differs within a shape)
if os.path.exists("/proc/cpuinfo"):
    for ln in open("/proc/cpuinfo"):
        if ln.startswith("model name"):
            cpu_model = ln.split(":", 1)[1].strip(); break
try:
    tpc = int(subprocess.run(["lscpu"], capture_output=True, text=True).stdout.split("Thread(s) per core:")[1].split()[0])
except Exception:
    tpc = None
if os.path.exists("/proc/meminfo"):
    for ln in open("/proc/meminfo"):
        if ln.startswith("MemTotal:"):
            mem_gb = round(int(ln.split()[1]) / (1024 * 1024), 2); break
os.makedirs({S.REMOTE_ROOT!r}, exist_ok=True)
print("VM_FACTS:" + json.dumps({{"platform": platform.platform(), "vcpus": os.cpu_count(), "ram_gb": mem_gb,
      "disk_free_gb": round(shutil.disk_usage({S.REMOTE_ROOT!r}).free / 1e9, 2), "kernel_python": sys.version.split()[0],
      "cpu_model": cpu_model, "threads_per_core": tpc}}), flush=True)
if not shutil.which("uv"):
    run([sys.executable, "-m", "pip", "install", "-q", "uv"])
venv_py = {S.REMOTE_PY!r}
if not os.path.exists(venv_py):
    run(["uv", "venv", {S.REMOTE_ROOT + "/snl_venv"!r}, "--python", "3.12"])
os.makedirs({S.REMOTE_REPOS!r}, exist_ok=True)
for name, url, sha in {repos!r}:
    rdir = {S.REMOTE_REPOS!r} + "/" + name
    if not os.path.exists(os.path.join(rdir, ".git")):
        run(["git", "clone", "--no-checkout", url, rdir])
    run(["git", "fetch", "--depth", "1", "origin", sha], cwd=rdir)
    run(["git", "checkout", "--force", sha], cwd=rdir)
    got = subprocess.run(["git", "rev-parse", "HEAD"], cwd=rdir, capture_output=True, text=True).stdout.strip()
    if not got.startswith(sha):
        raise RuntimeError("pinned commit not checked out for %s: wanted %s, got %s" % (name, sha, got))
cons = {S.REMOTE_ROOT + "/constraints.txt"!r}
open(cons, "w").write({constraints_text!r})
run(["uv", "pip", "install", "--python", venv_py, "-c", cons, "-e", {S.REMOTE_REPOS + "/steltic_nonlinear"!r}])
frz = subprocess.run(["uv", "pip", "freeze", "--python", venv_py], capture_output=True, text=True).stdout.split()
print("VM_FREEZE:" + json.dumps(frz), flush=True)
code = subprocess.run([venv_py, "-c", "import json, openseespy.opensees as ops, snl; from nlrha import code_fingerprint as CF; "
                       "print(json.dumps({{'code': CF.fingerprint(), 'opensees': CF.opensees_version()}}))"],
                      capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]
print("VM_CODE:" + code, flush=True)
"""


def launch_script(job_name: str, argv: list[str], env_extra: dict, pythonpath_rel: list[str]) -> str:
    return f"""import json, os, subprocess, sys, tarfile, time
# VM_LAUNCH (snl.offload)
job_dir = os.path.join({S.REMOTE_WORK!r}, {job_name!r})
meta_path = os.path.join(job_dir, "remote_proc.json")
rc_path = os.path.join(job_dir, "remote_exit_code.txt")
if os.path.exists(meta_path) and not os.path.exists(rc_path):
    print("LAUNCHED:" + json.dumps(dict(json.load(open(meta_path)), already=True)), flush=True); sys.exit(0)
os.makedirs(job_dir, exist_ok=True)
with tarfile.open({S.REMOTE_ROOT + "/job_bundle.tar.gz"!r}, "r:gz") as tf:
    try:
        tf.extractall(job_dir, filter="data")
    except TypeError:                                            # Python without tarfile extraction filters
        tf.extractall(job_dir)
env = dict(os.environ)
env.update({{"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "NUMEXPR_NUM_THREADS": "1", "MPLBACKEND": "Agg"}})
env.update({env_extra!r})
pp = [os.path.join(job_dir, p) for p in {pythonpath_rel!r}]
if pp:
    env["PYTHONPATH"] = os.pathsep.join(pp + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
vcpus = os.cpu_count() or 2
argv = [str(vcpus) if t == "__AUTO_PARALLEL__" else t.replace("__JOB_DIR__", job_dir) for t in {argv!r}]
if os.path.exists(rc_path):
    os.remove(rc_path)
wrapper = [sys.executable, "-c", "import subprocess, sys; rc = subprocess.call(sys.argv[2:]); open(sys.argv[1], 'w').write(str(rc)); sys.exit(rc)", rc_path, *argv]
log = open(os.path.join(job_dir, "remote_solver.log"), "w", encoding="utf-8")
kw = {{"start_new_session": True}} if os.name == "posix" else {{}}
# RF-15 (Ex8 route C, 2026-12-12): never start the solver with the job folder as its working directory. `python -m`
# puts the cwd first on sys.path, so a job sub-folder named like a package (the uploaded nlrha/records of a resume run)
# was imported as an empty namespace package `nlrha` (nlrha.__file__ None -> the record-key fingerprint crashed).
run_cwd = os.path.join({S.REMOTE_ROOT!r}, "snl_run_cwd")
os.makedirs(run_cwd, exist_ok=True)
proc = subprocess.Popen(wrapper, cwd=run_cwd, env=env, stdout=log, stderr=subprocess.STDOUT, **kw)
meta = {{"pid": proc.pid, "argv": argv, "vcpus": vcpus, "started": time.time(), "pythonpath": pp, "cwd": run_cwd}}
json.dump(meta, open(meta_path, "w"))
print("LAUNCHED:" + json.dumps(meta), flush=True)
"""


def join_script(remote: str, n_parts: int, sha256: str, n_bytes: int) -> str:
    """RF-13 chunked upload: concatenate remote.part000 .. part<n-1> into `remote`, check the byte count and sha256,
    delete the parts; prints JOIN_STATUS (ok, bytes, sha256, why)."""
    return f"""import hashlib, json, os
# VM_JOIN (snl.offload)
{HEARTBEAT}dst = {remote!r}
parts = [dst + ".part%03d" % i for i in range({int(n_parts)})]
st = {{"ok": False, "bytes": 0, "sha256": None, "why": None}}
missing = [p for p in parts if not os.path.isfile(p)]

def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()

if missing and os.path.isfile(dst) and os.path.getsize(dst) == {int(n_bytes)} and _sha(dst) == {sha256!r}:
    st.update(ok=True, bytes={int(n_bytes)}, sha256={sha256!r}, already_joined=True)   # RF-26(c): a retried join after a lost connection
    for p in parts:
        if os.path.isfile(p):
            os.remove(p)
elif missing:
    st["why"] = "missing part(s): " + ", ".join(os.path.basename(p) for p in missing[:5])
else:
    h = hashlib.sha256(); n = 0
    with open(dst + ".joining", "wb") as out:
        for p in parts:
            with open(p, "rb") as f:
                while True:
                    b = f.read(1 << 20)
                    if not b:
                        break
                    h.update(b); n += len(b); out.write(b)
    st["bytes"], st["sha256"] = n, h.hexdigest()
    if n == {int(n_bytes)} and st["sha256"] == {sha256!r}:
        os.replace(dst + ".joining", dst)
        for p in parts:
            os.remove(p)
        st["ok"] = True
    else:
        st["why"] = "joined bundle differs (bytes %d vs {int(n_bytes)}, sha256 %s)" % (n, st["sha256"][:12])
print("\\nJOIN_STATUS:" + json.dumps(st), flush=True)
"""


def poll_script(job_name: str, uploaded: dict, max_wait_s: int, poll_s: int) -> str:
    """`uploaded` = {bundle-relative path: sha256} of everything uploaded (unchanged ones are not returned)."""
    return f"""import glob, hashlib, json, os, tarfile, time
# VM_POLL (snl.offload)
{HEARTBEAT}job_dir = os.path.join({S.REMOTE_WORK!r}, {job_name!r})
rc_path = os.path.join(job_dir, "remote_exit_code.txt")
meta = json.load(open(os.path.join(job_dir, "remote_proc.json")))
uploaded = json.loads({json.dumps(uploaded)!r})
skip = {{"remote_proc.json", ".log_offsets.json", "remote_exit_code.txt"}}
offs_p = os.path.join(job_dir, ".log_offsets.json")
offs = json.load(open(offs_p)) if os.path.exists(offs_p) else {{}}

def alive():
    if os.path.exists(rc_path):
        return False
    if os.path.isdir("/proc"):
        st = "/proc/%d/status" % int(meta["pid"])
        if not os.path.exists(st):
            return False
        try:
            return not any(ln.startswith("State:") and "Z" in ln for ln in open(st))
        except OSError:
            return False
    return True

def drain():
    out = False
    for name in ("remote_solver.log", "snl_run.log"):
        p = os.path.join(job_dir, name)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                f.seek(offs.get(name, 0)); chunk = f.read(); offs[name] = f.tell()
            if chunk:
                print(chunk, end="", flush=True); out = True
    json.dump(offs, open(offs_p, "w"))
    return out

t0 = time.time()
while alive() and time.time() - t0 < {int(max_wait_s)}:
    time.sleep({int(poll_s)})
    if not drain():
        n = len(glob.glob(os.path.join(job_dir, "nlrha", "records", "*.pkl")))
        print("[heartbeat %ds, %d record checkpoint(s)]" % (int(time.time() - meta["started"]), n), flush=True)
drain()
is_alive = alive()
ck = sorted(glob.glob(os.path.join(job_dir, "nlrha", "records", "*.pkl")))
ck_tar = {S.REMOTE_ROOT + "/checkpoints_sync.tar.gz"!r}
if ck:
    with tarfile.open(ck_tar, "w:gz") as tf:
        for p in ck:
            tf.add(p, arcname=os.path.relpath(p, job_dir).replace(os.sep, "/"))
rc = None
if not is_alive:
    if os.path.exists(rc_path):
        try:
            rc = int(open(rc_path).read().strip())
        except ValueError:
            rc = None
    res_tar = {S.REMOTE_ROOT + "/results_bundle.tar.gz"!r}
    n_ret = 0; n_changed = 0
    with tarfile.open(res_tar, "w:gz") as tf:
        for root, dirs, files in os.walk(job_dir):
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, job_dir).replace(os.sep, "/")
                if rel in skip:
                    continue
                if rel in uploaded:
                    if hashlib.sha256(open(full, "rb").read()).hexdigest() == uploaded[rel]:
                        continue
                    tf.add(full, arcname="_changed_inputs/" + rel); n_changed += 1
                else:
                    tf.add(full, arcname=rel); n_ret += 1
    tf = None
print("\\nPOLL_STATUS:" + json.dumps({{"alive": is_alive, "returncode": rc, "n_checkpoints": len(ck), "has_ckpt_tar": bool(ck),
      "finished_without_exit_code": (not is_alive and rc is None)}}), flush=True)
"""


def partial_script(job_name: str, uploaded: dict) -> str:
    """timelimit / partial pull: bundle whatever the run has written so far (new or changed files, the solver log, the
    NLRHA record checkpoints, a pushover package of finished directions) into partial_bundle.tar.gz WITHOUT waiting for
    the solver; prints PARTIAL_STATUS. Used before a VM is stopped early (slice time limit, cancel, error,
    `snl offload stop`, `recover --stop-only`)."""
    return f"""import hashlib, json, os, tarfile
# VM_PARTIAL (snl.offload)
{HEARTBEAT}job_dir = os.path.join({S.REMOTE_WORK!r}, {job_name!r})
uploaded = json.loads({json.dumps(uploaded)!r})
skip = {{"remote_proc.json", ".log_offsets.json"}}
tar_p = {S.REMOTE_ROOT + "/partial_bundle.tar.gz"!r}
n = 0
with tarfile.open(tar_p, "w:gz") as tf:
    if os.path.isdir(job_dir):
        for root, dirs, files in os.walk(job_dir):
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, job_dir).replace(os.sep, "/")
                if rel in skip or rel.startswith("offload_inputs/"):
                    continue
                if rel in uploaded:
                    try:
                        same = hashlib.sha256(open(full, "rb").read()).hexdigest() == uploaded[rel]
                    except OSError:
                        continue
                    if same:
                        continue
                    tf.add(full, arcname="_changed_inputs/" + rel)
                else:
                    tf.add(full, arcname=rel)
                n += 1
print("\\nPARTIAL_STATUS:" + json.dumps({{"n_files": n, "job_dir_exists": os.path.isdir(job_dir)}}), flush=True)
"""


def parse_marker(text: str, marker: str):
    """Last JSON value printed after `marker` in `text`, or None."""
    for ln in reversed((text or "").splitlines()):
        if ln.startswith(marker):
            try:
                return json.loads(ln[len(marker):].strip())
            except ValueError:
                return None
    return None


# ------------------------------------------------------------------------------------------- RF-29 fleet items ----
FLEET_ITEMS = S.REMOTE_WORK + "/items"


def fleet_launch_script(job_name: str, items: list[dict], pythonpath_rel: list[str], bundle_remote: str | None = None,
                        cleanup: list[str] | None = None) -> str:
    """RF-29: start several work items on one VM in one exec. Each item {id, argv, env} gets its own unpacked copy of the
    bundle (/content/work/items/<id>/<job>) and runs detached with its exit code written next to it (a dropped exec
    never stops it). An item already started and not finished is left alone (a retried exec starts no duplicate).
    `cleanup` = item ids whose folders are removed first (their results are home). Prints FLEET_LAUNCHED."""
    bundle_remote = bundle_remote or S.REMOTE_ROOT + "/job_bundle.tar.gz"
    return f"""import json, os, shutil, subprocess, sys, tarfile, time
# VM_LAUNCH (snl.offload fleet)
{HEARTBEAT}root = {FLEET_ITEMS!r}
for iid in {list(cleanup or [])!r}:
    shutil.rmtree(os.path.join(root, iid), ignore_errors=True)
out = {{}}
vcpus = os.cpu_count() or 2
for it in {items!r}:
    job_dir = os.path.join(root, it["id"], {job_name!r})
    meta_path = os.path.join(job_dir, "remote_proc.json"); rc_path = os.path.join(job_dir, "remote_exit_code.txt")
    if os.path.exists(meta_path) and not os.path.exists(rc_path):
        out[it["id"]] = dict(json.load(open(meta_path)), already=True); continue
    shutil.rmtree(os.path.dirname(job_dir), ignore_errors=True)
    os.makedirs(job_dir, exist_ok=True)
    with tarfile.open({bundle_remote!r}, "r:gz") as tf:
        try:
            tf.extractall(job_dir, filter="data")
        except TypeError:
            tf.extractall(job_dir)
    env = dict(os.environ)
    env.update({{"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "NUMEXPR_NUM_THREADS": "1", "MPLBACKEND": "Agg"}})
    env.update(it.get("env") or {{}})
    pp = [os.path.join(job_dir, p) for p in {pythonpath_rel!r}]
    if pp:
        env["PYTHONPATH"] = os.pathsep.join(pp + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    argv = [str(it.get("width") or vcpus) if t == "__AUTO_PARALLEL__" else t.replace("__JOB_DIR__", job_dir) for t in it["argv"]]
    wrapper = [sys.executable, "-c", "import subprocess, sys; rc = subprocess.call(sys.argv[2:]); open(sys.argv[1], 'w').write(str(rc)); sys.exit(rc)", rc_path, *argv]
    log = open(os.path.join(job_dir, "remote_solver.log"), "w", encoding="utf-8")
    run_cwd = os.path.join(root, it["id"], "cwd")                 # RF-15: never the job folder as the working directory
    os.makedirs(run_cwd, exist_ok=True)
    kw = {{"start_new_session": True}} if os.name == "posix" else {{}}
    proc = subprocess.Popen(wrapper, cwd=run_cwd, env=env, stdout=log, stderr=subprocess.STDOUT, **kw)
    meta = {{"pid": proc.pid, "argv": argv, "started": time.time(), "width": it.get("width")}}
    json.dump(meta, open(meta_path, "w"))
    out[it["id"]] = meta
print("\\nFLEET_LAUNCHED:" + json.dumps(out), flush=True)
"""


def fleet_poll_script(job_name: str, item_ids: list[str], uploaded: dict, out_tar: str) -> str:
    """RF-29: the state of the listed items on one VM in one exec: alive / exit code / start and end time / last log
    line. Every listed item that has finished is packed into `out_tar` (arcname <id>/<rel>; files uploaded and unchanged
    are left out, changed inputs go under <id>/_changed_inputs/). The supervisor lists an item until its results are
    home, so a failed download is simply packed again at the next poll. Prints FLEET_STATUS."""
    return f"""import hashlib, json, os, tarfile, time
# VM_POLL (snl.offload fleet)
{HEARTBEAT}root = {FLEET_ITEMS!r}
uploaded = json.loads({json.dumps(uploaded)!r})
skip = {{"remote_proc.json", "remote_exit_code.txt"}}
st = {{}}
to_pack = []
for iid in {list(item_ids)!r}:
    job_dir = os.path.join(root, iid, {job_name!r})
    meta_p = os.path.join(job_dir, "remote_proc.json"); rc_p = os.path.join(job_dir, "remote_exit_code.txt")
    if not os.path.exists(meta_p):
        st[iid] = {{"missing": True}}; continue
    meta = json.load(open(meta_p))
    alive = not os.path.exists(rc_p)
    if alive and os.path.isdir("/proc"):
        sp = "/proc/%d/status" % int(meta["pid"])
        try:
            alive = os.path.exists(sp) and not any(ln.startswith("State:") and "Z" in ln for ln in open(sp))
        except OSError:
            alive = False
    rc = None; ended = None
    if os.path.exists(rc_p):
        try:
            rc = int(open(rc_p).read().strip())
        except ValueError:
            rc = None
        ended = os.path.getmtime(rc_p)
    last = ""
    lp = os.path.join(job_dir, "remote_solver.log")
    if os.path.exists(lp):
        with open(lp, "rb") as f:
            f.seek(max(0, os.path.getsize(lp) - 600)); tail = f.read().decode("utf-8", "replace").strip().splitlines()
        last = tail[-1][-240:] if tail else ""
    st[iid] = {{"alive": alive, "returncode": rc, "started": meta.get("started"), "ended": ended, "last": last,
               "finished_without_exit_code": (not alive and rc is None)}}
    if not alive:
        to_pack.append((iid, job_dir))
n = 0
if to_pack:
    with tarfile.open({out_tar!r}, "w:gz") as tf:
        for iid, job_dir in to_pack:
            for r, dirs, files in os.walk(job_dir):
                for fn in files:
                    full = os.path.join(r, fn)
                    rel = os.path.relpath(full, job_dir).replace(os.sep, "/")
                    if rel in skip:
                        continue
                    if rel in uploaded:
                        if hashlib.sha256(open(full, "rb").read()).hexdigest() == uploaded[rel]:
                            continue
                        tf.add(full, arcname=iid + "/_changed_inputs/" + rel)
                    else:
                        tf.add(full, arcname=iid + "/" + rel)
                    n += 1
            st[iid]["packed"] = True
print("\\nFLEET_STATUS:" + json.dumps({{"items": st, "tar": {out_tar!r} if to_pack else None, "n_files": n, "vcpus": os.cpu_count()}}), flush=True)
"""
