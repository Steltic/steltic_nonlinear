# steltic_pushover — Pushover Analyst for the Steltic Grok Bot set

Turns a finished **Steltic** HR design package (AISC 360/341, elastic OpenSees model) into a
**nonlinear static (pushover) supplement**: converts `model_opensees.py` to a concentrated-plasticity
model, pushes it in X and Y with a first-mode pattern and P-Δ, evaluates the capacity curve to the
ASCE 41 nonlinear static procedure (target displacement, component acceptance IO/LS/CP, mechanism) and
FEMA P-695-style overstrength/ductility, and writes `pushover_report.html` next to `report.html`.

It is meant to be driven by a Grok Bot, **Pushover Analyst**, that sits next to Query file
manager / HR Steel App / CFS Steel App / DDM Steel App (see `prompts/bootstrap_prompts.md`). The bot supplies the
one thing this code refuses to invent: the component modelling parameters and acceptance criteria,
retrieved verbatim from ASCE/SEI 41-23 → ANSI/AISC 342-22 through Query file manager.

> **Prototype. Not for construction.** `pushover/hinge_params.json` is the template: `verified: false` and every
> value listed in its group's `unverified` list; every report carries a red banner naming the values the user has
> not supplied and verified against the licensed standards. All results must be independently checked and sealed by a licensed PE.

```
Steltic package (zip / folder)                      pushover/
  report.html  cfg.py  model_opensees.py   ──►      package_reader   parse (never exec) the elastic model + basis
  design/calc_package.json, member_schedule.csv     hinge_models     a,b,c / IO,LS,CP from hinge_params.json
                                                    nonlinear_model  fibre forceBeamColumn members (default) or IMKPeakOriented springs (--plasticity imk), per-section Fy/Ry, gravity, modal pattern, push
                                                    postprocess      ASCE 41 idealisation, δt (BSE-1N/2N), μmax, P-695 Ω, μT, acceptance
                                                    report_supplement pushover_report.html + pushover_package.json + curves
                                                    viewer3d         pushover_viewer_3d.html (Steltic viewer bundle)
```

## Install

```bash
git clone <this repo> && cd steltic_pushover
python3.12 -m venv .venv && . .venv/bin/activate      # openseespy: Python 3.10–3.12 only
pip install -e .
python -m pushover inspect examples/SMF6_B02           # read-only look at the example package
python -m pushover run examples/SMF6_B02 --site-class D   # ~5-10 min -> examples/SMF6_B02/pushover/pushover_report.html
```

## 3-D viewer (pushover_viewer_3d.html)

Every run also writes **`pushover_viewer_3d.html`** — a self-contained, interactive 3-D viewer in the style of Steltic's own
`viewer_3d.html` (three.js r128 vendored, MIT; no network, opens from disk). It is one of the three viewers of the
**Steltic viewer bundle** (Pushover · NLRHA · DDM): the same geometry, orbit controls, dark engineering palette,
component-state colours and panel layout in all three, so an engineer can open Steltic's viewer and the three analysis
viewers side by side and read the building the same way in each.

The capacity curve is the scrubber: drag along V–δroof (or the Time slider / ▶ play) and the building takes the
recorded shape at that step with every hinge and brace coloured by its ASCE 41 state (elastic / yielded / > IO / > LS /
> CP / beyond b; braces: buckled Δ > Δc, tension yield). Buttons jump to δt BSE-1N, δt BSE-2N, Vmax and the end of the
push; the chart carries the idealised bilinear curve, the design base shear V (R-reduced) and the wind base shear as
reference lines. Right panel: values at the step, story drift bars, component census, NSP summary (Te, Sa, δt,
μstrength ≤ μmax, Ω, μT, worst D/C at each hazard level).

Common to the bundle: drag to orbit, right-drag / shift-drag to pan, wheel to zoom, click a member for its data
(section, level, state, Steltic governing combination and demand), `R` resets the camera, space plays / pauses, the
Plan / Elev X / Elev Y buttons snap the view, the Deformation slider scales the rigid-diaphragm shape, and the Show
toggles hide columns / beams / braces / slabs / supports / undeformed ghost. Component states use one palette everywhere:
grey elastic · yellow yielded · purple brace buckled · amber > IO/LS · red > CP · dark red beyond the valid range b.
**Hinge dots** — solid camera-facing discs at the member ends (braces: mid-length) wherever a plastic hinge has formed
at the shown step; dot colour follows the state, or `red = any plastic hinge` from the Hinge dots selector. The legend
sits under the right-hand panel; the member info box opens bottom-left.

