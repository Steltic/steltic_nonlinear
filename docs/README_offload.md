# Optional: run `snl run` on Google Colab CPU VMs (`snl offload`)

`snl offload` runs the same `snl run` (pushover, NLRHA, DDM) on one or more Google Colab CPU virtual machines instead of
this computer and brings the results back into the job folder. It is optional: it runs only when `snl offload run` is
called, and `snl run` on this computer works exactly as before.

**No upload blocks (user decision 2026-12-12).** The job goes to the user's own Colab VM under the user's own account,
and the user has decided that the data is not sensitive. Offload therefore uploads whatever is in the bundle (below)
exactly as it is: there is **no scanning, no stripping, no path / file-type / content block, no per-job consent step and
no kill switch**. The earlier privacy guard (`privacy.py`), the consent record (`consent.py`, `snl offload consent`),
the job denylist and the kill switch (`SNL_OFFLOAD_DISABLED`, `~/.steltic/offload.disabled`) were removed.

**Scope (user decision 2026-12-11).** Offload is meant for **new jobs on clean `main`**:
- The VM installs the pinned, pushed commits from GitHub.
- Out-of-repo overlays are **not** packed by default. A user who needs one opts in for that job with
  `--include-overlay <path>`.

## What the user does (once)

1. **Install the Colab CLI.** The user installs it themselves, from PyPI: `uv tool install google-colab-cli`. The tests
   ran against google-colab-cli 0.8.1.
   - `snl offload` finds the CLI as `colab` on PATH, or at the path in `COLAB_EXE`.
   - Nothing in this repository installs it.
2. **Sign in with their own Google account, in their own terminal:** `colab whoami`.
   - The sign-in is the CLI's copy-paste code flow.
   - The CLI stores the token in the operating system's credential store.
   - `colab logout` removes it.
   - The `snl` commands never answer a sign-in prompt: their stdin is closed, so a CLI that is not signed in fails
     instead of waiting.
   - No credential or API key is ever requested or stored by `snl`.
3. **Plan and cost.** VM time is billed in Colab compute units on the user's own Colab plan.
   - Observed rate for a high-memory CPU VM (8 vCPU, about 51 GB): about 0.26 units per hour per VM.
   - Observed runs cost about 0.4 to 1.2 units each.
   - Tier 2 runs up to four VMs, one after another or side by side. The RF-29 fleet runs as many as the goal
     asks for (see "Getting the most CPUs on Colab").
   - `snl offload preflight` shows the balance. Every run records `colab usage` before and after.
4. **Check:** `snl offload status` (local only) and `snl offload preflight` (contacts Colab: version, whoami, usage,
   sessions).

## Per job: preview (optional), run

```
snl offload pack <job> --dry-run [run options] [-- <snl run options>]     # optional preview, not a gate
snl offload run  <job> [run options] [run-only options] [-- <snl run options>]
```

**`pack --dry-run`** is an informational preview. It prints:
- every file to be uploaded (as it is), with its size and sha256;
- the other files of the job folder, counted per folder, which are not packed because the run does not read them;
- the pins, the constraints, the remote `snl run` arguments and the overlays (none by default);
- the **BUNDLE SHA-256**, which identifies the bundle in the manifest and the run record.

**`run`** plans the bundle, packs it and uploads it. No consent record is read or needed. The bundle hash is recorded
in `colab_offload/job_bundle_manifest.json` and in the run record.

**Run options** (these define the bundle; give the same ones to pack and run if you want the preview to match):

| Option | Meaning |
|---|---|
| `--only pushover nlrha ddm` | Steps to run. Default: all three. |
| `--pin steltic_nonlinear=<sha>` / `--pin steltic=<sha>` | Commits the VM installs. Default: `JOB_RECORD.json` → `repositories`, or `offload_pins.json`. If neither is present, steltic_nonlinear defaults to the running checkout, and only when that checkout is clean and its commit is on `origin/main`. steltic (the HR engine) must be recorded or pinned whenever the VM needs it: for the DDM (it regenerates the load combinations) and for every HR package with a `cfg.py`, whatever the steps -- each step executes `cfg.py` through the HR engine, and without it the basis would come from fallbacks. Offload then passes `--steltic-engine` to every VM and the dry-run says so ("HR engine on the VM"). A missing pin is refused. The VM fetches a commit only by its full 40-character sha, so an abbreviated pin is expanded here from the local checkout (steltic_nonlinear: the running code; steltic: `$STELTIC_ENGINE_DIR`) and refused when it does not resolve (RF-29 smoke finding). |
| `--include-overlay <file or folder>` | Opt-in, repeatable. Uploaded under `overlays/NN/` and put first on `PYTHONPATH` on the VM. Listed and hashed in the manifest, and disclosed in `snl_summary.json`, `snl_run.json` and the banner of `four_analyses.html`. |
| `--constraints <file>` | Package constraints for the VM. Default: `snl/offload/constraints.txt` (openseespy / numpy / scipy / matplotlib at the versions tested here). |
| `--no-resume` | Do not upload NLRHA record checkpoints and do not pass `--resume`. |
| `--resume-only` (run) | RF-10: tier-1 aggregation only. One VM runs `snl run --resume` with `NLRHA_RESUME_ONLY=1`, so a missing or stale record stops the run instead of being recomputed. Needs the NLRHA in the steps and the record upload. Not with `--no-resume` or `--tier 2`. `snl run --agg-route auto|offload` calls it when local memory is short (RF-4 b). |

