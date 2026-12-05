"""Split the test files into CI shards so a tool fix is checked sooner.

CI (.github/workflows/tests.yml) runs the suite as several parallel jobs,
one per shard, each on its own runner with `-n auto --dist loadscope`. This
script decides which test files each shard runs.

The split is by whole file, so a class's setUpClass fixture (often a built
copy of the example archive) is never built on two runners. Files are
assigned longest first to whichever shard has the least recorded time so
far (the greedy "longest processing time" rule). The recorded times live in
tests/ci_durations.json, seconds per file, taken from a CI run. A file with
no recorded time (a new test file) counts as the median file. The same
inputs always give the same split: ties break on the file name and then the
lower shard number.

Every test file lands in exactly one shard, whatever the recorded times say.
A stale durations file only makes the shards less even; it cannot drop or
double a test. tests/test_ci_shards.py checks that for the shard count in
tests.yml.

Usage:
    python tests/ci_shards.py --shard 1 --of 3     # the files shard 1 runs
    python tests/ci_shards.py --show --of 3        # the split, with times
    python tests/ci_shards.py --update junit-*.xml # refresh the times

The junit files come from the `junit-shard-*` artifacts each CI run
uploads (download them from the run's summary page).
"""

import argparse
import glob
import json
import statistics
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
DURATIONS_FILE = TESTS_DIR / 'ci_durations.json'


def collected_files(tests_dir=TESTS_DIR):
    """Every file pytest collects from tests/, as names like 'test_x.py'.

    pytest's default pattern is test_*.py and *_test.py, searched through
    subfolders too. The suite keeps all of them at the top of tests/, which
    tests/test_ci_shards.py checks, so a flat listing is the whole suite.
    """
    names = {p.name for p in tests_dir.glob('test_*.py')}
    names |= {p.name for p in tests_dir.glob('*_test.py')}
    return sorted(names)


def load_durations(path=DURATIONS_FILE):
    """Recorded seconds per test file; an empty dict when there are none."""
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}


def split(files, durations, shards):
    """Assign each file to one of `shards` lists, balancing recorded time.

    Returns a list of `shards` sorted file lists. Longest file first, each to
    the shard with the smallest total so far, so the slowest shard ends as
    close to the average as whole files allow.
    """
    if shards < 1:
        raise ValueError('need at least one shard')
    known = [durations[f] for f in files if f in durations]
    default = statistics.median(known) if known else 1.0
    weight = {f: float(durations.get(f, default)) for f in files}
    totals = [0.0] * shards
    groups = [[] for _ in range(shards)]
    for f in sorted(files, key=lambda name: (-weight[name], name)):
        k = min(range(shards), key=lambda i: (totals[i], i))
        groups[k].append(f)
        totals[k] += weight[f]
    return [sorted(g) for g in groups]


def durations_from_junit(paths):
    """Seconds per test file, from pytest junit XML reports.

    pytest writes each test's `classname` as the dotted module path plus the
    class (tests.test_site.SiteTests), and its time includes setup, so a
    class's setUpClass counts toward the file that owns it.

    A file's time is summed within one report and averaged over the reports
    that hold it, so passing the reports of several CI runs gives the mean
    run. One run's times are noisy: a test that starts subprocesses slows
    down when its shard's other workers are busy too, by half again on a bad
    run.
    """
    totals = {}
    seen_in = {}
    for path in _expand_reports(paths):
        root = ET.parse(path).getroot()
        for case in root.iter('testcase'):
            parts = case.get('classname', '').split('.')
            module = next((p for p in parts if p.startswith('test_')
                           or p.endswith('_test')), None)
            if module is None:
                continue
            name = module + '.py'
            totals[name] = totals.get(name, 0.0) + float(case.get('time') or 0)
            seen_in.setdefault(name, set()).add(str(path))
    return {name: round(secs / len(seen_in[name]), 1)
            for name, secs in sorted(totals.items())}


def _expand_reports(paths):
    """The report files named, with any wildcard expanded here.

    PowerShell hands `junit-shard-*.xml` to a program as it is typed, so the
    documented refresh command must expand the pattern itself or a Windows
    maintainer gets "file not found" for reports that are right there.
    """
    out = []
    for path in paths:
        text = str(path)
        if not Path(text).exists() and glob.has_magic(text):
            matches = sorted(glob.glob(text))
            if not matches:
                raise SystemExit(f'ci_shards: no report matches {text}')
            out.extend(matches)
        else:
            out.append(text)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--of', type=int, default=3,
                        help='how many shards in all (default 3)')
    parser.add_argument('--shard', type=int,
                        help='print the test files for this shard (1-based)')
    parser.add_argument('--show', action='store_true',
                        help='print every shard with its recorded seconds')
    parser.add_argument('--update', nargs='+', metavar='JUNIT_XML',
                        help='rewrite tests/ci_durations.json from junit reports')
    args = parser.parse_args(argv)

    if args.update:
        data = durations_from_junit(args.update)
        DURATIONS_FILE.write_text(json.dumps(data, indent=1) + '\n',
                                  encoding='utf-8', newline='\n')
        print(f'Recorded {len(data)} files in {DURATIONS_FILE.name}.')
        return 0

    files = collected_files()
    durations = load_durations()
    groups = split(files, durations, args.of)
    if args.show:
        for i, group in enumerate(groups, 1):
            secs = sum(durations.get(f, 0.0) for f in group)
            print(f'shard {i}: {len(group)} files, {secs:.0f} s recorded')
        return 0
    if args.shard is None or not 1 <= args.shard <= args.of:
        parser.error(f'--shard must be between 1 and {args.of}')
    print(' '.join(f'tests/{f}' for f in groups[args.shard - 1]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
