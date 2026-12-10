# -*- coding: utf-8 -*-
"""imports.75, fix 2 (E2/E4 of the 2026-12-02 review): files are read in one piece, an unreadable playlist is
"load failed", and the checks that rely on channels.json keep everything when it can't be read.

Kodi's xbmcvfs.File.read(n) reads n BYTES and decodes them strictly. VFSFile.readlines asked for 1,024-byte
pieces, so an accented letter on a piece boundary ("é" is two bytes) was refused; the bytes fallback then
handed back the NEXT piece as a bytearray, the join failed, and the "read the rest" fallback started after
the lost pieces: the playlist read as (nearly) empty. The build filter then counted every Custom channel as
"not rendered" (all rebuilt from episode 1) and the next save took them off the TV. minidom's parse(file)
read 16 KB pieces the same way (smart playlists, .nfo files, genres.xml).

These tests read through kodi_faithful.FaithfulFile (Kodi's byte reads, strict decode) and run the REAL
VFSFile, M3U, NFOParser, XSP.parseXSP, XMLTVS.buildGenres, Settings.getPVRInstanceSettings and
Tasks._filterChannelsNeedingBuild, with fakes only for what they ask of other parts (the channel list, the
guide's stop times). Each named "fails on imports.74" fails against fc16f9e9's code for the reason given.
"""
import types
import urllib.parse

import pytest
import xbmc
import xbmcvfs

import channels as channels_mod
import loopguard_helpers
import m3u as m3u_mod
import xmltv as xmltv_mod
import xmltvs as xmltvs_mod
from fileaccess import FileAccess, VFSFile
from kodi_faithful import FaithfulFile, compile_method, install_files


SLUG = '@PseudoTV_Live'
HEAD = '#EXTM3U tvg-shift="" x-tvg-url="" x-tvg-id="" catchup-correction=""\n'


@pytest.fixture(autouse=True)
def fresh_memories(monkeypatch):
    """The once-per-session memories of the ERROR lines start empty in every test (raising=False: the proof
    run executes these tests against imports.74, which has no such memories)."""
    monkeypatch.setattr(m3u_mod, '_LOAD_FAILURES', loopguard_helpers.Failures(), raising=False)
    monkeypatch.setattr(xmltv_mod, '_READ_ERRORS', loopguard_helpers.Failures(), raising=False)


@pytest.fixture(autouse=True)
def kodi_not_closing(monkeypatch):
    """For the proof run against imports.74 only: its VFSFile polled a class-level MONITOR() between 1 KB pieces,
    and the root stub's Monitor answers "Kodi is closing" on every 5th poll (tests/xbmc.py), so which of .74's
    reads stopped short depended on how many pieces the session had read before (a pin failed there once new
    tests ran ahead of it). Kodi's own Monitor answers False until Kodi closes. imports.75's VFSFile has no
    monitor (test_the_chunked_readers_are_gone), so this changes nothing here."""
    if hasattr(VFSFile, 'monitor'):
        monkeypatch.setattr(VFSFile, 'monitor', types.SimpleNamespace(abortRequested=lambda: False))


class Log(object):
    """A module's log(msg, level) recorded."""

    def __init__(self):
        self.lines = []

    def __call__(self, msg, level=xbmc.LOGDEBUG):
        self.lines.append((msg, level))

    def at(self, level, needle=''):
        return [m for m, lvl in self.lines if lvl == level and needle in m]


def _cid(n):
    return '%032d%s' % (n, SLUG)


def _extinf(n, name):
    return ('#EXTINF:-1 channel-id="{cid}" tvg-chno="{n}" tvg-id="{cid}" tvg-name="{name}" tvg-logo="" '
            'group-title="Test" radio="false" catchup="",{name}\n'
            'pseudotv-test/{n}.ts\n').format(cid=_cid(n), n=n, name=name)


def _straddle(prefix, boundary, letter='é'):
    """ASCII padding that puts `letter` (two bytes in UTF-8) across byte `boundary` when written after
    `prefix`: its first byte is the last byte of the piece that ends at `boundary`."""
    pad = boundary - 1 - len(prefix.encode('utf-8'))
    assert pad >= 0, 'prefix already past the boundary'
    return 'x' * pad + letter


def _opening(n):
    """The start of station n's #EXTINF line, up to its tvg-name value."""
    return '#EXTINF:-1 channel-id="{cid}" tvg-chno="{n}" tvg-id="{cid}" tvg-name="'.format(cid=_cid(n), n=n)


