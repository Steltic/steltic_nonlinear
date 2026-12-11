---
name: Steltic Nonlinear -- optional Colab offload (PACKAGED)
description: >-
  PACKAGED skill. Use only when the user has asked to run a job's `snl run` on Google Colab CPU VMs instead of this
  computer. Covers pins, overlays, the run, recovery and how to report an offloaded result. Runs only when asked; the
  local `snl run` workflow of Skill_SNL_PACKAGED.md is unchanged. The bundle uploads as it is (no scanning, no consent
  step, no kill switch; user decision 2026-12-12).
---
> **PACKAGED**: distribution copy. It contains no site-specific paths. The full reference is `docs/README_offload.md`.

# Optional Colab offload (PACKAGED)

Offload changes **where** `snl run` computes. It does not change what is computed, how it is judged, or any gate, hold
or review rule that applies to a nonlinear run. That includes the hold on nonlinear runs of real jobs until the user has
reviewed a re-run proposal, wherever one is in force. Offload suits **new jobs on clean `main`**. Out-of-repo overlays
are not packed unless the user opts in for that job.

## Hard rules

- **Only when asked.** Offload a job when the user has asked for Colab for that job (or for the workflow it belongs to);
  otherwise run `snl run` locally as usual.
  - `snl offload pack <job> --dry-run` is an optional preview of the files and the BUNDLE SHA-256; it is not a gate.
  - There is no consent step and no kill switch: `snl offload run` packs and uploads the bundle as it is.
- **Credentials.** The user installs the Colab CLI and signs in **in their own terminal** (`colab whoami`).
  - Never ask for, type or store a password, token or API key.
  - Never approve a consent screen.
  - If `preflight` shows the CLI is not signed in, report that and stop.
- **No scanning.** Every file of the bundle (the run's inputs, the pass-through files, the checkpoints with `--resume`,
  any overlay) is uploaded exactly as it is. Do not add unrelated files to a bundle; pass only the inputs the run needs.
- **Overlays.** Overlays are opt-in only (`--include-overlay`), on the user's per-job decision. Every overlay used must
  be named in your report.
- **Cost.** Report the compute-unit usage before and after the run, from the run record.
- **Do not leave VMs running.** If a run ends with exit 4 (stop not confirmed), or a runner died, run
  `snl offload recover <job>` or `snl offload sweep --stop`, then report the result. Never stop an assignment that
  `sweep` lists as not started by `snl offload`; report it instead.

## Sequence

1. `snl offload status`, then `snl offload preflight` (signed in? balance?).
2. `snl offload pack <job> --dry-run [--only …] [--pin …] [--include-overlay …] -- <snl run options>`. The DDM needs a
   recorded or `--pin`ned steltic commit.
3. `snl offload run <job>` with the same options. The command blocks while the VMs run: run it as a background job with
   its log in the job folder, and tell the coordinator first if it may exceed about 15 minutes.
4. Judge the results exactly as after a local run (Skill_SNL_PACKAGED.md and its constituent skills).

## Reporting an offloaded run

State all of the following:
- that the run computed on Colab VMs (tier and VM shapes);
- the pinned commits;
- the overlays (or "none");
- the bundle SHA-256 from the run record;
- whether every VM stop was confirmed;
- the compute units used.

Then report the engineering results with every limitation the local skills require. Exits 2, 6 and 130 are not
results:
- exit 2: the remote `snl run` reported a failed step;
- exit 6: incomplete (tier 2);
- exit 130: cancelled.

Report them as such. Never fill a gap with a local computation the user did not ask for.
