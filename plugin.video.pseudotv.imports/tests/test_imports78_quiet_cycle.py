# -*- coding: utf-8 -*-
"""imports.78: the hourly imports cycle skips its work when nothing can have changed (Q1), the setting that bounds the
skips (Q4) and the two extras (Q5).

  Q1  Tasks.chkImports ran the whole cycle every Imports_Sync_Interval_Minutes (60 on the box): it loaded the
      playlist and the 44 MB guide, ran syncAll and rewrote pseudotv.m3u, pseudotv.xml and channels.json, also in the
      hours when no import was due (each refreshes every 10 hours). Now its quiet-hour check (Tasks._importsCycle, in
      the 'Imports.syncAll' flag, after the Builder re-check and before the load) skips the cycle -- no load, sync,
      commit, render or write -- when all of these hold: no kick; a record of the last complete full cycle of this
      service run; that cycle started less than Imports_Full_Refresh_Hours ago; channels.json the same, each import
      entry's sync results left out (importcfg_helpers.channels_key); the holiday and renderers.render_inputs() the
      same; pseudotv.m3u, pseudotv.xml and show_pictures.json the same on disk (inode, size, mtime_ns); and no import
      due by the sync's own gate (Imports.importsDue, the dry run, with the guide self-heal asked against the
      coverage recorded from the guide written). The record is set only when both files were written, with the
      cycle's start as its time, and cleared when a full cycle starts.
  Q4  Imports_Full_Refresh_Hours: an integer slider 1-12, default 3, under the auto-sync interval and hidden while
      auto-sync is off; checks_helpers.full_refresh_seconds clamps what is read.
  Q5  (a) chkImports lets the per-import results go before the renders (del results); (b) XMLTVS.cleanChannels keeps
      the channels in the order it is given (the original project's set-membership version, upstream 54f5a10b).

The rig runs the SHIPPED Tasks.chkImports and its helpers (compiled from tasks.py, which can't be imported under the
stubs) over the real Channels (a channels.json on disk), the real M3U and XMLTVS loads (read through
kodi_faithful.FaithfulFile), the real Imports.syncAll and syncOne (only the download is a stand-in: it serves
generated playlists and guides for three imports shaped like the box's), the real renderers and write_atomic, and
kodi.Properties over kodi_faithful.FaithfulWindows. Log levels are Kodi 21.3's (KODI_LOG). Its clock moves only when
a test moves it. No address, URL or credential is used: the import addresses are '.invalid' names without a scheme,
which only the download stand-in reads.

Each test named "Behaviour pin" holds on 288d1b4c too (the live code before this release; the proof run executes it
there); each "Fails on 288d1b4c" needs what imports.78 adds, for the reason it gives.
"""
import ast
import calendar
import json
import os
import shutil
import subprocess
import sys
import time
import types
import weakref
import xml.etree.ElementTree as ET

import pytest
import xbmc
import xbmcgui
import xbmcvfs

import channels as channels_mod
import clock_helpers
import imports as imports_mod
import importcfg_helpers
import kodi
import m3u as m3u_mod
import picture_helpers
import renderers
import replay_helpers
import seasonal
import xmltvs as xmltvs_mod
from fileaccess import FileAccess
from imports import Imports
from kick_helpers import RENDER_ONLY_KICK, set_kick
from kodi_faithful import (ADDON_LIB, KODI_LOG, FaithfulWindows, compile_method, install_files, install_windows,
                           lib_source, lib_strings, method_node)

checks_helpers = pytest.importorskip('checks_helpers')
REAL_M3U = m3u_mod.M3U                                  # before any rig puts its own in place

HOUR, DAY = 3600, 86400
T0       = calendar.timegm((2026, 12, 11, 2, 0, 0))    # the first cycle of the rig's day (03:00 in Madrid)
INFO     = KODI_LOG['LOGINFO']
WARNING  = KODI_LOG['LOGWARNING']
ERROR    = KODI_LOG['LOGERROR']
ADDON_ID = 'plugin.video.pseudotv.imports'
HOST     = 'box.invalid:50002'                         # Remote_Host (a reserved name: no real address)
# Kodi's special:// form of the rig's box folder (User_Folder's default on the box is
# special://profile/addon_data/plugin.video.pseudotv.imports/cache)
SPECIAL_ROOT = 'special://profile/addon_data/plugin.video.pseudotv.imports'
SLUG     = '@PseudoTV_Live'
CUSTOM   = tuple(c * 32 + SLUG for c in 'abc')         # three Custom channels
LANG     = 'es'
# The three imports, shaped like the box's (each refreshes every 600 minutes): 'mp' sends download markers (an
# unchanged playlist or guide answers 304, the guide then comes from its cache file), 'eb' and 'au' send none (always
# a full download). Their guides reach `ahead` seconds past the download; 'au''s runs out a few hours after each sync,
# so the guide self-heal (asked against the recorded coverage on a quiet hour) brings it back.
IMPORTS  = {'mp': dict(start=100, markers=True, ahead=2 * DAY),
            'eb': dict(start=200, markers=False, ahead=2 * DAY),
            'au': dict(start=300, markers=False, ahead=5 * HOUR)}
SOURCE_CHANNELS = ('A', 'B', 'C')
SLOT     = 2 * HOUR                                    # an imported show lasts two hours, a Custom one one hour
BACK     = int(3.5 * DAY)                              # every guide starts 3.5 days back: the 3-day age cut bites


# ================================================================ generated sources and files

def ts(epoch):
    """XMLTV time, +0000."""
    return time.strftime('%Y%m%d%H%M%S', time.gmtime(epoch)) + ' +0000'


def source_playlist(iid):
    """The import's playlist: three channels; the stream addresses are plugin paths (no web address)."""
    lines = ['#EXTM3U']
    for name in SOURCE_CHANNELS:
        lines.append('#EXTINF:-1 tvg-id="%s.%s" tvg-name="Chan %s %s" tvg-logo="" group-title="%s",Chan %s %s'
                     % (name, iid, iid, name, iid.upper(), iid, name))
        lines.append('plugin://plugin.video.example/?play=%s&src=%s' % (name, iid))
    return ('\n'.join(lines) + '\n').encode('utf-8')


