# -*- coding: utf-8 -*-
"""imports.75, fixes 4 (E3 parts 1-3) and 8 (F2/E8) of the 2026-12-02 review: the guide is never saved over
when it can't be read, never broken by a stray control character, capped only at 100 MB, and a refused
or failed save says so.

  4  xmltv.Writer drops the characters XML 1.0 forbids (a stray vertical tab in a library plot made the
     whole pseudotv.xml unreadable to the add-on itself; a lone surrogate made the render fail outright).
     xmltv.read_* answer None for a guide that can't be read or parsed (it was [] / {}, the same answer as
     an empty guide) and write the cause at ERROR once per session (it was DEBUG). XMLTVS marks such a copy
     "load failed", and every writer that loaded the guide refuses: XMLTVS._saveLocked / M3U._saveLocked
     (Builder's __setStation), Tasks.chkImports (the whole cycle), Builder.buildChannels, the syncAll
     force-flush (and its fresh disk read only skips its merge), renderCleanedFiles and the renumber route.
  8  write_atomic returns True only when it replaced the file; its size refusal and the writer lock's
     timeout are logged at ERROR; the guide's writers pass renderers.GUIDE_SIZE_LIMIT (100 MB, whatever the
     channel count: 1 MB per channel was calibrated on the playlist); the callers pass the result on.

Every test runs the REAL code (tasks.py can't be imported under the stubs, so its methods are compiled out
of the source with kodi_faithful.compile_method); fakes stand in only for the parts each code asks of
others. Each named "fails on imports.74" fails against fc16f9e9's code for the reason given. Those named "fails before the fix stage" fail against this release's code as
first built, before the fixes of the 2026-12-05 review of it (the refused content in the size refusal's ERROR line).
"""
import contextlib
import io
import json
import os
import threading
import types

import pytest
import xbmc
import xbmcvfs

import imports70_sync_rig as sync_rig
import loopguard_helpers
import m3u as m3u_mod
import renderers
import writer_lock
import xmltv as xmltv_mod
import xmltvs as xmltvs_mod
from fileaccess import FileAccess
from kodi_faithful import compile_method, install_files
from writer_lock import WRITER_LOCK, WriterTimeout


SLUG     = '@PseudoTV_Live'
CUSTOM   = 'a' * 32 + SLUG
OTHER    = 'b' * 32 + SLUG
MB       = 1024 * 1024
GOOD     = ('<?xml version="1.0" encoding="UTF-8"?>\n<tv>\n<channel id="%s"><display-name>Uno</display-name></channel>\n'
            '<programme start="20991201100000 +0000" stop="20991201110000 +0000" channel="%s"><title>Show</title>'
            '</programme>\n</tv>\n' % (CUSTOM, CUSTOM))
BROKEN   = '<?xml version="1.0" encoding="UTF-8"?>\n<tv>\n<channel id="%s"><display-name>Uno</display' % (CUSTOM,)


@pytest.fixture(autouse=True)
def fresh_memories(monkeypatch):
    """The once-per-session memories of the ERROR lines start empty in every test (raising=False: the proof
    run executes these tests against imports.74, which has no such memories)."""
    monkeypatch.setattr(xmltv_mod, '_READ_ERRORS', loopguard_helpers.Failures(), raising=False)
    monkeypatch.setattr(m3u_mod, '_LOAD_FAILURES', loopguard_helpers.Failures(), raising=False)


class Log(object):
    """log(msg, level) recorded."""

    def __init__(self):
        self.lines = []

    def __call__(self, msg, level=xbmc.LOGDEBUG):
        self.lines.append((msg, level))

    def at(self, level, needle=''):
        return [m for m, lvl in self.lines if lvl == level and needle in m]


def _prog(**over):
    p = {'channel': CUSTOM, 'start': '20991201100000 +0000', 'stop': '20991201110000 +0000',
         'title': [('Show', 'es')], 'desc': [('Plot', 'es')]}
    p.update(over)
    return p


def _data(programmes, channels=None, data=None):
    return {'data': data or {'date': '20991201000000'},
            'channels': channels if channels is not None else [{'id': CUSTOM, 'display-name': [('Uno', 'es')], 'icon': []}],
            'recordings': [], 'programmes': programmes}


# ================================================================ part 1: the Writer drops what XML forbids

FORBIDDEN = [0x00, 0x01, 0x08, 0x0B, 0x0C, 0x0E, 0x1F, 0xD800, 0xDBFF, 0xDC00, 0xDFFF, 0xFFFE, 0xFFFF]


@pytest.mark.parametrize('code', FORBIDDEN, ids=['U+%04X' % c for c in FORBIDDEN])
def test_each_forbidden_character_is_dropped_everywhere_the_writer_puts_text(code):
    """Fails on imports.74: the character went into the file (the guide then failed to parse) or, for a
    surrogate, made the whole render return None."""
    bad = chr(code)
    prog = _prog(title=[('Ti%stle' % bad, 'e%ss' % bad)], desc=[('Pl%sot' % bad, '')],
                 credits={'actor': ['Ac%stor' % bad]}, date='20%s26' % bad)
    prog['catchup-id'] = 'id%s1' % bad
    data = _data([prog], channels=[{'id': CUSTOM, 'display-name': [('Un%so' % bad, '')], 'icon': []}],
                 data={'date': '20991201000000', 'generator-info-name': 'Gen%serator' % bad})
    out = renderers.render_xmltv(data)
    assert out is not None
    assert bad.encode('utf-8', 'surrogatepass') not in out
    read = xmltv_mod.read_programmes(io.BytesIO(out))
    chans = xmltv_mod.read_channels(io.BytesIO(out))
    assert read is not None and len(read) == 1
    got = read[0]
    assert got['title'] == [('Title', 'es')] and got['desc'] == [('Plot', '')] and got['catchup-id'] == 'id1'
    assert got['credits']['actor'] == ['Actor'] and got['date'] == '2026'
    assert chans[0]['display-name'] == [('Uno', '')]
    assert b'generator-info-name="Generator"' in out


