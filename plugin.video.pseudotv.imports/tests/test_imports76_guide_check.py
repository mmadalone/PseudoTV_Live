# -*- coding: utf-8 -*-
"""imports.76, T1 (the timing half): the guide check.

  T1  The channels' guides were topped up only at the end of the library walk (chkLibrary queues chkChannels), and
      the walk ran every Library_Walk_Interval hours (12 on the box) and at each start. On 2026-12-06 the top-up
      right after the reboot built nothing (a dialog was open on the TV) and nothing tried again for 12 hours: one
      channel's guide ran out at 10:42. Now chkQueTimer registers the guide check ('chkGuides', host only): the same
      chkChannels when Kodi starts, then every Guide_Check_Interval hours (a new setting, 1-6, default 1;
      checks_helpers.guide_check_seconds clamps it). Its line comes after chkChanged's, so a dashboard edit's build is
      queued first. chkChannels guards against duplicate builds, in this order: no pass while a build runs (the
      'Builder.buildChannels' flag: only a Channel Manager preview, in its own interpreter, can hold it while this
      job runs); then the channels that already have a build waiting in the queue are left out
      (CustomQueue.waiting, a read-only snapshot; checks_helpers.queued_build_ids), BEFORE the filter, whose
      playlist check saves each playlist's new fingerprint as it reads it; then the filter; then one batched job.
      A change of Guide_Check_Interval clears the timer (chkSettingsChange; the fix stage put the setting in the
      service's settings snapshot, kodi.Settings.getCurrentSettings, without which the change was never seen), so the
      new interval applies at once.

The loop tests run the service's REAL main loop on a rig clock (test_imports71_discovery_saves.LoopRig: the REAL
Service._start and the queue, CustomQueue, with the REAL Tasks.chkQueTimer, _chkEpochTimer and, where the code has
it, _chkLibraryCheck, over kodi.Properties on Kodi-faithful windows and the add-on's settings as Kodi keeps them);
chkChannels and the library walk record their runs, and the walk queues chkChannels at its end as the real one
does. The guard tests run the REAL Tasks.chkChannels, _filterChannelsNeedingBuild, chkChanged and buildChannels
(compiled from tasks.py, which can't be imported under the stubs) over the REAL CustomQueue and Service._que, with
stand-ins for the guide files and the playlist fingerprints. Each test named "fails on imports.75" fails against
57c970c6's code for the reason given; the others pin behaviour that holds on both.
"""
import ast
import copy
import datetime
import importlib
import os
import types
import xml.etree.ElementTree as ET

import pytest
import xbmc

import clock_helpers
from filter_helpers import RENDER_KEYS, _renderStateDrift
from kodi_faithful import (ADDON_LIB, FaithfulWindows, compile_method, install_windows, lib_constant, lib_source,
                           lib_strings, method_node)
from test_imports71_discovery_saves import CHID, T0, LoopRig
from test_imports71_settings_reads import USER, make_env

SERVICE_INTERVAL = lib_constant('constants.py', 'SERVICE_INTERVAL')
SETTINGS_XML     = os.path.join(os.path.dirname(ADDON_LIB), 'settings.xml')
HOUR             = 3600
# a turn of chkQueTimer (its own 15 s timer, then the main loop's pass and the queue's turn)
TURN             = 15 + 2 * SERVICE_INTERVAL


def _lib_module(name):
    """resources/lib/<name>.py imported, or None where the code under test has none (imports.75's, in the proof run:
    checks_helpers came with imports.76)."""
    if not os.path.isfile(os.path.join(ADDON_LIB, name + '.py')): return None
    return importlib.import_module(name)


# ================================================================ the main loop: the timer

def guide_env(monkeypatch, user=None):
    """test_imports71_discovery_saves' denv (make_env's settings, Window(10000) as Kodi keeps it, kodi.Properties
    over it) with `user` added to the user's settings file."""
    import xbmcgui
    import kodi
    env = make_env(monkeypatch, user=dict(USER, **(user or {})))
    env.windows = FaithfulWindows()
    install_windows(monkeypatch, env.windows, xbmcgui)
    env.properties = kodi.Properties()
    env.monkeypatch = monkeypatch
    return env


