# -*- coding: utf-8 -*-
"""imports.76, T2 and T6 (the timing half): the library check.

  T2  The library walk (chkLibrary: the lists behind the Channel Manager's Autotune and Predefined choices) ran at
      every start and every Library_Walk_Interval hours (12 on the box), although the box's library changes only
      when Kodi scans it. A new setting, Library_Check_Mode: 'When the library changes' (0, the default) or 'On a
      timer' (1: exactly the walk's old timer; Library_Walk_Interval is shown only then and keeps its value).
      'When the library changes':
        - Kodi's Monitor.onScanFinished / onCleanFinished (video; music only while Skip_Music_Library is off) make
          the check due a minute later (checks_helpers.LIBRARY_SETTLE_S): each event pushes it on, so a run of scans
          gives one walk after the last. The callbacks run on the service's main thread inside its waitForAbort:
          they only write a Window(10000) property (checks_helpers.LIBRARY_DUE_KEY). onNotification still ignores
          Kodi's announcements (OnUpdate comes per item during a scan and on every playcount or resume point).
        - chkQueTimer's Tasks._chkLibraryCheck queues the walk once it is due and no library scan is running.
        - At service start (Tasks.chkLibraryStart, queued by _host before chkQueTimer's first pass): no walk, the
          has.<type> flags published from library.json (Library.publishLibrary); the check is due at once when
          library.json holds nothing, and in a minute when a scan is running or Kodi updates its library at start.
        - Rebuild Library (utilities._runLibrary) makes it due at once (and still clears the timer, for timer mode).
  T6  library.py: a library type whose list came back empty queued the walk again with the bare type name, so the
      walk went over its letters and failed at the first (KeyError 'P', the queue's '_start, failed!'). Now [type].

The loop tests run the service's REAL main loop on a rig clock (test_imports76_guide_check.loop over
test_imports71_discovery_saves.LoopRig: the REAL Service._start, the queue, Tasks.chkQueTimer, _chkEpochTimer and,
where the code has them, _chkLibraryCheck, _libraryScanning, _host and chkLibraryStart; kodi.Properties on
Kodi-faithful windows; the add-on's settings as Kodi keeps them), with Kodi's library events delivered inside the
main loop's waits to the REAL Monitor callbacks (compiled from services.py; where the code has none, Kodi's base
class does nothing, as here). The walk records its runs and ends by queuing chkChannels, as the real one. Each test
named "fails on imports.75" fails against 57c970c6's code for the reason given; the others pin behaviour that holds
on both.
"""
import contextlib
import os
import types
import xml.etree.ElementTree as ET

import pytest
import xbmc

import constants
import restart_helpers
import settings_schema
from kodi_faithful import ADDON_ID, ADDON_LIB, FaithfulWindows, compile_method, install_windows, lib_strings, method_node
from test_imports71_discovery_saves import T0
from test_imports76_guide_check import TURN, _lib_module, guide_env, loop, runs

SETTINGS_XML = os.path.join(os.path.dirname(ADDON_LIB), 'settings.xml')
DUE_PROP     = '%s.libraryCheck.due' % (ADDON_ID,)
HOUR         = 3600
SETTLE       = 60


