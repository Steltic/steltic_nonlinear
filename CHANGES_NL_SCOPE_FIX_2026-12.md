# NL scope fix, 2026-12 (job nl-method-summary)

## ground

Owner: Steltic Nonlinear · nlfix-ground. Grounding plan: nlfix-ground-001 (Query file manager; out-file
`engineering_rag/queue/out/nlfix-ground-001.json`, PDF check `nlfix-ground-001.pdf_fallback.json`).

### snl collect (B31, B32, B33, B34)

- **B31** The `brace_axial` plan now asks AISC 342-22 Table C3.4 (buckling braces) and AISC 341-22 Table A3.2
  (brace Ry), not Table C3.6 plus an ASCE 41 full-text search. Both ids resolve by exact lookup
  (grounded: plan nlfix-ground-001 q1, q2). QFM note: the converted tension half of Table C3.4 is scrambled;
  a transcriber must read it from the PDF page (pdf 71, printed 39) before quoting tension values.
- **B32** Collect's MOCK path (no model configured) is no longer silent: a warning event, a log line and a
  stderr line say the values are the Ex22 example's. A MOCK run is always written as
  `hinge_params_collected.partial.json` with `verified: false`; it never writes `hinge_params_collected.json`.
  Effect: a hub user without a model connection can no longer open Run analyses through MOCK values.
- **B33** Collect appends a dated "snl collect" section to the job's `retrieval_log.md` instead of
  overwriting it (the agent route keeps its own log there; the 16.1.4 draft still reads both).
- **B34** A returned passage is used only when it is from the requested document, the standard part, and its
  returned table / equation / section id equals the request (read from the server's `id`, `table_id`,
  `eq_id`, `section_id`, else the generic `section`). Refused passages and lookups with no matching passage
  are recorded as `not_found` in `collect_evidence.json` and in the retrieval log. `snl/rag.py` now passes
  those id fields through. (Observed need: an exact lookup for ASCE 41-23 Table 7-4 returns Table 17-4 first.)
- **Agent-transcription input: removed at integration.** The branch added `snl collect --transcription /
  --passages / --print-plan` (an agent's `{value, quote}` file and a QFM out-file in place of the model call and
  the standards server). The user declined B37 and the Collect adapter, so integration removed that input
  (commit "Remove agent-transcription input for snl collect (user declined B37)"). B31-B34 and the B35 Collect
  side stay: they change which ids Collect looks up, how a returned passage is accepted, and what is recorded.
  None of them adds a run-time specification lookup.

### Acceptance rounding (B29)

- New `pushover/acceptance_rounding.py`; flag `--acceptance-decimals N` on `snl run`, `snl report`,
  `pushover run`, `nlrha run/report`, `steltic_ddm run/report` (sets `SNL_ACCEPTANCE_DECIMALS` so it reaches
  every sub-process). Default unset: unrounded, results unchanged bit for bit (drift checks keep the plain
  `demand <= limit` comparison when unrounded).
- With N set, judged half-up at N decimals: pushover `level_verdict` (worst D/C per level, force-controlled
  EBF braces) and its report tag; NLRHA 16.4 suite checks (mean drift / limit, deformation D/C vs CP and vs b,
  force-controlled columns and EBF braces, residual drift / limit); DDM `phi_s.check` (phi_s*lambda_u >= 1,
  including the lower-bound rule). Not applied to the per-record 16.4.1.1 unacceptable-response count.
- Consoles print computed and judged values; the pushover, NLRHA and DDM reports state the setting when used;
  `nlrha_package.json` verdict carries `acceptance_rounding`, `worst_DC_CP`, `worst_DC_valid`; DDM results
  carry `acceptance_rounding` per combination. A practice setting (option, default OFF), not a spec rule.

### Collect extension for the nsp group (B35, Collect side) -- removed at integration

- The branch extended `snl collect` to read the `nsp` keys `C1_site_factor_a.{A..F}` (ASCE 41-23 Eq. 7-30
  where-list) and the `Cm_*` keys (Table 7-4) as a non-gating group (grounded: plan nlfix-ground-001 q3, q4).
  That is a new specification lookup, and the user declined live checking beyond what Collect already did
  (B37). Integration therefore removed the Collect PLAN / FIELDS / validate / evidence extension for `nsp`.
