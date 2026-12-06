# -*- coding: utf-8 -*-
"""imports.75, the service's own lines and its web server (2026-12-02 review):

  5  A8  server.py HTTP.run: a web server start that failed once ended the thread for good (no dashboard;
         IPTV Simple could no longer fetch the playlist and the guide), and the status still said Online. A
         failed start is tried again after 30 s, 1, 2 and 4 min, then every 5 min (HTTP_RETRY_STEPS_MAX waits
         of 15 s on the service's _shutdown, so Kodi closing ends a pause within 15 s); the status says
         Offline meanwhile (one pop-up) and at exit; each cause is logged at ERROR once; the start that
         follows failures writes one always-written line; a server object that never served only gets
         server_close() (shutdown() would wait for ever); a status update that fails no longer stops it.
  7  E1  builder.py: a channel whose build found nothing went dark with no trace (debug logging is off on
         the box). One always-written line per channel and reason per session: its id, number and reason
         ('playlist missing', 'request failed', 'nothing found'); never for a preview. The ERROR line of a
         build that raised names its channel.
  9  E5  jsonrpc.py sendJSON: Kodi's error answers were logged at WARNING only, which the box drops. One
         always-written line per kind (the method and Kodi's error code) per session, with the first 60
         characters of Kodi's message and never its data; safe on many threads at once.

A8 runs the REAL HTTP.run (compiled from server.py) on a rig clock: its service is kodi_faithful's
FaithfulService (the REAL Service._shutdown over a FaithfulMonitor), so a pause that would never end, or a
loop that never waits, fails the test instead of hanging it. E1 runs the REAL Builder.buildChannels (with
the real buildVideo, buildFileList and buildList where the reason comes from them) through
test_imports75_dashboard_rows' rig; E5 the REAL JSONRPC.sendJSON. Each test named "fails on imports.74"
fails against fc16f9e9's code for the reason given; the others pin behaviour that holds on both. Those named "fails before the fix stage" fail against this release's code as
first built, before the fixes of the 2026-12-05 review of it (E1: no 'nothing built' line for a walk an interrupt or Kodi closing stopped).
"""
import ast
import functools
import json
import socket
import threading
import time
import types

import pytest
import xbmc

import loopguard_helpers
from kodi_faithful import KODI_LOG, FaithfulService, compile_method, lib_source, lib_strings, method_node
from test_imports75_dashboard_rows import CUSTOM_A, CUSTOM_B, build, channel  # noqa: F401 -- the Builder rig, used by name

STRINGS = lib_strings()
ONLINE  = STRINGS[32211] % ('green', STRINGS[32158])
OFFLINE = STRINGS[32211] % ('red', STRINGS[32253])
T0      = 1800000000.0
PORT    = 50002
VFS     = 'videodb://tvshows/titles/'


# ================================================================ fix 5 (A8): the web server retries

