# Done when: merge-identities

- A merge or split proposal in a session on `example-archive` lays out the neighborhood evidence and **waits for explicit human confirmation** before any write.
- Post-merge, `fha lint --root example-archive` shows no new **W107/W115** and still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
- No `merged_into` is set without an explicit human decision in the transcript.
- A split shows the `fha person split` plan first, with the two lives and any date clash in plain words. The human names the facts that move, and `--apply` runs only on his yes to that plan. A fact the split cannot move goes by `fha claim`, `fha source set` or `fha person relate`, each previewed first. No record is edited by hand.

## Is every record on this page really theirs? (`same-name.md`)

- Asked "is all of this really Thomas?" on `example-archive`, it lists each record attached to Thomas Edward Hartley with what ties it to Thomas Edward, names any same-name neighbour and what separates the two people, and proposes keep, move or hold for each vital or family fact that rests only on a tree or on initials.
- No file in the archive changes until he says yes to a specific change, and then only through the skill that owns it.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
