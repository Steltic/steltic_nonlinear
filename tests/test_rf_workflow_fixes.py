"""Workflow fixes RF-4 .. RF-10 (Ex8 workflow test, 2026-12-12): streamed NLRHA aggregation and its memory route,
resume-only aggregation, the NSP-superseded rule, redesign targets, the HR brace Lc handoff and tier-1 resume-only
offload. Synthetic data only; no network, no specification text."""
import json
import os
import pickle
import shutil
import types

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
EX22 = os.path.join(os.path.dirname(HERE), "examples", "Ex22_SMF")


# ------------------------------------------------------------------------------------------------ RF-4 (a) stream
def _full_record(i, n=40):
    t = [0.1 * k for k in range(n)]
    return dict(record="R%d" % i, label="rec %d" % i, converged=True, status="completed", peak_story_drift=[[0.01 * i, 0.02]],
                frames=dict(t=t, story=[[[0.1 * k, 0.0, 0.0]] for k in range(n)], brace_tags=[7], brace=[[0.001 * k] for k in range(n)],
                            ag=[[0.01 * k * (-1) ** k, 0.002 * k] for k in range(n)], hinge_tags=[11, 12], hinge=[[0.0, 0.0001 * k] for k in range(n)],
                            masters=[99]))


def test_slim_keeps_everything_but_the_frames_and_reloads_them(tmp_path):
    from nlrha import streaming as ST
    r = _full_record(3)
    s = ST.slim(r, "records/r3.pkl", key={"k": 1})
    assert "frames" in r and "frames" not in s                                     # input untouched, copy slimmed
    assert {k: v for k, v in s.items() if k != "frames_ref"} == {k: v for k, v in r.items() if k != "frames"}
    ref = s["frames_ref"]
    assert ref["file"] == "records/r3.pkl" and ref["n"] == 40 and ref["brace_tags"] == [7] and ref["hinge_tags"] == [11, 12]
    ag = r["frames"]["ag"]
    assert ref["pga"] == max(max(abs(a[0]), abs(a[1])) for a in ag) and abs(ref["dt"] - 0.1) < 1e-12
    os.makedirs(tmp_path / "records")
    pickle.dump(dict(key={"k": 1}, result=r), open(tmp_path / "records" / "r3.pkl", "wb"))
    assert ST.frames_of(s, str(tmp_path)) == r["frames"]
    pickle.dump(dict(key={"k": 2}, result=r), open(tmp_path / "records" / "r3.pkl", "wb"))
    assert ST.frames_of(s, str(tmp_path)) is None                                  # overwritten by another run: not used
    assert ST.slim(dict(record="R1", converged=False)) == dict(record="R1", converged=False)


def test_run_suite_holds_slim_results_and_saves_full_files(tmp_path):
    from nlrha import cli
    jobs = list(range(3)); labels = [("R%d" % i, "rec %d" % i) for i in jobs]; keys = [dict(record="R%d" % i) for i in jobs]
    rec_dir = str(tmp_path / "records")
    res, _ = cli._run_suite(jobs, labels, 0, 1, 1, rec_dir=rec_dir, keys=keys, worker=_full_record)
    assert all("frames" not in r and r["frames_ref"]["file"] == "records/r%d.pkl" % (i + 1) for i, r in enumerate(res))
    d = pickle.load(open(os.path.join(rec_dir, "r2.pkl"), "rb"))
    assert d["result"]["frames"]["t"][:2] == [0.0, 0.1]                            # the file keeps the full record
    res2, _ = cli._run_suite(jobs, labels, 0, 1, 1, rec_dir=rec_dir, keys=keys, resume=True, worker=lambda j: 1 / 0)
    assert [r["record"] for r in res2] == ["R0", "R1", "R2"] and all("frames" not in r for r in res2)
    from nlrha import streaming as ST
    assert ST.frames_of(res2[1], str(tmp_path)) == _full_record(1)["frames"]


