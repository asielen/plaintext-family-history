# A long document

Read this when the item is a long PDF, a county history or a probate file.

Work it in windows rather than swallowing it whole:

- **Text layer first:** many archived PDFs carry an embedded text layer. `fha source extract <s-id> --dry-run` previews the coverage, and the live run writes a `[Page N]`-labeled companion you mine like a transcript in seconds instead of vision-reading hundreds of pages. An all-image PDF is refused with a plain message; fall back to the page windows below. A **"Words run together"** warning (also listed at the top of the dump) names pages whose words no reader could space. Search misses phrases there, so read those pages with vision, or transcribe them via `transcribe-source` (or install poppler's `pdftotext` and re-run, after deleting the dump and its `files:` entry). A source with several copies attached as `primary:LABEL` reads the unlabelled one; `--copy LABEL` reads another.
- Read in **page windows** (~20 pages at a time), not the whole file at once.
- Anchor every claim to the **original's pagination**, e.g. `anchor: "page 214"` (SPEC §8.4 sanctions page anchors), so the reviewer can find the spot in any copy.
- **Log coverage as you go** in the record's `## Notes` (`fha source note <s-id> --text "Mined pages 1-60 for family mentions; 61 onward not yet read."`) so the work resumes cleanly next session instead of restarting.
- Only family-relevant pages become claims. The rest staying un-mined is a legitimate permanent state (SPEC §4), not a backlog.
- A transcription or excerpt that exists as its own file attaches to the same source (`fha process <primary> --more FILE transcript`); then mine *that* the way `mine-transcript` works a transcript, keeping page anchors.