def test_tab_newline_and_carriage_return_are_kept():
    """XML allows them: the strip leaves them alone (text and attributes)."""
    writer = xmltv_mod.Writer(date='20991201000000')
    node = xmltv_mod.Element('title')
    writer.settext(node, ('a\tb\nc\rd', 'e\ts'))
    assert node.text == 'a\tb\nc\rd' and node.get('lang') == 'e\ts'
    writer.setattr(node, 'x', 'a\tb\nc\rd')
    assert node.get('x') == 'a\tb\nc\rd'
    writer.settext(node, 5, with_lang=False)
    assert node.text == 5, 'a value that is not text is left to ElementTree, as before'


def test_a_vertical_tab_in_a_plot_no_longer_breaks_the_guide():
    """THE BUG (E3, P1). Fails on imports.74: the rendered guide held a raw vertical tab and the add-on's
    own reader rejected the whole file."""
    out = renderers.render_xmltv(_data([_prog(desc=[('Line one\x0bline two', 'es')])]))
    read = xmltv_mod.read_programmes(io.BytesIO(out))
    assert read is not None and read[0]['desc'] == [('Line oneline two', 'es')]


def test_clean_data_renders_byte_identical():
    """Output for data without forbidden characters is exactly what it was (the strip changes nothing):
    the same render with the strip turned into a no-op gives the same bytes."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'sample_xmltv.xml')
    with open(path, 'rb') as fh:
        raw = fh.read()
    programmes = xmltv_mod.read_programmes(io.BytesIO(raw)) + [
        _prog(title=[('Señor & <Niño> "más" \'ya\'', 'es')], desc=[('Ünïcödé — 東京 🎬\ttab\nline', 'es')])]
    data = _data(programmes, channels=xmltv_mod.read_channels(io.BytesIO(raw)) + _data([])['channels'],
                 data={'date': '20991201000000', 'generator-info-name': 'Gen', 'source-info-url': 'x'})
    stripped = renderers.render_xmltv(data)
    original = xmltv_mod._xml_text
    try:
        xmltv_mod._xml_text = lambda value: value
        unstripped = renderers.render_xmltv(data)
    finally:
        xmltv_mod._xml_text = original
    assert stripped == unstripped and stripped is not None


# ================================================================ part 2: read errors at ERROR, None on failure

def test_a_guide_that_does_not_parse_answers_none_with_one_error(monkeypatch):
    """Fails on imports.74: [] / {} (an empty guide) and a DEBUG line only."""
    log = Log()
    monkeypatch.setattr(xmltv_mod, 'log', log)
    broken = BROKEN.encode('utf-8')
    assert xmltv_mod.read_data(io.BytesIO(broken)) is None
    assert xmltv_mod.read_channels(io.BytesIO(broken)) is None
    assert xmltv_mod.read_programmes(io.BytesIO(broken)) is None
    errors = log.at(xbmc.LOGERROR)
    assert len(errors) == 1 and errors[0].startswith('read_data, the guide could not be read: ParseError: ')
    assert len(log.at(xbmc.LOGDEBUG, 'the guide could not be read')) == 2
    other = b'<tv><programme></tv>'                  # another cause: written once too
    assert xmltv_mod.read_programmes(io.BytesIO(other)) is None
    assert len(log.at(xbmc.LOGERROR)) == 2


def test_the_read_error_memory_is_read_and_noted_under_its_lock(monkeypatch):
    """Guide copies load on several threads at once: the once-per-cause memory is read and noted under a lock,
    so with the window between the two widened (the race model of test_imports75_service_logs), eight reads
    failing together still give one ERROR (the rest at DEBUG). Fails on imports.74 (DEBUG lines only)."""
    from test_imports75_service_logs import _SlowFailures, _threads
    log = Log()
    monkeypatch.setattr(xmltv_mod, 'log', log)
    monkeypatch.setattr(xmltv_mod, '_READ_ERRORS', _SlowFailures(), raising=False)
    _threads(lambda: xmltv_mod.read_error('read_programmes', None, ValueError('not well-formed')))
    assert len(log.at(xbmc.LOGERROR, 'the guide could not be read')) == 1
    assert len(log.at(xbmc.LOGDEBUG, 'the guide could not be read')) == 7


def test_an_empty_guide_is_empty_not_failed(monkeypatch):
    log = Log()
    monkeypatch.setattr(xmltv_mod, 'log', log)
    assert xmltv_mod.read_data(io.BytesIO(b'')) == {}
    assert xmltv_mod.read_channels(io.BytesIO(b'')) == []
    assert xmltv_mod.read_programmes(io.BytesIO(b'')) == []
    assert log.lines == []


def test_a_valid_guide_reads_as_before():
    """Behaviour pin."""
    good = GOOD.encode('utf-8')
    assert xmltv_mod.read_data(io.BytesIO(good)) == {}
    assert [c['id'] for c in xmltv_mod.read_channels(io.BytesIO(good))] == [CUSTOM]
    assert [(p['channel'], p['title']) for p in xmltv_mod.read_programmes(io.BytesIO(good))] == [(CUSTOM, [('Show', '')])]


# ================================================================ part 3: XMLTVS "load failed"

def _channel_list(monkeypatch):
    import channels as channels_mod

    class _Channels(object):
        def __init__(self, *a, **k): pass

        def getChannels(self):
            return [{'id': CUSTOM, 'enabled': True}, {'id': OTHER, 'enabled': True}]

        def getImports(self):
            return []
    monkeypatch.setattr(channels_mod, 'Channels', _Channels)


def _guide(monkeypatch, path, writable=True):
    """The REAL XMLTVS over `path` (read through FaithfulFile; no playlist load); returns (guide, its log)."""
    _channel_list(monkeypatch)
    log = Log()
    monkeypatch.setattr(xmltvs_mod.XMLTVS, 'log', lambda self, msg, level=xbmc.LOGDEBUG: log(msg, level))
    monkeypatch.setattr(xmltv_mod, 'log', Log())
    return xmltvs_mod.XMLTVS(file=str(path), writable=writable, m3u=object()), log


def _builder_adds_a_channel(guide):
    """What Builder's __setStation leaves in a copy before the save: one channel with one programme."""
    guide.XMLTVDATA['channels'].append({'id': OTHER, 'display-name': [('Dos', '')], 'icon': []})
    guide.XMLTVDATA['programmes'].append(_prog(channel=OTHER))


