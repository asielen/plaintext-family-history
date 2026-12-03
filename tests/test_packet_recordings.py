"""
test_packet_recordings.py - a packet for a relative carries a family
recording only when it would play in public output (SPEC §19, Recordings;
TOOLING §12, issue #527).

A voice cannot be redacted the way a name can. When the keeper makes a
packet about Walter for a cousin, an interview in which a living aunt talks
about him (her own voice, and the phone's location tags in the file) must
stay home: the packet names it in its README as kept in the archive and
copies the rest of the source. A recording that would play on the shared
site (the owner said yes, everyone heard on it or named by its source has
died and is not restricted) still goes.

Expected answers come from SPEC §19, not from the code. Real records are
written and indexed with `fha index` into a temp archive.
"""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod   # noqa: E402
import media                # noqa: E402
import packet               # noqa: E402
import _lib                 # noqa: E402
from _lib import load_fha_yaml   # noqa: E402

GRANDPA = 'p-1111111111'    # deceased: the man the packet is about
ASKER = 'p-2222222222'      # deceased: the grandson asking the questions
LIVE = 'p-3333333333'       # living: an aunt
QUIET = 'p-5555555555'      # deceased, restricted: by-request

SID = 's-aaaaaaaaaa'
SESSION = 'hartley-1998-05-02'
ORIGINAL = b'ORIGINAL RECORDING BYTES with a phone location tag'
STRIPPED = b'STRIPPED COPY'

_real_which = shutil.which


def _which_with_ffmpeg(name, *a, **kw):
    return '/fake/bin/ffmpeg' if name == 'ffmpeg' else _real_which(name, *a, **kw)


def _which_without_ffmpeg(name, *a, **kw):
    return None if name == 'ffmpeg' else _real_which(name, *a, **kw)


def _fake_strip(src: Path, dest: Path, ffmpeg: str) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(STRIPPED)
    return True


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        self.root.mkdir()
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
        self.out = Path(self._tmp.name) / 'packets'
        self.person(GRANDPA, 'Walter Hartley')
        self.person(ASKER, 'Thomas Hartley')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def person(self, pid, name, *, living='false', extra=''):
        path = self.root / 'people' / f'{name.split()[-1].lower()}__{name.split()[0].lower()}_{pid}.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'---\nid: {pid}\nname: {name}\nliving: {living}\ntier: curated\n'
                        f'{extra}---\n# {name}\n', encoding='utf-8')

    def asset(self, rel: str, data: bytes = ORIGINAL) -> str:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return rel

    def source(self, *, speakers=(GRANDPA, ASKER), recording_ok='true', people=(GRANDPA,),
               files=None, claim_persons=(GRANDPA,), claim_restricted=False, extra=''):
        if files is None:
            files = [self.asset(f'documents/interviews/{SESSION}/{SESSION}_{SID}.m4a'),
                     self.asset(f'documents/interviews/{SESSION}/{SESSION}-transcript_{SID}.md',
                                b'# Transcript\n\nWe farmed near Easton.\n')]
        lines = ['---', f'id: {SID}', 'title: Interview about Walter Hartley, 1998',
                 'source_type: interview', 'citation: "Interview, 1998."']
        if speakers is not None:
            lines.append('speakers: [' + ', '.join(speakers) + ']')
        if people:
            lines.append('people:')
            lines += [f'  - "{p}"' for p in people]
        if recording_ok is not None:
            lines += ['rights:', f'  recording_ok: {recording_ok}']
        lines.append('files:')
        lines += [f'  - file: {rel}' for rel in files]
        if extra:
            lines.append(extra.rstrip('\n'))
        lines += ['---', '', '## Claims', '```yaml',
                  '- id: c-aaaaaaaa01', '  type: residence', '  value: "lived on the farm"',
                  f'  persons: [{", ".join(claim_persons)}]',
                  '  status: accepted', '  confidence: low', '  anchor: "00:14:32"']
        if claim_restricted:
            lines.append('  restricted: true')
        lines.append('```')
        path = self.root / 'sources' / 'interview' / f'interview_{SID}.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def build(self, *, ffmpeg=True, strip=None, **kw):
        """Build the packet. The tag-stripping copy is faked (it writes
        STRIPPED) unless `strip` gives another; `ffmpeg=False` makes ffmpeg
        look uninstalled. RealFfmpegPacketTests runs the real one."""
        quiet = io.StringIO()
        which = _which_with_ffmpeg if ffmpeg else _which_without_ffmpeg
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet), \
                unittest.mock.patch.object(packet.shutil, 'which', which), \
                unittest.mock.patch.object(packet, 'copy_recording_without_tags',
                                           strip or _fake_strip):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            res = packet.run_packet(self.root, GRANDPA, self.out, no_photos=True, **kw)
        self.assertIn(res['status'], ('ok', 'warning', 'dry-run'), res['messages'])
        self.packet_dir = Path(res['packet_dir'])
        return res

    def shipped(self) -> list[str]:
        files = self.packet_dir / 'files'
        return sorted(p.name for p in files.iterdir()) if files.is_dir() else []

    def readme(self) -> str:
        return (self.packet_dir / 'README.txt').read_text(encoding='utf-8')

    def assert_kept_home(self, name=f'{SESSION}_{SID}.m4a'):
        self.assertNotIn(name, self.shipped())
        readme = self.readme()
        self.assertIn(name, readme)
        self.assertIn('kept in the archive', readme)