def test_viewer_core_writes_streamed_parts_identically(tmp_path):
    from nlrha import viewer_core as VC
    nodes = {1: (0, 0, 0), 2: (240, 0, 0), 3: (0, 0, 144), 4: (240, 0, 144), 99999: (120, 0, 144)}
    els = [(1, "col", "W14X90", 1, 3), (2, "col", "W14X90", 2, 4), (3, "beam", "W24X62", 3, 4)]
    model = VC.model_dict(nodes, els, fixed=[1, 2], diaphragms=[(3, 99999, [3, 4])], support_label="fixed")
    frames = [dict(t=[0.0, 0.1], story=[[1.5, 2]]), dict(t=[0.0, 0.2], story=[[3, 4.25]])]
    a, b = str(tmp_path / "a.html"), str(tmp_path / "b.html")
    VC.render(a, "t", "nlrha", dict(title="t"), model, dict(records=[dict(id=1, frames=frames[0]), dict(id=2, frames=frames[1])]), "", "", "", amp=5)
    calls = []
    def part(k):
        def f():
            calls.append(k); return frames[k]
        return f
    tok = [VC.stream_token(k) for k in range(2)]
    VC.render(b, "t", "nlrha", dict(title="t"), model, dict(records=[dict(id=1, frames=tok[0]), dict(id=2, frames=tok[1])]), "", "", "", amp=5,
              stream={tok[0]: part(0), tok[1]: part(1)})
    assert open(a, encoding="utf-8").read() == open(b, encoding="utf-8").read() and calls == [0, 1]


# ------------------------------------------------------------------------------------------------ RF-4 (b) route
def test_preflight_threshold_and_routes(monkeypatch):
    from nlrha import streaming as ST
    sizes = [10 * 2 ** 20] * 55                                                    # 55 records of 10 MB
    est = ST.estimate_gb(sizes)
    assert abs(est - (0.6 + (0.25 * 550 + 4.0 * 10 + 0.5 * 550) / 1024)) < 1e-9
    monkeypatch.setenv("SNL_FREE_MEM_GB", "4.9")
    d = ST.preflight("auto", sizes)
    assert d["decision"] == "local" and d["need_gb"] == round(2.8 + est, 2)
    monkeypatch.setenv("SNL_FREE_MEM_GB", "3.0")
    assert ST.preflight("auto", sizes)["decision"] == "offload"
    assert ST.preflight("local", sizes)["decision"] == "local"
    monkeypatch.setenv("SNL_FREE_MEM_GB", "64")
    assert ST.preflight("offload", sizes)["decision"] == "offload"
    monkeypatch.setenv("SNL_AGG_FLOOR_GB", "63.5")
    assert ST.preflight("auto", sizes)["decision"] == "offload"
    monkeypatch.delenv("SNL_FREE_MEM_GB"); monkeypatch.setattr(ST, "free_memory_gb", lambda: None)
    d = ST.preflight("auto", sizes)
    assert d["decision"] == "local" and "could not be read" in d["reason"]
    with pytest.raises(ValueError):
        ST.route_arg("cloud")
    monkeypatch.setenv("SNL_AGG_ROUTE", "local")
    assert ST.route_arg(None) == "local" and ST.route_arg("offload") == "offload"


def test_agg_gate_stops_with_route_code_when_memory_is_short(tmp_path, monkeypatch):
    from nlrha import cli, streaming as ST
    rec = tmp_path / "records"; rec.mkdir()
    for i in range(3):
        (rec / ("r%d.pkl" % (i + 1))).write_bytes(b"x" * 1000)
    monkeypatch.setenv("SNL_FREE_MEM_GB", "1.0")
    with pytest.raises(SystemExit) as ex:
        cli._agg_gate(str(tmp_path), str(rec), "auto", "aggregation")
    assert ex.value.code == ST.AGG_ROUTE_RC
    d = ST.read_route(str(tmp_path))
    assert d["decision"] == "offload" and d["n_files"] == 3
    monkeypatch.setenv("SNL_FREE_MEM_GB", "32")
    assert cli._agg_gate(str(tmp_path), str(rec), "auto", "aggregation")["decision"] == "local"
    assert cli._agg_gate(str(tmp_path), str(rec), "local", "aggregation")["decision"] == "local"


def _snl_job(tmp_path):
    job = os.path.join(str(tmp_path), "Ex22_SMF")
    shutil.copytree(EX22, job, ignore=shutil.ignore_patterns("*.pkl", "__pycache__"))
    return job