def _playlist_with_a_split_letter(boundary=1024):
    """A playlist (and its station names) where a station name's 'é' sits across byte `boundary`."""
    names, text = [], HEAD
    while len((text + _extinf(len(names) + 1, 'Canal %d' % (len(names) + 1))
               + _opening(len(names) + 2)).encode('utf-8')) < boundary - 1:
        names.append('Canal %d' % (len(names) + 1))
        text += _extinf(len(names), names[-1])
    n = len(names) + 1
    start = text + _opening(n)
    split = _straddle(start, boundary) + 'ptima'
    names.append(split)
    text += _extinf(n, split)
    names.extend(['Factoría %d' % k for k in range(n + 1, n + 5)])
    text += ''.join(_extinf(k, 'Factoría %d' % k) for k in range(n + 1, n + 5))
    data = text.encode('utf-8')
    assert data[boundary - 1:boundary + 1] == 'é'.encode('utf-8'), 'the letter straddles the boundary'
    return text, names


def _channel_list(monkeypatch, records=(), imports=(), raises=False):
    """channels.json as M3U._verify (m3u.Channels) and M3U.cleanSelf (channels.Channels) read it."""
    class _Channels(object):
        def __init__(self, *a, **k):
            if raises: raise RuntimeError('channels.json lookup failed')

        def getChannels(self):
            return [dict(r) for r in records]

        def getImports(self):
            return [dict(i) for i in imports]
    monkeypatch.setattr(m3u_mod, 'Channels', _Channels)
    monkeypatch.setattr(channels_mod, 'Channels', _Channels)


def _records(n_max, enabled=True):
    return [{'id': _cid(n), 'name': 'x', 'number': n, 'enabled': enabled} for n in range(1, n_max + 1)]


def _load(monkeypatch, path, writable=False):
    """The REAL M3U over `path` (read through FaithfulFile); returns (m3u, log)."""
    log = Log()
    monkeypatch.setattr(m3u_mod, 'log', log)
    return m3u_mod.M3U(file=str(path), writable=writable), log


# ================================================================ the stand-in itself

def test_faithful_file_reads_bytes_decodes_strictly_and_uses_them_up(tmp_path):
    path = tmp_path / 'f.txt'
    path.write_bytes('aé b'.encode('utf-8'))           # a, é (2 bytes), space, b: 5 bytes
    f = FaithfulFile(str(path), 'r')
    assert f.size() == 5 and f.tell() == 0
    assert f.read(1) == 'a'
    with pytest.raises(UnicodeDecodeError):
        f.read(1)                                     # half of 'é'
    assert f.tell() == 2, 'the refused byte is used up'
    with pytest.raises(UnicodeDecodeError):
        f.read(2)                                     # the other half and the space
    assert f.read() == 'b'                            # 0: the rest
    assert f.read() == '' and f.readBytes() == bytearray()
    assert f.seek(0) == 0 and f.read(3) == 'aé' and f.seek(-1, 1) == 2 and f.readBytes(1) == bytearray(b'\xa9')
    assert f.seek(-1, 2) == 4 and f.read(99) == 'b'      # more than the file holds: the rest
    f.close()
    with pytest.raises(NotImplementedError):
        f.read()


def test_faithful_file_missing_path_reads_as_empty_and_writes_are_not_modelled(tmp_path):
    f = FaithfulFile(str(tmp_path / 'missing.m3u'), 'r')
    assert f.read() == '' and f.size() == 0 and f.tell() == -1 and f.seek(0) == -1
    with pytest.raises(NotImplementedError):
        FaithfulFile(str(tmp_path / 'x'), 'wb')
    with pytest.raises(NotImplementedError):
        f.write(b'x')


def test_install_files_routes_reads_only(monkeypatch, tmp_path):
    path = tmp_path / 'f.txt'
    path.write_text('hello', encoding='utf-8')
    opened = install_files(monkeypatch, xbmcvfs)
    assert isinstance(xbmcvfs.File(str(path), 'r'), FaithfulFile) and len(opened) == 1
    out = xbmcvfs.File(str(tmp_path / 'w.txt'), 'wb')    # the stub's own File
    out.write(b'w')
    out.close()
    assert not isinstance(out, FaithfulFile) and (tmp_path / 'w.txt').read_bytes() == b'w' and len(opened) == 1


# ================================================================ VFSFile