**Module selector / bundle hub.** The strip at the top of the left panel (Steltic · Pushover · NLRHA · DDM) is a
selector: the current module is highlighted, the others are clickable links to the sibling viewers when those files
exist next to this one (`viewer_3d.html`, `pushover/pushover_viewer_3d.html`, `nlrha/nlrha_viewer_3d.html`,
`ddm_viewer_3d.html`, checked when the page opens) and greyed out with a strike-through when they do not. Every run also
writes **`steltic_viewer_bundle.html`** in the package root — one page with the four viewers in tabs (each loaded on
first use and kept alive, so flipping is instant); modules missing from the folder are greyed out there too, and the
module strip inside each embedded viewer switches the tab. The `⧉` chip in a standalone viewer opens the hub.

## Component parameters: the ASCE 41-23 / AISC 342-22 schema

`hinge_params.json` is read at run time (`--params my_file.json` for a project copy -- keep the repository file the
template). The user verifies every component value against the printed standard in a manual step and supplies it
in the job copy. The schema (`"schema": "ASCE41-23/AISC342-22"`, see the file's `_README` and
`pushover/params_schema.py`):

- **Printed form accepted.** A cell may be written as the table prints it -- `"9 θy"`, `"0.25 a"`, `"a"`,
  `"0.75 b"`, `"b"` (Tables C2.2 / C3.6), `"1.5 Δc"`, `"0.7 n Δc"`, `"n Δc"` (Table C3.4) -- or in the field form
  (`a_over_thetay`, `IO_frac_of_a`, `LS_frac_of_a`/`_of_b`, `CP_frac_of_a`/`_of_b`, `IO_over_dc`, `LS_frac_of_n` ...).
  Table C2.2 line 1 IO = 0.25 a = 2.25 θ<sub>y</sub> is therefore representable.
- **Both printed lines, row chosen per section.** `beam_flexure` (`"mode": "member"`, Table C2.2) and
  `column_flexure` (Table C3.6) carry `rows.highly_ductile` and `rows.non_moderately_ductile`. Each section is
  classified by its own flange and web slenderness against AISC 341-22 Table D1.1b (R<sub>y</sub>F<sub>y</sub> →
  F<sub>ye</sub>, α<sub>s</sub>P<sub>r</sub> → P<sub>G</sub>; web case 11 for moment-frame members, case 14 otherwise)
  and line 3 is applied: linear interpolation for each element, lowest value used. There is no "moderately
  ductile" row and the system never selects the row. Without line 2 a non-highly-ductile section gets the flat
  `noncompact_reduction` / `non_highly_ductile_reduction` -- flagged in the hinge and reported UNVERIFIED.
- **FR connections.** `"mode": "fr_connection"` = Table C5.5: `a_expr` in `h, tw, bf, tf, Lb, ry, L, d`, `a_max`,
  `b_abs`, `c_residual`, `IO_frac_of_a`, `LS_frac_of_b`, `CP_frac_of_b`, `Lb_over_ry` or `Lb_divisor`, optional
  `rbs_c_frac_bf` / `rbs_c_in` and a `modifiers` list (`factor`, `why`, optional `sections`) for C5.4a.1.a.1.
  **Per hinge end (RF-22).** With `beam_flexure.joint_modifiers = "computed"` (default) the engine computes the
  C5.4a.1.a.1 conditions (a) continuity plates (Eqs. C5-15 to C5-19), (b) panel zone (0.6 <= V<sub>PZ</sub>/V<sub>ye</sub>
  <= 0.9, Eq. C5-21 with C4.3a / AISC 360-22 J10.6(a)) and (d) L<sub>cf</sub>/d<sub>b</sub> for every FR beam end from
  the package joints (`pushover/joint_modifiers.py`; HR's `capacity_design.continuity_plates` / `panel_zone` records give
  the plate and doubler thicknesses). The nonlinear clause C5.4a.1.a.2 makes the modifications cumulative with no 1.0
  floor. A file modifier may carry `condition` (`"a"`-`"d"`, else read from a "C5.4a.1.a.1(x)" citation in `why`) and
  target `sections`, `elements` (+ `end` `"i"`/`"j"`) or `joints` / `end_nodes`. A computed value REPLACES the file
  modifier of the same condition at that end; the file modifier, else a conservative x0.8 for (a) / (b), is used only
  where the joint data are missing (weak-axis joint, no HR record for a needed plate or doubler), and every end's
  hinge flags say which source it used. (c) stays per section (ductility class). L<sub>CL</sub> of Eq. C5-21 is not
  defined in AISC 342-22; the Chapter C5 Symbols entry (centre-line length between joints) is used and disclosed.
  `joint_modifiers = "section"` keeps the earlier section-level behaviour (with the new targets).
