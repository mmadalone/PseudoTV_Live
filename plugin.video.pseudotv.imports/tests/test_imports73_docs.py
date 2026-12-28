# -*- coding: utf-8 -*-
"""imports.73: the version, the changelog, the add-on's "What's new" news and FORK_NOTES.

The release's docs, pinned where they could drift: one version in addon.xml, the news header and the changelog header;
the news within Kodi's limit, imports.73's block first, then imports.72's and imports.71's; the changelog pop-up
(test_imports55 keeps its 2,500 limit) saying in plain words what the user will notice, with no code words; the
engineering notes naming the code, the measurements and the upstream history; the FORK_NOTES section with the cause,
the measurements, the upstream history, the design, the decisions, the behaviour changes, the limits, the tests,
undoing it and the live checks. No setting changes (a rollback needs no settings migration); the release is marked in
cqueue.py only; no address, web address, home path or credential in any of it, in the release's tests, or in what it
wrote into the code.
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

VERSION = '0.8.0+imports.73'
SECTION = "**The service's queue keeps nothing (imports.73):**"
# The plan's pop-up, in plain words (the plan's 'What you'll notice'): one bullet, the news's and the changelog's.
POPUP = ('Kodi no longer uses about 50 MB more memory every day while this add-on runs. Its background service kept a '
         'small note for each job it ran, about 24,000 a day, and never threw them away. Nothing else changes; memory '
         'already in use comes back when Kodi restarts.')


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as fh: return fh.read()


def _addon():
    return ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own addon.xml


def _news():
    return _addon().find('.//news').text


def _entry():
    """The imports.73 changelog entry, the pop-up part and the engineering notes."""
    text = _read(ADDON, 'changelog.txt')
    start = text.index('v.%s\n' % VERSION)
    return text[start:text.index('\nv.0.8.0+imports.72\n')]


def _notes():
    return _entry().split('--- engineering notes ---\n', 1)[1]


def _section():
    text = _read(ROOT, 'FORK_NOTES.md')
    start = text.index(SECTION)
    return text[start:text.index('\n**', start + len(SECTION))]


def test_one_version_everywhere():
    # imports.74 (a deliberate edit): imports.73 is no longer the newest release. Its entry and its news block are
    # still there, after the newer ones; the add-on's version is pinned by the newest release's docs test.
    # imports.76 (a deliberate edit): imports.73's block left the news (Kodi's 1,500 characters; its _news_block
    # reader went with it); its changelog entry keeps saying it.
    version = _addon().get('version')
    assert version.startswith('0.8.0+imports.') and int(version.rpartition('.')[2]) > 73
    assert 'v%s' % VERSION not in _news()
    text = _read(ADDON, 'changelog.txt')
    assert text.count('\nv.%s\n' % VERSION) == 1 and not changelog_helpers.latestEntry(text).startswith('v.%s\n' % VERSION)


def test_the_news_fits_kodis_limit_and_says_what_changed():
    """Kodi shows at most 1,500 characters: imports.73's block leads (the pop-up's words), imports.72's and imports.71's
    follow. imports.74 (a deliberate edit): imports.74's block leads now, imports.73's (unchanged) and imports.72's
    follow, imports.71's left the news. imports.75 (a deliberate edit): imports.75's block leads, then imports.74's
    and imports.73's (unchanged, now the last, so without the newline that ended it); imports.72's left the news.

    imports.76 (a deliberate edit): imports.76's block leads, then imports.75's; imports.74's and imports.73's left the
    news, so imports.73's words are read from the pop-up part of its changelog entry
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
    assert 'v%s' % VERSION not in news and POPUP not in news
    assert _read(ADDON, 'changelog.txt').count('\nv.%s\n' % VERSION) == 1


