# steltic_nonlinear scope fix, December 2026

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