- **Columns.** Expressions in `h/tw`, `L/ry`, `PG/Pye` (line 2 may also use `bf`, `tf`), caps `a_max`/`b_max`,
  `Mpce_axial_reduction` = AISC 342-22 Eqs. C3-5/C3-6 `min(1 - PG/(2*Pye), 9/8*(1 - PG/Pye))`. A file that still
  carries the superseded `1.18*(1-PG/Pye)` (Commentary Eq. C-C3-5) is corrected by the engine and flagged.
  **Minor axis (NL-R2-32).** IMK columns get an independent uniaxial minor-axis (y) spring at every hinged end, in the
  same `zeroLength` as the major spring (no biaxial interaction in the springs): M<sub>pcey</sub> by AISC 342-22
  C3.4a.2.a.1 Eqs. C3-7/C3-8 (wide-flange Exception, κ = 1; override `Mpce_axial_reduction_minor`) or Eqs. C3-5/C3-6
  with M<sub>pey</sub> for rectangular HSS, M<sub>pey</sub> = F<sub>ye</sub> min(Z<sub>y</sub>, 1.6 S<sub>y</sub>) (W) /
  F<sub>ye</sub> Z<sub>y</sub> (HSS), θ<sub>y</sub> by Eq. C3-15 with I<sub>y</sub>; a, b, c and IO/LS/CP of Table C3.6
  (the table is not axis-specific) and the same deformation acceptance. `"minor_axis_hinge": false` keeps the minor
  axis elastic (the earlier model). Not on the L2 ConcentratedPlasticity path; fibre models yield about both axes.
- **Braces.** `brace_axial` `"mode": "table_C3_4"` = Table C3.4 buckling braces: `compression` / `tension` with
  `n_expr` in `lam_ratio` (λ/λ<sub>hd</sub>) and `slend` ((L<sub>c</sub>/r)/√(E/F<sub>ye</sub>)), `f`, `IO`, `LS`, `CP`
  (printed), `tension_only` (note [d]). Measures (final 2026-12-11, Table C3.4 and C3.4a.1.b): d = nΔ is a TOTAL axial
  deformation (the backbone and the valid range b); IO / LS / CP are PLASTIC axial deformations, judged as total − Δy
  with Δy = Δ<sub>C</sub> / Δ<sub>T</sub> of Eqs. C3-2 / C3-1 (P<sub>CE</sub> = F<sub>cre</sub>A<sub>g</sub>,
  T<sub>CE</sub> = F<sub>ye</sub>A<sub>g</sub>, L<sub>c</sub>). The reported limits are Δy + the table value because the
  monitors record the total deformation. Basis of Δ (user decision 2026-12-11, "Yes, use Eq. C3-2"): every Table C3.4
  multiple (d, IO, LS, CP, the backbone plateau) is of Δ<sub>C</sub> = P<sub>CE</sub>L<sub>c</sub>/(EA<sub>g</sub>) /
  Δ<sub>T</sub> = T<sub>CE</sub>L<sub>c</sub>/(EA<sub>g</sub>), and the backbone buckles at P<sub>CE</sub>.
  `Pcr_expected_factor` is removed from the template and ignored if supplied (flagged); 1/0.877 remains only in the
  AISC 341-22 F2.3 capacity-limited brace force (min(R<sub>y</sub>F<sub>y</sub>A<sub>g</sub>, F<sub>ne</sub>A<sub>g</sub>/0.877)) used for
  the column mechanism bound. Where the work-point element length L differs from L<sub>c</sub>, the truss keeps
  EA<sub>g</sub>/L, its elastic part P<sub>CE</sub>L/(EA<sub>g</sub>) is subtracted, and the plastic allowances stay in
  Δ<sub>C</sub> units on L<sub>c</sub> (not scaled by L/L<sub>c</sub>): d (total) = elastic part + (n − 1)Δ, limits =
  elastic part + table value; with L = L<sub>c</sub> these are the printed nΔ and Δ + table value. The NSP also fails a level where a brace passes d at δ<sub>t</sub>
  (`nsp.brace_range_check`, default true). `"acceptance_measure": "total"` restores the earlier comparison of the total
  deformation with the plastic limits. The old stocky/slender ASCE 41-17 form is still read but always reported
  UNVERIFIED. Buckling-restrained braces: `brb_axial` (Table C3.3; acceptance as TOTAL axial deformation Δy + plastic).
