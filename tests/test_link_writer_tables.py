"""
test_link_writer_tables.py: a whole-archive link run reads the sources once
(#658).

On an archive of 7,400 sources, `fha normalize-links` in Obsidian link mode
walked all of sources/ again for every record file that linked a claim, and a
read-only run took about 20 minutes; the link writer also parsed every
source's frontmatter to find the few aliases a source merge leaves. Covered
here:

  * `ClaimTable` answers exactly what `locate_claim_records` answers, for
    every claim in the example archive and for the awkward cases (a claim id
    in prose only, a claim held twice, an id that is not a claim's), and
    stays right after the run writes a source;
  * `fha normalize-links` with the table gives byte-for-byte the preview and
    the written files it gave before, on the example archive and on a copy
    with merged people and sources, and it walks sources/ once;
  * the merged-record table is the one the full parse built, and only the
    sources whose frontmatter names another source are parsed;
  * a source or person merge, a rename and `fha lint --fix-ids` look up every
    claim link they meet in one pass over sources/, with the same preview and
    files as one pass per link, and make no pass when no claim is linked.

Temp copies throughout; the example archive itself is never written.
"""

import contextlib
import io
import re
import shutil
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import confirm  # noqa: E402
import lint  # noqa: E402
import normalize_links  # noqa: E402
import person  # noqa: E402
import source  # noqa: E402
from _lib import (  # noqa: E402
    ClaimTable,
    LinkWriter,
    id_type_of,
    is_template_file,
    load_fha_yaml,
    locate_claim_records,
    normalize_id,
    parse_filename,
    read_record,
    scan_person_merge_survivors,
)

TOM = 'p-de957bcda1'
CENSUS = 's-4f5f215e60'
CENSUS_STEM = '1880-census-fairview-hartley-household_s-4f5f215e60'
CLAIM = 'c-2e6b1f9c45'                      # held by thomas-hartley-parentage
PARENTAGE = 'sources/proofs/thomas-hartley-parentage_s-3p8v6n0d5t.md'


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


def _copy_example(dest: Path) -> Path:
    shutil.copytree(ROOT / 'example-archive', dest,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    return dest


def _set_obsidian(root: Path) -> None:
    path = root / 'fha.yaml'
    text = re.sub(r'(?m)^links:.*\n', '', path.read_text(encoding='utf-8'))
    path.write_text(text + '\nlinks: obsidian\n', encoding='utf-8')


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)).replace('\\', '/'): p.read_bytes()
            for p in sorted(root.rglob('*')) if p.is_file()}


def _all_claim_ids(root: Path) -> list[str]:
    ids = set()
    for path in (root / 'sources').rglob('*.md'):
        for claim in read_record(path)['claims']:
            if isinstance(claim, dict) and claim.get('id'):
                ids.add(normalize_id(str(claim['id'])))
    return sorted(ids)