class World(object):
    """The main loop (loop()) for `hours` with the library check's start and events. `user`: the user's settings;
    `listed`: library.json holds a list (else nothing); `kodi`: Kodi's settings as Settings.GetSettingValue answers
    them (`asked`: the keys asked); `scans`: the library scans running, (kind, from, to) in rig seconds;
    `unreadable`: an exception Library raises (library.json unreadable). scan()/clean()/notify() deliver Kodi's
    callbacks inside the main loop's waits; rebuild() runs Rebuild Library (utilities._runLibrary). Music is skipped
    unless `user` says otherwise (the box's Skip_Music_Library)."""

    def __init__(self, monkeypatch, user=None, hours=3.0, listed=True, kodi=None):
        self.env = guide_env(monkeypatch, dict({'Skip_Music_Library': 'true'}, **(user or {})))   # the box's skip
        self.scans, self.lines, self.kodi, self.asked, self.unreadable = [], [], dict(kodi or {}), [], None
        self.rig = loop(self.env, hours=hours, scanning=self._scanning)
        rig, tasks, env = self.rig, self.rig.service.tasks, self.env
        clock = types.SimpleNamespace(time=lambda: rig.t)
        helpers = _lib_module('checks_helpers')

        def recorder(name):
            def task(*args, **kwargs):
                rig.ran.append((name, rig.t - T0))
            task.__name__ = name
            return task
        tasks.chkDirs, tasks.chkBackup = recorder('chkDirs'), recorder('chkBackup')
        # the tasks' log lines above debug level (INFO, WARNING, ...), (message, level) each
        self.task_lines = []
        tasks.log = lambda msg, level=xbmc.LOGDEBUG: None if level == xbmc.LOGDEBUG else self.task_lines.append((msg, level))
        # library.json as Library reads it, with the REAL hasLibrary / publishLibrary over it
        self.library = types.SimpleNamespace(libraryDATA={'library': {'TV Shows': [{'name': 'Show'}]} if listed else
                                                          {'TV Shows': []}},
                                             log=lambda *a, **k: None)
        for name in ('hasLibrary', 'publishLibrary'):
            if method_node('library.py', 'Library', name) is not None:
                setattr(self.library, name, types.MethodType(
                    compile_method('library.py', 'Library', name, PROPERTIES=env.properties), self.library))
        self.made = []
        tasks.jsonRPC = types.SimpleNamespace(getSettingValue=self._kodi_setting)
        g = dict(AUTOTUNE_TYPES=constants.AUTOTUNE_TYPES, Library=self._library, PROPERTIES=env.properties,
                 SETTINGS=env.settings, checks_helpers=helpers, time=clock, xbmc=xbmc)
        for name in ('_host', 'chkLibraryStart'):
            if method_node('tasks.py', 'Tasks', name) is not None:          # imports.75 has no chkLibraryStart
                setattr(tasks, name, types.MethodType(compile_method('tasks.py', 'Tasks', name, **g), tasks))
        # services.Monitor's library callbacks, with Kodi's base class (no-op) where the code has none
        self.monitor = types.SimpleNamespace(log=lambda msg, level=xbmc.LOGDEBUG: self.lines.append((msg, level)),
                                             player=None)
        mg = dict(checks_helpers=helpers, SETTINGS=env.settings, PROPERTIES=env.properties, time=clock, xbmc=xbmc,
                  restart_helpers=restart_helpers)
        for name in ('onScanFinished', 'onCleanFinished', '_onLibraryChanged', 'onNotification'):
            if method_node('services.py', 'Monitor', name) is not None:
                setattr(self.monitor, name, types.MethodType(compile_method('services.py', 'Monitor', name, **mg),
                                                             self.monitor))
        self.rebuild_library = compile_method('utilities.py', 'Utilities', '_runLibrary', PROPERTIES=env.properties,
                                              checks_helpers=helpers, time=clock, LANGUAGE=lambda n: 'x',
                                              DIALOG=types.SimpleNamespace(notificationDialog=lambda *a, **k: None))

    def _kodi_setting(self, key, default='', cache=False):
        self.asked.append(key)
        return self.kodi.get(key, default)

    def _library(self, service=None, **kwargs):
        self.made.append(kwargs)
        if self.unreadable is not None: raise self.unreadable
        return self.library

    def _scanning(self, key):
        kind = {'IsScanningVideo': 'video', 'IsScanningMusic': 'music'}.get(key)
        now = self.rig.t - T0
        return any(k == kind and start <= now < end for k, start, end in self.scans)

    def _callback(self, name, *args):
        handler = getattr(self.monitor, name, None)
        if handler is not None: handler(*args)                   # xbmc.Monitor's own callbacks do nothing

    def scan(self, start, end, library='video'):
        """A library scan from `start` to `end`; Kodi calls onScanFinished(library) at its end."""
        self.scans.append((library, start, end))
        self.rig.at(end, lambda: self._callback('onScanFinished', library))

    def clean(self, at, library='video'):
        self.rig.at(at, lambda: self._callback('onCleanFinished', library))

    def notify(self, at, method):
        self.rig.at(at, lambda: self._callback('onNotification', 'xbmc', method, '{"item":{"id":1,"type":"episode"}}'))

    def rebuild(self, at):
        self.rig.at(at, self.rebuild_library)

    def run(self):
        assert self.rig.run() is False
        assert self.rig.violations == []
        return runs(self.rig, 'chkLibrary')


