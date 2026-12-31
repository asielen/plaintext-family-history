"""Tests for `fha person split --as NAME --apply`: the split carried out.

The owner has read the plan and said yes. What he gets has to be that plan and
nothing else, in every file or in none, and `fha undo` has to take the whole of
it back. `ApplyCase.split` therefore reads the plan first, carries it out, and
holds every file of the archive against what the plan said. The archive is the
one of `test_person_split_plan`.
"""

import contextlib
import difflib
import importlib.util
import io
import json
import re
import shutil
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import fha  # noqa: E402
import lint  # noqa: E402
import person_split  # noqa: E402
from _lib import (  # noqa: E402
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    apply_private_fence,
    claims_in_text,
    export_privacy,
    fha_launcher,
    link_field_refs,
    parse_frontmatter_strict,
    read_household,
    shell_quote,
)
from test_person_split_plan import (  # noqa: E402
    BIRTH, CALEB, CENSUS, CERT, CHILD, DEATH, DNA, ETHEL, FILES, HOME, JR_WORK, KIT, MARGARET, MEMBER, NOTICE, REJECTED,
    ROSTER, THOMAS, THOMAS_JR, WED, WORK, PlanCase, claim, source, tree)

# Python has a module of its own named `site`, so this one is read by its file.
_spec = importlib.util.spec_from_file_location('fha_site_split', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_split'] = site
_spec.loader.exec_module(site)

FATHER = 'people/stubs/hartley__thomas_p-aaaaaaaaaa.md'
WIFE = 'people/stubs/cole__margaret_p-dddddddddd.md'
CENSUS_FILE = 'sources/census/1880-census_s-aaaaaaaaaa.md'
NOTICE_FILE = 'sources/newspaper/1871-notice_s-bbbbbbbbbb.md'
CERT_FILE = 'sources/vital/1915-death_s-cccccccccc.md'
DNA_FILE = 'sources/dna/kit_s-dddddddddd.md'
EVENT_FILE = 'events/wedding_e-aaaaaaaaaa.md'
NOT_SAME = 'notes/cooccur_dismissed.json'


def names(claims, cid):
    """Who one fact names, in its people and in their parts."""
    found = next(c for c in claims if c['id'] == cid)
    return set(link_field_refs(found['persons'])) | {
        ref for value in (found.get('roles') or {}).values() for ref in link_field_refs(value)}


class ApplyCase(PlanCase):
    def text(self, rel):
        return (self.root / rel).read_bytes().decode('utf-8')

    def meta(self, rel):
        return parse_frontmatter_strict(self.text(rel))

    def apply(self, code=None, pid=THOMAS, **asked):
        asked.setdefault('reason', 'Two men of one name')
        if 'to' not in asked:
            asked.setdefault('as_name', 'Thomas Hartley Jr')
        result = person_split.run_split(self.root, pid, apply=True, **asked)
        if code is not None:
            self.assertEqual(result.exit_code, code, self.said(result))
        return result

    def refused(self, *words, **asked):
        """Nothing is written, and the message has these words."""
        before = tree(self.root)
        result = self.apply(EXIT_FAILURE, **asked)
        self.assertFalse(result.ok)
        self.assertEqual(tree(self.root), before, 'something was written')
        self.assertEqual(result.changed, [])
        for word in words:
            self.assertIn(word, self.said(result))
        return result

    def split(self, code=None, **asked):
        """The plan, then the split, then each file held against the plan."""
        plan = self.plan(**asked)
        self.assertTrue(plan.ok, self.said(plan))
        before = tree(self.root)
        done = self.apply(plan.exit_code if code is None else code, **asked)
        self.new = done['second']['id']
        self.new_file, = [rel for rel in tree(self.root) if f'{self.new}.md' in rel]
        self.holds(plan.data, before, tree(self.root))
        return done

    def holds(self, plan, before, after):
        first, new, moves = plan['person']['id'], self.new, plan['moves']
        pins = (plan['names'] or {}).get('pin', [])
        said = {x['path'] for x in (*moves['records'], *moves['events'], *pins)}
        said |= {t['path'] for t in moves['ties'] if t['path'] and '<new id>' not in t['path']
                 and re.search('would (list|no longer)', t['text'])}
        said |= {FATHER if first == THOMAS else next(rel for rel in before if f'{first}.md' in rel)}
        said |= set() if plan['not_same_person']['already'] else {NOT_SAME}
        aside = {f['id']: f['twin']['claim'] for f in moves['facts'] if f.get('twin', {}).get('result') == 'superseded'}
        self.assertEqual({rel for rel in after if after[rel] != before.get(rel) and after[rel] is not None},
                         said | {self.new_file}, 'the files the plan named are the ones that changed')
        self.assertEqual(set(before) - set(after), set())
        gone = {f['id'] for f in moves['facts']}
        for rel in before:
            if rel.startswith('sources/') and rel.endswith('.md'):
                old, now = (claims_in_text(t[rel].decode()) for t in (before, after))
                self.assertEqual([c['id'] for c in old], [c['id'] for c in now])
                for c in old:
                    was, is_ = names(old, c['id']), names(now, c['id'])
                    if c['id'] in gone:
                        self.assertEqual(is_, {new if p == first else p for p in was})
                        kept = next(x for x in now if x['id'] == c['id'])
                        self.assertEqual(kept['status'], 'superseded' if c['id'] in aside else c['status'])
                        self.assertIn(aside.get(c['id'], c.get('notes') or ''), kept.get('notes') or '')
                    elif rel not in {p['path'] for p in pins}:
                        self.assertEqual(is_, was)
        for item in (*moves['records'], *moves['events']):
            meta = self.meta(item['path'])
            keys = [k for k in ('people', 'subjects', 'speakers', 'tested_person') if k in meta]
            listed = {ref for k in keys for ref in link_field_refs(meta[k])}
            self.assertIn(new, listed)
            old = parse_frontmatter_strict(before[item['path']].decode())
            was = {ref for k in keys for ref in link_field_refs(old.get(k))}
            self.assertEqual(first in listed, not item['follows'] and bool(was & {first, 'Thomas Hartley'}))
        # Of the lines he had, only those with the first person in them, or the tie of a moved fact, are changed.
        for rel, was in before.items():
            if was is None or rel == NOT_SAME or after[rel] == was:
                continue
            taken = [ln[2:] for ln in difflib.ndiff(was.decode().splitlines(True), after[rel].decode().splitlines(True))
                     if ln.startswith('- ')]
            for line in taken:
                self.assertTrue(first in line or 'Thomas' in line or line == 'people: []\n' or rel.startswith('people/') and re.match(
                    r'\s+(- to:|type|claims|- "\[\[c-)|relationships:', line)
                    or rel == self.new_file and line.startswith('living:') and moves['living']
                    # A note of his on a fact put aside can run over two lines.
                    or aside and re.match(r'\s+(status|notes|reviewed|reviewed_by):|    # in cash|    (He|She) ', line)
                    or 'Research Notes' not in was.decode() and not line.strip(), (rel, line))

    def page(self, **asked):
        return person_split.render(self.plan(**asked).data)

    def command(self, *words, code=None):
        """`fha …` as typed, through the program that keeps the undo."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                got = fha.main([*words, '--root', str(self.root)])
            except SystemExit as stop:
                got = stop.code
        if code is not None:
            self.assertEqual(got or 0, code, out.getvalue())
        return out.getvalue()

    def records(self):
        """What is his: everything but what the tools keep for themselves."""
        return {rel: was for rel, was in tree(self.root).items() if not rel.startswith('.cache')}


class TestItIsThePlanCarriedOut(ApplyCase):
    def test_a_record_that_is_all_his_sons(self):
        self.split(sources=[CENSUS])
        meta = self.meta(CENSUS_FILE)
        self.assertEqual(link_field_refs(meta['people']), [self.new, MARGARET])
        self.assertEqual(link_field_refs(meta['named_as'][0]['person']), [self.new])
        self.assertEqual(meta['named_as'][0]['as_written'], 'Tommy Hartley')
        household, _ = read_household(self.text(CENSUS_FILE))
        self.assertEqual(household['rows'][0]['refs'], [self.new])
        self.assertEqual(household['rows'][0]['answers'], ['Hartley, Thomas'])

    def test_a_record_with_facts_of_both(self):
        self.split(claims=[BIRTH])
        meta = self.meta(CENSUS_FILE)
        self.assertEqual(link_field_refs(meta['people']), [THOMAS, MARGARET, self.new])
        self.assertIn(f'  - "[[{self.new}|Thomas Hartley Jr]]"\n', self.text(CENSUS_FILE))
        self.assertEqual(link_field_refs(meta['named_as'][0]['person']), [THOMAS])

    def test_every_status_goes_with_its_record(self):
        self.split(sources=[ROSTER])
        claims = claims_in_text(self.text('sources/other/roster_s-eeeeeeeeee.md'))
        self.assertEqual((names(claims, MEMBER), names(claims, REJECTED)), ({self.new}, {self.new}))

    def test_a_wedding_takes_its_tie_and_its_event_along(self):
        self.split(claims=[WED, WORK])
        meta = self.meta(EVENT_FILE)
        self.assertEqual(link_field_refs(meta['subjects']), [self.new, MARGARET])
        self.assertEqual(link_field_refs(meta['people']), [self.new, MARGARET])
        tie, = self.meta(self.new_file)['relationships']
        self.assertEqual((link_field_refs(tie['to']), tie['type']), ([MARGARET], 'spouse'))
        self.assertIn(f'[[{self.new}|Thomas Hartley Jr]]', self.text(WIFE))
        self.assertNotIn(THOMAS, self.text(WIFE))
        self.assertNotIn(MARGARET, self.text(FATHER))

    def test_an_event_with_facts_of_both(self):
        self.split(claims=[WED])
        meta = self.meta(EVENT_FILE)
        self.assertEqual(link_field_refs(meta['subjects']), [THOMAS, MARGARET])
        self.assertEqual(link_field_refs(meta['people']), [THOMAS, MARGARET, self.new])

    def test_a_death_marks_the_new_record(self):
        self.split(claims=[DEATH])
        self.assertIs(self.meta(self.new_file)['living'], False)

    def test_nobody_is_said_to_have_died_without_a_record_of_it(self):
        self.split(claims=[BIRTH])
        self.assertEqual(self.meta(self.new_file)['living'], 'unknown')
        self.index()
        page = self.page(claims=[HOME])
        self.assertIn('would say `living: unknown`', page)
        self.assertIn('fha person set-living <new id> false', page)
        self.assertNotIn('living: unknown', self.page(claims=[DEATH]))

    def test_a_dna_kit_named_whole(self):
        self.split(sources=[DNA])
        self.assertEqual(link_field_refs(self.meta(DNA_FILE)['tested_person']), [self.new])

    def test_a_dna_kit_of_which_one_match_goes(self):
        self.split(claims=[KIT])
        self.assertEqual(link_field_refs(self.meta(DNA_FILE)['tested_person']), [THOMAS])

    def test_everything_at_once(self):
        self.split(sources=[CENSUS, NOTICE, CERT, DNA, ROSTER])

    def test_two_people_of_exactly_one_name(self):
        done = self.split(claims=[WED, WORK], as_name='Thomas Hartley')
        self.assertIn(f'[[{self.new}|Thomas Hartley]]', self.text(WIFE))
        self.assertNotIn('the new', ''.join(self.text(rel) for rel in tree(self.root) if rel.endswith('.md')))
        self.assertEqual(done['person']['id'], THOMAS)

    def test_quotes_and_speakers(self):
        self.write('sources/other/talk_s-ffffffffff.md', source(
            's-ffffffffff', 'A talk', [THOMAS, MARGARET], [claim('c-c000000000', 'note', 'He talked', [THOMAS])], 'other',
            extra=f'speakers: [{THOMAS}, "[[{MARGARET}]]"]   # both of them\nquotes:\n'
                  f'  - speaker: "[[{THOMAS}|Thomas Hartley]]"\n    text: We had bees.\n'
                  f'  - speaker: "[[{MARGARET}]]"\n    text: Two hives.\n'))
        self.index()
        self.split(sources=['s-ffffffffff'])
        text = self.text('sources/other/talk_s-ffffffffff.md')
        self.assertIn(f'speakers: [{self.new}, "[[{MARGARET}]]"]   # both of them\n', text)
        self.assertIn(f'- speaker: "[[{self.new}|Thomas Hartley Jr]]"\n    text: We had bees.', text)

    def test_every_way_to_write_a_list_of_people(self):
        for n, (written, joined) in enumerate((
                (f'people: [{THOMAS}]\n', f'people: [{THOMAS}, "[[NEW|Thomas Hartley Jr]]"]\n'),
                (f'people: "[[{THOMAS}]]"   # him\n', f'people: ["[[{THOMAS}]]", "[[NEW|Thomas Hartley Jr]]"]   # him\n'),
                (f'people: [[{THOMAS}]]\n', f'people: ["[[{THOMAS}]]", "[[NEW|Thomas Hartley Jr]]"]\n'),
                (f'people:\n- {THOMAS}\n', f'people:\n- {THOMAS}\n- "[[NEW|Thomas Hartley Jr]]"\n'),
                ('people: []\n', 'people:\n  - "[[NEW|Thomas Hartley Jr]]"\n'),
                ('', 'people:\n  - "[[NEW|Thomas Hartley Jr]]"\n'))):
            with self.subTest(written):
                sid, one, two = f's-ffffffff{n:02}', f'c-c0000000{n:02}', f'c-d0000000{n:02}'
                rel = f'sources/other/x_{sid}.md'
                text = source(sid, 'A paper', [], [claim(one, 'note', 'One', [THOMAS]),
                                                  claim(two, 'note', 'Two', [THOMAS])], 'other')
                self.write(rel, text.replace('people:\n', written))
                self.index()
                self.split(claims=[one])
                self.assertIn(joined.replace('NEW', self.new), self.text(rel))


class TestWhatIsWrittenBesides(ApplyCase):
    def section(self, rel):
        return self.text(rel).split('## Research Notes\n')[1].split('\n## ')[0]

    def test_both_records_say_so_and_only_at_home(self):
        self.split(claims=[BIRTH, WORK], reason='The 1880 boy\n is the son')
        for rel, other in (FATHER, self.new), (self.new_file, THOMAS):
            note = self.section(rel)
            for words in (f'[[{other}|', BIRTH, WORK, 'The 1880 boy is the son', '20'):
                self.assertIn(words, note)
            self.assertNotIn(BIRTH, apply_private_fence(self.text(rel), drop=True))
            self.assertNotIn('is the son', apply_private_fence(self.text(rel), drop=True))

    def test_the_note_comes_after_what_he_wrote(self):
        self.change(FATHER, '\n## Biography\n', '\n## Research Notes\nWas he ever in Ohio?\n\n## Biography\n')
        self.split(claims=[BIRTH])
        self.assertTrue(self.section(FATHER).startswith('Was he ever in Ohio?\n\n<!-- private -->\n'))
        self.assertIn('He kept the books for the railroad', self.text(FATHER))

    def test_a_reason_that_would_open_the_note_is_mistyped(self):
        for reason in ('two men --> look', '<!-- /private --> two'):
            for how in (self.plan, self.apply):
                with self.subTest(reason=reason, how=how.__name__):
                    how(EXIT_ERRORS, claims=[BIRTH], reason=reason)

    def test_they_are_not_offered_as_one_person_again(self):
        self.write(NOT_SAME, '{"pairs": [["p-cccccccccc", "p-dddddddddd"]], "mine": 1}\n')
        self.split(claims=[BIRTH])
        kept = json.loads(self.text(NOT_SAME))
        self.assertEqual((kept['pairs'], kept['mine']), ([['p-cccccccccc', 'p-dddddddddd']], 1))
        self.assertEqual(set(kept['not_same_person'][0]['persons']), {THOMAS, self.new})

    def test_a_list_of_decisions_that_does_not_read_is_left_alone(self):
        self.write(NOT_SAME, '{"pairs": [')
        self.index()
        self.refused('cooccur_dismissed.json', claims=[BIRTH])

    def test_a_name_that_would_mean_two_people_gets_the_id_it_means_now(self):
        self.change(WIFE, f'"[[{THOMAS}|Thomas Hartley]]"', '"[[Thomas Hartley]]"')
        self.change(DNA_FILE, f'persons: ["[[{THOMAS}]]"]', 'persons: [Thomas Hartley]')
        self.change(CENSUS_FILE, f'  - "[[{THOMAS}]]"\n', '  - "[[Thomas Hartley]]"\n')
        self.split(claims=[BIRTH], as_name='Thomas Hartley')
        self.assertIn(f'  - to: "[[{THOMAS}|Thomas Hartley]]"\n', self.text(WIFE))
        self.assertIn(f'persons: ["[[{THOMAS}|Thomas Hartley]]"]', self.text(DNA_FILE))
        self.assertIn(f'  - "[[{THOMAS}|Thomas Hartley]]"\n', self.text(CENSUS_FILE))

    def test_the_author_of_a_story_named_with_no_id(self):
        story = 'notes/narratives/west.md'
        for author in ('"[[Thomas Hartley]]"', '[[Thomas Hartley]]', '"[[Thomas Hartley|Tom]]"', 'Thomas Hartley',
                       '"[[Thomas Hartley]] and his wife"'):
            with self.subTest(author):
                self.setUp()
                self.write(story, f'---\ntitle: West\nauthor: {author}\n---\n\nWe went.\n')
                self.index()
                names = self.plan(claims=[BIRTH], as_name='Thomas Hartley')['names'] or {}
                pins = [p['path'] for p in names.get('pin', ())]
                self.split(claims=[BIRTH], as_name='Thomas Hartley')
                self.assertEqual(f'[[{THOMAS}|' in self.text(story), story in pins)
                if author.strip('"').startswith('[['):
                    self.assertIn(story, pins)

    def test_a_name_on_a_record_that_goes_becomes_the_second_persons(self):
        self.change(CENSUS_FILE, f'  - "[[{THOMAS}]]"\n', '  - "[[Thomas Hartley]]"\n')
        self.split(sources=[CENSUS], as_name='Thomas Hartley')
        self.assertIn(f'  - "[[{self.new}|Thomas Hartley]]"\n', self.text(CENSUS_FILE))

    def test_a_pinned_name_in_a_record_whose_ties_change_too(self):
        self.change(WIFE, 'relationships:\n', 'relationships:\n  - to: "[[Thomas Hartley]]"\n    type: friend\n')
        self.split(claims=[WED, WORK], as_name='Thomas Hartley')
        self.assertIn(f'  - to: "[[{THOMAS}|Thomas Hartley]]"\n    type: friend\n', self.text(WIFE))
        self.assertIn(self.new, self.text(WIFE))


class TestWhatHeWroteStaysAsItWas(ApplyCase):
    def test_line_endings(self):
        """A record saved by Notepad, and one that two programs have been at."""
        for rel in (CENSUS_FILE, FATHER, WIFE, EVENT_FILE, NOTICE_FILE):
            (self.root / rel).write_bytes(FILES[rel].encode().replace(b'\n', b'\r\n'))
        mixed = FILES[DNA_FILE].encode().replace(b'title: DNA kit\n', b'title: DNA kit\r\n').rstrip(b'\n')
        (self.root / DNA_FILE).write_bytes(mixed)
        self.index()
        self.split(claims=[BIRTH, WED, WORK, KIT])
        for rel in (CENSUS_FILE, FATHER, WIFE, EVENT_FILE, NOTICE_FILE):
            data = (self.root / rel).read_bytes()
            self.assertEqual(data.count(b'\n'), data.count(b'\r\n'), rel)
        kit = (self.root / DNA_FILE).read_bytes()
        self.assertEqual((kit.count(b'\r\n'), kit.endswith(b'```')), (1, True))

    def test_a_comment_beside_a_name(self):
        self.change(CENSUS_FILE, f'  - "[[{THOMAS}]]"\n', f'  - "[[{THOMAS}]]"   # the elder?\n')
        self.split(sources=[CENSUS])
        self.assertIn('# the elder?', self.text(CENSUS_FILE))

    def test_words_he_put_on_a_link_stay(self):
        self.change(CENSUS_FILE, f'  - "[[{THOMAS}]]"\n', f'  - "[[{THOMAS}|Grandpa Tom]]"\n')
        self.split(sources=[CENSUS])
        self.assertIn(f'  - "[[{self.new}|Grandpa Tom]]"\n', self.text(CENSUS_FILE))

    def test_links_by_file_name(self):
        self.write('fha.yaml', FILES['fha.yaml'] + 'links: obsidian\n')
        for rel in (CENSUS_FILE, NOTICE_FILE):
            self.write(rel, FILES[rel].replace(f'  - "[[{THOMAS}]]"', f'  - "[[hartley__thomas_{THOMAS}|Thomas Hartley]]"'))
        self.index()
        self.split(claims=[WED, WORK, BIRTH])
        stem = Path(self.new_file).stem
        for rel in (CENSUS_FILE, NOTICE_FILE, WIFE, FATHER):
            self.assertIn(f'[[{stem}|Thomas Hartley Jr]]', self.text(rel), rel)
        for rel in tree(self.root):
            if rel.endswith('.md'):
                self.assertNotIn(f'hartley__thomas_{self.new}', self.text(rel))


class TestAllOfItOrNothing(ApplyCase):
    asked = {'claims': [BIRTH, WED, WORK, DEATH]}

    def test_a_write_that_fails_part_way(self):
        write = person_split.write_text_exact_atomic
        for n in range(1, 9):
            left = [n]

            def failing(path, text):
                left[0] -= 1
                if left[0] == 0:
                    raise PermissionError(13, 'The file is in use', str(path))
                write(path, text)
            with self.subTest(n), mock.patch.object(person_split, 'write_text_exact_atomic', failing):
                self.refused('put back', **self.asked)

    def test_ctrl_c_part_way(self):
        write, before = person_split.write_text_exact_atomic, tree(self.root)
        done = []

        def stopped(path, text):
            write(path, text)
            done.append(path)
            if len(done) == 4:
                raise KeyboardInterrupt
        with mock.patch.object(person_split, 'write_text_exact_atomic', stopped), self.assertRaises(KeyboardInterrupt), \
                contextlib.redirect_stderr(io.StringIO()):
            self.apply(**self.asked)
        self.assertEqual(tree(self.root), before)

    def test_a_record_he_saves_in_the_meantime(self):
        """In another program, after the split was worked out."""
        work_out = person_split._Writing.files

        def and_he_saves(writing):
            files = work_out(writing)
            self.write(CENSUS_FILE, self.text(CENSUS_FILE) + '\nMy own line.\n')
            return files
        with mock.patch.object(person_split._Writing, 'files', and_he_saves):
            result = self.apply(EXIT_FAILURE, **self.asked)
        self.assertIn('1880-census', self.said(result))
        self.assertTrue(self.text(CENSUS_FILE).endswith('My own line.\n'))
        self.write(CENSUS_FILE, FILES[CENSUS_FILE])
        self.assertEqual([rel for rel in FILES if self.text(rel) != FILES[rel]], [])

    def test_a_list_the_tools_cannot_change_is_refused_by_the_plan_too(self):
        self.change(CENSUS_FILE, f'people:\n  - "[[{THOMAS}]]"\n  - "[[{MARGARET}]]"\n',
                    f'people: [\n  "[[{THOMAS}]]",\n  "[[{MARGARET}]]"]\n')
        self.refused('1880-census', 'people', claims=[BIRTH])
        self.plan(EXIT_FAILURE, claims=[BIRTH])
        self.refused('1880-census', 'people', sources=[CENSUS])

    def test_the_same_split_again(self):
        for asked in ({'claims': [BIRTH]}, {'sources': [CENSUS]}):
            with self.subTest(asked):
                self.split(as_name='Thomas Hartley', **asked)
                self.index()
                before = tree(self.root)
                again = self.apply(EXIT_FAILURE, as_name='Thomas Hartley', **asked)
                self.assertEqual(tree(self.root), before)
                self.assertIn(THOMAS, self.said(again))
                if 'claims' in asked:
                    self.assertIn(self.new, self.said(again))


class TestPhotosWithTheSplit(ApplyCase):
    """`--photos --apply` makes the split and says which photos to look at. The
    marks in them are his to change, with the commands it prints."""

    def setUp(self):
        super().setUp()
        self.write('photos/a.jpg', 'the picture')
        import photoindex
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'photos.sqlite')) as conn:
            conn.executescript(photoindex._DDL)
            conn.execute('INSERT INTO photos(path, source_id) VALUES (?,?)', ('photos/a.jpg', CENSUS))
            conn.execute('INSERT INTO photo_keywords VALUES (?,?)', ('photos/a.jpg', THOMAS))
            conn.execute("INSERT INTO photo_people VALUES (?,?,'pid-keyword')", ('photos/a.jpg', THOMAS))
            conn.commit()

    def test_the_split_is_the_one_without_photos(self):
        for to in {}, {'to': THOMAS_JR}:
            with self.subTest(to):
                self.setUp()
                kept = [self.root / 'photos/a.jpg', self.root / '.cache/photos.sqlite']
                before = [p.read_bytes() for p in kept]
                done = self.split(sources=[CENSUS], photos=True, **to)
                self.assertEqual([p.read_bytes() for p in kept], before)
                said = person_split.render(done.data)
                # The split changes records, and the two commands refuse a photo list older than those.
                name, fha = shell_quote('photos/a.jpg'), fha_launcher()
                at = [said.index(f' {fha} photoindex{rest}\n') for rest in (
                    '', f' untag-person {name} {THOMAS}', f' tag-person {self.new} --paths {name}')]
                self.assertEqual(at, sorted(at))
                self.assertIn('Until you run them, such a photo still shows under Thomas Hartley', said)

    def test_one_undo(self):
        before = self.records()
        self.command('person', 'split', THOMAS, '--to', THOMAS_JR, '--sources', CENSUS, '--reason', 'x',
                     '--photos', '--apply', code=EXIT_WARNINGS)
        self.assertNotEqual(self.records(), before)
        self.command('undo', '--yes', code=0)
        self.assertEqual(self.records(), before)


class TestTheCommandCarriesItOut(ApplyCase):
    def split_by_command(self, *more, code=EXIT_WARNINGS):
        return self.command('person', 'split', THOMAS, '--as', 'Thomas Hartley', '--claims', f'{WED},{WORK},{BIRTH}',
                            '--reason', 'Two men', '--apply', *more, code=code)

    def test_undo_takes_it_back_in_one_step(self):
        before = self.records()
        said = self.split_by_command()
        self.assertIn('To undo', said)
        self.assertNotEqual(self.records(), before)
        self.command('undo', '--yes', code=0)
        self.assertEqual(self.records(), before)

    def test_the_index_follows_with_no_rebuild(self):
        import index
        with mock.patch.object(index, 'build_index', side_effect=AssertionError('a full rebuild')):
            said = self.split_by_command()
        self.assertNotIn('run `fha index`', said.lower())
        # The next one is planned from it at once.
        self.plan(EXIT_WARNINGS, claims=[HOME])

    def test_what_he_reads_when_it_is_done(self):
        said = self.split_by_command()
        new, = set(re.findall(r'p-[0-9a-z]{10}', said)) - {THOMAS, MARGARET, ETHEL, 'p-cccccccccc', 'p-ffffffffff'}
        self.assertIn('3 facts in 2 records moved', said)
        self.assertIn(f'fha views refresh --around {THOMAS} {new}', said)
        self.assertNotRegex(said, r'<new id>|\bwould\b|only the plan')
        self.assertIn('WHAT STAYS', said)

    def test_the_lines_it_points_at_are_the_ones_there_now(self):
        done = self.apply(claims=[WED, WORK, BIRTH])
        for note in done['stays']['notes']:
            entry = self.text(note['path']).splitlines()[note['line'] - 1:][:3]      # a search is shown by its question
            self.assertIn(note['text'].split()[0].strip('".:'), ' '.join(entry))

    def test_json(self):
        said = self.split_by_command('--json')
        data = json.loads(said[said.index('{'):said.rindex('}') + 1])['data']
        self.assertEqual(data['status'], 'done')
        self.assertIn(NOT_SAME, data['written'])

    def test_a_refusal_says_why_and_leaves_no_undo(self):
        said = self.command('person', 'split', THOMAS, '--to', THOMAS_JR, '--claims', JR_WORK, '--reason', 'x', '--apply',
                            code=EXIT_FAILURE)
        self.assertNotIn('To undo', said)

    def test_lint_finds_nothing_the_plan_did_not_say(self):
        def found():
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                lint._standalone_main(['--root', str(self.root)])
            return {(m[1], m[0]) for m in re.finditer(r'\b([EW]\d{3})\b.*', out.getvalue())}
        codes = {code for code, _line in found()}
        self.split(claims=[WED, WORK], as_name='Tom Hartley')
        self.index()
        self.assertEqual({(c, line) for c, line in found() if c not in codes}, set())
        # That two people have one name is the one thing it adds, and the plan says so too.
        self.assertIn('Both have the same name', person_split.render(self.plan(claims=[BIRTH], as_name='Thomas Hartley').data))
        self.split(claims=[BIRTH], as_name='Thomas Hartley')
        self.index()
        self.assertEqual({c for c, _line in found()} - codes, {'W112'})


PARENTAGE = 'c-c000000000'
CALEB_FILE = 'people/stubs/hartley__caleb_p-cccccccccc.md'
ETHEL_FILE = 'people/stubs/hartley__ethel_p-eeeeeeeeee.md'
FAMILY_FILE = 'sources/other/family_s-ffffffffff.md'
SON_OF_CALEB = f'  subtype: biological\n  roles: {{child: {THOMAS}, parent: {CALEB}}}\n'


class TestSomebodyKeptOutOfWhatIsShared(ApplyCase):
    def shared(self):
        """The words of every page of the site he shares, and who `fha export` leaves out."""
        out = self.root / '.cache' / 'site'
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            site.run_site(self.root, out, linked=False)
        pages = '\n'.join(p.read_text('utf-8', 'replace') for p in out.rglob('*')
                          if p.suffix in ('.html', '.js', '.json', '.xml', '.txt'))
        shutil.rmtree(out)
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn:
            return pages, export_privacy(conn, self.root).restricted_persons

    def split_the_dead(self):
        done = self.split(claims=[DEATH, CHILD, WORK], as_name='Zebulon Quill')
        self.assertIn('living: false', self.text(self.new_file))
        self.index()
        return done

    def test_nothing_of_either_becomes_public(self):
        for mark, written in (('by-request', 'by-request'), ('true', 'true'), ("'asked: by letter'", None),
                              ('[a, b]', 'true')):
            with self.subTest(mark):
                self.setUp()
                self.change(FATHER, 'living: false\n', f'living: false\nrestricted: {mark}\n')
                done = self.split_the_dead()
                old, now = self.meta(FATHER)['restricted'], self.meta(self.new_file)['restricted']
                self.assertEqual(now, old if written != 'true' else True)
                self.assertEqual(done['moves']['restricted'], written or 'asked: by letter')
                pages, left_out = self.shared()
                self.assertLessEqual({THOMAS, self.new}, left_out)
                for word in 'Zebulon', 'Quill', self.new, 'Thomas Hartley died':
                    self.assertNotIn(word, pages)

    def test_the_same_split_of_somebody_who_is_shared(self):
        """What the test above looks for is there when nobody is kept out."""
        done = self.split_the_dead()
        self.assertIsNone(done['moves']['restricted'])
        self.assertNotIn('restricted', self.meta(self.new_file))
        self.assertIn('Zebulon', self.shared()[0])
        self.assertNotIn('kept out', person_split.render(done.data))

    def test_a_record_merged_into_theirs_that_was_kept_out(self):
        self.write('people/stubs/MERGED-INTO-p-aaaaaaaaaa__hartley__tom_p-gggggggggg.md', (
            f'---\nid: p-gggggggggg\nname: Tom\nliving: false\nrestricted: by-request\nstatus: merged\n'
            f'merged_into: {THOMAS}\ntier: stub\n---\n'))
        self.index()
        self.split_the_dead()
        self.assertLessEqual({THOMAS, self.new}, self.shared()[1])

    def test_the_stronger_of_two_marks_is_the_one_it_gets(self):
        """`by-request` is never lifted by an option, and `true` can be."""
        for own, merged, gets in (('true', 'by-request', 'by-request'), ('by-request', 'true', 'by-request'),
                                  ('dna', 'by-request', 'by-request'), ('true', 'family', 'family')):
            with self.subTest(own=own, merged=merged):
                self.setUp()
                self.write('people/stubs/MERGED-INTO-p-aaaaaaaaaa__hartley__tom_p-gggggggggg.md', (
                    f'---\nid: p-gggggggggg\nname: Tom\nliving: false\nrestricted: {merged}\nstatus: merged\n'
                    f'merged_into: {THOMAS}\ntier: stub\n---\n'))
                self.change(FATHER, 'living: false\n', f'living: false\nrestricted: {own}\n')
                self.split(claims=[WORK], as_name='Tom Hartley')
                self.assertEqual(self.meta(self.new_file)['restricted'], gets)

    def test_what_he_reads(self):
        self.change(FATHER, 'living: false\n', 'living: false\nrestricted: true\n')
        plan = person_split.render(self.plan(claims=[WORK], as_name='Tom Hartley').data)
        self.assertIn('Thomas Hartley is kept out of everything you share (`restricted: true`), so the new record '
                      'would get the same line, and Tom Hartley is kept out too.', plan)
        self.assertIn('fha person restrict <new id> --off', plan)
        done = person_split.render(self.split(claims=[WORK], as_name='Tom Hartley').data)
        self.assertIn('so the new record has the same line', done)
        self.assertIn(f'fha person restrict {self.new} --off', done)
        self.command('person', 'restrict', self.new, '--off', code=0)
        # No command takes off a word he put there, so none is named.
        self.change(FATHER, 'restricted: true\n', 'restricted: by-request\n')
        plan = person_split.render(self.plan(claims=[BIRTH], as_name='Tim Hartley').data)
        self.assertIn('open the new record afterwards and take that line out', plan)
        self.assertNotIn('--off', plan)


class TestTheLinesHeKeepsAtTheTopOfAPage(ApplyCase):
    files = {FAMILY_FILE: source('s-ffffffffff', 'Family notes', [THOMAS, CALEB], [
        claim(PARENTAGE, 'relationship', 'Thomas is a child of Caleb', [THOMAS, CALEB], extra=SON_OF_CALEB)], 'other')}

    def setUp(self):
        super().setUp()
        for rel, lines in {
                FATHER: f'**Born:** 1840 [[{CENSUS}]] **Died:** 1915 [[{CERT}]]\n**Married:** 1871 [[{MARGARET}|Margaret]] '
                        f'[[{WED}]]\n**Parents:** [[{CALEB}|Caleb]] [[s-ffffffffff]]\n**Children:** [[{ETHEL}|Ethel]]\n',
                CALEB_FILE: f'**Children:** [[{THOMAS}|Thomas]]\n', ETHEL_FILE: f'**Parents:** [[{THOMAS}|Thomas]]\n'}.items():
            text = self.text(rel).replace('tier: stub', 'tier: curated')
            head, title, rest = text.partition('Hartley\n\n' if rel == FATHER else '\n# ')
            self.write(rel, f'{head}{title}{lines}\n{rest}' if rel == FATHER else f'{text}\n{lines}')
        self.index()

    def reported(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            lint._standalone_main(['--root', str(self.root)])
        return {(m[2].replace('\\', '/'), m[3]) for m in
                re.finditer(r'\b(E013|W104) (\S+?\.md): Summary \*\*(\w+):', out.getvalue())}

    def test_every_line_lint_will_report_is_listed_before_and_after(self):
        for claims in ([PARENTAGE], [CHILD], [WED], [DEATH, CHILD], [BIRTH], [WORK],
                       [PARENTAGE, CHILD, WED, DEATH, BIRTH]):
            with self.subTest(claims):
                self.setUp()
                before = self.reported()
                plan = self.plan(claims=claims, as_name='Tom Hartley')
                done = self.split(claims=claims, as_name='Tom Hartley')
                self.index()
                new = self.reported() - before
                for data in plan, done:
                    listed = data['stays']['summary_lines']
                    self.assertEqual({(x['path'], x['text'].split(':')[0]) for x in listed}, new)
                    self.assertTrue(all(x['lint'] for x in listed))
                self.assertEqual(bool(new), claims != [WORK])
                for x in done['stays']['summary_lines']:
                    self.assertIn(f'**{x["text"].split(":")[0]}:**', self.text(x['path']).splitlines()[x['line'] - 1])

    def test_they_stand_apart_from_the_rest_he_wrote(self):
        data = self.plan(EXIT_WARNINGS, claims=[PARENTAGE, WED], as_name='Tom Hartley').data
        said = person_split.render(data)
        self.assertIn('Lines you keep at the top of a page that would no longer be right. They are yours, so the split '
                      'leaves them as they are, and `fha lint` reports them until you change them:', said)
        self.assertIn('Children: lists Thomas Hartley', said)
        self.assertIn('Married: cites Marriage notice, 1871 [s-bbbbbbbbbb]', said)
        self.assertFalse({(n['path'], n['line']) for n in data['stays']['notes']}
                         & {(x['path'], x['line']) for x in data['stays']['summary_lines']})

    def test_a_page_lint_does_not_check_is_said_to_be_one(self):
        self.change(CALEB_FILE, 'tier: curated', 'tier: stub')
        data = self.plan(claims=[PARENTAGE], as_name='Tom Hartley').data
        self.assertEqual([x['lint'] for x in data['stays']['summary_lines'] if x['path'] == CALEB_FILE], [False])
        self.assertIn('`fha lint` does not report these:', person_split.render(data))

    def test_the_folders_named_after_a_child_who_changes(self):
        """A parent's folder names the first person; theirs names their child."""
        for old, folder in (CALEB_FILE, '080 Caleb Hartley [Thomas]'), (FATHER, '040 Thomas Hartley [Ethel]'):
            text = self.text(old)
            (self.root / old).unlink()
            self.write(f'people/{folder}/{old.rsplit("/", 1)[1]}', text)
        self.index()

        def said(claims, name='Edwin Hartley'):
            return ' '.join(x['text'] for x in self.plan(claims=claims, as_name=name)['look_first'] if x['about'] == 'folder')
        self.assertIn('080 Caleb Hartley [Thomas]', said([PARENTAGE]))
        self.assertNotIn('040', said([PARENTAGE]))
        both = said([PARENTAGE, CHILD])
        self.assertTrue('040 Thomas' in both and '080 Caleb' in both, both)
        self.assertEqual(said([WORK]), '')
        self.assertEqual(said([PARENTAGE], 'Thomas Hartley'), '', 'the name in the folder is still right')
        done = self.apply(claims=[PARENTAGE, CHILD], as_name='Edwin Hartley')
        self.assertIn('fha views brackets --fix', person_split.render(done.data))
        self.index()
        self.command('views', 'brackets', '--fix', '--yes')
        self.assertTrue((self.root / 'people/080 Caleb Hartley [Edwin]').is_dir())
        self.assertTrue((self.root / 'people/040 Thomas Hartley').is_dir())


if __name__ == '__main__':
    unittest.main()