- **Per-section material (`material_map`, scope fix B5).** F<sub>y</sub> and R<sub>y</sub> are resolved per member, in
  this order: `material_map.by_tag` (element tag), `material_map.by_section` (label), the grade the HR package records
  for that label in `cfg.py` `materials`, the package's class rows (wide-flange shapes, rectangular / round HSS, pipe,
  built-up box), and last the previous defaults (`material`; the HSS groups / A500 / A53; built-up box A572 Gr. 50, which
  is then flagged). F<sub>y</sub> comes from the package text or the entry (ASTM minimums are not tabulated here);
  R<sub>y</sub> from the entry, else AISC 341-22 Table A3.2 by grade and product (shape / HSS / plate). A label the
  package records with two grades is not mapped and is reported (give `by_tag`). An entry without a `source` raises
  the UNVERIFIED banner; `package_defaults: false` ignores the package records. The NSP, the NLRHA (hinges, fibres,
  force-controlled capacities) and the DDM (nominal F<sub>y</sub> only, `steltic_ddm run --params`) use the same map;
  the census is in the model warnings.
- **Groups supplied manually (not collected).** `brb_axial` (BRBs, Table C3.3), `ebf_link` (EBF links, Tables C2.4 / C2.2),
  `cyclic_deterioration` (literature IMK Λ for the NLRHA) and `brace_axial.physical_theory` (NLRHA brace fatigue). A file
  without them uses the template block and the run is reported UNVERIFIED naming the group.
- **Provenance.** Each group has a `source` and an `unverified` list (the template lists every field). A value
  the user did not supply -- template, MOCK, or a field Collect wrote without a quote -- is listed in the report's
  red banner by name, and the run's effective `verified` is false whatever the file claims.

`numerics.post_cap_ratio` (default 0.15 ≈ vertical drop) is the tail-protocol rung 3 -- raising it is a disclosed
modelling change.

**Time limit per push direction (user decision 2026-12-11).** `numerics.time_limit_s` (default 7200 s; `--time-limit-s`,
0 = none) is the wall-clock limit of one push direction: gravity, eigen, main push and tail ladder. The tool pushes each
direction (X, X-, Y, Y-) as its own run, so the limit applies per direction, never to the whole pushover. It replaces
PR #22's `numerics.tail_budget_s`, which a parameter file can no longer set (the loader says so).
- It is checked before every analysis attempt; an OpenSees call in progress is not interrupted, so the stop can come
  one attempt late.
- **Stuck.** `numerics.stall_window_s` (default 1800 s, 0 = off): a push that commits no converged step for that long
  is stuck and stops the same way. A slow crawl that still commits steps (Ex8: 3-13 min per fine step) is not stuck
  and runs to the time limit.
- **The state at the limit is the result.** It is scored by the normal counted rules (two decimals). The report says
  "stopped at the time limit (7200 s) at X in roof" (main push or tail row). The tail stays `lower_bound` with
  `stopped_by = time_limit | stalled`. No manual tail decision is taken.
- **δ<sub>t</sub> not reached at the limit** is target shortfall `time_limit`: TARGET NOT REACHED, NOT ACCEPTABLE
  (`numerics.time_limit_shortfall = fail`, default; `not_evaluated` treats it as a numerical stop instead). A δ<sub>t</sub>
  reached before the limit is scored normally. 1.5 δ<sub>t</sub> (7.4.3.2.1) not reached is reported as not reached.

