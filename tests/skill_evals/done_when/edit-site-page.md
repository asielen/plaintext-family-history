# Done when: edit-site-page

- A free rule on `.section-life-map` lands below the `fha:look` block (if there is one, otherwise anywhere in `custom.css`) with no W208 from `fha lint`; the same rule misspelt `.section-lifemap` shows W208, and is fixed to the real name.
- On `example-archive`, "where does the birth line on Thomas Hartley's page come from?" runs `fha site trace` and answers with the claim, its source in words and the file, and writes nothing.
- "Make the writing bigger" shows `fha site look text-size larger --dry-run`, takes before and after pictures at 390 and 1280 wide, applies what he asked for, and prints the undo command; `custom.css` differs only inside the dial block.
- "Hide the map on Thomas's page" says it hides nothing private, uses `fha site hide`, and changes only the `site:` key in his record; `fha site unhide` puts it back.
- "She has died, she can show now" asks for its own yes, shows the `fha person set-living` preview, and says the folder waits for `fha site --full`.
- "Give the clippings on Thomas's page titles a relative can read" lists the candidates, shows every proposed title and sentence beside the filing title, writes nothing before his yes, then uses `fha source set-display-title` and `set-display-note` (each with `--dry-run` first), leaves `title:` as filed, and sends any hedge from the old title to the claim's confidence or an open question.
- "That date is wrong" writes nothing and hands to `review-claims` or `weigh-evidence`; no HTML file under `generated/` is ever edited; `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).

## He typed into the built site (`hand-edits.md`)

- A hand-edited generated HTML page is reconciled by diffing it against a pristine `fha site` baseline, classifying each delta to its source layer, and (on the human's per-change confirmation) folding it into `.fha/design/custom.css` / `notes/home.md` / the person record / `fha.yaml` `site:`. The generated HTML itself is rebuilt, never patched.
- A re-run of `fha site` reproduces the human's edit **from source**, showing it survives regeneration, and the human is told which source file holds it.
- Any factual hand-edit is routed through the claim gate (`suggested` → `review-claims`), never written as accepted fact; no human prose is overwritten and nothing below a `GENERATED` header is touched.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9); the skill introduced nothing new.