def test_readlines_keeps_a_letter_on_the_1024_byte_boundary(monkeypatch, tmp_path):
    """Fails on imports.74: the chunked readline lost the pieces around the split letter."""
    text, _names = _playlist_with_a_split_letter()
    path = tmp_path / 'pseudotv.m3u'
    path.write_bytes(text.encode('utf-8'))
    opened = install_files(monkeypatch, xbmcvfs)
    fle = VFSFile(str(path), 'r')
    assert fle.readlines() == text.split('\n')
    fle.close()
    assert [n for n, _got in opened[0].reads] == [len(text.encode('utf-8'))], 'one read of the whole file'


def test_a_count_reads_exactly_and_a_split_letter_raises(monkeypatch, tmp_path):
    """Fails on imports.74: the bytes fallback answered a refused read with the NEXT piece as a bytearray."""
    path = tmp_path / 'f.txt'
    path.write_bytes('éa'.encode('utf-8'))
    install_files(monkeypatch, xbmcvfs)
    fle = VFSFile(str(path), 'r')
    with pytest.raises(UnicodeDecodeError):
        fle.read(1)
    assert fle.seek(0, 0) == 0 and fle.read(2) == 'é' and fle.read() == 'a'


def test_a_file_that_is_not_utf8_raises_instead_of_reading_empty(monkeypatch, tmp_path):
    """Fails on imports.74: read() answered an empty bytearray (the failed read had used the bytes up)."""
    path = tmp_path / 'latin1.m3u'
    path.write_bytes('#EXTM3U\nLa Séptima\n'.encode('latin-1'))
    install_files(monkeypatch, xbmcvfs)
    with pytest.raises(UnicodeDecodeError):
        VFSFile(str(path), 'r').read()
    with pytest.raises(UnicodeDecodeError):
        VFSFile(str(path), 'r').readlines()


def test_the_chunked_readers_are_gone():
    assert not hasattr(VFSFile, 'readline') and not hasattr(VFSFile, 'read_in_chunks')
    assert not hasattr(VFSFile, 'monitor')


# ================================================================ the playlist (M3U)

def test_a_letter_on_the_boundary_loses_no_station(monkeypatch, tmp_path):
    """THE BUG. Fails on imports.74 (stations lost around byte 1024)."""
    text, names = _playlist_with_a_split_letter()
    path = tmp_path / 'pseudotv.m3u'
    path.write_bytes(text.encode('utf-8'))
    install_files(monkeypatch, xbmcvfs)
    _channel_list(monkeypatch, records=_records(len(names)))
    m, log = _load(monkeypatch, path)
    assert [s['name'] for s in m.M3UDATA['stations']] == names
    assert m.loadFailed is False and log.at(xbmc.LOGERROR) == []


def test_a_playlist_that_is_not_utf8_is_load_failed_with_one_error(monkeypatch, tmp_path):
    """Fails on imports.74 (no such state: the copy simply held no station)."""
    path = tmp_path / 'pseudotv.m3u'
    path.write_bytes((HEAD + _extinf(1, 'La Séptima')).encode('latin-1'))
    install_files(monkeypatch, xbmcvfs)
    _channel_list(monkeypatch, records=_records(1))
    m, log = _load(monkeypatch, path)
    assert m.loadFailed is True and m.M3UDATA['stations'] == []
    errors = log.at(xbmc.LOGERROR, "_load, can't read")
    assert len(errors) == 1 and 'UnicodeDecodeError' in errors[0] and 'kept as it is' in errors[0]
    again, log2 = _load(monkeypatch, path)                      # the same cause again: DEBUG only
    assert again.loadFailed is True and log2.at(xbmc.LOGERROR) == []
    assert len(log2.at(xbmc.LOGDEBUG, "_load, can't read")) == 1


def test_an_io_error_is_load_failed(monkeypatch, tmp_path):
    """Fails on imports.74: `fle` was unbound in the finally, so M3U() itself raised NameError."""
    path = tmp_path / 'pseudotv.m3u'
    path.write_text(HEAD + _extinf(1, 'Uno'), encoding='utf-8')
    _channel_list(monkeypatch, records=_records(1))
    real_open = FileAccess.open

    def failing_open(filename, mode, *a, **k):
        if filename == str(path): raise OSError('device gone')
        return real_open(filename, mode, *a, **k)
    monkeypatch.setattr(FileAccess, 'open', staticmethod(failing_open))
    m, log = _load(monkeypatch, path)
    assert m.loadFailed is True and len(log.at(xbmc.LOGERROR, 'OSError: device gone')) == 1


