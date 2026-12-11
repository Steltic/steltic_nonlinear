"""spectrum_route.py -- C1-10: the two spectrum routes of the NLRHA scaling target and the NSP target displacement.

Multi-period route (the DEFAULT whenever multi-period values are available)
    ASCE 7-22 11.4.5 / 11.4.5.1 (grounded: plan c1-SNL-002a q09): the design spectrum at the 22 fixed periods 0-10 s is
    two thirds of the USGS multi-period 5 %-damped MCE_R ordinates for the site class; between the fixed periods it is
    interpolated LINEARLY in T and Sa; above the last period (10 s) it is Sa(10) x 10 / T up to T_L and
    Sa(10) x 10 x T_L / T^2 beyond T_L -- read as printed: when T_L <= 10 s the second form applies at every T > 10 s,
    a step down at 10 s (flagged in the route record).
    NLRHA Method 1 target (16.2.1.1 -> 11.4.6, plan c1-SNL-002a q10-q13): 1.5 x that design spectrum, i.e. the USGS
    MCE_R ordinates themselves, same interpolation.
    ASCE 41-23 2.3.2 / 2.3.2.1 (plan c1-SNL-002a q15-q17): the NSP spectrum is the USGS multi-period spectrum at the
    hazard level (no 2/3 factor in ASCE 41): BSE-2N = the MCE_R ordinates, BSE-1N = 2/3 of them (2.3.1.1 / 2.3.1.2);
    same interpolation and long-period rule. Where S_XS / S_X1 are needed they come from the multi-period spectrum by
    ASCE 7-22 21.4 (grounded: plan nlfix-c1-001 q1, q2): S_XS = 90 % of the largest Sa over 0.2-5 s; S_X1 = 90 % of the
    largest T Sa over 1-2 s (v_s > 1,450 ft/s) or 1-5 s (otherwise), not less than Sa(1 s).
    Sources: (i) the existing USGS design-maps call (`nlrha hazard`, site_hazard.fetch_design) for a site latitude /
    longitude and site class, (ii) a job file (--spectrum-file), (iii) a site_hazard.json already written by
    `nlrha hazard` for the package.

Two-period route (fallback, ASCE 7-22 11.4.5 Exception 2 / 11.4.5.2; ASCE 41-23 2.3.2 / 2.3.2.2)
    Used only where no multi-period values are available, e.g. an unlocated example building. The report states the
    route and the reason. A site that is GIVEN but whose USGS values cannot be fetched stops the run, unless the caller
    passes allow_two_period_fallback (disclosed). Never a silent fallback.

This module adds no run-time specification retrieval (B37); the USGS fetch is the existing data call."""
import json
import math
import os

import numpy as np

# 11.4.5.1 fixed periods (grounded: plan c1-SNL-002a q09)
MP_PERIODS = (0.0, 0.01, 0.02, 0.03, 0.05, 0.075, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 7.5, 10.0)
VS_THRESHOLD_FT_S = 1450.0          # ASCE 7-22 21.4 (plan nlfix-c1-001 q1): the S_D1 period window switches at 1,450 ft/s
FT_PER_M = 1.0 / 0.3048

EXC2_REASON_DEFAULT = ("no site location and no multi-period MCE_R values were supplied (unlocated building): the two-period "
                       "spectrum is used under ASCE 7-22 11.4.5 Exception 2 and ASCE 41-23 2.3.2 / 2.3.2.2")


class SpectrumRouteError(RuntimeError):
    """A site was given but its multi-period values could not be obtained (and no explicit fallback was allowed)."""


# --------------------------------------------------------------------------- multi-period interpolation
def mp_sa(T, periods, sa, TL):
    """The multi-period spectrum at T (scalar or array): linear in T and Sa between the ordinates; above the last
    ordinate period Tn (10 s for the 22 fixed periods) Sa(Tn) Tn / T up to T_L and Sa(Tn) Tn T_L / T^2 beyond T_L
    (11.4.5.1 / ASCE 41-23 2.3.2.1 item 3, as printed). Below the first ordinate period: the first ordinate."""
    p = np.asarray(periods, float); s = np.asarray(sa, float)
    o = np.argsort(p); p, s = p[o], s[o]
    Tn, Sn = float(p[-1]), float(s[-1])
    T = np.asarray(T, float)
    out = np.interp(T, p, s)
    hi = T > Tn
    if np.any(hi):
        Th = T[hi] if T.ndim else T
        long = np.where(Th <= TL, Sn * Tn / Th, Sn * Tn * TL / Th ** 2)
        if T.ndim:
            out = np.array(out, float); out[hi] = long
        else:
            out = long
    return float(out) if np.ndim(out) == 0 else out


