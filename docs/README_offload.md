# Optional: run `snl run` on Google Colab CPU VMs (`snl offload`)

`snl offload` runs the same `snl run` (pushover, NLRHA, DDM) on one or more Google Colab CPU virtual machines instead of
this computer and brings the results back into the job folder. It is optional and **off by default**. Nothing is uploaded
unless the user has agreed, for that job, to the exact bundle they were shown. When the answer is no, or no answer is
recorded, `snl run` on this computer works exactly as before.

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

## Per job: plan, ask, record, run

```
snl offload pack    <job> --dry-run [run options] [-- <snl run options>]
snl offload consent <job> [same run options] --bundle-sha <sha> --answer yes|no \
                    --user-said "<the user's words>" --relayed-by <who> [-- <same snl run options>]
snl offload run     <job> [same run options] [run-only options] [-- <same snl run options>]
```

**`pack --dry-run`** prints:
- every file to be uploaded, with its size, its sha256 and any JSON fields stripped from it;
- every file that stays on this computer, and why;
- the pins, the constraints, the remote `snl run` arguments and the overlays (none by default);
- the **BUNDLE SHA-256**.

The user is shown this list.

**Recording the answer.** Their answer is recorded with `consent` and is never generated. The command re-plans the
bundle and refuses when the hash differs.

**`run`** re-plans the bundle and proceeds only when `colab_offload/consent.json` holds "yes" for exactly that hash. Any
of the following changes the hash and voids the consent:
- a changed file;
- a different pin, overlay or step;
- a different pass-through argument;
- `--no-resume`.

Without valid consent, `run` exits 3, uploads nothing and says to run locally with `snl run`.

**Run options** (these define the bundle, so give the same ones to pack, consent and run):

| Option | Meaning |
|---|---|
| `--only pushover nlrha ddm` | Steps to run. Default: all three. |
| `--pin steltic_nonlinear=<sha>` / `--pin steltic=<sha>` | Commits the VM installs. Default: `JOB_RECORD.json` → `repositories`, or `offload_pins.json`. If neither is present, steltic_nonlinear defaults to the running checkout, and only when that checkout is clean and its commit is on `origin/main`. steltic (the HR engine) must be recorded or pinned whenever the VM needs it: for the DDM (it regenerates the load combinations) and for every HR package with a `cfg.py`, whatever the steps -- each step executes `cfg.py` through the HR engine, and without it the basis would come from fallbacks. Offload then passes `--steltic-engine` to every VM and the dry-run says so ("HR engine on the VM"). A missing pin is refused. |
| `--include-overlay <file or folder>` | Opt-in, repeatable. Uploaded under `overlays/NN/` and put first on `PYTHONPATH` on the VM. Listed and hashed in the manifest, and disclosed in `snl_summary.json`, `snl_run.json` and the banner of `four_analyses.html`. |
| `--constraints <file>` | Package constraints for the VM. Default: `snl/offload/constraints.txt` (openseespy / numpy / scipy / matplotlib at the versions tested here). |
| `--no-resume` | Do not upload NLRHA record checkpoints and do not pass `--resume`. |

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

## Kill switch

Offload is disabled on a computer by either of these:
- the environment variable `SNL_OFFLOAD_DISABLED=1`;
- the file `~/.steltic/offload.disabled`. Another location can be set with `SNL_OFFLOAD_KILL_FILE`.

While it is set, `preflight`, `run`, `recover` and `sweep` exit 5 without contacting Colab. `status` reports it.
A run already in progress checks it at every poll: it pulls each running VM's partial results, stops the VM and
exits 5.

## Privacy guard (what never leaves this computer)

Every file is checked by `snl/offload/privacy.py` before it is staged, and again when it is packed.

**Never uploaded, by path:**
- PDFs, SQLite / database files, Office documents, archives, keys and `.env` files;
- anything inside a folder named `engineering_rag`, `standards`, `queue` or `rag`, or a full-text index folder
  (`spec_fts*`, `phase2_fts*`);
- `retrieval_log*`, `collect_evidence*`, `collect_trace*`, review / revise artefacts, and `*.manifest.json`.

These are matched by path component, not by substring. A file merely named `standards_notes.md` is allowed.

**By content:**
- PDF, SQLite, zip and legacy Office signatures are blocked whatever the extension.
- JSON is parsed (unparseable JSON is blocked):
  - retrieval queue / plan JSON is blocked;
  - `quotes`, `quote`, `verbatim`, `hits`, `excerpt(s)` and `passage(s)` fields are removed at any depth;
  - the removed JSON paths are recorded in the manifest, the run record and `snl_summary.json` → `offload.stripped_fields`.
  - For example, `hinge_params_collected.json` keeps its values and loses its quoted cells.
- Text is scanned for specification-labelled retrieval hits, publisher copyright lines and licence notices.
- An optional `<job>/offload_denylist.txt` adds job-specific regular expressions.

