"""postprocess.py -- turn a recorded pushover into ASCE 41 NSP quantities, FEMA P-695 factors and
component acceptance ratios. Pure numpy; no OpenSees here.

Clause and equation numbers are ASCE 41-23:
  7.4.3.2.5 idealised force-displacement curve (Figure 7-3)       7.4.3.2.6 Te, Eq. (7-28)
  7.4.3.3.1 acceptance at the control-node displacement >= delta_t 7.4.3.3.2 delta_t, Eq. (7-29)
  C1 Eq. (7-30), C2 Eq. (7-31), mu_strength Eq. (7-32), mu_max Eq. (7-33), alpha_e Eq. (7-34)
  Table 7-4 Cm, Table 7-5 C0 (here C0 = Gamma_1 * phi_roof, the first option of 7.4.3.3.2).

What is evaluated where (NL-09):
  * delta_t is iterated with the idealisation it depends on; the idealisation runs to
    Delta_d = min(delta_t, displacement at V_max) -- always a point ON the recorded curve.
  * component acceptance, storey drifts and the mechanism census are read at the first recorded step whose
    roof displacement equals or exceeds delta_t (7.4.3.3.1). When the push never got there, no D/C and no
    drift are reported -- never the last converged point presented as if it were delta_t -- and the reason
    decides the verdict (NL-R2-24, `target_shortfall`): a genuine strength loss / mechanism before delta_t
    (V fell to 0.8 Vmax, the P-695 tail criterion, or gravity hinges reached rotation b) is TARGET NOT
    REACHED, `acceptable = False`; a numerical stop (solver non-convergence or the drift cap) with V still
    above 0.8 Vmax is NOT EVALUATED, `acceptable = None` -- not evidence of collapse.
  * a level with no monitored component (or no monitored beam/column in a frame that has moment-frame
    members) is NOT EVALUATED: worst D/C None, never 0.00 (NL-01).
"""
from __future__ import annotations
import math
import numpy as np
_trap = getattr(np, 'trapezoid', None) or getattr(np, 'trapz')

G_IN = 386.4

# acceptance status strings (pushover_package.json acceptance[level]["status"])
EVALUATED = "evaluated"
NOT_EVALUATED = "not_evaluated"
TARGET_NOT_REACHED = "target_not_reached"


# NL-R2-24: why a push ended short of delta_t (acceptance[level]["shortfall"]["kind"])
SHORT_STRENGTH = "strength_loss"            # V fell to 0.8 Vmax before delta_t -> TARGET NOT REACHED, NOT ACCEPTABLE
SHORT_COMPONENT = "component_limit"         # gravity hinges at rotation b before delta_t -> TARGET NOT REACHED, NOT ACCEPTABLE
SHORT_NUMERICAL = "numerical"               # solver stopped with V > 0.8 Vmax -> NOT EVALUATED
SHORT_DRIFT_CAP = "drift_cap"               # --max-drift reached first -> NOT EVALUATED
SHORT_TIME_LIMIT = "time_limit"             # timelimit: stopped at the time limit / as stuck before delta_t -> TARGET NOT REACHED,
                                            # NOT ACCEPTABLE (user decision 2026-12-11: the state at the limit is the result)


def time_limit_shortfall_policy(prm) -> str:
    """timelimit: numerics.time_limit_shortfall -- 'fail' (default, user decision 2026-12-11: the state at the limit is the
    result, so a target not reached is NOT ACCEPTABLE) or 'not_evaluated' (treated like a numerical stop)."""
    v = str(((prm or {}).get("numerics") or {}).get("time_limit_shortfall", "fail")).strip().lower()
    if v not in ("fail", "not_evaluated"):
        raise ValueError("numerics.time_limit_shortfall must be 'fail' or 'not_evaluated', not %r" % v)
    return v


def target_shortfall(run, disp, time_limit_policy="fail"):
    """None when the recorded push reached `disp`; otherwise why it did not (NL-R2-24). A stop before delta_t is a
    genuine strength loss / mechanism only when the curve shows it: V at or below 0.8 Vmax after the peak (the
    FEMA P-695 / tail criterion used for delta_u) or gravity hinges at rotation b (tail status component_limit) at a
    roof displacement short of delta_t. A solver stop while V is still above 0.8 Vmax (Ex8: V/Vmax = 1.000) is a
    NUMERICAL stop and says nothing about collapse."""
    u = np.asarray(run["rec"]["u"], dtype=float); V = np.asarray(run["rec"]["V"], dtype=float)
    if len(u) and u.max() >= disp - 1e-9:
        return None
    Vmax = float(V.max()) if len(V) else 0.0
    i_max = int(np.argmax(V)) if len(V) else 0
    r_end = float(V[-1] / Vmax) if Vmax > 0 else float("nan")
    base = dict(u_end_in=float(u[-1]) if len(u) else 0.0, target_disp_in=float(disp), V_end_over_Vmax=r_end, Vmax_kip=Vmax)
    post = np.where((np.arange(len(V)) > i_max) & (V <= 0.8 * Vmax))[0]
    if len(post):
        return dict(base, kind=SHORT_STRENGTH, u_event_in=float(u[post[0]]),
                    text="strength loss before the target: V fell to 0.8 Vmax at roof u = %.2f in < delta_t %.2f in"
                         % (float(u[post[0]]), disp))
    tail = run.get("tail") or {}
    if tail.get("status") == "component_limit" and float(tail.get("u_component_limit", float("inf"))) < disp:
        return dict(base, kind=SHORT_COMPONENT, u_event_in=float(tail["u_component_limit"]),
                    text="gravity-carrying hinges reached rotation b (loss of gravity capacity) at roof u = %.2f in < delta_t %.2f in"
                         % (float(tail["u_component_limit"]), disp))
    stopped_by = (run.get("tail") or {}).get("stopped_by")
    if stopped_by in ("time_limit", "stalled"):                    # timelimit
        return dict(base, kind=(SHORT_TIME_LIMIT if time_limit_policy == "fail" else SHORT_NUMERICAL), stopped_by=stopped_by,
                    time_limit_policy=time_limit_policy,
                    text="%s at %.2f in roof (V/Vmax = %.3f) before the target displacement delta_t %.2f in -- the state at the "
                         "limit is the result: target not reached" % ("stopped at the time limit" if stopped_by == "time_limit" else "stopped as stuck",
                                                                      base["u_end_in"], r_end, disp))
    if str(run.get("stop_reason", "")).startswith("reached max"):
        return dict(base, kind=SHORT_DRIFT_CAP,
                    text="analysis stopped at the drift cap (--max-drift) at V/Vmax = %.3f before the target displacement "
                         "(roof u = %.2f in < delta_t %.2f in)" % (r_end, base["u_end_in"], disp))
    pl = run.get("plateau") or {}
    if pl.get("accepted"):                                         # RF-B: said plainly, never extrapolated
        return dict(base, kind=SHORT_NUMERICAL, plateau=True,
                    text="push stopped at a plateau-accepted maximum (RF-B) at roof u = %.2f in (V/Vmax = %.3f) before the target "
                         "displacement delta_t %.2f in: the curve beyond the stop was not computed and is not extrapolated; "
                         "not evidence of collapse" % (base["u_end_in"], r_end, disp))
    return dict(base, kind=SHORT_NUMERICAL,
                text="analysis stopped numerically at V/Vmax = %.3f before the target displacement (roof u = %.2f in < "
                     "delta_t %.2f in); a numerical stop above 0.8 Vmax is not evidence of collapse" % (r_end, base["u_end_in"], disp))


def shortfall_is_failure(sf) -> bool:
    return bool(sf) and sf.get("kind") in (SHORT_STRENGTH, SHORT_COMPONENT, SHORT_TIME_LIMIT)


# --------------------------------------------------------------------------- spectra
def spectrum_sa(T, SXS, SX1, TL=None):
    """ASCE 41-23 2.3.2.2 two-period general horizontal spectrum (5 % damping) = ASCE 7-22 11.4.5.2 with S_XS, S_X1
    (grounded: plans nlfix-nsp-001 q26r2 and nlfix-nsp-002 q01): rising branch to T0, plateau to Ts, S_X1/T to T_L and
    S_X1 T_L / T^2 beyond T_L (B12). TL None = the long-period branch is not applied (older callers)."""
    Ts = SX1 / SXS; T0 = 0.2 * Ts
    if T < T0:
        return SXS * (0.4 + 0.6 * T / T0)
    if T <= Ts:
        return SXS
    if TL is not None and T > TL:
        return SX1 * TL / T ** 2
    return SX1 / T


