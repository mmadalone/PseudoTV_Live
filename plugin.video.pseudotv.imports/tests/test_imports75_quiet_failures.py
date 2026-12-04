# -*- coding: utf-8 -*-
"""imports.75, failures that used to pass quietly (2026-12-02 review):

  6  E9  cache.db: a read that failed came back as "nothing stored". For a playlist's stored fingerprint
         that meant "playlist edited": Settings.getFileCRC counted the channel as changed, it was rebuilt
         and its playlist restarted at episode 1. Cache.getChecked / Settings.getCacheSettingChecked tell
         the two apart ((ok, value)); getFileCRC keeps the schedule on a failed read (ERROR, nothing
         written). _execute_sql's give-ups are logged at ERROR (they were WARNINGs, dropped by Kodi with
         debug logging off); its retry lines stay WARNINGs and leaving because Kodi closes stays silent.
 10  E6  channels.json: a merge that failed (one malformed record is enough) fell back to writing the list
         as given: Builder's session-old copy undid the dashboard edits made since and brought deleted
         channels back; the Channel Manager's Custom-only list wiped every imported channel. Now nothing
         is written and an ERROR says why.
 11  E7  jsonrpc.py requestList: a library request that raised ran inside detectRPCCrash, whose `except
         Exception: pass` hid the error: `items` was never set and the next line raised a misleading
         UnboundLocalError (the build failed with no word of the real cause). Now the request fails alone,
         with its cause at ERROR and zero limits (buildFileList's reparse doesn't ask again), and the stored
         playlist position is left as it is. The "crash marker" detectRPCCrash wrote to cache.db before and
         after every page (Tasks.chkCrash only logged and cleared it) is gone.
     E7b An error answer from Kodi had its empty limits reset to 0 and stored: one brief error answer
         restarted the channel at episode 1. Now it returns at once and the stored position stays.
 12      The 17 bare `except:` (plugin.py, kodi.py, default.py, tasks.py, the AVI, FLV, MKV and TS parsers)
         are `except Exception:`: a bare one also caught SystemExit and KeyboardInterrupt (SystemExit is how
         Kodi asks an add-on's threads to stop; Kodi 21.3 on Python 3.13 does not deliver it, the 2026-12-05
         review found, so the tests raise it themselves). Everything else they caught is caught as before.

The REAL cache (test_imports74_cache_expiry.cache_rig: a throwaway sqlite file, Kodi-faithful windows and
monitor), the REAL Settings.getFileCRC and the REAL Channels on a channels.json in tmp_path; E7 the REAL
JSONRPC.requestList (and getDirectory, cacheJSON, sendJSON, autoPagination) over a stand-in for Kodi's answers,
and the REAL Builder chain through test_imports75_dashboard_rows' rig; fix 12 the add-on's own statements,
compiled from its files. Each named "fails on imports.74" fails against fc16f9e9's code for the reason given.
Those named "fails before the fix stage" fail against this release's code as
first built, before the fixes of the 2026-12-05 review of it (getFileCRC's ERROR while Kodi closes).
"""
import ast
import copy
import json
import os
import sqlite3
import types

import pytest
import xbmc

import channels as channels_module
import loopguard_helpers
from channels import Channels
from kodi_faithful import ADDON_LIB, FaithfulMonitor, method_node
from test_imports75_dashboard_rows import build, channel  # noqa: F401 -- the Builder rig, used by name
from test_imports74_cache_expiry import cache_rig, kodi_monitor, no_thread_left  # noqa: F401 -- the real cache; no thread left behind
from test_imports74_crash_fixes import PLAYLIST, crc  # noqa: F401 -- the real getFileCRC over a fake playlist


class Log(object):
    def __init__(self):
        self.lines = []

    def __call__(self, msg, level=xbmc.LOGDEBUG):
        self.lines.append((msg, level))

    def at(self, level, needle=''):
        return [m for m, lvl in self.lines if lvl == level and needle in m]


# ================================================================ fix 6 (E9): cache.db reads

@pytest.fixture
def db(monkeypatch, tmp_path):
    """The real Cache (database only, Settings.cacheDB's kind) with its log lines recorded."""
    rig = cache_rig(monkeypatch, tmp_path, mem=False)
    rig.log = Log()
    monkeypatch.setattr(rig.mod, 'log', rig.log)
    return rig