def guide_version(iid, at):
    """The source guide changes every six hours (its download marker with it)."""
    return int(at // (6 * HOUR))


def source_guide(iid, at, ahead):
    """The import's guide as its source publishes it at `at`: two-hour shows from 3.5 days back to `ahead` seconds past
    the start of the six-hour version it belongs to."""
    base = guide_version(iid, at) * 6 * HOUR
    first = (base - BACK) // SLOT * SLOT
    last = base + ahead
    parts = ['<?xml version="1.0" encoding="UTF-8"?><tv>']
    for name in SOURCE_CHANNELS:
        parts.append('<channel id="%s.%s"><display-name>Chan %s %s</display-name><icon src="logos/%s-%s.png" />'
                     '</channel>' % (name, iid, iid, name, iid, name))
    for name in SOURCE_CHANNELS:
        for start in range(first, last, SLOT):
            parts.append('<programme start="%s" stop="%s" channel="%s.%s"><title>%s %s %d</title>'
                         '<desc>Episode %d</desc></programme>' % (ts(start), ts(start + SLOT), name, iid, iid, name,
                                                                  start, guide_version(iid, at)))
    parts.append('</tv>')
    return ''.join(parts).encode('utf-8')


def custom_station(cid, number):
    station = dict(m3u_mod.M3U_TEMP)
    station.update(id=cid, number=number, name='My Channel %d' % number, logo='', group=['Custom'],
                   url='plugin://%s/?mode=live&chid=%s' % (ADDON_ID, cid[:32]))
    return station


def custom_programmes(cid, number, around):
    """One-hour shows from four days back to a day ahead of `around`."""
    first = (around - 4 * DAY) // HOUR * HOUR
    return [{'channel': cid, 'start': ts(s), 'stop': ts(s + HOUR), 'title': [('Custom %d at %d' % (number, s), LANG)],
             'desc': [('A show', LANG)]} for s in range(first, around + DAY, HOUR)]


def import_entry(iid, **over):
    cfg = {'id': iid, 'name': 'Provider %s' % iid.upper(), 'enabled': True,
           'm3u_url': '%s.invalid/playlist.m3u' % iid, 'epg_url': '%s.invalid/guide.xml' % iid,
           'start_num': IMPORTS[iid]['start'], 'refresh_interval_min': 600, 'respect_source_numbers': False,
           'rediscover_deleted': False, 'detect_placeholder_pictures': False, 'tombstones': []}
    cfg.update(over)
    return cfg


def custom_record(cid, number):
    return {'id': cid, 'number': number, 'name': 'My Channel %d' % number, 'path': ['/library/%d' % number],
            'enabled': True, 'group': ['Custom'], 'logo': ''}


class Clock(object):
    """A module's `time` with time() on the rig's clock (everything else the real module)."""

    def __init__(self, now):
        self.now = now

    def time(self):
        return float(self.now)

    def __getattr__(self, name):
        return getattr(time, name)


class TasksSettings(object):
    """tasks.py's SETTINGS for the quiet-hour check: the one setting it reads (an integer, as Kodi gives it)."""

    def __init__(self):
        self.values = {'Imports_Full_Refresh_Hours': 3}
        self.reads = []

    def getSettingInt(self, key):
        self.reads.append(key)
        value = self.values[key]
        if isinstance(value, Exception):
            raise value
        return value


class TasksSelf(object):
    """A Tasks object for the compiled methods: tasks.py's class default for the record (pinned in the source by
    test_the_record_starts_empty_in_each_service_run), no service, the log recorded."""
    _importsLastFull = None
    service = None

    def __init__(self, rig):
        self.rig = rig

    def log(self, msg, level=KODI_LOG['LOGDEBUG']):
        self.rig.lines.append((msg, level))


# The Tasks methods the cycle runs, compiled from tasks.py where it has them (288d1b4c has only the first two).
TASKS_METHODS = ('chkImports', '_keepImportsKick', '_importsCycle', '_importsFullReason', '_importsFileStates',
                 '_importsCycleDone')


class Rig(object):
    """One service run's imports cycle on files in tmp_path (see the module docstring). rig.cycle(...) runs the
    shipped chkImports once and returns what it did."""

    def __init__(self, monkeypatch, tmp_path, now=T0, ahead=None, special=False):
        self.mp, self.tmp = monkeypatch, tmp_path
        self.special = special          # tasks.py's paths as Kodi gives them on the box (special://, see namespace)
        self.root = tmp_path / 'box'
        self.user, self.cache = self.root / 'user', self.root / 'cache'
        self.m3u, self.xml = self.user / 'pseudotv.m3u', self.user / 'pseudotv.xml'
        self.chans = self.user / 'channels.json'
        self.pictures = self.cache / picture_helpers.VERDICTS_FILE
        self.clock = Clock(now)
        self.lines, self.ilines, self.fetches = [], [], []
        self.constructed, self.writes, self.rendered = [], [], []
        self.holiday = 'Winter'
        self.ahead = dict((iid, shape['ahead']) for iid, shape in IMPORTS.items())
        self.ahead.update(ahead or {})
        self.write_answer = {}          # {path: what write_atomic answers instead of writing} for the failure tests
        self.render_answer = {}         # {'m3u' / 'xml': what the render answers instead}
        self.on_render = None           # called at render_m3u (the weakref test)
        self.after_write = None         # called with the path after each write_atomic (a file taken away after it)
        self.stat_error = {}            # {real path: the exception tasks.py's os.stat raises for it}
        self.sync_hook = None           # called in syncAll before the real one (exception / slow-cycle tests)
        self.results_ref = None
        self.extra = {}                 # {import id: bytes of programme elements added to its source guide}
        self._patch()
        self.tasks = self.new_service_run()

    # ---------------------------------------------------------------- set-up

    def _patch(self):
        mp = self.mp
        for name, level in KODI_LOG.items():
            mp.setattr(xbmc, name, level, raising=False)
        self.windows = FaithfulWindows()
        install_windows(mp, self.windows, xbmcgui)
        self.windows.Window(10000).setProperty('%s.Remote_Host' % ADDON_ID, HOST)
        self.windows.Window(10000).setProperty('%s.Instance_Name' % ADDON_ID, 'Rig')   # no 'name this device' dialog
        self.props = kodi.Properties()
        install_files(mp, xbmcvfs)
        # Kodi's special:// translation for the rig's box (xbmcvfs.translatePath gives the absolute real path; the
        # stubs' own mapping points elsewhere): SPECIAL_ROOT is the box folder.
        real_translate = xbmcvfs.translatePath
        mp.setattr(xbmcvfs, 'translatePath', lambda path: path.replace(SPECIAL_ROOT, str(self.root), 1)
                   if isinstance(path, str) and path.startswith(SPECIAL_ROOT) else real_translate(path))
        # the clock: imports.py's gate and sync, the guide load's age cut, the guide header, the quiet-hour check
        mp.setattr(imports_mod, 'time', self.clock)
        mp.setattr(renderers, 'time', self.clock)
        mp.setattr(xmltvs_mod, 'time', self.clock)
        mp.setattr(clock_helpers, 'now', lambda: float(self.clock.now))
        mp.setattr(xmltvs_mod, 'MIN_GUIDEDAYS', 3)        # the box's Min_Days (the stubs give 1)
        mp.setattr(seasonal.Seasonal, 'getHoliday', lambda me, *a, **k: {'name': self.holiday})
        # the paths
        mp.setattr(imports_mod, 'CACHE_LOC', str(self.cache))
        mp.setattr(imports_mod, 'M3UFLEPATH', str(self.m3u))
        mp.setattr(imports_mod, 'XMLTVFLEPATH', str(self.xml))
        mp.setattr(channels_mod, 'CACHE_LOC', str(self.cache))
        mp.setattr(channels_mod, 'CHANNELFLEPATH', str(self.chans))
        mp.setattr(channels_mod.SETTINGS, 'getMYUUID', lambda: 'test-uuid')
        mp.setattr(channels_mod.PROPERTIES, 'setHasChannels', lambda state=True: state)
        rig = self

        class RigM3U(m3u_mod.M3U):
            def __init__(self, file=None, writable=False):
                rig.constructed.append('M3U')
                super(RigM3U, self).__init__(file=str(rig.m3u), writable=writable)

        class RigXMLTVS(xmltvs_mod.XMLTVS):
            def __init__(self, file=None, writable=False, m3u=None, load=True):
                rig.constructed.append('XMLTVS')
                super(RigXMLTVS, self).__init__(file=str(rig.xml), writable=writable, m3u=m3u, load=load)
        mp.setattr(m3u_mod, 'M3U', RigM3U)
        mp.setattr(xmltvs_mod, 'XMLTVS', RigXMLTVS)
        # the sync: its gate settings as on the box (scope main_m3u, the aggressive curve, never abandon), no logo
        # downloads, no retry jitter; its log recorded
        real_int, real_bool = imports_mod.SETTINGS.getSettingInt, imports_mod.SETTINGS.getSettingBool
        ints = {'Imports_Disk_Presence_Scope': 0, 'Imports_Failure_Retry_Curve': 1, 'Imports_Failure_Abandon_Hours': 0}
        mp.setattr(imports_mod.SETTINGS, 'getSettingInt',
                   lambda key, *a, **k: ints[key] if key in ints else real_int(key, *a, **k))
        mp.setattr(imports_mod.SETTINGS, 'getSettingBool',
                   lambda key, *a, **k: False if key == 'Imports_Cache_Logos' else real_bool(key, *a, **k))
        mp.setattr(imports_mod.random, 'randint', lambda a, b: 0)
        mp.setattr(Imports, 'log', lambda me, msg, level=None: rig.ilines.append((msg, level)))
        mp.setattr(Imports, 'fetchSource', lambda me, url, etag=None, last_modified=None, **k: rig.fetch(url, etag))
        real_sync = Imports.syncAll

        def syncAll(me, force_scope=None):
            rig.constructed.append('syncAll')
            if rig.sync_hook is not None:
                rig.sync_hook(rig)
            results = _Results(real_sync(me, force_scope=force_scope))
            rig.results_ref = weakref.ref(results)
            return results
        mp.setattr(Imports, 'syncAll', syncAll)
        imports_mod._GUIDE_SELFHEAL_LAST.clear()
        self.tasks_settings = TasksSettings()

    def _render_m3u(self, data):
        self.rendered.append('m3u')
        if self.on_render is not None:
            self.on_render(self)
        if 'm3u' in self.render_answer:
            return self.render_answer['m3u']
        return renderers.render_m3u(data)

    def _render_xmltv(self, data, refused=None):
        self.rendered.append('xml')
        if 'xml' in self.render_answer:
            return self.render_answer['xml']
        if refused is None:                     # as chkImports called it before imports.78 (the proof run)
            return renderers.render_xmltv(data)
        return renderers.render_xmltv(data, refused=refused)

    def _write_atomic(self, path, content, **kw):
        if path in self.write_answer:
            self.writes.append((path, self.write_answer[path]))
            return self.write_answer[path]
        done = renderers.write_atomic(path, content, **kw)
        self.writes.append((path, done))
        if self.after_write is not None:
            self.after_write(self, path)
        return done

    def task_path(self, path):
        """A rig file's path as tasks.py's names give it: the real path, or with `special` Kodi's special:// form."""
        if not self.special:
            return str(path)
        return SPECIAL_ROOT + str(path)[len(str(self.root)):]

    def namespace(self):
        """tasks.py's module names the compiled methods read. With `special`, the three paths are Kodi's special://
        ones, as on the box (User_Folder's default), which FileAccess._localPath translates."""
        return dict(PROPERTIES=self.props, Channels=channels_mod.Channels, xbmc=xbmc, set_kick=set_kick,
                    M3UFLEPATH=self.task_path(self.m3u), XMLTVFLEPATH=self.task_path(self.xml),
                    CACHE_LOC=self.task_path(self.cache),
                    render_m3u=self._render_m3u, render_xmltv=self._render_xmltv, write_atomic=self._write_atomic,
                    GUIDE_SIZE_LIMIT=renderers.GUIDE_SIZE_LIMIT, time=self.clock, SETTINGS=self.tasks_settings,
                    checks_helpers=checks_helpers, importcfg_helpers=importcfg_helpers, renderers=renderers,
                    replay_helpers=replay_helpers, picture_helpers=picture_helpers, FileAccess=FileAccess,
                    os=_RigOS(self))

    def new_service_run(self):
        """A new Tasks object (a service restart): no record."""
        tasks = TasksSelf(self)
        g = self.namespace()
        for name in TASKS_METHODS:
            if method_node('tasks.py', 'Tasks', name) is not None:
                setattr(tasks, name, types.MethodType(compile_method('tasks.py', 'Tasks', name, **g), tasks))
        return tasks

    # ---------------------------------------------------------------- the download

    def fetch(self, url, etag=None):
        """Imports.fetchSource's stand-in: '<import id>.invalid/playlist.m3u' or '.../guide.xml'."""
        iid, _sep, what = url.partition('.invalid/')
        self.fetches.append((iid, what, etag))
        answer = {'status': 200, 'content': None, 'etag': None, 'last_modified': None, 'error': None}
        markers = IMPORTS[iid]['markers']
        if what == 'playlist.m3u':
            tag = 'p1' if markers else None
            if markers and etag == tag:
                answer['status'] = 304
            else:
                answer.update(content=source_playlist(iid), etag=tag)
        else:
            tag = 'g%d' % guide_version(iid, self.clock.now) if markers else None
            if markers and etag == tag:
                answer['status'] = 304
            else:
                guide = source_guide(iid, self.clock.now, self.ahead[iid])
                if iid in self.extra:
                    guide = guide.replace(b'</tv>', self.extra[iid] + b'</tv>')
                answer.update(content=guide, etag=tag)
        return answer

    # ---------------------------------------------------------------- the box

    def build(self, last_syncs=None):
        """The files of a box whose imports have synced before: Custom channels in channels.json, pseudotv.m3u and
        pseudotv.xml; the imports listed, never synced; then one kick cycle per import at the times given
        ({id: epoch}, the default staggers them as on the box), so each import's records, slice and cache come from
        a real sync. Then the clock is at T0 and the service starts again (no record)."""
        self.user.mkdir(parents=True)
        self.cache.mkdir(parents=True)
        records = [custom_record(cid, n + 1) for n, cid in enumerate(CUSTOM)]
        doc = {'uuid': 'test-uuid', 'channels': records, 'imports': [import_entry(iid) for iid in IMPORTS]}
        self.chans.write_text(json.dumps(doc, indent=4))
        stations = [custom_station(cid, n + 1) for n, cid in enumerate(CUSTOM)]
        self.m3u.write_text(renderers.render_m3u({'stations': stations, 'recordings': []}))
        channels = [{'id': cid, 'display-name': [('My Channel %d' % (n + 1), LANG)]} for n, cid in enumerate(CUSTOM)]
        programmes = [p for n, cid in enumerate(CUSTOM) for p in custom_programmes(cid, n + 1, T0)]
        self.xml.write_bytes(renderers.render_xmltv({'channels': channels, 'recordings': [], 'programmes': programmes}))
        if last_syncs is None:
            last_syncs = {'mp': T0 - int(9.5 * HOUR), 'eb': T0 - 4 * HOUR, 'au': T0 - HOUR}
        first = True
        for iid, at in sorted(last_syncs.items(), key=lambda item: item[1]):
            self.clock.now = at
            self.cycle('all' if first else iid)
            first = False
        # the show pictures file, as on the box (6,881 bytes there): a "real pictures" result for each imported
        # channel, which hides nothing (the checks are off) and which no sync changes
        records = [r for r in self.doc()['channels'] if r.get('import_source')]
        self.pictures.write_text(json.dumps(dict((r['id'], picture_helpers.make_verdict(False, T0 - DAY, 8))
                                                 for r in records), indent=4))
        self.clock.now = T0
        self.tasks = self.new_service_run()
        self.clear()

    def clear(self):
        del self.lines[:], self.ilines[:], self.fetches[:], self.constructed[:], self.writes[:], self.rendered[:]

    def cycle(self, force_scope=None, at=None):
        """One run of the shipped chkImports (the imports thread's call); `at` moves the clock first."""
        if at is not None:
            self.clock.now = at
        self.clear()
        self.tasks.chkImports(force_scope=force_scope)
        return self

    # ---------------------------------------------------------------- what a cycle did

    def skipped(self):
        return self.constructed == [] and self.writes == [] and self.rendered == []

    def full(self):
        return self.constructed[:3] == ['M3U', 'XMLTVS', 'syncAll']

    def said(self, prefix, level=INFO):
        return [m for m, lvl in self.lines if m.startswith(prefix) and lvl == level]

    def reason(self):
        found = self.said('chkImports, full cycle: ') + self.said('chkImports, full cycle: ', WARNING)
        assert len(found) == 1, self.lines
        return found[0][len('chkImports, full cycle: '):]

    def record(self):
        return self.tasks._importsLastFull

    def ext(self, key):
        return self.windows.get('%s.%s' % (ADDON_ID, key))

    def states(self):
        """(inode, size, mtime_ns) of the four files the cycle may write."""
        out = {}
        for path in (self.m3u, self.xml, self.chans, self.pictures):
            try:
                found = os.stat(str(path))
            except FileNotFoundError:
                out[path.name] = None
                continue
            out[path.name] = (found.st_ino, found.st_size, found.st_mtime_ns)
        return out

    def doc(self):
        return json.loads(self.chans.read_text())

    def edit_doc(self, change):
        """Change channels.json as another writer does: a new file put in place."""
        doc = self.doc()
        change(doc)
        tmp = self.chans.with_name('channels.json.tmp')
        tmp.write_text(json.dumps(doc, indent=4))
        os.replace(str(tmp), str(self.chans))

    def replace_file(self, path, content=None, keep_mtime=False):
        """Another writer's complete render put in place (os.replace: a new inode); by default the same bytes."""
        before = os.stat(str(path))
        tmp = path.with_name(path.name + '.other')
        tmp.write_bytes(path.read_bytes() if content is None else content)
        if keep_mtime:
            os.utime(str(tmp), ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(str(tmp), str(path))


class _Results(dict):
    """syncAll's results as chkImports gets them (a dict that a weak reference can follow)."""


class _RigOS(object):
    """tasks.py's `os` for the compiled methods: the real module, except that os.stat raises what rig.stat_error
    holds for a path (a file the add-on may not read)."""

    def __init__(self, rig):
        self._rig = rig

    def stat(self, path, *args, **kwargs):
        error = self._rig.stat_error.get(path)
        if error is not None:
            raise error
        return os.stat(path, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(os, name)


def make_rig(monkeypatch, tmp_path, built=True, **kw):
    rig = Rig(monkeypatch, tmp_path, **kw)
    if built:
        rig.build()
    return rig


# The quiet box: no import due before T0 + 7 h (each synced 1-3 h before T0, every guide two days ahead).
QUIET_SYNCS = {'mp': T0 - HOUR, 'eb': T0 - 2 * HOUR, 'au': T0 - 3 * HOUR}
SKIP_LINE   = 'chkImports, skipped: nothing can have changed since the full cycle '
CHANGED     = 'the playlist, the guide or the show pictures file changed on disk'
FAVORITE    = b' favorite="False"'


def quiet_rig(monkeypatch, tmp_path, special=False):
    """The quiet box after a service start: the first cycle (T0) is full, the second (T0 + 1 h) is skipped."""
    rig = Rig(monkeypatch, tmp_path, ahead={'au': 2 * DAY}, special=special)
    rig.build(QUIET_SYNCS)
    rig.cycle(at=T0)
    first_full = rig.full()
    first_reasons = [m for m, _lvl in rig.lines if m.startswith('chkImports, full cycle: ')]
    rig.cycle(at=T0 + HOUR)
    assert rig.skipped(), ('the second cycle, with nothing changed, did the full work', rig.constructed)
    assert first_full and first_reasons == ['chkImports, full cycle: no complete full cycle yet in this service run']
    return rig


def guide_parts(data):
    """(header without its date, channels, [(stop epoch, programme)]) of a written guide, each element as text."""
    root = ET.fromstring(data)  # noqa: S314 -- the rig's own guide
    head = dict(root.attrib)
    head.pop('date', None)
    for element in root:
        element.tail = None         # the layout after it (the last one's differs)
    channels = [ET.tostring(c) for c in root.findall('channel')]
    programmes = [(replay_helpers.xmltv_to_epoch(p.get('stop')), ET.tostring(p)) for p in root.findall('programme')]
    return head, channels, programmes


def playlist_read(rig, data):
    """The stations of a playlist as the add-on reads it: the real M3U load (M3U._load and cleanSelf) of `data`."""
    path = rig.tmp / 'read.m3u'
    path.write_bytes(data)
    try:
        return REAL_M3U(file=str(path)).M3UDATA['stations']
    finally:
        path.unlink()


def forced_full(rig):
    """What a full cycle writes at the rig's present, made on a copy of the box (the live box is moved aside and back,
    so its files keep their inodes and times): a new service run's first cycle (no record, no kick), with the live
    self-heal slots and window properties, which are put back afterwards. Returns the namespace of the copy's
    playlist and guide bytes, channels.json, its downloads and what it ran."""
    live = rig.root.with_name('box-live')
    os.rename(str(rig.root), str(live))
    slots = dict(imports_mod._GUIDE_SELFHEAL_LAST)
    windows = dict((wid, dict(props)) for wid, props in rig.windows.maps.items())
    saved = rig.tasks
    try:
        shutil.copytree(str(live), str(rig.root))
        rig.tasks = rig.new_service_run()
        rig.cycle()
        out = types.SimpleNamespace(m3u=rig.m3u.read_bytes(), xml=rig.xml.read_bytes(), doc=rig.doc(),
                                    fetches=list(rig.fetches), constructed=list(rig.constructed),
                                    writes=[done for _path, done in rig.writes])
    finally:
        rig.tasks = saved
        shutil.rmtree(str(rig.root), ignore_errors=True)
        os.rename(str(live), str(rig.root))
        imports_mod._GUIDE_SELFHEAL_LAST.clear()
        imports_mod._GUIDE_SELFHEAL_LAST.update(slots)
        for wid, props in rig.windows.maps.items():
            props.clear()
            props.update(windows.get(wid, {}))
    return out


def same_as_a_full_cycle(rig, hour, synced):
    """The files on disk are what a full cycle would write now, apart from the guide's header date and the shows the
    3-day age cut drops now (each with a stop more than 3 days back): byte for byte for the playlist, element for
    element and in order for the guide, and channels.json the same. The full cycle downloads nothing (no import was
    due). `synced`: the files were written by a cycle that synced an import. Such a cycle writes the synced import's
    stations as the sync built them, without the attributes the playlist load fills in with their default (M3U_TEMP's
    favorite False), and its guide last; the next full cycle's load sorts the guide and its rewrite adds those
    attributes. So then the playlist must read back the same through the add-on's own reader and differ only by those
    attributes, and the guide must hold the same elements. Returns how many shows the age cut drops now."""
    full = forced_full(rig)
    assert full.constructed[:3] == ['M3U', 'XMLTVS', 'syncAll'] and full.writes == [True, True], hour
    assert full.fetches == [], (hour, full.fetches)
    assert rig.doc() == full.doc, hour
    live_m3u = rig.m3u.read_bytes()
    if synced and live_m3u != full.m3u:
        assert live_m3u.replace(FAVORITE, b'') == full.m3u.replace(FAVORITE, b''), hour
        assert live_m3u.count(FAVORITE) < full.m3u.count(FAVORITE), hour
        assert playlist_read(rig, live_m3u) == playlist_read(rig, full.m3u), hour
    else:
        assert live_m3u == full.m3u, hour
    head, channels, programmes = guide_parts(rig.xml.read_bytes())
    head_full, channels_full, programmes_full = guide_parts(full.xml)
    cut = rig.clock.now - 3 * DAY
    kept = [p for stop, p in programmes if stop is None or stop >= cut]
    programmes_full = [p for _stop, p in programmes_full]
    assert head == head_full, hour
    if synced:
        channels, channels_full, kept, programmes_full = sorted(channels), sorted(channels_full), sorted(kept), sorted(
            programmes_full)
    assert channels == channels_full, hour
    assert programmes_full == kept, hour
    return len(programmes) - len(kept)


def run_day(monkeypatch, tmp_path, events=None, check=True):
    """The box for 24 hours from T0 (a service start), one cycle an hour; events {hour: change(rig)} happen just
    before that hour's cycle (a change may return a kick). Returns (rig, [(hour, 'full' or 'skip', why, downloads,
    shows the age cut dropped)]); with check, every hour's files are compared with a full cycle's."""
    rig = make_rig(monkeypatch, tmp_path)
    day, synced = [], True        # build() ended with a sync
    for hour in range(24):
        rig.clock.now = T0 + hour * HOUR
        kick = (events or {}).get(hour, lambda r: None)(rig)
        rig.cycle(kick)
        if rig.full():
            assert [done for _path, done in rig.writes] == [True, True], hour
            reasons = [m for m, _lvl in rig.lines if m.startswith('chkImports, full cycle: ')]
            what, why = 'full', reasons[0][len('chkImports, full cycle: '):] if reasons else None
        else:
            assert rig.skipped() and len(rig.said(SKIP_LINE)) == 1, (hour, rig.lines)
            what, why = 'skip', ''
        downloads = sorted(set(iid for iid, _what, _etag in rig.fetches))
        if what == 'full':
            synced = bool(downloads)
        aged = same_as_a_full_cycle(rig, hour, synced) if check else None
        day.append((hour, what, why, downloads, aged))
    return rig, day


# ================================================================ Q1: the quiet-hour check


def test_a_quiet_hour_is_skipped_with_nothing_loaded_synced_or_written(monkeypatch, tmp_path):
    """The first cycle of a service run does the full work and keeps the record; the next hour, with nothing changed
    and no import due, is skipped inside the flag: no playlist or guide load, no sync, no render, no write, no
    download, the four files untouched (inode, size and time), one LOGINFO skip line, the lastSkip property, the flag
    cleared. Fails on 288d1b4c: every cycle loaded, synced and rewrote everything."""
    rig = Rig(monkeypatch, tmp_path, ahead={'au': 2 * DAY})
    rig.build(QUIET_SYNCS)
    rig.cycle(at=T0)
    first = types.SimpleNamespace(constructed=list(rig.constructed), rendered=list(rig.rendered),
                                  writes=[done for _path, done in rig.writes], lines=list(rig.lines),
                                  record=rig.record(), full=rig.ext('chkImports.lastFull'),
                                  skip=rig.ext('chkImports.lastSkip'))
    before = rig.states()
    rig.cycle(at=T0 + HOUR)
    assert rig.constructed == [] and rig.rendered == [] and rig.writes == [] and rig.fetches == []
    assert rig.states() == before
    assert first.constructed[:3] == ['M3U', 'XMLTVS', 'syncAll'] and first.rendered == ['m3u', 'xml']
    assert first.writes == [True, True]
    assert [m for m, lvl in first.lines if m.startswith('chkImports, full cycle: ')] == [
        'chkImports, full cycle: no complete full cycle yet in this service run']
    record = first.record
    assert record.at == T0 and record.import_ids == ('au', 'eb', 'mp') and record.channels and record.inputs
    assert first.full == str(T0) and first.skip == ''
    assert rig.said(SKIP_LINE) == [SKIP_LINE + '60 min ago (full cycle again within 120 min)']
    assert [m for m, lvl in rig.lines if lvl >= INFO] == rig.said(SKIP_LINE)
    assert rig.ext('chkImports.lastSkip') == str(T0 + HOUR) and rig.ext('chkImports.lastFull') == str(T0)
    assert rig.record() is record
    assert not rig.props.isRunning('Imports.syncAll')


def _kick(scope):
    def change(rig):
        return scope
    return change


def _edit(change):
    def run(rig):
        rig.edit_doc(change)
    return run


def _rename(doc):
    doc['channels'][0]['name'] = 'Renamed in the Channel Manager'


def _holiday(rig):
    rig.holiday = 'Christmas'


def _host(rig):
    """The add-on's address changes, its port not (a new address from the router, as on the box)."""
    rig.windows.Window(10000).setProperty('%s.Remote_Host' % ADDON_ID, 'other.invalid:50002')


def _port(rig):
    rig.windows.Window(10000).setProperty('%s.Remote_Host' % ADDON_ID, 'box.invalid:50003')


def _replace(which):
    def run(rig):
        rig.replace_file(getattr(rig, which), keep_mtime=True)     # same bytes, same time: only the inode differs
    return run


def _in_place(which, longer):
    """The file rewritten in place (the same inode, as an editor or a writer that truncates does): with longer, one
    byte more and the old time put back (only the size differs); else the same bytes with a time a second later (only
    the time differs)."""
    def run(rig):
        path = getattr(rig, which)
        before = os.stat(str(path))
        path.write_bytes(path.read_bytes() + (b'\n' if longer else b''))
        os.utime(str(path), ns=(before.st_atime_ns, before.st_mtime_ns + (0 if longer else 10 ** 9)))
        after = os.stat(str(path))
        assert after.st_ino == before.st_ino
        assert (after.st_size != before.st_size) is longer and (after.st_mtime_ns != before.st_mtime_ns) is not longer
    return run


def _pictures(rig):
    rig.pictures.write_text('{}')               # rewritten in place with other content


def _due(doc):
    entry = [e for e in doc['imports'] if e['id'] == 'eb'][0]
    entry['last_sync_at'] = T0 - 11 * HOUR          # a sync result: channels.json's key doesn't change


def _pending(doc):
    entry = [e for e in doc['imports'] if e['id'] == 'mp'][0]
    entry['config_key'] = 'pending'                 # a dashboard Save's mark (a sync field too)


def _restart(rig):
    rig.tasks = rig.new_service_run()


# Each change alone, made just before the T0 + 2 h cycle of the quiet box (the record from T0, skipped at T0 + 1 h),
# and the reason the cycle gives. 'at' moves the cycle instead.
CONDITIONS = {
    'kick all':          (_kick('all'), 'a refresh was asked for (all)', None),
    'kick one import':   (_kick('eb'), 'a refresh was asked for (eb)', None),
    'kick render':       (_kick(RENDER_ONLY_KICK), 'a refresh was asked for (%s)' % RENDER_ONLY_KICK, None),
    'service restart':   (_restart, 'no complete full cycle yet in this service run', None),
    'interval':          (None, 'the last full cycle was 180 min ago (one at least every 3 h)', T0 + 3 * HOUR),
    'clock went back':   (None, 'the clock went back since the last full cycle', T0 - 60),
    'channels.json':     (_edit(_rename), 'channels.json changed', None),
    'holiday':           (_holiday, 'the holiday or the add-on address changed', None),
    'add-on address':    (_host, 'the holiday or the add-on address changed', None),
    'add-on port':       (_port, 'the holiday or the add-on address changed', None),
    'playlist file':     (_replace('m3u'), CHANGED, None),
    'guide file':        (_replace('xml'), CHANGED, None),
    'playlist in place': (_in_place('m3u', longer=False), CHANGED, None),
    'guide in place':    (_in_place('xml', longer=True), CHANGED, None),
    'show pictures':     (_pictures, CHANGED, None),
    'show pictures replaced': (_replace('pictures'), CHANGED, None),
    'import due':        (_edit(_due), 'an import is due (eb)', None),
    'settings changed':  (_edit(_pending), 'an import is due (mp)', None),
}


@pytest.mark.parametrize('name', sorted(CONDITIONS))
def test_each_condition_alone_forces_a_full_cycle(monkeypatch, tmp_path, name):
    """Each skip condition, broken alone, makes the cycle do the full work (load, sync, both writes) with its reason
    on one LOGINFO line, and the new record follows the change: the next cycle, half an hour later, is skipped again.
    A due import (also a dashboard Save's 'pending', a sync field) is found by the sync's own gate through the dry run,
    and the full cycle syncs it. Fails on 288d1b4c: no cycle was ever skipped (the quiet box's second cycle already
    fails), and there is no reason line."""
    change, reason, at = CONDITIONS[name]
    rig = quiet_rig(monkeypatch, tmp_path)
    kick = change(rig) if change is not None else None
    rig.cycle(kick, at=at if at is not None else T0 + 2 * HOUR)
    assert rig.full() and [done for _path, done in rig.writes] == [True, True], rig.lines
    assert rig.reason() == reason
    assert rig.record() is not None and rig.record().at == rig.clock.now
    synced = sorted(set(iid for iid, _what, _etag in rig.fetches))
    expect = {'kick all': ['au', 'eb', 'mp'], 'kick one import': ['eb'], 'import due': ['eb'],
              'settings changed': ['mp']}.get(name, [])
    assert synced == expect, synced
    rig.cycle(at=rig.clock.now + HOUR // 2)
    assert rig.skipped(), (name, rig.lines)


def test_a_box_without_a_show_pictures_file_still_skips(monkeypatch, tmp_path):
    """show_pictures.json exists only once a picture check has stored a result: a box without it (a missing file is
    a state of its own in the record, not a failure) still keeps a record and skips the quiet hour, and the file
    appearing forces a full cycle. Fails on 288d1b4c: no record (and no skip)."""
    rig = Rig(monkeypatch, tmp_path, ahead={'au': 2 * DAY})
    rig.build(QUIET_SYNCS)
    rig.pictures.unlink()
    rig.cycle(at=T0)
    assert rig.full() and rig.record() is not None and rig.record().files[2] is None
    assert None not in rig.record().files[:2]
    rig.cycle(at=T0 + HOUR)
    assert rig.skipped(), rig.lines
    _pictures(rig)
    rig.cycle(at=T0 + 2 * HOUR)
    assert rig.full() and rig.reason() == CHANGED
    rig.cycle(at=T0 + 2 * HOUR + HOUR // 2)
    assert rig.skipped(), rig.lines


# Two changes at once, made just before the T0 + 2 h cycle of the quiet box (or at the time given): the reason is the
# one the check meets first, in the design's order (a kick, a record, the interval, channels.json, the holiday and the
# address, the files, a due import).
ORDER = {
    'a kick before no record':          ((_kick('eb'), _restart), 'a refresh was asked for (eb)', None),
    'no record before the interval':    ((_restart,), 'no complete full cycle yet in this service run', T0 + 3 * HOUR),
    'the interval before channels.json': ((_edit(_rename),), 'the last full cycle was 180 min ago (one at least every '
                                                           '3 h)', T0 + 3 * HOUR),
    'channels.json before the holiday': ((_edit(_rename), _holiday), 'channels.json changed', None),
    'the holiday before the files':     ((_holiday, _replace('xml')), 'the holiday or the add-on address changed', None),
    'the files before a due import':    ((_replace('xml'), _edit(_due)), CHANGED, None),
}


@pytest.mark.parametrize('name', sorted(ORDER))
def test_the_first_check_that_fails_gives_the_reason(monkeypatch, tmp_path, name):
    """With two changes at once, the cycle does the full work and its one reason line names the change the check
    meets first: the checks run in the design's order (the cheap ones first, the dry run of the sync's gate last).
    Fails on 288d1b4c: no reason line."""
    changes, reason, at = ORDER[name]
    rig = quiet_rig(monkeypatch, tmp_path)
    kicks = [kick for kick in (change(rig) for change in changes) if kick]
    rig.cycle(kicks[0] if kicks else None, at=at if at is not None else T0 + 2 * HOUR)
    assert rig.full() and rig.reason() == reason


def _during_holiday(rig):
    rig.holiday = 'Christmas'


def _during_rename(rig):
    rig.edit_doc(_rename)


# A change made while a full cycle runs (here during its sync, after the load), and the reason the next cycle gives.
DURING = {'holiday': (_during_holiday, 'the holiday or the add-on address changed'),
          'channels.json': (_during_rename, 'channels.json changed')}


@pytest.mark.parametrize('name', sorted(DURING))
def test_a_change_made_while_a_full_cycle_runs_is_seen_by_the_next_cycle(monkeypatch, tmp_path, name):
    """The record holds what the cycle read at its start (the channels.json key and the holiday before the load),
    not what was there after its writes: a holiday that begins, or a Channel Manager edit saved, while a full cycle
    runs (after its load) is not in the files it writes, so the next cycle does the full work with that reason; the
    one after it is skipped. Fails on 288d1b4c: no reason line (and no skip)."""
    change, reason = DURING[name]
    rig = quiet_rig(monkeypatch, tmp_path)
    rig.sync_hook = change
    rig.cycle(RENDER_ONLY_KICK, at=T0 + 2 * HOUR)
    rig.sync_hook = None
    assert rig.full() and [done for _path, done in rig.writes] == [True, True]
    if name == 'channels.json':
        assert rig.doc()['channels'][0]['name'] == 'Renamed in the Channel Manager'    # the commit kept the edit
    rig.cycle(at=T0 + 2 * HOUR + HOUR // 2)
    assert rig.full() and rig.reason() == reason
    rig.cycle(at=T0 + 3 * HOUR)
    assert rig.skipped(), rig.lines


def test_changes_to_sync_results_alone_still_skip(monkeypatch, tmp_path):
    """channels.json rewritten with only the imports' sync results changed (times, markers, statuses, counts; none
    due), as the sync's own commit does: the key leaves them out and the gate reads them itself, so the hour is still
    skipped. Fails on 288d1b4c: no cycle was ever skipped."""
    rig = quiet_rig(monkeypatch, tmp_path)

    def sync_results(doc):
        for entry in doc['imports']:
            entry['last_sync_at'] = entry['last_sync_at'] + 60
            entry['last_status'] = 'unchanged'
            entry['etag'] = 'other'
            entry['epg_etag'] = 'other'
            entry['fail_count'] = 0
    rig.edit_doc(sync_results)
    rig.cycle(at=T0 + 2 * HOUR)
    assert rig.skipped(), rig.lines


def test_a_switched_off_import_is_never_due(monkeypatch, tmp_path):
    """An import switched off (with an old last sync) changes channels.json, so that hour is full; after it the hours
    are skipped although the import would be due if it were on: the gate decides 'disabled' for it, never 'sync'.
    Fails on 288d1b4c: no cycle was ever skipped."""
    rig = quiet_rig(monkeypatch, tmp_path)

    def switch_off(doc):
        entry = [e for e in doc['imports'] if e['id'] == 'au'][0]
        entry['enabled'] = False
        entry['last_sync_at'] = T0 - 2 * DAY
    rig.edit_doc(switch_off)
    rig.cycle(at=T0 + 2 * HOUR)
    assert rig.full() and rig.reason() == 'channels.json changed' and rig.fetches == []
    rig.cycle(at=T0 + 2 * HOUR + HOUR // 2)
    assert rig.skipped(), rig.lines


def test_an_import_without_an_id_always_does_the_full_work(monkeypatch, tmp_path):
    """An enabled import entry without an id is called syncOne for in every cycle (which answers 'failed'), so the
    dry run counts it due ('' shown as '(no id)') and no hour is skipped while it is there. Fails on 288d1b4c: there
    is no reason line (every cycle was full anyway)."""
    rig = quiet_rig(monkeypatch, tmp_path)
    rig.edit_doc(lambda doc: doc['imports'].append({'name': 'No id', 'enabled': True, 'm3u_url': 'x.invalid/p.m3u'}))
    rig.cycle(at=T0 + 2 * HOUR)
    assert rig.full() and rig.reason() == 'channels.json changed'
    rig.cycle(at=T0 + 2 * HOUR + HOUR // 2)
    assert rig.full() and rig.reason() == 'an import is due ((no id))'


def _fail_write(which):
    def run(rig):
        rig.write_answer[str(getattr(rig, which))] = False
    return run


def _render_none(which):
    def run(rig):
        rig.render_answer[which] = None
    return run


def _unreadable(rig):
    rig.replace_file(rig.xml, content=b'<?xml version="1.0" encoding="UTF-8"?><tv><programme')


def _playlist_unreadable(rig):
    rig.replace_file(rig.m3u, content=b'#EXTM3U\n#EXTINF:-1,\xff\xfe not text\n')   # Kodi's strict UTF-8 read fails


def _taken_away(which):
    """Another writer takes the file away right after our write, before the record's check."""
    def run(rig):
        def hook(r, path):
            if path == r.task_path(getattr(r, which)):
                os.unlink(str(getattr(r, which)))
        rig.after_write = hook
    return run


def _stat_refused(rig):
    """The show pictures file can't be checked (os.stat raises a PermissionError for it, not a missing file)."""
    rig.stat_error[str(rig.pictures)] = PermissionError(13, 'Permission denied')


def _sync_raises(rig):
    def hook(r):
        raise RuntimeError('the sync failed')
    rig.sync_hook = hook


NO_RECORD = {
    'playlist write refused': _fail_write('m3u'),
    'guide write refused':    _fail_write('xml'),
    'playlist render empty':  _render_none('m3u'),
    'guide render failed':    _render_none('xml'),
    'guide unreadable':       _unreadable,
    'playlist unreadable':    _playlist_unreadable,
    'sync raised':            _sync_raises,
    'guide taken away':       _taken_away('xml'),
    'playlist taken away':    _taken_away('m3u'),
    'show pictures unreadable': _stat_refused,
}


@pytest.mark.parametrize('name', sorted(NO_RECORD))
def test_a_full_cycle_that_does_not_write_both_files_leaves_no_record(monkeypatch, tmp_path, name):
    """A full cycle (the record is cleared when it starts) that ends without both files written -- a write refused,
    a render that gave nothing, a file that could not be read (the imports.75 skip), an exception -- keeps no record
    and doesn't move lastFull, so the next cycle does the full work again. So does one whose playlist or guide is
    taken away right after its write (a missing file would match a missing file at every later check), or whose
    show pictures file can't be checked (an error other than a missing file). Fails on 288d1b4c: no record at all."""
    rig = quiet_rig(monkeypatch, tmp_path)
    NO_RECORD[name](rig)
    rig.cycle('all', at=T0 + 2 * HOUR)
    assert rig.reason() == 'a refresh was asked for (all)'
    assert rig.record() is None and rig.ext('chkImports.lastFull') == str(T0)
    if name.endswith('taken away'):
        assert [done for _path, done in rig.writes] == [True, True]
    rig.write_answer.clear()
    rig.render_answer.clear()
    rig.stat_error.clear()
    rig.sync_hook = rig.after_write = None
    if name == 'guide unreadable':
        rig.replace_file(rig.xml, content=renderers.render_xmltv({'channels': [], 'recordings': [], 'programmes': [
            p for n, cid in enumerate(CUSTOM) for p in custom_programmes(cid, n + 1, T0)]}))
    if name == 'playlist unreadable':
        stations = [custom_station(cid, n + 1) for n, cid in enumerate(CUSTOM)]
        rig.replace_file(rig.m3u, content=renderers.render_m3u({'stations': stations, 'recordings': []}).encode('utf-8'))
    rig.cycle(at=T0 + 2 * HOUR + 60)
    assert rig.full() and rig.reason() == 'no complete full cycle yet in this service run'
    assert rig.record() is not None and rig.ext('chkImports.lastFull') == str(T0 + 2 * HOUR + 60)


def test_a_file_that_is_not_local_keeps_no_record(monkeypatch, tmp_path):
    """One of the three files not on a local path (FileAccess._localPath gives None, as for a path on another
    machine): its state can't be checked, so no record is kept and lastFull doesn't move -- every cycle does the full
    work. Once it is local again, the next full cycle keeps a record and the hour after it is skipped. Fails on
    288d1b4c: no reason line (and no record or skip)."""
    rig = make_rig(monkeypatch, tmp_path, built=False)
    rig.build(QUIET_SYNCS)
    real, pictures = FileAccess._localPath, str(rig.pictures)
    monkeypatch.setattr(FileAccess, '_localPath', staticmethod(lambda path: None if path == pictures else real(path)))
    last_full = rig.ext('chkImports.lastFull')
    for hour in (0, 1):
        rig.cycle(at=T0 + hour * HOUR)
        assert rig.full() and [done for _path, done in rig.writes] == [True, True]
        assert rig.reason() == 'no complete full cycle yet in this service run'
        assert rig.record() is None and rig.ext('chkImports.lastFull') == last_full
    monkeypatch.setattr(FileAccess, '_localPath', staticmethod(real))
    rig.cycle(at=T0 + 2 * HOUR)
    assert rig.full() and rig.record() is not None and rig.ext('chkImports.lastFull') == str(T0 + 2 * HOUR)
    rig.cycle(at=T0 + 3 * HOUR)
    assert rig.skipped(), rig.lines


# Other writers' changes to the three files, the check sees them through Kodi's special:// paths too.
SPECIAL_CONDITIONS = ('playlist file', 'guide file', 'guide in place', 'show pictures replaced')


@pytest.mark.parametrize('name', SPECIAL_CONDITIONS)
def test_the_file_check_follows_kodis_special_paths(monkeypatch, tmp_path, name):
    """On the box, tasks.py's paths are Kodi's special:// ones (User_Folder's default,
    special://profile/addon_data/plugin.video.pseudotv.imports/cache), which only FileAccess._localPath turns into the
    real path os.stat needs (xbmcvfs.translatePath, here Kodi's mapping onto the rig's folder). With those paths the
    record holds the three files' real states (none missing), the quiet hour is skipped, and another writer's file
    (a new inode, or the same one with another size) still forces a full cycle. Fails on 288d1b4c: no file check (and
    no skip)."""
    rig = quiet_rig(monkeypatch, tmp_path, special=True)
    names = rig.namespace()
    assert [names[key][:len(SPECIAL_ROOT)] for key in ('M3UFLEPATH', 'XMLTVFLEPATH', 'CACHE_LOC')] == [SPECIAL_ROOT] * 3
    assert [path for path, _done in rig.writes] == [] and rig.ext('chkImports.lastFull') == str(T0)
    real = tuple((os.stat(str(p)).st_ino, os.stat(str(p)).st_size, os.stat(str(p)).st_mtime_ns)
                 for p in (rig.m3u, rig.xml, rig.pictures))
    assert rig.record().files == real
    change, reason, _at = CONDITIONS[name]
    change(rig)
    rig.cycle(at=T0 + 2 * HOUR)
    assert rig.full() and rig.reason() == reason
    assert [path for path, _done in rig.writes] == [names['M3UFLEPATH'], names['XMLTVFLEPATH']]
    rig.cycle(at=T0 + 2 * HOUR + HOUR // 2)
    assert rig.skipped(), rig.lines


def test_the_interval_runs_from_the_cycle_start(monkeypatch, tmp_path):
    """A full cycle that takes 20 minutes (the clock moves during its sync): the record's time is its start, so the
    next full cycle comes 3 hours after the start, not after the end. Fails on 288d1b4c: no record."""
    rig = quiet_rig(monkeypatch, tmp_path)
    start = T0 + 2 * HOUR

    def slow(r):
        r.clock.now += 20 * 60
    rig.sync_hook = slow
    rig.cycle('all', at=start)
    rig.sync_hook = None
    assert rig.record().at == start and rig.ext('chkImports.lastFull') == str(start)
    rig.cycle(at=start + 3 * HOUR - 1)
    assert rig.skipped()
    assert rig.said(SKIP_LINE) == [SKIP_LINE + '179 min ago (full cycle again within 1 min)']
    rig.cycle(at=start + 3 * HOUR)
    assert rig.full() and rig.reason() == 'the last full cycle was 180 min ago (one at least every 3 h)'


# Imports_Full_Refresh_Hours as read (Kodi gives an integer; a read during a settings reload raises) and the first
# hour after the record (T0) that does the full work on the quiet box (no import due before T0 + 7 h).
SETTING_VALUES = [(1, 1), (2, 2), (3, 3), (5, 5), (0, 3), (-2, 1), (13, 7), (12, 7), (None, 3), ('x', 3),
                  (TypeError('Invalid setting type'), 3)]


@pytest.mark.parametrize('value, first_full', SETTING_VALUES, ids=[repr(v) for v, _f in SETTING_VALUES])
def test_the_setting_bounds_the_skips(monkeypatch, tmp_path, value, first_full):
    """Read fresh at each cycle and clamped (checks_helpers.full_refresh_seconds): 1-12 hours, a failed read, 0 or a
    non-number the default 3. The hours before `first_full` are skipped; that hour does the full work, for the
    interval (or, at 12 hours, for the import that is due first). Fails on 288d1b4c: no cycle was ever skipped."""
    rig = quiet_rig(monkeypatch, tmp_path)
    rig.tasks_settings.values['Imports_Full_Refresh_Hours'] = value
    for hour in range(2, first_full):
        rig.cycle(at=T0 + hour * HOUR)
        assert rig.skipped(), (hour, rig.lines)
    rig.cycle(at=T0 + first_full * HOUR)
    assert rig.full(), rig.lines
    if first_full == 7:
        assert rig.reason() == 'an import is due (au)'
    else:
        hours = checks_helpers.full_refresh_seconds(None if isinstance(value, Exception) else value) // HOUR
        assert rig.reason() == 'the last full cycle was %d min ago (one at least every %d h)' % (first_full * 60, hours)
    assert 'Imports_Full_Refresh_Hours' in rig.tasks_settings.reads


def test_full_refresh_seconds_clamps():
    """Fails on 288d1b4c: no checks_helpers.full_refresh_seconds."""
    f = checks_helpers.full_refresh_seconds
    assert [f(v) // HOUR for v in (1, 2, 3, 12, 13, 99, 0, None, '', 'x', -1, '5', 2.9)] == [
        1, 2, 3, 12, 12, 12, 3, 3, 3, 3, 1, 5, 2]
    assert (checks_helpers.FULL_REFRESH_DEFAULT_H, checks_helpers.FULL_REFRESH_MIN_H,
            checks_helpers.FULL_REFRESH_MAX_H) == (3, 1, 12)


def test_a_guide_that_runs_out_is_found_without_loading_it(monkeypatch, tmp_path):
    """'au''s guide runs out a few hours after its sync. On a quiet hour the dry run asks the self-heal against the
    coverage recorded from the guide written (no load), finds the slice ended, and the cycle does the full work; that
    cycle's own self-heal (over the loaded guide) syncs 'au' and takes the 3-hour slot -- the dry run never takes it.
    Fails on 288d1b4c: no cycle was ever skipped."""
    rig = Rig(monkeypatch, tmp_path, ahead={'au': 5 * HOUR})
    rig.tasks_settings.values['Imports_Full_Refresh_Hours'] = 12
    rig.build({'mp': T0 - HOUR, 'eb': T0 - 2 * HOUR, 'au': T0})
    rig.cycle(at=T0)
    cover = rig.record().cover
    ends = cover['au']
    assert ends == T0 // (6 * HOUR) * 6 * HOUR + 5 * HOUR + HOUR and T0 < ends < T0 + 6 * HOUR
    assert cover['mp'] > T0 + DAY and cover['eb'] > T0 + DAY
    hour = 1
    while T0 + hour * HOUR < ends:
        rig.cycle(at=T0 + hour * HOUR)
        assert rig.skipped(), (hour, rig.lines)
        hour += 1
    assert imports_mod._GUIDE_SELFHEAL_LAST.get('au') is None
    rig.cycle(at=ends)
    assert rig.full() and rig.reason() == 'an import is due (au)'
    assert sorted(set(iid for iid, _what, _etag in rig.fetches)) == ['au']
    assert imports_mod._GUIDE_SELFHEAL_LAST.get('au') == ends
    assert [m for m, lvl in rig.ilines if 'self-heal' in m] == [
        '[au] syncAll, guide missing from %s — forcing a sync (self-heal)' % (imports_mod.XMLTVFLE,)]
    assert rig.record().cover['au'] > ends


def test_a_show_the_guide_does_not_write_never_counts_in_the_record(monkeypatch, tmp_path):
    """'au''s source guide also has a show without a start that ends days later: the sync keeps it in the guide
    data, render_xmltv can't place it and never writes it. The record is taken from what the guide holds (guide_cover
    with renderers._placeable), so it ends where the written shows end, and the hour the written guide runs out the
    dry run finds 'au' due, as a scan of the file would. Fails on 288d1b4c: no record (and no skip)."""
    rig = Rig(monkeypatch, tmp_path, ahead={'au': 5 * HOUR})
    rig.extra['au'] = ('<programme start="" stop="%s" channel="A.au"><title>No start</title></programme>'
                       % (ts(T0 + 3 * DAY),)).encode('utf-8')
    rig.tasks_settings.values['Imports_Full_Refresh_Hours'] = 12
    rig.build({'mp': T0 - HOUR, 'eb': T0 - 2 * HOUR, 'au': T0 - HOUR})
    rig.cycle('au', at=T0)
    assert sorted(set(iid for iid, _what, _etag in rig.fetches)) == ['au'] and b'No start' not in rig.xml.read_bytes()
    ends = rig.record().cover['au']
    assert ends == max(stop for stop, _p in guide_parts(rig.xml.read_bytes())[2]
                       if b'@au"' in _p) and T0 < ends < T0 + 6 * HOUR
    hour = 1
    while T0 + hour * HOUR < ends:
        rig.cycle(at=T0 + hour * HOUR)
        assert rig.skipped(), (hour, rig.lines)
        hour += 1
    rig.cycle(at=ends)
    assert rig.full() and rig.reason() == 'an import is due (au)'


def test_a_show_the_guide_writer_refuses_never_counts_in_the_record(monkeypatch, tmp_path):
    """'au''s source guide also has a show without a title that ends days later: the sync keeps it in the guide
    data and render_xmltv can place it (it has a start, a stop and a channel), but the guide writer refuses it
    (xmltv.Writer.addProgramme needs a title), so the file never holds it. The record leaves out what the writer
    refused (render_xmltv's `refused`), so it ends where the written shows end, and the hour the written guide runs
    out the dry run finds 'au' due, as a scan of the file would (the hour 288d1b4c's self-heal syncs it). Fails on
    288d1b4c: no record (and no skip)."""
    rig = Rig(monkeypatch, tmp_path, ahead={'au': 5 * HOUR})
    stop = T0 + 3 * DAY
    rig.extra['au'] = ('<programme start="%s" stop="%s" channel="A.au"></programme>'
                       % (ts(stop - HOUR), ts(stop))).encode('utf-8')
    rig.tasks_settings.values['Imports_Full_Refresh_Hours'] = 12
    rig.build({'mp': T0 - HOUR, 'eb': T0 - 2 * HOUR, 'au': T0 - HOUR})
    rig.cycle('au', at=T0)
    assert sorted(set(iid for iid, _what, _etag in rig.fetches)) == ['au']
    written = [(end, p) for end, p in guide_parts(rig.xml.read_bytes())[2] if b'@au"' in p]
    assert written and stop not in [end for end, _p in written]
    ends = rig.record().cover['au']
    assert ends == max(end for end, _p in written) and T0 < ends < T0 + 6 * HOUR
    hour = 1
    while T0 + hour * HOUR < ends:
        rig.cycle(at=T0 + hour * HOUR)
        assert rig.skipped(), (hour, rig.lines)
        hour += 1
    rig.cycle(at=ends)
    assert rig.full() and rig.reason() == 'an import is due (au)'


# ================================================================ Q1: the box-shaped day


def test_the_box_day_files_are_always_what_a_full_cycle_writes(monkeypatch, tmp_path):
    """Behaviour pin (THE EQUIVALENCE). 24 hourly cycles of the box from a service start (three imports refreshing
    every 10 hours, one of them -- like a guide that runs short -- self-healing every few hours, three Custom
    channels): at every hour, whether that cycle was skipped or full, the playlist, the guide and channels.json on
    disk are exactly what a full cycle would write at that moment (on a copy of the box), apart from the guide's
    header date and the shows the 3-day age cut drops by then. Holds on 288d1b4c too (every hour full there)."""
    _rig, day = run_day(monkeypatch, tmp_path)
    assert len(day) == 24 and any(aged for *_rest, aged in day)


def test_the_box_day_does_the_full_work_only_when_needed(monkeypatch, tmp_path):
    """The same day, without the copies: 12 of the 24 hours do the full work (the plan's 10-12 a day; the import whose
    guide runs short adds its self-heals), the other 12 are skipped, and no full cycle is ever more than 3 hours
    after the one before. Each due import, and each self-heal of the short guide, is synced in the very hour it falls
    due, as when every hour was full. Fails on 288d1b4c: all 24 hours did the full work."""
    _rig, day = run_day(monkeypatch, tmp_path, check=False)
    every = 'the last full cycle was 180 min ago (one at least every 3 h)'
    assert [(hour, why, downloads) for hour, what, why, downloads, _aged in day if what == 'full'] == [
        (0, 'no complete full cycle yet in this service run', []),
        (1, 'an import is due (mp)', ['mp']),               # 10 h after its last sync (T0 - 9.5 h)
        (4, every, ['au']),                                  # au's guide ran out too: the full cycle self-heals it
        (6, 'an import is due (eb)', ['eb']),
        (9, every, []),
        (10, 'an import is due (au)', ['au']),               # its guide ran out again: found on the record
        (11, 'an import is due (mp)', ['mp']),
        (14, every, []),
        (16, 'an import is due (eb, au)', ['au', 'eb']),
        (19, every, []),
        (21, 'an import is due (mp)', ['mp']),
        (22, 'an import is due (au)', ['au']),
    ]
    fulls = [hour for hour, what, *_rest in day if what == 'full']
    assert max(b - a for a, b in zip(fulls, fulls[1:])) == 3


def _delete_custom(rig):
    """Kodi's Channel Manager deletes the third Custom channel: it only saves channels.json (no kick, no file)."""
    rig.edit_doc(lambda doc: doc.__setitem__('channels', [c for c in doc['channels'] if c['id'] != CUSTOM[2]]))


def _other_writer(rig):
    """Another writer (a Builder save, a dashboard delete) puts a complete guide in place: here the same render."""
    rig.replace_file(rig.xml)


def _switch_off_au(rig):
    rig.edit_doc(lambda doc: [e.__setitem__('enabled', False) for e in doc['imports'] if e['id'] == 'au'])


def _save_pending(rig):
    rig.edit_doc(_pending)


EVENTS = {2: _delete_custom, 5: _kick(RENDER_ONLY_KICK), 7: _other_writer, 8: _holiday, 12: _host,
          13: _save_pending, 15: _restart, 17: _pictures, 20: _switch_off_au}


def test_an_eventful_day_keeps_the_files_what_a_full_cycle_writes(monkeypatch, tmp_path):
    """Behaviour pin (THE EQUIVALENCE, with what you do). The box day with a Custom channel deleted in Kodi's Channel
    Manager, a dashboard render kick, another writer's guide, the holiday and the add-on's address changing, a
    dashboard Save, a service restart, the show pictures file written and an import switched off: at every hour the
    files are what a full cycle would write then (apart from the header date and the age cut). The deleted channel
    and the switched-off import's channels are gone from the playlist by the end of their hour, and the deleted
    channel from the guide. Holds on 288d1b4c too."""
    rig, day = run_day(monkeypatch, tmp_path, events=EVENTS)
    assert [what for hour, what, *_rest in day if hour in EVENTS] == ['full'] * len(EVENTS)
    stations = [s['id'] for s in playlist_read(rig, rig.m3u.read_bytes())]
    assert CUSTOM[2] not in stations and CUSTOM[0] in stations
    assert not [sid for sid in stations if sid.endswith('@au')] and [sid for sid in stations if sid.endswith('@eb')]
    assert CUSTOM[2].encode('ascii') not in rig.xml.read_bytes()


def test_an_eventful_day_does_the_full_work_for_each_change(monkeypatch, tmp_path):
    """The same day, without the copies: each change makes its own hour do the full work, with its reason; the
    other hours follow the quiet day's rules. Fails on 288d1b4c: all 24 hours did the full work, with no reason."""
    _rig, day = run_day(monkeypatch, tmp_path, events=EVENTS, check=False)
    every, files, address = ('the last full cycle was 180 min ago (one at least every 3 h)', CHANGED,
                             'the holiday or the add-on address changed')
    assert [(hour, why, downloads) for hour, what, why, downloads, _aged in day if what == 'full'] == [
        (0, 'no complete full cycle yet in this service run', []),
        (1, 'an import is due (mp)', ['mp']),
        (2, 'channels.json changed', []),                    # the Channel Manager's delete
        (4, 'an import is due (au)', ['au']),                # its guide ran out (the record says so)
        (5, 'a refresh was asked for (%s)' % RENDER_ONLY_KICK, []),
        (6, 'an import is due (eb)', ['eb']),
        (7, files, []),                                      # another writer's guide
        (8, address, []),                                    # the holiday
        (10, 'an import is due (au)', ['au']),
        (11, 'an import is due (mp)', ['mp']),
        (12, address, []),                                   # the add-on's address
        (13, 'an import is due (mp)', ['mp']),               # the dashboard Save ('pending'), synced with a full read
        (15, 'no complete full cycle yet in this service run', []),    # the service restarted
        (16, 'an import is due (eb, au)', ['au', 'eb']),
        (17, files, []),                                     # the show pictures file
        (20, every, []),                                     # also switched 'au' off (checked after the interval)
        (23, every, ['mp']),                                 # mp is due too (10 h after the Save's sync)
    ]
    assert [hour for hour, what, *_rest in day if what == 'skip'] == [3, 9, 14, 18, 19, 21, 22]


# ================================================================ Q1: where the check sits, and what it uses


def _tasks_def(name):
    node = method_node('tasks.py', 'Tasks', name)
    assert node is not None, 'tasks.py: Tasks.%s not found' % (name,)
    return node


def _segment(node):
    return ast.get_source_segment(lib_source('tasks.py')[0], node)


def test_the_check_sits_inside_the_flag_before_the_load_and_the_record_after_the_writes():
    """chkImports, in order: the Builder re-check inside the 'Imports.syncAll' flag, then `cycle =
    self._importsCycle(channels, force_scope)` and `if cycle is None: return`, then the playlist load; `del results`
    is the statement right after the syncAll call; both write_atomic results are kept, the guide render collects
    the programmes the guide writer refused (xml_refused), and self._importsCycleDone(cycle, xmltv, m3u_written is
    True and xml_written is True, xml_refused) comes after the two writes and before `del xmltv`. Fails on 288d1b4c:
    no check, no record."""
    body = _segment(_tasks_def('chkImports'))
    order = ["if PROPERTIES.isRunning('Builder.buildChannels'):\n                    self.log('chkImports, deferred",
             'cycle = self._importsCycle(channels, force_scope)', 'if cycle is None:\n                    return',
             'm3u   = M3U(writable=False)', '.syncAll(force_scope=force_scope)', 'del results',
             'm3u_written = write_atomic(M3UFLEPATH', 'xml_refused = []',
             '_xml = render_xmltv(xmltv.XMLTVDATA, refused=xml_refused)', 'xml_written = write_atomic(XMLTVFLEPATH',
             'self._importsCycleDone(cycle, xmltv, m3u_written is True and xml_written is True, xml_refused)',
             'del xmltv']
    at = [body.find(text) for text in order]
    assert -1 not in at and at == sorted(at), list(zip(order, at))
    tree = _tasks_def('chkImports')
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.With)][0].body
    statements = [ast.get_source_segment(lib_source('tasks.py')[0], n) for n in calls]
    sync = [i for i, text in enumerate(statements) if '.syncAll(force_scope=force_scope)' in text]
    assert len(sync) == 1 and statements[sync[0] + 1] == 'del results'


def test_chkimports_reads_no_new_module_names():
    """Behaviour pin: the module-level names chkImports reads are the same as before (the new work is in Tasks
    methods), so harnesses that run its body with a few names (test_imports59's) keep working."""
    import dis
    code = compile(ast.Module(body=[_tasks_def('chkImports')], type_ignores=[]), 'tasks.py', 'exec')
    found = set()

    def walk(c):
        for instruction in dis.get_instructions(c):
            if instruction.opname in ('LOAD_GLOBAL', 'LOAD_NAME'):
                found.add(instruction.argval)
        for const in c.co_consts:
            if hasattr(const, 'co_code'):
                walk(const)
    walk([c for c in code.co_consts if hasattr(c, 'co_code')][0])
    assert sorted(found) == ['Channels', 'Exception', 'GUIDE_SIZE_LIMIT', 'M3UFLEPATH', 'PROPERTIES', 'XMLTVFLEPATH',
                             'getattr', 'len', 'list', 'render_m3u', 'render_xmltv', 'write_atomic', 'xbmc']


def test_the_record_starts_empty_in_each_service_run():
    """tasks.py's Tasks has `_importsLastFull = None` at class level (the rig's TasksSelf copies it), so a new service
    run's first cycle does the full work. Fails on 288d1b4c: no such default."""
    tree = lib_source('tasks.py')[1]
    tasks = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Tasks'][0]
    defaults = [n for n in tasks.body if isinstance(n, ast.Assign)
                and [getattr(t, 'id', None) for t in n.targets] == ['_importsLastFull']]
    assert len(defaults) == 1 and isinstance(defaults[0].value, ast.Constant) and defaults[0].value.value is None
    assert TasksSelf._importsLastFull is None


def test_the_file_check_uses_os_stat_never_xbmcvfs_stat(monkeypatch, tmp_path):
    """xbmcvfs.Stat can wedge the imports thread for minutes during playback (chkImports' own comment): the check
    and the record read the three files with os.stat on their local paths. With xbmcvfs.Stat refusing every call, a
    full cycle and a skip still work. Fails on 288d1b4c: no file check (and no skip)."""
    def refuse(*args, **kwargs):
        raise AssertionError('xbmcvfs.Stat called')
    monkeypatch.setattr(xbmcvfs, 'Stat', refuse)
    rig = quiet_rig(monkeypatch, tmp_path)
    assert rig.pictures.exists()
    assert rig.record().files == tuple(
        (os.stat(str(p)).st_ino, os.stat(str(p)).st_size, os.stat(str(p)).st_mtime_ns)
        for p in (rig.m3u, rig.xml, rig.pictures))
    for name in ('_importsCycle', '_importsFullReason', '_importsFileStates', '_importsCycleDone'):
        node = _tasks_def(name)
        code = [n for n in ast.walk(node) if isinstance(n, (ast.Name, ast.Attribute))]
        assert not [n for n in code if getattr(n, 'id', None) == 'xbmcvfs' or getattr(n, 'attr', None) == 'Stat'], name
    assert 'os.stat(real)' in _segment(_tasks_def('_importsFileStates'))
    assert 'FileAccess._localPath(path)' in _segment(_tasks_def('_importsFileStates'))


def test_a_check_that_fails_gives_a_full_cycle(monkeypatch, tmp_path):
    """The check never stops the sync: when it raises (here the dry run), the cycle does the full work, says why on
    one WARNING line; the record it keeps holds no channels key, so the next check can't match it and that cycle is
    full again.
    Fails on 288d1b4c: no check."""
    rig = quiet_rig(monkeypatch, tmp_path)

    def broken(me, cover):
        raise ValueError('broken dry run')
    monkeypatch.setattr(Imports, 'importsDue', broken)
    rig.cycle(at=T0 + 2 * HOUR)
    assert rig.full() and rig.reason() == 'the check failed (broken dry run)'
    assert rig.said('chkImports, full cycle: ', WARNING) and not rig.said('chkImports, full cycle: ')
    rig.cycle(at=T0 + 2 * HOUR + HOUR // 2)
    assert rig.full() and rig.reason() == 'channels.json changed'
    assert rig.record().channels is not None


def test_the_status_properties_are_only_written():
    """The two Window(10000) properties are for the live checks: tasks.py writes each in one place (setPropTimer,
    <ADDON_ID>.chkImports.lastFull / .lastSkip) and nothing in the add-on reads them. Fails on 288d1b4c: no such
    keys."""
    assert (checks_helpers.IMPORTS_LAST_FULL_KEY, checks_helpers.IMPORTS_LAST_SKIP_KEY) == (
        'chkImports.lastFull', 'chkImports.lastSkip')
    found = {}
    for folder, _dirs, files in os.walk(os.path.dirname(os.path.dirname(ADDON_LIB))):
        if os.sep + 'tests' in folder:
            continue
        for name in files:
            if not name.endswith(('.py', '.html', '.js', '.xml')):
                continue
            with open(os.path.join(folder, name), encoding='utf-8', errors='replace') as fh:
                text = fh.read()
            for needle in ('IMPORTS_LAST_FULL_KEY', 'IMPORTS_LAST_SKIP_KEY', 'chkImports.last', 'lastFull', 'lastSkip'):
                if needle in text:
                    found.setdefault(name, set()).add(needle)
    assert found == {'checks_helpers.py': {'IMPORTS_LAST_FULL_KEY', 'IMPORTS_LAST_SKIP_KEY', 'chkImports.last',
                                            'lastFull', 'lastSkip'},
                     'tasks.py': {'IMPORTS_LAST_FULL_KEY', 'IMPORTS_LAST_SKIP_KEY'}}, found
    tasks = lib_source('tasks.py')[0]
    assert tasks.count('PROPERTIES.setPropTimer(checks_helpers.IMPORTS_LAST_FULL_KEY, int(cycle.at))') == 1
    assert tasks.count('PROPERTIES.setPropTimer(checks_helpers.IMPORTS_LAST_SKIP_KEY, int(at))') == 1
    assert tasks.count('IMPORTS_LAST_FULL_KEY') == 1 and tasks.count('IMPORTS_LAST_SKIP_KEY') == 1


# ================================================================ the channels.json key


def test_channels_key_leaves_out_only_the_sync_results():
    """importcfg_helpers.channels_key: sha256 hex of the document as sorted compact JSON with each import entry's
    SYNC_FIELDS left out. A change to any sync result (each of the 15) keeps it; a change to a setting, a tombstone, a
    channel record (also a value inside one: a Custom channel's group or path, an imported channel's
    operator_overrides), the uuid, or an entry added keeps nothing; key order doesn't matter; a document that is not a
    dict or not JSON gives None. Fails on 288d1b4c: no channels_key."""
    key = importcfg_helpers.channels_key
    imported = {'id': 'A.mp@mp', 'number': 100, 'name': 'Chan mp A', 'type': 'import', 'import_source': 'mp',
                'enabled': True, 'operator_overrides': {'name': 'Mine'}}
    doc = {'uuid': 'u', 'channels': [custom_record(CUSTOM[0], 1), imported],
           'imports': [import_entry('mp', last_sync_at=T0, last_status='ok', etag='x', config_key='abc'), 'odd']}
    base = key(doc)
    assert isinstance(base, str) and len(base) == 64 and int(base, 16) >= 0
    assert key(json.loads(json.dumps(doc), object_pairs_hook=lambda pairs: dict(reversed(pairs)))) == base
    assert len(importcfg_helpers.SYNC_FIELDS) == 15
    for field in sorted(importcfg_helpers.SYNC_FIELDS):
        changed = json.loads(json.dumps(doc))
        changed['imports'][0][field] = 'changed by a sync'
        assert key(changed) == base, field
        changed['imports'][0].pop(field)
        assert key(changed) == base, field
    for change in (lambda d: d['imports'][0].__setitem__('refresh_interval_min', 60),
                   lambda d: d['imports'][0].__setitem__('enabled', False),
                   lambda d: d['imports'][0].__setitem__('tombstones', ['A.mp@mp']),
                   lambda d: d['imports'].append(import_entry('eb')),
                   lambda d: d['imports'].__setitem__(1, 'other'),
                   lambda d: d['channels'][0].__setitem__('name', 'Renamed'),
                   lambda d: d['channels'][0]['group'].append('Kids'),             # values inside a channel record:
                   lambda d: d['channels'][0]['path'].__setitem__(0, '/library/9'),    # the whole document counts
                   lambda d: d['channels'][1]['operator_overrides'].__setitem__('name', 'Other'),
                   lambda d: d['channels'][1].__setitem__('operator_overrides', {}),
                   lambda d: d['channels'].pop(),
                   lambda d: d.__setitem__('uuid', 'v')):
        changed = json.loads(json.dumps(doc))
        change(changed)
        assert key(changed) != base
    assert key(None) is None and key([]) is None
    assert key({'channels': [{1: 'a', 'b': 2}]}) is None and key({'imports': [{'id': object()}]}) is None
    assert doc['imports'][0]['etag'] == 'x'                  # the document itself is not changed


# ================================================================ Q5 (a): the results are let go before the renders


def test_the_sync_results_are_let_go_before_the_renders(monkeypatch, tmp_path):
    """chkImports deletes syncAll's per-import results (each synced import's parsed data, about 107 MB for
    Movistar+ on the box) right after the call: by render_m3u, nothing holds them. A refresh for all imports (all
    three synced), on a rig without a record (nothing here needs the quiet-hour check). Fails on 288d1b4c: they lived
    until chkImports returned."""
    rig = make_rig(monkeypatch, tmp_path)
    seen = []
    rig.on_render = lambda r: seen.append(r.results_ref is not None and r.results_ref() is None)
    rig.cycle('all', at=T0 + 2 * HOUR)
    assert rig.full() and sorted(set(iid for iid, _what, _etag in rig.fetches)) == ['au', 'eb', 'mp']
    assert seen == [True]


# ================================================================ Q5 (b): cleanChannels keeps the order it is given

CLEAN_SCRIPT = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from kodi_faithful import compile_method
clean = compile_method('xmltvs.py', 'XMLTVS', 'cleanChannels')
class Me(object):
    def log(self, msg, level=None): pass
channels = [{'id': 'c%02d@PseudoTV_Live' % n, 'number': n} for n in range(1, 31)]
programmes = [{'channel': c['id']} for c in reversed(channels) if c['number'] % 5] + [{'channel': ''}, {}]
print(json.dumps([c['id'] for c in clean(Me(), channels, programmes)]))
print(hash('probe'))
'''


def test_clean_channels_keeps_the_given_order_under_any_hash_seed():
    """XMLTVS.cleanChannels (the Builder path's save: _saveLocked passes sortChannels' order) run in Python processes
    with fixed, different string hashing (PYTHONHASHSEED 1 and 2, as two Kodi runs; 1 again): each keeps the channels
    that have programmes, in the order given. The processes print hash('probe') too, which shows each ran under the
    seed it was given (the same for seed 1 twice, another for seed 2). Fails on 288d1b4c: the order came from a set
    of the programmes' channel ids, so it changed with the hash seed."""
    expect = ['c%02d@PseudoTV_Live' % n for n in range(1, 31) if n % 5]
    here = os.path.dirname(os.path.abspath(__file__))
    hashes = []
    for seed in ('1', '2', '1'):
        env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONDONTWRITEBYTECODE='1')
        # this Python and the test's own script; -s -B (no user site folder, no bytecode), not -I: -I would ignore
        # PYTHONHASHSEED along with every other PYTHON* variable
        command = [sys.executable, '-s', '-B', '-c', CLEAN_SCRIPT, here]
        done = subprocess.run(command, env=env, cwd=here, capture_output=True, text=True, timeout=120,  # noqa: S603
                              check=False)
        assert done.returncode == 0, done.stderr
        order, probe = done.stdout.splitlines()
        assert json.loads(order) == expect, seed
        hashes.append(int(probe))
    assert hashes[0] == hashes[2] != hashes[1], hashes


def test_clean_channels_has_no_mutable_defaults_and_drops_a_channel_without_an_id():
    """The upstream version's None defaults (a shared [] default is gone); a channel without an id is not kept
    (programmes without a channel can't be placed and are never written); two channels with the same id are both kept,
    as before. Fails on 288d1b4c: [] defaults, and an empty id matched programmes without a channel."""
    node = method_node('xmltvs.py', 'XMLTVS', 'cleanChannels')
    assert [ast.literal_eval(d) for d in node.args.defaults] == [None, None, 'PROGRAMMES']
    clean = compile_method('xmltvs.py', 'XMLTVS', 'cleanChannels')
    me = types.SimpleNamespace(log=lambda msg, level=None: None)
    assert clean(me) == [] and clean(me, None, None) == []
    channels = [{'id': ''}, {'id': 'x@PseudoTV_Live'}, {}]
    assert clean(me, channels, [{'channel': ''}, {'channel': 'x@PseudoTV_Live'}, {}]) == [{'id': 'x@PseudoTV_Live'}]
    # two channels with the same id (as the old code and the upstream version did): both kept, in the order given
    twins = [{'id': 'y@PseudoTV_Live', 'number': 2}, {'id': 'x@PseudoTV_Live'}, {'id': 'y@PseudoTV_Live', 'number': 1}]
    assert clean(me, twins, [{'channel': 'y@PseudoTV_Live'}, {'channel': 'x@PseudoTV_Live'}]) == twins


# ================================================================ Q4: the setting

SETTINGS_XML = os.path.join(os.path.dirname(ADDON_LIB), 'settings.xml')
HELP_33962 = ('When an auto-sync finds that nothing can have changed (no import due, no change to your channels, no '
              'refresh asked for), it skips re-reading and rewriting the channel and guide files. They are still read '
              'and rewritten at least this often, which also clears old shows from the guide. 1 to 12 hours. '
              'Default 3.')
CODE_WORDS = ('.py', '_', 'cache', 'JSON', 'json', 'XML', 'xml', 'M3U', 'm3u', 'chk', 'Imports.', 'syncAll',
              'thread', 'flag', 'property', 'record', 'inode')


def test_the_setting_is_a_slider_of_one_to_twelve_hours_under_the_auto_sync_interval():
    """settings.xml: Imports_Full_Refresh_Hours, right after Imports_Sync_Interval_Minutes in the imports category, an
    integer slider 1-12 (step 1, default 3, no pop-up) at level 0 like its parent, child of it and visible only while
    it isn't 0 (auto-sync off: every sync is asked for and does the full work); its label 30916 and help 33962 in
    plain words; the clamp's range and default are the slider's. Fails on 288d1b4c: no such setting."""
    root = ET.parse(SETTINGS_XML).getroot()  # noqa: S314 -- the add-on's own settings.xml
    group = [g for g in root.iter('group') if g.find("setting[@id='Imports_Sync_Interval_Minutes']") is not None][0]
    ids = [s.get('id') for s in group.findall('setting')]
    assert 'Imports_Full_Refresh_Hours' in ids, 'no Imports_Full_Refresh_Hours setting'
    assert ids[ids.index('Imports_Sync_Interval_Minutes') + 1] == 'Imports_Full_Refresh_Hours'
    node = group.find("setting[@id='Imports_Full_Refresh_Hours']")
    assert dict(node.attrib) == {'id': 'Imports_Full_Refresh_Hours', 'type': 'integer', 'label': '30916',
                                 'help': '33962', 'parent': 'Imports_Sync_Interval_Minutes'}
    assert node.findtext('level') == group.find("setting[@id='Imports_Sync_Interval_Minutes']").findtext('level') == '0'
    assert (node.findtext('default'), node.findtext('constraints/minimum'), node.findtext('constraints/step'),
            node.findtext('constraints/maximum')) == ('3', '1', '1', '12')
    condition = node.find("dependencies/dependency[@type='visible']/condition")
    assert dict(condition.attrib) == {'operator': '!is', 'setting': 'Imports_Sync_Interval_Minutes'}
    assert condition.text == '0'
    control = node.find('control')
    assert dict(control.attrib) == {'type': 'slider', 'format': 'integer'} and control.findtext('popup') == 'false'
    assert (checks_helpers.FULL_REFRESH_DEFAULT_H, checks_helpers.FULL_REFRESH_MIN_H,
            checks_helpers.FULL_REFRESH_MAX_H) == (3, 1, 12)
    strings = lib_strings()
    assert strings[30916] == 'Full refresh at least every (hours)' and strings[33962] == HELP_33962
    for text in (strings[30916], strings[33962]):
        for word in CODE_WORDS:
            assert word not in text, word
    po = open(os.path.join(os.path.dirname(ADDON_LIB), 'language', 'resource.language.en_gb', 'strings.po'),
              encoding='utf-8').read()
    assert po.count('msgctxt "#30916"') == 1 and po.count('msgctxt "#33962"') == 1


# ================================================================ render inputs: the list is complete

RENDER_FUNCTIONS = ('render_m3u', 'render_xmltv', '_repoint_channel_icons', '_placeable', '_own_logo_target',
                    'render_inputs')
# What these functions read from outside: constants and pure helpers, the clock (the header date only), and the two
# inputs render_inputs reports (Remote_Host through PROPERTIES, TCP_PORT through SETTINGS).
RENDER_GLOBALS = {
    'constants': ['ADDON_ID', 'ADDON_NAME', 'DEFAULT_ENCODING', 'DTFORMAT', 'XMLTVFLE', '_EXPLICIT_M3U_KEYS'],
    'helpers':   ['_log', '_m3u_attr_escape', '_m3u_label_sanitize', '_own_logo_target', '_placeable',
                  '_repoint_channel_icons', 'io', 'port_set', 're', 'repoint_own_logo', 'xbmc'],
    'clock':     ['epochTime', 'time'],
    'inputs':    ['PROPERTIES', 'SETTINGS'],
}


def _render_globals():
    import builtins
    import dis
    source, tree = lib_source('renderers.py')
    found, uses = set(), set()
    for node in tree.body:
        if not (isinstance(node, ast.FunctionDef) and node.name in RENDER_FUNCTIONS):
            continue
        code = compile(ast.Module(body=[node], type_ignores=[]), 'renderers.py', 'exec')

        def walk(c):
            for instruction in dis.get_instructions(c):
                if instruction.opname in ('LOAD_GLOBAL', 'LOAD_NAME') and not hasattr(builtins, instruction.argval):
                    found.add(instruction.argval)
            for const in c.co_consts:
                if hasattr(const, 'co_code'):
                    walk(const)
        walk([c for c in code.co_consts if hasattr(c, 'co_code')][0])
        for sub in ast.walk(node):
            if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id in (
                    'PROPERTIES', 'SETTINGS', 'REAL_SETTINGS'):
                uses.add((sub.value.id, sub.attr))
            if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)
                    and getattr(sub.func.value, 'id', None) == 'SETTINGS'):
                uses.add(('SETTINGS', sub.func.attr, tuple(ast.literal_eval(a) for a in sub.args)))
    return found, uses


def test_render_inputs_covers_everything_the_renders_read():
    """The quiet-hour check compares renderers.render_inputs() because the two renders read nothing else that can
    change while the add-on runs: every module-level name render_m3u, render_xmltv and their helpers read is a
    constant, a pure helper, the clock (the guide's header date), or one of the two inputs (PROPERTIES.getRemoteHost,
    SETTINGS.getSettingInt('TCP_PORT')), which render_inputs returns; xmltv.Writer reads no setting, property or clock;
    M3U_TEMP is a constant. A new input in a render fails here until the check covers it. Fails on 288d1b4c: no
    render_inputs."""
    inputs = [n for n in lib_source('renderers.py')[1].body
              if isinstance(n, ast.FunctionDef) and n.name == 'render_inputs']
    assert len(inputs) == 1 and '_own_logo_target()' in ast.get_source_segment(lib_source('renderers.py')[0], inputs[0])
    found, uses = _render_globals()
    assert sorted(found) == sorted(name for names in RENDER_GLOBALS.values() for name in names)
    assert uses == {('PROPERTIES', 'getRemoteHost'), ('SETTINGS', 'getSettingInt'),
                    ('SETTINGS', 'getSettingInt', ('TCP_PORT',))}
    writer = [n for n in lib_source('xmltv.py')[1].body if isinstance(n, ast.ClassDef) and n.name == 'Writer'][0]
    names = {n.id for n in ast.walk(writer) if isinstance(n, ast.Name)}
    assert not names & {'SETTINGS', 'REAL_SETTINGS', 'PROPERTIES', 'time', 'clock_helpers', 'datetime'}
    m3u_tree = lib_source('m3u.py')[1]
    temp = [n for n in m3u_tree.body if isinstance(n, ast.Assign) and [getattr(t, 'id', None) for t in n.targets]
            == ['M3U_TEMP']][0]
    ast.literal_eval(temp.value)


def test_render_inputs_follows_the_address_and_the_port(monkeypatch):
    """render_inputs() is (Remote_Host, the logo ports sorted): it changes with the address and with TCP_PORT, and
    is a plain tuple that compares by value. Fails on 288d1b4c: no render_inputs."""
    windows = FaithfulWindows()
    install_windows(monkeypatch, windows, xbmcgui)
    windows.Window(10000).setProperty('%s.Remote_Host' % ADDON_ID, HOST)
    ports = {'TCP_PORT': 50002}
    real = renderers.SETTINGS.getSettingInt
    monkeypatch.setattr(renderers.SETTINGS, 'getSettingInt', lambda key, *a, **k: ports[key] if key in ports
                        else real(key, *a, **k))
    first = renderers.render_inputs()
    assert first == (HOST, ('50002',)) and renderers.render_inputs() == first
    ports['TCP_PORT'] = 50005
    assert renderers.render_inputs() == (HOST, ('50002', '50005'))
    windows.Window(10000).setProperty('%s.Remote_Host' % ADDON_ID, 'box.invalid:50005')
    assert renderers.render_inputs() == ('box.invalid:50005', ('50005',))


# ================================================================ Python 3.8


def test_the_changed_files_parse_as_python38_without_new_operators():
    """The changed library files and this file parse as Python 3.8; the new functions use no '|' and no ':='.
    Fails on 288d1b4c: the new functions are not there."""
    for name in ('tasks.py', 'checks_helpers.py', 'importcfg_helpers.py', 'renderers.py', 'xmltvs.py'):
        ast.parse(lib_source(name)[0], feature_version=(3, 8))
    with open(os.path.abspath(__file__), encoding='utf-8') as fh:
        ast.parse(fh.read(), feature_version=(3, 8))
    nodes = [_tasks_def(n) for n in TASKS_METHODS] + [
        method_node('xmltvs.py', 'XMLTVS', 'cleanChannels')]
    for filename, name in (('checks_helpers.py', 'full_refresh_seconds'), ('importcfg_helpers.py', 'channels_key'),
                           ('renderers.py', 'render_inputs')):
        nodes.append([n for n in lib_source(filename)[1].body if isinstance(n, ast.FunctionDef) and n.name == name][0])
    for node in nodes:
        assert not [n for n in ast.walk(node) if isinstance(n, ast.NamedExpr)
                    or (isinstance(n, (ast.BinOp, ast.AugAssign)) and isinstance(n.op, ast.BitOr))], node.name


def test_inputs_that_cannot_be_read_never_allow_a_skip(monkeypatch, tmp_path):
    """No channels.json key (it couldn't be made), or render inputs whose read raised (one WARNING line), gives a full
    cycle every hour while it lasts; once they read again, the next cycle is full (the record holds none) and the one
    after it is skipped. Fails on 288d1b4c: no check."""
    rig = quiet_rig(monkeypatch, tmp_path)
    real_key, real_inputs = importcfg_helpers.channels_key, renderers.render_inputs
    monkeypatch.setattr(importcfg_helpers, 'channels_key', lambda doc: None)
    for hour in (2, 3):
        rig.cycle(at=T0 + hour * HOUR)
        assert rig.full() and rig.reason() == 'channels.json could not be checked'
    monkeypatch.setattr(importcfg_helpers, 'channels_key', real_key)

    def broken():
        raise ValueError('no address')
    monkeypatch.setattr(renderers, 'render_inputs', broken)
    for hour in (4, 5):
        rig.cycle(at=T0 + hour * HOUR)
        assert rig.full() and rig.reason() == ('channels.json changed' if hour == 4 else
                                               'the holiday or the add-on address changed')
        assert rig.said('chkImports, the holiday or the render inputs could not be read: no address', WARNING)
    monkeypatch.setattr(renderers, 'render_inputs', real_inputs)
    rig.cycle(at=T0 + 6 * HOUR)
    assert rig.full() and rig.reason() == 'the holiday or the add-on address changed'
    rig.cycle(at=T0 + 6 * HOUR + HOUR // 2)
    assert rig.skipped(), rig.lines

