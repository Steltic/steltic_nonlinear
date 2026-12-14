# steltic_nlrha — Non Linear Dynamic Bot (ASCE 7-22 Chapter 16) for the Steltic set

Takes a Steltic HR design package (+ its pushover supplement if present) and runs an **ASCE 7-22 Chapter 16
nonlinear response history analysis** on the same hinge model the Pushover Analyst builds: MCE_R target spectrum
(16.2.1.1 → 11.4.6), ≥ 11 pairs from the FEMA P-695 far-field set, period range and RotD100 amplitude scaling
(16.2.3), orthogonal application (16.2.4), 1.0D + 0.5L gravity (16.3.2), ≤ 2.5 % Rayleigh damping (16.3.5),
and the 16.4 global / element acceptance. Writes `nlrha_report.html` + `nlrha_package.json` + `nlrha_viewer_3d.html` next to `report.html`.

> Prototype. Not for construction. Component backbones come from `steltic_pushover/hinge_params.json`
> (`verified: false` placeholders → red banner). The Chapter 16 rules in `nlrha/ch16_params.json` were read
> against the user's converted ASCE 7-22 (pdf pp. 248-251) and paraphrased — no spec text is embedded.

```
Steltic package + pushover/  ─►  nlrha/ground_motions  library, RotD100, target, period range, select + scale
                                 nlrha/model           steltic_pushover hinge model + Ch.16 gravity + damping + modal
                                 nlrha/run             per-record HHT run (alpha 0.9; --integrator newmark: gamma 0.5, beta 0.25), peaks (drift at aligned points, hinge/brace def, column P)
                                 nlrha/acceptance      16.4.1.1 unacceptable, 16.4.1.2 drift, 16.4.2.1 force-, 16.4.2.2 deformation-controlled
                                 nlrha/report          nlrha_report.html + nlrha_package.json
                                 nlrha/viewer3d        nlrha_viewer_3d.html (Steltic viewer bundle)
```

## Install / run

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e ../steltic_pushover -e .
python -m nlrha scale examples/Ex18_R3            # selection + scaling only (~1 min)
python -m nlrha run   examples/Ex18_R3 --parallel 2   # full suite (20-40 min)
python -m nlrha run <pkg> [--n 11] [--dt 0.02] [--xi 0.025] [--records 1-3] [--records-set DIR] [--out DIR] [--pushover-dir DIR]
                          [--risk-category IV]   # default: read from cfg.py ('Risk Category IV'), else from Ie (1.25 -> III, 1.5 -> IV)
                          [--integrator hht|newmark]   # HHT alpha = 0.9 (default) damps the spurious high modes of the stiff hinge springs. Solver: Newton only, NormDispIncr 1e-5 / 30; a failed step is retried at a halved step down to dt/32 (regrown after clean steps); > 12 consecutive failures = non-convergence; a failed record is re-run once at dt/2; numerics.nlrha_fallback = legacy restores the old algorithm cascade
