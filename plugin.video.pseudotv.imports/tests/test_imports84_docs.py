# -*- coding: utf-8 -*-
"""imports.84: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift (the pattern of test_imports83_docs.py): one version in addon.xml,
the news header and the changelog header; the news within Kodi's limit, imports.84's one-line block first and the
seven older blocks unchanged after it; the changelog pop-up and the news in plain words; the engineering notes and the
FORK_NOTES section citing the code's lines at commit 1; the FORK_NOTES section's parts, right after the release
before's; the test counts read from the test files; no address, web address, home path or credential in any of it.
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

RELEASE = 84
VERSION = '0.8.0+imports.%d' % RELEASE
SECTION = '**Up next on live TV (imports.84):**'
OLDER = tuple('0.8.0+imports.%d' % (RELEASE - back) for back in (1, 2, 3, 4, 5, 6, 7))
PREVIOUS = '**No empty Up next square (imports.%d):**' % (RELEASE - 1)
# The live commit before this release (the rollback's).
ROLLBACK = 'c1536dfe'
# Kodi shows at most 1,500 characters of news; the seven older blocks, unchanged, take 1,107 of them.
NEWS_LIMIT, OLDER_BLOCKS = 1500, 1107

# What the user will see (the plan's part 2), in plain words: the news ...
NEWS = ("- New: the \"Up next\" card now also shows on live TV, about 5 minutes before a show ends, without a sound.",)
# ... and the changelog pop-up, shown once after the update.
POPUP = (
    "- New: the \"Up next\" card now also shows on live TV channels, 5 minutes before the TV guide says the show ends (later "
    "for shows shorter than 20 minutes). It names the next show and shows its picture, or the channel's logo when the guide "
    "has no picture. It makes no sound on live TV.",
    "- Note: any button hides the card and still does its normal job. The card is only as right as the guide: when a "
    "channel runs late, it comes too early. After a long pause it stays away until you change channel.",
    "- Note: it follows your \"Show OnNext\" setting and the card's position. There is no new setting. Your own channels "
    "work as before.",
)
NOTICED = ('"Up next" card', 'live TV', '5 minutes before')
NOTICED_POPUP = ("the channel's logo", 'no sound', 'any button hides', 'runs late', 'After a long pause', 'no new setting', 'as before')
# Words a non-developer should not meet in the news or the pop-up.
CODE_WORDS = ('.py', '_', 'control', 'Control', 'visible', 'animation', 'overlay', 'Overlay', 'PVR', 'EPG', 'JSON', 'thread', 'tick',
              'property', 'condition', 'label', 'class', 'imports.', 'Python', '%s')
# The parts of the FORK_NOTES section, in order.
PARTS = ('- Why:', '- How it works (lines as at ', '- Decisions', '- Behaviour changes', '- Limits', '- Tests:', '- Undoing it:', '- Live checks')
# The lines the docs cite at commit 1: (name, file, the line's code).
CODE = (('check', 'services.py', '    def _chkLiveOnNext(self):'),
        ('worker', 'services.py', '    def _showLiveOnNext(self, epoch, latest):'),
        ('loop', 'services.py', '                        self.player._chkLiveOnNext()'),
        ('base', 'overlay.py', 'class OnNextCard(object):'),
        ('live', 'overlay.py', 'class LiveOnNext(OnNextCard):'),
        ('step', 'onnext_helpers.py', 'def live_step(track, epoch, now, left, length):'),
        ('card', 'onnext_helpers.py', 'def live_card(details, to_epoch, latest):'))
TEST_FILE = 'test_imports84_live_upnext.py'


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _news():
    return _addon().find('.//news').text


def _news_block():
    """imports.84's block of the news: its header line and its line, up to the release before's header."""
    news = _news()
    return news[:news.index('v%s\n' % OLDER[0])]


def _entry():
    """The imports.84 changelog entry, the pop-up part and the engineering notes."""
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
    assert _addon().get('version') == VERSION
    assert _news().startswith('v%s\n' % VERSION)
    text = _read(ADDON, 'changelog.txt')
    assert changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)
    assert text.count('\nv.%s\n' % VERSION) == 1


def test_the_news_fits_kodis_limit_and_says_what_changed():
    news = _news()
    assert len(news) <= NEWS_LIMIT and not news.endswith('\n')
    assert [line for line in news.splitlines() if line.startswith('v0.8.0+imports.')] == ['v%s' % version for version in (VERSION,) + OLDER]
    assert _news_block() == 'v%s\n%s\n' % (VERSION, '\n'.join(NEWS))
    assert len(news) - len(_news_block()) == OLDER_BLOCKS


def test_the_pop_up_says_what_you_will_notice_in_plain_words():
    popup = changelog_helpers.latestEntry(_read(ADDON, 'changelog.txt'))
    assert popup == 'v.%s\n%s' % (VERSION, '\n'.join(POPUP)) and len(popup) < 2500
    texts = (('news', '\n'.join(NEWS)), ('pop-up', '\n'.join(POPUP)))
    for name, text in texts:
        assert not [w for w in NOTICED if w not in text], name
        assert not [w for w in CODE_WORDS if w in text], name
    assert not [w for w in NOTICED_POPUP if w not in texts[1][1]]


def test_the_notes_and_the_section_cite_the_fix_where_it_is():
    """The library holds the cited code on exactly the lines the notes and the section give."""
    notes, section = _notes(), _section()
    assert re.search(r'Lines as at [0-9a-f]{8}\.', notes).group(0)[-9:-1] == re.search(r'lines as at ([0-9a-f]{8})\)', section).group(1)
    for name, fname, code in CODE:
        hits = [i + 1 for i, line in enumerate(_read(LIB, fname).split('\n')) if line == code]
        assert len(hits) == 1, (name, hits)
        assert re.search(r'\b%s:%d\b' % (re.escape(fname), hits[0]), notes), name
        assert '`%s:%d`' % (fname, hits[0]) in section, name
    for text in (notes, section):
        for words in ('PVR.EpgEventRemainingTime', 'removeControl', '864 sequences', 'WINDOW_READY', 'channel logo'):
            assert words in text, words
    assert notes.rstrip('\n').endswith("- FORK_NOTES: 'Up next on live TV (imports.84)'.")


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
        for fname in (TEST_FILE, 'test_imports84_docs.py'):
            assert fmt % (fname, len(_tests(fname))) in text, fname


def test_no_address_web_address_or_home_path():
    """The repo is public: no LAN address, web address or home path in what this release wrote."""
    home = os.sep + 'home' + os.sep
    for name, text in {'news': _news_block(), 'changelog': _entry(), 'FORK_NOTES': _section(), TEST_FILE: _read(HERE, TEST_FILE)}.items():
        assert not re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', text), name
        assert 'http' + '://' not in text and 'https' + '://' not in text, name
        assert home not in text, name
