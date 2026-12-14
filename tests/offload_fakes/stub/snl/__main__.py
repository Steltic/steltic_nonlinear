"""Stub `python -m snl run <job> ...` for the fake Colab VM: writes small, recognisable outputs in seconds.

It records its argv and the environment variables the offload sets (stub_argv.json, one entry per call) and follows
SNL_NLRHA_ONLY_RECORDS / NLRHA_RESUME_ONLY like the real tool. STUB_FAIL_SHARD=<records> makes that shard fail.
ex8fix2: STUB_SLEEP_PUSHOVER_S / STUB_SLEEP_NLRHA_S (seconds; NLRHA not in the resume-only aggregation) set the order in
which the tier-2 VMs finish; STUB_FAIL_PUSHOVER=1 makes the pushover step fail. RF-21: STUB_NLRHA_VERDICT sets the aggregated verdict status. timelimit: STUB_PARTIAL_FIRST=1 writes a
progress line and a recorder file before the pushover wait (for the partial-pull tests)."""
import json
import os
import pickle
import sys
import time


def _placements():
    """RF-29: the stub suite's 16.3.4 placements (STUB_PLACEMENTS, default the centre only)."""
    return (os.environ.get("STUB_PLACEMENTS") or "centre").split(",")


def _sfx(pl):
    return "" if pl == "centre" else "_m%s%s" % (pl[1], "p" if pl[0] == "+" else "m")


def _item_fail(sel):
    """STUB_FAIL_ITEM=<record>[@<placement>] fails that fleet item; STUB_FAIL_ITEM_ONCE=<marker file> only the first time."""
    want = os.environ.get("STUB_FAIL_ITEM")
    if not want or os.environ.get("SNL_NLRHA_COMPUTE_ONLY") != "1":
        return False
    r, _, pl = want.partition("@")
    if int(r) not in sel or (pl and pl != os.environ.get("SNL_NLRHA_ONLY_PLACEMENTS", "centre")):
        return False
    once = os.environ.get("STUB_FAIL_ITEM_ONCE")
    if once:
        if os.path.exists(once):
            return False
        open(once, "w").write("failed once")
    return True


