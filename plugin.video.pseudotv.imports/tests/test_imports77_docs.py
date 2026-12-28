# -*- coding: utf-8 -*-
"""imports.77: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift (the pattern of test_imports76_docs.py): one version in addon.xml,
the news header and the changelog header; the news within Kodi's limit, imports.77's block first (at most what
imports.76's and imports.75's blocks, unchanged, leave of Kodi's 1,500 characters), then imports.76's and imports.75's;
the changelog pop-up (test_imports55 keeps its 2,500 limit) and the news saying in plain words what the user will
notice, with no code words; the engineering notes and the FORK_NOTES section naming each of the two fixes once, with
its item in the plan (G1, G2) and its code, and the lines they cite holding that code; the FORK_NOTES section with why,
the fixes, the user's decisions, the behaviour changes, the left-out list, the limits, the tests, undoing it and the
live checks; the numbers the docs give read from the code and the tests; the counts in the docs agreeing with each
other and with the test files. No setting changes (117, the same hash as imports.76, so a rollback needs no settings
migration); imports.77 is marked in the four changed library files only, which parse as Python 3.8, and in the test
files it changed; no address, web address, home path or credential in any of it.
"""
import ast
import hashlib
import os
import re
import sys
import xml.etree.ElementTree as ET

HERE  = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
LIB   = os.path.join(ADDON, 'resources', 'lib')
ROOT  = os.path.dirname(ADDON)
if LIB not in sys.path: sys.path.insert(0, LIB)

import changelog_helpers  # noqa: E402

VERSION = '0.8.0+imports.77'
SECTION = '**Cheaper hourly guide check (imports.77):**'
PREVIOUS = '**Guide memory and timing (imports.76):**'
# Kodi shows at most 1,500 characters of news; imports.76's and imports.75's blocks, unchanged (imports.75's the last,
# so without a newline), take 876 of them, so imports.77's block, its header line and its newline included, may take
# at most 624.
NEWS_LIMIT, OLDER_BLOCKS = 1500, 876
BLOCK_LIMIT = NEWS_LIMIT - OLDER_BLOCKS

# The plan's 'What you'll notice', in plain words: the news ...
NEWS = (
    "- Changed: the hourly check of your own channels' guides uses far less memory: it no longer loads the whole TV "
    'guide.',
    '- Note: nothing changes on the TV, and there is no new setting.',
)
# ... and the changelog pop-up, shown once after the update: what was measured, no forecast (the memory recorders
# have yet to show what the box gains).
POPUP = (
    "- Changed: the hourly check of your own channels' guides uses far less memory: it no longer loads the whole TV "
    "guide (about 90 megabytes in memory each time) just to see how far each channel's guide reaches. It now reads the "
    'guide in one light pass and keeps only the two times it needs for each channel.',
    '- Note: nothing changes on the TV. The answers are exactly the same, so your channels are topped up as before, and '
    'there is no new setting.',
)
# What the user will notice (the plan), each in the news and in the pop-up.
NOTICED = ('far less memory', 'no longer loads the whole TV guide', 'nothing changes on the TV', 'no new setting')
# Words a non-developer should not meet in the news or the pop-up (imports.76's list).
CODE_WORDS = ('.py', '_', 'cache', 'Cache', 'JSON', 'json', 'XML', 'xml', 'M3U', 'm3u', 'UTF', 'parse', 'stream',
              'Builder', 'queue', 'job', 'batch', 'thread', 'flag', 'property', 'attribute', 'imports.7', '%s', 'MB',
              'commit', 'ERROR', 'WARNING', 'RPC', 'upstream', 'chk', 'suspend', 'pagination', 'interrupt', 'Monitor',
              'callback', 'heap', 'payload', 'fingerprint', 'MiB', 'scan', 'sink', 'filter')
