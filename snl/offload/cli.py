"""`snl offload ...` -- see docs/README_offload.md.

    snl offload status                                   # kill switch, CLI on PATH (local only; no Colab call)
    snl offload preflight                                # colab version / whoami / usage / sessions (contacts Colab)
    snl offload pack <job> --dry-run [run options]       # what would be uploaded, what stays, the BUNDLE SHA-256
    snl offload consent <job> --bundle-sha SHA --answer yes|no --user-said "..." --relayed-by WHO
    snl offload run <job> [run options] [-- <snl run options>]
    snl offload recover <job> [--stop-only] [--force]    # VMs whose local runner died: results, then stop + confirm
    snl offload stop <job> [--session S]                 # stop live VM(s) now: partial results first, then stop + confirm
    snl offload merge <job> --session NAME               # merge a recovered single-VM session into the job
    snl offload sweep [--job J ...] [--jobs-root DIR] [--stop]

Run options (pack, consent and run must be given the same ones -- they define the bundle hash):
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
from . import consent as CN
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


def _split(argv):
    if "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1:]
    return argv, []


def _plan(a, passthrough):
    return B.build_plan(a.job, steps=a.only, passthrough=passthrough, overlays=a.include_overlay, resume=not a.no_resume,
                        cli_pins=a.pin, constraints_path=a.constraints)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    argv, passthrough = _split(argv)
    ap = argparse.ArgumentParser(prog="snl offload", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--auth", choices=["oauth2", "adc"], default="oauth2")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("preflight")
    pk = sub.add_parser("pack"); _run_options(pk)
    pk.add_argument("--dry-run", action="store_true", help="show the file list and the bundle hash; write nothing but pack_plan.json")
    pk.add_argument("--json", action="store_true")
    cn = sub.add_parser("consent"); _run_options(cn)
    cn.add_argument("--bundle-sha", required=True); cn.add_argument("--answer", required=True, choices=["yes", "no"])
    cn.add_argument("--user-said", required=True, help="the user's own answer, verbatim"); cn.add_argument("--relayed-by", required=True)
    cn.add_argument("--note", default="")
    rn = sub.add_parser("run"); _run_options(rn)
    rn.add_argument("--tier", choices=["auto", "1", "2"], default="auto")
    rn.add_argument("--tier2-member-threshold", type=int, default=800)
    rn.add_argument("--max-concurrent-vms", type=int, default=3)
    rn.add_argument("--standard-shape", action="store_true", help="ask for a standard CPU VM instead of high-mem")
    rn.add_argument("--allow-standard-shape", action="store_true", help="if high-mem cannot be allocated, accept a standard VM (disclosed)")
    rn.add_argument("--checkpoint-interval-s", type=int, default=240)
    rn.add_argument("--poll-seconds", type=int, default=15)
    rn.add_argument("--bootstrap-timeout-s", type=int, default=1800)
    rn.add_argument("--slice-time-limit-s", type=float, default=0.0,
                    help="runner-level backstop: stop a VM whose solver has run this long (pull partial results first; 0 = off). "
                         "The analyses themselves stop at their own 2 h limit per push direction / record / sweep")
    rv = sub.add_parser("recover"); rv.add_argument("job"); rv.add_argument("--stop-only", action="store_true"); rv.add_argument("--force", action="store_true")
    st = sub.add_parser("stop", help="stop this job's live VM(s) now: pull partial results first, then stop and confirm")
    st.add_argument("job"); st.add_argument("--session")
    mg = sub.add_parser("merge"); mg.add_argument("job"); mg.add_argument("--session", required=True)
    sw = sub.add_parser("sweep"); sw.add_argument("--job", action="append", default=[]); sw.add_argument("--jobs-root"); sw.add_argument("--stop", action="store_true")
    a = ap.parse_args(argv)
    a.passthrough = passthrough
    if passthrough and a.cmd not in ("pack", "consent", "run"):
        ap.error("`--` pass-through options belong to pack / consent / run")

    if a.cmd == "status":
        why = S.kill_switch()
        exe = None
        try:
            exe = C.resolve_cmd()[0]
        except C.ColabError as ex:
            exe = "not available: %s" % ex
        print(json.dumps({"offload": "DISABLED (%s)" % why if why else "available (per-job consent still required)",
                          "kill_switch": {"env": S.KILL_ENV, "file": str(S.kill_file())}, "colab_cli": exe,
                          "uv_tool_hint": shutil.which("uv") is not None}, indent=1))
        return 0
    if a.cmd == "preflight":
        why = S.kill_switch()
        if why:
            print("offload disabled (%s)" % why); return RN.RC_KILLED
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
    if a.cmd in ("pack", "consent"):
        try:
            plan = _plan(a, passthrough)
        except (B.BundleError, P.PinError) as ex:
            print("offload: %s" % ex); return RN.RC_ERROR
        if a.cmd == "pack":
            S.write_json(S.offload_dir(a.job) / CN.PACK_PLAN, {"bundle_sha256": plan["bundle_sha256"], "argv": argv, "passthrough": passthrough,
                                                              "planned": plan["created"]})
            print(json.dumps(plan, indent=1) if a.json else B.summary_text(plan))
            if plan["blocked"]:
                return RN.RC_ERROR
            if not a.dry_run:
                man = B.pack(plan)
                print("packed %s (%d bytes); NOT uploaded" % (man["bundle_path"], man["bundle_bytes"]))
            return 0
        if a.bundle_sha != plan["bundle_sha256"]:
            print("offload: the bundle now hashes to %s, not %s -- show the user the current `pack --dry-run` and ask again; "
                  "nothing recorded" % (plan["bundle_sha256"], a.bundle_sha)); return RN.RC_ERROR
        if plan["blocked"]:
            print("offload: the privacy guard blocks files of this bundle; nothing recorded"); return RN.RC_ERROR
        rec = CN.record(a.job, bundle_sha=plan["bundle_sha256"], answer=a.answer, user_said=a.user_said, relayed_by=a.relayed_by,
                        n_files=len(plan["files"]), note=a.note)
        print(json.dumps(rec, indent=1))
        return 0
    if a.cmd == "run":
        try:
            return RN.run(a.job, a)
        except (B.BundleError, P.PinError, C.ColabError) as ex:
            print("offload: %s" % ex); return RN.RC_ERROR
    if a.cmd == "recover":
        return RN.recover(a.job, a)
    if a.cmd == "stop":
        return RN.stop(a.job, a)
    if a.cmd == "merge":
        return RN.merge_session(a.job, a.session)
    if a.cmd == "sweep":
        return RN.sweep(a)
    return RN.RC_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
