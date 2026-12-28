# -*- coding: utf-8 -*-
"""imports.75: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift: one version in addon.xml, the news header and the changelog header;
the news within Kodi's limit, imports.75's block first (at most 380 characters with its header line and its newline:
what imports.74's and imports.73's blocks leave of Kodi's 1,500), then imports.74's and imports.73's (imports.72's
left it); the changelog pop-up (test_imports55 keeps its 2,500 limit) and the news saying in plain words what the user
will notice, with no code words; the engineering notes and the FORK_NOTES section naming the recordings entries (R)
and each of the twelve fixes once, with its finding in the 2026-12-02 review and its code; the FORK_NOTES section with
why, the fixes, the user's decisions, the behaviour changes, the left-out list, the limits, the tests, undoing it and
the live checks; the numbers the docs give for the code (the web server's pauses, the guide's limit, the error line's
length) read from the code; the counts in the docs agreeing with each other and with the test files. No setting
changes (a rollback needs no settings migration); imports.75 is marked in the twenty-five changed library files only
(the media parsers included), which parse as Python 3.8; no address, web address, home path or credential in any of
it, in the release's tests, or in what it wrote into the code and into the tests it changed.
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

VERSION = '0.8.0+imports.75'
SECTION = '**Fixes from the 2026-12-02 review (imports.75):**'
# Kodi shows at most 1,500 characters of news; imports.74's and imports.73's blocks (the last without a newline) take
# 1,120 of them, so imports.75's block, its header line and its newline included, may take at most 380.
NEWS_LIMIT, BLOCK_LIMIT = 1500, 380

# The plan's 'What you'll notice', in plain words: the news ...
NEWS = (
    "- Fixed: changes to your own channels in the dashboard's rows now reach the TV, and one switched back on there "
    'carries on with its episodes.',
    "- Fixed: a channel list or TV guide that can't be read is kept as it is and noted in Kodi's log, instead of being "
    'emptied.',
    '- Changed: "Add to Recordings" and "Remove Recording" are gone from the PseudoTV Live menu.',
)
# ... and the changelog pop-up, shown once after the update.
POPUP = (
    '- Changed: "Add to Recordings" and "Remove Recording" are gone from the PseudoTV Live menu.',
    "- Fixed: changes to your own channels in the dashboard's rows (the number, the name, switching a channel back on, "
    'dragging rows into a new order) now reach the TV within a few minutes, with a short "Building (syncing imports)" '
    'bar on screen for each channel built. Before, they waited for the next library check or a Kodi restart. Dragging '
    'many rows means one build per channel in the background. Saving again while those builds still run is fine: the '
    'newer change is kept and built next.',
    '- Fixed: in the web dashboard (its rows and its Edit window), a channel switched back on carries on with its '
    'episodes where it left off, and so does one renamed or renumbered while its guide is empty; its guide is filled in '
    "from where its old guide ended, as the usual top-up does. Before, it started again at episode 1 (Kodi's own "
    'Channel Manager still does that). Switching a channel off in the Edit window no longer marks it to be built again '
    'from scratch.',
    '- Fixed: an accented letter (Séptima, Español...) can no longer make the channel list read as empty.',
    "- Fixed: a channel list or TV guide that can't be read is kept as it is, with the guide's replay history, and "
    "noted in Kodi's log. Before, it could be treated as empty and saved over. Until it reads again, no channel is "
    'built and the guide stops updating; repairing or deleting the file ends it.',
    '- Fixed: hidden data in guide descriptions, including those from internet guide sources, can no longer run code.',
    "- Fixed: if the add-on's web server (the dashboard) ever fails to start, it tries again by itself: after 30 "
    'seconds, 1, 2 and 4 minutes, then every 5 minutes. Meanwhile its status says Offline.',
    '- Fixed: a busy moment while the add-on checks whether a playlist file was edited, or a brief error answer from '
    'Kodi, no longer starts a channel again at episode 1.',
    "- Fixed: rare problems now leave a line in Kodi's log even with debug logging off: a channel that can't be built "
    "(once per channel and reason), Kodi's error answers (one line per kind), the web server failing and recovering, "
    'and saves that were refused.',
)
# What the user will notice (the plan), each in the news and in the pop-up.
NOTICED = ('your own channels', "dashboard's rows", 'reach the TV', 'switched back on', 'carries on with its episodes',
           'channel list or TV guide', "can't be read", 'kept as it is', "noted in Kodi's log", '"Add to Recordings"',
           '"Remove Recording"', 'gone from the PseudoTV Live menu')
# Words a non-developer should not meet in the news or the pop-up.
CODE_WORDS = ('.py', '_', 'cache', 'Cache', 'JSON', 'json', 'XML', 'xml', 'pickle', 'HTTP', 'except', 'Exception',
              'SystemExit', 'upstream', 'imports.7', 'flag', 'thread', '%s', 'MB', 'commit', 'ERROR', 'WARNING', 'UTF',
              'metadata', 'Builder', 'RPC', 'M3U', 'm3u', 'notice', 'loadFailed', 'chkChanged', 'B2', 'E7', 'A8',
              'kick', 'merge', 'payload')
# The changed library files, each marked 'imports.75' (the plan's appendix; the media parsers are in a folder of
# their own; filter_helpers.py's comment came with the fix stage of 2026-12-05).
CHANGED = ['builder.py', 'cache.py', 'channels.py', 'cleanup_helpers.py', 'default.py', 'fileaccess.py', 'filter_helpers.py', 'imports.py',
           'jsonrpc.py', 'kodi.py', 'm3u.py', 'parsers/AVIParser.py', 'parsers/FLVParser.py', 'parsers/MKVParser.py',
           'parsers/NFOParser.py', 'parsers/TSParser.py', 'plugin.py', 'renderers.py', 'server.py', 'tasks.py',
           'variables.py', 'writer_lock.py', 'xmltv.py', 'xmltvs.py', 'xsp.py']
# The older test files the release changed (commit 1's deliberate edits; this commit's docs tests).
EDITED = ['test_imports30_metadata_fast_path.py', 'test_imports33_disable_cleanup.py',
          'test_imports37_value_diff_classification.py', 'test_imports62_restart_glue.py',
          'test_imports69_channels_commit.py', 'test_imports70_replay_end.py', 'test_renderers.py',
          'test_imports71_docs.py', 'test_imports72_docs.py', 'test_imports73_docs.py', 'test_imports74_docs.py',
          'test_imports59_build_waits_for_sync.py']
# Each fix's finding in the review's notes, the report's item (or appendix item) and the code it names.
FINDINGS = {1: ('B2', 'B2-d'), 2: ('E2', 'E4'), 3: ('F1',), 4: ('E3',), 5: ('A8',), 6: ('E9',), 7: ('E1',),
            8: ('F2', 'E8'), 9: ('E5',), 10: ('E6',), 11: ('E7', 'E7b'), 12: ('A10',)}
REPORT = {1: 'item 2', 2: 'item 3', 3: 'item 4', 4: 'item 5', 5: 'item 6', 6: 'item 7', 7: 'item 8', 8: 'item 11',
          9: 'item 19', 10: 'appendix item 17', 11: 'appendix item 18', 12: 'appendix item 21'}
CODE = {1: 'metadata_changed', 2: 'VFSFile', 3: '_PlainUnpickler', 4: '_XML_ILLEGAL', 5: 'HTTP_RETRY_STEPS_MAX',
        6: 'getChecked', 7: 'noticeFailure', 8: 'GUIDE_SIZE_LIMIT', 9: '_noticeError', 10: 'setChannels',
        11: 'requestList', 12: 'except Exception:'}
TEST_FILES = ('test_imports75_file_reads.py', 'test_imports75_guide_safety.py', 'test_imports75_payload.py',
              'test_imports75_dashboard_rows.py', 'test_imports75_service_logs.py', 'test_imports75_quiet_failures.py',
              'test_imports75_docs.py')
FAITHFUL_START = '# ' + '=' * 64 + ' imports.75: files as Kodi 21.3 reads them\n'
FAITHFUL_END   = '# ' + '=' * 64 + ' imports.72: text as Kodi 21.3 draws it\n'


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _news():
    return _addon().find('.//news').text


# imports.80 (a deliberate edit): imports.75's block left the news (Kodi's 1,500 characters), and its _news_block
# reader went with it; its changelog entry keeps saying it.


def _entry():
    """The imports.75 changelog entry, the pop-up part and the engineering notes."""
    text = _read(ADDON, 'changelog.txt')
    start = text.index('v.%s\n' % VERSION)
    return text[start:text.index('\nv.0.8.0+imports.74\n')]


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
    """The value of a module-level constant of resources/lib/<filename>, read from its syntax tree."""
    for node in ast.parse(_read(LIB, filename)).body:
        if isinstance(node, ast.Assign) and [getattr(t, 'id', None) for t in node.targets] == [name]:
            return node.value
    raise AssertionError('%s: no %s' % (filename, name))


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
    # imports.76 (a deliberate edit): imports.75 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    # imports.80 (a deliberate edit): imports.75's block left the news; its changelog entry keeps saying it.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > 75
    assert 'v%s' % VERSION not in _news()
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    """Kodi shows at most 1,500 characters: imports.75's block leads (at most 380, its header line and its newline
    included), imports.74's and imports.73's follow; imports.72's and imports.71's left the news (their changelog
    entries keep saying them).

    imports.76 (a deliberate edit): imports.76's block leads, then imports.75's (unchanged, now the last, so without
    the newline that ended it); imports.74's and imports.73's left the news too.

    imports.77 (a deliberate edit): imports.77's block leads, then imports.76's and imports.75's (still the last).

    imports.78 (a deliberate edit): imports.78's block leads, then imports.77's, imports.76's and imports.75's (still
    the last).

    imports.79 (a deliberate edit): imports.79's block leads, then imports.78's, imports.77's, imports.76's and
    imports.75's.

    imports.80 (a deliberate edit): imports.80's block leads, then imports.79's, imports.78's, imports.77's and
    imports.76's; imports.75's left the news, so none of its news lines is there; its words are read from the pop-up
    part of its changelog entry (test_the_pop_up_says_what_you_will_notice pins it word for word)."""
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
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1
    for gone in ('74', '73', '72', '71'):
        assert 'v0.8.0+imports.%s' % gone not in news, gone
        assert text.count('\nv.0.8.0+imports.%s\n' % gone) == 1, gone


def test_the_pop_up_says_what_you_will_notice():
    """The plan's words, above the engineering notes; within the pop-up's limit (test_imports55 holds it at 2,500).
    imports.76 (a deliberate edit): the pop-up part of imports.75's entry, no longer the newest."""
    popup = _entry().split('--- engineering notes ---', 1)[0]
    assert popup == 'v.%s\n%s\n' % (VERSION, '\n'.join(POPUP))
    assert len(popup) < 2500 and popup.count('\nv.') == 0