# --------------------------------------------------------------------------- B12 / B25: NSP settings
# ASCE 41-23 Eq. 7-30 site class factor a (grounded: plan nlfix-nsp-001 q23, pdf 123): 130 for A or B, 90 for C, 60 for
# D, E or F. The equation lists no value for the ASCE 7-22 classes BC, CD and DE: they are mapped to the adjacent SOFTER
# listed class (smaller a -> larger C1, conservative) and flagged USER DECISION (the 110 / 75 of the LSP Eq. 7-22 list
# are not this equation's values).
SITE_SOFTER_NEIGHBOUR = {"BC": "C", "CD": "D", "DE": "E"}


def c1_site_factor(prm, site_class):
    """(a, basis text, user_decision bool) for Eq. 7-30. Raises ValueError for a site class with no value and no
    listed neighbour -- never a silent default."""
    sc = str(site_class or "").strip().upper()
    amap = {str(k).upper(): v for k, v in ((prm.get("nsp") or {}).get("C1_site_factor_a") or {}).items()}
    if sc in amap:
        return float(amap[sc]), "Eq. 7-30 a for site class %s" % sc, False
    nb = SITE_SOFTER_NEIGHBOUR.get(sc)
    if nb and nb in amap:
        return (float(amap[nb]), "USER DECISION: Eq. 7-30 lists no a for site class %s; the adjacent softer class %s "
                "value (a = %g, conservative) is used -- set nsp.C1_site_factor_a.%s to override" % (sc, nb, amap[nb], sc), True)
    raise ValueError("site class %r: ASCE 41-23 Eq. 7-30 gives no site class factor a and nsp.C1_site_factor_a has no "
                     "entry for it -- add one to the job parameter file" % site_class)


def validate_nsp_params(prm):
    """B25: the parameter keys the engine does not take as free inputs. Each is either wired in (push_to_fraction_of_target,
    numerics.tail_strategies -- cli) or must hold the value the engine implements; anything else is an ERROR, never a
    silently ignored edit. Returns the list of (key, value used, how) for the report."""
    n = prm.get("nsp") or {}
    errs, used = [], []
    lp = n.get("load_pattern", "first mode")
    if not ("FIRST MODE" in str(lp).upper().replace("_", " ")):
        errs.append("nsp.load_pattern = %r: only the first-mode pattern (first translational mode x mass) is implemented" % lp)
    used.append(("nsp.load_pattern", "first translational mode x mass at the level centres of mass", "fixed in the engine"))
    f = float(n.get("push_to_fraction_of_target", 1.5))
    if f < 1.5:
        errs.append("nsp.push_to_fraction_of_target = %g < 1.5: ASCE 41-23 7.4.3.2.1 requires the curve from 0 to 150%% of "
                    "delta_t (grounded nlfix-nsp-001 q20r1)" % f)
    used.append(("nsp.push_to_fraction_of_target", f, "check that the curve reached this multiple of delta_t"))
    ke = float(n.get("Ke_at_fraction_of_Vy", 0.6))
    if abs(ke - 0.6) > 1e-9:
        errs.append("nsp.Ke_at_fraction_of_Vy = %g: the engine implements the secant at 0.6 Vy (ASCE 41-23 7.4.3.2.5, "
                    "Figure 7-3, as cited in postprocess.idealize); other values are not supported" % ke)
    used.append(("nsp.Ke_at_fraction_of_Vy", 0.6, "fixed in the engine (secant at 0.6 Vy)"))
    du = float(((prm.get("fema_p695") or {}).get("delta_u_at_strength_fraction", 0.8)))
    if abs(du - 0.8) > 1e-9:
        errs.append("fema_p695.delta_u_at_strength_fraction = %g: delta_u, the tail criterion and the target-shortfall test "
                    "all use 0.8 Vmax (20%% strength loss); other values are not supported" % du)
    used.append(("fema_p695.delta_u_at_strength_fraction", 0.8, "fixed in the engine (delta_u at 0.8 Vmax)"))
    ts = (prm.get("numerics") or {}).get("tail_strategies", ["fine_step", "arclength"])
    if not isinstance(ts, (list, tuple)) or any(x not in ("fine_step", "arclength") for x in ts):
        errs.append("numerics.tail_strategies = %r: allowed entries are 'fine_step' and 'arclength' (or an empty list)" % (ts,))
    used.append(("numerics.tail_strategies", list(ts) if isinstance(ts, (list, tuple)) else ts, "used unless --tail is given"))
    from . import nonlinear_model as _NM                                     # timelimit: wall-clock limit of one push direction
    try:
        tl = _NM.time_limit(prm)
        used.append(("numerics.time_limit_s", "none (unlimited)" if tl is None else tl,
                     "wall-clock limit of one push direction; the state reached at the limit is the result (user decision 2026-12-11)"))
        sw = _NM.stall_window(prm)
        used.append(("numerics.stall_window_s", "off" if sw is None else sw,
                     "no-progress window: a push that commits no converged step in this time is stuck and stops there"))
        used.append(("numerics.time_limit_shortfall", time_limit_shortfall_policy(prm),
                     "a target not reached because the push stopped at the time limit / as stuck: fail = NOT ACCEPTABLE (default), "
                     "not_evaluated = as a numerical stop"))
    except (TypeError, ValueError) as ex:
        errs.append(str(ex))
    from . import performance as _PF                                       # C1-22
    try:
        used.append(("nsp.dc_rule", _PF.dc_rule(prm), "Damage Control limit (RC III; USER DECISION)"))
    except ValueError as ex:
        errs.append(str(ex))
    apd = str(n.get("alpha_pdelta_storey", "critical")).lower()            # C1-19
    if apd not in ("critical", "first"):
        errs.append("nsp.alpha_pdelta_storey = %r: allowed 'critical' (largest storey theta, default) or 'first' (storey 1, earlier builds)" % apd)
    used.append(("nsp.alpha_pdelta_storey", apd, "storey used for alpha_P-Delta in Eq. 7-34"))
    from . import column_fc as CFC, torsion as TOR
    try:
        CFC.settings(prm); TOR.mode(prm)
    except ValueError as ex:
        errs.append(str(ex))
    if errs:
        raise ValueError("hinge_params: " + "; ".join(errs))
    return used


# --------------------------------------------------------------------------- NSP applicability, higher modes
HM_RATIO_LIMIT = 1.30            # ASCE 41-23 7.3.2.1 item 2: "exceeds 130% of the corresponding story shear"
HM_MASS_TARGET = 0.90            # "using sufficient modes to produce 90% mass participation"
HM_DAMPING = 0.05                # CQC cross-modal coefficients at the 5 % damping of the spectrum


def _cqc_rho(Ti, Tj, xi=HM_DAMPING):
    """CQC cross-modal coefficient (Der Kiureghian 1981, equal damping), r = w_j / w_i = T_i / T_j."""
    r = Ti / Tj if Tj > 0 else 0.0
    den = (1 - r * r) ** 2 + 4 * xi * xi * r * (1 + r) ** 2
    return 8 * xi * xi * (1 + r) * r ** 1.5 / den if den > 0 else 1.0


