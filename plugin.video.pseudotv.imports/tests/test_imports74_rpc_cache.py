# -*- coding: utf-8 -*-
"""imports.74, fixes 7 and 8: what jsonrpc.py keeps in the add-on's cache.

Fix 7 (JSONRPC.cacheJSON, upstream 0a189e3f's intent): sendJSON moves a Kodi error INTO the result
(result = {'error': ...}), so cacheJSON saw a non-empty result and kept the error for the caller's whole
life (stream details: Streamdetails_Cache_Days, 30 days on the box; a directory listing: 15 minutes;
Kodi's type lists: 28 days). An error is now kept at most ERROR_CACHE_LIFE (5 minutes).

Fix 8 (JSONRPC._setRuntime/_getRuntime/_setDuration/_getDuration): the measured lengths were stored with
the add-on version in their check number, so every update threw them all away and the next builds
measured every file again. They are stored without it (versioned=False, as imports.61 did for the
playlist fingerprint), and lengths stored by earlier versions are found at once.

The rig runs the REAL JSONRPC (sendJSON included) over the REAL database-only cache (Settings.cacheDB)
of test_imports74_cache_expiry.cache_rig, with Kodi's JSON-RPC answer given by the test (FakeKodi) and
the clock moved by the test.
"""
import datetime
import json
import types

import pytest

import kodi_faithful
from test_imports74_cache_expiry import V73, V74, cache_rig, kodi_monitor, no_thread_left  # noqa: F401

FILM = '/mnt/x/Film (1972)/Film (1972).mkv'
ERROR_REPLY = {'error': {'code': -32602, 'message': 'Invalid params.'}}


class FakeKodi(object):
    """BUILTIN for sendJSON: answers each request with the next reply in `replies` (a dict, sent back as
    Kodi's JSON text, with Kodi's id and version); `asked` lists the methods asked."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def getInfoLabel(self, key, param='ListItem', default=''):
        return '21.3 (21.3.0) Git:20251006-test' if (key, param) == ('BuildVersion', 'System') else default

    def executeJSONRPC(self, request):
        command = json.loads(request)
        self.asked.append(command['method'])
        reply = dict(self.replies.pop(0) if len(self.replies) > 1 else self.replies[0])
        reply.update({'id': command['id'], 'jsonrpc': '2.0'})
        return json.dumps(reply)


class RigSettings(object):
    """SETTINGS for jsonrpc.py: the box's values of the two settings these calls read."""
    VALUES = {'RPC_Delay': 1, 'Streamdetails_Cache_Days': 30, 'Duration_Type': 1}

    def getSettingInt(self, key):
        return self.VALUES[key]


@pytest.fixture
def rpc(monkeypatch, tmp_path):
    import jsonrpc
    db = cache_rig(monkeypatch, tmp_path, mem=False)            # JSONRPC.cache is Settings.cacheDB
    monkeypatch.setattr(jsonrpc, 'SETTINGS', RigSettings())
    r = jsonrpc.JSONRPC(service=types.SimpleNamespace(monitor=kodi_monitor(), jsonQue=set()))
    r.cache = db.cache

    def kodi(*replies):
        fake = FakeKodi(*replies)
        monkeypatch.setattr(jsonrpc, 'BUILTIN', fake)
        return fake
    return types.SimpleNamespace(mod=jsonrpc, rpc=r, db=db, kodi=kodi)


def _rows(env):
    """Every cache row as (id, seconds it is kept from now on the rig's clock, stored value)."""
    import sqlite3
    from fileaccess import FileAccess
    conn = sqlite3.connect(env.db.raw.dbfile)
    try: rows = conn.execute("SELECT id, expires, data FROM cache").fetchall()
    finally: conn.close()
    now = env.db.stamp(datetime.timedelta(0))
    return [(key, expires - now, FileAccess.loadPICKLE(data)) for key, expires, data in rows]


def _answers(env, method_result_key):
    """The kept JSON-RPC answers whose result holds `method_result_key` ('error', 'filedetails', ...)."""
    return [(key, kept) for key, kept, value in _rows(env)
            if key.startswith('cacheJSON.') and method_result_key in (value or {}).get('result', {})]


def _kept_for(env, key):
    """How long the row `key` is kept from now, in seconds (on the rig's clock)."""
    return [kept for k, kept, _v in _rows(env) if k == key][0]


# === fix 7: an error answer is kept at most 5 minutes =================================================

def test_the_error_life_is_five_minutes(rpc):
    assert rpc.mod.ERROR_CACHE_LIFE == datetime.timedelta(minutes=5)


