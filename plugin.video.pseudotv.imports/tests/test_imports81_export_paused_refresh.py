#   Copyright (C) 2026 madteevee (imports fork)
#
# This file is part of PseudoTV Live.
#
# PseudoTV Live is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""imports.81: PseudoTV gets a fresh Movistar+ guide file when it needs one.

On 2026-12-24 the dashboard said "Movistar+ guide file is 43 hours old". Movistar+ writes its guide file
(addon_data/plugin.video.movistarplus/epg.xml) only when Kodi starts; the daily refresh of imports.59 (S13,
Tasks._maybeRefreshAddonExports) asks it for a new one only while nobody watches, and a PAUSED video counted
as watching (Player.HasMedia): on 12-23 a video sat paused from 01:59 to 22:40 (the CEC add-on pauses on a
TV-off). And the dashboard's ↻ Refresh (POST /imports/refresh.json) only re-read the old file.

  A  a paused player passes the daily refresh after 1 h with no input (EXPORT_MIN_IDLE_PAUSED_S) and the
     screensaver on (replay_helpers.export_due(paused=...)); a playing one still blocks.
  B  ↻ Refresh (export: true) and Kodi's "Refresh imports now" record an export request
     (kick_helpers.EXPORT_REQUEST_PROP, set_kick(key=...)); Tasks._requestExportsNow asks the add-on when
     its file is missing or at least EXPORT_ON_REFRESH_MIN_AGE_S old, whatever plays.
  C  Tasks._watchRequestedExports queues a sync of the import once the new file has stayed the same for
     EXPORT_WATCH_STABLE_S, or gives up after EXPORT_WATCH_TIMEOUT_S with one warning. The daily refresh's
     request is watched the same way (Tasks._watchExport), and a Refresh waits for it. In the service's first
     EXPORT_MIN_UPTIME_S a Refresh waits: the add-on's own start-up export may still be writing.
  D  the dashboard warnings name ↻ Refresh.
  E  their event lines (asked, waits, skipped, sync queued, given up) go through Tasks.notice
     (logger.notice): Kodi's log gets them whatever the add-on's debug setting (log() drops INFO and
     WARNING lines while Debug_Enable is off, as on madteevee).

