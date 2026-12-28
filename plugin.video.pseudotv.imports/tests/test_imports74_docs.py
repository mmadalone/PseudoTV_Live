# -*- coding: utf-8 -*-
"""imports.74: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift: one version in addon.xml, the news header and the changelog header;
the news within Kodi's limit, imports.74's block first, then imports.73's and imports.72's (imports.71's left it); the
changelog pop-up (test_imports55 keeps its 2,500 limit) and the news saying in plain words what the user will notice,
with no code words; the engineering notes and the FORK_NOTES section naming each of the seventeen fixes once, with its
upstream commits; the FORK_NOTES section with why, the fixes (adopted, adapted or the fork's own), the decisions, the
behaviour changes, the note on renaming the stored length keys, the left-out list, the limits, the tests, undoing it
and the live checks; the counts in the docs agreeing with each other and with the test files. No setting changes (a
rollback needs no settings migration); imports.74 is marked in the twelve changed library files only; no address, web
address, home path or credential in any of it, in the release's tests, or in what it wrote into the code.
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

VERSION = '0.8.0+imports.74'
SECTION = '**Fixes taken from the original project (imports.74):**'

# The plan's 'What you'll notice', in plain words: the news (Kodi shows at most 1,500 characters for all of it) ...
NEWS = (
    '- Fixed: the Channel Manager in Kodi opens with your current channels. It could open with an older list, and '
    'saving it could undo changes made since in the web dashboard.',
    '- Fixed: "Add to Recordings", "Remove Recording" and "Add to PseudoTV Live" on a library folder now work.',
    '- Fixed: when Kodi briefly answers with an error, the add-on forgets it within 5 minutes instead of keeping it for '
    'days. No endless waits: if a "busy" mark is left on, saving and changing channels go ahead after 30 seconds.',
    '- Fixed: programme lengths are kept when the add-on is updated, no longer measured all over again.',
    "- Changed: opening the add-on from Kodi's add-ons menu shows the TV guide (Settings when there are no channels).",
    '- Fixed: a setting changed only in capital letters is saved. About ten hidden crashes are fixed too.',
)
# ... and the changelog pop-up, shown once after the update.
POPUP = (
    '- Fixed: the Channel Manager in Kodi always opens with your current channels. It could open with an older list, '
    'and saving it could then undo changes you had made since in the web dashboard.',
    '- Fixed: "Add to Recordings" and "Remove Recording" in a programme\'s menu work, and so does "Add to PseudoTV '
    'Live" on a library folder. Before, they failed every time.',
    '- Fixed: when Kodi briefly answers with an error, the add-on forgets that error within 5 minutes. Before, it '
    "could keep it for up to 30 days (with the default settings), or 15 minutes for a channel's file list.",
    '- Fixed: no endless waits. If a "busy" mark is ever left on, saving channels and changing channels wait at most '
    '30 seconds instead of for ever.',
    '- Fixed: programme lengths are kept when the add-on is updated. They are no longer measured all over again after '
    'each update, and the lengths measured before this update are used straight away.',
    "- Changed: opening the add-on from Kodi's add-ons menu shows the TV guide (Settings when there are no channels "
    'yet).',
    '- Fixed: a setting changed in the dashboard only by capital letters (for example "Living room" to "Living Room") '
    'is saved. Before, the dashboard said "applied" but nothing was saved.',
    '- Fixed: about ten crashes waiting to happen in rarer cases, among them "Find More", the channel logo rule, '
    'filler folders and library items without a title. Changing channels also skips two small, needless lookups.',
)
# What the user will notice (the plan), each in the news and in the pop-up.
NOTICED = ('Channel Manager', 'current channels', 'web dashboard', '"Add to Recordings"', '"Remove Recording"',
           '"Add to PseudoTV Live" on a library folder', 'within 5 minutes', 'endless waits', '30 seconds',
           'programme lengths are kept when the add-on is updated', 'measured all over again',
           "Kodi's add-ons menu shows the TV guide", '(Settings when there are no channels', 'capital letters',
           'is saved')
# Words a non-developer should not meet in the news or the pop-up.
CODE_WORDS = ('.py', '_', 'cache', 'Cache', 'JSON', 'json', 'versioned', 'checksum', 'lockActivity', 'getFileCRC',
              'TypeError', 'KeyError', 'NameError', 'AttributeError', 'exception', 'upstream', 'imports.7', 'Pvr',
              'property', 'flag', 'thread', '%s', 'MB', 'commit')
# The changed library files, each marked 'imports.74' (the approved plan's appendix).
CHANGED = ['builder.py', 'cache.py', 'context_create.py', 'context_info.py', 'context_record.py', 'default.py',
           'jsonrpc.py', 'kodi.py', 'manager.py', 'overlay.py', 'rules.py', 'utilities.py']
# Each fix and the upstream commits it names (fix 2 is the fork's own; fix 8 names the upstream change NOT taken).
COMMITS = {1: ('865d301a',), 2: (), 3: ('19e3d358',), 4: ('e4062b16',), 5: ('ce64bafa',),
           6: ('19e3d358', '6e5a36cf'), 7: ('0a189e3f',), 8: ('4c58e817',), 9: ('19e3d358',),
           10: ('e4062b16', '5e7a69da', '55418bc9'), 11: ('8841dbc9',), 12: ('4c58e817', 'ce64bafa'),
           13: ('fa466e3d',), 14: ('6e5a36cf',), 15: ('7704c63d',), 16: ('6e5a36cf',), 17: ('ce64bafa',)}
# Where each fix lives, as the engineering notes and the FORK_NOTES section name it.
CODE = {1: '_getMEM', 2: 'createChannelList', 3: 'context_record.py', 4: 'context_create.py', 5: 'getFileCRC',
        6: 'ACTIVITY_WAIT_MAX_SECS', 7: 'ERROR_CACHE_LIFE', 8: '_setDuration', 9: 'legacy', 10: '_seasonEpisode',
        11: 'walkFileDirectory', 12: 'channelBugDiffuse', 13: 'Gloabls', 14: 'DurationOptions', 15: 'default.py',
        16: '_setSetting', 17: 'HandleMethodOrder'}
TEST_FILES = ('test_imports74_cache_expiry.py', 'test_imports74_activity_waits.py',
              'test_imports74_menus_and_manager.py', 'test_imports74_rpc_cache.py', 'test_imports74_crash_fixes.py',
              'test_imports74_behaviour.py', 'test_imports74_docs.py')


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _news():
    return _addon().find('.//news').text


def _entry():
    """The imports.74 changelog entry, the pop-up part and the engineering notes."""
    text = _read(ADDON, 'changelog.txt')
    start = text.index('v.%s\n' % VERSION)
    return text[start:text.index('\nv.0.8.0+imports.73\n')]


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


def count_tests(name):
    """The pytest items a test file holds: each module-level test function, times the values of each parametrize
    (a literal list, or a module-level literal list named there). Anything else fails loudly, not miscounts."""
    source = _read(HERE, name)
    tree = ast.parse(source)
    assert not [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name.startswith('Test')], name
    lists = {node.targets[0].id: len(node.value.elts) for node in tree.body
             if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
             and isinstance(node.value, (ast.List, ast.Tuple))}
    total = 0
    for node in tree.body:
        if not (isinstance(node, ast.FunctionDef) and node.name.startswith('test_')): continue
        items = 1
        for decorator in node.decorator_list:
            if not (isinstance(decorator, ast.Call)
                    and ast.get_source_segment(source, decorator.func) == 'pytest.mark.parametrize'):
                continue
            values = decorator.args[1]
            if isinstance(values, (ast.List, ast.Tuple)): items *= len(values.elts)
            elif isinstance(values, ast.Name): items *= lists[values.id]
            else: raise AssertionError('%s: %s' % (name, ast.get_source_segment(source, values)))
        total += items
    return total


def test_one_version_everywhere():
    # imports.75 (a deliberate edit): imports.74 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    # imports.76 (a deliberate edit): imports.74's block left the news (Kodi's 1,500 characters; its _news_block
    # reader went with it); its changelog entry keeps saying it.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > 74
    assert 'v%s' % VERSION not in _news()
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    """Kodi shows at most 1,500 characters: imports.74's block leads, imports.73's and imports.72's follow;
    imports.71's left the news (its changelog entry keeps saying it). imports.75 (a deliberate edit): imports.75's
    block leads, then imports.74's (unchanged) and imports.73's; imports.72's left the news too.

    imports.76 (a deliberate edit): imports.76's block leads, then imports.75's; imports.74's and imports.73's left the
    news, so none of imports.74's news lines is there; its words are read from the pop-up part of its changelog entry
    (test_the_pop_up_says_what_you_will_notice pins it word for word).

    imports.77 (a deliberate edit): imports.77's block leads, then imports.76's and imports.75's.

    imports.78 (a deliberate edit): imports.78's block leads, then imports.77's, imports.76's and imports.75's.

    imports.79 (a deliberate edit): imports.79's block leads, then imports.78's, imports.77's, imports.76's and
    imports.75's.

    imports.80 (a deliberate edit): imports.80's block leads, then imports.79's, imports.78's, imports.77's and
    imports.76's; imports.75's left the news."""
    news = _news()
    assert len(news) <= 1500
    # imports.81 (a deliberate edit): imports.81's block leads, before the blocks listed above; none left the news.
    # imports.82 (a deliberate edit): imports.82's block leads, before the blocks listed above; none left the news.
    # imports.83 (a deliberate edit): imports.83's block leads, before the blocks listed above; imports.76's left the news.
    # imports.84 (a deliberate edit): imports.84's block leads, before the blocks listed above; none left the news.
    assert [line for line in news.splitlines() if line.startswith('v0.8.0+imports.')] == [
        'v0.8.0+imports.84', 'v0.8.0+imports.83', 'v0.8.0+imports.82', 'v0.8.0+imports.81', 'v0.8.0+imports.80', 'v0.8.0+imports.79',
        'v0.8.0+imports.78', 'v0.8.0+imports.77']
    assert 'v%s' % VERSION not in news and [line for line in NEWS if line in news] == []
    assert _read(ADDON, 'changelog.txt').count('\nv.%s\n' % VERSION) == 1
    assert 'v0.8.0+imports.71' not in news
    assert '\nv.0.8.0+imports.71\n' in _read(ADDON, 'changelog.txt')


def test_the_pop_up_says_what_you_will_notice():
    """The plan's words, above the engineering notes; within the pop-up's limit (test_imports55 holds it at 2,500).
    imports.75 (a deliberate edit): the pop-up part of imports.74's entry, no longer the newest."""
    popup = _entry().split('--- engineering notes ---', 1)[0]
    assert popup == 'v.%s\n%s\n' % (VERSION, '\n'.join(POPUP))
    assert len(popup) < 2500 and popup.count('\nv.') == 0


