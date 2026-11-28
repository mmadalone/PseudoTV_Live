# -*- coding: utf-8 -*-
"""imports.74, fix 1: the add-on's short-term memory honours expiry dates (cache.py _Cache._getMEM).

The memory copy of the cache (Window(10000) properties, shared by every add-on interpreter) is read
first. Its test was `fresh and not checksum or checksum == cached`, which Python groups as
`(fresh and not checksum) or match`: any entry whose check number matched came back however old it
was, until the hourly cleanup (Tasks.chkCacheClean) cleared that copy. Now the expiry is checked first,
then the check number, as _getDB always did (upstream 865d301a).

The rig runs the REAL _Cache and Cache wrapper: the memory copy on Window(10000) as Kodi keeps it
(kodi_faithful.FaithfulWindows), the database copy in a throwaway sqlite file, and cache.py's clock
moved by the test (RigDatetime) instead of waiting. Other imports.74 test files reuse this rig.
"""
import collections
import datetime
import sqlite3
import threading
import types

import pytest
import xbmcgui

import kodi_faithful
from kodi_faithful import FaithfulMonitor, FaithfulWindows, install_windows

SCHEMA = "CREATE TABLE IF NOT EXISTS cache(id TEXT UNIQUE, expires INTEGER, data TEXT, checksum INTEGER)"
V73    = '0.8.0+imports.73'
V74    = '0.8.0+imports.74'


def kodi_monitor():
    """xbmc.Monitor for the rigs: kodi_faithful.FaithfulMonitor (Kodi 21.3's rules: a wait of 0 or less
    is refused, a loop that never waits too) on a clock of its own that moves only inside a wait. Kodi
    is not closing. cache.py waits only to retry a busy database; sendJSON waits RPC_Delay."""
    clock = {'t': 1800000000.0}

    def advance(seconds):
        clock['t'] += seconds
    return FaithfulMonitor(advance, lambda: clock['t'], lambda: None, [])


@pytest.fixture(autouse=True)
def no_thread_left():
    """Every imports.74 test file uses this (imported): a test that leaves a thread running (a real Kodi
    dialog's close timer, say) fails here, instead of keeping the test process alive after the run."""
    before = set(threading.enumerate())
    yield
    left = [t for t in threading.enumerate() if t not in before and t.is_alive() and not t.daemon]
    assert left == [], 'threads left running: %s' % left


class RigDatetime(object):
    """cache.py's `datetime` module with a clock the test moves: datetime.now() is ONE real reading,
    taken when the rig is built, plus `offset`. The clock never moves by itself, so no test depends on
    how long a step takes on a busy machine (the review of the tests: with the real now plus `offset`,
    a step that took over 60 s could cross a 15-minute entry's expiry). Local wall-clock time, as
    cache.py reads it; everything else is the real module."""

    def __init__(self):
        self.offset = datetime.timedelta(0)
        rig, real = self, datetime.datetime
        start = real.now()

        class Shifted(real):
            @classmethod
            def now(cls, tz=None):
                moment = start if tz is None else start.astimezone(tz)
                return moment + rig.offset
        self.datetime = Shifted

    def __getattr__(self, name):
        return getattr(datetime, name)

    def forward(self, **delta):
        self.offset += datetime.timedelta(**delta)


