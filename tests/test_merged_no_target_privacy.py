"""
test_merged_no_target_privacy.py - a relative who asked to be left out stays
out of every export even when their record is a merge left half done (#575).

A person record that says `status: merged` but has no `merged_into:` (edited
by hand, or a merge that stopped part way; lint W140 names it) moves none of
its claims: the index keeps them under the record's own id (SPEC §9). If that
record also says `restricted: by-request`, the request must still hold. The
family site reads every person record and keeps the relative home; the packet,
GEDCOM and printed reports read `_lib.export_privacy`, which must agree.

Expected answers come from SPEC §21 (restricted people are left out of shared
output) and SPEC §19 (a recording with a restricted speaker stays home), not
from the code. Real records are written and indexed with `fha index` into a
temp archive.
"""

import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import gedcom                  # noqa: E402
import index as index_mod      # noqa: E402
import packet                  # noqa: E402
import views                   # noqa: E402
from _lib import export_privacy, load_fha_yaml   # noqa: E402

WALTER = 'p-1111111111'    # deceased: the packet's subject, the sheet's husband
ANN = 'p-2222222222'       # deceased: Walter's wife
RUTH = 'p-3333333333'      # deceased daughter, restricted: by-request, half-merged
THOMAS = 'p-4444444444'    # a survivor, for the finished-merge case
DUP = 'p-5555555555'       # a finished tombstone merged into Thomas, restricted

SID = 's-aaaaaaaaaa'
REL = 's-bbbbbbbbbb'
DEATH = 's-cccccccccc'
SESSION = 'hartley-1998-05-02'
RECORDING = f'{SESSION}_{SID}.m4a'
SECRET = 'Born at the Larkspur Home'


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


class _Base(unittest.TestCase):
    """Walter and Ann with their daughter Ruth, whose record says `status:
    merged` with no `merged_into:` and `restricted: by-request`."""

    ruth_merge = 'status: merged\n'

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        self.root.mkdir()
        _write(self.root / 'fha.yaml', 'roots:\n  documents: documents\n')
        self.person(WALTER, 'Walter Hartley', 'M')
        self.person(ANN, 'Ann Price', 'F')
        self.person(RUTH, 'Ruth Hartley', 'F',
                    extra=f'restricted: by-request\n{self.ruth_merge}')
        # One family record: Ruth is Walter and Ann's daughter, and her birth.
        _write(self.root / 'sources' / 'vital-record' / f'family_{REL}.md',
               f'---\nid: {REL}\ntitle: Hartley family Bible\nsource_type: vital-record\n'
               'citation: "Hartley family Bible."\n---\n\n## Claims\n```yaml\n'
               f'- id: c-bbbbbbbb01\n  type: marriage\n  value: "married"\n'
               f'  persons: [{WALTER}, {ANN}]\n  roles: {{spouse: [{WALTER}, {ANN}]}}\n'
               '  date: 1920-05-02\n  status: accepted\n  confidence: high\n'
               '  reviewed: 2026-01-01\n'
               f'- id: c-bbbbbbbb02\n  type: relationship\n  subtype: biological\n'
               f'  value: "daughter"\n  persons: [{RUTH}, {WALTER}, {ANN}]\n'
               f'  roles: {{child: {RUTH}, parent: [{WALTER}, {ANN}]}}\n'
               '  status: accepted\n  confidence: high\n  reviewed: 2026-01-01\n'
               f'- id: c-bbbbbbbb03\n  type: birth\n  value: "{SECRET}"\n'
               f'  persons: [{RUTH}]\n  roles: {{child: {RUTH}}}\n'
               '  date: 1925-03-02\n  status: accepted\n  confidence: high\n'
               '  reviewed: 2026-01-01\n```\n')
        # Walter's death certificate, on which Ruth was the informant: a
        # record that names her is left out of shared output (SPEC §21).
        _write(self.root / 'sources' / 'vital-record' / f'death_{DEATH}.md',
               f'---\nid: {DEATH}\ntitle: Walter Hartley death certificate\n'
               'source_type: vital-record\ncitation: "Certificate 441."\n---\n\n'
               '## Claims\n```yaml\n'
               f'- id: c-cccccccc01\n  type: death\n  value: "died"\n'
               f'  persons: [{WALTER}, {RUTH}]\n  roles: {{deceased: {WALTER}, informant: {RUTH}}}\n'
               '  date: 1961-08-09\n  status: accepted\n  confidence: high\n'
               '  reviewed: 2026-01-01\n```\n')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def person(self, pid, name, sex, *, extra=''):
        _write(self.root / 'people' / f'{name.split()[-1].lower()}__{name.split()[0].lower()}_{pid}.md',
               f'---\nid: {pid}\nname: {name}\nsex: {sex}\nliving: false\ntier: curated\n'
               f'{extra}---\n# {name}\n')

    def reindex(self) -> None:
        quiet = io.StringIO()
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            index_mod.build_index(self.root, load_fha_yaml(self.root))

    def privacy(self):
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        conn.row_factory = sqlite3.Row
        try:
            return export_privacy(conn, self.root)
        finally:
            conn.close()


