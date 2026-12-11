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