**After `--`:** everything there is passed to `snl run` on the VM.
- File options (`--params`, `--ch16`, `--spectrum-file`, `--site-hazard`) are uploaded to `offload_inputs/` and rewritten
  to the VM path.
- `--records-set` folders that exist here are uploaded the same way. Set names are passed through unchanged.
- `--out`, `--steltic-engine`, `--only`, `--skip` and `--resume` are refused there, because offload sets them.

**Run-only options:**

| Option | Meaning |
|---|---|
| `--tier auto\|fleet\|1\|2\|classic` | RF-29: `auto` runs the fleet whenever the NLRHA is in the steps (one VM otherwise); see "Getting the most CPUs on Colab". `1` / `2` keep the earlier single-VM / two-shard layouts. `classic` is the pre-RF-29 automatic choice: tier 2 when the schedule has ≥ 800 members (`--tier2-member-threshold`), tier 1 when fewer than 2 Colab slots are free. |
| `--standard-shape` | Use a standard CPU VM instead of a high-memory one. |
| `--allow-standard-shape` | If no high-memory VM is available, use a standard one. This fallback is disclosed. Without this option the run stops instead. |
| `--max-concurrent-vms` | Maximum number of VMs running at the same time. |
| `--checkpoint-interval-s` | How often NLRHA record checkpoints are synced back. |
| `--poll-seconds` | How often the VM is polled. |
| `--slice-time-limit-s` | Runner backstop (default 0 = off): stop a VM whose solver has run this long, after pulling its partial results. |
| `--upload-chunk-mb` | RF-13 (default 8): a bundle larger than this goes up in parts of this size; the VM joins them and checks the byte count and sha256 before unpacking (a failed check stops the run, VM stopped). `0` = one upload as before. Ex8: a 29.5 MB bundle failed `colab upload` three times with a write timeout. |

## Getting the most CPUs on Colab (RF-29 fleet; user decision 2026-12-14)

When the NLRHA is in the steps, `snl offload run` (`--tier auto`, or `--tier fleet`) runs a **fleet**: one worker per
vCPU on as many Colab VMs as the job can use, all fed from one queue. `--tier 1` and `--tier 2` keep the earlier
single-VM and two-shard layouts.

### 1. The goal (asked once per job)

The run needs a provisioning goal: `--goal fastest | throughput | cost`, or the goal recorded for the job.

| Goal | Meaning |
|---|---|
| `fastest` | **The documented default; recommended.** The fastest single job, cost not a factor: as many workers as the job has analyses, accelerator VMs included. |
| `throughput` | Several jobs at once, cost not a factor. The same machine order, but the per-type caps are shared between the jobs through the slot registry. |
| `cost` | Lowest cost: CPU VMs only, cheapest per vCPU first (3 High-RAM + 3 standard = 30 workers, about 1.0 CU/h). |

- The goal is recorded in the nearest `JOB_RECORD.json` above the job folder (`offload.goal`, `goal_recorded`,
  `goal_source`; the search stops at `$SNL_JOBS`), so it is asked **once per job**, not once per design loop.
- **Exit 7, goal needed.** Without `--goal` and without a recorded goal, the run allocates nothing, prints
  "GOAL NEEDED" with the three options and exits with code **7**. An agent then asks its coordinator (Admin), who asks
  the user, and re-runs with `--goal`. The agent never picks the goal itself.

### 2. The target: one worker per analysis

Target workers = NLRHA analyses still to run + 4 (the NSP, its four push directions run in parallel, RF-A).

- With accidental torsion (16.3.4), each record is run at 5 mass placements (centre, ±X, ±Y). An 11-record suite is
  11 × 5 = **55** NLRHA analyses; with the NSP, **59** run at once at the peak. Records already saved with matching
  keys are not counted.
- "57 (55?)": **55** is the NLRHA alone, the number when the NSP is not in the steps; **59** is the peak with the NSP.
  The aggregation runs afterwards on one kept VM and needs no extra worker.
- Centre placement only (no torsion placements): 11 + 4 = **15**.
- One worker per vCPU. A worker needs about 165 MB, so memory never limits the count; vCPUs do.

### 3. How the fleet is allocated: allocate and keep, no separate probe