def test_the_pop_up_says_what_you_will_notice():
    """The plan's words, above the engineering notes; within the pop-up's limit (test_imports55 holds it at 2,500);
    no code words. imports.74 (a deliberate edit): the pop-up part of imports.73's entry, no longer the newest."""
    popup = _entry().split('--- engineering notes ---', 1)[0]
    assert popup == 'v.%s\n- Fixed: %s\n' % (VERSION, POPUP)
    assert len(popup) < 2500 and popup.count('\nv.') == 0
    for words in ('about 50 MB more memory every day', 'about 24,000 a day', 'never threw them away',
                  'Nothing else changes', 'comes back when Kodi restarts'):
        assert words in popup, words
    for code in ('.py', 'cqueue', 'CustomQueue', 'Future', 'submit', 'Executor', 'executor', 'TypeError', 'futures',
                 '_exe', '_worker', 'thread', 'KB'):
        assert code not in popup, code


def test_the_engineering_notes_name_the_code_and_the_numbers():
    notes = _notes()
    for words in ('cqueue.py', 'CustomQueue._exe', 'self.futures.add(self.executor.submit(func(*args, **kwargs)))',
                  'Executor.submit', "'NoneType' object is not callable", 'CustomQueue.futures', '_worker',
                  'generator function', 'func(*args, **kwargs)', 'Enable_Executor', 'pool.py',
                  '2,096-2,164 B', '18 blocks', '2,041-2,231 B', '21,500-27,500', '24,300', '17,100', '5,700', '1,500',
                  '43-62 MB', '170 MB', '0.24 s', '0.016 s', '80,000', 'Python 3.13.5', '~/claude-work/measure-futures/',
                  '66dac385', 'dbc48d24', '57dda366', 'fa466e3d', '55418bc9', 'builder.py:487', 'tasks.py:1220',
                  'builder.py:494-500', 'tasks.py:59-64', 'test_imports73_queue_memory.py', 'test_imports73_docs.py',
                  'test_imports72_docs.py', 'test_imports71_docs.py', '86d32b16', '11 failed, 14 passed',
                  'about 2,160 B', '~/.claude/plans/queue-memory/proof-run.txt', 'Madrid, UTC, New York and Kolkata',
                  "FORK_NOTES: 'The service's queue keeps nothing (imports.73)'"):
        assert words in notes, words


def test_fork_notes_has_the_section():
    """After the imports.72 section, before 'Maintenance posture'. Its rollback names the commit to go back to, the one
    live before this release, word for word: '86d32b16' alone also appears in the Tests bullet."""
    text = _read(ROOT, 'FORK_NOTES.md')
    assert text.count(SECTION) == 1
    assert text.index('**The Up next card always shows the Next line (imports.72):**') < text.index(SECTION)
    assert text.index(SECTION) < text.index('**Maintenance posture**')
    section = _section()
    for words in ('cqueue.py:148', 'cqueue.py:33', '_worker', 'generator function', 'Executor.submit',
                  '2,096-2,164 B', '18 blocks', '2,041-2,231 B', '21,500-27,500', '24,300', '17,100', '5,700', '1,500',
                  '43-62 MB', '170 MB', '0.24 s', '0.016 s', '80,000', '~/claude-work/measure-futures/',
                  '66dac385', 'dbc48d24', '57dda366', 'fa466e3d', '55418bc9', 'builder.py:487', 'tasks.py:1220',
                  'builder.py:494-500', 'tasks.py:59-64', 'Enable_Executor', 'pool.py', '- Why:', '- Measured',
                  '- Upstream:', '- Design', '- Decisions', '- Behaviour changes:', '- Limits:', '- Tests:',
                  '- Undoing it:', '- Live checks', '86d32b16', '11 failed, 14 passed', 'about 2,160 B',
                  'move the live copy back to 86d32b16 (imports.72)',
                  '~/.claude/plans/queue-memory/proof-run.txt', '~/.claude/plans/queue-memory/deliberate-breaks.md',
                  "'v0.8.0+imports.73 installed'", 'cqueue.cpython-313.pyc', 'RssAnon', 'VmSwap'):
        assert words in section, words