class HttpRig(object):
    """HTTP.run (server.py, compiled) on a rig clock. Its service is a FaithfulService (the REAL _shutdown over a
    FaithfulMonitor); Kodi closes at `closing_at` (rig seconds). `failures`: what goes wrong at each try in turn:
    ('build', error) raises in ThreadedHTTPServer(...), ('start', error) in the serve thread's start(), None: that
    try works; the try after them works. A server object records what it is asked; Thread starts nothing (a
    started thread marks its server `serving`). PROPERTIES keeps the running flags (each change in the timeline),
    SETTINGS records its writes, DIALOG its pop-ups; `playing`: something plays (no pop-up then); `unset_at`
    (rig seconds): from then on, the first address check between the waits finds the running flag unset, once
    (as Kodi's property read answers when it fails). HTTP.notice is the real one when the library has it."""

    def __init__(self, failures=(), closing_at=3600, playing=False, popup_error=None, unset_at=None):
        self.t, self.closing_at, self.violations = T0, T0 + closing_at, []
        self.failures, self.playing, self.popup_error = list(failures), playing, popup_error
        self.unset_at = unset_at
        self.servers, self.timeline, self.saved, self.popups, self.flags = [], [], [], [], {}
        self.logged, self.notices, self.never_served = [], [], []
        self.service = FaithfulService(self.advance, lambda: self.t, lambda: self.closing_at, lambda: False,
                                       self.violations)
        rig = self

        class Server(object):
            allow_reuse_address = False

            def __init__(self, address, handler):
                rig.note('build')
                works = bool(rig.failures) and rig.failures[0] is None
                if works: rig.failures.pop(0)
                elif rig.failures and rig.failures[0][0] == 'build': raise rig.failures.pop(0)[1]
                self.address, self.serving, self.calls, self.works = address, False, [], works
                self.socket = types.SimpleNamespace(setsockopt=lambda *a: None)
                rig.servers.append(self)

            def serve_forever(self):
                self.calls.append('serve_forever')

            def shutdown(self):
                self.calls.append('shutdown')
                if not self.serving: rig.never_served.append(self)    # Python's shutdown() would wait for ever

            def server_close(self):
                self.calls.append('server_close')

        class Thread(object):
            def __init__(self, target=None):
                self.target, self.daemon = target, False

            def start(self):
                server = self.target.__self__
                if not server.works and rig.failures and rig.failures[0][0] == 'start': raise rig.failures.pop(0)[1]
                server.serving = True
                rig.note('serving')

            def is_alive(self):
                return False

        class Props(object):
            def isRunning(self, key):
                return rig.flags.get(key, False)

            def setRunning(self, key, value):
                rig.flags[key] = value
                rig.note('%s %s' % (key, value))

            def setRemoteHost(self, value):
                return value

            def getFriendlyName(self):
                return 'Kodi'

        class Settings(object):
            def getIP(self):
                return 'box.test'

            def getSettingInt(self, key):
                return PORT

            def getSetting(self, key):
                return 'Kodi'

            def setSetting(self, key, value):
                rig.saved.append((key, value))

        def popup(message, *args, **kwargs):
            if rig.popup_error is not None: raise rig.popup_error
            rig.popups.append(message)

        g = dict(PROPERTIES=Props(), SETTINGS=Settings(), BUILTIN=types.SimpleNamespace(isPlaying=lambda: rig.playing),
                 DIALOG=types.SimpleNamespace(notificationDialog=popup), LANGUAGE=STRINGS.__getitem__,
                 ThreadedHTTPServer=Server, Thread=Thread, MyHandler=object, partial=functools.partial, socket=socket,
                 M3UFLE='pseudotv.m3u', XMLTVFLE='pseudotv.xml', GENREFLE='genres.xml', loopguard_helpers=loopguard_helpers,
                 HTTP_RETRY_STEPS_MAX=20, xbmc=types.SimpleNamespace(**KODI_LOG), timerit=None, M3U_REFRESH=None,
                 notice=self.notices.append)
        self.http = type('HTTP', (object,), {})()
        self.http.service, self.http.monitor, self.http.httpd = self.service, self.service.monitor, None
        self.http.log = lambda msg, level=KODI_LOG['LOGDEBUG']: rig.logged.append((rig.t - T0, msg, level))
        self.http._pendingRestart = lambda: False
        self.http._chkPort = lambda host, port=None: port
        self.http._chkAddress = self.address_check
        if method_node('server.py', 'HTTP', 'notice') is not None:
            self.http.notice = types.MethodType(compile_method('server.py', 'HTTP', 'notice', **g), self.http)
        self.run = types.MethodType(compile_method('server.py', 'HTTP', 'run', **g), self.http)

    def advance(self, seconds):
        self.t += seconds

    def address_check(self):
        if self.unset_at is not None and self.t - T0 >= self.unset_at:
            self.unset_at = None
            self.flags['HTTP.run'] = False
            self.note('HTTP.run reads unset')

    def note(self, what):
        self.timeline.append((self.t - T0, what))

    def at(self, what):
        return [t for t, w in self.timeline if w == what]

    def status(self):
        return [value for key, value in self.saved if key == 'Remote_Status']

    def levels(self, needle):
        return [level for _t, msg, level in self.logged if needle in msg]


def _oserror():
    return OSError(99, 'Cannot assign requested address')


def test_a_failed_start_is_tried_again():
    """THE BUG (A8). Fails on imports.74: the first failure ended the thread; nothing ever started the server
    again until Kodi restarted."""
    rig = HttpRig(failures=[('build', _oserror())])
    rig.run()
    assert rig.at('build') == [0.0, 30.0] and rig.at('serving') == [30.0]
    assert rig.notices == ['HTTP: run, http server started after 1 failed attempts']
    assert rig.violations == [] and rig.never_served == []


