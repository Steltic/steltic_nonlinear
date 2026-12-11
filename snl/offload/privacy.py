"""Privacy guard for offload bundles (work-list item 4).

Every file that would be staged passes through ``prepare_file`` which either returns the bytes to upload (possibly
with quote/excerpt fields stripped from JSON) or raises ``PrivacyBlocked``. Nothing here reads or writes the network.

What is never uploaded:
  * corpus / retrieval artefacts by path component: engineering_rag, standards, queue, rag, spec_fts*, phase2_fts*
    (exact folder-name components, not substrings -- `standards_review` is fine, `standards` is not);
  * by extension or file signature: PDF, SQLite / .db, Office / zip containers, keys and .env files;
  * by name: retrieval logs, collect_evidence / collect traces, review / revise outputs;
  * by content: retrieval queue JSON (plan_id + results/queries), any text or pickle that still carries a
    specification-labelled hit ("corpus": "specification"), a publisher copyright / licence watermark line, or a
    pattern from the job's optional `offload_denylist.txt`.

What is changed before staging:
  * JSON is parsed (never string-matched) and every key named quotes / quote / verbatim / hits / excerpt / excerpts /
    passages / passage is removed at any depth; the removed JSON paths are recorded in the manifest.

Pickles (NLRHA record checkpoints) are never unpickled. Their opcode stream is walked with ``pickletools.genops`` and
every string argument (str and bytes, the latter decoded as latin-1) is scanned on its own: a pickle in which any
string carries one of the text markers above, a denylist pattern, or the strings "verbatim" / "excerpt" is blocked;
a pickle whose opcode stream cannot be parsed is blocked. guardfix (2026-12-12): before this, the raw pickle bytes were
decoded as one latin-1 text, so a framing byte 0xA9 (= "©" in latin-1) next to the tool's own hinge note "... (AISC"
matched the copyright marker (Ex8 aggregation upload). Text files are scanned exactly as before.

Limits (stated in docs/README_offload.md): free text that paraphrases or copies a clause without any of these markers
(for example inside report.html) cannot be told apart from engineering prose; the user decided (2026-12-11) that the
full job bundle may be uploaded, so such files are staged.
"""
from __future__ import annotations

import fnmatch
import json
import pathlib
import pickletools
import re

REDACT_KEYS = frozenset({"quotes", "quote", "verbatim", "hits", "excerpt", "excerpts", "passages", "passage"})
FORBIDDEN_EXT = frozenset({".pdf", ".sqlite", ".sqlite3", ".db", ".env", ".pem", ".key", ".p12", ".pfx",
                           ".docx", ".doc", ".xlsx", ".xls", ".zip", ".7z"})
FORBIDDEN_COMPONENTS = frozenset({"engineering_rag", "standards", "queue", "rag"})
FORBIDDEN_COMPONENT_GLOBS = ("spec_fts*", "phase2_fts*")
FORBIDDEN_NAME_GLOBS = ("retrieval_log*", "collect_evidence*", "collect_trace*", "review.md", "review.html",
                        "review_*.json", "revise_*.json", "*.manifest.json")
BLOCK_MAGIC = ((b"%PDF", "PDF signature"), (b"SQLite format 3\x00", "SQLite signature"),
               (b"PK\x03\x04", "zip/Office container signature"), (b"\xd0\xcf\x11\xe0", "legacy Office signature"))
ALLOWED_BINARY_EXT = frozenset({".pkl", ".npy", ".npz"})

RX_SPEC_HIT = re.compile(r'"corpus"\s*:\s*"specification"', re.I)
RX_COPYRIGHT = re.compile(r"(copyright|©)[^\n]{0,60}?(american institute of steel construction|american society of civil engineers|"
                          r"american iron and steel institute|structural engineering institute|\baisc\b|\basce\b|\baisi\b)", re.I)
RX_LICENCE = re.compile(r"(single[- ]user licen[cs]e|no further reproduction|licensed copy|for the exclusive use of)", re.I)
TEXT_MARKERS = (("specification-labelled retrieval hit", RX_SPEC_HIT), ("publisher copyright line", RX_COPYRIGHT),
                ("licence watermark", RX_LICENCE))


class PrivacyBlocked(RuntimeError):
    """A file that must not leave this computer was about to be staged."""


def path_reason(path: pathlib.Path) -> str | None:
    """Why this path may never be uploaded (component, extension, name), or None."""
    p = pathlib.Path(path)
    for comp in p.parts[:-1]:
        c = comp.lower()
        if c in FORBIDDEN_COMPONENTS or any(fnmatch.fnmatch(c, g) for g in FORBIDDEN_COMPONENT_GLOBS):
            return "path component '%s' (corpus / retrieval folder)" % comp
    name = p.name.lower()
    if p.suffix.lower() in FORBIDDEN_EXT:
        return "extension '%s'" % p.suffix
    for g in FORBIDDEN_NAME_GLOBS:
        if fnmatch.fnmatch(name, g):
            return "file name matches '%s' (retrieval / review artefact)" % g
    if any(fnmatch.fnmatch(name, g) for g in FORBIDDEN_COMPONENT_GLOBS):
        return "file name '%s' (full-text index)" % p.name
    return None