class _BusyConnection(object):
    """A real sqlite3 connection whose execute raises "database is locked" for the queries `busy` picks."""

    def __init__(self, real, busy):
        self._real, self._busy = real, busy

    def execute(self, query, *args):
        if self._busy(query): raise sqlite3.OperationalError('database is locked')
        return self._real.execute(query, *args)

    def executemany(self, query, *args):
        if self._busy(query): raise sqlite3.OperationalError('database is locked')
        return self._real.executemany(query, *args)

    def close(self):
        return self._real.close()


def _sqlite(monkeypatch, db, connect):
    """cache.py's sqlite3, with `connect` in place of sqlite3.connect (nothing else touched)."""
    shim = types.SimpleNamespace(connect=connect, DatabaseError=sqlite3.DatabaseError,
                                 OperationalError=sqlite3.OperationalError)
    monkeypatch.setattr(db.mod, 'sqlite3', shim)


def test_a_failed_read_is_told_apart_from_nothing_stored(db, monkeypatch):
    """Fails on imports.74: there was no way to tell (get answered None for both)."""
    assert db.cache.getChecked('missing') == (True, None)
    db.cache.set('kept', 42, versioned=False)
    assert db.cache.getChecked('kept', versioned=False) == (True, 42)
    monkeypatch.setattr(db.raw, '_execute_sql', lambda query, data=None: None)    # every failure answers None
    assert db.cache.getChecked('kept', versioned=False) == (False, None)
    assert db.cache.get('kept', versioned=False) is None, 'get() is unchanged: a failed read still reads as None'


def test_an_exception_reads_as_failed_and_clears_nothing(db, monkeypatch):
    """get() clears the entry after an exception (a corrupt value); getChecked must not: busy is not corrupt."""
    db.cache.set('kept', 42, versioned=False)
    cleared = []
    monkeypatch.setattr(db.raw, 'clr', lambda endpoint, wait=15: cleared.append(endpoint))

    def boom(endpoint, checksum, cur_time):
        raise RuntimeError('cursor gone')
    monkeypatch.setattr(db.raw, '_readDB', boom)
    assert db.cache.getChecked('kept', versioned=False) == (False, None)
    assert cleared == [] and db.log.at(xbmc.LOGERROR, 'getChecked, name = kept failed! cursor gone')


def test_a_disabled_cache_answers_nothing_stored(db):
    db.cache.disable_cache = True
    assert db.cache.getChecked('anything') == (True, None)


def test_the_memory_copy_answers_first(monkeypatch, tmp_path):
    rig = cache_rig(monkeypatch, tmp_path, mem=True)
    rig.cache.set('k', 'v')
    monkeypatch.setattr(rig.raw, '_execute_sql', lambda query, data=None: None)
    assert rig.cache.getChecked('k') == (True, 'v')


def test_fifteen_busy_tries_give_up_with_one_error(db, monkeypatch):
    """Fails on imports.74: the 15 retries were WARNINGs and the give-up said nothing."""
    real_connect = sqlite3.connect
    _sqlite(monkeypatch, db, lambda *a, **k: _BusyConnection(real_connect(*a, **k),
                                                            lambda q: q.startswith('SELECT expires')))
    assert db.cache.getChecked('k') == (False, None)
    assert len(db.log.at(xbmc.LOGWARNING, '_execute_sql, retrying DB commit...')) == 15
    assert db.log.at(xbmc.LOGERROR) == [
        '_Cache: _execute_sql, cache.db still busy after 15 tries (database is locked); this call is given up']


@pytest.mark.parametrize('how, needle', [
    ('probe', 'DatabaseError preserved (not a corruption signature): database is locked; this call is given up'),
    ('connect', 'connect failed (not deleting): permission denied; this call is given up'),
])
def test_the_other_give_ups_are_errors(db, monkeypatch, how, needle):
    """Fails on imports.74: WARNINGs (dropped with debug logging off)."""
    real_connect = sqlite3.connect

    def connect(*a, **k):
        if how == 'connect': raise PermissionError('permission denied')
        return _BusyConnection(real_connect(*a, **k), lambda q: q == 'SELECT * FROM cache LIMIT 1')
    _sqlite(monkeypatch, db, connect)
    assert db.cache.getChecked('k') == (False, None)
    assert [m for m in db.log.at(xbmc.LOGERROR)] == ['_Cache: _execute_sql, %s' % (needle,)]