@pytest.mark.parametrize('content', [BROKEN.encode('utf-8'), GOOD.encode('latin-1').replace(b'Uno', 'Uñó'.encode('latin-1'))],
                         ids=['does-not-parse', 'not-utf8'])
def test_an_unreadable_guide_is_never_saved_over(monkeypatch, tmp_path, content):
    """THE BUG (E3). Fails on imports.74: the copy read as empty and the save wrote a guide holding only
    the channel the Builder had just added: every other guide and the replay history were gone."""
    path = tmp_path / 'pseudotv.xml'
    path.write_bytes(content)
    install_files(monkeypatch, xbmcvfs)
    guide, log = _guide(monkeypatch, path)
    assert guide.loadFailed is True and guide.XMLTVDATA['programmes'] == []
    _builder_adds_a_channel(guide)
    assert guide._save() is False
    assert path.read_bytes() == content
    assert len(log.at(xbmc.LOGERROR, '_save, %s not written: it could not be read' % (path,))) == 1


@pytest.mark.parametrize('content', [None, b''], ids=['missing', 'empty'])
def test_a_missing_or_empty_guide_is_not_a_failure(monkeypatch, tmp_path, content):
    path = tmp_path / 'pseudotv.xml'
    if content is not None: path.write_bytes(content)
    install_files(monkeypatch, xbmcvfs)
    guide, log = _guide(monkeypatch, path)
    assert guide.loadFailed is False and log.at(xbmc.LOGERROR, 'not written') == []


@pytest.mark.parametrize('exists', [True, False])
def test_an_error_escaping_the_read_counts_only_for_an_existing_file(monkeypatch, tmp_path, exists):
    path = tmp_path / 'pseudotv.xml'
    if exists: path.write_text(GOOD, encoding='utf-8')
    real_open = FileAccess.open

    def failing_open(filename, mode, *a, **k):
        if filename == str(path): raise OSError('device gone')
        return real_open(filename, mode, *a, **k)
    monkeypatch.setattr(FileAccess, 'open', staticmethod(failing_open))
    guide, _log = _guide(monkeypatch, path)
    assert guide.loadFailed is exists


@pytest.mark.parametrize('how', ['answers-none', 'raises'])
@pytest.mark.parametrize('reader', ['read_channels', 'read_data', 'read_programmes'])
def test_each_loader_marks_the_copy_by_itself(monkeypatch, tmp_path, reader, how):
    """One read failing while the other two read the file fine (a moment's I/O error, say) still marks the copy:
    a copy that read the channels but not the programmes would otherwise be saved with every programme, and
    the kept replay history, gone. Fails on imports.74 (no such state).

    imports.76 (a deliberate edit): a load reads the guide once, through xmltv.read_guide (XMLTVS.loadGuide); the
    three readers named here are thin wrappers that no load calls any more, so there is no "other two" left to
    read the file fine. Each case now checks both halves: that reader failing alone leaves the copy loaded and
    unmarked (a load doesn't use it), and read_guide failing the same way marks the copy, with nothing of the guide
    kept. The parametrization is kept, so imports.75's docs keep their test count."""
    path = tmp_path / 'pseudotv.xml'
    path.write_text(GOOD, encoding='utf-8')
    install_files(monkeypatch, xbmcvfs)

    def failing(fp=None, tree=None):
        if how == 'raises': raise OSError('device gone')
        return None
    monkeypatch.setattr(xmltv_mod, reader, failing)
    guide, _log = _guide(monkeypatch, path)
    assert guide.loadFailed is False and [c['id'] for c in guide.XMLTVDATA['channels']] == [CUSTOM]
    monkeypatch.setattr(xmltv_mod, 'read_guide', lambda fp=None: failing(fp))
    guide, _log = _guide(monkeypatch, path)
    assert guide.loadFailed is True and guide.XMLTVDATA['channels'] == [] and guide.XMLTVDATA['programmes'] == []


def test_a_new_load_of_the_same_guide_copy_starts_unmarked(monkeypatch, tmp_path):
    """Each load starts unmarked: the same copy loaded again once the file reads again (XMLTVS._reload) is not
    held as failed for good. Fails on imports.74 (no such state)."""
    path = tmp_path / 'pseudotv.xml'
    path.write_bytes(BROKEN.encode('utf-8'))
    install_files(monkeypatch, xbmcvfs)
    guide, _log = _guide(monkeypatch, path)
    assert guide.loadFailed is True
    path.write_text(GOOD, encoding='utf-8')
    guide.XMLTVDATA = guide._load()
    assert guide.loadFailed is False and [c['id'] for c in guide.XMLTVDATA['channels']] == [CUSTOM]


