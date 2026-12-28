# -*- coding: utf-8 -*-
"""imports.76: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift: one version in addon.xml, the news header and the changelog header;
the news within Kodi's limit, imports.76's block first (at most 1,127 characters with its header line and its newline:
what imports.75's block, now the last, leaves of Kodi's 1,500), then imports.75's (imports.74's and imports.73's left
it); the changelog pop-up (test_imports55 keeps its 2,500 limit) and the news saying in plain words what the user will
notice, with no code words; the engineering notes and the FORK_NOTES section naming each of the ten fixes once, with
its item in the plan (M1-M4, T1-T6) and its code; the FORK_NOTES section with why, the fixes, the user's decisions, the
behaviour changes, the left-out list, the limits, the tests, undoing it and the live checks; the numbers the docs give
(the 64 KB pieces, the 300 s pause, the minute after a scan, the 1-6 hour range and its maximum, the settings' labels
and defaults) read from the code, settings.xml and strings.po; the counts in the docs agreeing with each other and with
the test files. The two new settings and only them (117; the other 115 hash as before, so a rollback needs no settings
migration); imports.76 is marked in the thirteen changed library files only, which parse as Python 3.8; no address, web
address, home path or credential in any of it, in the release's tests, its settings and strings, or in what it wrote
into the code and into the tests it changed.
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
import checks_helpers  # noqa: E402
import clock_helpers  # noqa: E402

VERSION = '0.8.0+imports.76'
SECTION = '**Guide memory and timing (imports.76):**'
# Kodi shows at most 1,500 characters of news; imports.75's block, now the last (so without a newline), takes 373 of
# them, so imports.76's block, its header line and its newline included, may take at most 1,127.
NEWS_LIMIT, BLOCK_LIMIT = 1500, 1127

# The plan's 'What you'll notice', in plain words: the news ...
NEWS = (
    '- Changed: Kodi keeps less memory: the TV guide is read once, in a light way, and no idle copy of it is kept.',
    "- Changed: your own channels' guides are checked every hour (a setting), and a top-up that failed is tried "
    'again.',
    '- Changed: the library check runs when your library changes (a setting), no longer every 12 hours.',
    '- Fixed: an open dialog no longer costs a channel its top-up, and channels keep their place in their playlists.',
    '- Fixed: rating details are kept in the TV guide.',
)
# ... and the changelog pop-up, shown once after the update.
POPUP = (
    '- Changed: Kodi keeps less memory. The TV guide is read once each time the add-on needs it, in a light way, and '
    'the add-on no longer keeps an idle copy of it. The Channel Manager opens faster too: it no longer reads the whole '
    'TV guide first.',
    "- Changed: your own channels' guides are checked every hour, and when Kodi starts. A top-up that built nothing is "
    'tried again within the hour, and an edited smart playlist or a renamed channel reaches the TV within the hour '
    'instead of up to 12 hours. New setting "Guide check (hours)": 1 to 6, default 1.',
    "- Changed: the library check (the list of your shows, genres, studios and playlists behind the Channel Manager's "
    'Autotune and Predefined choices) no longer runs at every start and every 12 hours. It runs about a minute after '
    'Kodi finishes updating or cleaning your library, and when you choose Rebuild Library (choose it after making a new '
    'smart playlist). New setting "Library check": '
    '"When the library changes" (the default) or "On a timer" (the old way; "Library walk interval (hours)" then shows '
    'again, with your value).',
    '- Changed: one "Building (syncing imports)" bar per top-up instead of one per channel.',
    "- Fixed: an open dialog or Kodi's settings no longer cost a channel its top-up. The build waits, up to 5 minutes, "
    'then carries on.',
    '- Fixed: your channels keep their place in their playlists. An empty answer from Kodi no longer sends a channel '
    'back to episode 1, and a build stopped half-way no longer skips a page of episodes (500 with your settings).',
    '- Fixed: rating details are kept in the TV guide: where an age rating comes from (for example ACB), the system '
    'behind star ratings and teletext subtitle marks.',
    '- Note: both new settings are in Miscellaneous, Expert Options.',
)
# What the user will notice (the plan), each in the news and in the pop-up.
NOTICED = ('Kodi keeps less memory', 'read once', 'in a light way', 'idle copy',
           "your own channels' guides are checked every hour", 'tried again', 'library check', 'library changes',
           'every 12 hours', 'open dialog', 'top-up', 'keep their place in their playlists',
           'rating details are kept in the TV guide', 'setting')
# Words a non-developer should not meet in the news or the pop-up.
CODE_WORDS = ('.py', '_', 'cache', 'Cache', 'JSON', 'json', 'XML', 'xml', 'M3U', 'm3u', 'UTF', 'parse', 'stream',
              'Builder', 'queue', 'job', 'batch', 'thread', 'flag', 'property', 'attribute', 'imports.7', '%s', 'MB',
              'commit', 'ERROR', 'WARNING', 'RPC', 'upstream', 'chk', 'suspend', 'pagination', 'interrupt', 'Monitor',
              'callback', 'heap', 'payload', 'fingerprint', 'MiB')
# The changed library files, each marked 'imports.76' (commit 1; checks_helpers.py is new; kodi.py came with the fix
# stage: the guide check's interval in the service's settings snapshot).
CHANGED = ['builder.py', 'channels.py', 'checks_helpers.py', 'cqueue.py', 'imports.py', 'jsonrpc.py', 'kodi.py',
           'library.py', 'services.py', 'tasks.py', 'utilities.py', 'xmltv.py', 'xmltvs.py']
# The older test files the release changed (commit 1's deliberate edits; this commit's docs tests) and
# kodi_faithful.py's one docstring line.
EDITED = ['kodi_faithful.py', 'test_imports59_replay_history_e2e.py', 'test_imports71_discovery_saves.py',
          'test_imports71_settings_reads.py', 'test_imports75_dashboard_rows.py', 'test_imports75_guide_safety.py',
          'test_imports75_service_logs.py', 'test_imports71_docs.py', 'test_imports72_docs.py', 'test_imports73_docs.py',
          'test_imports74_docs.py', 'test_imports75_docs.py']
# Each fix's item in the plan and the code it names.
ITEMS = {1: 'M1', 2: 'M2', 3: 'M3', 4: 'M4', 5: 'T1', 6: 'T2', 7: 'T3', 8: 'T4', 9: 'T5', 10: 'T6'}
CODE = {1: 'read_guide', 2: 'load=False', 3: 'Tasks.buildChannels', 4: 'set_attrs', 5: 'chkGuides',
        6: 'Library_Check_Mode', 7: '_waitWhileSuspended', 8: 'requestList', 9: 'autoPagination', 10: 'library.py:162'}
TEST_FILES = ('test_imports76_guide_read.py', 'test_imports76_guide_attrs.py', 'test_imports76_build_batch.py',
              'test_imports76_guide_check.py', 'test_imports76_library_check.py', 'test_imports76_playlist_position.py',
              'test_imports76_docs.py')
# The two settings imports.76 adds; the 115 others hash as at imports.70-75.
NEW_SETTINGS = ('Guide_Check_Interval', 'Library_Check_Mode')
# imports.78 (a deliberate edit): the setting imports.78 adds, left out of this release's hashes (see the test).
IMPORTS78_SETTINGS = ('Imports_Full_Refresh_Hours',)
# The strings imports.76 adds (30912-30915, 33960, 33961) or rewrites (33902, 33923).
NEW_STRINGS = ('30912', '30913', '30914', '30915', '33960', '33961', '33902', '33923')


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _settings():
    return ET.parse(os.path.join(ADDON, 'resources', 'settings.xml')).getroot()  # noqa: S314 -- the add-on's own


def _setting(sid):
    found = [node for node in _settings().iter('setting') if node.get('id') == sid]
    assert len(found) == 1, sid
    return found[0]


def _strings():
    return _read(ADDON, 'resources', 'language', 'resource.language.en_gb', 'strings.po')


def _string(number):
    """The msgid of strings.po's entry #<number>."""
    found = re.findall(r'msgctxt "#%s"\nmsgid "((?:[^"\\]|\\.)*)"' % number, _strings())
    assert len(found) == 1, number
    return found[0]


