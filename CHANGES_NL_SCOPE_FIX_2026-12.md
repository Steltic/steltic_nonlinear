# NL scope fix, December 2026

## nsp

Pushover (ASCE 41-23 NSP) items B7, B8 (NSP part), B11, B12, B25, B26, B35, A10, A11. Grounding: retrieval plans
nlfix-nsp-001 (+ QFMR1 retry, PDF fallback) and nlfix-nsp-002 (+ QFMR1); evidence kept in the job folder, not here.

**B7: force-controlled column check (spec-required, ON by default, in the verdict).** New `pushover/column_fc.py`.
Each push now records the concurrent column end P, major-axis M and minor-axis M at every step (`rec["col_PM"]`).
At δt of each hazard level the AISC 342-22 C3.4a.2.b check is evaluated for every column in compression: C3-9 (mx = my = 1),
C3-10 and C3-11. The strengths are MCx by C3-12/C3-13 with uncapped LTB (Cb = 1) or flange local buckling, Mpcex otherwise,
MCy = Mpcey (C3-5..C3-8), and PCL from Chapter E with FyL. PUF and the force-controlled flexure follow ASCE 41-23 Eq. 7-41,
using γ from Table 7-8 and χ from 7.5.3.2.3. The γχ product is capped at 1.5 (Exception 2) and the check is repeated with
γχ = 1.0, keeping the larger D/C.
Grounding: nlfix-nsp-001 q1b/q12r1/q13/q14/q16, nlfix-nsp-002 q02/q04/q06.
- Both C3-9 values are always printed, with and without the 0.15 out-of-plane permission (C3.4a.2.a.2). The permission
  is option `nsp.column_oop_015_permission` and defaults to off.
- USER DECISION `nsp.column_axial_criticality`: critical (γ 1.3, default) or noncritical (1.0), per ASCE 41-23 7.5.1.2.
- USER DECISION `nsp.knowledge_factor`: κ, default 1.0. ASCE 41-23 Table 6-1 is written for linear procedures, and the
  ASCE 41 clause that AISC 342 cites for κ does not exist.
- USER DECISION: χ for Damage Control / Limited Safety (RC III) is not listed, so 1.3 is used.
- `nsp.column_fc_check`: `verdict` (default) or `informative`. A D/C above 1.0 makes the level NOT ACCEPTABLE.
- Not evaluated (disclosed): columns in net tension, Exception 1 of 7.5.3.2.3, connections.
- The report's open-item sentence ("run the Eq. 7-38 check", which cited the wrong equation) is removed. A per-level
  column table replaces it.

**B8: directions and accidental torsion (spec-required, ON by default).**
- `--dirs` now defaults to X X- Y Y-, because 7.4.3.2.1 requires the forces in both the positive and the negative
  direction (nlfix-nsp-001 q20r1). `pushover()` accepts signed labels. Curves are reported positive in the push sense.
  This doubles NSP run time.
- Accidental torsion, new `pushover/torsion.py`, implements 7.2.4.2.3 item 3(b) (q18r1). Three linear analyses (actual,
  ±5 % eccentricity) give η per level. δt at the centre of mass is multiplied by max(1, η_acc/η_actual), so the target
  is never reduced. `nsp.accidental_torsion = off` is the item 7 exclusion (USER DECISION). The mass-shift method (a) is
  not implemented.
- Multidirectional effects (7.2.6, q19r1), `nsp.multidirectional` auto | on | off. In auto mode the check applies when
  a column belongs to frames in both directions; plan irregularity is not read, so that remains a USER DECISION.
  When the check applies, the forces of the orthogonal pushes at 30 % of their target are added to the column check.
- `snl/compare.py`: the drift figure uses the axis letter for the linear and NLRHA drifts, and the negative pushes get
  their own curve colours.

**B11: halving counter.** The push stops after more than `numerics.push_max_consecutive_halvings` (8) halvings in a row.
The counter resets on each converged step. Runaway guards: 200 halvings in total, or a step below dU0/65536. The total
count, the longest run and the roof displacement at which the pre-fix rule (9th halving in total) would have stopped are
disclosed. Effect: pushes that previously ended at the 9th scattered halving can now continue.

**B12: C1/C2 and spectrum.**
- Eqs. 7-30/7-31 print no lower bound (q23). A floor of 1.0 is available as option `nsp.C1_C2_floor_1` (default off),
  and both values are shown.
- The spectrum now has the T > TL branch (ASCE 7-22 11.4.5.2 Eq. 11.4-5, nlfix-nsp-002 q01). TL comes from the
  executed cfg, else 8 s (the NLRHA default), disclosed as a USER DECISION.
- Site classes BC, CD and DE are not in Eq. 7-30 (q23). They take the a value of the adjacent softer class (USER
  DECISION; can be overridden in `C1_site_factor_a`). An unknown class is an error; previously it silently became 60.

**B25: display-only keys.** `postprocess.validate_nsp_params` runs before any push:
- `load_pattern`, `Ke_at_fraction_of_Vy` (0.6) and `fema_p695.delta_u_at_strength_fraction` (0.8) are fixed. Any
  other value stops the run with an error.
- `push_to_fraction_of_target` is wired into the reached-check and must be at least 1.5.
- `numerics.tail_strategies` is used unless `--tail` is given.
- The report and the package list the settings actually used.
- The key `gravity_for_pushover` is left to the model-a area (B30).

**B26: site class.** The report states the site class and a that were run, not `default_site_class`.

**B35: provenance groups.** `nsp`, `gravity_for_pushover`, `numerics` (value field `post_cap_ratio` only; solver
settings excluded) and `fema_p695` are now provenance-checked groups, so template values raise the UNVERIFIED banner.
The CLI marks nsp, fema_p695 and gravity_for_pushover as used, and numerics on the IMK path.

**A10 / A11.** The `pushover()` docstring now describes the actual stop rule and the δu read-out. The CLI docstring no
longer claims a `run_log.txt` (the console output is the log).

Expected effect on results:
- δt rises by the torsion ratio (≥ 1).
- δt changes only where Te > TL, or for site classes BC, CD, DE.
- The negative pushes may govern.
- The new column check may newly fail levels whose hinges pass.
- B11 may extend pushes that used to stop early.
