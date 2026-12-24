#   Copyright (C) 2025 Lunatixz
#
#
# This file is part of PseudoTV Live.
#
# PseudoTV Live is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# PseudoTV Live is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with PseudoTV Live.  If not, see <http://www.gnu.org/licenses/>.
#
# -*- coding: utf-8 -*-

from globals        import *
from library        import Library
from builder        import Builder
from channels       import Channels
from xmltvs         import XMLTVS
from m3u            import M3U
from backup         import Backup
from multiroom      import Multiroom
from wizard         import Wizard
from server         import HTTP, Discovery
from renderers      import render_m3u, render_xmltv, write_atomic, GUIDE_SIZE_LIMIT # madteevee (imports fork, imports.75): the guide's own size limit
from filter_helpers import RENDER_KEYS, _renderStateDrift
import replay_helpers
import clock_helpers # madteevee (imports fork, imports.63): the one clock + time conversions
from kick_helpers   import KICK_LOCK, KICK_LOCK_TIMEOUT, set_kick # madteevee (imports fork, imports.69): the kick's read / check / clear under one lock
from kick_helpers   import take_request, request_text, EXPORT_REQUEST_PROP, KICK_ALL # madteevee (imports fork, imports.81): the Refresh export request
from logger         import notice # madteevee (imports fork, imports.81): the guide-export lines that Kodi's log always gets
import checks_helpers # madteevee (imports fork, imports.76): the guide check and the library check
# madteevee (imports fork, imports.78): the hourly imports cycle's quiet-hour check
# (Tasks._importsCycle): the channels.json key, the render inputs and the guide
# coverage rule (renderers._placeable), and the show pictures file's name.
import importcfg_helpers
import picture_helpers
import renderers

from context_create import _auto

# madteevee (imports fork, imports.13 / C#10 Follow-up A): the M3U render,
# XMLTV render, atomic write, and the two M3U attr helpers (_m3u_attr_escape,
# _m3u_label_sanitize) all moved to resources/lib/renderers.py. Tasks no
# longer owns the writer pipeline — callers (Tasks.chkImports, Imports.
# syncAll, M3U._save, XMLTVS._save, server.py renumber) all dispatch to
# the module-level functions in renderers.py. Same WRITER_LOCK
# protection, same on-disk format. See the plan at
# /home/madalone/.claude/plans/misty-shimmying-liskov.md for details.


