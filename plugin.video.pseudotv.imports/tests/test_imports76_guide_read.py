# -*- coding: utf-8 -*-
"""imports.76, M1 and M4's loadData (the guide memory half): each load of pseudotv.xml reads the file ONCE, in one
streaming pass, and holds little more than what it keeps.

Before (imports.75), XMLTVS._load ran loadChannels, loadData and loadProgrammes. Each read the whole file as one
text and parsed it into one whole tree: three reads and three trees per load, about 338 MB at the peak for the
box's 44 MB guide, and a top-up of 13 channels loaded the guide 27 times. Now XMLTVS.loadGuide calls
xmltv.read_guide once: it reads GUIDE_READ_CHUNK bytes at a time (Kodi's File.readBytes), decodes them strictly and
incrementally, feeds a pull parser, converts each channel and programme when its end tag has been read and removes
it from the tree. Anything wrong (bytes that are not UTF-8, a letter cut off at the end, a document cut short, an
error after the last programme) gives None and marks the copy "load failed", and nothing read before the error is
kept; an empty or missing file is an empty guide, not a failure. loadData opens nothing: a copy's header is always
made fresh.

Every test runs the REAL XMLTVS and xmltv code, reading through kodi_faithful.FaithfulFile (Kodi 21.3's byte reads,
install_files); the channel list (channels.Channels) is the only stand-in. Each test named "fails on imports.75"
fails against 57c970c6's code for the reason given; the others pin behaviour that holds on both.
"""
import calendar
import io
import math
import time
import tracemalloc

import pytest
import xbmc
import xbmcvfs

import channels as channels_mod
import loopguard_helpers
import xmltv as xmltv_mod
import xmltvs as xmltvs_mod
from kodi_faithful import FaithfulFile, install_files


SLUG     = '@PseudoTV_Live'
CUSTOM   = 'c' * 32 + SLUG
STALE    = 'd' * 32 + SLUG
IMP      = 'imp76'
IMPORTED = 'one@' + IMP
MB       = 1024 * 1024
CHUNK    = 64 * 1024   # the plan's piece size (xmltv.GUIDE_READ_CHUNK)
FUTURE   = ('20991201100000 +0000', '20991201110000 +0000', '20991201120000 +0000')
# Letters of two, three and four UTF-8 bytes, so that pieces of 1-7 bytes split each of them somewhere.
LETTERS  = 'Café €5 \U0001f3ac'


@pytest.fixture(autouse=True)
def fresh_memories(monkeypatch):
    """The once-per-session memory of the guide's ERROR lines starts empty in every test."""
    monkeypatch.setattr(xmltv_mod, '_READ_ERRORS', loopguard_helpers.Failures())


class Log(object):
    """log(msg, level) recorded."""

    def __init__(self):
        self.lines = []

    def __call__(self, msg, level=xbmc.LOGDEBUG):
        self.lines.append((msg, level))

    def at(self, level, needle=''):
        return [m for m, lvl in self.lines if lvl == level and needle in m]


class Playlist(object):
    """The guide copy's playlist (XMLTVS.m3u): station and recording removals recorded."""

    def __init__(self):
        self.calls = []

    def delStation(self, item):
        self.calls.append(('delStation', item.get('id')))

    def delRecording(self, item):
        self.calls.append(('delRecording', item.get('id')))


def _channel_list(monkeypatch, ids=(CUSTOM, STALE, IMPORTED), imports=(IMP,)):
    """channels.Channels for cleanSelf: these channel records (enabled) and these imports."""

    class _Channels(object):
        def __init__(self, *a, **k): pass

        def getChannels(self):
            return [{'id': cid, 'enabled': True} for cid in ids]

        def getImports(self):
            return [{'id': iid} for iid in imports]
    monkeypatch.setattr(channels_mod, 'Channels', _Channels)


def _xmltv_time(epoch):
    return time.strftime('%Y%m%d%H%M%S', time.gmtime(epoch)) + ' +0000'


def _programme(cid, start, stop, title, extra=''):
    return ('<programme start="%s" stop="%s" channel="%s" catchup-id="">\n'
            '  <title lang="es">%s</title>\n  <desc lang="es">Plot of %s</desc>%s\n</programme>\n'
            % (start, stop, cid, title, title, extra))


