"""`snl offload ...` -- see docs/README_offload.md.

    snl offload status                                   # colab CLI on PATH (local only; no Colab call)
    snl offload preflight                                # colab version / whoami / usage / sessions (contacts Colab)
    snl offload pack <job> --dry-run [run options]       # preview: the files to upload (as they are), the BUNDLE SHA-256
    snl offload run <job> [run options] [-- <snl run options>]   # packs and uploads the bundle as it is; no consent step
    snl offload run <job> --only nlrha --resume-only [-- ...]   # RF-10: tier-1 aggregation only (NLRHA_RESUME_ONLY=1 on the VM)
    snl offload recover <job> [--stop-only] [--force]    # VMs whose local runner died: results, then stop + confirm
    snl offload stop <job> [--session S]                 # stop live VM(s) now: partial results first, then stop + confirm
    snl offload merge <job> --session NAME               # merge a recovered single-VM session into the job
    snl offload sweep [--job J ...] [--jobs-root DIR] [--stop]

Run options (pack and run take the same ones; they define the bundle and its hash):
    --only pushover nlrha ddm     steps (default all three)
    --include-overlay PATH        opt-in out-of-repo code (file or folder), repeatable; NONE by default
    --pin NAME=SHA                steltic_nonlinear / steltic commit (default: JOB_RECORD.json, else clean main here)
    --constraints FILE            package constraints for the VM (default snl/offload/constraints.txt)
    --no-resume                   do not upload NLRHA checkpoints / pass --resume
Everything after `--` is passed to `snl run` on the VM (file options are uploaded and rewritten).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys

from . import bundle as B
from . import colab as C
from . import pins as P
from . import runner as RN
from . import settings as S


def _run_options(p):
    p.add_argument("job")
    p.add_argument("--only", nargs="+", choices=B.STEPS, default=None)
    p.add_argument("--include-overlay", action="append", default=[], metavar="PATH",
                   help="opt-in: upload this out-of-repo file/folder and put it first on PYTHONPATH on the VM (listed, hashed, disclosed)")
    p.add_argument("--pin", action="append", default=[], metavar="NAME=SHA")
    p.add_argument("--constraints", default=None)
    p.add_argument("--no-resume", action="store_true")


def _watchdog_options(p):
    """RF-26(c): bounds of the local colab-process watchdog (the VM is never stopped by it)."""
    p.add_argument("--colab-idle-min", type=float, default=None,
                   help="kill a local colab exec / poll / status call that prints nothing for this long, then retry (default "
                        "$SNL_COLAB_IDLE_MIN or 5); a printed 'Connection was lost' is killed after 15 s")
    p.add_argument("--colab-transfer-idle-min", type=float, default=None,
                   help="the same bound for upload / download, which print nothing until done (default $SNL_COLAB_TRANSFER_IDLE_MIN or 20)")


def _split(argv):
    if "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1:]
    return argv, []


def _plan(a, passthrough):
    return B.build_plan(a.job, steps=a.only, passthrough=passthrough, overlays=a.include_overlay, resume=not a.no_resume,
                        cli_pins=a.pin, constraints_path=a.constraints)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):                       # smoke finding: a redirected log must show each line at once
        try:
            stream.reconfigure(line_buffering=True)
        except (AttributeError, ValueError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    argv, passthrough = _split(argv)
    ap = argparse.ArgumentParser(prog="snl offload", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--auth", choices=["oauth2", "adc"], default="oauth2")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("preflight")
    pk = sub.add_parser("pack"); _run_options(pk)
    pk.add_argument("--dry-run", action="store_true", help="informational preview: the file list and the bundle hash; writes only pack_plan.json")
    pk.add_argument("--json", action="store_true")
    rn = sub.add_parser("run"); _run_options(rn)
    rn.add_argument("--tier", choices=["auto", "fleet", "1", "2", "classic"], default="auto",
                    help="RF-29: auto = the fleet whenever the NLRHA is in the steps (else one VM); 1 / 2 = the earlier single-VM / "
                         "two-shard layouts; classic = the pre-fleet automatic choice (tier 2 at >= --tier2-member-threshold "
                         "members, tier 1 when fewer than 2 slots are free)")
    from . import fleet as F
    rn.add_argument("--goal", choices=sorted(F.GOALS), default=None,
                    help="RF-29 provisioning goal, asked once per job and recorded in JOB_RECORD.json (offload.goal): fastest "
                         "(recommended: as many workers as analyses, accelerators included, cost not a factor) | throughput "
                         "(several jobs at once) | cost (CPU VMs only). Without it and without a recorded goal the fleet "
                         "run exits with code 7")
    rn.add_argument("--max-vms", type=int, default=0, help="RF-29: at most this many fleet VMs at once (0 = no limit)")
    rn.add_argument("--type-cap", action="append", default=[], metavar="TYPE=N",
                    help="RF-29: at most N VMs of a machine type (%s); e.g. a smoke test" % ", ".join(F.PRIORITY))
    rn.add_argument("--fleet-types", nargs="+", choices=F.PRIORITY, default=None, help="RF-29: only these machine types")
    rn.add_argument("--topup-s", type=float, default=F.DEFAULT_TOPUP_S, help="RF-29: background top-up period while the fleet is short")
    rn.add_argument("--retry-503-s", type=float, default=F.DEFAULT_RETRY_503_S, help="RF-29: wait before the one retry of an HTTP 503")
    rn.add_argument("--fleet-poll-s", type=float, default=F.DEFAULT_FLEET_POLL_S, help="RF-29: poll period of the fleet VMs")
    rn.add_argument("--vm-lost-min", type=float, default=F.DEFAULT_VM_LOST_MIN,
                    help="RF-29: a fleet VM unreachable this long is lost; its items go back to the queue")
    rn.add_argument("--new-timeout-s", type=float, default=300.0, help="RF-29: wall-clock bound of one `colab new`")
    rn.add_argument("--resume-only", action="store_true",
                    help="RF-10: aggregation only on ONE VM (tier 1): sets NLRHA_RESUME_ONLY=1 there, so a missing or stale record stops the "
                         "run instead of being recomputed. Needs the NLRHA in the steps and the record upload (not with --no-resume / --tier 2)")
    rn.add_argument("--tier2-member-threshold", type=int, default=800)
    rn.add_argument("--max-concurrent-vms", type=int, default=3)
    rn.add_argument("--standard-shape", action="store_true", help="ask for a standard CPU VM instead of high-mem")
    rn.add_argument("--allow-standard-shape", action="store_true", help="if high-mem cannot be allocated, accept a standard VM (disclosed)")
    rn.add_argument("--checkpoint-interval-s", type=int, default=240)
    rn.add_argument("--poll-seconds", type=int, default=15)
    rn.add_argument("--bootstrap-timeout-s", type=int, default=1800)
    rn.add_argument("--upload-chunk-mb", type=float, default=RN.DEFAULT_UPLOAD_CHUNK_MB,
                    help="RF-13: upload bundles larger than this in parts of this size, joined and sha256-checked on the VM "
                         "(default %(default)s; 0 = one upload as before)")
    rn.add_argument("--slice-time-limit-s", type=float, default=0.0,
                    help="runner-level backstop: stop a VM whose solver has run this long (pull partial results first; 0 = off). "
                         "The analyses themselves stop at their own 2 h limit per push direction / record / sweep")
    rn.add_argument("--alloc-wait-min", type=float, default=RN.DEFAULT_ALLOC_WAIT_MIN,
                    help="RF-17: per VM, how long to wait for a Colab slot (account-wide queue) and to retry a refused "
                         "allocation ('precondition failed') with exponential backoff (default %(default)s; 0 = fail on the first refusal)")
    rn.add_argument("--alloc-backoff-s", type=float, default=RN.DEFAULT_ALLOC_BACKOFF_S,
                    help="RF-17: first retry delay after a refused allocation, doubled up to --alloc-backoff-max-s")
    rn.add_argument("--alloc-backoff-max-s", type=float, default=RN.DEFAULT_ALLOC_BACKOFF_MAX_S)
    rn.add_argument("--slot-poll-s", type=float, default=RN.DEFAULT_SLOT_POLL_S, help="RF-17: slot queue poll interval")
    rn.add_argument("--session-limit", type=int, default=0,
                    help="RF-17: the account's concurrent-session limit, if known (default 0 = detected from the first refusal; "
                         "also $SNL_COLAB_SESSION_LIMIT)")
    rn.add_argument("--lost-contact-min", type=float, default=RN.DEFAULT_LOST_CONTACT_MIN,
                    help="RF-23: stop supervising a VM no poll has reached for this long; it is LEFT RUNNING (never stopped because a poll failed) for `snl offload attach`")
    rn.add_argument("--retry-backoff-s", type=float, default=RN.DEFAULT_RETRY_BACKOFF_S, help="RF-23: first wait after a failed poll / download (doubles)")
    rn.add_argument("--retry-backoff-max-s", type=float, default=RN.DEFAULT_RETRY_BACKOFF_MAX_S)
    _watchdog_options(rn)
    rv = sub.add_parser("recover"); _watchdog_options(rv); rv.add_argument("job"); rv.add_argument("--stop-only", action="store_true"); rv.add_argument("--force", action="store_true")
    rv.add_argument("--poll-attempts", type=int, default=RN.DEFAULT_RECOVER_POLL_ATTEMPTS,
                    help="RF-23: polls (with backoff) before an unreachable VM is left running -- never stopped for a failed poll")
    rv.add_argument("--retry-backoff-s", type=float, default=RN.DEFAULT_RETRY_BACKOFF_S)
    rv.add_argument("--retry-backoff-max-s", type=float, default=RN.DEFAULT_RETRY_BACKOFF_MAX_S)
    at = sub.add_parser("attach", help="RF-23: supervise the launched VMs of an interrupted run again, then merge and stop as `run` would")
    _watchdog_options(at)
    at.add_argument("job"); at.add_argument("--session", help="only this VM: download its results, stop it (single / po: merged)")
    at.add_argument("--lost-contact-min", type=float, default=None); at.add_argument("--retry-backoff-s", type=float, default=None)
    at.add_argument("--retry-backoff-max-s", type=float, default=None)
    st = sub.add_parser("stop", help="stop this job's live VM(s) now: pull partial results first, then stop and confirm")
    st.add_argument("job"); st.add_argument("--session"); _watchdog_options(st)
    mg = sub.add_parser("merge"); mg.add_argument("job"); mg.add_argument("--session", required=True)
    sw = sub.add_parser("sweep"); sw.add_argument("--job", action="append", default=[]); sw.add_argument("--jobs-root"); sw.add_argument("--stop", action="store_true")
    sub.add_parser("slots", help="RF-17: show the account-wide Colab slot queue (no network)")
    a = ap.parse_args(argv)
    a.passthrough = passthrough
    if passthrough and a.cmd not in ("pack", "run"):
        ap.error("`--` pass-through options belong to pack / run")

    if a.cmd == "status":
        exe = None
        try:
            exe = C.resolve_cmd()[0]
        except C.ColabError as ex:
            exe = "not available: %s" % ex
        print(json.dumps({"offload": "available (bundles upload as they are; no consent gate, no scanning)", "colab_cli": exe,
                          "uv_tool_hint": shutil.which("uv") is not None}, indent=1))
        return 0
    if a.cmd == "preflight":
        cli = C.ColabCLI(auth=a.auth)
        out = {}
        for k in ("version", "whoami", "usage", "sessions"):
            try:
                cp = cli.invoke([k], timeout=120, check=False)
                out[k] = {"rc": cp.returncode, "out": ((cp.stdout or "") + (cp.stderr or "")).strip()[-2000:]}
            except Exception as ex:                              # noqa: BLE001
                out[k] = {"rc": None, "out": str(ex)}
        out["signed_in"] = out["usage"]["rc"] == 0 or out["sessions"]["rc"] == 0
        print(json.dumps(out, indent=1))
        return 0 if out["signed_in"] else 1
    if a.cmd == "pack":
        try:
            plan = _plan(a, passthrough)
        except (B.BundleError, P.PinError) as ex:
            print("offload: %s" % ex); return RN.RC_ERROR
        S.write_json(S.offload_dir(a.job) / S.PACK_PLAN, {"bundle_sha256": plan["bundle_sha256"], "argv": argv, "passthrough": passthrough,
                                                         "planned": plan["created"], "note": "informational preview, not a gate"})
        print(json.dumps(plan, indent=1) if a.json else B.summary_text(plan))
        if not a.dry_run:
            man = B.pack(plan)
            print("packed %s (%d bytes); NOT uploaded" % (man["bundle_path"], man["bundle_bytes"]))
        return 0
    if a.cmd == "run":
        if getattr(a, "resume_only", False):                     # RF-10
            if a.no_resume:
                print("offload: --resume-only needs the saved records (drop --no-resume)"); return RN.RC_ERROR
            if a.tier == "2":
                print("offload: --resume-only is a tier-1 aggregation (one VM); drop --tier 2"); return RN.RC_ERROR
            if a.only and "nlrha" not in a.only:
                print("offload: --resume-only applies to the NLRHA: add nlrha to --only"); return RN.RC_ERROR
        try:
            return RN.run(a.job, a)
        except (B.BundleError, P.PinError, C.ColabError) as ex:
            print("offload: %s" % ex); return RN.RC_ERROR
    if a.cmd == "recover":
        return RN.recover(a.job, a)
    if a.cmd == "attach":                                         # RF-23
        try:
            return RN.attach(a.job, a)
        except (B.BundleError, P.PinError, C.ColabError) as ex:
            print("offload: %s" % ex); return RN.RC_ERROR
    if a.cmd == "stop":
        return RN.stop(a.job, a)
    if a.cmd == "merge":
        return RN.merge_session(a.job, a.session)
    if a.cmd == "sweep":
        return RN.sweep(a)
    if a.cmd == "slots":
        from . import slots as SL
        print(json.dumps(SL.SlotRegistry().snapshot(), indent=1))
        return 0
    return RN.RC_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