def main(argv):
    assert argv[0] == "run", argv
    job = argv[1]
    a = argv[2:]
    only = []
    if "--only" in a:
        i = a.index("--only") + 1
        while i < len(a) and not a[i].startswith("--"):
            only.append(a[i]); i += 1
    n = int(a[a.index("--n-records") + 1]) if "--n-records" in a else 11
    rec = {"argv": argv, "SNL_NLRHA_ONLY_RECORDS": os.environ.get("SNL_NLRHA_ONLY_RECORDS"),
           "NLRHA_RESUME_ONLY": os.environ.get("NLRHA_RESUME_ONLY"), "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
           "cwd": os.getcwd()}
    for opt in ("--params", "--ch16", "--spectrum-file"):
        if opt in a:
            p = a[a.index(opt) + 1]
            rec[opt] = {"path": p, "exists": os.path.isfile(p), "text": open(p, encoding="utf-8").read() if os.path.isfile(p) else None}
    log = os.path.join(job, "stub_argv.json")
    calls = json.load(open(log)) if os.path.exists(log) else []
    calls.append(rec)
    json.dump(calls, open(log, "w"), indent=1)
    try:
        import overlay_probe                                     # present only when a test opts an overlay in
        rec["overlay_probe"] = overlay_probe.VALUE
        json.dump(calls, open(log, "w"), indent=1)
    except ImportError:
        pass
    steps = {}
    if "pushover" in only:
        if os.environ.get("STUB_PARTIAL_FIRST") == "1":          # timelimit: a progress line and a recorder file before the long wait
            print("[pushover X push] step 7  roof u 4.25 in (drift 0.33% H)  V/Vmax 1.000  elapsed 0m01s", flush=True)
            os.makedirs(os.path.join(job, "pushover"), exist_ok=True)
            open(os.path.join(job, "pushover", "recorder_X_partial.csv"), "w").write("u_in,V_kip\n0,0\n4.25,900\n")
        time.sleep(float(os.environ.get("STUB_SLEEP_PUSHOVER_S") or 0))
        if os.environ.get("STUB_FAIL_PUSHOVER") == "1":
            print("stub: pushover failure requested"); steps["pushover"] = {"returncode": 1, "seconds": 0}
        else:
            os.makedirs(os.path.join(job, "pushover"), exist_ok=True)
            json.dump({"stub": "pushover"}, open(os.path.join(job, "pushover", "pushover_package.json"), "w"))
            steps["pushover"] = {"returncode": 0, "seconds": 0}
    if "nlrha" in only:
        if os.environ.get("NLRHA_RESUME_ONLY") != "1":
            time.sleep(float(os.environ.get("STUB_SLEEP_NLRHA_S") or 0))
        rd = os.path.join(job, "nlrha", "records")
        os.makedirs(rd, exist_ok=True)
        sel = [int(x) for x in os.environ["SNL_NLRHA_ONLY_RECORDS"].split(",")] if os.environ.get("SNL_NLRHA_ONLY_RECORDS") else list(range(1, n + 1))
        fail = os.environ.get("STUB_FAIL_SHARD")
        if fail and os.environ.get("SNL_NLRHA_ONLY_RECORDS") == fail:
            print("stub: shard failure requested"); steps["nlrha"] = {"returncode": 1, "seconds": 0}
        elif os.environ.get("NLRHA_RESUME_ONLY") == "1":
            missing = [i for i in range(1, n + 1) for pl in _placements() if not os.path.exists(os.path.join(rd, "r%d%s.pkl" % (i, _sfx(pl))))]
            if missing:
                print("stub NLRHA_RESUME_ONLY: missing", missing); steps["nlrha"] = {"returncode": 1, "seconds": 0}
            else:
                pk = {"stub": "nlrha", "n_records": n, "from": "resume-only"}
                if os.environ.get("STUB_NLRHA_VERDICT"):              # RF-21: the verdict the aggregation reports
                    pk["verdict"] = {"status": os.environ["STUB_NLRHA_VERDICT"]}
                json.dump(pk, open(os.path.join(job, "nlrha", "nlrha_package.json"), "w"))
                steps["nlrha"] = {"returncode": 0, "seconds": 0}
        elif _item_fail(sel):
            print("stub: fleet item failure requested"); steps["nlrha"] = {"returncode": 1, "seconds": 0}
        elif os.environ.get("SNL_NLRHA_COMPUTE_ONLY") == "1":        # RF-29 fleet item: records only, no package
            pls = os.environ["SNL_NLRHA_ONLY_PLACEMENTS"].split(",") if os.environ.get("SNL_NLRHA_ONLY_PLACEMENTS") else _placements()
            time.sleep(float(os.environ.get("STUB_SLEEP_ITEM_S") or 0))
            for i in sel:
                for pl in pls:
                    pickle.dump({"key": {"record": i, "placement": pl}, "result": {"drift": 0.01 * i}},
                                open(os.path.join(rd, "r%d%s.pkl" % (i, _sfx(pl))), "wb"))
            rec["items"] = [[i, pl] for i in sel for pl in pls]
            json.dump(calls, open(log, "w"), indent=1)
            steps["nlrha"] = {"returncode": 0, "seconds": 0, "compute_only": True}
        else:
            for i in sel:
                pickle.dump({"key": {"record": i}, "result": {"drift": 0.01 * i}}, open(os.path.join(rd, "r%d.pkl" % i), "wb"))
            if not os.environ.get("SNL_NLRHA_ONLY_RECORDS"):
                json.dump({"stub": "nlrha", "n_records": n}, open(os.path.join(job, "nlrha", "nlrha_package.json"), "w"))
            steps["nlrha"] = {"returncode": 0, "seconds": 0}
    if "ddm" in only:
        assert "--steltic-engine" in a, "DDM needs the steltic engine"
        json.dump({"stub": "ddm"}, open(os.path.join(job, "ddm_results.json"), "w"))
        cp = os.path.join(job, "design", "calc_package.json")
        pkg = json.load(open(cp))
        pkg["ddm_analysis"] = {"verdict": "STUB PASS", "governing": "1.2D+1.6L"}
        json.dump(pkg, open(cp, "w"), indent=1)
        steps["ddm"] = {"returncode": 0, "seconds": 0}
    json.dump({"job": job, "steps": steps}, open(os.path.join(job, "snl_run.json"), "w"), indent=1)
    json.dump({"building": os.path.basename(job), "steps": sorted(steps)}, open(os.path.join(job, "snl_summary.json"), "w"), indent=1)
    open(os.path.join(job, "four_analyses.html"), "w").write("<html><body class='x'><h1>stub</h1></body></html>")
    print("stub snl run done:", sorted(steps))
    return 1 if any(v["returncode"] for v in steps.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