def test_the_news_and_the_pop_up_name_each_noticeable_change_in_plain_words():
    """Each change the plan says the user will notice is in both; neither holds a code word (the version headers
    aside).

    imports.76 (a deliberate edit): imports.74's block left the news, so the pop-up (its changelog entry's, pinned word
    for word by test_the_pop_up_says_what_you_will_notice) is what is left to read."""
    for name, text in (('pop-up', '\n'.join(POPUP)),):
        for words in NOTICED:
            assert words in text, (name, words)
        assert 'about ten' in text.lower(), name
        for code in CODE_WORDS:
            assert code not in text, (name, code)


def test_each_fix_is_named_once_with_its_commits_and_its_code():
    """The engineering notes ('- 1 ...') and the FORK_NOTES section ('  1. ...') name the seventeen fixes, each once,
    each with its upstream commits and where it lives; the section says for each whether it was adopted, adapted or
    is the fork's own."""
    for name, fixes in (('notes', _fixes(_notes(), r'- (\d+) ')), ('FORK_NOTES', _fixes(_section(), r'  (\d+)\. '))):
        assert sorted(fixes) == list(range(1, 18)), name
        for number, text in fixes.items():
            for commit in COMMITS[number]:
                assert commit in text, (name, number, commit)
            assert CODE[number] in text, (name, number)
    section = _fixes(_section(), r'  (\d+)\. ')
    for number, text in section.items():
        assert ('adopted' in text) or ('adapted' in text) or ("the fork's own" in text), number
    assert "the fork's own" in section[2] and "the fork's own" in section[8]