class HalfMergedRestrictedTests(_Base):

    def test_the_shared_reader_counts_her_as_restricted(self):
        self.reindex()
        self.assertIn(RUTH, self.privacy().restricted_persons)

    def test_a_packet_keeps_home_a_recording_she_speaks_on(self):
        rec = self.root / 'documents' / 'interviews' / SESSION / RECORDING
        rec.parent.mkdir(parents=True, exist_ok=True)
        rec.write_bytes(b'RECORDING BYTES')
        _write(self.root / 'sources' / 'interview' / f'interview_{SID}.md',
               f'---\nid: {SID}\ntitle: Interview about Walter Hartley, 1998\n'
               'source_type: interview\ncitation: "Interview, 1998."\n'
               f'speakers: [{WALTER}, {RUTH}]\npeople:\n  - "{WALTER}"\n'
               'rights:\n  recording_ok: true\n'
               f'files:\n  - file: documents/interviews/{SESSION}/{RECORDING}\n---\n\n'
               '## Claims\n```yaml\n- id: c-aaaaaaaa01\n  type: residence\n'
               f'  value: "lived on the farm"\n  persons: [{WALTER}]\n'
               '  status: accepted\n  confidence: low\n  anchor: "00:14:32"\n```\n')
        self.reindex()
        out = Path(self._tmp.name) / 'packets'
        quiet = io.StringIO()
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            res = packet.run_packet(self.root, WALTER, out, no_photos=True,
                                    include_restricted=True)
        self.assertIn(res['status'], ('ok', 'warning'), res['messages'])
        files = Path(res['packet_dir']) / 'files'
        shipped = sorted(p.name for p in files.iterdir()) if files.is_dir() else []
        self.assertNotIn(RECORDING, shipped)
        self.assertIn('kept in the archive',
                      (Path(res['packet_dir']) / 'README.txt').read_text(encoding='utf-8'))

    def test_gedcom_leaves_her_out(self):
        self.reindex()
        quiet = io.StringIO()
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            res = gedcom.run_gedcom(self.root, WALTER, mode='connected', include_living=True)
        text = res['text'] or ''
        self.assertIn('Walter', text)
        self.assertNotIn('Ruth', text)
        self.assertNotIn('1925', text)
        # The death record she informed on stays home too.
        self.assertNotIn('1961', text)

    def test_the_family_sheet_leaves_her_out(self):
        self.reindex()
        quiet = io.StringIO()
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            result = views.run_family_sheet(self.root, WALTER, None, 'md')
        text = Path(result.changed[0]).read_text(encoding='utf-8')
        self.assertIn('Walter Hartley', text)
        self.assertNotIn('Ruth', text)
        self.assertNotIn(SECRET, text)
        self.assertNotIn('1961', text)


class FinishedMergeUnchangedTests(_Base):
    """A finished merge still works as before: a restricted tombstone keeps
    its survivor out, and an unrestricted survivor with no restricted
    tombstone is not swept up."""

    ruth_merge = ''

    def test_a_restricted_tombstone_still_restricts_its_survivor(self):
        self.person(THOMAS, 'Thomas Hartley', 'M')
        self.person(DUP, 'Thos Hartley', 'M',
                    extra=f'restricted: by-request\nstatus: merged\nmerged_into: {THOMAS}\n')
        self.reindex()
        restricted = self.privacy().restricted_persons
        self.assertIn(DUP, restricted)
        self.assertIn(THOMAS, restricted)
        self.assertIn(RUTH, restricted)
        self.assertNotIn(WALTER, restricted)

    def test_an_unrestricted_tombstone_restricts_no_one(self):
        self.person(THOMAS, 'Thomas Hartley', 'M')
        self.person(DUP, 'Thos Hartley', 'M',
                    extra=f'status: merged\nmerged_into: {THOMAS}\n')
        self.reindex()
        restricted = self.privacy().restricted_persons
        self.assertNotIn(DUP, restricted)
        self.assertNotIn(THOMAS, restricted)


if __name__ == '__main__':
    unittest.main()