# The changed library files, each marked 'imports.77' (commit 1).
CHANGED = ['replay_helpers.py', 'tasks.py', 'xmltv.py', 'xmltvs.py']
# The older test files the release changed: commit 1's deliberate edits, then this commit's docs tests.
EDITED = ['test_imports63_clock.py', 'test_imports75_file_reads.py', 'test_imports76_guide_check.py',
          'test_xmltvs_cleanself_channels_xref.py', 'test_imports71_docs.py', 'test_imports72_docs.py',
          'test_imports73_docs.py', 'test_imports74_docs.py', 'test_imports75_docs.py', 'test_imports76_docs.py']
# Each fix's item in the plan and the code it names.
ITEMS = {1: 'G1', 2: 'G2'}
CODE = {1: 'scanStopTimes', 2: '_programmeKept'}
TEST_FILES = ('test_imports77_guide_scan.py', 'test_imports77_docs.py')
# imports.78 (a deliberate edit): the setting imports.78 adds, left out of this release's hash (see the test).
IMPORTS78_SETTINGS = ('Imports_Full_Refresh_Hours',)
# The lines the docs cite (as at the commit they name) and the code each holds.
REFS = {
    ('tasks.py', 1121): 'def _filterChannelsNeedingBuild(self, channels):',
    ('tasks.py', 1179): 'm3u_obj   = M3U()',
    ('tasks.py', 1186): 'xmltv = XMLTVS(writable=False, m3u=m3u_obj, load=False)',
    ('tasks.py', 1187): 'stops = dict(xmltv.scanStopTimes(channels, fallback_epoch=fallback))',
    ('xmltvs.py', 44): 'def _guideIdRules(slug, channels_known, import_slugs, live_channel_ids):',
    ('xmltvs.py', 377): 'def scanStopTimes(self, channels, fallback_epoch=None):',
    ('xmltvs.py', 437): 'def _stopTimesFrom(self, channels, bounds, fallback_epoch=None):',
    ('xmltvs.py', 542): 'def _channelList(self, key: str):',
    ('xmltvs.py', 636): 'def _programmeKept(self, program, now_epoch, cutoff, holiday, keep_days) -> bool:',
    ('xmltv.py', 345): 'def _readGuide(fp, name, wanted=None, sink=None):',
    ('xmltv.py', 390): "if wanted is None or elem.get('channel') in wanted:",
    ('xmltv.py', 427): 'def scan_guide(fp, wanted, sink):',
    ('replay_helpers.py', 303): 'def add_guide_bounds(bounds, programme, wanted):',
}


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _settings():
    return ET.parse(os.path.join(ADDON, 'resources', 'settings.xml')).getroot()  # noqa: S314 -- the add-on's own


def _news():
    return _addon().find('.//news').text


def _news_block():
    """imports.77's block of the news: its header line and its lines, up to imports.76's header.

    imports.78 (a deliberate edit): it no longer leads the news (imports.78's block does), so it is cut from its own
    header."""
    news = _news()
    # imports.83 (a deliberate edit): imports.76's block left the news, so this one is the last (no newline ends it)
    return news[news.index('v%s\n' % VERSION):]


def _entry():
    """The imports.77 changelog entry, the pop-up part and the engineering notes."""
    text = _read(ADDON, 'changelog.txt')
    start = text.index('v.%s\n' % VERSION)
    return text[start:text.index('\nv.0.8.0+imports.76\n')]


def _notes():
    return _entry().split('--- engineering notes ---\n', 1)[1]


def _section():
    text = _read(ROOT, 'FORK_NOTES.md')
    start = text.index(SECTION)
    return text[start:text.index('\n**', start + len(SECTION))]


def _fixes(text, pattern):
    """{fix number: its text} of the numbered fixes; each number once."""
    found = {}
    for line in text.splitlines():
        match = re.match(pattern, line)
        if not match: continue
        number = int(match.group(1))
        assert number not in found, number
        found[number] = line
    return found


def _library():
    """The add-on's library files, as paths relative to resources/lib with '/' (the media parsers' folder included)."""
    names = []
    for folder, _dirs, files in os.walk(LIB):
        for name in files:
            if name.endswith('.py'):
                names.append(os.path.relpath(os.path.join(folder, name), LIB).replace(os.sep, '/'))
    return sorted(names)


