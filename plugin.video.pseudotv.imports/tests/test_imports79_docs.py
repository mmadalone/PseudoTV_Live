# -*- coding: utf-8 -*-
"""imports.79: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift (the pattern of the releases before, in proportion to a one-loop
fix): one version in addon.xml, the news header and the changelog header; the news within Kodi's limit, imports.79's
one-line block first and the four older blocks unchanged after it; the changelog pop-up (test_imports55 keeps its
2,500 limit) and the news saying in plain words what the user will notice, with no code words; the engineering notes
and the FORK_NOTES section citing the fix's lines at commit 1, and those lines holding that code; the FORK_NOTES
section's parts, right after the release before's; the test count the docs give read from the test file; imports.79
marked once in the library; no address, web address, home path or credential in any of it.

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

RELEASE = 79
VERSION = '0.8.0+imports.%d' % RELEASE
SECTION = '**Clean quit (imports.79):**'
# The four older releases still in the news, newest first, and the release before's FORK_NOTES title.
OLDER = tuple('0.8.0+imports.%d' % (RELEASE - back) for back in (1, 2, 3, 4))
PREVIOUS = '**Skip unchanged hourly rewrites (imports.%d):**' % (RELEASE - 1)
# The commit this release's docs cite lines at (commit 1) and the live one before it (the rollback's).
LINES_AT, ROLLBACK = '3c33c065', '60c93440'
# Kodi shows at most 1,500 characters of news; the four older blocks, unchanged (the oldest the last, so without a
# newline), take 1,349 of them, so imports.79's block, its header line and its newline included, may take at most 151.
NEWS_LIMIT, OLDER_BLOCKS = 1500, 1349
BLOCK_LIMIT = NEWS_LIMIT - OLDER_BLOCKS
# imports.80 (a deliberate edit): imports.75's block left the news; the three older blocks still there, unchanged,
# take 975 characters (imports.76's now the last, so without its newline).
OLDER_BLOCKS_80 = 975

# The plan's 'What you'll notice', in plain words: the news ...
NEWS = ("- Fixed: Kodi no longer hangs when it quits: this add-on's background task now stops when Kodi asks.",)
# ... and the changelog pop-up, shown once after the update.
POPUP = (
    "- Fixed: Kodi no longer hangs when it quits. When Kodi was asked to close properly (its Exit menu, or a clean "
    "stop of the box's Kodi service), it never finished: a background task of this add-on, the one that prepares "
    "the dashboard's TV guide, kept running for ever, and Kodi waits for every task an add-on started. That task now "
    "stops as soon as Kodi asks.",
    '- Changed: stopping this add-on no longer waits about 5 seconds for that task.',
    '- Note: nothing changes on the TV, and there is no new setting.',
)
# What the user will notice (the plan): in both, and in the pop-up only (the news has room for one line).
NOTICED = ('Kodi no longer hangs when it quits', 'background task', 'Kodi asks')
NOTICED_POPUP = ('Exit menu', 'clean stop', "dashboard's TV guide", 'about 5 seconds', 'nothing changes on the TV',
                 'no new setting')
# Words a non-developer should not meet in the news or the pop-up.
CODE_WORDS = ('.py', '_', 'thread', 'Thread', 'Monitor', 'sleep', 'abort', 'Abort', 'join', 'daemon', 'loop',
              'pre-warm', 'prewarm', 'invoker', 'Invoker', 'SIGTERM', 'kill', 'systemd', 'systemctl', 'imports.7',
              'interpreter', 'Python', 'XML', 'xml', 'cache', 'JSON', '%s', 'MB')
# The parts of the FORK_NOTES section, in order.
PARTS = ('- Why:', '- The fix (lines as at %s):' % LINES_AT, '- Decisions', '- Behaviour changes', '- Left out',
         '- Tests:', '- Undoing it:', '- Live checks')
# The fix's lines at commit 1, as the docs cite them.
CODE = (('_epg_prewarm_loop', 'def _epg_prewarm_loop():'),
        ('monitor', '    monitor = MONITOR()'),
        ('while', '    while not monitor.abortRequested():'),
        ('wait', '        if monitor.waitForAbort(30): break'))
TEST_FILE = 'test_imports79_prewarm_stop.py'


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _news():
    return _addon().find('.//news').text


def _news_block():
    """imports.79's block of the news: its header line and its line, up to the release before's header.

    imports.80 (a deliberate edit): it no longer leads the news (imports.80's block does), so it is cut from its own
    header."""
    news = _news()
    return news[news.index('v%s\n' % VERSION):news.index('v%s\n' % OLDER[0])]


def _entry():
    """The imports.79 changelog entry, the pop-up part and the engineering notes."""
    text = _read(ADDON, 'changelog.txt')
    start = text.index('v.%s\n' % VERSION)
    return text[start:text.index('\nv.%s\n' % OLDER[0])]


def _notes():
    return _entry().split('--- engineering notes ---\n', 1)[1]


def _section():
    text = _read(ROOT, 'FORK_NOTES.md')
    start = text.index(SECTION)
    return text[start:text.index('\n**', start + len(SECTION))]


# imports.81 (a deliberate edit): imports.81 changed lines above some cited ones. MOVED81: per cited file,
# its changes as `git diff -U0 084bd7a8` gives them, (first line as at 084bd7a8, lines there, first line now,
# lines now) per change; ~/.claude/plans/imports81/tools/moved81.py prints it. The cited lines are as at
# 084bd7a8 there (no release between moved them).
MOVED81 = {
    'server.py': ((34, 0, 35, 1), (1936, 0, 1938, 5)),
}


def _line81_then(filename, number):
    """imports.81 (a deliberate edit): where line `number` now was as at 084bd7a8; a found line inside a
    change would be one imports.81 rewrote, which none is."""
    shift = 0
    for _first, there, new_first, now in MOVED81.get(filename, ()):
        new_last = new_first + now - 1 if now else new_first
        assert not (now and new_first <= number <= new_last), (filename, number)
        if new_last < number:
            shift += now - there
    return number - shift


def _lines():
    """{name: its line number} of the fix's code in server.py (commit 2 leaves server.py as commit 1 left it).

    imports.81 (a deliberate edit): found where the code is now and given as at 084bd7a8 (MOVED81), as cited."""
    src = _read(LIB, 'server.py').split('\n')
    found = {}
    for name, code in CODE:
        hits = [i + 1 for i, line in enumerate(src) if line == code]
        assert len(hits) == 1, (name, hits)
        found[name] = _line81_then('server.py', hits[0])
    return found


def test_one_version_everywhere():
    # imports.80 (a deliberate edit): imports.79 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > RELEASE
    assert 'v%s\n' % VERSION in _news() and not _news().startswith('v%s\n' % VERSION)
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    """Kodi shows at most 1,500 characters: imports.79's one-line block leads (at most 151, its header line and its
    newline included), then the four older blocks, as they were (1,349 characters, the oldest still the last).

    imports.80 (a deliberate edit): imports.80's block leads, then imports.79's (unchanged) and three of the four older
    blocks, still as they were (OLDER_BLOCKS_80); imports.75's left the news (its changelog entry keeps saying it)."""
    news = _news()
    assert len(news) <= NEWS_LIMIT
    # imports.81 (a deliberate edit): imports.81's block leads, before the blocks listed above; none left the news.
    # imports.82 (a deliberate edit): imports.82's block leads, before the blocks listed above; none left the news.
    # imports.83 (a deliberate edit): imports.83's block leads, before the blocks listed above; imports.76's left the news.
    # imports.84 (a deliberate edit): imports.84's block leads, before the blocks listed above; none left the news.
    assert [line for line in news.splitlines() if line.startswith('v0.8.0+imports.')] == [
        'v0.8.0+imports.%d' % (RELEASE + 5), 'v0.8.0+imports.%d' % (RELEASE + 4), 'v0.8.0+imports.%d' % (RELEASE + 3), 'v0.8.0+imports.%d' % (RELEASE + 2), 'v0.8.0+imports.%d' % (RELEASE + 1)] + [
        'v%s' % version for version in (VERSION,) + OLDER[:2]]
    assert _news_block() == 'v%s\n%s\n' % (VERSION, '\n'.join(NEWS))
    assert len(_news_block()) <= BLOCK_LIMIT
    assert len(news) - news.index('v%s\n' % OLDER[0]) == 472     # imports.83: imports.76's left them
    assert not news.endswith('\n')
    for gone in OLDER[2:]: assert 'v%s' % gone not in news and '\nv.%s\n' % gone in _read(ADDON, 'changelog.txt'), gone