def _merged_fixture(root: Path) -> Path:
    """The example archive in Obsidian mode, with a merged person, a merged
    source in the census's aliases (once in capitals), a source that only
    mentions a claim in its notes, a claim held by two sources, a source
    whose body names other sources, and a note linking all of them."""
    _copy_example(root)
    _set_obsidian(root)
    (root / 'people/stubs/MERGED-INTO-hartley__tom_dup_p-zzzzzzzzz2.md').write_text(
        '---\nid: p-zzzzzzzzz2\naliases: [p-zzzzzzzzz2]\nname: Tom Dup\nstatus: merged\n'
        f'merged_into: {TOM}\nliving: false\ntier: stub\n---\n\n# Tom Dup\n',
        encoding='utf-8')
    census = root / f'sources/census/{CENSUS_STEM}.md'
    text = census.read_text(encoding='utf-8')
    census.write_text(text.replace(f'aliases: [{CENSUS}',
                                   f'aliases: [{CENSUS}, s-zzzzzzzzz3, S-ZZZZZZZZZ4', 1),
                      encoding='utf-8')
    # Sorts before every real source: names the claim in prose, holds none.
    (root / 'sources/aaa').mkdir()
    (root / 'sources/aaa/mentions-only_s-zzzzzzzzz5.md').write_text(
        '---\nid: s-zzzzzzzzz5\naliases: [s-zzzzzzzzz5]\ntitle: Mentions only\n---\n\n'
        f'# Mentions only\n\nCompare {CLAIM} and [[{CENSUS}]] and [[s-3p8v6n0d5t]].\n\n'
        '## Claims\n\n```yaml\n[]\n```\n', encoding='utf-8')
    # Sorts after the parentage proof and holds the same claim id again:
    # the earlier file keeps it.
    (root / 'sources/zzz').mkdir()
    (root / 'sources/zzz/second-copy_s-zzzzzzzzz6.md').write_text(
        '---\nid: s-zzzzzzzzz6\naliases: [s-zzzzzzzzz6]\ntitle: Second copy\n---\n\n'
        '# Second copy\n\n## Claims\n\n```yaml\n'
        f'- id: {CLAIM.upper()}\n  type: note\n  value: copied\n  status: suggested\n'
        '- id: c-zzzzzzzzz7\n  type: note\n  value: only here\n  status: suggested\n'
        '```\n', encoding='utf-8')
    ids = _all_claim_ids(root)
    links = ' '.join(f'[[{c}]]' for c in ids)
    (root / 'notes' / 'merged.md').write_text(
        '# Merged\n\nSee [[p-zzzzzzzzz2]], [[p-zzzzzzzzz2|Tommy]], [[s-zzzzzzzzz3]], '
        f'[[s-zzzzzzzzz4]] and [[c-zzzzzzzzz8]].\n\n{links}\n', encoding='utf-8')
    (root / 'notes' / 'second.md').write_text(
        f'# Second\n\n[[{CLAIM}]] and [[c-zzzzzzzzz7]].\n', encoding='utf-8')
    return root


def _old_scan_survivors(root: Path, own: set[str]) -> dict[str, str]:
    """`LinkWriter._scan_survivors` as it was before #658: every source and
    every person profile parsed."""
    pointers: dict[str, str] = {}
    known: set[str] = set()
    for p in (root / 'people').rglob('*.md'):
        parsed = parse_filename(p)
        if parsed is None or parsed['id_type'] != 'P' or parsed['kind'] != 'profile':
            continue
        pid = normalize_id(parsed['id_str'])
        known.add(pid)
        meta = _lib._person_frontmatter_all(p) or {}
        target = _lib.merge_pointer(meta.get('status'), meta.get('merged_into'))
        if target:
            pointers[pid] = target
    survivors = dict(_lib.merge_survivor_map(pointers, known))
    for path in sorted(_lib.walk_files(root / 'sources', suffix='.md')):
        parsed = parse_filename(path)
        if not parsed or parsed.get('id_type') != 'S' or is_template_file(path):
            continue
        try:
            aliases = read_record(path)['meta'].get('aliases') or []
        except Exception:  # noqa: BLE001
            continue
        for alias in aliases if isinstance(aliases, list) else [aliases]:
            aid = normalize_id(str(alias))
            if id_type_of(aid) == 'S' and aid != parsed['id_str'] and aid not in own:
                survivors.setdefault(aid, parsed['id_str'])
    return survivors


@contextlib.contextmanager
def _walk_per_lookup():
    """The link writer as it was before #658: no kept table, so each new
    batch of claim links walks sources/ again."""
    with mock.patch.object(LinkWriter, 'keep_claim_table', lambda self: None):
        yield