- Kept: the B35 provenance side (area nsp, `params_schema`). Template values in `nsp`, `gravity_for_pushover`,
  `numerics` (post_cap_ratio) and `fema_p695` raise the UNVERIFIED banner. This is offline disclosure, not a
  lookup.
- The QFM PDF check recorded on this branch still holds as a note for the analyst's manual (agent-route)
  retrieval. The where-list prints `a` for A/B, C and D/E/F only (no BC, CD or DE values in Eq. 7-30).
- Effect on results: none. Collect never wrote `nsp` before this scope fix, and it does not write it now.

### Wording (A23, A24)

- README.md (command list and a new "Grounding" paragraph), skills/Skill_SNL_PACKAGED.md (step 2a),
  docs/PRODUCT_DEFAULTS.md (grounding and acceptance defaults): `snl collect`, `--no-collect`,
  `hinge_params_collected.json`, `collect_evidence.json`, `snl revise`, the verified / grounded / unverified
  states, exactly which groups Collect covers, the agent route as the manual equivalent and `--acceptance-decimals`
  (the agent-transcription wording was removed with the input at integration).
- A24: `snl review --max-searches` default documented as 0 (no cap), matching `snl/cli.py`.

## ddm

Grounding: plan `nlfix-ddm-001` (Query file manager, `engineering_rag/queue/out/nlfix-ddm-001.json`). Sources: ASCE 7-22
2.3.1 (q1, pdf 68 / p. 7), 2.3.6 (q2), 12.8.4 / 12.8.4.2.2 (q3x, pdf 186-187 / p. 125), 12.4.3.1 (q4), 12.4.3.2 (q5,
pdf 183 / p. 122), AISC 341-22 F1.4a (q6), AISC 360-22 J10.6 (q7, disclosure only). No specification value enters the
code from these. They decide which combinations are swept.

### Code (Group B)

- **B13, DDM combination set (`steltic_ddm/loads.py`, `cli.py`).** Default changes.
  - Every gravity combination is swept. The old prefix prune dropped 1.2D+1.6R (2.3.1 combination 3a, rain branch).
  - The rho*E cases run with both accidental-torsion signs by default (`--torsion both`). 12.8.4.2.2 item 2 displaces
    the centre of mass each way. `--torsion plus|minus` gives a reduced set, and the report says so. The docstring's
    claim that the sign came from the elastic envelope was not true and has been removed.
  - The capacity-limited cases are never swept, even with `--om0` or `--combos all`: Ecl (12.4.3.2; AISC 341-22
    F2.3/F3.3/F4.3/F5.3) and the OCBF V-beam cases (F1.4a). They carry no lateral pattern, so they used to run as
    gravity-only sweeps and were judged with the gravity phi_s. They are now listed with the reason in the console,
    the report and the `ddm_analysis.combination_set` block. The GMNIA models braces and links explicitly.
- **B14, transfer gate on the analysed model, with equilibrium (`transfer_gate.py`, `model_gmnia.py`,
  `portal_adapter.py`, `cli.py`, `report_ddm.py`).** Default changes.
  - The gate builds `GMNIAModel(elastic=True, as_sweep=True)`: the sweep's rigid end stubs, column bracing, X ties,
    HR gravity geometry, link springs at Ks and panel zones.
  - When those features exist, the plain transfer rebuild is also compared. Both must pass.
  - New equilibrium rows (0.5 %, docs/DDM_AGENT_SCOPE.md 5.6): support reactions equal the applied load for both
    lateral patterns (each non-zero component) and for the gravity of the gate combination. The portal gate gets
    the eave-load row.
  - Gate solves are iterated to equilibrium (Newton, relative unbalance 1e-6, then NormDispIncr 1e-12). A single
    Linear step on Corotational elements left a 0.1 % residual.
  - **Effect:** with the default 0.05 L stubs, a moment frame's analysed model is stiffer than the HR design model.
    On the synthetic one-bay SMF frame the roof displacement ratio is 0.929, so the gate FAILS. The hint names the
    stubs and the remedies. Stubs plus `--panel-zones scissors` give 1.005. **USER DECISION** (see the report to Admin).