def test_a_stream_details_error_is_kept_five_minutes_not_thirty_days(rpc):
    """THE BUG. Kodi answers Files.GetFileDetails with an error (a file briefly unreachable). On 38f66b21
    that error was stored for Streamdetails_Cache_Days (30 days on the box)."""
    rpc.kodi(ERROR_REPLY)
    assert rpc.rpc.getStreamDetails(FILM) == {}
    [(key, kept)] = _answers(rpc, 'error')
    assert 0 < kept <= 5 * 60


def test_an_error_is_asked_again_after_five_minutes(rpc):
    """Within the 5 minutes the stored error answers (no new question to Kodi); after them Kodi is asked
    again, and its good answer is kept for its whole life. On 38f66b21 the error kept answering."""
    good = {'result': {'filedetails': {'streamdetails': {'video': [{'duration': 4763}]}}}}
    kodi = rpc.kodi(ERROR_REPLY, good)
    assert rpc.rpc.getStreamDetails(FILM) == {}
    rpc.db.clock.forward(minutes=4)
    assert rpc.rpc.getStreamDetails(FILM) == {} and kodi.asked == ['Files.GetFileDetails']
    rpc.db.clock.forward(minutes=2)
    assert rpc.rpc.getStreamDetails(FILM) == {'video': [{'duration': 4763}]}
    assert kodi.asked == ['Files.GetFileDetails'] * 2
    [(key, kept)] = _answers(rpc, 'filedetails')
    assert kept > 29 * 24 * 3600 and _answers(rpc, 'error') == []


def test_a_directory_error_is_kept_five_minutes_not_fifteen(rpc):
    """getDirectory (Custom channel builds) keeps a listing 15 minutes; an error now 5 at most."""
    kodi = rpc.kodi({'result': {'types': {}}}, ERROR_REPLY)    # getEnums first (its own call), then the listing
    files, limits, errors = rpc.rpc.getDirectory({"directory": "special://profile/playlists/video/X.xsp"})
    assert files == [] and errors == ERROR_REPLY['error']
    assert kodi.asked == ['JSONRPC.Introspect', 'Files.GetDirectory']
    [(key, kept)] = _answers(rpc, 'error')
    assert 0 < kept <= 5 * 60
    [(key, kept)] = _answers(rpc, 'types')                       # Kodi's type list: its 28 days
    assert kept > 27 * 24 * 3600


def test_a_shorter_life_than_five_minutes_stays_shorter(rpc):
    """Behaviour pin (passes on 38f66b21 too): Player.GetViewMode keeps its answers 15 s; an error too
    (min(life, 5 minutes))."""
    rpc.kodi(ERROR_REPLY)
    rpc.rpc.getViewMode()
    [(key, kept)] = _answers(rpc, 'error')
    assert 0 < kept <= 15


def test_a_good_answer_keeps_its_whole_life(rpc):
    """Behaviour pin (passes on 38f66b21 too)."""
    rpc.kodi({'result': {'filedetails': {'streamdetails': {'video': [{'duration': 4763}]}}}})
    rpc.rpc.getStreamDetails(FILM)
    [(key, kept)] = _answers(rpc, 'filedetails')
    assert 29 * 24 * 3600 < kept <= 30 * 24 * 3600


def test_an_empty_answer_is_not_kept(rpc):
    """Behaviour pin (passes on 38f66b21 too): no result and no error: nothing stored, asked again."""
    kodi = rpc.kodi({'result': {}})
    rpc.rpc.getStreamDetails(FILM)
    rpc.rpc.getStreamDetails(FILM)
    assert kodi.asked == ['Files.GetFileDetails'] * 2
    assert _rows(rpc) == []


@pytest.mark.parametrize('method, answer', [('JSONRPC.Ping', 'pong'), ('Settings.SetSettingValue', True),
                                            ('Application.SetVolume', 40)])
def test_a_plain_answer_keeps_its_whole_life(rpc, method, answer):
    """Behaviour pin (passes on 38f66b21 too): Kodi answers some methods with a plain value (a text, true,
    a number), not an object. The error check looks inside an object only: a plain answer comes back as
    Kodi sent it and is kept for the caller's whole life (an hour here). Added after the review of the
    tests: without the isinstance check, `'error' in True` raised TypeError inside cacheJSON and every
    other test still passed."""
    kodi = rpc.kodi({'result': answer})
    param = {'method': method, 'params': {}}
    assert rpc.rpc.cacheJSON(dict(param), datetime.timedelta(hours=1))['result'] == answer
    assert rpc.rpc.cacheJSON(dict(param), datetime.timedelta(hours=1))['result'] == answer
    assert kodi.asked == [method]
    [(key, kept, value)] = _rows(rpc)
    assert key.startswith('cacheJSON.') and value['result'] == answer and 3500 < kept <= 3600


