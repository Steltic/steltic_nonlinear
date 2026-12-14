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
- **B21, scissors panel zones (`model_gmnia.py`, `cli.py`). Built here as an option, default OFF; since the user default decision of 2026-12-11 (commit 54bf32f, see the defaults section) the CLI default is `--panel-zones scissors` at moment joints (moment frames: 0.05 L stubs + scissors panel zones); the model class default stays rigid.**
  - Options: `--panel-zones scissors [--pz-material elastic|hysteretic]`. The stiffness is
    `pushover.hinge_models.panel_zone_spec` (K = G tp dc db, a literature idealisation).
  - tp includes the per-joint HR doubler from `capacity_design.panel_zone.by_joint`. A joint without an HR record
    uses the bare web and is disclosed.
  - Disclosed in builder.log, the report and the block. `--panel-zones rigid` gives the results of earlier builds.
- **B22, optional deformation cap on lambda_u (`solver.py`, `cli.py`, `report_ddm.py`), default OFF (kept OFF by the user decision "Keep them off", 2026-12-11: no defensible default cap).**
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

## model-b

Owner: Steltic Nonlinear · nlfix-model-b. Grounding plan: nlfix-model-b-001 (Query file manager; out-file
`engineering_rag/queue/out/nlfix-model-b-001.json`, PDF check `nlfix-model-b-001.pdf_fallback.json`).

### B5 per-section material (Fy, Ry) -- NSP, NLRHA, DDM (ON by default: engineering-expected correction)

- New `pushover/material_map.py`. A member's material is resolved in this order: parameter-file
  `material_map.by_tag` (element tag), `material_map.by_section` (label), the grade the HR package records for the
  label in `cfg.py` `materials` (rows that name the label), the package's class rows (wide-flange shapes,
  rectangular / square HSS, round HSS, pipe, built-up box), and last the previous defaults (hinge_params `material`;
  the HSS groups / `sections_db.HSS_MATERIALS`; built-up box `builtup_box.MATERIAL` = A572 Gr. 50, now a fallback
  that is flagged in the model warnings). `material_map.package_defaults: false` ignores the package records.
- Fy comes from the package text (`designed at Fy = ..` wins; several Fy values in one clause are not used) or the
  map entry. No ASTM Fy table is added (not in the corpus). Ry: the entry's `Ry`, else `RY_TABLE` = AISC 341-22
  Table A3.2 by grade and product (shape / HSS / plate) (grounded: plan nlfix-model-b-001 q1; A3.2 rule q2; AISC 342-22
  A5.2a / Table A5.2 q3). Grades not in Table A3.2 (e.g. A572 Gr. 65) get no Ry: the previous default is kept and
  flagged. An entry's Ry that differs from the table is flagged.
- A label the package records with two grades (Ex20: W14X873 A913 Gr. 65 chords and A992 columns) is NOT mapped; the
  conflict is reported so the engineer gives `by_tag`.
- Consumers: `hinge_models.beam_hinge / column_hinge / _hss_column_hinge / column_hinge_minor / brace_spec /
  link_specs` (new optional `tag=`), `panel_zone_props` (column Fy by label), `sections_db.hss_material(section,
  prm=, tag=)`, the fibre builder (W fibre sections and RBS cut sections per Fye; box / HSS per mapped grade), the
  IMK builder and `nonlinear_model.build_brace` (pass the element tag), `nlrha/acceptance._material` and
  `ebf_brace_capacity` (force-controlled capacities per section; rectangular / round HSS columns now take their A500
  values instead of the W-shape `material`), `nlrha/run._column_info` (force-controlled classification per member).
- DDM: `GMNIAModel(material_map=)` and `steltic_ddm run --params <file>` (reads `material_map` only); nominal Fy per
  section in the fibre sections and EBF link springs, Ry not applied (unchanged method). An explicit `--fy` replaces
  only the package's W-shape class record. `snl run` passes `--params` to the DDM step.
- Disclosure: `stats["materials"]` (census) and model-warning lines (sections with a mapped / package grade, conflicts,
  missing Ry, box fallback); DDM: special notes in the model log. An explicit map entry without a `source` raises the
  UNVERIFIED banner (`material_map` group).
- Template `pushover/hinge_params.json`: new `material_map` block (empty, `package_defaults: true`).
- Effect on results: unchanged where the package records A992 W shapes / A500 Gr. C HSS at the usual Fy (the class
  records give the same Fy x Ry). Built-up boxes recorded as A588 (Fy 42 / 46 ksi): Fye 46.2 / 50.6 instead of 55 ksi
  (-16 % / -8 %) -> lower box column M_CE, P_ye, earlier yielding and possibly more force-controlled columns (P_G/P_ye
  up). W braces: Fye = A992 1.1 x 50 = 55 instead of brace_axial's 1.3 x 50 = 65 (-15 % tension yield and Pcre when the
  package records A992 W shapes). A913 Gr. 65 members given by tag: Fye 71.5 instead of 55 (+30 %). NLRHA
  force-controlled capacities: rectangular HSS columns use Ry 1.3 (M_CE and P_ye +18 %), round HSS Fy 46 (-8 %).

### B9 NLRHA physical-theory braces beyond rectangular HSS; gusset springs

- `hinge_models.brace_physical_theory_support / brace_pt_shape / gusset_spring`; `brace_fatigue_params` per shape.
- Rectangular HSS: unchanged (Hsiao et al. 2012 eps0 expression or the supplied eps0).
- Round HSS / pipe (fibre ring matching the tabulated A and I) and W braces (fibre W, web in the frame plane, camber
  and buckling out of plane about the weak axis) are now physical-theory braces when the parameter file supplies
  `brace_axial.physical_theory.round_hss` / `.w_shape` = {eps0 or eps0_expr, m, source}. The literature the code
  cites gives the eps0 expression for rectangular HSS only, so the template has no values for these shapes; without
  them the brace stays a Hysteretic truss and the model warnings say so (no cyclic degradation, no fracture; ASCE 7-22
  16.3.1 requires degradation unless shown not to govern -- grounded: plan nlfix-model-b-001 q7). Built-up box braces
  have no fibre brace. Default results therefore unchanged.
- Gusset out-of-plane rotational springs: `brace_axial.physical_theory.gusset` {mode off|springs, default, by_section,
  by_tag}; per brace `K_rot_kip_in_per_rad`, or `t_in`, `Ww_in` (Whitmore width, AISC 360-22 Commentary J4.4 -- plan
  nlfix-model-b-001 q4, commentary, definition only) and `L_ave_in` -> K = E Ww t^3 / (12 L_ave) (the gusset model of
  Hsiao et al. 2012 as cited by this repository; literature, not a specification clause; OpenSees documentation has
  no gusset-spring page, q6 not found). The spring acts on the pin's local rotation about the in-plane axis (out-of-plane
  buckling rotation); in-plane bending stays released. Default OFF (ends pinned as before) because HR packages do not
  record gusset geometry (checked: examples/Ex18_R3, Ex20 R13-T3d candidate, HR13-T5C calc_package.json).
- `finish_stats` degradation text names braces kept as trusses when the model mixes both forms.
- Template: `physical_theory.round_hss`, `.w_shape`, `.gusset` blocks (null values, mode off).
- Effect on results: none by default. With supplied round / W fatigue parameters those braces buckle, degrade
  cyclically and can fracture in the NLRHA (larger drifts, possible unacceptable responses, brace fracture events).
  With gusset springs on, buckling loads rise (end restraint) and post-buckling hinging moves toward the gussets.

### A1 NSP default model wording

- `skills/Skill_SNL_PACKAGED.md`, `skills/Skill_pushover_analyst_PACKAGED.md`, `docs/README_pushover.md`: the NSP
  default is fibre (4 forceBeamColumn per member, Lobatto 5, Steel01 at Ry Fy per member, b = 0.01); `--plasticity
  imk` gives IMKPeakOriented strong-axis springs with independent minor-axis springs on columns; Lambda acts only on
  load reversals. B9 wording: `docs/README_nlrha.md` limitations line, `skills/Skill_nonlinear_dynamic_PACKAGED.md`
  facts line. B5: `docs/README_pushover.md` component-parameter section.

### Tests

- `tests/test_scopefix_model_b_material.py` (B5), `tests/test_scopefix_model_b_braces.py` (B9).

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

## integration

Merged in order: ground, ddm, model-a, model-b, nsp, nlrha (fix/nl-scope-integration). User decision: B37 declined, so
the agent-transcription input for `snl collect` and the B35 Collect extension for the nsp group were removed (see the
ground section); no live or run-time specification checking was added.

Follow-ups after the merges:

- **F1 (snl collect).** A template group copied unchanged into a collected file (nsp, gravity_for_pushover, numerics,
  fema_p695, the nl-elements groups) is marked TEMPLATE. It no longer takes the collected file's top-level source, so
  its repository values raise the UNVERIFIED banner when a run uses them.
- **F2 (NSP gravity).** The report prints the expression actually applied (`gravity_for_pushover.expr_used`; already
  so after the model-a merge). `distribution` (a switch) and `expr_used` (a run record) are not specification values
  and are no longer listed as unverified values.
- **F3 (NLRHA provenance).** Any build that makes IMK backbones (member springs, FBC ends, EBF link flexure) marks
  `numerics` used, so a template `post_cap_ratio` is named in the banner. The NSP and the NLRHA share
  `nonlinear_model.mark_imk_numerics`.
- **F4 (member subdivisions).** One precedence for `plasticity` and `member_nseg`: argument > CLI / env
  (SNL_PLASTICITY, SNL_MEMBER_NSEG) > parameter file `numerics` > default.
  - Before: `member_nseg` read the parameter file before the env. So with `snl run` NLRHA (`--plasticity imk
    --member-nseg 1`) and the template (or any job file carrying `numerics.member_nseg = 4`), the record workers,
    which reload the parameter file, built nseg 4. The main process (modes, period range, census) used 1, and the
    report's census came from the workers and showed 4. A job file without `numerics.member_nseg` gave 1.
  - The mesh-convergence rungs were already fixed by B23 (rung settings written into a temporary parameter file).
  - `build_nonlinear` no longer writes its resolved settings back to os.environ (setdefault). That turned one build's
    default into an override for every later build in the process.
  - Each build records `plasticity_source` and `member_nseg_source`. The NLRHA report states the element form and
    the member subdivisions the records ran, with their sources.
- **F5 (DDM legacy gravity).** The legacy two-way tributary path (used only without the HR static-model geometry)
  now loads the rigid end stubs. Every element takes the width at its true mid-point along the member.
  - Before, with 5 % end offsets, a beam lost the stub lengths' share (-8.0 % on the test frame).
  - Models without stubs are unchanged.
- **F6 (skill).** The pushover skill no longer says braces are elastic and FLAGGED. It now states the Table C3.4
  buckling braces, the Table C3.3 BRBs and the rigid-by-default panel zones. The SNL skill's open items name the
  default literature Lambda expressions instead of "Lambda = 0".
- **F7 (material map in the NLRHA).** The column proxy strengths (used only to pick the concurrent force instants)
  use the member's own Fye (B5). The 16.1.4 criteria document's material row lists the per-member materials where
  the map or the HR package records them.
- **F8 (L2 FBC path).** Minor-axis end releases of the package are honoured: a local-axis pin at the joint, as B10
  does on the fibre path.
- **F9.** Docstring only (`pushover/performance.py`): the nonstructural letters of Table 2-5 (RC I/II BSE-1N 3-B,
  RC IV BSE-2N 3-D; retrieval plan nlfix-ground-001).
- **F10.** `docs/ex22_four_analyses.html`: AISC 358-22 Eq. 5.7-4 (was 5.8-4). The example outputs were not
  regenerated.
- **F11.** Every field `snl collect` writes is a key the engine reads, either literally or as a row value in
  `params_schema.row_value`'s suffix form. No mismatch was found; a test now holds it.
- **B5 x B21 (DDM panel zones).** The optional scissors springs take the column's mapped nominal Fy, as the NSP panel
  zones do.
- **B20 x B29 (NLRHA gravity system).** Gravity-system columns and connection rotations are judged on the acceptance
  basis (`--acceptance-decimals`; default unrounded, as before).
- **Test isolation.** `tests/test_pushover.py::test_panel_zones_scissors_push_plausible` builds its K = 1e14 twin as
  IMK, like the model it is compared with. An earlier test left SNL_PLASTICITY=fibre in the environment.
  - Model-a's gravity changes moved Ex22's T1 from 0.97479 s to 0.98347 s (IMK) and from 0.97383 s to 0.97296 s
    (fibre).

Tests: `tests/test_scopefix_integrate_followups.py`.

## C1 items

Branch `fix/nl-scope-c1` (base 18dbd26, the integration commit before F1-F11). Implementer: Steltic Nonlinear ·
nlfix-c1. Item definitions: job nl-method-summary `c1/C1_proposed_repo_fixes.md` and `c1/C1_constants_check.md`.
Grounding: plans c1-SNL-001a / c1-SNL-001b (and their retries), the c1-check grounding closure (plans c1-SNL-002x), and
earlier plans named per item. Spec text is paraphrased only. C1-20 is done by the integrator in F9.

- **C1-11 (ASCE 7-22 16.4.1.1 item 4; grounded: plan c1-SNL-001a q14).** Default ON. The per-record unacceptable-response
  screen now counts a record whose gravity-beam shear-connection rotation (the record's peak storey drift of the
  storey below the beam level, the B20 measure) exceeds `gravity_system.connection_rotation_capacity_rad`. With no
  capacity supplied (the B20 USER DECISION, repository default null) item 4 is reported NOT EVALUATED and counts
  nothing; `unacceptable_response.item4_gravity_connections.apply = false` switches the count off (disclosed). Effect:
  none at the defaults; with a capacity supplied it can only add unacceptable records.
- **C1-12 (16.4.1.1 item 6; grounded: plan c1-SNL-001a q14).** Default ON. For h_n > 240 ft a record whose residual
  drift in any storey exceeds 0.015 h_sx is an unacceptable response (`unacceptable_response.residual_drift_item6`:
  height_ft 240, limit 0.015). This is separate from the 16.4.1.3 suite-mean residual check (0.01 h_sx), which is
  unchanged. Effect: buildings over 240 ft only; can only add unacceptable records. The verdict records both items
  (`verdict.unacceptable_item4` / `unacceptable_item6`) and the NLRHA report prints them.
