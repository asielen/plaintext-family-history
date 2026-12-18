# tests/

`../example-archive/` is the golden fixture. It must lint with no errors under the current rules, and its only warnings are the documented baseline (`TOOLING.md` §15). `test_samples_conformance.py` checks that it, and `../archive-template/`, use no key `SPEC.md` does not name.

`fixtures/` holds the smaller fixtures, including the deliberately broken archives; `fixtures/README.md` lists them.

## Running the tests

While fixing a tool, the quick run gives first results sooner. It leaves out the slowest files, every file recorded at 60 s or more in `ci_durations.json` (`conftest.py` marks their tests `slow`):

```
py -3.14 -m pytest tests -q -n auto --dist loadscope -m "not slow"
```

Before a PR, run everything:

```
py -3.14 -m pytest tests -q -n auto --dist loadscope
```

From CI's recorded times (December 2026, refreshed), the quick run leaves out 20 of 304 files and 4,692 of 7,378 s of test time. CI always runs the full suite; `test_ci_shards.py` fails if its command ever filters by the mark, or if the slow list names a file that is gone. The browser tests share one headless Chrome per test process (`_cdp.py`, `Cdp(chrome, shared=True)`): each test gets a fresh tab and waits for a ready mark on the page, never a fixed pause. Each test process also compiles each page template once (`_template_cache.py`, installed by `conftest.py`), not once per site build: compiling was most of a small test build's time.

`skill_evals/` holds the skill evals: the pinned rules every skill must keep, one behavioural case per rule, and the live runner run by hand. `skill_evals/README.md` explains both layers.
