"""Scope fix 2026-12, C1-10: the two spectrum routes (multi-period default, two-period under ASCE 7-22 11.4.5
Exception 2) for the NLRHA scaling target and the NSP target displacement. The USGS fetch is always mocked (no network).
Synthetic records and capacity curves only."""
import copy, json, os, sys, types
import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
from nlrha import spectrum_route as SR  # noqa: E402

P22 = list(SR.MP_PERIODS)
# a site spectrum whose shape differs from the two-period form (a long-period bump)
SA22 = [0.60, 0.62, 0.65, 0.70, 0.85, 1.05, 1.20, 1.40, 1.50, 1.50, 1.48, 1.40, 1.30, 1.10, 0.95, 0.80, 0.70, 0.45, 0.33, 0.25, 0.15, 0.10]


def _usgs(lat, lon, rc="II", sc="D"):
    return dict(url="mock://usgs", fetched="2026-12-11T00:00:00", vs30=260, sds=1.0, sd1=0.6, sms=1.5, sm1=0.9, tl=8.0,
                multiPeriodMCErSpectrum=dict(periods=P22, ordinates=SA22))


def _fail(*a, **k):
    raise RuntimeError("service unreachable (mock)")


def _route_mp(TL=8.0, vs30=None):
    return SR._mp_route(P22, SA22, TL, "job_file", "D", vs30, dict(file="mock.json"))


# --------------------------------------------------------------------------- interpolation and long-period rule
def test_linear_interpolation_and_beyond_10_s():
    i = P22.index(1.0)
    mid = 0.5 * (P22[i] + P22[i + 1])
    assert SR.mp_sa(mid, P22, SA22, 8.0) == pytest.approx(0.5 * (SA22[i] + SA22[i + 1]))        # linear, not log-log
    s10 = SA22[-1]
    assert SR.mp_sa(12.0, P22, SA22, 8.0) == pytest.approx(s10 * 10 * 8.0 / 144.0)              # T_L <= 10 s: T_L/T^2 at once
    assert SR.mp_sa(11.0, P22, SA22, 15.0) == pytest.approx(s10 * 10 / 11.0)                    # T <= T_L: 10/T
    assert SR.mp_sa(16.0, P22, SA22, 15.0) == pytest.approx(s10 * 10 * 15.0 / 256.0)
    arr = SR.mp_sa(np.array([0.5, 12.0]), P22, SA22, 8.0)
    assert arr[0] == pytest.approx(SA22[P22.index(0.5)]) and arr[1] == pytest.approx(s10 * 10 * 8.0 / 144.0)
    r = _route_mp()
    assert r["standard_22_periods"] and any("step down" in n for n in r["notes"])


def test_sx_21_4_hand_values_and_window():
    a = SR.sx_21_4(P22, SA22, 8.0, vs30_m_s=None)
    assert a["SXS"] == pytest.approx(0.9 * 1.50)
    Ts = np.arange(1.0, 5.0 + 1e-9, 0.005)
    ts_sa = Ts * SR.mp_sa(Ts, P22, SA22, 8.0)
    assert a["SX1"] == pytest.approx(max(0.9 * ts_sa.max(), SA22[P22.index(1.0)]))
    assert a["window_s"] == [1.0, 5.0] and "not known" in a["basis"]
    b = SR.sx_21_4(P22, SA22, 8.0, vs30_m_s=760)                                              # 760 m/s > 1,450 ft/s
    assert b["window_s"] == [1.0, 2.0] and b["SX1"] <= a["SX1"] + 1e-12


# --------------------------------------------------------------------------- route resolution
def test_resolve_priority_and_exception_2(tmp_path):
    r = SR.resolve(1.0, 0.6, 8.0)
    assert r["route"] == "two_period" and "Exception 2" in r["reason"] and not r["forced_fallback"]
    f = tmp_path / "spec.json"
    f.write_text(json.dumps(dict(periods=P22, sa_mcer=SA22, TL_s=8.0, site_class="D", source="test job file")))
    r = SR.resolve(1.0, 0.6, 8.0, spectrum_file=str(f))
    assert r["route"] == "multi_period" and r["source"] == "job_file" and r["sa_mcer"] == SA22
    r = SR.resolve(1.0, 0.6, 8.0, lat=37.8, lon=-122.3, site_class="D", fetch=_usgs)
    assert r["route"] == "multi_period" and r["source"] == "usgs" and r["TL_s"] == 8.0 and r["vs30_m_s"] == 260
    assert "MULTI-PERIOD" in SR.summary(r) and "TWO-PERIOD" in SR.summary(SR.resolve(1.0, 0.6, 8.0))