def higher_mode_check(pattern, SXS, SX1, limit=HM_RATIO_LIMIT, mass_target=HM_MASS_TARGET, TL=None, sa_fn=None, spectrum_label=None):
    """ASCE 41-23 7.3.2.1 item 2 (NL-R2-12; paraphrase): one modal response spectrum analysis with enough modes for
    90 % mass participation and a second with the first mode only; higher-mode effects are significant where a story
    shear of the first analysis exceeds 130 % of the same story shear of the first-mode analysis.

    Implemented from the eigen solve of the pushover model (initial stiffness, after gravity) in `pattern`
    (nonlinear_model.modal_pattern): modes in eigen order up to and including the one where the cumulative effective
    mass in the push direction first reaches 90 %; modal level forces F_kn = Gamma_n m_k phi_kn Sa(T_n) g on the
    diaphragm levels; story shear V_i,n = sum over levels k >= i; modes combined by CQC (5 % damping); "first mode" =
    the push-direction mode the load pattern uses. Spectrum: ASCE 7 / 41 general shape with S_XS, S_X1 and T_L (B12);
    the ratio does not depend on the hazard level because BSE-1N and BSE-2N have the same shape.
    -> dict(status "not_significant" | "significant" | "not_evaluated", ratios per story, max_ratio, ...)."""
    out = dict(clause="ASCE 41-23 7.3.2.1 item 2", limit=limit, mass_target=mass_target,
               combination="CQC (5% damping)", spectrum=(spectrum_label or (("S_XS %.3f g, S_X1 %.3f g, " % (SXS, SX1)) + (("T_L %.1f s" % TL) if TL else "T_L not applied"))),
               ratios=[], max_ratio=None, story_max=None, n_modes_used=0, cum_mass_frac=None)
    modes = (pattern or {}).get("modes") or []
    first = (pattern or {}).get("mode")
    mk = (pattern or {}).get("masses") or {}
    if not modes or first is None or not mk:
        return dict(out, status="not_evaluated", reason="no modal data in the run (pushover written before NL-R2-12)")
    used, cum = [], 0.0
    for m in modes:
        used.append(m); cum += m.get("meff_frac") or 0.0
        if cum >= mass_target:
            break
    out.update(n_modes_used=len(used), cum_mass_frac=cum, n_modes_computed=len(modes))
    m1 = next((m for m in modes if m["mode"] == first), None)
    if m1 is None:
        return dict(out, status="not_evaluated", reason="first mode %s not among the computed modes" % first)
    if m1 not in used:
        used.append(m1)
    ks = sorted(mk)

    def shears(m):
        sa = (sa_fn(m["T"]) if sa_fn is not None else spectrum_sa(m["T"], SXS, SX1, TL)) * G_IN     # C1-10: route spectrum
        F = {k: m["gamma"] * mk[k] * float(m["phi"].get(k, m["phi"].get(str(k), 0.0))) * sa for k in ks}
        return [sum(F[k] for k in ks[i:]) for i in range(len(ks))]

    Vn = [shears(m) for m in used]
    V1 = shears(m1)
    rho = [[_cqc_rho(a["T"], b["T"]) for b in used] for a in used]
    for i in range(len(ks)):
        v2 = sum(rho[a][b] * Vn[a][i] * Vn[b][i] for a in range(len(used)) for b in range(len(used)))
        Vm = math.sqrt(max(v2, 0.0)); v1 = abs(V1[i])
        out["ratios"].append(dict(story=i + 1, V_modal_kip=Vm, V_mode1_kip=v1, ratio=(Vm / v1) if v1 > 0 else float("inf")))
    worst = max(out["ratios"], key=lambda r: r["ratio"])
    out.update(max_ratio=worst["ratio"], story_max=worst["story"])
    if cum < mass_target - 1e-9:
        return dict(out, status="not_evaluated",
                    reason="the %d computed modes reach only %.1f%% mass participation (< 90%%)" % (len(modes), 100 * cum))
    sig = worst["ratio"] > limit
    return dict(out, status="significant" if sig else "not_significant",
                reason="story %d: modal (%d modes, %.1f%% mass) / first-mode story shear = %.3f %s 1.30"
                       % (worst["story"], len(used), 100 * cum, worst["ratio"], ">" if sig else "<="))


NSP_STATUS_TEXT = {
    "permitted": "NSP permitted (ASCE 41-23 7.3.2.1: mu_strength < mu_max and higher-mode effects not significant)",
    "permitted_with_LDP": ("NSP NOT permitted alone -- higher-mode effects significant (ASCE 41-23 7.3.2.1 item 2): the NSP "
                           "is permitted only with a supplementary LDP, both meeting their acceptance criteria"),
    "not_permitted": "NSP NOT permitted -- mu_strength >= mu_max (ASCE 41-23 7.3.2.1 item 1): an NDP is required",
    "not_evaluated": "NSP applicability NOT EVALUATED -- the higher-mode test (ASCE 41-23 7.3.2.1 item 2) was not completed",
}


def nsp_status(strength_ok, hm):
    """Both tests of ASCE 41-23 7.3.2.1. Never "permitted" unless the higher-mode test ran and passed."""
    if not strength_ok:
        return "not_permitted"
    st = (hm or {}).get("status")
    if st == "significant":
        return "permitted_with_LDP"
    if st == "not_significant":
        return "permitted"
    return "not_evaluated"


# --------------------------------------------------------------------------- idealisation
def idealize(u, V, u_target):
    """ASCE 41-23 7.4.3.2.5 / Figure 7-3 bilinear idealisation.

    (Vd, Delta_d) is the point ON the curve at the target displacement or at the displacement of the maximum
    base shear, whichever is least. The first segment is the secant through the curve at 0.6 Vy (Ke); the
    second runs from (Delta_y, Vy) to (Vd, Delta_d); Vy is iterated until the areas under the actual and the
    idealised curves up to Delta_d balance, and is not taken greater than the maximum base shear."""
    u = np.asarray(u, dtype=float); V = np.asarray(V, dtype=float)
    i_max = int(np.argmax(V)); Vmax = float(V[i_max]); u_Vmax = float(u[i_max])
    ud = float(min(u_target, u_Vmax))
    ud = max(ud, float(u[1]) if len(u) > 1 else ud)
    Vd = float(np.interp(ud, u[:i_max + 1], V[:i_max + 1])) if i_max > 0 else float(V[0])
    mask = u <= ud
    uu, VV = u[mask], V[mask]
    if uu[-1] < ud:
        uu = np.append(uu, ud); VV = np.append(VV, Vd)
    A_actual = _trap(VV, uu)

    def u_at(Vt):                                   # displacement where the rising curve first reaches Vt
        j = int(np.argmax(VV >= Vt)) if (VV >= Vt).any() else len(VV) - 1
        if j == 0:
            return float(uu[0])
        return float(np.interp(Vt, [VV[j - 1], VV[j]], [uu[j - 1], uu[j]]))

    Vy = min(Vd, Vmax)
    elastic = False
    for _ in range(80):
        Ke = 0.6 * Vy / max(u_at(0.6 * Vy), 1e-9)
        uy = Vy / Ke
        if uy >= ud:                                   # curve still elastic at Delta_d
            uy, Vy, elastic = ud, Vd, True
            break
        A_ideal = 0.5 * uy * Vy + 0.5 * (Vy + Vd) * (ud - uy)
        err = (A_ideal - A_actual) / max(A_actual, 1e-9)
        if abs(err) < 1e-5:
            break
        Vy_new = min(Vy * (1 - 0.5 * err), Vmax)
        if abs(Vy_new - Vy) < 1e-9 * max(Vy, 1.0):
            break
        Vy = Vy_new
    Vy = min(Vy, Vmax)
    Ke = 0.6 * Vy / max(u_at(0.6 * Vy), 1e-9) if not elastic else Vd / max(ud, 1e-9)
    uy = min(Vy / Ke, ud)
    alpha1 = ((Vd - Vy) / max(ud - uy, 1e-9)) / Ke if ud > uy else 0.0
    return dict(Vy=float(Vy), uy=float(uy), Ke=float(Ke), ud=float(ud), Vd=float(Vd), alpha1=float(alpha1),
                Vmax=Vmax, u_at_Vmax=u_Vmax, Vy_capped_at_Vmax=bool(Vy >= Vmax - 1e-9))


def initial_stiffness(u, V, frac=0.3):
    u = np.asarray(u); V = np.asarray(V)
    Vm = V.max(); i = int(np.argmax(V >= frac * Vm))
    return float(V[i] / u[i]) if u[i] > 0 else float("nan")


def _alpha2(u, V, ide):
    """Figure 7-3 third segment: from (Vd, Delta_d) to the point where the base shear degrades to 0.6 Vy.
    Returns (alpha2, basis). If the curve never degrades to 0.6 Vy, the last recorded point is used (the
    slope magnitude is then a lower bound); with no descending branch alpha2 = 0."""
    u = np.asarray(u, dtype=float); V = np.asarray(V, dtype=float)
    i_max = int(np.argmax(V))
    Vd, ud, Ke, Vy = ide["Vd"], ide["ud"], ide["Ke"], ide["Vy"]
    post = np.where((np.arange(len(V)) > i_max) & (V <= 0.6 * Vy))[0]
    if len(post):
        j = int(post[0])
        u6 = float(np.interp(0.6 * Vy, [V[j], V[j - 1]], [u[j], u[j - 1]]))
        return min(0.0, ((0.6 * Vy - Vd) / max(u6 - ud, 1e-9)) / Ke), "to 0.6 Vy on the descending branch"
    if i_max < len(u) - 3 and u[-1] > ud:
        return min(0.0, ((V[-1] - Vd) / max(u[-1] - ud, 1e-9)) / Ke), "to the last recorded point (curve did not degrade to 0.6 Vy)"
    return 0.0, "no descending branch recorded"