- **C1-13 (ASCE 7-22 16.2.4 near-fault orientation; grounded: plans nlfix-nlrha-001 q11, c1-SNL-001a q08; 11.4.1
  definition c1-SNL-002a q14).** Default ON. The tool does not rotate pairs to fault-normal / fault-parallel. Where the
  package's site hazard (`nlrha hazard`, near-fault screen) says the site is near-fault, `gm_scaling.json` records
  `near_fault` and the suite check "16.2.4 near-fault rotation NOT applied" makes the verdict INCOMPLETE
  (`orientation.near_fault_rotation.on_near_fault` = "incomplete", default; "stop" stops the run before analysis).
  Effect: verdict wording only, located near-fault sites only; none for the unlocated example buildings.
- **C1-14 (ASCE 7-22 16.3.2 names L; grounded: plan c1-SNL-001a q09).** Default changed (the clause names L). The
  NLRHA gravity no longer applies 0.5 x 0.40 of the ordinary roof live load Lr; occupiable roofs (cfg
  `occupied_roof_levels`) are L at their `Lr_by_level` / Lr value (80 % factor above 100 psf). Option
  `gravity.include_roof_live = true` reproduces earlier builds (disclosed in `split.basis.roof_live_in_L`). Effect:
  slightly less roof gravity (about 0.2 x 20 psf = 4 psf on roof bays): marginally less P-Delta and column compression,
  slightly more net tension in Eq. 16.4-2; the 16.3.2 no-live exception ratio falls slightly.
- **C1-15 (D / QD = dead load; grounded: plans c1-SNL-001a q09, c1-SNL-001b q26).** Default changed, both NLRHA and
  NSP. D (16.3.2) and QD (ASCE 41-23 7.2.3.1) are the recorded seismic weight less the HR seismic-weight-only
  partition allowance (cfg `seismic_mass_only`, psf x the framed level area). Lumped equipment (`seismic_weight_kip`)
  is kept as dead load (stated). Storage-live and >45 psf snow shares of the seismic weight are not removed and are
  listed as open items ("seismic weight used as D" for those shares). Options: `gravity.dead_load_basis` (ch16) and
  `gravity_for_pushover.dead_load_basis` (hinge params) = "seismic_weight" restore earlier builds. Seismic mass is
  unchanged. Effect: only where cfg carries `seismic_mass_only` (typically 10 psf): less gravity in both analyses,
  slightly less P-Delta and column compression, net tension (16.4-2) slightly more critical. Note for integration: F2
  edits `gravity_expression`; its "QD = recorded seismic weight" wording should defer to the C1-15 basis appended in
  `gravity_loads`. Existing job copies of `ch16_params.json` must add the new gravity keys.
- Tests: `tests/test_scopefix_c1_gravity.py`; `tests/test_nlrha_fixes.py` and `tests/test_nl_r2_06_roof_levels.py`
  keep their Lr-included sums through `include_roof_live = true` and also check the new default.
- **C1-18 (ASCE 7-22 16.1.2 record; grounded: plan c1-SNL-001a q25).** Documentation. `ch16_params.json`
  `linear_analysis.further_relief` and a new row of section 7 of the 16.1.4 criteria document record that for RC I-III
  the 12.12.5 limits are relieved too, that deformation-sensitive nonstructural components are designed for two thirds
  of the mean NLRHA drifts where these exceed 150 % of the 12.12.1 limits, and that A_x may be 1.0 where accidental
  torsion is modelled. Effect: none on results.
- **C1-25 (16.2.2 open item in the verdict).** Wording. The NLRHA verdict table carries a "Ground-motion selection
  (16.2.2)" row: with a generic record set and no site disaggregation it reads OPEN ITEM (tectonic regime, magnitudes
  and distances not checked); with `nlrha hazard` it states the disaggregation ranking. Reported, not judged. Effect:
  none on results.
- **C1-19 (ASCE 7-22 / ASCE 41-23 Eq. 7-34 alpha_P-Delta; grounded: plan c1-SNL-001b q42).** Default changed
  (modelling correction, disclosed). alpha_P-Delta = minus the LARGEST storey stability coefficient at the elastic step
  (theta_j = P_j Delta_j / (V_j h_j): NSP gravity at and above the storey, pattern storey shear, storey drift), not the
  first storey's. `nsp.alpha_pdelta_storey = "first"` restores earlier builds; other values are rejected (B25). The NSP
  table prints alpha_P-Delta, its storey and basis, alpha_2, lambda and alpha_e. Effect: alpha_P-Delta can only become
  more negative, so mu_max can only fall and NSP permission (7.3.2.1 item 1) becomes harder; delta_t is unchanged.
  Small for regular frames; larger for soft or flexible upper storeys (Ex20 most exposed).
- **C1-21 (ASCE 41-23 Table 2-5 nonstructural levels; grounded: plan c1-SNL-001b q48).** Wording. The pushover report
  (component acceptance section) and README state that only the structural BPON levels are evaluated; the BPON
  nonstructural levels (deemed met at BSE-2N through the ASCE 7 provisions for new nonstructural components) are
  outside the tool. Effect: none on results.
- **C1-22 (Damage Control rule; grounded: plan c1-SNL-001b q49 Table 2-1, q51 Section 7.5.3.2.2).** USER DECISION,
  option. `nsp.dc_rule` = "lower_of_both" (default, earlier builds: lower of half-way IO-LS and the a point) or
  "a_point" (the a point alone, the nonlinear-procedure clause; half-way IO-LS where a backbone has no a point, e.g.
  braces). Validated (B25), recorded in each acceptance block (`dc_rule`) and stated in the report for RC III. The
  module docstring (C1-20) is the integrator's F9 and is not edited here. Effect: none at the default; "a_point" is
  less conservative where a > (IO+LS)/2. RC III only (none of HR13 / Ex20 / Ex24).
- **C1-24 (ASCE 41-23 7.5.3.2.3 lower gamma-chi; grounded: plans c1-SNL-001b q52, nlfix-nsp-001 q13/q14).** Default
  ON (spec requirement). Reduced to the NSP EBF-brace check (`ebf_brace_fc_nsp`): the Eq. 7-41 check is repeated with
  gamma chi = 1.0 and the larger D/C kept (`gamma_chi_governing` per performance level). The column half was already
  in `pushover/column_fc.py` on this base (check repeated with gamma chi = 1.0, larger D/C kept); since the D/C is
  affine in gamma chi, the two ends bound it. Effect: EBF braces only; D/C can only rise, where the seismic action
  reduces the brace's gravity force.
- **C1-14 / C1-15 follow-up (Admin ruling).** `gravity_expression` now states the C1-15 QD basis itself (QD = dead
  load of the level ...), instead of "recorded seismic weight". The B36 loader stays strict; its error now lists the
  missing rule keys by name and says to copy them from `nlrha/ch16_params.json` (B36 is new in this PR, so no job copy
  predates the C1 keys).
- **C1-10 (two spectrum routes; user decision 2026-12-11: "steltic needs to have both routes"; grounded: plans
  c1-SNL-002a q09-q17 via the c1-check closure, nlfix-c1-001 q1-q3).** New module `nlrha/spectrum_route.py`.
  - Multi-period route, DEFAULT whenever multi-period values are available (ASCE 7-22 11.4.5 / 11.4.5.1 / 11.4.6 /
    16.2.1.1; ASCE 41-23 2.3.2 / 2.3.2.1): the 22 USGS MCE_R ordinates + T_L from a job file (`--spectrum-file`), a
    site (`--lat/--lon` + `--site-class`, the existing USGS design-maps call) or the package's `site_hazard.json`.
    Linear interpolation in T and Sa; above 10 s Sa(10) 10/T to T_L and Sa(10) 10 T_L/T^2 beyond, as printed (with
    T_L <= 10 s a step down just past 10 s, flagged in the route notes). NLRHA Method 1 target = the MCE_R ordinates
    (1.5 x 2/3). NSP: BSE-2N = the MCE_R ordinates, BSE-1N = 2/3 of them (ASCE 41 has no 2/3 factor; 2.3.1.1 /
    2.3.1.2); the higher-mode check uses the same spectrum; S_XS / S_X1 by ASCE 7-22 21.4 (2.3.2.1 sends them there).
  - Lambda of Eq. 7-34 on the multi-period route: S_X1 at BSE-2N by 21.4; window 1-2 s (v_s > 1,450 ft/s) or 1-5 s;
    where v_s is not known (job file without vs30) the 1-5 s window is taken -- the larger S_X1, conservative reading,
    accepted by Admin, USER DECISION listed. Lambda values per the PDF reading of Eq. 7-34 (QFM repairs-log entry 153;
    corpus defect not repaired).
  - Two-period route (fallback, 11.4.5 Exception 2 / ASCE 41-23 2.3.2.2): only where no multi-period values exist
    (e.g. every unlocated exYY job); the reason is recorded and printed. A site that is given but cannot be fetched
    STOPS the run (pushover, nlrha, snl); `--allow-two-period-fallback` proceeds on two-period with the failure
    disclosed in bold. `nlrha --target code` / `pushover --two-period` / `snl --target code` force two-period as an
    explicit, disclosed choice.
  - Recorded: `gm_scaling.json` and `nlrha_package.json` (`ground_motions.spectrum_route`), `pushover_package.json`
    (`spectrum_route`; per level `spectrum_route`, `SXS_SX1_basis`, `lambda_basis`), `snl_summary.json`
    (`spectrum_route`) and printed in the NLRHA report (section 2 row, section 3 note with the ordinates), the NSP
    report (site item with the ordinates; NSP-table rows), the 16.1.4 criteria document (section 4) and
    `four_analyses.html` disclosures (with a warning when the NSP and NLRHA routes differ). `snl run --lat/--lon`
    fetches once and writes `<job>/spectrum_multi_period.json`, passed to both analyses.
  - DEFAULT CHANGES: `--target` default `code` -> `auto`: a located job that already has `nlrha/site_hazard.json`
    now scales to the multi-period target, and its NSP uses it too. The existing `--target mcer` path now interpolates
    linearly with the long-period rule instead of log-log and flat beyond the last ordinate: on a sample spectrum the
    target moves by -0.5 % to +6 % between ordinates (higher on the descending branch -> scale factors up by a few
    percent), and is lower beyond 10 s (0.73 / 0.56 / 0.36 of the old flat value at 10.5 / 12 / 15 s, T_L 8 s) --
    relevant only where 1.2 x 2 T_max exceeds 10 s. The conditional-spectrum path (`--target cs`, Method 2) is unchanged.
  - Effect for HR13 / Ex20 / Ex24 and every exYY job: none (no site, two-period under Exception 2, now stated). The
    USGS call stays a data call; no run-time specification retrieval was added (B37). Tests mock the fetch.
  - Tests: `tests/test_scopefix_c1_spectrum.py` (interpolation and long-period rule, 21.4, route priority,
    Exception 2 disclosure, fetch failure stops / warns with the flag, NLRHA scale factors and NSP Sa / delta_t differ
    by route, BSE-1N = 2/3 BSE-2N, snl fetches once).
- **C1-16 (Table 12.12-1 row behind the 16.4.1.2 drift limit; grounded: plan c1-SNL-001a q17, c1-SNL-002a q03/q04
  via the c1-check closure).** `acceptance.drift_table_row`: default unchanged -- the 'all other structures' row
  (16.4.1.2 sends every system in scope there). New opt-in `ch16 transient_drift.table_12_12_1_row =
  "four_story_partitions"` (USER DECISION) takes the row for structures of four stories or less whose interior walls,
  partitions, ceilings and exterior walls are designed for the story drifts (0.025 / 0.020 / 0.015 h_sx, RC I-II / III
  / IV), applied only where the model has <= 4 stories (otherwise the default row with a note); the row and its
  condition are printed in the drift-figure caption and the criteria document. The 12.12.1.1 rho division is NOT
  added: user decision 2026-12-11, "Don't add" -- it is a Chapter 12 design-drift rule that 16.4.1.2 does not cite;
  the limit stays 2 x Table 12.12-1 with no option (`limits.rho_division_12_12_1_1 = false` recorded). Effect: none by
  default. Test: `tests/test_scopefix_c1_drift.py`.
- **C1-17 (tall-building floor; grounded: plan c1-SNL-002a q08, QFM original-PDF check; commentary C16.4.1.2).** No
  value change. User decision 2026-12-11: "Keep 0.03 hsx (Recommended)". The floor stays 0.03 h_sx and no hn setting is
  added. Paraphrased explanation in `acceptance.drift_limits`, `ch16 transient_drift.tall_floor_note`, the NLRHA
  drift-figure caption and the criteria document: the standard prints the floor as 0.03 hn, the commentary describes it
  as 0.03 h_sx, no errata is available locally; the h_sx reading is the conservative one and the two coincide below
  hn of about 240 ft (Ex20 161 ft, Ex24 132 ft unaffected). Open item for the user: check the online ASCE 7-22 errata.
