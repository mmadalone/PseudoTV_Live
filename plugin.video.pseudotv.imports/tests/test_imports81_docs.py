# -*- coding: utf-8 -*-
"""imports.81: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift (the pattern of the releases before, in proportion to a small
fix): one version in addon.xml, the news header and the changelog header; the news within Kodi's limit, imports.81's
one-line block first and the five older blocks unchanged after it; the changelog
pop-up (test_imports55 keeps its 2,500 limit) and the news saying in plain words what the user will notice, with no
code words; the engineering notes and the FORK_NOTES section citing the fix's lines at commit 1, and those lines
holding that code; the FORK_NOTES section's parts, right after the release before's; the test counts the docs give
read from the test files; imports.81 marked in the library only where it changed; no address, web address, home path
or credential in any of it.

The older releases are named here only through values built at run time (OLDER, PREVIOUS).
"""
import ast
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

RELEASE = 81
VERSION = '0.8.0+imports.%d' % RELEASE
SECTION = '**Fresh Movistar+ guide (imports.81):**'
# The five older releases still in the news, newest first; the release before's FORK_NOTES title.
OLDER = tuple('0.8.0+imports.%d' % (RELEASE - back) for back in (1, 2, 3, 4, 5))
PREVIOUS = '**Pop-up timers (imports.%d):**' % (RELEASE - 1)
# The commit this release's docs cite lines at (commit 1) and the live one before it (the rollback's).
LINES_AT, ROLLBACK = 'b8cdfc72', '084bd7a8'
# Kodi shows at most 1,500 characters of news; the five older blocks, unchanged (the oldest the last, so without a
# newline), take 1,214 of them, so imports.81's block, its header line and its newline included, may take at most 286.
NEWS_LIMIT, OLDER_BLOCKS = 1500, 1214
BLOCK_LIMIT = NEWS_LIMIT - OLDER_BLOCKS

# The plan's 'What you'll notice', in plain words: the news ...
NEWS = ("- Fixed: the Movistar+ guide file stays fresh: a paused video no longer blocks its daily update, and "
        "Refresh on the dashboard now asks Movistar+ for a new one.",)
# ... and the changelog pop-up, shown once after the update.
POPUP = (
    "- Fixed: the Movistar+ guide file no longer gets days old. This add-on asks Movistar+ for a new one once a "
    "day while nobody is watching, and a paused video counted as watching: a video paused when the TV turns off "
    "can stay paused all day. Now a video paused for an hour, with the screensaver on and the remote untouched, "
    "no longer stops it.",
    "- Changed: Refresh on the dashboard, and \"Refresh imports now\" in this add-on's settings, now also ask "
    "Movistar+ for a new guide file when its file is over an hour old, and the new file is read as soon as it "
    "is written. Movistar+ shows a few small notifications while it works, for about a minute.",
    "- Changed: the dashboard's warning about an old Movistar+ guide file now points to Refresh.",
    "- Note: there is no new setting.",
)
# What the user will notice (the plan): in both, and in the pop-up only.
NOTICED = ('Movistar+ guide file', 'paused video', 'Refresh on the dashboard')
NOTICED_POPUP = ('no longer gets days old', 'TV turns off', 'paused for an hour', 'screensaver on',
                 'Refresh imports now', 'over an hour old', 'read as soon as it is written', 'notifications',
                 'about a minute', 'points to Refresh', 'no new setting')
# Words a non-developer should not meet in the news or the pop-up.
CODE_WORDS = ('.py', '_', 'thread', 'Thread', 'timer', 'Timer', 'Monitor', 'sleep', 'abort', 'Abort', 'join',
              'daemon', 'loop', 'invoker', 'Invoker', 'RunScript', 'RunPlugin', 'script', 'Dialog', 'cancel',
              'export', 'Export', 'kick', 'HasMedia', 'Paused', 'property', 'imports.7', 'Python', 'XML', 'xml',
              'cache', 'JSON', 'epg', 'EPG', '%s', 'MB', '\u21bb')
# The parts of the FORK_NOTES section, in order.
PARTS = ('- Why:', '- The fix (lines as at %s):' % LINES_AT, '- Decisions', '- Behaviour changes', '- Left out',
         '- Tests:', '- Undoing it:', '- Live checks')