def test_the_pause_doubles_up_to_five_minutes():
    """30 s, 1, 2 and 4 min, then every 5 min (HTTP_RETRY_STEPS_MAX waits of 15 s). Fails on imports.74 (one try)."""
    rig = HttpRig(failures=[('build', _oserror())] * 7, closing_at=7200)
    rig.run()
    tries = rig.at('build')
    assert [b - a for a, b in zip(tries, tries[1:])] == [30, 60, 120, 240, 300, 300, 300]
    assert rig.at('serving') == [tries[-1]]
    assert rig.notices == ['HTTP: run, http server started after 7 failed attempts']


def test_one_error_line_per_cause():
    """Each distinct failure (loopguard_helpers.error_key: its class and the add-on line) is logged at ERROR
    once, its repeats at DEBUG: a cause that lasts can't fill the log at one line every 5 min."""
    rig = HttpRig(failures=[('build', _oserror()), ('build', _oserror()), ('build', RuntimeError('no address')),
                            ('build', _oserror())])
    rig.run()
    assert rig.levels('run, http server failed!') == [KODI_LOG['LOGERROR'], KODI_LOG['LOGDEBUG'],
                                                       KODI_LOG['LOGERROR'], KODI_LOG['LOGDEBUG']]
    assert [msg for _t, msg, _l in rig.logged if 'run, http server failed!' in msg][:2] == [
        'run, http server failed! [Errno 99] Cannot assign requested address; trying again in 30 s',
        'run, http server failed! [Errno 99] Cannot assign requested address; trying again in 60 s']


@pytest.mark.parametrize('playing', [False, True], ids=['idle', 'playing'])
def test_the_status_says_offline_while_it_retries_and_at_exit(playing):
    """Fails on imports.74: after the failure the exit path wrote the status while the running flag was still
    set: "Online" for a server that was not running. One Offline pop-up for the failures (none while something
    plays), Online when it starts, Offline at exit."""
    rig = HttpRig(failures=[('build', _oserror())] * 3, playing=playing)
    rig.run()
    assert rig.status() == [OFFLINE, ONLINE, OFFLINE]
    offline_popups = [p for p in rig.popups if p.endswith(OFFLINE)]
    assert len(offline_popups) == (1 if playing else 2)                          # the retries' one, and the exit's
    assert rig.flags == {'HTTP.start': False, 'HTTP.run': False}


def test_the_start_flag_is_held_while_it_retries():
    """HTTP.start stays set from the first try to the exit, so no second start runs beside the retries;
    HTTP.run is cleared after each failure. Fails on imports.74 (no retry)."""
    rig = HttpRig(failures=[('build', _oserror())] * 2)
    rig.run()
    starts = [(t, w) for t, w in rig.timeline if w.startswith('HTTP.start')]
    assert starts == [(0.0, 'HTTP.start True'), (3600.0, 'HTTP.start False')]
    assert [w for _t, w in rig.timeline if w.startswith('HTTP.run')] == [
        'HTTP.run True', 'HTTP.run False', 'HTTP.run True', 'HTTP.run False', 'HTTP.run True', 'HTTP.run False']


def test_kodi_closing_ends_a_pause_within_15_s():
    """Kodi closes 10 s into the 2-minute pause after the third failure: the thread ends at that moment
    (FaithfulMonitor: a wait Kodi would never end fails the test). Fails on imports.74 (one try only)."""
    rig = HttpRig(failures=[('build', _oserror())] * 10, closing_at=100)
    rig.run()
    assert rig.at('build') == [0.0, 30.0, 90.0]
    assert rig.t - T0 == 100 and rig.servers == []
    assert rig.flags == {'HTTP.start': False, 'HTTP.run': False} and rig.status()[-1] == OFFLINE
    assert rig.violations == []


def test_a_server_that_never_served_is_only_closed():
    """Fails on imports.74: its thread could not start, and the exit path called shutdown() on it, which waits
    for a serve_forever that never ran (here: recorded instead of waiting for ever). Now: server_close() only,
    and the next try works."""
    rig = HttpRig(failures=[('start', RuntimeError("can't start new thread"))])
    rig.run()
    assert rig.never_served == []
    assert rig.servers[0].calls == ['server_close']
    assert rig.servers[1].serving and rig.servers[1].calls == ['shutdown', 'server_close']


def test_kodi_closing_after_a_failed_thread_start_waits_for_nothing():
    """A try whose serve thread could not start leaves nothing behind for the exit: Kodi closes during the pause
    that follows, and the exit's shutdown() is not called on that server (it never served; Python's shutdown()
    would wait for ever and hold Kodi's exit). Its socket was closed by the failure path. Fails on imports.74
    (the exit called shutdown() on it)."""
    rig = HttpRig(failures=[('start', RuntimeError("can't start new thread"))] * 5, closing_at=20)
    rig.run()
    assert rig.never_served == [] and [s.calls for s in rig.servers] == [['server_close']]
    assert rig.t - T0 == 20 and rig.flags == {'HTTP.start': False, 'HTTP.run': False}
    assert rig.violations == []