def test_a_new_load_of_the_same_playlist_copy_starts_unmarked(monkeypatch, tmp_path):
    """Each load starts unmarked: the same copy loaded again once the file reads again (M3U._reload) is not held as
    failed for good (it would refuse every save). Fails on imports.74 (no such state)."""
    path = tmp_path / 'pseudotv.m3u'
    path.write_bytes((HEAD + _extinf(1, 'La Séptima')).encode('latin-1'))
    install_files(monkeypatch, xbmcvfs)
    _channel_list(monkeypatch, records=_records(1))
    m, _log = _load(monkeypatch, path)
    assert m.loadFailed is True
    path.write_text(HEAD + _extinf(1, 'La Séptima'), encoding='utf-8')
    assert [item['name'] for item in m._load()] == ['La Séptima'] and m.loadFailed is False


def test_the_read_failure_memory_is_read_and_noted_under_its_lock(monkeypatch):
    """Playlist copies load on several threads at once (the service queue, the imports thread, the web server):
    the once-per-cause memory is read and noted under a lock, so with the window between the two widened (the
    race model of test_imports75_service_logs), eight loads failing together still give one ERROR. Fails on
    imports.74 (no such memory)."""
    from test_imports75_service_logs import _SlowFailures, _threads
    monkeypatch.setattr(m3u_mod, '_LOAD_FAILURES', _SlowFailures(), raising=False)
    answers = []
    error = UnicodeDecodeError('utf-8', b'\xe9', 0, 1, 'invalid continuation byte')
    _threads(lambda: answers.append(m3u_mod._firstLoadFailure(error)))
    assert len(answers) == 8 and answers.count(True) == 1


def test_a_missing_playlist_is_not_a_failure(monkeypatch, tmp_path):
    install_files(monkeypatch, xbmcvfs)
    _channel_list(monkeypatch, records=_records(1))
    m, log = _load(monkeypatch, tmp_path / 'pseudotv.m3u')
    assert m.loadFailed is False and m.M3UDATA['stations'] == [] and log.at(xbmc.LOGERROR) == []


def test_a_failed_copy_is_never_saved_over_the_playlist(monkeypatch, tmp_path):
    """Builder's __setStation shape: the copy that failed to load gains one station and is saved. Fails on
    imports.74, which wrote a playlist holding that one station over every other channel."""
    path = tmp_path / 'pseudotv.m3u'
    original = (HEAD + _extinf(1, 'La Séptima') + _extinf(2, 'Dos')).encode('latin-1')
    path.write_bytes(original)
    install_files(monkeypatch, xbmcvfs)
    _channel_list(monkeypatch, records=_records(3))
    m, log = _load(monkeypatch, path, writable=True)
    m.M3UDATA['stations'].append({'id': _cid(3), 'number': 3, 'name': 'Tres', 'label': 'Tres', 'logo': '',
                                  'group': [], 'url': 'pseudotv-test/3.ts', 'catchup': ''})
    assert m._save() is False
    assert path.read_bytes() == original
    assert len(log.at(xbmc.LOGERROR, '_save, %s not written' % (path,))) == 1


def test_a_readable_copy_saves_and_says_so(monkeypatch, tmp_path):
    """The real result: True only when write_atomic wrote."""
    import renderers
    path = tmp_path / 'pseudotv.m3u'
    path.write_text(HEAD + _extinf(1, 'Uno'), encoding='utf-8')
    install_files(monkeypatch, xbmcvfs)
    _channel_list(monkeypatch, records=_records(1))
    m, _log = _load(monkeypatch, path, writable=True)
    assert m._save() is True and b'Uno' in path.read_bytes()
    monkeypatch.setattr(renderers, 'write_atomic', lambda *a, **k: False)
    assert m._save() is False


# ================================================================ the checks that rely on channels.json