def test_the_engineering_notes_name_the_code_and_the_numbers():
    notes = _notes()
    for words in ('15690892', '57dda366', '38f66b21', '~/claude-work/upstream-intake/', 'thanks, upstream',
                  'cachedata[0] > cur_time and (not checksum or checksum == cachedata[2])', '_getDB', 'Max_Days',
                  'poolit(__update)', 'any((a, b))', "_addChannels(citem['number'], [citem])", 'self.launchManager',
                  "with FileAccess.stream(file,'r') as fle:", 'getFileCRC, failed! %s %s', 'ACTIVITY_WAIT_MAX_SECS = 30',
                  'Properties._waitLockActivity', 'Properties.notice -> logger.notice', 'Builder.notice -> logger.notice', 'time.monotonic()', "waitForAbort(0)", "'activity wait limit'",
                  "generator didn't yield", 'ERROR_CACHE_LIFE = 5 min', 'min(life, ERROR_CACHE_LIFE)',
                  'Streamdetails_Cache_Days', 'versioned=False', 'imports.61', '_Cache._getDB', 'durations.db',
                  "'buildChannels, build skipped: another build is running (flag held)'", 'LANGUAGE(32018) % (LANGUAGE(30188))',
                  '__chkitem(item)', 'chkDuration', 'forceBugDiffuse', 'five placeholders', 'Globals._escapeString',
                  '"Find More"', '"I/O Benchmark"', 'onActionSelect', "Globals._getInfoBool('HasTVChannels','Pvr')",
                  "str(True) = 'True'", "'Living room' -> 'Living Room'", '_sortMethods/_sortOrders',
                  'getDuration.v2.', '_filterChannelsNeedingBuild', 'Left out', 'review of threads and flags',
                  'memory analysis', 'pool.py', '91 failed, 81 passed', '104 deliberate breaks', '102 caught, 2 equivalent',
                  'still counts as changed on every pass', 'keep the life they were stored with', 'until Kodi restarts',
                  "position left on 'Auto'", 'review of the tests',
                  'test_imports61_update_keeps_playlist_state.py', 'test_imports60_no_duration_writeback.py',
                  'test_get_duration_accurate.py', 'test_imports71_discovery_saves.py G6', 'test_imports73_docs.py',
                  'test_imports72_docs.py', 'test_imports71_docs.py', 'Madrid, UTC, New York and Kolkata',
                  'no new kind', 'F507', "FORK_NOTES: 'Fixes taken from the original project (imports.74)'"):
        assert words in notes, words


