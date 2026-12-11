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
