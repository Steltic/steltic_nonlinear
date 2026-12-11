"""acceptance_rounding.py -- the precision acceptance checks are judged at (scope item B29).

The engines judge unrounded by default: a D/C of 1.004 fails a <= 1.0 check, a phi_s*lambda_u of 0.996 fails
>= 1.0. A practice may instead judge at a stated number of decimals (e.g. 2: a computed D/C below 1.005 passes,
1.005 does not). That is a practice choice, not a specification rule, so it is OFF unless asked for:

    --acceptance-decimals N       (pushover run, nlrha run, steltic_ddm run/report, snl run)

The flag sets SNL_ACCEPTANCE_DECIMALS so the value reaches every sub-process `snl run` starts. Rounding is
half-up on the decimal value as printed (1.005 -> 1.01, 0.995 -> 1.00). Where a verdict is printed the
computed and the judged values are printed together (describe()).

Applied to: the pushover level verdict (worst D/C per performance level, force-controlled EBF braces), the
NLRHA 16.4 suite checks (mean drift / limit, deformation-controlled D/C vs CP and vs b, force-controlled
columns and EBF braces, residual drift / limit), and the DDM phi_s*lambda_u >= 1 check. Not applied to the
per-record unacceptable-response classification of ASCE 7-22 16.4.1.1 (a record either exceeds b / 150 % of
the limit or not; that count is unchanged).
"""
from __future__ import annotations

import math
import os
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ENV = "SNL_ACCEPTANCE_DECIMALS"


def decimals(override=None):
    """The number of decimals acceptance is judged at, or None (unrounded, the default)."""
    v = override if override is not None else os.environ.get(ENV, "")
    if v is None or str(v).strip() == "":
        return None
    n = int(v)
    if n < 0 or n > 6:
        raise ValueError("acceptance decimals must be 0-6, got %r" % v)
    return n


def set_decimals(n) -> None:
    """Called by the CLIs: None leaves the environment alone (an outer `snl run` may have set it)."""
    if n is not None:
        os.environ[ENV] = str(decimals(n))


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
            "acceptance judged at %d decimal%s (half-up; --acceptance-decimals %d, a practice setting, not a specification rule)"
            % (n, "" if n == 1 else "s", n))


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
    parser.add_argument("--acceptance-decimals", type=int, default=None, metavar="N",
                        help="judge acceptance checks at N decimals, half-up (e.g. 2: a D/C below 1.005 passes). "
                             "Default: unrounded. A practice setting, disclosed in the reports.")
