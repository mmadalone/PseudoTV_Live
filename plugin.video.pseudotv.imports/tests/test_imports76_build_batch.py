# -*- coding: utf-8 -*-
"""imports.76, M2 and M3 (the guide memory half): no session-long guide copy, and one job per top-up.

  M2  Builder's class-level M3U/XMLTVS copies (loaded when builder.py was imported: the whole guide, about 92 MB on
      the box, held for the whole session and parsed before the Channel Manager, context_create or autotune
      opened) are gone. Every build already made its own; a preview now gets its own too: a read-only playlist
      and an EMPTY read-only guide that reads nothing (XMLTVS load=False). A copy that reads nothing can never be
      writable (ValueError): saving it would replace the guide with only what it added.
  M3  chkChannels queues ONE job for every due channel (Tasks.buildChannels, which makes the Builder when the job
      runs), with or without channels configured. It queued a Builder job per channel: each loaded the guide and
      the playlist, saved both and ran the import sync, so a top-up of 13 channels read the guide 81 times. In one
      batch a pause (Kodi's settings or a dialog open) would have skipped every remaining channel (the queue no
      longer pauses between them), so the channel loop now waits for the pause to end, up to
      BUILD_SUSPEND_WAIT_MAX_SECS, then builds (_waitWhileSuspended); an interrupt, Kodi closing or the limit
      queue the rest again. pErrors start empty for each channel.

The Builder tests run the REAL Builder.buildChannels and _waitWhileSuspended over test_imports75_dashboard_rows'
stand-ins for the guide files, with a kodi_faithful.FaithfulService's monitor (Kodi's waits on a rig clock); the
task tests run the REAL Tasks.chkChannels and Tasks.buildChannels compiled from tasks.py (it can't be imported
under the stubs), and the dedup test the REAL CustomQueue and Service._que. Each test named "fails on imports.75"
fails against 57c970c6's code for the reason given; the others pin behaviour that holds on both.
"""
import ast
import copy
import heapq
import importlib
import os
import types

import pytest
import xbmc
import xbmcvfs

import loopguard_helpers
from kodi_faithful import ADDON_LIB, FaithfulService, compile_method, install_files, lib_source, method_node
from test_imports75_dashboard_rows import (CUSTOM_A, CUSTOM_B, CUSTOM_C, Guide, Playlist, _Dialog, _Props,
                                           _Settings, channel, make_builder)

CHANNELS = [channel(CUSTOM_A, 5, 'Uno'), channel(CUSTOM_B, 6, 'Dos'), channel(CUSTOM_C, 7, 'Tres')]
START    = 1000.0


def _lib_module(name):
    """resources/lib/<name>.py imported, or None where the code under test has none (imports.75's, in the proof
    run: checks_helpers came with imports.76's guide check, whose duplicate guard chkChannels now runs first)."""
    if not os.path.isfile(os.path.join(ADDON_LIB, name + '.py')): return None
    return importlib.import_module(name)


def _shows(citem):
    return [{'file': 'show-%d.mkv' % n, 'label': 'Show %d' % n} for n in range(2)]


class _TaskProps(object):
    """tasks.PROPERTIES for chkChannels: channels configured or not; no build running."""

    def __init__(self, has_channels):
        self.has_channels = has_channels

    def hasChannels(self):
        return self.has_channels

    def isRunning(self, key):
        return False

    def hasEnabledServers(self):
        return False