| Priority | Type | `colab new` flags | vCPU | RAM (GB) | CU/h | CU/h per vCPU | Cap seen |
|---|---|---|---|---|---|---|---|
| 1 | G4 GPU | `--gpu G4` | 48 | 177 | 12.35 | 0.26 | 1 |
| 2 | TPU v5e1 | `--tpu v5e1` | 24 | 47 | 3.43 | 0.14 | 1 (when granted) |
| 3 | L4 GPU | `--gpu L4` | 12 | 53 | 2.73 | 0.23 | 1 |
| 4 | High-RAM CPU | `--high-mem` | 8 | 51 | 0.26 | 0.03 | 3 |
| 5 | T4 GPU High-RAM | `--gpu T4 --high-mem` | 8 | 51 | 2.17 | 0.27 | 1 |
| 6 | standard CPU | (none) | 2 | 12.7 | 0.08 | 0.04 | 3 |
| 7 | T4 GPU | `--gpu T4` | 2 | 12.7 | 1.32 | 0.66 | 1 |

Values measured with colab CLI 0.8.1 on 2026-12-12 and 2026-12-14 (vCPU = cores × 2 threads). The caps are what the
trial saw. The allocator only expects them: the real limit is discovered from refusals, never configured.

**Each round** (`fleet.plan_requests`):
- The need is the target minus the vCPUs already granted or requested.
- While the need exceeds what the CPU types can still supply, an accelerator is asked for: the smallest one that closes
  the gap, else the largest left.
- The rest goes to CPU VMs, whole VMs, cheapest per vCPU first (High-RAM, then standard).
- `cost` skips the accelerators.
- All requests of a round go out **in parallel**.
- Every granted VM is **kept** until the queue has no more work for it.
- Allocation stops once the target is reached.

**If the fleet is short**, the run starts with what it has, and a background top-up (`--topup-s`, default 600 s) keeps
asking. A VM granted later joins the running fleet and takes queued work. While it has no VM at all, the run says so once (the
state of every type and when it gives up: `--alloc-wait-min` after the last usable VM, with requests still in flight
counted as time without a VM).

**Why no separate probe.** Colab availability changes from minute to minute, so a probe's answer is stale by the time it
is used.
- A probe that starts and stops VMs pays the setup (about 2 min per VM) for nothing.
- A refusal costs nothing and takes 2.5–5 s. A grant is exactly what the run wants.
- So **the request is the probe**. The run keeps what it is granted and asks again later for what it was refused.

**Refusal handling** (every attempt is logged in the run record, `fleet.allocator.attempts`: type, flags, rc, text,
seconds, outcome):

Live-tested on 2026-12-14 (smoke runs A1, A2, B, B2): parallel grants, HTTP 503 with its retry and top-up, prepare
failures, the G4 grant. **Tested offline only** (fake Colab CLI): the fleet's handling of "precondition failed" and of a
hung or timed-out `colab new` with the late-assignment check. The refusal texts themselves were seen live in the
2026-12-12 trial.

| Answer | Meaning | What the fleet does |
|---|---|---|
| "Allocation refused (precondition failed)" (rc 1, 2.5–5 s) | A hard cap: the account has as many of this type as it may hold. | The type is skipped. Its cap is recorded in the slot registry as the number held at the refusal. It is asked for again only after one of the type is released. A type refused while **none** of it was held (an account-wide or temporary limit) is asked for again at the next top-up. |
| "Backend returned HTTP 503 while allocating …" (rc 1, about 200 s) | A passing shortage. | One retry after `--retry-503-s` (default 60 s); then unavailable until the next top-up. |
| No answer within `--new-timeout-s` (default 300 s; RF-26(c) watchdog), or "Allocation request … timed out" | Hung. | The type is skipped until the next top-up. `colab sessions` is checked; a VM assigned late is stopped. |
| Granted, but the VM cannot be prepared (bootstrap or upload failed) | Not a refusal. | The VM is stopped and its type is not asked for again in this run. A **command** failure in the bootstrap (pin fetch, package install: `CalledProcessError`, non-zero exit status) fails the same way on every VM, so the run **stops at once**: status `failed`, exit 1, `fleet.fatal` and `fleet.prepare_failures` in the run record. So does a second prepare failure of the same phase and error class, or a run in which every type it may ask for has failed to prepare. |

**Choosing the fastest slot** (`fleet.SHAPES` speed, relative per-worker speed of one NLRHA analysis):

| Type | Speed | Basis |
|---|---|---|
| High-RAM on AMD EPYC 7B12 | 1.00 | measured, the reference |
| High-RAM on Xeon 2.20 GHz | 0.60 | measured 2026-12-14 at full load (8 of 8 busy): 0.55–0.65 of the AMD on the same record |
| standard on Xeon 2.20 GHz | 0.80 | measured |
| standard on AMD | 1.00 | estimated from the High-RAM AMD |
| TPU v5e1 (AMD EPYC 7B13) | 1.04 | measured |
| L4 (Xeon 2.20 GHz) | 0.95 | measured |
| G4 (AMD EPYC 9B45) | 1.50 | measured 2026-12-14 at light load (19 of 48 busy): 1.44–1.59 × the High-RAM AMD on the same record and placement (n = 5). **At full load (48 workers) not measured**: about 1.2 expected, if its hyper-threading penalty matches the High-RAM AMD's |
| T4, T4 High-RAM (Xeon 2.00 GHz) | 0.75 | **unverified**: estimated |

