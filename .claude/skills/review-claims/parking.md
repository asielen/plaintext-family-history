# Writing down what would settle a parked claim

Read this when he parks a claim and says yes to noting what would settle it.

Only on his explicit yes, write one **question entry** in SPEC §17b's form: an `## Q:` heading naming the question, then one `- ` line per field: `- origin: human` (he asked for it); `- status: open`; `- refs: [c-…]` (single brackets, bare IDs, comma-separated for several; the `[[c-…]]` double-bracket form is for prose links only, and in this structured field the question parser stops at the first `]`); and a `- context:` line with a dated sub-line noting what was parked and why.

If he also voices a guess ("I think it's the other Margaret"), that is the same entry's **working answer** (SPEC §17a rung 2), not a separate object: add `- id:` (mint one with `fha id mint h`), `- guess:`, `- basis:` (his reason) and `- verify:` (what would settle it).

If he says who could settle it ("Aunt Rose would know") or how much it matters, add `- ask:` with that name or `- priority:` (`high`, `normal` or `low`) under `refs:`; never fill either in from your own judgement.

Where it goes: the person's research file (`## Open Questions`), created the first time something is written to it (SPEC §16b), or `notes/questions.md` for a question that spans people. Never the profile's own sections; questions are read from those two places only. If a same-question entry already exists, **append a context line to it** rather than writing a twin.