def test_site_given_but_fetch_fails_stops_or_warns():
    with pytest.raises(SR.SpectrumRouteError) as e:
        SR.resolve(1.0, 0.6, 8.0, lat=37.8, lon=-122.3, fetch=_fail)
    assert "allow-two-period-fallback" in str(e.value)
    r = SR.resolve(1.0, 0.6, 8.0, lat=37.8, lon=-122.3, fetch=_fail, allow_two_period_fallback=True)
    assert r["route"] == "two_period" and r["forced_fallback"] and "could not be fetched" in r["reason"]
    assert "does not cover" in r["reason"]                                                    # not Exception 2
    with pytest.raises(SR.SpectrumRouteError):
        SR.resolve(1.0, 0.6, 8.0, lat=37.8, lon=None)


# --------------------------------------------------------------------------- NLRHA: scale factors differ by route
def _synthetic_recs(n=12, dur=12.0, dt=0.01, seed=3):
    rng = np.random.default_rng(seed)
    t = np.arange(0.0, dur, dt)
    env = np.minimum(1.0, t / 2.0) * np.exp(-np.maximum(t - 6.0, 0.0) / 2.0)
    out = []
    for i in range(n):
        f1, f2 = 0.5 + 0.25 * i, 0.7 + 0.2 * i
        a1 = 0.3 * env * (np.sin(2 * np.pi * f1 * t) + 0.3 * rng.standard_normal(t.size))
        a2 = 0.3 * env * (np.sin(2 * np.pi * f2 * t + 0.4) + 0.3 * rng.standard_normal(t.size))
        out.append(dict(id="S%02d" % i, earthquake="Synthetic %d" % i, year=2000 + i, a1=a1, a2=a2, dt=dt, npts=t.size, duration_s=t.size * dt, comp1="H1", comp2="H2"))
    return out


def test_nlrha_scale_factor_differs_by_route():
    from nlrha import ground_motions as GM
    r = _route_mp()
    gm2, _ = GM.select_and_scale(copy.deepcopy(_synthetic_recs()), 1.0, 0.6, 8.0, 0.2, 3.0, n_select=11, verbose=False, sf_bounds=None)
    gmm, _ = GM.select_and_scale(copy.deepcopy(_synthetic_recs()), 1.0, 0.6, 8.0, 0.2, 3.0, n_select=11, verbose=False, sf_bounds=None,
                                 target=SR.target_tuple(r))
    T = np.array(gmm["periods"])
    assert np.allclose(gmm["target"], SR.mcer_sa(r, T))                                       # the route's own interpolation
    assert np.allclose(gm2["target"], SR.mcer_sa(SR.resolve(1.0, 0.6, 8.0), np.array(gm2["periods"])))
    sf2 = sorted(x["sf"] for x in gm2["selected"]); sfm = sorted(x["sf"] for x in gmm["selected"])
    assert not np.allclose(sf2, sfm, rtol=1e-3)


def _nl_args(**k):
    d = dict(target="auto", site_hazard=None, spectrum_file=None, lat=None, lon=None, site_class="D", risk_category="II",
             allow_two_period_fallback=False, pulse_fraction=None, cs_period=None)
    d.update(k)
    return types.SimpleNamespace(**d)


def _nl_pkg(tmp_path):
    from pushover import package_reader as PR
    return types.SimpleNamespace(root=tmp_path, basis=PR.DesignBasis(SDS=1.0, SD1=0.6, Ie=1.0, system="SMF"))


def test_nlrha_cli_route_auto_mcer_code_and_fetch_failure(tmp_path, monkeypatch):
    from nlrha import cli as CLI, site_hazard as SH
    pkg = _nl_pkg(tmp_path)
    tgt, deagg, pf, hz, route = CLI._target(_nl_args(), pkg, 8.0)
    assert tgt is None and route["route"] == "two_period" and route["target_kind"] == "code"
    with pytest.raises(SystemExit):
        CLI._target(_nl_args(target="mcer"), pkg, 8.0)
    monkeypatch.setattr(SH, "fetch_design", _usgs)
    tgt, _, _, _, route = CLI._target(_nl_args(lat=37.8, lon=-122.3), pkg, 8.0)
    assert route["route"] == "multi_period" and route["source"] == "usgs" and tgt is not None and route["target_kind"] == "mcer"
    _, _, _, _, rc = CLI._target(_nl_args(lat=37.8, lon=-122.3, target="code"), pkg, 8.0)
    assert rc["route"] == "two_period" and rc["forced_fallback"] and "explicit user choice" in rc["reason"]
    monkeypatch.setattr(SH, "fetch_design", _fail)
    with pytest.raises(SystemExit):
        CLI._target(_nl_args(lat=37.8, lon=-122.3), pkg, 8.0)
    _, _, _, _, rf = CLI._target(_nl_args(lat=37.8, lon=-122.3, allow_two_period_fallback=True), pkg, 8.0)
    assert rf["route"] == "two_period" and rf["forced_fallback"]
    from nlrha import report as RP
    txt = RP.spectrum_route_text(dict(spectrum_route=SR.record(rf)))
    assert "could not be fetched" in txt and txt.startswith("<b>")
    assert "Exception 2" in RP.spectrum_route_text(dict(spectrum_route=SR.record(SR.resolve(1.0, 0.6, 8.0))))