class _CorruptProbe(object):
    """A real sqlite3 connection whose probe query answers with a corruption signature."""

    def __init__(self, real):
        self._real = real

    def execute(self, query, *args):
        if query == 'SELECT * FROM cache LIMIT 1': raise sqlite3.DatabaseError('file is not a database')
        return self._real.execute(query, *args)

    def close(self):
        return self._real.close()


def test_a_failed_recreate_is_an_error(db, monkeypatch):
    """The third give-up: cache.db looks corrupt and making a new one fails. An ERROR too, as the plan has every
    give-up of _execute_sql (the 2026-12-05 review of the tests: this one was not pinned)."""
    real_connect, tries = sqlite3.connect, []

    def connect(*a, **k):
        tries.append(1)
        if len(tries) == 1: return _CorruptProbe(real_connect(*a, **k))
        raise PermissionError('read-only folder')
    _sqlite(monkeypatch, db, connect)
    assert db.cache.getChecked('k') == (False, None)
    assert db.log.at(xbmc.LOGERROR) == [
        '_Cache: _execute_sql, recreate after corruption failed: read-only folder; this call is given up']


def test_leaving_because_kodi_closes_stays_silent(db, monkeypatch):
    clock = {'t': 1800000000.0}
    closing = FaithfulMonitor(lambda s: clock.update(t=clock['t'] + s), lambda: clock['t'], lambda: 0.0, [])
    monkeypatch.setattr(db.raw.service, 'monitor', closing)
    assert db.cache.getChecked('k') == (False, None)
    assert db.log.at(xbmc.LOGERROR) == [] and db.log.at(xbmc.LOGWARNING) == []


@pytest.fixture
def fingerprint(request):
    """test_imports74_crash_fixes' crc rig: the real Settings.getFileCRC over a fake playlist, on the real
    cache (imported above, so pytest finds it; reached by name here so no test argument shadows the import).
    Its Settings asks a Kodi-faithful monitor whether Kodi is closing (it is not): the repo-root stub's
    Monitor, Settings' class default, answers "closing" on every 5th call."""
    rig = request.getfixturevalue('crc')
    rig.settings.monitor = kodi_monitor()
    return rig


def _stored_fingerprint(settings):
    """The fingerprint row as cache.db holds it (read directly, past the cache's own code)."""
    from fileaccess import FileAccess
    conn = sqlite3.connect(settings.cacheDB.cache.dbfile)
    try:
        row = conn.execute('SELECT data FROM cache WHERE id = ?', ('getFileCRC.%s' % FileAccess._getMD5(PLAYLIST),)).fetchone()
    finally:
        conn.close()
    return FileAccess.loadPICKLE(row[0]) if row else None


def test_getfilecrc_keeps_the_schedule_when_the_fingerprint_cant_be_read(fingerprint, monkeypatch):
    """THE BUG (E9). Fails on imports.74: the failed read counted as "edited" (True), the channel was
    rebuilt from episode 1 and the new fingerprint written."""
    import binascii
    fingerprint.plan['text'] = '<smartplaylist>v1</smartplaylist>'
    assert fingerprint.settings.getFileCRC(PLAYLIST) is True                                   # first sight
    v1 = binascii.crc32(fingerprint.plan['text'].encode('utf-8'))
    assert _stored_fingerprint(fingerprint.settings) == v1
    raw = fingerprint.settings.cacheDB.cache
    real = raw._execute_sql
    monkeypatch.setattr(raw, '_execute_sql', lambda q, d=None: None if q.startswith('SELECT expires') else real(q, d))
    fingerprint.plan['text'] = '<smartplaylist>v2</smartplaylist>'
    assert fingerprint.settings.getFileCRC(PLAYLIST) is False                                  # not counted as changed
    assert _stored_fingerprint(fingerprint.settings) == v1, 'nothing written'
    assert [m for m, level in fingerprint.logged if level == xbmc.LOGERROR] == [
        "getFileCRC, can't read the stored fingerprint of %s now; counted as not changed this pass" % (PLAYLIST,)]
    monkeypatch.setattr(raw, '_execute_sql', real)
    assert fingerprint.settings.getFileCRC(PLAYLIST) is True                                   # the edit is seen next pass
    assert fingerprint.settings.getFileCRC(PLAYLIST) is False


