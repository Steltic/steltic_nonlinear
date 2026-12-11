"""acceptance_rounding.py -- the precision acceptance checks are judged at (scope item B29).

USER DEFAULT DECISION 2026-12-11 ("Default 2 decimals (Recommended)"): the engines judge at 2 decimals, half-up, by
default -- a computed D/C below 1.005 passes a <= 1.0 check, a phi_s*lambda_u of 0.995 or more passes >= 1.0. This is a
practice setting, not a specification rule, and it is disclosed with every verdict. Unrounded judging (earlier builds:
1.004 fails) stays available explicitly:

    --acceptance-decimals N       (pushover run, nlrha run, steltic_ddm run/report, snl run/report; default 2)
    --acceptance-decimals none    (or --acceptance-unrounded): unrounded

The flag sets SNL_ACCEPTANCE_DECIMALS so the value reaches every sub-process `snl run` starts (an unset variable means
the default, 2; "none" means unrounded). Rounding is half-up on the decimal value as printed (1.005 -> 1.01,
0.995 -> 1.00). Where a verdict is printed the computed and the judged values are printed together (describe()).

Applied to: the pushover level verdict (worst D/C per performance level, force-controlled columns (B7) and EBF
braces), the NLRHA 16.4 suite checks (mean drift / limit, deformation-controlled D/C vs CP and vs b, force-controlled
columns and EBF braces, residual drift / limit, gravity-system columns and connection rotations (B20)), the per-record
16.4.1.1 screens of item 3 (a record's own force-controlled D/C of Critical / Ordinary actions, B1; follow-up
2026-12-11), item 4 (gravity-connection rotation, C1-11) and item 6 (residual drift above 240 ft, C1-12), and the DDM
phi_s*lambda_u >= 1 check. Not applied to the other per-record classifications of ASCE 7-22 16.4.1.1 (non-convergence,
deformation beyond b, peak drift above 150 % of the mean limit): a record either exceeds them or not, unrounded.
"""
from __future__ import annotations

import math
import os
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ENV = "SNL_ACCEPTANCE_DECIMALS"


DEFAULT_DECIMALS = 2                                   # user default decision 2026-12-11
UNROUNDED = ("none", "unrounded", "off", "false", "no")


def decimals(override=None):
    """The number of decimals acceptance is judged at (default 2), or None (unrounded, explicit 'none')."""
    v = override if override is not None else os.environ.get(ENV, "")
    if v is None or str(v).strip() == "":
        return DEFAULT_DECIMALS
    if str(v).strip().lower() in UNROUNDED:
        return None
    n = int(v)
    if n < 0 or n > 6:
        raise ValueError("acceptance decimals must be 0-6, got %r" % v)
    return n


def set_decimals(n) -> None:
    """Called by the CLIs: None leaves the environment alone (an outer `snl run` may have set it); 'none' stores the
    explicit unrounded choice so sub-processes inherit it."""
    if n is not None:
        d = decimals(n)
        os.environ[ENV] = "none" if d is None else str(d)


def _arg(v):
    s = str(v).strip().lower()
    if s in UNROUNDED:
        return "none"
    return int(s)


def judged(v, override=None):
    """The value the check compares: v rounded half-up to the configured decimals, or v unchanged."""
    n = decimals(override)
    if n is None or v is None or not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
        return v
    try:
        return float(Decimal(repr(float(v))).quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return v


def dc_ok(v, limit=1.0, override=None) -> bool:
    """A demand/capacity-type check: judged(v) <= limit."""
    return judged(v, override) <= limit


def ratio_ok(demand, limit, override=None) -> bool:
    """demand <= limit, judged on the ratio demand/limit when rounding is on (drift vs its limit); unrounded it
    is the plain comparison, bit for bit."""
    if decimals(override) is None:
        return demand <= limit
    return judged(demand / limit, override) <= 1.0


def capacity_ok(v, limit=1.0, override=None) -> bool:
    """A capacity-type check (phi_s*lambda_u >= 1): judged(v) >= limit."""
    return judged(v, override) >= limit


def basis(override=None) -> str:
    n = decimals(override)
    return ("acceptance judged unrounded" if n is None else
            "acceptance judged at %d decimal%s (half-up; %s, a practice setting, not a specification rule)"
            % (n, "" if n == 1 else "s", ("default; --acceptance-decimals none for unrounded" if n == DEFAULT_DECIMALS
                                          else "--acceptance-decimals %d" % n)))


def describe(v, override=None, fmt="%.3f") -> str:
    """'1.004' (unrounded) or '1.004 (judged 1.00 at 2 dp)'."""
    if v is None or not isinstance(v, (int, float)):
        return "n/a"
    n = decimals(override)
    if n is None:
        return fmt % v
    return "%s (judged %.*f at %d dp)" % (fmt % v, n, judged(v, override), n)


def record(override=None) -> dict:
    """What the packages store next to their verdicts."""
    return {"decimals": decimals(override), "basis": basis(override)}


def add_argument(parser) -> None:
    parser.add_argument("--acceptance-decimals", type=_arg, default=None, metavar="N|none",
                        help="judge acceptance checks at N decimals, half-up (default 2: a D/C below 1.005 passes); "
                             "'none' = unrounded. A practice setting, disclosed in the reports.")
    parser.add_argument("--acceptance-unrounded", dest="acceptance_decimals", action="store_const", const="none",
                        help="judge acceptance checks unrounded (same as --acceptance-decimals none)")