@pytest.mark.parametrize('how', ['empty', 'raises'])
def test_verify_keeps_every_station_when_the_channel_list_is_unknown(monkeypatch, tmp_path, how):
    """Fails on imports.74: an empty list dropped every station; a failed lookup made M3U() raise."""
    path = tmp_path / 'pseudotv.m3u'
    path.write_text(HEAD + _extinf(1, 'Uno') + _extinf(2, 'Dos'), encoding='utf-8')
    install_files(monkeypatch, xbmcvfs)
    _channel_list(monkeypatch)                                       # cleanSelf's import lookup: none, readable
    if how == 'raises':                                              # _verify's own lookup raises
        monkeypatch.setattr(m3u_mod, 'Channels', type('Boom', (object,), {'__init__': _raise}))
    m, log = _load(monkeypatch, path)
    assert [s['id'] for s in m.M3UDATA['stations']] == [_cid(1), _cid(2)]
    assert log.at(xbmc.LOGERROR, '_verify, channel list unavailable -- keeping every station as loaded')
    if how == 'raises':
        assert log.at(xbmc.LOGERROR, '_verify, channel list lookup failed: channels.json lookup failed')


def _raise(self, *a, **k):
    raise RuntimeError('channels.json lookup failed')


def test_verify_still_drops_disabled_and_unknown_stations(monkeypatch, tmp_path):
    """Behaviour pin (as imports.33): a readable list keeps only its enabled channels."""
    path = tmp_path / 'pseudotv.m3u'
    path.write_text(HEAD + ''.join(_extinf(n, 'C%d' % n) for n in (1, 2, 3)), encoding='utf-8')
    install_files(monkeypatch, xbmcvfs)
    _channel_list(monkeypatch, records=[{'id': _cid(1), 'enabled': True}, {'id': _cid(2), 'enabled': False}])
    m, log = _load(monkeypatch, path)
    assert [s['id'] for s in m.M3UDATA['stations']] == [_cid(1)] and log.at(xbmc.LOGERROR) == []


def test_verify_with_imports_and_no_channel_records_still_filters(monkeypatch, tmp_path):
    """Behaviour pin (as imports.33): an import list without channel records (imports set up, their channels not
    synced yet) is a readable channel list, not an unknown one: a station it doesn't hold is dropped as before,
    with no ERROR. Only a list that can't be read keeps every station."""
    path = tmp_path / 'pseudotv.m3u'
    path.write_text(HEAD + _extinf(1, 'Uno'), encoding='utf-8')
    install_files(monkeypatch, xbmcvfs)
    _channel_list(monkeypatch, imports=[{'id': 'mp', 'enabled': True}])
    m, log = _load(monkeypatch, path)
    assert m.M3UDATA['stations'] == [] and log.at(xbmc.LOGERROR) == []


def test_cleanself_keeps_imported_stations_when_the_import_lookup_fails(monkeypatch, tmp_path):
    """Fails on imports.74: a failed lookup silently dropped every imported station."""
    m = m3u_mod.M3U.__new__(m3u_mod.M3U)
    log = Log()
    monkeypatch.setattr(m3u_mod, 'log', log)
    monkeypatch.setattr(channels_mod, 'Channels', type('Boom', (object,), {'__init__': _raise}))
    monkeypatch.setattr(m3u_mod.M3U, '_verify', lambda self, stations=(), recordings=(), chkPath=False: list(stations))
    items = [{'id': 'TVE@mp', 'number': 1}, {'id': _cid(2), 'number': 2}, {'id': 'foreign', 'number': 3},
             {'id': '@mp', 'number': 4}, {'id': 'x@', 'number': 5}]
    stations, _recordings = m.cleanSelf(items)
    assert [s['id'] for s in stations] == ['TVE@mp', _cid(2)]
    assert log.at(xbmc.LOGERROR, 'cleanSelf, import list lookup failed')


def test_cleanself_with_a_known_import_list_is_unchanged(monkeypatch):
    """Behaviour pin (as imports.69): only switched-on imports' stations are ours."""
    m = m3u_mod.M3U.__new__(m3u_mod.M3U)
    monkeypatch.setattr(m3u_mod, 'log', Log())
    _channel_list(monkeypatch, imports=[{'id': 'mp', 'enabled': True}, {'id': 'off', 'enabled': False}])
    monkeypatch.setattr(m3u_mod.M3U, '_verify', lambda self, stations=(), recordings=(), chkPath=False: list(stations))
    stations, _ = m.cleanSelf([{'id': 'TVE@mp', 'number': 1}, {'id': 'A@off', 'number': 2}, {'id': 'Z@other', 'number': 3}])
    assert [s['id'] for s in stations] == ['TVE@mp']


# ================================================================ the build filter