def test_a_readable_guide_loads_and_saves_with_the_guide_limit(monkeypatch, tmp_path):
    """The real result and the guide's own size limit; buildGenres runs only after a write."""
    path = tmp_path / 'pseudotv.xml'
    path.write_text(GOOD, encoding='utf-8')
    install_files(monkeypatch, xbmcvfs)
    guide, _log = _guide(monkeypatch, path)
    assert guide.loadFailed is False and [c['id'] for c in guide.XMLTVDATA['channels']] == [CUSTOM]
    calls, genres = [], []
    monkeypatch.setattr(xmltvs_mod.XMLTVS, 'buildGenres', lambda self: genres.append(1) or 'genres')

    def write_atomic(path, content, channel_count=None, size_limit=None):
        calls.append((path, channel_count, size_limit))
        return answer[0]
    monkeypatch.setattr(renderers, 'write_atomic', write_atomic)
    answer = [True]
    assert guide._save() == 'genres'
    answer[0] = False
    assert guide._save() is False and len(genres) == 1
    assert calls == [(str(path), 1, renderers.GUIDE_SIZE_LIMIT)] * 2


# ================================================================ every writer that loaded the guide refuses

class _Props(object):
    """PROPERTIES for chkImports: nothing running; records its flag and the kick property."""

    def __init__(self):
        self.ext, self.flags = {}, []

    def isRunning(self, key):
        return False

    def getEXTProperty(self, key, default=''):
        return self.ext.get(key, default)

    def setEXTProperty(self, key, value):
        self.ext[key] = value
        return value

    @contextlib.contextmanager
    def chkRunning(self, key):
        self.flags.append(('set', key))
        try:
            yield True
        finally:
            self.flags.append(('clear', key))


def _chkimports(monkeypatch, m3u_failed=False, xml_failed=False):
    """The REAL Tasks.chkImports with fakes for the playlist, the guide, the sync and the renderers."""
    import globals as globals_mod
    import imports as imports_mod
    from kick_helpers import set_kick
    calls = {'sync': [], 'writes': [], 'kept': []}

    class Playlist(object):
        def __init__(self, writable=False):
            self.loadFailed = m3u_failed
            self.M3UDATA = {'stations': [{'id': 'A@mp'}], 'recordings': []}

    class Guide(object):
        def __init__(self, writable=False, m3u=None):
            self.loadFailed = xml_failed
            self.XMLTVDATA = {'channels': [{'id': 'A@mp'}], 'recordings': [], 'programmes': []}

    class Sync(object):
        def __init__(self, **kw):
            calls['sync'].append(sorted(kw))

        def syncAll(self, force_scope=None):
            return {}

    class Chans(object):
        def __init__(self, *a, **k): pass

        def getImports(self):
            return [{'id': 'mp'}]

    def write_atomic(path, content, **kw):
        calls['writes'].append((path, kw))
        return True
    monkeypatch.setattr(m3u_mod, 'M3U', Playlist)
    monkeypatch.setattr(xmltvs_mod, 'XMLTVS', Guide)
    monkeypatch.setattr(imports_mod, 'Imports', Sync)
    props = _Props()
    chk = compile_method('tasks.py', 'Tasks', 'chkImports', PROPERTIES=props, Channels=Chans, xbmc=xbmc,
                         set_kick=set_kick, M3UFLEPATH=globals_mod.M3UFLEPATH, XMLTVFLEPATH=globals_mod.XMLTVFLEPATH,
                         render_m3u=lambda data: b'M3U', render_xmltv=lambda data, refused=None: b'<tv/>',
                         write_atomic=write_atomic, GUIDE_SIZE_LIMIT=renderers.GUIDE_SIZE_LIMIT)
    log = Log()
    # imports.78 (a deliberate edit): chkImports asks its quiet-hour check (Tasks._importsCycle) before loading the
    # files, and reports the end of a full cycle (Tasks._importsCycleDone, with whether both files were written and
    # the programmes the guide writer refused, which render_xmltv collects in its `refused` list). Here the check
    # always answers "do the full work" (the kick 'all' always does), and each end is recorded.
    calls['done'] = []
    me = types.SimpleNamespace(service=None, log=log, _keepImportsKick=lambda scope: calls['kept'].append(scope),
                               _importsCycle=lambda channels, force_scope: 'a full cycle',
                               _importsCycleDone=lambda cycle, xmltv, written, refused: calls['done'].append(
                                   (cycle, written)))
    chk(me, None, 'all')
    return calls, props, log, globals_mod


@pytest.mark.parametrize('m3u_failed, xml_failed', [(True, False), (False, True), (True, True)],
                         ids=['playlist', 'guide', 'both'])
def test_chkimports_skips_the_whole_cycle_when_a_file_cant_be_read(monkeypatch, m3u_failed, xml_failed):
    """Fails on imports.74: the sync ran and wrote the imports alone over both files."""
    calls, props, log, globals_mod = _chkimports(monkeypatch, m3u_failed, xml_failed)
    assert calls['sync'] == [] and calls['writes'] == [] and calls['kept'] == [] and props.ext == {}
    assert props.flags == [('set', 'Imports.syncAll'), ('clear', 'Imports.syncAll')]
    errors = log.at(xbmc.LOGERROR, 'chkImports, skipped:')
    assert len(errors) == 1 and 'kept as it is' in errors[0]
    assert (globals_mod.M3UFLEPATH in errors[0]) is m3u_failed and (globals_mod.XMLTVFLEPATH in errors[0]) is xml_failed