def _cm(basis, prm, n_stories, T1):
    """ASCE 41-23 Table 7-4 effective mass factor: 1.0 for 1-2 storeys; 0.9 for steel moment, concentrically
    or eccentrically braced frames of 3+ storeys; 1.0 ('Other', e.g. BRBF) otherwise; 1.0 if T > 1.0 s
    (T = the fundamental period of the model, not Te)."""
    tab = prm.get("nsp") or {}
    if n_stories <= 2:
        return float(tab.get("Cm_1_2_stories", 1.0)), "Table 7-4, 1-2 stories"
    if T1 > 1.0:
        return 1.0, "Table 7-4 note: T = %.2f s > 1.0 s" % T1
    sysname = str(getattr(basis, "system", "") or "").upper()
    import re
    if re.search(r"BRB|BUCKLING[- ]RESTRAINED", sysname):
        return float(tab.get("Cm_other_3plus_stories", 1.0)), "Table 7-4 'Other' (BRBF)"
    if re.search(r"\b(SMF|IMF|OMF)\b|MOMENT", sysname):
        return float(tab.get("Cm_steel_MF_3plus_stories", 0.9)), "Table 7-4 steel moment frame"
    if re.search(r"\bEBF\b|ECCENTRIC", sysname):
        return float(tab.get("Cm_steel_EBF_3plus_stories", 0.9)), "Table 7-4 steel eccentrically braced frame"
    if re.search(r"\b(SCBF|OCBF|CBF)\b|CONCENTRIC", sysname):
        return float(tab.get("Cm_steel_CBF_3plus_stories", 0.9)), "Table 7-4 steel concentrically braced frame"
    return float(tab.get("Cm_other_3plus_stories", 1.0)), "Table 7-4 'Other' (system %r not recognised)" % sysname[:40]


def storey_thetas(run, i, W=None):
    """C1-19: storey stability coefficients theta_j = P_j Delta_j / (V_j h_j) at analysis step i of the push, with P_j the
    NSP gravity at and above storey j (gravity_table_QG, else the level masses x g), V_j the storey shear of the lateral
    pattern at that step (base shear x the pattern forces at and above storey j) and Delta_j the storey drift
    displacement. [] where the record lacks the data."""
    try:
        su = [abs(float(x)) for x in run["rec"]["story_u"][i]]
        hs = [float(h) for h in run["heights"]]
        Vb = float(run["rec"]["V"][i])
        pat = run.get("pattern") or {}
        F = pat.get("F") or {}
        keys = sorted(F, key=lambda k: float(k))
        Fs = [abs(float(F[k])) for k in keys]
        qg = list(run.get("gravity_table_QG") or [])
        if len(qg) != len(su):
            ms = pat.get("masses") or {}
            qg = [float(ms[k]) * G_IN for k in sorted(ms, key=lambda k: float(k))]
        if not (len(su) == len(hs) == len(Fs) == len(qg)) or Vb <= 0:
            return []
        out, prev = [], 0.0
        sF = sum(Fs) or 1.0
        for j in range(len(su)):
            P = sum(qg[j:]); Vj = Vb * sum(Fs[j:]) / sF; d = abs(su[j] - prev); prev = su[j]
            out.append(P * d / (Vj * hs[j]) if (Vj > 0 and hs[j] > 0) else 0.0)
        return out
    except (KeyError, IndexError, TypeError, ValueError):
        return []


