#   Copyright (C) 2026 madteevee (imports fork)
#
# This file is part of PseudoTV Live.
#
# PseudoTV Live is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""imports.79: the dashboard's guide pre-warm (server.py _epg_prewarm_loop) ends when Kodi closes.

On 2026-12-14 a clean quit of Kodi (a kill -TERM; Kodi's Exit does the same) hung for ever. Kodi 21.3
waits for every thread a script started, with no time limit (xbmc/interfaces/python/
PythonInvoker.cpp:382-407), and its forced stop after 5 s (:481-534) never reached the one thread
left: this loop, asleep in time.sleep(30) inside a `while True` (Kodi's log named the thread id; a
backtrace showed it in time.sleep). The loop now asks Kodi's Monitor and waits with waitForAbort
(kodi.wiki "Service add-ons"; Kodi wakes every Monitor of the script when it closes,
XBPython.cpp:585-601).

The loop runs here on a rig's clock with tests/kodi_faithful.FaithfulMonitor, and once on a real
thread. time.sleep is replaced by a stand-in that fails the test (or, on the real thread, sleeps
through Kodi's quit as the real one does), so the old loop fails here instead of hanging the run."""

import ast
import glob
import os
import sys
import threading
import time

import pytest

import kodi_faithful
from kodi_faithful import FaithfulMonitor

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), 'resources', 'lib')

WAIT_S = 30   # the loop's turn, as before (a guide change reaches the dashboard's cache within it)


class _Slept(BaseException):
    """time.sleep was called (BaseException: the loop's `except Exception` must not swallow it)."""


class _Rig(object):
    """A clock that moves only inside the monitor's waits, Kodi closing at `closing`, the guide's
    write time per moment, and the pre-warm's reads."""

    def __init__(self, closing=None, mtimes=None, failing_reads=0):
        self.now, self.closing = 0.0, closing
        self.violations, self.reads, self.stats = [], [], []
        self.mtimes = mtimes or (lambda now: 1000)
        self.failing_reads = failing_reads
        self.monitor = FaithfulMonitor(self.advance, lambda: self.now, lambda: self.closing, self.violations)
        self.monitors_made = 0

    def advance(self, seconds):
        self.now += seconds

    def make_monitor(self):
        self.monitors_made += 1
        return self.monitor

    def getmtime(self, path):
        self.stats.append(self.now)
        value = self.mtimes(self.now)
        if value is None: raise OSError('no guide yet')
        return value

    def prewarm(self, mtime, window_h=4):
        self.reads.append((self.now, mtime, window_h))
        if len(self.reads) <= self.failing_reads: raise ValueError('a broken guide')


@pytest.fixture
def server_mod():
    import server
    return server


class _Proxy(object):
    """A module's stand-in on server's own name for it (server.os, server.time): the names given
    replace the module's, every other name is the module's. server.py's own pre-warm thread,
    started when a test first imports it, shares these names: the stand-ins answer only the thread
    under test and hand every other caller to the real function, so neither that thread nor pytest
    sees a patched os.path or time."""

    def __init__(self, real, **names):
        self._real, self._names = real, names

    def __getattr__(self, name):
        if name in self._names: return self._names[name]
        return getattr(self._real, name)


def _patch(monkeypatch, server_mod, owner, make_monitor, getmtime, prewarm, sleep):
    """Patch the loop's names for the thread `owner` only (see _Proxy)."""
    real_translate = server_mod.FileAccess.translatePath
    real_prewarm = server_mod._prewarm_epg_grid
    def mine():
        return threading.current_thread() is owner
    monkeypatch.setattr(server_mod, 'MONITOR', make_monitor)
    monkeypatch.setattr(server_mod, '_prewarm_epg_grid',
                        lambda mtime, window_h=4: prewarm(mtime, window_h) if mine() else real_prewarm(mtime, window_h=window_h))
    monkeypatch.setattr(server_mod.FileAccess, 'translatePath',
                        staticmethod(lambda p: '/guide/pseudotv.xml' if mine() else real_translate(p)))
    monkeypatch.setattr(server_mod, 'os', _Proxy(os, path=_Proxy(os.path,
                        getmtime=lambda p: getmtime(p) if mine() else os.path.getmtime(p))))
    monkeypatch.setattr(server_mod, 'time', _Proxy(time,
                        sleep=lambda seconds: sleep(seconds) if mine() else time.sleep(seconds)))


def _no_sleep(seconds):
    raise _Slept('time.sleep(%r): Kodi cannot cut a plain sleep short when it closes' % (seconds,))