def test_the_pop_up_says_what_you_will_notice():
    """The plan's words, above the engineering notes; within the pop-up's limit (test_imports55 holds it at 2,500).
    imports.80 (a deliberate edit): the pop-up part of imports.79's entry, no longer the newest."""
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
    """The engineering notes and the FORK_NOTES section give the fix's lines as at commit 1, and server.py holds the
    loop's code on exactly those lines."""
    at = _lines()
    notes, section = _notes(), _section()
    assert notes.startswith('- Clean quit: ') and 'Lines as at %s.' % LINES_AT in notes
    assert '- 1 F1 the pre-warm loop stops when Kodi asks. server.py:%d _epg_prewarm_loop' % at['_epg_prewarm_loop'] in notes
    assert '(server.py:%d;' % at['monitor'] in notes
    assert '(:%d)' % at['while'] in notes and '(:%d)' % at['wait'] in notes
    assert '  1. F1 `server.py:%d` `_epg_prewarm_loop`' % at['_epg_prewarm_loop'] in section
    for text in (notes, section):
        for words in ('140730803774624', '0x7ffe719164a0', 'PythonInvoker.cpp:382-407', 'XBPython.cpp:585-601',
                      'waitForAbort(30)', 'time.sleep(30)'):
            assert words in text, words
    assert notes.rstrip('\n').endswith("- FORK_NOTES: 'Clean quit (imports.79)'.")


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
    for words in ('Application.Quit', 'Restart=always', 'one independent review', 'zeroconf.py',
                  'Services._stop', 'iterparse'):
        assert words in section, words


