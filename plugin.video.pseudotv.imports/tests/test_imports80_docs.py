# -*- coding: utf-8 -*-
"""imports.80: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift (the pattern of the releases before, in proportion to a small
fix): one version in addon.xml, the news header and the changelog header; the news within Kodi's limit, imports.80's
one-line block first, the four older blocks unchanged after it and imports.75's block out of the news; the changelog
pop-up (test_imports55 keeps its 2,500 limit) and the news saying in plain words what the user will notice, with no
code words; the engineering notes and the FORK_NOTES section citing the fix's lines at commit 1, and those lines
holding that code; the FORK_NOTES section's parts, right after the release before's; the test counts the docs give
read from the test files; imports.80 marked in the library only where it changed; no address, web address, home path
or credential in any of it.

The older releases are named here only through values built at run time (OLDER, GONE, PREVIOUS).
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

RELEASE = 80
VERSION = '0.8.0+imports.%d' % RELEASE
SECTION = '**Pop-up timers (imports.80):**'
# The four older releases still in the news, newest first; the one that left it now; the release before's FORK_NOTES
# title.
OLDER = tuple('0.8.0+imports.%d' % (RELEASE - back) for back in (1, 2, 3, 4))
GONE = '0.8.0+imports.%d' % (RELEASE - 5)
PREVIOUS = '**Clean quit (imports.%d):**' % (RELEASE - 1)
# The commit this release's docs cite lines at (commit 1) and the live one before it (the rollback's).
LINES_AT, ROLLBACK = 'ba33b4f2', '87dc3237'
# Kodi shows at most 1,500 characters of news; the four older blocks, unchanged (the oldest the last, so without a
# newline), take 1,094 of them, so imports.80's block, its header line and its newline included, may take at most 406.
NEWS_LIMIT, OLDER_BLOCKS = 1500, 1094
BLOCK_LIMIT = NEWS_LIMIT - OLDER_BLOCKS

# The plan's 'What you'll notice', in plain words: the news ...
NEWS = ("- Fixed: Kodi no longer waits up to 5 minutes to quit after you closed one of this add-on's messages.",)
# ... and the changelog pop-up, shown once after the update.
POPUP = (
    "- Fixed: Kodi no longer waits up to 5 minutes to quit after you closed one of this add-on's messages, such as "
    "this \"What's new\" message after an update. Each message closes itself after 5 minutes if nobody closes it, "
    "and that countdown kept running after you had closed the message: a quit of Kodi (its Exit menu, or a clean "
    "stop of the box's Kodi service) in those 5 minutes waited for it. The countdown now ends when the message "
    "closes.",
    '- Note: a message you leave open still closes itself after 5 minutes. Nothing else changes on the TV, and '
    'there is no new setting.',
)
# What the user will notice (the plan): in both, and in the pop-up only.
NOTICED = ('Kodi no longer waits up to 5 minutes to quit', "closed one of this add-on's messages")
NOTICED_POPUP = ('"What\'s new" message', 'closes itself after 5 minutes', 'countdown', 'Exit menu', 'clean stop',
                 'leave open', 'Nothing else changes on the TV', 'no new setting')
# Words a non-developer should not meet in the news or the pop-up.
CODE_WORDS = ('.py', '_', 'thread', 'Thread', 'timer', 'Timer', 'Monitor', 'sleep', 'abort', 'Abort', 'join',
              'daemon', 'loop', 'invoker', 'Invoker', 'RunScript', 'script', 'Dialog', 'dialog', 'cancel', 'SIGTERM',
              'kill', 'systemd', 'systemctl', 'imports.7', 'interpreter', 'Python', 'XML', 'xml', 'cache', 'JSON',
              '%s', 'MB', 'popup', 'pop-up')
# The parts of the FORK_NOTES section, in order.
PARTS = ('- Why:', '- The fix (lines as at %s):' % LINES_AT, '- Decisions', '- Behaviour changes', '- Left out',
         '- Tests:', '- Undoing it:', '- Live checks')
# The lines the docs cite at commit 1: (name, file, the line's code).
CODE = (('helper', 'kodi.py', '    def _stopAutoclose(timer, wait=1.0):'),
        ('cancel', 'kodi.py', '        timer.cancel()'),
        ('join', 'kodi.py', '        if timer.is_alive() and timer is not threading.current_thread(): timer.join(wait)'),
        ('ok', 'kodi.py', '            timer = timerit(self._closeOkDialog)(autoclose) if autoclose > 0 else None'),
        ('tv', 'kodi.py', '            timer = timerit(self._closeTextViewer)(autoclose) if autoclose > 0 else None'),
        ('qr', 'kodi.py', '            finally: self._stopAutoclose(qr.acThread)'),
        ('run', 'tasks.py', "            BUILTIN.executescript('special://home/addons/%s/resources/lib/utilities.py, "
                            "Show_Changelog'%(ADDON_ID))"),
        ('show', 'utilities.py', '                DIALOG.textviewer(txt, heading=(LANGUAGE(32045)%(ADDON_NAME,'
                                 'ADDON_VERSION)),usemono=True)'),
        ('delay', 'constants.py', 'AUTOCLOSE_DELAY     = 300  #secs'))
TEST_FILE = 'test_imports80_popup_timers.py'


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _news():
    return _addon().find('.//news').text


def _news_block():
    """imports.80's block of the news: its header line and its line, up to the release before's header.

    imports.81 (a deliberate edit): it no longer leads the news (imports.81's block does), so it is cut from its own
    header."""
    news = _news()
    return news[news.index('v%s\n' % VERSION):news.index('v%s\n' % OLDER[0])]


def _entry():
    """The imports.80 changelog entry, the pop-up part and the engineering notes."""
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
    'tasks.py': ((35, 0, 36, 2), (223, 0, 226, 12), (382, 0, 397, 9), (394, 1, 417, 2), (400, 1, 424, 1), (420, 9, 444, 1), (435, 0, 452, 1), (437, 9, 454, 1), (451, 1, 460, 2), (455, 0, 466, 1), (457, 2, 468, 4), (461, 0, 475, 171), (465, 0, 650, 8)),
    'utilities.py': ((21, 0, 22, 1), (173, 0, 175, 3)),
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
    """{name: its line number} of the cited code (commit 2 leaves the library as commit 1 left it).

    imports.81 (a deliberate edit): found where the code is now and given as at 084bd7a8 (MOVED81), as cited."""
    found = {}
    for name, fname, code in CODE:
        src = _read(LIB, fname).split('\n')
        hits = [i + 1 for i, line in enumerate(src) if line == code]
        assert len(hits) == 1, (name, hits)
        found[name] = _line81_then(fname, hits[0])
    return found


def _tests(fname):
    tree = ast.parse(_read(HERE, fname))
    return [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')]


def test_one_version_everywhere():
    # imports.81 (a deliberate edit): imports.80 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > RELEASE
    assert 'v%s\n' % VERSION in _news() and not _news().startswith('v%s\n' % VERSION)
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    """Kodi shows at most 1,500 characters: imports.80's one-line block leads, then the four older blocks, as they
    were (1,094 characters, the oldest still the last); imports.75's block left the news (its changelog entry keeps
    saying it).

    imports.81 (a deliberate edit): imports.81's block leads, then imports.80's (unchanged) and the four older
    blocks, as they were."""
    news = _news()
    assert len(news) <= NEWS_LIMIT
    # imports.82 (a deliberate edit): imports.82's block leads, before the blocks listed above; none left the news.
    # imports.83 (a deliberate edit): imports.83's block leads, before the blocks listed above; imports.76's left the news.
    # imports.84 (a deliberate edit): imports.84's block leads, before the blocks listed above; none left the news.
    assert [line for line in news.splitlines() if line.startswith('v0.8.0+imports.')] == [
        'v0.8.0+imports.%d' % (RELEASE + 4), 'v0.8.0+imports.%d' % (RELEASE + 3), 'v0.8.0+imports.%d' % (RELEASE + 2), 'v0.8.0+imports.%d' % (RELEASE + 1)] + ['v%s' % version for version in (VERSION,) + OLDER[:3]]
    assert _news_block() == 'v%s\n%s\n' % (VERSION, '\n'.join(NEWS))
    assert len(_news_block()) <= BLOCK_LIMIT
    assert len(news) - news.index('v%s\n' % OLDER[0]) == 591     # imports.83: imports.76's left them
    assert not news.endswith('\n')
    assert 'v%s' % GONE not in news
    assert '\nv.%s\n' % GONE in _read(ADDON, 'changelog.txt')


def test_the_pop_up_says_what_you_will_notice():
    """The plan's words, above the engineering notes; within the pop-up's limit (test_imports55 holds it at 2,500).
    imports.81 (a deliberate edit): the pop-up part of imports.80's entry, no longer the newest."""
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
    assert notes.startswith('- Pop-up timers: ') and 'Lines as at %s.' % LINES_AT in notes
    assert ("- 1 F1 a pop-up's auto-close timer ends when the pop-up closes. kodi.py:%d Dialog._stopAutoclose"
            % at['helper']) in notes
    assert '(:%d)' % at['cancel'] in notes and '(:%d)' % at['join'] in notes
    assert 'okDialog (kodi.py:%d)' % at['ok'] in notes and 'textviewer (kodi.py:%d)' % at['tv'] in notes
    assert 'doModal (kodi.py:%d)' % at['qr'] in notes
    assert 'tasks.py:%d' % at['run'] in notes and 'utilities.py:%d' % at['show'] in notes
    assert 'constants.py:%d AUTOCLOSE_DELAY' % at['delay'] in notes
    assert '  1. F1 `kodi.py:%d` `Dialog._stopAutoclose(timer, wait=1.0)`' % at['helper'] in section
    for name, cite in (('cancel', '(`:%d`)'), ('join', '(`:%d`)'), ('ok', '(`kodi.py:%d`)'), ('tv', '(`kodi.py:%d`)'),
                       ('qr', '(`kodi.py:%d`)'), ('run', '`tasks.py:%d`'), ('show', '`utilities.py:%d`'),
                       ('delay', '`constants.py:%d`')):
        assert cite % at[name] in section, name
    for text in (notes, section):
        for words in ('140729267250368', '0x7ffe15fbe4c0', 'PythonInvoker.cpp:382-407', ':466-473',
                      'Window.cpp:430-436', 'Show_Changelog', 'Script invoked without an addon', '300.0 s',
                      'imports.100'):
            assert words in text, words
    assert notes.rstrip('\n').endswith("- FORK_NOTES: 'Pop-up timers (imports.80)'.")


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
    for words in ('Application.Quit', 'Restart=always', 'one independent review', 'all three pop-ups',
                  'released together', 'waiting on thread', 'pool.timerit'):
        assert words in section, words