# The lines the docs cite at commit 1: (name, file, the line's code).
CODE = (('paused_c', 'replay_helpers.py', 'EXPORT_MIN_IDLE_PAUSED_S    = 60 * 60   # no input for an hour while a video is paused'),
        ('due', 'replay_helpers.py', 'def export_due(file_age_s, uptime_s, has_media, screensaver_on, idle_s, since_last_fire_s, paused=False):'),
        ('paused_t', 'tasks.py', "        paused = has_media and BUILTIN.getInfoBool('Paused', 'Player')"),
        ('link', 'tasks.py', '    def _linkExportImports(self, imports, records_by_import):'),
        ('ready', 'tasks.py', '    def _exporterReady(self, iid, exporter, caller):'),
        ('request', 'tasks.py', '    def _requestExportsNow(self):'),
        ('watch', 'tasks.py', '    def _watchRequestedExports(self):'),
        ('notice', 'tasks.py', '    def notice(self, msg):'),
        ('loop', 'tasks.py', '                            self._requestExportsNow()'),
        ('prop', 'kick_helpers.py', "EXPORT_REQUEST_PROP = 'chkImports.export'"),
        ('take', 'kick_helpers.py', 'def take_request(props, key):'),
        ('server', 'server.py', "                        if incoming.get('export') is True:"),
        ('util', 'utilities.py', "            PROPERTIES.setEXTProperty(EXPORT_REQUEST_PROP, 'all')"),
        ('fix', 'imports.py', 'LINKS_MSG_FIX        = ("Press \u21bb Refresh on this row (it asks %(name)s for a new file) or restart Kodi, "'))
TEST_FILE = 'test_imports81_export_paused_refresh.py'


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _news():
    return _addon().find('.//news').text


def _news_block():
    """imports.81's block of the news: its header line and its line, up to the release before's header.

    imports.82 (a deliberate edit): it no longer leads the news (imports.82's block does), so it is cut from its own
    header."""
    news = _news()
    return news[news.index('v%s\n' % VERSION):news.index('v%s\n' % OLDER[0])]


def _entry():
    """The imports.81 changelog entry, the pop-up part and the engineering notes."""
    text = _read(ADDON, 'changelog.txt')
    start = text.index('v.%s\n' % VERSION)
    return text[start:text.index('\nv.%s\n' % OLDER[0])]


def _notes():
    return _entry().split('--- engineering notes ---\n', 1)[1]


def _section():
    text = _read(ROOT, 'FORK_NOTES.md')
    start = text.index(SECTION)
    return text[start:text.index('\n**', start + len(SECTION))]


def _lines():
    """{name: its line number} of the cited code (commit 2 leaves the library as commit 1 left it)."""
    found = {}
    for name, fname, code in CODE:
        src = _read(LIB, fname).split('\n')
        hits = [i + 1 for i, line in enumerate(src) if line == code]
        assert len(hits) == 1, (name, hits)
        found[name] = hits[0]
    return found


