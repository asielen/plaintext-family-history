# Done when: place-research

- Researching a place in a session on `example-archive` drafts dated `history:` with `[[l-…]]` links and proposes any registry write via `fha confirm place`.
- Longer prose lands on the place's page inside `<!-- AI-DRAFT … -->` markers, the page made only on the human's yes, and the page's GENERATED regions are byte for byte as `fha views places` wrote them.
- **No** coordinate in `places.yaml` is changed without an explicit human confirmation.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9), and `fha places lint` stays clean.