def test_the_counts_the_docs_give_are_the_test_files():
    tests, docs = _tests(TEST_FILE), _tests('test_imports80_docs.py')
    assert len(tests) == 9
    for text, fmt in ((_notes(), '%s (%d)'), (_section(), '`%s` (%d)')):
        assert fmt % (TEST_FILE, len(tests)) in text
        assert fmt % ('test_imports80_docs.py', len(docs)) in text
        assert ("the 8 tests of a closed or stopped dialog, the QR window's Back, the helper, the end-to-end run "
                'and the tripwire fail') in text


def test_the_release_is_marked_in_the_library_only_where_it_changed():
    marked = {}
    for name in sorted(os.listdir(LIB)):
        if name.endswith('.py'):
            count = _read(LIB, name).count('madteevee (imports fork, imports.80)')
            if count: marked[name] = count
    assert marked == {'kodi.py': 4}   # the helper, okDialog, qrDialog, textviewer


def test_no_address_web_address_or_home_path():
    """The repo is public: no LAN address, web address or home path in what this release wrote (the user's
    home is only ever written as ~)."""
    texts = {'news': _news_block(), 'changelog': _entry(), 'FORK_NOTES': _section(), TEST_FILE: _read(HERE, TEST_FILE)}
    home = os.sep + 'home' + os.sep
    for name, text in texts.items():
        assert not re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', text), name
        assert 'http' + '://' not in text and 'https' + '://' not in text, name
        assert home not in text, name