def load_denylist(job) -> list[re.Pattern]:
    """Optional `<job>/offload_denylist.txt`: one regular expression per line (# comments); matched case-insensitively."""
    p = pathlib.Path(job) / "offload_denylist.txt"
    out = []
    if p.is_file():
        for ln in p.read_text(encoding="utf-8-sig").splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                out.append(re.compile(ln, re.I))
    return out


def _scan_text(text: str, deny: list[re.Pattern]) -> str | None:
    for why, rx in TEXT_MARKERS:
        m = rx.search(text)
        if m:
            return "%s ('%s')" % (why, m.group(0)[:60])
    for rx in deny:
        m = rx.search(text)
        if m:
            return "offload_denylist.txt pattern '%s'" % rx.pattern
    return None


_PICKLE_STR_OPS = frozenset({"STRING", "BINSTRING", "SHORT_BINSTRING", "UNICODE", "BINUNICODE", "SHORT_BINUNICODE",
                             "BINUNICODE8", "BINBYTES", "SHORT_BINBYTES", "BINBYTES8", "BYTEARRAY8"})


def pickle_strings(data: bytes) -> list[str]:
    """guardfix: the string arguments of a pickle's opcode stream, WITHOUT unpickling (no code runs). str arguments as
    they are; bytes arguments decoded as latin-1 (so text hidden in a bytes object is still seen). Raises ValueError
    when the stream cannot be parsed."""
    out = []
    try:
        for op, arg, _pos in pickletools.genops(data):
            if op.name in _PICKLE_STR_OPS and arg is not None:
                out.append(arg if isinstance(arg, str) else bytes(arg).decode("latin-1"))
    except Exception as ex:                                       # noqa: BLE001 -- truncated / unknown opcode
        raise ValueError("pickle opcode stream cannot be parsed (%s: %s)" % (type(ex).__name__, ex))
    return out


def scan_pickle(data: bytes, deny: list[re.Pattern]) -> str | None:
    """guardfix: why a pickle must not be uploaded, or None -- each decoded string is scanned on its own with the same
    markers and denylist as text files, plus the "verbatim" / "excerpt" strings."""
    try:
        strings = pickle_strings(data)
    except ValueError as ex:
        return str(ex)
    for s in strings:
        r = _scan_text(s, deny)
        if r:
            return r
        if "verbatim" in s or "excerpt" in s:
            return "a 'verbatim'/'excerpt' string"
    return None


def strip_json(obj, path="$"):
    """Remove REDACT_KEYS at any depth. Returns (new object, [removed JSON paths])."""
    removed = []
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if str(k).lower() in REDACT_KEYS:
                removed.append("%s.%s" % (path, k))
                continue
            out[k], r = strip_json(v, "%s.%s" % (path, k))
            removed += r
        return out, removed
    if isinstance(obj, list):
        out = []
        for i, v in enumerate(obj):
            nv, r = strip_json(v, "%s[%d]" % (path, i))
            out.append(nv)
            removed += r
        return out, removed
    return obj, removed


def _is_queue_json(obj) -> bool:
    return isinstance(obj, dict) and "plan_id" in obj and ("results" in obj or "queries" in obj)


def prepare_file(src, rel: str, deny: list[re.Pattern] | None = None) -> tuple[bytes, dict]:
    """(bytes to stage, info) for one file, or raise PrivacyBlocked. `rel` is the path inside the bundle."""
    deny = deny or []
    src = pathlib.Path(src)
    why = path_reason(src.resolve()) or path_reason(pathlib.PurePosixPath(rel))
    if why:
        raise PrivacyBlocked("%s: %s" % (rel, why))
    data = src.read_bytes()
    for magic, what in BLOCK_MAGIC:
        if data.startswith(magic):
            raise PrivacyBlocked("%s: %s" % (rel, what))
    ext = src.suffix.lower()
    info = {"stripped": [], "scan": None}
    if ext == ".pkl":
        info["scan"] = "pickle strings (opcode stream, not unpickled)"
        r = scan_pickle(data, deny)
        if r:
            raise PrivacyBlocked("%s: pickle carries %s" % (rel, r) if not r.startswith("pickle opcode") else "%s: %s" % (rel, r))
        return data, info
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if ext in ALLOWED_BINARY_EXT:
            info["scan"] = "binary array (signature checked)"
            return data, info
        raise PrivacyBlocked("%s: binary file of an unsupported type cannot be scanned" % rel)
    if ext == ".json":
        info["scan"] = "json (parsed)"
        try:
            obj = json.loads(text)
        except ValueError as ex:
            raise PrivacyBlocked("%s: JSON that cannot be parsed cannot be scanned (%s)" % (rel, ex))
        if _is_queue_json(obj):
            raise PrivacyBlocked("%s: retrieval queue / plan JSON" % rel)
        new, removed = strip_json(obj)
        if removed:
            info["stripped"] = removed
            data = json.dumps(new, indent=1, ensure_ascii=False).encode("utf-8")
            text = data.decode("utf-8")
        r = _scan_text(text, deny)
        if r:
            raise PrivacyBlocked("%s: %s" % (rel, r))
        return data, info
    info["scan"] = "text"
    r = _scan_text(text, deny)
    if r:
        raise PrivacyBlocked("%s: %s" % (rel, r))
    return data, info