class PacketRecordingTests(_Base):
    def test_a_living_aunts_voice_stays_home_and_the_readme_says_so(self):
        self.person(LIVE, 'Carol Hartley', living='true')
        self.source(speakers=(LIVE, ASKER))
        self.build()
        self.assert_kept_home()
        # The rest of the source still goes: the transcript and the record.
        self.assertIn(f'{SESSION}-transcript_{SID}.md', self.shipped())
        self.assertTrue((self.packet_dir / 'sources' / f'interview_{SID}.md').is_file())

    def test_a_recording_that_would_play_publicly_still_goes(self):
        self.source()
        self.build()
        self.assertIn(f'{SESSION}_{SID}.m4a', self.shipped())
        self.assertNotIn('kept in the archive', self.readme())

    def test_the_recording_that_goes_is_the_copy_without_its_tags(self):
        # Issue #578: the phone's location tags (often the family home) must
        # not ride along. The packet carries the stripped copy the site plays;
        # the archive's original is not touched.
        rec = self.root / 'documents' / 'interviews' / SESSION / f'{SESSION}_{SID}.m4a'
        self.source()
        self.build()
        self.assertEqual((self.packet_dir / 'files' / rec.name).read_bytes(), STRIPPED)
        self.assertEqual(rec.read_bytes(), ORIGINAL)

    def test_without_ffmpeg_the_recording_stays_home_and_he_is_told_why(self):
        # The site lists such a recording as kept in the archive without
        # ffmpeg; the packet must not fall back to the original file.
        self.source()
        res = self.build(ffmpeg=False)
        self.assert_kept_home()
        self.assertIn('ffmpeg', self.readme())
        self.assertIn(f'{SESSION}-transcript_{SID}.md', self.shipped())
        notes = [m for m in res['messages'] if 'ffmpeg' in m]
        self.assertEqual(len(notes), 1, res['messages'])
        self.assertTrue(notes[0].startswith('NOTE: 1 recording'), notes[0])

    def test_without_ffmpeg_the_preview_says_so_too(self):
        self.source()
        res = self.build(ffmpeg=False, dry_run=True)
        self.assertTrue(any('ffmpeg' in m for m in res['messages']), res['messages'])

    def test_a_recording_ffmpeg_cannot_read_stays_home_with_a_warning(self):
        self.source()
        res = self.build(strip=lambda src, dest, ffmpeg: False)
        self.assert_kept_home()
        self.assertTrue(any(m.startswith('WARNING:') and f'{SESSION}_{SID}.m4a' in m
                            for m in res['messages']), res['messages'])

    def test_a_copy_that_fails_tells_him_how_to_send_it_after_all(self):
        # He is told what to do next, not only that it stayed home: a copy
        # saved as .m4a or .mp4 and added to the same source can go.
        self.source()
        res = self.build(strip=lambda src, dest, ffmpeg: False)
        warning = next(m for m in res['messages'] if m.startswith('WARNING:'))
        self.assertIn('.m4a', warning)
        self.assertIn('build the packet again', warning)

    def test_without_the_owners_yes_the_recording_stays_home(self):
        self.source(recording_ok=None)
        self.build()
        self.assert_kept_home()

    def test_a_living_person_named_by_the_source_holds_it_back(self):
        self.person(LIVE, 'Carol Hartley', living='true')
        self.source(people=(GRANDPA, LIVE))
        self.build()
        self.assert_kept_home()

    def test_a_restricted_speaker_holds_it_back_even_with_include_restricted(self):
        self.person(QUIET, 'Ruth Hartley', extra='restricted: by-request\n')
        self.source(speakers=(GRANDPA, QUIET))
        self.build(include_restricted=True)
        self.assert_kept_home()

    def test_a_restricted_claim_on_the_source_holds_it_back(self):
        self.source(claim_restricted=True)
        self.build(include_restricted=True)
        self.assert_kept_home()

    def test_no_speakers_list_keeps_a_video_home(self):
        video = self.asset(f'documents/interviews/{SESSION}/{SESSION}-video_{SID}.mp4')
        self.source(speakers=None, files=[video])
        self.build()
        self.assert_kept_home(f'{SESSION}-video_{SID}.mp4')
        self.assertNotIn('files/', self.readme().split('Contents:')[1].split('photos/')[0])

    def test_a_camcorder_or_dvd_video_of_a_living_aunt_stays_home(self):
        # SPEC §19: a recording is ANY audio or video file, not only the
        # types `fha media` imports. A camcorder .MTS or a DVD .VOB filed by
        # hand is still her face and voice.
        self.person(LIVE, 'Carol Hartley', living='true')
        for ext in ('.MTS', '.m2ts', '.VOB', '.caf', '.3g2', '.flv'):
            with self.subTest(ext=ext):
                name = f'reunion-2009{ext}'
                self.source(speakers=(LIVE,), files=[
                    self.asset(f'documents/interviews/{SESSION}/{name}')])
                self.build(overwrite=True)
                self.assert_kept_home(name)

    def test_a_type_it_cannot_place_is_held_to_the_recording_rule(self):
        # A dictaphone's .dss, a DVD recorder's .VRO: no list of audio types
        # is ever complete, so a file that is not a known document or picture
        # goes only when a recording on that source would.
        self.person(LIVE, 'Carol Hartley', living='true')
        for ext in ('.dss', '.DS2', '.msv', '.3ga', '.VRO', '.m2v', '.spx', '.qcp', ''):
            with self.subTest(ext=ext):
                name = f'aunt-carol{ext}'
                self.source(speakers=(LIVE,), files=[
                    self.asset(f'documents/interviews/{SESSION}/{name}')])
                self.build(overwrite=True)
                self.assert_kept_home(name)

    def test_a_type_it_cannot_place_goes_when_the_recording_would(self):
        name = 'walter.dss'
        self.source(files=[self.asset(f'documents/interviews/{SESSION}/{name}')])
        self.build()
        self.assertIn(name, self.shipped())

    def test_scans_and_tree_files_on_a_dead_mans_record_still_go(self):
        # Windows saves a downloaded JPEG as .jfif; a camera's raw scan is a
        # .NEF or .dng; a family-tree program writes .gedcom or .ftm. None of
        # these is a recording, and none may be held back as one.
        names = ('census-1910.jfif', 'census-1910.jpe', 'portrait.NEF', 'portrait.dng',
                 'portrait.cr2', 'family-tree.gedcom', 'tree.ftm', 'tree.gramps',
                 'letter.pages', 'letter.wpd', 'page.xhtml', 'portrait.xmp')
        files = [self.asset(f'documents/interviews/{SESSION}/{n}') for n in names]
        self.source(speakers=None, recording_ok=None, files=files)
        self.build()
        self.assertEqual(self.shipped(), sorted(names))
        self.assertNotIn('kept in the archive', self.readme())

    def test_a_scan_and_a_letter_still_go(self):
        names = ('letter.pdf', 'notes.txt', 'photo.jpg', 'scan.TIF', 'tree.ged', 'will.docx')
        files = [self.asset(f'documents/interviews/{SESSION}/{n}') for n in names]
        self.person(LIVE, 'Carol Hartley', living='true')
        self.source(speakers=(LIVE,), files=files)
        self.build()
        self.assertEqual(self.shipped(), sorted(names))
        self.assertNotIn('kept in the archive', self.readme())

    def test_the_preview_names_the_recording_that_will_stay_home(self):
        # He previews before the real run (share-and-export), so the preview
        # has to say an interview will be left out, not just the README after.
        self.person(LIVE, 'Carol Hartley', living='true')
        self.source(speakers=(LIVE, ASKER))
        quiet = io.StringIO()
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = packet._standalone_main(['--root', str(self.root), GRANDPA, '-o', str(self.out),
                                '--no-photos', '--dry-run'])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn(f'{SESSION}_{SID}.m4a', out.getvalue())
        self.assertIn('kept in the archive', out.getvalue())