def test_getfilecrc_writes_no_error_while_kodi_closes(fingerprint, monkeypatch):
    """Kodi starts to close during a library check: cache.db's _execute_sql leaves without a line (as designed)
    and each playlist's fingerprint read fails. Fails before the fix stage: getFileCRC wrote its ERROR for every playlist
    left in the pass, a false alarm. Still False (not changed) and nothing written."""
    clock = {'t': 1800000000.0}
    closing = FaithfulMonitor(lambda s: clock.update(t=clock['t'] + s), lambda: clock['t'], lambda: 0.0, [])
    assert fingerprint.settings.getFileCRC(PLAYLIST) is True                                   # stored once
    raw = fingerprint.settings.cacheDB.cache
    monkeypatch.setattr(raw.service, 'monitor', closing)
    monkeypatch.setattr(fingerprint.settings, 'monitor', closing)
    fingerprint.plan['text'] = '<smartplaylist>edited</smartplaylist>'
    assert fingerprint.settings.getFileCRC(PLAYLIST) is False
    assert [m for m, level in fingerprint.logged if level == xbmc.LOGERROR] == []


def test_getfilecrc_unchanged_for_a_readable_cache(fingerprint):
    """Behaviour pin (as imports.61/.74): nothing stored counts as changed; same fingerprint is unchanged."""
    assert fingerprint.settings.getFileCRC(PLAYLIST) is True
    assert fingerprint.settings.getFileCRC(PLAYLIST) is False
    fingerprint.plan['missing'] = True
    assert [fingerprint.settings.getFileCRC(PLAYLIST) for _ in range(2)] == [True, True]
    assert [m for m, level in fingerprint.logged if level == xbmc.LOGERROR] == []


# ================================================================ fix 10 (E6): a failed merge writes nothing

CUSTOM_A = 'a' * 32 + '@PseudoTV_Live'
CUSTOM_B = 'b' * 32 + '@PseudoTV_Live'


@pytest.fixture
def channels_file(monkeypatch, tmp_path):
    """A channels.json in tmp_path holding one malformed record (a bare text where a record belongs, as a
    hand edit or a half-repaired file can leave), with the real Channels' log lines recorded."""
    cache = tmp_path / 'cache'
    cache.mkdir()
    monkeypatch.setattr(channels_module.SETTINGS, 'getMYUUID', lambda: 'test-uuid')
    monkeypatch.setattr(channels_module, 'CACHE_LOC', str(cache))
    monkeypatch.setattr(channels_module.PROPERTIES, 'setHasChannels', lambda state=True: None)
    log = Log()
    monkeypatch.setattr(channels_module, 'log', log)
    path = tmp_path / 'channels.json'
    doc = {'uuid': 'u', 'imports': [{'id': 'one', 'name': 'One', 'enabled': True}],
           'channels': [{'id': CUSTOM_A, 'number': 1, 'name': 'A', 'path': ['/x'], 'enabled': True},
                        {'id': 'TVE@one', 'number': 10, 'name': 'TVE', 'type': 'import', 'import_source': 'one'},
                        'a malformed record']}
    path.write_text(json.dumps(doc))
    return types.SimpleNamespace(path=path, log=log)


@pytest.mark.parametrize('role', ['builder', 'channel manager'])
def test_a_merge_that_fails_writes_nothing(channels_file, role):
    """Fails on imports.74: the list as given was written (Builder's copy undid newer edits; the Channel
    Manager's Custom-only list wiped the imported channel)."""
    before = channels_file.path.read_bytes()
    ch = Channels(file=str(channels_file.path), writable=True)
    mine = [{'id': CUSTOM_B, 'number': 2, 'name': 'B', 'path': ['/y'], 'enabled': True}]
    modified = {CUSTOM_B} if role == 'builder' else None
    assert ch.setChannels(mine, modified_ids=modified) is False
    assert channels_file.path.read_bytes() == before
    errors = channels_file.log.at(xbmc.LOGERROR, 'setChannels, the merge failed (')
    assert len(errors) == 1 and errors[0].endswith('); nothing written')
    assert channels_file.log.at(xbmc.LOGWARNING, 'falling back') == []


# ================================================================ fix 11 (E7 + E7b): a library request that fails