def _between(walk, low, high):
    return low <= walk <= high


# ================================================================ when the library changes (the default)

def test_no_walk_at_start_or_on_a_timer(monkeypatch):
    """THE DEFAULT, a day long. library.json holds the list and nothing changes the library: no walk at all (the
    has.<type> flags come from library.json); the guide check still runs every hour. Fails on imports.75: the walk ran
    at the start and again 12 hours later."""
    world = World(monkeypatch, hours=24.0)
    assert world.run() == []
    assert len(runs(world.rig, 'chkChannels')) == 24
    assert world.env.windows.get('%s.has.TV Shows' % (ADDON_ID,)) == 'True'
    assert world.made == [{}] and world.asked == ['videolibrary.updateonstartup']


def test_a_run_of_scans_gives_one_walk_a_minute_after_the_last(monkeypatch):
    """Three library scans end 20 s apart (Kodi's 'Update library', then two more): one walk, a minute after the last
    end (at the next turn of chkQueTimer). Fails on imports.75: Kodi's scans changed nothing (the walk waited for its
    12-hour timer; here it ran only at the start)."""
    world = World(monkeypatch)
    for end in (1000, 1020, 1040):
        world.scan(end - 300, end)
    walks = world.run()
    assert len(walks) == 1 and _between(walks[0], 1040 + SETTLE, 1040 + SETTLE + TURN), walks
    assert world.env.windows.get(DUE_PROP) == ''


@pytest.mark.parametrize('library, skip, walked', [('video', 'true', True), ('music', 'true', False),
                                                   ('music', 'false', True)],
                         ids=['video', 'music-skipped', 'music-not-skipped'])
def test_a_clean_gives_one_walk(monkeypatch, library, skip, walked):
    """Kodi cleaned a library (a clean sends no scan event): one walk a minute later, for the video library, and for
    the music library only while Skip_Music_Library is off (fix stage: the music cases were untested). Fails on
    imports.75 (each case): no walk for a clean, and one at the start (its timer)."""
    world = World(monkeypatch, user={'Skip_Music_Library': skip})
    world.clean(2000, library=library)
    walks = world.run()
    if walked: assert len(walks) == 1 and _between(walks[0], 2000 + SETTLE, 2000 + SETTLE + TURN), walks
    else: assert walks == []


@pytest.mark.parametrize('skip, walked', [('true', False), ('false', True)])
def test_a_music_scan_counts_only_while_music_is_not_skipped(monkeypatch, skip, walked):
    """A scan of the music library: no walk while Skip_Music_Library is on (the box's setting; the walk skips music
    then), one walk while it is off. Fails on imports.75 (each case): the walk ran at the start, and a music scan made
    no walk."""
    world = World(monkeypatch, user={'Skip_Music_Library': skip})
    world.scan(700, 1000, library='music')
    walks = world.run()
    if walked: assert len(walks) == 1 and _between(walks[0], 1000 + SETTLE, 1000 + SETTLE + TURN), walks
    else: assert walks == []


def test_kodis_update_announcements_are_ignored(monkeypatch):
    """OnUpdate comes per item during a scan and on every playcount or resume point saved: no walk for it
    (onNotification is unchanged). Fails on imports.75: the walk ran at the start (its timer)."""
    world = World(monkeypatch)
    for at in (500, 1500, 2500):
        world.notify(at, 'VideoLibrary.OnUpdate')
    assert world.run() == [] and world.env.windows.get(DUE_PROP) == ''


def test_the_walk_waits_while_a_scan_runs(monkeypatch):
    """THE SCAN GATE. Rebuild Library at +1000 while a scan runs from +900 to +1500: the walk does not run during the
    scan; the scan's end pushes it a minute on, and it runs once, then. Fails on imports.75: the walk ran at the start
    and at +1000, in the middle of the scan (and the scan's end changed nothing)."""
    world = World(monkeypatch)
    world.scan(900, 1500)
    world.rebuild(1000)
    walks = world.run()
    assert len(walks) == 1 and _between(walks[0], 1500 + SETTLE, 1500 + SETTLE + TURN), walks