## BPON performance levels

`--risk-category` (or cfg.py / I<sub>e</sub>) selects the ASCE 41-23 Table 2-5 levels: RC I/II LS at BSE-1N and CP at
BSE-2N; RC III Damage Control / Limited Safety; RC IV IO / LS. Damage Control is half-way IO-LS (Table 2-1) but not
above the `a` point (Section 7.5.3.2.2); Limited Safety is the average of LS and CP. The report, the package
(`risk_category`, `bpon_levels`, per-group `DC`/`LtdS` limits and D/C) and the four-analyses sheet use the same
mapping (`pushover/performance.py`).

Only the **structural** performance levels of Table 2-5 are evaluated (C1-21). The BPON's nonstructural levels (and,
at BSE-2N, their deemed compliance through the ASCE 7 provisions for new nonstructural components) are outside the
tool; the report says so. The Damage Control rule is a setting (C1-22, USER DECISION, RC III only):
`nsp.dc_rule = "lower_of_both"` (default, the lower of half-way IO-LS and the `a` point) or `"a_point"` (the `a` point
of Section 7.5.3.2.2 alone; half-way IO-LS where a backbone has no `a` point).

## Panel zones (opt-in)

Default `panel_zones.mode` is **`rigid`** (centreline model, no behaviour change). Set `"mode": "scissors"` in
`hinge_params.json` (or a project `--params` copy) to enable scissors-style flexible panel zones at **FR**
moment-frame joints only (unreleased beam + column ends):

- Column stack stays on the joint node; FR beam ends attach to a coincident beam-side node (not an RD slave).
- One 6-DOF `zeroLength` between column joint and beam-side node: rigid on translations / torsion / unused
  flexure, PZ spring on rot DOF(s) 4/5 (`strong_rot_dof`), kip-in-sec. **Not** `equalDOF` (conflicts with
  `rigidDiaphragm` under Transformation — caused spurious short T1 / collapsed base shear before the fix).
- `material`: `"elastic"` (smoke / K<sub>θ</sub> = G·t<sub>p</sub>·d<sub>c</sub>·d<sub>b</sub>) or `"hysteretic"`
  (Gupta–Krawinkler trilinear). Optional `K_theta` or `hysteretic` envelope overrides; `doubler_t_in` adds to t<sub>w</sub>.