- **B21, optional scissors panel zones (`model_gmnia.py`, `cli.py`), default OFF.**
  - Options: `--panel-zones scissors [--pz-material elastic|hysteretic]`. The stiffness is
    `pushover.hinge_models.panel_zone_spec` (K = G tp dc db, a literature idealisation).
  - tp includes the per-joint HR doubler from `capacity_design.panel_zone.by_joint`. A joint without an HR record
    uses the bare web and is disclosed.
  - Disclosed in builder.log, the report and the block. Default results are unchanged.
- **B22, optional deformation cap on lambda_u (`solver.py`, `cli.py`, `report_ddm.py`), default OFF.**
  - Options: `--lambda-cap-drift RATIO`, `--lambda-cap-strain STRAIN`. lambda_u becomes the load factor where the
    cap is first reached, if that is before the peak.
  - `lambda_u_peak` and `lambda_cap` are reported beside it. A reached cap is not a lower bound. Default results are
    unchanged.
- **B27, CFS stud-wall / wall-path packages refused (`cli.py`).** A `calc_package_cfs.json` that is not a portal
  (`kind cfs_portal` / `structure_kind portal*`) stops the run before the ingest with
  `DDM NOT EVALUATED -- ...`, the form `snl` parses. The check is repeated with the executed cfg.
- **B28, engine path (`portal_adapter.py`).** The hard-coded Linux checkout paths are removed. `ensure_engine` raises
  `EngineNotFound` with a clear message when `cfs_frame` is not importable or `STELTIC_ENGINE_DIR` is not a folder.

### Wording (Group A)

- A13: `model_gmnia.py` docstring. The CLI default `--nsub 2 2 4` is the one that runs. The class default (4, 4, 6)
  applies only to direct construction and was left unchanged so existing tests keep their meaning.
- A14: DDM_AGENT_SCOPE hardening b = 0.002 (lines 40, 179, 277).
- A15: solver fallbacks and post-peak stop (lines 197, 228, 248, 424).
- A16: imperfection directions (lines 130, 140, 190, 244).
- A17: notional-load and eigen-mode imperfections marked NOT IMPLEMENTED (lines 193, 223, 244).
- A18: HR-A not implemented; the mechanism class does not change phi_s. HR-SR-W is not selectable from the CLI
  (DDM_AGENT_SCOPE 258; PHI_S_SOURCES).
- A19: the gate loads are those of the first rhoEX/EY t+ combinations, including torsion and the 30 % companion
  (README_ddm, Skill_ddm_PACKAGED, transfer_gate docstrings).
- A20: rigid stubs on every non-secondary, non-link beam, clamp(0.05 L, 3 in, 12 in) (model_gmnia docstring and
  comment, PRODUCT_DEFAULTS rule 9).
- A21: comment on the Steel02 spec path in `sections_fiber.py`: NLRHA physical-theory brace only.
- A22: `examples/Ex22_SMF/README.md`. The DDM outputs predate the stubs, the verdict/termination fields, the analysed
  gate and B13. They were not regenerated.
- Also: the report's Joints line no longer says the X diagonals never share the crossing (NL-R2-28 ties).
  Skill_ddm_PACKAGED B27 wording.

### Found, not fixed (outside the ddm items)

- The legacy two-way gravity (`loads.beam_udl`, used only when the HR static model cannot be built) skips the rigid
  stub elements. On the synthetic frame it applied 26.45 kip instead of 28.75 kip (-8 %). HR packages normally use
  the static-model path, which loads the stubs by position. Reported to Admin.

Tests: `tests/test_scopefix_ddm_combos_cfs.py`, `tests/test_scopefix_ddm_gate_pz_cap.py` (synthetic one-bay frame only).

## model-a

Grounding: plan nlfix-model-a-001 (Query file manager, 2026-12-11; out file `engineering_rag/queue/out/nlfix-model-a-001.json` and retry `-QFMR1`). The citations below give clause ids only; no specification text is reproduced.