@pytest.fixture
def builds(request):
    """test_imports75_dashboard_rows' Builder rig (`build`, imported above so pytest finds it; reached by name
    here so no test argument shadows the import)."""
    return request.getfixturevalue('build')


CID    = 'c' * 32 + '@PseudoTV_Live'
CITEM  = {'id': CID, 'name': 'Uno', 'number': 1}
VFS    = 'videodb://tvshows/titles/'
STORED = {"end": 50, "start": 25, "total": 100}


class _Positions(object):
    """JSONRPC.cache for the requests (the instance's own, over the class's cache.db): the stored playlist
    positions and the cached answers in a dict; each write recorded by name."""

    def __init__(self):
        self.data, self.sets = {}, []

    def get(self, name, checksum=None, versioned=True, **kwargs):
        return copy.deepcopy(self.data.get(name))

    def set(self, name, value, checksum=None, expiration=None, versioned=True, **kwargs):
        self.sets.append(name)
        self.data[name] = copy.deepcopy(value)
        return value


@pytest.fixture
def library(monkeypatch):
    """The REAL JSONRPC.requestList (getDirectory, cacheJSON, sendJSON, autoPagination) over a Kodi whose answers
    come from `answers`, one per request. A channel's position is stored (STORED); log lines and the writes of
    SETTINGS.setCacheSetting (the old crash marker's) are recorded; the error lines' memory starts empty. Its
    service waits on a Kodi-faithful monitor (test_imports74_rpc_cache's rig) and RPC_Delay answers 1, the
    setting's least value in Kodi: sendJSON's pause per request runs on the rig's clock, and a wait Kodi would
    never end (a pause of 0 or less) fails the test (the root stub answers RPC_Delay 0 and its monitor returned
    at once)."""
    import jsonrpc
    state = types.SimpleNamespace(answers=[], sent=[], log=Log(), notices=[], markers=[])
    real_int = jsonrpc.SETTINGS.getSettingInt
    monkeypatch.setattr(jsonrpc.SETTINGS, 'getSettingInt',
                        lambda key, *a, **k: 1 if key == 'RPC_Delay' else real_int(key, *a, **k))

    def execute(request):
        state.sent.append(json.loads(request))
        return json.dumps(state.answers.pop(0))
    monkeypatch.setattr(jsonrpc, 'BUILTIN', types.SimpleNamespace(executeJSONRPC=execute))
    monkeypatch.setattr(jsonrpc, 'log', state.log)
    monkeypatch.setattr(jsonrpc, 'notice', state.notices.append, raising=False)
    monkeypatch.setattr(jsonrpc, '_RPC_ERRORS', loopguard_helpers.Failures(), raising=False)
    monkeypatch.setattr(jsonrpc.SETTINGS, 'setCacheSetting', lambda key, value=None, *a, **k: state.markers.append(key))
    rpc = jsonrpc.JSONRPC(service=types.SimpleNamespace(monitor=kodi_monitor(), jsonQue=set()))
    rpc.cache = _Positions()
    rpc.getEnums = lambda *a, **k: ['title', 'file']
    rpc.autoPagination(CID, VFS, {}, dict(STORED))
    del rpc.cache.sets[:]
    state.mod, state.rpc = jsonrpc, rpc
    return state


def _request(library, limits=None):
    return library.rpc.requestList(CITEM, VFS, 'video', 25, {}, {}, limits or {"end": -1, "start": 0, "total": 0}, {})


def _positions_written(library):
    return [name for name in library.rpc.cache.sets if name.startswith('autoPagination.')]


def test_a_request_that_raises_fails_only_that_request(library, monkeypatch):
    """THE BUG (E7). Fails on imports.74: detectRPCCrash swallowed the error, `items` was never set and the next
    line raised UnboundLocalError; the real cause was never logged."""
    def boom(param, *args, **kwargs):
        raise RuntimeError('library gone')
    monkeypatch.setattr(library.rpc, 'getDirectory', boom)
    assert _request(library) == ([], {"end": 0, "start": 0, "total": 0}, {'message': 'request failed (RuntimeError)'})
    assert library.log.at(xbmc.LOGERROR) == ['JSONRPC: [%s] requestList, the request failed: library gone' % (CID,)]
    assert library.rpc.autoPagination(CID, VFS, {}) == STORED and _positions_written(library) == []


