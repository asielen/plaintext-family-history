# Done when: normalize-places

- He has answered each proposal, and only what he approved is written.
- Every `place_text` line in the archive is byte for byte what it was.
- Records that name one place in two ways agree in `fha compare --accepted-only`, and a name that fits two places is still unlinked.
- What he declined is in `notes/questions.md`, and the next run does not ask again.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9), and `fha places lint` has nothing new.
