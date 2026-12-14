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
   - Tier 2 runs up to four VMs, one after another or side by side.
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
| `--pin steltic_nonlinear=<sha>` / `--pin steltic=<sha>` | Commits the VM installs. Default: `JOB_RECORD.json` → `repositories`, or `offload_pins.json`. If neither is present, steltic_nonlinear defaults to the running checkout, and only when that checkout is clean and its commit is on `origin/main`. steltic (the HR engine) must be recorded or pinned whenever the VM needs it: for the DDM (it regenerates the load combinations) and for every HR package with a `cfg.py`, whatever the steps -- each step executes `cfg.py` through the HR engine, and without it the basis would come from fallbacks. Offload then passes `--steltic-engine` to every VM and the dry-run says so ("HR engine on the VM"). A missing pin is refused. |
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
| `--tier auto\|1\|2` | Tier 2 is used automatically when the NLRHA is in the steps and the schedule has ≥ 800 members. |
| `--standard-shape` | Use a standard CPU VM instead of a high-memory one. |
| `--allow-standard-shape` | If no high-memory VM is available, use a standard one. This fallback is disclosed. Without this option the run stops instead. |
| `--max-concurrent-vms` | Maximum number of VMs running at the same time. |
| `--checkpoint-interval-s` | How often NLRHA record checkpoints are synced back. |
| `--poll-seconds` | How often the VM is polled. |
| `--slice-time-limit-s` | Runner backstop (default 0 = off): stop a VM whose solver has run this long, after pulling its partial results. |
| `--upload-chunk-mb` | RF-13 (default 8): a bundle larger than this goes up in parts of this size; the VM joins them and checks the byte count and sha256 before unpacking (a failed check stops the run, VM stopped). `0` = one upload as before. Ex8: a 29.5 MB bundle failed `colab upload` three times with a write timeout. |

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
- If tier 2 was chosen automatically and fewer than 2 slots are free, the run uses tier 1. An explicit `--tier 2`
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
| 130 | Cancelled. |

## Tests

`tests/test_offload_*.py` use a fake Colab (`tests/offload_fakes/fake_vm.py`) and a stub `snl` on the "VM". The
`tests/offload_fakes/fake_colab_cli.py` executable is used for the wrapper tests, including the RF-26(c) watchdog
(hung exec, a printed "Connection was lost" followed by a hang, a child process holding the pipe). A socket guard is active both in
process and in every child process. No test contacts a network or the real CLI.