def _constant(filename, name):
    """The source text of a module-level constant's value in resources/lib/<filename>."""
    source = _read(LIB, filename)
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and [getattr(t, 'id', None) for t in node.targets] == [name]:
            return ast.get_source_segment(source, node.value)
    raise AssertionError('%s: no %s' % (filename, name))


def count_tests(name):
    """The pytest items a test file holds: each module-level test function, times the values of each parametrize
    (a literal list or tuple, a module-level literal list, tuple, set or dict named there, or sorted() of one).
    Anything else fails loudly, not miscounts. (test_imports76_docs.py's.)"""
    source = _read(HERE, name)
    tree = ast.parse(source)
    assert not [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name.startswith('Test')], name
    sizes = {}
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)):
            continue
        if isinstance(node.value, (ast.List, ast.Tuple, ast.Set)): sizes[node.targets[0].id] = len(node.value.elts)
        elif isinstance(node.value, ast.Dict) and None not in node.value.keys:
            sizes[node.targets[0].id] = len(node.value.keys)
    total = 0
    for node in tree.body:
        if not (isinstance(node, ast.FunctionDef) and node.name.startswith('test_')): continue
        items = 1
        for decorator in node.decorator_list:
            if not (isinstance(decorator, ast.Call)
                    and ast.get_source_segment(source, decorator.func) == 'pytest.mark.parametrize'):
                continue
            values = decorator.args[1]
            if (isinstance(values, ast.Call) and ast.get_source_segment(source, values.func) == 'sorted'
                    and len(values.args) == 1 and not values.keywords):
                values = values.args[0]
            if isinstance(values, (ast.List, ast.Tuple)): items *= len(values.elts)
            elif isinstance(values, ast.Name): items *= sizes[values.id]
            else: raise AssertionError('%s: %s' % (name, ast.get_source_segment(source, values)))
        total += items
    return total


def behaviour_checks(name):
    """The test functions of a test file whose docstring says "Behaviour pin" (they hold on the code before too)."""
    tree = ast.parse(_read(HERE, name))
    return sorted(node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith('test_')
                  and 'Behaviour pin' in (ast.get_docstring(node) or ''))


def test_one_version_everywhere():
    # imports.78 (a deliberate edit): imports.77 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > 77
    assert 'v%s\n' % VERSION in _news() and not _news().startswith('v%s\n' % VERSION)
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    """Kodi shows at most 1,500 characters: imports.77's block leads (at most 624, its header line and its newline
    included), then imports.76's and imports.75's, both as they were (876 characters); imports.74's and older stay out
    of the news (their changelog entries keep saying them).

    imports.78 (a deliberate edit): imports.78's block leads, then imports.77's (unchanged), imports.76's and
    imports.75's (both still as they were, imports.75's the last).

    imports.79 (a deliberate edit): imports.79's block leads, then imports.78's, imports.77's, imports.76's and
    imports.75's.

    imports.80 (a deliberate edit): imports.80's block leads, then imports.79's, imports.78's, imports.77's and
    imports.76's (as it was, now the last, so without its newline: 502 characters); imports.75's left the news."""
    news = _news()
    assert len(news) <= NEWS_LIMIT
    # imports.81 (a deliberate edit): imports.81's block leads, before the blocks listed above; none left the news.
    # imports.82 (a deliberate edit): imports.82's block leads, before the blocks listed above; none left the news.
    # imports.83 (a deliberate edit): imports.83's block leads, before the blocks listed above; imports.76's left the news.
    # imports.84 (a deliberate edit): imports.84's block leads, before the blocks listed above; none left the news.
    assert [line for line in news.splitlines() if line.startswith('v0.8.0+imports.')] == [
        'v0.8.0+imports.84', 'v0.8.0+imports.83', 'v0.8.0+imports.82', 'v0.8.0+imports.81', 'v0.8.0+imports.80', 'v0.8.0+imports.79',
        'v0.8.0+imports.78', 'v0.8.0+imports.77']
    assert _news_block() == 'v%s\n%s' % (VERSION, '\n'.join(NEWS))
    assert len(_news_block()) <= BLOCK_LIMIT
    assert not news.endswith('\n')
    text = _read(ADDON, 'changelog.txt')
    for gone in ('76', '75', '74', '73', '72', '71'):
        assert 'v0.8.0+imports.%s' % gone not in news, gone
        assert text.count('\nv.0.8.0+imports.%s\n' % gone) == 1, gone