class ClaimTableTests(unittest.TestCase):

    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix='fha-658t-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.root = _merged_fixture(tmp / 'a')

    def _ids(self) -> list[str]:
        return _all_claim_ids(self.root) + [
            'c-zzzzzzzzz8',                 # no source holds it
            's-4f5f215e60', 'p-de957bcda1',  # not claim ids
            'C-2E6B1F9C45 ',                # as a reader might pass one in
        ]

    def test_every_answer_is_the_walks_answer(self):
        table = ClaimTable(self.root)
        ids = self._ids()
        self.assertEqual(table.find(ids), locate_claim_records(self.root, ids))
        for cid in ids:
            self.assertEqual(table.find([cid]), locate_claim_records(self.root, [cid]), cid)
        hit = table.find([CLAIM])[CLAIM]
        self.assertEqual(hit[0], self.root / PARENTAGE)

    def test_a_written_source_is_read_again(self):
        table = ClaimTable(self.root)
        ids = self._ids()
        table.find(ids)
        parentage = self.root / PARENTAGE
        text = parentage.read_text(encoding='utf-8')
        parentage.write_text(text.replace(CLAIM, 'c-zzzzzzzzz9'), encoding='utf-8')
        new = self.root / 'sources/zzz/new-holder_s-zzzzzzzzza.md'
        new.write_text('---\nid: s-zzzzzzzzza\n---\n\n## Claims\n\n```yaml\n'
                       '- id: c-zzzzzzzzz8\n  type: note\n  value: new\n```\n',
                       encoding='utf-8')
        table.refresh(parentage)
        table.refresh(Path(str(new).replace('\\', '/')))   # spelled another way
        ids += ['c-zzzzzzzzz9']
        self.assertEqual(table.find(ids), locate_claim_records(self.root, ids))
        self.assertEqual(table.find([CLAIM])[CLAIM][0].name, 'second-copy_s-zzzzzzzzz6.md')

    def test_a_long_list_of_claims_gets_the_answers_of_single_lookups(self):
        # A long list is matched by reading the ids off each file; the answer
        # must be the one asking for each id alone gives, for an id only the
        # prose names, one held twice, one nobody holds, and one whose text
        # begins inside another run of id characters.
        (self.root / 'sources/zzz/run-on_s-zzzzzzzzzb.md').write_text(
            '---\nid: s-zzzzzzzzzb\n---\n\n## Claims\n\n```yaml\n'
            '- id: "c-123456789c-abcdefghjk"\n  value: not a claim id\n'
            '- id: c-abcdefghjk\n  type: note\n  value: held\n```\n', encoding='utf-8')
        padding = [f'c-{n:010d}' for n in range(_lib._CLAIM_SCAN_MANY)]
        ids = _all_claim_ids(self.root) + ['c-zzzzzzzzz8', 'c-123456789c']
        ids = [i for i in ids if _lib._CLAIM_ID_BYTES_RE.fullmatch(i.encode())]
        self.assertIn('c-abcdefghjk', ids)
        alone = {}
        for cid in ids:
            alone.update(locate_claim_records(self.root, [cid]))
        self.assertEqual(locate_claim_records(self.root, ids + padding), alone)
        # One id of another shape in the list, and every answer still stands.
        self.assertEqual(locate_claim_records(self.root, ids + padding + ['c-odd']), alone)

    def test_a_written_source_saved_as_upper_case_md_is_read_again(self):
        # A source a Windows tool saved as `.MD`: once normalize-links writes
        # it, its claims must still be found, or later links to them are
        # silently left untidied though the preview promised to tidy them.
        upper = self.root / 'sources/zzz/upper_s-zzzzzzzzyb.MD'
        upper.parent.mkdir(parents=True, exist_ok=True)
        upper.write_text('---\nid: s-zzzzzzzzyb\n---\n\n## Claims\n\n```yaml\n'
                         '- id: c-zzzzzzzzy1\n  type: note\n  value: upper\n```\n',
                         encoding='utf-8')
        table = ClaimTable(self.root)
        if not table.find(['c-zzzzzzzzy1']):
            self.skipTest('this filesystem does not match *.md to .MD')
        table.refresh(upper)
        self.assertIn('c-zzzzzzzzy1', table.find(['c-zzzzzzzzy1']))