def test_chkimports_with_readable_files_syncs_and_caps_the_guide_alone(monkeypatch):
    """Fails on imports.74: no size_limit (the guide was capped at 1 MB per channel, like the playlist)."""
    calls, _props, log, globals_mod = _chkimports(monkeypatch)
    assert len(calls['sync']) == 1 and log.at(xbmc.LOGERROR) == []
    assert calls['writes'] == [(globals_mod.M3UFLEPATH, {'channel_count': 1}),
                               (globals_mod.XMLTVFLEPATH, {'channel_count': 1, 'size_limit': renderers.GUIDE_SIZE_LIMIT})]


class _BuildProps(object):
    def __init__(self):
        self.flags = []

    def isRunning(self, key):
        return False

    @contextlib.contextmanager
    def legacy(self):
        yield

    @contextlib.contextmanager
    def chkRunning(self, key):
        self.flags.append(('set', key))
        try:
            yield True
        finally:
            self.flags.append(('clear', key))


class _Proceeded(Exception):
    pass


class _BuildSelf(object):
    """Just enough of a Builder for buildChannels up to the fresh guide files."""

    def __init__(self):
        self.log, self.queued = Log(), []
        self.service = types.SimpleNamespace(_que=lambda *a, **k: self.queued.append(a),
                                             tasks=types.SimpleNamespace(chkChannels=None))
        self.monitor = types.SimpleNamespace(abortRequested=lambda: False)

    def _waitForImportsSync(self):
        return True

    def getVerifiedChannels(self, channels):
        raise _Proceeded()


@pytest.mark.parametrize('m3u_failed, xml_failed', [(True, False), (False, True), (False, False)],
                         ids=['playlist', 'guide', 'readable'])
def test_builder_skips_the_build_and_keeps_the_flags(monkeypatch, m3u_failed, xml_failed):
    """Fails on imports.74: the build went on with the empty copies, and each channel's save wrote them."""
    import builder as builder_mod
    props = _BuildProps()
    monkeypatch.setattr(builder_mod, 'PROPERTIES', props)
    monkeypatch.setattr(builder_mod, 'M3U', lambda writable=False: types.SimpleNamespace(loadFailed=m3u_failed))
    monkeypatch.setattr(builder_mod, 'XMLTVS', lambda writable=False, m3u=None: types.SimpleNamespace(loadFailed=xml_failed))
    me = _BuildSelf()
    channels = [{'id': CUSTOM, 'name': 'Uno', 'number': 1, 'path': ['x.xsp'], 'changed': True, 'metadata_changed': True}]
    if not (m3u_failed or xml_failed):
        with pytest.raises(_Proceeded):
            builder_mod.Builder.buildChannels(me, channels, preview=False, silent=False)
        return
    assert builder_mod.Builder.buildChannels(me, channels, preview=False, silent=False) is None
    assert me.queued == [] and channels[0]['changed'] is True and channels[0]['metadata_changed'] is True
    assert props.flags == [('set', 'Builder.buildChannels'), ('clear', 'Builder.buildChannels')]
    assert len(me.log.at(xbmc.LOGERROR, 'buildChannels, build skipped:')) == 1


class _FlushGuide(sync_rig.Guide):
    """The Builder-path guide copy (writable) that the sync flushes."""
    writable = True

    def __init__(self, failed=False):
        sync_rig.Guide.__init__(self)
        self.loadFailed = failed


class _FlushPlaylist(sync_rig.Playlist):
    writable = True

    def __init__(self, failed=False):
        sync_rig.Playlist.__init__(self)
        self.loadFailed = failed
        self.M3UDATA = {'stations': [{'id': CUSTOM, 'number': 1, 'name': 'Uno', 'label': 'Uno', 'logo': '',
                                      'group': [], 'url': 'pseudotv-test/1.ts', 'catchup': ''}], 'recordings': []}


def _flush_sync(rig, monkeypatch, guide, playlist, written=True):
    """One real syncAll on the Builder path (writable copies, a service with tasks); returns the
    write_atomic calls (path, channel_count, size_limit). The playlist answers "unchanged", the guide address
    an empty guide."""
    from imports import Imports
    writes = []

    def write_atomic(path, content, channel_count=None, size_limit=None):
        writes.append((path, channel_count, size_limit))
        return written
    monkeypatch.setattr(renderers, 'write_atomic', write_atomic)

    def fetch(self, url, etag=None, last_modified=None, **kw):
        base = {'status': 0, 'content': None, 'etag': None, 'last_modified': None, 'error': None}
        if url.endswith('channels.m3u8'): base['status'] = 304
        else: base.update(status=200, content=sync_rig.guide_xml([]))
        return base
    monkeypatch.setattr(Imports, 'fetchSource', fetch)
    store = sync_rig.Store([sync_rig.entry(rig)], sync_rig.records(link=False))
    Imports(channels=store, m3u=playlist, xmltv=guide, service=types.SimpleNamespace(tasks=object())).syncAll()
    return writes


@pytest.fixture
def disk_copy(monkeypatch):
    """The flush's fresh read of pseudotv.xml (xmltvs.XMLTVS): what it holds and whether it failed."""
    state = {'failed': False}

    class DiskCopy(object):
        def __init__(self, writable=False, **kw):
            self.loadFailed = state['failed']
            self.XMLTVDATA = {'channels': [{'id': OTHER, 'display-name': [('Dos', '')]}],
                              'programmes': [_prog(channel=OTHER)], 'recordings': []}
    monkeypatch.setattr(xmltvs_mod, 'XMLTVS', DiskCopy)
    return state