def loop(env, client=False, hours=3.0, scanning=None):
    """LoopRig for `hours` on the rig clock, with chkQueTimer's timers compiled from the code under test: chkChannels
    records its runs, and the library walk records its runs and ends by queuing chkChannels (priority 3), as the real
    one does when it found the library (tasks.py chkLibrary). `scanning(key)`: BUILTIN.getInfoBool's answer for
    'IsScanningVideo' / 'IsScanningMusic' (default: no scan)."""
    rig = LoopRig(env, [{'id': CHID, 'name': 'Cartoons'}], client=client, hours=hours)
    tasks = rig.service.tasks

    def chkChannels(*args, **kwargs):
        rig.ran.append(('chkChannels', rig.t - T0))

    def chkLibrary(*args, **kwargs):
        rig.ran.append(('chkLibrary', rig.t - T0))
        rig.service._que(tasks.chkChannels, 3)
    tasks.chkChannels, tasks.chkLibrary = chkChannels, chkLibrary
    tg = dict(PROPERTIES=env.properties, SETTINGS=env.settings, time=types.SimpleNamespace(time=lambda: rig.t),
              checks_helpers=_lib_module('checks_helpers'),
              BUILTIN=types.SimpleNamespace(getInfoBool=lambda key, param='Library': bool(scanning and scanning(key))))
    for name in ('chkQueTimer', '_chkEpochTimer', '_chkLibraryCheck', '_libraryScanning'):
        if method_node('tasks.py', 'Tasks', name) is not None:              # imports.75 has no _chkLibraryCheck
            setattr(tasks, name, types.MethodType(compile_method('tasks.py', 'Tasks', name, **tg), tasks))
    return rig


def runs(rig, name):
    return [t for task, t in rig.ran if task == name]


def test_the_guide_check_runs_at_start_then_every_hour(monkeypatch):
    """THE TIMER. Three hours of the main loop on the host, the library unchanged: chkChannels runs at the first pass
    of chkQueTimer, then once an hour (each time once chkQueTimer's own turn comes round); the library walk does not
    run at all ('When the library changes', the default). Fails on imports.75: chkChannels ran only at the end of the
    library walk, at start and then every 12 hours (once in these three hours)."""
    rig = loop(guide_env(monkeypatch), hours=3.0)
    assert rig.run() is False
    times = runs(rig, 'chkChannels')
    assert times and times[0] < 2 * SERVICE_INTERVAL + 20 + TURN, times
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert len(times) == 3 and all(HOUR - 1 <= gap <= HOUR + TURN for gap in gaps), times
    assert runs(rig, 'chkLibrary') == [] and rig.violations == []
    assert rig.service.monitor.waits and all(w > 0 for w in rig.service.monitor.waits)


def test_a_top_up_that_built_nothing_is_tried_again_within_the_hour(monkeypatch):
    """THE 2026-12-06 SCENARIO. The first top-up after the start (chkChannels at the first pass) built nothing; the
    next one comes within an hour and one turn of chkQueTimer. Fails on imports.75: the next chkChannels came with the
    next library walk, 12 hours later (none in these two hours)."""
    rig = loop(guide_env(monkeypatch), hours=2.0)
    rig.run()
    times = runs(rig, 'chkChannels')
    assert len(times) >= 2 and times[1] - times[0] <= HOUR + TURN, times


def test_a_client_has_no_guide_check(monkeypatch):
    """Behaviour pin: a multiroom client builds no channels: no guide check and no library walk on its main loop (as
    before)."""
    rig = loop(guide_env(monkeypatch), client=True, hours=2.0)
    rig.run()
    assert runs(rig, 'chkChannels') == [] and runs(rig, 'chkLibrary') == []
    assert len([1 for task, _t in rig.ran if task == '_client']) == 1 and rig.violations == []


def test_the_interval_follows_the_setting(monkeypatch):
    """Guide_Check_Interval 2: the check runs at start, then every 2 hours. Fails on imports.75: no such setting and
    no such timer."""
    rig = loop(guide_env(monkeypatch, {'Guide_Check_Interval': '2'}), hours=4.5)
    rig.run()
    times = runs(rig, 'chkChannels')
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert len(times) == 3 and all(2 * HOUR - 1 <= gap <= 2 * HOUR + TURN for gap in gaps), times