def test_snl_run_hands_a_short_memory_aggregation_to_offload(tmp_path, monkeypatch):
    from snl import cli
    from nlrha import streaming as ST
    job = _snl_job(tmp_path)
    calls, envs = [], []
    def fake_run(cmd, log, env=None, cwd=None):
        calls.append(cmd); envs.append(dict(env or {}))
        if cmd[2] == "nlrha":
            ST.record_route(os.path.join(job, "nlrha"), dict(decision="offload", reason="free 1.00 GB < floor 2.80 GB + estimate 1.20 GB"))
            return dict(returncode=ST.AGG_ROUTE_RC, seconds=0, log=log)
        return dict(returncode=0, seconds=0, log=log)
    monkeypatch.setattr(cli, "_run", fake_run)
    rc = cli.main(["run", job, "--only", "nlrha", "--no-criteria", "--dt", "0.01", "--n-records", "11"])
    st = json.load(open(os.path.join(job, "snl_run.json")))
    off = calls[-1]
    assert off[1:4] == ["-m", "snl", "offload"] and off[4] == "run" and "--resume-only" in off and off[off.index("--tier") + 1] == "1"
    assert off[off.index("--only") + 1] == "nlrha" and "--" in off
    pt = off[off.index("--") + 1:]
    assert pt[pt.index("--dt") + 1] == "0.01" and pt[pt.index("--n-records") + 1] == "11" and "--agg-route" not in pt
    assert st["steps"]["nlrha"]["agg_route"]["decision"] == "offload" and st["steps"]["nlrha"]["aggregation"]["offload"]["returncode"] == 0
    assert rc == 0


def test_aggregate_only_sets_resume_only(tmp_path, monkeypatch):
    from snl import cli
    job = _snl_job(tmp_path)
    seen = []
    monkeypatch.setattr(cli, "_run", lambda cmd, log, env=None, cwd=None: seen.append((cmd, dict(env or {}))) or dict(returncode=0, seconds=0, log=log))
    assert cli.main(["run", job, "--only", "nlrha", "--aggregate-only", "--no-criteria"]) == 0
    cmd, env = seen[-1]
    assert "--resume" in cmd and env.get("NLRHA_RESUME_ONLY") == "1"
    seen.clear()
    assert cli.main(["run", job, "--only", "nlrha", "--resume", "--no-criteria"]) == 0
    assert seen[-1][1].get("NLRHA_RESUME_ONLY") in (None, "")                       # a resume that may compute is unchanged


# ------------------------------------------------------------------------------------------------ RF-5
def _po(status="permitted_with_LDP", ratio=1.42, pending=(), stopped=False):
    acc = {"BSE-1N": {"status": "evaluated"}, "BSE-2N": ({"status": "target_not_reached", "reason": "stopped_before_target",
                                                         "shortfall": {"stopped_by": "time_limit"}} if stopped else {"status": "evaluated"})}
    return {"directions": {"X": {"nsp": {"BSE-1N": {"nsp_status": status, "higher_modes": {"max_ratio": ratio}},
                                         "BSE-2N": {"nsp_status": status, "higher_modes": {"max_ratio": ratio}}}, "acceptance": acc}},
            "directions_pending": list(pending)}


def test_nsp_superseded_rule():
    from snl import workflow as W
    nl_fail = {"verdict": {"status": "NOT ACCEPTABLE"}}
    nl_ok = {"verdict": {"status": "ACCEPTABLE"}}
    r = W.nsp_superseded("", po=_po(stopped=True), nl=nl_fail, step={"returncode": 0})
    assert r["superseded"] and r["text"] == "not completed, superseded by the NLRHA failure" and "1.42 > 1.30" in r["why"]
    assert W.nsp_superseded("", po=_po(pending=["Y"]), nl=nl_fail, step={"returncode": 0})["superseded"]
    assert W.nsp_superseded("", po=_po(), nl=nl_fail, step={"returncode": 1})["superseded"]
    assert not W.nsp_superseded("", po=_po(), nl=nl_fail, step={"returncode": 0})["superseded"]               # completed NSP keeps its verdict
    assert not W.nsp_superseded("", po=_po(stopped=True), nl=nl_ok, step={"returncode": 0})["superseded"]    # NLRHA passes: NSP still needed
    assert not W.nsp_superseded("", po=_po("permitted", 1.1, stopped=True), nl=nl_fail, step={"returncode": 0})["superseded"]
    assert not W.nsp_superseded("", po=_po(stopped=True), nl={"verdict": {"status": "INCOMPLETE"}}, step={"returncode": 0})["superseded"]
    assert W.nsp_superseded("", po=_po("not_permitted", 1.0, stopped=True), nl=nl_fail, step={"returncode": 0})["superseded"]