def test_the_sync_flush_refuses_copies_that_could_not_read(tmp_path, monkeypatch, disk_copy):
    """Fails on imports.74: both copies were flushed over the files."""
    rig = sync_rig.make_rig(tmp_path, monkeypatch)
    writes = _flush_sync(rig, monkeypatch, _FlushGuide(failed=True), _FlushPlaylist(failed=True))
    assert writes == []
    assert len(sync_rig.logged(rig, 'syncAll, force-flush refused:', xbmc.LOGERROR)) == 1
    assert len(sync_rig.logged(rig, 'syncAll, M3U force-flush refused:', xbmc.LOGERROR)) == 1


@pytest.mark.parametrize('failed', ['playlist', 'guide'])
def test_each_flush_refusal_reads_its_own_copy(tmp_path, monkeypatch, disk_copy, failed):
    """One copy unreadable, the other fine: only the readable one is written, and only the unreadable one's refusal
    is logged (the 2026-12-05 review of the tests: each flush checking the other copy's flag passed the suite,
    while an empty playlist written over pseudotv.m3u would take every channel off the TV)."""
    import globals as globals_mod
    rig = sync_rig.make_rig(tmp_path, monkeypatch)
    writes = _flush_sync(rig, monkeypatch, _FlushGuide(failed=failed == 'guide'), _FlushPlaylist(failed=failed == 'playlist'))
    written = globals_mod.XMLTVFLEPATH if failed == 'playlist' else globals_mod.M3UFLEPATH
    assert [path for path, _count, _limit in writes] == [written]
    m3u_refused = sync_rig.logged(rig, 'syncAll, M3U force-flush refused:', xbmc.LOGERROR)
    xml_refused = [m for m in sync_rig.logged(rig, 'syncAll, force-flush refused:', xbmc.LOGERROR)]
    assert (len(m3u_refused), len(xml_refused)) == ((1, 0) if failed == 'playlist' else (0, 1))


def test_the_sync_flush_writes_with_the_guide_limit_and_merges_the_disk_copy(tmp_path, monkeypatch, disk_copy):
    """Fails on imports.74: no size_limit for the guide."""
    import globals as globals_mod
    rig = sync_rig.make_rig(tmp_path, monkeypatch)
    guide = _FlushGuide()
    writes = _flush_sync(rig, monkeypatch, guide, _FlushPlaylist())
    assert [(path, limit) for path, _count, limit in writes] == [(globals_mod.XMLTVFLEPATH, renderers.GUIDE_SIZE_LIMIT),
                                                                  (globals_mod.M3UFLEPATH, None)]
    assert OTHER in [c['id'] for c in guide.XMLTVDATA['channels']], 'the Custom channel on disk was merged'
    assert sync_rig.logged(rig, 'force-flushed merged XMLTVDATA') and sync_rig.logged(rig, 'force-flushed merged M3UDATA')


def test_a_failed_fresh_read_skips_only_the_merge(tmp_path, monkeypatch, disk_copy):
    """Fails on imports.74: no ERROR line (the failed copy simply added nothing)."""
    import globals as globals_mod
    disk_copy['failed'] = True
    rig = sync_rig.make_rig(tmp_path, monkeypatch)
    guide = _FlushGuide()
    writes = _flush_sync(rig, monkeypatch, guide, _FlushPlaylist())
    assert [w[0] for w in writes] == [globals_mod.XMLTVFLEPATH, globals_mod.M3UFLEPATH], 'the flush still goes ahead'
    assert OTHER not in [c['id'] for c in guide.XMLTVDATA['channels']]
    assert len(sync_rig.logged(rig, 'Custom-merge from disk skipped', xbmc.LOGERROR)) == 1


def test_the_sync_says_flushed_only_when_written_and_its_failures_are_errors(tmp_path, monkeypatch, disk_copy):
    """Fails on imports.74: "force-flushed" was logged whatever happened, and a failed flush was a WARNING."""
    rig = sync_rig.make_rig(tmp_path, monkeypatch)
    _flush_sync(rig, monkeypatch, _FlushGuide(), _FlushPlaylist(), written=False)
    assert not sync_rig.logged(rig, 'force-flushed')

    def boom(data):
        raise RuntimeError('render blew up')
    monkeypatch.setattr(renderers, 'render_xmltv', boom)
    monkeypatch.setattr(renderers, 'render_m3u', boom)
    _flush_sync(rig, monkeypatch, _FlushGuide(), _FlushPlaylist())
    assert len(sync_rig.logged(rig, 'syncAll, force-flush failed: render blew up', xbmc.LOGERROR)) == 1
    assert len(sync_rig.logged(rig, 'syncAll, M3U force-flush failed: render blew up', xbmc.LOGERROR)) == 1


def _cleanup(monkeypatch, m3u_failed=False, xml_failed=False, written=True):
    """renderCleanedFiles with the playlist, the guide and the renderers faked (the imports.33 pattern)."""
    import logger
    writes, log = [], Log()

    class Playlist(object):
        def __init__(self, writable=False):
            self.loadFailed = m3u_failed
            self.M3UDATA = {'stations': [{'id': 'A'}], 'recordings': []}

    class Guide(object):
        def __init__(self, writable=False, m3u=None):
            self.loadFailed = xml_failed
            self.XMLTVDATA = {'channels': [{'id': 'A'}], 'programmes': [], 'recordings': []}

    def write_atomic(path, content, channel_count=None, size_limit=None):
        writes.append((path, size_limit))
        return written
    fake = types.SimpleNamespace(render_m3u=lambda d: b'M3U', render_xmltv=lambda d: b'<tv/>',
                                 write_atomic=write_atomic, GUIDE_SIZE_LIMIT=renderers.GUIDE_SIZE_LIMIT)
    monkeypatch.setattr(m3u_mod, 'M3U', Playlist)
    monkeypatch.setattr(xmltvs_mod, 'XMLTVS', Guide)
    for name in ('render_m3u', 'render_xmltv', 'write_atomic'):
        monkeypatch.setattr(renderers, name, getattr(fake, name))
    monkeypatch.setattr(logger, 'log', log)
    import cleanup_helpers
    import globals as globals_mod
    return cleanup_helpers.renderCleanedFiles(), writes, log, globals_mod


