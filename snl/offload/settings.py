"""Constants, the kill switch and small helpers shared by the offload modules (no network here)."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import pathlib

OFFLOAD_DIR = "colab_offload"                 # per-job folder for bundles, manifests, consent, session registry, records
REMOTE_ROOT = "/content"                      # Colab VM working root
REMOTE_PY = REMOTE_ROOT + "/snl_venv/bin/python"
REMOTE_REPOS = REMOTE_ROOT + "/repos"
REMOTE_WORK = REMOTE_ROOT + "/work"

REPO_URLS = {
    "steltic_nonlinear": "https://github.com/Steltic/steltic_nonlinear.git",
    "steltic": "https://github.com/Steltic/steltic.git",
}

KILL_ENV = "SNL_OFFLOAD_DISABLED"             # 1/true/yes/on -> every Colab-touching command refuses
KILL_FILE_ENV = "SNL_OFFLOAD_KILL_FILE"       # override of the kill-switch file location
DEFAULT_KILL_FILE = pathlib.Path.home() / ".steltic" / "offload.disabled"
COLAB_EXE_ENV = "COLAB_EXE"                   # explicit path to the colab executable (else `colab` on PATH)


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_sha(obj) -> str:
    return sha256_bytes(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode())


def kill_file() -> pathlib.Path:
    return pathlib.Path(os.environ.get(KILL_FILE_ENV) or DEFAULT_KILL_FILE)


def kill_switch() -> str | None:
    """Why offload is disabled on this computer, or None. Checked by every command that would contact Colab."""
    if os.environ.get(KILL_ENV, "").strip().lower() in ("1", "true", "yes", "on"):
        return "environment variable %s is set" % KILL_ENV
    kf = kill_file()
    if kf.exists():
        return "kill-switch file %s exists" % kf
    return None


def offload_dir(job) -> pathlib.Path:
    d = pathlib.Path(job) / OFFLOAD_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_json(p, obj) -> None:
    p = pathlib.Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, p)


def read_json(p, default=None):
    p = pathlib.Path(p)
    if not p.is_file():
        return default
    return json.loads(p.read_text(encoding="utf-8-sig"))
