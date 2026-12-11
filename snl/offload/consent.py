"""Per-job consent (work-list item 3). Default OFF: without a "yes" bound to the current bundle hash nothing uploads.

Flow:
  1. `snl offload pack <job> --dry-run [run options]` prints every file, what stays here, the pins and the BUNDLE SHA-256,
     and saves the options to <job>/colab_offload/pack_plan.json.
  2. The user is shown that list and answers. Only then is the answer recorded:
     `snl offload consent <job> --bundle-sha <sha> --answer yes|no --user-said "<the user's words>" --relayed-by <who>`.
     The command re-plans from the saved options and refuses unless the bundle still hashes to <sha>.
  3. `snl offload run` re-plans from its own options; it runs only when consent.json says "yes" for exactly that hash.
     Any change of a file, a pin, an overlay, the steps or the remote arguments changes the hash and voids the consent.
No code path writes a "yes" by itself; `run` never writes consent. "no" (or no record) means: run locally with
`snl run` -- nothing in the local workflow changes.
"""
from __future__ import annotations

from . import settings as S

CONSENT = "consent.json"
PACK_PLAN = "pack_plan.json"


def path(job):
    return S.offload_dir(job) / CONSENT


def record(job, *, bundle_sha: str, answer: str, user_said: str, relayed_by: str, n_files: int, note: str = "") -> dict:
    answer = answer.strip().lower()
    if answer not in ("yes", "no"):
        raise ValueError("--answer must be yes or no")
    if not (user_said or "").strip():
        raise ValueError("--user-said is required: record the user's own answer (it is never generated)")
    rec = {"answer": answer, "bundle_sha256": bundle_sha, "user_said": user_said.strip(), "relayed_by": relayed_by,
           "recorded": S.utc_now(), "n_files": n_files, "note": note,
           "scope": "upload of exactly this bundle to Google Colab VM(s) and the remote run it defines"}
    S.write_json(path(job), rec)
    return rec


def check(job, bundle_sha: str) -> tuple[bool, str]:
    rec = S.read_json(path(job))
    if not rec:
        return False, "no consent recorded for this job (offload is off by default)"
    if rec.get("answer") != "yes":
        return False, "the user answered '%s' for this job" % rec.get("answer")
    if rec.get("bundle_sha256") != bundle_sha:
        return False, ("the bundle changed since the user consented (consented %s..., now %s...): show the new "
                       "`pack --dry-run` and ask again" % (str(rec.get("bundle_sha256"))[:12], bundle_sha[:12]))
    return True, "consent recorded %s (relayed by %s): %s" % (rec.get("recorded"), rec.get("relayed_by"), rec.get("user_said"))