def _news():
    return _addon().find('.//news').text


# imports.83 (a deliberate edit): imports.76's block left the news (Kodi's 1,500 characters), and its _news_block
# reader went with it; its changelog entry keeps saying it.


def _entry():
    """The imports.76 changelog entry, the pop-up part and the engineering notes."""
    text = _read(ADDON, 'changelog.txt')
    start = text.index('v.%s\n' % VERSION)
    return text[start:text.index('\nv.0.8.0+imports.75\n')]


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
    """The value node of a module-level constant of resources/lib/<filename>, read from its syntax tree."""
    for node in ast.parse(_read(LIB, filename)).body:
        if isinstance(node, ast.Assign) and [getattr(t, 'id', None) for t in node.targets] == [name]:
            return node.value
    raise AssertionError('%s: no %s' % (filename, name))


def _segment(filename, name):
    """The source text of a module-level constant's value."""
    return ast.get_source_segment(_read(LIB, filename), _constant(filename, name))


def count_tests(name):
    """The pytest items a test file holds: each module-level test function, times the values of each parametrize
    (a literal list or tuple, a module-level literal list, tuple, set or dict named there, or sorted() of one).
    Anything else fails loudly, not miscounts."""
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


def test_one_version_everywhere():
    # imports.77 (a deliberate edit): imports.76 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > 76
    # imports.83 (a deliberate edit): imports.76's block left the news; its changelog entry keeps saying it.
    assert 'v%s' % VERSION not in _news()
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    """Kodi shows at most 1,500 characters: imports.76's block leads (at most 1,127, its header line and its newline
    included), imports.75's follows, the last; imports.74's and imports.73's left the news (their changelog entries
    keep saying them).

    imports.77 (a deliberate edit): imports.77's block leads, then imports.76's (unchanged) and imports.75's (still the
    last, as it was).

    imports.78 (a deliberate edit): imports.78's block leads, then imports.77's, imports.76's (unchanged) and
    imports.75's (still the last).

    imports.79 (a deliberate edit): imports.79's block leads, then imports.78's, imports.77's, imports.76's and
    imports.75's.

    imports.80 (a deliberate edit): imports.80's block leads, then imports.79's, imports.78's, imports.77's and
    imports.76's (unchanged, now the last, so without the newline that ended it); imports.75's left the news."""
    news = _news()
    assert len(news) <= NEWS_LIMIT
    # imports.81 (a deliberate edit): imports.81's block leads, before the blocks listed above; none left the news.
    # imports.82 (a deliberate edit): imports.82's block leads, before the blocks listed above; none left the news.
    # imports.83 (a deliberate edit): imports.83's block leads, before the blocks listed above; imports.76's left the news.
    # imports.84 (a deliberate edit): imports.84's block leads, before the blocks listed above; none left the news.
    assert [line for line in news.splitlines() if line.startswith('v0.8.0+imports.')] == [
        'v0.8.0+imports.84', 'v0.8.0+imports.83', 'v0.8.0+imports.82', 'v0.8.0+imports.81', 'v0.8.0+imports.80', 'v0.8.0+imports.79',
        'v0.8.0+imports.78', 'v0.8.0+imports.77']
    assert 'v%s' % VERSION not in news and [line for line in NEWS if line in news] == []
    assert not news.endswith('\n')
    text = _read(ADDON, 'changelog.txt')
    for gone in ('75', '74', '73', '72', '71'):
        assert 'v0.8.0+imports.%s' % gone not in news, gone
        assert text.count('\nv.0.8.0+imports.%s\n' % gone) == 1, gone