def test_a_failing_status_update_is_not_a_failed_start():
    """Fails on imports.74: the pop-up ran inside the start's try, so a failing pop-up counted as a failed start
    and stopped a server that had started."""
    rig = HttpRig(popup_error=RuntimeError('dialog busy'))
    rig.run()
    assert rig.at('build') == [0.0] and rig.servers[0].serving and rig.notices == []
    assert [(t, level) for t, msg, level in rig.logged if 'run, status update failed: dialog busy' in msg] == [
        (0.0, KODI_LOG['LOGWARNING']), (3600.0, KODI_LOG['LOGWARNING'])]          # the start's and the exit's
    assert rig.levels('run, http server failed!') == []
    assert rig.flags == {'HTTP.start': False, 'HTTP.run': False}


def test_each_failure_series_is_counted_from_its_own_start():
    """After a start that works the count of failed tries starts again: a later failure series has its own 30 s
    pause, its own Offline status and its own recovery line. (The start runs again when the running flag reads as
    unset while the server runs: Kodi's property read answers its default when it fails,
    kodi.Properties.getEXTProperty.) Fails on imports.74 (one try only)."""
    rig = HttpRig(failures=[('build', _oserror()), None, ('build', _oserror())], unset_at=45)
    rig.run()
    assert rig.at('build') == [0.0, 30.0, 45.0, 75.0] and rig.at('HTTP.run reads unset') == [45.0]
    assert rig.status() == [OFFLINE, ONLINE, OFFLINE, ONLINE, OFFLINE]
    assert rig.notices == ['HTTP: run, http server started after 1 failed attempts'] * 2
    assert rig.violations == [] and rig.never_served == []


def test_a_start_that_works_writes_no_extra_line():
    """Behaviour pin (passes on imports.74 too): no failure, no retry line and no ERROR."""
    rig = HttpRig()
    rig.run()
    assert rig.at('build') == [0.0] and rig.notices == []
    assert [level for _t, _m, level in rig.logged if level == KODI_LOG['LOGERROR']] == [KODI_LOG['LOGERROR']]
    assert [m for _t, m, level in rig.logged if level == KODI_LOG['LOGERROR']] == ['run, _shutdown/pendingRestart']


def test_the_retry_limit_is_five_minutes():
    """The approved values: at most 20 waits of 15 s (5 min); 15 is already one of the add-on's _shutdown waits."""
    from kodi_faithful import lib_constant
    assert lib_constant('server.py', 'HTTP_RETRY_STEPS_MAX') == 20


# ================================================================ fix 7 (E1): a channel that builds nothing

@pytest.fixture
def builds(request):
    """test_imports75_dashboard_rows' Builder rig (`build`, imported above so pytest finds it; reached by name
    here so no test argument shadows the import)."""
    return request.getfixturevalue('build')


def _line(cid, number, reason):
    return 'Builder: buildChannels, [%s] #%s: nothing built (%s); written once per session' % (cid, number, reason)


NOTHING = ([], {"end": 0, "start": 0, "total": 0}, {})
REFUSED = ([], {}, {'code': -32602, 'message': 'Invalid params.'})


def test_a_channel_that_finds_nothing_leaves_one_line(builds):
    """THE SILENCE (E1). Fails on imports.74: the channel went dark and the log (debug off) said nothing."""
    run = builds([channel(path=[VFS])], requests=[NOTHING])
    assert run.result is None and run.notices == [_line(CUSTOM_A, 5, 'nothing found')]
    assert run.me.asked == [VFS] and run.me.restored == [CUSTOM_A]


def test_a_refused_request_is_the_reason(builds):
    """Kodi answered the channel's library request with an error (buildList notes it: pRequestFailed). Fails on
    imports.74 (no line)."""
    run = builds([channel(path=[VFS])], requests=[REFUSED])
    assert run.notices == [_line(CUSTOM_A, 5, 'request failed')]
    assert run.me.pRequestFailed is True