class Tasks(object):
    citems  = []
    cache   = SETTINGS.cache
    cacheDB = SETTINGS.cacheDB
    # madteevee (imports fork, imports.78): the quiet-hour record of the last
    # complete full imports cycle (checks_helpers.ImportsCycle), or None. Only
    # the imports thread reads or sets it (_importsCycle, _importsCycleDone); a
    # new service run starts without one, so its first cycle is a full one.
    _importsLastFull = None

    def __init__(self, service):
        self.service = service
        self.jsonRPC = service.jsonRPC
        self.player  = service.player
        self.monitor = service.monitor
        # imports fork (madteevee): live-imports sync runs on its OWN daemon
        # thread, decoupled from the priority queue. The queue's worker can
        # block for many seconds inside chkLibrary._exe (synchronous
        # cqueue.py:122 due to existing executor-submit semantics) which
        # starves any other queued task. A dedicated thread guarantees
        # imports sync fires regardless of queue state.
        self._startImportsThread()


    def _startImportsThread(self):
        """Spawn the daemon thread that runs chkImports on a 5-min interval.

        Idempotent: re-entry no-ops. Thread terminates on addon abort.
        """
        if getattr(self, '_imports_thread', None) is not None and self._imports_thread.is_alive():
            return
        # imports.59 (S13): service start time (monotonic) for the daily
        # export refresh's "running for 15 minutes" check.
        self._imports_started_at = time.monotonic()
        import threading
        KICK_POLL_SECS = 3          # how often to check the UI-set kick property
        # imports.23: auto-sync interval is now operator-configurable via the
        # 'Imports_Sync_Interval_Minutes' setting (spinner with presets:
        # Disabled, 5, 15, 30, 60, 120, 240, 480 min; default 5 = preserves
        # prior behavior). Read at the top of each outer-loop iteration
        # (below) so live config changes take effect on the next cycle —
        # same semantics as Run_While_Playing. Manual kicks via the
        # `chkImports.kick` property (UI Refresh buttons, per-edit kicks
        # from /imports/channel/edit.json) ALWAYS fire chkImports regardless
        # of this setting — the Disabled value only suppresses time-based
        # auto-sync.
        IMPORTS_INTERVAL_MAX_MINUTES = 480  # clamp ceiling matching the dropdown's largest option
        def _loop():
            try:
                # First-run: short delay so the addon's main init can complete
                # (Service / JSONRPC / property machinery) before we touch the
                # writable Channels/M3U/XMLTV singletons.
                if self.monitor.waitForAbort(5):
                    return

                # imports.43: boot-strategy dispatch. Reads `Imports_Boot_Strategy`
                # once at boot, dispatches based on operator choice. Default
                # 'disk_presence' (code 0) is a no-op — the per-import gate's
                # disk-presence check inside Imports.syncAll handles missing-M3U
                # recovery on the first chkImports cycle without any boot-time
                # action. 'eager_render' (code 1) renders channels.json's
                # existing import records to disk NOW (no HTTP). 'force_sync'
                # (code 2) carries `kick_scope='all'` into the first chkImports
                # call below, bypassing every import's refresh_interval_min
                # gate for one cycle. See plan at
                # /home/madalone/.claude/plans/declarative-stirring-rainbow.md
                # and the BOOT_STRATEGY_BY_CODE map in imports.py.
                try:
                    from imports import BOOT_STRATEGY_BY_CODE
                    boot_strategy_code = int(SETTINGS.getSettingInt('Imports_Boot_Strategy') or 0)
                    boot_strategy = BOOT_STRATEGY_BY_CODE.get(boot_strategy_code, 'disk_presence')
                except Exception:
                    boot_strategy = 'disk_presence'

                eager_kick_scope = None
                if boot_strategy == 'eager_render':
                    try:
                        self._eagerImportsRender()
                    except Exception as e:
                        self.log('imports thread, eager_render at boot failed: %s' % (e,),
                                 xbmc.LOGWARNING)
                elif boot_strategy == 'force_sync':
                    # Carry 'all' into the first chkImports call — bypasses every
                    # import's refresh_interval_min gate for one cycle. Subsequent
                    # cycles return to normal cadence (kick_scope reset on each
                    # iteration tail per existing imports.27 pattern).
                    eager_kick_scope = 'all'
                    self.log('imports thread, force_sync at boot — first cycle will refresh all imports',
                             xbmc.LOGINFO)

                # imports.25 / .27: carries the kick scope between the wait
                # loop and the next chkImports invocation. Pre-imports.27 this
                # was a boolean `was_kicked = False/True`; in imports.27 it
                # became the actual kick value (string) so syncAll can bypass
                # the per-import refresh_interval_min gate ONLY for the import
                # the operator targeted (or for 'all' on global kicks). The
                # 7 kick setters (server.py:982/1022/1227/1299/1442/1472 +
                # utilities.py:164) already write either 'all' or a specific
                # import_id, so the daemon just carries the value forward
                # verbatim without interpretation. None = no kick this cycle
                # (natural daemon wake).
                # imports.69: the line numbers above are history. A kick is
                # 'all', an import id or RENDER_ONLY_KICK (imports.56: a gated
                # cycle, no forced download). POST /imports.json, Orphans,
                # ↻ Refresh, the address re-check and _keepImportsKick merge
                # theirs into the pending kick (kick_helpers.set_kick, under
                # KICK_LOCK); the four channel endpoints in server.py and
                # utilities.py's "Refresh imports now" still write theirs
                # directly. The value taken is still carried forward verbatim.
                # imports.43: initial value sourced from boot-strategy dispatch
                # above — `force_sync` sets 'all'; other strategies leave None.
                kick_scope = eager_kick_scope
                while not self.monitor.abortRequested():
                    # imports.23: read interval setting fresh each cycle for
                    # live config changes. Defensive try/except + fallback to
                    # default 5 matches the tasks.py:305 pattern for
                    # Library_Walk_Interval.
                    try:
                        interval_mins = int(SETTINGS.getSettingInt('Imports_Sync_Interval_Minutes') or 0)
                    except Exception:
                        interval_mins = 5
                    if interval_mins <= 0:
                        interval_secs = 0  # 0 = auto-sync disabled (manual kicks still honored)
                    else:
                        interval_secs = max(5, min(IMPORTS_INTERVAL_MAX_MINUTES, interval_mins)) * 60

                    try:
                        self.chkImports(force_scope=kick_scope)
                    except Exception as e:
                        self.log('imports thread, chkImports failed: %s'%(e), xbmc.LOGERROR)
                    kick_scope = None  # imports.27: reset for next cycle (None = no force)
                    # One-shot post-cycle PVR.Scan trigger. No-op after first
                    # successful fire (or when toggle is off). Spawns its own
                    # daemon thread for the readiness probe so this loop's
                    # cadence isn't disturbed.
                    try:
                        self._maybeFirePVRScan()
                    except Exception as e:
                        self.log('imports thread, _maybeFirePVRScan failed: %s'%(e), xbmc.LOGWARNING)
                    # imports.23: wait loop with two exit conditions:
                    #   - Time-based: elapsed >= interval_secs (only if
                    #     auto-sync enabled, i.e. interval_secs > 0).
                    #   - Kick-based: operator hit Refresh in the dashboard.
                    #     Always honored — manual refresh works in any mode.
                    # When interval_secs == 0 (Disabled), the loop only exits
                    # via kick or Kodi abort — manual-refresh-only mode.
                    #
                    # Use the EXT (cross-thread) property variant for the kick —
                    # getProperty/setProperty thread-scope the key
                    # (`<key>.<instance>.<tid>`) so a kick set from the HTTP-
                    # server thread would never be visible to this daemon
                    # thread. Verified empirically pre-EXT fix: 24 edits via
                    # imports.html sat unprocessed for 5 min until the natural
                    # cycle fired.
                    elapsed = 0
                    last_defer_log = None  # dedupe deferred-kick log spam
                    while True:
                        if self.monitor.waitForAbort(KICK_POLL_SECS):
                            return
                        elapsed += KICK_POLL_SECS
                        # imports.59 (S13): daily guide-export refresh for
                        # playlist add-ons like Movistar+. Evaluated from this
                        # 3-second poll; the method itself runs at most every
                        # 5 minutes and does nothing while anyone is watching.
                        try:
                            self._maybeRefreshAddonExports()
                        except Exception as e:
                            self.log('imports thread, _maybeRefreshAddonExports failed: %s'%(e), xbmc.LOGWARNING)
                        # madteevee (imports fork, imports.81): a guide export asked for by ↻ Refresh
                        # or "Refresh imports now", then the watch that syncs the import once the
                        # add-on has written the new file. Here, before the KICK_LOCK section below:
                        # the watch queues its sync with set_kick, which takes that lock.
                        try:
                            self._requestExportsNow()
                        except Exception as e:
                            self.log('imports thread, export request failed: %s'%(e), xbmc.LOGWARNING)
                        try:
                            self._watchRequestedExports()
                        except Exception as e:
                            self.log('imports thread, export watch failed: %s'%(e), xbmc.LOGWARNING)
                        if interval_secs > 0 and elapsed >= interval_secs:
                            break  # time-based auto-sync interval expired
                        # madteevee (imports fork, imports.69): the read, the
                        # blocker checks and the clear run under KICK_LOCK, which
                        # the kick_helpers.set_kick callers take too (POST
                        # /imports.json, Orphans, ↻ Refresh, _chkAddress,
                        # _keepImportsKick). Before, a kick they set between this
                        # read and the clear was wiped together with the one
                        # taken. The four channel endpoints in server.py still
                        # write the kick directly, without the lock, until
                        # imports.71: such a kick can still be wiped here, and
                        # theirs can replace a pending one. Lock busy for 2 s:
                        # skip this poll, the kick stays set. KICK_LOCK is a
                        # plain Lock: nothing in here may call set_kick.
                        if not KICK_LOCK.acquire(timeout=KICK_LOCK_TIMEOUT):
                            continue
                        try:
                            kick = PROPERTIES.getEXTProperty('chkImports.kick', '')
                            if kick:
                                # Don't consume the kick unless chkImports CAN actually
                                # run right now. Previously, kicks fired during playback
                                # were silently swallowed: the wait loop would clear the
                                # property, fall through to chkImports(), which would
                                # then early-return due to Run_While_Playing — and the
                                # kick was lost. UI actions like ⟳ Renumber, Save, or
                                # ↻ Refresh would land server-side but their syncAll
                                # never ran, stranding the channels.json half-state
                                # (assigned_number=None on cleared channels) until the
                                # next natural cycle (or longer if playback
                                # continued). Now the kick survives until conditions
                                # allow chkImports to actually run.
                                blocker = None
                                if (self.service is not None
                                    and getattr(self.service, '_isPlaying', None)
                                    and self.service._isPlaying()):
                                    blocker = 'playback'
                                elif PROPERTIES.isRunning('Imports.syncAll'):
                                    blocker = 'syncAll-running'
                                elif PROPERTIES.isRunning('Builder.buildChannels'):
                                    # imports.14 / C#10 Follow-up B: kick survives
                                    # until Builder completes. UI actions
                                    # (⟳ Renumber, ↻ Refresh, Save) fired mid-build
                                    # are not lost — they fire ~3s after Builder's
                                    # chkRunning context manager releases the flag.
                                    blocker = 'builder-running'
                                if blocker is None:
                                    PROPERTIES.clrEXTProperty('chkImports.kick')
                                    self.log('imports thread, kick received (%s) — firing now'%(kick))
                                    # imports.27: carry the scope value through.
                                    # `kick` is either 'all' (global Refresh, batch
                                    # edit, etc.) or a specific import_id (Renumber,
                                    # Orphans, single-row Refresh). syncAll uses it
                                    # to scope the gate-bypass per-import.
                                    kick_scope = kick
                                    break  # fall out of wait → next chkImports iteration
                                # Defer: leave kick set; log once per (kick, blocker) so
                                # successive 3s polls don't spam the log while video plays.
                                state = (kick, blocker)
                                if state != last_defer_log:
                                    self.log('imports thread, kick (%s) deferred — %s; keeping kick set'%(kick, blocker))
                                    last_defer_log = state
                        except Exception:
                            pass
                        finally:
                            KICK_LOCK.release()   # also on the `break` above
            except Exception as e:
                self.log('imports thread, fatal: %s'%(e), xbmc.LOGERROR)
        self._imports_thread = threading.Thread(target=_loop, name='pseudotv-imports', daemon=True)
        self._imports_thread.start()
        # imports.23: interval is now per-cycle dynamic; log the initial
        # value but note runtime re-read.
        try:
            initial_mins = int(SETTINGS.getSettingInt('Imports_Sync_Interval_Minutes') or 0)
        except Exception:
            initial_mins = 5
        self.log('_startImportsThread, daemon thread started (initial interval = %s, dynamic per-cycle via Imports_Sync_Interval_Minutes)'
                 % ('Disabled' if initial_mins <= 0 else '%d min' % initial_mins))


    def _maybeFirePVRScan(self):
        """One-shot post-first-cycle PVR.Scan trigger.

        Probes for IPTV Simple's readiness via PVR.GetClients (in a separate
        daemon thread so the imports loop isn't blocked), then sends a single
        PVR.Scan to bump it into reading our fresh M3U+XML. Speeds up
        "Kodi-start → EPG-visible" when Kodi PVR Manager hasn't initialized
        IPTV Simple by the time chkImports cycle 1 has written the files.

        Honors the `Imports_PVR_Scan_After_Sync` setting (default on).
        Fires once per Kodi process lifetime — subsequent cycles let
        IPTV Simple's own m3uRefreshIntervalMins polling handle change
        detection.
        """
        if getattr(self, '_pvr_scan_done', False):
            return
        try:
            if not SETTINGS.getSettingBool('Imports_PVR_Scan_After_Sync'):
                return
        except Exception:
            return
        # Mark immediately to prevent any race from spawning multiple probe
        # threads. Worst case (probe fails), the user gets the fallback
        # IPTV Simple polling cadence — same as if the setting were off.
        self._pvr_scan_done = True

        import threading
        def _probe_and_fire():
            try:
                deadline = time.time() + 90  # cap probe at 90 sec
                while time.time() < deadline:
                    if self.monitor.waitForAbort(5):
                        return
                    try:
                        client = self.service.jsonRPC.getPVRClient(PVR_CLIENT_ID)
                        # Kodi's PVR.GetClients response doesn't include a
                        # `connected`/`enabled` flag — the client is in the
                        # list iff PVR Manager has registered it. So
                        # presence + a clientid is the readiness signal.
                        if client and client.get('clientid') is not None:
                            clientid = client.get('clientid')
                            self.log('PVR scan probe: IPTV Simple registered (clientid=%s) — firing PVR.Scan'
                                     % clientid, xbmc.LOGINFO)
                            self.service.jsonRPC.PVRScan(clientid)
                            return
                    except Exception as e:
                        self.log('PVR scan probe: poll failed: %s'%(e), xbmc.LOGWARNING)
                self.log('PVR scan probe: no PVR client ready in 90s — skipping PVR.Scan',
                         xbmc.LOGWARNING)
            except Exception as e:
                self.log('PVR scan probe: fatal: %s'%(e), xbmc.LOGERROR)
        threading.Thread(target=_probe_and_fire, name='pseudotv-pvr-scan', daemon=True).start()


    def _maybeRefreshAddonExports(self):
        """imports.59 (S13): ask a playlist add-on that exports its own guide
        (replay_helpers.KNOWN_EXPORTERS -- Movistar+) for a fresh export about
        once a day, while nobody is watching.

        Movistar+ re-exports only at Kodi start (and only when its files are
        over 6 h old), and this box runs for days without a restart, so its
        replay links would run out. RunPlugin of the export action is what
        Movistar+'s own settings button and start-up service do. Fire-and-
        forget: the import sync picks the new file up at its next cycle.

        Called from the imports thread's kick-poll loop; evaluates at most
        every EXPORT_CHECK_INTERVAL_S. Cheap checks come first -- nothing
        loaded in the player, screensaver on, no input for 30 min, service up
        for 15 min, not every eligible import fired within 20 h (in-memory,
        per import id) -- and only then is channels.json read. An import
        fires when it is enabled, has a known exporter, at least one of its
        live channels uses link-based catch-up (link_replay_days, so a
        restored non-link catch-up row stops this too), the add-on is
        installed and enabled, its own export setting is on, and its guide
        file is at least 20 h old or missing. replay_helpers.export_due makes
        the time decision. The file's age comes from Imports._localFileState
        (os.stat), the same check the import sync's local read and its
        new-links trigger use, so all three look at the same file. Uses
        getInfoBool('HasAddon(...)'), never the install/enable-capable
        Settings.hasAddon.

        madteevee (imports fork, imports.81): a PAUSED player (Player.Paused,
        checked only when HasMedia) no longer blocks: it passes after
        EXPORT_MIN_IDLE_PAUSED_S (an hour) with no input, the screensaver on
        (replay_helpers.export_due(paused=True)). The import checks are
        _linkExportImports and _exporterReady, shared with _requestExportsNow,
        and a request is watched like a Refresh's (_watchExport): its import
        syncs as soon as the new file is written, and a Refresh meanwhile
        waits for it instead of asking again.
        """
        now = time.monotonic()
        last = getattr(self, '_export_checked_at', None)
        if last is not None and now - last < replay_helpers.EXPORT_CHECK_INTERVAL_S:
            return
        self._export_checked_at = now
        fired = getattr(self, '_export_fired_at', None)   # {import id: monotonic time of the last request}
        if fired is None:
            fired = self._export_fired_at = {}

        has_media = BUILTIN.getInfoBool('HasMedia', 'Player')   # playing or paused
        paused = has_media and BUILTIN.getInfoBool('Paused', 'Player')
        if has_media and not paused:
            return
        screensaver_on = BUILTIN.getInfoBool('ScreenSaverActive', 'System')
        if not screensaver_on:
            return
        idle_s = BUILTIN.getIdle()
        if idle_s < (replay_helpers.EXPORT_MIN_IDLE_PAUSED_S if paused else replay_helpers.EXPORT_MIN_IDLE_S):
            return
        uptime_s = now - getattr(self, '_imports_started_at', now)
        if uptime_s < replay_helpers.EXPORT_MIN_UPTIME_S:
            return
        known = getattr(self, '_export_candidates', None)
        if known and all(iid in fired and now - fired[iid] < replay_helpers.EXPORT_MIN_REFIRE_S for iid in known):
            return

        channels = Channels()
        imports  = list(channels.getImports() or [])
        records_by_import = {}
        for rec in channels.getChannels() or []:
            if isinstance(rec, dict):
                records_by_import.setdefault(rec.get('import_source'), []).append(rec)
        del channels
        from imports import Imports

        candidates = set()
        requested  = set()   # add-on ids whose export was requested in this pass
        for iid, exporter in self._linkExportImports(imports, records_by_import):
            candidates.add(iid)
            since = (now - fired[iid]) if iid in fired else None
            if since is not None and since < replay_helpers.EXPORT_MIN_REFIRE_S:
                continue
            addon_id, spec, links_path = exporter
            if addon_id in requested:
                fired[iid] = now   # the same add-on's export was just requested for another import
                self._watchExport(iid, addon_id, links_path, Imports._localFileState(links_path), now)
                continue
            if not self._exporterReady(iid, exporter, '_maybeRefreshAddonExports'):
                continue
            # imports.59 (S13): None = missing or can't be stat'ed -- due too
            # (export_due), still at most once per 20 h.
            state = Imports._localFileState(links_path)
            file_age_s = (time.time() - state[1] / 1e9) if state is not None else None
            if not replay_helpers.export_due(file_age_s, uptime_s, has_media, screensaver_on, idle_s, since,
                                             paused=paused):
                continue
            BUILTIN.executebuiltin(spec['action'])
            fired[iid] = now
            requested.add(addon_id)
            self._watchExport(iid, addon_id, links_path, state, now)
            age_text = 'file missing' if file_age_s is None else 'file %.1f h old' % (file_age_s / 3600.0)
            if paused:
                age_text += ', a video is paused'
            self.notice('[%s] _maybeRefreshAddonExports, asked %s for a fresh guide export (%s)'
                        %(iid, spec.get('name') or addon_id, age_text))
        self._export_candidates = candidates


    def _linkExportImports(self, imports, records_by_import):
        """madteevee (imports fork, imports.81): [(import id, exporter)] for the
        imports whose playlist add-on can be asked for a guide export: enabled,
        a known exporter (replay_helpers.exporter_for) and at least one live
        channel on link-based catch-up (link_replay_days). No Kodi calls; moved
        unchanged out of _maybeRefreshAddonExports (imports.59, S13), which
        shares it with _requestExportsNow."""
        found = []
        for cfg in imports:
            if not isinstance(cfg, dict) or not cfg.get('id') or not cfg.get('enabled', True):
                continue
            exporter = replay_helpers.exporter_for(cfg)
            if exporter is None:
                continue
            if not replay_helpers.link_replay_days(records_by_import.get(cfg['id'])):
                continue
            found.append((cfg['id'], exporter))
        return found


    def _exporterReady(self, iid, exporter, caller):
        """madteevee (imports fork, imports.81): True when the import's playlist
        add-on is installed and enabled (getInfoBool, never the install/enable-
        capable Settings.hasAddon) and its own export setting is on; an
        unreadable setting is logged and counts as off. Moved unchanged out of
        _maybeRefreshAddonExports (imports.59, S13)."""
        addon_id, spec, links_path = exporter
        if not (BUILTIN.getInfoBool('HasAddon(%s)'%(addon_id), 'System')
                and BUILTIN.getInfoBool('AddonIsEnabled(%s)'%(addon_id), 'System')):
            return False
        try:
            return bool(xbmcaddon.Addon(addon_id).getSettingBool(spec['setting']))
        except Exception:   # the always-on line names the setting, never the error text (imports.70 A12)
            self.notice('[%s] %s, could not read %s setting %s'%(iid, caller, addon_id, spec['setting']))
            return False


    def _watchExport(self, iid, addon_id, links_path, state, now):
        """madteevee (imports fork, imports.81): start watching an import's
        guide file after its add-on was asked for an export (by the daily
        refresh or a Refresh): `state` is the file before the request
        (Imports._localFileState). _watchRequestedExports reads the watch."""
        watch = getattr(self, '_export_watch', None)
        if watch is None:
            watch = self._export_watch = {}
        watch[iid] = {'addon_id': addon_id, 'path': links_path, 'before': state, 'since': now,
                      'last': state, 'stable_since': now, 'changed_at': None}


    def _requestExportsNow(self):
        """madteevee (imports fork, imports.81): the dashboard's ↻ Refresh
        (export: true) and Kodi's "Refresh imports now" record an export request
        (kick_helpers.EXPORT_REQUEST_PROP: an import id or 'all'). Taken here,
        from the imports thread's 3-second poll: each import in its scope that
        _linkExportImports and _exporterReady allow, whose guide file is missing
        or at least EXPORT_ON_REFRESH_MIN_AGE_S (an hour) old, gets the add-on's
        own export action (what its settings button runs). Not gated by the
        player or the screensaver: the user asked, so the add-on's notifications
        may show over a video. One request per add-on until its watch ends
        (_watchRequestedExports); it counts as the daily refresh's request too
        (_export_fired_at). Before, ↻ Refresh only re-read the old file (the
        Movistar+ guide file was 43 h old on 2026-12-24).

        In the service's first EXPORT_MIN_UPTIME_S the request stays set: the
        add-on's own export at Kodi start (Movistar+'s service.py, when its
        file is over 6 h old) may still be running, about 80 s on 2026-12-22,
        and a second one would write the same file. By then that export has
        written its file and the hour rule skips it."""
        now = time.monotonic()
        if now - getattr(self, '_imports_started_at', now) < replay_helpers.EXPORT_MIN_UPTIME_S:
            if PROPERTIES.getEXTProperty(EXPORT_REQUEST_PROP, '') and not getattr(self, '_export_wait_logged', False):
                self._export_wait_logged = True
                self.notice('_requestExportsNow, a Refresh waits for the first %d minutes after Kodi starts '
                            '(the add-on may still be writing its own start-up export)'
                            % (replay_helpers.EXPORT_MIN_UPTIME_S // 60))
            return
        scope = take_request(PROPERTIES, EXPORT_REQUEST_PROP)
        if not scope:
            return
        fired = getattr(self, '_export_fired_at', None)
        if fired is None:
            fired = self._export_fired_at = {}
        watch = getattr(self, '_export_watch', None) or {}

        channels = Channels()
        imports  = list(channels.getImports() or [])
        records_by_import = {}
        for rec in channels.getChannels() or []:
            if isinstance(rec, dict):
                records_by_import.setdefault(rec.get('import_source'), []).append(rec)
        del channels
        from imports import Imports

        waiting = {w['addon_id'] for w in watch.values()}
        requested = set()   # add-on ids asked in this pass
        for iid, exporter in self._linkExportImports(imports, records_by_import):
            if scope != KICK_ALL and request_text(iid) != scope:
                continue
            addon_id, spec, links_path = exporter
            name = spec.get('name') or addon_id
            state = Imports._localFileState(links_path)
            if addon_id in requested:   # the same add-on's export was just requested for another import
                fired[iid] = now
                self._watchExport(iid, addon_id, links_path, state, now)
                continue
            if addon_id in waiting:
                self.notice('[%s] _requestExportsNow, a %s guide export asked for earlier is still awaited'
                            %(iid, name))
                continue
            if not self._exporterReady(iid, exporter, '_requestExportsNow'):
                self.notice('[%s] _requestExportsNow, %s is not installed or enabled, or its own export setting is '
                            'off: no export asked' %(iid, name))
                continue
            file_age_s = (time.time() - state[1] / 1e9) if state is not None else None
            if file_age_s is not None and file_age_s < replay_helpers.EXPORT_ON_REFRESH_MIN_AGE_S:
                self.notice('[%s] _requestExportsNow, the %s guide file is only %.1f h old: no new export asked'
                            %(iid, name, file_age_s / 3600.0))
                continue
            BUILTIN.executebuiltin(spec['action'])
            fired[iid] = now
            requested.add(addon_id)
            self._watchExport(iid, addon_id, links_path, state, now)
            age_text = 'file missing' if file_age_s is None else 'file %.1f h old' % (file_age_s / 3600.0)
            self.notice('[%s] _requestExportsNow, asked %s for a fresh guide export (Refresh, %s)'
                        %(iid, name, age_text))


    def _watchRequestedExports(self):
        """madteevee (imports fork, imports.81): after _requestExportsNow, watch
        each import's guide file (Imports._localFileState, a stat) at every
        3-second poll. Once it differs from the file before the request and has
        stayed the same for EXPORT_WATCH_STABLE_S, queue a sync of that import
        (set_kick; the poll loop's rules still apply, e.g. no sync during
        playback), so the new file is read within seconds instead of at the
        next imports cycle (60 min here, the S17 trigger). No new file within
        EXPORT_WATCH_TIMEOUT_S of the request (a logged-out add-on writes
        nothing), or a new one still changing EXPORT_WATCH_TIMEOUT_S after its
        first change: one warning and the watch ends. A file that changed while
        a long sync kept the poll away is judged when the poll is back, from its
        first change seen. Must not run inside the poll's KICK_LOCK section:
        set_kick takes the lock."""
        watch = getattr(self, '_export_watch', None)
        if not watch:
            return
        now = time.monotonic()
        from imports import Imports
        for iid in list(watch):
            w = watch[iid]
            state = Imports._localFileState(w['path'])
            if state is not None and state != w['before']:
                if w['changed_at'] is None:
                    w['changed_at'] = now
                if state != w['last']:
                    w['last'], w['stable_since'] = state, now
                elif now - w['stable_since'] >= replay_helpers.EXPORT_WATCH_STABLE_S:
                    del watch[iid]
                    set_kick(PROPERTIES, iid)
                    self.notice('[%s] _watchRequestedExports, the new guide file is written: sync queued'%(iid))
                    continue
                if now - w['changed_at'] >= replay_helpers.EXPORT_WATCH_TIMEOUT_S:
                    del watch[iid]
                    self.notice('[%s] _watchRequestedExports, the new guide file kept changing for %d minutes: '
                                'no sync queued (the next imports cycle reads it)'
                                %(iid, (now - w['changed_at']) // 60))
            elif now - w['since'] >= replay_helpers.EXPORT_WATCH_TIMEOUT_S:
                del watch[iid]
                self.notice('[%s] _watchRequestedExports, no new guide file within %d minutes of the request '
                            '(check the add-on is still logged in)'
                            %(iid, (now - w['since']) // 60))


    def log(self, msg, level=xbmc.LOGDEBUG):
        return log('%s: %s'%(self.__class__.__name__,msg),level)


    def notice(self, msg):
        # madteevee (imports fork, imports.81): a line Kodi's log always gets (logger.notice, as
        # Service.notice in imports.70). log() drops INFO and WARNING while Debug_Enable is off, so the
        # guide-export lines (asked, waits, skipped, sync queued, given up) never showed; a few per
        # Refresh press or per day.
        return notice('%s: %s'%(self.__class__.__name__,msg))


    def _client(self):
        self.service._que(self.monitor.chkIdle,1)
        self.service._que(self.chkHTTP        ,1)
        self.service._que(self.chkInstanceID  ,1)
        self.service._que(self.chkPVRBackend  ,1)
        self.service._que(self.chkDebugging   ,1)
        self.log('_initialize, _client...')
        
        
    def _host(self):
        self._client()
        self.service._que(self.chkDirs,1)
        self.service._que(self.chkBackup,1)
        # madteevee (imports fork, imports.75): chkCrash is gone with the crash marker it
        # read (JSONRPC.detectRPCCrash, removed: see JSONRPC.requestList).
        # madteevee (imports fork, imports.76): the library check's start rule, before the first
        # pass of chkQueTimer (whose guide check reads what it publishes)
        self.service._que(self.chkLibraryStart,1)
        self.log('_initialize, _host...')
    
    
    def chkHTTP(self):
        timerit(HTTP)(0.1,self.service)
        self.log('chkHTTP')
        
        
    def chkInstanceID(self):
        self.log('chkInstanceID')
        PROPERTIES.getInstanceID()
        

    def chkWizard(self):
        self.log('chkWizard')
        if not SETTINGS.hasWizardRun():
            BUILTIN.executescript('special://home/addons/%s/resources/lib/utilities.py, Run_Wizard'%(ADDON_ID))
            

    def chkDebugging(self):
        self.log('chkDebugging')
        if SETTINGS.getSettingBool('Debug_Enable'):
            if DIALOG.yesnoDialog(LANGUAGE(32142),autoclose=4):
                self.log('_chkDebugging, disabling debugging.')
                SETTINGS.setSettingBool('Debug_Enable',False)
                DIALOG.notificationDialog(LANGUAGE(32025))
        #Force enable Kodi Debugging when enabled in PseudoTV via JSONRPC only if Kodi access allowed by user.
        if SETTINGS.getSettingBool('Enable_Kodi_Access'):
            self.jsonRPC.toggleShowLog(SETTINGS.getSettingBool('Debug_Enable'))
                    
             
    def chkDiscovery(self):
        timerit(Discovery)(0.1,*(self.service, Multiroom(service=self.service)))
        self.log('chkDiscovery')
         
         
    def chkBackup(self):
        self.log('chkBackup')
        Backup().hasBackup()


    def chkPVRBackend(self): 
        self.log('chkPVRBackend')
        if SETTINGS.hasAddon(PVR_CLIENT_ID,notify=True):
            if not SETTINGS.hasPVRInstance():
                SETTINGS.setPVRRemote(PROPERTIES.getRemoteHost(), PROPERTIES.getFriendlyName(), cache=False)


    def chkQueTimer(self):
        self.log('chkQueTimer')
        self._chkEpochTimer('chkVersion'      , self.chkVersion       , 43200 , 1)#12HRS
        self._chkEpochTimer('chkKodiSettings' , self.chkKodiSettings  , 10800 , 1)#3HRS
        self._chkEpochTimer('chkCacheClean'   , self.chkCacheClean    , 3600  , 1)#1HR
        self._chkEpochTimer('chkDiscovery'    , self.chkDiscovery     , 300   , 1)#5MINS
        self._chkEpochTimer('chkQUES'         , self.chkQUES          , 120   , 1)#2MINS
        # madteevee (imports fork, imports.71): the service's channel list on a timer of its own
        # (chkServiceChannels); host and client both play Custom channels.
        self._chkEpochTimer('chkServiceChannels', self.chkServiceChannels, 300 , 1)#5MINS

        if not self.service.isClient:
            self._chkEpochTimer('chkFiles'    , self.chkFiles         , 600   , 1)#10MINS
            # madteevee (imports fork, imports.76): the library walk (chkLibrary) by Library_Check_Mode:
            # on its timer, or when the library changed (_chkLibraryCheck).
            self._chkLibraryCheck()
            # imports fork (madteevee): chkImports runs on its OWN daemon thread
            # (Tasks._startImportsThread) — NOT through this queue. The priority
            # queue can block on chkLibrary's synchronous _exe, which would
            # starve imports sync indefinitely on first-install.

        #immediate run, bypass schedule
        self._chkPropTimer('chkPVRRefresh'    , self.chkPVRRefresh    , 1)
        self._chkPropTimer('chkChanged'       , self.chkChanged       , 3)
        # madteevee (imports fork, imports.76): the guide check, host only: chkChannels at Kodi's
        # start, then every Guide_Check_Interval hours (1-6, default 1; checks_helpers), so a
        # top-up that built nothing is tried again within the hour. Before, the guides were topped
        # up only at the end of the library walk (every 12 h on the box): on 2026-12-06 a top-up
        # right after the reboot built nothing and one channel's guide ran out. Queued after the
        # chkChanged line on purpose: both are priority 3 and run in the order queued, so a
        # dashboard edit's build is queued first and the check then leaves that channel alone
        # (chkChannels drops the channels whose build is waiting). Its job is the same
        # self.chkChannels the library walk (chkLibrary) and chkFiles queue, so the queue keeps
        # one of them (CustomQueue._exists).
        if not self.service.isClient:
            self._chkEpochTimer('chkGuides', self.chkChannels, checks_helpers.guide_check_seconds(SETTINGS.getSettingInt('Guide_Check_Interval')), 3)


    def _chkLibraryCheck(self):
        """madteevee (imports fork, imports.76): the library walk (chkLibrary), on every pass of
        chkQueTimer (host only), by Library_Check_Mode.
        'On a timer': exactly the timer before imports.76: at service start, then every
        Library_Walk_Interval hours (default 12, range 1-72).
        'When the library changes' (the default): only when the check is due
        (checks_helpers.LIBRARY_DUE_KEY: a minute after Kodi finished a library scan or clean,
        Rebuild Library, or the start rule of chkLibraryStart) and no library scan is running;
        the walk then waits for the next pass. The library list only feeds the Channel
        Manager's Autotune and Predefined choices and the first-run autotune; the channels'
        guides are kept filled by the guide check (chkQueTimer's 'chkGuides') either way."""
        if checks_helpers.library_on_timer(SETTINGS.getSettingInt('Library_Check_Mode')):
            self._chkEpochTimer('chkLibrary'  , self.chkLibrary       , max(1, SETTINGS.getSettingInt('Library_Walk_Interval') or 12) * 3600 , 2)
        elif checks_helpers.take_library_due(PROPERTIES, time.time(), self._libraryScanning):
            self.log('_chkLibraryCheck, the library changed: queuing chkLibrary')
            self.service._que(self.chkLibrary, 2)


    def _libraryScanning(self) -> bool:
        """madteevee (imports fork, imports.76): Kodi is scanning its video or music library
        (BUILTIN.isScanning asks for both at once, so it can't tell a video scan alone)."""
        return bool(BUILTIN.getInfoBool('IsScanningVideo') or BUILTIN.getInfoBool('IsScanningMusic'))


    def chkLibraryStart(self):
        """madteevee (imports fork, imports.76): the library check at service start, queued once by
        _host before the first pass of chkQueTimer. Nothing in 'On a timer' mode (the timer walks at
        once). 'When the library changes': no walk at start, as long as library.json holds the list:
        - the has.<type> flags (the first-run autotune reads them) are published from library.json
          (Library.publishLibrary), as a walk would have published them;
        - the check is due now when library.json holds nothing (a new install, or a file that
          could not be read), so the list is built once;
        - due in a minute when a library scan is running (Kodi starts its own start-up scan before
          the add-on's service, so its end may come before the service listens), or when Kodi
          updates its library at start (videolibrary.updateonstartup; musiclibrary.updateonstartup
          too while music isn't skipped)."""
        if checks_helpers.library_on_timer(SETTINGS.getSettingInt('Library_Check_Mode')): return
        skip_music = SETTINGS.getSettingBool('Skip_Music_Library')
        types = checks_helpers.library_walk_types(AUTOTUNE_TYPES, skip_music)
        try: listed = Library(service=self.service).publishLibrary(types)
        except Exception as e:
            self.log('chkLibraryStart, library.json could not be read (%s): it counts as empty' % (e,), xbmc.LOGWARNING)
            listed = False
        now = int(time.time())
        if not listed:
            why, due = 'library.json holds nothing', now
        elif self._libraryScanning():
            why, due = 'a library scan is running', now + checks_helpers.LIBRARY_SETTLE_S
        elif any(self.jsonRPC.getSettingValue(key, default=False) is True for key in
                 ['videolibrary.updateonstartup'] + ([] if skip_music else ['musiclibrary.updateonstartup'])):
            why, due = 'Kodi updates its library at start', now + checks_helpers.LIBRARY_SETTLE_S
        else:
            self.log('chkLibraryStart, library.json is listed: no library check at start')
            return
        checks_helpers.mark_library_due(PROPERTIES, due)
        self.log('chkLibraryStart, %s: the library check is due in %ss' % (why, due - now))

        
    #_chkEpochTimer trigger - Time = 0 == Run
    def _chkEpochTimer(self, key, func, runevery=900, priority=-1, nextrun=None, *args, **kwargs):
        if nextrun is None: nextrun = int(PROPERTIES.getEXTProperty(key,'0')) # nextrun == 0 => force que
        epoch = int(time.time())
        if epoch >= nextrun:
            self.log('_chkEpochTimer, key = %s, last run %s' % (key, epoch - nextrun))
            PROPERTIES.setEXTProperty(key, (epoch + runevery))
            self.service._que(func, priority, *args, **kwargs)


     #_chkPropTimer trigger - True == Run
    def _chkPropTimer(self, key, func, priority=-1, *args, **kwargs):
        if PROPERTIES.getPropTimer(key):
            # v.44 chkChanged debounce: defer queueing chkChanged if a Builder.buildChannels
            # task is currently running. Otherwise multiple chkChanged ticks (separated by
            # SERVICE_INTERVAL) can each queue fresh Builder()-bound buildChannels tasks per
            # channel — and since the bound method on each fresh Builder instance is a distinct
            # Python object, cqueue._exists package-equality dedup (cqueue.py:126) doesn't
            # recognize them as duplicates. Property stays True so the next tick after the
            # build completes will retry. FORK_NOTES priority #3.
            if key == 'chkChanged' and PROPERTIES.isRunning('Builder.buildChannels'):
                # imports.50: promoted to LOGINFO so operator can see why a
                # /channels/rebuild.json kick appears to do nothing for minutes
                # when Builder is mid-build. Default LOGDEBUG was invisible
                # with Kodi's debug.showloginfo=false (which is the recommended
                # operator config — debug overlay is intrusive on-screen).
                self.log('_chkPropTimer, %s deferred (Builder.buildChannels running)'%(key), xbmc.LOGINFO)
                return
            self.log('_chkPropTimer, key = %s'%(key))
            # imports.19: was clrEXTProperty(key) which targets the raw key, but
            # set/getPropTimer above operate on '<ADDON_ID>.<key>'. The clear
            # silently missed; property stayed True; chkQueTimer re-queued every
            # 15 s. clrPropTimer mirrors the namespacing of its siblings.
            PROPERTIES.clrPropTimer(key)
            self.service._que(func, priority, *args, **kwargs)
            

    @cacheit(expiration=datetime.timedelta(minutes=15))
    def getOnlineVersion(self):
        try:    ONLINE_VERSION = re.compile('" version="(.+?)" name="%s"'%(ADDON_NAME)).findall(str(Globals.requestURL(ADDON_URL)))[0]
        except Exception: ONLINE_VERSION = ADDON_VERSION
        self.log('getOnlineVersion, version = %s'%(ONLINE_VERSION))
        return ONLINE_VERSION
        
        
    def chkVersion(self):
        update = False
        ONLINE_VERSION = self.getOnlineVersion()
        if ADDON_VERSION < ONLINE_VERSION: 
            update = True
            DIALOG.notificationDialog(LANGUAGE(30073)%(ONLINE_VERSION))
        elif ADDON_VERSION > (SETTINGS.getCacheSetting('lastVersion', checksum=ADDON_VERSION, revive=True) or '0.0.0'):
            SETTINGS.setCacheSetting('lastVersion',ADDON_VERSION, checksum=ADDON_VERSION)
            BUILTIN.executescript('special://home/addons/%s/resources/lib/utilities.py, Show_Changelog'%(ADDON_ID))
        self.log('chkVersion, update = %s, installed version = %s, online version = %s'%(update,ADDON_VERSION,ONLINE_VERSION))
        SETTINGS.setSetting('Update_Status',{'True':'[COLOR=yellow]%s [B]v.%s[/B][/COLOR]'%(LANGUAGE(32168),ONLINE_VERSION),'False':'None'}[str(update)])


    def chkKodiSettings(self):
        self.log('chkKodiSettings')
        # When 'Decouple_Kodi_PVR' is enabled, the user has opted to make pseudotv's
        # Min_Days, Max_Days, and OSD_Timer authoritative. Skip the auto-sync from
        # Kodi's PVR settings (epg.pastdaystodisplay / epg.futuredaystodisplay /
        # pvrmenu.displaychannelinfo) so the user's values aren't overwritten hourly.
        if SETTINGS.getSettingBool('Decouple_Kodi_PVR'):
            self.log('chkKodiSettings, Decouple_Kodi_PVR enabled; skipping Kodi PVR sync')
            return
        MIN_GUIDEDAYS = SETTINGS.setSettingInt('Min_Days' ,self.jsonRPC.getSettingValue('epg.pastdaystodisplay'     ,default=1))
        MAX_GUIDEDAYS = SETTINGS.setSettingInt('Max_Days' ,self.jsonRPC.getSettingValue('epg.futuredaystodisplay'   ,default=3))
        OSD_TIMER     = SETTINGS.setSettingInt('OSD_Timer',self.jsonRPC.getSettingValue('pvrmenu.displaychannelinfo',default=5))


    def chkCacheClean(self):
        # imports.54: sole force=True caller of cache cleanup. Maintenance
        # used to run inline in whichever thread constructed a Cache() first
        # after the Max_Days window (unit = hours) — for channel tunes that
        # meant the whole purge + VACUUM ran behind Kodi's busy spinner
        # (observed live 2026-08-28: 15m20s on a 134 MB cache.db). Every
        # constructor now defers; this service-queue task is the only place
        # the purge actually runs. Hourly check is cheap — the real cadence
        # gate (lastexecuted + Max_Days) lives in _Cache.chkCleanup.
        self.log('chkCacheClean')
        self.cacheDB.chkCleanup(force=True)


    def chkDirs(self):
        [(self.log('chkDirs, creating [%s]'%(folder)),FileAccess.makedirs(folder)) for folder in [LOGO_LOC,FILLER_LOC,TEMP_LOC,TEMP_IMAGE_LOC] if not FileAccess.exists(os.path.join(folder,''))]


    def chkFiles(self):
        for file in [CHANNELFLEPATH,M3UFLEPATH,XMLTVFLEPATH,GENREFLEPATH]:
            if not FileAccess.exists(file):
                self.log('chkFiles, missing [%s]'%(file))
                return self.service._que(self.chkChannels,3)


    def chkFillers(self, channels=None, silent=None):
        if silent is None: silent = BUILTIN.isPlaying()
        self.log('chkFillers')
        # if channels is None: channels = self.getChannels())))
        # if len(channels) > 0:
            # for fidx, ftype in enumerate(FILLER_TYPES):
                # fpath = os.path.join(FILLER_LOC,ftype.lower(),'')
                # if not FileAccess.exists(fpath): FileAccess.makedirs(fpath)
                
                # for cidx, citem in enumerate(channels):
                    # cpath = os.path.join(fpath, citem.get('name','').lower())
                    # if not FileAccess.exists(cpath): FileAccess.makedirs(cpath)
                    
                    # for gidx, genres in channels()
                    
                    # if not FileAccess.exists(os.path.join(FILLER_LOC,ftype.lower(),genre.lower(),'')):
                        # FileAccess.makedirs(os.path.join(FILLER_LOC,ftype.lower(),''))
                
                # for ftype in FILLER_TYPES[1:]:
                    # for genre in genres:
                        # if not FileAccess.exists(os.path.join(FILLER_LOC,ftype.lower(),genre.lower(),'')):
                            # pDialog = DIALOG.progressBGDialog(int(idx*50//len(channels)), pDialog, message='%s: %s'%(genre,int(idx*100//len(channels)))+'%', header='%s, %s'%(ADDON_NAME,LANGUAGE(32179)))
                            # FileAccess.makedirs(os.path.join(FILLER_LOC,ftype.lower(),genre.lower()))
                    
                    # if not FileAccess.exists(os.path.join(FILLER_LOC,ftype.lower(),citem.get('name','').lower())):
                        # if ftype.lower() == 'adverts': IGNORE = IGNORE_CHTYPE + MOVIE_CHTYPE
                        # else:                          IGNORE = IGNORE_CHTYPE
                        # if citem.get('name') and not citem.get('radio',False) and citem.get('type') not in IGNORE: 
                            # pDialog = DIALOG.progressBGDialog(int(idx*50//len(channels)), pDialog, message='%s: %s'%(citem.get('name'),int(idx*100//len(channels)))+'%', header='%s, %s'%(ADDON_NAME,LANGUAGE(32179)))
                            # FileAccess.makedirs(os.path.join(FILLER_LOC,ftype.lower(),citem['name'].lower()))
            # pDialog = DIALOG.progressBGDialog(100, pDialog, message=LANGUAGE(32025), header='%s, %s'%(ADDON_NAME,LANGUAGE(32179)))
        

    def chkLibrary(self, types=None, silent=None):
        if silent is None: silent = BUILTIN.isPlaying()
        self.log("chkLibrary, types = %s, silent = %s"%(types,silent))
        complete = set()
        # madteevee (imports fork): persistent background progress dialog
        # spanning the entire library walk. chkLibrary triggers chkChannels
        # on completion (which then triggers Builder), but the walk itself
        # is a 1-10-min JSON-RPC-heavy operation with no on-screen
        # indicator. Operator was waiting for a build to start after adding
        # channels and saw nothing — looked broken. This toast surfaces
        # the activity so operator knows the system is alive and working
        # toward the build. Suppressed for "single library type" re-queue
        # paths (`types is not None`) which are interrupted-walk retries.
        # Gated by `Imports_Library_Walk_Toast` setting (default ON) so
        # operator can silence the indicator if preferred.
        # NOT silenced during playback — DialogProgressBG is a small
        # top-right indicator (or top full-width depending on skin) and
        # less intrusive than a notification.
        lib_progress = None
        is_full_walk = types is None
        # madteevee (imports fork, imports.75): `except Exception:` in this file, not a bare `except:`,
        # which also caught SystemExit and KeyboardInterrupt (2026-12-02 review, A10).
        try:    _show_toast = SETTINGS.getSettingBool('Imports_Library_Walk_Toast')
        except Exception: _show_toast = True
        if is_full_walk and _show_toast:
            try:
                lib_progress = xbmcgui.DialogProgressBG()
                lib_progress.create(ADDON_NAME, 'Library walk: starting')
            except Exception as _lp_e:
                self.log("chkLibrary, DialogProgressBG create failed: %s"%(_lp_e), xbmc.LOGWARNING)
                lib_progress = None
        try:
            library  = Library(service=self.service, writable=True)
            library.searchRecommended()
            if types is None: types = AUTOTUNE_TYPES
            # madteevee (imports fork): if operator has `Skip_Music_Library`
            # set (which already short-circuits Library.getMusicInfo() to
            # return empty), also skip the music-typed AUTOTUNE_TYPES
            # iterations entirely. Previously chkLibrary still did the
            # full JSON-RPC roundtrip for "Music Genres" and "Mixed Music"
            # before getting an empty result — wasted time and confused
            # operators who saw "Music Genres library not found! starting
            # update." in the log despite the setting being on.
            try:    _skip_music = SETTINGS.getSettingBool('Skip_Music_Library')
            except Exception: _skip_music = False
            if _skip_music:
                MUSIC_TYPES = {'Music Genres', 'Mixed Music'}
                _orig_len = len(types)
                types = [t for t in types if t not in MUSIC_TYPES]
                if len(types) < _orig_len:
                    self.log("chkLibrary, skipped %d music types per Skip_Music_Library setting" % (_orig_len - len(types)))
            _total = max(1, len(types))
            for idx, type in enumerate(types):
                # Update progress before each library type iteration
                if lib_progress is not None:
                    try:
                        _pct = int((idx / _total) * 100)
                        lib_progress.update(_pct, ADDON_NAME, 'Library walk: %s (%d/%d)' % (type, idx + 1, _total))
                    except Exception: pass
                items = library.getLibrary(type)
                if self.service._interrupt() or self.service._suspend():
                    self.log("chkLibrary, _interrupt/_suspend")
                    return self.service._que(self.chkLibrary,2,*(types[idx:],silent))
                elif items:
                    self.log("chkLibrary, %s library found! Setting items (%s), queuing update."%(type,len(items)))
                    complete.add(library.setLibrary(type, items))
                    self.service._que(library.updateLibrary,-1,*([type],True))
                else:
                    self.log("chkLibrary, %s library not found! starting update."%(type))
                    complete.add(library.updateLibrary([type],silent))
            del library
            if any(list(complete)): self.service._que(self.chkChannels,3)
            self.log("chkLibrary, complete = %s"%(any(list(complete))))
        finally:
            # Always close the persistent dialog, regardless of which exit
            # path (normal completion, interrupt/suspend re-queue, exception).
            if lib_progress is not None:
                try: lib_progress.close()
                except Exception: pass
        

    # madteevee (imports fork, imports.13 / C#10 Follow-up A): _writeAtomic,
    # _writeAtomicLocked, _renderM3U, _renderXMLTV all moved to module-level
    # pure functions in resources/lib/renderers.py. Tasks no longer owns
    # the writer pipeline. See tasks.py top-of-file comment and the plan
    # at /home/madalone/.claude/plans/misty-shimmying-liskov.md.


    def _refreshPVR(self):
        """imports fork (madteevee): force IPTV Simple to reload by toggling
        addon enabled state via JSON-RPC.

        CRITICAL TIMING: PVR Manager's full Stop sequence can take 20-30s
        (verified empirically: Stopping at 20:10:55 → Stopped at 20:11:24).
        Re-enabling the PVR client BEFORE Kodi PVR Manager has finished
        Stopping causes the Recreate to land in an inconsistent state and
        PVR Manager ends up permanently Stopped, requiring a Kodi restart.

        Wait at least 30s between disable and enable (with abort-aware
        polling so shutdown still works promptly). Skip toggle entirely if
        PVR Manager appears to be already in a transition state.
        """
        if PROPERTIES.isRunning('Tasks._refreshPVR'):
            self.log('_refreshPVR, already running — skipping')
            return
        try:
            with PROPERTIES.chkRunning('Tasks._refreshPVR'):
                self.log('_refreshPVR, toggling %s OFF'%(PVR_CLIENT_ID))
                self.service.jsonRPC.sendJSON({
                    "method": "Addons.SetAddonEnabled",
                    "params": {"addonid": PVR_CLIENT_ID, "enabled": False},
                })
                # Wait for PVR Manager to fully Stop before re-enabling.
                # 30s + abort-aware polling.
                for _ in range(15):
                    if self.monitor.waitForAbort(2):
                        return
                self.log('_refreshPVR, toggling %s ON'%(PVR_CLIENT_ID))
                self.service.jsonRPC.sendJSON({
                    "method": "Addons.SetAddonEnabled",
                    "params": {"addonid": PVR_CLIENT_ID, "enabled": True},
                })
        except Exception as e:
            self.log('_refreshPVR, failed: %s'%(e), xbmc.LOGWARNING)


    def chkChanged(self, channels=None, silent=None):
        if silent is None: silent = BUILTIN.isPlaying()
        if channels is None: channels = self.getChannels()
        # imports.30: queue on EITHER flag. `changed=True` triggers Builder's
        # full-rebuild path (existing); `metadata_changed=True` triggers the
        # new fast-path (sub-second M3U + XMLTV channel-element re-render).
        # Builder discriminates via __hasChanged / __hasMetadataOnlyChange.
        changes = [channel for channel in channels
                   if channel.get('changed', False) or channel.get('metadata_changed', False)]
        # madteevee (imports fork): import channels MUST NOT go through Builder.
        # Imports get their EPG from Imports.syncAll, not from buildChannels.
        # Builder._verify skips them (no `path` field) AND doesn't clear the
        # `changed:True` flag, so any import that ever got flagged (manual
        # operator action, legacy state, a bug elsewhere) stays in the queue
        # forever — every chkChanged tick re-queues them, Builder skips again,
        # ad infinitum. Worse, Custom channels (Cartoon Cartoons / Saturday
        # Morning TV) that legitimately need a rebuild get buried behind 100+
        # stale import flags and never reach the queue head.
        # Fix: filter imports out of the build queue AND clear their stale
        # flags (persists via Channels.setChannels merge-on-write) so the
        # queue self-heals. imports.30: same defense applies to the new
        # metadata_changed flag — Builder skips imports either way.
        # Custom channels still flow normally.
        stale_imports = [c for c in changes if c.get('type') == 'import']
        if stale_imports:
            self.log('chkChanged, clearing stale change flags on %s import channels (imports get EPG from syncAll, not Builder)' % (len(stale_imports)))
            try:
                ch = Channels(writable=True)
                modified = set()
                for c in stale_imports:
                    c['changed'] = False
                    c['metadata_changed'] = False
                    ch.addChannel(c)
                    modified.add(c.get('id'))
                ch.setChannels(modified_ids=modified)
            except Exception as e:
                self.log('chkChanged, failed to clear stale import flags: %s' % e, xbmc.LOGWARNING)
        changes = [c for c in changes if c.get('type') != 'import']
        self.log('chkChanged, changes = %s'%(len(changes)))
        for channel in changes:
            self.service._que(Builder(service=self.service).buildChannels,3,*([channel],False,silent))


    def _eagerImportsRender(self):
        """imports.43: eager-render-from-channels.json at boot+5s.

        Called from `_startImportsThread._loop` when `Imports_Boot_Strategy`
        is 'eager_render' (code 1). Constructs writable Channels/M3U/XMLTVS
        singletons (same shape chkImports uses at the syncAll call site),
        then asks Imports to render the persisted import-channel state to
        disk via `Imports.renderFromPersistedState`. NO HTTP. NO Builder
        iteration. NO syncAll. Just makes the LAST-KNOWN import state
        visible to iptvsimple immediately so the operator can tune live
        channels before Builder finishes rebuilding the Custom queue
        (~30 min wait with 20+ Custom channels).

        Skipped silently inside `renderFromPersistedState` when the on-
        disk M3U is already healthy (returns 0) — disk content is
        preserved. The first chkImports cycle then runs normally with
        the disk-presence gate active.

        Logs at INFO when render happens (visible at default Kodi log
        level so the operator sees the warm-start fire), at DEBUG when
        skipped (normal boot — nothing to do). Caller catches exceptions
        and logs at WARNING so a failed boot-render doesn't break the
        rest of the imports daemon.
        """
        # Function-local imports mirror chkImports' tasks.py:782 pattern —
        # avoids module-load circular dependency (Imports imports M3U which
        # imports renderers which imports M3U_TEMP from m3u — fully loaded
        # by the time _eagerImportsRender is first called from the daemon
        # thread at boot+5s).
        from channels import Channels
        from m3u      import M3U
        from xmltvs   import XMLTVS
        from imports  import Imports
        # Mirrors the chkImports construction pattern (writable singletons,
        # explicit del at exit to encourage GC).
        channels = Channels(writable=True)
        m3u      = M3U(writable=True)
        xmltv    = XMLTVS(writable=True, m3u=m3u)
        try:
            imports = Imports(channels=channels, m3u=m3u, xmltv=xmltv, service=self.service)
            rendered = imports.renderFromPersistedState()
            if rendered > 0:
                self.log('_eagerImportsRender, rendered %d import channels to disk (no HTTP) — iptvsimple will see them on next poll'
                         % (rendered,), xbmc.LOGINFO)
            else:
                self.log('_eagerImportsRender, skipped — on-disk M3U already healthy or no imports configured',
                         xbmc.LOGDEBUG)
        finally:
            # Mirror chkImports' explicit del — encourages GC of the
            # writable singletons before the long-lived daemon loop
            # holds them.
            del xmltv
            del m3u
            del channels


    def _keepImportsKick(self, force_scope):
        """imports.59 (S16/A1): chkImports deferred on Builder after the
        imports thread's poll loop had already taken a dashboard kick
        (force_scope) off 'chkImports.kick'. Put it back so it isn't lost:
        the poll loop holds kicks while Builder runs and fires this one about
        3 s after the build.

        madteevee (imports fork, imports.69): merged into whatever kick is
        pending now (kick_helpers.set_kick, under KICK_LOCK), with the same
        rule as every other setter: none < render < import id < all, and two
        different import ids become 'all'. Before, a pending kick won even
        when its scope was narrower; with the dashboard's Save now sending a
        render kick, that would have swallowed a taken 'all' or import kick.
        The line is logged only when the pending kick changed (it names the
        kick now pending)."""
        if not force_scope:
            return
        before, after = set_kick(PROPERTIES, force_scope)
        if after != before:
            self.log('chkImports, kick (%s) kept for after Builder.buildChannels'%(after), xbmc.LOGINFO)


    def chkImports(self, silent=None, force_scope=None):
        """imports fork (madteevee): periodic live-imports sync.

        Runs Imports.syncAll() directly (NOT through Builder), so first-install
        scenarios — operator has imports configured but zero PseudoTV-built
        channels — still get synced. Builder integration handles the case where
        operator-built channels exist alongside imports.

        Per-import conditional fetch (mtime / ETag / If-Modified-Since) makes
        repeated calls cheap when sources haven't changed.
        """
        self.log('chkImports')
        # Honor the operator's "Run during playback" preference (Run_While_Playing).
        # When that's off and a video is playing, defer the entire cycle — without
        # this early-out we'd still load the M3U + XMLTV cache files (10+ MB of
        # disk I/O) before syncAll's per-iteration _interrupt() check breaks the
        # loop, AND xbmcvfs.Stat on a player addon's special:// M3U can wedge the
        # imports thread for minutes during playback (verified empirically).
        if (self.service is not None
            and getattr(self.service, '_isPlaying', None)
            and self.service._isPlaying()):
            self.log('chkImports, deferred (Run_While_Playing=false and a video is playing)', xbmc.LOGINFO)  # imports.50: LOGDEBUG → LOGINFO
            return
        if PROPERTIES.isRunning('Imports.syncAll'):
            self.log('chkImports, deferred (Imports.syncAll already running)', xbmc.LOGINFO)  # imports.50: LOGDEBUG → LOGINFO
            return
        # madteevee (imports fork, imports.14 / C#10 Follow-up B):
        # close the in-process race where this daemon would write
        # pseudotv.m3u / pseudotv.xml while Builder thread is mid-build.
        # Symmetric to chkChanged's defer at tasks.py:329 and
        # chkPVRRefresh's defer at tasks.py:789 — every background
        # worker that touches the same on-disk artifacts now defers on
        # Builder.buildChannels. The Custom-merge-from-disk workaround
        # at imports.py:916-955 still defends the cross-process race
        # (context_record.py is a separate Python process) and the
        # external race (operator hand-edits pseudotv.xml/m3u); those
        # cannot be reached by an in-process property gate. See plan
        # at /home/madalone/.claude/plans/misty-shimmying-liskov.md.
        if PROPERTIES.isRunning('Builder.buildChannels'):
            self.log('chkImports, deferred (Builder.buildChannels running)', xbmc.LOGINFO)  # imports.50: LOGDEBUG → LOGINFO
            self._keepImportsKick(force_scope)
            return
        try:
            from imports import Imports
            from m3u     import M3U
            from xmltvs  import XMLTVS
            channels = Channels(writable=True)
            if not list(channels.getImports() or []):
                self.log('chkImports, no imports configured; skipping')
                return
            with PROPERTIES.chkRunning('Imports.syncAll'):
                # imports.59 (S16/A1): re-check Builder now that our own flag
                # is up. Builder raises its flag and then waits for this one
                # (Builder._waitForImportsSync), so with both sides "raise
                # own flag, then check the other's" they can't both go ahead
                # -- closes the gap between the defer check above and here.
                if PROPERTIES.isRunning('Builder.buildChannels'):
                    self.log('chkImports, deferred (Builder.buildChannels running)', xbmc.LOGINFO)
                    self._keepImportsKick(force_scope)
                    return
                # madteevee (imports fork, imports.78): the quiet-hour check, before
                # anything is loaded: None when nothing this cycle reads can have
                # changed since the last complete full cycle (no load, sync, render
                # or write then); else this cycle's snapshot, for the record below.
                cycle = self._importsCycle(channels, force_scope)
                if cycle is None:
                    return
                # writable=False: we'll do our OWN atomic write below.
                # XMLTVS.__del__ would otherwise try _save() on GC (unreliable
                # timing) AND _save itself is wrapped in @debounceit which
                # combined with FileLock's class-level thread_lock can deadlock
                # when the second chkImports cycle fires while the first's
                # debounced save is still pending (verified empirically in
                # step 3 smoke test: T:325618 _save thread hung 5+ minutes on
                # second cycle without ever completing or releasing the lock).
                m3u   = M3U(writable=False)
                xmltv = XMLTVS(writable=False, m3u=m3u)
                # madteevee (imports fork, imports.75): a playlist or guide that
                # could not be read is kept as it is: this whole cycle is skipped
                # (no sync, no channels.json commit, no write) with one ERROR,
                # and the kick is not kept (the 3-second poll would only repeat
                # the skip). Before, the copy read as empty and the write below
                # replaced the file with the imports alone: the Custom channels
                # and their guides (and the kept replay history) were gone.
                unreadable = [path for path, obj in ((M3UFLEPATH, m3u), (XMLTVFLEPATH, xmltv))
                              if getattr(obj, 'loadFailed', False)]
                if unreadable:
                    self.log('chkImports, skipped: %s could not be read; kept as it is (nothing is synced or '
                             'written until it reads again)' % (', '.join(unreadable),), xbmc.LOGERROR)
                    return
                # imports.25 / .27: thread `force_scope` through so manual
                # kicks bypass the per-import refresh_interval_min gate.
                # None = no force; 'all' = bypass for every import; <id> =
                # bypass for that import only (others still gate).
                results = Imports(channels=channels, m3u=m3u, xmltv=xmltv,
                                  service=self.service).syncAll(force_scope=force_scope)
                # madteevee (imports fork, imports.78): nothing below reads the
                # per-import results, which hold each synced import's parsed data
                # (about 107 MB for Movistar+): let them go before the renders add
                # their own peak, instead of when chkImports returns.
                del results
                # Atomic write under WRITER_LOCK. imports.13: writes go through
                # the module-level renderers (consolidates the duplicated
                # render that used to live in m3u._save / xmltvs._save).
                # imports.42: pass channel_count for write_atomic's
                # circuit-breaker + LOGINFO size message. Counts match each
                # renderer's own iteration (render_m3u line 134-137;
                # render_xmltv line 271).
                station_count = (len(m3u.M3UDATA.get('stations')   or [])
                               + len(m3u.M3UDATA.get('recordings') or []))
                channel_count = (len(xmltv.XMLTVDATA.get('channels')   or [])
                               + len(xmltv.XMLTVDATA.get('recordings') or []))
                # imports.78: what each write_atomic returned (True only when the
                # file was replaced), for the quiet-hour record.
                m3u_written = xml_written = False
                _m3u = render_m3u(m3u.M3UDATA)
                if _m3u is not None:
                    m3u_written = write_atomic(M3UFLEPATH, _m3u, channel_count=station_count)
                else:
                    self.log('chkImports, skipped M3U write — empty M3UDATA (would wipe disk M3U)', xbmc.LOGWARNING)
                # imports.78: the programmes the guide writer refuses (render_xmltv
                # leaves them out of the file), for the quiet-hour record.
                xml_refused = []
                _xml = render_xmltv(xmltv.XMLTVDATA, refused=xml_refused)
                if _xml is not None:
                    # imports.75: the guide's own size limit (renderers.GUIDE_SIZE_LIMIT).
                    xml_written = write_atomic(XMLTVFLEPATH, _xml, channel_count=channel_count,
                                               size_limit=GUIDE_SIZE_LIMIT)
                else:
                    self.log('chkImports, skipped XML write — empty XMLTVDATA (would produce corrupt self-closing root)', xbmc.LOGWARNING)
                # imports.78: the record is kept only when both files were written.
                self._importsCycleDone(cycle, xmltv, m3u_written is True and xml_written is True, xml_refused)
                del xmltv
                del m3u
                del channels
            # NOTE: We DON'T auto-call _refreshPVR every cycle anymore. Empirically
            # the disable+enable toggle races PVR Manager's 30-60s Stop sequence:
            # if the re-enable lands before Stop completes, PVR Manager ends up
            # permanently Stopped requiring a Kodi restart (verified twice in
            # step 4 smoke testing).
            #
            # Instead: rely on IPTV Simple's own m3uRefreshIntervalMins (instance
            # config) to pick up file-mtime changes. _refreshPVR is still wired
            # for explicit operator request via the UI's "↻ Refresh" button —
            # operator-initiated and infrequent, so race window is acceptable.
        except Exception as e:
            self.log('chkImports, failed! %s'%(e), xbmc.LOGERROR)


    # madteevee (imports fork, imports.78): the quiet-hour check (checks_helpers
    # tells why). Every hour chkImports loaded the whole guide (about 92 MB of data
    # for the box's 44 MB file), ran the sync and rewrote the playlist, the guide
    # and channels.json, also when no import was due, which is most hours. A cycle
    # is now skipped before anything is loaded when nothing it reads can have
    # changed since the last complete full cycle; a full cycle still runs at least
    # every Imports_Full_Refresh_Hours, at every kick, and whenever an import is
    # due by the sync's own gate (Imports.importsDue asks it without syncing).
    def _importsCycle(self, channels, force_scope):
        """madteevee (imports fork, imports.78): chkImports' quiet-hour check,
        asked inside its 'Imports.syncAll' flag before the playlist and the
        guide are loaded. `channels` is the cycle's own Channels(writable=True)
        copy, untouched so far. Returns None when the cycle is skipped (no
        load, sync, commit, render or write: the files stay as the last full
        cycle wrote them), else this cycle's snapshot (checks_helpers.
        ImportsCycle with files and cover None) for _importsCycleDone, after
        clearing the record, so a full cycle that doesn't end with both files
        written leaves none. One LOGINFO line either way: the skip, or why
        this cycle does the full work. Its checks never raise: one that fails
        gives a full cycle."""
        at  = time.time()
        rec = self._importsLastFull
        try:
            from seasonal import Seasonal
            try:
                inputs = (Seasonal().getHoliday().get('name'), renderers.render_inputs())
            except Exception as e:
                self.log('chkImports, the holiday or the render inputs could not be read: %s' % (e,), xbmc.LOGWARNING)
                inputs = None
            import_ids = sorted({cfg.get('id') for cfg in (channels.getImports() or [])
                                 if isinstance(cfg, dict) and isinstance(cfg.get('id'), str) and cfg.get('id')})
            snap = checks_helpers.ImportsCycle(at=at, channels=importcfg_helpers.channels_key(channels.channelDATA),
                                               inputs=inputs, import_ids=tuple(import_ids), files=None, cover=None)
            try: hours = SETTINGS.getSettingInt('Imports_Full_Refresh_Hours')
            except Exception: hours = None   # a read during Kodi's settings reload raises (imports.71): the default
            interval = checks_helpers.full_refresh_seconds(hours)
            reason   = self._importsFullReason(snap, rec, force_scope, channels, interval)
            level    = xbmc.LOGINFO
        except Exception as e:
            snap   = checks_helpers.ImportsCycle(at, None, None, (), None, None)
            reason = 'the check failed (%s)' % (e,)
            level  = xbmc.LOGWARNING
        if reason is None:
            age = int(at - rec.at)
            self.log('chkImports, skipped: nothing can have changed since the full cycle %d min ago (full cycle again '
                     'within %d min)' % (age // 60, -(-(interval - age) // 60)), xbmc.LOGINFO)
            PROPERTIES.setPropTimer(checks_helpers.IMPORTS_LAST_SKIP_KEY, int(at))
            return None
        self._importsLastFull = None
        self.log('chkImports, full cycle: %s' % (reason,), level)
        return snap


    def _importsFullReason(self, snap, rec, force_scope, channels, interval):
        """madteevee (imports fork, imports.78): why this cycle must do the
        full work, or None when it may be skipped. The checks, in this order
        (the first that fails gives the reason): no kick; a record (rec, the
        last complete full cycle of this service run); that cycle started less
        than `interval` seconds ago (and not in the future: a clock that went
        back means a full cycle); channels.json the same, sync results left
        out (snap.channels); the holiday and the render inputs the same; the
        playlist, the guide and the show pictures file the same on disk (any
        other writer replaces them); and no import due by the sync's own gate,
        asked as a dry run (Imports.importsDue: no kick, nothing synced or
        logged, the guide self-heal against rec.cover)."""
        if force_scope:
            return 'a refresh was asked for (%s)' % (force_scope,)
        if rec is None:
            return 'no complete full cycle yet in this service run'
        age = snap.at - rec.at
        if age < 0:
            return 'the clock went back since the last full cycle'
        if age >= interval:
            return 'the last full cycle was %d min ago (one at least every %d h)' % (age // 60, interval // 3600)
        if snap.channels is None:
            return 'channels.json could not be checked'
        if snap.channels != rec.channels:
            return 'channels.json changed'
        if snap.inputs is None or snap.inputs != rec.inputs:
            return 'the holiday or the add-on address changed'
        files = self._importsFileStates()
        if files is None or files != rec.files:
            return 'the playlist, the guide or the show pictures file changed on disk'
        from imports import Imports
        due = Imports(channels=channels, service=self.service).importsDue(rec.cover)
        if due:
            return 'an import is due (%s)' % (', '.join(iid or '(no id)' for iid in due),)
        return None


    def _importsFileStates(self):
        """madteevee (imports fork, imports.78): (st_ino, st_size, st_mtime_ns)
        of pseudotv.m3u, pseudotv.xml and show_pictures.json (None for a
        missing file), the files a full cycle reads besides channels.json.
        Every writer replaces a file (write_atomic, FileAccess.setJSON:
        os.replace), so the inode alone shows another writer even within the
        same second and size. None when one of them is not a local file or
        can't be checked: then no record is kept and every cycle does the full
        work. os.stat on the real path (FileAccess._localPath), never
        xbmcvfs.Stat, which can wedge this thread for minutes during playback
        (see chkImports)."""
        states = []
        for path in (M3UFLEPATH, XMLTVFLEPATH, os.path.join(CACHE_LOC, picture_helpers.VERDICTS_FILE)):
            real = FileAccess._localPath(path)
            if real is None:
                return None
            try:
                found = os.stat(real)
            except FileNotFoundError:
                states.append(None)
                continue
            except OSError:
                return None
            states.append((found.st_ino, found.st_size, found.st_mtime_ns))
        return tuple(states)


    def _importsCycleDone(self, cycle, xmltv, written, refused=()):
        """madteevee (imports fork, imports.78): the end of a full cycle, after
        both writes. `written`: both write_atomic calls returned True. Only
        then is the record kept: `cycle` (its `at` is the cycle's start, so
        the interval runs from it) with the file states just after the writes
        and the guide coverage (replay_helpers.guide_cover of the guide data
        just written, keeping what render_xmltv wrote: renderers._placeable,
        minus `refused`, the programmes the guide writer refused), which
        importsDue's self-heal check reads instead of the guide. A failed
        write, a render that gave nothing, a load or sync failure (chkImports
        never gets here) leave none: the next cycle does the full work. So
        does a playlist or guide gone again by the time it is checked (another
        writer took it away): a missing file would match a missing file at
        every later check."""
        if cycle is None or not written:
            return
        try:
            files = self._importsFileStates()
            refused_ids = frozenset(id(programme) for programme in refused or ())

            def _written(programme):
                return renderers._placeable(programme) and id(programme) not in refused_ids
            cover = replay_helpers.guide_cover(xmltv.XMLTVDATA.get('programmes') or [], cycle.import_ids,
                                               keep=_written)
        except Exception as e:
            self.log('chkImports, no quiet-hour record (%s): the next cycle does the full work' % (e,), xbmc.LOGWARNING)
            return
        if files is None or files[0] is None or files[1] is None:
            return
        self._importsLastFull = cycle._replace(files=files, cover=cover)
        PROPERTIES.setPropTimer(checks_helpers.IMPORTS_LAST_FULL_KEY, int(cycle.at))


    def _filterChannelsNeedingBuild(self, channels):
        # madteevee: pre-filter for chkChannels. Returns subset of channels
        # that actually need a build, so Builder.buildChannels isn't invoked
        # (and the 16+ MB pseudotv.xml isn't re-loaded + re-parsed) for no-op
        # passes.
        #
        # Previous behavior (pre 2026-05-11 architectural change):
        #   When Enable_Changed=true, this filter UNCONDITIONALLY appended
        #   every Custom channel, leaving the real CRC-based change detection
        #   to Builder.buildChannels' __hasChanged closure. Result: every
        #   chkChannels tick (every ~3s, gated by Builder.Running) queued ALL
        #   Custom channels — each Builder pass took ~50s for the M3U/XMLTV
        #   _load + filler enumeration + _verify, then __hasChanged correctly
        #   returned False and the pass exited without writing anything. Net:
        #   continuous 50s-per-channel waste with no actual rebuild work, and
        #   operator tunes were slow due to file I/O contention.
        #
        # New behavior: do the CRC check HERE. Channels where no source file
        # has changed are excluded from `needed` so Builder isn't queued at
        # all for them. The side-effect concern from the old comment (calling
        # getFileCRC updates the cached CRC, so a subsequent buildChannels
        # would see False and skip even when filter intended a rebuild) is
        # solved by setting `citem['changed'] = True` for any channel whose
        # CRC differed — buildChannels' __hasChanged honors the explicit flag
        # before falling through to its own getFileCRC call.
        if not channels: return []
        # imports.63: the real clock and the Builder's own build window
        # (clock_helpers.build_window), so a channel this filter queues is never
        # declined by Builder.__needsUpdate (each declined build re-reads the whole
        # guide). Before, both read the slow getUTCstamp() separately.
        fallback, threshold = clock_helpers.build_window(clock_helpers.now(), MAX_GUIDEDAYS)
        detect    = SETTINGS.getSettingBool('Enable_Changed')

        # imports.29: load currently-rendered M3U state once per filter pass
        # for the drift check below. M3UDATA shape is
        # {'data': str, 'stations': [dict], 'recordings': [dict]}
        # (m3u.py:75-76). Iterating M3UDATA bare would walk dict keys, not
        # the station list. Wrapped in try/except — the drift check is a
        # supplementary signal, not load-bearing for the CRC path.
        # madteevee (imports fork, imports.75): ...but a playlist or guide that
        # could not be read queues no channel this pass (one ERROR). Before,
        # a failed load left no station, so every enabled Custom channel
        # counted as "not rendered" and was marked changed: all of them were
        # rebuilt from episode 1. Builder skips such a pass anyway (it would
        # load the same unreadable file), so queuing nothing is the same
        # outcome without the flags.
        # madteevee (imports fork, imports.77): the playlist is loaded first and
        # ONCE, and the guide is no longer loaded: XMLTVS() read the whole guide
        # (about 92 MB of Python data for the box's 44 MB file) plus a playlist
        # of its own, every hour, to learn each channel's first start and last
        # stop. The guide copy now reads nothing when it is made (load=False),
        # is handed this playlist, and its scanStopTimes reads the file in one
        # light pass that keeps only those two times per channel, with the
        # load's own rules, so the answer is the one loadStopTimes gave. A
        # playlist that could not be made at all skips the guide's read: the
        # pass queues nothing anyway (a guide copy without it would load one).
        m3u_obj, m3u_unreadable = None, None
        try:
            m3u_obj   = M3U()
            m3u_by_id = {s.get('id'): s for s in (m3u_obj.M3UDATA.get('stations') or [])}
            if getattr(m3u_obj, 'loadFailed', False): m3u_unreadable = M3UFLEPATH
        except Exception as e:
            m3u_unreadable = '%s (%s)' % (M3UFLEPATH, e)
        stops, unreadable = {}, []
        if m3u_obj is not None:
            xmltv = XMLTVS(writable=False, m3u=m3u_obj, load=False)
            stops = dict(xmltv.scanStopTimes(channels, fallback_epoch=fallback))
            if getattr(xmltv, 'loadFailed', False): unreadable.append(XMLTVFLEPATH)
        if m3u_unreadable: unreadable.append(m3u_unreadable)
        if unreadable:
            self.log('_filterChannelsNeedingBuild, no channel is queued this pass: %s could not be read'
                     % (', '.join(unreadable),), xbmc.LOGERROR)
            return []

        needed = []
        crc_detected = 0
        drift_detected = 0
        metadata_drift = 0  # imports.30: subset of drift_detected routed to metadata_changed
        for citem in channels:
            if citem.get('changed', False):
                needed.append(citem); continue
            # Import channels go through Imports.syncAll, not Builder — skip
            # both the drift and CRC checks. The final filter at the bottom
            # of this function still drops imports from `needed`, but
            # short-circuiting here saves a dict lookup + xs of CPU per
            # cycle when most channels are imports (typical operator setup
            # has 100+ imports vs <10 Custom).
            if citem.get('type') == 'import':
                if stops.get(citem['id'], 0) <= threshold:
                    needed.append(citem)
                continue
            # imports.29: skip disabled Custom channels — Builder._verify
            # (builder.py:215-217) drops them anyway, so queuing them just
            # churns the build queue. Re-enabling sets changed=True via the
            # enable path, which the first branch above catches.
            if not citem.get('enabled', True):
                continue
            # imports.29: render-state drift detection. Catches renumber,
            # name, logo, group, catchup, radio, favorite edits regardless
            # of which edit path mutated channels.json — the existing
            # `changed=True` signal at line 774 only catches paths that
            # remembered to set the flag (server.py:629 always does;
            # manager.py:itemInput only when value!=retval; switchLogo
            # never; bulk-renumber endpoints unknown). Drift is the
            # single-point-of-truth defense in depth. Sets
            # citem['changed']=True so Builder.__hasChanged honors the
            # rebuild via its explicit-flag branch (builder.py:277-279) —
            # same propagation pattern as the CRC branch below.
            sitem = m3u_by_id.get(citem.get('id'))
            if _renderStateDrift(citem, sitem):
                # imports.30: route drift by sitem presence.
                #   - sitem is None → channel not yet rendered (fresh add or
                #     just-re-enabled) → needs programmes → full rebuild via
                #     changed=True.
                #   - sitem exists → pure metadata drift → fast-path eligible
                #     via metadata_changed=True. If the channel happens to have
                #     zero programmes (xmltvs._save's cleanChannels would drop
                #     it), Builder builds it as a normal update, extended from
                #     its stored playlist position (imports.75; it used to
                #     escalate to a full rebuild that restarted at episode 1).
                if sitem is None:
                    citem['changed'] = True
                else:
                    citem['metadata_changed'] = True
                    metadata_drift += 1
                drift_detected += 1
                needed.append(citem)
                continue
            if stops.get(citem['id'], 0) <= threshold:
                needed.append(citem); continue
            if detect:
                # CRC-based change detection moved here from buildChannels.
                # Side-effect mitigation: if any source file's CRC differs,
                # set citem['changed']=True so buildChannels' __hasChanged
                # honors the rebuild signal via its FIRST branch (the
                # explicit `changed=True` check), bypassing its own CRC call
                # which would now see the updated cached value and return
                # False. The in-memory citem reference is the same one the
                # caller passes to Builder via service._que, so the flag
                # propagates without a disk write.
                try:
                    src_files = [f for f in citem.get('path', [])
                                 if f.endswith(tuple(KODI_PLAYLISTS + BASIC_PLAYLISTS))]
                    if any(SETTINGS.getFileCRC(f) for f in src_files):
                        citem['changed'] = True
                        crc_detected += 1
                        needed.append(citem)
                except Exception as e:
                    # If the CRC check itself fails (file missing, permissions,
                    # etc.) fall back to the old conservative behavior of
                    # including the channel so buildChannels can investigate.
                    self.log('_filterChannelsNeedingBuild, CRC check failed for [%s], conservatively including: %s'
                             % (citem.get('id'), e), xbmc.LOGWARNING)
                    needed.append(citem)
        # madteevee (imports fork): symmetric fix to chkChanged. Import channels
        # MUST NOT go through Builder.buildChannels — they have no `path` field,
        # so Builder._verify logs "SKIPPING - missing necessary channel meta"
        # AND doesn't clear the `changed:True` flag. Every chkChannels tick
        # then re-queues them via the `citem.get('changed', False)` branch
        # above, burying Custom channels that legitimately need a rebuild
        # behind 100+ stale imports. Imports get EPG from Imports.syncAll.
        # Fix: drop imports from `needed` AND clear any stale changed=True so
        # the queue self-heals (persists via Channels.setChannels merge-on-write).
        stale_imports = [c for c in needed if c.get('type') == 'import']
        cleared = [c for c in stale_imports if c.get('changed', False)]
        if stale_imports:
            self.log('_filterChannelsNeedingBuild, dropping %s import channels from queue (imports get EPG from syncAll)' % (len(stale_imports)))
            if cleared:
                self.log('_filterChannelsNeedingBuild, cleared stale changed=True on %s import channels' % (len(cleared)))
                try:
                    ch = Channels(writable=True)
                    modified = set()
                    for c in cleared:
                        c['changed'] = False
                        ch.addChannel(c)
                        modified.add(c.get('id'))
                    ch.setChannels(modified_ids=modified)
                except Exception as e:
                    self.log('_filterChannelsNeedingBuild, failed to clear stale import flags: %s' % e, xbmc.LOGWARNING)
        needed = [c for c in needed if c.get('type') != 'import']
        self.log('_filterChannelsNeedingBuild, total = %s, needed = %s, drift = %s, metadata = %s, crc_detected = %s, detect = %s'
                 % (len(channels), len(needed), drift_detected, metadata_drift, crc_detected, detect))
        return needed


    def buildChannels(self, channels, silent=None):
        """madteevee (imports fork, imports.76): the batched top-up job that
        chkChannels queues: one Builder build of `channels`, the Builder made
        here, when the job runs. So the queue holds no Builder (no Resources,
        rules or trailer cache) while the job waits, and two identical batches
        (the same channel records) are one job: the queue drops a package
        equal to one already waiting (CustomQueue._exists), and a bound method
        of this Tasks compares equal, where a new Builder's never did. A
        preview never comes this way (the Channel Manager calls
        Builder.buildChannels itself)."""
        return Builder(service=self.service).buildChannels(channels, False, silent)


    def chkChannels(self, channels=None, silent=None):
        if silent is None: silent = BUILTIN.isPlaying()
        if channels is None: channels = self.getChannels()
        if len(channels) > 0:
            self.log('chkChannels, channels = %s'%(len(channels)))
            # madteevee (imports fork, imports.76): the duplicate guard, now that the guide check
            # runs this every hour. First: no pass while a build runs (only a Channel Manager
            # preview, in its own interpreter, can hold the flag while this job runs: the queue
            # runs one job at a time); the next check looks again. Then the channels that
            # already have a build waiting in the queue (a dashboard edit's, or an earlier
            # top-up's) are left out, BEFORE the filter: its playlist check saves each playlist's
            # new fingerprint as it reads it, so a second look would find the edit gone and the
            # waiting build would not rebuild the channel.
            if PROPERTIES.isRunning('Builder.buildChannels'):
                self.log('chkChannels, a build is running: nothing queued; the next guide check looks again', xbmc.LOGINFO)
                return
            waiting = checks_helpers.queued_build_ids(self.service.priorityQUE.waiting())
            if waiting:
                channels = [citem for citem in channels if citem.get('id') not in waiting]
                self.log('chkChannels, %s channels have a build waiting; %s left to check'%(len(waiting),len(channels)))
                if not channels: return
            # madteevee: hoist the freshness check from Builder.buildChannels'
            # inner __needsUpdate so we don't even queue a job for fresh
            # channels. The per-channel guard still runs inside buildChannels
            # for any channel that passes the filter.
            needed = self._filterChannelsNeedingBuild(channels)
            if not needed:
                self.log('chkChannels, all %s channels fresh - skipping buildChannels'%(len(channels)))
                return
            # madteevee (imports fork, imports.76): ONE job for every due channel
            # (Tasks.buildChannels), whether or not the add-on has channels yet.
            # With channels it queued one Builder job per channel: each loaded
            # the guide and the playlist, saved both and ran the import sync, so
            # a top-up of the box's 13 channels read the 44 MB guide 81 times,
            # wrote it 26 times and briefly held about 520 MB. The batch loads
            # once, saves each channel's guide as soon as it is built, and syncs
            # the imports once. Dashboard edits (chkChanged) stay one job per
            # channel, so each one reaches the TV without waiting for the others.
            self.service._que(self.buildChannels,3,*(needed,silent))
            if SETTINGS.getSettingBool('Build_Filler_Folders'): self.service._que(self.chkFillers,4,*(needed,silent))
        else:
            self.log('chkChannels, No Channels Configured!')
            if not SETTINGS.hasAutotuned():
                # madteevee (imports fork, imports.76): the first-run autotune waits while the library
                # check is due in the default mode ('When the library changes': a new install's empty
                # library.json while Kodi scans at start). With no library list _auto() answers "nothing
                # to offer", which is kept for Max_Days; the walk's own chkChannels makes the offer.
                if (not checks_helpers.library_on_timer(SETTINGS.getSettingInt('Library_Check_Mode'))
                        and checks_helpers.library_due_at(PROPERTIES) is not None):
                    self.log('chkChannels, the library check is due: the first-run autotune waits for its walk')
                    return
                if SETTINGS.setAutotuned(_auto()):
                    if self.service._sleep(5):
                        self.service._que(self.chkChannels,3)
            elif PROPERTIES.hasEnabledServers():
                PROPERTIES.setPropTimer('chkPVRRefresh')#refresh pvr guide


    @debounceit(M3U_REFRESH)
    def chkPVRRefresh(self, brute=None):
        # v.46: re-evaluate Enable_PVR_RELOAD per call. Previous default-arg form
        # `brute=SETTINGS.getSettingBool('Enable_PVR_RELOAD')` evaluated once at
        # class-definition time, so toggling the setting at runtime never reached
        # subsequent calls. Sentinel `None` lets explicit callers still pass an
        # override; everything else picks up the current setting value.
        if brute is None: brute = SETTINGS.getSettingBool('Enable_PVR_RELOAD')
        self.log('chkPVRRefresh, brute = %s'%(brute))
        def __toggle(state=True):
            with BUILTIN.busy_dialog(lock=True):
                self.log('chkPVRRefresh, __toggle = %s'%(state))
                self.service.jsonRPC.sendJSON({"method":"Addons.SetAddonEnabled","params":{"addonid":PVR_CLIENT_ID,"enabled":state}})

        if not PROPERTIES.isRunning('Tasks.chkPVRRefresh') and self.service.monitor.isIdle and not PROPERTIES.isRunning('Builder.buildChannels'):
            with PROPERTIES.chkRunning('Tasks.chkPVRRefresh'):
                # v.46: drop the unconditional re-arm in the brute-deferred branch. The
                # previous `else: timerit(PROPERTIES.setPropTimer('chkPVRRefresh'))(M3U_REFRESH)`
                # rescheduled chkPVRRefresh after M3U_REFRESH whenever the brute toggle
                # couldn't run (player playing OR PVR client disabled) — and never gave up.
                # While anything was playing in fullscreen, the loop fired every M3U_REFRESH
                # (15 s); each iteration also set HTTP.pendingRestart=True, which flapped the
                # plugin HTTP server every ~45 s (15 s setEXTProperty delay + 15 s _shutdown
                # wait at server.py:326 + 15 s chkHTTP delay at server.py:333 + 0.1 s spawn
                # at tasks.py:67) for the entire playback session. Net effect in kodi.log:
                # thousands of `HTTP: run, _shutdown/pendingRestart` errors plus matching
                # `StartChannelScan: Provided client id '2' could not be found` warnings,
                # one of each per ~15 s for the duration of any active stream. Fix: drop
                # the re-arm. Genuine refresh triggers (builder.py:396 after a build,
                # context_record.py:58/76 after a recording, manager.py:1030 after channel
                # edits, etc.) still re-fire chkPVRRefresh as needed; if the player has
                # stopped by then, the brute branch runs normally. The HTTP server restart
                # signal still fires once per successful chkPVRRefresh call (timerit
                # setEXTProperty below) but no longer in a self-perpetuating loop.
                # imports.22: drop the HTTP-server restart re-arm. The only setter of
                # '<ADDON_ID>.HTTP.pendingRestart' in the codebase lived here; removing
                # it makes the HTTP-server restart branch dead-code for chkPVRRefresh
                # callers and eliminates the operator-visible "madteevee: Online" toast
                # that fired every ~5 min during playback (chkImports → syncAll →
                # setPropTimer('chkPVRRefresh') → this timerit → server.py:2096
                # _pendingRestart → break → chkHTTP → fresh HTTP() →
                # __update(pendingRestart=False) → notificationDialog).
                # Three independent investigations (codebase, live kodi.log, official
                # iptvsimple README + Kodi forum thread 340327) confirmed the restart
                # is vestigial:
                #   1. pvr.iptvsimple polls its own m3uUrl/epgUrl on its own
                #      m3uRefreshIntervalMins cadence (default 15 min) — independent of
                #      our server lifecycle.
                #   2. MyHandler in server.py reads M3UFLEPATH/XMLTVFLEPATH from disk on
                #      every GET (server.py:1600-1602; no in-process cache). Restart
                #      invalidates nothing functional.
                #   3. PVRScan below is documented no-op against iptvsimple (inline
                #      comment + Kodi forum consensus) and stays for non-iptvsimple
                #      PVR clients.
                # server.py:2070-2073 _pendingRestart is intentionally left in place —
                # a future operator-initiated UI restart path could rewire it; pruning
                # the dead branch is a follow-up. Other setPropTimer('chkPVRRefresh')
                # callers (builder.py:477, context_record.py:58/76, manager.py:1045,
                # multiroom.py:165, kodi.py:519 chkPluginSettings, default.py:64,
                # tasks.py:798 no-channels edge case) all fire from paths that DO
                # mutate state — they continue to signal a refresh and continue to
                # reach PVRScan below; they just no longer bounce the HTTP server as
                # a side effect.
                if brute:
                    if not self.service.player.isPlaying() and BUILTIN.getInfoBool('AddonIsEnabled(%s)'%(PVR_CLIENT_ID),'System'):
                        DIALOG.notificationWait('%s: %s'%(PVR_CLIENT_NAME,LANGUAGE(32125)),wait=M3U_REFRESH, usethread=True)
                        BUILTIN.executewindow('ActivateWindow(home)')
                        __toggle(False), timerit(__toggle)(M3U_REFRESH)
                    # else: brute toggle deferred (player is playing or PVR client disabled).
                    # Previously re-armed via setPropTimer; now relies on the next genuine
                    # refresh trigger to retry.
                self.jsonRPC.PVRScan(self.jsonRPC.getPVRClient(PVR_CLIENT_ID).get('clientid',-1)) #currently not supported by IPTV Simple.
            
            
    def chkSettingsChange(self, settings={}):
        nSettings = SETTINGS.getCurrentSettings()
        for setting, value in list(settings.items()):
            actions = {'User_Folder'  :{'func':self.setUserPath            ,'kwargs':{'old':value,'new':nSettings.get(setting)}},
                       'Debug_Enable' :{'func':self.jsonRPC.toggleShowLog  ,'kwargs':{'state':SETTINGS.getSettingBool('Debug_Enable')}},
                       'TCP_PORT'     :{'func':SETTINGS.setPVRRemote       ,'kwargs':{'host':PROPERTIES.getRemoteHost(),'instance':PROPERTIES.getFriendlyName()}},}
                       
            if nSettings.get(setting) != value and actions.get(setting):
                action = actions.get(setting)
                self.log('chkSettingsChange, detected change in %s: %s => %s\naction = %s'%(setting,value,nSettings.get(setting),action))
                self.service._que(action.get('func'),1,*action.get('args',()),**action.get('kwargs',{}))
            # madteevee (imports fork, imports.76): a new guide check interval applies at once (the id is
            # in kodi.Settings.getCurrentSettings' snapshot). Its timer ('chkGuides', the next run's epoch
            # in a Window(10000) property) is cleared: the check runs at the next pass, then every interval.
            elif setting == 'Guide_Check_Interval' and nSettings.get(setting) != value:
                self.log('chkSettingsChange, detected change in %s: %s => %s; the guide check runs now'%(setting,value,nSettings.get(setting)))
                PROPERTIES.clrEXTProperty('chkGuides')
        return nSettings


    def chkQUES(self):
        library = Library()
        for i in list(range(QUEUE_CHUNK)):
            if self.service._interrupt() or self.service._suspend():
                self.log("chkQUES, _interrupt/_suspend")
                self.service._que(self.chkQUES,-1)
                break
            else:
                if len(self.service.postQue) > 0:
                    param = self.service.postQue.pop()
                    self.log("chkQUES, queuing = %s\npostQue: %s"%(len(self.service.postQue),param))
                    self.service._que(requestURL,1,*param)
                if len(self.service.jsonQue) > 0:
                    # imports.49: pop returns a JSON string (queueJSON now serializes before add
                    # to keep dict params hashable in the set). Deserialize before dispatch.
                    param = FileAccess.loadJSON(self.service.jsonQue.pop())
                    self.log("chkQUES, queuing = %s\njsonQue:%s"%(len(self.service.jsonQue),param))
                    self.service._que(self.jsonRPC.sendJSON,-1,param)
                if len(self.service.logoQue) > 0:
                    chname = FileAccess.loadJSON(self.service.logoQue.pop())
                    self.log("chkQUES, queuing = %s\nlogoQue:%s"%(len(self.service.logoQue),chname))
                    # `chname` is the dict loaded from logoQue (queueLogo stores {'name': ...}).
                    # Nightly upstream referenced `param.get('name')` here, but `param` is only
                    # assigned in the postQue / jsonQue branches above — when the only non-empty
                    # queue is logoQue, that's an UnboundLocalError that aborts chkQUES and stops
                    # logo cache priming, which in turn fails getLogo lookups during channel tune
                    # and the playback chain crashes downstream.
                    self.service._que(library.resources.getLogo,-1,*(chname,library.resources.getCache(chname.get('name')),True))
        del library
        
                
    def setUserPath(self, old, new):
        self.log('setUserPath, old = %s, new = %s'%(old,new))
        dia = DIALOG.progressDialog(message='%s\n%s'%(LANGUAGE(32050),old))
        with PROPERTIES.interruptActivity():
            FileAccess.copyFolder(old, new, dia)
        # madteevee (imports fork, imports.71): only a Kodi restart finishes the move: this
        # interpreter's data paths were fixed when variables.py was imported. The service pauses until
        # then and says so once (Service._kodiRestart). The marker first, so whoever sees the
        # request sees it too.
        PROPERTIES.setPendingKodiRestart('folder')
        PROPERTIES.setPendingRestart()
        DIALOG.progressDialog(100, dia)


    def chkServiceChannels(self):
        # madteevee (imports fork, imports.71): the service's copy of the channel list (Service.channels,
        # laid over the playing Custom channel's guide entry by Player.getplayingItem: its rules, logo
        # and name) was re-read only after a settings save (Monitor._updateServiceSettings). Discovery
        # saved ZeroConf_Status twice every ~10.5 min, so the copy was never more than minutes old;
        # imports.71 stopped those saves. This keeps the old pace: an edited channel still reaches
        # playback within minutes. Until a read of Enable_Executor has succeeded, the queue retries
        # it here too (CustomQueue._chkExecutor, retry=True), first, so a failed channel read can't
        # skip it.
        self.log('chkServiceChannels')
        self.service.priorityQUE._chkExecutor(retry=True)
        self.service.channels = self.getChannels()


    def getChannels(self):
        return Channels().getChannels()