def test_fork_notes_has_the_section():
    """After the imports.73 section, before 'Maintenance posture'. Its rollback names the commit to go back to, the one
    live before this release, word for word."""
    text = _read(ROOT, 'FORK_NOTES.md')
    assert text.count(SECTION) == 1
    assert text.index("**The service's queue keeps nothing (imports.73):**") < text.index(SECTION)
    assert text.index(SECTION) < text.index('**Maintenance posture**')
    section = _section()
    for words in ('- Why:', '- The fixes', '- Decisions', '- Behaviour changes', '- Left out', '- Limits:', '- Tests:',
                  '- Undoing it:', '- Live checks', '15690892', '57dda366', '82 commits', '~/claude-work/upstream-intake/',
                  'Many thanks to upstream', 'git log -S', 'adopted', 'adapted', "the fork's own",
                  'rename the stored length keys', 'getDuration.v2.', 'within 28 days',
                  'Waiting for a busy build', 'review of threads and flags', 'import sync', 'no delay argument',
                  'only logs the skip', 'memory analysis', 'YouTube trailer timeouts', 'pool.py', 'chkRunning',
                  'seek start-time sign', 'logo cache', 'Seasonal', 'unused file helpers', 'rule renumbering',
                  'Debug_Enable', 'logger.notice', 'always write the two new lines', 'run out by themselves',
                  'test_only_the_watcher_writes_always_on_lines', 'closes twice', 'feature_version=(3, 8)', 'parenthesised `with`',
                  '91 failed, 81 passed', '29 checks of unchanged behaviour', '104 deliberate breaks',
                  '102 caught, 2 equivalent', '~/.claude/plans/imports74/proof-run.txt',
                  'still counts as changed on every pass', 'keep the life they were stored with', 'until Kodi restarts',
                  "position left on 'Auto'", 'review of the tests', 'drops the recording', 'group last used',
                  '~/.claude/plans/imports74/deliberate-breaks.md', 'Madrid, UTC, New York and Kolkata', 'F507',
                  'move the live copy back to 38f66b21 (imports.73)', '115 setting definitions are unchanged',
                  "'v0.8.0+imports.74 installed'", 'kodi.cpython-313.pyc', "generator didn't yield",
                  "'activity wait limit'", 'add a programme to recordings and remove it', "Kodi's add-ons menu",
                  'Channel Manager'):
        assert words in section, words