The VM's CPU model (`VM_FACTS`: `cpu_model`, `threads_per_core`) chooses the row where it matters. The queue gives the
longest items to the fastest free slots.

### 4. One flat queue

- Every record × placement is one item (`nlrha run --only-records N --only-placements P --compute-only`). The NSP is one
  item with 4 workers (its four directions).
- Items go to free slots **longest first**. The durations come from earlier runs of the job
  (`colab_offload/item_durations.json`, in reference seconds), else 1800 s per NLRHA item and 7200 s for the NSP.
- There is no per-placement barrier.
- **Lost VM.** A VM that disappears from `colab sessions`, or cannot be reached for `--vm-lost-min` (default 15 min),
  is lost. Its unfinished items go back to the queue.
- **Failed item.** An item that fails is retried once. A second failure leaves the run `incomplete` (exit 6) with
  nothing of the NLRHA aggregated.
- **Results.** Finished items are packed on the VM and brought home at each poll. Records go straight into
  `nlrha/records/`, so a later `--resume` keeps them.
- **Aggregation.** When every NLRHA item is home, the aggregation runs on one kept VM (the cheapest idle one), with
  `NLRHA_RESUME_ONLY=1` and every record uploaded (RF-10). A missing or stale record stops it.
- **Kept guarantees.** These all still apply: the RF-12 discard of a concurrent NSP on an NLRHA failure, the RF-1 time
  limit per record, the RF-13 chunked upload, the RF-23 supervision, the RF-26(c) watchdog, and stop-and-confirm of
  every VM (exit 4 if a stop is unconfirmed).
- **Idle VMs.** An idle VM with nothing left in the queue for it is stopped at once. The cheapest one is kept for the
  aggregation (the faster host among equal-cost ones).

### 5. Example fleets, wall time and cost

| Fleet | vCPU | CU/h | Expected wall | Expected CU |
|---|---|---|---|---|
| `fastest`, all types granted: G4 + 2 High-RAM | 64 | 12.9 | about the longest analysis on the G4, 0.7–1.2 h | 8–14 |
| `fastest`, no G4 / v5e1: L4 + T4 High-RAM + T4 + 3 High-RAM + 3 standard | 52 | 7.2 | 1.2–1.6 h | 5–10 |
| `fastest`, centre placement only (15): 2 High-RAM | 16 | 0.5 | about 1 h | 0.5 |
| `cost`: 3 High-RAM + 3 standard | 30 | 1.0 | 1.5–2.5 h | 1.5–2.5 |

- The estimates use the 2026-12 trial durations: median NLRHA analysis 1460–1925 s, longest 3400–4600 s, about
  2 min per VM to provision, and a 30-job flat pool measured at 7488 s on one 8-vCPU VM.
- The NSP item (four directions in parallel) can be the longest item. It then sets the wall time.
- The CU is lower than CU/h × wall, because idle VMs are stopped as the queue empties.

**Not yet verified:** how often the G4 and the TPU v5e1 are granted, and the G4 speed at full load. On 2026-12-14 the G4
was granted twice (after 170–172 s) and refused three times in a row by HTTP 503 in another run. The v5e1 was granted on
2026-12-12 but not on 2026-12-14. Treat the first row as the best case.

### 6. Getting as many CPUs as possible: checklist

1. Choose `--goal fastest`. With `cost`, accelerators are never asked for.
2. Before the run, close every other Colab session: notebook tabs and earlier VMs count against the same caps.
   - `snl offload sweep` lists them; `snl offload sweep --stop` stops the ones `snl offload` started.
3. Check the balance: `snl offload preflight`. A G4 costs about 12.35 CU per hour.
4. Do not cap the fleet. Leave out `--max-vms` and `--type-cap`; they are for smoke tests.
5. Let the run start short. The top-up asks again every 10 minutes and late VMs join the queue, so there is no need to
   wait for, or probe, a full fleet first.
6. Afterwards, `fleet.allocator.attempts` in `colab_offload/offload_run_record.json` shows what was granted and refused.
   The slot registry (`snl offload slots`) keeps the discovered caps for the next job.

**Known open items:**
- **S7, no cost estimate before allocation.** The run prints the target and each request, and records and prints a CU
  estimate at the end (`fleet.cu_estimate`), but it does not print an expected CU before it allocates. Use the table in
  section 5 before choosing the goal.
