"""test_site_checked_by_ai.py - "Facts last checked" says who checked (#853).

A relative reading "Facts last checked 12 December 2026" takes it that a
person checked the facts. When an agent accepted them under a standing owner
rule, the line says so instead: all agent, mixed, and (reviewed_by absent, or
a person) today's wording. A Key fact only an agent accepted carries a small
"AI review only" mark beside its record numbers.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import _Base, site  # noqa: E402
from _lib import reviewer_is_agent  # noqa: E402

PID = 'p-aaaaaaaaaa'
AGENT = 'claude (owner rule 2026-07-15)'
AI_LINE = 'Facts reviewed by AI on 15 July 2026; not yet checked by a person.'
MIXED_LINE = 'Last checked by the family on 1 June 2026. Some facts have only had an AI review.'


class ReviewerIsAgentTests(unittest.TestCase):

    def test_agents_and_people(self):
        for name in ('claude (agent)', 'Sonnet 5 (agent)', 'someone (AGENT)',
                     'claude (owner rule 2026-07-15)', 'Claude Opus', 'claude sonnet 5',
                     'codex-bot', 'GPT-4o', 'gemini 2.5', 'copilot (bulk pass)'):
            self.assertTrue(reviewer_is_agent(name), name)
        for name in ('human', 'Ruth Cole', 'Claudia Hartley', 'Claude Dupont', 'Claude',
                     'Jean-Claude Martin', 'Ai Tanaka', 'Gemini Patel', 'Bot',
                     'travel agent Mary', 'AI-assisted by owner', 'gpt', '', None):
            self.assertFalse(reviewer_is_agent(name), name)


class CheckedByAiTests(_Base):

    def _seed(self, birth_by, death_by):
        self._seed_person(PID, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Record', people=(PID,))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'Born', date_edtf='1840',
                         persons=(PID,), reviewed='2026-06-01')
        self._seed_claim('c-2222222222', 's-1111111111', 'death', 'Died', date_edtf='1941',
                         persons=(PID,), reviewed='2026-07-15')
        for cid, by in (('c-1111111111', birth_by), ('c-2222222222', death_by)):
            self.conn.execute('UPDATE claims SET reviewed_by = ? WHERE id = ?', (by, cid))

    def _page(self):
        self._run()
        return self._read(f'persons/{PID}.html')

    @staticmethod
    def _cite(html):
        return re.search(r'<p class="cite-page">(.*?)</p>', html, re.S).group(1)

    @staticmethod
    def _row(html, label):
        return re.search(rf'<dt id="fact-{label}">.*?</dt>\s*<dd.*?</dd>', html, re.S).group(0)

    def test_every_fact_reviewed_by_an_agent(self):
        self._seed(AGENT, AGENT)
        html = self._page()
        cite = self._cite(html)
        self.assertIn(AI_LINE, cite)
        self.assertNotIn('Facts last checked', html)
        self.assertNotIn('checked by the family', html)

    def test_a_mix_of_agent_and_person(self):
        self._seed('human', AGENT)
        html = self._page()
        self.assertIn(MIXED_LINE, self._cite(html))
        self.assertNotIn('Facts last checked', html)

    def test_no_reviewed_by_keeps_todays_wording(self):
        self._seed(None, None)
        html = self._page()
        self.assertIn('Facts last checked 15 July 2026.', self._cite(html))
        self.assertNotIn('AI review', html)

    def test_people_only_keeps_todays_wording(self):
        self._seed('human', 'Ruth Cole')
        self.assertIn('Facts last checked 15 July 2026.', self._cite(self._page()))

    def test_the_printed_foot_says_the_same(self):
        self._seed(AGENT, AGENT)
        html = self._page()
        self.assertIn(AI_LINE, re.search(r'Printed from.*?</', html, re.S).group(0))

    def test_a_key_fact_only_an_agent_accepted_is_marked(self):
        self._seed('human', AGENT)
        html = self._page()
        self.assertIn('AI review only', self._row(html, 'death'))
        self.assertNotIn('AI review only', self._row(html, 'birth'))

    def test_no_mark_without_an_agent(self):
        self._seed('human', None)
        self.assertNotIn('AI review only', self._page())


class CheckedLineTests(unittest.TestCase):
    """The one sentence every page foot (person, place, event, family) uses."""

    def test_four_cases(self):
        _checked_line, _SiteBuilder = site._checked_line, site._SiteBuilder
        ai, person = 'claude (owner rule)', 'human'
        self.assertEqual(_checked_line([('2026-07-15', ai), ('2026-06-01', ai)]), AI_LINE)
        self.assertEqual(_checked_line([('2026-07-15', ai), ('2026-06-01', person)]), MIXED_LINE)
        self.assertEqual(_checked_line([('2026-07-15', None), ('2026-06-01', None)]),
                         'Facts last checked 15 July 2026.')
        self.assertEqual(_checked_line([('2026-07-15', ai), ('2026-06-01', None)]), MIXED_LINE)
        self.assertIsNone(_checked_line([]))
        rows = [{'status': 'accepted', 'reviewed': '2026-07-15', 'reviewed_by': ai}]
        self.assertEqual(_SiteBuilder._place_last_reviewed(rows), AI_LINE)


if __name__ == '__main__':
    unittest.main()