def test_the_timer_registration_comes_after_chkChanged_on_the_host_only():
    """chkQueTimer's own body: the guide check's line comes after the chkChanged prop timer's line (both priority 3:
    a dashboard edit's build is queued first, and the check then leaves that channel alone), inside a host-only
    block of its own, with the clamped setting; the library walk's timer moved into _chkLibraryCheck. Fails on
    imports.75: no 'chkGuides' timer."""
    node = method_node('tasks.py', 'Tasks', 'chkQueTimer')
    body = [ast.unparse(s) for s in node.body]
    changed = body.index("self._chkPropTimer('chkChanged', self.chkChanged, 3)")
    guide = ("if not self.service.isClient:\n    self._chkEpochTimer('chkGuides', self.chkChannels, "
             "checks_helpers.guide_check_seconds(SETTINGS.getSettingInt('Guide_Check_Interval')), 3)")
    assert body.index(guide) == changed + 1 == len(body) - 1
    host = [s for s in node.body if isinstance(s, ast.If) and ast.unparse(s.test) == 'not self.service.isClient'][0]
    assert 'self._chkLibraryCheck()' in [ast.unparse(s) for s in host.body]
    assert 'chkLibrary' not in ast.unparse(node).replace('_chkLibraryCheck', '')
    assert 'imports.76' in ast.get_source_segment(lib_source('tasks.py')[0], node)



def test_an_edit_due_at_the_same_pass_is_queued_before_the_guide_check(monkeypatch):
    """Behaviour pin (on imports.75 the library walk's chkChannels came after the edit's chkChanged too): a dashboard
    edit (the chkChanged prop timer) due at the same pass of chkQueTimer as the guide check runs first. Both are
    priority 3 and the queue runs them in the order queued, so the edit's build already waits when chkChannels looks
    and the guide check leaves that channel alone (the drift race when a channel is switched back on). The REAL
    _chkPropTimer and CustomQueue; the edit is set before the first pass, which also runs the guide check."""
    env = guide_env(monkeypatch)
    rig = loop(env, hours=0.5)
    tasks = rig.service.tasks
    tasks._chkPropTimer = types.MethodType(compile_method('tasks.py', 'Tasks', '_chkPropTimer',
                                                          PROPERTIES=env.properties, xbmc=xbmc), tasks)
    env.properties.setPropTimer('chkChanged')
    assert rig.run() is False and rig.violations == []
    order = [task for task, _t in rig.ran if task in ('chkChanged', 'chkChannels')]
    assert order[:2] == ['chkChanged', 'chkChannels'], order


def test_a_failed_settings_read_keeps_the_hourly_check(monkeypatch):
    """The settings read fails (kodi.Settings answers None after its ERROR line: Kodi reloading the add-on's
    settings): the guide check still runs at start and then every hour (the default). Fails on imports.75: no guide
    check (chkChannels ran once, with the library walk at start)."""
    env = guide_env(monkeypatch)
    real = env.settings.getSettingInt

    def get_int(key):
        return None if key == 'Guide_Check_Interval' else real(key)
    monkeypatch.setattr(env.settings, 'getSettingInt', get_int)
    rig = loop(env, hours=3.0)
    assert rig.run() is False
    times = runs(rig, 'chkChannels')
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert len(times) == 3 and all(HOUR - 1 <= gap <= HOUR + TURN for gap in gaps), times

# ================================================================ the interval and its limits

@pytest.mark.parametrize('value, hours', [(None, 1), (0, 1), (-3, 1), ('', 1), ('x', 1), (1, 1), (2, 2), ('3', 3),
                                          (6, 6), (7, 6), (99, 6)])
def test_the_interval_is_clamped_to_one_to_six_hours(value, hours):
    """guide_check_seconds: a failed read (None), 0, a negative or a non-number is the default hour; more than the
    maximum is the maximum. Fails on imports.75: no checks_helpers."""
    import checks_helpers
    assert checks_helpers.guide_check_seconds(value) == hours * HOUR