- IMK end hinges remain at member ends. **Do not** also apply the AISC 342 C5.4a.1.a.1(b) PZ ductility modifier
  when scissors is on (RF-22: the computed joint modifiers skip (b) and the file's (b) modifiers under scissors). This is **not** a full 8-bar Krawinkler rectangle (no geometric rigid offsets of beam/column depth).

Same builder feeds NSP and NLRHA (`nlrha/model.py` imports `pushover.nonlinear_model`).

## Spectrum routes (C1-10)

The NSP spectrum (S<sub>a</sub>(T<sub>e</sub>), the higher-mode check, λ of Eq. 7-34) follows ASCE 41-23 2.3.2:

- **Multi-period (default whenever available)** -- 2.3.2.1: the USGS multi-period ordinates at the hazard level, no
  2/3 factor: BSE-2N = the MCE<sub>R</sub> ordinates, BSE-1N = 2/3 of them (2.3.1.1 / 2.3.1.2); linear interpolation
  and the 11.4.5.1 long-period rule; S<sub>XS</sub> / S<sub>X1</sub> (reported, and S<sub>X1</sub> at BSE-2N for λ) from the
  multi-period spectrum by ASCE 7-22 21.4. The S<sub>X1</sub> window is 1-2 s for v<sub>s</sub> > 1,450 ft/s and 1-5 s
  otherwise; where the site v<sub>s</sub> is not known the 1-5 s window is taken (the larger S<sub>X1</sub>; conservative
  reading, USER DECISION). Sources as for the NLRHA: `--spectrum-file`, `--lat/--lon` (+ `--site-class`), or
  `<package>/nlrha/site_hazard.json` (`--site-hazard`).
- **Two-period (fallback)** -- 2.3.2.2, S<sub>DS</sub>/S<sub>D1</sub> × the hazard factor, only where no multi-period values
  are available (unlocated buildings); `--two-period` forces it (disclosed). A given site that cannot be fetched stops
  the run unless `--allow-two-period-fallback`.

The route, its source or reason and the ordinates are in `pushover_package.json` (`spectrum_route`) and in the report.

## Scope fixes C1 (2026-12)

**Plateau-accepted maximum (RF-B, user request 2026-12-14).** Ex8 loop 3 +X spent about 37 of its 64 min halving the
step at the peak (roof 24.30 → 24.31 in, V/V<sub>max</sub> 0.999–1.000) and gained nothing.
- **Rule.** Once V ≥ 0.98 V<sub>max</sub> and the secant tangent over the last ≥ 3 converged steps is ≤ 10 % of the initial
  elastic stiffness K<sub>0</sub>, a stalled solver gets at most 3 consecutive step halvings, then the push stops there.
  K<sub>0</sub> is the slope of the first push step. The window also reaches back at least one nominal step
  dU<sub>0</sub> (H/1500): three tiny steps after a halving gave round-off slopes of −259 % to +61 % K<sub>0</sub> on
  that curve.
- **Why 10 %, not the proposed 5 %.** All four Ex8 loop 3 pushes stalled on the IMK hardening tangent (7.5–9 %
  K<sub>0</sub>, V/V<sub>max</sub> ≥ 0.998) at the capping point, so 5 % would never have fired.
- **Not affected.** A still-rising curve and a softening branch past the peak (V < 0.98 V<sub>max</sub>) keep the B11
  rule (8 consecutive halvings). The tail ladder, the time limit and the shortfall rules are unchanged.
- **Disclosure.** The stop reason, `directions.<d>.plateau` in the package and the report's settings item read
  "plateau-accepted maximum (slope … % K0 ≤ 10 % K0 over the last n converged steps …)".
  - A stop short of δ<sub>t</sub> is a numerical shortfall (NOT EVALUATED), worded as a plateau stop.
  - A stop short of 1.5 δ<sub>t</sub> (7.4.3.2.1) is said plainly in `nsp.<level>.plateau_note`.
  - The curve beyond the stop is never extrapolated.
- **Settings:** `numerics.push_plateau` (true), `push_plateau_v_frac` (0.98), `push_plateau_slope_frac_k0` (0.10),
  `push_plateau_steps` (3), `push_plateau_max_halvings` (3).

**Directions in parallel (RF-A, user decision 2026-12-14).** `pushover run` pushes its directions at the same time, one
process each (`--direction-workers`, default 0 = one per direction; 1 = one after another as before). Each direction's
results are written as it finishes, in the order of `--dirs`, with the others marked pending. `snl run` passes
`--direction-workers` from `--nsp-workers` (default 4) and runs the NSP beside the NLRHA (PRODUCT_DEFAULTS, RF-12).

- **QD is the dead load (C1-15).** The NSP gravity QD is the recorded seismic weight less the HR seismic-weight-only
  partition allowance (cfg `seismic_mass_only`); `gravity_for_pushover.dead_load_basis = "seismic_weight"` restores the
  earlier QD. The applied basis is appended to `gravity_for_pushover.expr_used`.

## Column bases (RF-32)

When the HR package carries a `base_connections` block (schema `steltic.base_conn/1`, HR RF-31), every
rotationally restrained base in that block is modelled as an elastic rotational spring per restrained axis
(`pushover/base_connections.py`). The spring is not strength-limited. K_theta comes "by analysis" per AISC 342-22
C5.2b; HR exports commentary Eq. C-C5-1, K_theta = M_CE / 0.005 (commentary, no design authority), unless a tested or
user-supplied value is recorded.

AISC 342-22 has no nonlinear acceptance criteria for column bases (C5.4a covers beam-to-column connections, C5.5 the
linear m-factors only), so every base action is force-controlled (ASCE 41-23 7.5.1.1). At delta_t of each hazard
level, Eq. 7-41 is checked against Q_CL for:

- connection flexure per axis, M_lower(P) from HR's P-M grid;
- anchor-rod shear;
- AISC 360-22 J3.8 combined tension and shear per rod, with the rod tension of both axes added.

Gamma chi is taken as for the columns. A failure fails the level. A concrete-governed anchorage action that HR could
not evaluate ("ACI 318 not in corpus") is an open force-controlled item: the level is "not evaluated" instead of a
pass.

Without the block, the package's rigid base is kept and the report says so. `base_connections.mode = "rigid"` in the
parameter file does the same on purpose (disclosed). The column checks C3-9 to C3-11 at the base are unchanged.

## Command line

```
python -m pushover inspect <package.zip | folder>
python -m pushover run     <package.zip | folder> [--out DIR] [--dirs X Y] [--max-drift 0.08]
                                                  [--site-class D] [--params hinge_params.json] [--system SMF]
                                                  [--tail auto|fine_step|arclength|none] [--time-limit-s 7200] [--post-cap-ratio 0.5]
                                                  [--direction-workers 0]
```

## Examples

`examples/SMF6_B02` (space SMF, drift-governed) and, in the companion `steltic_nlrha` repo, `examples/Ex18_R3`
(R = 3 X-braced frame — exercises the brace model; Ω 6.5 / 6.2, braces buckle at levels 5–7 at δ<sub>t</sub>).

## What the SMF6_B02 example shows (SMF6_B02: B02 archetype, 6-storey space SMF, R=8, SDS=1.0 g)

The B02 archetype is drift-sized with W14X311 columns and W33X130 beams at every joint, so the
pushover finds a system overstrength Ω ≈ 15–17 against the ELF base shear (Ω<sub>0</sub> = 3) and
target displacements of ~0.7% (BSE-1N) and ~1.0% (BSE-2N) of height with the hinges still near yield
— exactly the kind of finding the linear package cannot make on its own, and a warning that
Ω<sub>0</sub>Q<sub>E</sub> is not an upper bound for its capacity-designed elements.

## Repo map

`pushover/` the tool (`viewer3d.py` + `viewer_core.py/.html` + `vendor/three.min.js` are the viewer) · `skills/Skill_pushover_analyst_PACKAGED.md` the Grok Bot skill ·
`prompts/bootstrap_prompts.md` the set-up prompts (bot + Query file manager addition) ·
`examples/SMF6_B02/` a real Steltic package (produced with `steltic` MOCK-free pipeline run) and its
pushover output · `tests/` smoke test · `docs/` the scoping report.

## Limitations of this prototype (roadmap)

- Braces: phenomenological `corotTruss` + `Hysteretic` axial backbone (AISC 342-22 Table C3.4 form, d = nΔ and f,
  K = 1 on the recorded brace length); no fracture, no cyclic degradation. Table C3.4 notes [c] and [e] are not applied. EBF links, BRB cores and SPSW panels are
  not modelled. HSS local slenderness is not checked (no wall thickness in aisc_shapes.csv).
- Panel zones default **rigid**; opt-in `panel_zones.mode=scissors` (joint rotational spring). Bare centreline, no composite slab, no fracture, fixed bases as in the linear model. Full 8-bar Krawinkler is not implemented.
- Gravity during the push (scope fix B3/B4/B30, 2026-12): ASCE 41-23 Eq. 7-3, QG = QD + QL + QS (QD = the level's
  recorded seismic weight; QL = 25% of the unreduced floor live load, roof live load excluded except occupiable roofs;
  QS = 15% of the roof snow above 45 psf, else 0), job-configurable in `gravity_for_pushover` (multiplier, live_fraction,
  roof_live, snow settings, distribution) and printed as `expr_used`. Each framed bay is applied to its edge beams as
  element loads (two-way 45-degree tributary), so beam hinges carry the gravity moment; edges without a beam go to their
  corner nodes; `distribution: "nodal"` keeps the bay-corner point loads. Diaphragm masters and Z-fixed centre-of-mass
  nodes never carry a share, and the vertical support reactions must equal the applied gravity (1%). One-way decks and
  modelled infill beams (the HR static-model load path the DDM uses) are not reproduced.
- Higher-mode (LDP) supplement and the force-controlled Eq. 7-38 check are reported as open items.
- Descending branch: the tool first checks whether hinges reached rotation *b* (a valid P-695 end point),
  then escalates through a fine-step and an arc-length rung; only if both fail does it flag `lower_bound`
  and hand the decision (`--post-cap-ratio`, a modelling change) to the user via the bot.

## License

MIT for the code. `pushover/aisc_shapes.csv` is the AISC Shapes Database v16 as redistributed by the
steltic repo (see its NOTICE). No copyrighted specification text is included or embedded.
