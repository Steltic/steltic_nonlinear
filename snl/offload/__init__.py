"""snl.offload -- optional: run `snl run` on Google Colab CPU VMs through the user's own google-colab-cli sign-in.

Runs only when `snl offload run` is called. noblocks (user decision 2026-12-12): the job bundle -- the inputs `snl run`
reads, see bundle.py -- is uploaded exactly as it is: no privacy scan, no stripping, no content / path / file-type
block, no per-job consent record and no kill switch. `snl offload pack --dry-run` lists the bundle as an informational
preview. The run record (colab_offload/offload_run_record.json) and the "ran on Colab" disclosure in the outputs stay.

`snl run` on this computer is untouched by this package. See docs/README_offload.md.
"""