def test_the_numbers_fit_together():
    """The numbers fit together: the slider's maximum is GUIDE_CHECK_MAX_H, derived from the guide's 12-hour fill
    buffer, so two checks fit in it (a failed top-up gets a second try before the guide runs out); and an hour is
    longer than the 15 minutes getDirectory keeps an answer (an empty one too), so each hourly try asks Kodi anew
    (that 15-minute life is pinned as it is). Fails on imports.75: no checks_helpers, no such setting."""
    import checks_helpers
    assert checks_helpers.GUIDE_CHECK_MAX_H == 6 == clock_helpers.GUIDE_FILL_BUFFER_S // 3600 // 2
    assert 2 * checks_helpers.GUIDE_CHECK_MAX_H * HOUR <= clock_helpers.GUIDE_FILL_BUFFER_S
    node = [n for n in ET.parse(SETTINGS_XML).iter('setting') if n.get('id') == 'Guide_Check_Interval'][0]  # noqa: S314 -- the add-on's own
    assert int(node.find('constraints/maximum').text) == checks_helpers.GUIDE_CHECK_MAX_H
    getdir = method_node('jsonrpc.py', 'JSONRPC', 'getDirectory')
    names = [a.arg for a in getdir.args.args][-len(getdir.args.defaults):]
    life = ast.unparse(getdir.args.defaults[names.index('expiration')])
    assert life == 'datetime.timedelta(minutes=15)'
    assert HOUR * min(1, checks_helpers.GUIDE_CHECK_MAX_H) > datetime.timedelta(minutes=15).total_seconds()


def test_the_setting_is_a_slider_of_one_to_six_hours_in_expert_options():
    """settings.xml: Guide_Check_Interval, an integer slider 1-6 (step 1, default 1) at level 3 in Expert Options,
    labelled 30912 with help 33960 (plain words). Fails on imports.75: no such setting."""
    tree = ET.parse(SETTINGS_XML)  # noqa: S314 -- the add-on's own settings.xml
    group = [g for g in tree.iter('group') if g.get('label') == '30111'][0]
    node = [n for n in group.iter('setting') if n.get('id') == 'Guide_Check_Interval'][0]
    assert (node.get('type'), node.get('label'), node.get('help'), node.get('parent')) == ('integer', '30912', '33960', None)
    assert node.find('level').text == '3' and node.find('default').text == '1'
    assert [node.find('constraints/' + k).text for k in ('minimum', 'step', 'maximum')] == ['1', '1', '6']
    control = node.find('control')
    assert (control.get('type'), control.get('format')) == ('slider', 'integer') and node.find('dependencies') is None
    strings = lib_strings()
    assert strings[30912] == 'Guide check (hours)'
    assert strings[33960].startswith("How often your own channels' guides are checked.") and 'At most 6' in strings[33960]


# ================================================================ the duplicate guard

A_ID = 'a' * 32 + '@PseudoTV_Live'
B_ID = 'b' * 32 + '@PseudoTV_Live'
C_ID = 'c' * 32 + '@PseudoTV_Live'


def _channel(cid, number, name):
    return {'id': cid, 'number': number, 'name': name, 'path': ['special://profile/playlists/video/%s.xsp' % (name,)],
            'group': [], 'logo': 'logo.png', 'enabled': True, 'type': 'Custom', 'catchup': '', 'radio': False,
            'favorite': False}


class _GuardProps(object):
    """tasks.PROPERTIES for the guard: the 'Builder.buildChannels' flag (held or not), channels configured, the prop
    timers chkChannels sets."""

    def __init__(self, running=False):
        self.running, self.asked, self.timers = running, [], []

    def isRunning(self, key):
        self.asked.append(key)
        return self.running if key == 'Builder.buildChannels' else False

    def hasChannels(self):
        return True

    def hasEnabledServers(self):
        return True

    def setPropTimer(self, key, state=True):
        self.timers.append(key)


