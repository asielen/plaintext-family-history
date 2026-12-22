# A page about a wedding, a funeral or a reunion

Read this when he asks for a page about one day.

The contract and the flow in [`SKILL.md`](SKILL.md) hold here unchanged: facts only from accepted claims, every factual sentence cited, every link verified, AI-DRAFT until he accepts. "The flow" below means the numbered steps there.

"Make a page about Thomas and Margaret's wedding." A happening with several records gets an event record (SPEC §15a): one file that gathers its facts and tells the story once. See whether it has one already (`fha find --json "wedding" --kind event`). If not, find the accepted facts about the day, then ask him two things: **whose event it is** ("Thomas and Margaret's, or does it belong to everyone there?") and what to call it. Never fill in whose it is from your own reading, because that decides whether a shared site may show it.

```
fha event new --title "Hartley-Cole wedding" --kind wedding --subjects p-de957bcda1,p-cd795c61e0 --date 1871-02-15 --claim <c-id> --claim <c-id> --dry-run
```

Show him the preview, and run it without `--dry-run` on his yes. Then draft the story with `fha event edit <e-id> --section story --file <draft>`, with the voice, citations and AI-DRAFT marker used for a biography, for him to accept (`fha confirm draft <e-id>`).
