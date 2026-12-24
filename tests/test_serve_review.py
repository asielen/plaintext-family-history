"""The workbench's Review page and the two pages behind it: what they show, and
that drawing one costs the same however large the archive is. The cost is
counted (database steps, folders listed, files asked for), never timed."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import claim  # noqa: E402
import index as index_mod  # noqa: E402
import serve  # noqa: E402
from test_serve import _ServeCase  # noqa: E402
from test_xref import _insert_claim, _make_index  # noqa: E402

THOMAS = 'p-de957bcda1'
LETTER = 's-fa1234567b'      # a record of the example with no birth on it


def _items(page: str) -> list[str]:
    """The queue items of a page, in the by-record view where there are two."""
    page = page.split('data-wb-groupview="person"')[0]
    return page.split('<div class="queue-item">')[1:]


class _DraftCase(_ServeCase):
    """The example archive, with a birth of Thomas drafted from a third record."""

    def setUp(self) -> None:
        super().setUp()
        self.cid = self.draft(claim_type='birth', value='Thomas born 1851', date='1851',
                              persons=[THOMAS])
        self.reindex()

    def draft(self, **fields) -> str:
        made = claim.run_claim_new(self.root, source_id=LETTER, status='suggested', **fields)
        self.assertTrue(made.ok, made.messages)
        return made.data['claim_id'].lower()

    def reindex(self) -> None:
        index_mod.build_index(self.root, self.config)
        with self.state.lock:
            serve.invalidate_snapshot(self.state)

    def page(self, path: str) -> str:
        status, body, _h = self.req('GET', path)
        self.assertEqual(status, 200, body[:400])
        return body.decode('utf-8')

    def item(self, path: str = '/review') -> str:
        return next(i for i in _items(self.page(path)) if f'"claim_id": "{self.cid}"' in i)


class ReviewPageTests(_DraftCase):
    def test_only_open_facts_and_the_bar_counts_them(self) -> None:
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn:
            ids = [r[0] for r in conn.execute("SELECT id FROM claims WHERE status = 'suggested'")]
        with mock.patch.object(serve.cooccur, 'run_cooccur', side_effect=AssertionError):
            page = self.page('/review')
        self.assertEqual(len(_items(page)), len(ids))
        self.assertEqual(set(re.findall(r'data-wb-counts="review">(\d+)<', page)), {str(len(ids))})
        self.assertIn('href="./review/pairs"', page)
        self.assertIn('href="./review/together"', page)

    def test_beside_a_fact_stands_what_other_records_say(self) -> None:
        item = self.item()
        self.assertIn('What other records say', item)
        self.assertEqual(item.count('Conflicts'), 2)     # the two accepted births, 1840~
        self.assertIn('Thomas E. Hartley born about 1840 in New York', item)
        self.assertIn(f'{{"claim_a": "c-1b9d4e7a30", "claim_b": "{self.cid}", "relation": "corroborates"}}'
                      if self.cid > 'c-1b9d4e7a30' else f'"claim_a": "{self.cid}"', item)
        self.assertEqual(item.count('"relation": "contradicts"'), 2)

    def test_the_button_links_the_draft_and_the_pair_goes(self) -> None:
        status, body, _h = self.post_run('confirm.xref', {
            'claim_a': self.cid, 'claim_b': 'c-1b9d4e7a30', 'relation': 'contradicts'}, False)
        self.assertTrue(json.loads(body)['ok'], (status, body))
        self.assertEqual(self.item().count('Conflicts'), 1)

    def test_only_a_few_beside_one_fact_and_where_the_rest_are(self) -> None:
        with mock.patch.object(serve, '_BESIDE_ONE_FACT', 1):
            item = self.item()
        self.assertEqual(item.count('Conflicts'), 1)
        self.assertIn('1 more:', item)
        self.assertIn(f'href="./review/pairs?fact={self.cid}"', item)
        rest = self.page(f'/review/pairs?fact={self.cid}')
        self.assertEqual(len(_items(rest)), 2)
        self.assertIn('href="../sources/s-fa1234567b.html"', rest)

    def test_what_conflicts_comes_first(self) -> None:
        self.cid = self.draft(claim_type='birth', value='Thomas born 1840', date='1840',
                              place_text='New York', persons=[THOMAS])
        accepted = claim.run_claim_new(
            self.root, source_id='s-a4pr5tpsmt', status='accepted', claim_type='birth',
            value='Thomas born 1862', date='1862', persons=[THOMAS])
        self.assertTrue(accepted.ok, accepted.messages)
        self.reindex()
        said = re.findall(r'wb-kind[^"]*">([^<]+)<', self.item().split('What other records say')[1])
        self.assertEqual(said, ['Conflicts', 'Agrees', 'Agrees'])

    def test_not_sure_yet_moves_a_fact_to_the_page_of_those_left_open(self) -> None:
        self.assertNotIn('show=parked', self.page('/review'))
        waiting = len(_items(self.page('/review')))
        self.post_run('claim.review', {'claim_id': self.cid, 'status': 'suggested'}, False)
        page = self.page('/review')
        self.assertEqual(len(_items(page)), waiting - 1)
        self.assertIn('You looked at 1 fact and left it open', page)
        parked = self.page('/review?show=parked')
        self.assertEqual(len(_items(parked)), 1)
        self.assertIn('You looked at this on', parked)
        self.assertEqual(self.item('/review?show=parked').count('Conflicts'), 2)
        # The bar goes on counting the facts he has not looked at.
        self.assertEqual(re.findall(r'data-wb-counts="review">(\d+)<', parked), [str(waiting - 1)])

    def test_the_pages_of_those_left_open_lead_to_each_other(self) -> None:
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn, conn:
            conn.execute("UPDATE claims SET status = 'suggested', reviewed = '2026-01-01' WHERE id IN "
                         "(SELECT id FROM claims WHERE status = 'accepted' ORDER BY id LIMIT 5)")
        self.state.write_gen += 1
        data = serve._review_page(serve.gather_review(self.state, parked=True), 2, page_size=2)
        ctx = serve._workbench_context(self.state)
        page = self.state.env.get_template('review.html').render(**{**ctx, **data})
        self.assertIn('./review?show=parked&amp;page=1" rel="prev"', page)
        self.assertIn('./review?show=parked&amp;page=3" rel="next"', page)


class PairsPageTests(_DraftCase):
    def setUp(self) -> None:
        super().setUp()
        # A second set of the same records, so that every accepted fact has a pair.
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn, conn:
            conn.executescript("""
                INSERT INTO sources(id, title, path) SELECT 'x' || id, title, path FROM sources;
                INSERT INTO claims(id, source_id, type, subtype, date_edtf, place_id, place_text, value,
                                   status, reviewed, negated)
                  SELECT 'x' || id, 'x' || source_id, type, subtype, date_edtf, place_id, place_text,
                         value, status, reviewed, negated FROM claims;
                INSERT INTO claim_persons SELECT 'x' || claim_id, person_id, position, role FROM claim_persons;
            """)

    def walk(self) -> tuple[list[tuple[str, int]], int]:
        """[(person, how many of their pairs are drawn or counted)], pages."""
        people, after, pages = [], '', 0
        while True:
            data = serve.gather_pairs(self.state, after)
            pages += 1
            people += [(p['id'], len(p['items']) + p['more']) for p in data['people']]
            after = data['next_after']
            if not after:
                return people, pages

    def test_next_goes_through_everybody_once(self) -> None:
        whole = serve.xref_mod.run_xref(self.root)
        expected = [(g['person_id'], len(g['pairs'])) for g in whole['groups']]
        self.assertGreater(len(expected), 5)
        for size, at_once in ((100, 25), (3, 2), (1, 1)):
            with self.subTest(size=size), mock.patch.object(serve, '_PAIRS_PAGE_SIZE', size), \
                    mock.patch.object(serve, '_PAIRS_PEOPLE_AT_ONCE', at_once):
                people, pages = self.walk()
                self.assertEqual(sorted(people), sorted(expected))
                self.assertEqual(len(people), len(set(people)))
                if size == 1:
                    self.assertGreaterEqual(pages, len(expected))

    def test_where_nobody_has_a_pair_a_page_stops_and_offers_the_next(self) -> None:
        with mock.patch.object(serve, '_pairs_around', return_value=[]) as asked, \
                mock.patch.object(serve, '_PAIRS_PEOPLE_AT_ONCE', 2), \
                mock.patch.object(serve, '_PAIRS_PEOPLE_LOOKED_AT', 4):
            page = self.page('/review/pairs')
        self.assertEqual(asked.call_count, 2)
        self.assertIn('Go on with the next people', page)
        self.assertRegex(page, r'href="\.\./review/pairs\?after=p-\w{10}" rel="next"')

    def test_one_person_has_a_page_of_their_own(self) -> None:
        with mock.patch.object(serve, '_PAIRS_PER_PERSON', 1):
            data = serve.gather_pairs(self.state)
            while THOMAS not in [p['id'] for p in data['people']]:
                data = serve.gather_pairs(self.state, data['next_after'])
        shown = next(p for p in data['people'] if p['id'] == THOMAS)
        self.assertEqual(len(shown['items']), 1)
        with mock.patch.object(serve, '_PAIRS_PAGE_SIZE', 2):
            page = self.page(f'/review/pairs?person={THOMAS}&page=2')
        self.assertEqual(len(_items(page)), 2)
        self.assertIn(f'Showing 3&ndash;4 of {shown["more"] + 1}', page)
        self.assertIn(f'../review/pairs?person={THOMAS}&amp;page=1" rel="prev"', page)
        self.assertIn('Thomas Edward Hartley</a>', page)

    def test_an_id_nobody_has(self) -> None:
        self.assertIn('no person or fact with the id p-zzzzzzzzzz',
                      self.page('/review/pairs?person=p-zzzzzzzzzz'))
        self.assertIn('Records that agree or conflict', self.page('/review/pairs?after=p-zzzzzzzzzz'))


class TogetherPageTests(_DraftCase):
    def test_worked_out_when_opened_and_kept_until_a_write(self) -> None:
        run = serve.cooccur.run_cooccur
        with mock.patch.object(serve.cooccur, 'run_cooccur', side_effect=run) as asked:
            for path in ('/review', '/review/pairs', '/inbox', '/'):
                self.page(path)
            self.assertEqual(asked.call_count, 0)
            page = self.page('/review/together')
            self.page('/review/together')
            self.assertEqual(asked.call_count, 1)
            self.assertIn('Record relationship', page)
            args = json.loads(re.search(
                r"data-wb-verb=\"confirm.dismiss\"[^>]*?data-wb-args='([^']+)'", page, re.S).group(1))
            self.post_run('confirm.dismiss', args, False)
            after = self.page('/review/together')
            self.assertEqual(asked.call_count, 2)
        self.assertEqual(len(_items(after)), len(_items(page)) - 1)
        self.assertIn('Remembered decisions (1)', after)
        self.assertIn('data-wb-verb="confirm.undismiss"', after)

    def test_only_the_pairs_of_people_are_worked_out(self) -> None:
        with mock.patch.object(serve.cooccur, '_place_cooccurrence', side_effect=AssertionError), \
                mock.patch.object(serve.cooccur, '_org_recurrence', side_effect=AssertionError):
            page = self.page('/review/together')
        self.assertIn('Record relationship', page)
        for path in ('/review', '/review/together'):
            self.assertNotIn('some minutes', self.page(path))

    def test_review_does_not_wait_while_it_is_worked_out(self) -> None:
        with self.state._together_compute_lock:
            self.assertIn('queue-item', self.page('/review'))


class OnePageCostsTheSameTests(unittest.TestCase):
    """Forty open facts and what other records say about them, in an archive of
    30 families and in one of 300."""

    def archive(self, families: int) -> serve.ServeState:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        conn = _make_index(root)
        for f in range(families):
            for i, name in enumerate(('Thomas', 'Margaret', 'Calvin')):
                conn.execute("INSERT INTO persons(id, name, path) VALUES (?,?,'x.md')",
                             (f'p-{f:09d}{i}', f'{f:04d} {name} Hartley'))
            for s in range(4):
                conn.execute("INSERT INTO sources(id, title, path) VALUES (?,?,'a.md')",
                             (f's-{f:09d}{s}', f'Record {s}'))
                for i in range(3):
                    _insert_claim(conn, f'c-{f:07d}{s}0{i}', f's-{f:09d}{s}', 'birth', 'born',
                                  date_edtf=str(1840 + s), persons=[f'p-{f:09d}{i}'],
                                  status='suggested' if s == 3 and i < 2 and f < 20 else 'accepted')
        conn.commit()
        conn.close()
        return serve.ServeState(root, {}, 0)

    def steps(self, run) -> int:
        """The database steps `run` takes, over every connection it opens."""
        taken = [0]
        connect = sqlite3.connect

        def counted(*args, **kw):
            conn = connect(*args, **kw)
            conn.set_progress_handler(lambda: taken.__setitem__(0, taken[0] + 1), 1)
            return conn
        with mock.patch.object(sqlite3, 'connect', counted):
            run()
        return taken[0]

    def test_steps_and_no_question_about_the_whole_archive(self) -> None:
        real = serve.xref_mod.run_xref

        def around_only(root, around=None, **kw):
            self.assertTrue(around, 'the whole list of pairs was asked for')
            self.assertLessEqual(len(around), 100)
            return real(root, around, **kw)

        def review(state):
            page = serve._review_page(serve.gather_review(state), 1)
            self.assertEqual(len(page['items']), 40)
            serve._add_other_records(state, page['items'])
            self.assertTrue(all(len(i['others']) == 3 for i in page['items']))

        def pairs(state):
            self.assertGreaterEqual(sum(len(p['items']) for p in serve.gather_pairs(state)['people']), 80)

        states = [self.archive(30), self.archive(300)]
        with mock.patch.object(serve.xref_mod, 'run_xref', around_only), \
                mock.patch.object(serve.cooccur, 'run_cooccur', side_effect=AssertionError):
            for what, run in (('review', review), ('pairs', pairs)):
                with self.subTest(what):
                    small, large = (self.steps(lambda s=s: run(s)) for s in states)
                    self.assertLess(large, 1.1 * small)


    def test_the_next_people_are_looked_up_not_sorted(self) -> None:
        state, asked = self.archive(3), []
        connect = sqlite3.connect

        def noted(*args, **kw):
            conn = connect(*args, **kw)
            conn.set_trace_callback(asked.append)
            return conn
        with mock.patch.object(sqlite3, 'connect', noted):
            serve.gather_pairs(state)
        by_name = [sql for sql in asked if 'ORDER BY name, id' in sql or "SELECT 1 FROM persons WHERE COALESCE" in sql]
        self.assertGreaterEqual(len(by_name), 2)
        with contextlib.closing(connect(state.archive_root / '.cache' / 'index.sqlite')) as conn:
            for sql in by_name:
                plan = ' | '.join(r[3] for r in conn.execute('EXPLAIN QUERY PLAN ' + sql))
                self.assertRegex(plan, r'^SEARCH persons USING (COVERING )?INDEX idx_persons_by_name [^|]*$')


class ListingOnceTests(_ServeCase):
    """A page view asks for the state of the files once."""
    needs_snapshot = True

    def test_one_listing_for_a_page_and_none_for_its_pictures(self) -> None:
        listed, asked = [], []
        times, records = serve._input_times, _lib.record_freshness_snapshot
        with mock.patch.object(serve, '_input_times', lambda s: listed.append(1) or times(s)), \
                mock.patch.object(_lib, 'record_freshness_snapshot',
                                  lambda r: asked.append(1) or records(r)), \
                mock.patch.object(serve, '_MEMO_TTL', 0.0):
            for path in ('/', '/review', '/review?show=parked', '/review/pairs', '/review/together',
                         f'/review/pairs?person={THOMAS}', '/inbox'):
                with self.subTest(path):
                    listed.clear()
                    asked.clear()
                    self.assertEqual(self.req('GET', path)[0], 200)
                    self.assertEqual((len(listed), len(asked)), (1, 0))
            listed.clear()
            for path in ('/assets/styles.css', '/assets/workbench.js'):
                self.assertEqual(self.req('GET', path)[0], 200)
            self.assertEqual(listed, [])

    def test_no_file_is_asked_for_by_itself(self) -> None:
        # On Windows a listing carries the files' times; each question more is
        # a trip to the disk. Folders are asked for, and the three single files.
        real, asked = os.stat, []

        def noted(path, *a, **kw):
            asked.append(os.fspath(path))
            return real(path, *a, **kw)
        with mock.patch.object(serve.os, 'stat', noted):
            _newest, files = serve._input_times(self.state)
        self.assertGreater(len(files), 50)
        self.assertEqual([p for p in asked if p.endswith('.md')], [])

    def test_a_strict_reader_still_checks_the_records(self) -> None:
        later = time.time() + 60
        os.utime(next((self.root / 'sources').rglob('*.md')), (later, later))
        with contextlib.redirect_stderr(io.StringIO()), _lib.records_already_checked():
            self.assertIsNone(_lib.open_index_db(self.root, ('claims',), strict=True))
            conn = _lib.open_index_db(self.root, ('claims',))
        conn.close()


if __name__ == '__main__':
    unittest.main()