def test_the_walk_waits_while_a_music_scan_runs(monkeypatch):
    """THE SCAN GATE, music: with music not skipped, Rebuild Library at +1000 while a music library scan runs from
    +900 to +1500: no walk during the scan (Library.IsScanningMusic); the scan's end pushes it a minute on, and it
    runs once, then. Fails on imports.75: the walk ran at the start and at +1000, in the middle of the scan."""
    world = World(monkeypatch, user={'Skip_Music_Library': 'false'})
    world.scan(900, 1500, library='music')
    world.rebuild(1000)
    walks = world.run()
    assert len(walks) == 1 and _between(walks[0], 1500 + SETTLE, 1500 + SETTLE + TURN), walks

def test_rebuild_library_walks_at_the_next_turn(monkeypatch):
    """Rebuild Library in the default mode: the walk at chkQueTimer's next turn. Fails on imports.75: it walked at the
    start too (its timer), and Rebuild Library worked only by clearing that timer."""
    world = World(monkeypatch)
    world.rebuild(1000)
    walks = world.run()
    assert len(walks) == 1 and _between(walks[0], 1000, 1000 + TURN), walks


# ================================================================ the start rule

def test_an_empty_library_list_walks_before_the_first_guide_check(monkeypatch):
    """Behaviour pin (imports.75 walked at every start, with the same order): library.json holds nothing (a new
    install), so the check is due at once and the walk runs at chkQueTimer's first pass, before the guide check's
    chkChannels (priority 2 before 3), which then runs once: the walk's own chkChannels at its end is the same job
    (the queue keeps one)."""
    world = World(monkeypatch, listed=False, hours=0.5)
    walks = world.run()
    order = [task for task, _t in world.rig.ran if task in ('chkLibrary', 'chkChannels')]
    assert len(walks) == 1 and walks[0] < 2 * 5 + 20 + TURN
    assert order == ['chkLibrary', 'chkChannels']
    assert world.env.windows.get('%s.has.TV Shows' % (ADDON_ID,)) in ('', 'False')


@pytest.mark.parametrize('kodi, scans', [({'videolibrary.updateonstartup': True}, []),
                                         ({}, [('video', -60, 30)])],
                         ids=['kodi-updates-at-start', 'scan-running-at-start'])
def test_a_library_update_at_start_gives_one_walk(monkeypatch, kodi, scans):
    """Kodi updates its library at start (its own start-up scan may have begun before the service listened), or a
    scan is running when the service starts: one walk, a minute after the start, once no scan runs. Fails on
    imports.75: the walk ran at once at the start, before such a scan had found anything."""
    world = World(monkeypatch, kodi=kodi, hours=0.5)
    for kind, start, end in scans:
        world.scans.append((kind, start, end))
    walks = world.run()
    assert len(walks) == 1 and _between(walks[0], SETTLE, SETTLE + TURN), walks


def test_the_start_rule_publishes_the_flags_without_a_walk(monkeypatch):
    """chkLibraryStart: the has.<type> flags of every type the walk covers come from library.json (the first-run
    autotune reads them); with music skipped (the default here), the music types are left alone. Fails on imports.75:
    no start rule (the flags came only from a walk)."""
    world = World(monkeypatch, hours=0.2)
    world.run()
    windows = world.env.windows                                   # music skipped (the box's setting)
    assert windows.get('%s.has.TV Shows' % (ADDON_ID,)) == 'True'
    assert windows.get('%s.has.Movie Genres' % (ADDON_ID,)) == 'False'
    assert windows.get('%s.has.Music Genres' % (ADDON_ID,)) == ''
    assert runs(world.rig, 'chkLibrary') == []


def test_a_library_list_that_cannot_be_read_counts_as_empty(monkeypatch):
    """library.json unreadable (Library raises): the start rule says so in a WARNING (debug logging only) and the
    check is due at once, so the walk writes the list anew. Fails on imports.75: no start rule (its walk at the start
    came from the timer; library.json was never read for it)."""
    world = World(monkeypatch, hours=0.2)
    world.unreadable = ValueError('library.json is not JSON')
    walks = world.run()
    assert len(walks) == 1 and walks[0] < 2 * 5 + 20 + TURN and world.made == [{}]
    assert world.task_lines == [('chkLibraryStart, library.json could not be read (library.json is not JSON): it counts '
                                 'as empty', xbmc.LOGWARNING)]