class Rig(object):
    """One top-up's world. `loads`: each M3U / XMLTVS copy made, (kind, its keywords); `guides` / `playlists`: those
    copies (dashboard_rows' recorders); `syncs`: each import sync run; `queue`: what was queued, (function,
    priority, args); `made`: each Builder made; the clock, Kodi's closing time, the pause and the interrupt the
    build sees; `monitor`: a FaithfulService's (Kodi's waits on this clock)."""

    def __init__(self, monkeypatch, has_channels=True):
        import builder as builder_mod
        import imports as imports_mod
        self.module, self.lines, self.notices = builder_mod, [], []
        self.loads, self.guides, self.playlists, self.syncs, self.queue, self.made = [], [], [], [], [], []
        self.t, self.closing, self.violations = START, None, []
        self.paused_until, self.interrupt_at, self.interrupts = None, None, 0
        self.video = _shows
        monkeypatch.setattr(builder_mod, 'PROPERTIES', _Props())
        monkeypatch.setattr(builder_mod, 'SETTINGS', _Settings())
        monkeypatch.setattr(builder_mod, 'DIALOG', _Dialog())
        monkeypatch.setattr(builder_mod, 'Channels',
                            lambda writable=False: types.SimpleNamespace(getImports=lambda: [{'id': 'imp'}]))
        monkeypatch.setattr(builder_mod, 'log', lambda msg, level=xbmc.LOGDEBUG: self.lines.append((msg, level)))
        monkeypatch.setattr(builder_mod, 'notice', self.notices.append)
        monkeypatch.setattr(builder_mod, '_BUILD_FAILURES', loopguard_helpers.Failures(), raising=False)
        monkeypatch.setattr(builder_mod, 'M3U', self._m3u)
        monkeypatch.setattr(builder_mod, 'XMLTVS', self._xmltvs)
        rig = self

        class _Imports(object):
            def __init__(self, channels=None, m3u=None, xmltv=None, service=None):
                self.copies = (m3u, xmltv)

            def syncAll(self):
                rig.syncs.append(self.copies)
                return {}
        monkeypatch.setattr(imports_mod, 'Imports', _Imports)
        self.kodi = FaithfulService(self._advance, lambda: self.t, lambda: self.closing, lambda: False, self.violations)
        self.monitor = self.kodi.monitor
        self.service = types.SimpleNamespace(_interrupt=self._interrupt, _suspend=self._suspend, _que=self._que,
                                             monitor=self.monitor, tasks=types.SimpleNamespace(chkChannels='chkChannels'),
                                             priorityQUE=types.SimpleNamespace(waiting=lambda: []))
        self.tasks = self._tasks(has_channels)

    # --- the guide files and Kodi
    def _m3u(self, writable=False):
        self.loads.append(('M3U', {'writable': writable}))
        self.playlists.append(Playlist())
        return self.playlists[-1]

    def _xmltvs(self, writable=False, m3u=None, **load):
        self.loads.append(('XMLTVS', dict(writable=writable, m3u=m3u, **load)))
        self.guides.append(Guide())
        return self.guides[-1]

    def _advance(self, seconds):
        self.t += seconds

    def _suspend(self, wait=1.0):
        return self.paused_until is not None and self.t < self.paused_until

    def _interrupt(self):
        self.interrupts += 1
        return self.interrupt_at is not None and self.interrupts >= self.interrupt_at

    def _que(self, func, priority=-1, *args, **kwargs):
        self.queue.append((func, priority, args))

    # --- the Builder and the tasks
    def builder(self, service=None):
        me = make_builder(self.module, video=self.video)
        me.service, me.monitor = self.service, self.monitor
        if hasattr(self.module.Builder, '_waitWhileSuspended'):
            me._waitWhileSuspended = types.MethodType(self.module.Builder._waitWhileSuspended, me)
        me.buildChannels = types.MethodType(self.module.Builder.buildChannels, me)
        self.made.append(me)
        return me

    def _tasks(self, has_channels):
        tasks = types.SimpleNamespace(service=self.service, log=lambda msg, level=xbmc.LOGDEBUG: None,
                                      getChannels=lambda: [dict(c) for c in CHANNELS],
                                      _filterChannelsNeedingBuild=lambda channels: list(channels),
                                      chkFillers='chkFillers')
        task_globals = dict(BUILTIN=types.SimpleNamespace(isPlaying=lambda: False), PROPERTIES=_TaskProps(has_channels),
                            SETTINGS=types.SimpleNamespace(getSettingBool=lambda key: False, hasAutotuned=lambda: True),
                            Builder=self.builder, _auto=lambda: False, xbmc=xbmc,
                            checks_helpers=_lib_module('checks_helpers'))
        if method_node('tasks.py', 'Tasks', 'buildChannels') is not None:      # imports.75 has none
            tasks.buildChannels = types.MethodType(compile_method('tasks.py', 'Tasks', 'buildChannels', **task_globals), tasks)
        tasks.chkChannels = types.MethodType(compile_method('tasks.py', 'Tasks', 'chkChannels', **task_globals), tasks)
        return tasks

    def build(self, channels, preview=False):
        """One REAL Builder.buildChannels pass."""
        me = self.builder()
        return me, self.module.Builder.buildChannels(me, [dict(c) for c in channels], preview=preview, silent=False)

    def run_queue(self):
        """The queued build jobs, run in turn (CustomQueue runs one at a time); anything else stays recorded."""
        for func, _priority, args in list(self.queue):
            if getattr(func, '__name__', '') == 'buildChannels': func(*args)

    def saves(self):
        return sum(c == ('save',) for copy in self.guides + self.playlists for c in copy.calls)

    def built(self):
        return [c[1] for g in self.guides for c in g.calls if c[0] == 'channel']

    def requeued(self):
        return [(func, [c['id'] for c in args[0]], args[1:]) for func, _p, args in self.queue if func == 'chkChannels']