class _Guide(object):
    # imports.77 (a deliberate edit): the filter makes its guide copy with XMLTVS(writable=False, m3u=..., load=False)
    # (after the playlist) and asks it scanStopTimes, the light read with loadStopTimes' answer.
    loadFailed = False

    def __init__(self, writable=False, m3u=None, load=True):
        pass

    def loadStopTimes(self, channels, programmes=None, fallback_epoch=None):
        for citem in channels:
            yield citem['id'], fallback_epoch

    def scanStopTimes(self, channels, fallback_epoch=None):
        return self.loadStopTimes(channels, fallback_epoch=fallback_epoch)


def _filter(guide, playlist, drift=None):
    """The REAL Tasks._filterChannelsNeedingBuild (tasks.py can't be imported under the stubs: xbmcgui has no
    ControlList), compiled with fakes for the guide and the playlist; Enable_Changed off."""
    import clock_helpers
    import constants
    import filter_helpers
    import globals as globals_mod
    return compile_method('tasks.py', 'Tasks', '_filterChannelsNeedingBuild',
                          clock_helpers=clock_helpers, MAX_GUIDEDAYS=3, xbmc=xbmc,
                          SETTINGS=types.SimpleNamespace(getSettingBool=lambda key: False),
                          XMLTVS=guide, M3U=playlist, Channels=None,
                          M3UFLEPATH=globals_mod.M3UFLEPATH, XMLTVFLEPATH=globals_mod.XMLTVFLEPATH,
                          KODI_PLAYLISTS=constants.KODI_PLAYLISTS, BASIC_PLAYLISTS=constants.BASIC_PLAYLISTS,
                          _renderStateDrift=drift or filter_helpers._renderStateDrift)


def _custom(name, number):
    return {'id': name + SLUG, 'name': name, 'number': number, 'path': ['%s.xsp' % name], 'enabled': True}


@pytest.mark.parametrize('broken', ['playlist', 'guide', 'raises'])
def test_the_build_filter_queues_nothing_while_a_file_cant_be_read(broken):
    """Fails on imports.74: an empty playlist load marked every enabled Custom channel changed (all rebuilt
    from episode 1)."""
    guide = type('G', (_Guide,), {'loadFailed': broken == 'guide'})

    class Playlist(object):
        def __init__(self):
            if broken == 'raises': raise RuntimeError('playlist load blew up')
            self.loadFailed = broken == 'playlist'
            self.M3UDATA = {'stations': [] if broken == 'playlist' else [{'id': 'A' + SLUG}, {'id': 'B' + SLUG}]}
    log = Log()
    channels = [_custom('A', 1), _custom('B', 2)]
    needed = _filter(guide, Playlist)(types.SimpleNamespace(log=log), channels)
    assert needed == []
    assert not [c for c in channels if c.get('changed') or c.get('metadata_changed')]
    errors = log.at(xbmc.LOGERROR, '_filterChannelsNeedingBuild, no channel is queued this pass')
    assert len(errors) == 1
    assert {'playlist': 'pseudotv.m3u', 'guide': 'pseudotv.xml', 'raises': 'playlist load blew up'}[broken] in errors[0]


def test_the_build_filter_still_queues_a_due_channel():
    """Behaviour pin: with both files readable a channel whose guide runs out is queued as before."""
    class Playlist(object):
        loadFailed = False
        M3UDATA = {'stations': [{'id': 'A' + SLUG, 'name': 'A', 'number': 1}]}
    channels = [_custom('A', 1)]
    log = Log()
    assert _filter(_Guide, Playlist, drift=lambda citem, sitem: False)(types.SimpleNamespace(log=log), channels) == channels
    assert log.at(xbmc.LOGERROR) == []


# ================================================================ the minidom readers

def test_an_nfo_over_16_kb_with_accents_is_read(monkeypatch, tmp_path):
    """Fails on imports.74: minidom's 16 KB pieces broke on the split letter."""
    from parsers.NFOParser import NFOParser
    head = '<?xml version="1.0" encoding="UTF-8"?>\n<episodedetails>\n<plot>'
    body = head + _straddle(head, 16384) + 'pisodio de la Séptima ' * 40 + '</plot>\n'
    body += '<fileinfo><streamdetails><video><durationinseconds>1575</durationinseconds></video></streamdetails></fileinfo>\n</episodedetails>\n'
    assert len(body.encode('utf-8')) > 16384
    (tmp_path / 'show.nfo').write_bytes(body.encode('utf-8'))
    install_files(monkeypatch, xbmcvfs)
    assert NFOParser().determineLength(str(tmp_path / 'show.mkv')) == 1575


