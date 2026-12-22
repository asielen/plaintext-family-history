# Done when: write-biography

## Suggesting tags for a person (`tags.md`)

- On `example-archive`, suggesting tags for Thomas Hartley proposes only labels each backed by an accepted record named in words, shows "Railroad worker" and "Freemason" as already in use (and his own, so not proposed again), and writes nothing before his yes.
- After a yes, written with `fha person tag`, only the person file's `tags:` line differs, his earlier tags are unchanged and in order, and `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
- A living person gets no suggestions, and a research-status word is never proposed as a tag.