@pytest.fixture
def rig(monkeypatch):
    return Rig(monkeypatch)


# ================================================================ M2: no class-level copy; the preview's own

def test_the_builder_class_holds_no_guide_or_playlist_copy():
    """Fails on imports.75: `m3u = M3U(writable=False)` and `xmltv = XMLTVS(writable=False, m3u=m3u)` in the class
    body, a whole guide parsed at import and held for the session."""
    import builder as builder_mod
    tree = lib_source('builder.py')[1]
    body = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Builder'][0].body
    made = [ast.unparse(node) for statement in body if isinstance(statement, (ast.Assign, ast.AnnAssign))
            for node in ast.walk(statement) if isinstance(node, ast.Call) and ast.unparse(node.func) in ('M3U', 'XMLTVS')]
    assert made == []
    assert builder_mod.Builder.m3u is None and builder_mod.Builder.xmltv is None


def test_a_preview_gets_its_own_read_only_copies_and_saves_nothing(rig):
    """The Channel Manager's preview builds with a read-only playlist and an empty read-only guide that reads
    nothing, and saves neither; no import sync. Fails on imports.75: it used the class-level copies (here: none,
    so the preview built nothing)."""
    me, result = rig.build([channel(CUSTOM_A, 5, 'Uno')], preview=True)
    assert rig.loads == [('M3U', {'writable': False}),
                         ('XMLTVS', {'writable': False, 'm3u': rig.playlists[0], 'load': False})]
    assert me.m3u is rig.playlists[0] and me.xmltv is rig.guides[0]
    assert isinstance(result, list) and len(result) == 2
    assert rig.saves() == 0 and rig.syncs == []


def test_a_guide_copy_that_does_not_load_reads_nothing(monkeypatch, tmp_path):
    """XMLTVS(load=False): a fresh header and no channel, recording or programme; the file is never opened, and the
    copy can't save. Fails on imports.75: no `load` keyword."""
    import xmltvs as xmltvs_mod
    path = tmp_path / 'pseudotv.xml'
    path.write_bytes(b'<tv><channel id="x"><display-name>X</display-name></channel></tv>')
    opened = install_files(monkeypatch, xbmcvfs)
    monkeypatch.setattr(xmltvs_mod.XMLTVS, 'log', lambda self, msg, level=xbmc.LOGDEBUG: None)
    guide = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=object(), load=False)
    assert opened == [] and guide.loadFailed is False
    assert sorted(guide.XMLTVDATA) == ['channels', 'data', 'programmes', 'recordings']
    assert guide.XMLTVDATA['channels'] == guide.XMLTVDATA['recordings'] == guide.XMLTVDATA['programmes'] == []
    assert sorted(guide.XMLTVDATA['data']) == sorted(guide.resetData())
    guide.XMLTVDATA['programmes'].append({'channel': 'x', 'start': '1', 'stop': '2', 'title': [('T', '')]})
    assert guide._save() is False and path.read_bytes().startswith(b'<tv><channel id="x">')


@pytest.mark.parametrize('m3u', ['none', 'given'])
def test_a_copy_that_does_not_load_can_never_be_writable(monkeypatch, m3u):
    """load=False with writable=True raises ValueError before anything is made (not even the playlist copy).
    Fails on imports.75: no `load` keyword (TypeError)."""
    import xmltvs as xmltvs_mod
    made = []
    monkeypatch.setattr(xmltvs_mod, 'M3U', lambda writable=False: made.append(writable))
    monkeypatch.setattr(xmltvs_mod.XMLTVS, '_load', lambda self: made.append('loaded'))
    with pytest.raises(ValueError):
        xmltvs_mod.XMLTVS(writable=True, m3u=None if m3u == 'none' else object(), load=False)
    assert made == []


# ================================================================ M3: one job for every due channel

@pytest.mark.parametrize('has_channels', [True, False], ids=['channels-configured', 'first-run'])
def test_chkChannels_queues_one_job_for_every_due_channel(monkeypatch, has_channels):
    """Fails on imports.75: with channels configured, one Builder job per channel (and in either case a Builder
    made at queue time, held by the queue while the job waited)."""
    rig = Rig(monkeypatch, has_channels=has_channels)
    rig.tasks.chkChannels()
    assert len(rig.queue) == 1 and rig.made == []
    func, priority, args = rig.queue[0]
    assert func == getattr(rig.tasks, 'buildChannels', None) and priority == 3
    assert [c['id'] for c in args[0]] == [CUSTOM_A, CUSTOM_B, CUSTOM_C] and args[1:] == (False,)


