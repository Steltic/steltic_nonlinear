# NL scope fix 2026-12

## nlrha

Branch `fix/nl-scope-nlrha` (base 60c97e2). Grounding: plans nlfix-nlrha-001 (ASCE 7-22 16.2.2, 16.2.4, 16.3.4,
16.4, 16.4.1.1, 16.4.2, 16.4.2.1, 16.4.2.2, 16.4.2.3, 11.2 action-class definitions, 12.3.2.1, 12.8.4), nlfix-nlrha-002
(AISC 360-22 E1, D2, F1, H1.1) and nlms-ADM-001 q5 (Table 12.12-1). Spec text is paraphrased only.

Defaults changed (spec-required or modelling corrections, disclosed in every report):

- **B1 force-controlled actions.** Per-group action class (`force_controlled.action_class`: columns, EBF braces,
  `by_section`, `by_group` "SECTION@z"; CLI `--fc-class KEY=CLASS`), phi from the class (Critical = phi of the material
  standard, 0.90 for the AISC 360-22 strengths used; Ordinary 0.90; Noncritical 1.0), `B_mode` 1.0 or "expected"
  (0.9 Rne/Rn). **USER DECISION:** default classes are the previous behaviour (columns Ordinary, EBF braces Critical);
  the 11.2 definitions make a column whose failure would collapse several bays or storeys Critical. phi is 0.90 either
  way for steel, so the class changes results only where an action is classed Noncritical.
  **New default ON (16.4.1.1 item 3):** a record whose own peak demand on a Critical or Ordinary force-controlled action
  exceeds phi B Rn (Eqs. 16.4-1/-2, or 16.4-3/-4 where Exception 2 is used) is counted as an unacceptable response
  (`per_record_unacceptable.apply`, basis "equation"). `apply: false` reports the exceedances without counting them.
  USER DECISION: whether "equation" is the intended per-record basis given the earlier "mean governs" ruling.
- **B16 damping.** Fibre stages: the Rayleigh stiffness term on the nonlinear forceBeamColumn elements is a1 x the
  committed (tangent) stiffness (`damping.fibre_stiffness_term` = committed | initial | none). Earlier builds applied a1 x
  the INITIAL stiffness to every fibre element. ModIMK stages are unchanged (elastic elements a1 x initial stiffness,
  mass term on all nodes). The report wording ("elastic elements + mass") now states what was applied.
- **B18 orientation in the verdict.** A suite that misses 16.2.4 (+-10 %) or the 16.2.3.2 90 % floor cannot be
  ACCEPTABLE: INCOMPLETE (`orientation.in_verdict = false` reproduces earlier builds).
- **B8 accidental torsion (16.3.4).** `torsion.accidental.mode` auto (default): where the package's
  `framework_screen.torsion` declares a Type 1 torsional irregularity the suite runs five mass placements (centre and
  +-5 % of the plan dimension in X and in Y, one at a time); per-placement statistics are reported and the governing
  placement decides. `on` always, `off` never (INCOMPLETE where required). CLI `--accidental-torsion`.
- **B20 gravity system (16.4.2.3).** Columns off the SFRS (no FR beam end and no brace on their column line): AISC 360-22
  H1-1 (phi 0.90, B = 1) with the mean over the acceptable records of the record-peak concurrent compression state.
  Gravity beams: mean storey drift reported as the shear-connection rotation demand; checked only when
  `gravity_system.connection_rotation_capacity_rad` is given (USER DECISION; otherwise an open item).
- **B15 Gate A.** Allowance by Risk Category from the verdict (`unacceptable_allowed`, ch16_params), suite size >= 11,
  incomplete / not-run records are not accepted; the ladder early abort counts genuine non-convergence only, with the
  CLI threshold max(early-abort-nc, allowance + 1).
- **B23 ladder mechanics.** The rung settings (plasticity, member_nseg, fibre_nip, fibre_nf_flange/web) are written into
  each rung's params copy, so they take precedence over the params file (before: only nseg varied in fibre rungs and the
  ModIMK workers ran member_nseg 4). NSP metrics: both directions, Te labelled Te. DDM metrics: minimum lambda_u,
  minimum lambda_G over the gravity runs, minimum product phi_s x lambda_u.
- **B24 Gate B refine.** ModIMK lock: the probe halves the time step at each refine (dt/2, dt/4, ...); fibre lock: the
  next mesh rung. Earlier builds re-ran identical settings for ModIMK.
- **B6 analysis of record.** `snl mesh-converge` writes `ladder_stage.json` in every full-suite rung folder (stage,
  locked, Gate A/B), re-renders its report with the stage banner and writes `<job>/nlrha/analysis_of_record.json`
  (and copies the locked stage's package there when the job has no suite of its own). `snl` compare/four_analyses use
  the locked stage and print the stage and gate results; a single `nlrha run` says it is not mesh-converged.

Options added, default OFF (no change to results):

- **B17** `collapse_drift_stop` (apply false): stop a record at a storey drift and count it unacceptable.
- **B19** `selection.max_records_per_event` / `--max-records-per-event` (null): ranked selection honours the limit.
- **B36** `--ch16 <file>` on nlrha scale/run/report/hazard/criteria, `snl run`, `snl mesh-converge`: a job copy of the
  Chapter 16 rules (must hold every rule); the file, its sha256 and whether it is the repository copy are printed in the
  report, the 16.1.4 document and the package.

Wording: A25 (one-time check of the Chapter 16 rules, RE-VERIFY note closed with plan nlms-ADM-001 q5), A2 (cyclic
deterioration on by default, Lignos regressions, cap 3.0), A3 (Newton only, dt/32, > 12 failures, re-run at dt/2,
`numerics.nlrha_fallback = legacy`), A4 (HHT alpha 0.9 default), A5 (window to 99.5 % Arias + 5 s, trimming only with
`--trim-records`), A6 (tributary bay gravity), A7 (aligned-point drift), A8 (NLRHA up to 6 suites), A9 (`snl run`
makes one run; the 10 % rule only under `snl mesh-converge`).

Tests: `tests/test_scopefix_nlrha_core.py`, `tests/test_scopefix_nlrha_ladder.py`, `tests/test_scopefix_nlrha_report.py`;
`tests/test_nl_r2_16_exception2.py` sets `per_record_unacceptable.apply = false` for its suite-equation cases;
`tests/test_nl_r2_g2.py` expects the 16.3.4 plan in the criteria document.