class GuardRig(object):
    """The guide check's chkChannels over the REAL queue. `disk`: channels.json's records; `stops`: each channel's
    guide end (epoch); `edited`: the playlists whose fingerprint changed since last read (Settings.getFileCRC answers
    True once for each, as the real one, which saves the new fingerprint as it reads it); `crc`: every fingerprint
    read; `loads`: each guide copy the filter made; `made`: each Builder made. Builder.buildChannels is a recorder
    (its jobs are only queued here)."""

    def __init__(self, monkeypatch, running=False):
        import cqueue
        monkeypatch.setattr(cqueue.CustomQueue, 'min_heap', [])
        now = clock_helpers.now()
        self.disk = [_channel(A_ID, 1, 'uno'), _channel(B_ID, 2, 'dos'), _channel(C_ID, 3, 'tres')]
        self.stops = {A_ID: now + 10 * 86400, B_ID: now + 10 * 86400, C_ID: now + 10 * 86400}
        self.edited, self.crc, self.loads, self.made, self.lines = set(), [], [], [], []
        self.props = _GuardProps(running)
        # _interrupt answers True only so that _push never starts the queue's own thread: the test reads the heap
        svc = types.SimpleNamespace(isClient=False, _interrupt=lambda: True, _suspend=lambda wait=0: False,
                                    monitor=types.SimpleNamespace(abortRequested=lambda: False))
        self.queue = cqueue.CustomQueue(priority=True, service=svc)
        svc.priorityQUE = self.queue
        svc._que = types.MethodType(compile_method('services.py', 'Service', '_que'), svc)
        rig = self
        tasks = types.SimpleNamespace(service=svc, getChannels=lambda: copy.deepcopy(rig.disk),
                                      log=lambda msg, level=xbmc.LOGDEBUG: rig.lines.append((msg, level)),
                                      chkFillers='chkFillers')
        import constants
        g = dict(BUILTIN=types.SimpleNamespace(isPlaying=lambda: False), PROPERTIES=self.props,
                 SETTINGS=types.SimpleNamespace(getSettingBool=lambda key: key == 'Enable_Changed',
                                                getFileCRC=self._crc, hasAutotuned=lambda: True),
                 Builder=self._builder, _auto=lambda: False, xbmc=xbmc, checks_helpers=_lib_module('checks_helpers'),
                 XMLTVS=self._guide, M3U=self._playlist, clock_helpers=clock_helpers, MAX_GUIDEDAYS=3,
                 _renderStateDrift=_renderStateDrift, KODI_PLAYLISTS=constants.KODI_PLAYLISTS,
                 BASIC_PLAYLISTS=constants.BASIC_PLAYLISTS, XMLTVFLEPATH='pseudotv.xml', M3UFLEPATH='pseudotv.m3u',
                 Channels=None)
        for name in ('chkChannels', '_filterChannelsNeedingBuild', 'chkChanged', 'buildChannels'):
            if method_node('tasks.py', 'Tasks', name) is not None:          # imports.75 has no Tasks.buildChannels
                setattr(tasks, name, types.MethodType(compile_method('tasks.py', 'Tasks', name, **g), tasks))
        self.tasks = tasks

    def stop(self):
        self.queue.executor.shutdown(wait=False)

    # the stand-ins
    def _crc(self, path):
        self.crc.append(path)
        if path in self.edited:
            self.edited.discard(path)
            return True
        return False

    def _guide(self, writable=False, m3u=None, load=True):
        # imports.77 (a deliberate edit): the filter's guide copy is XMLTVS(writable=False, m3u=..., load=False) and
        # is asked scanStopTimes (the light read, loadStopTimes' answer); `loads` still records each copy made.
        self.loads.append('XMLTVS')
        rig = self

        def stops(citems, fallback_epoch=None):
            return [(c['id'], rig.stops[c['id']]) for c in citems]
        return types.SimpleNamespace(loadFailed=False, loadStopTimes=stops, scanStopTimes=stops)

    def _playlist(self):
        stations = [{k: c.get(k) for k in ('id',) + RENDER_KEYS} for c in self.disk]
        return types.SimpleNamespace(loadFailed=False, M3UDATA={'stations': stations})

    def _builder(self, service=None):
        rig = self

        class Builder(object):
            def buildChannels(self, channels, preview=False, silent=None):
                raise AssertionError('a build ran: the guard tests only queue')
        rig.made.append(Builder)
        return Builder()

    # what the queue holds
    def waiting(self):
        """The waiting build jobs: (owner, [channel ids]) each; owner 'Tasks' for a batch, 'Builder' for a single
        edit's job (or imports.75's per-channel jobs)."""
        found = []
        for _p, _c, package in sorted(self.queue.min_heap):
            func, args = package[0], package[1]
            if getattr(func, '__name__', '') != 'buildChannels': continue
            owner = 'Builder' if type(getattr(func, '__self__', None)).__name__ == 'Builder' else 'Tasks'
            found.append((owner, [c['id'] for c in args[0]]))
        return found

    def playlist(self, cid):
        return [c for c in self.disk if c['id'] == cid][0]['path'][0]


@pytest.fixture
def guard(monkeypatch):
    rig = GuardRig(monkeypatch)
    yield rig
    rig.stop()