def test_the_counts_the_docs_give_are_the_test_files():
    tree = ast.parse(_read(HERE, TEST_FILE))
    tests = [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')]
    assert len(tests) == 10 and not any(isinstance(d, ast.Call) for n in tree.body if isinstance(n, ast.FunctionDef)
                                        for d in n.decorator_list)
    assert '%s (%d)' % (TEST_FILE, len(tests)) in _notes() and '`%s` (%d)' % (TEST_FILE, len(tests)) in _section()
    docs = [n.name for n in ast.parse(_read(HERE, 'test_imports79_docs.py')).body
            if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')]
    assert 'test_imports79_docs.py (%d)' % len(docs) in _notes() and '`test_imports79_docs.py` (%d)' % len(docs) in _section()
    for text in (_notes(), _section()):
        assert 'the 8 behaviour and guard tests fail' in text and 'the 2 pins pass' in text


def test_the_release_is_marked_once_in_the_library():
    marked = {}
    for name in sorted(os.listdir(LIB)):
        if name.endswith('.py'):
            count = _read(LIB, name).count('madteevee (imports fork, imports.79)')
            if count: marked[name] = count
    assert marked == {'server.py': 1}


def test_no_address_web_address_or_home_path():
    """The repo is public: no LAN address, web address or home path in what this release wrote (the user's
    home is only ever written as ~)."""
    texts = {'news': _news_block(), 'changelog': _entry(), 'FORK_NOTES': _section(), TEST_FILE: _read(HERE, TEST_FILE)}
    home = os.sep + 'home' + os.sep
    for name, text in texts.items():
        assert not re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', text), name
        assert 'http' + '://' not in text and 'https' + '://' not in text, name
        assert home not in text, name
