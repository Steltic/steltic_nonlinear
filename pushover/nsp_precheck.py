"""RF-12 (2026-12-12): NSP applicability pre-check before any push -- the higher-mode part of ASCE 41-23 7.3.2.1.

`snl run` asks this before it orders the steps: where higher-mode effects are significant (a storey-shear ratio above
1.30 in either direction) the NSP is not permitted alone and the NLRHA governs, so the NLRHA runs first and the NSP
is skipped when the NLRHA fails ("not run, superseded by the NLRHA failure"). The strength-ratio part of 7.3.2.1
(mu_strength vs mu_max) needs the capacity curve and is not pre-checked; the NSP evaluates both tests as before.

The check is the one the push itself makes (postprocess.higher_mode_check on nonlinear_model.modal_pattern, after
gravity on the initial-stiffness model, with the C1-10 spectrum route), so the pre-check and the NSP report the same
ratios. Written to <out>/nsp_precheck.json by `python -m pushover run <package> --precheck` (no push).
"""
from __future__ import annotations

import json
import os
import time

SCHEMA = "snl.nsp_precheck/1"


def spectrum(prm, basis, hazard_factor=1.0):
    """(S_XS, S_X1, sa_fn, T_L, label) of the NSP spectrum route, as postprocess.nsp_target builds them (the ratio does
    not depend on the hazard level: BSE-1N and BSE-2N have the same shape)."""
    route = prm.get("_spectrum_route") or {}
    mp = route.get("route") == "multi_period"
    SXS, SX1 = basis.SDS * hazard_factor, basis.SD1 * hazard_factor
    if mp:
        from nlrha import spectrum_route as SR
        frac = float(hazard_factor) / 1.5
        sa_fn = lambda T, _r=route, _f=frac: _f * float(SR.mcer_sa(_r, T))       # noqa: E731
        _sx = SR.sx_21_4(route["periods"], [frac * a for a in route["sa_mcer"]], route["TL_s"], route.get("vs30_m_s"))
        SXS, SX1 = _sx["SXS"], _sx["SX1"]
        TL = route.get("TL_s") or prm.get("_TL_s")
        label = "multi-period route (%s), T_L %.1f s" % (route.get("source"), TL)
    else:
        sa_fn, TL, label = None, prm.get("_TL_s"), None
    return SXS, SX1, sa_fn, TL, label


def check(pkg, prm, loads, PG, axes=("X", "Y")):
    """Higher-mode test per axis on the pushover model (built per axis exactly as for the push, gravity applied)."""
    import openseespy.opensees as ops
    from . import nonlinear_model as NM, postprocess as PP
    SXS, SX1, sa_fn, TL, label = spectrum(prm, pkg.basis, 1.0)
    out = dict(schema=SCHEMA, at=time.strftime("%Y-%m-%dT%H:%M:%S"), clause="ASCE 41-23 7.3.2.1 item 2 (higher modes)",
               limit=PP.HM_RATIO_LIMIT, axes={}, note="pre-check before any push (RF-12); the strength-ratio test (item 1) "
               "needs the capacity curve and is made by the NSP")
    for ax in axes:
        t0 = time.time()
        try:
            NM.build_nonlinear(pkg, prm, PG)
            ok = NM._apply_gravity(loads)
            if ok != 0:
                raise RuntimeError("gravity stage failed (%d)" % ok)
            ops.wipeAnalysis()
            pat = NM.modal_pattern(pkg, ax)
            hm = PP.higher_mode_check(pat, SXS, SX1, TL=TL, sa_fn=sa_fn, spectrum_label=label)
            hm.pop("ratios", None)
            out["axes"][ax] = dict(hm, T1=pat.get("T1"), seconds=round(time.time() - t0, 1))
        except Exception as ex:                                   # noqa: BLE001 -- said, never a silent "permitted"
            out["axes"][ax] = dict(status="not_evaluated", reason="pre-check failed: %s" % str(ex)[:200], seconds=round(time.time() - t0, 1))
        finally:
            try:
                ops.wipe()
            except Exception:                                     # noqa: BLE001
                pass
    sts = [a.get("status") for a in out["axes"].values()]
    ratios = [a["max_ratio"] for a in out["axes"].values() if isinstance(a.get("max_ratio"), (int, float))]
    out["max_ratio"] = max(ratios) if ratios else None
    out["significant"] = "significant" in sts
    out["status"] = "significant" if out["significant"] else ("not_evaluated" if "not_evaluated" in sts or not sts else "not_significant")
    out["nlrha_first"] = out["significant"]
    return out


def write(out_dir, res):
    os.makedirs(out_dir, exist_ok=True)
    p = os.path.join(out_dir, "nsp_precheck.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, default=str)
    return p