def test_the_pop_up_says_what_you_will_notice():
    """The plan's words, above the engineering notes; within the pop-up's limit (test_imports55 holds it at 2,500).
    imports.78 (a deliberate edit): the pop-up part of imports.77's entry, no longer the newest."""
    popup = _entry().split('--- engineering notes ---', 1)[0]
    assert popup == 'v.%s\n%s\n' % (VERSION, '\n'.join(POPUP))
    assert len(popup) < 2500 and popup.count('\nv.') == 0


def test_the_news_and_the_pop_up_name_each_noticeable_change_in_plain_words():
    """Each change the plan says the user will notice is in both; neither holds a code word (the version headers
    aside)."""
    for name, text in (('news', _news_block().split('\n', 1)[1]), ('pop-up', '\n'.join(POPUP))):
        for words in NOTICED:
            assert words in text, (name, words)
        for code in CODE_WORDS:
            assert code not in text, (name, code)


def test_each_fix_is_named_once_with_its_item_and_its_code():
    """The engineering notes ('- 1 ...') and the FORK_NOTES section ('  1. ...') name the two fixes, each once, each
    with its item in the plan (G1 the light guide check, G2 the shared helpers) and its code."""
    for name, text, numbered in (('notes', _notes(), r'- (\d+) '), ('FORK_NOTES', _section(), r'  (\d+)\. ')):
        fixes = _fixes(text, numbered)
        assert sorted(fixes) == [1, 2], name
        for number, line in fixes.items():
            assert re.match(numbered + re.escape(ITEMS[number]) + r'\b', line), (name, number)
            assert CODE[number] in line, (name, number)


# imports.78 (a deliberate edit): the docs cite lines as at 02df15bd; imports.78 changed lines above some of them.
# MOVED: per cited file, imports.78's changes as `git diff -U0 288d1b4c` gives them, (first line as at 02df15bd, lines
# there, lines now) per change (none = a file it didn't change); ~/.claude/plans/imports78/tools/moved78.py prints it.
MOVED = {
    'tasks.py': ((36, 0, 6), (54, 1, 6), (1052, 0, 7), (1081, 0, 5), (1092, 0, 3), (1095, 1, 1), (1098, 1, 4),
                 (1101, 1, 2), (1103, 0, 2), (1119, 2, 152)),
    'xmltvs.py': ((605, 3, 13),),
    'xmltv.py': (),
    'replay_helpers.py': ((324, 0, 80),),
}


def _line_now(filename, number):
    """imports.78 (a deliberate edit): where line `number` as at 02df15bd is now: moved down (or up) by every change
    MOVED lists above it; a cited line inside a change would be a line imports.78 rewrote, which none is."""
    shift = 0
    for first, there, now in MOVED[filename]:
        last = first + there - 1 if there else first          # an insertion (there == 0) goes after `first`
        assert not (there and first <= number <= last), (filename, number)
        if last < number:
            shift += now - there
    return number + shift


# imports.81 (a deliberate edit): imports.81 changed lines above some cited ones. MOVED81: per cited file,
# its changes as `git diff -U0 084bd7a8` gives them, (first line as at 084bd7a8, lines there, first line now,
# lines now) per change; ~/.claude/plans/imports81/tools/moved81.py prints it.
MOVED81 = {
    'tasks.py': ((35, 0, 36, 2), (223, 0, 226, 12), (382, 0, 397, 9), (394, 1, 417, 2), (400, 1, 424, 1), (420, 9, 444, 1), (435, 0, 452, 1), (437, 9, 454, 1), (451, 1, 460, 2), (455, 0, 466, 1), (457, 2, 468, 4), (461, 0, 475, 171), (465, 0, 650, 8)),
    'xmltvs.py': (),
    'xmltv.py': (),
    'replay_helpers.py': ((91, 0, 92, 10), (1125, 1, 1135, 1), (1136, 2, 1146, 8), (1139, 1, 1155, 1)),
}