def test_an_error_answer_leaves_the_stored_position(library):
    """THE BUG (E7b). Fails on imports.74: the error answer's empty limits were reset to 0 and stored, so a brief
    error answer from Kodi restarted the channel at episode 1."""
    library.answers.append({'jsonrpc': '2.0', 'id': 'x', 'error': {'code': -32602, 'message': 'Invalid params.'}})
    items, limits, errors = _request(library)
    assert items == [] and errors.get('message') == 'Invalid params.'
    assert library.sent[0]['params']['limits'] == {'start': 50, 'end': 75}      # asked from the stored position
    assert library.rpc.autoPagination(CID, VFS, {}) == STORED and _positions_written(library) == []


def test_an_answer_still_moves_the_position_on(library):
    """Behaviour pin (passes on imports.74 too): a page that was answered moves the stored position on."""
    answered = {'start': 50, 'end': 75, 'total': 100}
    library.answers.append({'result': {'files': [{'file': 'a.mkv', 'label': 'A'}], 'limits': answered}})
    items, limits, errors = _request(library)
    assert [i['file'] for i in items] == ['a.mkv'] and errors == {} and limits == answered
    assert library.rpc.autoPagination(CID, VFS, {}) == answered


def test_no_crash_marker_is_written(library):
    """Fails on imports.74: detectRPCCrash wrote the channel's record to cache.db before and after every page, and
    nothing used it (Tasks.chkCrash logged and cleared it at start-up). Both are gone."""
    library.answers.append({'result': {'files': [], 'limits': {'start': 0, 'end': 0, 'total': 0}}})
    _request(library)
    assert library.markers == []
    assert method_node('jsonrpc.py', 'JSONRPC', 'detectRPCCrash') is None
    assert method_node('tasks.py', 'Tasks', 'chkCrash') is None
    assert 'chkCrash' not in ast.unparse(method_node('tasks.py', 'Tasks', '_host'))


def test_the_builder_asks_a_failed_request_once(builds, library, monkeypatch):
    """The zero limits of a failed request keep buildFileList's reparse (up to MAX_BUILDFILELIST_REPARSE more tries
    while the position says more is left) from asking the same failing request again; the build goes on without
    failing. Fails on imports.74: the build itself failed (UnboundLocalError, an ERROR naming no cause).
    (`builds` comes first: its first import of builder.py makes JSON-RPC calls of its own, before `library`
    puts its stand-in for Kodi's answers in place.)"""
    asked = []

    def boom(param, *args, **kwargs):
        asked.append(param['limits'])
        raise RuntimeError('library gone')
    monkeypatch.setattr(library.rpc, 'getDirectory', boom)
    run = builds([channel(cid=CID, path=[VFS])], rpc=library.rpc)
    assert asked == [{'start': 50, 'end': 75}]
    assert [m for m, level in run.lines if level == xbmc.LOGERROR] == []
    assert run.me.pRequestFailed is True
    assert library.rpc.autoPagination(CID, VFS, {}) == STORED


# ================================================================ fix 12: no bare `except:` left

def test_no_bare_except_is_left_in_the_add_on():
    """Fails on imports.74: 17 bare `except:` (plugin.py, kodi.py, default.py, tasks.py and the AVI, FLV, MKV and
    TS parsers). Every file still parses as Python 3.8."""
    found = []
    for base, _dirs, files in os.walk(ADDON_LIB):
        for name in sorted(files):
            if not name.endswith('.py'): continue
            path = os.path.join(base, name)
            with open(path, encoding='utf-8') as fh: tree = ast.parse(fh.read(), feature_version=(3, 8))
            found += ['%s:%d' % (os.path.relpath(path, ADDON_LIB), n.lineno) for n in ast.walk(tree)
                      if isinstance(n, ast.ExceptHandler) and n.type is None]
    assert found == []


def _handler_names(handler):
    """The exception class names an except clause names (a Name or a dotted Attribute, alone or in a tuple)."""
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return {kind.id if isinstance(kind, ast.Name) else getattr(kind, 'attr', '') for kind in kinds}