def test_the_news_and_the_pop_up_name_each_noticeable_change_in_plain_words():
    """Each change the plan says the user will notice is in both; neither holds a code word (the version headers
    aside).

    imports.80 (a deliberate edit): imports.75's block left the news, so the pop-up (its changelog entry's, pinned word
    for word by test_the_pop_up_says_what_you_will_notice) is what is left to read."""
    for name, text in (('pop-up', '\n'.join(POPUP)),):
        for words in NOTICED:
            assert words in text, (name, words)
        for code in CODE_WORDS:
            assert code not in text, (name, code)


def test_each_fix_is_named_once_with_its_finding_and_its_code():
    """The engineering notes ('- R ...', '- 1 ...') and the FORK_NOTES section ('  R. ...', '  1. ...') name the
    recordings entries and the twelve fixes, each once, each fix with its finding in the review's notes, the
    report's item and where it lives."""
    for name, text, numbered, letter in (('notes', _notes(), r'- (\d+) ', '- R '),
                                         ('FORK_NOTES', _section(), r'  (\d+)\. ', '  R. ')):
        fixes = _fixes(text, numbered)
        assert sorted(fixes) == list(range(1, 13)), name
        for number, line in fixes.items():
            for finding in FINDINGS[number]:
                assert re.search(r'\b%s\b' % re.escape(finding), line), (name, number, finding)
            assert re.search(r"the report's %s\b" % re.escape(REPORT[number]), line), (name, number)
            assert CODE[number] in line, (name, number)
        recordings = [line for line in text.splitlines() if line.startswith(letter)]
        assert len(recordings) == 1, name
        for words in ('context_record.py', '30115', '30117', '"Add to Recordings"', '"Remove Recording"', 'to-do',
                      'stay, unused'):
            assert words in recordings[0], (name, words)