# --------------------------------------------------------------------------- NSP: Sa and delta_t differ by route
def _run():
    u = np.linspace(0, 40.0, 400); V = np.minimum(200.0 * u, 500.0 + 4.0 * u)
    return dict(rec=dict(u=list(u), V=list(V), story_u=[[x * 0.5, x] for x in u]), H=240.0, heights=[120.0, 120.0],
                pattern=dict(T1=1.2, phi={1: 0.5, 2: 1.0}, masses={1: 1.0, 2: 1.0}), gravity_table_QG=[100.0, 100.0])


def test_nsp_sa_and_target_differ_by_route_and_bse1n_is_two_thirds():
    from pushover import postprocess as PP, package_reader as PR, hinge_models as HM
    b = PR.DesignBasis(SDS=1.0, SD1=0.6, W_kip=1000.0, system="SMF")
    prm2 = copy.deepcopy(HM.load_params()); prm2["_TL_s"] = 8.0
    prm2["_spectrum_route"] = SR.record(SR.resolve(1.0, 0.6, 8.0))
    prmm = copy.deepcopy(prm2); prmm["_spectrum_route"] = SR.record(_route_mp())
    n2 = PP.nsp_target(_run(), b, prm2, 1.5)
    nm = PP.nsp_target(_run(), b, prmm, 1.5)
    assert nm["spectrum_route"] == "multi_period" and n2["spectrum_route"] == "two_period"
    assert nm["Sa"] == pytest.approx(SR.mp_sa(nm["Te"], P22, SA22, 8.0))                     # BSE-2N = the MCE_R ordinate
    assert n2["Sa"] == pytest.approx(PP.spectrum_sa(n2["Te"], 1.5, 0.9, 8.0))
    assert abs(nm["Sa"] - n2["Sa"]) > 1e-3 and abs(nm["target_disp_in"] - n2["target_disp_in"]) > 1e-3
    n1 = PP.nsp_target(_run(), b, prmm, 1.0)                                                   # BSE-1N = 2/3 BSE-2N
    assert n1["Sa"] == pytest.approx(2.0 / 3.0 * SR.mp_sa(n1["Te"], P22, SA22, 8.0))
    sx = SR.sx_21_4(P22, SA22, 8.0)
    assert nm["SX1_BSE2N"] == pytest.approx(sx["SX1"]) and nm["lambda_nf"] == (0.8 if sx["SX1"] >= 0.6 else 0.2)
    assert "21.4" in nm["SXS_SX1_basis"] and "two-period" in n2["SXS_SX1_basis"]
    from pushover import report_supplement as RS
    assert "MULTI-PERIOD" in RS.nsp_route_text(prmm) and "2/3" in RS.nsp_route_text(prmm)
    assert "Exception 2" in RS.nsp_route_text(prm2)


# --------------------------------------------------------------------------- snl: one fetch for both analyses
def test_snl_route_args_fetch_once_and_stop(tmp_path):
    from snl import cli as SC
    a = types.SimpleNamespace(site_hazard=None, spectrum_file=None, lat=37.8, lon=-122.3, site_class="D", risk_category=None,
                              allow_two_period_fallback=False)
    st = {}
    args = SC._spectrum_route_args(a, str(tmp_path), st, fetch=_usgs)
    assert args[0] == "--spectrum-file" and os.path.exists(args[1]) and st["spectrum_route"]["route"] == "multi_period"
    r = SR.resolve(1.0, 0.6, 8.0, spectrum_file=args[1])
    assert r["route"] == "multi_period" and r["sa_mcer"] == SA22
    assert SC._spectrum_route_args(a, str(tmp_path), {}, fetch=_fail) is None
    a.allow_two_period_fallback = True
    st = {}
    args = SC._spectrum_route_args(a, str(tmp_path), st, fetch=_fail)
    assert "--allow-two-period-fallback" in args and st["spectrum_route"]["forced_fallback"]
    a2 = types.SimpleNamespace(site_hazard=None, spectrum_file=None, lat=None, lon=None, site_class="D", risk_category=None,
                               allow_two_period_fallback=False)
    assert SC._spectrum_route_args(a2, str(tmp_path), {}) == []