def cache_rig(monkeypatch, tmp_path, mem=True, version=V74):
    """The real cache.Cache over the real _Cache. mem=True: the memory copy is on (Settings.cache, the
    Channel Manager); mem=False: database only (Settings.cacheDB, JSONRPC.cache). version: the add-on
    version folded into check numbers (rig.update(v) simulates installing v)."""
    import cache as cache_mod
    windows = FaithfulWindows()
    install_windows(monkeypatch, windows, xbmcgui)
    clock = RigDatetime()
    monkeypatch.setattr(cache_mod, 'datetime', clock)
    monkeypatch.setattr(cache_mod._Cache, '_cache_idx', collections.deque())   # class-level: one per test
    raw = cache_mod._Cache.__new__(cache_mod._Cache)
    raw.service = cache_mod.Service()
    raw.service.monitor = kodi_monitor()
    raw.monitor = raw.service.monitor
    raw.dbfile = str(tmp_path / 'cache.db')
    raw.max_bytes = 64 * 1024 * 1024
    raw.enable_mem_cache = mem
    raw.global_checksum = version
    conn = sqlite3.connect(raw.dbfile)
    try:
        conn.execute(SCHEMA)
        conn.commit()
    finally:
        conn.close()
    wrapper = cache_mod.Cache.__new__(cache_mod.Cache)
    wrapper.cache = raw
    wrapper.disable_cache = False

    def update(new_version):
        raw.global_checksum = new_version

    def row(key):
        conn = sqlite3.connect(raw.dbfile)
        try: return conn.execute("SELECT expires, data, checksum FROM cache WHERE id = ?", (key,)).fetchone()
        finally: conn.close()

    def drop_row(key):
        conn = sqlite3.connect(raw.dbfile)
        try:
            conn.execute("DELETE FROM cache WHERE id = ?", (key,))
            conn.commit()
        finally: conn.close()

    def seed(key, value, checksum, expires):
        from fileaccess import FileAccess
        conn = sqlite3.connect(raw.dbfile)
        try:
            conn.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?,?)", (key, expires, FileAccess.dumpPICKLE(value), checksum))
            conn.commit()
        finally: conn.close()

    def mem_copy(key):
        """The memory copy as Window(10000) holds it ('' when there is none)."""
        return windows.get('%s.%s.%s' % (cache_mod.ADDON_ID, cache_mod.ADDON_ID, key))

    def stamp(delta):
        """The expiry stamp cache.py writes for now + delta (on the rig's clock)."""
        return raw.getTimestamp(clock.datetime.now() + delta)

    return types.SimpleNamespace(mod=cache_mod, raw=raw, cache=wrapper, clock=clock, windows=windows,
                                 update=update, row=row, drop_row=drop_row, seed=seed, mem_copy=mem_copy,
                                 stamp=stamp)


@pytest.fixture
def mem(monkeypatch, tmp_path):
    return cache_rig(monkeypatch, tmp_path, mem=True)


# === the memory copy alone (its database row removed) ================================================

def test_an_expired_memory_copy_is_not_returned(mem):
    """THE BUG. The database row is gone (as after a crash between the two writes, or for a row the
    cleanup already purged), so only the memory copy answers. 16 minutes after a 15-minute entry was
    stored it must not come back. On 38f66b21 it did: its check number matched."""
    mem.cache.set('getIP', 'answer-1', expiration=datetime.timedelta(minutes=15))
    mem.drop_row('getIP')
    assert mem.mem_copy('getIP') != ''
    mem.clock.forward(minutes=16)
    assert mem.cache.get('getIP') is None


def test_an_expired_memory_copy_without_check_number_is_not_returned(mem):
    """versioned=False (check number 0): the same rule. On 38f66b21 `checksum == cached` (0 == 0) let it
    through too."""
    mem.cache.set('kept', 'value', expiration=datetime.timedelta(minutes=15), versioned=False)
    mem.drop_row('kept')
    mem.clock.forward(minutes=16)
    assert mem.cache.get('kept', versioned=False) is None


def test_a_fresh_memory_copy_is_returned(mem):
    """Behaviour pin (passes on 38f66b21 too): before its expiry the memory copy answers, even without
    the database row."""
    mem.cache.set('getIP', 'answer-1', expiration=datetime.timedelta(minutes=15))
    mem.drop_row('getIP')
    mem.clock.forward(minutes=14)
    assert mem.cache.get('getIP') == 'answer-1'
    mem.cache.set('kept', 'value', expiration=datetime.timedelta(minutes=15), versioned=False)
    mem.drop_row('kept')
    assert mem.cache.get('kept', versioned=False) == 'value'


def test_a_memory_copy_with_another_check_number_is_not_returned(mem):
    """Behaviour pin (passes on 38f66b21 too): an add-on update changes the check number, and a fresh
    copy stored under the old one is not used."""
    mem.cache.set('getIP', 'answer-1', expiration=datetime.timedelta(minutes=15))
    mem.drop_row('getIP')
    mem.update('0.8.0+imports.75')
    assert mem.cache.get('getIP') is None