def _guide_text(date='20200101000000', stale=False):
    """A small guide: a Custom channel and an imported one, each with programmes in 2099; letters of 2-4 bytes in
    names, titles and an attribute. `stale`: plus a Custom channel whose only programme ended an hour ago."""
    chans = ''.join('<channel id="%s">\n  <display-name lang="es">%s %s</display-name>\n  <icon src="logo-%d.png" />\n'
                    '</channel>\n' % (cid, name, LETTERS, n)
                    for n, (cid, name) in enumerate(((CUSTOM, 'Uno'), (IMPORTED, 'Dos'))))
    progs = ''
    for cid in (CUSTOM, IMPORTED):
        for n in range(len(FUTURE) - 1):
            progs += _programme(cid, FUTURE[n], FUTURE[n + 1], 'Show %d %s' % (n, LETTERS),
                                '\n  <rating system="ACB €"><value>%d</value></rating>' % (7 + n))
    if stale:
        now = int(time.time())
        chans += '<channel id="%s">\n  <display-name lang="es">Viejo</display-name>\n</channel>\n' % (STALE,)
        progs += _programme(STALE, _xmltv_time(now - 7200), _xmltv_time(now - 3600), 'Aired')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<tv date="%s" generator-info-name="Old é">\n%s%s</tv>\n'
            % (date, chans, progs))


def _write(tmp_path, content):
    path = tmp_path / 'pseudotv.xml'
    path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
    return path


def _load(monkeypatch, path, m3u=None):
    """The REAL XMLTVS over `path` (read through FaithfulFile; no playlist load); returns (guide, its log, the
    xmltv module's log)."""
    _channel_list(monkeypatch)
    log, xlog = Log(), Log()
    monkeypatch.setattr(xmltvs_mod.XMLTVS, 'log', lambda self, msg, level=xbmc.LOGDEBUG: log(msg, level))
    monkeypatch.setattr(xmltv_mod, 'log', xlog)
    guide = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=Playlist() if m3u is None else m3u)
    return guide, log, xlog


def _opened_guide(opened, path):
    return [f for f in opened if f.path == str(path)]


def _content(guide):
    return guide.XMLTVDATA['channels'], guide.XMLTVDATA['recordings'], guide.XMLTVDATA['programmes']


# ================================================================ one read per load

def test_one_load_opens_the_guide_once_and_reads_it_once_in_pieces(monkeypatch, tmp_path):
    """Fails on imports.75: three opens, each reading the whole file in one piece (read(), Kodi's readBytes(0))."""
    filler = ''.join(_programme(IMPORTED, FUTURE[0], FUTURE[1], 'Filler %d' % n) for n in range(1500))
    path = _write(tmp_path, _guide_text().replace('</tv>', filler + '</tv>'))
    size = path.stat().st_size
    assert size > 3 * CHUNK
    opened = install_files(monkeypatch, xbmcvfs)
    guide, _log, _xlog = _load(monkeypatch, path)
    assert guide.loadFailed is False and len(guide.XMLTVDATA['programmes']) == 4 + 1500
    handles = _opened_guide(opened, path)
    assert len(handles) == 1 and handles[0].closed
    reads = handles[0].reads
    assert [asked for asked, _given in reads] == [CHUNK] * len(reads)
    assert sum(given for _asked, given in reads) == size
    assert reads[-1][1] == 0 and all(given > 0 for _asked, given in reads[:-1])
    assert len(reads) == math.ceil(size / CHUNK) + 1
    assert xmltv_mod.GUIDE_READ_CHUNK == CHUNK


@pytest.mark.parametrize('chunk', [1, 2, 3, 4, 5, 6, 7])
def test_pieces_of_1_to_7_bytes_give_the_same_guide(monkeypatch, tmp_path, chunk):
    """Behaviour pin: letters of two, three and four bytes split across pieces are joined before they are parsed
    (also in attributes), so the result does not depend on where the pieces end."""
    path = _write(tmp_path, _guide_text())
    install_files(monkeypatch, xbmcvfs)
    whole, _log, _xlog = _load(monkeypatch, path)
    monkeypatch.setattr(xmltv_mod, 'GUIDE_READ_CHUNK', chunk, raising=False)
    pieces, _log, xlog = _load(monkeypatch, path)
    assert pieces.loadFailed is False and xlog.at(xbmc.LOGERROR) == []
    assert _content(pieces) == _content(whole)
    names = sorted(c['display-name'][0][0] for c in pieces.XMLTVDATA['channels'])
    assert names == ['Dos %s' % LETTERS, 'Uno %s' % LETTERS]
    assert [p['title'][0][0] for p in pieces.XMLTVDATA['programmes']].count('Show 0 %s' % LETTERS) == 2