class RecordingSuffixTests(unittest.TestCase):
    def test_the_shared_recording_types_match_fha_media(self):
        # Tools never import tools, so the list is written twice; keep them equal.
        self.assertEqual(set(_lib.RECORDING_SUFFIXES), set(media.MEDIA_EXTENSIONS))


def _tags(path: Path) -> dict:
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_format', '-show_streams', str(path)],
                         capture_output=True, text=True, check=True).stdout
    return dict(line[4:].split('=', 1) for line in out.splitlines() if line.startswith('TAG:'))


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg not installed')
class RealFfmpegPacketTests(_Base):
    def phone_recording(self, rel: str, *args: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-y', *args,
                        '-metadata', 'location=+40.7128-074.0060/',
                        '-metadata', 'title=Grandpa at the farm', str(path)], check=True)
        return path

    def real_build(self):
        quiet = io.StringIO()
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            res = packet.run_packet(self.root, GRANDPA, self.out, no_photos=True)
        self.assertIn(res['status'], ('ok', 'warning'), res['messages'])
        self.packet_dir = Path(res['packet_dir'])

    def test_a_phone_recording_goes_without_its_location(self):
        rel = f'documents/interviews/{SESSION}/{SESSION}_{SID}.m4a'
        src = self.phone_recording(rel, '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1',
                                   '-c:a', 'aac')
        before = src.read_bytes()
        self.assertIn('location', _tags(src))
        self.source(files=[rel])
        self.real_build()
        copy = self.packet_dir / 'files' / src.name
        self.assertTrue(copy.is_file(), self.shipped())
        self.assertNotIn('location', _tags(copy))
        self.assertNotIn('title', _tags(copy))
        self.assertEqual(src.read_bytes(), before)

    def test_a_home_movie_keeps_its_picture_and_loses_its_location(self):
        rel = f'documents/interviews/{SESSION}/{SESSION}-video_{SID}.mp4'
        src = self.phone_recording(rel, '-f', 'lavfi', '-i', 'testsrc=duration=1:size=64x64:rate=5',
                                   '-f', 'lavfi', '-i', 'sine=duration=1',
                                   '-c:v', 'mpeg4', '-c:a', 'aac')
        self.source(files=[rel])
        self.real_build()
        copy = self.packet_dir / 'files' / src.name
        self.assertNotIn('location', _tags(copy))
        streams = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type',
                                  '-of', 'csv=p=0', str(copy)],
                                 capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(sorted(streams), ['audio', 'video'])

    def test_an_android_memo_and_a_camcorder_tape_go_without_their_location(self):
        # An old Android phone saves .3gpp and a JVC camcorder .MOD/.TOD;
        # ffmpeg cannot tell from those names how to write the copy, so the
        # step names the container itself rather than keep them home.
        made = []
        for name, fmt, codec in (('memo.3gpp', '3gp', ['-c:a', 'aac']),
                                 ('tape.MOD', 'vob', ['-c:a', 'mp2']),
                                 ('tape2.TOD', 'mpegts', ['-c:a', 'mp2']),
                                 ('memo.qt', 'mov', ['-c:a', 'aac']),
                                 ('ring.m4r', 'ipod', ['-c:a', 'aac'])):
            rel = f'documents/interviews/{SESSION}/{SESSION}-{name.split(".")[0]}_{SID}.{name.split(".")[1]}'
            made.append(self.phone_recording(rel, '-f', 'lavfi', '-i', 'sine=duration=1',
                                             *codec, '-f', fmt))
        self.source(files=[str(p.relative_to(self.root)).replace('\\', '/') for p in made])
        self.real_build()
        for src in made:
            copy = self.packet_dir / 'files' / src.name
            self.assertTrue(copy.is_file(), (src.name, self.shipped()))
            self.assertNotIn('location', _tags(copy))


if __name__ == '__main__':
    unittest.main()