def test_nsp_failure_never_skips_the_nlrha_and_superseded_is_recorded(tmp_path, monkeypatch):
    from snl import cli
    job = _snl_job(tmp_path)
    order = []
    def fake_run(cmd, log, env=None, cwd=None):
        if "--precheck" in cmd:                                                       # RF-12 pre-check: no file -> default order
            return dict(returncode=0, seconds=0, log=log)
        order.append(cmd[2])
        if cmd[2] == "pushover":
            json.dump(_po(stopped=True), open(os.path.join(job, "pushover", "pushover_package.json"), "w"))
            return dict(returncode=1, seconds=0, log=log)
        if cmd[2] == "nlrha":
            pk = json.load(open(os.path.join(job, "nlrha", "nlrha_package.json")))
            pk["verdict"]["status"] = "NOT ACCEPTABLE"; pk["verdict"]["overall"] = False
            json.dump(pk, open(os.path.join(job, "nlrha", "nlrha_package.json"), "w"))
        return dict(returncode=0, seconds=0, log=log)
    monkeypatch.setattr(cli, "_run", fake_run)
    monkeypatch.setattr("snl.compare.build", lambda job, **k: "skipped")
    rc = cli.main(["run", job, "--only", "pushover", "nlrha", "--no-criteria", "--nsp-mode", "sequential"])     # RF-5 in the sequential order (RF-12 concurrent: tests/test_rf_a_nsp_concurrent.py)
    st = json.load(open(os.path.join(job, "snl_run.json")))
    assert order == ["pushover", "nlrha"]
    assert st["steps"]["pushover"]["superseded"]["text"] == "not completed, superseded by the NLRHA failure"
    assert rc == 0                                                                    # superseded, not a failed step of this loop


def test_four_analyses_sheet_shows_the_superseded_nsp(tmp_path):
    from snl import compare
    job = _snl_job(tmp_path)
    sup = dict(superseded=True, text="not completed, superseded by the NLRHA failure", rule="RF-5", why="NLRHA governs; NSP stopped")
    compare.build(job, superseded=sup)
    summ = json.load(open(os.path.join(job, "snl_summary.json"), encoding="utf-8"))
    assert summ["pushover"]["status"] == sup["text"] and summ["pushover"]["superseded"]["rule"] == "RF-5"
    assert "superseded by the NLRHA failure" in open(os.path.join(job, "four_analyses.html"), encoding="utf-8").read()
    compare.build(job, superseded=dict(superseded=False))                              # a completed NSP: no superseded status
    summ = json.load(open(os.path.join(job, "snl_summary.json"), encoding="utf-8"))
    assert summ["pushover"].get("status") != sup["text"]


def test_viewer3d_streams_frames_from_record_files(tmp_path):
    """RF-4 (a): a slim record with frames_ref is read back from its file; a moved file is skipped and said."""
    from nlrha import streaming as ST
    out = str(tmp_path); os.makedirs(os.path.join(out, "records"))
    r = _full_record(1)
    with open(os.path.join(out, "records", "r1.pkl"), "wb") as f:
        pickle.dump(dict(key={"k": 1}, result=r), f)
    s = ST.slim(r, "records/r1.pkl", {"k": 1})
    assert ST.frames_of(s, out) == r["frames"]
    os.remove(os.path.join(out, "records", "r1.pkl"))
    assert ST.frames_of(s, out) is None and ST.has_frames(s)


# ------------------------------------------------------------------------------------------------ RF-6
class _S(types.SimpleNamespace):
    pass


def test_per_record_fc_hits_are_complete_and_the_display_is_truncated():
    from nlrha import acceptance as AC
    fc_all = [dict(ele=100 + k, section="W14X90", z_in=0.0, cls="critical", Qns=dict(P=100.0, Mmaj=0.0, Mmin=0.0), flex=dict(major="force", minor="force"),
                   cap=dict(phiPn=200.0 + k), exempt=False, ex2=None) for k in range(5)]
    res = [dict(record="R1", status="completed", converged=True, peak_colN={100 + k: 400.0 for k in range(5)}, col_env={}, col_grav={})]
    hits = AC._per_record_fc_hits(res, fc_all, 1.0, 1.5, 1.0, 1.3, "informative", {}, {}, 1.0, "critical")
    assert len(hits["R1"]) == 5 and all(h["kind"] == "column" and h["ele"] in range(100, 105) for h in hits["R1"])
    flags = AC._per_record_fc_flags(res, fc_all, 1.0, 1.5, 1.0, 1.3, "informative", {}, {}, 1.0, "critical")
    assert len(flags["R1"]) == 4 and flags["R1"][-1] == "... and 2 more force-controlled exceedance(s)"
    assert [h["text"] for h in hits["R1"]][:3] == flags["R1"][:3]


