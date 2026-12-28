# -*- coding: utf-8 -*-
"""imports.83: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift (the pattern of test_imports82_docs.py): one version in addon.xml,
the news header and the changelog header; the news within Kodi's limit, imports.83's one-line block first and the six
older blocks unchanged after it (the seventh left the news, its changelog entry keeps saying it); the changelog pop-up
and the news in plain words; the engineering notes and the FORK_NOTES section citing the fix's lines at commit 1, and
those lines holding that code; the FORK_NOTES section's parts, right after the release before's; the test counts read
from the test files; no address, web address, home path or credential in any of it.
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

RELEASE = 83
VERSION = '0.8.0+imports.%d' % RELEASE
SECTION = '**No empty Up next square (imports.83):**'
OLDER = tuple('0.8.0+imports.%d' % (RELEASE - back) for back in (1, 2, 3, 4, 5, 6))
GONE = '0.8.0+imports.%d' % (RELEASE - 7)
PREVIOUS = '**Renamed channel keeps playing (imports.%d):**' % (RELEASE - 1)
# The live commit before this release (the rollback's).
ROLLBACK = '5c30e77e'
# Kodi shows at most 1,500 characters of news; the six older blocks, unchanged, take 991 of them.
NEWS_LIMIT, OLDER_BLOCKS = 1500, 991

# The plan's 'Behaviour change', in plain words: the news ...
NEWS = ("- Fixed: an empty \"Up next\" square no longer flashes when you switch to one of your own channels.",)
# ... and the changelog pop-up, shown once after the update.
POPUP = (
    "- Fixed: when you switched to one of your own channels, or when its next show began, an empty \"Up next\" square "
    "could flash in the corner of the picture. It no longer does.",
    "- Note: the real \"Up next\" card near the end of a show looks and works as before. There is no new setting.",
)
NOTICED = ('empty "Up next" square', 'your own channels', 'no longer')
NOTICED_POPUP = ('flash in the corner', 'its next show began', 'as before', 'no new setting')
# Words a non-developer should not meet in the news or the pop-up.
CODE_WORDS = ('.py', '_', 'control', 'Control', 'visible', 'animation', 'fade', 'redraw', 'frame', 'overlay', 'Overlay', 'texture',
              'render', 'property', 'condition', 'thread', 'JSON', 'imports.', 'Python', '%s')
# The parts of the FORK_NOTES section, in order.
PARTS = ('- Why:', '- The fix (lines as at ', '- Behaviour change', '- Left out', '- Tests:', '- Undoing it:', '- Live checks')
# The lines the docs cite at commit 1: (name, file, the line's code).
CODE = (('add', 'overlay.py', '    def _addControl(self, control, visible: bool=True):'),
        ('hide', 'overlay.py', '                if not visible: control.setVisible(False)'),
        ('card', 'overlay.py', '            self._addControl(control, visible=False)'))
# imports.84 (a deliberate edit): the lines of CODE as the docs cite them, as at c1536dfe; the code is still there.
CITED = {'add': 249, 'hide': 256, 'card': 387}
TEST_FILE = 'test_imports83_empty_square.py'


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _news():
    return _addon().find('.//news').text


def _news_block():
    """imports.83's block of the news: its header line and its line, up to the release before's header.

    imports.84 (a deliberate edit): it no longer leads the news (imports.84's block does), so it is cut from its own
    header."""
    news = _news()
    return news[news.index('v%s\n' % VERSION):news.index('v%s\n' % OLDER[0])]


def _entry():
    """The imports.83 changelog entry, the pop-up part and the engineering notes."""
    text = _read(ADDON, 'changelog.txt')
    return text[text.index('v.%s\n' % VERSION):text.index('\nv.%s\n' % OLDER[0])]


def _notes():
    return _entry().split('--- engineering notes ---\n', 1)[1]


def _section():
    text = _read(ROOT, 'FORK_NOTES.md')
    start = text.index(SECTION)
    return text[start:text.index('\n**', start + len(SECTION))]


def _tests(fname):
    return [n.name for n in ast.parse(_read(HERE, fname)).body if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')]


def test_one_version_everywhere():
    # imports.84 (a deliberate edit): imports.83 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > RELEASE
    assert 'v%s\n' % VERSION in _news() and not _news().startswith('v%s\n' % VERSION)
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    news = _news()
    assert len(news) <= NEWS_LIMIT and not news.endswith('\n')
    assert [line for line in news.splitlines() if line.startswith('v0.8.0+imports.')] == [
        'v0.8.0+imports.%d' % (RELEASE + 1)] + ['v%s' % version for version in (VERSION,) + OLDER]   # imports.84 (a deliberate edit): its block leads
    assert _news_block() == 'v%s\n%s\n' % (VERSION, '\n'.join(NEWS))
    assert len(news) - news.index('v%s\n' % OLDER[0]) == OLDER_BLOCKS
    assert _read(ADDON, 'changelog.txt').count('\nv.%s\n' % GONE) == 1


def test_the_pop_up_says_what_you_will_notice_in_plain_words():
    # imports.84 (a deliberate edit): the pop-up part of imports.83's entry, no longer the newest
    popup = _entry().split('--- engineering notes ---', 1)[0]
    assert popup == 'v.%s\n%s\n' % (VERSION, '\n'.join(POPUP)) and len(popup) < 2500
    texts = (('news', '\n'.join(NEWS)), ('pop-up', '\n'.join(POPUP)))
    for name, text in texts:
        assert not [w for w in NOTICED if w not in text], name
        assert not [w for w in CODE_WORDS if w in text], name
    assert not [w for w in NOTICED_POPUP if w not in texts[1][1]]


def test_the_notes_and_the_section_cite_the_fix_where_it_is():
    """The library holds the cited code; the notes and the section give the lines it had in their release."""
    notes, section = _notes(), _section()
    assert re.search(r'Lines as at [0-9a-f]{8}\.', notes).group(0)[-9:-1] == re.search(r'lines as at ([0-9a-f]{8})\)', section).group(1)
    for name, fname, code in CODE:
        hits = [i + 1 for i, line in enumerate(_read(LIB, fname).split('\n')) if line == code]
        assert len(hits) == 1, (name, hits)
        # imports.84 (a deliberate edit): it moved the code; the docs keep the lines of their own release (CITED)
        assert re.search(r'\b%s:%d\b' % (re.escape(fname), CITED[name]), notes), name
        assert '`%s:%d`' % (fname, CITED[name]) in section, name
    for text in (notes, section):
        for words in ('14:12:29', '240 ms', '250 ms', 'GUIControl.cpp', 'GUITexture.cpp', 'setVisible'):
            assert words in text, words
    assert notes.rstrip('\n').endswith("- FORK_NOTES: 'No empty Up next square (imports.83)'.")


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


def test_the_counts_the_docs_give_are_the_test_files():
    for text, fmt in ((_notes(), '%s (%d)'), (_section(), '`%s` (%d)')):
        for fname in (TEST_FILE, 'test_imports83_docs.py'):
            assert fmt % (fname, len(_tests(fname))) in text, fname


def test_no_address_web_address_or_home_path():
    """The repo is public: no LAN address, web address or home path in what this release wrote."""
    home = os.sep + 'home' + os.sep
    for name, text in {'news': _news_block(), 'changelog': _entry(), 'FORK_NOTES': _section(), TEST_FILE: _read(HERE, TEST_FILE)}.items():
        assert not re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', text), name
        assert 'http' + '://' not in text and 'https' + '://' not in text, name
        assert home not in text, name