# ================================================================ 'On a timer': exactly as before

def test_timer_mode_is_the_old_timer_and_ignores_library_events(monkeypatch):
    """Behaviour pin (holds on imports.75, whose only mode this is): 'On a timer' walks at the start and every
    Library_Walk_Interval hours (12); Kodi's scans and cleans add no walk (they are recorded, and ignored); the start
    rule reads nothing (library.json not read, no Kodi setting asked: fix stage, that was unpinned)."""
    world = World(monkeypatch, user={'Library_Check_Mode': '1'}, hours=13.0)
    world.scan(3000, 3600)
    world.clean(4000)
    walks = world.run()
    assert len(walks) == 2 and walks[0] < 2 * 5 + 20 + TURN and _between(walks[1] - walks[0], 12 * HOUR - 1, 12 * HOUR + TURN)
    assert world.made == [] and world.asked == []


def test_timer_mode_marks_nothing_at_start(monkeypatch):
    """Behaviour pin: in 'On a timer' mode the start rule does nothing: library.json is not read, Kodi is not asked,
    no due mark is written (it would stay, and give a walk on a switch back to the default), and the timer walks at
    the start, as before."""
    world = World(monkeypatch, user={'Library_Check_Mode': '1'}, listed=False, hours=0.2)
    walks = world.run()
    assert len(walks) == 1 and world.made == [] and world.asked == [] and world.env.windows.get(DUE_PROP) == ''


def test_timer_mode_rebuild_library_walks_at_once(monkeypatch):
    """Behaviour pin: in 'On a timer' mode Rebuild Library clears the timer: a walk at the next turn (as before)."""
    world = World(monkeypatch, user={'Library_Check_Mode': '1'}, hours=1.0)
    world.rebuild(1000)
    walks = world.run()
    assert len(walks) == 2 and _between(walks[1], 1000, 1000 + TURN), walks


# ================================================================ the first-run autotune waits for a pending walk

def _no_channels(monkeypatch, user, due):
    """The REAL Tasks.chkChannels with no channel configured and no autotune done yet, over kodi.Properties on
    Kodi-faithful windows and the add-on's settings as Kodi keeps them (guide_env); `due`: the library check's due
    mark (an epoch) or None. Returns the calls of the autotune offer (_auto) and of setAutotuned."""
    env = guide_env(monkeypatch, user)
    if due is not None: env.properties.setPropTimer('libraryCheck.due', due)
    calls = []
    settings = types.SimpleNamespace(hasAutotuned=lambda: False, getSettingInt=env.settings.getSettingInt,
                                     setAutotuned=lambda state=True: calls.append(('setAutotuned', state)) or state)
    tasks = types.SimpleNamespace(getChannels=lambda: [], log=lambda *a, **k: None, chkChannels='chkChannels',
                                  service=types.SimpleNamespace(_sleep=lambda wait: True, _que=lambda *a, **k: None))
    g = dict(BUILTIN=types.SimpleNamespace(isPlaying=lambda: False), PROPERTIES=env.properties, SETTINGS=settings,
             checks_helpers=_lib_module('checks_helpers'), xbmc=xbmc,
             _auto=lambda: calls.append(('_auto',)) or True)
    compile_method('tasks.py', 'Tasks', 'chkChannels', **g)(tasks)
    return calls


def test_the_first_run_autotune_waits_while_the_library_check_is_due(monkeypatch):
    """A new install (no channel, library.json empty) while Kodi scans at start: the library check is due but held
    until the scan ends, and the guide check's chkChannels comes first. The autotune offer waits for the walk (its own
    chkChannels then makes it): with no library list _auto() answers "nothing to offer", and that was kept for
    Max_Days, so no offer came for three days (fix stage, 2026-12-06 review). Fails on imports.75: chkChannels asked
    _auto() at once (there the walk came first at every start)."""
    assert _no_channels(monkeypatch, {}, 1800000000) == []


@pytest.mark.parametrize('user, due', [({}, None), ({'Library_Check_Mode': '1'}, 1800000000)],
                         ids=['nothing-due', 'timer-mode-with-a-mark'])