def test_the_engineering_notes_name_the_code_and_the_numbers():
    notes = _notes()
    for words in ('3b17d4c2', '~/claude-work/codereview/report.md', '~/.claude/plans/imports75/approved-plan.md',
                  'Lines as at 7f919eb7', 'the small version the user chose on 2026-12-04',
                  '0 PseudoTV recordings on the box', '/imports/channel/edit.json', '/imports/refresh.json',
                  'defer_kick', "set_kick(PROPERTIES, 'all')", '/channels/add.json', '/channels/edit.json',
                  "edited_keys = actually_changed minus 'enabled'", '__needsUpdate', '__hasChanged', '__addStation',
                  'escalated to changed=True', "read().split('\\n')", 'readBytes', '1 chance in 128', 'parseString',
                  'getPVRInstanceSettings', 'M3U.loadFailed', '_filterChannelsNeedingBuild', 'Restricting Globals',
                  'FileAccess.loadPlainPICKLE', 'plain=True', 'Globals._stripPlotPayload', '5,615',
                  'U+FFFE and U+FFFF', 'XMLTVS.loadFailed', '_markLoadFailed', 'read_programmes',
                  'chkImports skips the whole cycle', 'renderCleanedFiles', 'min(HTTP_RETRY_STEPS_MAX = 20, 2 ** failed)',
                  'server_close()', "'run, http server started after %d failed attempts'", '(ok, value)',
                  'Settings.getCacheSettingChecked', "can't read the stored fingerprint of %s now",
                  'this call is given up', "'buildChannels, [%s] #%s: nothing built (%s); written once per session'",
                  "'playlist missing'", "'request failed'", "'nothing found'", 'pRequestFailed',
                  'write_atomic(..., size_limit=None)', 'os.replace', 'about 1.7 MB',
                  "'sendJSON, Kodi answered %s with error %s (%s); written once per session'",
                  'the first 60 characters', 'never its data',
                  "'setChannels, the merge failed (%s); nothing written'", 'COMMIT_NOTHING',
                  "'[%s] requestList, the request failed: %s'", 'detectRPCCrash', 'Tasks.chkCrash',
                  "cannot access local variable 'items'", "if errors.get('message'): return items, limits, errors",
                  'SystemExit', 'Behaviour changes (flagged in the plan)', '- Left out:', '- Limits:',
                  'M3U.cleanSelf fails open only when the import lookup raises', 'drift branch', 'compare-and-set', 'as_read',
                  'Globals._dropPlotPayloads', 'pInterrupted', "Kodi's Channel Manager is unchanged",
                  '192 failed, 37 passed', 'the 18 checks of unchanged behaviour', 'at least three per fix',
                  '~/.claude/plans/imports75/proof-run.txt', '~/.claude/plans/imports75/deliberate-breaks.md',
                  'test_imports62_restart_glue.py', 'test_imports30_metadata_fast_path.py',
                  'test_imports37_value_diff_classification.py', 'test_renderers.py',
                  'test_imports33_disable_cleanup.py', 'test_imports69_channels_commit.py',
                  'test_imports70_replay_end.py', 'test_imports74_docs.py', 'test_imports73_docs.py',
                  'test_imports72_docs.py', 'test_imports71_docs.py', 'FaithfulFile', 'FaithfulService', '43.6 MB',
                  'byte-identical', 'Madrid, UTC, New York and Kolkata', 'no new kind',
                  "FORK_NOTES: 'Fixes from the 2026-12-02 review (imports.75)'"):
        assert words in notes, words