def test_a_missing_playlist_is_the_reason(builds, tmp_path):
    """A smart playlist the channel names is gone; one that is there and finds nothing reads 'nothing found'.
    Fails on imports.74 (no line)."""
    gone, there = str(tmp_path / 'gone.xsp'), tmp_path / 'there.xsp'
    there.write_text('<smartplaylist type="episodes"/>')
    found_nothing = lambda citem: False                                    # noqa: E731 -- buildVideo's "In-Valid"
    run = builds([channel(path=[gone]), channel(cid=CUSTOM_B, number=6, path=[str(there)])], video=found_nothing)
    assert run.notices == [_line(CUSTOM_A, 5, 'playlist missing'), _line(CUSTOM_B, 6, 'nothing found')]


def test_each_channel_and_reason_once_per_session(builds):
    """The user's imports.71 rule: each different failure once, no reminder lines. A channel that keeps failing
    for the same reason writes one line; a new reason for it, or another channel, writes its own. Fails on
    imports.74 (no lines at all)."""
    builds([channel(path=[VFS])], requests=[NOTHING])
    builds([channel(path=[VFS])], requests=[NOTHING])
    builds([channel(path=[VFS])], requests=[REFUSED])
    run = builds([channel(cid=CUSTOM_B, number=6, path=[VFS])], requests=[NOTHING])
    assert run.notices == [_line(CUSTOM_A, 5, 'nothing found'), _line(CUSTOM_A, 5, 'request failed'),
                           _line(CUSTOM_B, 6, 'nothing found')]


def test_the_reason_is_each_channels_own(builds):
    """A refused request marks only its own channel: the next channel of the same pass that finds nothing reads
    'nothing found' (pRequestFailed starts unset for each channel). Fails on imports.74 (no lines)."""
    run = builds([channel(path=[VFS]), channel(cid=CUSTOM_B, number=6, path=[VFS])], requests=[REFUSED, NOTHING])
    assert run.notices == [_line(CUSTOM_A, 5, 'request failed'), _line(CUSTOM_B, 6, 'nothing found')]
    assert run.me.asked == [VFS, VFS]


def test_a_missing_playlist_comes_before_a_failed_request(builds, tmp_path):
    """A smart playlist that is gone is the reason even when the request made for it was refused too: the
    cause, not its effect. Fails on imports.74 (no line)."""
    gone = str(tmp_path / 'gone.xsp')
    run = builds([channel(path=[gone])], requests=[REFUSED])
    assert run.notices == [_line(CUSTOM_A, 5, 'playlist missing')]
    assert run.me.pRequestFailed is True and run.me.asked == [gone]


@pytest.mark.parametrize('ext', ['.m3u', '.xml'])
def test_a_missing_playlist_of_another_kind_is_the_reason(builds, tmp_path, ext):
    """A missing .m3u playlist or .xml node (the playlist kinds besides .xsp) is the reason too, not 'nothing
    found' (the 2026-12-05 review of the tests: checking .xsp alone passed the suite)."""
    run = builds([channel(path=[str(tmp_path / ('gone' + ext))])], video=lambda citem: False)
    assert run.notices == [_line(CUSTOM_A, 5, 'playlist missing')]


def test_a_failing_reason_check_does_not_fail_the_build(builds, monkeypatch):
    """The line is a diagnostic only: a reason check that raises is a WARNING and the build keeps its 'nothing built'
    path (snapshot restored, no 'failed!' ERROR)."""
    import builder as builder_mod

    def boom(self, citem):
        raise RuntimeError('reason check broke')
    monkeypatch.setattr(builder_mod.Builder, '_failureReason', boom)
    run = builds([channel(path=[VFS])], requests=[NOTHING])
    assert [m for m, level in run.lines if level == xbmc.LOGERROR] == []
    assert [m for m, level in run.lines if level == xbmc.LOGWARNING and 'noticeFailure failed! reason check broke' in m]
    assert run.notices == [] and run.me.restored == [CUSTOM_A]


def _no_position(id, path, query=None, limits=None):
    """JSONRPC.autoPagination for the stand-ins below: a read answers no stored position (as the real one for a
    channel without one); a write is taken. imports.76 (a deliberate edit): Builder.buildList now reads the stored
    playlist position before a walk's first page (to put it back when an interrupt leaves the page unused), so a
    stand-in JSONRPC needs this method of the real one."""
    return limits if limits else {"end": 0, "start": 0, "total": 0}