- **S8 (fixed here).** A VM left by a dead runner and never confirmed stopped is now counted as a slot holder (the slot
  registry and `snl offload slots`) until it is stopped (`recover`, `sweep --stop`) or its registry entry is older than
  24 h, the longest Colab VM lifetime.

**Fleet run options:**

| Option | Default | Meaning |
|---|---|---|
| `--goal fastest\|throughput\|cost` | recorded goal | See above. |
| `--max-vms N` | 0 (no limit) | At most N fleet VMs at once. |
| `--type-cap TYPE=N` (repeatable) | none | At most N VMs of a type (`g4`, `v5e1`, `l4`, `hm`, `t4hm`, `std`, `t4`). |
| `--fleet-types T …` | all | Only these types. |
| `--topup-s` | 600 | Background top-up period. |
| `--retry-503-s` | 60 | Wait before the one 503 retry. |
| `--new-timeout-s` | 300 | Bound on one `colab new`. |
| `--fleet-poll-s` | 60 | Poll period. |
| `--vm-lost-min` | 15 | Unreachable this long means the VM is lost and its items are requeued. |

A SIGTERM or Ctrl-Break is a cancel: every VM is stopped and the run record is written. A hard kill cannot be caught;
`colab_offload/run_in_progress.json` is then the partial record, and `snl offload attach` or `recover` take over.

The run record holds a `fleet` block. It records the goal, the target, each VM (type, vCPU, CPU model, threads per
core, speed and its basis, CU/h, granted and stopped times), the vCPUs granted, a CU estimate, every allocation
attempt, every item (VM, attempts, durations, history) and the event log.

## What is uploaded (the bundle)

The bundle is the set of inputs `snl run` reads on the VM. It is selected by name, not filtered, and every selected
file is uploaded **exactly as it is, with no scanning**:
- top level: `cfg.py`, `model_opensees.py`, `model_static.py`, `report.html`, `viewer_3d.html`, `provenance.json`,
  `nl_basis.json`, `hinge_params_collected.json` (whole, including any quoted cells);
- `design/`: `calc_package.json` / `calc_package_cfs.json`, `member_schedule.csv`, `connection_demands.csv`,
  `design_report.md`, `member_demands.md`, `pipeline_results.json`, `consistency_result.json`, `design_of_record.json`;
- `nlrha/site_hazard.json`; with `--resume` and the NLRHA in the steps, `nlrha/records/*.pkl` and `nlrha/gm_scaling.json`;
- every file or folder named by a pass-through option (`--params`, `--ch16`, `--spectrum-file`, `--site-hazard`,
  `--records-set` folders), whatever its type or content;
- opt-in overlays (`--include-overlay`), none by default.

Other files of the job folder (retrieval logs, figures, earlier outputs, `colab_offload/` itself) are not packed only
because the run does not read them; nothing is refused. Tier 2's aggregation VM also receives the record files of the
shards and the `po` outputs, again as they are.

It goes to a VM under the user's own Google account. The VM clones the Steltic repositories from GitHub at the pinned
commits; no credential is sent for that.

**SR-2 note.** Offload changes where `snl run` computes, not what it computes or how its results are judged. Every gate,
hold and review rule that applies to a local nonlinear run (including the SR-2 hold on real jobs until the user has
reviewed the re-run proposal) applies to an offloaded run unchanged. The run record is evidence of where and with which
code the numbers were produced. It is not an approval.

## What runs where (tiers)

**Tier 1.** One VM:
- bootstraps a Python 3.12 venv;
- checks out the pinned commits;
- installs `steltic_nonlinear` with the constraints;
- prints the frozen package list and the code fingerprint;
- unpacks the bundle and runs `snl run <job> --only … --parallel <vCPUs> [--resume] <pass-through>`, detached;
- is polled until it finishes.

NLRHA record checkpoints are synced back to `colab_offload/sessions/<session>/checkpoints/` while it runs.
With `--resume-only` (RF-10) the VM gets `NLRHA_RESUME_ONLY=1`: it aggregates the uploaded records and computes none.
Every VM runs with `SNL_AGG_ROUTE=local`, so a VM always aggregates where it runs and never hands the aggregation back
(RF-4 b).

On a tier-1 VM the `snl run` starts the NSP beside the NLRHA (RF-12 concurrent): 4 vCPUs push the four directions and
the NLRHA pool gets the rest (4 of 8).

**Tier 2.**
1. VM `po` runs the other steps. It starts with the NLRHA shards (RF-12 concurrent), pushing its directions in parallel.
2. VMs `n1` and `n2` each run half of the NLRHA suite (`SNL_NLRHA_ONLY_RECORDS` → `nlrha run --only-records`).
3. When **both shards finished cleanly**, an aggregation VM `agg` receives the inputs, the `po` outputs and every
   record file. It runs `snl run --only nlrha --resume` with `NLRHA_RESUME_ONLY=1`.

`NLRHA_RESUME_ONLY=1` means a record that is missing, or was saved with other inputs or code, **stops** the
aggregation. It is never computed there or on this computer.

