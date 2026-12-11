"""snl.offload -- optional: run `snl run` on Google Colab CPU VMs through the user's own google-colab-cli sign-in.

Default OFF. Nothing is uploaded without a per-job consent record that is bound to the exact bundle the user was
shown (`snl offload pack --dry-run`); a kill switch disables every command that would contact Colab. Specification
material (corpus files, PDFs, retrieval logs and queue JSON, collected quotes and excerpts) is never staged; JSON
inputs are parsed and stripped of quote/excerpt fields before they are staged, and every staged file is scanned.

"No" (or no consent) changes nothing: `snl run` on this computer is untouched by this package.
See docs/README_offload.md.
"""