def test_the_first_run_autotune_is_offered_otherwise(monkeypatch, user, due):
    """Behaviour pin: no library check due, or 'On a timer' mode (whose walk ignores a due mark that scans left): the
    offer is made as before."""
    assert _no_channels(monkeypatch, user, due) == [('_auto',), ('setAutotuned', True)]


# ================================================================ the callbacks only write a property

class _Props(object):
    def __init__(self):
        self.calls = []

    def setPropTimer(self, key, state=True):
        self.calls.append(('setPropTimer', key, state))
        return state

    def __getattr__(self, name):
        raise AssertionError('the callback used PROPERTIES.%s' % (name,))


def _monitor(settings):
    """services.Monitor's library callbacks over a recording PROPERTIES; its service's queue refuses any job."""
    props, lines = _Props(), []

    def que(*args, **kwargs):
        raise AssertionError('a job was queued')
    mon = types.SimpleNamespace(log=lambda msg, level=xbmc.LOGDEBUG: lines.append((msg, level)),
                                service=types.SimpleNamespace(_que=que))
    g = dict(checks_helpers=_lib_module('checks_helpers'), SETTINGS=settings, PROPERTIES=props,
             time=types.SimpleNamespace(time=lambda: 1800000000.5), xbmc=xbmc)
    for name in ('onScanFinished', 'onCleanFinished', '_onLibraryChanged'):
        setattr(mon, name, types.MethodType(compile_method('services.py', 'Monitor', name, **g), mon))
    return mon, props, lines


@pytest.mark.parametrize('callback', ['onScanFinished', 'onCleanFinished'])
def test_a_callback_only_marks_the_check_due(callback):
    """On the main thread inside Kodi's wait: one property written (the due time, a whole epoch a minute on), one
    DEBUG line, nothing queued. Fails on imports.75: no such callback."""
    mon, props, lines = _monitor(types.SimpleNamespace(getSettingBool=lambda key: True))
    getattr(mon, callback)('video')
    assert props.calls == [('setPropTimer', 'libraryCheck.due', 1800000060)]
    assert [level for _m, level in lines] == [xbmc.LOGDEBUG]


def test_a_failing_callback_writes_a_warning_and_raises_nothing():
    """A failure inside the callback (a settings read that raises) must not reach Kodi's callback loop: one WARNING
    (debug logging only: no new always-on line), nothing written. Fails on imports.75: no such callback."""
    def broken(key):
        raise TypeError('Invalid setting type')
    mon, props, lines = _monitor(types.SimpleNamespace(getSettingBool=broken))
    mon.onScanFinished('video')
    assert props.calls == [] and [level for _m, level in lines] == [xbmc.LOGWARNING]


# ================================================================ Rebuild Library

@pytest.mark.parametrize('mode', ['when-the-library-changes', 'on-a-timer'])
def test_rebuild_library_marks_the_check_due_and_clears_the_timer(monkeypatch, mode):
    """utilities._runLibrary writes both, whatever the mode: the timer cleared ('On a timer') and the check due now
    ('When the library changes'). Fails on imports.75: only the timer was cleared."""
    import xbmcgui
    import kodi
    windows = FaithfulWindows()
    install_windows(monkeypatch, windows, xbmcgui)
    props = kodi.Properties()
    props.setEXTProperty('chkLibrary', 1800043200)
    run = compile_method('utilities.py', 'Utilities', '_runLibrary', PROPERTIES=props,
                         checks_helpers=_lib_module('checks_helpers'),
                         time=types.SimpleNamespace(time=lambda: 1800000000.7), LANGUAGE=lambda n: 'x',
                         DIALOG=types.SimpleNamespace(notificationDialog=lambda *a, **k: None))
    run()
    assert windows.get('chkLibrary') == '' and windows.get(DUE_PROP) == '1800000000'


# ================================================================ the helpers

def test_the_mode_reads_as_the_default_unless_it_is_the_timer():
    """library_on_timer: only 1 is 'On a timer'; a failed read (None), 0, True or anything else is the default.
    Fails on imports.75: no checks_helpers."""
    import checks_helpers
    assert checks_helpers.library_on_timer(1) is True
    assert [checks_helpers.library_on_timer(v) for v in (0, None, True, 2, '1', -1)] == [False] * 6
    assert (checks_helpers.LIBRARY_ON_CHANGE, checks_helpers.LIBRARY_ON_TIMER, checks_helpers.LIBRARY_SETTLE_S) == (0, 1, 60)


