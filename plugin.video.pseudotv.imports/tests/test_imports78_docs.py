# -*- coding: utf-8 -*-
"""imports.78: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift (the pattern of the two releases before): one version in addon.xml,
the news header and the changelog header; the news within Kodi's limit, imports.78's block first (at most what the
three older blocks, unchanged, leave of Kodi's 1,500 characters), then the three older ones; the changelog pop-up
(test_imports55 keeps its 2,500 limit) and the news saying in plain words what the user will notice, with no code
words; the engineering notes and the FORK_NOTES section naming each of the five fixes once, with its item in the plan
(Q1-Q5) and its code, and the lines they cite holding that code; the FORK_NOTES section with why, the fixes, the
user's decisions, the behaviour changes, the left-out list, the limits, the tests, undoing it and the live checks;
the two older sections that left the dirty flag out now pointing here; the numbers the docs give read from the code,
settings.xml, strings.po and the test files; the counts in the docs agreeing with each other and with the test files.
The one new setting (118; without it the 117 hash as the release before left them, so a rollback needs no settings
migration); imports.78 is marked in the seven changed library files only, which parse as Python 3.8, and in the test
files it changed; no address, web address, home path or credential in any of it.

The older releases are named here only through values built at run time (OLDER): the release before's docs test
lets only the files it wrote or changed name it.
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

RELEASE = 78
VERSION = '0.8.0+imports.%d' % RELEASE
SECTION = '**Skip unchanged hourly rewrites (imports.78):**'
# The three older releases still in the news, newest first, and the one before this release (built at run time).
OLDER = tuple('0.8.0+imports.%d' % (RELEASE - back) for back in (1, 2, 3))
PREVIOUS = '**Cheaper hourly guide check (imports.%d):**' % (RELEASE - 1)
# The commit this release's docs cite lines at (commit 1) and the live one before it (the rollback's).
LINES_AT, ROLLBACK = 'bd28a708', '288d1b4c'
# Kodi shows at most 1,500 characters of news; the three older blocks, unchanged (the oldest the last, so without a
# newline), take 1,076 of them, so imports.78's block, its header line and its newline included, may take at most 424.
NEWS_LIMIT, OLDER_BLOCKS = 1500, 1076
BLOCK_LIMIT = NEWS_LIMIT - OLDER_BLOCKS

# The plan's 'What you'll notice', in plain words: the news ...
NEWS = (
    '- Changed: on quiet hours the add-on no longer reloads and rewrites the TV guide when nothing can have changed.',
    '- New: a full refresh still runs at least every 3 hours: the setting "Full refresh at least every (hours)".',
    '- Note: nothing changes on the TV.',
)
# ... and the changelog pop-up, shown once after the update: what was measured, no forecast.
POPUP = (
    '- Changed: on quiet hours the add-on no longer reloads and rewrites the TV guide and the channel list when nothing '
    'can have changed: no import is due, your channels are unchanged and no refresh was asked for. Before, it did this '
    'every hour (about 6 seconds of work and a lot of memory each time), although most hours brought nothing new.',
    '- New: a full refresh still runs at least every 3 hours, which also clears old shows from the guide. New setting '
    '"Full refresh at least every (hours)": 1 to 12, default 3. It is in Live Imports, under "Auto-sync interval", and '
    'hidden while auto-sync is off. Set it to 1 for a full refresh every hour.',
    '- Note: nothing changes on the TV. A refresh you ask for, a change in the dashboard or an import that is due still '
    'does the full work at once. Old shows can stay in the guide up to 3 hours longer.',
)
# What the user will notice (the plan), each in the news and in the pop-up.
NOTICED = ('no longer reloads and rewrites the TV guide', 'nothing can have changed', 'at least every 3 hours',
           'Full refresh at least every (hours)', 'nothing changes on the TV')
# Words a non-developer should not meet in the news or the pop-up (the older releases' list and this release's own).
CODE_WORDS = ('.py', '_', 'cache', 'Cache', 'JSON', 'json', 'XML', 'xml', 'M3U', 'm3u', 'UTF', 'parse', 'stream',
              'Builder', 'queue', 'job', 'batch', 'thread', 'flag', 'property', 'attribute', 'imports.7', '%s', 'MB',
              'commit', 'ERROR', 'WARNING', 'RPC', 'upstream', 'chk', 'suspend', 'pagination', 'interrupt', 'Monitor',
              'callback', 'heap', 'payload', 'fingerprint', 'MiB', 'scan', 'sink', 'filter',
              'kick', 'gate', 'digest', 'inode', 'render', 'self-heal', 'syncAll', 'Imports.', 'cycle', 'stat(')
# The changed library files, each marked 'imports.78' (commit 1).
CHANGED = ['checks_helpers.py', 'importcfg_helpers.py', 'imports.py', 'renderers.py', 'replay_helpers.py', 'tasks.py',
           'xmltvs.py']
# The older test files the release changed: commit 1's deliberate edits, then this commit's docs tests.
EDITED = ['kodi_faithful.py', 'test_imports25_refresh_interval_gate.py', 'test_imports27_single_import_force_scope.py',
          'test_imports43_disk_presence_check.py', 'test_imports59_build_waits_for_sync.py',
          'test_imports71_settings_reads.py', 'test_imports75_guide_safety.py', 'test_imports76_guide_check.py',
          'test_imports71_docs.py', 'test_imports72_docs.py', 'test_imports73_docs.py', 'test_imports74_docs.py',
          'test_imports75_docs.py', 'test_imports76_docs.py', 'test_imports%d_docs.py' % (RELEASE - 1)]
# Each fix's item in the plan and the code it names.
ITEMS = {1: 'Q1', 2: 'Q2', 3: 'Q3', 4: 'Q4', 5: 'Q5'}
CODE = {1: '_importsCycle', 2: '_gateDecision', 3: 'guide_cover', 4: 'Imports_Full_Refresh_Hours', 5: 'cleanChannels'}
TEST_FILES = ('test_imports78_gate_helper.py', 'test_imports78_quiet_cycle.py', 'test_imports78_docs.py')
# The one setting imports.78 adds; the strings it adds (label, help).
NEW_SETTINGS = ('Imports_Full_Refresh_Hours',)
NEW_STRINGS = ('30916', '33962')
# The settings the release before had and the 115 the two before that hashed (its two new ones left out).
OLDER_117 = '0a076249f51c5b78d5fc8101a3911470d8ab73d1b42254bd8c6cc2a5203b44eb'
OLDER_115, OLDER_NEW = 'c9ee9ecbbdd28acc9eff53f061d6c6a58fcfd428f20f276b520137d8ce542801', ('Guide_Check_Interval',
                                                                                          'Library_Check_Mode')
# The lines the docs cite (as at LINES_AT) and the code each holds (stripped).
REFS = {
    ('tasks.py', 64): '_importsLastFull = None',
    ('tasks.py', 1068): 'cycle = self._importsCycle(channels, force_scope)',
    ('tasks.py', 1104): 'del results',
    ('tasks.py', 1118): 'm3u_written = xml_written = False',
    ('tasks.py', 1126): 'xml_refused = []',
    ('tasks.py', 1135): 'self._importsCycleDone(cycle, xmltv, m3u_written is True and xml_written is True, xml_refused)',
    ('tasks.py', 1161): 'def _importsCycle(self, channels, force_scope):',
    ('tasks.py', 1201): 'self._importsLastFull = None',
    ('tasks.py', 1206): 'def _importsFullReason(self, snap, rec, force_scope, channels, interval):',
    ('tasks.py', 1243): 'def _importsFileStates(self):',
    ('tasks.py', 1270): 'def _importsCycleDone(self, cycle, xmltv, written, refused=()):',
    ('tasks.py', 1297): 'if files is None or files[0] is None or files[1] is None:',
    ('imports.py', 136): 'def earliestRetryDelay(curve, fail_count, refresh_interval_sec):',
    ('imports.py', 147): 'def _retryDelay(curve, fail_count, refresh_interval_sec, earliest):',
    ('imports.py', 287): "GATE_SYNC      = 'sync'",
    ('imports.py', 290): "GATE_ABANDONED = 'abandoned'",
    ('imports.py', 1231): 'def _gatedResult(iid, import_cfg, decision):',
    ('imports.py', 1251): 'def _gateDecision(self, import_cfg, existing_channels, force_scope, self_heal, log, '
                          'retry_delay=None):',
    ('imports.py', 1283): 'return GATE_DISABLED, False',
    ('imports.py', 1477): 'backoff = computeRetryDelay if retry_delay is None else retry_delay',
    ('imports.py', 1503): 'def importsDue(self, cover):',
    ('imports.py', 1634): 'decision, cfg_changed = self._gateDecision(import_cfg, existing_channels, force_scope,',
    ('imports.py', 3459): 'def _guideNeedsSelfHeal(self, import_cfg, existing_channels):',
    ('imports.py', 3487): "_GUIDE_SELFHEAL_LAST[import_cfg.get('id')] = now",
    ('imports.py', 3490): 'def _selfHealDue(self, import_cfg, existing_channels, now, unended):',
    ('imports.py', 3520): 'def _guideUnended(self, iid, now):',
    ('renderers.py', 305): 'def render_xmltv(xmltvdata, refused=None):',
    ('replay_helpers.py', 334): "COVER_OPEN = float('inf')",
    ('replay_helpers.py', 337): 'def import_stop(programme, suffix):',
    ('replay_helpers.py', 358): 'def slice_unended(programmes, import_id, now):',
    ('replay_helpers.py', 369): 'def guide_cover(programmes, import_ids, keep=None):',
    ('replay_helpers.py', 397): 'def cover_unended(cover, import_id, now):',
    ('checks_helpers.py', 174): 'FULL_REFRESH_DEFAULT_H = 3',
    ('checks_helpers.py', 200): 'def full_refresh_seconds(value):',
    ('xmltvs.py', 605): "def cleanChannels(self, channels: list=None, programmes: list=None, opt='PROGRAMMES') -> list: "
                        '# remove stations with no guidedata',
}
# settings.xml's cited line (as at LINES_AT).
SETTINGS_REF = (206, '<setting id="Imports_Full_Refresh_Hours" type="integer" label="30916" help="33962" '
                     'parent="Imports_Sync_Interval_Minutes">')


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


def _news_block():
    """imports.78's block of the news: its header line and its lines, up to the release before's header.

    imports.79 (a deliberate edit): it no longer leads the news (imports.79's block does), so it is cut from its own
    header."""
    news = _news()
    return news[news.index('v%s\n' % VERSION):news.index('v%s\n' % OLDER[0])]


def _entry():
    """The imports.78 changelog entry, the pop-up part and the engineering notes."""
    text = _read(ADDON, 'changelog.txt')
    start = text.index('v.%s\n' % VERSION)
    return text[start:text.index('\nv.%s\n' % OLDER[0])]


def _notes():
    return _entry().split('--- engineering notes ---\n', 1)[1]


def _section():
    text = _read(ROOT, 'FORK_NOTES.md')
    start = text.index(SECTION)
    return text[start:text.index('\n**', start + len(SECTION))]


def _older_section(title):
    """An older FORK_NOTES section, from its title to the next one."""
    text = _read(ROOT, 'FORK_NOTES.md')
    start = text.index(title)
    return text[start:text.index('\n**', start + len(title))]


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


def _module_value(source, name):
    """The node of a module-level `name = ...` in `source`."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and [getattr(t, 'id', None) for t in node.targets] == [name]:
            return node.value
    raise AssertionError('no %s' % name)


def _size(node, sizes, source, name):
    """How many values a parametrize argument (or a module-level value) holds: a literal list, tuple or set, a dict,
    range() of literal numbers, tuple() / list() / sorted() of one of these, or a module-level name holding one.
    Anything else fails loudly, not miscounts."""
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)): return len(node.elts)
    if isinstance(node, ast.Dict) and None not in node.keys: return len(node.keys)
    if isinstance(node, ast.Name) and node.id in sizes: return sizes[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        if node.func.id == 'range' and all(isinstance(a, ast.Constant) and isinstance(a.value, int) for a in node.args):
            return len(range(*[a.value for a in node.args]))
        if node.func.id in ('tuple', 'list', 'sorted') and len(node.args) == 1:
            return _size(node.args[0], sizes, source, name)
    raise AssertionError('%s: %s' % (name, ast.get_source_segment(source, node)))


def count_tests(name):
    """The pytest items a test file holds: each module-level test function, times the values of each parametrize.
    (The older releases' count, which also reads range() and tuple(range()) here.)"""
    source = _read(HERE, name)
    tree = ast.parse(source)
    assert not [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name.startswith('Test')], name
    sizes = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try: sizes[node.targets[0].id] = _size(node.value, sizes, source, name)
            except AssertionError: pass          # not a collection: never a parametrize argument, or fails below
    total = 0
    for node in tree.body:
        if not (isinstance(node, ast.FunctionDef) and node.name.startswith('test_')): continue
        items = 1
        for decorator in node.decorator_list:
            if not (isinstance(decorator, ast.Call)
                    and ast.get_source_segment(source, decorator.func) == 'pytest.mark.parametrize'):
                continue
            items *= _size(decorator.args[1], sizes, source, name)
        total += items
    return total


def behaviour_checks(name):
    """The test functions of a test file whose docstring says "Behaviour pin" (they hold on the code before too)."""
    tree = ast.parse(_read(HERE, name))
    return sorted(node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith('test_')
                  and 'Behaviour pin' in (ast.get_docstring(node) or ''))


def test_one_version_everywhere():
    # imports.79 (a deliberate edit): imports.78 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > RELEASE
    assert 'v%s\n' % VERSION in _news() and not _news().startswith('v%s\n' % VERSION)
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    """Kodi shows at most 1,500 characters: imports.78's block leads (at most 424, its header line and its newline
    included), then the three older blocks, as they were (1,076 characters, the oldest still the last); the releases
    before those stay out of the news (their changelog entries keep saying them).

    imports.79 (a deliberate edit): imports.79's block leads, then imports.78's (unchanged) and the three older blocks,
    still as they were (imports.75's the last).

    imports.80 (a deliberate edit): imports.80's block leads, then imports.79's, imports.78's (unchanged) and two of
    the three older blocks, as they were (702 characters, imports.76's now the last); imports.75's left the news."""
    news = _news()
    assert len(news) <= NEWS_LIMIT
    # imports.81 (a deliberate edit): imports.81's block leads, before the blocks listed above; none left the news.
    # imports.82 (a deliberate edit): imports.82's block leads, before the blocks listed above; none left the news.
    # imports.83 (a deliberate edit): imports.83's block leads, before the blocks listed above; imports.76's left the news.
    # imports.84 (a deliberate edit): imports.84's block leads, before the blocks listed above; none left the news.
    assert [line for line in news.splitlines() if line.startswith('v0.8.0+imports.')] == [
        'v0.8.0+imports.%d' % (RELEASE + 6), 'v0.8.0+imports.%d' % (RELEASE + 5), 'v0.8.0+imports.%d' % (RELEASE + 4), 'v0.8.0+imports.%d' % (RELEASE + 3), 'v0.8.0+imports.%d' % (RELEASE + 2), 'v0.8.0+imports.%d' % (RELEASE + 1)] + [
        'v%s' % version for version in (VERSION,) + OLDER[:1]]
    assert _news_block() == 'v%s\n%s\n' % (VERSION, '\n'.join(NEWS))
    assert len(_news_block()) <= BLOCK_LIMIT
    assert len(news) - news.index('v%s\n' % OLDER[0]) == 199     # the one older block still there, as it was (imports.83)
    assert not news.endswith('\n')
    text = _read(ADDON, 'changelog.txt')
    for gone in range(71, RELEASE - 1):
        assert 'v0.8.0+imports.%d' % gone not in news, gone
        assert text.count('\nv.0.8.0+imports.%d\n' % gone) == 1, gone


def test_the_pop_up_says_what_you_will_notice():
    """The plan's words, above the engineering notes; within the pop-up's limit (test_imports55 holds it at 2,500).
    imports.79 (a deliberate edit): the pop-up part of imports.78's entry, no longer the newest."""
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
    """The engineering notes ('- 1 ...') and the FORK_NOTES section ('  1. ...') name the five fixes, each once, each
    with its item in the plan (Q1 the quiet-hour check, Q2 the shared gate, Q3 the self-heal without loading the
    guide, Q4 the setting, Q5 the two extras) and its code."""
    for name, text, numbered in (('notes', _notes(), r'- (\d+) '), ('FORK_NOTES', _section(), r'  (\d+)\. ')):
        fixes = _fixes(text, numbered)
        assert sorted(fixes) == [1, 2, 3, 4, 5], name
        for number, line in fixes.items():
            assert re.match(numbered + re.escape(ITEMS[number]) + r'\b', line), (name, number)
            assert CODE[number] in line, (name, number)


# imports.81 (a deliberate edit): imports.81 changed lines above some cited ones. MOVED81: per cited file,
# its changes as `git diff -U0 084bd7a8` gives them, (first line as at 084bd7a8, lines there, first line now,
# lines now) per change; ~/.claude/plans/imports81/tools/moved81.py prints it.
MOVED81 = {
    'tasks.py': ((35, 0, 36, 2), (223, 0, 226, 12), (382, 0, 397, 9), (394, 1, 417, 2), (400, 1, 424, 1), (420, 9, 444, 1), (435, 0, 452, 1), (437, 9, 454, 1), (451, 1, 460, 2), (455, 0, 466, 1), (457, 2, 468, 4), (461, 0, 475, 171), (465, 0, 650, 8)),
    'imports.py': ((298, 0, 299, 5), (300, 2, 305, 1), (303, 2, 307, 1), (306, 3, 309, 1)),
    'renderers.py': (),
    'replay_helpers.py': ((91, 0, 92, 10), (1125, 1, 1135, 1), (1136, 2, 1146, 8), (1139, 1, 1155, 1)),
    'checks_helpers.py': (),
    'xmltvs.py': (),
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
    """Each 'file:line' the docs cite holds the code named there (the lines as at LINES_AT, which both say), and both
    the notes and the section cite it.

    imports.81 (a deliberate edit): the code is looked for where imports.81 moved it (MOVED81); the docs still cite
    it as at LINES_AT."""
    notes, section = _notes(), _section()
    assert 'Lines as at %s' % LINES_AT in notes and '(lines as at %s;' % LINES_AT in section
    for (filename, number), code in sorted(REFS.items()):
        lines = _read(LIB, filename).splitlines()
        now = _line81(filename, number)
        assert lines[now - 1].strip() == code, (filename, number, now, lines[now - 1])
        for name, text in (('notes', notes), ('FORK_NOTES', section)):
            # 'file:line', ':line' after the file was named, or the last line of a range 'file:first-line'
            assert re.search(r':(\d+-)?%d\b' % number, text), (name, filename, number)
    number, code = SETTINGS_REF
    assert _read(ADDON, 'resources', 'settings.xml').splitlines()[number - 1].strip() == code
    for text in (notes, section):
        assert 'settings.xml:%d' % number in text


def test_the_engineering_notes_name_the_code_and_the_numbers():
    notes = _notes()
    for words in ('~/.claude/plans/imports78/approved-plan.md', '~/.claude/plans/imports78/design-notes.md',
                  'Lines as at %s' % LINES_AT, 'a full workflow, as imports.76',
                  # Q1
                  "inside its 'Imports.syncAll' flag, after the Builder re-check and before M3U(writable=False)",
                  'checks_helpers.ImportsCycle', 'importcfg_helpers.channels_key', 'renderers.render_inputs()',
                  'RENDER_ONLY_KICK included', '0 <= age < checks_helpers.full_refresh_seconds(value)',
                  'a clock that went back means full', '(st_ino, st_size, st_mtime_ns)', 'FileAccess._localPath',
                  'never xbmcvfs.Stat', "None for a path that isn't local", 'Imports(...).importsDue(rec.cover)',
                  "'chkImports, skipped: nothing can have changed since the full cycle %d min ago (full cycle again "
                  "within %d min)'", "'chkImports, full cycle: <reason>'", 'its line a WARNING',
                  'at = the cycle\'s start', 'the imports.75 refusal',
                  # Q2
                  '_gateDecision(import_cfg, existing_channels, force_scope, self_heal, log, retry_delay=None) -> '
                  '(decision, cfg_changed)', 'earliestRetryDelay', '_retryDelay', 'the failure backoff, retry_delay',
                  "the band's low end without a draw", '0.51 -> 0.26 over 4,000 seeded hours',
                  'imports.25 / .27 / .28 / .43 / .56 / .59 / .69 / .70', '%s imports.py lines 1282-1517' % ROLLBACK,
                  'self.log( -> log(', 'self._guideNeedsSelfHeal( -> self_heal(', 'GATE_DISABLED first',
                  '~/.claude/plans/imports78/gateproof-codeA.txt', '_gatedResult', 'full_read=cfg_changed',
                  'a log that drops every line',
                  # Q3
                  'the only place that takes the self-heal slot', '_selfHealDue', '_guideUnended', 'COVER_OPEN',
                  'import_stop', 'slice_unended', 'cover_unended', 'one rule for both readers',
                  'renderers._placeable minus the programmes the guide writer refused', 'one with no title',
                  'render_xmltv(xmltvdata, refused=None)', 'xml_refused', 'both still there',
                  # Q4
                  'Imports_Full_Refresh_Hours', 'parent Imports_Sync_Interval_Minutes', '30916', '33962',
                  'Settings 117 -> 118, integers 37 -> 38', 'no settings-change hook',
                  # Q5
                  'del results', 'upstream 54f5a10b', 'under any hash seed', 'a channel with no id is no longer kept',
                  # measured
                  '60,595 bytes', '44,162,426 bytes', '219,092 bytes', '6,881 bytes', 'tools/measure78.py',
                  '5.99 s', '193.0 MiB', '442.1 MiB', '6.7 ms', '0.58 MiB', '0.29 MiB', '2.3-18.3 ms',
                  '0.12 s over 27,453 programmes', 'leaves channels_key unchanged', '32,647 programmes',
                  '227.0 -> 198.0 MiB (-29.0 MiB)', '118.3 -> 89.2 MiB',
                  # the rest
                  'Behaviour changes (flagged in the plan)', 'not rewritten', 'up to N hours longer',
                  'one extra full cycle', 'two new LOGINFO lines', 'three WARNING lines on failure paths only',
                  'plugin.video.pseudotv.imports.chkImports.lastFull', 'written and never read',
                  'the A12 census is unchanged', 'server.py _epg_prewarm_loop', 'Found while building',
                  'favorite="False"', 'refused at the next full cycle', 'as likely as before', '- Left out:', 'IPTV Simple re-reading the whole guide every 5 minutes', 'slimming the hidden data',
                  '- Limits:', 'at most N hours stale', '_linksChanged or _linksWentStale',
                  "the design's 107 MB", 'memory recorders',
                  '960 syncAll calls', '40 seeded guides', 'FaithfulFile', 'FaithfulWindows', 'only fetchSource',
                  "Kodi's special:// paths", 'taken away right after its write', 'a box without show_pictures.json',
                  "the reviews' surviving breaks",
                  '12 of 24 hours full', '~/.claude/plans/imports78/proof-run.txt',
                  '~/.claude/plans/imports78/deliberate-breaks.md', 'imports.78 (a deliberate edit)', 'MOVED',
                  'Madrid run', 'UTC, New York and Kolkata', 'Python 3.8', 'no new kind',
                  "FORK_NOTES: 'Skip unchanged hourly rewrites (imports.78)'") + tuple(EDITED[:8]):
        assert words in notes, words


def test_fork_notes_has_the_section():
    """After the release before's section, before 'Maintenance posture'. Its rollback names the commit to go back
    to, the one live before this release, word for word."""
    text = _read(ROOT, 'FORK_NOTES.md')
    assert text.count(SECTION) == 1
    assert text.index(PREVIOUS) < text.index(SECTION) < text.index('**Maintenance posture**')
    assert text[text.index(PREVIOUS):text.index(SECTION)].count('\n**') == 0    # right after the release before's
    section = _section()
    for words in ('- Why:', '- The fixes (lines as at %s;' % LINES_AT, "- Decisions (the user's, 2026-12-11):",
                  '- Behaviour changes (flagged in the plan):', '- Left out (with reasons):', '- Limits:', '- Tests:',
                  '- Undoing it:', '- Live checks',
                  # why
                  'the 2026-12-11 measurements', '`Imports_Sync_Interval_Minutes` = 60', 'about 92 MB of data',
                  'about +108 MB, roughly 2.8-4 s', '61 KB playlist', 'every 600 minutes', '43-113 old programmes',
                  'What a quiet hour changes', '~/.claude/plans/imports78/approved-plan.md',
                  '~/.claude/plans/imports78/design-notes.md',
                  # the decisions
                  "skip the hour's work when nothing can have changed", 'default 3 h, range 1-12',
                  "install after Sunday's imports.%d memory verdict" % (RELEASE - 1), 'a full workflow like imports.76',
                  'upstream\'s set-membership `cleanChannels` (54f5a10b', 'freeing `results` before the renders',
                  # the behaviour changes
                  'Nothing on the TV', 'are not rewritten', '12 of 24 hours', 'up to N hours longer',
                  'One extra full cycle', 'sorted channel order', 'Settings: 118', 'two new LOGINFO lines',
                  'the A12 census is unchanged', '`plugin.video.pseudotv.imports.chkImports.lastFull`',
                  '`...chkImports.lastSkip`', 'written and never read by code', 'Unchanged:', 'Found while building',
                  '`favorite="False"`',
                  # left out
                  'IPTV Simple re-reading the whole guide every 5 minutes', 'Slimming the hidden data',
                  # limits
                  'at most N hours stale', 'between our write and its stat', 'byte-for-byte revert',
                  'the first cycle after each service start is full', 'one with no title', 'earliestRetryDelay',
                  '`retry_delay`', '`_epg_prewarm_loop`', 'refused at the next full cycle', 'as likely as before',
                  'both still there', "Kodi's special:// paths", "the reviews' surviving breaks",
                  '`_linksChanged` or `_linksWentStale`', '5.99 s', '193.0 MiB', '6.7 ms', '0.58 MiB',
                  '0.12 s over 27,453 programmes', '227.0 -> 198.0 MiB (-29.0 MiB)', "the design's 107 MB",
                  'memory recorders after install',
                  # tests
                  '960 `syncAll` calls', 'FaithfulFile', 'FaithfulWindows', 'only `fetchSource` stands in',
                  '~/.claude/plans/imports78/proof-run.txt', '~/.claude/plans/imports78/deliberate-breaks.md',
                  'imports.78 (a deliberate edit)', 'feature_version=(3, 8)', 'UTC, New York and Kolkata',
                  'no new kind',
                  # undoing it and the live checks
                  'set "Full refresh at least every (hours)" to 1',
                  'move the live copy back to %s (imports.%d)' % (ROLLBACK, RELEASE - 1), 'Nothing to migrate',
                  "'v0.8.0+imports.78 installed'", 'no add-on ERROR line follows', '`tasks.cpython-313.pyc`',
                  '`imports.cpython-313.pyc`', 'moves about hourly on quiet hours', 'never older than 3 h plus one cycle',
                  "it is the full cycle's start", 'a few more with Builder top-ups',
                  'at most 3 h apart', 'at least 11 h ahead', "shows that haven't ended", 'about 72 hours',
                  'scratch Custom channel', 'A next-day log check follows') + tuple(EDITED[:8]):
        assert words in section, words


def test_the_older_sections_point_here():
    """The two older sections that left the dirty flag out (skipping the hourly rewrite) still say so, and now say
    that this release built it another way; the slimming is still left out."""
    older = _older_section('**Guide memory and timing (imports.76):**')
    line = [line for line in older.splitlines() if 'the dirty flag:' in line]
    assert len(line) == 1 and 'a later build' in line[0] and 'slimming the hidden data in every programme' in line[0]
    assert ('imports.78 later skipped the hourly work on quiet hours instead, with a check before the load rather than '
            'this flag ("Skip unchanged hourly rewrites (imports.78)"); the slimming is still on the to-do list.') in line[0]
    older = _older_section(PREVIOUS)
    line = [line for line in older.splitlines() if '(the dirty flag)' in line]
    assert len(line) == 1 and 'still on the to-do list' not in line[0]
    assert line[0].endswith('imports.78 built it, with a check before the load rather than the flag ("Skip unchanged '
                            'hourly rewrites (imports.78)").')
    assert '  - Slimming the hidden data in each programme' in older and SECTION.strip('*:') in line[0]


def test_the_numbers_the_docs_give_are_the_codes():
    """The setting's default, range and place (settings.xml, its strings in strings.po, the clamp's constants), the
    status properties' names, the two log lines, the gate matrix's 960 calls and the 40 seeded guides, and the box
    day's 12 full hours, as the code and the test files have them."""
    notes, section, popup = _notes(), _section(), '\n'.join(POPUP)
    node = _setting('Imports_Full_Refresh_Hours')
    assert (node.get('type'), node.find('default').text, node.find('level').text) == ('integer', '3', '0')
    assert [node.find('constraints/%s' % k).text for k in ('minimum', 'step', 'maximum')] == ['1', '1', '12']
    assert node.find('control').get('type') == 'slider' and node.get('parent') == 'Imports_Sync_Interval_Minutes'
    assert [(c.get('operator'), c.get('setting'), c.text) for c in node.iter('condition')] == [
        ('!is', 'Imports_Sync_Interval_Minutes', '0')]
    assert (checks_helpers.FULL_REFRESH_DEFAULT_H, checks_helpers.FULL_REFRESH_MIN_H,
            checks_helpers.FULL_REFRESH_MAX_H) == (3, 1, 12)
    assert [checks_helpers.full_refresh_seconds(v) for v in (None, 0, 'x', -5, 99)] == [
        3 * 3600, 3 * 3600, 3 * 3600, 3600, 12 * 3600]
    assert 'New setting "%s": 1 to 12, default 3.' % _string(node.get('label')) in popup
    assert _string('30916') == 'Full refresh at least every (hours)' and _string('33924') == 'Auto-sync interval'
    assert _string('33933') == 'Live Imports' and 'in Live Imports, under "Auto-sync interval"' in popup
    assert '1 to 12 hours. Default 3.' in _string('33962')
    assert 'default 3, 1-12 step 1' in notes and 'default 3, 1-12 step 1' in section
    assert _addon().get('id') == 'plugin.video.pseudotv.imports'
    for key in (checks_helpers.IMPORTS_LAST_FULL_KEY, checks_helpers.IMPORTS_LAST_SKIP_KEY):
        assert '%s.%s' % (_addon().get('id'), key) in notes + section
    tasks = re.sub(r"'\s*\n\s*'", '', _read(LIB, 'tasks.py'))      # the source's string pieces joined
    for line in ('chkImports, skipped: nothing can have changed since the full cycle %d min ago (full cycle again '
                 'within %d min)', 'chkImports, full cycle: <reason>'):
        assert line in notes, line
        assert "'%s'" % line.replace('<reason>', '%s') in tasks, line
    gate = _read(HERE, 'test_imports78_gate_helper.py')
    seeds = _size(_module_value(gate, 'SEEDS'), {}, gate, 'SEEDS')
    assert seeds * ast.literal_eval(_module_value(gate, 'CASES')) == 960 and seeds == 12
    assert "@pytest.mark.parametrize('seed', range(1, 41))" in gate
    quiet = _read(HERE, 'test_imports78_quiet_cycle.py')
    assert '12 of the 24 hours do the full work' in quiet
    checks = behaviour_checks('test_imports78_gate_helper.py') + behaviour_checks('test_imports78_quiet_cycle.py')
    for text in (notes, section):
        assert 'the %d checks of unchanged behaviour' % len(checks) in text


def test_the_counts_in_the_docs_agree():
    """The engineering notes and the FORK_NOTES section give the same numbers, and the test files hold them."""
    notes, section = _notes(), _section()
    assert sorted(name for name in os.listdir(HERE) if name.startswith('test_imports78_')) == sorted(TEST_FILES)
    for name in TEST_FILES:
        found = [re.search(re.escape(name) + r'`? \((\d+)\)', text) for text in (notes, section)]
        assert all(found) and found[0].group(1) == found[1].group(1) == str(count_tests(name)), name
    total = sum(count_tests(name) for name in TEST_FILES if name != 'test_imports78_docs.py')
    for text in (notes, section):
        assert re.search(r'\(\d+\): (\d+) tests that run the real fork code', text).group(1) == str(total)
    for pattern in (r'(\d+) pytest in the Madrid', r'(\d+) deliberate breaks', r'(\d+) failed, (\d+) passed',
                    r'(\d+) caught, (\d+) equivalent', r'(\d+) of the code', r'(\d+) of the docs',
                    r'the (\d+) checks of unchanged behaviour'):
        assert re.search(pattern, notes).groups() == re.search(pattern, section).groups(), pattern
    failed, passed = (int(n) for n in re.search(r'(\d+) failed, (\d+) passed', notes).groups())
    assert failed + passed == total
    caught, equivalent = (int(n) for n in re.search(r'(\d+) caught, (\d+) equivalent', notes).groups())
    breaks = int(re.search(r'(\d+) deliberate breaks', notes).group(1))
    code, docs = (int(re.search(pattern, notes).group(1)) for pattern in (r'(\d+) of the code', r'(\d+) of the docs'))
    assert caught + equivalent == breaks == code + docs and docs >= 15 and code == 88 and equivalent == 1
    for placeholder in ('DOCS_COUNT', 'SUITE_COUNT', 'BREAK_COUNT', 'DOCBREAK_COUNT', 'CAUGHT_COUNT'):
        assert placeholder not in notes + section


def test_the_settings_are_the_one_new_one():
    """imports.78 adds Imports_Full_Refresh_Hours (an integer, default 3) and changes no other setting: the (id, type,
    default) of each of the 118 settings hash as here, the 117 others as the release before left them and the 115
    before that as they were, so a rollback needs no settings migration (the release before ignores the new id)."""
    rows, older = [], []
    for node in _settings().iter('setting'):
        default = node.find('default')
        row = '%s|%s|%s' % (node.get('id'), node.get('type'), (default.text or '') if default is not None else '')
        rows.append(row)
        if node.get('id') not in NEW_SETTINGS: older.append(row)
    digest = hashlib.sha256('\n'.join(sorted(rows)).encode('utf-8')).hexdigest()
    assert (len(rows), digest) == (118, '26e11987942fd0b8a5b294bf0d4d3f5f7f33eb17117eae727ee6db112ffc2531')
    digest = hashlib.sha256('\n'.join(sorted(older)).encode('utf-8')).hexdigest()
    assert (len(older), digest) == (117, OLDER_117)
    before = [row for row in older if row.split('|', 1)[0] not in OLDER_NEW]
    assert (len(before), hashlib.sha256('\n'.join(sorted(before)).encode('utf-8')).hexdigest()) == (115, OLDER_115)
    assert sorted(set(rows) - set(older)) == ['Imports_Full_Refresh_Hours|integer|3']
    assert len([node for node in _settings().iter('setting') if node.get('type') == 'integer']) == 38


IPV4 = re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\.?\d)')    # also one that ends a sentence
WEB  = re.compile(r'(?i)\b(?:https?|ftp)://|\bwww\.')
SECRET = re.compile(r'(?i)\bpass(?:word|wd)\b|\bpin\b|\bsecret|\btoken|\bapi_?key')
HOME = re.compile('/' + '(?:home|root|Users)' + '/')    # built so this file holds no such path


def marked_lines(text, marker='imports.78'):
    """{line number: text} of each run of comment lines naming the release, with the line after it."""
    found, lines = {}, text.splitlines()
    for at, line in enumerate(lines):
        if marker not in line: continue
        first, last = at, at
        while first > 0 and lines[first - 1].strip().startswith('#'): first -= 1
        while last + 1 < len(lines) and lines[last + 1].strip().startswith('#'): last += 1
        found[at + 1] = '\n'.join(lines[first:last + 2])
    return found


def release_spots(text, marker='imports.78'):
    """{label: text} of what the release wrote into a file it changed: each run of comment lines naming it (with the
    line after it) and each docstring naming it (the module's, a class's or a function's)."""
    found = {'line %d' % at: spot for at, spot in marked_lines(text, marker).items()}
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc and marker in doc: found['docstring of %s' % getattr(node, 'name', 'the module')] = doc
    return found


def release_texts():
    """({name: text} of the prose, {name: text} of the code) imports.78 wrote: its news block, its changelog entry,
    its FORK_NOTES section, its spots in the library (comment runs and docstrings naming the release), its comment in
    settings.xml and its strings and their comments in strings.po; its test files and its spots in the test files it
    changed."""
    prose = {'news': _news_block(), 'changelog': _entry(), 'FORK_NOTES': _section()}
    for name in CHANGED:
        for label, text in release_spots(_read(LIB, name)).items(): prose['%s, %s' % (name, label)] = text
    settings = _read(ADDON, 'resources', 'settings.xml')
    for at, comment in enumerate(c for c in re.findall(r'<!--(.*?)-->', settings, re.S) if 'imports.78' in c):
        prose['settings.xml comment %d' % (at + 1)] = comment
    for at, comment in marked_lines(_strings()).items(): prose['strings.po:%d' % at] = comment
    for number in NEW_STRINGS: prose['strings.po #%s' % number] = _string(number)
    code = {}
    for name in TEST_FILES: code[name] = _read(HERE, name)
    for name in EDITED:
        for label, text in release_spots(_read(HERE, name)).items(): code['%s, %s' % (name, label)] = text
    return prose, code


def test_no_address_web_address_credential_or_home_path():
    """The repo is public: no address, web address, home path or credential word in what imports.78 wrote (the
    credential words in the prose, the library's spots, the setting's comment and the strings; test code names its
    own rigs freely)."""
    prose, code = release_texts()
    assert {name.split(',')[0] for name in prose if ', ' in name} == set(CHANGED)
    assert len([name for name in prose if name.startswith('settings.xml comment')]) == 1
    assert len([name for name in prose if name.startswith('strings.po:')]) == 2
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
    assert IPV4.findall('at %s and 0.8.0+imports.78, then at %s.' % (address, address)) == [address, address]
    assert IPV4.findall('44,162,426 bytes, 5.99 s, 193.0 MiB, 2.3-18.3 ms, Python 3.13, Kodi 21.3') == []
    assert WEB.findall('see %sx and %sy' % tuple(web)) == web
    assert HOME.findall('in %sx' % home) == [home]
    assert SECRET.findall('the PIN, a password') == ['PIN', 'password']
    tagged = 'x = 1\n# madteevee (imports fork, imports.78): see %s\n# more\ny = 2\nz = 3\n' % (web[0] + 'x')
    assert marked_lines(tagged) == {2: '# madteevee (imports fork, imports.78): see %sx\n# more\ny = 2' % web[0]}
    edited = ('def test_x():\n    """imports.78 (a deliberate edit): at %s."""\n    return 1\n\n\n'
              'def test_y():\n    """Older, at %s."""\n') % (home, address)
    spots = release_spots(edited)
    assert sorted(spots) == ['docstring of test_x', 'line 2']
    assert [HOME.findall(text) for text in spots.values()] == [[home], [home]]
    assert not [text for text in spots.values() if IPV4.findall(text)]     # test_y names no release: not scanned
    numbered = '- 1 Q1 one\n  - 2 not a fix\n- 2 Q2 two\n'
    assert _fixes(numbered, r'- (\d+) ') == {1: '- 1 Q1 one', 2: '- 2 Q2 two'}
    source = 'A = tuple(range(1, 13))\nB = sorted({1: 2, 3: 4})\nC = f(x)\n'
    sizes = {}
    for name in ('A', 'B'): sizes[name] = _size(_module_value(source, name), sizes, source, name)
    assert sizes == {'A': 12, 'B': 2}
    try: _size(_module_value(source, 'C'), sizes, source, 'C')
    except AssertionError: pass
    else: raise AssertionError('f(x) was counted')


def test_only_the_changed_files_name_the_release():
    """The release's code is in the seven library files commit 1 changed: the only library files that name
    imports.78, and they still parse as Python 3.8. In the tests, only its own files and the ones it changed name it,
    each of those with at least one 'imports.78 (a deliberate edit)'."""
    marked = [name for name in _library() if 'imports.78' in _read(LIB, name)]
    assert marked == sorted(CHANGED)
    for name in CHANGED: ast.parse(_read(LIB, name), feature_version=(3, 8))
    tests = [name for name in sorted(os.listdir(HERE)) if name.endswith('.py') and 'imports.78' in _read(HERE, name)]
    assert tests == sorted(EDITED + list(TEST_FILES))
    for name in EDITED:
        assert 'imports.78 (a deliberate edit)' in _read(HERE, name), name