def _line81(filename, number):
    """imports.81 (a deliberate edit): where line `number` as at 084bd7a8 is now; a cited line inside a change
    would be one imports.81 rewrote, which none is."""
    shift = 0
    for first, there, _new_first, now in MOVED81[filename]:
        last = first + there - 1 if there else first          # an insertion (there == 0) goes after `first`
        assert not (there and first <= number <= last), (filename, number)
        if last < number:
            shift += now - there
    return number + shift


def _line81_then(filename, number):
    """imports.81 (a deliberate edit): the inverse: where line `number` now was as at 084bd7a8."""
    shift = 0
    for _first, there, new_first, now in MOVED81[filename]:
        new_last = new_first + now - 1 if now else new_first
        assert not (now and new_first <= number <= new_last), (filename, number)
        if new_last < number:
            shift += now - there
    return number - shift


def test_the_cited_lines_hold_the_code():
    """Each 'file:line' the docs cite holds the code named there, and both the notes and the section cite it.

    imports.78 (a deliberate edit): the code is looked for at the cited line as imports.78 moved it (MOVED); the
    docs still cite it as at 02df15bd, as they say.

    imports.81 (a deliberate edit): then moved on by imports.81 (MOVED81)."""
    notes, section = _notes(), _section()
    assert sorted(MOVED) == sorted(set(filename for filename, _number in REFS))
    for (filename, number), code in sorted(REFS.items()):
        lines = _read(LIB, filename).splitlines()
        now = _line81(filename, _line_now(filename, number))
        assert lines[now - 1].strip() == code, (filename, number, now, lines[now - 1])
        for name, text in (('notes', notes), ('FORK_NOTES', section)):
            assert ('%s:%d' % (filename, number) in text or ':%d' % number in text), (name, filename, number)


def test_the_engineering_notes_name_the_code_and_the_numbers():
    notes = _notes()
    for words in ('~/.claude/plans/imports77/approved-plan.md', 'Lines as at 02df15bd', 'a smaller workflow',
                  # G1
                  'XMLTVS(writable=False, m3u=m3u_obj, load=False)', 'scanStopTimes(channels, fallback_epoch=fallback)',
                  'XMLTVS()', 'loadStopTimes', 'about 92 MB', 'scan_guide', '_readGuide', '`wanted`', '`sink`',
                  'FileAccess.open', 'add_guide_bounds', "_channelList('channel')", 'fail-open',
                  "_markLoadFailed('scanStopTimes', ...)", 'A playlist that can\'t be made at all skips the guide read',
                  "cleanSelf's own id checks (_guideIdRules)", 'gets the fallback, as after a load',
                  # G2
                  '_programmeKept', '__filterProgrammes', '_channelList', 'its lines keep naming cleanSelf',
                  'xmltvs._guideIdRules', '_owned, _id_ok_channel and _id_ok_recording', '_stopTimesFrom', 'guide_bounds',
                  # measured
                  '44,791,662 bytes', '128 channels', '0 of 128 differ', '2.77-2.81 s', '+95.5 MB', '93.16 MiB',
                  '27,716 programmes', '2.58-2.60 s', '+0.3 MB', '1.32 MiB', 'Min_Days 3 and Max_Days 1',
                  # the rest
                  'Behaviour changes (flagged in the plan)', 'still 117', 'the A12 census is unchanged',
                  'names scan_guide instead of read_guide', 'Found in review and fixed before release',
                  "so its answer is a load's for every id", '- Left out:', 'dirty flag',
                  'an index of guide end times', '- Limits:', 'about 2.6 s', 'GUIDE_READ_CHUNK = 64 KB',
                  'memory recorders', '32 MB generated guide', 'a twentieth', 'with every channel asked and with one',
                  'a programme ending exactly at the age cut', '~/.claude/plans/imports77/proof-run.txt',
                  '~/.claude/plans/imports77/deliberate-breaks.md', 'FaithfulFile', 'Madrid run',
                  'UTC, New York and Kolkata', 'Python 3.8', 'no new kind', "imports.77 (a deliberate edit)",
                  "FORK_NOTES: 'Cheaper hourly guide check (imports.77)'") + tuple(EDITED):
        assert words in notes, words