def test_fork_notes_has_the_section():
    """After the imports.74 section, before 'Maintenance posture'. Its rollback names the commit to go back to, the one
    live before this release, word for word."""
    text = _read(ROOT, 'FORK_NOTES.md')
    assert text.count(SECTION) == 1
    assert text.index('**Fixes taken from the original project (imports.74):**') < text.index(SECTION)
    assert text.index(SECTION) < text.index('**Maintenance posture**')
    section = _section()
    for words in ('- Why:', '- The fixes', "- Decisions (the user's, 2026-12-04):", '- Behaviour changes', '- Left out',
                  '- Limits:', '- Tests:', '- Undoing it:', '- Live checks', '3b17d4c2', '~/claude-work/codereview/',
                  'report.md', '54 confirmed, 3 refuted', 'lines as at 7f919eb7',
                  '~/.claude/plans/imports75/approved-plan.md',
                  # the decisions
                  'the small version', 'remove both recordings entries', 'continues its episodes where it left off',
                  'B2-d', "the Builder's fall-through instead of the escalation", 'E7b', 'built with a workflow',
                  'InputStream Adaptive upgrade is not part of this release and is planned later',
                  # the behaviour changes
                  'about 2-4 minutes of background work for 13', 'fills the time since its old guide ended',
                  'the hourly import sync skips', "delete, disable and renumber don't rewrite that file",
                  'the replay history is kept, but the guide stops updating', 'Media-length readers',
                  '100 MB whatever the channel count', 'Offline at Kodi exit', 'always-written lines', '(B4)',
                  'no longer swallowed in 17 places', 'compare-and-set', "Kodi's own Channel Manager is unchanged", 'no longer moves the stored playlist position',
                  # left out
                  'a blank name or path refused', '"Hard reset EPG DB"', 'E3 part 4', 'imports.76',
                  'The busy flags plan', 'Batching many own-channel re-renders', 'EpgPrewarm', '(E11)',
                  'The InputStream Adaptive upgrade',
                  # limits
                  'M3U.cleanSelf', 'drift branch', 'once per kick', 'build a flagged channel twice',
                  'up to 15 minutes', 'would be refused', '+0.41 s, +21%', 'isprintable()', 'S110 7 -> 8',
                  'kodi_not_closing',
                  # tests
                  'FaithfulFile', 'install_files', 'MyHandler.do_POST', 'FaithfulService', 'FaithfulMonitor',
                  '192 failed, 37 passed', 'the 18 checks of unchanged behaviour', 'at least three per fix',
                  '~/.claude/plans/imports75/proof-run.txt', '~/.claude/plans/imports75/deliberate-breaks.md',
                  'test_only_the_watcher_writes_always_on_lines', 'feature_version=(3, 8)', 'BITOR_REVIEWED',
                  'Madrid, UTC, New York and Kolkata', 'no new kind',
                  # undoing it and the live checks
                  'move the live copy back to fc16f9e9 (imports.74)', '115 setting definitions are unchanged',
                  "'v0.8.0+imports.75 installed'", 'no add-on ERROR line follows', 'server.cpython-313.pyc',
                  "kodi.bin's start", 'the recordings entries are gone',
                  'rename one own channel in its row and Save', 'A next-day log check follows'):
        assert words in section, words