def test_the_busy_build_skip_only_logs():
    """What the docs promise for fix 9 (the user's decision): the skipped build writes one always-on line (notice,
    the user's decision after the review: debug logging is off on the box) and nothing else changes there (no wait,
    no re-queue)."""
    source = _read(LIB, 'builder.py')
    guards = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.If)
              and ast.get_source_segment(source, node.test) == "not PROPERTIES.isRunning('Builder.buildChannels')"]
    assert len(guards) == 1 and len(guards[0].orelse) == 1
    skip = guards[0].orelse[0]
    assert isinstance(skip, ast.If) and ast.get_source_segment(source, skip.test) == 'not preview' and skip.orelse == []
    assert [ast.get_source_segment(source, node) for node in skip.body] == [
        "self.notice('buildChannels, build skipped: another build is running (flag held)')"]


def test_the_counts_in_the_docs_agree():
    """The engineering notes and the FORK_NOTES section give the same numbers, and the test files hold them."""
    notes, section = _notes(), _section()
    assert sorted(name for name in os.listdir(HERE) if name.startswith('test_imports74_')) == sorted(TEST_FILES)
    for name in TEST_FILES:
        found = [re.search(re.escape(name) + r'`? \((\d+)\)', text) for text in (notes, section)]
        assert all(found) and found[0].group(1) == found[1].group(1) == str(count_tests(name)), name
    total = sum(count_tests(name) for name in TEST_FILES if name != 'test_imports74_docs.py')
    for text in (notes, section):
        assert re.search(r'\(\d+\): (\d+) tests that run the real fork code', text).group(1) == str(total)
    for pattern in (r'(\d+) pytest in the Madrid', r'(\d+) deliberate breaks', r'(\d+) failed, (\d+) passed',
                    r'(\d+) caught, (\d+) equivalent'):
        assert re.search(pattern, notes).groups() == re.search(pattern, section).groups(), pattern
    caught, equivalent = (int(n) for n in re.search(r'(\d+) caught, (\d+) equivalent', notes).groups())
    assert caught + equivalent == int(re.search(r'(\d+) deliberate breaks', notes).group(1))
    for placeholder in ('DOCS_COUNT', 'SUITE_COUNT', 'BREAK_COUNT'): assert placeholder not in notes + section