def test_fork_notes_has_the_section():
    """After the imports.76 section, before 'Maintenance posture'. Its rollback names the commit to go back to, the one
    live before this release, word for word."""
    text = _read(ROOT, 'FORK_NOTES.md')
    assert text.count(SECTION) == 1
    assert text.index(PREVIOUS) < text.index(SECTION) < text.index('**Maintenance posture**')
    assert text[text.index(PREVIOUS):text.index(SECTION)].count('\n**') == 0    # right after imports.76's
    section = _section()
    for words in ('- Why:', '- The fixes (lines as at 02df15bd;', "- Decisions (the user's, 2026-12-10):",
                  '- Behaviour changes (flagged in the plan):', '- Left out (with reasons):', '- Limits:', '- Tests:',
                  '- Undoing it:', '- Live checks',
                  # why
                  '2026-12-09', '~/claude-work/kodi-mem', 'about 150 MB lower', '+53 MiB against +106', '20 MiB/h',
                  '12-16', '+6 MiB', '+1-3', 'about 92 MB', '31-220 hours ahead', '~/.claude/plans/imports77/approved-plan.md',
                  # the decisions
                  'build it, with a smaller workflow',
                  # the behaviour changes
                  'None on the TV', 'Settings: 117', 'the A12 census', 'names `scan_guide` instead of `read_guide`',
                  'about 2.6 s', 'Found while building', 'Found in review and fixed before release',
                  "so its answer is a load's for every id", '`_guideIdRules`',
                  # left out
                  'the dirty flag', 'An index of guide end times', 'Slimming the hidden data',
                  # limits
                  'Only the memory is saved', '`GUIDE_READ_CHUNK` = 64 KB', '44,791,662 bytes', '0 of 128 differ',
                  '93.16 MiB', '1.32 MiB', 'one hour early or late', '12 or more hours ahead',
                  # tests
                  'FaithfulFile', '32 MB generated guide', 'nothing kept after, with every channel asked and with one',
                  '~/.claude/plans/imports77/proof-run.txt',
                  '~/.claude/plans/imports77/deliberate-breaks.md', 'imports.77 (a deliberate edit)',
                  'feature_version=(3, 8)', 'UTC, New York and Kolkata', 'no new kind',
                  # undoing it and the live checks
                  'move the live copy back to 0f1698ed (imports.76)', 'no setting and no data format change',
                  "'v0.8.0+imports.77 installed'", 'no add-on ERROR line follows', 'xmltvs.cpython-313.pyc',
                  'about every 3600 s', 'at least 11 h ahead', 'the 12-hour mark first', 'about 72 hours', '+1-3 MiB',
                  'A next-day log check follows') + tuple(EDITED[:4]):
        assert words in section, words


def test_the_numbers_the_docs_give_are_the_codes():
    """The 64 KB pieces, the memory test's 32 MB guide and its twentieth, the 69 tests and the 9 checks of unchanged
    behaviour, as the code and the test file have them."""
    notes, section = _notes(), _section()
    assert _constant('xmltv.py', 'GUIDE_READ_CHUNK') == '64 * 1024'
    assert 'GUIDE_READ_CHUNK = 64 KB' in notes and '`GUIDE_READ_CHUNK` = 64 KB' in section
    scan = _read(HERE, 'test_imports77_guide_scan.py')
    assert '_big_guide(32 * MB + 64 * 1024, ids)' in scan and 'assert peak - current < size / 20' in scan
    assert 'assert current - size < size / 20' in scan and 'for asked in (records, records[:1]):' in scan
    assert 'assert peak_full - size >= size / 2' in scan
    assert 'a twentieth' in notes and 'half' in notes and '32 MB generated guide' in section
    checks = behaviour_checks('test_imports77_guide_scan.py')
    for text in (notes, section):
        assert 'the %d checks of unchanged behaviour' % len(checks) in text