def test_the_pop_up_says_what_you_will_notice():
    """The plan's words, above the engineering notes; within the pop-up's limit (test_imports55 holds it at 2,500).
    imports.77 (a deliberate edit): the pop-up part of imports.76's entry, no longer the newest."""
    popup = _entry().split('--- engineering notes ---', 1)[0]
    assert popup == 'v.%s\n%s\n' % (VERSION, '\n'.join(POPUP))
    assert len(popup) < 2500 and popup.count('\nv.') == 0


def test_the_news_and_the_pop_up_name_each_noticeable_change_in_plain_words():
    """Each change the plan says the user will notice is in both; neither holds a code word (the version headers
    aside)."""
    # imports.83 (a deliberate edit): imports.76's block left the news; the pop-up is what is left to read
    for name, text in (('pop-up', '\n'.join(POPUP)),):
        for words in NOTICED:
            assert words in text, (name, words)
        for code in CODE_WORDS:
            assert code not in text, (name, code)


def test_each_fix_is_named_once_with_its_item_and_its_code():
    """The engineering notes ('- 1 ...') and the FORK_NOTES section ('  1. ...') name the ten fixes, each once, each
    with its item in the plan (M1-M4 the memory half, T1-T6 the timing half) and where it lives."""
    for name, text, numbered in (('notes', _notes(), r'- (\d+) '), ('FORK_NOTES', _section(), r'  (\d+)\. ')):
        fixes = _fixes(text, numbered)
        assert sorted(fixes) == list(range(1, 11)), name
        for number, line in fixes.items():
            assert re.match(numbered + re.escape(ITEMS[number]) + r'\b', line), (name, number)
            assert CODE[number] in line, (name, number)
        for item in ITEMS.values():
            assert len([line for line in fixes.values() if re.search(r'\b%s\b' % item, line)]) >= 1, (name, item)