If a shard fails, the run is `incomplete` (exit 6). Nothing from the NLRHA is merged, and the shard outputs stay in
their session folders.

**The aggregation does not wait for `po`** (ex8fix2). It starts as soon as both shards have finished.
- If `po` has already finished, the flow is as above: `po` is merged first, and its outputs go to the aggregation,
  which rewrites the comparison sheet.
- If `po` is still running (on Ex8 a pushover descending-branch crawl held a finished suite for hours), the
  aggregation runs without the `po` outputs (`po_outputs_included: false` in the run record).
  - When `po` finishes, only its own step outputs are merged (`pushover/`, the DDM files).
  - The comparison sheet, `snl_summary.json` and the viewer hub are then rebuilt on this computer with
    `snl report` (a render, no analysis). This is recorded as `sheet_rebuilt_locally`. If it fails, the run warns
    you to run `snl report <job>`.

**NSP concurrent with the NLRHA (RF-12, user decision 2026-12-14; the default).** When the steps include both the
pushover and the NLRHA, tier 2 first runs the RF-12 NSP higher-mode pre-check on this computer (recorded and disclosed;
no push, no change to `snl_run.json`). The `po` VM then starts with the shards whatever it found.
- After the aggregation, if the merged NLRHA verdict is NOT ACCEPTABLE, the NSP result is **discarded**: "run
  concurrently, discarded: NLRHA failed (RF-12)", recorded in the job's `snl_run.json` as `steps.pushover.superseded`
  with `discarded: true`. It is never used as a pass, and the comparison sheet is rebuilt on this computer.
- Otherwise the NSP keeps its own verdict.
- The aggregation bundle is staged from the uploaded bundle itself, so a `po` VM that finished first and merged its DDM
  block into `design/calc_package.json` does not stop the aggregation.
- The run record holds `rf12.mode`, the pre-check and the decision.

**NLRHA first (RF-21; now `-- --nsp-mode sequential`).** With `--nsp-mode sequential` in the pass-through, tier 2 keeps
the earlier order. It first runs the RF-12 NSP higher-mode pre-check on this computer, with no push and no change to
`snl_run.json`: `snl run --only pushover nlrha <pass-through> --rf12-precheck-only colab_offload/rf12_precheck.json`.
- **Higher modes significant:** the `po` VM is **not** started next to the shards. The NLRHA shards and their
  aggregation run first. After the merged NLRHA verdict:
  - **NOT ACCEPTABLE:** the NSP is not run ("not run, superseded by the NLRHA failure", rule RF-12, in the job's
    `snl_run.json`). With no other step, no `po` VM is allocated; with the DDM, `po` runs the DDM only. The comparison
    sheet is rebuilt on this computer (`snl report`).
  - **Otherwise** (ACCEPTABLE, or the NLRHA did not finish cleanly): `po` then runs its steps, as `snl run` does.
- **Not significant, or the pre-check cannot be evaluated:** the flow above (`po` next to the shards).
- The run record holds the pre-check, the decision, the `po` steps and whether `po` was allocated under `rf12`.
- Tier 1 needs none of this: the single VM's `snl run` applies RF-12 itself.

**Status.** A run in which any VM errored or was stopped before it returned results is `incomplete` (exit 6), never
`complete`. The steps that did finish on other VMs are still merged, and they carry the offload disclosure.

**Colab slots (RF-17).** The account has a concurrent-session limit, and concurrent jobs share it through one slot
queue: `$SNL_OFFLOAD_SLOTS`, else `$SNL_JOBS/_colab_offload/slots.json`, else `~/.steltic/colab_offload_slots.json`.
- Each VM takes a slot before it is allocated and gives it back after its stop. Waiters are served in ticket order:
  earlier runs first, then the NLRHA shards and `agg` ahead of `po`.
- "Allocation refused (precondition failed)" records the limit, which is the number of active `colab sessions` at the
  refusal; it is never hard-coded. The VM then waits with exponential backoff.
- The slot wait and the retries share one cap per VM: `--alloc-wait-min`, default 360; 0 fails on the first refusal.
- If tier 2 was chosen automatically (`--tier classic`) and fewer than 2 slots are free, the run uses tier 1. An explicit `--tier 2`
  queues its VMs, which then run one after another.
- `snl offload slots` shows the queue. `--session-limit` or `$SNL_COLAB_SESSION_LIMIT` sets the limit explicitly.

## Results, merge and disclosure

**Where results land.** Each VM's results land in `colab_offload/sessions/<session>/results/`.
- Files the VM did not change are not downloaded.
- Uploaded files the VM changed come back under `_changed_inputs/`.

**What is merged into the job:**
- the outputs, except the remote solver log, which stays in the session folder;
- NLRHA checkpoints and `gm_scaling.json` that the run rewrote;
- the DDM's `ddm_analysis` block. It is merged into `design/calc_package.json` with `steltic_ddm.report_ddm.write_block`,
  which keeps `calc_package.json.pre_ddm.bak`. This happens only if the local file is still the one uploaded.
  The HR report is then re-rendered by HR Steel, as after a local run.

