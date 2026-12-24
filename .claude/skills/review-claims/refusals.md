# When an accept is refused, or changes a person

Read this when `fha claim` refuses to accept a claim, or prints a line or a warning about a person, their living flag or a family tie.

## Deaths and burials

If a **`death` or `burial` claim was accepted** this session, the accept itself marked the person who died as no longer living (`living: unknown` → `false`), and `fha claim` prints one line per person ("Ada Hartley is now marked as no longer living; shared exports and the site may now include her"). **Report that line to him plainly**; do not ask again or run `set-living` yourself. The accept only changes the person the claim names `deceased:` (or the one person on a claim with no roles), and only when their flag read `unknown`.

When `fha claim` **refused** the accept (SPEC §8.3), nothing was written. Put it to him and wait:

- someone marked `living: true`: "The record says Thomas died, but he's marked as living. Is this really Thomas's death?" Show him the record. Only on his yes, accept it again with `--confirm-deceased` (that one step accepts it and marks Thomas no longer living). On a no, the record is about someone else (an obituary indexed under a survivor's name is the usual case), so look at its persons:, roles: and title together (`fha claim <c-id> --persons`/`--role`, `fha source set-title`, `fha source set <s-id> --add-person`/`--remove-person`);
- a claim that names several people without giving each a part: ask who the event is about and what the others were, then run the command the refusal printed with the parts he gave you: `fha claim <c-id> --role deceased:p-… --role spouse:p-… --role informant:p-… --status accepted` (`child:` and `parent:` on a birth). The parts it prints are a guess to correct, never the answer. When it prints more than one command, the line above each says who gets a part and who gives one up: read those lines to him and run only the one he picks;
- two people on a marriage need no `--role`, unless `fha claim` says the archive has them as parent and child, or brother and sister: then ask him who married.

If he wants a death accepted but the person kept out of exports anyway, accept with `--keep-living` (re-accepting that claim later never changes the flag).

If he moves a death he accepted earlier to rejected/disputed, or parks it, `fha claim` warns that the person is still marked as no longer living; the flag is never put back on its own. Ask him ("Should Ada go back to unknown, so she's kept out of exports again?") and only on his yes run `fha person set-living <p-id> unknown`.

## Family ties

If a **relationship, marriage or birth claim was accepted**, the accept itself wrote the matching `relationships:` entry on each person it connects whose record already keeps that list, and `fha claim` prints one line per record ("Thomas Hartley's record now lists Margaret Cole as a parent"). Rejecting, disputing or superseding one, or parking an accepted one at suggested, takes the claim back out of those entries, and never deletes an entry. When `fha claim` says a record "still lists" someone "with no evidence now", tell him, and run the `fha person relate … --remove` command it prints only on his say-so. Correcting who is on an accepted claim moves its entries to the right people. **Report those lines plainly and never hand-edit `relationships:` for them.** A record with no `relationships:` list is left alone on purpose. If `fha claim` warns that a record could not be edited safely, show him the entry it names and add it only on his yes; `fha lint --fix-applied --dry-run` then `fha lint --fix-applied` writes any entry still missing.