def test_at_its_expiry_second_neither_copy_answers(mem):
    """The two copies agree at the edge too (the plan: the database copy's rule, `expires > now`): one
    second before its stored expiry the entry answers from either copy, in that second from neither.
    _getMEM and _getDB are given the second, so the test reads no real clock (added by the deliberate
    breaks: a `>=` in _getMEM was caught only by the source check below)."""
    mem.cache.set('edge', 'value', expiration=datetime.timedelta(minutes=15))
    expires, _data, checksum = mem.row('edge')
    assert mem.raw._getMEM('edge', checksum, expires - 1) == 'value'
    assert mem.raw._getDB('edge', checksum, expires - 1) == 'value'
    assert mem.raw._getMEM('edge', checksum, expires) is None
    assert mem.raw._getDB('edge', checksum, expires) is None


def test_the_memory_test_has_the_database_shape():
    """Both copies use one rule: the expiry first, then the check number (none = any)."""
    import ast
    node = kodi_faithful.method_node('cache.py', '_Cache', '_getMEM')
    tests = [ast.unparse(n.test) for n in ast.walk(node) if isinstance(n, ast.If)]
    assert tests == ['cachedata[0] > cur_time and (not checksum or checksum == cachedata[2])'], tests


# === both copies, the way the add-on uses them ========================================================

class Lookup(object):
    """A @cacheit method as Settings.getIP is one (15 minutes, the add-on version as check number), on
    the rig's cache: `calls` counts how often the real lookup ran."""

    def __init__(self, cache):
        self.cache, self.calls = cache, 0


def _decorated(mem):
    def getIP(self):
        self.calls += 1
        return 'answer-%d' % self.calls
    Lookup.getIP = mem.mod.cacheit(expiration=datetime.timedelta(minutes=15))(getIP)
    return Lookup(mem.cache)


def test_a_cached_lookup_runs_again_after_its_expiry(mem):
    """Settings.getIP (and hasAddon, getAddonDetails, ...): with both copies in place, the lookup runs
    again once its 15 minutes are over. On 38f66b21 the memory copy kept answering 'answer-1' until the
    hourly cleanup."""
    lookup = _decorated(mem)
    assert lookup.getIP() == 'answer-1'
    mem.clock.forward(minutes=10)
    assert lookup.getIP() == 'answer-1' and lookup.calls == 1      # fresh: from the cache
    mem.clock.forward(minutes=6)
    assert lookup.getIP() == 'answer-2' and lookup.calls == 2      # expired: looked up again
    mem.clock.forward(minutes=1)
    assert lookup.getIP() == 'answer-2' and lookup.calls == 2      # and kept for its new 15 minutes


def test_a_database_hit_refreshes_the_memory_copy(mem):
    """With the memory copy gone (another interpreter's trim, the cleanup), the database row answers and
    puts a memory copy back with the row's own expiry (a behaviour pin up to there); that copy then
    expires on time (the last line fails on 38f66b21)."""
    mem.cache.set('getIP', 'answer-1', expiration=datetime.timedelta(minutes=15))
    mem.windows.maps[10000].clear()
    assert mem.cache.get('getIP') == 'answer-1'
    assert mem.mem_copy('getIP') != ''
    mem.drop_row('getIP')
    mem.clock.forward(minutes=16)
    assert mem.cache.get('getIP') is None                          # the refreshed copy expires on time


def test_the_cleanup_still_keeps_fresh_memory_copies(mem):
    """Behaviour pin (passes on 38f66b21 too; test_imports54's twin on the real windows): the cleanup
    clears the memory copies of expired rows only."""
    mem.cache.set('old', 'value', expiration=datetime.timedelta(minutes=5))
    mem.cache.set('new', 'value', expiration=datetime.timedelta(hours=2))
    mem.clock.forward(minutes=30)
    mem.raw._cleanUP()
    assert mem.mem_copy('old') == '' and mem.mem_copy('new') != ''
    assert mem.row('old') is None and mem.row('new') is not None
