# START HERE: running `snl run` on Colab VMs (`snl offload`)

This is the agent contract for the optional Colab offload. The full reference is `docs/README_offload.md`. The
packaged skill is `skills/Skill_colab_offload_PACKAGED.md`.

## The one question: the provisioning goal (RF-29)

When the NLRHA is in the steps, `snl offload run` runs a **fleet**: one worker per analysis, on as many Colab VMs as
the goal allows. The goal is asked **once per job**:

| Goal | Use |
|---|---|
| `fastest` | The documented default, and recommended. As many workers as the job has analyses, accelerator VMs included, cost not a factor. |
| `throughput` | Several jobs at once. Same machine order; per-type caps shared through the slot registry. |
| `cost` | CPU VMs only, cheapest per vCPU (about 30 workers). |

**Exit code 7 = GOAL NEEDED.** The run allocated nothing. Do not choose a goal yourself:
1. Ask your coordinator (Admin), who asks the user.
2. Re-run the same command with `--goal <answer>`.
3. The goal is then recorded in `JOB_RECORD.json` (`offload.goal`). Later loops of the job reuse it without asking.

## How many workers

- Target = NLRHA records × mass placements still to run, + 4 for the NSP (its four directions).
- With accidental torsion, an 11-record suite has 5 placements: 55 + 4 = **59**. With the centre placement only it is
  11 + 4 = **15**.
- One worker per vCPU; memory does not limit the count.

## What the fleet does by itself

- **Allocation.** It asks for VMs in priority order (G4, TPU v5e1, L4, High-RAM, T4 High-RAM, standard, T4), within
  the caps.
- **Keeping VMs.** It keeps every VM granted and starts with what it has. Every 10 minutes it tops up in the
  background.
- **Refusals.** A "precondition failed" refusal is a cap. An HTTP 503 is retried once after 60 s. A hung request
  skips the type.
- **No probe.** There is no separate probe step; do not write one. Availability changes all the time, so the request
  itself is the probe.

## Exit codes

| Code | Meaning | What to do |
|---|---|---|
| 0 | Complete. | Judge the results as after a local run. |
| 1 | Error (pin, bundle, allocation). | Report it. |
| 2 | The remote `snl run` reported a failed step. | Report it; not a result. |
| 4 | A VM stop could not be confirmed. | `snl offload recover <job>` or `snl offload sweep --stop`, then report. |
| 6 | Incomplete: an item failed twice, a VM was lost with work not recovered, or a VM was left running after lost contact. | `snl offload attach <job>` or `recover`; report as incomplete. |
| 7 | No provisioning goal; nothing ran. | Ask the coordinator (Admin), then re-run with `--goal`. |
| 130 | Cancelled. | Report it. |