def _stopped_during_the_request():
    """A library request during which the build is stopped (`state['asked']` turns True): the rig's Kodi answers
    nothing, as it does when its walk is cut short. imports.76 (a deliberate edit): with autoPagination
    (_no_position)."""
    state = {'asked': False}

    def request(citem, path, media, page, sort, filter, limits, query):
        state['asked'] = True
        return NOTHING
    return state, types.SimpleNamespace(requestList=request, autoPagination=_no_position)


def test_a_walk_an_interrupt_stopped_writes_no_line(builds):
    """An interrupt (a channels.json save elsewhere, a library scan) stops the channel's walk after its request: it
    found nothing because it was stopped. Fails before the fix stage: 'nothing built (nothing found)' was written, a false
    alarm that also used up that reason's line for the session. The channel's next real failure still writes it."""
    state, rpc = _stopped_during_the_request()
    run = builds([channel(path=[VFS])], rpc=rpc, interrupt=lambda: state['asked'])
    assert run.notices == [] and run.me.pInterrupted is True and run.me.restored == [CUSTOM_A]
    run = builds([channel(path=[VFS])], requests=[NOTHING])
    assert run.notices == [_line(CUSTOM_A, 5, 'nothing found')]


def test_each_channel_starts_unmarked(builds):
    """An interrupt that came and went during the first channel's walk marks that channel only: the next channel of
    the pass that finds nothing still writes its line (pInterrupted starts unset for each channel).

    imports.76 (a deliberate edit): the stand-in JSONRPC has autoPagination (_no_position)."""
    state = {'asked': 0, 'seen': False}

    def request(citem, path, media, page, sort, filter, limits, query):
        state['asked'] += 1
        return NOTHING

    def interrupt():
        """Once, right after the first channel's request (a save that came and went)."""
        if state['asked'] == 1 and not state['seen']:
            state['seen'] = True
            return True
        return False
    run = builds([channel(path=[VFS]), channel(cid=CUSTOM_B, number=6, path=[VFS])],
                 rpc=types.SimpleNamespace(requestList=request, autoPagination=_no_position), interrupt=interrupt)
    assert run.notices == [_line(CUSTOM_B, 6, 'nothing found')] and state['asked'] == 2


def test_a_walk_kodi_closing_stopped_writes_no_line(builds):
    """Kodi starts to close during the channel's walk (buildFileList's loop ends on its own test). Fails before the fix stage:
    'nothing built (nothing found)' was written at every such shutdown."""
    state, rpc = _stopped_during_the_request()
    run = builds([channel(path=[VFS])], rpc=rpc, abort=lambda: state['asked'])
    assert run.notices == [] and run.me.pInterrupted is True


def test_the_failure_memory_is_read_and_noted_under_its_lock(monkeypatch):
    """The once-per-session memory of the "nothing built" lines is read and noted under a lock: with the window
    between the two widened (_SlowFailures below), eight threads noting the same channel and reason at once
    still write one line. Fails on imports.74 (no such line)."""
    import builder as builder_mod
    monkeypatch.setattr(builder_mod, '_BUILD_FAILURES', _SlowFailures(), raising=False)
    lines = []
    me = types.SimpleNamespace(notice=lines.append)
    _threads(lambda: builder_mod.Builder.noticeFailure(me, {'id': CUSTOM_A, 'number': 5}, 'nothing found'))
    assert lines == ['buildChannels, [%s] #5: nothing built (nothing found); written once per session' % (CUSTOM_A,)]


def test_a_preview_writes_no_line(builds):
    """Behaviour pin (passes on imports.74 too): the Channel Manager's preview of a channel that finds nothing
    answers False and writes nothing."""
    run = builds([channel(path=[VFS])], requests=[NOTHING], preview=True)
    assert run.result is False and run.notices == []


def test_a_channel_that_builds_writes_no_line(builds):
    """Behaviour pin (passes on imports.74 too)."""
    shows = lambda citem: [{'file': 'a.mkv'}, {'file': 'b.mkv'}]          # noqa: E731
    run = builds([channel(path=[VFS])], video=shows)
    assert run.notices == [] and run.me.restored == []


def test_a_build_that_raises_names_its_channel(builds):
    """Fails on imports.74: 'buildChannels, failed! ...' named no channel."""
    def boom(citem):
        raise RuntimeError('rules broke')
    run = builds([channel(path=[VFS])], video=boom)
    assert [m for m, level in run.lines if level == xbmc.LOGERROR] == [
        'Builder: [%s] buildChannels, failed! rules broke' % (CUSTOM_A,)]
    assert run.notices == []


# ================================================================ fix 9 (E5): Kodi's error answers

