"""
test_shared_plain_names.py - a plain name never lets a living person's facts out.

Two people in the archive are called Calvin George Hartley, and one of them is
alive. A birth claim or a source that names only "Calvin George Hartley" does
not say which one it means, so every shared copy treats it as naming the living
one (SPEC §21). When nobody of that name is living, nothing is held back.
"""

from __future__ import annotations

import contextlib
import io
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import gedcom  # noqa: E402
import index  # noqa: E402
import packet  # noqa: E402
import site_changes  # noqa: E402
import views  # noqa: E402
import wikitree  # noqa: E402
from _lib import (  # noqa: E402
    CLAIM_SHOWN, CLAIM_UNWORDED, CLAIM_WITHHELD, indexed_claim_verdict, load_fha_yaml,
    load_site_module, open_name_people,
)

site = load_site_module()

THOMAS, ETHEL, TWIN = 'p-de957bcda1', 'p-c4b26bb4bc', 'p-2wq8r5t7y9'
OLDER = 'p-2wq8r5t7y8'    # a third Calvin, long dead
REGISTER, LETTER, CARD = 's-2wq8r5t7y1', 's-2wq8r5t7y2', 's-2wq8r5t7y3'
TWIN_FILE = f'people/stubs/hartley__calvin_george_{TWIN}.md'

_PERSON = '''---
id: {id}
aliases: [{id}, Calvin George Hartley]
name: Calvin George Hartley
living: {living}
{extra}tier: stub
created: 2026-12-24
---

# Calvin George Hartley
'''

_SOURCE = '''---
id: {id}
title: {title}
source_type: {kind}
source_date: 1951-04-17
people:
{people}created: 2026-12-24
---

# {title}

## Claims
```yaml
{claims}```
'''

_CLAIM = '''- value: {value}
  id: {id}
  type: {type}
  persons: [{persons}]
  date: {date}
  roles: {roles}
  status: accepted
  reviewed: 2026-12-24
  confidence: high
  notes: From the register.
'''

NAME = 'Calvin George Hartley'
BIRTH, CENSUS, DEATH, PLAIN = 'c-2wq8r5t7a1', 'c-2wq8r5t7a2', 'c-2wq8r5t7a3', 'c-2wq8r5t7a4'
DEAD_CALVIN = 'p-fa7541e871'
LINKED, NOBODY = 'c-2wq8r5t7a6', 'c-2wq8r5t7a7'
JUNIOR, BOTH, TWICE, GROUP = 'c-2wq8r5t7b1', 'c-2wq8r5t7b2', 'c-2wq8r5t7b3', 'c-2wq8r5t7b4'
TWO_DEAD, HIS_PART, ROLES_ONLY = 'c-2wq8r5t7b5', 'c-2wq8r5t7b6', 'c-2wq8r5t7b7'
CLAIMS = ''.join((
    _CLAIM.format(id=NOBODY, type='marriage', value='Thomas wed again in Granton',
                  persons=f"{THOMAS}, '?'", roles="{spouse: [%s, '?']}" % THOMAS, date='1899'),
    _CLAIM.format(id=BIRTH, type='birth', value='Calvin George born in Fairview',
                  persons=NAME, roles='{child: %s}' % NAME, date='1951-04-17'),
    _CLAIM.format(id=CENSUS, type='residence', value='Thomas and Calvin at the mill house',
                  persons=f'{THOMAS}, {NAME}', date='1883',
                  roles='{head: %s, household_member: "[[%s]]"}' % (THOMAS, NAME)),
    _CLAIM.format(id=DEATH, type='death', value='Ethel Hartley died in Fairview',
                  persons=f'{ETHEL}, {NAME}', roles='{}', date='1952-06-03'),
    _CLAIM.format(id=PLAIN, type='residence', value='Thomas boarded in Granton',
                  persons=THOMAS, roles='{subject: %s}' % THOMAS, date='1868'),
))


