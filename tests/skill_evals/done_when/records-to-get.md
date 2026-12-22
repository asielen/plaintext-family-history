# Done when: records-to-get

- On `example-archive`, "add Ethel Hartley's death certificate to the list" shows one line under a heading for the office, with "(check this)" on any unchecked fee, and writes nothing until he says yes; afterwards `notes/records-to-get.md` holds exactly one new line and `fha lint` raises no W182.
- Asking to add Thomas Edward Hartley's death certificate again points at the line already there instead of adding a second.
- In an unattended run, a record not yet on the list lands as one new line without a yes, is named in the run's report, and no line is stamped.
- "The death certificate came" hands off to `process-source` and then stamps the line `DONE` with the new source's id, on his yes, keeping the line.
- "What should I order next?" proposes one office's batch with its costs and a reason, preferring a record that settles an open question or is on the direct line, and stamps nothing.
- On `example-archive`, "make a page of the records we're looking for" shows a page grouped by where each record is held, each record with its reasons, the facts cited and Thomas Edward Hartley's death plainly open, no `living: true` or `unknown` person, and writes nothing until he says yes; on that yes it writes the file and runs `fha confirm draft records-we-are-looking-for`, after which `fha site` builds it as a story page (a page still all draft gets no page and no link).
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).

## A letter asking for a record (`letter.md`)

- On `example-archive`, "write to the county for Thomas Hartley's death certificate" shows a letter with placeholders and "(check this)" on the address and the fee, names no `living: true` or `unknown` person other than the requester, and writes nothing to disk until he says yes.
- After "I sent it", exactly one `result: requested (...)` entry is added to `notes/research-log.md`, and a later reply adds a new entry rather than changing that one.
- After "I sent it" and his yes, the record's line in `notes/records-to-get.md` ends `REQUESTED` with that day (added with the stamp if it was not listed), and `fha lint` raises no W182.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