def test_a_top_up_of_three_channels_loads_once_saves_each_and_syncs_once(monkeypatch):
    """THE COST (M3). chkChannels, then its job: one guide and one playlist copy, each channel's guide saved as
    soon as it is built (3 + 3 saves), one import sync. Fails on imports.75: three jobs, three loads of each file
    and three import syncs."""
    rig = Rig(monkeypatch, has_channels=True)
    rig.tasks.chkChannels()
    rig.run_queue()
    assert [kind for kind, _kw in rig.loads] == ['M3U', 'XMLTVS']
    assert rig.loads[1][1]['writable'] is True and rig.loads[1][1].get('load', True) is True
    assert rig.saves() == 6 and len(rig.syncs) == 1
    assert rig.built() == [CUSTOM_A, CUSTOM_B, CUSTOM_C] and len(rig.made) == 1



def test_a_top_up_while_kodi_plays_is_a_real_build(monkeypatch):
    """chkChannels while Kodi plays (silent: its job carries silent=True): the batched job is a real build, never a
    preview: one writable guide copy that reads the file, each channel's guide saved, one import sync. Fails on
    imports.75: three jobs, three loads of each file and three import syncs."""
    rig = Rig(monkeypatch, has_channels=True)
    rig.tasks.chkChannels(silent=True)
    assert [args[1:] for _func, _priority, args in rig.queue] == [(True,)]
    rig.run_queue()
    assert [kind for kind, _kw in rig.loads] == ['M3U', 'XMLTVS']
    assert rig.loads[0][1] == {'writable': True} and rig.loads[1][1]['writable'] is True
    assert rig.loads[1][1].get('load', True) is True
    assert rig.saves() == 6 and len(rig.syncs) == 1 and rig.built() == [CUSTOM_A, CUSTOM_B, CUSTOM_C]

def test_an_interrupt_queues_the_rest_once_and_the_sync_still_runs(rig):
    """Behaviour pin: an interrupt at the second channel restores it and queues it with the third (one
    chkChannels); the first stays built and the import sync still runs once."""
    rig.interrupt_at = 2
    me, _result = rig.build(CHANNELS)
    assert rig.built() == [CUSTOM_A] and me.restored == [CUSTOM_B]
    assert rig.requeued() == [('chkChannels', [CUSTOM_B, CUSTOM_C], (False,))]
    assert len(rig.syncs) == 1 and rig.monitor.waits == []


# ================================================================ M3: a pause waits instead of skipping

def test_a_short_pause_waits_then_builds_every_channel(rig):
    """A dialog open for 3 s at the first channel: the build waits in 1-second steps, then builds it and the
    others; nothing is restored or queued again. Fails on imports.75: each channel was restored and skipped while
    the pause lasted (0.016 s each), so the whole batch built nothing and nothing was queued again."""
    rig.paused_until = START + 3
    me, _result = rig.build(CHANNELS)
    assert rig.monitor.waits == [1.0, 1.0, 1.0] and rig.t == START + 3
    assert rig.built() == [CUSTOM_A, CUSTOM_B, CUSTOM_C] and me.restored == [] and rig.requeued() == []
    assert len(rig.syncs) == 1 and rig.violations == []
    assert ('Builder: [%s] _waitWhileSuspended, waited 3s for the pause to end' % (CUSTOM_A,), xbmc.LOGINFO) in rig.lines


def test_a_pause_longer_than_the_limit_queues_the_rest_once(rig):
    """A pause that outlasts BUILD_SUSPEND_WAIT_MAX_SECS (300 s): the channel is restored and every channel is
    queued again, once (the queue holds the job while the pause lasts). Fails on imports.75: every channel was
    skipped, nothing queued again."""
    rig.paused_until = START + 10 ** 6
    me, _result = rig.build(CHANNELS)
    assert rig.monitor.waits == [1.0] * 300 and rig.t == START + 300
    assert rig.built() == [] and me.restored == [CUSTOM_A]
    assert rig.requeued() == [('chkChannels', [CUSTOM_A, CUSTOM_B, CUSTOM_C], (False,))]
    assert rig.violations == [] and rig.module.BUILD_SUSPEND_WAIT_MAX_SECS == 300