def sx_21_4(periods, sa, TL, vs30_m_s=None, step=0.005):
    """ASCE 7-22 21.4 applied to a multi-period spectrum (ASCE 41-23 2.3.2.1: S_XS replaces S_DS, S_X1 replaces S_D1;
    grounded: plan nlfix-c1-001 q1, q2). Returns dict(SXS, SX1, window_s, basis). The S_X1 window is 1-2 s where the
    site v_s exceeds 1,450 ft/s and 1-5 s otherwise; with v_s unknown the 1-5 s window is used (it can only give the
    larger S_X1) and the basis says so."""
    Ts = np.arange(0.2, 5.0 + 1e-9, step)
    SXS = 0.9 * float(np.max(mp_sa(Ts, periods, sa, TL)))
    if vs30_m_s is not None and float(vs30_m_s) * FT_PER_M > VS_THRESHOLD_FT_S:
        win, why = (1.0, 2.0), "v_s %.0f m/s (%.0f ft/s) > 1,450 ft/s: window 1-2 s" % (float(vs30_m_s), float(vs30_m_s) * FT_PER_M)
    elif vs30_m_s is not None:
        win, why = (1.0, 5.0), "v_s %.0f m/s (%.0f ft/s) <= 1,450 ft/s: window 1-5 s" % (float(vs30_m_s), float(vs30_m_s) * FT_PER_M)
    else:
        win, why = (1.0, 5.0), "site v_s not known: window 1-5 s taken (gives the larger S_X1; conservative reading)"
    T1 = np.arange(win[0], win[1] + 1e-9, step)
    SX1 = max(0.9 * float(np.max(T1 * mp_sa(T1, periods, sa, TL))), float(mp_sa(1.0, periods, sa, TL)))
    return dict(SXS=SXS, SX1=SX1, window_s=list(win), basis="ASCE 7-22 21.4 via ASCE 41-23 2.3.2.1; " + why)


# --------------------------------------------------------------------------- two-period (unchanged shape)
def two_period_design(T, SDS, SD1, TL):
    from .ground_motions import design_spectrum
    return design_spectrum(T, SDS, SD1, TL)


# --------------------------------------------------------------------------- route resolution
def _check_ordinates(periods, sa):
    if len(periods) != len(sa) or len(periods) < 2:
        raise SpectrumRouteError("multi-period spectrum: periods and Sa must be lists of the same length (>= 2)")
    if any((not math.isfinite(float(x))) or float(x) < 0 for x in list(periods) + list(sa)):
        raise SpectrumRouteError("multi-period spectrum: non-finite or negative ordinate")
    std = len(periods) == len(MP_PERIODS) and all(abs(float(a) - b) < 1e-6 for a, b in zip(sorted(map(float, periods)), MP_PERIODS))
    return std


def _mp_route(periods, sa, TL, source, site_class=None, vs30=None, detail=None, TL_source=None):
    std = _check_ordinates(periods, sa)
    periods = [float(x) for x in periods]; sa = [float(x) for x in sa]
    r = dict(route="multi_period", source=source, reason="multi-period MCE_R values available (ASCE 7-22 11.4.5 / 11.4.5.1; ASCE 41-23 2.3.2.1)",
             periods=periods, sa_mcer=sa, TL_s=float(TL), TL_source=TL_source or source, site_class=site_class, vs30_m_s=vs30,
             standard_22_periods=std, detail=detail or {},
             interpolation="linear in T and Sa between the ordinates; above %.1f s Sa(Tn) Tn/T to T_L, Sa(Tn) Tn T_L/T^2 beyond T_L (11.4.5.1 item 3)" % max(periods))
    notes = []
    if not std:
        notes.append("the ordinates are not the 22 fixed periods of 11.4.5.1 -- check the source")
    if TL <= max(periods):
        notes.append("T_L %.1f s <= %.0f s: beyond %.0f s the T_L/T^2 form applies at once (as printed), a step down to %.2f x Sa(%.0f s) just past %.0f s"
                     % (TL, max(periods), max(periods), TL / max(periods), max(periods), max(periods)))
    r["notes"] = notes
    r["sx_bse2n"] = sx_21_4(periods, sa, TL, vs30)
    return r