@pytest.fixture
def rig(monkeypatch, server_mod):
    def make(**kwargs):
        r = _Rig(**kwargs)
        _patch(monkeypatch, server_mod, threading.current_thread(), r.make_monitor, r.getmtime, r.prewarm, _no_sleep)
        return r
    return make


def test_kodi_closing_during_a_wait_ends_the_loop_at_that_moment(rig, server_mod):
    r = rig(closing=95)
    server_mod._epg_prewarm_loop()
    assert r.now == 95                                   # returned when Kodi started to close
    assert r.monitor.waits == [WAIT_S] * 4               # 0-30, 30-60, 60-90, 90-(95)
    assert r.monitors_made == 1                          # one Monitor, made by the loop itself
    assert r.violations == []


def test_a_changed_guide_is_read_once_and_an_unchanged_one_never(rig, server_mod):
    # The guide is written at 0 (time 1000), again at 70 (time 2000); Kodi closes at 200.
    r = rig(closing=200, mtimes=lambda now: 1000 if now < 70 else 2000)
    server_mod._epg_prewarm_loop()
    assert [(at, mtime) for at, mtime, _h in r.reads] == [(0, 1000), (90, 2000)]
    assert all(h == 4 for _a, _m, h in r.reads)
    assert r.stats == [0, 30, 60, 90, 120, 150, 180]    # one look per turn, none after Kodi closed


def test_no_guide_yet_is_no_read(rig, server_mod):
    r = rig(closing=65, mtimes=lambda now: None)
    server_mod._epg_prewarm_loop()
    assert r.reads == [] and r.now == 65


def test_kodi_already_closing_means_no_read_and_no_wait(rig, server_mod):
    r = rig(closing=0)
    server_mod._epg_prewarm_loop()
    assert r.reads == [] and r.stats == [] and r.monitor.waits == [] and r.now == 0


def test_a_failing_read_does_not_end_the_loop(rig, server_mod):
    # Unchanged behaviour: the loop swallows a failed read and looks again next turn; the guide's
    # time was taken before the read, so the same guide is not read again.
    r = rig(closing=100, mtimes=lambda now: 1000 if now < 40 else 3000, failing_reads=1)
    server_mod._epg_prewarm_loop()
    assert [(at, mtime) for at, mtime, _h in r.reads] == [(0, 1000), (60, 3000)]
    assert r.now == 100


class _QuitMonitor(object):
    """Kodi's Monitor on a real thread: waitForAbort blocks until Kodi closes (the event) or the
    timeout passes, as Monitor.cpp:39-66 does."""

    def __init__(self, closing):
        self.closing, self.waits = closing, []
        self.waiting = threading.Event()

    def abortRequested(self):
        return self.closing.is_set()

    def waitForAbort(self, timeout):
        kodi_faithful.positive_wait(timeout)
        self.waits.append(timeout)
        self.waiting.set()
        return self.closing.wait(timeout)


def test_on_a_real_thread_kodi_closing_lets_the_thread_end(monkeypatch, server_mod):
    """What Kodi does at a quit: it wakes the script's Monitors, then waits for every thread
    (PythonInvoker.cpp:382-407). The pre-warm thread must end, and at once."""
    closing, release = threading.Event(), threading.Event()
    monitor = _QuitMonitor(closing)
    entered = threading.Event()
    def _sleep_through_the_quit(seconds):
        # A plain sleep: Kodi closing doesn't wake it (capped, so a failing run ends).
        entered.set()
        release.wait(15)
        raise _Slept('time.sleep(%r)' % (seconds,))
    thread = threading.Thread(target=server_mod._epg_prewarm_loop, name='imports79-prewarm', daemon=True)
    _patch(monkeypatch, server_mod, thread, lambda: monitor, lambda p: 1000,
           lambda mtime, window_h: None, _sleep_through_the_quit)
    thread.start()
    try:
        for _turn in range(500):                         # up to 5 s for the loop to reach its wait, either kind
            if monitor.waiting.is_set() or entered.is_set(): break
            time.sleep(0.01)
        assert monitor.waiting.is_set() or entered.is_set(), 'the loop never reached its wait'
        closing.set()                                    # Kodi starts to close
        thread.join(1.0)
        assert not thread.is_alive(), 'the pre-warm thread is still running after Kodi asked it to end'
        assert monitor.waits and set(monitor.waits) == {WAIT_S}
    finally:
        release.set()
        thread.join(16)