@pytest.mark.parametrize('chunk', [1, 3, 7, 64 * 1024])
def test_read_guide_answers_the_three_parts_in_any_piece_size(monkeypatch, chunk):
    """read_guide's own answer: (the <tv> attributes, the channels, the programmes), the same for any piece size.
    Fails on imports.75: there is no read_guide."""
    monkeypatch.setattr(xmltv_mod, 'GUIDE_READ_CHUNK', chunk, raising=False)
    data, channels, programmes = xmltv_mod.read_guide(io.BytesIO(_guide_text().encode('utf-8')))
    assert data == {'date': '20200101000000', 'generator-info-name': 'Old é'}
    assert [c['id'] for c in channels] == [CUSTOM, IMPORTED]
    assert channels[0]['icon'] == [{'src': 'logo-0.png'}]
    assert [(p['channel'], p['start']) for p in programmes] == [(CUSTOM, FUTURE[0]), (CUSTOM, FUTURE[1]),
                                                                (IMPORTED, FUTURE[0]), (IMPORTED, FUTURE[1])]
    assert programmes[0]['rating'] == [{'system': 'ACB €', 'value': '7'}]


def test_a_channel_without_an_icon_still_gets_its_error_line(monkeypatch):
    """Behaviour pin: read_channels' "Icon element missing" ERROR and its empty icon list came along into the
    streaming reader (_channel_item)."""
    log = Log()
    monkeypatch.setattr(xmltv_mod, 'log', log)
    text = '<tv><channel id="%s"><display-name>Uno</display-name></channel></tv>' % (CUSTOM,)
    channels = xmltv_mod.read_channels(io.BytesIO(text.encode('utf-8')))
    assert channels == [{'id': CUSTOM, 'display-name': [('Uno', '')], 'icon': []}]
    assert log.at(xbmc.LOGERROR) == ['Icon element missing or malformed']


# ================================================================ a broken guide: None, marked, nothing kept

def _broken(case):
    good = _guide_text().encode('utf-8')
    if case == 'not-utf8':               # one Latin-1 byte after the first programmes
        return good.replace('Show 1 '.encode('utf-8'), b'Show 1 \xe9 ', 1)
    if case == 'letter-cut-at-the-end':  # the first byte of a two-byte letter after </tv>
        return good + 'é'.encode('utf-8')[:1]
    if case == 'no-closing-tv':
        return good[:good.rindex(b'</tv>')]
    if case == 'error-after-the-last-programme':
        return good.replace(b'</tv>', b'<extra></tv>')
    raise AssertionError(case)


BROKEN_CASES = ['not-utf8', 'letter-cut-at-the-end', 'no-closing-tv', 'error-after-the-last-programme']


@pytest.mark.parametrize('case', BROKEN_CASES)
def test_a_broken_guide_marks_the_copy_and_keeps_nothing(monkeypatch, tmp_path, case):
    """The copy is "load failed" (nothing is saved over the file) and holds no channel or programme, even those
    read before the error; one ERROR line, naming read_guide. Fails on imports.75: the line named read_channels
    (the first of its three reads)."""
    path = _write(tmp_path, _broken(case))
    install_files(monkeypatch, xbmcvfs)
    guide, _log, xlog = _load(monkeypatch, path)
    assert guide.loadFailed is True
    assert _content(guide) == ([], [], [])
    errors = xlog.at(xbmc.LOGERROR)
    assert len(errors) == 1 and errors[0].startswith('read_guide, the guide could not be read: '), errors