def test_the_numbers_the_docs_give_are_the_codes():
    """The web server's pauses (the pop-up, the notes and the section: 30 s, 1, 2 and 4 min, then every 5 min) are
    min(HTTP_RETRY_STEPS_MAX, 2 ** failed) waits of 15 s; the guide's limit is the 100 MB hard cap; Kodi's error line
    keeps the first 60 characters of its message."""
    steps_max = _constant('server.py', 'HTTP_RETRY_STEPS_MAX')
    assert isinstance(steps_max, ast.Constant) and steps_max.value == 20
    server = _read(LIB, 'server.py')
    assert 'steps = min(HTTP_RETRY_STEPS_MAX, 2 ** failed)' in server
    assert 'if self.service._shutdown(15): return True' in server
    assert [min(steps_max.value, 2 ** failed) * 15 for failed in range(1, 7)] == [30, 60, 120, 240, 300, 300]
    for text in ('\n'.join(POPUP), _notes(), _section()):
        assert re.search(r'30 s(?:econds)?, 1, 2 and 4 min(?:utes)?, then every 5 min', text)
    cap = _constant('renderers.py', '_WRITE_ATOMIC_HARD_CAP_BYTES')
    assert ast.get_source_segment(_read(LIB, 'renderers.py'), cap) == '100 * 1024 * 1024'
    assert ast.get_source_segment(_read(LIB, 'renderers.py'), _constant('renderers.py', 'GUIDE_SIZE_LIMIT')) == \
        '_WRITE_ATOMIC_HARD_CAP_BYTES'
    assert 'GUIDE_SIZE_LIMIT = 100 MB' in _notes() and 'the 100 MB hard cap' in _section()
    assert "message = message[:60] if isinstance(message, str) else ''" in _read(LIB, 'jsonrpc.py')
    assert 'the first 60 characters' in _notes() and 'the first 60 characters' in _section()