- **C1-23 (column action classes; grounded: plan c1-SNL-002a q01, q02 -- AISC 341-22 Tables A-1.7.1 / A-1.7.2,
  PDF-checked row by row; Appendix 1 table titles pdf 231-233).** `ch16 force_controlled.action_class.columns` default
  `ordinary` -> `critical` (and the code fallback): column axial force is force-controlled and Critical at any
  P_G/P_ye, column flexure Critical where P_G/P_ye > 0.6 (the only case the tool checks column flexure as
  force-controlled). User decision 2026-12-11: "Use SCBF by analogy (Recommended)" -- OCBF, OMF and IMF take the Table
  A-1.7.2 (SCBF) rows, labelled "applied by analogy (no AISC 341 App. 1 table for this system)"
  (`acceptance.fc_class_basis`, recorded as `verdict.fc_action_classes.table_basis` and printed with the action
  classes). Effect: none numerically (phi 0.90 for Critical and Ordinary; 16.4.1.1 item 3 counts both); labels change
  from "ordinary" to "critical". A job copy that sets columns = ordinary keeps it (engineer's designation). The NSP
  already treats column axial force as Critical (`nsp.column_axial_criticality`). Tests: `test_scopefix_c1_drift.py`
  (C1-23 test); `test_scopefix_nlrha_core` / `test_scopefix_nlrha_report` updated for the new default label.

## User default decisions 2026-12-11

Decisions the user made through Admin on 2026-12-11. Each one is its own commit. The user's choice is quoted.

- **(a) B29 acceptance rounding. User's choice: "Default 2 decimals (Recommended)".**
  - Acceptance checks are judged at 2 decimals, half-up, by default (`acceptance_rounding.DEFAULT_DECIMALS = 2`): a
    D/C below 1.005 passes, and a φsλu of 0.995 or more passes.
  - Applies to:
    - the NSP level verdict, including the B7 force-controlled columns and the EBF braces;
    - the NLRHA 16.4 suite checks, including force-controlled actions and the B20 gravity-system columns and
      connection rotations;
    - the DDM φsλu ≥ 1 check.
  - Unrounded judging remains available explicitly: `--acceptance-decimals none` or `--acceptance-unrounded`.
    Sub-processes inherit it through SNL_ACCEPTANCE_DECIMALS=none.
  - Every verdict prints the basis together with the computed and judged values.
  - The 16.4.1.1 per-record classification is not rounded.
  - Effect: checks between 1.000 and 1.005 (and φsλu from 0.995 to 1.000) now pass. Nothing else changes, and run
    time is unchanged.
- **(b) B1 NLRHA per-record force-controlled counting. User's choice: "ON, alongside mean check (Recommended)".**
  - The default stays ON (`force_controlled.per_record_unacceptable.apply = true`, 16.4.1.1 item 3): a single
    record's force-controlled exceedance is an unacceptable response. RC I/II allows 1 of 11.
  - The 16.4.2.1 suite-mean check still governs element acceptance.
  - The report's verdict table now shows the two as separate rows: "Force-controlled actions — per record (16.4.1.1
    item 3 ...)", which lists the records, and "Force-controlled columns — suite mean (16.4.2.1; governs element
    acceptance)". Before this change the per-record figure was a footnote under the unacceptable-response count.
  - The ch16_params note records the decision.
  - Effect: none beyond the merged B1 behaviour (default unchanged). Run time unchanged.
- **(c) B14 DDM transfer gate for moment frames. User's choice: "Stubs + scissors panel zones (Recommended)".**
  - `steltic_ddm run` now defaults to `--panel-zones scissors`, with elastic springs K = G tp dc db and the HR
    doublers. The 0.05 L rigid end stubs stay on, and the gate tolerance stays at 5 %.
  - Springs are built only at moment-connected joints. Braced frames with pinned beams and CFS portals are
    unaffected.
  - `--panel-zones rigid` restores the earlier joints. The class default of GMNIAModel (direct construction) is
    unchanged.
  - On the synthetic one-bay SMF frame, stubs alone fail the gate (ratio 0.929) and the default combination passes
    (1.005); there is a test.
  - Effect on results:
    - Moment frames have more lateral flexibility, which moves the analysed model back towards the design model.
      λu under lateral combinations falls slightly; gravity combinations are barely affected.
    - Moment-frame packages that failed the gate with stubs alone now pass.
  - Run time: one zeroLength spring per moment joint plane, a few per cent.
- **(d) "Turn all on by default", B9 part.**
  - Gusset springs: `brace_axial.physical_theory.gusset.mode` now defaults to `springs`. The springs are built
    wherever the parameter file gives gusset geometry or K. No value is assumed.
    - HR packages do not record gusset geometry, so the ends stay pinned by default.
    - The model warnings say so once per section; the note was previously repeated for every brace.
  - Round HSS and W physical-theory braces: not changed, because there is no defensible default. The literature this
    repository cites (Hsiao et al. 2012) gives eps0 for rectangular HSS only, and the model-b branch supplies no
    values. They become physical-theory braces whenever `round_hss` / `w_shape` eps0 (or eps0_expr), m and a source
    are supplied; otherwise they remain Hysteretic trusses, which is disclosed.
  - Effect: none for HR packages as delivered. Where geometry is supplied, buckling loads rise (end restraint) and
    post-buckling hinging moves toward the gussets.
  - Run time: one extra zeroLength material per pinned end where the springs are used; negligible.
- **(d) "Turn all on by default", B19 / B17 / B22 / B21 part.** The thresholds were checked with plan
  nlfix-defaults-001 (Query file manager; evidence in the job folder).
  - **B19, records per event: ON with 4.**
    - The standard's 16.2.2 sets no limit. ASCE 7-22 Commentary C16.2.2 (pdf 841, printed 780; non-mandatory)
      considers a limit of three or four motions per event reasonable for most cases, and 4 (the upper value) is
      the default.
    - `--max-records-per-event 0` or `selection.max_records_per_event = null` removes the limit.
    - `snl run` now forwards an explicit 0; before, 0 was dropped as falsy.
    - Effect: none on the shipped P-695 far-field set (at most 2 pairs per event). With a project library that has
      many records from one event, the ranking skips to the next record, so selection and scale factors can change.
    - Run time: unchanged.
  - **B17, collapse-drift stop: NOT turned on, because there is no defensible default.**
    - Neither the standard nor the commentary gives a fixed collapse drift ratio (q3/q4). 16.4.1.1 only states the
      relative rules: non-convergence, peak drift above 150 % of the permissible mean, and residual drift above
      0.015 hsx over 240 ft.
    - Any value would be invented. The option stays available with an engineer-supplied drift.
  - **B22, DDM λu deformation cap: NOT turned on, because there is no defensible default.**
    - AISC 360-22 App. 1 1.3.2 / 1.3.3 and the commentary give no numeric strain or drift cap (q5/q6). The commentary
      takes the strength at the peak of the load-deflection curve.
    - The option stays available with an engineer-supplied cap.
  - **B21, DDM panel zones: ON** through (c).

- **User decision on the three items left off, 2026-12-11: "Keep them off".** B17 (the collapse-drift stop), B22 (the DDM lambda_u caps) and the round-HSS / W physical-theory braces stay OFF by default. Each switches on only when an engineer supplies a value and its source. For these three items this replaces the earlier "Turn all on by default". No code change was needed.

## Follow-up 2026-12-11

Branch `fix/nl-scope-followup` from main 3f35ae4. Wording, documentation and one acceptance-precision change. No new
specification retrieval (B37); clause ids and paraphrase only.

### Per-record force-controlled screen judged at the B29 precision (B1, C1-11 / C1-12 basis)
- `nlrha/acceptance.py` `_per_record_fc_flags`: a record's own force-controlled D/C (Critical / Ordinary columns and
  EBF braces, ASCE 7-22 16.4.1.1 item 3) now counts as an exceedance when it fails `acceptance_rounding.dc_ok`, the B29
  helper, instead of `D/C > 1.0` unrounded. This follows the user's standing rule (judge at 2 decimals; 1.001 passes)
  and the default decision "Default 2 decimals (Recommended)", which covers every check that uses the B29 helper.
  - Default: 2 decimals, half-up (a D/C below 1.005 is not counted). `--acceptance-decimals none` (or
    `--acceptance-unrounded`) judges it unrounded, as before.
  - The flag text prints the computed and the judged value (`AR.describe`).
  - Items 4 and 6 (C1-11 / C1-12) already used the helper. Non-convergence, deformation beyond b and peak drift above
    150 % of the mean limit stay unrounded classifications; the `acceptance_rounding` docstring now says so.
  - Effect: a record whose worst Critical / Ordinary D/C lies in (1.000, 1.005) is no longer an unacceptable response
    at the default. That can lower the unacceptable count by one per such record and so change the 16.4 statistic
    (mean instead of 120 % of the median). Results judged unrounded are unchanged.
  - Test: `tests/test_scopefix_followup_fc_rounding.py` (D/C 1.003 not counted at 2 dp, counted unrounded; 1.005 counted
    at 2 dp; noncritical never counted).

### Specification wording paraphrased (no verbatim passages)
Verbatim specification sentences in docstrings, comments, docs, the template and test fixtures were replaced by
paraphrases with the clause ids (meaning kept):
- `pushover/performance.py` docstring: ASCE 41-23 Table 2-1 (Damage Control halfway IO-LS; Limited Safety halfway
  LS-CP) and 7.5.3.2.2 (Damage Control = the a point for nonlinear procedures; Limited Safety = the LS / CP average);
  the tool takes the lower Damage Control reading by default (`nsp.dc_rule`, C1-22).
- `pushover/postprocess.py`: ASCE 41-23 7.3.2.1 item 2 (higher-mode check) and 7.4.3.3.1 (deformations at delta_t).
- `pushover/hinge_models.py`: AISC 342-22 C3.4a.2.a.1 (minor-axis Mpcey) and the C2.3a.1 reference.
- `pushover/params_schema.py` and `pushover/hinge_params.json` (`_README` text only): AISC 342-22 Tables C2.2 / C3.6
  line 3 (interpolation, lowest value). In the template, also: the 16.3.1 basis text, the AISC 342-22 Commentary C3
  brace sentence and the damaged-cell fragment. No value, key or `verified` flag changed (checked: same JSON
  structure, numbers and flags).
- `nlrha/drift.py`: ASCE 7-22 16.4.1.2 (drift at vertically aligned points along the edges).
- `nlrha/model.py`: ASCE 7-22 16.3.1 (degradation in the hysteretic models).
- `nlrha/brace_fracture.py`: AISC 341-22 Appendix 1, 1.5.4(d) (brace fracture or the C3 deformation limit).
- `nlrha/acceptance.py` (two docstrings), `tests/test_nl_r2_30_fc_flexure.py` and `CHANGES_REVIEW_FIXES_2026-10.md`:
  AISC 342-22 C3.4a.2b (C3-9 / C3-10 / C3-11 with m = 1 for deformation-controlled flexure in compression).
- `tests/test_review.py` and `tests/test_revise.py`: the fake retrieval passages are labelled paraphrases. The
  assertions are unchanged.
- Kept, not specification text: the literature quotation in `docs/PHI_S_SOURCES.md` (an open-access paper), the
  condensed rule summaries in `nlrha/ch16_params.json` and the generated example packages, and the short table-row
  labels of AISC 342-22 ("Highly ductile", "Non-moderately ductile").

### Documents aligned with the code
- `docs/README_nlrha.md` (Limitations):
  - The 16.3.2 no-live case runs automatically when the exception does not apply (`--no-live-case auto`).
  - Accidental torsion is five mass placements under `--accidental-torsion auto` (B8).
  - The force-controlled capacity basis is the member's mapped nominal Fy (B5), with the design's per-axis Lc
    (NL-R2-25), else K = 1, phi by class and B = 1.0 or expected (B1).
  - The gusset springs default is the template `springs`, built only where geometry is given (B9).
- `skills/Skill_nonlinear_dynamic_PACKAGED.md`:
  - The gusset-spring default.
  - The two spectrum routes of C1-10: multi-period by default, two-period only under 11.4.5 Exception 2, and a fetch
    failure stops the run unless `--allow-two-period-fallback` is given.
  - The no-live and torsion runs; the offer list.
- `steltic_ddm/model_gmnia.py` comments: the CLI default is scissors panel zones (user default decision 2026-12-11),
  while the class default stays rigid. In this file, the B21 / B22 headings now state the current defaults (B21
  scissors from the CLI; B22 kept OFF, "Keep them off").

## Final 2026-12-11

User decision (2026-12-11): keep ruling 7, remove ruling B, finalise the repository. Branch fix/nl-final-c39-brace.

### A. AISC 342-22 C3-9 / C3-10 / C3-11 by ruling 7 as counted verdict checks
- Grounding: AISC 342-22 C3.4a.2.b and Eqs. C3-9 to C3-13 (hr20-r12-HR-C39-w1 q1-q6, pdf 74, printed 42); C3-5 / C3-7 /
  C3-8 (hr20-r12-HR-C39-w2 q1-q3); C3-5, C3-6, C3-12, C3-13 and the "at PUF" / MCxLTB wording (SNL-hr20-D-002 q2-q7);
  ASCE 7-22 16.4 / 16.4.1.1 / 16.4.2 (nlfix-nlrha-001 q1, q15).
- Ruling-7 reading: MCx = the smaller of Mpcex at PUF (C3-5 / C3-6) and the C3-12 / C3-13 strengths on MCxLTB / MCxLB
  where those limit states apply; MCy = Mpcey at PUF (C3-7 / C3-8 for wide-flange shapes; C3-12 / C3-13 on MCyLB for a
  noncompact flange); mx = my = 1. One interpretive step, stated in code comments, the reports and the 16.1.4 criteria
  text: the major-axis strength "at PUF" (with MCx = MCEx where flexure is deformation-controlled) is read as the
  axial-reduced Mpcex, not as the unreduced MCEx of an H1-1-type equation.
- `pushover/column_fc.py`: `strength_table()` now holds the section strengths, and the NSP and NLRHA share it. The NSP
  check (B7) already used ruling 7 and was already counted (`nsp.column_fc_check = verdict`, judged by the B29 helper).
  Only the wording changed: the basis string and the report heading now say "ruling 7" and "counted".