def test_the_counts_in_the_docs_agree():
    """The engineering notes and the FORK_NOTES section give the same numbers, and the test files hold them."""
    notes, section = _notes(), _section()
    assert sorted(name for name in os.listdir(HERE) if name.startswith('test_imports77_')) == sorted(TEST_FILES)
    for name in TEST_FILES:
        found = [re.search(re.escape(name) + r'`? \((\d+)\)', text) for text in (notes, section)]
        assert all(found) and found[0].group(1) == found[1].group(1) == str(count_tests(name)), name
    total = sum(count_tests(name) for name in TEST_FILES if name != 'test_imports77_docs.py')
    for text in (notes, section):
        assert re.search(r'\(\d+\): (\d+) tests that run the real fork code', text).group(1) == str(total)
    for pattern in (r'(\d+) pytest in the Madrid', r'(\d+) deliberate breaks', r'(\d+) failed, (\d+) passed',
                    r'(\d+) caught, (\d+) equivalent', r'the (\d+) checks of unchanged behaviour'):
        assert re.search(pattern, notes).groups() == re.search(pattern, section).groups(), pattern
    failed, passed = (int(n) for n in re.search(r'(\d+) failed, (\d+) passed', notes).groups())
    assert failed + passed == count_tests('test_imports77_guide_scan.py')
    caught, equivalent = (int(n) for n in re.search(r'(\d+) caught, (\d+) equivalent', notes).groups())
    breaks = int(re.search(r'(\d+) deliberate breaks', notes).group(1))
    assert caught + equivalent == breaks and breaks >= 14
    for placeholder in ('DOCS_COUNT', 'SUITE_COUNT', 'BREAK_COUNT', 'CAUGHT_COUNT'):
        assert placeholder not in notes + section


def test_the_settings_are_unchanged():
    """imports.77 adds and changes no setting: the (id, type, default) of each of the 117 settings hash as at
    imports.76, so a rollback needs no settings migration.

    imports.78 (a deliberate edit): imports.78 adds Imports_Full_Refresh_Hours (IMPORTS78_SETTINGS); it is left out
    here, so this release's 117 still hash as it left them."""
    rows = []
    for node in _settings().iter('setting'):
        if node.get('id') in IMPORTS78_SETTINGS: continue
        default = node.find('default')
        rows.append('%s|%s|%s' % (node.get('id'), node.get('type'), (default.text or '') if default is not None else ''))
    digest = hashlib.sha256('\n'.join(sorted(rows)).encode('utf-8')).hexdigest()
    assert (len(rows), digest) == (117, '0a076249f51c5b78d5fc8101a3911470d8ab73d1b42254bd8c6cc2a5203b44eb')


IPV4 = re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\.?\d)')    # also one that ends a sentence
WEB  = re.compile(r'(?i)\b(?:https?|ftp)://|\bwww\.')
SECRET = re.compile(r'(?i)\bpass(?:word|wd)\b|\bpin\b|\bsecret|\btoken|\bapi_?key')
HOME = re.compile('/' + '(?:home|root|Users)' + '/')    # built so this file holds no such path


def marked_lines(text, marker='imports.77'):
    """{line number: text} of each run of comment lines naming the release, with the line after it."""
    found, lines = {}, text.splitlines()
    for at, line in enumerate(lines):
        if marker not in line: continue
        first, last = at, at
        while first > 0 and lines[first - 1].strip().startswith('#'): first -= 1
        while last + 1 < len(lines) and lines[last + 1].strip().startswith('#'): last += 1
        found[at + 1] = '\n'.join(lines[first:last + 2])
    return found


def release_spots(text, marker='imports.77'):
    """{label: text} of what the release wrote into a file it changed: each run of comment lines naming it (with the
    line after it) and each docstring naming it (the module's, a class's or a function's)."""
    found = {'line %d' % at: spot for at, spot in marked_lines(text, marker).items()}
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc and marker in doc: found['docstring of %s' % getattr(node, 'name', 'the module')] = doc
    return found


