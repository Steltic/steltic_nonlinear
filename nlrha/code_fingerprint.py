"""Code fingerprint for the NLRHA per-record resume key (offload work-list item 7).

A saved record (nlrha/records/r<i>.pkl) is reused by `--resume` only when it was computed with the same inputs AND
the same analysis code. The code part is:

  * ``fingerprint()`` -- sha256 over every .py file of the ``pushover`` and ``nlrha`` packages AS LOADED (their
    folders are taken from the imported modules, so a package directory that shadows the repository copy on
    PYTHONPATH, e.g. an opt-in overlay, gives a different fingerprint);
  * ``opensees_version()`` -- the installed openseespy distribution version.

Records saved by another code revision or another openseespy build are therefore run again (or, with
NLRHA_RESUME_ONLY=1, refused) instead of being merged silently. Monkey patches applied from modules outside these two
package folders are not seen by the fingerprint; that limitation is stated in docs/README_offload.md.

RF-11 (2026-12-12): the fingerprint covers the ANALYSIS code only -- every .py file of the two packages except the
modules in POST_ONLY, which run after a record is saved (16.4 acceptance, redesign targets, report, viewer, design
criteria, the aggregation stream) or only orchestrate (`cli`, `__main__`). A change to the acceptance or the report
no longer makes the saved records unusable. What the orchestration hands to a record (gravity loads, the Chapter 16
analysis sections, the parameter file actually read, budgets, the mass placement) is hashed into the record key
itself (nlrha.cli._job_inputs_hash), so leaving `cli` out of the fingerprint loses nothing. A module not listed in
POST_ONLY -- including any new one -- is in the fingerprint (the safe default). `fingerprint_all()` is the earlier,
whole-package fingerprint, kept for display.
"""
from __future__ import annotations

import hashlib
import os

_CACHE: dict[str, str] = {}
SCOPE = "analysis/2"                                              # RF-11: recorded in the record key next to the hash
# analysis/2 (RF-18): pushover/column_fc.py moved to POST_ONLY -- the record worker never imports it (the NSP push
# imports it lazily for its own recorder; the NLRHA reads it only in the 16.4 acceptance).
# RF-11: modules that never change a record result (they run after the record is saved, only orchestrate, or are
# NSP-only).
# Checked by tests/test_rf11_rf12.py: none of them is imported by the record worker (nlrha.run) at import time.
POST_ONLY = {
    "nlrha": {"__main__.py", "cli.py", "code_fingerprint.py", "acceptance.py", "redesign.py", "streaming.py", "report.py",
              "viewer3d.py", "viewer_core.py", "design_criteria.py", "docx_writer.py",
              "gravity_connections.py"},
    "pushover": {"__main__.py", "cli.py", "acceptance_rounding.py", "report_supplement.py", "viewer3d.py", "viewer_core.py",
                 "postprocess.py", "performance.py", "nsp_precheck.py", "column_fc.py"},
}


def _package_dirs():
    import nlrha
    import pushover
    return [("pushover", os.path.dirname(os.path.abspath(pushover.__file__))),
            ("nlrha", os.path.dirname(os.path.abspath(nlrha.__file__)))]


def files(scope="analysis"):
    """[(package-relative path, absolute path)] of the .py files a fingerprint covers (scope 'analysis' | 'all')."""
    out = []
    for name, root in _package_dirs():
        fl = []
        for dp, dn, fn in os.walk(root):
            dn[:] = sorted(d for d in dn if d != "__pycache__")
            fl += [os.path.join(dp, f) for f in fn if f.endswith(".py")]
        for p in sorted(fl):
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if scope == "analysis" and rel in POST_ONLY.get(name, ()):
                continue
            out.append((name + "/" + rel, p))
    return out


def _hash(scope):
    h = hashlib.sha256()
    for rel, p in files(scope):
        with open(p, "rb") as f:
            data = f.read().replace(b"\r\n", b"\n")              # same fingerprint on a Windows and a Linux checkout
        h.update(rel.encode() + b"\0" + hashlib.sha256(data).digest())
    return h.hexdigest()[:16]


def fingerprint() -> str:
    """RF-11: sha256 (first 16 hex) over the package-relative path and bytes of every ANALYSIS .py file of pushover/
    and nlrha/ (everything except POST_ONLY)."""
    if "code" not in _CACHE:
        _CACHE["code"] = _hash("analysis")
    return _CACHE["code"]


def fingerprint_all() -> str:
    """The whole-package fingerprint (every .py file of pushover/ and nlrha/; the key before RF-11). Display only."""
    if "all" not in _CACHE:
        _CACHE["all"] = _hash("all")
    return _CACHE["all"]


def opensees_version() -> str:
    if "ops" in _CACHE:
        return _CACHE["ops"]
    try:
        from importlib.metadata import version
        v = version("openseespy")
    except Exception:                                              # noqa: BLE001
        v = "unknown"
    _CACHE["ops"] = v
    return v
