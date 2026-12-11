# NL scope fix, 2026-12 (job nl-method-summary)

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