def test_no_handler_as_wide_as_a_bare_except():
    """`except BaseException:` or `except SystemExit:` without a re-raise is as wide as a bare except (the 2026-12-05
    review of the tests: TSParser's close handler as BaseException passed the syntax scan above). None in the
    add-on."""
    found = []
    for base, _dirs, files in os.walk(ADDON_LIB):
        for name in sorted(files):
            if not name.endswith('.py'): continue
            path = os.path.join(base, name)
            with open(path, encoding='utf-8') as fh: tree = ast.parse(fh.read(), feature_version=(3, 8))
            found += ['%s:%d' % (os.path.relpath(path, ADDON_LIB), n.lineno) for n in ast.walk(tree)
                      if isinstance(n, ast.ExceptHandler) and n.type is not None
                      and _handler_names(n).intersection({'BaseException', 'SystemExit', 'KeyboardInterrupt'})
                      and not any(isinstance(s, ast.Raise) for s in ast.walk(n))]
    assert found == []


def test_kodis_stop_signal_passes_the_property_notes(monkeypatch):
    """Properties._getTrash runs on every per-thread property read. Fails on imports.74: its bare except swallowed
    the SystemExit Kodi raises to stop the thread, which then went on. Anything else still reads as no notes."""
    import kodi
    props = kodi.Properties()
    monkeypatch.setattr(props, 'getEXTProperty', lambda key, default=None: 'notes')

    def stop(*args, **kwargs):
        raise SystemExit()
    monkeypatch.setattr(kodi.FileAccess, '_decodeString', staticmethod(stop))
    with pytest.raises(SystemExit):
        props._getTrash()

    def damaged(*args, **kwargs):
        raise ValueError('damaged notes')
    monkeypatch.setattr(kodi.FileAccess, '_decodeString', staticmethod(damaged))
    assert props._getTrash() == {}


def _statements(filename, cls, method, pick):
    """The `try` statements of cls.method (resources/lib/<filename>) that `pick` chooses, compiled as they are
    (the file's own path and line numbers): (the statements, all of them as one code object, each one alone)."""
    tries = [n for n in ast.walk(method_node(filename, cls, method)) if isinstance(n, ast.Try) and pick(n)]
    path = os.path.join(ADDON_LIB, filename)
    code = compile(ast.Module(body=tries, type_ignores=[]), path, 'exec')
    alone = [compile(ast.Module(body=[t], type_ignores=[]), path, 'exec') for t in tries]
    return tries, code, alone


def test_plugin_reads_bad_times_as_before_and_lets_kodi_stop_it():
    """plugin.py playLive's five time reads, each `try` statement run as it is: a bad or missing value still reads
    as -1 (behaviour pin), and each of the five, run on its own, lets Kodi's SystemExit through. Fails on
    imports.74: the SystemExit was swallowed there (read as -1)."""
    tries, code, alone = _statements('plugin.py', 'Plugin', 'playLive',
                                     lambda n: ast.unparse(n.handlers[0].body[0]).endswith('= -1'))
    assert len(tries) == 5
    space = {'self': types.SimpleNamespace(sysInfo={'start': '{utc}', 'stop': None, 'now': 'abc'}),
             'fitem': {'start': 'x', 'stop': [1]}}
    exec(code, space)  # noqa: S102 -- the add-on's own statements
    assert (space['start'], space['stop'], space['now']) == (-1, -1, -1)

    def stop(*args):
        raise SystemExit()
    for one in alone:                                                          # each of the five on its own
        with pytest.raises(SystemExit):
            exec(one, dict(space, int=stop))  # noqa: S102


def test_the_library_walk_reads_its_settings_as_before_and_lets_kodi_stop_it():
    """tasks.py chkLibrary's two setting reads, run as they are: a failing read still gives the default (behaviour
    pin), and each of the two, run on its own, lets Kodi's SystemExit through. Fails on imports.74: the SystemExit
    was swallowed there too."""
    tries, code, alone = _statements('tasks.py', 'Tasks', 'chkLibrary',
                                     lambda n: 'SETTINGS.getSettingBool' in ast.unparse(n.body[0]) and len(n.body) == 1)
    assert len(tries) == 2

    def failing(key):
        raise RuntimeError('settings busy')
    space = {'SETTINGS': types.SimpleNamespace(getSettingBool=failing)}
    exec(code, space)  # noqa: S102 -- the add-on's own statements
    assert (space['_show_toast'], space['_skip_music']) == (True, False)

    def stop(key):
        raise SystemExit()
    for one in alone:                                                          # each of the two on its own
        with pytest.raises(SystemExit):
            exec(one, {'SETTINGS': types.SimpleNamespace(getSettingBool=stop)})  # noqa: S102
