# Done when: on-this-day

- On `example-archive`, "any family anniversaries this week?" runs `fha calendar --week --json` and the reply says each event the tool returned and nothing it did not; "what happened in June?" runs `fha calendar june --json` and names the 14 June 1979 marriage of James Robert Bradford and Carol Anne Simmons in Fairview.
- Any general history is at most two sentences, labelled as not from his records, and tied to no one in the family.
- An empty day gets one line and the offer of the week or month, never a filler event.
- For shared output, that marriage is left out (Carol Anne Simmons counts as living: her record says `living: unknown`) and the reply says living people stay private.
- The skill makes **zero** archive writes; `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
