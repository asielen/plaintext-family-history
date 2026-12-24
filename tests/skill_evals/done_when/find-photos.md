# Done when: find-photos

- Each of the four trigger shapes (person / date / topic / triage) produces a useful plain-language answer in a session on `example-archive`, with **zero archive writes**.
- A stale photo index is refreshed with a one-clause mention, never shown as a raw warning.
- "Any pictures from the 1950s?" maps to `--edtf 195X` without asking the human about EDTF.
- The gallery offer runs `fha photoindex gallery` and reports the exact file location (the absolute path and the `file://` link).
- A "that's her" identification goes through `tag-person`'s dry-run preview, then its live `[y/N]` prompt; declining the prompt ends with nothing written.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9): nothing this skill did introduces a new one.