- **B2: IMK ultimate rotation (NSP, NLRHA; every IMK spring: beams, columns, column minor axis, FBC ends, EBF link flexure).**
  - (Mod)IMKPeakOriented reads its theta_u argument as a total spring rotation. A single-spring probe shows the strength falling to zero at theta_u, not at theta_y + theta_u.
  - The OpenSees manual pages (q1, q2r1; non-authoritative) do not define it, so the probe is the evidence.
  - The code passed the plastic rotation b; it now passes b + My/K0 (`hinge_models.imk_theta_u`). The spring therefore loses its strength at plastic rotation b, as the monitors read plastic rotation (d - M/K0).
  - Effect: the strength-loss point moves later by about 0.1 theta_y (K0 = 10 x 6EI/L). Before the fix it could cut off the capping point where b was close to a.
  - Test: `tests/test_scopefix_model_a_imk_theta_u.py`.
- **B4: no gravity share at Z-fixed centre-of-mass nodes (NSP; guard in NLRHA).**
  - The NSP spread QG over every diaphragm slave, including the HR centre-of-mass node cmtag(k), which is fixed in Z. That share (QG / n slaves per level) went straight into its support, so column P_G and the P-Delta load were understated.
  - Masters and Z-fixed nodes are now excluded from every gravity distribution (`nlrha/gravity.gravity_excluded_nodes`).
  - New check: the vertical reactions at the real supports must equal the applied gravity within 1%. `column_gravity_axials` raises otherwise; the nonlinear models record the same check in `loads.meta['checks']`.
  - Evidence: `jobs/nl-method-summary/fix/evidence/model-a/B4`.
- **B3: gravity as beam member loads (NSP, NLRHA). On by default; disclosed in both reports.**
  - Each framed bay of the floor plate (nlrha/gravity.py) is applied to its edge beams as element loads, using the two-way 45-degree tributary (`pushover/member_gravity.py`).
  - The loads are mapped onto whatever line elements of the current model lie on each package beam (IMK interior, RBS 7-segment, fibre or FBC sub-elements) and projected on each element's local axes.
  - A zero-increment equilibrium step follows the load steps, because forceBeamColumn element loads are missing from the first-iteration residual.
  - Bay edges without a beam go to their corner nodes. P_G comes from the same loads. Level totals are unchanged.
  - `gravity_for_pushover.distribution` / ch16 `gravity.distribution` / `SNL_GRAVITY_DISTRIBUTION` = `"nodal"` keeps the bay-corner point loads.
  - Not reproduced: one-way decks and modelled infill beams (the HR static-model load path that the DDM uses needs the HR engine inside the NSP/NLRHA). This is disclosed.
  - Test: `tests/test_scopefix_model_a_gravity.py`.
- **B30: NSP gravity combination.**
  - Was QG = 1.1(QD + 0.25 QL), the Eq. 7-1 linear-procedure form, with roof live load included.
  - Now ASCE 41-23 7.2.3 Eq. 7-3 (q3r1, q4; pdf 108, printed 61): nonlinear procedures use one case, QG = QD + QL + QS.
  - QL = 25% of the unreduced live load, roof live load excluded except occupiable roofs (7.2.3.2, q7r1).
  - QS = 15% of the flat roof snow above 45 psf, else permitted zero (7.2.3.3, q7r2).
  - The bounding pair of Eqs. 7-1/7-2 applies to linear procedures only, so there is no second NSP case.
  - Job-configurable in `gravity_for_pushover` (multiplier, live_fraction, roof_live, snow_*, distribution). multiplier 1.1 with roof_live true reproduces the old form.
  - The expression used is printed and reported (`expr_used`). A job file still carrying the old `expr` text gets a note.
  - Effect: about 9-10% less NSP gravity (no 1.1; no roof live).
- **B10: model replay.**
  - `rigidLink` lines are parsed and replayed in the elastic replay and both nonlinear builders (`constraints.apply_rigid_links`).
  - A link whose constrained node is already constrained (diaphragm slave or master, equalDOF slave) becomes a stiff element, reported.
  - Every model command of model_opensees.py that no rebuild replays is reported as an ERROR in the model warnings (`package_reader.unreplayed_errors`); analysis and output commands are ignored.
  - Minor-axis end releases are honoured on the fibre path (a pin oriented on the member's local axes). The IMK path already honoured them through the native release.
  - Test: `tests/test_scopefix_model_a_replay.py`.
- **A12: AISC 358-22 RBS plastic modulus cited as Eq. 5.7-4 (was 5.8-4)** in `pushover/hinge_models.py` and `skills/Skill_SNL_PACKAGED.md`.