ERROR_ANSWER = {'jsonrpc': '2.0', 'id': 'x', 'error': {'code': -32602, 'message': 'Invalid params.',
                                                        'data': {'method': 'Files.GetDirectory',
                                                                 'stack': {'name': 'directory', 'message': 'a private value'}}}}


@pytest.fixture
def rpc(monkeypatch):
    """The REAL JSONRPC.sendJSON over a Kodi whose answers come from `answers` (one per request, or the same one
    for every request when `always` is set); log and notice lines recorded; the once-per-session memory of the
    error lines starts empty."""
    import jsonrpc
    state = types.SimpleNamespace(answers=[], always=None, sent=[], lines=[], notices=[])
    lock = threading.Lock()

    def execute(request):
        with lock:
            state.sent.append(json.loads(request))
            answer = state.always if state.always is not None else state.answers.pop(0)
        return json.dumps(answer)
    monkeypatch.setattr(jsonrpc, 'BUILTIN', types.SimpleNamespace(executeJSONRPC=execute))
    monkeypatch.setattr(jsonrpc, 'log', lambda msg, level=xbmc.LOGDEBUG: state.lines.append((msg, level)))
    monkeypatch.setattr(jsonrpc, 'notice', state.notices.append, raising=False)
    monkeypatch.setattr(jsonrpc, '_RPC_ERRORS', loopguard_helpers.Failures(), raising=False)
    state.mod, state.obj = jsonrpc, jsonrpc.JSONRPC(service=jsonrpc.Service())
    return state


def _ask(rpc, method='Files.GetDirectory'):
    return rpc.obj.sendJSON({'method': method, 'params': {'directory': 'x'}}, delay=False)


def _error_line(method, code, message):
    return 'JSONRPC: sendJSON, Kodi answered %s with error %s (%s); written once per session' % (method, code, message)


def test_an_error_answer_writes_one_always_on_line(rpc):
    """THE SILENCE (E5). Fails on imports.74: only a WARNING, which Kodi drops with debug logging off. Never the
    error's data (it can hold the request's values)."""
    rpc.answers.append(ERROR_ANSWER)
    response = _ask(rpc)
    assert rpc.notices == [_error_line('Files.GetDirectory', -32602, 'Invalid params.')]
    assert not [n for n in rpc.notices if 'private' in n or 'stack' in n]
    assert response['result']['error']['code'] == -32602                      # pin: moved into result, as before
    assert len([m for m, level in rpc.lines if level == xbmc.LOGWARNING and 'sendJSON, failed!' in m]) == 1


def test_each_kind_once_per_session(rpc):
    """One line per (method, Kodi's error code). Fails on imports.74 (no lines)."""
    other_code = {'error': {'code': -32100, 'message': 'Failed to execute method.'}}
    rpc.answers.extend([ERROR_ANSWER, ERROR_ANSWER, other_code, ERROR_ANSWER])
    _ask(rpc)
    _ask(rpc)
    _ask(rpc)
    _ask(rpc, method='Player.GetItem')
    assert rpc.notices == [_error_line('Files.GetDirectory', -32602, 'Invalid params.'),
                           _error_line('Files.GetDirectory', -32100, 'Failed to execute method.'),
                           _error_line('Player.GetItem', -32602, 'Invalid params.')]


@pytest.mark.parametrize('error, shown', [
    ({'code': 1, 'message': 'x' * 80}, (1, 'x' * 60)),
    ({'code': 2, 'message': None}, (2, '')),
    ({'code': 3, 'message': {'nested': 'value'}}, (3, '')),
    ({'message': 'no code'}, (None, 'no code')),
    ({'code': [4], 'message': 'odd code'}, ([4], 'odd code')),
], ids=['long', 'none', 'not-text', 'no-code', 'list-code'])
def test_the_line_takes_only_what_it_can(rpc, error, shown):
    """The message cut at 60 characters, text only; an odd code still makes one line. Fails on imports.74."""
    rpc.answers.append({'error': error})
    _ask(rpc)
    assert rpc.notices == [_error_line('Files.GetDirectory', *shown)]


def test_the_kind_is_the_method_and_the_code_not_the_message(rpc):
    """A kind is the method and Kodi's error code (the plan): the same code with another message writes no new line;
    the same message with another code writes one (the 2026-12-05 review of the tests: keying on the message
    passed the suite)."""
    rpc.answers.extend([{'error': {'code': -32602, 'message': 'Invalid params.'}},
                        {'error': {'code': -32602, 'message': 'Invalid params: directory'}},
                        {'error': {'code': -32100, 'message': 'Invalid params.'}}])
    for _ in range(3): _ask(rpc)
    assert rpc.notices == [_error_line('Files.GetDirectory', -32602, 'Invalid params.'),
                           _error_line('Files.GetDirectory', -32100, 'Invalid params.')]