def test_the_counts_in_the_docs_agree():
    """The engineering notes and the FORK_NOTES section give the same numbers, and the test files hold them."""
    notes, section = _notes(), _section()
    assert sorted(name for name in os.listdir(HERE) if name.startswith('test_imports75_')) == sorted(TEST_FILES)
    for name in TEST_FILES:
        found = [re.search(re.escape(name) + r'`? \((\d+)\)', text) for text in (notes, section)]
        assert all(found) and found[0].group(1) == found[1].group(1) == str(count_tests(name)), name
    total = sum(count_tests(name) for name in TEST_FILES if name != 'test_imports75_docs.py')
    for text in (notes, section):
        assert re.search(r'\(\d+\): (\d+) tests that run the real fork code', text).group(1) == str(total)
    for pattern in (r'(\d+) pytest in the Madrid', r'(\d+) deliberate breaks', r'(\d+) failed, (\d+) passed',
                    r'(\d+) caught, (\d+) equivalent', r'(\d+) of the fixes', r'(\d+) of the docs'):
        assert re.search(pattern, notes).groups() == re.search(pattern, section).groups(), pattern
    caught, equivalent = (int(n) for n in re.search(r'(\d+) caught, (\d+) equivalent', notes).groups())
    breaks = int(re.search(r'(\d+) deliberate breaks', notes).group(1))
    fixes, docs = (int(re.search(pattern, notes).group(1)) for pattern in (r'(\d+) of the fixes', r'(\d+) of the docs'))
    assert caught + equivalent == breaks == fixes + docs and docs >= 15
    for placeholder in ('DOCS_COUNT', 'SUITE_COUNT', 'BREAK_COUNT'): assert placeholder not in notes + section


# imports.76 (a deliberate edit): the two settings imports.76 adds (see the test below).
IMPORTS76_SETTINGS = ('Guide_Check_Interval', 'Library_Check_Mode')
# imports.78 (a deliberate edit): the setting imports.78 adds (see the test below).
IMPORTS78_SETTINGS = ('Imports_Full_Refresh_Hours',)


def test_the_setting_definitions_are_unchanged():
    """imports.75 changes no setting: the (id, type, default) of each of the 115 settings hash as at imports.70-74, so
    a rollback needs no settings migration.

    imports.76 (a deliberate edit): imports.76 adds two settings, Guide_Check_Interval and Library_Check_Mode
    (IMPORTS76_SETTINGS); they are left out here, so the other 115 still hash as this release left them.

    imports.78 (a deliberate edit): imports.78 adds one setting, Imports_Full_Refresh_Hours (IMPORTS78_SETTINGS);
    it is left out here too, so the same 115 still hash as this release left them.
    """
    rows = []
    for node in ET.parse(os.path.join(ADDON, 'resources', 'settings.xml')).iter('setting'):  # noqa: S314 -- the add-on's own
        default = node.find('default')
        text = (default.text or '') if default is not None else ''
        if node.get('id') in IMPORTS76_SETTINGS + IMPORTS78_SETTINGS: continue
        rows.append('%s|%s|%s' % (node.get('id'), node.get('type'), text))
    digest = hashlib.sha256('\n'.join(sorted(rows)).encode('utf-8')).hexdigest()
    assert (len(rows), digest) == (115, 'c9ee9ecbbdd28acc9eff53f061d6c6a58fcfd428f20f276b520137d8ce542801')


IPV4 = re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\.?\d)')    # also one that ends a sentence
WEB  = re.compile(r'(?i)\b(?:https?|ftp)://|\bwww\.')
SECRET = re.compile(r'(?i)\bpass(?:word|wd)\b|\bpin\b|\bsecret|\btoken|\bapi_?key')
HOME = re.compile('/' + '(?:home|root|Users)' + '/')    # built so this file holds no such path


def marked_lines(text, marker='imports.75'):
    """{line number: text} of each run of comment lines naming the release, with the line after it."""
    found, lines = {}, text.splitlines()
    for at, line in enumerate(lines):
        if marker not in line: continue
        first, last = at, at
        while first > 0 and lines[first - 1].strip().startswith('#'): first -= 1
        while last + 1 < len(lines) and lines[last + 1].strip().startswith('#'): last += 1
        found[at + 1] = '\n'.join(lines[first:last + 2])
    return found