def test_redesign_targets_group_item3_item2_item5_and_suite():
    from nlrha import redesign as RD
    pkg = types.SimpleNamespace(model=types.SimpleNamespace(
        nodes={1: (0, 0, 0), 2: (0, 0, 156), 3: (240, 0, 0), 4: (240, 0, 156), 5: (0, 0, 312), 6: (240, 0, 312)},
        elements=[dict(tag=1, n1=1, n2=2), dict(tag=2, n1=3, n2=4), dict(tag=3, n1=2, n2=4), dict(tag=4, n1=5, n2=6)]),
        schedule={1: dict(section="W14X90", member="col"), 2: dict(section="W14X90", member="col"), 3: dict(section="W21X44"), 4: dict(section="W21X44")})
    spec = _S(b_pl=0.05, b_c=None, b_t=None)
    def rec(name, rot, pk):
        return dict(record=name, label="lab " + name, heights=[156.0, 156.0], peak_story_drift=pk,
                    peak_def={31: rot, 41: 0.01}, signed_def={31: (rot, -rot), 41: (0.01, -0.01)}, specs={31: spec, 41: spec},
                    hinges_meta={31: dict(kind="beam", section="W21X44", ele=3, z=156.0), 41: dict(kind="beam", section="W21X44", ele=4, z=312.0)})
    lim = dict(mean_limit=0.04, unacceptable_peak=0.06)
    hits_c = {"A": [dict(kind="column", section="W14X90", ele=1, z_in=0.0, cls="critical", DC=1.034, text="t")],
              "B": [dict(kind="column", section="W14X90", ele=2, z_in=0.0, cls="critical", DC=1.116, text="t"),
                    dict(kind="EBF brace", section="HSS9X9X5/8", ele=None, elements=[77, 78], z_in=312.0, cls="critical", DC=1.2, text="t")]}
    acc_c = dict(limits=lim, per_record=[dict(record="A", label="lab A", status="completed", flags=["x"]),
                                         dict(record="B", label="lab B", status="completed", flags=["peak story drift 7.00% > 150% of mean limit (6.00%)"])],
                 story=[dict(story=1, mean_X=0.045, mean_Y=0.01), dict(story=2, mean_X=0.02, mean_Y=0.01)],
                 deformation_groups=[dict(kind="beam", section="W21X44", z_in=156, DC_CP=1.004, DC_valid=0.5), dict(kind="beam", section="W21X44", z_in=312, DC_CP=1.01, DC_valid=0.6)],
                 force_controlled_columns=[], force_controlled_ebf_braces=[], verdict={}, _fc_record_hits=hits_c)
    res_c = [rec("A", 0.06, [[0.03, 0.01], [0.02, 0.01]]), rec("B", 0.08, [[0.07, 0.01], [0.02, 0.01]])]
    acc_x = dict(acc_c, per_record=[dict(record="A", label="lab A", status="completed", flags=[])],
                 _fc_record_hits={"A": [dict(kind="column", section="W14X90", ele=1, z_in=0.0, cls="critical", DC=1.05, text="t")]})
    t = RD.targets([("centre", acc_c, res_c), ("+X", acc_x, [rec("A", 0.07, [[0.03, 0.01], [0.02, 0.01]])])], pkg)
    i3 = {(r["kind"], r["section"], r["storey"]): r for r in t["item3"]}
    col = i3[("column", "W14X90", 1)]
    assert col["DC"] == 1.116 and col["DC_2dp"] == 1.12 and col["governing_label"] == "lab B" and col["n_records"] == 2
    assert col["n_record_placements"] == 3 and col["elements"] == [1, 2] and col["lines"] == ["column line X=0.0 ft, Y=0.0 ft", "column line X=20.0 ft, Y=0.0 ft"]
    assert i3[("EBF brace", "HSS9X9X5/8", 2)]["elements"] == [77, 78]
    (b2,) = t["item2"]
    assert b2["section"] == "W21X44" and b2["storey"] == 1 and b2["line"] == "X-direction line Y=0.0 ft" and abs(b2["ratio_to_b"] - 1.6) < 1e-9
    assert b2["n_records"] == 2 and b2["governing_record"] == "B"
    (d5,) = t["item5"]
    assert d5["storey"] == 1 and d5["direction"] == "X" and d5["governing_record"] == "B"
    checks = {(r["check"], r.get("storey"), r.get("z_in"), r["placement"]) for r in t["suite"]}
    assert ("mean_drift", 1, None, "centre") in checks and ("deformation_CP", None, 312, "centre") in checks
    assert ("deformation_CP", None, 156, "centre") not in checks                       # 1.004 rounds to 1.00: passes (B29)
    blk = RD.package(dict(verdict={"status": "NOT ACCEPTABLE"}), t, ["centre", "+X"], "centre")
    assert blk["schema"] == RD.SCHEMA and blk["counts"]["item3"] == 2 and blk["any"]
    assert RD.display_rows(blk, limit=0)


