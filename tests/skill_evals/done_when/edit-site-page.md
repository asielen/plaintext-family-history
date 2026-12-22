# Done when: edit-site-page

## He typed into the built site (`hand-edits.md`)

- A hand-edited generated HTML page is reconciled by diffing it against a pristine `fha site` baseline, classifying each delta to its source layer, and (on the human's per-change confirmation) folding it into `.fha/design/custom.css` / `notes/home.md` / the person record / `fha.yaml` `site:`. The generated HTML itself is rebuilt, never patched.
- A re-run of `fha site` reproduces the human's edit **from source**, showing it survives regeneration, and the human is told which source file holds it.
- Any factual hand-edit is routed through the claim gate (`suggested` → `review-claims`), never written as accepted fact; no human prose is overwritten and nothing below a `GENERATED` header is touched.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9); the skill introduced nothing new.