# --------------------------------------------------------------------------- NSP target displacement
def nsp_target(run, basis, prm, hazard_factor, site_class="D"):
    """ASCE 41-23 Eq. (7-29) target displacement for one hazard level (hazard_factor 1.0 = BSE-1N, 1.5 = BSE-2N).
    Iterates because the idealisation (to Delta_d = min(delta_t, u at Vmax)) depends on the target it produces."""
    u, V = run["rec"]["u"], run["rec"]["V"]
    W = basis.W_kip or sum(m * G_IN for m in run["pattern"]["masses"].values())
    SXS, SX1 = basis.SDS * hazard_factor, basis.SD1 * hazard_factor
    # C1-10: the spectrum route (prm["_spectrum_route"], pushover cli). Multi-period (ASCE 41-23 2.3.2.1, grounded: plan
    # c1-SNL-002a q15-q17): Sa(T) = the USGS MCE_R ordinates (BSE-2N) x hazard_factor / 1.5 -- BSE-1N = 2/3 BSE-2N
    # (2.3.1.1 / 2.3.1.2) -- linear interpolation, 11.4.5.1 long-period rule; S_XS / S_X1 from the multi-period spectrum
    # by ASCE 7-22 21.4 (plan nlfix-c1-001 q1, q2). Two-period (2.3.2.2) or no route: S_DS / S_D1 x hazard_factor.
    route = prm.get("_spectrum_route") or {}
    mp = route.get("route") == "multi_period"
    if mp:
        from nlrha import spectrum_route as SR
        frac = float(hazard_factor) / 1.5
        sa_fn = lambda T, _r=route, _f=frac: _f * float(SR.mcer_sa(_r, T))
        _sx = SR.sx_21_4(route["periods"], [frac * a for a in route["sa_mcer"]], route["TL_s"], route.get("vs30_m_s"))
        SXS, SX1 = _sx["SXS"], _sx["SX1"]
    else:
        sa_fn, _sx = None, None
    T1 = run["pattern"]["T1"]
    Ki = initial_stiffness(u, V)
    phi, mk = run["pattern"]["phi"], run["pattern"]["masses"]
    C0 = sum(mk[k] * phi[k] for k in phi) / sum(mk[k] * phi[k] ** 2 for k in phi) * 1.0     # Gamma1 * phi_roof (=1)
    nst = len(phi)
    Cm, Cm_basis = _cm(basis, prm, nst, T1)
    a_site, a_basis, a_user = c1_site_factor(prm, site_class)       # B12: BC / CD never silently 60
    TL = (route.get("TL_s") if mp else None) or prm.get("_TL_s")      # B12: long-period branch (cli reads cfg.py); C1-10 route T_L
    floor1 = bool((prm.get("nsp") or {}).get("C1_C2_floor_1", False))
    u_end = float(max(u))
    dt_guess = 0.5 * u_end
    out = None
    for it in range(40):
        ide = idealize(u, V, dt_guess)
        Te = T1 * math.sqrt(Ki / ide["Ke"]) if ide["Ke"] > 0 else T1          # Eq. (7-28)
        Sa = sa_fn(Te) if sa_fn is not None else spectrum_sa(Te, SXS, SX1, TL)
        mu_str = Sa * Cm / (ide["Vy"] / W)                                      # Eq. (7-32)
        C1 = 1.0 if Te > 1.0 else 1.0 + (mu_str - 1.0) / (a_site * max(Te, 0.2) ** 2)   # Eq. (7-30); T < 0.2 s -> value at 0.2 s
        C2 = 1.0 if Te > 0.7 else 1.0 + (1.0 / 800.0) * ((mu_str - 1.0) / Te) ** 2      # Eq. (7-31)
        # B12: Eqs. 7-30 / 7-31 print no lower bound (grounded nlfix-nsp-001 q23/q24): C1, C2 < 1 when mu_strength < 1
        # are kept; nsp.C1_C2_floor_1 = true (option, practice) floors them at 1.0
        C1_raw, C2_raw = C1, C2
        if floor1:
            C1, C2 = max(C1, 1.0), max(C2, 1.0)
        dt = C0 * C1 * C2 * Sa * (Te ** 2 / (4 * math.pi ** 2)) * G_IN         # Eq. (7-29) (in)
        out = dict(hazard_factor=hazard_factor, SXS=SXS, SX1=SX1, Te=Te, Ki=Ki, Ke=ide["Ke"], Vy=ide["Vy"], uy=ide["uy"],
                   alpha1=ide["alpha1"], Delta_d=ide["ud"], V_d=ide["Vd"], Vy_capped_at_Vmax=ide["Vy_capped_at_Vmax"],
                   Sa=Sa, C0=C0, C1=C1, C2=C2, C1_unfloored=C1_raw, C2_unfloored=C2_raw, C1_C2_floor_1=floor1, Cm=Cm,
                   Cm_basis=Cm_basis, mu_strength=mu_str, site_class=str(site_class).upper(), C1_site_factor_a=a_site,
                   C1_site_factor_basis=a_basis, C1_site_factor_user_decision=a_user, TL_s=TL,
                   target_disp_cm_in=dt, W_kip=W, iterations=it + 1,
                   spectrum_route=("multi_period" if mp else (route.get("route") or "two_period")), spectrum_source=route.get("source", "two_period"),
                   SXS_SX1_basis=(_sx["basis"] if _sx else "S_DS / S_D1 of the package x %.3g (two-period, ASCE 41-23 2.3.2.2)" % hazard_factor))
        if abs(dt - dt_guess) < 1e-4 * max(dt, 1.0):
            break
        dt_guess = dt
    # B8: accidental torsion, ASCE 41-23 7.2.4.2.3 item 3(b) (grounded nlfix-nsp-001 q18r1): target at the centre of mass x
    # eta(actual + accidental) / eta(actual), from run["torsion"] (cli -> torsion.for_run); never below 1
    tor = run.get("torsion") or dict(status="not_evaluated", ratio=1.0, reason="no torsion record in this run")
    tratio = max(1.0, float(tor.get("ratio") or 1.0))
    dt = out["target_disp_cm_in"] * tratio
    frac = float((prm.get("nsp") or {}).get("push_to_fraction_of_target", 1.5))          # B25: wired (>= 1.5)
    out.update(torsion_ratio=tratio, torsion_status=tor.get("status"), torsion=tor, target_disp_in=dt,
               target_over_H=dt / run["H"], push_to_fraction_of_target=frac, reached_150pct=(u_end >= frac * dt),
               reached_target=(u_end >= dt), u_end_in=u_end)
    pl = run.get("plateau") or {}
    if pl.get("accepted"):                                         # RF-B: the stop against what the NSP needs, in plain words
        need = frac * dt
        out["plateau"] = dict(u_stop_in=pl.get("u_in"), V_over_Vmax=pl.get("V_over_Vmax"), slope_over_K0=pl.get("slope_over_K0"),
                              required_u_in=need, short_of_required=bool(u_end < need), short_of_target=bool(u_end < dt))
        out["plateau_note"] = (("push stopped at a plateau-accepted maximum at roof u = %.2f in, SHORT of the %.2f x delta_t = %.2f in "
                                "the NSP needs (ASCE 41-23 7.4.3.2.1)%s; the curve beyond the stop was not computed and is not extrapolated"
                                % (u_end, frac, need, (" and short of delta_t = %.2f in itself" % dt) if u_end < dt else ""))
                               if u_end < need else
                               "push stopped at a plateau-accepted maximum at roof u = %.2f in, beyond the %.2f x delta_t = %.2f in the NSP "
                               "needs" % (u_end, frac, need))
    ide = idealize(u, V, out["target_disp_cm_in"])
    # Eq. (7-33) maximum strength ratio (NSP applicability, 7.3.2.1 item 1) with alpha_e from Eq. (7-34); the
    # higher-mode test (item 2) below -- `nsp_permitted` is True only when both pass (NL-R2-12).
    alpha2, a2_basis = _alpha2(u, V, ide)
    QG = sum(run["gravity_table_QG"]) if run.get("gravity_table_QG") else W
    Varr = np.asarray(V)
    i_el = max(1, int(np.argmax(Varr >= 0.3 * max(V))))
    story1 = run["rec"]["story_u"][i_el][0]
    theta1 = QG * story1 / (V[i_el] * run["heights"][0]) if V[i_el] > 0 else 0.0
    # C1-19 (ASCE 41-23 Eq. 7-34 where-list, grounded: plan c1-SNL-001b q42 -- the negative slope ratio caused by P-Delta,
    # no method prescribed): alpha_P-Delta = -(largest storey stability coefficient at the elastic step), default;
    # nsp.alpha_pdelta_storey = "first" keeps the earlier first-storey value (disclosed)
    thetas = storey_thetas(run, i_el, W)
    pd_mode = str((prm.get("nsp") or {}).get("alpha_pdelta_storey", "critical")).lower()
    if pd_mode == "first" or not thetas:
        theta_pd, pd_story = theta1, 1
    else:
        pd_story = int(np.argmax(thetas)) + 1; theta_pd = max(thetas[pd_story - 1], theta1)
    alpha_pd = -theta_pd                             # P-Delta slope ratio ~ -theta of the governing storey
    pd_basis = ("-theta of storey %d (largest storey stability coefficient at the elastic step, %.4f; storey 1: %.4f)" % (pd_story, theta_pd, theta1)
                if pd_mode != "first" else "-theta of storey 1 (nsp.alpha_pdelta_storey = first, earlier builds)")
    hl = (prm.get("nsp") or {}).get("hazard_levels") or {}
    if mp:                                           # C1-10: S_X1 at BSE-2N from the multi-period spectrum by ASCE 7-22 21.4
        _f2 = float(hl.get("BSE-2N", 1.5)) / 1.5
        _sx2 = SR.sx_21_4(route["periods"], [_f2 * a for a in route["sa_mcer"]], route["TL_s"], route.get("vs30_m_s"))
        SX1_bse2n, lam_basis = _sx2["SX1"], _sx2["basis"]
    else:
        SX1_bse2n, lam_basis = basis.SD1 * float(hl.get("BSE-2N", 1.5)), "S_D1 x %.3g (two-period)" % float(hl.get("BSE-2N", 1.5))
    # near-field factor on S_X1 for BSE-2N (Eq. 7-34; grounded: plan nlfix-c1-001 q3, PDF reading): 0.8 at S_X1 >= 0.6,
    # 0.2 below (at exactly 0.6 the print overlaps: 0.8 taken, the conservative reading)
    lam = 0.8 if SX1_bse2n >= 0.6 else 0.2
    alpha_e = alpha_pd + lam * (alpha2 - alpha_pd)
    h = 1.0 + 0.15 * math.log(max(out["Te"], 0.05))
    mu_max = (ide["ud"] / max(ide["uy"], 1e-9)) + (abs(alpha_e) ** (-h)) / 4.0 if alpha_e != 0 else float("inf")
    strength_ok = out["mu_strength"] < mu_max                      # 7.3.2.1 item 1
    hm = higher_mode_check(run.get("pattern"), SXS, SX1, TL=TL, sa_fn=sa_fn,
                           spectrum_label=("multi-period route (%s), T_L %.1f s" % (route.get("source"), TL)) if mp else None)    # 7.3.2.1 item 2 (NL-R2-12)
    nst = nsp_status(strength_ok, hm)
    permitted = nst == "permitted"                                 # NSP alone permitted: BOTH tests passed
    sf = target_shortfall(run, out["target_disp_in"], time_limit_shortfall_policy(prm))   # NL-R2-24 / timelimit
    if sf is None:
        tstat = "reached"
    elif shortfall_is_failure(sf):
        tstat = "TARGET NOT REACHED: %s -- NOT ACCEPTABLE (ASCE 41-23 7.4.3.3.1)" % sf["text"]
    else:
        tstat = "NOT EVALUATED -- %s (ASCE 41-23 7.4.3.3.1)" % sf["text"]
    out.update(alpha2=alpha2, alpha2_basis=a2_basis, alpha_PDelta=alpha_pd, alpha_e=alpha_e, lambda_nf=lam,
               SX1_BSE2N=SX1_bse2n, lambda_basis=lam_basis, mu_max=mu_max, nsp_permitted=permitted, nsp_strength_ok=bool(strength_ok),
               higher_modes=hm, nsp_status=nst, nsp_status_text=NSP_STATUS_TEXT[nst], theta_story1_elastic=theta1,
               theta_storeys_elastic=thetas, alpha_PDelta_storey=pd_story, alpha_PDelta_basis=pd_basis,
               nsp_ok=bool(permitted and out["reached_target"]), target_shortfall=sf, target_status=tstat)
    return out


# --------------------------------------------------------------------------- FEMA P-695 factors
def p695_factors(run, basis, nsp_bse1):
    from .package_reader import dir_basis
    u = np.asarray(run["rec"]["u"]); V = np.asarray(run["rec"]["V"])
    Vmax = float(V.max()); i_max = int(np.argmax(V))
    db = dir_basis(basis, run.get("direction"))                   # NL-R2-17: the push direction's own V / T / Om0 (mixed systems)
    Vdes = db["V_design_kip"]
    Omega = Vmax / Vdes if Vdes else None
    post = np.where((np.arange(len(V)) > i_max) & (V <= 0.8 * Vmax))[0]
    tail = run.get("tail", {})
    if tail.get("status") == "component_limit" and (not len(post) or tail["u_component_limit"] <= u[post[0]]):
        du = float(tail["u_component_limit"]); du_bound = "at component rotation limit b (non-simulated collapse, P-695 rule)"
    elif len(post):
        du = float(np.interp(0.8 * Vmax, V[post[0] - 1:post[0] + 1][::-1], u[post[0] - 1:post[0] + 1][::-1])); du_bound = "captured"
    else:
        du = float(u[-1]); du_bound = "LOWER BOUND (curve did not lose 20% of Vmax before the run stopped)"
    W = nsp_bse1["W_kip"]; T = max(db["T_design_s"] or 0.0, run["pattern"]["T1"])
    dy_eff = nsp_bse1["C0"] * (Vmax / W) * (G_IN / (4 * math.pi ** 2)) * T ** 2
    return dict(Vmax_kip=Vmax, u_at_Vmax_in=float(u[i_max]), V_design_kip=Vdes, Omega=Omega, Omega0_design=db["Om0"],
                R_design=db["R"], Cd_design=db["Cd"], system_design=db["system"], per_direction_basis=db["per_direction"],
                delta_u_in=du, delta_u_basis=du_bound, delta_y_eff_in=dy_eff, mu_T=du / dy_eff, T_used_s=T,
                Vmax_over_W=Vmax / W)