class NormalizeLinksSameOutputTests(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='fha-658n-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _check(self, make):
        new = make(self.tmp / 'new')
        old = make(self.tmp / 'old')
        cfg = load_fha_yaml(new)
        preview = _quiet(normalize_links.run_normalize_links, new, cfg, obsidian=True)
        with _walk_per_lookup():
            before = _quiet(normalize_links.run_normalize_links, old, cfg, obsidian=True)
        self.assertGreater(preview.data['files_changed'], 20)
        self.assertEqual(preview.data['diffs'], before.data['diffs'])
        self.assertEqual([(m.level, m.text) for m in preview.messages],
                         [(m.level, m.text) for m in before.messages])
        _quiet(normalize_links.run_normalize_links, new, cfg, write=True, obsidian=True)
        with _walk_per_lookup():
            _quiet(normalize_links.run_normalize_links, old, cfg, write=True, obsidian=True)
        self.assertEqual(_tree(new), _tree(old))
        return new

    def test_example_archive(self):
        self._check(_copy_example)

    def test_merged_people_and_sources(self):
        root = self._check(_merged_fixture)
        note = (root / 'notes/merged.md').read_text(encoding='utf-8')
        self.assertIn(f'[[{CENSUS_STEM}|{CENSUS}]], [[{CENSUS_STEM}|{CENSUS}]]', note)
        self.assertIn('[[thomas-hartley-parentage_s-3p8v6n0d5t#Claims|c-2e6b1f9c45]]', note)
        second = (root / 'notes/second.md').read_text(encoding='utf-8')
        self.assertIn('[[second-copy_s-zzzzzzzzz6#Claims|c-zzzzzzzzz7]]', second)

    def test_sources_are_walked_once(self):
        root = _merged_fixture(self.tmp / 'a')
        walks, lookups = [], []
        real_paths, real_locate = _lib._claim_scan_paths, _lib.locate_claim_records
        with mock.patch.object(_lib, '_claim_scan_paths',
                               lambda d: walks.append(d) or real_paths(d)), \
                mock.patch.object(_lib, 'locate_claim_records',
                                  lambda *a: lookups.append(a) or real_locate(*a)):
            for write in (False, True):
                walks.clear()
                _quiet(normalize_links.run_normalize_links, root, load_fha_yaml(root),
                       write=write)
                self.assertEqual(len(walks), 1, f'write={write}')
                self.assertEqual(lookups, [])
        # The rewritten claim links still name their sources' files.
        self.assertIn('[[second-copy_s-zzzzzzzzz6#Claims|c-zzzzzzzzz7]]',
                      (root / 'notes/second.md').read_text(encoding='utf-8'))


@contextlib.contextmanager
def _counting_passes():
    """The number of times sources/ is walked for claims, as a one-item list."""
    passes = [0]
    real = _lib._claim_scan_paths

    def counting(sources_dir):
        passes[0] += 1
        return real(sources_dir)

    with mock.patch.object(_lib, '_claim_scan_paths', counting):
        yield passes


class OnePassPerRenameTests(unittest.TestCase):
    """Merging two records in an archive kept in Obsidian took many minutes on
    7,500 sources, because each file with claim links not seen yet had every
    source read again. Each verb now asks for all of them at once."""

    # (name, passes allowed, the verb). A person merge asks twice: once for
    # the lines it writes itself, once for the links across the archive. A
    # person rename changes no claim link, so it asks for none.
    VERBS = [
        ('source merge', 1, lambda root, dry: source.run_source_merge(
            root, load_fha_yaml(root), 's-fa1234567b', 's-fb2345678c', dry_run=dry)),
        ('person rename', 0, lambda root, dry: person.run_rename(
            root, TOM, 'Thomas E. Hartley', dry_run=dry)),
        ('confirm merge', 2, lambda root, dry: confirm.run_confirm_merge(
            root, person_merged='p-fa7541e871', into=TOM, reason='one person', dry_run=dry)),
        ('lint --fix-ids', 1, lambda root, dry: lint.run_lint(
            root, load_fha_yaml(root), fix_ids=True, dry_run=dry)),
    ]

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='fha-onepass-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = _merged_fixture(self.tmp / 'base')
        (self.base / 'sources/other/grandmas-album.md').write_text(
            '---\ntitle: Grandma album\nsource_type: other\n---\n\n# Grandma album\n\n'
            '## Notes\n\nPhotos from the farm.\n', encoding='utf-8')
        with (self.base / 'notes/second.md').open('a', encoding='utf-8') as fh:
            fh.write('\nSee [[grandmas-album|her album]].\n')

    def _run(self, verb, dry, *, one_by_one=False):
        """(passes, messages, files) of one run on a fresh copy."""
        root = self.tmp / 'run'
        shutil.copytree(self.base, root)
        # `one_by_one` gives the lookups as they were: one per link line.
        lookup = (mock.patch.object(LinkWriter, 'find_claim_links', lambda self, texts: None)
                  if one_by_one else contextlib.nullcontext())
        try:
            with mock.patch.object(lint, 'mint_ids', lambda *a, **k: ['s-h7tsyf48ny']), \
                    lookup, _counting_passes() as passes:
                result = _quiet(verb, root, dry)
            said = [(m.level, m.text) for m in result.messages]
            return passes[0], (said, result.data.get('progress')), _tree(root)
        finally:
            shutil.rmtree(root)

    def test_each_verb_reads_the_sources_once_for_all_its_claim_links(self):
        for name, allowed, verb in self.VERBS:
            for dry in (True, False):
                with self.subTest(name, dry_run=dry):
                    passes, _said, _files = self._run(verb, dry)
                    self.assertLessEqual(passes, allowed)
                    if allowed:
                        self.assertGreater(passes, 0, 'the fixture links claims')

    def test_the_preview_and_the_files_are_those_of_one_lookup_per_link(self):
        for name, allowed, verb in self.VERBS:
            for dry in (True, False):
                with self.subTest(name, dry_run=dry):
                    _n, said, files = self._run(verb, dry)
                    old_n, old_said, old_files = self._run(verb, dry, one_by_one=True)
                    if allowed:
                        self.assertGreater(old_n, allowed)
                    self.assertEqual(said, old_said)
                    self.assertEqual(files, old_files)

    def test_no_pass_when_no_link_names_a_claim(self):
        for path in _lib.link_record_files(self.base):
            text = path.read_text(encoding='utf-8')
            path.write_text(re.sub(r'(?i)\[\[[^\]]*\bc-[0-9a-z]{10}[^\]]*\]\]', '', text),
                            encoding='utf-8')
        root = self.base
        links = _lib.rename_link_writer(root, load_fha_yaml(root), [TOM],
                                        stems={TOM: 'hartley__thomas_e_p-de957bcda1'})
        with _counting_passes() as passes:
            edits = _lib.plan_rename_links(root, links)
        self.assertTrue(edits)
        self.assertEqual(passes[0], 0)


class SurvivorTableTests(unittest.TestCase):

    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix='fha-658s-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.root = _merged_fixture(tmp / 'a')

    def _survivors(self) -> tuple[dict, dict]:
        links = LinkWriter(self.root, 'obsidian')
        links.stem_of(TOM)
        return links._scan_survivors(), _old_scan_survivors(self.root, set(links._stems))

    def test_the_table_is_the_full_parses(self):
        new, old = self._survivors()
        self.assertEqual(new, old)
        self.assertEqual(new['s-zzzzzzzzz3'], CENSUS)
        self.assertEqual(new['s-zzzzzzzzz4'], CENSUS)
        self.assertEqual(new['p-zzzzzzzzz2'], TOM)

    def test_the_example_archive_has_no_merged_records(self):
        root = _copy_example(self.root.parent / 'plain')
        links = LinkWriter(root, 'obsidian')
        links.stem_of(TOM)
        self.assertEqual(links._scan_survivors(), _old_scan_survivors(root, set(links._stems)))

    def test_only_a_source_naming_another_is_parsed(self):
        parsed = []
        real = _lib.read_record

        def counting(path, *a, **k):
            parsed.append(Path(path).name)
            return real(path, *a, **k)

        links = LinkWriter(self.root, 'obsidian')
        links.stem_of(TOM)
        with mock.patch.object(_lib, 'read_record', counting):
            links._scan_survivors()
        self.assertIn(f'{CENSUS_STEM}.md', parsed)
        self.assertNotIn('mentions-only_s-zzzzzzzzz5.md', parsed)   # body only
        self.assertNotIn('second-copy_s-zzzzzzzzz6.md', parsed)     # its own ID only
        self.assertLess(len(parsed), 4)

    def test_person_scan_matches_and_opens_each_person_once(self):
        merged = scan_person_merge_survivors(self.root)
        self.assertEqual(merged, {'p-zzzzzzzzz2': TOM})
        (self.root / '.cache').mkdir(exist_ok=True)
        for path in (self.root / 'people').rglob('*.md'):
            os.utime(path, (1e9, 1e9))      # long settled, so it is kept
        scan_person_merge_survivors(self.root)
        read = []
        real = _lib._frontmatter_text
        with mock.patch.object(_lib, '_frontmatter_text',
                               lambda p: read.append(p.name) or real(p)):
            self.assertEqual(scan_person_merge_survivors(self.root), merged)
        self.assertEqual(read, [])


if __name__ == '__main__':
    unittest.main()