- `nlrha/acceptance.py` and `nlrha/ch16_params.json`:
  - New mode `force_controlled.column_flexure_interaction = "ruling7"`, now the DEFAULT. "informative" (the previous
    default) and "verdict" (the a73832b H1-1 form) remain as explicit options. Runs at 60c97e20 and c86cb29 scored
    C3-9 as INFORMATIVE.
  - For a column whose flexure is deformation-controlled, C3-9 / C3-10 / C3-11 are COUNTED:
    - PUF = the Eq. (16.4-1) compression, or the Eq. (16.4-3) compression where Exception 2 is used.
    - The moments are the analysed concurrent moments. Per record, the worse of the two recorded instants: the most
      utilised (conc_c) and the largest moment pair in compression (conc_m).
    - The verdict takes the 16.4 suite mean of the per-record D/C (16.4.2: Qu is the suite mean; the user's "Mean
      governs"), judged at the B29 precision (2 dp default).
  - A force-controlled axis enters C3-9 with its 16.4-1 moment over the lower-bound strength. The H1-1 check of
    16.4.2.1 is kept for force-controlled flexure.
  - Per-record question: 16.4.1.1 item 3 names Critical / Ordinary force-controlled elements only (nlfix-nlrha-001
    q15). C3-9 / C3-10 / C3-11 are AISC 342 member checks for columns with deformation-controlled flexure, not
    force-controlled actions of item 3. The per-record screen therefore keeps the axial checks (`screen_mode`).
    Single-record C3-9 values are disclosed (`C3_9_per_record`, per_record_fc), not counted.
  - Ruling B removed: the non-concurrent H1-1-form envelope (`DC_envelope`, `DC_H1_info`) is labelled "informative
    only, not counted".
  - The 0.15 out-of-plane permission is unchanged: an NSP option; the NLRHA keeps both terms.
  - The NLRHA columns table now tags each row pass/NG at the B29 precision (it compared with 1.0 unrounded before;
    the verdict itself already used B29).
- Wording: `nlrha/report.py`, `nlrha/design_criteria.py`, `snl/compare.py`, `snl/review.py`, `pushover/report_supplement.py`.
- Effect on results: the NLRHA force-controlled column D/C can only rise or stay the same against the c86cb29 default.
  Columns with deformation-controlled flexure and significant concurrent moments now carry C3-9 in the verdict. The
  increase can be large where the columns hinge, i.e. where C3-9 was above 1 as informative. NSP results are unchanged.
- Tests: `tests/test_final_c39_ruling7.py`. The tests written for the previous default (`test_nl_r2_16_exception2.py`
  helper, `test_nlrha_fixes.py::test_flexure_makes_fc_check_stricter_than_axial_only`) now select "informative" explicitly.

### B. Table C3.4 brace deformation measure (P1), buckling braces
- Grounding: plan nlfinal-002 (2026-12-11; original-PDF check by Query file manager; no value differences between the
  corrected corpus table and the PDF).
  - q1: AISC 342-22 Table C3.4 (pdf 70-71, printed 38-39). Modelling parameter d = n Delta is headed "total axial
    deformation". The expected deformation capacities IO / LS / CP are headed "plastic axial deformation". All entries
    are multiples of Delta_C (compression) or Delta_T (tension).
  - q2 / q5: C3.4a.1.b (pdf 66-67, printed 34-35). The analysed plastic axial deformation Delta_p must not exceed the
    Table C3.3 / C3.4 values. Delta_y = Delta_T = T_CE Lc / (E Ag) (Eq. C3-1) and Delta_C = P_CE Lc / (E Ag) (Eq. C3-2).
  - Fig. C3.1 (pdf 62, read from the page image): d is measured from the origin (total) and point B is at Q/Qy = 1.
  - q6 / q7: C3.1 and C3.3a.1: P_CE by AISC 360 Chapter E with Fye; T_CE by Chapter D with Fye.
  - The commentary (q10) is background only.
- Implemented exactly that split, by the specification. ON by default, as a correctness fix:
  - `pushover/hinge_models.py` `brace_spec` (mode table_C3_4):
    - IO / LS / CP (compression and tension) are stored as Delta_y + the Table C3.4 plastic value, because the brace
      monitors (NSP and NLRHA) record the total axial deformation. Delta_p = total - Delta_y; the BRB path for
      Table C3.3 already does this.
    - Delta_C = Fcre Lc / E and Delta_T = Fye Lc / E (Eqs. C3-2 / C3-1, Lc = K L or the design Lc). P_CE excludes
      `Pcr_expected_factor` (C3.3a.1), so Delta_y is smaller, the conservative side. Tensile rupture is not evaluated.
    - Note [d] (tension only) divides the table values, not Delta_y. Note [g] (IO <= LS) is applied to the plastic values.
    - The modelling parameters (d = n Delta, f) and the backbone are unchanged.
    - New BraceSpec fields: `acceptance_measure`, `dy_c_acc`, `dy_t_acc`.
    - `brace_axial.acceptance_measure = "total"` restores the pre-fix comparison (conservative, not the spec measure).
  - NSP (`pushover/postprocess.py`, new `brace_range_nsp`):
    - Each plastic-measure brace is also checked against the modelling range d (total) at delta_t, and a D/C above 1
      at the B29 precision fails the BPON level. Option `nsp.brace_range_check`, default true.
    - The old CP check compared the total deformation with n Delta, which is exactly this range, so the NSP stays at
      least as strict at CP.
    - The report shows the governing brace and the basis. The group monitor label states the measure.
  - NLRHA: the deformation groups use the same spec limits (CP = Delta_y + n Delta). The valid-range check against
    b = d (total) is unchanged: per record under 16.4.1.1 item 2, and the suite mean under 16.4.2.2. The report adds
    a note on the measure.
- Effect on results:
  - IO / LS / CP D/C of buckling braces fall: each limit rises by Delta_y (about Delta_C or Delta_T; for typical HSS
    braces the LS limit rises by 1 / (0.7 n) relative).
  - The NSP CP verdict is unchanged in substance: the range d now carries the old CP-on-total check.
  - The NLRHA CP D/C falls, but its valid-range check (b = n Delta, total) already sat at the old CP value, so the
    NLRHA brace verdict is essentially unchanged.
  - Braces in the legacy ASCE 41-17 placeholder mode are not changed.
- Open item, found at first and NOT changed in this commit (pre-existing): the Table C3.4 multiples and the backbone
  used the model's Delta_c = Pcre L / (E A), not Eq. C3-2's P_CE Lc / (E Ag). Pcre included `Pcr_expected_factor`
  (placeholder 1.14), and L was the work-point length. Resolved by the user decision in section C below.
- P2 (replay of the HR static beam loads as the gravity source): NOT added. It is not S/M. It needs:
  - parsing the model_static.py load channels (dead, floor live, roof live);
  - mapping them onto every nonlinear sub-element form, including condensed loads on released beams;
  - column and brace self-weight;
  - the seismic-weight mass reconciliation and per-level equilibrium checks;
  - separate NSP / NLRHA factors, including the roof-live factor;
  - the dynamic gravity solve.
  The repository already applies tributary member gravity (model-a B3, ON). Listed as an open item.
- Tests: `tests/test_final_brace_measure.py`.

### C. Buckling-brace Delta on the Eq. C3-2 / C3-1 basis (user decision)

- User decision 2026-12-11, relayed by Admin, verbatim: "Yes, use Eq. C3-2".
- Grounding: plan nlfinal-002 (AISC 342-22 C3.4a.1.b and Eqs. C3-1 / C3-2, pdf 66-67, printed 34-35; C3.3a.1, pdf 64;
  Table C3.4, pdf 70-71, printed 38-39). F2.3 of AISC 341-22: plan hr-ex30-n1-HR-W1 q97 (pdf 123, printed 9.1-69).
- `pushover/hinge_models.brace_spec`:
  - P_CE = Fcre Ag, AISC 360 Chapter E with Fye on Lc (C3.3a.1). The hysteretic backbone buckles at P_CE.
  - Delta_C = P_CE Lc / (E Ag) (Eq. C3-2) and Delta_T = T_CE Lc / (E Ag) (Eq. C3-1), T_CE = Fye Ag. Tensile rupture
    with Fue is not evaluated (disclosed, as before).
  - Every Table C3.4 multiple is now of Delta_C / Delta_T: d, IO, LS, CP and the backbone plateau a.
  - New BraceSpec fields: DeltaC, DeltaT, Lc_in, Pc_cl_kip.
- `Pcr_expected_factor`: REMOVED from `pushover/hinge_params.json`. If a parameter file still supplies it, it is
  ignored and a flag says so. Why: no provision grounds a factor on the buckling force that defines Delta or the
  backbone; C3.3a.1 defines P_CE from Chapter E with Fye. The 1/0.877 factor stays only where AISC 341-22 F2.3 defines
  it: the expected brace compression strength of the capacity-limited analyses, min(Ry Fy Ag, Fne Ag / 0.877). That is
  the force the 16.4.2.1 Exception 2 column mechanism bound now uses (`nlrha/acceptance.py`, Pc_cl_kip). It was
  1.14 Fcre A, uncapped.
- Work point versus Lc:
  - The truss spans the work-point length L and keeps E Ag / L. Its elastic deformation at P_CE is P_CE L / (E Ag).
    That is what is subtracted to obtain the plastic deformation that IO / LS / CP bound (C3.4a.1.b).
  - The plastic allowances stay in Delta_C (Lc) units and are NOT scaled by L / Lc. Scaling up would credit the elastic
    length beyond Lc with plastic capacity.
  - Hence total d in the model = elastic part + (n - 1) Delta_C, and the total limits = elastic part + table value.
  - With L = Lc these are exactly the printed n Delta_C and Delta_C + table value.
  - Disclosed in the brace flags, the NSP supplement note, the NLRHA report note and both READMEs.
- Effect on results:
  - Brace compression force on the backbone: -12.3 % (1/1.14). Brace force demands on columns, beams and connections
    in the NSP / NLRHA fall accordingly.
  - Compression d and IO / LS / CP fall by the same 1/1.14 where L = Lc, and further by Lc / L where L > Lc.
    Tension allowances fall by Lc / L where L > Lc and are unchanged where L = Lc.
  - Brace D/C (IO / LS / CP and valid range): up, in compression always and in tension where L > Lc. Verdicts of
    braced frames analysed before this commit must be re-run.
  - Exception 2 column bound: F2.3 force, about the same as before for slender braces (1/0.877 = 1.140) and lower for
    stocky braces where Ry Fy Ag governs.
  - The legacy ASCE 41-17 placeholder mode also loses the 1.14 on Pcre and dc (still reported UNVERIFIED).
- Not changed: the shipped example parameter files (`examples/Ex22_SMF/hinge_params_ex22_aisc342.json` and
  `hinge_params_used.json` outputs) still carry the old key. They are reference material; the key is ignored and
  flagged when read.
- Tests (`tests/test_final_brace_measure.py`, three new):
  - known P_CE / Lc with a work point of 300 in and Lc of 220 in;
  - independence from Pcr_expected_factor (absent, 1.0, 1.14 and 1.3);
  - L = Lc reproduces the printed values, and L = 1.5 Lc keeps the plastic allowances.

## colab-offload

Optional `snl offload` (Google Colab CPU VMs), ported from a site-local runner and reworked for this repository.
The user approved it on 2026-12-11 with one change: it suits only new jobs on clean main, and no overlays are packed by
default. It is off by default. The local `snl run` is unchanged apart from the two hooks below.

- New `snl/offload/` modules:
  - `settings`: the kill switch.
  - `privacy`: the guard.
  - `pins`: per-job pins and `constraints.txt`.
  - `bundle`: staging, the manifest and the bundle hash.
  - `consent`.
  - `colab`: a CLI wrapper with no hard-coded path.
  - `remote`: the VM scripts.
  - `runner`: tier 1/2, merge, disclosure, recover/merge/sweep.
  - `cli`.
- `snl/cli.py`:
  - `snl offload …` dispatch and help entry.
  - `SNL_NLRHA_ONLY_RECORDS` passes `--only-records` to the NLRHA step (one tier-2 shard).
- `nlrha/cli.py`:
  - The per-record resume key now includes the code fingerprint (new `nlrha/code_fingerprint.py`) and the openseespy
    version. Records saved by earlier code are run once more on the next `--resume`.
  - `NLRHA_RESUME_ONLY=1` makes a resumed suite with a missing or stale record stop instead of computing it.
- `pyproject.toml`: the `snl.offload` package and its `constraints.txt`.
- Docs: `docs/README_offload.md`, `skills/Skill_colab_offload_PACKAGED.md` and a README pointer.
- Tests: `tests/test_offload_privacy.py`, `tests/test_offload_consent.py` and `tests/test_offload_runner.py`, with the
  fakes in `tests/offload_fakes/`. They use no network and never call the real CLI.
- Not ported: the site-local workflow orchestrator.

## ex8fix

Findings of job ex8-nl-r1 (Phase 1, gold Ex8 EBF package whose `cfg.py` needs an out-of-repository toolkit).

- **B-2, `snl offload`: the HR engine on the VM whenever `cfg.py` needs it.**
  - `snl/offload/pins.py`: new `hr_engine_need(job, steps)`. It is true for the DDM and for every HR package
    (`design/calc_package.json`, no `calc_package_cfs.json`) with a `cfg.py`, because each step executes `cfg.py`
    through `steltic_ddm.ingest.load_cfg`, which imports `engine3d`.
  - The steltic pin used to be dropped unless the DDM was a step, so `cfg.py` could never execute on the VM in a
    pushover / NLRHA offload and the basis silently came from fallbacks.
  - A missing pin is refused with the reason.
  - `snl/offload/bundle.py`: the plan records `hr_engine`; the dry-run prints "HR engine on the VM".
  - `runner._snl_argv` already passes `--steltic-engine` to every VM (tier 1, po, shards, aggregation) once the pin
    is present.
  - Effect: the bundle hash of pushover / NLRHA offloads of HR packages now includes the steltic pin. A consent
    recorded before this change does not match and must be asked again.
- **B-3, `pushover/package_reader.read_basis`: structured factors before text.**
  - New `_factors_from_calc`. It reads R, Cd, Omega0 and Ie from `calc_package.json` (`seismic_by_direction` /
    `framework_screen.seismic_by_direction`) before `report.html`, where every direction agrees. Mixed systems keep
    `by_dir` as before.
  - The `report.html` regex no longer reads a bare "R = n". It reads R only where Cd, Omega0 or Ie follows, or in
    "Seismic R =", and reads Cd and Omega0 from the same phrase.
  - On Ex8 the old reader took the rain-load "R = 5.2 (ds + dh + dp)".
  - Effect: only packages whose `cfg.py` cannot execute are affected. Their R / Cd / Omega0 now equal the design
    values (Ex8: R 8, Cd 4, Omega0 2 instead of 5.2 / none / none). This reaches the comparison sheet, mu_T vs R and
    Omega vs Omega0.
  - No structured floor live load exists in `calc_package.json`. The loads still need the executed `cfg.py`, hence
    the stop below.
- **`cfg.py` not executable: stop by default.**
  - `snl run` and `snl inspect` stop (exit 4) and name the missing import or file
    (`pushover/cfg_values.cfg_problem`, `problem_text`).
  - `--allow-cfg-fallback` proceeds on the fallback basis. It writes `<job>/cfg_fallback.json`, recorded in
    `snl_run.json` (`cfg_fallback`); `four_analyses.html` shows a red banner and a disclosure line, and
    `snl_summary.json` gets `cfg_fallback`.
  - The marker is removed when `cfg.py` executes again.
  - A package without `cfg.py` is unchanged: the existing fallback applies, as documented.
  - `snl inspect` gains `--steltic-engine`.
  - Effect: no change to results for packages whose `cfg.py` executes. A run that used to proceed silently on
    fallbacks (for example without `STELTIC_ENGINE_DIR`) now stops until the engine is given or the flag is set.
- Tests: `tests/test_scopefix_ex8fix_engine_basis.py`. `tests/test_offload_runner.py`: the overlay test now expects
  the steltic pin for an HR package (the old assertion encoded B-2).
- Docs: README (run/inspect options and the cfg rule), `docs/README_offload.md` (pins row).

## ex8fix2

Findings of the first real Colab offload (job ex8-nl-r1, tier 2, 906 members).

- **(1) Pushover: wall-clock budget for the descending-branch ladder.**
  - `nonlinear_model.tail_budget(prm)` reads `numerics.tail_budget_s`: default 1800 s per push direction; 0 or null
    means no budget, which was the earlier behaviour.
  - Rungs 1-2 (fine_step, arclength) check it before every analysis attempt. When it runs out the ladder stops:
    the tail is `lower_bound` with `budget_hit`, `elapsed_s`, and `stopped_by_budget` per rung.
  - `pushover run --tail-budget-s` is forwarded by `snl run`. `validate_nsp_params` lists it and rejects a
    negative value.
  - The report discloses it in the procedure settings line and, when it was hit, in the descending-branch row.
  - Why: on Ex8 (fibre, EBF link shear springs at capping) the main push stopped at the peak (roof 18.07 in) and
    fine_step then needed 3-13 min per step. The ladder only had a 4000-step cap, so it would have run for days.
  - Effect: a runtime guard, not a modelling change. It changes only δu, μT and α2 (lower bounds), and only when
    the ladder outlasts the budget. δt and the acceptance below the peak are unchanged.
- **(2) `snl offload`, tier 2: the aggregation starts when both NLRHA shards finish.**
  - Before: the runner waited for every VM, `po` included. On Ex8 a finished, converged 11-record suite would have
    stayed unmerged until the pushover tail ended.
  - Now: if `po` is still running, the aggregation runs without its outputs. Afterwards only the `po` step
    outputs are merged (`PO_OWN_OUTPUTS`: `pushover/`, `ddm_*`, `model_gmnia.py`), and the sheet, summary and hub
    are rebuilt locally by `snl report` (`runner.rebuild_sheet`, a render, recorded as `sheet_rebuilt_locally`).
  - If `po` finished first, the flow is the earlier one.
  - An aggregation-VM error is now recorded as `incomplete` (exit 6) instead of aborting the run as `failed`, so a
    still-running `po` VM is waited for and stopped normally.
- **(3) `snl offload`: run status.**
  - A run in which any VM errored or was stopped (e.g. stopped from outside, its poll lost) is `incomplete`
    (exit 6), not `complete`.
  - The disclosure (snl_run.json / snl_summary.json `offload` key, sheet banner) is written whenever results were
    merged, including incomplete runs.
- Tests:
  - `tests/test_scopefix_ex8fix2_tail_budget.py` (stub ops, fake clock).
  - `tests/test_scopefix_ex8fix2_offload_tier2.py` (fake Colab: slow po, po first, failed po, po stopped from
    outside).
  - The fake VM stub gains `STUB_SLEEP_PUSHOVER_S`, `STUB_SLEEP_NLRHA_S` and `STUB_FAIL_PUSHOVER`. The existing
    tier-2 test pins the order "po first".

## timelimit

User decisions 2026-12-11 (relayed by Admin): "time limit for a run = 2 hours"; "if it gets stuck the value it has at
the time limit is its value - that value either passes or fails, move on accordingly"; "per record". A run is one
analysis: one pushover direction, one NLRHA record, one DDM sweep. Never a suite.

- **(1) Pushover: 2 h per push direction** (`numerics.time_limit_s`, default 7200; `pushover run --time-limit-s`,
  forwarded by `snl run --time-limit-s`).
  - It replaces ex8fix2's tail budget. `numerics.tail_budget_s` and `--tail-budget-s` are gone; a parameter file that
    still sets the key is refused with a pointer to the new key.
  - The limit covers the whole direction (gravity, eigen, main push, tail ladder). The tool pushes each direction as a
    separate run; that is why the limit is per direction.
  - Stuck test: `numerics.stall_window_s` (default 1800 s, 0 = off). Only a push that commits no converged step for
    the window is stuck. A slow crawl that still commits steps runs to the limit.
  - At the limit or when stuck, the state reached is the result. The run records `stopped_by = time_limit | stalled`
    and the report says "stopped at the time limit (7200 s) at X in roof".
  - New target-shortfall kind `time_limit`: δt not reached is TARGET NOT REACHED, NOT ACCEPTABLE
    (`numerics.time_limit_shortfall = fail`, default; `not_evaluated` is the alternative). 1.5 δt not reached is
    reported as not reached.
  - The progress line now carries V in kip, so the solver log is a partial curve.
- **(2) NLRHA: 2 h per record** (`numerics.time_limit_s` → `nlrha/run.py record_wall_budget`; `--record-budget-s`,
  alias `--time-limit-s`).
  - A record stopped at the limit keeps its peaks so far and is flagged (`truncated_by`, `t_reached`). It is not
    retried at dt/2. A step-budget stop is still retried once, and the retry gets its own limit.
  - ch16 `unacceptable_response.truncated_record` and `nlrha run|report --truncated-record`:
    - `score_peaks` (default; Admin review 2026-12-11, the user's literal rule): a record stopped at the time limit or
      by its stuck stop (step budget / crawl guard) without failing to converge is scored on its peaks so far,
      included in the statistics, flagged "stopped at the time limit at t = Y s" and listed in the report. The report
      discloses that those peaks may understate the full record's demand (verdict `truncated_records`).
    - `unacceptable` counts it like a non-convergence (16.4.1.1 item 1 reading).
    - `incomplete` is the earlier rule (the verdict stays INCOMPLETE).
    - A genuine non-convergence after the dt/2 retry stays an unacceptable response under item 1.
  - A job copy of ch16 must carry the new key.
- **(3) DDM: 2 h per sweep** (`steltic_ddm run --time-limit`, default 7200, previously 2400).
  - A sweep stopped at the limit is scored on the λ it reached: φs·λu < 1 is a FAIL.
  - `--time-limit-lower-bound` restores NOT EVALUATED.
  - A solver or step-budget stop while λ rises stays NOT EVALUATED.
- **(4) `snl offload`: partial results before any early stop** (Admin addition under the user's fix authority).
  - Before a VM is stopped early, `remote.partial_script` bundles every new or changed file. Early stops are:
    `--slice-time-limit-s` (a new runner backstop, default off), the kill switch (now checked at every poll), a
    cancel, a lost poll or error, `snl offload stop` (new) and `recover --stop-only` on a live session.
  - The files are downloaded to `sessions/<s>/partial/` and not merged.
  - The run record, the registry and `partial_pulls.jsonl` record the reason and what was reached (last pushover
    progress line, record checkpoints).
  - A failed pull still stops the VM, and the record says what was lost.
  - Exit codes: slice limit 6, kill switch 5.
- Tests: `tests/test_scopefix_timelimit.py` (22). It covers the guard with a fake clock, the shortfall policy, the
  record limit and the three truncated-record policies, the DDM check, and the fake-CLI cases: time-limit pull then
  stop, a pull failure with the stop still confirmed, and stop / recover on a live session (pull, then stop).
  - `tests/test_scopefix_ex8fix2_tail_budget.py` is removed (superseded).
  - `test_nlrha_fixes` pins the legacy `incomplete` policy for its INCOMPLETE case.

## guardfix

Ex8 (2026-12-11): the tier-2 aggregation upload stopped at "PrivacyBlocked: nlrha/records/r1.pkl: pickle carries
publisher copyright line". The guard decoded the raw pickle bytes as a single latin-1 text. A framing byte 0xA9 (a
BINPUT memo index, which reads as "©" in latin-1) sat in front of the tool's own hinge note "MINOR (y) axis: Mpcey =
... (AISC" and matched the copyright marker. This was a false positive. On the old runner no aggregation VM was
allocated and nothing was merged.

- `snl/offload/privacy.py`: a pickle is still never unpickled.
  - `pickle_strings` walks its opcode stream with `pickletools.genops` and collects every string argument (str
    as-is; bytes decoded as latin-1, so text hidden in a bytes object is still seen).
  - `scan_pickle` scans each string on its own with the same copyright / licence / specification-hit markers, the job
    denylist and the "verbatim" / "excerpt" test.
  - A pickle whose opcode stream cannot be parsed is blocked.
  - Text and JSON files are scanned exactly as before.
- Checked on the 55 Ex8 record checkpoints: the old scan blocked 51 of them, the new scan blocks none.
- Tests: `tests/test_scopefix_guardfix_pickle_strings.py` covers these cases:
  - a 0xA9 framing byte next to the note passes, while the old whole-bytes scan would have blocked it;
  - real copyright, licence, specification-hit and verbatim strings inside a pickle are blocked, including inside a
    bytes object;
  - the denylist applies to pickle strings;
  - an unparseable pickle is blocked;
  - text files are unchanged, and a real "©" line in text is still blocked.

## noblocks

User decision (2026-12-12, relayed by Admin): offload goes to the user's own Colab VM under the user's own account, and
the user considers the data neither sensitive nor subject to copyright limits there. All upload blocks and the privacy
filter are removed. **`snl offload` now uploads whatever is in the bundle, exactly as it is, with no scanning.** The
entries above that describe the guard, the consent record, the denylist and the kill switch (colab-offload, ex8fix,
timelimit, guardfix) are history; they no longer describe the code.

- **Removed (all in `snl/offload/`):**
  - `privacy.py` and `PrivacyBlocked`: the copyright and licence-watermark markers, the specification retrieval-hit
    check, the verbatim / excerpt test, the `REDACT_KEYS` JSON stripping, the job `offload_denylist.txt` and its
    loader, the ban on retrieval-queue / plan JSON, `FORBIDDEN_COMPONENTS` (engineering_rag / standards / queue / rag)
    and the full-text index globs, the file-name globs, `FORBIDDEN_EXT` (including `.env`, `.pem`, `.key`, `.p12`,
    `.pfx`), `BLOCK_MAGIC` (PDF, SQLite, Office, zip) and the "unscannable binary" / "unparseable JSON" blocks.
  - `consent.py`, the `snl offload consent` subcommand and the run-time refusal without consent (exit 3 retired).
    `pack`, `pack --dry-run` and `run` work without consent; the dry-run is an informational preview.
  - The kill switch (`SNL_OFFLOAD_DISABLED`, `~/.steltic/offload.disabled`, `SNL_OFFLOAD_KILL_FILE`), including the
    per-poll check of timelimit (exit 5 retired).
- **Kept:**
  - the bundle selection: the inputs `snl run` reads, chosen by name (unchanged list); other job files are listed as
    "not an input of the run", nothing is refused;
  - the manifest with every staged path and sha256 and the bundle hash (now a record id);
  - the integrity check that a file has not changed between planning and packing;
  - the run record (`offload_run_record.json`, now with `upload_scan: none` instead of `consent` / `stripped_fields`)
    and the "ran on Colab" disclosure in `snl_run.json`, `snl_summary.json` and `four_analyses.html`;
  - pins and clean-main provenance, the overlay default (none unless `--include-overlay`);
  - the partial-result pull before every other early stop (slice time limit, cancel, lost poll, error,
    `snl offload stop`, `recover --stop-only`).
- Docs: `docs/README_offload.md`, `README.md`, `skills/Skill_colab_offload_PACKAGED.md`, the `snl` and
  `snl offload` help text and the module docstrings.
- Tests: `tests/test_offload_privacy.py`, `tests/test_offload_consent.py` and
  `tests/test_scopefix_guardfix_pickle_strings.py` are removed. Their bundle-plan and pin tests move to
  `tests/test_offload_noblocks.py` and `tests/test_offload_pins.py`. The new tests show that a PDF, `.env` / `.pem`
  files, queue JSON with quotes, unparseable JSON, SQLite / zip signatures, an opaque binary and a pickle carrying a
  copyright string stage byte for byte (also from former forbidden folders); that `run` proceeds without a consent
  record and with the old kill-switch variable and file set; and that the tier-2 aggregation uploads the shard records
  unscanned. The runner, tier-2 and timelimit tests no longer record consent.

## RF-13 chunked upload (labelled RF-11 in PR #27; renumbered to the Ex8 list)

Ex8 loop 0 (2026-12-12): the route C aggregation offload (68 files, 29.5 MB compressed) failed twice at `colab upload`,
with three attempts each (SSLWantWriteError, then "The write operation timed out"). No compute units were used and both
VMs were stopped and confirmed. Smaller bundles (2-3 MB) had uploaded without trouble.

- `snl offload run --upload-chunk-mb N` (default 8): a bundle larger than N MB is split locally into parts of N MB,
  each uploaded with the CLI wrapper's own transient-drop retries, then joined on the VM by `remote.join_script`. The
  join checks the byte count and the sha256 of the whole bundle and deletes the parts; a failed check raises a
  `ColabError` (the VM is stopped in `finally` as for any other error). `0` keeps one upload.
- Applies to every VM upload: tier 1, tier-2 shards and the tier-2 aggregation bundle (which carries every record
  file).
- The run record gets `slices[].upload` (`mode` single / chunked, `parts`, `bytes`, `sha256`).
- Tests: `tests/test_rf13_chunked_upload.py` (parts uploaded and joined byte for byte; small bundles and `0` keep one
  upload; a lost part is an error with the VM stopped; the join script refuses a corrupt part).

## RF-15 VM working directory

Ex8 route C (2026-12-12): the resume-only aggregation VM failed after the 16.4 basis lines with `TypeError` in
`nlrha/code_fingerprint.py` (`nlrha.__file__` is None). The VM started `snl run` with the job folder as its working
directory. `python -m` puts the working directory first on `sys.path`, so the uploaded `<job>/nlrha/records` folder was
imported as an empty namespace package `nlrha`, and the record-key fingerprint crashed. Every resume or aggregation VM
(tier-1 `--resume-only`, the tier-2 `agg` VM, any `--resume` with records) was affected. Shard VMs were not, because
`nlrha/` did not exist in the job folder when they started.

- `remote.launch_script` starts the solver in an empty folder `/content/snl_run_cwd`. All job paths in the argv were
  already absolute, so nothing else changes. `remote_proc.json` records the `cwd`.
- The fix is in the local runner's launch script, so it also applies to VMs pinned to older steltic_nonlinear commits.
- Tests: `tests/test_rf15_vm_cwd.py` (the launched process does not run in the job folder; the shadowing mechanism
  itself). The fake VM's stub now records its working directory.

## RF-16 failed remote step is not merged (tier 1)

The same route C attempt then merged the failed run's `snl_run.json` (nlrha rc 1), `four_analyses.html`,
`snl_summary.json`, `snl_run.log` and the viewer hub into the loop 0 job folder, overwriting earlier files, and recorded
the run as "complete" (exit 2).

- Tier 1: when the remote `snl run` reports a failed step, nothing is merged into the job. The status is `remote_failed`
  (exit 2), nothing is disclosed into the outputs, and a warning names the session folder that holds the outputs and
  logs, plus `snl offload merge <job> --session <s>` to merge them on purpose. Tier 2 already kept a failed `po` step out.
- Test: `tests/test_rf15_vm_cwd.py::test_rf16_tier1_failed_remote_step_is_not_merged`.

## RF-17 allocation wait and account-wide slot queue

Ex8 route C attempt 3 (2026-12-12): the loop 0 aggregation VM got "Allocation refused (precondition failed)", and the
run failed at once, because the three loop 1 VMs held the account's concurrent-session limit. Ex12 and Ex13 will run at
the same time, and each tier-2 run wants 4 VMs (po, n1, n2, agg).

- **Bounded wait and backoff.** A refused allocation is no longer final. The slice records the refusal, gives its slot
  back and retries with exponential backoff (`--alloc-backoff-s` 60 s, doubling up to `--alloc-backoff-max-s` 900 s),
  keeping its place in the queue. The wait for a slot and the retries share one cap per VM, `--alloc-wait-min`
  (default 360; 0 = fail on the first refusal, the earlier behaviour). Reaching the cap fails the run cleanly: no VM is
  left allocated, and the warning gives the detected limit and the number of active sessions. A refusal never triggers
  the standard-shape fallback; the refusal is not about the shape.
- **Account-wide slot queue.** `snl/offload/slots.py` keeps one registry for every job on this computer:
  `$SNL_OFFLOAD_SLOTS`, else `$SNL_JOBS/_colab_offload/slots.json`, else `~/.steltic/colab_offload_slots.json`.
  - It records the slot holders, the waiters (served in ticket order: earlier runs first, then the NLRHA shards and
    `agg` ahead of `po`, then arrival) and the detected limit. Holders whose runner process is gone are pruned.
  - When the registry is the `$SNL_JOBS` one, VMs in the per-job `sessions.json` files that were started by runners
    without the queue (an older checkout, e.g. the Ex8 loop 1 runner) also count as holders while their runner is alive.
  - `snl offload slots` prints the registry state (no network).
- **The limit is detected, not hard-coded.** It is unknown until the first refusal. It is then the number of active
  assignments that `colab sessions` lists at that refusal, or the registry count when the listing fails. An allocation
  that succeeds above the recorded limit raises it. `--session-limit` or `$SNL_COLAB_SESSION_LIMIT` sets it explicitly.
- **Tier 2 with fewer slots.** At the start of a run, free slots = limit - max(registry holders, `colab sessions`
  count).
  - If tier 2 was chosen automatically and fewer than 2 slots are free, the run uses tier 1 (one VM).
  - An explicit `--tier 2` keeps its VMs. They queue for slots and run one after another (with one slot:
    po, n1, n2, then agg).
  - The run record has `tier_reason` and `slots` (registry, limit, source, free at start); each slice records
    `slot` (wait seconds, refusals, the detected limit).
- Per-job `sessions.json` states gain `queued` and `refused_waiting`.
- Tests: `tests/test_rf17_slot_queue.py` (10, fake Colab with a session limit). The cases are:
  - refusal, wait, then run;
  - the wait cap reached;
  - a cap of 0;
  - the limit detected and raised;
  - two concurrent tier-2 jobs against a limit of 2 (never more than 2 VMs, both complete);
  - the auto tier-1 fallback;
  - explicit tier 2 with one slot;
  - foreign-runner VMs counted;
  - pruning and the `slots` subcommand.

  The test fixture points `SNL_OFFLOAD_SLOTS` at a temporary file.

## RF-11 NLRHA record key: analysis-code fingerprint and job inputs

Ex8 workflow test (2026-12-12): every edit to the acceptance or the report changed the code fingerprint in the record
resume key, so the saved records could no longer be used (the Ex8 loop-0 records after RF-4..10).

- `nlrha/code_fingerprint.py`: `fingerprint()` hashes only the analysis code: every `.py` file of `pushover/` and
  `nlrha/` except `POST_ONLY` (acceptance, redesign, streaming, report, viewers, design criteria, docx, command lines,
  NSP-only post-processing). A new module is in it by default. `fingerprint_all()` keeps the whole-package hash for
  display.
- `nlrha/cli.py`: the key gains `inputs`, an md5 of the job one record analysis is handed (`_job_inputs_hash`),
  and `code_scope = analysis/1`. The inputs are:
  - the parameter file actually read (placeholder included);
  - the Chapter 16 analysis sections `ANALYSIS_CH16`;
  - the gravity axials and the nodal and element loads;
  - the record (`REC_FIELDS`);
  - xi, dt, the free vibration, the integrator, the budgets and the mass placement.

  Folder paths are left out (local and VM keys agree) and floats are taken at 9 significant digits.
- Records saved under the earlier key run once more.
- Tests: `tests/test_rf11_rf12.py`. They check that:
  - an acceptance edit keeps the fingerprint and an analysis edit changes it;
  - the record worker imports no `POST_ONLY` module;
  - the analysis code reads only the hashed Chapter 16 sections;
  - the input hash tracks every input above and ignores paths.

## RF-12 NLRHA first when the NSP is not permitted alone

- `pushover run --precheck` (`pushover/nsp_precheck.py`) runs the ASCE 41-23 7.3.2.1 item 2 higher-mode test
  without a push and writes `pushover/nsp_precheck.json`. It uses the same code and spectrum route as the push.
- `snl run` with both the NSP and the NLRHA runs the pre-check first:
  - **Higher modes significant:** the order becomes NLRHA → pushover → DDM. If the NLRHA is NOT ACCEPTABLE, the NSP is
    not run: "not run, superseded by the NLRHA failure", rule RF-12. It is not counted as a failed step, an older
    pushover package is not shown, and `snl report` keeps the decision.
  - **Otherwise:** the default order, with RF-5 unchanged.
- Tests: `tests/test_rf11_rf12.py` (order and skip rules, the `snl run` flows, pre-check = push ratio on a portal).

## RF-20 member gravity on natively released beams (Ex8 loop 1, 2026-12-12)

Finding: in the Ex8 loop 1 NLRHA (ModIMK, nseg 1), the W14X53 roof gravity column (ele 47) carried 1137 kip-in of
minor-axis moment in the gravity state at P = 38 kip. HR's elastic model gives at most 96 kip-in for the same member,
and the fibre build of the same model gives 0.3 kip-in. The "pinned" (-releasey 3) Y-direction gravity beams at its
top node carried their full fixed-end moments: ±1141 kip-in on the W21X50, which is its wL²/12.

Cause: OpenSees 3.8.0 elasticBeamColumn3d with -releasey / -releasez behaves as follows.
- It condenses a full-length -beamUniform element load.
- It does NOT condense a -beamPoint load, or a partial -beamUniform (a, b) load.
- The released end therefore passes the fixed-end moment into the joint. A micro test gives P L / 8 for a both-ends-released beam.

pushover/member_gravity.apply_member_loads (B3) applies the non-uniform part of every beam's tributary profile as
-beamPoint loads. So on every path that uses native releases, each pinned gravity beam pushed its fixed-end moments into
its columns. These paths are the IMK interior element, the elastic replay, and the elastic members of the fibre model.
The effects were:
- a spurious gravity-state moment (Qns) and record column moments;
- 16.4.2.1 C3-9 minor-axis terms of the upper gravity/lateral columns;
- 16.4.2.3 gravity-column checks.

Fix:
- The builders register every elasticBeamColumn created with a native release (member_gravity.note_native_release). The registry is cleared on every model build and checked against the element's current end nodes.
- On such an element, the point-load part of the profile is applied as the statically equivalent nodal loads of the released element: the Euler-Bernoulli fixed-end forces condensed on the released rotations (released_point_nodal). This is exact for the joints.
- The uniform part stays a -beamUniform load, which OpenSees condenses correctly.
- apply_member_loads reports the count as released_point_nodal.

Not affected:
- The fibre and ConcentratedPlasticity members: their pins are zeroLength elements.
- The DDM (model_gmnia): its pins are zeroLength elements; its only native releases are on column-brace struts, which carry no element loads.
- Nodal gravity, masses and lateral loads.

Tests: tests/test_rf20_released_point_loads.py.
- A frame with released Y and X beams (codes 3/3, 1/2, 2/1, 3/1) matches a zeroLength-pin reference to 1e-5 in column forces and joint displacements.
- With fully pinned beams, the column carries no gravity moment.
- An unreleased beam keeps element point loads.
- A registry entry is ignored when the element's end nodes changed.
- A guard test documents the upstream behaviour, and skips if a later OpenSees condenses -beamPoint.

Ex8: per Admin, the loop 1 upper-column C3-9 and 16.4.2.3 results are invalidated and superseded. Loop 1 stays NOT
ACCEPTABLE on item 2 (links). Loop 2 runs on the post-RF-20 main.

## RF-18 column axial failure instead of C3-9 ~ 1e12

Ex8 loop 1 (NSP Y, W14X342 base column): C3-9 printed 1.87e12, with C3-10 1.05. With P<sub>UF</sub> >= P<sub>CL</sub>
the C3-12/C3-13 strength reaches zero, and `member_strengths` floored it at 1e-9. AISC 342-22 C3.4a.2b applies C3-9,
C3-10 and C3-11 in compression with m = 1; at P<sub>UF</sub> >= P<sub>CL</sub> C3-11 is not met. Plan snl-rf18-19-w1,
q7-q9, pdf 74/77.

- `pushover/column_fc.py`:
  - `member_strengths_raw` returns the unfloored strengths, and `axial_failure` / `axial_failure_ratio` are new.
  - `_end_check` reports `axial_failure`, `C3_9 = None` and D/C = max(C3-10, C3-11, the axial term), which is >= 1.
  - `worst` lists `n_axial_failure` and the columns.
  - `member_strengths` keeps the floored values for callers that only read strengths.
- `pushover/cli.py` and `report_supplement.py` print "AXIAL FAILURE (C3-9 not evaluable)".
- `nlrha/acceptance.py`:
  - `_ruling7` and the Exception-2 ruling-7 path both report the axial failure and count the axial term.
  - The suite rows carry `n_records_axial_failure` and a note.
  - The verdict lists `columns_axial_failure`, and the NLRHA report prints it.
- `pushover/column_fc.py` is in `code_fingerprint.POST_ONLY`, with `SCOPE = analysis/2`. The NLRHA record worker never
  imports it; only the NSP push and the 16.4 acceptance use it.
- Tests: `tests/test_rf18_rf19.py`.

## RF-19 gravity-beam shear connections evaluated by default (16.4.1.1 item 4, 16.4.2.3)

Ex8: item 4 was never evaluated, because no connection rotation capacity was supplied, and the workflow stopped.

- `nlrha/gravity_connections.py` (POST_ONLY) uses the AISC 342-22 Table C5.7 single-plate shear-connection rows, with
  and without a composite slab. Grounding:
  - QFM plan snl-rf18-19-w1 and QFMR1, read from the PDF (pdf 117-118, printed 85-86);
  - ASCE 41-23 9.2/9.3 adopt AISC 342 unmodified.
- How the limit is formed:
  - the CP value is c0 - c1 dbg, not below 0;
  - it is capped at g/dmax - 0.02;
  - each storey takes the smallest capacity of its gravity beams.
- Precedence:
  1. the user value `gravity_system.connection_rotation_capacity_rad`;
  2. HR's `calc_package.json` `gravity_connection_geometry` (`steltic.gravity_conn/1`): by_element end_i/end_j (the
     governing end), then by_group;
  3. the disclosed default: dbg = d, dmax = d/2, g = 0.5 in, with slab. It is an open item.
- A connection type other than single_plate is reported not evaluable.
- The contract with HR Steel was agreed on 2026-12-12 (amendments A1-A5). HR's export comes in a separate steltic PR
  after Ex8 loop 2.
- `nlrha/ch16_params.json`: new block `gravity_system.connection_rotation_limits`. The item-4 note is updated.
- `tests/test_scopefix_c1_unacceptable.py`: the old "not evaluated without a user capacity" test now checks that item 4
  is evaluated by default.
- Tests: `tests/test_rf18_rf19.py`.

## RF-21 `snl offload run` applies the RF-12 order

Ex8: tier 2 ran the NSP on the `po` VM beside the NLRHA shards, so the RF-12 rule (NLRHA first, NSP not run when the
NLRHA fails) did not hold on offload.

- `snl run --rf12-precheck-only <json>` runs only the RF-12 pre-check, writes its result and the step order, and
  stops. No step runs and `snl_run.json` is not written.
- `snl/offload/runner.py`, tier 2 with both the pushover and the NLRHA:
  - `local_rf12_precheck` runs that command on this computer. On a failure it returns not_evaluated, and the default
    order is used.
  - When higher modes are significant, the `po` VM is deferred until the NLRHA aggregation has been merged.
  - `snl.workflow.rf12_skip` then decides. If the NSP is superseded:
    - `po` runs only the remaining steps;
    - no `po` VM is allocated when none are left;
    - the job's `snl_run.json` gets `steps.pushover.superseded` (rule RF-12) and the precheck;
    - the sheet is rebuilt locally.
  - The run record gains `rf12`.
- Tier 1 is unchanged: the remote `snl run` applies RF-12 itself.
- Tests:
  - `tests/test_rf21_offload_rf12_order.py`, against the fake Colab, covers:
    - NOT ACCEPTABLE: no `po` VM;
    - NOT ACCEPTABLE with the DDM: `po` runs the DDM only;
    - ACCEPTABLE: the NSP runs after the NLRHA;
    - not significant: the earlier flow;
    - tier 1;
    - the precheck-only command and its fallback.
  - The offload test fixture returns "not evaluated" for the local pre-check, because the synthetic jobs have no model.
  - The stub `snl` accepts `STUB_NLRHA_VERDICT`.

## RF-23 offload supervision survives a killed runner; a failed poll never stops a VM

Ex8 loop 2 (2026-12-12): memguard killed the local `snl offload run` supervisor because of system-wide memory pressure
it did not cause. Two tier-2 NLRHA VMs kept running unsupervised. An ad-hoc read-only poller had to re-attach to them,
and `snl offload recover` would have stopped a VM it could not reach.

- `snl/offload/runner.py`:
  - `poll_with_backoff`: a failed poll is retried with exponential backoff. After the lost-contact budget it raises
    `LostContact`, and the VM is **left running**: registry `running` with no runner, run record `left_running`, run
    incomplete (exit 6).
    - `VMGone` is raised only when `colab sessions` no longer lists the VM.
    - The former 4-attempt limit, after which the VM was stopped, is gone.
  - `download_with_retry` retries the results download.
  - `run` writes `colab_offload/run_in_progress.json`: run id, bundle hash, tier, options and the RF-21 decision.
  - `prior_run` finds the launched VMs of that run whose runner is gone, and downloaded results never merged.
    - A re-run with the same bundle re-attaches (`Ctx.attach`). `run_slice` skips allocation, bootstrap, upload and
      launch, and polls the existing VM. Results already downloaded are reused.
    - With another bundle, or a live supervisor, it refuses.
  - `attach` (new subcommand `snl offload attach <job> [--session S]`) does the same from the recorded options. With
    `--session`, it handles one VM: download, stop, and merge for single / po.
  - `recover`:
    - polls launched VMs with backoff;
    - stops only VMs that are finished (results downloaded), idle (never launched), or named by the user's explicit
      `--stop-only`;
    - leaves unreachable VMs running, and VMs whose results could not be downloaded.
- `snl/offload/cli.py`:
  - `run`: `--lost-contact-min`, `--retry-backoff-s`, `--retry-backoff-max-s`;
  - `recover`: `--poll-attempts` and the backoff options;
  - new `attach` subcommand.
- memguard is unchanged. The local-tooling half of RF-23 waits for a user decision.
- Tests:
  - `tests/test_rf23_offload_attach.py` (11 tests against the fake Colab), covering:
    - re-run attaches after an emulated abrupt kill, tier 1;
    - `attach` finishes a killed tier-2 run, with only the aggregation VM new;
    - nothing to attach;
    - other inputs refused;
    - no second supervisor;
    - transient poll failures retried;
    - lost contact leaves the VM running, then attach finishes;
    - recover never stops an unreachable VM, then recovers it;
    - recover leaves a running solver, stops an idle VM, and `--stop-only` stops it;
    - `attach --session`;
    - the backoff unit.
  - The fake VM has a `fail_poll` knob.

## RF-26(c) watchdog on every local colab call

Ex12 loop 1 (2026-12-12): during the tier-1 aggregation, the RF-13 join exec (`colab exec ... --timeout 0`) printed
"RuntimeError: Connection was lost." and `colab.exe` then stayed alive with no I/O. The runner's transient-drop retry
fires only when the exec exits, so it never ran; the run stalled until the process was killed by hand 10 min later.

- `snl/offload/colab.py`: `ColabCLI.invoke` starts every colab process (streamed or captured) under a watchdog.
  - It kills the local process tree (Windows `taskkill /T`, POSIX process group) and raises `ColabHung` (a
    `ColabError`) in two cases:
    - the CLI's "Connection was lost" error line is printed and the process has not exited 15 s later;
    - no output for the idle bound. The default is 5 min (`$SNL_COLAB_IDLE_MIN`); upload and download use 20 min
      (`$SNL_COLAB_TRANSFER_IDLE_MIN`).
  - The wall-clock timeout kills the tree too.
  - `_retry` treats `ColabHung` as a transient drop.
  - `stop` turns a watchdog kill into rc 124 and confirms from the listing.
  - The VM is never stopped by the watchdog. The RF-23 poll backoff, `LostContact` (left running) and `VMGone`
    semantics are unchanged.
- `snl/offload/runner.py`: `colab_client(config, opts)` builds every real client with the run's bounds; `attach`
  carries overrides.
- `snl/offload/cli.py`: `--colab-idle-min` and `--colab-transfer-idle-min` on `run`, `recover`, `attach` and `stop`.
- `snl/offload/remote.py`:
  - The bootstrap, join, poll and partial scripts print `[vm alive]` every 60 s, so long silent steps are not killed.
  - The join is idempotent: if the parts are gone and the joined bundle matches the byte count and sha256, it reports
    ok with `already_joined`.
- No other module starts a colab process; a test checks this.
- Tests: `tests/test_rf26c_colab_watchdog.py` (15 tests against `tests/offload_fakes/fake_colab_cli.py`, which gains
  the hang modes lost / hang / hang_child / beat), covering:
  - "Connection was lost" then a hang: killed and retried;
  - a silent exec: killed and retried;
  - the whole process tree is killed;
  - a chatty call is not killed;
  - an always-hung call raises after 3 attempts, never a stop;
  - the poll keeps the RF-23 `LostContact` semantics, and recovers after one hang;
  - a hung stop returns rc 124;
  - the wall-clock timeout still applies;
  - the regex;
  - join idempotence;
  - the heartbeats;
  - the options and the environment default;
  - no bypass of the wrapper.
- Not included: `snl offload attach` adopting a run that has no `run_in_progress.json` (runs started before PR #33).
  It is still open.

## RF-E memory-flat pushover test skipped off Linux

`tests/test_nl_pushover_fixes.py::test_static_analysis_reuses_objects_memory_flat` reads the resident memory from
`/proc/self/status`. It failed on every Windows full-suite run (FileNotFoundError) and was carried as a known baseline
failure. It is now skipped when the platform is not Linux or `/proc/self/status` is absent, and the skip reason says so.
It still runs on Linux (the Colab VMs and CI).

## RF-F every finished NLRHA record leaves its line in the run log

In Ex8 loop 1, shard n1 was missing 2 of its 30 per-record result lines in `snl_run.log`, although `r<i>_mXm.pkl` and
`r<i>_mYm.pkl` were present. Both missing lines belonged to the record that finished last in its mass placement.

Cause: the line is printed inside a spawn pool worker. Its stdout goes to a file and is therefore block-buffered, and
leaving the `with Pool()` block terminates the workers, so the buffered output of the last record was discarded.

- `nlrha/run.py`: the per-record line is printed with `flush=True`.
- `nlrha/cli.py`:
  - `_indexed_call` flushes the worker's stdout and stderr before the result returns to the parent.
  - The parent writes its own `[nlrha]<placement> record done i/n: r<i><suffix> <label> <status> max drift X/Y (s)`
    line for every collected result, with `saved` when the record file was written. This line does not depend on the
    worker's console.
- Tests: `tests/test_rf_f_record_log_lines.py` (3 tests).
  - A real spawn pool with stdout redirected to a file loses a worker line without the fix and keeps all 8 with it.
  - The format of the parent line, including a malformed result.
  - The flushes are present.

## RF-A NSP concurrent with the NLRHA, push directions in parallel (user decision 2026-12-14)

The user asked for the pushover to run alongside the NLRHA. On Ex8 the four push directions in series took about 4 h,
longer than the NLRHA window.

- `snl/cli.py` (`snl run`, default `--nsp-mode concurrent`):
  - The RF-12 pre-check still runs first and is disclosed.
  - The pushover then starts in the background (`_start` / `_finish`, process tree; console in
    `snl_run_pushover.log`) and runs while the NLRHA runs.
  - After the NLRHA, `workflow.rf12_discard` decides. On NOT ACCEPTABLE the NSP result is discarded, "run concurrently,
    discarded: NLRHA failed (RF-12)" (`steps.pushover.superseded.discarded`), and a push still running is stopped. On
    ACCEPTABLE, or an NLRHA that did not finish, the NSP keeps its verdict.
  - `--nsp-mode sequential` keeps the RF-12 order.
  - `--nsp-workers` (default 4) sets the push directions run at once. `workflow.worker_split` keeps the NLRHA pool at
    `--parallel` when both fit in the CPU count, else gives it the CPU count minus the NSP workers (8 vCPUs: 4 + 4).
- `pushover/cli.py`: `run_directions(workers=N)` pushes the directions in parallel, one spawn process each
  (`_one_direction`: model, push, torsion, per-direction results). Results are written as they arrive, in `--dirs`
  order. New option `--direction-workers` (default one per direction).
- `snl/compare.py`: a discarded NSP is shown as "discarded" and never used (`snl report` keeps it).
- `snl/offload/runner.py`:
  - tier 2 starts the `po` VM with the shards (`rf12.mode = concurrent`, from the pass-through `--nsp-mode`) and
    discards the NSP after the aggregation on NOT ACCEPTABLE (job `snl_run.json` + local sheet rebuild);
  - the aggregation bundle is read back from the uploaded bundle (`bundle_members`). Before this, a `po` VM that
    finished first and merged its DDM block into `design/calc_package.json` made the aggregation staging refuse
    ("changed after the bundle was planned").
- Tests: `tests/test_rf_a_nsp_concurrent.py` (11 functions, 12 cases), covering:
  - the worker split;
  - the discard rule;
  - concurrent start, and the NSP kept on a pass;
  - the NSP discarded and stopped on a fail, and kept by `snl report`;
  - sequential mode;
  - a real background start and stop;
  - directions in separate processes that overlap, with the same curves as the serial run;
  - the CLI default;
  - tier 2: `po` allocated before `agg`, discard with the pre-check significant and not significant, the NSP kept on a
    pass with the DDM merged.
  - The RF-12 / RF-21 / RF-5 order tests now pass `--nsp-mode sequential`.

## RF-B NSP plateau-accepted maximum (user request 2026-12-14)

On Ex8 loop 3 the +X push spent about 37 of its 64 min halving the step at the peak (V/Vmax 0.999-1.000) and gained
0.01 in of roof displacement.

- `pushover/nonlinear_model.py`: `plateau_settings`, `initial_stiffness_K0` and `plateau_check`.
  - Once V >= 0.98 Vmax and the secant tangent over the last >= 3 converged steps (and >= dU0) is <= 10 % K0, a stalled
    push stops after 3 consecutive halvings.
  - The maximum is accepted and recorded in `run["plateau"]` and the stop reason.
  - The B11 rule elsewhere, the tail ladder, the time limit and every shortfall rule are unchanged.
  - 10 % rather than the proposed 5 %: all four Ex8 loop 3 pushes stalled on a 7.5-9 % K0 hardening tangent, where 5 %
    would never have fired.
- `pushover/postprocess.py`:
  - `target_shortfall` words a plateau stop before delta_t as such (numerical, NOT EVALUATED, never extrapolated);
  - `nsp_target` adds `plateau` and `plateau_note`, which say whether the stop falls short of the required 1.5 delta_t.
- `pushover/cli.py` and `pushover/report_supplement.py`: a console line, `directions.<d>.plateau` in the package, and
  the settings item in the report.
- Tests: `tests/test_rf_b_plateau.py` (10), covering:
  - a plateauing stall stops at the 4th consecutive halving (more than 3), and the same stall without the rule at the 9th;
  - a still-rising curve (elastic and early post-yield) is not cut short;
  - an unstalled push is unchanged;
  - synthetic curves: the 10 % / 5 % calibration, rising, softening past the peak, just past the peak;
  - the window against round-off;
  - settings validation;
  - the plain shortfall statement;
  - the report and package disclosure.

## RF-22 per-hinge-end AISC 342-22 C5.4a.1.a.1 modifiers

`beam_flexure.modifiers` could target a section only, but the C5.4a.1.a.1 conditions belong to a joint (a, b) or a
span (d), and one beam section frames into joints that meet them and joints that do not. A job file therefore had to
apply x0.8 for (b) to every FR hinge of a section (conservative, possibly a false CP failure).

- New `pushover/joint_modifiers.py`: `plan(pkg, prm, PG)` computes (a), (b), (d) for every FR beam end (beam end not
  released about the major axis, framing into a column) from the package joints:
  - (a) Eqs. C5-15 to C5-19 with tcf, bbf, tbf and the continuity-plate thickness from HR's
    `capacity_design.continuity_plates.by_joint`;
  - (b) Eq. C5-20 with V<sub>PZ</sub> by Eq. C5-21 (sum of S F<sub>ye</sub> of the FR beams about the same axis, mean
    d<sub>b</sub>, L<sub>CL</sub> = centre-line span (interpretive step, disclosed: AISC 342-22 does not define it for
    C5-21), d<sub>c</sub>, h<sub>avg</sub> of the columns above and below) and V<sub>ye</sub> by C4.3a / AISC 360-22
    J10.6(a) (F<sub>ye</sub>, t<sub>p</sub> = web + HR doubler, P<sub>UF</sub> = the column's P<sub>G</sub>); not applied
    when panel zones are modelled explicitly (scissors);
  - (d) L<sub>cf</sub>/d<sub>b</sub> with L<sub>cf</sub> = clear span between column flanges.
  Grounded: plans rf-c3-SNL-001 (C5.4a.1 incl. the nonlinear clause C5.4a.1.a.2, pdf 108: cumulative, no 1.0 floor;
  Eq. C5-21, C4.3a, J10.6) and rf-c3-SNL-002 (L<sub>CL</sub>, L<sub>cf</sub>, C5-15..C5-19 symbols, t<sub>p</sub>).
- `hinge_models.beam_hinge(..., end=, joint_info=)`: the FR hinge of each end gets its own product. A file modifier of
  condition a / b / d is replaced where the joint data give the value and used only where they do not; with neither,
  (a) / (b) take a conservative x0.8. Each hinge's flags say which source was used ("RF-22 computed ..." /
  "RF-22 fallback (...)"). Modifiers may now target `elements` (+ `end`), `joints` / `end_nodes`, and carry
  `condition`. `beam_flexure.joint_modifiers = "section"` keeps the earlier behaviour; default `"computed"`.
- `nonlinear_model` (IMK path, RBS 7-segment path, `fbc_concentrated` path) and `fibre_model` (monitoring) use the
  per-end specs; `stats.joint_modifiers` records the mode, the number of FR ends and how many fell back.
- `package_reader.pz_doublers`: HR's label form "L1 interior joint, column W14X730, beams W36X302 + W36X302" was read
  with the column and the beams swapped (no doubler record ever matched, so the scissors panel zones used the global
  fallback). Fixed; the earlier shape-order fallback stays for the "conn-...-beam-column" form.
- Behaviour change (disclosed): FR beam hinges of every job now carry the computed (a), (b), (d) by default. On a
  14-storey SMF package with 332 FR ends: (b) met at 61 ends, not met at 221, not computable at 50 (weak-axis joints or
  no matching HR doubler record: fallback to the file's x0.8); (d) replaces the file's section-level value.
  The analysis code changes, so saved NLRHA records are re-run on `--resume` (code fingerprint).
- Tests: `tests/test_rf22_joint_modifiers.py` (one-sided joint outside the band and two-sided inside it, with the
  hand Eq. C5-21; computed replaces the file modifier; fallback to the file modifier and to x0.8; weak-axis joint;
  continuity-plate conditions (ii)/(iii) and the missing record; section mode and the new targets; scissors skips
  (b); (d) short span; the HR label form).


## RF-32 column-base connections: elastic base springs, every base action force-controlled

The nonlinear models fixed every base rigidly and checked nothing at the base connection itself. The HR engine
now exports the designed column bases (schema `steltic.base_conn/1`, calc_package `base_connections`, mirrored in the
BIM package `design_context.base_connections`; HR RF-31). SNL reads that block. Classification (grounded: QFM plans
rf-c3-SNL-003, -004, -005, PDF readings):

- AISC 342-22 C5.4a gives nonlinear acceptance criteria for FR (Table C5.5) and PR (Table C5.7) beam-to-column
  connections only. C5.5 sends base-plate, anchor-rod and weld limit states to the PR end-plate linear m-factors only.
  ASCE 41-23 7.5.1.1: an action without acceptance criteria is force-controlled. **Every base-connection action is
  therefore force-controlled.** Lower-bound strengths Q_CL (C5.4b.1, C5.3b.2).
- **Base model.** One elastic rotational spring per restrained axis (`zeroLength`, `uniaxialMaterial Elastic`), not
  strength-limited, with K_theta "by analysis" per C5.2b. HR exports commentary Eq. C-C5-1, K_theta = M_CE / 0.005,
  labelled "commentary, no design authority", unless a tested or user-supplied value is recorded (`K_basis_kind`).
  The translational and torsional restraints stay as in the package.
- **NLRHA** (`nlrha.run` and `nlrha.acceptance`). The gravity state (Q_ns) and, at every committed step, the most
  utilised concurrent instant (P, M per axis, resultant V) for flexure, anchor-rod shear and AISC 360-22 J3.8
  combined tension and shear are recorded. ASCE 7-22 16.4.2.1 is then applied on the suite statistic, using
  Eqs. 16.4-1 and 16.4-2 with D and 0.5 L split from Q_ns as for the columns.
  - Exception 2 (Eqs. 16.4-3 and 16.4-4, E_mc = 1.1 R_y F_y Z of the column, AISC 341-22 D2.6c(b)(1)) applies to an
    axis whose column end above the base carries a modelled flexural hinge. The lower of the two checks is used.
  - Strength side as printed in 16.4.2.1 (plan nlfix-nlrha-001 q1): phi B R_n, R_n = nominal strength of the
    material standard (AISC 360-22 with the specified properties, the block's lower level), B = 1.0. Action class
    `force_controlled.action_class.base_connections` defaults to critical: every limit state at its own AISC 360-22
    phi (J8 bearing 0.65, F11 plate 0.90, J3.7 rods 0.75, J2 weld 0.75, read from the export) inside the stress block
    at the concurrent axial force (`conn_moment`, the contract's mechanics on the exported geometry; reproduces the
    HR design phiMn and the nominal M_P grid). Ordinary is 0.9 R_n and Noncritical 1.0 R_n. A base whose exported
    geometry is incomplete gets an open item for the Critical flexure instead of a check.
  - Per-record exceedances count under 16.4.1.1 item 3, Critical and Ordinary only.
  - Base-connection failures enter `force_controlled_ok`.
- **NSP** (`pushover.nonlinear_model.pushover`, `pushover.cli.base_connections_nsp`). Base forces are recorded at
  every step. At delta_t, ASCE 41-23 7.5.3.2.3 Eq. 7-41 is applied: gamma chi (Q_E - Q_G) + Q_G <= Q_CL, with
  gamma chi as for the columns (capped at 1.5, repeated with 1.0) and phi = 1.0. Exception 1 of 7.5.3.2.3 is not
  applied. A failure fails the level verdict.
- **Open items.** A concrete-governed anchorage action without a source-backed strength (status `not_evaluated`,
  "ACI 318 not in corpus") is an open force-controlled item and is **never a pass**:
  - NLRHA verdict INCOMPLETE (not_evaluated entry);
  - NSP level verdict "not evaluated" where it would otherwise pass;
  - a redesign row `base_connection_not_evaluated`.
- **Columns.** C3-9 to C3-11 at the column base are unchanged and counted exactly as printed.
- **Redesign.** `redesign.suite_targets` emits `force_controlled_base_connection` rows (node, column, component,
  D/C, demand, capacity) beside the column targets.
- **No block, or block unusable.** The package's rigid restraint is kept and disclosed (stats, report, verdict notes)
  when any of the following holds:
  - no block (rigid base, disclosed);
  - schema not `steltic.base_conn/1`;
  - `base_connections.mode = "rigid"` (hinge_params or job file);
  - per node: entry not `designed`, xyz more than 1 in away from the model node, column, dof_map or fixity
    disagreeing with the model, or no K_theta.
- Record key. The `base_connections` block, and HR's panel-zone and continuity-plate records (RF-22 follow-up),
  enter the NLRHA record key, so a changed HR design re-runs the saved records.
- Not changed. The elastic models (`build_elastic`, the P-G replay) and the DDM (`steltic_ddm.model_gmnia`) keep the
  package fixity. Disclosed as open; not in this scope.
- Tests: `tests/test_rf32_base_connections.py`, 24 tests. The block fixture
  `tests/fixtures/base_conn_block_3a948bb.json` comes from the HR engine at 3a948bb. Coverage:
  - plan, missing, schema, rigid mode and per-node rejections;
  - spring DOF release, and M = K_theta x theta in OpenSees;
  - builder stats;
  - rod tension and J3.8 against the HR design numbers;
  - the printed strength (phiMn and rod tension of every HR design case, the nominal grid), incomplete geometry,
    critical vs ordinary vs Q_CL, Exception 2, and a hand calculation of 16.4-1 and 16.4-2;
  - the NLRHA rows, verdict and item-3 hits, the noncritical class, redesign rows, and unchanged column checks;
  - Eq. 7-41 and the NSP level verdict;
  - a short NLRHA and push on the frame;
  - the live engine block (STELTIC_ENGINE_DIR with the RF-31 export; skipped for an older engine);
  - the report sections.

## RF-29 Colab offload fleet: as many workers as analyses (user decision 2026-12-14)

The user's next jobs take the fastest route regardless of cost, so the offload now aims for one worker per analysis
instead of one or two VMs.

- **Goal, once per job** (`snl/offload/fleet.py`: `GOALS`, `resolve_goal`, `record_goal`):
  - `--goal fastest | throughput | cost`.
  - The goal is read from the nearest `JOB_RECORD.json` (`offload.goal`; the walk-up stops at `$SNL_JOBS`) and recorded
    there.
  - Without a goal the run allocates nothing, prints "GOAL NEEDED" and exits **7** (`RC_GOAL_NEEDED`), so the agent
    asks its coordinator.
- **Target** (`target_workers`): NLRHA records × placements still to run, + 4 for the NSP directions. That is 59 for
  11 records × 5 placements, and 15 for the centre placement only.
- **Allocator** (`Allocator`, `plan_requests`):
  - Requests go out in parallel rounds. Each round asks for accelerators while the need exceeds what the CPU types can
    still supply (the smallest that closes the gap, else the largest), then whole CPU VMs, cheapest per vCPU first.
  - `cost` uses CPU types only. `throughput` shares the per-type caps across jobs through the slot registry.
  - Refusals:
    - precondition failed is a hard cap (the registry records the held count);
    - a type refused while none of it was held is asked for again at the top-up;
    - HTTP 503 is retried once after `--retry-503-s`;
    - a hang or timeout skips the type, and `colab sessions` is checked so a late assignment is stopped.
  - The fleet starts short, and a background top-up runs every `--topup-s`.
  - Every attempt is logged.
- **Queue** (`Fleet`):
  - One item per record × placement, plus the NSP (4 workers) and the aggregation.
  - Longest first (`item_durations.json`, reference seconds) on the fastest free slot. The per-type speed table and
    the CPU-model overrides carry measured or unverified flags.
  - Late VMs join. A lost VM (not listed, or unreachable for `--vm-lost-min`) has its items requeued. A failed item is
    retried once.
  - Idle VMs are stopped, except the cheapest one, which is kept for the aggregation.
- **Run** (`snl/offload/fleet_run.py`):
  - local item plan (`nlrha run --plan-only`);
  - items run on the VM with `nlrha run --only-records --only-placements --compute-only`, through `snl run` and
    `SNL_NLRHA_ONLY_PLACEMENTS` / `SNL_NLRHA_COMPUTE_ONLY`;
  - records copied home as items finish;
  - the RF-10 resume-only aggregation on a kept VM;
  - the RF-12 discard (a running NSP item is removed);
  - RF-21 sequential mode;
  - stop-and-confirm of every VM;
  - RF-23 attach adopts the live fleet VMs.
  - `recover` and `stop` handle `fleet:` VMs: finished items are pulled, and a VM with running items is left running.
- **VM facts** (`remote.py`): `cpu_model` and `threads_per_core`. New `fleet_launch_script` / `fleet_poll_script` (one
  folder per item, idempotent launch, finished items packed at each poll).
- **Pins** (`pins.py`, live smoke finding): the VM's `git fetch --depth 1 origin <sha>` needs the full sha (exit 128 with an
  abbreviated one), so an abbreviated `--pin` or recorded pin is expanded from the local checkout, or refused.
- **Live smoke findings (fixed):**
  - a VM that cannot be prepared is not a refusal: a bootstrap command failure, or a second failure of the same class,
    stops the run (`failed`, exit 1, `fleet.fatal`, `fleet.prepare_failures`); the type is not asked for again; the
    run says when it is waiting with no VM;
  - SIGTERM / Ctrl-Break are a cancel, so the record is written;
  - `snl run` passes `--only-placements=-X` (the `=` form: argparse reads `-X` as an option);
  - one `--record-budget-s` (the time limit wins, as before).
  - the no-VM deadline (`--alloc-wait-min`) runs from the last usable VM: a type answering 503 after about 200 s no
    longer holds a run open indefinitely;
  - console lines are line-buffered (a redirected log shows them at once); a 503 is echoed as "capacity shortage";
  - the aggregation stays on the faster of equal-cost idle VMs; VM records carry granted / ready times.
- **S8:** a dead runner's VM that was never confirmed stopped counts as a slot holder for up to 24 h
  (`slots._foreign`, `DEAD_RUNNER_HOLD_S`); before, only VMs of a live runner were counted.
- **Open item S7:** no cost estimate is printed before allocation (the README table and the end-of-run
  `fleet.cu_estimate` exist).
- **Tested offline only:** the fleet's handling of "precondition failed" and of a hung or timed-out `colab new`.
- **Measured speeds (live smoke test, 2026-12-14):**
  - G4 1.50 × the High-RAM AMD at light load (1.44–1.59, n = 5; full load not measured, about 1.2 expected);
  - High-RAM on a Xeon host 0.60 at full load (was an estimate of 0.80).
  - Both are now `speed_verified`; the longest items go to the G4 when it is granted.
- **Registry** (`slots.py`): per-type caps (`types`, `hold`, `type_refusal`). Holders live until stopped. Nested job
  folders are found (`settings.find_offload_registries`, also used by `sweep`).
- **CLI** (`snl offload run`):
  - `--tier auto|fleet|1|2|classic`, where `auto` = the fleet when the NLRHA is in the steps, and `classic` = the
    earlier automatic tier 1/2 choice;
  - `--goal`, `--max-vms`, `--type-cap TYPE=N`, `--fleet-types`, `--topup-s`, `--retry-503-s`, `--fleet-poll-s`,
    `--vm-lost-min`, `--new-timeout-s`.
- **`nlrha run`:**
  - `--only-placements`;
  - `--compute-only` (records saved, no aggregation);
  - `--plan-only FILE` (the item list with the already-saved records found by their keys).
- **Docs:**
  - docs/README_offload.md, "Getting the most CPUs on Colab": the goal, the target, the priority table with caps,
    vCPU and CU/h, the speed table, why there is no probe, refusal handling, example fleets, wall time and CU, and
    what is unverified (G4 and TPU availability, G4 speed at full load);
  - contract/OFFLOAD_START.md;
  - the packaged offload skill (exit 7: ask the coordinator);
  - a PRODUCT_DEFAULTS row.
- **Tests:**
  - `tests/test_rf29_fleet.py`: planning, goal and exit 7, priority allocation with caps, precondition / 503 / hang,
    a refused type joining late through the top-up, a lost VM requeued, longest first and the fastest slot, retry and
    double failure, saved records skipped, the NSP with the RF-12 discard, recover / attach / stop of a killed fleet,
    nested sweep, and the snl / nlrha item options.
  - The fake Colab (`tests/offload_fakes/fake_vm.py`) gained per-type caps, 503s, hangs, VM loss and per-type VM facts.
  - The stub `snl` runs compute-only items.
  - Earlier offload tests that relied on `auto` meaning one VM now pass `--tier 1`, or `--tier classic` for the RF-17
    automatic fallback.
