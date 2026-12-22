# Done when: mine-transcript

- Mining a transcript in a session on `example-archive` drafts `suggested` claims with `anchor:`s for the substantive assertions, routes stories to `## Stories`, records the pass in `ai_passes:`, and leaves the transcript text **byte-unchanged**.
- The skill takes no action unless explicitly invoked.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).

## A summary of a long recording (`summary.md`)

- On `example-archive/` with a recording source, asked for a summary, it shows the introduction, chapters and quotes in the conversation first; on his yes the source record gains a `## Summary` with a `### Chapters` list ending in one AI-DRAFT marker, and `quotes:` gains only the lines he approved, each word for word from the transcript.
- No living person who is only talked about is named anywhere in what it writes; nothing reaches `accepted`; the transcript is byte-unchanged.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
