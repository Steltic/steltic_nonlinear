"""Constants and small helpers shared by the offload modules (no network here)."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import pathlib

OFFLOAD_DIR = "colab_offload"                 # per-job folder for bundles, manifests, session registry, run records
PACK_PLAN = "pack_plan.json"                  # the last `pack` preview (informational record, not a gate)
REMOTE_ROOT = "/content"                      # Colab VM working root
REMOTE_PY = REMOTE_ROOT + "/snl_venv/bin/python"
REMOTE_REPOS = REMOTE_ROOT + "/repos"
REMOTE_WORK = REMOTE_ROOT + "/work"

REPO_URLS = {
    "steltic_nonlinear": "https://github.com/Steltic/steltic_nonlinear.git",
    "steltic": "https://github.com/Steltic/steltic.git",
}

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


def find_offload_registries(root, max_depth=4) -> list[pathlib.Path]:
    """RF-29: every <job>/colab_offload/sessions.json under `root`, also in nested job folders (jobs/<job>/<loop>/...),
    up to `max_depth` folder levels below the root."""
    root = pathlib.Path(root)
    out = []
    if not root.is_dir():
        return out
    for depth in range(1, max_depth + 1):
        out += sorted(root.glob("/".join(["*"] * depth) + "/%s/sessions.json" % OFFLOAD_DIR))
    return out