def test_the_engineering_notes_name_the_code_and_the_numbers():
    notes = _notes()
    for words in ('~/.claude/plans/imports76/approved-plan.md', '~/.claude/plans/imports76/design-notes.md',
                  '"Memory + guide timing"', 'Lines as at cf300bee', 'about 100 MB', '10:42',
                  # M1
                  'GUIDE_READ_CHUNK = 64 KB', 'readBytes(0)', 'codecs.getincrementaldecoder', 'XMLPullParser',
                  'HEADER_ATTRS', 'root.remove', "decode(b'', final=True)", "read_error('read_guide', ...)",
                  '_channel_item', "'Icon element missing or malformed'", '_parse_root is gone', 'loadGuide',
                  "_markLoadFailed('loadGuide', ...)", 'cleanStations', '45,077,474 bytes', '22,917 programmes',
                  '5.93-6.87 s', '362-364 MiB', '334.7 MiB', '3.00-3.63 s', '138.7 MiB', '93.7 MiB',
                  'byte-identical', 'Never a plain open()',
                  # M2
                  'Builder.m3u and Builder.xmltv are None', 'XMLTVS(writable=False, m3u=..., load=False)',
                  '_emptyGuide()', 'ValueError', 'test_imports59_build_waits_for_sync',
                  # M3
                  'Tasks.buildChannels(channels, silent=None)', 'CustomQueue._exists',
                  '81 guide reads, 26 renders and writes, 13 import merges', '3 reads, 14 writes, 1 merge', 'pErrors',
                  '_Xdisk', 'disk, disk_channels and disk_programmes', '0.016 s',
                  # M4
                  'elem.attrib', 'rating@system', 'star-rating@system', 'subtitles@type', 'pdc-start', 'resetData()',
                  'renderCleanedFiles', 'F7', '`pres`',
                  # T1
                  "'chkGuides'", 'Guide_Check_Interval', 'GUIDE_CHECK_MAX_H = GUIDE_FILL_BUFFER_S // 3600 // 2 = 6',
                  'guide_check_seconds', 'CustomQueue.waiting', 'queued_build_ids', 'BUILD_JOB_NAMES',
                  "'Builder.buildChannels'", 'chkSettingsChange', 'checks_helpers.py is new',
                  'kodi.py:580 Settings.getCurrentSettings holds Guide_Check_Interval', 'chkChannels when Kodi starts',
                  # T2
                  'Library_Walk_Interval', 'parent="Library_Check_Mode"', '33902 and 33923', '_chkLibraryCheck',
                  'take_library_due', 'Library.IsScanningVideo', 'BUILTIN.isScanning', 'Monitor.onScanFinished',
                  'onCleanFinished', '_onLibraryChanged', 'LIBRARY_SETTLE_S = 60 s',
                  "LIBRARY_DUE_KEY = 'libraryCheck.due'", 'OnUpdate', 'chkLibraryStart', 'Library.publishLibrary',
                  'videolibrary.updateonstartup', 'musiclibrary.updateonstartup', "clrEXTProperty('chkLibrary')",
                  # T3
                  'Builder._waitWhileSuspended', 'BUILD_SUSPEND_WAIT_MAX_SECS = 300', '_waitForImportsSync',
                  '`continue`', "'nothing found'", '04:59:09', 'pInterrupted', 'Recursive_Depth',
                  "'stopped while paused'", "buildFiles' stop sets pInterrupted too (:1215)", ':1085', ':1026',
                  ':1003-1008', 'the first-run autotune waits while the library check is due',
                  # T4, T5, T6
                  "if not items and not limits.get('total',0): return items, limits, errors", '15-minute cache',
                  '`before`', "{'end': -1}", '-1 is never stored', 'Page_Limit', '([type], silent)',
                  "'_start, failed!'",
                  # the rest
                  'Behaviour changes (flagged in the plan)', '- Left out:', '- Limits:', 'the A12 census is unchanged',
                  'Settings 115 -> 117', 'about 0.5 MB', 'parental lock', 'malloc_trim', 'dirty flag',
                  'read_guide(fp, keep=...)', '154 failed, 29 passed', 'the 21 checks of unchanged behaviour',
                  'only plain top-ups are tried again', 'the fix stage added 15 breaks',
                  'at least two per fix', '~/.claude/plans/imports76/proof-run.txt',
                  '~/.claude/plans/imports76/deliberate-breaks.md', 'test_imports75_guide_safety.py',
                  'test_imports59_replay_history_e2e.py', 'test_imports75_dashboard_rows.py',
                  'test_imports75_service_logs.py', 'test_imports71_discovery_saves.py',
                  'test_imports71_settings_reads.py', 'test_imports75_docs.py', 'test_imports74_docs.py',
                  'test_imports73_docs.py', 'test_imports72_docs.py', 'test_imports71_docs.py', 'FaithfulFile',
                  'FaithfulService', 'LoopRig', 'Madrid, UTC, New York and Kolkata', 'no new kind',
                  "FORK_NOTES: 'Guide memory and timing (imports.76)'"):
        assert words in notes, words