**Not merged.** Other changed inputs are reported and left in the session folder.

**Disclosure.** `snl_run.json` and `snl_summary.json` get an `offload` block with:
- where the run computed, the tier and the pins;
- the constraints hash, the overlays and `upload_scan: none`;
- the VM shapes and the VM code fingerprint;
- whether every stop was confirmed.

`four_analyses.html` gets a one-line banner. `colab_offload/offload_run_record.json` holds:
- the bundle hash, the pins, the per-VM timings, facts and frozen packages;
- usage before and after, and all warnings.

## Stopping VMs, recovery, sweep

**Stop confirmation.** Every allocated VM is stopped in a `finally` block. The stop is then confirmed by checking that the
session and endpoint are absent from `colab sessions`. If the stop cannot be confirmed:
- a WARNING is printed;
- it is recorded (`stop_confirmed: false`);
- the run exits 4.

The session registry `colab_offload/sessions.json` records each VM, its state and the local process that owns it.

**Fleet VMs (RF-29).** The registry gives a fleet VM the role `fleet:<type>`. If the runner is gone, `snl offload
recover <job>` and `snl offload stop <job>` poll the items the VM was running, which come from
`colab_offload/run_in_progress.json`.
- Every finished item is downloaded into `sessions/<vm>/items/<id>/`.
- Its NLRHA records are copied to `nlrha/records/`. They are keyed resume checkpoints, so a later run or the
  aggregation checks them again.
- `recover` leaves a VM running while one of its items is still running, or while it is unreachable;
  `snl offload attach <job>` then supervises it again and finishes the run.
- `stop` and `recover --stop-only` pull what has finished, then stop the VM.

`snl offload sweep` and the slot registry find the offload folders of nested loop folders too
(`jobs/<job>/<loop>/colab_offload/`, up to 4 levels).

**Partial results before any early stop.** Before a VM is stopped for any reason other than a finished solver (the
runner's `--slice-time-limit-s` backstop, a cancel, an error, a VM that `colab sessions` no longer lists, `snl offload stop`,
`recover --stop-only` on a live session), the runner first copies back whatever the VM has written: the solver log,
the NLRHA record checkpoints, the recorders and curves, and a pushover package of finished directions if one exists.
- They go to `colab_offload/sessions/<session>/partial/` and are **not merged** into the job outputs.
- The run record and the registry mark them partial/incomplete, with the reason and what was reached (the last
  pushover progress line: direction and roof displacement; the record checkpoints present). Each pull is also logged
  in `colab_offload/partial_pulls.jsonl`.
- If the pull fails the stop still goes ahead (VM cost safety wins), and the record says what was lost.
- The analyses themselves stop at their own 2 h limit per push direction / record / sweep, so a VM normally finishes
  and returns everything; the partial pull is for the stops above.

**A failed poll never stops a VM (RF-23).** On Ex8 loop 2, memguard killed the supervisor because of system-wide memory
pressure from other jobs, and two tier-2 VMs kept running with nobody watching them.
- A poll that fails (dropped websocket, transient CLI error) is retried with exponential backoff (`--retry-backoff-s`,
  default 30 s, doubling up to `--retry-backoff-max-s` 600 s).
- After `--lost-contact-min` (default 60) without an answer, the supervisor stops watching that VM and leaves it
  **running**. The registry keeps it `running`, with no runner. The run record lists it under `left_running`, the run
  is `incomplete` (exit 6), and the warning names `snl offload attach`.
- The only exception is a VM that `colab sessions` no longer lists (stopped from outside). That ends its slice at once.
- **A hung local colab call is killed, never the VM (RF-26(c)).** On Ex12 loop 1 a join exec printed the CLI's
  "Connection was lost" error and then `colab.exe` stayed alive with no output, so the retry never ran. Every local
  `colab` call (exec, poll, join, launch, status, upload, download, stop, sessions) now runs under a watchdog in
  `ColabCLI.invoke`. The watchdog kills the local colab **process tree** and raises `ColabHung`, which goes through the
  normal transient-drop retry and the poll backoff above, when:
  - the CLI prints "Connection was lost" and has not exited 15 s later;
  - it prints nothing for `--colab-idle-min` (default 5; `$SNL_COLAB_IDLE_MIN`);
  - for upload / download, it prints nothing for `--colab-transfer-idle-min` (default 20; `$SNL_COLAB_TRANSFER_IDLE_MIN`).
    The CLI prints nothing during a transfer: it is one HTTP request with its own socket timeout.
  - The wall-clock timeout of each call still applies.
  - The options are on `run`, `recover`, `attach` and `stop`.
  - VM scripts that can be silent for long print `[vm alive]` every 60 s: bootstrap, join, poll (including the results
    tar) and partial pull.
  - The RF-13 join is idempotent: a retried join after the VM had already joined verifies the joined bundle.
  - A hung `colab stop` returns rc 124. The stop is then confirmed from `colab sessions` as before.