def test_kodi_closing_during_a_pause_ends_the_wait_within_one_poll(rig):
    """Kodi starts to close 2.5 s into the pause: the third 1-second wait ends at that moment and the build stops
    there (it builds nothing more). Fails on imports.75: the channels were skipped one by one."""
    rig.paused_until = START + 10 ** 6
    rig.closing = START + 2.5
    _me, _result = rig.build(CHANNELS)
    assert rig.monitor.waits == [1.0, 1.0, 1.0] and rig.t == START + 2.5
    assert rig.built() == [] and rig.violations == []



def test_kodi_closing_as_the_pause_ends_still_stops_the_build(rig):
    """Kodi starts to close at the moment the pause ends (closing Kodi closes the dialog too): the wait's last step
    reports Kodi closing and the build stops there, the channel restored and the rest queued again (as for an
    interrupt). The pause's end is not taken for a go: the build does not go on while Kodi closes (Service._interrupt
    learns of it only when the main loop does). Fails on imports.75: the channels were skipped one by one during the
    pause, after one CPU_CYCLE each, with nothing queued again."""
    rig.paused_until = START + 2.5
    rig.closing = START + 2.5
    me, _result = rig.build(CHANNELS)
    assert rig.monitor.waits == [1.0, 1.0, 1.0] and rig.t == START + 2.5
    assert rig.built() == [] and me.restored == [CUSTOM_A]
    assert rig.requeued() == [('chkChannels', [CUSTOM_A, CUSTOM_B, CUSTOM_C], (False,))]
    assert rig.violations == []

def test_an_interrupt_during_a_pause_stops_without_waiting(rig):
    """Behaviour pin: an interrupt (a channels.json save, Kodi's scan) while paused stops the build without any
    wait: the channel is restored and the rest queued again, as for an interrupt without a pause (imports.75 checked
    the interrupt before the pause, with the same result)."""
    rig.paused_until = START + 10 ** 6
    rig.interrupt_at = 1
    me, _result = rig.build(CHANNELS)
    assert rig.monitor.waits == [] and rig.built() == [] and me.restored == [CUSTOM_A]
    assert rig.requeued() == [('chkChannels', [CUSTOM_A, CUSTOM_B, CUSTOM_C], (False,))]


def test_each_channel_starts_with_no_errors(rig):
    """One batch builds every due channel: the errors of a channel that found nothing are not listed again under
    the next one. Fails on imports.75: self.pErrors was emptied once per build, so channel B's 'In-Valid Channel'
    line carried A's error."""

    def video(citem):
        me = rig.made[-1]
        if citem['id'] == CUSTOM_A: me.pErrors.append('error of A')
        return False
    rig.video = video
    rig.build(CHANNELS[:2])
    invalid = [msg for msg, _level in rig.lines if 'In-Valid Channel' in msg]
    assert len(invalid) == 1 and CUSTOM_A in invalid[0] and 'error of A' in invalid[0]


# ================================================================ M3: the queue holds no Builder; batches merge

def test_two_identical_batches_are_one_job_and_the_queue_holds_no_builder(monkeypatch):
    """The real queue (CustomQueue._push and _exists, Service._que): two guide checks finding the same due channels
    queue one job, a method of Tasks; no Builder exists until the job runs. Fails on imports.75: one job per
    channel per check, each bound to a new Builder made at queue time (six jobs, six Builders, none merged).
    Since chkChannels' duplicate guard, the second check finds every channel's build waiting and queues nothing, so
    the queue's own merge of two equal batches is pinned by the next test (fix stage, 2026-12-06 review)."""
    import cqueue
    rig = Rig(monkeypatch, has_channels=True)
    monkeypatch.setattr(cqueue.CustomQueue, 'min_heap', [])
    # _interrupt answers True only so that _push never starts the queue's own thread: the test pops on this one
    svc = types.SimpleNamespace(isClient=False, _interrupt=lambda: True, _suspend=lambda wait=0: False,
                                monitor=types.SimpleNamespace(abortRequested=lambda: False))
    queue = cqueue.CustomQueue(priority=True, service=svc)
    try:
        svc.priorityQUE = queue
        svc._que = types.MethodType(compile_method('services.py', 'Service', '_que'), svc)
        rig.tasks.service = svc
        rig.tasks.chkChannels()
        rig.tasks.chkChannels()
        assert len(queue.min_heap) == 1 and rig.made == []
        _priority, _count, package = heapq.heappop(queue.min_heap)
        assert package[0] == rig.tasks.buildChannels and [c['id'] for c in package[1][0]] == [CUSTOM_A, CUSTOM_B, CUSTOM_C]
        queue._exe(package[0], *package[1], **package[2])
        assert len(rig.made) == 1 and rig.built() == [CUSTOM_A, CUSTOM_B, CUSTOM_C]
    finally:
        queue.executor.shutdown(wait=False)