@pytest.mark.parametrize('m3u_failed, xml_failed', [(True, False), (False, True)], ids=['playlist', 'guide'])
def test_render_cleaned_files_refuses_a_file_it_could_not_read(monkeypatch, m3u_failed, xml_failed):
    """Fails on imports.74: both files were written from the empty copy."""
    (m3u_written, xml_written), writes, log, globals_mod = _cleanup(monkeypatch, m3u_failed, xml_failed)
    assert (m3u_written, xml_written) == (not m3u_failed, not xml_failed)
    refused = globals_mod.M3UFLEPATH if m3u_failed else globals_mod.XMLTVFLEPATH
    assert refused not in [w[0] for w in writes]
    assert log.at(xbmc.LOGERROR, 'renderCleanedFiles, %s not written: it could not be read' % (refused,))


def test_render_cleaned_files_reports_the_real_results_and_caps_the_guide_alone(monkeypatch):
    """Fails on imports.74: True after any call, and no size_limit."""
    (m3u_written, xml_written), writes, _log, globals_mod = _cleanup(monkeypatch, written=False)
    assert (m3u_written, xml_written) == (False, False)
    assert writes == [(globals_mod.M3UFLEPATH, None), (globals_mod.XMLTVFLEPATH, renderers.GUIDE_SIZE_LIMIT)]


@pytest.fixture
def renumber(monkeypatch):
    """POST /imports/renumber.json through the REAL do_POST (from the loopback, which needs no credentials), with the channel
    list, the playlist copy, the renderers and the pop-up faked."""
    import channels as channels_mod
    import server
    state = {'failed': False, 'written': True, 'writes': [], 'notes': [], 'kicks': []}
    records = [{'id': 'A@imp', 'type': 'import', 'import_source': 'imp', 'enabled': True, 'number': 5},
               {'id': 'B@imp', 'type': 'import', 'import_source': 'imp', 'enabled': True, 'number': 9}]

    class Chans(object):
        def __init__(self, *a, **k): pass

        def getChannels(self):
            return [dict(r) for r in records]

        def getImports(self):
            return [{'id': 'imp', 'start_num': 1}]

        def setChannels(self, channels=None, modified_ids=None, deleted_ids=None):
            records[:] = [dict(c) for c in channels]
            return True

    class Playlist(object):
        def __init__(self, writable=False):
            self.loadFailed = state['failed']
            self.M3UDATA = {'stations': [{'id': 'A@imp', 'number': 5}, {'id': 'B@imp', 'number': 9}], 'recordings': []}

    def write_atomic(path, content, channel_count=None, size_limit=None):
        state['writes'].append(path)
        return state['written']
    monkeypatch.setattr(server, 'Channels', Chans)
    monkeypatch.setattr(channels_mod, 'Channels', Chans)
    monkeypatch.setattr(m3u_mod, 'M3U', Playlist)
    monkeypatch.setattr(renderers, 'render_m3u', lambda data: b'M3U')
    monkeypatch.setattr(renderers, 'write_atomic', write_atomic)
    monkeypatch.setattr(server, 'DIALOG', types.SimpleNamespace(notificationDialog=lambda text, *a, **k: state['notes'].append(text)))
    monkeypatch.setattr(server, 'PROPERTIES', types.SimpleNamespace(setEXTProperty=lambda k, v: state['kicks'].append((k, v))))
    monkeypatch.setattr(server.SETTINGS, 'getMYUUID', lambda: 'uuid-test')

    def post():
        raw = json.dumps({'uuid': 'x', 'id': 'imp'}).encode('utf-8')
        h = server.MyHandler.__new__(server.MyHandler)
        h.path, h.headers = '/imports/renumber.json', {'content-length': str(len(raw))}
        h.rfile, h.wfile, h.client_address = io.BytesIO(raw), io.BytesIO(), ('::1', 50000)   # loopback: no credentials
        h.statuses, h.errors, h.logs = [], [], []
        h.send_response = lambda code, msg=None: h.statuses.append(code)
        h.send_header = lambda *a, **k: None
        h.end_headers = lambda: None
        h.send_error = lambda code, msg=None: h.errors.append((code, msg))
        h.log = lambda msg, level=None: h.logs.append((msg, level))
        h.do_POST()
        return h, json.loads(h.wfile.getvalue().decode('utf-8'))
    state['post'] = post
    return state


def test_renumber_leaves_an_unreadable_playlist_alone(renumber):
    """Fails on imports.74: no check (nothing said why the playlist kept its old numbers)."""
    import globals as globals_mod
    renumber['failed'] = True
    h, body = renumber['post']()
    assert h.statuses == [200] and body['m3u_written'] is False and renumber['writes'] == []
    assert [m for m, lvl in h.logs if lvl == xbmc.LOGERROR] == [
        'renumber, %s not rewritten: it could not be read; kept as it is' % (globals_mod.M3UFLEPATH,)]
    assert renumber['notes'][0].endswith('(M3U regen pending)')