def release_spots(text, marker='imports.75'):
    """{label: text} of what the release wrote into a test file it changed: each run of comment lines naming it (with
    the line after it) and each docstring naming it (the module's, a class's or a function's)."""
    found = {'line %d' % at: spot for at, spot in marked_lines(text, marker).items()}
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc and marker in doc: found['docstring of %s' % getattr(node, 'name', 'the module')] = doc
    return found


def release_texts():
    """({name: text} of the prose, {name: text} of the code) imports.75 wrote: its news block, its changelog entry,
    its FORK_NOTES section and its lines in the library (each comment run naming the release, with the line after
    it); its test files, kodi_faithful.py's imports.75 part (its docstring paragraph and its stand-ins) and its spots
    in the test files it changed."""
    # imports.80 (a deliberate edit): imports.75's block left the news; the news as it is now is scanned instead (as
    # imports.74's docs test does)
    prose = {'news': _news(), 'changelog': _entry(), 'FORK_NOTES': _section()}
    for name in CHANGED:
        for at, text in marked_lines(_read(LIB, name)).items(): prose['%s:%d' % (name, at)] = text
    faithful = _read(HERE, 'kodi_faithful.py')
    prose['kodi_faithful.py docstring'] = faithful[faithful.index('imports.75: files as Kodi'):faithful.index('"""\nimport')]
    code = {'kodi_faithful.py imports.75': faithful[faithful.index(FAITHFUL_START):faithful.index(FAITHFUL_END)]}
    for name in sorted(os.listdir(HERE)):
        if name.startswith('test_imports75_') and name.endswith('.py'): code[name] = _read(HERE, name)
    for name in EDITED:
        for label, text in release_spots(_read(HERE, name)).items(): code['%s, %s' % (name, label)] = text
    return prose, code


def test_no_address_web_address_credential_or_home_path():
    """The repo is public: no address, web address, home path or credential word in what imports.75 wrote (the
    credential words in the prose and the library lines; test code names its own rigs freely)."""
    prose, code = release_texts()
    assert {'news', 'changelog', 'FORK_NOTES', 'kodi_faithful.py docstring'} <= set(prose)
    assert set(TEST_FILES) | {'kodi_faithful.py imports.75'} <= set(code)
    assert {name.split(':')[0] for name in prose if ':' in name} == set(CHANGED)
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
    assert IPV4.findall('at %s and 0.8.0+imports.75, then at %s.' % (address, address)) == [address, address]
    assert IPV4.findall('43.6 MB, 1.88-1.91 s, Python 3.13.5, v.0.7.6+nightly, Kodi 21.3') == []
    assert WEB.findall('see %sx and %sy' % tuple(web)) == web
    assert HOME.findall('in %sx' % home) == [home]
    assert SECRET.findall('the PIN, a password') == ['PIN', 'password']
    tagged = 'x = 1\n# madteevee (imports fork, imports.75): see %s\n# more\ny = 2\nz = 3\n' % (web[0] + 'x')
    assert marked_lines(tagged) == {2: '# madteevee (imports fork, imports.75): see %sx\n# more\ny = 2' % web[0]}
    edited = ('def test_x():\n    """imports.75 (a deliberate edit): at %s."""\n    return 1\n\n\n'
              'def test_y():\n    """Older, at %s."""\n') % (home, address)
    spots = release_spots(edited)
    assert sorted(spots) == ['docstring of test_x', 'line 2']
    assert [HOME.findall(text) for text in spots.values()] == [[home], [home]]
    assert not [text for text in spots.values() if IPV4.findall(text)]     # test_y names no release: not scanned
    numbered = '- 1 one\n  - 2 not a fix\n- 2 two (B2)\n'
    assert _fixes(numbered, r'- (\d+) ') == {1: '- 1 one', 2: '- 2 two (B2)'}


def test_only_the_planned_files_name_the_release():
    """The release's code is in the twenty-five files of the plan's appendix (the media parsers included) and the fix
    stage's filter_helpers.py comment: the only
    library files that name imports.75, and they still parse as Python 3.8."""
    marked = [name for name in _library() if 'imports.75' in _read(LIB, name)]
    assert marked == sorted(CHANGED)
    for name in CHANGED: ast.parse(_read(LIB, name), feature_version=(3, 8))