def test_two_equal_batch_jobs_merge_in_the_queue(monkeypatch):
    """The queue's own merge (CustomQueue._exists, through Service._que), without the guard in front: two packages
    of Tasks.buildChannels with the same channels are one job, since a bound method of the one Tasks compares equal;
    another batch is a job of its own. Fails on imports.75: no Tasks.buildChannels (each job was a new Builder's
    method, which never compared equal)."""
    import cqueue
    rig = Rig(monkeypatch, has_channels=True)
    monkeypatch.setattr(cqueue.CustomQueue, 'min_heap', [])
    svc = types.SimpleNamespace(isClient=False, _interrupt=lambda: True, _suspend=lambda wait=0: False,
                                monitor=types.SimpleNamespace(abortRequested=lambda: False))
    queue = cqueue.CustomQueue(priority=True, service=svc)
    try:
        svc.priorityQUE = queue
        svc._que = types.MethodType(compile_method('services.py', 'Service', '_que'), svc)
        batch = [copy.deepcopy(c) for c in CHANNELS]
        svc._que(rig.tasks.buildChannels, 3, *(batch, False))
        svc._que(rig.tasks.buildChannels, 3, *([copy.deepcopy(c) for c in CHANNELS], False))
        assert len(queue.min_heap) == 1 and rig.made == []
        svc._que(rig.tasks.buildChannels, 3, *(batch[:1], False))
        assert len(queue.min_heap) == 2 and rig.made == []
    finally:
        queue.executor.shutdown(wait=False)


# ================================================================ M3: the sync's fresh disk copy is let go before the render

class _Held(list):
    """A list a weak reference can follow (the disk copy's channel and programme lists)."""


@pytest.mark.parametrize('merge', ['merged', 'merge-failed'])
def test_the_syncs_disk_copy_is_let_go_before_the_render(tmp_path, monkeypatch, merge):
    """The import sync's flush still reads pseudotv.xml fresh and merges the Custom items another writer put there
    (kept: the only guard against them; once per batch now), and that copy, the whole guide again, is let go BEFORE
    the render adds its own peak: by then no name in syncAll holds the copy or its channel or programme list, after
    a merge and after a merge that failed half-way. Fails on imports.75: `del disk` let go of the copy only, while
    disk_channels and disk_programmes held its lists until syncAll returned (a failed merge held all three)."""
    import weakref
    import imports70_sync_rig as sync_rig
    import renderers
    import xmltvs as xmltvs_mod
    from test_imports75_guide_safety import OTHER, _FlushGuide, _FlushPlaylist, _flush_sync, _prog
    held = {}

    class _Broken(_Held):
        def __iter__(self):
            raise RuntimeError('the merge failed half-way')

    class DiskCopy(object):
        def __init__(self, writable=False, **kw):
            self.loadFailed = False
            channels   = _Held([{'id': OTHER, 'display-name': [('Dos', '')]}])
            programmes = (_Broken if merge == 'merge-failed' else _Held)([_prog(channel=OTHER)])
            self.XMLTVDATA = {'channels': channels, 'programmes': programmes, 'recordings': []}
            held.update(copy=weakref.ref(self), channels=weakref.ref(channels), programmes=weakref.ref(programmes))
    monkeypatch.setattr(xmltvs_mod, 'XMLTVS', DiskCopy)
    alive, real_render = [], renderers.render_xmltv

    def render_xmltv(data, *args, **kwargs):
        alive.append(sorted(name for name, ref in held.items() if ref() is not None))
        return real_render(data, *args, **kwargs)
    monkeypatch.setattr(renderers, 'render_xmltv', render_xmltv)
    rig = sync_rig.make_rig(tmp_path, monkeypatch)
    guide = _FlushGuide()
    writes = _flush_sync(rig, monkeypatch, guide, _FlushPlaylist())
    assert len(held) == 3 and alive == [[]], 'the disk copy still held at the render: %s' % (alive,)
    assert OTHER in [c['id'] for c in guide.XMLTVDATA['channels']], 'the Custom channel on disk was merged'
    assert len(writes) == 2