@pytest.mark.parametrize('chunk', [1, 3, 64 * 1024])
@pytest.mark.parametrize('case', BROKEN_CASES)
def test_read_guide_answers_none_and_never_part_of_the_guide(monkeypatch, case, chunk):
    """Whatever the piece size: None, never the channels and programmes read before the error. Fails on imports.75:
    there is no read_guide."""
    monkeypatch.setattr(xmltv_mod, 'log', Log())
    monkeypatch.setattr(xmltv_mod, 'GUIDE_READ_CHUNK', chunk, raising=False)
    assert xmltv_mod.read_guide(io.BytesIO(_broken(case))) is None


def test_a_file_read_as_text_is_refused(monkeypatch):
    """The reader takes bytes only (Kodi's readBytes, or a binary file object): a reader that hands back text (a
    text-mode file) makes the guide unreadable rather than being decoded twice. Deliberate: no special case for a
    stand-in's text. Fails on imports.75: there is no read_guide."""
    log = Log()
    monkeypatch.setattr(xmltv_mod, 'log', log)
    assert xmltv_mod.read_guide(io.StringIO(_guide_text())) is None
    errors = log.at(xbmc.LOGERROR)
    assert len(errors) == 1 and 'TypeError' in errors[0]


@pytest.mark.parametrize('content', [None, b''], ids=['missing', 'empty'])
def test_an_empty_or_missing_guide_is_not_a_failure(monkeypatch, tmp_path, content):
    """Behaviour pin: Kodi reads a missing file as empty; an empty guide is an empty copy, never "load failed",
    with no ERROR line."""
    path = tmp_path / 'pseudotv.xml'
    if content is not None: path.write_bytes(content)
    install_files(monkeypatch, xbmcvfs)
    guide, _log, xlog = _load(monkeypatch, path)
    assert guide.loadFailed is False and _content(guide) == ([], [], []) and xlog.lines == []


def test_read_guide_of_an_empty_file_is_the_empty_guide(monkeypatch, tmp_path):
    """Fails on imports.75: there is no read_guide."""
    path = _write(tmp_path, b'')
    monkeypatch.setattr(xmltv_mod, 'log', Log())
    assert xmltv_mod.read_guide(FaithfulFile(str(path))) == ({}, [], [])
    assert xmltv_mod.read_guide(FaithfulFile(str(tmp_path / 'missing.xml'))) == ({}, [], [])


# ================================================================ loadData and the load's order

def _today_dates():
    """Today's date as resetData writes it (local time), read before and after: a test that runs across
    midnight accepts both days."""
    return {time.strftime('%Y%m%d', time.localtime(time.time()))}


def test_loadData_opens_nothing_and_the_header_is_made_fresh(monkeypatch, tmp_path):
    """Fails on imports.75: loadData opened and parsed the whole guide a third time (and threw the header away:
    set_attrs never found it)."""
    path = _write(tmp_path, _guide_text(date='20200101000000'))
    opened = install_files(monkeypatch, xbmcvfs)
    days = _today_dates()
    guide, _log, _xlog = _load(monkeypatch, path)
    before = len(opened)
    data = guide.loadData()
    days |= _today_dates()
    assert len(opened) == before
    assert len(_opened_guide(opened, path)) == 1
    assert sorted(data) == sorted(guide.resetData()) and data['date'][:8] in days
    assert guide.XMLTVDATA['data']['date'][:8] in days and 'Old' not in guide.XMLTVDATA['data']['generator-info-name']


def test_no_station_is_removed_while_the_guide_loads(monkeypatch, tmp_path):
    """Behaviour pin (the trap of the one-read load): cleanSelf's programmes step runs cleanStations, which removes
    from the playlist each station of the copy's channels that has no programme left. While the copy loads, its
    XMLTVDATA is still empty, so it removes nothing, even for a channel whose guide has run out (STALE). The same
    step run once the copy holds its channels does remove it: the guard is real."""
    path = _write(tmp_path, _guide_text(stale=True))
    install_files(monkeypatch, xbmcvfs)
    playlist = Playlist()
    guide, _log, _xlog = _load(monkeypatch, path, m3u=playlist)
    assert guide.loadFailed is False and playlist.calls == []
    assert STALE in [c['id'] for c in guide.XMLTVDATA['channels']]
    guide.cleanSelf(guide.XMLTVDATA['programmes'], 'channel')
    assert playlist.calls == [('delStation', STALE)]