def test_a_smart_playlist_over_16_kb_with_accents_is_read(monkeypatch, tmp_path):
    """Fails on imports.74: the parse failed and parseXSP fell back to the file itself."""
    from xsp import XSP
    head = '<?xml version="1.0" encoding="UTF-8"?>\n<smartplaylist type="tvshows">\n<name>Séptima</name>\n<!-- '
    xml = head + _straddle(head, 16384) + ' notas ' * 30 + '-->\n'
    xml += '<match>all</match>\n<rule field="title" operator="is"><value>La Séptima</value></rule>\n'
    xml += '<order direction="ascending">episode</order>\n</smartplaylist>\n'
    path = tmp_path / 'septima.xsp'
    path.write_bytes(xml.encode('utf-8'))
    install_files(monkeypatch, xbmcvfs)
    me = types.SimpleNamespace(log=Log(), jsonRPC=None)
    paths = XSP.parseXSP(me, 'id', str(path))
    assert len(paths) == 1 and paths[0].startswith('videodb://tvshows/titles/-1/-1/-1/?xsp=')
    assert 'La Séptima' in urllib.parse.unquote(urllib.parse.unquote(paths[0]))


def test_a_genres_file_over_16_kb_with_accents_is_read(monkeypatch, tmp_path):
    """Fails on imports.74: buildGenres failed on the split letter (ERROR) and wrote nothing."""
    names = ['Acción %d' % n for n in range(400)] + ['Animación']
    head = '<?xml version="1.0" encoding="UTF-8"?>\n<genres>\n<name>PseudoTV</name>\n<!-- '
    xml = head + _straddle(head, 16384) + ' -->\n'
    xml += ''.join('<genre genreId="%d">%s</genre>\n' % (16 + n % 8, name) for n, name in enumerate(names))
    xml += '</genres>\n'
    genres = tmp_path / 'genres.xml'
    genres.write_bytes(xml.encode('utf-8'))
    install_files(monkeypatch, xbmcvfs)
    monkeypatch.setattr(xmltvs_mod, 'GENREFLEPATH', str(genres))
    monkeypatch.setattr(xmltvs_mod, 'GENREFLE_DEFAULT', str(tmp_path / 'no-default.xml'))
    me = types.SimpleNamespace(XMLTVDATA={'programmes': []}, log=Log())
    assert xmltvs_mod.XMLTVS.buildGenres(me, {}) is True
    written = genres.read_bytes().decode('utf-8')
    assert all(name.lower().title() in written for name in names)
    assert me.log.at(xbmc.LOGERROR) == []


# ================================================================ IPTV Simple's instance settings

def _instance_settings(tmp_path, data):
    path = tmp_path / 'instance-settings-1.xml'
    path.write_bytes(data)
    me = types.SimpleNamespace(log=Log(), hasPVRInstance=lambda instance: str(path))
    return path, me


def test_instance_settings_are_read_whole(monkeypatch, tmp_path):
    """Fails on imports.74: the settings around byte 1024 were lost with the chunked read."""
    import kodi
    head = '<settings version="2">\n<setting id="m3uPath" default="true">x</setting>\n<setting id="note">'
    text = head + _straddle(head, 1024) + 'ptima</setting>\n<setting id="epgPath">guide.xml</setting>\n</settings>\n'
    _path, me = _instance_settings(tmp_path, text.encode('utf-8'))
    install_files(monkeypatch, xbmcvfs)
    conf = kodi.Settings.getPVRInstanceSettings(me, 'PseudoTV Live')
    assert conf['m3uPath'] == 'x' and conf['epgPath'] == 'guide.xml' and conf['note'].endswith('éptima')


def test_unreadable_instance_settings_answer_empty_with_an_error_and_are_closed(monkeypatch, tmp_path):
    """Fails on imports.74: no ERROR line (the bytes fallback hid the failure)."""
    import kodi
    _path, me = _instance_settings(tmp_path, '<setting id="m3uPath">Séptima</setting>\n'.encode('latin-1'))
    opened = install_files(monkeypatch, xbmcvfs)
    assert kodi.Settings.getPVRInstanceSettings(me, 'PseudoTV Live') == {}
    assert len(me.log.at(xbmc.LOGERROR, 'getPVRInstanceSettings, failed to read')) == 1
    assert [f.closed for f in opened] == [True]