def test_fork_notes_has_the_section():
    """After the imports.75 section, before 'Maintenance posture'. Its rollback names the commit to go back to, the one
    live before this release, word for word."""
    text = _read(ROOT, 'FORK_NOTES.md')
    assert text.count(SECTION) == 1
    assert text.index('**Fixes from the 2026-12-02 review (imports.75):**') < text.index(SECTION)
    assert text.index(SECTION) < text.index('**Maintenance posture**')
    section = _section()
    for words in ('- Why:', '- The fixes (lines as at cf300bee;', "- Decisions (the user's, 2026-12-06):",
                  '- Behaviour changes (flagged in the plan):', '- Left out (with reasons):', '- Limits:', '- Tests:',
                  '- Undoing it:', '- Live checks',
                  # why
                  '~/claude-work/kodi-mem', '+106 MB alone', '81 times', '26 times', 'about 520 MB', 'about 92 MB',
                  '10:42', '04:59:09', "'#306: nothing built (nothing found)'", 'Autotune and Predefined',
                  '~/.claude/plans/imports76/approved-plan.md', '~/.claude/plans/imports76/design-notes.md',
                  # the decisions
                  'the scope "Memory + guide timing"', 'defaulting to "When the library changes"',
                  'defaulting to every hour, with a range of 1-6 h', 'built with a workflow',
                  'the dirty flag', 'slimming the hidden data in every programme', 'later build',
                  # the behaviour changes
                  'New default for existing installs', 'about 24 more guide reads a day', 'as many builds a day',
                  'about 2.5-17 minutes for 13 channels', 'channels.json is written once', 'holding the busy flag',
                  'about 0.5 MB', '`pvrparental.enabled` false', 'names `read_guide`', 'the A12 census',
                  'Settings: 117', 'keeps its value',
                  # left out
                  '`malloc_trim`', 'an ld script on this Pi', 'every 15 minutes', 'Batching dashboard edits',
                  'the build filter\'s drift branch', '`BUILTIN.isScanning`\'s `&`', 'an off switch for the guide check',
                  '`read_guide(fp, keep=...)`', 'Declined',
                  # limits
                  'none of the details M4 now keeps', 'memory recorders', 'about 2 x 92 MB', 'On a timer',
                  'about 12 times as often', 'halted batch', 'not in the re-queued list',
                  'Force background service to reload', 'the due mark', 'a music scan even while music is skipped',
                  'Channel Manager preview', 'test_two_identical_batches_are_one_job_and_the_queue_holds_no_builder',
                  'test_two_equal_batch_jobs_merge_in_the_queue', 'Only plain top-ups are tried again',
                  'outlives a reload of the service', "A new install's first offer waits for the first library walk",
                  'a limit there would drop a page already used', '`kodi.py:580` `Settings.getCurrentSettings`',
                  'builds the paths already read', 'the review of 2026-12-06',
                  '`CSettingInt::SetValue`', 'one DEBUG line apart', 'test_imports59_replay_links_sync.py',
                  # tests
                  'FaithfulFile', 'FaithfulService', 'FaithfulMonitor', 'LoopRig', 'rig clock', 'é, € and 🎬',
                  '636 KB', '71.4 MB', '154 failed, 29 passed', 'the 21 checks of unchanged behaviour',
                  'at least two per fix', '~/.claude/plans/imports76/proof-run.txt',
                  '~/.claude/plans/imports76/deliberate-breaks.md', 'imports.76 (a deliberate edit)',
                  'test_each_loader_marks_the_copy_by_itself', 'test_imports73_queue_memory.py',
                  'feature_version=(3, 8)', 'BITOR_REVIEWED', 'Madrid, UTC, New York and Kolkata', 'no new kind',
                  # undoing it and the live checks
                  'move the live copy back to 57c970c6 (imports.75)', 'no data format change',
                  'imports.75 ignores the two new setting ids', 'choose "On a timer"',
                  "'v0.8.0+imports.76 installed'", 'no add-on ERROR line follows', 'checks_helpers.cpython-313.pyc',
                  "kodi.bin's start", 'about 3600 s each hour', '`chkLibrary` stays empty in the default mode',
                  'at least 11 h ahead', '`rating system=`', 'about 72 hours',
                  'both new settings are visible in Miscellaneous, Expert Options', 'A next-day log check follows'):
        assert words in section, words