# === fix 8: lengths are stored without the add-on version =========================================

def _md5(path):
    from fileaccess import FileAccess
    return FileAccess._getMD5(path)


def _old_check(version, value):
    """The check number versions before imports.74 stored: the characters of '<version>-<value>' summed."""
    return sum(map(ord, '%s-%s' % (version, value)))


def test_lengths_are_stored_without_a_check_number(rpc):
    """On 38f66b21 both rows carried the version-tied check number."""
    rpc.rpc._setDuration(FILM, {'file': FILM}, 4763)
    rpc.rpc._setRuntime({'file': FILM}, 2661)
    assert rpc.db.row('getDuration.%s' % _md5(FILM))[2] == 0
    assert rpc.db.row('getRuntime.%s' % _md5(FILM))[2] == 0


def test_lengths_survive_an_update(rpc):
    """THE BUG. Measured under imports.74, read under the next version. On 38f66b21 both were gone
    after the update (the duration fell back to the runtime, the runtime to 0)."""
    rpc.rpc._setDuration(FILM, {'file': FILM}, 4763)
    rpc.rpc._setRuntime({'file': FILM}, 2661)
    rpc.db.update('0.8.0+imports.75')
    assert rpc.rpc._getDuration(FILM) == 4763
    assert rpc.rpc._getRuntime({'file': FILM}) == 2661


def test_lengths_stored_by_imports73_are_found_at_once(rpc):
    """The transition: rows written by imports.73 carry imports.73's check number; imports.74 reads them
    straight away (a check number of 0 skips the compare in _getDB), so nothing is measured again."""
    md5 = _md5(FILM)
    expires = rpc.db.stamp(datetime.timedelta(days=20))
    rpc.db.seed('getDuration.%s' % md5, 4763, _old_check(V73, md5), expires)
    rpc.db.seed('getRuntime.%s' % md5, 2661, _old_check(V73, md5), expires)
    assert rpc.db.raw.global_checksum == V74
    assert rpc.rpc._getDuration(FILM) == 4763
    assert rpc.rpc._getRuntime({'file': FILM}) == 2661


def test_a_stored_length_is_used_instead_of_measuring(rpc, monkeypatch):
    """getDuration (the builds' entry point, accurate lengths as on the box) uses the length stored
    before an update instead of opening the file again (the real VideoParser, its MKV reader refusing)."""
    import videoparser
    from parsers import MKVParser
    rpc.rpc._setDuration(FILM, {'file': FILM}, 4763)
    rpc.db.update('0.8.0+imports.75')
    monkeypatch.setattr(videoparser, 'EXTERNAL_PARSER', [])
    monkeypatch.setattr(videoparser.FileAccess, 'exists', staticmethod(lambda p: True))
    monkeypatch.setattr(MKVParser.MKVParser, 'determineLength', lambda self, fn: pytest.fail('measured again'))
    assert rpc.rpc.getDuration(FILM, {'file': FILM, 'runtime': 6300}, accurate=True) == 4763


def test_lengths_still_expire_after_28_days(rpc):
    """Behaviour pin (passes on 38f66b21 too): the 28-day life is unchanged."""
    rpc.rpc._setDuration(FILM, {'file': FILM}, 4763)
    kept = _kept_for(rpc, 'getDuration.%s' % _md5(FILM))
    assert 27 * 24 * 3600 < kept <= 28 * 24 * 3600 + 60
    rpc.db.clock.forward(days=29)
    assert rpc.rpc._getDuration(FILM) == 0


def test_the_four_length_calls_are_version_free():
    """Source check: each of the four passes versioned=False to the cache."""
    import ast
    for name in ('_setRuntime', '_getRuntime', '_setDuration', '_getDuration'):
        node = kodi_faithful.method_node('jsonrpc.py', 'JSONRPC', name)
        calls = [c for c in ast.walk(node) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                 and c.func.attr in ('get', 'set') and ast.unparse(c.func.value) == 'self.cache']
        assert calls and all(any(k.arg == 'versioned' and ast.unparse(k.value) == 'False' for k in c.keywords)
                             for c in calls), name
