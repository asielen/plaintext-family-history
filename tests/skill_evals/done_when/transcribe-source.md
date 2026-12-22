# Done when: transcribe-source

- Transcribing an image-only source in a session on `example-archive` produces a `role: transcript` companion attached by `fha process --more`, `[Page N]`-labeled in the original's pagination, its words ending in a single `<!-- AI-DRAFT … -->` marker, any working notes under a final `## Transcriber's notes` heading (and `fha lint` reports no W211 for it), with the pass recorded as an `ai_passes:` entry.
- After the attach, `fha find --text "<a phrase only in the images>"` returns the source (the phrase was unfindable before), and `fha lint` reports no W124 for it.
- A PDF carrying its own text layer is handled by `fha source extract` with no model reading, and its dump carries **no** AI marker.
- Every contradiction between the transcript and an existing claim is an open `## Q:` block in `notes/questions.md`, and **no claim's value, status or anchor was changed**.
- A backfill run works in confirmed batches of five sources or fewer, takes its worklist from `fha lint` each time rather than from session memory, and reports contradictions first.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
