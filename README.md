# Steltic Non Linear (SNL)

[![License: MIT](https://img.shields.io/badge/License-MIT-orange.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/Steltic/steltic_nonlinear?color=orange)](https://github.com/Steltic/steltic_nonlinear/releases)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](pyproject.toml)

![Steltic Non Linear](docs/img/social_nl.png)

The three nonlinear checks of a Steltic steel design, in one repository and one bot: **pushover** (ASCE 41-23 NSP
with AISC 342-22 components), **NLRHA** (eleven records per ASCE 7-22 Chapter 16) and the **Direct Design Method**
(a GMNIA fibre model with imperfections and residual stresses, every combination scaled to collapse) on a Steltic
design package.

- **Easiest start:** [Steltic Hub](https://github.com/Steltic/steltic_hub) installs this and the design module
  it needs in one window.
- **See the output first:** the pushover / NLRHA / DDM viewers at [stelticai.com](https://stelticai.com).
- **Video:** [Introducing Steltic Non Linear](https://www.youtube.com/watch?v=plRdmhvmozU).
- **Indian Standards edition:** [steltic_nonlinear_india](https://github.com/Steltic/steltic_nonlinear_india).

> **Prototype. Not for construction.** The repository `pushover/hinge_params.json` is a placeholder (red UNVERIFIED
> banner until a job copy filled from the standards is passed with `--params`); φ<sub>s</sub> is a literature value;
> Chapter 16 requires design criteria (16.1.4) and independent review (16.5). Every result must be checked and sealed by a
> licensed professional engineer.

`Steltic_nonlinear` takes the output package of **Steltic** (the HR Steel App design: `report.html`, `cfg.py`,
`model_opensees.py`, `design/…`, `viewer_3d.html`) and runs the three nonlinear analyses that the Steltic Grok Bot set
previously spread over three repositories and three bots:

| step | engine | question | outputs |
|---|---|---|---|
| **Pushover** | `pushover/` (ASCE 41-23 NSP, AISC 342-22 components) | mechanism, system strength Ω, target displacements, IO/LS/CP acceptance | `pushover/pushover_report.html`, `pushover_package.json`, `hinge_params_used.json`, curves, `pushover_viewer_3d.html` |
| **NLRHA** | `nlrha/` (ASCE 7-22 Chapter 16) | mean drifts and element demands under ≥ 11 MCE<sub>R</sub> pairs, Section 16.4 acceptance for the Risk Category | `nlrha/nlrha_report.html`, `nlrha_package.json`, `gm_scaling.json`, `raw_results.pkl`, `nlrha_viewer_3d.html` |
| **DDM** | `steltic_ddm/` (GMNIA system capacity) | load factor λ<sub>u</sub> of every ASCE 7 combination against φ<sub>s</sub>λ<sub>u</sub> ≥ 1 | `ddm_report.html`, `ddm_results.json`, `model_gmnia.py`, `ddm_viewer_3d.html` |
| **Comparison** | `snl/compare.py` | the Steltic design values beside the three results | `four_analyses.html`, `snl_summary.json`, `steltic_viewer_bundle.html` |

One command does all of it:

```bash
python -m snl run Ex22_SMF.zip --params ex22_hinge_params.json --steltic-engine /path/to/steltic/steel_engine
```

The Grok Bot **Steltic Nonlinear (SNL)** is set up like every other Steltic bot: create the bot, paste the two prompts in
`prompts/bootstrap_prompts.md` — Prompt 1 loads the skills (`Skill_querying_PACKAGED.md` from `steltic_grokbot` +
`skills/Skill_SNL_PACKAGED.md` from here), Prompt 2 starts "Clone https://github.com/Steltic/Steltic_nonlinear …" and
installs, proves the example and sets the per-job protocol. The bot then wraps the command in the engineering protocol: it retrieves the component parameters from ASCE/SEI 41-23 → ANSI/AISC 342-22
through Query file manager, fills the job copy of `hinge_params.json`, runs, judges each result with its own rules
(BPON levels for the Risk Category, Chapter 16 RC rules, the transfer gate and φ<sub>s</sub> class), and writes the
four-analyses narrative.

## Product defaults

See [`docs/PRODUCT_DEFAULTS.md`](docs/PRODUCT_DEFAULTS.md) (rules 1–9) and [`docs/FIBRE_MESH_CONVERGENCE.md`](docs/FIBRE_MESH_CONVERGENCE.md).

- **NSP / HR DDM:** fibre; the 10 % mesh rule applies only under `snl mesh-converge`. `snl run` makes one run (NSP at rung M1: nseg 4, nip 5; DDM at the CLI mesh: nsub 2/2/4, nip 5) — not mesh-converged, and the record says which was run
- **NLRHA:** ModIMK → PZ×1 → fibre+mesh; dual-gate; mesh-converge early abort on 2 NC once the 16.4.1.1 allowance is exceeded (plain `nlrha run`: full suite; records not run are always listed)
- **CFS DDM:** Tier 2 fidelity gate (no shell)

## Install

Most people should start with [Steltic Hub](https://github.com/Steltic/steltic_hub), which sets this up with
the design module it needs. To install it on its own (Python 3.10–3.12):

**Windows (PowerShell)**

```powershell
git clone https://github.com/Steltic/steltic_nonlinear
cd steltic_nonlinear
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .                                        # openseespy, numpy, scipy, matplotlib; ground motions ship in records/
$env:STELTIC_ENGINE_DIR = "C:\path\to\steltic\steel_engine"   # the DDM regenerates the ASCE 7 combinations
python -m snl inspect examples/Ex22_SMF
python -m snl report  examples/Ex22_SMF
```

**macOS / Linux**

```bash
git clone https://github.com/Steltic/steltic_nonlinear
cd steltic_nonlinear
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
export STELTIC_ENGINE_DIR=/path/to/steltic/steel_engine
python -m snl inspect examples/Ex22_SMF
python -m snl report  examples/Ex22_SMF
```

`STELTIC_ENGINE_DIR` points at the `steel_engine` folder of a `git clone` of
[steltic](https://github.com/Steltic/steltic).

## Command line

    python -m nlrha hazard <package> --lat .. --lon ..   # site hazard -> nlrha/site_hazard.json
    python -m nlrha library <folder>                    # index a folder of .AT2 / CSV pairs
    python -m nlrha criteria <package>                  # 16.1.4 design criteria (docx + html)
    python -m snl feedback <job> [--loop ...] [--run]   # the three loops back to HR Steel

```
python -m snl collect <job folder> [--out hinge_params_collected.json]                  # FIRST: pre-run grounding (below)
python -m snl run <package.zip | folder> [--out DIR] [--steltic-engine DIR] [--params job_hinge_params.json] [--no-collect]
                  [--only pushover nlrha ddm] [--skip ...] [--parallel 2]
                  [--site-class D] [--risk-category IV] [--n-records 11] [--dt 0.01] [--integrator hht|newmark]
                  [--tail auto|fine_step|arclength|none] [--time-limit-s 7200] [--post-cap-ratio 0.5] [--no-block] [--acceptance-decimals N]
                  [--allow-cfg-fallback] [--resume] [--aggregate-only] [--agg-route auto|local|offload]
python -m snl report  <job folder> [--acceptance-decimals N]   # four_analyses.html + snl_summary.json + the viewer hub from what exists
python -m snl inspect <package.zip | folder> [--steltic-engine DIR] [--allow-cfg-fallback]
python -m snl review  <job folder> [--focus "..."] [--no-standards] [--max-searches N]   # the model's review (below); N = 0 (default) is no cap
python -m snl revise  <job folder>                                                       # after review: retrieve and record clause citations (below)
python -m snl confirm <job folder> [--check] [--json] [--by NAME] [--note TEXT]          # user-designed building (below)
```

**The package's `cfg.py` must execute.** `snl run` and `snl inspect` execute `cfg.py` with the HR engine
(`--steltic-engine` / `STELTIC_ENGINE_DIR`). If it cannot be executed (a missing import or file), they stop and name what
is missing. `--allow-cfg-fallback` proceeds on the fallback basis: seismic factors from `calc_package.json`, then the named
factors in `report.html`, loads and heights from tool defaults and the model. The use of the flag is disclosed in
`snl_run.json`, `cfg_fallback.json`, `four_analyses.html` and `snl_summary.json`.

**Grounding: how the component parameters reach the standards (`snl collect`).** The repository
`pushover/hinge_params.json` is a placeholder (`verified: false`). Before `snl run`, `snl collect` is the pre-run
grounding step; the hub runs it as "Collect specification values", with `RAG_API_URL` pointing at the Query file
manager's `rag_server.py`, and keeps Run analyses closed until it succeeds. The code is here (`snl/collect.py`):

- **What it covers -- four groups only:** `material` (R<sub>y</sub>, AISC 341-22 Table A3.2 / AISC 342-22 Table A5.2),
  `beam_flexure` (AISC 342-22 Table C5.5 for FR moment connections, else Table C2.2), `column_flexure`
  (Table C3.6 and Sec. C3.4a) and `brace_axial` (Table C3.4, with Table A3.2 for the brace R<sub>y</sub>). Every other
  value -- `nsp` (C<sub>m</sub>, C<sub>1</sub> site factor *a*, hazard levels, K<sub>e</sub> fraction, push extent), `gravity_for_pushover`, `numerics`, `fema_p695`, `panel_zones`, BRB / EBF and cyclic
  deterioration groups, and the constants coded in the engines (C<sub>0</sub>, C<sub>2</sub>, K<sub>e</sub> at 0.6 V<sub>y</sub>, the BPON
  table, Q<sub>G</sub>, the Chapter 16 rules in `nlrha/ch16_params.json`, φ = 0.9) -- is a template value or hard-coded;
  Collect does not read it and no code compares it with the standard at run time.
- **How:** the lookups are fixed exact ids (no model chooses what to search); a passage is used only when its
  document and returned table / section / equation id equal the request (others are recorded as not found); the
  row is chosen from the building; a model transcribes `{value, quote}` per field; the program
  accepts a value only when the quote occurs in the passages and every number of the value is in the quote, then
  validates each group (shape, ranges, ordering, a source naming a table and a page). Table C3.6 is read by the
  program itself where the converted cells allow exactly one reading.
- **Outputs (job folder):** `hinge_params_collected.json` with `verified: true` only when every needed group
  passed, else `hinge_params_collected.partial.json`; `collect_evidence.json` (building facts, every search and
  passage, problems, `not_found`); `collect_transcript.jsonl`; a dated "snl collect" section appended to
  `retrieval_log.md` (never overwritten). Without a model connection (MOCK) Collect warns loudly and writes only
  the `.partial` file with `verified: false`.
- **`snl run`** uses `--params` if given, else `<job>/hinge_params_collected.json`, else the placeholder;
  `--no-collect` runs on the placeholder on purpose and the reports say the values were not collected. At run time
  only provenance is checked (unquoted, template or MOCK fields turn the red UNVERIFIED banner on), never numbers.
- **States:** *verified* -- values read from the converted standard with table and page; *grounded* -- `snl revise`
  retrieved and cited a clause per group but did not read values from it ("retrieval is not the check");
  *unverified* -- placeholders.
- **The agent route** (QFM plans, then a job parameter file passed with `--params`) is the manual equivalent and
  covers more than Collect does (see `skills/Skill_SNL_PACKAGED.md`, steps 1-2).

**Acceptance rounding.** The checks are judged at 2 decimals, half-up, by default (user default decision
2026-12-11): a computed D/C below 1.005 passes, a φ<sub>s</sub>λ<sub>u</sub> of 0.995 or more passes. This applies to the
pushover level verdict (including the force-controlled column check), the NLRHA 16.4 suite checks (including the
gravity-system checks) and the DDM φ<sub>s</sub>λ<sub>u</sub> ≥ 1 check. `--acceptance-decimals N` (on `snl run`, `snl
report`, `pushover run`, `nlrha run/report`, `steltic_ddm run/report`) sets another number of decimals;
`--acceptance-decimals none` (or `--acceptance-unrounded`) judges unrounded, as earlier builds did. The consoles
print computed and judged values and the reports disclose the setting. It is a practice setting, not a
specification rule.

**User-designed building.** A package HR Steel built in build-only mode (a building the user designed, modelled as
given: `provenance.json` beside `cfg.py`) must be confirmed before the long runs: `snl confirm` checks that nothing is
open, the systems are version 1 systems, `cfg.py` is the generated one and the model's elements and masses match the
description, and compares the user's own T1 / V / W (warning only -- the run proceeds and the difference is printed).
It writes `nl_basis.json`; `snl run` refuses (exit 3) a build-only package without it, or whose `cfg.py` changed since.
Every report, the four-analyses sheet, `snl_summary.json` and the 16.1.4 document then carry *User-designed building:
design basis supplied by the user, not checked by Steltic HR*, with the accepted defaults (`pushover/user_designed.py`,
`tests/test_user_designed.py`).

`run` unpacks the zip next to itself (or into `--out`), then runs the three engines **in sequence, each in its own
process** (openseespy is a process singleton), logging to `<job>/snl_run.log` and `<job>/snl_run.json`. A failing step does
not stop the others. The individual engines remain callable on their own (`python -m pushover run …`, `python -m nlrha run
… / report …`, `python -m steltic_ddm run … / report … / viewer …`) with the options documented in `docs/README_pushover.md`,
`docs/README_nlrha.md` and `docs/README_ddm.md`. Typical times for a 250–700-member building on two cores: pushover 5–15 min,
NLRHA 30–90 min (dt 0.01 s), DDM 30–70 min.

**Workflow defaults (2026-12-12).** The NLRHA is always run. Where it governs and fails, an incomplete NSP is reported as "not completed, superseded by the NLRHA failure" (RF-5). Where higher modes make the NSP not permitted alone, the NLRHA runs first, and the NSP is "not run, superseded by the NLRHA failure" when the NLRHA fails (RF-12). The NLRHA aggregation streams the saved records, and it moves to a tier-1 offload VM when free memory is short (`--agg-route auto`, RF-4). The workflow never stops for a user question: a question is logged as a workflow failure with a recommended fix (RF-9). See docs/PRODUCT_DEFAULTS.md, "Workflow rules".

Optional: `python -m snl offload …` runs the same `snl run` on Google Colab CPU VMs under the user's own Colab sign-in. It runs only when called. The job bundle (the inputs the run reads) is uploaded exactly as it is, with no scanning, no consent step and no kill switch (user decision 2026-12-12); `snl offload pack --dry-run` previews it. With the NLRHA in the steps it runs a fleet, one worker per analysis, after a provisioning goal is chosen once per job (`--goal fastest|throughput|cost`; exit 7 when none is recorded); see "Getting the most CPUs on Colab" in `docs/README_offload.md` and `contract/OFFLOAD_START.md`.

## Site-specific ground motions (16.2)

`python -m nlrha hazard <package> --lat 34.05 --lon -118.25 --site-class D [--cs-period 1.0 0.3] [--t1 1.1]` pulls the
ASCE 7-22 multi-period MCE<sub>R</sub> spectrum from the USGS design-maps service and the mean M / R / ε (with the
contributing faults) from the USGS NSHM disaggregation at the conditioning period, builds conditional (mean) spectra
(Baker 2011 form, Baker & Jayaram 2008 correlation), screens the site for near-fault sources and the pulse share that
implies, and writes `nlrha/site_hazard.json` + `site_hazard.html`. `nlrha run --target mcer|cs` then selects and
scales against the site-specific target, ranking records by spectral shape **and** M / R consistency with the
disaggregation (16.2.2), reserving the pulse share for records flagged `pulse` in their index. The library grows
beyond the shipped FEMA P-695 far-field set with `--records-set <folder> ...`: folders of PEER `.AT2` pairs (NGA-West2
downloads with their `_SearchResults.csv`) or two-column CSVs are indexed on the fly (`python -m nlrha library <folder>`).
See `docs/README_nlrha.md`.

## Design criteria document (16.1.4)

`python -m nlrha criteria <package> [--project ...] [--engineer ...] [--reviewer ...]` — and every `snl run` — drafts
the Section 16.1.4 design criteria document from the package, `ch16_params.json`, the hinge parameters, the site
hazard, the selected suite and any results on file: scope, governing documents, hazard, ground motions, modelling,
acceptance criteria, the linear basis (16.1.2, including any drift relief), the 16.5 review scope, open items, the
retrieval log. Written as `design_criteria_16_1_4.docx` (for mark-up; no python-docx needed) and `.html`.

## The review (the model reads the run)

`python -m snl review <job>` — the **Review** tab in the hub — hands the model what the run measured and gets the
engineer's review back: verdict, what was measured, every Chapter 16 criterion with its value, limit and clause,
the pushover mechanism and BPON levels, the DDM capacity, the design basis against the §16.1.4 draft, what to
change and why (ranked), open items. `snl/review.py` gathers the evidence from the files in the job folder
(`snl_summary.json`, `nlrha/nlrha_package.json`, `pushover/pushover_package.json`, `ddm_results.json`,
`design/calc_package.json`, `cfg.py`, the criteria draft, any feedback loops) into one bounded document — every
number from a file, nothing invented — and the model may call one tool, `search_engineering_standards`, which
posts to `RAG_API_URL` (in the hub: the Query file manager's standards server, started for the run) so the
clauses it cites are read from the corpus and cited with their page; a clause it could not find is marked
UNVERIFIED. Outputs: `review.md`, `review.html`, `review_transcript.json` (the evidence and every passage read).

The connection comes from the environment the hub sets for the run — `STELTIC_LLM_BASE_URL`, `_API_KEY`, `_MODEL`,
`_PROVIDER`, `_REASONING`, `_MAX_TOKENS` (OpenAI-compatible chat completions; OpenRouter reasoning control and
provider pinning when the base URL is OpenRouter; `<think>` spans and `reasoning_content` deltas both land in the
reasoning stream). Model `MOCK` writes the review offline from the evidence alone, still running the same standards
searches. While it works the step prints one JSON event per line — `reasoning`, `token`, `tool`, `tool_result`,
`milestone`, `status`, `usage` — which the hub shows the way it shows HR Steel and CFS: the model's text on the run
line, its reasoning in the separate box, one line per search. `--focus` puts the engineer's question first;
`--no-standards` skips the corpus; `--max-searches N` caps the tool calls (default 0: no cap).

The search carries the retrieval skill HR Steel's tool has (`snl/rag.py`), so a zero-hit answer is never left
for the model to interpret. Before the first search the server's `/healthz` says which documents the corpus on
this PC actually holds; that list goes into the model's instructions (*DOCUMENTS IN THE CORPUS — present … ;
ABSENT …*) and into the run log, and a search for an absent document is answered at once as a **corpus gap**
(convert it on the Query file manager's Convert tab under its canonical stem — `ASCE7`, `ASCE_41_23`,
`AISC_342_22` … — then Rebuild index), is not counted against the budget, and makes one wide search across the
documents that are present instead. A miss climbs a ladder before it may be a miss — as asked; without the
clause / chapter filter; the id as an exact lookup; any document — and the result says which rung and which
document supplied the passages, so the model cites the document the text is from. `review_transcript.json`
records every rung of every search.

## Feedback loops back to HR Steel

Once the Chapter 16 run is complete, the **Feedback** tab (hub) or `python -m snl feedback <job>` offers three
re-design loops — design drift to the measured response (16.1.2 relief, RC I–III), resize by system role, mechanism
shaping through SCWB and panel zones — each with a reviewed change set, the brief HR Steel's agent applies, a
verification with the same analyses, and one button to make a verified candidate the design of record. See
`docs/README_feedback.md`. The tab shows the re-design as the hub shows a design run: HR Steel's streamed text in
**Model output** and its reasoning stream in its own **Model reasoning** box (the loop relays the agent's
`reasoning` events as `hr_reason`, as it relays `token` as `hr_text`).

## The comparison sheet

`four_analyses.html` is data-driven: it reads `report.html` (design drift table, base shears), `design/calc_package.json`
(D/C), the three package files, and writes five sheets — the four verdicts, what each package answers, the same quantities
four ways (periods; design force vs effective yield strength; Ω vs Ω<sub>0</sub> vs λ<sub>u</sub>; MCE<sub>R</sub> roof
displacement δ<sub>t</sub> vs the record mean; storey drift design vs NSP vs suite mean/max against both limits;
deformation- and force-controlled components), the records / element checks / sweeps in full, and the disclosures read from
the outputs (tail status, post-capping ratio, integrator and time step, retried records, φ<sub>s</sub> statuses). Packages
that were not run are shown as *not run*. `snl_summary.json` carries the same numbers for the bot. The engineering
interpretation is the bot's narrative; `docs/ex18_four_analyses.html` and `docs/ex22_four_analyses.html` show what that
narrative looks like for a wind-governed R = 3 braced frame and a Risk Category IV SMF.

## Viewers

Every engine writes its 3-D viewer (three.js vendored, MIT; opens from disk) in the style of Steltic's `viewer_3d.html`:
same geometry, orbit controls, palette (grey elastic · yellow yielded · purple buckled brace · amber > IO/LS · red > CP ·
dark red beyond b), plastic-hinge dots and panel layout. The strip Steltic · Pushover · NLRHA · DDM in each viewer is a
module selector (greyed where the sibling file is missing) and `steltic_viewer_bundle.html` in the job root shows the four
in one page. One viewer core (`viewer_core.py/.html`) is kept as identical copies inside the three engines so each can still
be shipped alone; `tests/test_snl.py` asserts they match.

## Repo map

`snl/` orchestrator, comparison, the review (`review.py`, `llm.py`, `rag.py`) and the feedback loops · `pushover/`, `nlrha/`, `steltic_ddm/` the three engines (unchanged import names) ·
`records/` FEMA P-695 far-field set · `skills/` the SNL skill and the three constituent skills · `prompts/` Grok Bot set-up ·
`contract/DDM_START.md` · `docs/` engine READMEs, scoping documents, φ<sub>s</sub> sources, the two example narratives ·
`examples/Ex22_SMF` (6-storey RC IV SMF, all outputs, the AISC 342-verified job parameter file) and `examples/Ex18_R3`
(8-storey R = 3 X-braced, all outputs) · `tests/`.

## Tests

`python -m pytest tests -q` from the repo root (a few minutes; needs openseespy). `test_feedback.py`, `test_loop.py`
(against `tests/fake_hr.py`, a stand-in HR Steel server), `test_site_hazard.py` (canned USGS responses, no network) and
`test_design_criteria.py` cover the feedback loops, the site-specific hazard and the 16.1.4 document; `test_review.py` drives the
review against a fake OpenAI-compatible server and a fake standards server (stdlib, no network, no model). `test_snl.py` covers packaging, the
identical viewer cores, zip unpacking, `snl report`, the `snl run` step selection with stubbed engines, and the
four-analyses sheet regenerated from both examples; `test_pushover.py`, `test_nlrha.py` and `test_ddm.py` are the three
engines' own smoke tests pointed at the packaged examples (the DDM Ex18 ingest/gate test needs `STELTIC_ENGINE_DIR`);
`test_viewer_core_*.py` renders a small frame through each engine's copy of the viewer core.

## License

MIT (see `LICENSE`, `NOTICE.md`). No specification text is included; clause and table numbers are retrieval targets for
Query file manager.

## Fibre mesh-convergence

Fibre is the default plasticity for NSP and NLRHA (`--plasticity fibre --member-nseg 4`).
DDM remains fibre GMNIA. Run a mesh ladder with a **10%** relative stop band:

```bash
python -m snl mesh-converge <job> --analyses nsp nlrha ddm --tol 0.10
```

See [`docs/FIBRE_MESH_CONVERGENCE.md`](docs/FIBRE_MESH_CONVERGENCE.md).