@pytest.mark.parametrize('library, skip, counts', [('video', True, True), ('video', False, True), ('VIDEO', None, True),
                                                   ('music', True, False), ('music', False, True), ('music', None, True),
                                                   ('', False, False), (None, False, False), ('pictures', False, False)])
def test_which_events_count(library, skip, counts):
    """library_event_counts: video always; music only while Skip_Music_Library is off (a failed read, None, counts as
    off, as in chkLibrary); anything else never. Fails on imports.75: no checks_helpers."""
    import checks_helpers
    assert checks_helpers.library_event_counts(library, skip) is counts


class _Store(object):
    """PROPERTIES' prop timers as kodi.Properties keeps them: text in, literal_eval out, '' read as False."""

    def __init__(self, value=None):
        self.value, self.cleared = value, 0

    def setPropTimer(self, key, state=True):
        assert key == 'libraryCheck.due'
        self.value = state

    def getPropTimer(self, key, state=True, default=False):
        assert key == 'libraryCheck.due'
        return default if self.value is None else self.value

    def clrPropTimer(self, key):
        self.value, self.cleared = None, self.cleared + 1


@pytest.mark.parametrize('stored, now, scanning, taken', [
    (None, 100, False, False),           # nothing due
    (False, 100, False, False),          # an empty property reads False: not "due at epoch 0"
    (True, 100, False, False),           # a bool is not an epoch
    ('soon', 100, False, False),         # nor text
    (160, 100, False, False),            # not yet
    (100, 100, False, True),             # due now
    (40, 100, False, True),              # past due
    (40, 100, True, False),              # a scan runs: it waits, the mark stays
])
def test_the_due_mark_is_taken_once(stored, now, scanning, taken):
    """take_library_due: True once, and the mark cleared, when a number is stored, now has reached it and no scan
    runs (asked only then). Fails on imports.75: no checks_helpers."""
    import checks_helpers
    store, asked = _Store(stored), []

    def scan():
        asked.append(1)
        return scanning
    assert checks_helpers.take_library_due(store, now, scan) is taken
    assert store.cleared == (1 if taken else 0)
    assert asked == ([1] if isinstance(stored, int) and not isinstance(stored, bool) and now >= stored else [])
    if taken: assert checks_helpers.take_library_due(store, now, scan) is False


def test_each_mark_replaces_the_last():
    """mark_library_due stores a whole epoch; a later event pushes the walk on (the debounce)."""
    import checks_helpers
    store = _Store()
    assert checks_helpers.mark_library_due(store, 1000.9) == 1000 and store.value == 1000
    checks_helpers.mark_library_due(store, 1060)
    assert checks_helpers.library_due_at(store) == 1060


def test_the_walk_types_follow_the_music_setting():
    """library_walk_types: the music types are left out while Skip_Music_Library is on (chkLibrary's own rule, which
    imports.76 leaves as it is)."""
    import checks_helpers
    types_ = list(constants.AUTOTUNE_TYPES)
    assert checks_helpers.library_walk_types(types_, False) == types_
    assert checks_helpers.library_walk_types(types_, True) == [t for t in types_ if t not in ('Music Genres', 'Mixed Music')]
    assert set(checks_helpers.LIBRARY_MUSIC_TYPES) <= set(types_)


# ================================================================ the settings