# ================================================================ the memory of one load

def _big_guide(target):
    """A generated guide of at least `target` bytes, in the shape of the box's (about 1.6 KB per programme): ten
    imported channels, programmes with a long description, credits, categories, a rating with its system and a
    few letters of two to four bytes."""
    chans = ''.join('<channel id="ch%d@%s">\n  <display-name lang="es">Canal %d %s</display-name>\n'
                    '  <icon src="logo-%d.png" />\n</channel>\n' % (n, IMP, n, LETTERS, n) for n in range(10))
    words = ('una historia de verano con amigos que viajan al norte y encuentran %s en cada pueblo ' % (LETTERS,)) * 11
    parts, size, n = ['<?xml version="1.0" encoding="UTF-8"?>\n<tv date="20200101000000">\n', chans], 0, 0
    base = calendar.timegm((2099, 1, 1, 0, 0, 0))
    while size < target:
        cid = 'ch%d@%s' % (n % 10, IMP)
        start = base + (n // 10) * 1800
        text = ('<programme start="%s" stop="%s" channel="%s" catchup-id="">\n'
                '  <title lang="es">Programa %d</title>\n  <sub-title lang="es">Episodio %d</sub-title>\n'
                '  <desc lang="es">%s</desc>\n  <credits>\n    <director>Directora %d</director>\n'
                '    <actor>Actor %d</actor>\n  </credits>\n  <category lang="es">Serie</category>\n'
                '  <category lang="es">Drama</category>\n  <icon src="art-%d.jpg" />\n'
                '  <episode-num system="onscreen">S01E%02d</episode-num>\n'
                '  <rating system="ACB"><value>12</value></rating>\n  <star-rating><value>7/10</value></star-rating>\n'
                '</programme>\n' % (_xmltv_time(start), _xmltv_time(start + 1800), cid, n, n, words, n, n, n, n % 99))
        parts.append(text)
        size += len(text.encode('utf-8'))
        n += 1
    parts.append('</tv>\n')
    return ''.join(parts).encode('utf-8'), n


def test_a_load_holds_little_more_than_what_it_keeps(monkeypatch, tmp_path):
    """THE MEMORY (M1). On a generated guide of more than 8 MB, the whole load (open, read, parse, clean) peaks at
    less than a quarter of the file's size above what the copy keeps: only one element's tree and one piece are
    held at a time. Fails on imports.75: three times the whole text and a whole tree (on the box's 44 MB guide,
    338 MB at the peak)."""
    content, count = _big_guide(8 * MB + 64 * 1024)
    path = _write(tmp_path, content)
    del content
    size = path.stat().st_size
    assert size >= 8 * MB
    _channel_list(monkeypatch, ids=['ch%d@%s' % (n, IMP) for n in range(10)])
    monkeypatch.setattr(xmltvs_mod.XMLTVS, 'log', lambda self, msg, level=xbmc.LOGDEBUG: None)
    monkeypatch.setattr(xmltv_mod, 'log', Log())
    opened = install_files(monkeypatch, xbmcvfs)   # kept: each FaithfulFile holds the file's bytes, in both counts
    # fix stage (2026-12-06 review): the root element the parser built, caught at its start event, must hold nothing
    # once the load is done. The peak alone let an element per programme stay behind (cleared, not removed: about 1
    # MB here, 2-3 MB on the box's guide). imports.75 has no pull parser (no such name in xmltv.py).
    roots = []
    real_parser = getattr(xmltv_mod, 'XMLPullParser', None)
    if real_parser is not None:
        class Watched(real_parser):
            def read_events(self):
                for event, elem in real_parser.read_events(self):
                    if event == 'start' and not roots: roots.append(elem)
                    yield event, elem
        monkeypatch.setattr(xmltv_mod, 'XMLPullParser', Watched)
    tracemalloc.start()
    try:
        guide = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=Playlist())
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert guide.loadFailed is False and len(guide.XMLTVDATA['programmes']) == count
    assert len(guide.XMLTVDATA['channels']) == 10 and len(_opened_guide(opened, path)) >= 1
    assert peak - current < size / 4, (peak - current, size)
    assert len(roots) == 1 and roots[0].tag == 'tv' and len(roots[0]) == 0
