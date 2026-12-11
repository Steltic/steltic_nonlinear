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
"""
from __future__ import annotations

import hashlib
import os

_CACHE: dict[str, str] = {}


def _package_dirs():
    import nlrha
    import pushover
    return [("pushover", os.path.dirname(os.path.abspath(pushover.__file__))),
            ("nlrha", os.path.dirname(os.path.abspath(nlrha.__file__)))]


def fingerprint() -> str:
    """sha256 (first 16 hex) over the package-relative path and bytes of every .py file of pushover/ and nlrha/."""
    if "code" in _CACHE:
        return _CACHE["code"]
    h = hashlib.sha256()
    for name, root in _package_dirs():
        files = []
        for dp, dn, fn in os.walk(root):
            dn[:] = sorted(d for d in dn if d != "__pycache__")
            files += [os.path.join(dp, f) for f in fn if f.endswith(".py")]
        for p in sorted(files):
            rel = name + "/" + os.path.relpath(p, root).replace(os.sep, "/")
            with open(p, "rb") as f:
                data = f.read().replace(b"\r\n", b"\n")          # same fingerprint on a Windows and a Linux checkout
            h.update(rel.encode() + b"\0" + hashlib.sha256(data).digest())
    _CACHE["code"] = h.hexdigest()[:16]
    return _CACHE["code"]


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