# imports.76 (a deliberate edit): the two settings imports.76 adds (see the test below).
IMPORTS76_SETTINGS = ('Guide_Check_Interval', 'Library_Check_Mode')
# imports.78 (a deliberate edit): the setting imports.78 adds (see the test below).
IMPORTS78_SETTINGS = ('Imports_Full_Refresh_Hours',)


def test_the_setting_definitions_are_unchanged():
    """imports.74 changes no setting: the (id, type, default) of each of the 115 settings hash as at imports.70-73, so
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


def marked_lines(text, marker='imports.74'):
    """{line number: text} of each run of comment lines naming the release, with the line after it."""
    found, lines = {}, text.splitlines()
    for at, line in enumerate(lines):
        if marker not in line: continue
        first, last = at, at
        while first > 0 and lines[first - 1].strip().startswith('#'): first -= 1
        while last + 1 < len(lines) and lines[last + 1].strip().startswith('#'): last += 1
        found[at + 1] = '\n'.join(lines[first:last + 2])
    return found


def release_texts():
    """{name: text} of what imports.74 wrote: its news block, its changelog entry, its FORK_NOTES section, its test
    files and its lines in the library (each comment run naming the release, with the line after it)."""
    # imports.76 (a deliberate edit): imports.74's block left the news; the news as it is now is scanned instead (as
    # imports.72's docs test does)
    texts = {'news': _news(), 'changelog': _entry(), 'FORK_NOTES': _section()}
    for name in sorted(os.listdir(HERE)):
        if name.startswith('test_imports74_') and name.endswith('.py'): texts[name] = _read(HERE, name)
    for name in CHANGED:
        for at, text in marked_lines(_read(LIB, name)).items(): texts['%s:%d' % (name, at)] = text
    return texts


def test_no_address_web_address_credential_or_home_path():
    """The repo is public: no address, web address, home path or credential word in what imports.74 wrote (the
    credential words in the prose and the library lines; test code names its own rigs freely)."""
    texts = release_texts()
    assert {'news', 'changelog', 'FORK_NOTES'} | set(TEST_FILES) <= set(texts)
    assert {name.split(':')[0] for name in texts if ':' in name} == set(CHANGED)
    for name, text in texts.items():
        assert IPV4.findall(text) == [], name
        assert WEB.findall(text) == [], name
        assert HOME.findall(text) == [], name
        if not name.endswith('.py'): assert SECRET.findall(text) == [], name


def test_the_scans_see_what_they_look_for():
    # made at run time, so this file holds none of them itself (it is scanned too)
    address, web, home = '.'.join(['10', '0', '0', '1']), ['https' + '://', 'www' + '.'], '/' + 'home' + '/'
    assert IPV4.findall('at %s and 0.8.0+imports.74, then at %s.' % (address, address)) == [address, address]
    assert IPV4.findall('2,592,000 s, Python 3.13.5, v.0.7.6+nightly, Kodi 21.3') == []
    assert WEB.findall('see %sx and %sy' % tuple(web)) == web
    assert HOME.findall('in %sx' % home) == [home]
    assert SECRET.findall('the PIN, a password') == ['PIN', 'password']
    tagged = 'x = 1\n# madteevee (imports fork, imports.74): see %s\n# more\ny = 2\nz = 3\n' % (web[0] + 'x')
    assert marked_lines(tagged) == {2: '# madteevee (imports fork, imports.74): see %sx\n# more\ny = 2' % web[0]}
    numbered = '- 1 one\n  - 2 not a fix\n- 2 two (865d301a)\n'
    assert _fixes(numbered, r'- (\d+) ') == {1: '- 1 one', 2: '- 2 two (865d301a)'}


def test_only_the_planned_files_name_the_release():
    """The release's code is in the twelve files of the plan's appendix: the only library files that name imports.74,
    and they still parse as Python 3.8."""
    marked = sorted(name for name in os.listdir(LIB) if name.endswith('.py') and 'imports.74' in _read(LIB, name))
    assert marked == CHANGED
    for name in CHANGED: ast.parse(_read(LIB, name), feature_version=(3, 8))