def test_the_mode_is_a_spinner_and_the_interval_shows_only_on_a_timer():
    """settings.xml (Expert Options, level 3): Library_Check_Mode, an integer spinner, 0 'When the library changes'
    (default) / 1 'On a timer'; Library_Walk_Interval right after it, its child, shown only when the mode is 1, its
    id, type, default (12) and range (1-72) unchanged; the dashboard's settings page reads the same. Fails on
    imports.75: no such setting; the interval always shown."""
    group = [g for g in ET.parse(SETTINGS_XML).iter('group') if g.get('label') == '30111'][0]  # noqa: S314 -- the add-on's own
    ids = [n.get('id') for n in group.iter('setting')]
    assert ids[-3:] == ['Guide_Check_Interval', 'Library_Check_Mode', 'Library_Walk_Interval']
    mode = [n for n in group.iter('setting') if n.get('id') == 'Library_Check_Mode'][0]
    assert (mode.get('type'), mode.get('label'), mode.get('help'), mode.find('level').text, mode.find('default').text) == \
        ('integer', '30913', '33961', '3', '0')
    assert [(o.get('label'), o.text) for o in mode.iter('option')] == [('30914', '0'), ('30915', '1')]
    assert (mode.find('control').get('type'), mode.find('control').get('format')) == ('spinner', 'string')
    walk = [n for n in group.iter('setting') if n.get('id') == 'Library_Walk_Interval'][0]
    assert (walk.get('type'), walk.get('parent'), walk.find('default').text) == ('integer', 'Library_Check_Mode', '12')
    assert [walk.find('constraints/' + k).text for k in ('minimum', 'step', 'maximum')] == ['1', '1', '72']
    conditions = [(d.get('type'), c.get('operator'), c.get('setting'), c.text)
                  for d in walk.iter('dependency') for c in d.iter('condition')]
    assert conditions == [('visible', 'is', 'Library_Check_Mode', '1')]
    schema = settings_schema.parse_settings(SETTINGS_XML)
    found = {s['id']: s for c in schema['categories'] for g in c['groups'] for s in g['settings']}
    assert found['Library_Walk_Interval']['dependencies'] == [
        {'kind': 'visible', 'tree': {'kind': 'setting', 'operator': 'is', 'setting': 'Library_Check_Mode', 'value': '1'}}]
    assert found['Library_Check_Mode']['label'] == 'Library check'
    assert found['Guide_Check_Interval']['label'] == 'Guide check (hours)'


def test_the_strings_say_it_in_plain_words():
    """The new labels and help texts, and the two rewritten ones: the interval's help names timer mode; the walk
    indicator's no longer says the walk follows a Kodi restart. Fails on imports.75: none of them."""
    strings = lib_strings()
    assert (strings[30913], strings[30914], strings[30915]) == ('Library check', 'When the library changes', 'On a timer')
    assert strings[33961].startswith('When the add-on refreshes its list of your library')
    assert "'When the library changes': after Kodi finishes updating or cleaning the library" in strings[33961]
    assert strings[33902] == "How often the library check runs in 'On a timer' mode, in hours. Default 12."
    assert 'after a Kodi restart' not in strings[33923] and 'The walk takes 1-10 minutes;' in strings[33923]
    for number in (30912, 30913, 30914, 30915, 33960, 33961):
        assert '://' not in strings[number] and len(strings[number]) < 500


# ================================================================ T6: a retried type is walked as a type

def test_an_empty_type_is_walked_again_as_a_type():
    """Library.updateLibrary: a type whose list came back empty (None) queues the walk again for that type, in a list
    as chkLibrary walks `types`. Fails on imports.75: the bare name, whose letters the walk then went over ('P', 'l',
    ...), failing at the first (KeyError, the queue's '_start, failed!')."""
    queued = []

    def getPlaylists():
        return None
    me = types.SimpleNamespace(log=lambda *a, **k: None, AUTOTUNE={'Playlists': {'func': getPlaylists}},
                               jsonRPC=types.SimpleNamespace(cache=types.SimpleNamespace(get=lambda key: None)),
                               service=types.SimpleNamespace(_que=lambda func, priority, *args: queued.append(
                                   (func, priority, args)), tasks=types.SimpleNamespace(chkLibrary='chkLibrary')),
                               setLibrary=lambda type, items: True, pCount=0, pMSG='', pHeader='', pDialog=None)

    class _Running(object):
        def isRunning(self, key):
            return False

        @contextlib.contextmanager
        def chkRunning(self, key):
            yield True

    @contextlib.contextmanager
    def progress(*args, **kwargs):
        yield None
    update = compile_method('library.py', 'Library', 'updateLibrary', PROPERTIES=_Running(), LANGUAGE=lambda n: 'x',
                            ADDON_NAME='PseudoTV', DIALOG=types.SimpleNamespace(_progressDialog=progress))
    update(me, ['Playlists'], True)
    assert queued == [('chkLibrary', 2, (['Playlists'], True))]
    walked = queued[0][2][0]
    assert [t for t in walked] == ['Playlists'] and all(t in constants.AUTOTUNE_TYPES for t in walked)
