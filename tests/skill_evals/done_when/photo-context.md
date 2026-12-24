# Done when: photo-context

- "What do we know about this photo?" gathers via `photoindex find` + `fha relate` + `fha find --related` (and `fha find e-…` when the photo's source is on an event) and answers with **zero writes**.
- "Add context to this photo" shows a drafted caption verbatim. Whatever the human approves, edited or not, is the exact text both the `--dry-run` preview and the live write use.
- The written comment is AI-marked, and any existing human comment text survives byte-for-byte above the AI block.
- The AI pass lands on the photo's source record when one exists, `fha index --source s-…` is rerun, and `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
- Declining at the human-approval step, or at the tool's own `[y/N]` prompt, ends the session with nothing written anywhere.