def test_the_numbers_the_docs_give_are_the_codes():
    """The 64 KB pieces, the pause's 300 s (5 minutes), the minute after a scan, the 1-6 hour range (its maximum, half
    the guide's 12-hour fill buffer) and the settings' labels, defaults and range, as the code, settings.xml and
    strings.po have them."""
    notes, section, popup = _notes(), _section(), '\n'.join(POPUP)
    assert _segment('xmltv.py', 'GUIDE_READ_CHUNK') == '64 * 1024'
    assert 'GUIDE_READ_CHUNK = 64 KB' in notes and '`GUIDE_READ_CHUNK` = 64 KB' in section
    assert _segment('builder.py', 'BUILD_SUSPEND_WAIT_MAX_SECS') == '300'
    assert 'BUILD_SUSPEND_WAIT_MAX_SECS = 300' in notes and '`BUILD_SUSPEND_WAIT_MAX_SECS = 300`' in section
    assert 'up to 5 minutes' in popup and 300 == 5 * 60
    assert checks_helpers.LIBRARY_SETTLE_S == 60 and 'about a minute after' in popup
    assert 'LIBRARY_SETTLE_S = 60 s' in notes and '`LIBRARY_SETTLE_S` = 60 s' in section
    assert checks_helpers.LIBRARY_DUE_KEY == 'libraryCheck.due'
    assert _segment('checks_helpers.py', 'GUIDE_CHECK_MAX_H') == 'clock_helpers.GUIDE_FILL_BUFFER_S // 3600 // 2'
    assert clock_helpers.GUIDE_FILL_BUFFER_S == 12 * 3600 and checks_helpers.GUIDE_CHECK_MAX_H == 6
    guide = _setting('Guide_Check_Interval')
    assert (guide.get('type'), guide.find('default').text) == ('integer', '1')
    assert [guide.find('constraints/%s' % k).text for k in ('minimum', 'step', 'maximum')] == ['1', '1', '6']
    assert guide.find('control').get('type') == 'slider'
    assert 'New setting "%s": 1 to 6, default 1.' % _string(guide.get('label')) in popup
    assert '1-6, default 1' in notes and '1-6, default 1' in section
    mode = _setting('Library_Check_Mode')
    assert (mode.get('type'), mode.find('default').text, mode.find('control').get('type')) == ('integer', '0', 'spinner')
    options = [(o.get('label'), o.text) for o in mode.iter('option')]
    assert options == [('30914', '0'), ('30915', '1')]
    assert 'New setting "%s": "%s" (the default) or "%s"' % (
        _string(mode.get('label')), _string('30914'), _string('30915')) in popup
    walk = _setting('Library_Walk_Interval')
    assert walk.get('parent') == 'Library_Check_Mode'
    assert [(c.get('setting'), c.text) for c in walk.iter('condition')] == [('Library_Check_Mode', '1')]
    assert '"%s" then shows again' % _string(walk.get('label')) in popup
    for number, label in (('30912', 'Guide check (hours)'), ('30913', 'Library check'),
                          ('30914', 'When the library changes'), ('30915', 'On a timer')):
        assert _string(number) == label, number
    assert _string('30111') == 'Expert Options' and _string('30000') == 'Miscellaneous'
    assert 'in Miscellaneous, Expert Options' in popup


