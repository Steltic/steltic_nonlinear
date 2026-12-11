# NL scope fix, 2026-12 (job nl-method-summary)

## ground

Owner: Steltic Nonlinear · nlfix-ground. Grounding plan: nlfix-ground-001 (Query file manager; out-file
`engineering_rag/queue/out/nlfix-ground-001.json`, PDF check `nlfix-ground-001.pdf_fallback.json`).

### snl collect (B31, B32, B33, B34, agent transcription)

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
- **Agent transcription (new, optional, default unchanged)**: `snl collect <job> --transcription <file>`
  takes `{group: {field: {value, quote}}}` from an agent instead of a model call; each value passes
  `check_field` and each group `validate`, as for a model. `--passages <queue/out/plan.json>` answers the
  lookups from a Query file manager out-file instead of `RAG_API_URL`. `--print-plan <plan_id>` writes the
  building's lookups as one QFM plan (`collect_plan.json`) and an empty `collect_transcription_template.json`.
  No external LLM and no API key are involved. A group the agent leaves out is read by the program where it
  can be (Table C3.6 decoder), else missing, never MOCK.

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

### Collect extension for the nsp group (B35, Collect side)

- `snl collect` also reads the `nsp` keys the engine uses: `C1_site_factor_a.{A..F}` (ASCE 41-23 Eq. 7-30
  where-list) and `Cm_1_2_stories`, `Cm_steel_MF_3plus_stories`, `Cm_steel_CBF_3plus_stories`,
  `Cm_steel_EBF_3plus_stories`, `Cm_other_3plus_stories` (ASCE 41-23 Table 7-4). Grounded: plan
  nlfix-ground-001 q3 (Table 7-4 by id; the first hit of an exact lookup can be Table 17-4, refused by B34)
  and q4 (Eq. 7-30, Sec. 7.4.3.3.2). QFM PDF check: the where-list prints a for A/B, C and D/E/F only (no BC,
  CD, DE values in Eq. 7-30).
- The group is EXTENDED: it is kept only when every field passes the quote checks and validation; otherwise the
  template values stay (the run-time provenance check, area nsp, names them) and it never closes Run analyses.
  `collect_evidence.json` records `extended.nsp`. The fields not read (hazard levels, Ke fraction, push extent,
  load pattern, default site class) stay in `unverified`.
- Not extended: `gravity_for_pushover` (ASCE 41-23 gravity is Sec. 7.2.3 / Eq. 7-3, not 7.2.2 -- QFM
  correction on nlfix-ground-001 q7; the engine-read keys are being changed by area model-a), BPON Table 2-5
  (hard-coded in `pushover/performance.py`, not a params key; QFM confirms the structural levels match), and
  `fema_p695` (FEMA P-695 is not in the local corpus).
- Effect on results: none when the corpus cells equal the template values (Cm 0.9 / 1.0 and a = 130 / 90 / 60
  per the PDF check); a different reading would change Cm or C1 and so the NSP target displacement.

### Wording (A23, A24)

- README.md (command list and a new "Grounding" paragraph), skills/Skill_SNL_PACKAGED.md (step 2a),
  docs/PRODUCT_DEFAULTS.md (grounding and acceptance defaults): `snl collect`, `--no-collect`,
  `hinge_params_collected.json`, `collect_evidence.json`, `snl revise`, the verified / grounded / unverified
  states, exactly which groups Collect covers, the agent route as the manual equivalent, the agent-transcription
  input and `--acceptance-decimals`.
- A24: `snl review --max-searches` default documented as 0 (no cap), matching `snl/cli.py`.
