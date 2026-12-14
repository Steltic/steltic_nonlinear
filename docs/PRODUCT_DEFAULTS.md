# Steltic Nonlinear — product defaults (rules 1–9)

**Branch:** `fix-gate-b-null-fc` (extends `fibre-mesh-convergence`)  
**Locked:** 2026-09-09 (Michael finalize)

| # | Rule | Product encoding |
|---|------|------------------|
| **1** | **NLRHA ladder:** ModIMK → PZ once → if Gate A &lt;10/11 → fibre + mesh 10%. If ModIMK hits Gate A, **stay ModIMK for Gate B FC** (no fibre switch). Early abort: once **2 records NC**, abandon rest of suite → next method/mesh. | `snl mesh-converge` / `mesh_convergence` NLRHA path; `nlrha run --plasticity imk` (default); `--early-abort-nc 2` |
| **2** | **CFS DDM:** Tier 2 always (`analysis_fidelity=2`); hard-fail &lt;2 unless `--force`. No shell default. | `steltic_ddm.cfs_fidelity.cfs_ddm_fidelity_gate` on portal CFS DDM entry |
| **3** | **HR DDM:** fibre; the 10% mesh rule applies only under `snl mesh-converge`. `snl run` makes ONE DDM run at the CLI mesh (nsub 2/2/4, nip 5) — not mesh-converged; the record states which was run | `mesh-converge --analyses ddm`; fibre GMNIA + M0–M3 nsub ladder |
| **4** | **NSP (HR):** fibre; the 10% mesh rule applies only under `snl mesh-converge`. `snl run` makes ONE NSP run at rung M1 (nseg 4, nip 5) — not mesh-converged | `pushover --plasticity fibre` (default); mesh-converge NSP |
| **5** | **Dual-gate:** A∧B; after A no full 11-suite for FC; FC refine = **governing record(s) only**; null/empty FC never pass | `evaluate_nlrha_dual_gate` / `gate_b_fc` / `select_governing_fc_records`; FC refine `--n <suite> --only-records <i>`; see [FIBRE_MESH_CONVERGENCE.md](FIBRE_MESH_CONVERGENCE.md) |
| **6** | NLRHA solver: **Newton only**, NormDispIncr 1e-5 / 30; dt halved down to dt/32; > 12 consecutive failures = non-convergence; the record re-run once at dt/2. `numerics.nlrha_fallback = legacy` restores the old algorithm cascade (deliberately removed: it committed out-of-equilibrium states and biased peaks low). No Broyden reorder | `nlrha/run.py` (NL-R2-21) |
| **7** | PZ default **rigid** (NSP / NLRHA; the HR DDM defaults to scissors since 2026-12-11, see the user default decisions below); scissors/PZ = the one optional try in (1); **drop** ConcentratedPlasticity auto-ladder from product default | `panel_zones.mode=rigid`; PZ×1 only in NLRHA ladder; no L1/L2/L3 CP climb |
| **8** | NSP and DDM: up to **4** rungs. NLRHA: 2 method stages (ModIMK, panel zones ×1) plus up to 4 fibre rungs, i.e. up to **6** suites (plus Gate B probes). JSON scorecards (+ short md summary); the locked NLRHA stage is written as `<job>/nlrha/analysis_of_record.json` | `--max-rungs 4`; `mesh_convergence_scorecard_*.{json,md}` |
| **9** | **HR DDM GMNIA:** rigid end offsets / continuous FR beam–column continuity (Liu lesson) — stubs clamp(0.05 L, 3 in, 12 in) at both ends of EVERY non-secondary, non-link beam, pinned gravity beams included (the pin stays at the grid node outside the stub) | `GMNIAModel(rigid_end_offset=0.05)` default for non-portal HR; `--no-rigid-end-offset` to disable; the transfer gate checks the stubbed (analysed) model |

## CLI cheatsheet

```bash
# Product NLRHA method + mesh ladder
python -m snl mesh-converge JOB --analyses nlrha --tol 0.10 --max-rungs 4 --early-abort-nc 2

# NSP / HR DDM fibre mesh
python -m snl mesh-converge JOB --analyses nsp ddm --steltic-engine "$STELTIC_ENGINE_DIR"

# Standalone defaults
python -m pushover run JOB          # fibre
python -m nlrha run JOB             # ModIMK (imk); early abort OFF (full suite). --early-abort-nc N stops only once N records fail to converge AND that exceeds the 16.4.1.1 allowance; skipped records are listed in the report
python -m steltic_ddm run JOB       # HR: rigid offsets on; CFS portal: Tier-2 gate
```