def test_a_waiting_build_is_not_queued_again(guard):
    """THE GUARD. A dashboard edit flagged B (chkChanged queued its own build: one job, B alone); the top-up before
    queued A's batch (A's playlist was edited) and both wait. Then C's guide runs short and the guide check runs:
    one new batch, C alone; A and B are not queued again. Fails on imports.75: B was queued a second time (its record
    still says changed), so B would have been built twice."""
    guard.edited.add(guard.playlist(A_ID))
    guard.tasks.chkChannels()                                            # the earlier top-up: A's batch
    guard.disk[1]['changed'] = True
    guard.tasks.chkChanged()                                             # the dashboard edit: B's own job
    assert sorted(ids for _owner, ids in guard.waiting()) == [[A_ID], [B_ID]]
    guard.stops[C_ID] = clock_helpers.now()                              # C's guide runs short
    guard.tasks.chkChannels()                                            # the guide check
    queued = [cid for _owner, ids in guard.waiting() for cid in ids]
    assert sorted(queued) == sorted([A_ID, B_ID, C_ID]), guard.waiting()
    assert ('Builder', [B_ID]) in guard.waiting()


def test_a_waiting_channel_is_not_fingerprinted(guard):
    """The waiting channels are left out BEFORE the filter: A's batch waits (its playlist was edited, its new
    fingerprint saved by that pass); the next check reads no fingerprint of A, so nothing is lost if the waiting
    build is the one that rebuilds A. Fails on imports.75: the next pass read A's fingerprint again."""
    guard.edited.add(guard.playlist(A_ID))
    guard.tasks.chkChannels()
    assert guard.playlist(A_ID) in guard.crc and [ids for _o, ids in guard.waiting()] == [[A_ID]]
    del guard.crc[:]
    guard.tasks.chkChannels()
    assert guard.playlist(A_ID) not in guard.crc
    assert sorted(guard.crc) == sorted([guard.playlist(B_ID), guard.playlist(C_ID)])
    assert [ids for _o, ids in guard.waiting()] == [[A_ID]]


def test_every_channel_waiting_means_no_filter_pass(guard):
    """Every channel already has a build waiting: the check stops there (no guide copy loaded, no fingerprint read,
    nothing queued, no autotune). Fails on imports.75: the filter loaded the guide and read the fingerprints."""
    for c in guard.disk: c['changed'] = True
    guard.tasks.chkChanged()
    assert len(guard.waiting()) == 3
    del guard.crc[:]
    guard.tasks.chkChannels()
    assert guard.loads == [] and guard.crc == [] and len(guard.waiting()) == 3 and guard.props.timers == []


def test_a_running_build_means_no_filter_pass(monkeypatch):
    """A Channel Manager preview holds the 'Builder.buildChannels' flag (another interpreter): the check reads no
    guide copy and no fingerprint, queues nothing, and says why in one INFO line (debug logging only); the next
    check looks again. Fails on imports.75: the filter ran (its fingerprint reads saved the playlists' new
    fingerprints while nothing could be built)."""
    rig = GuardRig(monkeypatch, running=True)
    try:
        rig.edited.add(rig.playlist(A_ID))
        rig.stops[C_ID] = clock_helpers.now()
        rig.tasks.chkChannels()
        assert rig.loads == [] and rig.crc == [] and rig.waiting() == []
        assert rig.props.asked == ['Builder.buildChannels']
        assert [m for m, level in rig.lines if level == xbmc.LOGINFO] == [
            'chkChannels, a build is running: nothing queued; the next guide check looks again']
    finally:
        rig.stop()


def test_without_a_waiting_build_the_check_is_as_before(guard):
    """Behaviour pin: nothing waits and no build runs: the filter sees every channel, and the due ones go into one
    job (imports.75: one per channel)."""
    guard.stops[C_ID] = clock_helpers.now()
    guard.tasks.chkChannels()
    assert sorted(guard.crc) == sorted([guard.playlist(A_ID), guard.playlist(B_ID)]) and guard.loads == ['XMLTVS']
    assert [cid for _o, ids in guard.waiting() for cid in ids] == [C_ID]