def test_no_line_for_an_answer_without_error(rpc):
    """Behaviour pin (passes on imports.74 too)."""
    rpc.answers.append({'result': {'files': []}})
    _ask(rpc)
    assert rpc.notices == [] and [m for m, level in rpc.lines if level >= xbmc.LOGWARNING] == []


def _threads(target, count=8, cap=30.0):
    barrier = threading.Barrier(count, timeout=cap)
    errors = []

    def body():
        try:
            barrier.wait()
            target()
        except Exception as e:                                                # noqa: BLE001 -- reported below
            errors.append(e)
    threads = [threading.Thread(target=body, daemon=True) for _ in range(count)]
    for t in threads: t.start()
    for t in threads: t.join(cap)
    assert not [t for t in threads if t.is_alive()] and errors == []


def test_eight_threads_and_a_hundred_errors_each_write_one_line(rpc):
    """JSONRPC objects answer on many threads (the service queue, the web server, the player). 800 error
    answers of one kind give one line. Fails on imports.74 (none)."""
    rpc.always = ERROR_ANSWER
    _threads(lambda: [_ask(rpc) for _ in range(100)])
    assert len(rpc.sent) == 800
    assert rpc.notices == [_error_line('Files.GetDirectory', -32602, 'Invalid params.')]


class _SlowFailures(loopguard_helpers.Failures):
    """loopguard_helpers.Failures.first with a pause between its check and its note: the window in which two
    threads without the lock would both see the kind as new (the steps are Failures.first's own)."""

    def first(self, key):
        if key in self._seen:
            self._seen.move_to_end(key)
            return False
        time.sleep(0.005)
        self._seen[key] = True
        while len(self._seen) > self.max_keys: self._seen.popitem(last=False)
        return True


def test_the_lock_keeps_it_to_one_line_in_a_race(rpc, monkeypatch):
    """The memory is read and noted under a lock: with the window between the two widened, eight threads
    asking at once still write one line. Fails on imports.74 (no line); without the lock, several."""
    monkeypatch.setattr(rpc.mod, '_RPC_ERRORS', _SlowFailures(), raising=False)
    rpc.always = ERROR_ANSWER
    _threads(lambda: [_ask(rpc) for _ in range(5)])
    assert rpc.notices == [_error_line('Files.GetDirectory', -32602, 'Invalid params.')]


# ================================================================ the always-on lines (the A12 census's imports.75 entries)

NEW_LINES = {
    'builder.py': ('Builder', 'noticeFailure', "self.notice('buildChannels, [%s] #%s: nothing built (%s); written once per"
                                               " session' % (citem.get('id'), citem.get('number'), reason))"),
    'jsonrpc.py': ('JSONRPC', '_noticeError', "self.notice('sendJSON, Kodi answered %s with error %s (%s); written once"
                                              " per session' % (method, code, message))"),
    'server.py': ('HTTP', 'run', "self.notice('run, http server started after %d failed attempts' % (failed,))"),
}


@pytest.mark.parametrize('name', sorted(NEW_LINES))
def test_each_new_line_goes_through_its_class_wrapper(name):
    """Every new always-on line is a call of its class's notice wrapper, the wrapper hands the class name and the
    line to logger.notice (imported by name from the logger), and the module has no other notice call. Fails on
    imports.74 (no such line)."""
    text, tree = lib_source(name)
    cls, method, call = NEW_LINES[name]
    classes = {c.name: c for c in tree.body if isinstance(c, ast.ClassDef)}
    calls = [(c.name, m.name, ast.unparse(n)) for c in classes.values() for m in c.body if isinstance(m, ast.FunctionDef)
             for n in ast.walk(m) if isinstance(n, ast.Call) and ast.unparse(n.func).endswith('notice')]
    assert (cls, method, call) in calls and (cls, 'notice', "notice('%s: %s' % (self.__class__.__name__, msg))") in calls
    assert len([n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func).endswith('notice')]) == len(calls)
    assert 'from logger import notice' in [ast.unparse(n) for n in tree.body if isinstance(n, ast.ImportFrom) and n.module == 'logger']