**Pickles** (NLRHA record checkpoints) are **never unpickled**. Their opcode stream is read with `pickletools`, and each
string inside (text strings, and byte strings decoded as latin-1) is scanned on its own with the same markers and
denylist as text files. A pickle is blocked when any string carries a copyright or licence line, a
specification-labelled hit, a denylist pattern, or "verbatim" / "excerpt", and also when its opcode stream cannot be
parsed. The raw bytes are no longer scanned as one text: on Ex8 a framing byte 0xA9 (= "©" in latin-1) next to the
tool's own hinge note "... (AISC" was taken for a copyright line and stopped the aggregation upload. Text files are
scanned as before.

**Other binaries** that cannot be scanned are blocked.

**A blocked file stops the pack.** Nothing is partly uploaded.

**What is uploaded, apart from these exclusions, is the full job bundle** (user decision 2026-12-11):
- the model and configuration;
- the design package and schedules;
- the HR report and viewer;
- the pass-through inputs;
- with `--resume`, the NLRHA checkpoints.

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

**Tier 2.**
1. VM `po` runs the other steps.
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

**Status.** A run in which any VM errored or was stopped before it returned results is `incomplete` (exit 6), never
`complete`. The steps that did finish on other VMs are still merged, and they carry the offload disclosure.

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
- the constraints hash, the overlays and the stripped fields;
- the VM shapes and the VM code fingerprint;
- whether every stop was confirmed.

`four_analyses.html` gets a one-line banner. `colab_offload/offload_run_record.json` holds:
- the consent and the per-VM timings, facts and frozen packages;
- usage before and after, and all warnings.

## Stopping VMs, recovery, sweep

**Stop confirmation.** Every allocated VM is stopped in a `finally` block. The stop is then confirmed by checking that the
session and endpoint are absent from `colab sessions`. If the stop cannot be confirmed:
- a WARNING is printed;
- it is recorded (`stop_confirmed: false`);
- the run exits 4.

The session registry `colab_offload/sessions.json` records each VM, its state and the local process that owns it.

**Partial results before any early stop.** Before a VM is stopped for any reason other than a finished solver (the
runner's `--slice-time-limit-s` backstop, the kill switch, a cancel, a lost poll, an error, `snl offload stop`,
`recover --stop-only` on a live session), the runner first copies back whatever the VM has written: the solver log,
the NLRHA record checkpoints, the recorders and curves, and a pushover package of finished directions if one exists.
- They go to `colab_offload/sessions/<session>/partial/` and are **not merged** into the job outputs.
- The run record and the registry mark them partial/incomplete, with the reason and what was reached (the last
  pushover progress line: direction and roof displacement; the record checkpoints present). Each pull is also logged
  in `colab_offload/partial_pulls.jsonl`.
- If the pull fails the stop still goes ahead (VM cost safety wins), and the record says what was lost.
- The analyses themselves stop at their own 2 h limit per push direction / record / sweep, so a VM normally finishes
  and returns everything; the partial pull is for the stops above.

- **`snl offload recover <job>`** handles every VM of the job that is not confirmed stopped and whose local runner is gone:
  - if the VM's solver has finished, it downloads the results into the session folder (not merged; review them, then
    use `snl offload merge <job> --session <name>` for single-VM / `po` sessions);
  - it then stops the VM and confirms the stop.
  - `--stop-only` skips the download. On a VM whose solver is still running, `--stop-only` pulls the partial results
    first, then stops (exit 6).
  - Without `--stop-only`, a VM whose solver is still running is left alone.
- **`snl offload stop <job> [--session S]`** stops the job's live VM(s) now, even while the local runner is alive:
  partial results first, then stop and confirm. The interrupted run then records its slice as incomplete.
- **`snl offload sweep [--job J ...] [--jobs-root DIR] [--stop]`** lists every Colab assignment of the account and
  matches it against the job registries.
  - With `--stop` it stops registry VMs whose runner is gone.
  - Assignments not started by `snl offload` are **only listed**, never stopped.

## Reproducibility

The NLRHA per-record resume key includes:
- the inputs;
- a fingerprint of the `pushover` and `nlrha` code as loaded (`nlrha/code_fingerprint.py`);
- the openseespy version.

So a record saved by other code or another openseespy build is run again, never merged. One consequence: records saved
before this change are run once more on the next `--resume`.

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
| 3 | No valid consent (nothing uploaded). |
| 4 | A VM stop could not be confirmed. |
| 5 | Kill switch. |
| 6 | Incomplete (a VM errored or was stopped early; partial results pulled), or a VM still running at recover. |
| 130 | Cancelled. |

## Tests

`tests/test_offload_*.py` use a fake Colab (`tests/offload_fakes/fake_vm.py`) and a stub `snl` on the "VM". The
`tests/offload_fakes/fake_colab_cli.py` executable is used for the wrapper tests. A socket guard is active both in
process and in every child process. No test contacts a network or the real CLI.