def two_period_route(SDS, SD1, TL, reason=None, forced=False):
    return dict(route="two_period", source=("two_period_forced" if forced else "two_period_exception_2"),
                reason=reason or EXC2_REASON_DEFAULT, SDS=SDS, SD1=SD1, TL_s=TL, forced_fallback=bool(forced), notes=[])


def read_spectrum_file(path):
    """A job file with the multi-period MCE_R ordinates: {"periods": [...], "sa_mcer": [...], "TL_s": .., "site_class": ..,
    "vs30_m_s": .. (optional), "source": ".." (optional)}; or a site_hazard.json (targets.mcer_multi_period)."""
    d = json.load(open(path, encoding="utf-8"))
    if "targets" in d:                                             # a site_hazard.json written by `nlrha hazard`
        mp = d["targets"].get("mcer_multi_period") or {}
        des = d.get("design") or {}
        return dict(periods=mp.get("periods"), sa_mcer=mp.get("sa"), TL_s=des.get("tl"), site_class=(d.get("site") or {}).get("site_class") or d.get("site_class") or des.get("site_class"),
                    vs30_m_s=des.get("vs30"), source_text="site hazard file (USGS ASCE 7-22 service, fetched %s)" % des.get("fetched"))
    sa = d.get("sa_mcer") or d.get("sa")
    return dict(periods=d.get("periods"), sa_mcer=sa, TL_s=d.get("TL_s") or d.get("tl"), site_class=d.get("site_class"),
                vs30_m_s=d.get("vs30_m_s"), source_text=d.get("source") or "job file")


def resolve(SDS, SD1, TL_pkg, spectrum_file=None, site_hazard=None, lat=None, lon=None, site_class="D", risk_category="II",
            allow_two_period_fallback=False, fetch=None, TL_pkg_source="package"):
    """The route record. Priority: --spectrum-file > a site (lat/lon, fetched now) > a site_hazard.json of the package >
    two-period (Exception 2). `fetch(lat, lon, risk_category, site_class)` defaults to site_hazard.fetch_design.
    Raises SpectrumRouteError where a site is given and its values cannot be obtained (unless
    allow_two_period_fallback, which returns the two-period route with the failure stated)."""
    if spectrum_file:
        f = read_spectrum_file(spectrum_file)
        if not f.get("periods") or not f.get("sa_mcer"):
            raise SpectrumRouteError("spectrum file %s carries no multi-period ordinates" % spectrum_file)
        TL = f.get("TL_s"); TLs = "spectrum file"
        if not TL:
            TL, TLs = TL_pkg, "package (%s) -- the spectrum file gives no T_L" % TL_pkg_source
        return _mp_route(f["periods"], f["sa_mcer"], float(TL), "job_file", f.get("site_class"), f.get("vs30_m_s"),
                         dict(file=os.path.abspath(spectrum_file), source_text=f.get("source_text")), TL_source=TLs)
    if lat is not None or lon is not None:
        if lat is None or lon is None:
            raise SpectrumRouteError("a site needs both --lat and --lon")
        if fetch is None:
            from .site_hazard import fetch_design as fetch
        try:
            d = fetch(lat, lon, risk_category, site_class)
            mp = d.get("multiPeriodMCErSpectrum") or {}
            per, sa = mp.get("periods"), mp.get("ordinates")
            if not per or not sa:
                raise SpectrumRouteError("the USGS response carries no multi-period MCE_R spectrum")
            if not d.get("tl"):
                raise SpectrumRouteError("the USGS response carries no T_L")
        except Exception as ex:                                    # noqa: BLE001 -- network, service or data failure
            msg = "site %.5f, %.5f (site class %s): USGS multi-period values could not be fetched: %s" % (float(lat), float(lon), site_class, ex)
            if allow_two_period_fallback:
                return two_period_route(SDS, SD1, TL_pkg, reason=msg + " -- two-period spectrum used because --allow-two-period-fallback was given (disclosed; "
                                        "ASCE 7-22 11.4.5 Exception 2 does not cover a site whose values exist but were not fetched)", forced=True)
            raise SpectrumRouteError(msg + ". Stop: re-run when the service is reachable, supply --spectrum-file, or pass "
                                     "--allow-two-period-fallback to proceed on the two-period spectrum (disclosed)") from ex
        return _mp_route(per, sa, float(d["tl"]), "usgs", site_class, d.get("vs30"),
                         dict(lat=lat, lon=lon, url=d.get("url"), fetched=d.get("fetched"), risk_category=risk_category,
                              usgs_sms=d.get("sms"), usgs_sm1=d.get("sm1"), usgs_sds=d.get("sds"), usgs_sd1=d.get("sd1")), TL_source="USGS")
    if site_hazard:
        f = read_spectrum_file(site_hazard)
        if f.get("periods") and f.get("sa_mcer") and f.get("TL_s"):
            return _mp_route(f["periods"], f["sa_mcer"], float(f["TL_s"]), "site_hazard", f.get("site_class"), f.get("vs30_m_s"),
                             dict(file=os.path.abspath(site_hazard), source_text=f.get("source_text")), TL_source="site hazard file (USGS)")
        raise SpectrumRouteError("site hazard file %s has no multi-period MCE_R spectrum or T_L -- re-run `nlrha hazard`" % site_hazard)
    return two_period_route(SDS, SD1, TL_pkg)


