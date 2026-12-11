# NL scope fix, December 2026 (job nl-method-summary)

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