def test_no_channels_is_as_before(guard):
    """Behaviour pin: with no channel configured the check neither asks about a running build nor reads the queue; it
    goes on as before (the autotune was offered already: a multiroom host's PVR refresh)."""
    guard.disk[:] = []
    guard.tasks.chkChannels()
    assert guard.props.asked == [] and guard.loads == [] and guard.waiting() == []
    assert guard.props.timers == ['chkPVRRefresh']


# ================================================================ the helpers: the queue's snapshot and the ids

def test_the_queue_lists_its_waiting_jobs_without_touching_them(monkeypatch):
    """CustomQueue.waiting: the waiting jobs' packages, a copy (changing it changes nothing in the queue), the heap
    left as it was. Fails on imports.75: no such method."""
    import cqueue
    monkeypatch.setattr(cqueue.CustomQueue, 'min_heap', [])
    svc = types.SimpleNamespace(_interrupt=lambda: True, _suspend=lambda wait=0: False,
                                monitor=types.SimpleNamespace(abortRequested=lambda: False))
    queue = cqueue.CustomQueue(priority=True, service=svc)
    try:
        def one(): return None

        def two(): return None
        queue._push((one, ([1],), {}), 3)
        queue._push((two, (), {'x': 1}), 1)
        heap = list(queue.min_heap)
        found = queue.waiting()
        assert sorted(found, key=lambda p: p[0].__name__) == [(one, ([1],), {}), (two, (), {'x': 1})]
        found.clear()
        assert queue.min_heap == heap and len(queue.waiting()) == 2
    finally:
        queue.executor.shutdown(wait=False)


def test_the_waiting_ids_come_from_build_jobs_only():
    """queued_build_ids: the channel ids of the jobs named buildChannels (a batch's (channels, silent), an edit's
    (channels, preview, silent)), nothing from other jobs, malformed packages or records. Fails on imports.75: no
    checks_helpers."""
    import checks_helpers

    def buildChannels(*args): return None

    def chkChannels(*args): return None
    packages = [(buildChannels, ([{'id': 'a'}, {'id': 'b'}], False), {}),
                (buildChannels, ([{'id': 'c'}], False, True), {}),
                (chkChannels, ([{'id': 'd'}], False), {}),
                (buildChannels, (), {}), (buildChannels, ('not a list',), {}),
                (buildChannels, ([{'name': 'no id'}, 'x', None],), {}), ('junk',), None]
    assert checks_helpers.queued_build_ids(packages) == {'a', 'b', 'c'}
    assert checks_helpers.queued_build_ids([]) == set() and checks_helpers.queued_build_ids(None) == set()
    assert checks_helpers.BUILD_JOB_NAMES == ('buildChannels',)


# ================================================================ a new interval applies at once

def _settings_change(monkeypatch, user, change):
    """The REAL Tasks.chkSettingsChange with the REAL kodi.Settings.getCurrentSettings, over the add-on's settings as
    Kodi keeps them (guide_env: `user` is the user's file; every xbmcaddon.Addon() reads it) and kodi.Properties on
    Kodi-faithful windows. The service takes its snapshot (Service.__init__; Monitor._updateServiceSettings keeps the
    one chkSettingsChange returns), the guide check's timer is set, `change` is saved through Kodi's setSetting, then
    the check runs as after a save. Returns (the timer property afterwards, the queued actions, the new snapshot).
    imports.76 fix stage: the snapshot is the real one. With a stand-in snapshot that held Guide_Check_Interval, the
    first version of this test passed while the real one never held it, so a new interval never cleared the timer
    (2026-12-06 review)."""
    env = guide_env(monkeypatch, user)
    snapshot = env.settings.getCurrentSettings()
    env.properties.setEXTProperty('chkGuides', 1800003600)
    for key, value in change.items(): env.real.setSetting(key, value)
    queued = []
    owner = types.SimpleNamespace(service=types.SimpleNamespace(_que=lambda func, *a, **k: queued.append(func)),
                                  log=lambda *a, **k: None, setUserPath='setUserPath',
                                  jsonRPC=types.SimpleNamespace(toggleShowLog='toggleShowLog'))
    g = dict(SETTINGS=env.settings,
             PROPERTIES=types.SimpleNamespace(getRemoteHost=lambda: 'host', getFriendlyName=lambda: 'box',
                                              clrEXTProperty=env.properties.clrEXTProperty))
    check = compile_method('tasks.py', 'Tasks', 'chkSettingsChange', **g)
    after = check(owner, snapshot)
    assert after == env.settings.getCurrentSettings()
    return env.windows.get('chkGuides'), queued, after