def _tests(fname):
    tree = ast.parse(_read(HERE, fname))
    return [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')]


def test_one_version_everywhere():
    # imports.82 (a deliberate edit): imports.81 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > RELEASE
    assert 'v%s\n' % VERSION in _news() and not _news().startswith('v%s\n' % VERSION)
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    """Kodi shows at most 1,500 characters: imports.81's one-line block leads, then the five older blocks, as they
    were (1,214 characters, the oldest still the last).

    imports.82 (a deliberate edit): imports.82's block leads, then imports.81's (unchanged) and the five older blocks."""
    news = _news()
    assert len(news) <= NEWS_LIMIT
    # imports.83 (a deliberate edit): imports.83's block leads, before the blocks listed above; imports.76's left the news.
    # imports.84 (a deliberate edit): imports.84's block leads, before the blocks listed above; none left the news.
    assert [line for line in news.splitlines() if line.startswith('v0.8.0+imports.')] == [
        'v0.8.0+imports.%d' % (RELEASE + 3), 'v0.8.0+imports.%d' % (RELEASE + 2), 'v0.8.0+imports.%d' % (RELEASE + 1)] + ['v%s' % version for version in (VERSION,) + OLDER[:4]]
    assert _news_block() == 'v%s\n%s\n' % (VERSION, '\n'.join(NEWS))
    assert len(_news_block()) <= BLOCK_LIMIT
    assert len(news) - news.index('v%s\n' % OLDER[0]) == 711     # imports.83: imports.76's left them
    assert not news.endswith('\n')


def test_the_pop_up_says_what_you_will_notice():
    """The plan's words, above the engineering notes; within the pop-up's limit (test_imports55 holds it at 2,500).
    imports.82 (a deliberate edit): the pop-up part of imports.81's entry, no longer the newest."""
    popup = _entry().split('--- engineering notes ---', 1)[0]
    assert popup == 'v.%s\n%s\n' % (VERSION, '\n'.join(POPUP))
    assert len(popup) < 2500 and popup.count('\nv.') == 0


def test_the_news_and_the_pop_up_name_each_noticeable_change_in_plain_words():
    """Each change the plan says the user will notice is in both (the pop-up's details in the pop-up); neither holds a
    code word (the version headers aside)."""
    news, popup = _news_block().split('\n', 1)[1], '\n'.join(POPUP)
    for name, text in (('news', news), ('pop-up', popup)):
        for words in NOTICED:
            assert words in text, (name, words)
        for code in CODE_WORDS:
            assert code not in text, (name, code)
    for words in NOTICED_POPUP:
        assert words in popup, words


def test_the_notes_and_the_section_cite_the_fix_where_it_is():
    """The engineering notes and the FORK_NOTES section give the fix's lines as at commit 1, and the library holds
    the cited code on exactly those lines."""
    at = _lines()
    notes, section = _notes(), _section()
    assert notes.startswith('- Fresh Movistar+ guide: ') and 'Lines as at %s.' % LINES_AT in notes
    for name, fname, _code in CODE:
        if name == 'loop':
            assert '(tasks.py:%d,' % at[name] in notes and '`tasks.py:%d`' % at[name] in section, name
            continue
        assert '%s:%d' % (fname, at[name]) in notes, name
        assert '`%s:%d`' % (fname, at[name]) in section, name
    for text in (notes, section):
        for words in ('43 hours old', '01:59', '22:40', '08:08:17', 'GUIInfoManager.cpp:870-877',
                      'PlayerGUIInfo.cpp:418-441', 'export: true', 'service.py', '15 min', '10 s', 'logger.notice',
                      'Service.notice', '10:46'):
            assert words in text, words
    assert notes.rstrip('\n').endswith("- FORK_NOTES: 'Fresh Movistar+ guide (imports.81)'.")


def test_the_fork_notes_section_has_its_parts_in_order_after_the_release_before():
    text = _read(ROOT, 'FORK_NOTES.md')
    assert text.count(SECTION) == 1
    previous, mine = text.index(PREVIOUS), text.index(SECTION)
    assert previous < mine and text.index('\n**', previous + len(PREVIOUS)) == mine - 1
    assert text.index('**Maintenance posture**') > mine
    section = _section()
    at = [section.index('\n' + part) for part in PARTS]
    assert at == sorted(at)
    assert 'back to %s' % ROLLBACK in section and 'Nothing to migrate' in section
    for words in ('one independent review', 'paused video passes after 1 hour', 'Refresh must ask Movistar+',
                  'a live Refresh test', 'sync queued', 'a video is paused'):
        assert words in section, words


def test_the_counts_the_docs_give_are_the_test_files():
    tests, docs = _tests(TEST_FILE), _tests('test_imports81_docs.py')
    assert len(tests) == 43
    for text, fmt in ((_notes(), '%s (%d)'), (_section(), '`%s` (%d)')):
        assert fmt % (TEST_FILE, len(tests)) in text
        assert fmt % ('test_imports81_docs.py', len(docs)) in text
        assert 'on 084bd7a8 all of them fail' in text


def test_the_release_is_marked_in_the_library_only_where_it_changed():
    marked = {}
    for name in sorted(os.listdir(LIB)):
        if name.endswith('.py'):
            count = _read(LIB, name).count('madteevee (imports fork, imports.81)')
            if count: marked[name] = count
    assert marked == {'imports.py': 1, 'kick_helpers.py': 3, 'replay_helpers.py': 2, 'server.py': 2, 'tasks.py': 10,
                      'utilities.py': 2}
    assert _read(ADDON, 'remotes', 'manager.html').count('madteevee (imports fork, imports.81)') == 1


def test_no_address_web_address_or_home_path():
    """The repo is public: no LAN address, web address or home path in what this release wrote (the user's
    home is only ever written as ~)."""
    texts = {'news': _news_block(), 'changelog': _entry(), 'FORK_NOTES': _section(), TEST_FILE: _read(HERE, TEST_FILE)}
    home = os.sep + 'home' + os.sep
    for name, text in texts.items():
        assert not re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', text), name
        assert 'http' + '://' not in text and 'https' + '://' not in text, name
        assert home not in text, name
