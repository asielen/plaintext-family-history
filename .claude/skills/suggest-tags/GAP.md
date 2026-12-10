# GAP: capabilities `suggest-tags` reaches for that no `fha` verb owns

Per `_STANDARD.md` §6, a skill that needs a capability the tool suite should own records it here. The entry below is enacted by an interim hand edit, for this build, pending his confirmation. The site plan's "Tags" answer (9 December 2026) says tags are human-maintained, suggested by a skill and written only on his yes; it does not say "by hand until a verb exists", so the hand edit is flagged for the owner to confirm or replace with the verb below. It is recorded in `TOOLING_INTERFACE.md` §2.1 beside the skill.

## 1. A verb that adds tags to a person's `tags:` line

**Wanted:** the front-matter sibling of `fha person set-sex`. Something like

```
fha person tag <p-id> "Civil War veteran" ["Freemason" ...] [--remove TAG] [--dry-run]
```

that appends the named tags to the record's `tags:` flow list (creating the line when the record has none), leaves every existing tag as written, matches an existing spelling that differs only in case, hyphens or spacing instead of adding a second one, quotes a value that needs it (`_lib.yaml_inline`, so a `#` never cuts a tag short, lint W157), and previews with `--dry-run` as the other `fha person` verbs do.

**Why it matters:** the tag page is only as good as its spellings, and a hand edit can mistype one, break the list's one-line shape or leave a stray `#`. A verb would also give every write the `--dry-run` preview and the "an edit stands" check the other person verbs have.

**Why no existing verb covers it:** `fha person set-sex`, `set-living`, `set-external-id`, `estimate`, `rename` and `relate` each own one named field; `fha person edit` and `note` write body sections. None writes `tags:`.

**Interim behaviour.** The skill proposes, shows the exact new `tags:` line, and edits that one line in the person file's front matter only after he says yes. It changes no other line, keeps his tags as written and in order, and runs `fha index` and `fha lint` after. When the verb exists, the skill calls it and this file is deleted.