```

## 3-D viewer (nlrha_viewer_3d.html)

Every run also writes **`nlrha_viewer_3d.html`** — a self-contained, interactive 3-D viewer in the style of Steltic's own
`viewer_3d.html` (three.js r128 vendored, MIT; no network, opens from disk). It is one of the three viewers of the
**Steltic viewer bundle** (Pushover · NLRHA · DDM): the same geometry, orbit controls, dark engineering palette,
component-state colours and panel layout in all three, so an engineer can open Steltic's viewer and the three analysis
viewers side by side and read the building the same way in each.

One ground-motion pair at a time (selector lists SF, peak drift and the 16.4.1.1 flag): ▶ play the response in
real time (0.5–4×) or scrub the roof-displacement / roof-drift / ground-acceleration trace; the building takes the
recorded rigid-diaphragm shape (ux, uy, rz per level every 0.1 s), braces are coloured by their instantaneous axial
deformation, beams and columns by their peak plastic rotation over the record. Buttons jump to the X and Y peaks and to
the end (residual). The significant-duration window (Arias 0.1–99.5 %) and free vibration are shaded on the trace and the
pushover δt BSE-2N is drawn for comparison. Right panel: values at the instant, story drift bars for this record against
the suite mean and the 16.4.1.2 limit, live/peak component census, and the Section 16.4 suite verdict (unacceptable
count, mean drift, deformation- and force-controlled D/C, scaling and damping basis). Also rebuilt without re-analysis by
`python -m nlrha report <package>` (from `raw_results.pkl`).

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

## Ground-motion library

`records/p695_farfield/` — the 22 far-field pairs (44 horizontal components) of FEMA P-695 Appendix A as
distributed by the ATC-63 project (PEER NGA .AT2, unscaled), with `index.json` built from Tables A-4A…A-4D.
Any other set can be used with the same `index.json` layout, and `--records-set` takes several folders: a folder
without `index.json` is indexed on the fly (`python -m nlrha library <folder>`) from PEER `.AT2` pairs (H1/H2, 000/090,
E/N … stems) or two-column time / acceleration CSVs, reading the NGA-West2 `_SearchResults.csv` (M, R<sub>rup</sub>,
V<sub>s30</sub>, mechanism, pulse flag) when it sits in the folder.

## Site-specific hazard and targets (16.2.1 / 16.2.2)

`python -m nlrha hazard <package> --lat .. --lon .. [--site-class D] [--vs30 ..] [--return-period 2475] [--cs-period T* ...] [--t1 ..]`

- USGS ASCE 7-22 service: S<sub>S</sub>, S<sub>1</sub>, S<sub>MS</sub>, S<sub>M1</sub>, S<sub>DS</sub>, S<sub>D1</sub>, T<sub>L</sub>,
  SDC and the multi-period MCE<sub>R</sub> / design spectra (maximum direction) — the package's S<sub>DS</sub> / S<sub>D1</sub> are
  compared and a mismatch is flagged.
- USGS NSHM (`conus-2023.R2`) disaggregation at the IMT nearest each conditioning period: mean and modal M, R,
  ε<sub>0</sub>, the IML, and the contributing sources with their distances.
- Conditional spectra: CMS(T) = MCE<sub>R</sub>(T) · exp(σ(T) ε (ρ(T, T*) − 1)) with Baker & Jayaram (2008) ρ and a
  documented NGA-West2-representative σ<sub>ln</sub>(T) curve (`--sigma` overrides it; at T* the CS equals the MCE<sub>R</sub>
  whatever σ is). Several `--cs-period` values give several spectra; the envelope is checked against the MCE<sub>R</sub>
  over the period range (16.2.1.2) and reported.
- Near-fault screen (11.4.1 distances, sources with ≥ 5 % contribution) → the pulse-type share of the suite (16.2.2).
- Offline: `--offline --design-json <saved fetch_design> --deagg-json <saved {T*: fetch_disagg}>`.

Then `nlrha run` (the multi-period Method 1 target is the default once the site hazard exists; `--target mcer` requires it) or `--target cs [--cs-period T*]` (Method 2): selection ranks
by spectral-shape misfit plus a soft M / R consistency penalty against the disaggregation mean, reserves
`--pulse-fraction` of the suite for `pulse` records, keeps only records inside `--sf-bounds lo-hi` if given, and applies
the 16.2.3.2 / 16.2.4 rules unchanged against the chosen target. The report names the target, the sets and the
disaggregation it was ranked against.

## Spectrum routes (C1-10)

The scaling target follows one of two routes, recorded in `gm_scaling.json` / `nlrha_package.json`
(`ground_motions.spectrum_route`: route, source, reason, ordinates) and printed in the report and the 16.1.4 document:

- **Multi-period (default whenever multi-period values are available)** -- ASCE 7-22 11.4.5.1 / 11.4.6 / 16.2.1.1: the
  USGS multi-period MCE<sub>R</sub> ordinates at the 22 fixed periods (1.5 × the 2/3 design values = the MCE<sub>R</sub>
  ordinates), interpolated **linearly** in T and S<sub>a</sub>; above 10 s S<sub>a</sub>(10)·10/T up to T<sub>L</sub> and
  S<sub>a</sub>(10)·10·T<sub>L</sub>/T² beyond (as printed: with T<sub>L</sub> ≤ 10 s the second form applies at once, a
  step down just past 10 s, flagged). Sources: `--spectrum-file <job file>` ({periods, sa_mcer, TL_s, site_class,
  vs30_m_s, source}), `--lat/--lon` with `--site-class` (the existing USGS design-maps call, made now), or the
  package's `nlrha/site_hazard.json` from `nlrha hazard`.
- **Two-period (fallback)** -- 1.5 × the 11.4.5.2 spectrum from S<sub>DS</sub>, S<sub>D1</sub>, T<sub>L</sub>, only where no
  multi-period values are available (11.4.5 Exception 2), e.g. an unlocated example building; the report states it.

`--target auto` (default) picks the route; `--target code` forces two-period (disclosed as an explicit choice);
`--target mcer` requires the multi-period route; `--target cs` is the conditional spectrum (Method 2, unchanged). A
site that is given but cannot be fetched **stops** the run; `--allow-two-period-fallback` proceeds on two-period and
the report says why. **Default change:** a located job that has `nlrha/site_hazard.json` now scales to the
multi-period target without `--target mcer`; and `--target mcer` now interpolates linearly with the 11.4.5.1
long-period rule (earlier builds: log-log, flat beyond 10 s). `snl run --lat/--lon` fetches once and gives the same
ordinates to the NSP and the NLRHA.

## Scope fixes C1 (2026-12)

- **Records per event (B19; user default decision 2026-12-11).** The ranked selection keeps at most 4 pairs from one
  earthquake (name + year) by default (`selection.max_records_per_event = 4`). ASCE 7-22 Commentary C16.2.2
  (non-mandatory) considers a limit of three or four reasonable; the standard's 16.2.2 sets none.
  `--max-records-per-event 0` removes the limit. The shipped FEMA P-695 far-field set has at most 2 pairs per event.
- **Collapse-drift stop (B17) stays OFF.** There is no defensible default drift: neither the standard nor the
  commentary gives a fixed collapse drift ratio (plan nlfix-defaults-001). Peak drift above 150 % of the mean limit
  already counts as an unacceptable response (16.4.1.1 item 5).

- **Gusset springs on by default (B9; user default decision 2026-12-11).** `brace_axial.physical_theory.gusset.mode =
  springs`: physical-theory braces get the gusset out-of-plane rotational spring wherever the parameter file gives the
  geometry (K_rot, or t, Whitmore width and L_ave; Hsiao et al. 2012 form, literature). HR packages record no gusset
  geometry, so by default the ends stay pinned and the model warnings say so. Round HSS / W physical-theory braces need
  eps0 and m with a source (no template value exists).

- **Force-controlled actions, two checks (B1; user default decision 2026-12-11, "ON, alongside mean check").** Per
  record (16.4.1.1 item 3): a record whose own peak demand on a Critical / Ordinary force-controlled action exceeds
  φBR<sub>n</sub> is an unacceptable response and counts against the allowance (RC I/II: 1 of 11). Suite mean
  (16.4.2.1): Eqs. 16.4-1 / 16.4-2 with the mean demand govern element acceptance. The verdict table has one row for
  each, labelled "per record" and "suite mean". `per_record_unacceptable.apply = false` reports the per-record
  exceedances without counting them.

- **Columns with deformation-controlled flexure: AISC 342-22 C3-9 / C3-10 / C3-11 by ruling 7 (final 2026-12-11,
  default `force_controlled.column_flexure_interaction = "ruling7"`).**
  - Strengths: M<sub>Cx</sub> is the smaller of M<sub>pcex</sub> at P<sub>UF</sub> (C3-5 / C3-6) and C3-12 / C3-13 on
    M<sub>CxLTB</sub> / M<sub>CxLB</sub> where those apply. M<sub>Cy</sub> = M<sub>pcey</sub> at P<sub>UF</sub>.
    m<sub>x</sub> = m<sub>y</sub> = 1.
  - Demands: P<sub>UF</sub> is the Eq. 16.4-1 compression (16.4-3 under Exception 2); the moments are the analysed
    concurrent moments.
  - Judgement: counted on the suite mean at the acceptance precision.
  - Per-record values are disclosed, not counted: 16.4.1.1 item 3 names force-controlled actions only.
  - The non-concurrent H1-1-form envelope is informative only.
  - Interpretive step: the major-axis strength "at P<sub>UF</sub>" is read as M<sub>pcex</sub>.
  - Options: `"informative"`, the default of runs at 60c97e20 / c86cb29, which scored C3-9 as informative; `"verdict"`,
    the H1-1 form.

- **Buckling braces, Table C3.4 (final 2026-12-11).** Q<sub>u</sub> is the TOTAL axial deformation the monitor records;
  CP is judged on the plastic deformation (C3.4a.1.b), so the CP limit shown is the elastic part + the table value; the
  valid range b is d (total). Δ is Δ<sub>C</sub> = P<sub>CE</sub>L<sub>c</sub>/(EA<sub>g</sub>) (Eq. C3-2) /
  Δ<sub>T</sub> = T<sub>CE</sub>L<sub>c</sub>/(EA<sub>g</sub>) (Eq. C3-1), P<sub>CE</sub> by AISC 360 Chapter E at
  F<sub>ye</sub> (user decision "Yes, use Eq. C3-2"); the hysteretic backbone buckles at P<sub>CE</sub>, and
  `Pcr_expected_factor` no longer exists (ignored and flagged if supplied). A work-point element longer than
  L<sub>c</sub> keeps EA<sub>g</sub>/L; its elastic part P<sub>CE</sub>L/(EA<sub>g</sub>) is subtracted and the plastic
  allowances are not scaled by L/L<sub>c</sub>. The 16.4.2.1 Exception 2 mechanism bound uses the AISC 341-22 F2.3
  expected compression min(R<sub>y</sub>F<sub>y</sub>A<sub>g</sub>, F<sub>ne</sub>A<sub>g</sub>/0.877).
- **16.4.1.1 items 4 and 6 per record (C1-11, C1-12).** A record whose gravity-beam shear-connection rotation (its
  peak storey drift below the beam level) exceeds the connection's rotation capacity is an unacceptable response. RF-19:
  the capacity is the AISC 342-22 Table C5.7 single-plate shear-connection CP value (`nlrha/gravity_connections.py`;
  ASCE 41-23 9.2/9.3 adopt AISC 342 unmodified), evaluated by default. Precedence: a user value
  `gravity_system.connection_rotation_capacity_rad` > HR's `calc_package.json` `gravity_connection_geometry` export
  (schema `steltic.gravity_conn/1`, by element then by group) > the disclosed conservative default (dbg = beam depth d,
  dmax = d/2, g = 0.5 in, row with a composite slab; listed as an open item). The same capacity is used for the 16.4.2.3
  gravity beams. The demand is a storey drift ratio, a total rotation, against a plastic-rotation limit (conservative).
  For h<sub>n</sub> > 240 ft a record whose
  residual storey drift exceeds 0.015 h<sub>sx</sub> is an unacceptable response (`unacceptable_response.residual_drift_item6`).
- **Drift limit row and floor (C1-16, C1-17).** 16.4.1.2 uses the Table 12.12-1 'all other structures' row; the
  four-storey row (partitions designed for the drifts) is an opt-in USER DECISION (`transient_drift.table_12_12_1_row
  = four_story_partitions`, <= 4 stories only). No 12.12.1.1 ρ division. The tall-building floor is read as
  0.03 h<sub>sx</sub> (printed 0.03 h<sub>n</sub>; commentary 0.03 h<sub>sx</sub>; check the online errata).
- **Column action classes (C1-23).** Columns default to Critical (AISC 341-22 Tables A-1.7.1 / A-1.7.2); OCBF, OMF
  and IMF take the SCBF rows by analogy, labelled so. φ is 0.90 either way.
- **Near-fault sites (C1-13).** The tool does not rotate pairs to fault-normal / fault-parallel (16.2.4). Where the
  site hazard's near-fault screen says yes, the verdict is INCOMPLETE (`orientation.near_fault_rotation`).
- **16.3.2 gravity (C1-14, C1-15).** L is the floor live load; the roof live load L<sub>r</sub> is no longer included
  (`gravity.include_roof_live = true` restores it, disclosed); occupiable roofs (cfg `occupied_roof_levels`) are L.
  D is the dead load: the recorded seismic weight less the HR seismic-weight-only partition allowance (cfg
  `seismic_mass_only`); `gravity.dead_load_basis = seismic_weight` restores the earlier D. Storage-live and heavy-snow
  shares of the seismic weight are listed as open items. A job copy of `ch16_params.json` (`--ch16`) must carry the
  new keys (the loader refuses an incomplete copy).

## Time limit per record (user decision 2026-12-11)

- Each record analysis has a 2 h wall-clock limit (`numerics.time_limit_s` of the parameter file, default 7200 s;
  `--record-budget-s` / `--time-limit-s`; env `SNL_NLRHA_RECORD_BUDGET_S`; `auto` keeps the older scaled budget; 0 = none).
  The limit is per record (each mass placement's record is its own analysis), never per suite.
- A record stopped at the limit keeps its peaks so far, is flagged "stopped at the time limit at t = Y s" in the
  per-record table and `truncated_by = time_limit`, and is **not** retried at dt/2 (the retry would run past the limit).
  A record stopped by the step budget (`truncated_by = step_budget`) is still retried once at dt/2, with its own limit.
- **How it counts (ch16 `unacceptable_response.truncated_record`, `--truncated-record`).** The user's rule (2026-12-11):
  the value a record has at the time limit is its value, and it passes or fails on that value.
  - `score_peaks` (default): a record stopped at the time limit, or by the step budget / crawl guard (its "stuck" stop),
    without having failed to converge, is scored on its peaks so far by the normal 16.4.1.1 items and enters the suite
    statistics. It is flagged "stopped at the time limit at t = Y s" and listed in the report, which says that the
    unanalysed rest of the record means its peaks, and the statistics that include them, may understate the full
    record's demand.
  - `unacceptable`: counted like a non-convergence (one reading of 16.4.1.1 item 1, which names a failure to converge and
    does not address a time limit). RC I/II allow one per suite, RC III/IV none.
  - `incomplete`: the earlier builds' rule; not counted, and the verdict stays INCOMPLETE until the record is re-run.
  - A genuine non-convergence (the integrator fails, after the dt/2 retry) is not a truncated record. It stays an
    unacceptable response under item 1 whatever this key says.
  - A job copy of `ch16_params.json` (`--ch16`) must carry the new key (the loader refuses an incomplete copy).

## Aggregation: streamed records and the memory route (RF-4, 2026-12-12)

Every finished record is saved at once to `nlrha/records/r<i>[_m<placement>][_nolive].pkl` (NL-R2-26). The
**aggregation** is what follows the last record: the 16.4 evaluation of every placement, the redesign targets, the report,
`raw_results.pkl` and the viewer.

- **Streamed (RF-4 a).** The aggregation holds the record results without their viewer frames (the time histories every
  0.1 s, 90-95 % of a record in memory). Each record is loaded, slimmed and kept with a reference to its file; the
  3-D viewer reads the frames of one record at a time and writes them straight into the page. Every peak, envelope,
  statistic and hinge specification is kept, so the 16.4 numbers are those of the full records, and the viewer page is
  byte-identical. On Ex8 (55 record files, 605 MB on disk), the full records took about 2 GB in memory and the slim ones
  about 0.2 GB. `raw_results.pkl` now holds the slim records. `nlrha report` reads the frames from `records/`, so keep
  that folder next to it. Packages written before RF-4 carry their frames inline and still render.
- **Memory route (RF-4 b), `--agg-route auto|local|offload` (default `auto`, or env `SNL_AGG_ROUTE`).** Once every
  record is saved, the run compares the free physical memory with a threshold, records the decision in
  `nlrha/agg_route.json`, and prints it:

  required free memory = `SNL_AGG_FLOOR_GB` (default **2.8 GB**, the memguard stop level) + estimate.

  The estimate is the sum of these terms:

  | Term | Covers |
  |---|---|
  | 0.6 GB | model, report figures, viewer page |
  | 0.25 × the record files on disk | the slim records |
  | 4 × the largest record file | one record while it is loaded |
  | 0.5 × the record files | the viewer's frames text |

  The factors were measured on the Ex8 records: a full record takes 3.7× its file size in memory, a slim one 0.20×,
  and its frames JSON 0.46×. For Ex8 the estimate is about 1.2 GB, so the threshold is about 4.0 GB of free memory.
  - `auto` aggregates here when the free memory meets the threshold. Otherwise the run stops with exit code **75**
    (every record is saved), and `snl run` runs the aggregation on a tier-1 offload VM with `NLRHA_RESUME_ONLY=1`
    (`snl offload run --only nlrha --tier 1 --resume-only`, RF-10). The hand-over and the VM step are recorded under
    `steps.nlrha.aggregation` in `snl_run.json`.
  - `local` aggregates here without the check.
  - `offload` always hands the aggregation over.
  - Where the free memory cannot be read, the run aggregates here and says so.
  - An offload VM always aggregates where it runs (`SNL_AGG_ROUTE=local` on the VM).
- **Aggregation only (RF-4 c).** `nlrha run --resume-only` and `snl run --aggregate-only` assemble the suite from the
  saved records alone (they imply `--resume` and set `NLRHA_RESUME_ONLY=1`). A record that is missing, or was saved with
  other inputs or code, stops the run; nothing is recomputed.
- **Resume key (RF-11).** The key of a saved record holds three parts:
  - **The analysis code fingerprint** (`code`, `code_scope = analysis/1`). This covers every `.py` file of
    `pushover/` and `nlrha/` except the modules that never change a record (`nlrha/code_fingerprint.py` →
    `POST_ONLY`): the 16.4 acceptance, the redesign targets, the report, the viewers, the design criteria, the
    aggregation stream, the command lines, and the NSP-only post-processing. A change to the acceptance or the report
    therefore keeps the saved records usable. A change to the model, the integrator or the record loop runs them again.
    A new module is in the fingerprint unless it is listed.
  - **The job inputs** (`inputs`): an md5 of what one record analysis is handed. This covers the parameter file
    actually read (the repository placeholder when none is given), the Chapter 16 sections the analysis reads
    (`gravity`, `damping`, `torsion`, `collapse_drift_stop`), the gravity axials and the nodal and element gravity
    loads, the record (accelerations, scale factor, components, window), ξ, dt, the free vibration, the integrator,
    the budgets and the mass placement.
    - Folder paths are left out, so a record computed here is accepted by an aggregation on an offload VM.
    - Floats are taken at 9 significant digits.
    - The acceptance sections of `ch16_params.json` are not in the key.
  - The openseespy version, and `brace_lc` (the HR brace-length export, RF-7) where the package has one.

  Records saved under the earlier key (whole-package fingerprint, no `inputs`) are run once more.

## Redesign targets (RF-6, 2026-12-12)

`nlrha_package.json` → `redesign_targets` (schema `snl.nlrha.redesign_targets/1`; summary in the report's section 5 and
counts in `snl_summary.json`) lists every failing 16.4.1.1 item and suite check, located, over all mass placements and the
no-live suite:

| Group | What is listed |
|---|---|
| item 1 | records that failed to converge |
| item 2 | elements beyond the valid range b, by member kind, section, frame line, span and storey: max θ<sub>p</sub>/b (Δ/b for braces), governing record, number of records and record-placements, element tags |
| item 3 | force-controlled exceedances, by kind, section, storey and action class: max D/C (unrounded, and at 2 decimals), governing record, counts, frame lines, element tags |
| items 4, 5, 6 | the storey (and direction) with the max ratio to its limit |
| suite | 16.4 checks over 1.00 on the B29 basis: mean drift per storey and direction; deformation-controlled CP / valid range per group; force-controlled columns and EBF braces; the 16.4.2.3 gravity-system check; mean residual drift; the 16.2 suite conditions |

The per-record item-3 list is stored in full: `per_record[].fc_exceedance` and `verdict.fc_per_record.records`. The
record's `flags` keep the 3-line display form, so the counts and the verdict are unchanged.

## Column bases (RF-32)

The base springs of the HR `base_connections` block (see docs/README_pushover.md, "Column bases") are in every record
model. `run_record` stores the gravity state `base_grav` and, at every committed step, `base_env`: per base, the
concurrent instant (P, M per axis, resultant V) of the largest flexure, anchor-shear and J3.8 utilisation.

`acceptance` checks each base by ASCE 7-22 16.4.2.1 on the suite statistic:

- Eqs. 16.4-1 and 16.4-2, with D and 0.5 L split from the gravity state.
- Exception 2 (Eqs. 16.4-3 and 16.4-4, E_mc = 1.1 R_y F_y Z of the column) for an axis whose column end above the
  base carries a modelled flexural hinge. The lower result is used.
- Strength: phi B R_n as printed in 16.4.2.1, R_n nominal (AISC 360-22 with specified properties), B = 1.0.
  Action class `force_controlled.action_class.base_connections`, default critical: each limit state at its own
  AISC 360-22 phi (J8 bearing 0.65, F11 plate 0.90, J3.7 rods 0.75, J2 weld 0.75) inside the stress block at the
  concurrent axial force. Ordinary uses 0.9 R_n and Noncritical 1.0 R_n.

Results:

- The rows are in `force_controlled_base_connections`, and `verdict.worst_FC_DC_base_connections` gives the worst.
- Failures count in `force_controlled_ok`, and per record under 16.4.1.1 item 3 (Critical and Ordinary).
- Concrete-governed anchorage without a source-backed strength stays open: the verdict is INCOMPLETE and the open
  items are listed, never a pass.
- `redesign.suite_targets` lists `force_controlled_base_connection` and `base_connection_not_evaluated` rows beside
  the column targets.
- The block enters the record key.

The DDM keeps the package fixity (open item).

## Design criteria document (16.1.4)

`python -m nlrha criteria <package> [--project ..] [--engineer ..] [--reviewer ..] [--params ..]` writes
`design_criteria_16_1_4.docx` and `.html` (also at the end of every `snl run`). See the README.

## Limitations (roadmap)

- Cyclic deterioration from the Lignos regressions by default (`cyclic_deterioration.mode = expressions`, Λ cap 3.0; `mode none` gives Λ = 0) — confirm the expressions against the sources; braces: with `brace_axial.nlrha_element = physical_theory`, rectangular HSS braces are cambered fibre braces with Steel02 + Fatigue (buckling, cyclic degradation, fracture; Hsiao et al. 2012 ε<sub>0</sub>); round HSS / pipe and W braces get the same element only when the parameter file supplies their Fatigue ε<sub>0</sub> and m (`physical_theory.round_hss` / `.w_shape`, no literature default) and otherwise stay phenomenological trusses (no cyclic degradation, no fracture; named in the model warnings); gusset out-of-plane rotational springs (`physical_theory.gusset.mode`): the template default is `springs` (user default decision 2026-12-11, B9), built only where the parameter file gives the gusset geometry or K per brace; HR packages record no gusset geometry, so without it the ends stay pinned in both planes (said once per section in the model warnings); `off` forces pinned ends, and a parameter file without the key keeps `off`; panel zones default rigid (opt-in `panel_zones.mode=scissors` in the shared hinge_params — same builder as pushover); bare frame.
- Without `nlrha hazard`, selection is by spectral shape against the code spectrum; with it, M / R consistency is a
  soft ranking against the disaggregation mean and the pulse share rests on the library's metadata — the tectonic
  regime and pulse classification of user records are not verified by the tool.
- No-live-load gravity case (16.3.2): run automatically (`--no-live-case auto`, default) when the 16.3.2 exception does
  not apply, as a second suite at 1.0 D; the verdict combines both suites (NOT ACCEPTABLE if either fails). `run`
  always runs it; `skip` leaves it out, and where it is required the verdict is then INCOMPLETE.
- Accidental torsion (16.3.4, B8): `--accidental-torsion auto` (default) runs five mass placements (centre and the centre
  of mass shifted by 5 % of the plan dimension each way in X and in Y, one at a time) where the package declares a Type 1
  torsional irregularity, else the centre only; per-placement statistics are reported and the governing placement
  decides. `on` always runs the five; `off` runs the centre only (INCOMPLETE where 16.3.4 requires torsion).
- Not implemented: vertical motion (16.1.3), foundations (16.3.6), spectral matching (16.2.3.3).
- Force-controlled column capacity (16.4.2.1) is computed in-tool: AISC 360-22 E3 flexural buckling with each member's
  own nominal Fy (B5 material map: parameter file, then the grades the HR package records, then hinge_params
  `material`), the per-axis effective lengths Lcx / Lcy of the HR design's bracing where the package records them
  (NL-R2-25; else the member length with K = 1 about the weaker axis), F2 / F3 / F6 flexure where flexure is
  force-controlled, phi by action class (B1) and B = 1.0 or `expected` (0.9 Rne / Rn with Fye = Ry Fy). E7 slender-
  element reduction is not applied. Connections are not checked.

## License

MIT (code). Ground motions: public PEER NGA records as redistributed by the ATC-63/FEMA P-695 project.