- **`snl offload attach <job>`** supervises the launched VMs of the job's interrupted run again: no allocation, bootstrap,
  upload or launch.
  - It resumes the poll, checkpoint sync and results download, and reuses results the earlier supervisor had already
    downloaded.
  - It then finishes the run exactly as `snl offload run` would: tier-2 aggregation, merge, disclosure, stop and confirm.
  - The run's options, bundle hash, tier and RF-21 decision come from `colab_offload/run_in_progress.json`, which
    `run` writes at its start and marks `completed` at its end.
  - With `--session S` only that VM is supervised: its results are downloaded and it is stopped and confirmed.
    `single` / `po` results are merged; a tier-2 shard waits for the full attach.
  - Nothing to attach → exit 0, no new run.
- **Re-running `snl offload run` with the same arguments** after an abrupt kill does the same as attach. It detects the
  launched VMs of the recorded run whose runner is gone, with the same bundle hash, and re-attaches instead of
  allocating. It refuses (exit 1) in two cases:
  - those VMs belong to a run with **other inputs** (another bundle hash): attaching would merge results of other
    inputs. Use `recover` or `stop` first;
  - a **live runner** on this computer still supervises them: there is never a second supervisor.
- **`snl offload recover <job>`** handles every VM of the job that is not confirmed stopped and whose local runner is gone:
  - **Launched VM:** polled with backoff (`--poll-attempts`, default 6).
    - Finished: the results are downloaded into the session folder, with retries. They are not merged: `snl offload
      attach <job>` merges an interrupted run, or review them and use `snl offload merge <job> --session <name>` for
      single-VM / `po` sessions. The VM is then stopped and the stop confirmed.
    - Still running: left alone (`attach` supervises it again).
    - **Unreachable, or finished but its results cannot be downloaded: LEFT RUNNING, never stopped** (exit 6). Run
      recover or attach again later.
  - **Never launched** (queued, allocating, allocated or bootstrapped): idle, so stopped and confirmed.
  - **`--stop-only`**: the user's explicit stop. On a launched VM the partial results are pulled first, then it is
    stopped (exit 6).
- **`snl offload stop <job> [--session S]`** stops the job's live VM(s) now, even while the local runner is alive:
  partial results first, then stop and confirm. The interrupted run then records its slice as incomplete.
- **`snl offload sweep [--job J ...] [--jobs-root DIR] [--stop]`** lists every Colab assignment of the account and
  matches it against the job registries.
  - With `--stop` it stops registry VMs whose runner is gone.
  - Assignments not started by `snl offload` are **only listed**, never stopped.

## Reproducibility

The NLRHA per-record resume key includes:
- the inputs: since RF-11, an md5 of the job inputs one record is handed, without folder paths, so local and VM keys
  agree;
- a fingerprint of the ANALYSIS code of `pushover` and `nlrha` as loaded. Since RF-11 it leaves out the acceptance,
  report, viewer and command-line modules (`nlrha/code_fingerprint.py` → `POST_ONLY`);
- the openseespy version.

So a record saved by other analysis code or another openseespy build is run again, never merged. A change to the
acceptance or the report keeps the records. One consequence: records saved before RF-11 are run once more on the next
`--resume`. The VM prints the analysis fingerprint.

Limitations:
- **Monkey patches.** The fingerprint does not see monkey patches applied from modules outside those two packages.
  Overlays that do this are disclosed, not fingerprinted.
- **Package versions.** The VM's package set comes from the constraints file and is recorded (`vm_freeze`). Only the
  numeric stack is pinned; other transitive versions follow the index at bootstrap time.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Complete. |
| 1 | Error, e.g. a pin, bundle or allocation problem. |
| 2 | The remote `snl run` reported a failed step. |
| 3 | Retired (was: no valid consent). |
| 4 | A VM stop could not be confirmed. |
| 5 | Retired (was: kill switch). |
| 6 | Incomplete (a VM errored or was stopped early; partial results pulled), a VM left running after lost contact (RF-23), or a VM still running or unreachable at recover. |
| 7 | RF-29: no provisioning goal. Nothing was allocated. Ask the user (agents: through Admin) for `--goal fastest\|throughput\|cost`, then run again. |
| 130 | Cancelled. |

## Tests

`tests/test_offload_*.py` use a fake Colab (`tests/offload_fakes/fake_vm.py`) and a stub `snl` on the "VM". The
`tests/offload_fakes/fake_colab_cli.py` executable is used for the wrapper tests, including the RF-26(c) watchdog
(hung exec, a printed "Connection was lost" followed by a hang, a child process holding the pipe). A socket guard is active both in
process and in every child process. No test contacts a network or the real CLI.