# --------------------------------------------------------------------------- NL-R2-35: strength-loss events
DROP_FRAC = 0.05          # a single-step base-shear drop of at least 5 % of Vmax is reported and attributed
LOSS_FRAC = 0.05          # a component whose force falls below 5 % of its own peak in one step has lost its strength
_LOSS_BASIS = {"brb": "BRB deformation reached Delta_y + b -> strength lost (AISC 342-22 Table C3.3 b; E3.2b(c) post-b loss; "
                      "MinMax removal)",
               "brace": "buckling-brace force collapsed (AISC 342-22 Table C3.4 backbone past b)",
               "link": "link shear force collapsed"}
# NL-R2-22 (round 4): EBF link shear springs keep the residual c Vp (no MinMax), so their force never collapses; a link
# drop is attributed by its plastic deformation crossing the capping point a (strength falls from Vc to c Vp) or b
_LINK_CROSS = (("a_pl", "link plastic shear deformation passed the capping point a -> strength falls to the residual c Vp "
                        "(AISC 342-22 Table C2.4, Figure C1.1)"),
               ("b_pl", "link plastic shear deformation passed b (end of the valid modelling range, AISC 342-22 Table C2.4; "
                        "residual c Vp kept)"))


def strength_loss_events(run, hinges, drop_frac=DROP_FRAC, loss_frac=LOSS_FRAC):
    """NL-R2-35: what made the capacity curve drop. Pure post-processing of the recorded run.

    Component losses: a hinge whose recorded force (rec["hinge_M"]: brace / truss axial force, spring force) was >= 50 %
    of its own peak at step i-1 and is below `loss_frac` x peak at step i (a MinMax-wrapped BRB past b carries exactly
    zero; a Hysteretic brace past b ~2 %); a non-brace hinge whose plastic deformation passes its b in step i; and an EBF
    link shear spring whose plastic deformation passes its capping point a or its b in step i (NL-R2-22 round 4: the
    link keeps its residual c Vp, so its force never collapses). Drops: every step whose base shear falls by >= `drop_frac` x Vmax, with the component losses of that step
    as the cause -- or, with none, flagged as NOT attributed to a component (drift concentration after an earlier loss,
    P-Delta, or a numerical jump to another equilibrium branch: inspect).
    Returns dict(drops=[...], losses=[...], n_drops, n_unattributed, Vmax, text)."""
    rec = run["rec"]
    u, V = list(rec["u"]), list(rec["V"])
    tags = list(run.get("hinge_tags") or [])
    HMr = rec.get("hinge_M") or []
    PL = rec.get("hinge_pl") or []
    Vmax = max(V) if V else 0.0
    losses, by_step = [], {}

    def _ev(i, k, why, f0=None, f1=None):
        h = hinges.get(tags[k], {}) if isinstance(hinges, dict) else {}
        spec = h.get("spec")
        b = getattr(spec, "b_t", None) if h.get("kind") == "brace" else getattr(spec, "b_pl", None)
        d = PL[i][k] if i < len(PL) and k < len(PL[i]) else None
        e = dict(step=i, u_in=u[i], tag=tags[k], ele=h.get("ele", tags[k]), kind=h.get("kind"), section=h.get("section"),
                 z_in=h.get("z"), brb=bool(h.get("brb")), why=why, force_before=f0, force_after=f1,
                 deformation=d, b=b)
        losses.append(e); by_step.setdefault(i, []).append(e)

    if HMr and tags:
        peak = [0.0] * len(tags)
        for i in range(1, min(len(HMr), len(V))):
            prev, cur = HMr[i - 1], HMr[i]
            for k in range(len(tags)):
                f0 = prev[k] if k < len(prev) else None
                f1 = cur[k] if k < len(cur) else None
                if f0 is None or f1 is None:
                    continue
                peak[k] = max(peak[k], abs(f0))
                if peak[k] > 1e-6 and abs(f0) >= 0.5 * peak[k] and abs(f1) < loss_frac * peak[k]:
                    h = hinges.get(tags[k], {}) if isinstance(hinges, dict) else {}
                    _ev(i, k, _LOSS_BASIS.get("brb" if h.get("brb") else h.get("kind"), "force fell below %.0f%% of its peak" % (100 * loss_frac)), f0, f1)
    if PL and tags and isinstance(hinges, dict):
        for k, t in enumerate(tags):
            h = hinges.get(t, {})
            if h.get("kind") == "brace" or h.get("form") == "fibre_end":
                continue      # braces: caught by their force (MinMax freezes a BRB's strain); fibre ends never lose strength
            if h.get("kind") == "link":
                for attr, why in _LINK_CROSS:
                    lim = getattr(h.get("spec"), attr, None)
                    if not lim or lim <= 0:
                        continue
                    for i in range(1, len(PL)):
                        if k < len(PL[i]) and abs(PL[i - 1][k]) < lim <= abs(PL[i][k]):
                            if not any(e["tag"] == t for e in by_step.get(i, [])):
                                _ev(i, k, why)
                            break
                continue
            b = getattr(h.get("spec"), "b_pl", None)
            if not b or b <= 0:
                continue
            for i in range(1, len(PL)):
                if k < len(PL[i]) and abs(PL[i - 1][k]) < b <= abs(PL[i][k]):
                    if not any(e["tag"] == t for e in by_step.get(i, [])):
                        _ev(i, k, "plastic deformation passed b (%s)" % ("rotation" if h.get("kind") in ("beam", "col") else "deformation"))
                    break
    drops = []
    for i in range(1, len(V)):
        dV = V[i] - V[i - 1]
        if Vmax > 0 and -dV >= drop_frac * Vmax:
            causes = by_step.get(i, [])
            levels = sorted({round(float(c["z_in"]), 1) for c in causes if isinstance(c.get("z_in"), (int, float))})
            drops.append(dict(step=i, u_from=u[i - 1], u_to=u[i], V_from=V[i - 1], V_to=V[i], dV=dV, frac_Vmax=-dV / Vmax,
                              after_peak=i - 1 >= int(np.argmax(V)), causes=causes, attributed=bool(causes),
                              n_levels=len(levels), multi_level=len(levels) > 1))
    n_un = sum(1 for d in drops if not d["attributed"])
    return dict(drops=drops, losses=losses, n_drops=len(drops), n_unattributed=n_un, Vmax=Vmax,
                drop_frac=drop_frac, loss_frac=loss_frac, text=strength_loss_text(drops))


MULTI_LEVEL_NOTE = ("components at %d levels lost their strength in ONE step: a displacement-controlled push cannot follow "
                    "this snap-through, and how many components pass b within one step can depend on the step size -- read "
                    "the strength just after the drop (the storey without them), not the exact sequence that follows")


def _cause_txt(e):
    lab = ("BRB" if e.get("brb") else (e.get("kind") or "component"))
    z = (" (top z = %.0f in)" % e["z_in"]) if isinstance(e.get("z_in"), (int, float)) else ""
    return "%s %s %s%s" % (lab, e.get("ele"), e.get("section") or "", z)


def strength_loss_text(drops):
    """One line per drop (log / report)."""
    out = []
    for d in drops:
        cause = ("; ".join(_cause_txt(e) for e in d["causes"][:6]) + (" (+%d more)" % (len(d["causes"]) - 6) if len(d["causes"]) > 6 else "")
                 + " -- " + d["causes"][0]["why"]) if d["causes"] else \
            ("NOT attributed to a component losing strength in this step (drift concentration after an earlier loss, "
             "P-Delta, or a numerical jump to another equilibrium branch -- inspect)")
        out.append("step %d u %.2f -> %.2f in: V %.0f -> %.0f kip (%.0f%% of Vmax): %s%s"
                   % (d["step"], d["u_from"], d["u_to"], d["V_from"], d["V_to"], 100 * d["frac_Vmax"], cause,
                      (" [" + MULTI_LEVEL_NOTE % d["n_levels"] + "]") if d.get("multi_level") else ""))
    return out


# --------------------------------------------------------------------------- component acceptance
def step_at(run, disp):
    """First recorded step whose roof displacement equals or exceeds `disp` (ASCE 41-23 7.4.3.3.1), or None
    when the push never reached it. (The old version clamped to the last step, NL-09.)"""
    u = np.asarray(run["rec"]["u"], dtype=float)
    hit = np.where(u >= disp - 1e-9)[0]
    return int(hit[0]) if len(hit) else None