tasks.py can't be imported under the stubs: its methods are compiled from tasks.py and run on fakes
(test_imports59_export_refresh.py's way), with the real kick_helpers and a dict standing in for PROPERTIES."""

import ast
import os
import re
import textwrap
import threading
import types

import pytest
import xbmc

import globals as globals_mod   # first: the add-on's modules in their own import order
import imports as imports_mod
import kick_helpers
import replay_helpers
from replay_helpers import export_due

HERE  = os.path.dirname(os.path.abspath(__file__))
ADDON_ROOT = os.path.dirname(HERE)
LIB   = os.path.join(ADDON_ROOT, 'resources', 'lib')
H     = 3600
ADDON = 'plugin.video.movistarplus'
ACTION = 'RunPlugin(plugin://plugin.video.movistarplus/?action=export_epg_now)'
METHODS = ('_maybeRefreshAddonExports', '_linkExportImports', '_exporterReady', '_watchExport',
           '_requestExportsNow', '_watchRequestedExports')
NOTICE = 'notice'   # the fake Tasks.notice's level in env.lines
EVENT_METHODS = ('_maybeRefreshAddonExports', '_exporterReady', '_requestExportsNow', '_watchRequestedExports')


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as f:
        return f.read()


def _method(src, name):
    m = re.search(r"(    def %s\(.*?)(?=\n    def |\n    @|\Z)" % re.escape(name), src, re.DOTALL)
    assert m, '%s not found' % name
    return m.group(1)


# ================================================================ export_due (pure)

QUIET = dict(file_age_s=21 * H, uptime_s=16 * 60, screensaver_on=True, since_last_fire_s=None)


def test_constants():
    assert (replay_helpers.EXPORT_MIN_IDLE_PAUSED_S, replay_helpers.EXPORT_ON_REFRESH_MIN_AGE_S,
            replay_helpers.EXPORT_WATCH_STABLE_S, replay_helpers.EXPORT_WATCH_TIMEOUT_S) == (H, H, 10, 600)
    assert replay_helpers.EXPORT_MIN_IDLE_PAUSED_S > replay_helpers.EXPORT_MIN_IDLE_S
    assert kick_helpers.EXPORT_REQUEST_PROP == 'chkImports.export' != kick_helpers.KICK_PROP


@pytest.mark.parametrize('idle_s, due', [(H, True), (H + 60, True), (H - 1, False), (31 * 60, False)])
def test_export_due_paused_needs_an_hour(idle_s, due):
    assert export_due(has_media=True, idle_s=idle_s, paused=True, **QUIET) is due


def test_export_due_playing_still_blocks():
    assert export_due(has_media=True, idle_s=10 * H, paused=False, **QUIET) is False
    assert export_due(has_media=True, idle_s=10 * H, **QUIET) is False     # the old call: no `paused`


def test_export_due_paused_still_needs_the_screensaver_and_the_rest():
    base = dict(QUIET, has_media=True, idle_s=2 * H, paused=True)
    assert export_due(**base) is True
    for over in ({'screensaver_on': False}, {'uptime_s': 899}, {'file_age_s': 20 * H - 1},
                 {'since_last_fire_s': 20 * H - 1}):
        assert export_due(**dict(base, **over)) is False, over


def test_export_due_nothing_loaded_keeps_30_minutes():
    """paused without media can't happen in Kodi; it must not raise the bar for an empty player."""
    assert export_due(has_media=False, idle_s=31 * 60, **QUIET) is True
    assert export_due(has_media=False, idle_s=31 * 60, paused=True, **QUIET) is True


# ================================================================ the rig (shipped methods, fakes)


class _Clock(object):
    def __init__(self, mono, wall):
        self.mono, self.wall = mono, wall

    def monotonic(self):
        return self.mono

    def time(self):
        return self.wall


class _Builtin(object):
    def __init__(self):
        self.bools = {'Player.HasMedia': False, 'Player.Paused': False, 'System.ScreenSaverActive': True,
                      'System.HasAddon(%s)' % ADDON: True, 'System.AddonIsEnabled(%s)' % ADDON: True}
        self.idle = 2 * H
        self.asked = []
        self.fired = []

    def getInfoBool(self, key, param='Library'):
        name = '%s.%s' % (param, key)
        self.asked.append(name)
        return self.bools.get(name, False)

    def getIdle(self):
        self.asked.append('idle')
        return self.idle

    def executebuiltin(self, key, wait=False, delay=False, condition=None):
        self.fired.append(key)
        return True


class _Props(object):
    """PROPERTIES' EXT property calls on a dict (kick_helpers calls them positionally)."""
    def __init__(self):
        self.values = {}

    def getEXTProperty(self, key, default=''):
        return self.values.get(key, default)

    def setEXTProperty(self, key, value):
        self.values[key] = value

    def clrEXTProperty(self, key):
        self.values.pop(key, None)


class _LiteralProps(_Props):
    """Like kodi.py's getEXTProperty: the stored text comes back through literal_eval."""
    def getEXTProperty(self, key, default=''):
        from ast import literal_eval
        value = self.values.get(key, default)
        try: value = literal_eval(value)
        except (ValueError, SyntaxError): pass
        return value


class _Env(object):
    def __init__(self, tmp_path, props=None):
        self.clock = _Clock(mono=10 * H, wall=1800000000)
        self.builtin = _Builtin()
        self.props = props or _Props()
        self.settings = {'export_epg': True}
        folder = tmp_path / 'kodi' / 'addon_data' / ADDON
        folder.mkdir(parents=True)
        self.playlist = str(folder / 'channels.m3u8')
        self.imports = [{'id': 'mp', 'enabled': True, 'm3u_url': '', 'm3u_path': self.playlist}]
        self.channels = [{'id': 'MPLUS@mp', 'import_source': 'mp', 'type': 'import', 'enabled': True,
                          'number': 17, 'catchup': 'default', 'catchup-source': '{catchup-id}',
                          'catchup-days': '7'}]
        self.reads = 0
        self.guide = folder / 'epg.xml'
        self.guide.write_bytes(b'<tv></tv>')
        self.set_file_age(21 * H)
        self.lines = []
        env = self

        class _Channels(object):
            def __init__(self, *a, **k):
                env.reads += 1
            def getImports(self): return list(env.imports)
            def getChannels(self): return list(env.channels)

        class _Addon(object):
            def __init__(self, addon_id):
                assert addon_id == ADDON
            def getSettingBool(self, key):
                return env.settings[key]

        namespace = {'time': self.clock, 'os': os, 'BUILTIN': self.builtin, 'Channels': _Channels,
                     'replay_helpers': replay_helpers, 'xbmcaddon': types.SimpleNamespace(Addon=_Addon),
                     'FileAccess': imports_mod.FileAccess, 'xbmc': xbmc, 'PROPERTIES': self.props,
                     'set_kick': kick_helpers.set_kick, 'take_request': kick_helpers.take_request,
                     'request_text': kick_helpers.request_text,
                     'EXPORT_REQUEST_PROP': kick_helpers.EXPORT_REQUEST_PROP, 'KICK_ALL': kick_helpers.KICK_ALL}
        src = _read(LIB, 'tasks.py')

        class _Tasks(object):
            _imports_started_at = 0.0
            def log(self, msg, level=xbmc.LOGDEBUG): env.lines.append((msg, level))
            def notice(self, msg): env.lines.append((msg, NOTICE))
        for name in METHODS:
            code = compile(textwrap.dedent(_method(src, name)), 'tasks.py:%s' % name, 'exec')
            fn = next(c for c in code.co_consts if isinstance(c, types.CodeType) and c.co_name == name)
            setattr(_Tasks, name, types.FunctionType(fn, namespace))
        self.tasks = _Tasks()

    def set_file_age(self, age_s):
        mtime = self.clock.wall - age_s
        os.utime(str(self.guide), (mtime, mtime))

    def rewrite_guide(self, data=b'<tv><channel id="x"/></tv>'):
        self.guide.write_bytes(data)
        os.utime(str(self.guide), (self.clock.wall, self.clock.wall))

    def advance(self, seconds):
        self.clock.mono += seconds
        self.clock.wall += seconds

    def daily(self):
        self.tasks._maybeRefreshAddonExports()

    def request(self, scope='all'):
        kick_helpers.set_kick(self.props, scope, key=kick_helpers.EXPORT_REQUEST_PROP)
        self.tasks._requestExportsNow()

    def watch(self):
        self.tasks._watchRequestedExports()

    def info(self):
        """The event lines (Tasks.notice: Kodi's log always gets them)."""
        return self.notices()

    def notices(self, text=''):
        return [m for m, lvl in self.lines if lvl == NOTICE and text in m]

    def kick(self):
        return self.props.values.get(kick_helpers.KICK_PROP, '')


@pytest.fixture
def env(tmp_path):
    return _Env(tmp_path)


# ================================================================ A: the daily refresh and a paused player


def test_daily_fires_after_an_hour_paused(env):
    env.builtin.bools.update({'Player.HasMedia': True, 'Player.Paused': True})
    env.builtin.idle = H + 60
    env.daily()
    assert env.builtin.fired == [ACTION]
    assert len(env.info()) == 1 and env.info()[0].endswith('(file 21.0 h old, a video is paused)')


def test_daily_paused_waits_the_hour_before_reading_anything(env):
    env.builtin.bools.update({'Player.HasMedia': True, 'Player.Paused': True})
    env.builtin.idle = H - 1
    env.daily()
    assert env.builtin.fired == [] and env.reads == 0


def test_daily_playing_still_blocks_and_asks_nothing_more(env):
    env.builtin.bools.update({'Player.HasMedia': True, 'Player.Paused': False})
    env.builtin.idle = 10 * H
    env.daily()
    assert env.builtin.fired == [] and env.reads == 0
    assert env.builtin.asked == ['Player.HasMedia', 'Player.Paused'], 'cheapest checks first'


def test_daily_asks_paused_only_with_media_loaded(env):
    env.daily()
    assert env.builtin.fired == [ACTION]
    assert 'Player.Paused' not in env.builtin.asked
    assert env.info()[0].endswith('(file 21.0 h old)')


def test_daily_paused_screensaver_off_blocks(env):
    env.builtin.bools.update({'Player.HasMedia': True, 'Player.Paused': True,
                              'System.ScreenSaverActive': False})
    env.builtin.idle = 10 * H
    env.daily()
    assert env.builtin.fired == []


# ================================================================ B: ↻ Refresh asks the add-on for a new file


def test_refresh_asks_whatever_plays(env):
    env.builtin.bools.update({'Player.HasMedia': True, 'Player.Paused': False, 'System.ScreenSaverActive': False})
    env.builtin.idle = 0
    env.request('all')
    assert env.builtin.fired == [ACTION]
    assert kick_helpers.EXPORT_REQUEST_PROP not in env.props.values, 'the request is taken'
    assert len(env.info()) == 1
    assert 'asked Movistar+ for a fresh guide export (Refresh, file 21.0 h old)' in env.info()[0] and '[mp]' in env.info()[0]
    assert 'Player.HasMedia' not in env.builtin.asked and 'System.ScreenSaverActive' not in env.builtin.asked


def test_refresh_skips_a_file_under_an_hour_old(env):
    env.set_file_age(30 * 60)
    env.request('all')
    assert env.builtin.fired == []
    assert len(env.info()) == 1 and 'only 0.5 h old' in env.info()[0], 'the press leaves a trace'
    env.set_file_age(H)
    env.request('all')
    assert env.builtin.fired == [ACTION], 'one hour is enough'


def test_refresh_asks_for_a_missing_file(env):
    os.unlink(str(env.guide))
    env.request('mp')
    assert env.builtin.fired == [ACTION]
    assert env.info()[0].endswith('(Refresh, file missing)')


@pytest.mark.parametrize('scope, asks', [('mp', True), ('all', True), ('other', False)])
def test_refresh_honours_its_scope(env, scope, asks):
    env.request(scope)
    assert env.builtin.fired == ([ACTION] if asks else [])


def test_refresh_respects_the_addons_own_export_setting(env):
    env.settings['export_epg'] = False
    env.request('all')
    assert env.builtin.fired == []


def test_refresh_never_asks_twice_while_one_waits(env):
    env.request('all')
    env.advance(60)
    env.request('mp')
    assert env.builtin.fired == [ACTION], 'one request per add-on until its file arrives or the watch ends'


def test_no_request_reads_nothing(env):
    env.tasks._requestExportsNow()
    assert env.reads == 0 and env.builtin.fired == [] and env.builtin.asked == []


def test_refresh_counts_as_the_days_refresh(env):
    env.request('all')
    env.advance(replay_helpers.EXPORT_CHECK_INTERVAL_S)
    env.set_file_age(21 * H)                 # even if the file stayed old
    env.daily()
    assert env.builtin.fired == [ACTION], 'the daily refresh does not fire right after a Refresh'


def test_two_imports_of_one_addon_one_request_both_synced(env):
    env.imports.append({'id': 'mp2', 'enabled': True, 'm3u_url': '', 'm3u_path': env.playlist})
    env.channels.append(dict(env.channels[0], id='MPLUS@mp2', import_source='mp2'))
    env.request('all')
    assert env.builtin.fired == [ACTION]
    env.advance(5)
    env.rewrite_guide()
    env.watch()
    env.advance(replay_helpers.EXPORT_WATCH_STABLE_S)
    env.watch()
    assert env.kick() == 'all', 'both imports sync (two ids merge to all)'


# ================================================================ C: the watch


def test_watch_queues_one_sync_once_the_new_file_has_settled(env):
    env.request('mp')
    env.watch()
    assert env.kick() == '', 'nothing written yet'
    env.advance(40)
    env.rewrite_guide()
    env.watch()
    assert env.kick() == ''
    env.advance(replay_helpers.EXPORT_WATCH_STABLE_S - 1)
    env.watch()
    assert env.kick() == '', 'not settled for 10 s yet'
    env.advance(1)
    env.watch()
    assert env.kick() == 'mp'
    assert any('sync queued' in m and '[mp]' in m for m in env.info())
    env.props.values.pop(kick_helpers.KICK_PROP)
    env.advance(60)
    env.watch()
    assert env.kick() == '', 'once only'


def test_watch_waits_while_the_file_keeps_changing(env):
    env.request('mp')
    for i in range(5):
        env.advance(5)
        env.rewrite_guide(b'<tv>' + b'x' * (i + 1) + b'</tv>')
        env.watch()
    assert env.kick() == ''


def test_watch_gives_up_after_ten_minutes_with_one_warning(env):
    env.request('mp')
    env.advance(replay_helpers.EXPORT_WATCH_TIMEOUT_S - 1)
    env.watch()
    assert env.notices('no new guide file') == []
    env.advance(1)
    env.watch()
    assert len(env.notices('no new guide file')) == 1 and '[mp]' in env.notices('no new guide file')[0]
    env.advance(H)
    env.watch()
    assert len(env.notices('no new guide file')) == 1 and env.kick() == ''
    env.request('mp')
    assert env.builtin.fired == [ACTION, ACTION], 'after the watch ends a new Refresh may ask again'


def test_watch_judges_a_file_written_while_a_long_sync_kept_the_poll_away(env):
    env.request('mp')
    env.advance(120)
    env.rewrite_guide()
    env.advance(3 * replay_helpers.EXPORT_WATCH_TIMEOUT_S)     # a long chkImports cycle: no poll meanwhile
    env.watch()
    assert env.kick() == '' and env.notices('kept changing') == [] and env.notices('no new guide file') == [], \
        'first seen now: it still gets its 10 s'
    env.advance(replay_helpers.EXPORT_WATCH_STABLE_S)
    env.watch()
    assert env.kick() == 'mp'


def test_watch_gives_up_on_a_file_that_keeps_changing(env):
    env.request('mp')
    for i in range(replay_helpers.EXPORT_WATCH_TIMEOUT_S // 5 + 2):
        env.advance(5)
        env.rewrite_guide(b'<tv>' + b'x' * (i + 1) + b'</tv>')
        env.watch()
    assert env.kick() == ''
    assert len(env.notices('kept changing')) == 1


def test_watch_from_a_missing_file(env):
    os.unlink(str(env.guide))
    env.request('mp')
    env.advance(30)
    env.watch()
    env.rewrite_guide()
    env.watch()
    env.advance(replay_helpers.EXPORT_WATCH_STABLE_S)
    env.watch()
    assert env.kick() == 'mp'


def test_daily_request_is_watched_and_synced(env):
    env.daily()
    assert env.builtin.fired == [ACTION]
    env.advance(60)
    env.rewrite_guide()
    env.watch()
    env.advance(replay_helpers.EXPORT_WATCH_STABLE_S)
    env.watch()
    assert env.kick() == 'mp', 'the daily request gets the quick sync too'


def test_refresh_waits_for_a_daily_request_still_awaited(env):
    env.daily()
    env.advance(30)
    env.request('mp')
    assert env.builtin.fired == [ACTION], 'no second export while the daily one is awaited'
    assert any('still awaited' in m for m in env.info())


def test_refresh_waits_out_the_start(env):
    """Movistar+'s own start-up export may still be writing: the request stays set for the first 15 minutes."""
    env.tasks._imports_started_at = env.clock.mono - replay_helpers.EXPORT_MIN_UPTIME_S + 60
    env.request('mp')
    env.tasks._requestExportsNow()
    assert env.builtin.fired == [] and env.reads == 0
    assert env.props.values.get(kick_helpers.EXPORT_REQUEST_PROP) == 'mp', 'kept for later'
    waits = [m for m in env.info() if 'waits for the first 15 minutes' in m]
    assert len(waits) == 1, 'logged once'
    env.advance(60)
    env.tasks._requestExportsNow()
    assert env.builtin.fired == [ACTION]


@pytest.mark.parametrize('off', ['setting', 'disabled'])
def test_refresh_says_why_it_asked_nothing(env, off):
    if off == 'setting':
        env.settings['export_epg'] = False
    else:
        env.builtin.bools['System.AddonIsEnabled(%s)' % ADDON] = False
    env.request('all')
    assert env.builtin.fired == []
    assert any('export setting is off: no export asked' in m for m in env.info())


def test_refresh_matches_an_id_that_reads_as_a_number(tmp_path):
    env = _Env(tmp_path, props=_LiteralProps())
    env.imports[0]['id'] = '12_34'
    env.channels[0]['import_source'] = '12_34'
    env.request('12_34')
    assert env.builtin.fired == [ACTION]


def test_request_text_reads_like_the_window_property():
    assert kick_helpers.request_text('12_34') == '1234'
    assert kick_helpers.request_text(1234) == '1234'
    assert kick_helpers.request_text('movistarplus') == 'movistarplus'
    assert kick_helpers.request_text(' all ') == 'all'


def test_watch_does_nothing_without_a_request(env):
    env.watch()
    assert env.builtin.asked == [] and env.lines == []


# ================================================================ requests: kick_helpers, server, dashboard, Kodi's button


def test_set_kick_key_merges_like_the_kick_and_leaves_the_kick_alone():
    props = _Props()
    key = kick_helpers.EXPORT_REQUEST_PROP
    assert kick_helpers.set_kick(props, 'mp', key=key) == ('', 'mp')
    assert kick_helpers.set_kick(props, 'mp2', key=key) == ('mp', 'all')
    assert kick_helpers.KICK_PROP not in props.values
    assert kick_helpers.set_kick(props, 'mp') == ('', 'mp'), 'the default key is still the kick'


def test_take_request_reads_and_clears():
    props = _Props()
    key = kick_helpers.EXPORT_REQUEST_PROP
    assert kick_helpers.take_request(props, key) == ''
    kick_helpers.set_kick(props, 'mp', key=key)
    assert kick_helpers.take_request(props, key) == 'mp'
    assert key not in props.values


def test_take_request_leaves_it_when_the_lock_is_busy(monkeypatch):
    props = _Props()
    key = kick_helpers.EXPORT_REQUEST_PROP
    kick_helpers.set_kick(props, 'mp', key=key)
    monkeypatch.setattr(kick_helpers, 'KICK_LOCK_TIMEOUT', 0.05)
    held = threading.Event()
    done = threading.Event()

    def hold():
        with kick_helpers.KICK_LOCK:
            held.set()
            done.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    try:
        assert held.wait(5)
        assert kick_helpers.take_request(props, key) == '', 'lock busy: try at the next poll'
        assert props.values[key] == 'mp'
    finally:
        done.set()
        t.join(5)


def test_server_refresh_records_an_export_request_only_when_asked():
    src = _read(LIB, 'server.py')
    start = src.index("== '/imports/refresh.json':")
    handler = src[start:src.index('elif self.path', start + 1)]
    assert "if incoming.get('export') is True:" in handler
    assert "set_kick(PROPERTIES, target_id or 'all', key=EXPORT_REQUEST_PROP)" in handler
    assert handler.index("set_kick(PROPERTIES, target_id or 'all')") < handler.index("incoming.get('export')")
    assert re.search(r'from kick_helpers\s+import [^\n]*EXPORT_REQUEST_PROP', src)


def test_dashboard_refresh_button_asks_and_save_does_not():
    html = _read(ADDON_ROOT, 'remotes', 'manager.html')
    refresh = html[html.index('async function refreshOne('):]
    refresh = refresh[:refresh.index('\n    }\n')]
    assert "body: JSON.stringify({uuid: UUID, id: id, target: id || 'all', export: true})" in refresh
    save = html[html.index('// 6. End-of-batch imports refresh'):]
    save = save[:save.index('} catch (e) {}')]
    assert '/imports/refresh.json' in save and 'export' not in save


def test_kodi_refresh_button_records_an_export_request(monkeypatch):
    import utilities
    written = {}
    props = globals_mod.PROPERTIES
    monkeypatch.setitem(vars(props), 'setEXTProperty', lambda key, value: written.__setitem__(key, value))
    monkeypatch.setitem(vars(globals_mod.DIALOG), 'notificationDialog', lambda *a, **k: True)
    utilities.Utilities._runRefreshImports()
    assert written == {kick_helpers.KICK_PROP: 'all', kick_helpers.EXPORT_REQUEST_PROP: 'all'}


def test_wired_into_the_poll_loop_before_the_kick_lock():
    src = _read(LIB, 'tasks.py')
    body = _method(src, '_startImportsThread')
    calls = re.search(r"try:\s*\n\s*self\._requestExportsNow\(\)\s*\n\s*except Exception as e:\s*\n"
                      r"\s*self\.log\([^\n]*export request failed[^\n]*\n\s*try:\s*\n"
                      r"\s*self\._watchRequestedExports\(\)\s*\n\s*except Exception as e:\s*\n"
                      r"\s*self\.log\([^\n]*export watch failed", body)
    assert calls, 'run from the 3-second poll, each inside its own try/except with logging'
    assert calls.start() < body.index('KICK_LOCK.acquire(timeout=KICK_LOCK_TIMEOUT)'), \
        'set_kick takes KICK_LOCK: never from inside the locked section'
    assert body.index('self._maybeRefreshAddonExports()') < calls.start()


# ================================================================ E: the event lines reach Kodi's log


def _calls(name, attr):
    """The self.<attr>(...) calls inside the tasks.py method `name`."""
    node = next(n for n in ast.walk(ast.parse(_read(LIB, 'tasks.py')))
                if isinstance(n, ast.FunctionDef) and n.name == name)
    return [c for c in ast.walk(node) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
            and isinstance(c.func.value, ast.Name) and c.func.value.id == 'self' and c.func.attr == attr]


def test_event_lines_go_through_notice_never_a_dropped_log_level():
    """log() drops INFO and WARNING while Debug_Enable is off (logger.py): those lines would never reach Kodi's
    log on madteevee. The event lines go through Tasks.notice; self.log stays for DEBUG and ERROR only."""
    counts = {}
    for name in EVENT_METHODS:
        for call in _calls(name, 'log'):
            levels = [a.attr for a in call.args[1:] if isinstance(a, ast.Attribute)]
            assert not set(levels) & {'LOGINFO', 'LOGWARNING'}, (name, ast.get_source_segment(_read(LIB, 'tasks.py'), call))
        counts[name] = len(_calls(name, 'notice'))
    assert counts == {'_maybeRefreshAddonExports': 1, '_exporterReady': 1, '_requestExportsNow': 5,
                      '_watchRequestedExports': 3}, counts


def test_tasks_notice_is_logger_notice():
    src = _read(LIB, 'tasks.py')
    body = _method(src, 'notice')
    assert "return notice('%s: %s'%(self.__class__.__name__,msg))" in body
    assert re.search(r'^from logger\s+import notice\b', src, re.M)


def test_unreadable_setting_is_a_notice(env):
    class _Broken(object):
        def __init__(self, addon_id): pass
        def getSettingBool(self, key): raise RuntimeError('unknown setting')
    env.tasks._exporterReady.__globals__['xbmcaddon'] = types.SimpleNamespace(Addon=_Broken)
    env.request('all')
    assert env.builtin.fired == []
    assert len(env.notices('could not read')) == 1 and '_requestExportsNow' in env.notices('could not read')[0]


# ================================================================ D: the warnings


@pytest.mark.parametrize('name', ['LINKS_MSG_UNREADABLE', 'LINKS_MSG_OUTDATED', 'LINKS_MSG_STALE'])
def test_warnings_name_the_refresh_button(name):
    text = getattr(imports_mod, name)
    assert 'Press \u21bb Refresh on this row (it asks %(name)s for a new file) or restart Kodi, ' \
           'and check %(name)s is still logged in.' in text
    assert 'Export channels and EPG now' not in text