def from_dict(d):
    return d if (d and d.get("route") in ("multi_period", "two_period")) else None


# --------------------------------------------------------------------------- evaluation
def mcer_sa(route, T):
    """MCE_R Sa(T) (g) of the route: the NLRHA Method 1 target and the NSP BSE-2N spectrum."""
    if route["route"] == "multi_period":
        return mp_sa(T, route["periods"], route["sa_mcer"], route["TL_s"])
    return 1.5 * two_period_design(T, route["SDS"], route["SD1"], route["TL_s"])


def target_tuple(route, label=None):
    """(periods, sa, label, fn) for ground_motions.select_and_scale: fn(T) evaluates the route's MCE_R target."""
    if route["route"] == "multi_period":
        lbl = label or ("MCE_R multi-period (%s; 16.2.1.1 -> 11.4.6 / 11.4.5.1)" % route["source"])
        return (np.asarray(route["periods"]), np.asarray(route["sa_mcer"]), lbl, lambda T: np.asarray(mcer_sa(route, T), float))
    return None


def summary(route, short=False):
    """One-paragraph statement of the route for the reports and the 16.1.4 document."""
    if route["route"] == "multi_period":
        src = {"usgs": "USGS ASCE 7-22 design-maps service (site %s, %s; fetched %s)" % ((route["detail"].get("lat")), route["detail"].get("lon"), route["detail"].get("fetched")),
               "job_file": "job file %s" % (route["detail"].get("file")),
               "site_hazard": "site hazard file %s" % (route["detail"].get("file"))}.get(route["source"], route["source"])
        t = ("Spectrum route: MULTI-PERIOD (ASCE 7-22 11.4.5.1; ASCE 41-23 2.3.2.1), %d MCE_R ordinates %.2f-%.1f s, site class %s, T_L %.1f s (%s); source: %s. "
             "Interpolation: %s." % (len(route["periods"]), min(route["periods"]), max(route["periods"]), route.get("site_class") or "--", route["TL_s"],
                                     route.get("TL_source"), src, route["interpolation"]))
        if not short:
            sx = route.get("sx_bse2n") or {}
            t += " S_XS / S_X1 at BSE-2N by ASCE 7-22 21.4: %.3f / %.3f g (%s)." % (sx.get("SXS", float("nan")), sx.get("SX1", float("nan")), sx.get("basis", ""))
            if route.get("notes"):
                t += " Notes: " + "; ".join(route["notes"]) + "."
        return t
    return ("Spectrum route: TWO-PERIOD (ASCE 7-22 11.4.5.2; ASCE 41-23 2.3.2.2) from S_DS %.3f, S_D1 %.3f, T_L %.1f s. Reason: %s."
            % (route["SDS"], route["SD1"], route["TL_s"], route["reason"]))


def record(route):
    """The JSON record written to the packages (ordinates included)."""
    out = {k: v for k, v in route.items()}
    out["text"] = summary(route)
    return out


def write(route, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(record(route), open(path, "w", encoding="utf-8"), indent=1, default=str)
    return path