@pytest.mark.parametrize('written', [True, False])
def test_renumber_reports_the_real_write_result(renumber, written):
    """Fails on imports.74 for written=False: the reply and the pop-up said the playlist was rewritten."""
    renumber['written'] = written
    h, body = renumber['post']()
    assert h.statuses == [200] and len(renumber['writes']) == 1 and body['m3u_written'] is written
    assert renumber['notes'][0].endswith('(M3U regen pending)') is (not written)


# ================================================================ fix 8: write_atomic's answer, the limits, ERROR levels

@pytest.fixture
def renderer_log(monkeypatch):
    log = Log()
    monkeypatch.setattr(renderers, '_log', log)
    return log


def test_write_atomic_answers_true_only_after_the_replace(tmp_path, renderer_log):
    """Fails on imports.74: it returned None whatever happened."""
    target = tmp_path / 'pseudotv.m3u'
    assert renderers.write_atomic(str(target), b'#EXTM3U\n', channel_count=1) is True and target.read_bytes() == b'#EXTM3U\n'
    assert renderers.write_atomic(str(tmp_path / 'missing-folder' / 'x.m3u'), b'x', channel_count=1) is False
    assert renderer_log.at(xbmc.LOGERROR, 'write_atomic, failed for')


def test_a_writer_lock_timeout_answers_false_at_error(tmp_path, monkeypatch, renderer_log):
    """Fails on imports.74: None, and the SKIPPED line was a WARNING."""
    class Busy(object):
        def __enter__(self):
            raise WriterTimeout('test')

        def __exit__(self, *exc):
            return False
    monkeypatch.setattr(renderers, 'held', lambda ctx='', timeout=None: Busy())
    target = tmp_path / 'pseudotv.xml'
    assert renderers.write_atomic(str(target), b'<tv/>', size_limit=renderers.GUIDE_SIZE_LIMIT) is False
    assert not target.exists()
    assert len(renderer_log.at(xbmc.LOGERROR, 'write_atomic, SKIPPED %s (writer lock timeout)' % (target,))) == 1


def test_the_guide_limit_lets_80_mb_with_10_channels_through(tmp_path, renderer_log):
    """THE BUG (F2). Fails on imports.74 (no size_limit): 10 channels allowed only 10 MB."""
    target = tmp_path / 'pseudotv.xml'
    assert renderers.GUIDE_SIZE_LIMIT == 100 * MB
    assert renderers.write_atomic(str(target), b'x' * (80 * MB), channel_count=10, size_limit=renderers.GUIDE_SIZE_LIMIT) is True
    assert target.stat().st_size == 80 * MB
    target.unlink()
    assert renderers.write_atomic(str(target), b'x' * (100 * MB + 1), channel_count=10, size_limit=renderers.GUIDE_SIZE_LIMIT) is False
    assert not target.exists() and len(renderer_log.at(xbmc.LOGERROR, 'REFUSING')) == 1


def test_the_playlist_keeps_its_per_channel_limit(tmp_path, renderer_log):
    """Behaviour pin, plus the level: 10 channels still allow 10 MB, the refusal is an ERROR (was a WARNING)."""
    target = tmp_path / 'pseudotv.m3u'
    assert renderers.write_atomic(str(target), b'x' * (10 * MB + 1), channel_count=10) is False
    assert not target.exists()
    refused = renderer_log.at(xbmc.LOGERROR, 'REFUSING')
    assert len(refused) == 1 and 'exceeds limit %d (channel_count=10)' % (10 * MB) in refused[0]
    assert renderers.write_atomic(str(target), b'x' * (10 * MB), channel_count=10) is True


def test_the_refusal_error_holds_no_content(tmp_path, renderer_log):
    """The refused content (stream and logo addresses, the box's own in the playlist's x-tvg-url) stays out of the
    always-written ERROR line; its first 1 KB goes to a DEBUG line. Fails before the fix stage: the ERROR carried it."""
    target = tmp_path / 'pseudotv.m3u'
    content = b'#EXTM3U x-tvg-url="pseudotv-test/pseudotv.xml"\n' + b'x' * (6 * MB)      # over the 5 MB floor
    assert renderers.write_atomic(str(target), content, channel_count=1) is False
    refused = renderer_log.at(xbmc.LOGERROR, 'REFUSING')
    assert len(refused) == 1 and 'x-tvg-url' not in refused[0] and '#EXTM3U' not in refused[0]
    assert [m for m in renderer_log.at(xbmc.LOGDEBUG, 'first 1024 bytes of the content refused') if 'x-tvg-url' in m]


def test_the_writer_lock_timeout_is_an_error(monkeypatch):
    """Fails on imports.74: the timeout line was a WARNING (dropped with debug logging off)."""
    lines = []
    monkeypatch.setattr(writer_lock, '_log', lambda msg, level=None: lines.append((msg, level)))
    holding, release = threading.Event(), threading.Event()

    def holder():
        with WRITER_LOCK:
            holding.set()
            release.wait(5.0)
    t = threading.Thread(target=holder, name='imports75-writer-lock-holder', daemon=True)
    t.start()
    try:
        assert holding.wait(5.0)
        with pytest.raises(WriterTimeout):
            with writer_lock.held(ctx='test.guide', timeout=0.05):
                pass
    finally:
        release.set()
        t.join(5.0)
    assert not t.is_alive()
    assert lines == [('writer_lock: TIMEOUT (0.1s) acquiring for test.guide — skipping write to avoid deadlock',
                      writer_lock._LOG_ERROR)]
    assert writer_lock._LOG_ERROR == xbmc.LOGERROR