def test_a_new_interval_clears_the_timer(monkeypatch):
    """Guide_Check_Interval 1 -> 3, saved as Kodi saves it: the timer is cleared, so the check runs at chkQueTimer's
    next pass and then every 3 hours. Fails on imports.75: the old interval's next run stayed (up to an hour more).
    Failed on imports.76's first version too: the service's snapshot (kodi.Settings.getCurrentSettings) did not hold
    the setting, so chkSettingsChange never saw the change (up to 6 hours more)."""
    timer, queued, after = _settings_change(monkeypatch, {'Guide_Check_Interval': '1'}, {'Guide_Check_Interval': '3'})
    assert timer == '' and queued == [] and after['Guide_Check_Interval'] == '3'


def test_other_changes_leave_the_timer(monkeypatch):
    """Behaviour pin: the interval unchanged while another setting changes (one the snapshot compares, with its own
    action, and one it doesn't): the timer stays and only that action is queued."""
    timer, queued, after = _settings_change(monkeypatch, {'Guide_Check_Interval': '2', 'Debug_Enable': 'false'},
                                            {'Debug_Enable': 'true', 'RPC_Wait': '90'})
    assert timer == '1800003600' and queued == ['toggleShowLog'] and after['Debug_Enable'] == 'true'


# ================================================================ the code's shape

def test_the_new_module_is_pure_and_python38():
    """checks_helpers.py: standard library and clock_helpers only (no Kodi module, no add-on module with I/O), Python
    3.8 syntax and APIs, no '|' operator (the BITOR rule), and it names its release. Fails on imports.75: no such
    module.

    imports.78 (a deliberate edit): the module also imports collections (standard library) for the quiet-hour record,
    checks_helpers.ImportsCycle (a namedtuple)."""
    from test_imports63_clock import py39_api_leaks
    from test_imports69_importcfg_helpers import bitor_lines
    text, tree = lib_source('checks_helpers.py')
    imported = sorted({a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} |
                      {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)})
    assert imported == ['clock_helpers', 'collections']
    assert py39_api_leaks(text) == [] and bitor_lines(text) == []
    assert 'madteevee (imports fork, imports.76)' in text


CHANGED76 = [('tasks.py', 'Tasks', 'chkQueTimer'), ('tasks.py', 'Tasks', '_chkLibraryCheck'),
             ('tasks.py', 'Tasks', '_libraryScanning'), ('tasks.py', 'Tasks', 'chkLibraryStart'),
             ('tasks.py', 'Tasks', '_host'), ('tasks.py', 'Tasks', 'chkChannels'),
             ('tasks.py', 'Tasks', 'chkSettingsChange'), ('cqueue.py', 'CustomQueue', 'waiting'),
             ('library.py', 'Library', 'publishLibrary'), ('library.py', 'Library', 'updateLibrary'),
             ('services.py', 'Monitor', 'onScanFinished'), ('services.py', 'Monitor', 'onCleanFinished'),
             ('services.py', 'Monitor', '_onLibraryChanged'), ('services.py', 'Service', '_kodiRestart'),
             ('utilities.py', 'Utilities', '_runLibrary'), ('jsonrpc.py', 'JSONRPC', 'requestList'),
             ('builder.py', 'Builder', 'buildVideo'), ('builder.py', 'Builder', 'buildList'),
             ('builder.py', 'Builder', 'buildFiles'), ('builder.py', 'Builder', 'buildChannels'),
             ('builder.py', 'Builder', 'buildFileList'), ('kodi.py', 'Settings', 'getCurrentSettings')]


@pytest.mark.parametrize('filename, cls, name', CHANGED76)
def test_each_changed_spot_names_the_release(filename, cls, name):
    """Every method the timing half adds or changes carries an imports.76 note, and its file parses as Python 3.8.
    Fails on imports.75: none of these notes (and some of the methods)."""
    from test_imports63_clock import py39_api_leaks
    node = method_node(filename, cls, name)
    assert node is not None, '%s.%s' % (cls, name)
    text = lib_source(filename)[0]
    lines = '\n'.join(text.splitlines()[node.lineno - 1:node.end_lineno])
    assert 'imports.76' in lines
    assert py39_api_leaks(text) == []