def test_the_counts_in_the_docs_agree():
    """The engineering notes and the FORK_NOTES section give the same numbers, and the test files hold them."""
    notes, section = _notes(), _section()
    assert sorted(name for name in os.listdir(HERE) if name.startswith('test_imports76_')) == sorted(TEST_FILES)
    for name in TEST_FILES:
        found = [re.search(re.escape(name) + r'`? \((\d+)\)', text) for text in (notes, section)]
        assert all(found) and found[0].group(1) == found[1].group(1) == str(count_tests(name)), name
    total = sum(count_tests(name) for name in TEST_FILES if name != 'test_imports76_docs.py')
    for text in (notes, section):
        assert re.search(r'\(\d+\): (\d+) tests that run the real fork code', text).group(1) == str(total)
    for pattern in (r'(\d+) pytest in the Madrid', r'(\d+) deliberate breaks', r'(\d+) failed, (\d+) passed',
                    r'(\d+) caught, (\d+) equivalent', r'(\d+) of the fixes', r'(\d+) of the docs',
                    r'the (\d+) checks of unchanged behaviour'):
        assert re.search(pattern, notes).groups() == re.search(pattern, section).groups(), pattern
    caught, equivalent = (int(n) for n in re.search(r'(\d+) caught, (\d+) equivalent', notes).groups())
    breaks = int(re.search(r'(\d+) deliberate breaks', notes).group(1))
    fixes, docs = (int(re.search(pattern, notes).group(1)) for pattern in (r'(\d+) of the fixes', r'(\d+) of the docs'))
    assert caught + equivalent == breaks == fixes + docs and docs >= 15 and fixes == 102 and equivalent == 1
    for placeholder in ('DOCS_COUNT', 'SUITE_COUNT', 'BREAK_COUNT', 'DOCBREAK_COUNT', 'CAUGHT_COUNT'):
        assert placeholder not in notes + section


def test_the_settings_are_the_two_new_ones():
    """imports.76 adds Guide_Check_Interval and Library_Check_Mode and changes no other setting: the (id, type,
    default) of each of the 117 settings hash as here, and the 115 others as at imports.70-75, so a rollback needs no
    settings migration (imports.75 ignores the two new ids).

    imports.78 (a deliberate edit): imports.78 adds Imports_Full_Refresh_Hours (IMPORTS78_SETTINGS); it is left out
    of both hashes, so this release's 117 and the 115 others still hash as they did."""
    rows, others = [], []
    for node in _settings().iter('setting'):
        if node.get('id') in IMPORTS78_SETTINGS: continue
        default = node.find('default')
        row = '%s|%s|%s' % (node.get('id'), node.get('type'), (default.text or '') if default is not None else '')
        rows.append(row)
        if node.get('id') not in NEW_SETTINGS: others.append(row)
    digest = hashlib.sha256('\n'.join(sorted(rows)).encode('utf-8')).hexdigest()
    assert (len(rows), digest) == (117, '0a076249f51c5b78d5fc8101a3911470d8ab73d1b42254bd8c6cc2a5203b44eb')
    digest = hashlib.sha256('\n'.join(sorted(others)).encode('utf-8')).hexdigest()
    assert (len(others), digest) == (115, 'c9ee9ecbbdd28acc9eff53f061d6c6a58fcfd428f20f276b520137d8ce542801')
    assert sorted(set(rows) - set(others)) == ['Guide_Check_Interval|integer|1', 'Library_Check_Mode|integer|0']


IPV4 = re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\.?\d)')    # also one that ends a sentence
WEB  = re.compile(r'(?i)\b(?:https?|ftp)://|\bwww\.')
SECRET = re.compile(r'(?i)\bpass(?:word|wd)\b|\bpin\b|\bsecret|\btoken|\bapi_?key')
HOME = re.compile('/' + '(?:home|root|Users)' + '/')    # built so this file holds no such path


def marked_lines(text, marker='imports.76'):
    """{line number: text} of each run of comment lines naming the release, with the line after it."""
    found, lines = {}, text.splitlines()
    for at, line in enumerate(lines):
        if marker not in line: continue
        first, last = at, at
        while first > 0 and lines[first - 1].strip().startswith('#'): first -= 1
        while last + 1 < len(lines) and lines[last + 1].strip().startswith('#'): last += 1
        found[at + 1] = '\n'.join(lines[first:last + 2])
    return found