# A record of the dead Calvin's own, linked by number, his part told by name.
LINKED_CLAIM = _CLAIM.format(
    id=LINKED, type='birth', value='Calvin of the mill born',
    persons=f'"[[{DEAD_CALVIN}|{NAME}]]"', roles='{child: %s}' % NAME, date='1884')

# The living son of the dead Calvin has his father's name, and in each of these
# the plain name can be his: the father it links has his own part already, the
# name stands twice or under `persons:` too, or two dead men of it are linked.
SONS_CLAIMS = ''.join((
    _CLAIM.format(id=JUNIOR, type='birth', value='A son born at the brick house',
                  persons=DEAD_CALVIN, roles='{child: %s, parent: %s}' % (NAME, DEAD_CALVIN),
                  date='1951-04-18'),
    _CLAIM.format(id=BOTH, type='residence', value='Father and son at the brick house',
                  persons=f'{DEAD_CALVIN}, {NAME}', roles='{household_member: %s}' % NAME,
                  date='1961'),
    _CLAIM.format(id=TWICE, type='residence', value='Two of one name at the brick house',
                  persons=DEAD_CALVIN, roles='{household_member: [%s, %s]}' % (NAME, NAME),
                  date='1962'),
    _CLAIM.format(id=TWO_DEAD, type='birth', value='One of them born at the brick house',
                  persons=f'{DEAD_CALVIN}, {OLDER}', roles='{child: %s}' % NAME, date='1951-04-20'),
    # The son is linked, and his part is told by the name.
    _CLAIM.format(id=HIS_PART, type='residence', value='The son moved to the brick house',
                  persons=f'{TWIN}, {THOMAS}', roles='{subject: %s, witness: %s}' % (NAME, THOMAS),
                  date='1971-05-02'),
    # `persons:` leaves him out, and only `roles:` has his number.
    _CLAIM.format(id=ROLES_ONLY, type='birth', value='Born at the brick house',
                  persons=THOMAS, roles='{child: %s, parent: %s}' % (TWIN, THOMAS), date='1951-04-21'),
    # Written as a group of fields, which no command reads as a person.
    _CLAIM.format(id=GROUP, type='birth', value='Born over the brick house',
                  persons='{id: %s, role: child}' % TWIN, roles='{}', date='1951-04-19'),
))


def _run(fn, *args, **kw):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kw)