## Grounding and acceptance defaults (scope fix 2026-12, area ground)

| Setting | Default | Notes |
|---|---|---|
| `snl collect` | the hub's pre-run grounding step; covers `material`, `beam_flexure`, `column_flexure`, `brace_axial` only | Everything else is a template value or hard-coded; no run-time comparison with the standard. A passage is used only when its returned id equals the request. |
| Collect without a model (MOCK) | warns; writes only `hinge_params_collected.partial.json`, `verified: false` | Never a verified file from the Ex22 example values. |
| `retrieval_log.md` | Collect appends a dated section | Never overwritten. |
| `snl run --no-collect` | off | Runs on the placeholders on purpose; the reports say so. |
| `snl review --max-searches` | 0 = no cap | |
| `--acceptance-decimals N` | **2** (user default decision 2026-12-11); `none` / `--acceptance-unrounded` = unrounded | Practice setting (half-up at N decimals) for the pushover level verdict (incl. the B7 column check), the NLRHA 16.4 suite checks (incl. B20) and the DDM φ<sub>s</sub>λ<sub>u</sub> check; disclosed in the reports. |

```bash
python -m snl run JOB --params JOB/hinge_params_collected.json [--acceptance-decimals none]
```

## User default decisions (2026-12-11)

The user made these decisions through Admin. Each one is its own commit (CHANGES_NL_SCOPE_FIX_2026-12.md, "User
default decisions 2026-12-11").

| Item | User's choice | Default now | Off / alternative |
|---|---|---|---|
| B29 acceptance rounding | "Default 2 decimals (Recommended)" | judged at 2 dp, half-up (D/C < 1.005 passes) for the NSP, NLRHA and DDM checks | `--acceptance-decimals none` / `--acceptance-unrounded` |
| B1 per-record force-controlled counting (NLRHA) | "ON, alongside mean check (Recommended)" | ON (16.4.1.1 item 3, a record exceeding φBR<sub>n</sub> is an unacceptable response); the 16.4.2.1 suite mean still governs element acceptance; both rows in the report | `force_controlled.per_record_unacceptable.apply = false` |
| B14 DDM transfer gate, moment frames | "Stubs + scissors panel zones (Recommended)" | `steltic_ddm run`: 0.05 L rigid end stubs + scissors panel zones (`--panel-zones scissors`, elastic springs) at moment joints; gate tolerance 5 % | `--panel-zones rigid`, `--no-rigid-end-offset` |
| B9 gusset out-of-plane springs (NLRHA physical-theory braces) | "Turn all on by default" | `brace_axial.physical_theory.gusset.mode = springs`: springs wherever gusset geometry / K is given; HR packages record none, so the ends stay pinned and the model warnings say so | `mode = off` |
| B9 round HSS / W physical-theory braces | "Keep them off" (2026-12-11; replaces "Turn all on" for this item) | **not changed: no defensible default** -- the cited literature (Hsiao et al. 2012) gives eps0 for rectangular HSS only; with `round_hss` / `w_shape` eps0, m and a source supplied they are on; otherwise Hysteretic truss, disclosed | supply the fatigue parameters |
| B19 max records per event (NLRHA selection) | "Turn all on by default" | **4** pairs per earthquake (name + year); basis: ASCE 7-22 Commentary C16.2.2 (non-mandatory; the standard sets no limit); the shipped P-695 far-field set has at most 2 per event, so it is unaffected | `--max-records-per-event 0` or `selection.max_records_per_event = null` |
| B17 collapse-drift stop (NLRHA) | "Keep them off" (2026-12-11; replaces "Turn all on" for this item) | **not changed: no defensible default** -- no fixed collapse drift ratio in ASCE 7-22 16.4.1.1 or its commentary (plan nlfix-defaults-001 q3/q4); a run still counts > 150 % of the mean limit as unacceptable (item 5) | `collapse_drift_stop.apply = true` + `drift` (engineer's value) |
| B22 DDM λ<sub>u</sub> deformation cap | "Keep them off" (2026-12-11; replaces "Turn all on" for this item) | **not changed: no defensible default** -- AISC 360-22 App. 1 1.3.2 / 1.3.3 give no numeric strain or drift cap (plan nlfix-defaults-001 q5/q6); λ<sub>u</sub> stays the peak | `--lambda-cap-drift` / `--lambda-cap-strain` (engineer's value) |
| B21 DDM panel zones | "Turn all on by default" | on, see B14 above | `--panel-zones rigid` |
| Buckling-brace Δ basis (Table C3.4; NSP and NLRHA) | "Yes, use Eq. C3-2" (final 2026-12-11) | Δ<sub>C</sub> = P<sub>CE</sub>L<sub>c</sub>/(EA<sub>g</sub>), P<sub>CE</sub> by AISC 360 Chapter E at F<sub>ye</sub>; Δ<sub>T</sub> = T<sub>CE</sub>L<sub>c</sub>/(EA<sub>g</sub>); backbone buckles at P<sub>CE</sub>; IO / LS / CP on the plastic deformation; work-point elastic part subtracted, plastic allowances not scaled by L/L<sub>c</sub>; `Pcr_expected_factor` removed (ignored, flagged) | `brace_axial.acceptance_measure = total` (measure only; the Δ basis has no switch) |

## Workflow rules (user decision 2026-12-12; RF-5, RF-8, RF-9)

Through Admin, the user approved RF-4 to RF-10 and made one rule: the workflow never stops to ask the user a question.
Any query is a workflow failure. It is reported with a recommended fix.

| Rule | Default now |
|---|---|
| RF-5 NSP vs NLRHA | `snl run` always runs the NLRHA, whatever the NSP did; an NSP failure never skips it. Where the NLRHA governs and fails, an NSP that did not complete is reported as **"not completed, superseded by the NLRHA failure"**. This status appears in `snl_run.json` (`steps.pushover.superseded`), `snl_summary.json` (`pushover.status`) and the four-analyses tile, and the step is not counted as a failed step. The NLRHA governs when the NSP is not permitted alone (ASCE 41 7.3.2.1: `nsp_status` not_permitted / permitted_with_LDP, or a higher-mode ratio above 1.30). An NSP counts as not completed if it stopped short of its target (time limit, stall, a direction pending, or a non-zero exit). A completed NSP keeps its own verdict, and an NSP that the NLRHA does not govern is judged as before. |
| RF-4 (b) aggregation route | `--agg-route auto` (or env `SNL_AGG_ROUTE`): the aggregation runs here when free memory ≥ 2.8 GB (`SNL_AGG_FLOOR_GB`) + the estimate (README_nlrha, "Aggregation"); otherwise on a tier-1 offload VM with `NLRHA_RESUME_ONLY=1`. |
| RF-4 (c) aggregation only | `snl run --aggregate-only` / `nlrha run --resume-only` set `NLRHA_RESUME_ONLY=1`; nothing is recomputed. |
| RF-12 NSP concurrent with the NLRHA (user decision 2026-12-14) | **Default `--nsp-mode concurrent`.** When both are asked for, `snl run` first runs the NSP higher-mode pre-check on the pushover model, without a push (`pushover run --precheck` → `pushover/nsp_precheck.json`, ASCE 41-23 7.3.2.1 item 2), and discloses it. The NSP then starts **at the same time as the NLRHA**, with its four push directions in parallel (one worker each, `--nsp-workers`, default 4); its console goes to `snl_run_pushover.log`. On a shared machine the NSP takes 4 cores and the NLRHA pool keeps `--parallel` only when both fit in the CPU count, otherwise the CPU count minus 4 (an 8-vCPU VM: 4 + 4). If the NLRHA verdict is NOT ACCEPTABLE, the NSP result is discarded, **"run concurrently, discarded: NLRHA failed (RF-12)"** (`steps.pushover.superseded`, `discarded: true`), never used as a pass, whatever the pre-check found; an NSP still running then is stopped. If the NLRHA passes or did not finish cleanly, the NSP keeps its own verdict (RF-5 still applies). Tier-2 offload starts the `po` VM with the NLRHA shards and applies the same discard after the aggregation; tier 1 does it in the VM's `snl run`. `--nsp-mode sequential` keeps the earlier order: NLRHA first when higher modes are significant, and the NSP not run ("not run, superseded by the NLRHA failure") when that NLRHA fails; on tier 2 (RF-21) the `po` VM only after the NLRHA verdict. |
| RF-29 Colab offload fleet (user decision 2026-12-14) | **`snl offload run --tier auto` runs the fleet whenever the NLRHA is in the steps.** The provisioning goal is asked once per job: `--goal fastest` (the documented default; recommended), `throughput` or `cost`. It is recorded in `JOB_RECORD.json` → `offload.goal`; with none, exit 7 and nothing is allocated. Target = one worker per analysis: NLRHA records × placements still to run + 4 NSP directions (11 records × 5 placements + 4 = 59; centre only 15). VMs are requested in parallel in priority order (G4, TPU v5e1, L4, High-RAM, T4 High-RAM, standard, T4) within discovered caps, all granted VMs kept, background top-up every 600 s. A precondition-failed refusal is a hard cap; an HTTP 503 is retried once after 60 s; a hang past the RF-26(c) watchdog skips the type. One flat queue, longest first on the fastest slot, no per-placement barrier; a lost VM's items are requeued; a failed item is retried once. The aggregation runs on one kept VM (RF-10 resume-only). `--tier 1|2|classic` keep the earlier layouts. docs/README_offload.md, "Getting the most CPUs on Colab". |
| RF-B NSP plateau-accepted maximum | Once V ≥ 0.98 V<sub>max</sub> and the secant tangent over the last ≥ 3 converged steps (and ≥ one nominal step dU<sub>0</sub> = H/1500) is ≤ **10 % K<sub>0</sub>** (initial elastic stiffness), a stalled push gets at most **3** consecutive step halvings, then stops and the maximum is accepted: "plateau-accepted maximum (slope ≤10% K0 over 3 steps)" with the values in `directions.<d>.plateau` and the report. Elsewhere the B11 rule (8 consecutive halvings) is unchanged, as are the tail ladder, the time limit (RF-1) and every shortfall rule. A stop short of δ<sub>t</sub> or 1.5 δ<sub>t</sub> is said plainly (`nsp.<level>.plateau_note`); nothing is extrapolated. Admin proposed 5 % K<sub>0</sub>; 10 % is used because the four Ex8 loop 3 pushes stalled on a hardening tangent of 7.5–9 % K<sub>0</sub> at V/V<sub>max</sub> ≥ 0.998, where 5 % would never have fired (+X spent about 37 of its 64 min halving there). Settings: `numerics.push_plateau` (true), `push_plateau_v_frac`, `push_plateau_slope_frac_k0`, `push_plateau_steps`, `push_plateau_max_halvings`. |
| RF-11 record key | The NLRHA resume key carries the analysis-code fingerprint and the job inputs (README_nlrha, "Aggregation"). Acceptance and report changes keep the saved records. |
| RF-18 column axial failure | Where the column compression P<sub>UF</sub> reaches P<sub>CL</sub> (or P<sub>ye</sub>), AISC 342-22 C3-12/C3-13 (or C3-5..C3-8) leave no flexural strength. The NSP and NLRHA column checks then report an **axial failure**: C3-9 is not evaluable and the D/C is the axial term (≥ 1). The former 1e-9 strength floor printed C3-9 ≈ 1e12. |
| RF-19 gravity connections | 16.4.1.1 item 4 and the 16.4.2.3 gravity beams are evaluated by default against the AISC 342-22 Table C5.7 single-plate shear-connection CP rotation. Precedence: user value > HR export `gravity_connection_geometry` > disclosed default (dbg = d, dmax = d/2, g = 0.5 in, with slab; open item). |
| RF-8 HR scope | Admin decides changes to the HR design scope that a redesign loop needs (members to resize, groups to split, a system change inside the user's brief) as workflow decisions, and records each one in the job's final report. Promotion to the design of record still needs the user's decision through Admin. |
| RF-9 no user stops | Where a packaged instruction or skill says "ask the user" or "stop for consent", the agent applies the documented default, logs the point as a workflow failure with a recommended fix (in the run log and the final report), and continues. If no safe default exists, it reports the bound it has (for example the NSP lower bound) and stops only that step, not the job. |

## Explicitly not product defaults

- ConcentratedPlasticity FBC auto-ladder (L1/L2/L3 PERFORM-like climb)
- CFS shell DDM
- Broyden-first algorithm reorder
- Merge policy: follow Michael’s current authorization

## Gate B null-FC honesty + governing-record refine

See [FIBRE_MESH_CONVERGENCE.md](FIBRE_MESH_CONVERGENCE.md), `/workspace/ddm_exemplars/analysis/REPO_UPDATE_NEXT_FC_NULL_AND_GATES.md`, and `/workspace/ddm_exemplars/analysis/REPO_UPDATE_FC_GOVERNING_RECORD.md`.

- After Gate A locks: refine finer mesh on the **governing FC record(s)** only (max per-record D/C on the suite-worst FC column among accepted motions).
- Not full 11, not arbitrary first `--n 1`.
- Unacceptable refine record → next candidate or `fc_refine_record_unacceptable` (never vacuous-pass).