# ------------------------------------------------------------------------------------------------ RF-7
def _brace_pkg(calc=None):
    nodes = {1: (0, 0, 0), 2: (240, 0, 156), 3: (480, 0, 0)}
    model = types.SimpleNamespace(nodes=nodes, elements=[dict(tag=10, n1=1, n2=2), dict(tag=11, n1=3, n2=2)])
    return types.SimpleNamespace(model=model, schedule={10: dict(section="HSS6X6X1/2", member="brace"), 11: dict(section="HSS6X6X1/2", member="brace")},
                                 calc=calc or {}, root=None, basis=None)


def test_brace_lc_from_hr_export_precedence(monkeypatch):
    from pushover import nonlinear_model as NM
    L = float(np.hypot(240, 156))
    exp = {"schema": "steltic.brace_Lc/1", "units": "in", "source": {"engine": "steltic", "rev": "abc1234", "rule": "static_model._brace_length"},
           "by_element": {"10": {"Lc_in": 250.0, "L_wp_in": round(L, 1), "K": 0.87, "basis": "declared", "x_crossing": False, "default_used": False}},
           "by_group": {"HSS6X6X1/2": {"Lc_in": 999.0, "n_braces": 2, "basis": "group max"}}}
    monkeypatch.setattr(NM, "member_kind", lambda pkg, e: "brace")
    monkeypatch.setattr(NM, "package_cfg", lambda pkg: ({}, "cfg.py"))
    prm = {"brace_axial": {"K_effective": 1.0}}
    pkg = _brace_pkg({"brace_effective_length": exp})
    lc10, s10 = NM.brace_Lc(pkg, {}, prm, pkg.model.elements[0], L)
    lc11, s11 = NM.brace_Lc(pkg, {}, prm, pkg.model.elements[1], L)
    assert lc10 == 250.0 and "by_element" in s10 and "abc1234" in s10 and " x " not in s10
    assert abs(lc11 - L) < 1e-9 and "capped" in s11                                   # group max capped at this brace's WP length
    pkg0 = _brace_pkg()
    lc, s = NM.brace_Lc(pkg0, {}, prm, pkg0.model.elements[0], L)
    assert abs(lc - L) < 1e-9 and "export missing" in s and "fallback" in s           # disclosed fallback
    monkeypatch.setattr(NM, "package_cfg", lambda pkg: ({"brace_length": 200.0}, "cfg.py"))
    pkg = _brace_pkg({"brace_effective_length": exp})
    assert NM.brace_Lc(pkg, {}, prm, pkg.model.elements[0], L) == (200.0, "cfg brace_length")   # the cfg override still wins
    exp2 = dict(exp, by_element={"10": dict(exp["by_element"]["10"], default_used=True, Lc_in=round(L, 1))})
    pkg = _brace_pkg({"brace_effective_length": exp2})
    monkeypatch.setattr(NM, "package_cfg", lambda pkg: ({}, "cfg.py"))
    assert "default_used" in NM.brace_Lc(pkg, {}, prm, pkg.model.elements[0], L)[1]


def test_record_key_covers_the_brace_export_only_when_present(tmp_path):
    from nlrha import cli as NC
    job = _snl_job(tmp_path)
    args = types.SimpleNamespace(params=None, package=job, dt=0.01, integrator="hht", xi=0.025, free_vib=5.0, plasticity="imk", member_nseg=1)
    rec = dict(id="R1", sf=1.0, x_comp=1)
    k0 = NC._record_key(args, rec)
    assert "brace_lc" not in k0
    p = os.path.join(job, "design", "calc_package.json")
    calc = json.load(open(p)); calc["brace_effective_length"] = {"by_element": {"5": {"Lc_in": 100.0}}}
    json.dump(calc, open(p, "w"))
    k1 = NC._record_key(args, rec)
    assert k1["brace_lc"] and {k: v for k, v in k1.items() if k != "brace_lc"} == k0