def _census_drifts(run, hinges, i):
    """Groups, census, drifts and column axial at recorded step i."""
    pl = run["rec"]["hinge_pl"][i]
    groups, census = {}, {}
    for j, t in enumerate(run["hinge_tags"]):
        h = hinges[t]; s = h["spec"]
        th = abs(pl[j])
        if h["kind"] == "brace" and pl[j] > 0:                       # elongating brace: tension limits
            lim = dict(IO=s.IO_t, LS=s.LS_t, CP=s.CP_t)
        else:
            lim = dict(IO=s.IO, LS=s.LS, CP=s.CP)
        dc = {k: (th / v if v > 0 else float("nan")) for k, v in lim.items()}
        yielded = (th > 0.5 * s.theta_y) if h["kind"] != "brace" else (th > (s.dc if pl[j] < 0 else s.dT))
        key = (h["kind"], h["section"], round(h["z"]), h.get("axis"))          # NL-R2-32: column minor-axis springs apart
        brb = bool(h.get("brb")) or bool(getattr(s, "Asc", 0.0))
        mon = h.get("form") or ("axial" if h["kind"] == "brace" else "zeroLength")
        if brb:
            mon = "axial, TOTAL deformation (Table C3.3 limits = (1 + n) x Delta_y)"
        elif h["kind"] == "brace" and getattr(s, "acceptance_measure", "total") == "plastic":     # final 2026-12-11, item B
            mon = "axial, TOTAL deformation (Table C3.4 IO/LS/CP = Delta_y + plastic limit, C3.4a.1.b; range d total)"
        elif h["kind"] == "link":
            mon = "link shear spring, plastic deformation gamma_p x e (in; Table C2.4 limits x e)"
        g = groups.setdefault(key, dict(kind=h["kind"], section=h["section"], z_in=round(h["z"]), n=0, n_yielded=0,
                                          theta_pl_max=0.0, IO=s.IO, LS=s.LS, CP=s.CP, DC_IO=0.0, DC_LS=0.0, DC_CP=0.0,
                                          monitor=mon, brb=brb,
                                          units=("in" if h["kind"] in ("brace", "link") else "rad"),
                                          **({"axis": h["axis"]} if h.get("axis") else {})))
        g["n"] += 1; g["n_yielded"] += int(yielded)
        # Group D/C = the largest D/C of its members, each against ITS OWN limits. The members of one
        # (kind, section, level) group can carry different limits (columns: Table C3.6 a/b vary with P_G/P_ye;
        # beams: span / Lb / RBS cut; braces: tension vs compression), so the member with the largest
        # deformation is not necessarily the governing one. The limits shown are those of the member that
        # governs CP (theta_at_governing is its deformation); theta_pl_max stays the largest deformation.
        if th > g["theta_pl_max"]:
            g["theta_pl_max"] = th
        for k in ("IO", "LS", "CP"):
            if dc[k] == dc[k] and dc[k] > g["DC_" + k]:
                g["DC_" + k] = dc[k]
                if k == "CP":
                    g.update(IO=lim["IO"], LS=lim["LS"], CP=lim["CP"], theta_at_governing=th)
        c = census.setdefault(round(h["z"]), dict(z_in=round(h["z"]), beam_hinges=0, beam_yielded=0, col_hinges=0, col_yielded=0,
                                                 brace_elements=0, brace_buckled=0, brace_yielded_T=0,
                                                 brb_elements=0, brb_yielded_C=0, brb_yielded_T=0, link_hinges=0, link_yielded=0))
        if h["kind"] == "beam":
            c["beam_hinges"] += 1; c["beam_yielded"] += int(yielded)
        elif h["kind"] == "brace" and brb:                             # BRBs yield in compression, they do not buckle
            c["brb_elements"] += 1
            if pl[j] < 0 and yielded: c["brb_yielded_C"] += 1
            if pl[j] > 0 and yielded: c["brb_yielded_T"] += 1
        elif h["kind"] == "brace":
            c["brace_elements"] += 1
            if pl[j] < 0 and yielded: c["brace_buckled"] += 1
            if pl[j] > 0 and yielded: c["brace_yielded_T"] += 1
        elif h["kind"] == "link":                                       # EBF link shear spring (NL-03)
            c["link_hinges"] += 1; c["link_yielded"] += int(yielded)
        else:
            c["col_hinges"] += 1; c["col_yielded"] += int(yielded)
    table = sorted(groups.values(), key=lambda g: (g["kind"], g["z_in"], g.get("axis") or ""))
    worst = {k: max((g["DC_" + k] for g in table if g["DC_" + k] == g["DC_" + k]), default=None) for k in ("IO", "LS", "CP")}
    story_u = run["rec"]["story_u"][i]
    drifts, prev = [], 0.0
    for k, (uk, hk) in enumerate(zip(story_u, run["heights"])):
        drifts.append(dict(story=k + 1, drift_ratio=(uk - prev) / hk)); prev = uk
    colN = run["rec"]["col_N"][i] if run["rec"].get("col_N") else []
    return table, worst, sorted(census.values(), key=lambda c: c["z_in"]), drifts, (float(max(colN)) if colN else None)


def acceptance(run, hinges, disp, level_name, prm=None):
    """Per-hinge plastic rotation at the first recorded roof displacement >= `disp` (delta_t), D/C against
    IO/LS/CP, grouped by (kind, section, level z); the yielded-hinge census that shows the mechanism; the
    storey drifts. ASCE 41-23 7.4.3.3.1 (paraphrase): the element deformations checked against 7.5.3 are those at
    the control-node displacement that first reaches or passes delta_t.

    `status`: "evaluated" | "not_evaluated" (no monitored component, or no monitored beam/column although the
    frame has moment-frame members: worst_DC None, NEVER 0.00; or, NL-R2-24, reason "stopped_before_target": the push
    stopped numerically / at the drift cap short of delta_t with V > 0.8 Vmax) | "target_not_reached" (strength loss or
    rotation b before delta_t: worst_DC None, drifts None, acceptable False). `shortfall` (target_shortfall) says why. `acceptable` is None unless evaluated or the target
    was not reached (False); the performance level a Risk Category needs is applied by the consumer.
    `at_last_converged` (diagnostic only, when the target was not reached) carries the numbers at the last
    converged step, labelled as such."""
    kinds = {}
    for t in run["hinge_tags"]:
        kinds[hinges[t]["kind"]] = kinds.get(hinges[t]["kind"], 0) + 1
    n_bc = kinds.get("beam", 0) + kinds.get("col", 0)
    n_mf = run.get("n_moment_frame_members", 0) or 0
    n_brb = sum(1 for t in run["hinge_tags"] if hinges[t]["kind"] == "brace" and (hinges[t].get("brb") or getattr(hinges[t]["spec"], "Asc", 0.0)))
    monitored = dict(beam=kinds.get("beam", 0), col=kinds.get("col", 0), brace=kinds.get("brace", 0) - n_brb, brb=n_brb,
                     link=kinds.get("link", 0),
                     other=sum(v for k, v in kinds.items() if k not in ("beam", "col", "brace", "link")))
    base = dict(level=level_name, target_disp_in=float(disp), monitored=monitored, n_moment_frame_members=n_mf)
    i = step_at(run, disp)
    if i is None:
        j = len(run["rec"]["u"]) - 1
        table, worst, census, drifts, colN = _census_drifts(run, hinges, j)
        sf = target_shortfall(run, disp)
        if shortfall_is_failure(sf):                 # genuine strength loss / mechanism before delta_t
            verdict = dict(status=TARGET_NOT_REACHED, acceptable=False,
                           note="TARGET NOT REACHED: %s -- NOT ACCEPTABLE; component acceptance and drift at delta_t "
                                "not evaluated (ASCE 41-23 7.4.3.3.1)." % sf["text"])
        else:                                        # NL-R2-24: numerical stop / drift cap, still above 0.8 Vmax
            verdict = dict(status=NOT_EVALUATED, acceptable=None, reason="stopped_before_target",
                           note="NOT EVALUATED -- %s; component acceptance and drift at delta_t not evaluated "
                                "(ASCE 41-23 7.4.3.3.1)." % sf["text"])
        return dict(base, evaluated=False, shortfall=sf, **verdict,
                    roof_disp_in=None, step=None, groups=[], worst_DC=dict(IO=None, LS=None, CP=None), census=[],
                    story_drifts=[], max_story_drift=None, col_N_max_kip=None,
                    at_last_converged=dict(roof_disp_in=float(run["rec"]["u"][j]), step=j, worst_DC=worst,
                                           max_story_drift=max(d["drift_ratio"] for d in drifts) if drifts else None,
                                           note="diagnostic only -- NOT the target displacement"))
    table, worst, census, drifts, colN = _census_drifts(run, hinges, i)
    out = dict(base, roof_disp_in=float(run["rec"]["u"][i]), step=i, groups=table, worst_DC=worst, census=census,
               story_drifts=drifts, max_story_drift=max(d["drift_ratio"] for d in drifts), col_N_max_kip=colN)
    if not table:
        why = "no monitored component"
    elif n_mf > 0 and n_bc == 0:
        why = ("the frame has %d moment-frame beams but no beam or column hinge was monitored "
               "(only %s)" % (n_mf, ", ".join("%d %s" % (v, k) for k, v in kinds.items())))
    else:
        why = None
    if why:
        out.update(status=NOT_EVALUATED, evaluated=False, acceptable=None, worst_DC=dict(IO=None, LS=None, CP=None),
                   note="BPON NOT EVALUATED: %s -- no component acceptance can be claimed (ASCE 41-23 7.5.3)." % why)
        return out
    fcb = ebf_brace_fc_nsp(run, i, prm)                              # NL-R2-22
    if fcb:
        out["ebf_brace_fc"] = fcb
    brg = brace_range_nsp(run, hinges, i, prm)                       # final 2026-12-11, item B
    if brg:
        out["brace_range"] = brg
    out.update(status=EVALUATED, evaluated=True, acceptable=None,
               note="%d monitored components (%s) at roof u = %.2f in >= delta_t %.2f in"
                    % (sum(kinds.values()), ", ".join("%d %s" % (v, k) for k, v in sorted(kinds.items())), out["roof_disp_in"], disp))
    return out