def release_spots(text, marker='imports.76'):
    """{label: text} of what the release wrote into a test file it changed: each run of comment lines naming it (with
    the line after it) and each docstring naming it (the module's, a class's or a function's)."""
    found = {'line %d' % at: spot for at, spot in marked_lines(text, marker).items()}
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc and marker in doc: found['docstring of %s' % getattr(node, 'name', 'the module')] = doc
    return found


def release_texts():
    """({name: text} of the prose, {name: text} of the code) imports.76 wrote: its news block, its changelog entry,
    its FORK_NOTES section, its lines in the library (each comment run naming the release, with the line after it),
    its comments in settings.xml and its strings in strings.po; its test files and its spots in the test files it
    changed (kodi_faithful.py's docstring line among them)."""
    # imports.83 (a deliberate edit): imports.76's block left the news; the news as it is now is scanned instead
    prose = {'news': _news(), 'changelog': _entry(), 'FORK_NOTES': _section()}
    for name in CHANGED:
        for at, text in marked_lines(_read(LIB, name)).items(): prose['%s:%d' % (name, at)] = text
    settings = _read(ADDON, 'resources', 'settings.xml')
    for at, comment in enumerate(c for c in re.findall(r'<!--(.*?)-->', settings, re.S) if 'imports.76' in c):
        prose['settings.xml comment %d' % (at + 1)] = comment
    for number in NEW_STRINGS: prose['strings.po #%s' % number] = _string(number)
    code = {}
    for name in sorted(os.listdir(HERE)):
        if name.startswith('test_imports76_') and name.endswith('.py'): code[name] = _read(HERE, name)
    for name in EDITED:
        for label, text in release_spots(_read(HERE, name)).items(): code['%s, %s' % (name, label)] = text
    return prose, code


def test_no_address_web_address_credential_or_home_path():
    """The repo is public: no address, web address, home path or credential word in what imports.76 wrote (the
    credential words in the prose, the library lines, the settings' comments and the strings; test code names its own
    rigs freely)."""
    prose, code = release_texts()
    assert {'news', 'changelog', 'FORK_NOTES'} <= set(prose)
    assert len([name for name in prose if name.startswith('settings.xml comment')]) == 3
    assert {name.split(':')[0] for name in prose if ':' in name} == set(CHANGED)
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
    assert IPV4.findall('at %s and 0.8.0+imports.76, then at %s.' % (address, address)) == [address, address]
    assert IPV4.findall('45,077,474 bytes, 5.93-6.87 s, IPTV Simple 21.10.2, Python 3.13, Kodi 21.3') == []
    assert WEB.findall('see %sx and %sy' % tuple(web)) == web
    assert HOME.findall('in %sx' % home) == [home]
    assert SECRET.findall('the PIN, a password') == ['PIN', 'password']
    tagged = 'x = 1\n# madteevee (imports fork, imports.76): see %s\n# more\ny = 2\nz = 3\n' % (web[0] + 'x')
    assert marked_lines(tagged) == {2: '# madteevee (imports fork, imports.76): see %sx\n# more\ny = 2' % web[0]}
    edited = ('def test_x():\n    """imports.76 (a deliberate edit): at %s."""\n    return 1\n\n\n'
              'def test_y():\n    """Older, at %s."""\n') % (home, address)
    spots = release_spots(edited)
    assert sorted(spots) == ['docstring of test_x', 'line 2']
    assert [HOME.findall(text) for text in spots.values()] == [[home], [home]]
    assert not [text for text in spots.values() if IPV4.findall(text)]     # test_y names no release: not scanned
    numbered = '- 1 M1 one\n  - 2 not a fix\n- 2 M2 two\n'
    assert _fixes(numbered, r'- (\d+) ') == {1: '- 1 M1 one', 2: '- 2 M2 two'}
    assert _string('30912') == 'Guide check (hours)'


def test_only_the_changed_files_name_the_release():
    """The release's code is in the thirteen library files commit 1 changed (checks_helpers.py new): the only library
    files that name imports.76, and they still parse as Python 3.8."""
    marked = [name for name in _library() if 'imports.76' in _read(LIB, name)]
    assert marked == sorted(CHANGED)
    for name in CHANGED: ast.parse(_read(LIB, name), feature_version=(3, 8))