def test_the_thread_started_on_import_runs_this_loop():
    """server.py starts the pre-warm thread when it is imported (only the service imports it):
    that thread runs this loop, as a daemon, named EpgPrewarm."""
    tree = ast.parse(open(os.path.join(LIB, 'server.py'), encoding='utf-8').read())
    made = [n for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
            and getattr(n.value.func, 'id', None) == 'Thread']
    assert [ast.unparse(n) for n in made] == ["_epg_thread = Thread(target=_epg_prewarm_loop, name='EpgPrewarm')"]
    rest = [ast.unparse(n) for n in tree.body if isinstance(n, ast.Expr) or
            (isinstance(n, ast.Assign) and ast.unparse(n).startswith('_epg_thread.'))]
    assert '_epg_thread.daemon = True' in rest and '_epg_thread.start()' in rest


def _plain_sleeps(path):
    """Every call of time.sleep in a module: through the name `time` (imported there, or reaching
    it through the add-on's star imports: server.py's own came from `from globals import *`), an
    alias of the module, or a name imported from time."""
    tree = ast.parse(open(path, encoding='utf-8').read(), path)
    time_names, sleep_names = {'time'}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == 'time': time_names.add(a.asname or 'time')
        elif isinstance(node, ast.ImportFrom) and node.module == 'time':
            for a in node.names:
                if a.name in ('sleep', '*'): sleep_names.add(a.asname or 'sleep')
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call): continue
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr == 'sleep' and isinstance(f.value, ast.Name) and f.value.id in time_names:
            found.append('%s:%d' % (os.path.basename(path), node.lineno))
        elif isinstance(f, ast.Name) and f.id in sleep_names:
            found.append('%s:%d' % (os.path.basename(path), node.lineno))
    if any(isinstance(n, ast.ImportFrom) and n.module == 'time' and any(a.name == 'sleep' for a in n.names)
           for n in ast.walk(tree)):
        found.append('%s: from time import sleep' % os.path.basename(path))
    return found


def test_no_time_sleep_anywhere_in_the_add_on():
    """In Kodi a plain sleep can't be cut short when Kodi closes, and Kodi waits for the thread
    that sleeps: wait with the Monitor's waitForAbort (or the service's _sleep / _shutdown). A
    tripwire for this regression: time.sleep however `time` got there (the library and its
    subfolders). It does not look for xbmc.sleep, which doesn't end at Kodi's close either: the
    add-on uses it for waits of 50-100 ms (plugin.py, variables.py), bounded."""
    paths = sorted(glob.glob(os.path.join(LIB, '**', '*.py'), recursive=True))
    assert len(paths) > 50 and any(os.sep + 'parsers' + os.sep in p for p in paths)
    found = [hit for p in paths for hit in _plain_sleeps(p)]
    assert found == []


def test_the_guard_sees_each_spelling_of_a_plain_sleep(tmp_path):
    cases = {'a.py': 'import time\ntime.sleep(1)\n',
             'b.py': 'import time as t\nt.sleep(1)\n',
             'c.py': 'from time import sleep\nsleep(1)\n',
             'd.py': 'from time import sleep as nap\nnap(1)\n',
             'e.py': 'import time\ndef f(m):\n    m.waitForAbort(1)\n    time.time()\n',
             'f.py': 'from globals import *\ndef f():\n    time.sleep(30)\n'}
    for name, text in cases.items(): (tmp_path / name).write_text(text)
    assert [bool(_plain_sleeps(str(tmp_path / n))) for n in sorted(cases)] == [True, True, True, True, False, True]


def test_the_change_is_python_3_8_syntax():
    if sys.version_info < (3, 8): pytest.skip('needs Python 3.8+ to parse with feature_version')
    src = open(os.path.join(LIB, 'server.py'), encoding='utf-8').read()
    ast.parse(src, 'server.py', feature_version=(3, 8))
    loop = src[src.index('def _epg_prewarm_loop'):src.index('def _prewarm_epg_grid')]
    assert 'madteevee (imports fork, imports.79)' in loop
    fn = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == '_epg_prewarm_loop'][0]
    code = [ast.unparse(n) for n in fn.body[1:]]          # after the docstring
    assert code[0] == 'monitor = MONITOR()'
    whiles = [n for n in ast.walk(fn) if isinstance(n, ast.While)]
    assert [ast.unparse(w.test) for w in whiles] == ['not monitor.abortRequested()']
    assert ast.unparse(whiles[0].body[-1]) == 'if monitor.waitForAbort(30):\n    break'
    calls = {ast.unparse(n.func) for n in ast.walk(fn) if isinstance(n, ast.Call)}
    assert 'time.sleep' not in calls