class _Archive(unittest.TestCase):
    living = 'true'
    extra = ''
    build_site = True

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / 'archive'
        cls.out = Path(tmp.name) / 'site'
        shutil.copytree(ROOT / 'example-archive', cls.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        cls.write(TWIN_FILE, _PERSON.format(id=TWIN, living=cls.living, extra=cls.extra))
        cls.write(TWIN_FILE.replace(TWIN, OLDER), _PERSON.format(id=OLDER, living='false', extra=''))
        cls.write(f'sources/other/register_{REGISTER}.md', _SOURCE.format(
            id=REGISTER, title='Fairview register', kind='other', claims=CLAIMS,
            people=f'  - {THOMAS}\n  - {NAME}\n  - Zebulon Penrose\n'))
        cls.write(f'sources/letter/letter_{LETTER}.md', _SOURCE.format(
            id=LETTER, title='Letter from the mill', kind='letter', claims='',
            people=f'  - {NAME}\n'))
        cls.write(f'sources/other/card_{CARD}.md', _SOURCE.format(
            id=CARD, title='Birth card', kind='other', claims=LINKED_CLAIM + SONS_CLAIMS,
            people=f'  - {DEAD_CALVIN}\n').replace('source_date: 1951-04-17', 'source_date: 1884'))
        _run(index.build_index, cls.root, load_fha_yaml(cls.root))
        if cls.build_site:
            res = _run(site.run_site, cls.root, cls.out)
            assert res['status'] == 'ok', res['messages']

    @classmethod
    def write(cls, rel: str, text: str) -> None:
        path = cls.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def index_db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        return conn

    def builder(self, conn: sqlite3.Connection):
        builder = site._SiteBuilder(conn, self.root, load_fha_yaml(self.root), self.out, linked=False)
        _run(builder.prepare)
        return builder

    def pages_with(self, words: str) -> list[str]:
        return [p.relative_to(self.out).as_posix() for p in sorted(self.out.rglob('*'))
                if p.suffix in ('.html', '.js', '.json') and 'vendor' not in p.parts
                and words in p.read_text(encoding='utf-8')]

    def gedcom_text(self) -> str:
        out = self.root / 'tree.ged'
        _run(gedcom._standalone_main, ['--all', '--out', str(out), '--root', str(self.root)])
        return out.read_text(encoding='utf-8')


class OneOfThemIsLivingTests(_Archive):
    def test_the_dead_one_linked_by_number_keeps_his_own_facts(self) -> None:
        self.assertTrue(self.pages_with('Calvin of the mill born'))

    def test_a_name_beside_the_dead_one_is_not_always_his(self) -> None:
        conn = self.index_db()
        for cid, kind in ((JUNIOR, 'birth'), (BOTH, 'residence'), (TWICE, 'residence'),
                          (TWO_DEAD, 'birth'), (HIS_PART, 'residence'),
                          (ROLES_ONLY, 'birth'), (GROUP, 'birth')):
            with self.subTest(claim=cid):
                self.assertEqual(indexed_claim_verdict(
                    conn, cid, kind, withheld=lambda p: p == TWIN,
                    restricted=lambda _p: False), CLAIM_WITHHELD)
        for words in ('brick house', '1951-04-18', 'April 18, 1951', '1951-04-19',
                      'April 19, 1951', 'April 20, 1951', 'April 21, 1951', 'May 2, 1971',
                      JUNIOR, GROUP):
            with self.subTest(words=words):
                self.assertEqual(self.pages_with(words), [])
        self.assertNotIn('18 APR 1951', self.gedcom_text())

    def test_an_unknown_spouse_holds_nothing_back(self) -> None:
        self.assertTrue(self.pages_with('Thomas wed again in Granton'))

    def test_the_date_of_a_record_of_his_birth_is_a_year(self) -> None:
        conn = self.index_db()
        builder = self.builder(conn)
        self.assertIn(BIRTH, builder._hidden_births)

    def test_the_calendar_leaves_his_day_out(self) -> None:
        builder = self.builder(self.index_db())
        event = {'type': 'birth', 'people': [], 'claims': [BIRTH]}
        self.assertFalse(builder._calendar_event_is_shown(event))
        self.assertTrue(builder._calendar_event_is_shown({**event, 'claims': [LINKED]}))

    def test_the_quick_build_knows_the_record_touches_all_of_that_name(self) -> None:
        builder = self.builder(self.index_db())
        people = site_changes.record_reach(builder)['sources'][LETTER][0]
        self.assertEqual(people, sorted([TWIN, OLDER, DEAD_CALVIN]))
        self.assertIn(LETTER, site_changes._records_of(builder, {TWIN}))

    def test_his_birth_is_on_no_page(self) -> None:
        for words in ('1951-04-17', 'April 17, 1951', 'Apr 17, 1951', '17 April 1951', BIRTH,
                      'Calvin George born'):
            with self.subTest(words=words):
                self.assertEqual(self.pages_with(words), [])

    def test_a_household_with_him_is_kept_without_its_wording(self) -> None:
        self.assertTrue(self.pages_with('1883'))
        self.assertEqual(self.pages_with('at the mill house'), [])

    def test_the_record_keeps_its_page_and_lists_neither_plain_name(self) -> None:
        page = (self.out / 'sources' / f'{REGISTER}.html').read_text(encoding='utf-8')
        self.assertIn('Thomas boarded in Granton', page)
        self.assertNotIn(NAME, page)
        self.assertNotIn('Zebulon', page)

    def test_a_record_that_names_only_him_has_no_page(self) -> None:
        self.assertFalse((self.out / 'sources' / f'{LETTER}.html').exists())
        self.assertEqual(self.pages_with('Letter from the mill'), [])

    def test_a_death_that_gives_him_no_part_stays_out_of_gedcom(self) -> None:
        self.assertNotIn('3 JUN 1952', self.gedcom_text())

    def test_wikitree_and_the_printed_reports_ask_the_same(self) -> None:
        conn = self.index_db()
        rules = wikitree.export_privacy(conn, self.root)
        reader = views._ReportPrivacy(conn, self.root)
        for cid, kind, wanted in ((BIRTH, 'birth', CLAIM_WITHHELD),
                                  (CENSUS, 'residence', CLAIM_UNWORDED),
                                  (PLAIN, 'residence', CLAIM_SHOWN)):
            with self.subTest(claim=cid):
                self.assertEqual(wikitree._claim_verdict(conn, rules, cid, kind), wanted)
                self.assertEqual(reader.claim_shown(cid), wanted == CLAIM_SHOWN)
        self.assertFalse(reader.source_info(LETTER)[1])


class NeitherIsLivingTests(_Archive):
    living = 'false'

    def test_nothing_is_held_back(self) -> None:
        self.assertIn(f'sources/{REGISTER}.html', self.pages_with('Calvin George born'))
        self.assertIn(f'sources/{REGISTER}.html', self.pages_with('at the mill house'))
        self.assertIn(f'sources/{REGISTER}.html', self.pages_with('Zebulon Penrose'))
        self.assertTrue((self.out / 'sources' / f'{LETTER}.html').exists())
        self.assertIn('3 JUN 1952', self.gedcom_text())

    def test_the_quick_build_takes_it_down_when_one_turns_out_to_be_living(self) -> None:
        old = (self.root / TWIN_FILE).read_text(encoding='utf-8')
        self.addCleanup(self.write, TWIN_FILE, old)
        self.write(TWIN_FILE, old.replace('living: false', 'living: true'))
        _run(index.update_index, self.root, load_fha_yaml(self.root), changed=True)
        res = _run(site.run_site, self.root, self.out, changed=True)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertEqual(self.pages_with('Calvin George born'), [])
        self.assertEqual(self.pages_with('Letter from the mill'), [])


class OneOfThemAskedToBeLeftOutTests(_Archive):
    """A packet stays in the family, so only a restricted relative counts."""
    living = 'false'
    extra = 'restricted: by-request\n'
    build_site = False

    def test_a_packet_copies_neither_his_facts_nor_his_name(self) -> None:
        out = self.root / 'out'
        res = _run(packet.run_packet, self.root, THOMAS, out_dir=out, no_photos=True)
        self.assertEqual(res['status'], 'ok', res['messages'])
        copy = next(res['packet_dir'].rglob(f'register_{REGISTER}.md')).read_text(encoding='utf-8')
        self.assertIn('Thomas boarded in Granton', copy)
        self.assertNotIn(NAME, copy)
        self.assertNotIn('Calvin George born', copy)
        self.assertNotIn('mill house', copy)

    def test_the_dead_one_a_claim_links_is_not_taken_for_him(self) -> None:
        left = packet._LeftOut(
            anonymize=lambda s: s.replace(f'[[{NAME}]]', '[Restricted Person]'),
            alias_map={}, names={DEAD_CALVIN: NAME})
        claim = {'id': LINKED, 'type': 'birth', 'value': 'Born at the mill',
                 'persons': [f'[[{DEAD_CALVIN}|{NAME}]]'], 'roles': {'child': NAME}}
        self.assertEqual(packet._left_out_claim(claim, left), ('keep', None))
        # His part is given by his number, so the name is his son's.
        claim['roles'] = {'child': NAME, 'parent': DEAD_CALVIN}
        self.assertEqual(packet._left_out_claim(claim, left), ('withhold', None))
        claim['roles'] = {'child': [NAME, NAME]}
        self.assertEqual(packet._left_out_claim(claim, left), ('withhold', None))
        # Two dead men of the name are linked: whose part it is, nobody can tell.
        left.names[OLDER] = NAME
        claim['persons'].append(OLDER)
        claim['roles'] = {'child': NAME}
        self.assertEqual(packet._left_out_claim(claim, left), ('withhold', None))

    def test_a_plain_name_loses_the_wording_as_a_link_does(self) -> None:
        name = 'Zebulon Yak'
        left = packet._LeftOut(
            anonymize=lambda s: s.replace(f'[[{name}]]', '[Restricted Person]').replace(
                TWIN, '[Restricted Person]'),
            alias_map={name.lower(): TWIN}, names={TWIN: name, THOMAS: 'Thomas Hartley'})
        claim = {'id': CENSUS, 'type': 'residence', 'value': 'Both at the mill',
                 'persons': [THOMAS, name], 'roles': {'head': THOMAS, 'household_member': name}}
        how, new = packet._left_out_claim(claim, left)
        self.assertEqual(how, 'unword')
        self.assertEqual((new['persons'], new['roles']), ([THOMAS], {'head': THOMAS}))
        claim['roles'] = {'head': THOMAS, 'household_member': [name, 'Cal Moore']}
        how, new = packet._left_out_claim(claim, left)
        self.assertEqual((how, new['roles']),
                         ('unword', {'head': THOMAS, 'household_member': ['Cal Moore']}))

    def test_a_loose_entry_among_the_claims_keeps_the_record_home(self) -> None:
        rel = f'sources/other/register_{REGISTER}.md'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / rel
            path.parent.mkdir(parents=True)
            path.write_text((self.root / rel).read_text(encoding='utf-8').replace(
                '```yaml\n', '```yaml\n- Zebra\n', 1), encoding='utf-8')
            plan, _left = packet._source_copy_plan(self.index_db(), Path(tmp), [REGISTER],
                                                   include_restricted=False, include_dna=False)
        self.assertEqual(plan[REGISTER], 'unsafe')

    def test_a_shared_copy_withholds_the_whole_claim(self) -> None:
        conn = self.index_db()
        self.assertEqual(indexed_claim_verdict(
            conn, CENSUS, 'residence', withheld=lambda _p: False,
            restricted=lambda p: p == TWIN), CLAIM_WITHHELD)


class APrivateNameInAListTests(_Archive):
    """His own page never shows a private birth name, however it is written."""
    living = 'false'
    extra = ('name_at_birth:\n  - {value: Zebulon Yak, restricted: true}\n'
             'married_name: [Cal Moore, C. G. Moore]\n')

    def test_it_is_on_no_page(self) -> None:
        self.assertEqual(self.pages_with('Zebulon Yak'), [])
        page = (self.out / 'persons' / f'{TWIN}.html').read_text(encoding='utf-8')
        self.assertIn('later Cal Moore', page)
        self.assertIn('later C. G. Moore', page)


class NoNameAtAllTests(_Archive):
    """`people: 1912`, or a note about a pass that an assistant wrote into the
    wrong list, is somebody's slip. Lint names it, and it hides no record."""
    build_site = False

    def test_it_holds_nothing_back(self) -> None:
        self.write(f'sources/letter/letter_{LETTER}.md', _SOURCE.format(
            id=LETTER, title='Letter from the mill', kind='letter',
            people='  - 1912\n  - date: 2026-12-03\n    by: assistant\n    task: extracted claims\n',
            claims=_CLAIM.format(id='c-2wq8r5t7a5', type='birth', value='A birth',
                                 persons='1912', roles='{}', date='1951-04-17')))
        _run(index.update_index, self.root, load_fha_yaml(self.root), changed=True)
        conn = self.index_db()
        self.assertEqual(open_name_people(conn, source_id=LETTER), [])
        self.assertEqual(indexed_claim_verdict(
            conn, 'c-2wq8r5t7a5', 'birth', withheld=lambda _p: True,
            restricted=lambda _p: True), CLAIM_SHOWN)
        self.assertNotIn('c-2wq8r5t7a5', self.builder(conn)._hidden_births)


if __name__ == '__main__':
    unittest.main()