def test_the_counts_in_the_docs_agree():
    """The engineering notes and the FORK_NOTES section give the same numbers."""
    notes, section = _notes(), _section()
    for name in ('test_imports73_queue_memory.py', 'test_imports73_docs.py'):
        found = [re.search(re.escape(name) + r'`? \((\d+)\)', text) for text in (notes, section)]
        assert all(found) and found[0].group(1) == found[1].group(1), name
    for pattern in (r'(\d+) pytest in the Madrid', r'(\d+) deliberate breaks', r'(\d+) failed, (\d+) passed'):
        assert re.search(pattern, notes).groups() == re.search(pattern, section).groups(), pattern
    for placeholder in ('DOCS_COUNT', 'SUITE_COUNT', 'BREAK_COUNT'): assert placeholder not in notes + section


# imports.76 (a deliberate edit): the two settings imports.76 adds (see the test below).
IMPORTS76_SETTINGS = ('Guide_Check_Interval', 'Library_Check_Mode')
# imports.78 (a deliberate edit): the setting imports.78 adds (see the test below).
IMPORTS78_SETTINGS = ('Imports_Full_Refresh_Hours',)


def test_the_setting_definitions_are_unchanged():
    """imports.73 changes no setting: the (id, type, default) of each of the 115 settings hash as at imports.70-72, so
    a rollback needs no settings migration. Enable_Executor keeps its type, default and place.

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


def marked_lines(text, marker='imports.73'):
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
    """{name: text} of what imports.73 wrote: its news block, its changelog entry, its FORK_NOTES section, its test
    files and its lines in cqueue.py (each comment run naming the release, with the line after it)."""
    # imports.74 (a deliberate edit): imports.73's news block only (imports.74's leads the news now)
    # imports.76 (a deliberate edit): imports.73's block left the news; the news as it is now is scanned instead (as
    # imports.72's docs test does)
    texts = {'news': _news(), 'changelog': _entry(), 'FORK_NOTES': _section()}
    for name in sorted(os.listdir(HERE)):
        if name.startswith('test_imports73_') and name.endswith('.py'): texts[name] = _read(HERE, name)
    for at, text in marked_lines(_read(LIB, 'cqueue.py')).items(): texts['cqueue.py:%d' % at] = text
    return texts


def test_no_address_web_address_credential_or_home_path():
    """The repo is public: no address, web address, home path or credential word in what imports.73 wrote."""
    texts = release_texts()
    assert {'news', 'changelog', 'FORK_NOTES', 'test_imports73_docs.py', 'test_imports73_queue_memory.py'} <= set(texts)
    assert len([name for name in texts if name.startswith('cqueue.py:')]) >= 1
    for name, text in texts.items():
        assert IPV4.findall(text) == [], name
        assert WEB.findall(text) == [], name
        assert HOME.findall(text) == [], name
        if not name.endswith('.py'): assert SECRET.findall(text) == [], name


def test_the_scans_see_what_they_look_for():
    # made at run time, so this file holds none of them itself (it is scanned too)
    address, web, home = '.'.join(['10', '0', '0', '1']), ['https' + '://', 'www' + '.'], '/' + 'home' + '/'
    assert IPV4.findall('at %s and 0.8.0+imports.73, then at %s.' % (address, address)) == [address, address]
    assert IPV4.findall('Python 3.13.5, 2,096-2,164 B, 0.016 s, Kodi 21.3') == []
    assert WEB.findall('see %sx and %sy' % tuple(web)) == web
    assert HOME.findall('in %sx' % home) == [home]
    assert SECRET.findall('the PIN, a password') == ['PIN', 'password']
    tagged = 'x = 1\n# madteevee (imports fork, imports.73): see %s\n# more\ny = 2\nz = 3\n' % (web[0] + 'x')
    assert marked_lines(tagged) == {2: '# madteevee (imports fork, imports.73): see %sx\n# more\ny = 2' % web[0]}


def test_only_the_queue_changed():
    """The release's code is cqueue.py's job runner: the only library file that names imports.73, and it still parses as
    Python 3.8."""
    marked = sorted(name for name in os.listdir(LIB) if name.endswith('.py') and 'imports.73' in _read(LIB, name))
    assert marked == ['cqueue.py']
    ast.parse(_read(LIB, 'cqueue.py'), feature_version=(3, 8))
