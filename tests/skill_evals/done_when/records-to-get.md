# Done when: records-to-get

## A letter asking for a record (`letter.md`)

- On `example-archive`, "write to the county for Thomas Hartley's death certificate" shows a letter with placeholders and "(check this)" on the address and the fee, names no `living: true` or `unknown` person other than the requester, and writes nothing to disk until he says yes.
- After "I sent it", exactly one `result: requested (...)` entry is added to `notes/research-log.md`, and a later reply adds a new entry rather than changing that one.
- After "I sent it" and his yes, the record's line in `notes/records-to-get.md` ends `REQUESTED` with that day (added with the stamp if it was not listed), and `fha lint` raises no W182.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