def release_texts():
    """({name: text} of the prose, {name: text} of the code) imports.77 wrote: its news block, its changelog entry,
    its FORK_NOTES section and its spots in the library (comment runs and docstrings naming the release); its test
    files and its spots in the test files it changed."""
    prose = {'news': _news_block(), 'changelog': _entry(), 'FORK_NOTES': _section()}
    for name in CHANGED:
        for label, text in release_spots(_read(LIB, name)).items(): prose['%s, %s' % (name, label)] = text
    code = {}
    for name in TEST_FILES: code[name] = _read(HERE, name)
    for name in EDITED:
        for label, text in release_spots(_read(HERE, name)).items(): code['%s, %s' % (name, label)] = text
    return prose, code


def test_no_address_web_address_credential_or_home_path():
    """The repo is public: no address, web address, home path or credential word in what imports.77 wrote (the
    credential words in the prose and the library's spots; test code names its own rigs freely)."""
    prose, code = release_texts()
    assert {name.split(',')[0] for name in prose if ', ' in name} == set(CHANGED)
    assert set(TEST_FILES) <= set(code)
    assert {name.split(',')[0] for name in code if ', ' in name} == set(EDITED)
    for name, text in list(prose.items()) + list(code.items()):
        assert IPV4.findall(text) == [], name
        assert WEB.findall(text) == [], name
        assert HOME.findall(text) == [], name
    for name, text in prose.items():
        assert SECRET.findall(text) == [], name


def test_the_scans_see_what_they_look_for():
    # made at run time, so this file holds none of them itself (it is scanned too)
    address, web, home = '.'.join(['10', '0', '0', '1']), ['https' + '://', 'www' + '.'], '/' + 'home' + '/'
    assert IPV4.findall('at %s and 0.8.0+imports.77, then at %s.' % (address, address)) == [address, address]
    assert IPV4.findall('44,791,662 bytes, 2.77-2.81 s, 93.16 MiB, Python 3.13, Kodi 21.3') == []
    assert WEB.findall('see %sx and %sy' % tuple(web)) == web
    assert HOME.findall('in %sx' % home) == [home]
    assert SECRET.findall('the PIN, a password') == ['PIN', 'password']
    tagged = 'x = 1\n# madteevee (imports fork, imports.77): see %s\n# more\ny = 2\nz = 3\n' % (web[0] + 'x')
    assert marked_lines(tagged) == {2: '# madteevee (imports fork, imports.77): see %sx\n# more\ny = 2' % web[0]}
    edited = ('def test_x():\n    """imports.77 (a deliberate edit): at %s."""\n    return 1\n\n\n'
              'def test_y():\n    """Older, at %s."""\n') % (home, address)
    spots = release_spots(edited)
    assert sorted(spots) == ['docstring of test_x', 'line 2']
    assert [HOME.findall(text) for text in spots.values()] == [[home], [home]]
    assert not [text for text in spots.values() if IPV4.findall(text)]     # test_y names no release: not scanned
    numbered = '- 1 G1 one\n  - 2 not a fix\n- 2 G2 two\n'
    assert _fixes(numbered, r'- (\d+) ') == {1: '- 1 G1 one', 2: '- 2 G2 two'}


def test_only_the_changed_files_name_the_release():
    """The release's code is in the four library files commit 1 changed: the only library files that name imports.77,
    and they still parse as Python 3.8. In the tests, only its own files and the ones it changed name it, each of
    those with at least one 'imports.77 (a deliberate edit)'."""
    marked = [name for name in _library() if 'imports.77' in _read(LIB, name)]
    assert marked == sorted(CHANGED)
    for name in CHANGED: ast.parse(_read(LIB, name), feature_version=(3, 8))
    tests = [name for name in sorted(os.listdir(HERE)) if name.endswith('.py') and 'imports.77' in _read(HERE, name)]
    assert tests == sorted(EDITED + list(TEST_FILES))
    for name in EDITED:
        assert 'imports.77 (a deliberate edit)' in _read(HERE, name), name