EBF_GAMMA_CRITICAL = 1.3        # ASCE 41-23 Table 7-8: critical force-controlled action


def brace_range_nsp(run, hinges, i, prm=None):
    """Final 2026-12-11 (item B): buckling braces judged on the PLASTIC axial deformation (AISC 342-22 C3.4a.1.b, Table
    C3.4 IO / LS / CP; hinge_models.brace_spec acceptance_measure = plastic) are also checked against the modelling range
    d = n Delta (Table C3.4, TOTAL axial deformation; grounded nlfinal-002 q1) at delta_t: total / b_c (shortening) or
    total / b_t (elongation). Before this fix the CP check compared the TOTAL deformation with n Delta, which is this
    range check; keeping it in the BPON verdict keeps the NSP at least as strict as before (nsp.brace_range_check, default
    true; false reports it only). Deformation beyond the modelling range is outside the backbone the analysis rests on.
    None when no brace uses the plastic measure."""
    tags = run.get("hinge_tags") or []
    try:
        pl = run["rec"]["hinge_pl"][i]
    except (KeyError, IndexError, TypeError):
        return None
    rows = []
    for j, t in enumerate(tags):
        h = hinges.get(t) or {}
        s = h.get("spec")
        if h.get("kind") != "brace" or h.get("brb") or getattr(s, "acceptance_measure", "total") != "plastic":
            continue
        d = float(pl[j]); b = s.b_t if d > 0 else s.b_c
        if not b or b <= 0:
            continue
        rows.append(dict(tag=t, section=h.get("section"), z_in=round(h.get("z", 0.0)), deformation_in=d, b_in=b,
                         sense="elongation" if d > 0 else "shortening", DC=abs(d) / b))
    if not rows:
        return None
    on = bool(((prm or {}).get("nsp") or {}).get("brace_range_check", True))
    gov = max(rows, key=lambda r: r["DC"])
    return dict(n=len(rows), worst=gov["DC"], governing=gov, rows=sorted(rows, key=lambda r: -r["DC"])[:20], in_verdict=on,
                basis=("AISC 342-22 Table C3.4 modelling range d = n Delta (total axial deformation) at delta_t; IO / LS / CP on "
                       "the plastic axial deformation (C3.4a.1.b); %s" % ("in the BPON verdict (nsp.brace_range_check)" if on
                                                                         else "reported only (nsp.brace_range_check = false)")))


def ebf_brace_fc_nsp(run, i, prm=None):
    """NL-R2-22: ASCE 41-23 7.5.3.2.3 Eq. (7-41) gamma chi (Q_UF - Q_G) + Q_G <= Q_CL for the axial force of the EBF braces
    (AISC 341-22 Table A-1.7.3: Brace / Axial = Force-controlled, Critical -> gamma = 1.3, Table 7-8; chi = 1.0 for CP and
    1.3 for LS / IO, gamma chi <= 1.5, 7.5.3.2.3 Exception 2), at analysis step i. Q_CL = lower-bound strength (AISC
    342-22 B2.3b): Fy nominal (brace_axial.Fy_ksi), compression AISC 360-22 E3 on the design buckling length with the
    0.85 factor on the elastic-buckling limit state (KL/r > 4.71 sqrt(E/Fy)), tension Fy Ag. None without EBF braces."""
    tags = run.get("ebf_brace_tags") or []
    N = (run.get("rec") or {}).get("ebf_N")
    if not tags or not N or i is None or i >= len(N):
        return None
    from nlrha import acceptance as AC
    Fy = float(((prm or {}).get("brace_axial") or {}).get("Fy_ksi", 50.0))
    rows = []
    for j, t in enumerate(tags):
        m = run["ebf_braces"][t]
        Pn, KLr = AC.column_Pn(m["section"], m["Lc_in"], Fy=Fy)
        if KLr > 4.71 * math.sqrt(29000.0 / Fy):
            Pn *= 0.85
        from . import sections_db as SDB
        Tn = Fy * SDB.props(m["section"])["A"]
        QG, QUF = N[0][j], N[i][j]
        dc, gov = {}, {}
        for perf, chi in (("CP", 1.0), ("LS", 1.3), ("IO", 1.3)):
            gc = min(EBF_GAMMA_CRITICAL * chi, 1.5)
            # C1-24 (ASCE 41-23 7.5.3.2.3, grounded: plan c1-SNL-001b q52; nlfix-nsp-001 q13/q14): the check is repeated
            # with gamma chi = 1.0 where that gives the larger D/C (the seismic action reducing the gravity action);
            # the D/C is affine in gamma chi, so the two ends bound it
            best = None
            for g_ in sorted({gc, 1.0}):
                Q = g_ * (QUF - QG) + QG                          # + tension
                d_ = (-Q / Pn) if Q < 0 else (Q / Tn)
                if best is None or d_ > best[0]:
                    best = (d_, g_)
            dc[perf], gov[perf] = best
        rows.append(dict(ele=t, section=m["section"], z_in=m["z"], N_kip=QUF, N_gravity_kip=QG, QCL_comp=Pn, QCL_tens=Tn, KLr=KLr, DC=dc,
                         gamma_chi_governing=gov))
    worst = {p: max(r["DC"][p] for r in rows) for p in ("CP", "LS", "IO")}
    return dict(rows=sorted(rows, key=lambda r: -r["DC"]["CP"])[:20], worst_DC=worst, n=len(rows),
                basis="ASCE 41-23 Eq. (7-41), gamma 1.3 (Table 7-8 critical), chi 1.0 CP / 1.3 LS-IO, gamma chi <= 1.5, repeated with gamma chi = 1.0 where more severe (7.5.3.2.3; C1-24); "
                      "Q_CL per AISC 342-22 B2.3b (AISC 360-22 E3 / D2, Fy nominal)")


def level_verdict(acc, perf):
    """True / False / None for one acceptance block against performance level `perf` ("IO"|"LS"|"CP"):
    False when the target was not reached through strength loss, None when not evaluated (including a numerical
    stop before the target, NL-R2-24), else worst D/C <= 1.0."""
    if not acc:
        return None
    st = acc.get("status")
    if st == TARGET_NOT_REACHED:
        return False
    if st == NOT_EVALUATED:
        return None
    from . import acceptance_rounding as AR                         # B29: 2 decimals by default; --acceptance-decimals none = unrounded
    cf = acc.get("column_fc")                                       # B7: AISC 342-22 C3-9/C3-10/C3-11 at delta_t
    if cf and cf.get("perf") == perf:
        from . import column_fc as CFC
        if CFC.fails(cf):
            return False
    brg = acc.get("brace_range")                                    # final 2026-12-11 item B: Table C3.4 range d
    if brg and brg.get("in_verdict") and brg.get("worst") is not None and not AR.dc_ok(brg["worst"]):
        return False
    bc = acc.get("base_connections")                                # RF-32: force-controlled base connections (Eq. 7-41)
    if bc and bc.get("perf") == perf and bc.get("worst") is not None and not AR.dc_ok(bc["worst"]):
        return False
    bc_open = bool(bc and bc.get("perf") == perf and bc.get("open_items"))
    fcb = acc.get("ebf_brace_fc")                                   # NL-R2-22: force-controlled EBF braces
    if fcb and not AR.dc_ok((fcb.get("worst_DC") or {}).get(perf if perf in ("CP", "LS", "IO") else "LS", 0.0)):
        return False
    v = (acc.get("worst_DC") or {}).get(perf)
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    if st is None and not acc.get("groups"):          # package written before the status field: empty = not evaluated
        return None
    ok = bool(AR.dc_ok(v))
    if ok and bc_open:                                # RF-32: an open force-controlled base action is never a pass
        return None
    return ok
