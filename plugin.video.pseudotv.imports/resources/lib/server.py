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
import base64, gzip, mimetypes, re, socket, errno

from zeroconf                  import *
from globals                   import *
from channels                  import Channels, markOverrides, COMMIT_BUSY, COMMIT_NOTHING, COMMIT_UNREADABLE, COMMIT_WRITTEN
from filter_helpers             import META_ONLY_FIELDS
from sysinfo_helpers            import resolveKodiOSVersion
from logo_links                 import public_logo_name
from replay_helpers             import xmltv_to_epoch
from resources                 import Resources
from six.moves.BaseHTTPServer  import BaseHTTPRequestHandler, HTTPServer
from six.moves.socketserver    import ThreadingMixIn
import picture_helpers # madteevee (imports fork, imports.66): show pictures in the guide (per-channel Auto / Show / Hide)
import importcfg_helpers # madteevee (imports fork, imports.69): the import-save rules behind POST /imports.json
from kick_helpers               import set_kick, RENDER_ONLY_KICK # madteevee (imports fork, imports.69): merged "sync the imports now" kicks
from kick_helpers               import EXPORT_REQUEST_PROP # madteevee (imports fork, imports.81): ↻ Refresh asks the playlist add-on for a new guide file
from logger                     import notice # madteevee (imports fork, imports.75): a line Kodi's log always gets (HTTP.notice)
import loopguard_helpers # madteevee (imports fork, imports.75): which failed starts of the web server reach Kodi's log (HTTP.run)
#todo proper REST API to handle server/client communication incl. sync/update triggers.
#todo incorporate experimental webserver UI to master branch.

ZEROCONF_SERVICE      = "_xbmc-jsonrpc-h._tcp.local."
COMPRESSION_THRESHOLD = 1024  # 1 KB
CHUNK_SIZE            = 4096 #4 KB
SERVER_STARTED_AT     = time.time()   # Step 6 Phase 5 (madteevee): uptime baseline. Module load == addon (re)start.
# madteevee (imports fork, imports.75): a web server start that fails is tried again (HTTP.run),
# after a pause that doubles: 30 s, 1, 2 and 4 min, then every 5 min (this many waits of 15 s
# on the service's _shutdown, so Kodi closing or the service stopping ends a pause within 15 s).
# Before, one failure ended the HTTP thread, and nothing started it again until Kodi restarted:
# no dashboard, and IPTV Simple could no longer fetch the playlist and the guide (2026-12-02
# review, A8). Meanwhile the status says Offline (one pop-up), each distinct cause is logged at
# ERROR once (repeats at DEBUG), and the start that follows failures writes one always-written
# line (HTTP.notice). A server object of a failed try only gets server_close(), which releases
# its socket: shutdown() would wait for ever for a serve_forever that never ran. HTTP.start
# stays set the whole time, so no second start runs beside it.
HTTP_RETRY_STEPS_MAX  = 20

# Perf (madteevee): simple module-level caches for expensive endpoints.
# Map key → (timestamp, value). Cleared on module reload (Kodi restart).
SYSINFO_CACHE = {'t': 0, 'v': None}
EPG_CACHE     = {}   # key (xmltv_mtime, window_h) → {'t': float, 'v': dict}
# Settings cache stores the fully-enriched schema response (109 settings with
# current values + resolved InfoBools). Re-built when files change (mtime key)
# or when /api/settings/save.json invalidates after a write. TTL is also short
# enough that a Kodi-side native settings dialog change self-heals on next
# fetch even without explicit invalidation.
SCHEMA_RESPONSE_CACHE = {'key': None, 't': 0, 'v': None}

# madteevee (imports fork): allowlist for filenames in /filelist/ and /api/
# request paths. Channel IDs use alnum + `._@-` (the `@` lives in namespaced
# import IDs like `ALJAZE@movistarplus`). Anything outside this set — slashes,
# `..`, null bytes, control chars — is rejected as a path-traversal attempt.
_SAFE_FILE_RE = re.compile(r'^[A-Za-z0-9._@-]+$')

def _safe_filename(path, prefix):
    name = path.replace(prefix, '', 1).split('?', 1)[0]
    return name if _SAFE_FILE_RE.match(name) else None


def _build_sysinfo_payload():
    """Build the System Info payload for /api/system/info.json. Called on
    cache miss in the do_GET handler (35s on-demand cache).
    """
    import platform as _platform
    from jsonrpc  import JSONRPC
    jrpc = JSONRPC()
    bools = jrpc.getInfoBooleans([
        'System.HasAddon(pvr.iptvsimple)',
        'System.AddonIsEnabled(pvr.iptvsimple)',
        'Pvr.HasTVChannels',
        'Pvr.IsPlayingTV',
        'Pvr.IsRecording',
    ]) or {}
    labels = jrpc.getInfoLabels([
        'System.BuildVersion',
        'System.OSVersionInfo',
    ]) or {}
    ch = Channels(writable=False)
    info = {
        'addon_id'              : ADDON_ID,
        'addon_name'            : ADDON_NAME,
        'addon_version'         : ADDON_VERSION,
        'kodi_build_version'    : labels.get('System.BuildVersion'),
        'kodi_os_version'       : resolveKodiOSVersion(labels.get('System.OSVersionInfo')),
        'remote_host'           : PROPERTIES.getRemoteHost(),
        'uuid'                  : SETTINGS.getMYUUID(),
        'machine'               : _platform.machine(),
        'python_version'        : _platform.python_version(),
        'tcp_port'              : SETTINGS.getSettingInt('TCP_PORT'),
        'uptime_seconds'        : int(time.time() - SERVER_STARTED_AT),
        'channel_count'         : len(ch.getChannels() or []),
        'imports_count'         : len(ch.getImports() or []),
        'iptv_simple_installed' : bool(bools.get('System.HasAddon(pvr.iptvsimple)')),
        'iptv_simple_enabled'   : bool(bools.get('System.AddonIsEnabled(pvr.iptvsimple)')),
        'pvr_has_tv_channels'   : bool(bools.get('Pvr.HasTVChannels')),
        'pvr_playing_tv'        : bool(bools.get('Pvr.IsPlayingTV')),
        'pvr_recording'         : bool(bools.get('Pvr.IsRecording')),
    }
    del ch
    return info


def _epg_prewarm_loop():
    """Daemon thread: when pseudotv.xml mtime changes (post-Builder syncAll),
    proactively parse + cache a default 4h window starting at the current 60s
    bucket. Cold call after a fresh build → cache hit. Polls every 30s; the
    poll itself is cheap (one stat() call). The actual parse only happens when
    mtime moves.
    """
    # madteevee (imports fork, imports.79): the loop ends when Kodi closes. It slept with
    # time.sleep(30) in a `while True`, so it never ended: Kodi waits for every thread a script
    # started, with no time limit (xbmc/interfaces/python/PythonInvoker.cpp:382-407), and its
    # forced stop after 5 s (:481-534) never reached this one, so a clean quit (Kodi's Exit,
    # a kill -TERM) hung for ever on 2026-12-14. Kodi's way (kodi.wiki "Service add-ons"): a
    # Monitor, and waitForAbort instead of a sleep. Kodi wakes every Monitor of the script when
    # it closes (XBPython.cpp:585-601); made here, in the thread that waits on it.
    monitor = MONITOR()
    last_mtime = 0
    while not monitor.abortRequested():
        try:
            xml_real = FileAccess.translatePath(XMLTVFLEPATH)
            try:    mtime = int(os.path.getmtime(xml_real))
            except OSError: mtime = 0
            if mtime and mtime != last_mtime:
                last_mtime = mtime
                _prewarm_epg_grid(mtime, window_h=4)
        except Exception:
            pass
        if monitor.waitForAbort(30): break


def _prewarm_epg_grid(xml_mtime, window_h=4):
    """Parse pseudotv.xml for the current 60s-bucket window and stash the
    response in EPG_CACHE so the next /api/epg/grid.json hits warm.
    Mirrors the inline parser in the do_GET endpoint, kept in sync.
    """
    import xml.etree.ElementTree as _ET
    import re as _re
    _KODI_MARKUP_RE = _re.compile(r'\[/?[A-Z][^\]]*\]')
    def _strip(s):
        if not s: return s
        return _KODI_MARKUP_RE.sub('', s).strip()
    def _xmltv_to_ts(s):
        # imports.59: one shared parser (replay_helpers.xmltv_to_epoch, same
        # rules: +HHMM offset; imports.63: no offset = UTC, XMLTV DTD); 0 when
        # unparseable. pseudotv.xml carries an offset on every time ('+0000' or
        # '+0100' Movistar+, '+0100'/'+0200' own channels).
        return xmltv_to_epoch(s) or 0
    now = int(time.time())
    start_ts = (now // 60) * 60
    end_ts   = start_ts + window_h * 3600
    xml_real = FileAccess.translatePath(XMLTVFLEPATH)
    ch = Channels(writable=False)
    ch_by_id = {c.get('id'): c for c in (ch.getChannels() or [])}
    del ch
    programmes = []
    channels_used = {}
    try:
        for _, elem in _ET.iterparse(xml_real, events=('end',)):
            if elem.tag != 'programme':
                continue
            s = _xmltv_to_ts(elem.get('start'))
            e = _xmltv_to_ts(elem.get('stop'))
            if e < start_ts or s > end_ts:
                elem.clear(); continue
            cid = elem.get('channel')
            title_el = elem.find('title')
            desc_el  = elem.find('desc')
            programmes.append({
                'channel_id': cid,
                'start': s, 'stop': e,
                'title': _strip((title_el.text if title_el is not None else '') or ''),
                'desc':  _strip((desc_el.text  if desc_el  is not None else '') or ''),
            })
            if cid and cid not in channels_used:
                meta = ch_by_id.get(cid) or {}
                channels_used[cid] = {
                    'id': cid,
                    'name': meta.get('name') or cid,
                    'number': meta.get('number'),
                    'logo': meta.get('logo'),
                }
            elem.clear()
    except FileNotFoundError:
        return
    channels_out = sorted(channels_used.values(), key=lambda c: (c.get('number') or 9999, c.get('name','')))
    programmes.sort(key=lambda p: (p['channel_id'], p['start']))
    grid = {'window': {'start': start_ts, 'end': end_ts, 'now': now},
            'channels': channels_out, 'programmes': programmes}
    EPG_CACHE[(xml_mtime, start_ts, window_h)] = {'t': now, 'v': grid}
    # Bound the cache: keep only 12 most recent entries.
    if len(EPG_CACHE) > 12:
        for old_k in sorted(EPG_CACHE.keys(), key=lambda k: EPG_CACHE[k]['t'])[:-12]:
            del EPG_CACHE[old_k]


# Start EPG pre-warm daemon on module load. (SysInfoPrewarm was dropped per
# operator request — replaced with a longer on-demand TTL to avoid sustained
# background CPU + JSON-RPC chatter when nobody's looking at the dashboard.)
# Thread is already imported from constants.py via the `from globals import *` chain.
_epg_thread = Thread(target=_epg_prewarm_loop, name='EpgPrewarm')
_epg_thread.daemon = True
_epg_thread.start()

class Discovery(Thread):
    class MyListener(object):
        def __init__(self, multiroom=None):
            self.zServers  = {}
            self.zeroconf  = Zeroconf()
            self.multiroom = multiroom

        def log(self, msg, level=xbmc.LOGDEBUG):
            return log('%s: %s'%(self.__class__.__name__,msg),level)

        def removeService(self, zeroconf, type, name):
            self.log("removeService, type = %s, name = %s"%(type,name))
             
        def addService(self, zeroconf, type, name):
            INFO = self.zeroconf.getServiceInfo(type, name)
            if INFO:
                server = INFO.getServer()
                ip     = socket.inet_ntoa(INFO.getAddress())
                self.zServers[server] = {'type':type,'name':name,'server':server,'host':'%s:%d'%(ip,INFO.getPort()),'bonjour':'http://%s:%s/api/%s'%(ip,SETTINGS.getSettingInt('TCP_PORT'),BONJOURFLE)}
                self.log("addService, found zeroconf %s @ %s using bonjour %s"%(server,self.zServers[server]['host'],self.zServers[server]['bonjour']))
                self.multiroom.addServer(Globals.requestURL(self.zServers[server]['bonjour'],cache={'cache':SETTINGS.cache, "life": datetime.timedelta(seconds=300)}))
            
    def __init__(self, service=None, multiroom=None):
        Thread.__init__(self)
        self.daemon    = True
        self.service   = service
        self.monitor   = service.monitor
        self.multiroom = multiroom
        self.start()

    def log(self, msg, level=xbmc.LOGDEBUG):
        return log('%s: %s'%(self.__class__.__name__,msg),level)

    def run(self):
        if not PROPERTIES.isRunning('Discovery.run'):
            with PROPERTIES.chkRunning('Discovery.run'):
                while not self.monitor.abortRequested():
                    try: 
                        zcons = self.multiroom._getStatus()
                        self.log("run, starting ZEROCONF ENABLED (%s)"%(zcons))
                        if zcons:
                            zconf = Zeroconf()
                            self.log("run, Multicast DNS Service waiting for (%s)"%(ZEROCONF_SERVICE))
                            ServiceBrowser(zconf, ZEROCONF_SERVICE, self.MyListener(multiroom=self.multiroom))
                            # madteevee (imports fork, imports.71): the 30 s search is no longer saved as
                            # ZeroConf_Status ('Listening', 32252). With the status below that made two saves of
                            # the settings file per ~10.5 min cycle, about 274 a day and the add-on's only routine
                            # ones; each save makes Kodi reload the service's REAL_SETTINGS in place
                            # (xbmc/addons/Addon.cpp:375-406, AddonManager.cpp:214-225), the window in which the
                            # service ended on 2026-06-05, 2026-10-04 and 2026-11-07. The status below is saved
                            # only when it changes (kodi.py Settings._setSetting compares first); the search itself
                            # shows in the debug lines around it.
                            if self.service._sleep(DISCOVER_INTERVAL): break
                            self.log("run, Multicast DNS Service stopping search for (%s)"%(ZEROCONF_SERVICE))
                            zconf.close()
                        SETTINGS.setSetting('ZeroConf_Status',LANGUAGE(32211)%({True:'green',False:'red'}[zcons],{True:LANGUAGE(32158),False:LANGUAGE(32253)}[zcons]))
                    except Exception as e:
                        self.log("run, Multicast DNS Service failed! %s"%(e), xbmc.LOGERROR)
                        break
                    if self.service._sleep(600):
                        self.log("run, _sleep", xbmc.LOGERROR)
                        break
                self.log("run, shutting down...")


class MyHandler(BaseHTTPRequestHandler):
    # v.30: switch from default HTTP/1.0 to HTTP/1.1 — required by some external
    # clients. UC Remote 3's image fetcher specifically: it consumes pseudotv's
    # /images/<basename> URLs from PVR.GetChannels icon field, but UC3 silently
    # drops HTTP/1.0 responses for image rendering even though the response body
    # is a valid PNG with correct Content-Type. HTTP/1.1 also enables keep-alive
    # connection reuse for clients that batch-fetch multiple logos. __sendChunk
    # already sets Content-Length on every response, so HTTP/1.1's required
    # message-framing constraint is satisfied without code changes.
    protocol_version = "HTTP/1.1"

    def __init__(self, request, client_address, server, service):
        self.service   = service
        self.monitor   = service.monitor
        self.resources = Resources(service)

        try: BaseHTTPRequestHandler.__init__(self, request, client_address, server)
        except Exception: pass


    def log(self, msg, level=xbmc.LOGDEBUG):
        return log('%s: %s'%(self.__class__.__name__,msg),level)


    # madteevee (imports fork): HTTP auth. Loopback bypasses (browser on the Kodi
    # box, pvr.iptvsimple on loopback). Multiroom peers identify via discovered
    # peer UUID in POST body — that path is preserved. Non-loopback browsers must
    # present HTTP Basic Auth against Kodi's own webserver username/password (read
    # via JSON-RPC). If Kodi's webserver is disabled, LAN auth is impossible and
    # the dashboard becomes loopback-only. Public data-product endpoints
    # (M3U/XMLTV/genres/favicon) skip auth entirely so pvr.iptvsimple on peer
    # Kodi boxes keeps working.
    def _isLoopback(self):
        try: host = (self.client_address[0] or '').lower()
        except Exception: host = ''
        return host in ('127.0.0.1', '::1', 'localhost', '::ffff:127.0.0.1')


    def _isKnownPeer(self, uuid):
        if not uuid or uuid == SETTINGS.getMYUUID(): return False
        try:
            from multiroom import Multiroom
            for server in list(Multiroom().getDiscovery().values()):
                if server.get('uuid') == uuid: return True
        except Exception as e:
            self.log('_isKnownPeer, failed! %s'%(e), xbmc.LOGWARNING)
        return False


    def _checkBasicAuth(self):
        auth = self.headers.get('Authorization', '')
        if not auth.startswith('Basic '): return False
        try:
            decoded = base64.b64decode(auth[6:]).decode('utf-8')
            user, sep, password = decoded.partition(':')
            if not sep: return False
        except Exception:
            return False
        try:
            jrpc = self.service.jsonRPC
            if not jrpc.getSettingValue('services.webserver', default=False, cache=True):
                # Kodi's own webserver is off — no creds to compare against.
                return False
            expected_user = jrpc.getSettingValue('services.webserverusername', default='kodi', cache=True)
            expected_pw   = jrpc.getSettingValue('services.webserverpassword', default='', cache=True)
        except Exception as e:
            self.log('_checkBasicAuth, JSON-RPC lookup failed! %s'%(e), xbmc.LOGWARNING)
            return False
        return user == expected_user and password == expected_pw


    def _verifyAuth(self, incoming=None):
        if self._isLoopback(): return True
        if incoming and self._isKnownPeer(incoming.get('uuid')): return True
        return self._checkBasicAuth()


    def _requireAuth(self, incoming=None):
        if self._verifyAuth(incoming): return True
        self.send_response(401, 'Unauthorized')
        self.send_header('WWW-Authenticate', 'Basic realm="PseudoTV Imports"')
        self.send_header('Content-Length', '0')
        self.end_headers()
        return False


    def do_HEAD(self):
        self.log('do_HEAD, incoming path = %s'%(self.path))
        self.send_response(200, "OK")
        self.send_header("Content-type", "*/*")
        self.end_headers()
        
        
    def do_POST(self):
        self.log('do_POST, incoming path = %s'%(self.path))
        # madteevee (imports fork): UUID-only auth was broken — the local UUID
        # is embedded verbatim in /manager.html (channels.py:294), so any LAN
        # peer that fetched the page could replay it. Auth now goes through
        # _requireAuth: loopback bypasses, multiroom peers still authenticate
        # via discovered-peer UUID in the request body, browsers on LAN must
        # supply HTTP Basic Auth against Kodi's own webserver credentials.
        if self.path.lower().endswith('.json'):
            try:    incoming = FileAccess.loadJSON(self.rfile.read(int(self.headers['content-length'])).decode())
            except Exception: incoming = {}

            if self._requireAuth(incoming):
                self.log('do_POST [%s] authed (uuid=%s)'%(self.path, incoming.get('uuid')))
                #channels - channel manager save
                if self.path.lower() == '/%s'%(CHANNELFLE.lower()) and incoming.get('payload'):
                    channels = Channels(writable=True)
                    if channels.setChannels(list(channels._verify(incoming.get('payload')))):
                        DIALOG.notificationDialog(LANGUAGE(30085)%(LANGUAGE(30108),incoming.get('name',ADDON_NAME)))
                    del channels
                    self.send_response(200, "OK")
                # imports fork (madteevee): live-imports management endpoints
                # POST /imports.json — one import request, {uuid, payload: {op, ...}}:
                # {op:'add', entry}, {op:'edit', id, entry} (only the changed boxes)
                # or {op:'delete', id}; or a whole import list from a dashboard tab
                # opened before imports.69.
                #
                # madteevee (imports fork, imports.69): the request is applied by
                # Channels.saveImportRequest in one locked commit onto channels.json
                # as it is now (importcfg_helpers.apply_dashboard_request): only the
                # dashboard's own boxes change, so every import keeps its sync info
                # and its deleted-channel list (tombstones). Before, the page posted
                # the whole list and setImports stored it as sent: a Save made every
                # import "never synced", wiped its error/retry state and tombstones,
                # and a running sync wrote back the list it had read before the Save.
                # Replies: 200 {ok, changed, op, id}; 400/404/409 for a refused
                # request; 503 while channels.json is busy; 500 when it can't be read
                # or written. Every message is ASCII and none echoes a stored import
                # id (only the Add duplicate names the new one, after it passed the
                # Identifier check): send_error writes it into the latin-1 status line.
                elif self.path.split('?', 1)[0].lower() == '/imports.json' and incoming.get('payload') is not None:
                    summary = None
                    try:
                        from imports import validate_source_url, ALLOWED_M3U_SCHEMES
                        channels = Channels(writable=True)
                        # Server-side validation: scheme allowlist (plan H2), the same
                        # check as before, for every address the request sets.
                        summary  = channels.saveImportRequest(incoming.get('payload'),
                                                              check_address=lambda a: validate_source_url(a, ALLOWED_M3U_SCHEMES))
                    except importcfg_helpers.ImportRequestError as e:
                        self.log('do_POST imports.json refused (%d): %s'%(e.status, e.message), xbmc.LOGWARNING)
                        self.send_error(e.status, e.message)
                    except Exception as e:
                        self.log('do_POST imports.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to save imports")
                    if summary is not None:
                        status = summary.get('status')
                        if   status == COMMIT_BUSY:       refused = (503, "Busy saving channels; try again")
                        elif status == COMMIT_UNREADABLE: refused = (500, "channels.json can't be read; nothing was saved")
                        elif status not in (COMMIT_WRITTEN, COMMIT_NOTHING): refused = (500, "Failed to save imports")
                        else:                             refused = None
                        if refused:
                            self.log('do_POST imports.json refused (%d): %s'%refused, xbmc.LOGWARNING)
                            self.send_error(*refused)
                        else:
                            changed = status == COMMIT_WRITTEN and bool(summary.get('changed'))
                            if changed:
                                # A render kick (a normal, gated cycle) is enough: an
                                # edited import syncs through its config_key, an added
                                # one through its open gate, and a deleted one's stations
                                # leave the playlist in that cycle (M3U.cleanSelf).
                                # set_kick merges, so it never lowers a pending kick.
                                # Each follow-up has its own try: the save is written,
                                # so a failure here is logged and the page still gets
                                # the 200 that matches the file.
                                try:
                                    set_kick(PROPERTIES, RENDER_ONLY_KICK)
                                except Exception as e:
                                    self.log('do_POST imports.json, saved but the follow-up failed: %s'%(e), xbmc.LOGERROR)
                                try:
                                    DIALOG.notificationDialog('Imports saved (%d configured)'%(len(channels.getImports() or [])))
                                except Exception as e:
                                    self.log('do_POST imports.json, saved but the follow-up failed: %s'%(e), xbmc.LOGERROR)
                            self.log('do_POST imports.json, %s [%s] %s (fields %s, reset %s)'%(
                                summary.get('op'), summary.get('id'), 'saved' if changed else 'no change',
                                summary.get('fields'), summary.get('reset')), xbmc.LOGINFO)
                            # Send proper HTTP response with Content-Length + end_headers,
                            # otherwise browser fetch hangs waiting for the body delimiter.
                            body = FileAccess.dumpJSON({'ok': True, 'changed': changed,
                                                        'op': summary.get('op'), 'id': summary.get('id')}).encode('utf-8')
                            self.send_response(200, "OK")
                            self.send_header("Content-Type", "application/json")
                            self.send_header("Content-Length", str(len(body)))
                            self.end_headers()
                            self.wfile.write(body)
                # POST /pvr/reset.json — refresh Kodi PVR's EPG cache.
                #
                # Two modes (backwards-compat: `hard` defaults to false):
                #
                # - SOFT (default, `hard=false`): non-destructive. Bumps the
                #   M3U+XMLTV mtimes so IPTV Simple's poller picks them up
                #   on its next tick, then fires a targeted PVR.Scan against
                #   IPTV Simple to nudge it directly. Existing EPG entries
                #   survive; new programmes appear within ~60s.
                #
                # - HARD (`hard=true`): destructive. Calls Kodi's
                #   `epg.resetepgdatabase` button setting — the same as
                #   "Settings → PVR & Live TV → Guide → Clear data". WIPES
                #   the entire EPG database for ALL PVR clients (not just
                #   imports). Kodi re-pulls from every client on its own
                #   schedule; live EPG is gone for ~30s+ on a Pi5.
                #
                # The earlier always-hard implementation surprised the
                # operator with "live epg gone" — the soft mode is now the
                # default and matches the button's "Refresh" semantics.
                elif self.path.split('?', 1)[0].lower() == '/pvr/reset.json':
                    try:
                        is_hard = bool(incoming.get('hard'))
                        if is_hard:
                            self.service.jsonRPC.sendJSON({
                                "method": "Settings.SetSettingValue",
                                "params": {"setting": "epg.resetepgdatabase", "value": True},
                            })
                            DIALOG.notificationDialog('EPG database wiped — Kodi will re-pull from all clients (~30s+)')
                            body = b'{"ok":true,"mode":"hard"}'
                        else:
                            # mtime bump → IPTV Simple's m3uRefreshIntervalMins
                            # poller treats both files as changed on its next
                            # tick (we configured it to 1 min).
                            for fpath in (M3UFLEPATH, XMLTVFLEPATH):
                                try:
                                    if os.path.exists(fpath):
                                        os.utime(fpath, None)
                                        self.log('pvr/reset (soft): mtime bumped %s'%(fpath))
                                except Exception as e:
                                    self.log('pvr/reset (soft): mtime bump failed for %s: %s'%(fpath, e), xbmc.LOGWARNING)
                            # Targeted PVR.Scan on IPTV Simple — bypasses the
                            # 1-min poll wait. Same pattern as tasks.py
                            # _maybeFirePVRScan (Step 5 fix #7).
                            try:
                                client = self.service.jsonRPC.getPVRClient(PVR_CLIENT_ID)
                                if client and client.get('clientid') is not None:
                                    self.service.jsonRPC.PVRScan(client.get('clientid'))
                                    self.log('pvr/reset (soft): PVR.Scan fired for clientid=%s'%(client.get('clientid')))
                                else:
                                    self.log('pvr/reset (soft): IPTV Simple not registered — skipped PVR.Scan', xbmc.LOGWARNING)
                            except Exception as e:
                                self.log('pvr/reset (soft): PVR.Scan failed: %s'%(e), xbmc.LOGWARNING)
                            DIALOG.notificationDialog('EPG refresh queued — IPTV Simple re-reading (~60s)')
                            body = b'{"ok":true,"mode":"soft"}'
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST pvr/reset.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to reset PVR cache")
                # POST /channels/add.json — create a new PseudoTV-built channel.
                # Minimal fields: name, number (int), path (string source URL).
                # The channel is tagged type='Custom', enabled, changed=True so
                # Builder picks it up on next chkChanged cycle (~5s).
                elif self.path.split('?', 1)[0].lower() == '/channels/add.json':
                    try:
                        from globals       import getChannelID
                        from rules_helpers import _normalizeRules
                        name   = (incoming.get('name') or '').strip()
                        number = incoming.get('number')
                        path   = (incoming.get('path') or '').strip()
                        if not name:
                            self.send_error(400, "name required"); return
                        if not isinstance(number, int) or number < 1 or number > CHANNEL_LIMIT:
                            self.send_error(400, "number must be int 1..%d"%(CHANNEL_LIMIT)); return
                        if not path:
                            self.send_error(400, "path required (Kodi library URL or smartplaylist .xsp)"); return
                        # imports.40: collect operator-supplied optional fields
                        # (logo, group, catchup, radio, favorite, enabled, rules)
                        # so the Add modal can stage a fully-configured Custom
                        # channel in one POST instead of forcing the operator
                        # through Add → Edit → Rules. `_overridden_keys` tracks
                        # the field names that came from the operator (not
                        # template defaults) so we can call markOverrides on
                        # them — mirrors the edit.json pattern at server.py:666.
                        _overridden_keys = []
                        # logo: optional. If supplied, run through copyToLogoLoc
                        # like edit.json:649-661. Typical Add-flow value is a
                        # special:// path already inside LOGO_LOC (pending_id-
                        # named, from the imports.40 upload endpoint), so
                        # copyToLogoLoc's idempotent-skip kicks in.
                        logo_in = incoming.get('logo')
                        logo_resolved = None
                        if isinstance(logo_in, str) and logo_in.strip():
                            try:
                                from logo_helpers import copyToLogoLoc
                                logo_resolved = copyToLogoLoc(
                                    logo_in.strip(),
                                    name,
                                    log_fn=lambda m: self.log(m, xbmc.LOGINFO),
                                )
                            except Exception as _ce:
                                self.log('do_POST /channels/add.json: logo copy failed: %s' % (_ce), xbmc.LOGWARNING)
                                logo_resolved = logo_in.strip()
                            _overridden_keys.append('logo')
                        # group: optional. Pipe-separated string OR list. Coerce
                        # to list. Empty/whitespace-only → fall back to today's
                        # default [ADDON_NAME] (NOT marked as override).
                        group_in = incoming.get('group')
                        group_resolved = None
                        if group_in is not None:
                            if isinstance(group_in, list):
                                group_resolved = [str(g).strip() for g in group_in if str(g).strip()]
                            else:
                                group_resolved = [g.strip() for g in str(group_in).split('|') if g.strip()]
                            if group_resolved:
                                _overridden_keys.append('group')
                            else:
                                group_resolved = None
                        # catchup: optional, allow-list. Empty string allowed
                        # (means "no catchup"), so no override mark.
                        catchup_in = incoming.get('catchup')
                        catchup_resolved = None
                        if catchup_in is not None:
                            if not isinstance(catchup_in, str):
                                self.send_error(400, "catchup must be a string"); return
                            allowed_catchup = {'', 'default', 'vod', 'timeshift'}
                            if catchup_in not in allowed_catchup:
                                self.send_error(400, "catchup must be one of %s"%(sorted(allowed_catchup))); return
                            if catchup_in:
                                catchup_resolved = catchup_in
                                _overridden_keys.append('catchup')
                        # radio: operator-explicit wins; if absent, fall back
                        # to today's auto-derive (musicdb:// path → radio=True).
                        radio_in = incoming.get('radio')
                        if radio_in is not None:
                            radio_resolved = bool(radio_in)
                            _overridden_keys.append('radio')
                        else:
                            radio_resolved = path.startswith('musicdb://')
                        # favorite: optional, default False.
                        favorite_in = incoming.get('favorite')
                        if favorite_in is not None:
                            favorite_resolved = bool(favorite_in)
                            _overridden_keys.append('favorite')
                        else:
                            favorite_resolved = False
                        # enabled: optional, default True. Add modal default is
                        # True + warns operator that disabling skips Builder
                        # (builder.py:215). Server still accepts False for
                        # parity with edit.json — operator explicitly chose it.
                        enabled_in = incoming.get('enabled')
                        if enabled_in is not None:
                            enabled_resolved = bool(enabled_in)
                            _overridden_keys.append('enabled')
                        else:
                            enabled_resolved = True
                        # rules: optional dict, validated via _normalizeRules
                        # (same helper as /api/channels/rules.json). Rejected
                        # entries surfaced in response body so the dashboard
                        # can show which rules were dropped.
                        rules_in = incoming.get('rules')
                        rules_normalized = {}
                        rules_rejected = []
                        if isinstance(rules_in, dict) and rules_in:
                            try:
                                rules_normalized, rules_rejected = _normalizeRules(rules_in)
                            except Exception as _re:
                                self.log('do_POST /channels/add.json: rules normalize failed: %s' % (_re), xbmc.LOGWARNING)
                                rules_rejected = [{'reason': 'normalize_failed: %s' % _re}]
                            if rules_normalized:
                                _overridden_keys.append('rules')
                        channels = Channels(writable=True)
                        ch_list = list(channels.getChannels() or [])
                        bumped_imports = 0 # madteevee (imports fork, imports.75): imported channels bumped below (kick after the save)
                        # Conflict-bump same as edit: cascade other channels out of the way
                        for c in ch_list:
                            if c.get('number') == number:
                                # Walk up
                                taken = {x.get('number') for x in ch_list}
                                taken.add(number)
                                n = number + 1
                                while n in taken: n += 1
                                c['number'] = n
                                c['assigned_number'] = n
                                # madteevee (imports fork, imports.75): the bumped channel's
                                # new number reaches the TV too (as in the Edit window's
                                # renumber): an enabled Custom channel gets metadata_changed, an
                                # imported one is re-rendered by the import sync (kicked after
                                # the save).
                                if c.get('import_source'):     bumped_imports += 1
                                elif c.get('enabled', True):   c['metadata_changed'] = True
                        # Build the new channel record from the template
                        citem = channels.getTemplate()
                        citem['name']     = name
                        citem['number']   = number
                        citem['path']     = [path]
                        citem['type']     = 'Custom'
                        citem['enabled']  = enabled_resolved
                        citem['changed']  = True
                        citem['favorite'] = favorite_resolved
                        citem['radio']    = radio_resolved
                        citem['group']    = group_resolved if group_resolved is not None else [ADDON_NAME]
                        citem['logo']     = logo_resolved if logo_resolved is not None else LOGO
                        if catchup_resolved is not None:
                            citem['catchup'] = catchup_resolved
                        if rules_normalized:
                            citem['rules'] = rules_normalized
                        citem['id']       = getChannelID(name, [path], number, SETTINGS.getMYUUID())
                        if _overridden_keys:
                            markOverrides(citem, *_overridden_keys)
                        ch_list.append(citem)
                        channels.setChannels(channels=ch_list)
                        del channels
                        # imports.75: a bumped imported channel is re-rendered by the
                        # import sync (a merged kick, not gated by defer_kick: the
                        # Save's adds end with no /imports/refresh.json of their own).
                        if bumped_imports: set_kick(PROPERTIES, 'all')
                        # Step 6 Phase 9 (madteevee): defer_kick=true suppresses the
                        # chkChanged kick so a batch of adds collapses to ONE Builder run
                        # instead of N. Caller (imports.html Save handler) sends
                        # defer_kick=true on every add except the last.
                        if not incoming.get('defer_kick'):
                            PROPERTIES.setPropTimer('chkChanged')
                        DIALOG.notificationDialog('Channel "%s" added at #%d'%(name, number))
                        # imports.40: response body includes rules.applied + rules.rejected
                        # so the dashboard can surface which rules were dropped on
                        # validation. Keeps {ok,id,number} top-level for backward
                        # compat with the existing manager.html Save loop (which only
                        # checks res.ok).
                        resp = {
                            'ok': True,
                            'id': citem['id'],
                            'number': number,
                            'rules': {
                                'applied': sorted(rules_normalized.keys()),
                                'rejected': rules_rejected,
                            },
                        }
                        body = FileAccess.dumpJSON(resp).encode('utf-8')
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST channels/add.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to add channel: %s"%(e))
                # POST /channels/delete.json — remove a channel by id (PseudoTV-built only).
                elif self.path.split('?', 1)[0].lower() == '/channels/delete.json':
                    try:
                        cid = incoming.get('channel_id')
                        if not cid:
                            self.send_error(400, "channel_id required"); return
                        channels = Channels(writable=True)
                        ch_list = list(channels.getChannels() or [])
                        before  = len(ch_list)
                        # Refuse delete of imported channels (those are managed via import config)
                        target  = next((c for c in ch_list if c.get('id') == cid), None)
                        if not target:
                            del channels
                            self.send_error(404, "channel_id not found"); return
                        if target.get('type') == 'import':
                            del channels
                            self.send_error(400, "cannot delete imported channels via this endpoint — disable in import config or remove the import"); return
                        ch_list = [c for c in ch_list if c.get('id') != cid]
                        channels.setChannels(channels=ch_list)
                        del channels
                        # imports.33: propagate the delete to pseudotv.m3u +
                        # pseudotv.xml synchronously. Without this, the M3U/XML
                        # entries persist until the NEXT Builder.buildChannels or
                        # chkImports cycle (~5 min latency). cleanSelf-on-load
                        # already drops the orphan from in-memory state when
                        # the fresh M3U/XMLTVS is instantiated; we just render
                        # + atomic-write the cleaned state. Mirrors the
                        # tasks.chkImports pattern (tasks.py:709-727). Wrapped
                        # in try/except so a write failure doesn't 500 the
                        # delete itself — channels.json is already saved.
                        try:
                            from cleanup_helpers import renderCleanedFiles
                            renderCleanedFiles()
                        except Exception as _ce:
                            self.log('do_POST channels/delete.json: post-delete render failed: %s' % (_ce), xbmc.LOGWARNING)
                        DIALOG.notificationDialog('Deleted channel "%s"'%(target.get('name','?')))
                        body = ('{"ok":true,"removed":%d}'%(before - len(ch_list))).encode('utf-8')
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST channels/delete.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to delete channel: %s"%(e))
                # imports fork (madteevee) — Step 6 Phase 10:
                # POST /channels/edit.json — edit a Custom (PseudoTV-built)
                # channel. Mirrors /imports/channel/edit.json shape but for
                # type='Custom' channels and exposes the full editable field
                # set: name, number, enabled, group, logo, path, catchup,
                # radio, favorite. Rejects type='import' channels (those go
                # through /imports/channel/edit.json which has the import-aware
                # cascade logic).
                elif self.path.split('?', 1)[0].lower() == '/channels/edit.json':
                    try:
                        ALLOWED_FIELDS = {'name', 'number', 'enabled', 'group', 'logo', 'path', 'catchup', 'radio', 'favorite'}
                        channel_id = incoming.get('channel_id')
                        fields     = incoming.get('fields') or {}
                        if not channel_id or not isinstance(fields, dict):
                            self.send_error(400, "channel_id + fields required"); return
                        for k in fields:
                            if k not in ALLOWED_FIELDS:
                                self.send_error(400, "field '%s' not editable"%(k)); return
                        if 'number' in fields:
                            try: fields['number'] = int(fields['number'])
                            except (ValueError, TypeError):
                                self.send_error(400, "number must be int"); return
                            if fields['number'] < 1 or fields['number'] > CHANNEL_LIMIT:
                                self.send_error(400, "number out of range 1..%d"%(CHANNEL_LIMIT)); return
                        channels = Channels(writable=True)
                        ch_list = list(channels.getChannels() or [])
                        target = next((c for c in ch_list if c.get('id') == channel_id), None)
                        if target is None:
                            del channels
                            self.send_error(404, "channel_id not found"); return
                        if target.get('type') == 'import':
                            del channels
                            self.send_error(400, "use /imports/channel/edit.json for type='import' channels"); return
                        cascaded = 0
                        bumped_imports = 0 # madteevee (imports fork, imports.75): imported channels the renumber bumped (kick below)
                        # Coerce list-shaped fields (path stored as list, group too).
                        if 'path'  in fields and not isinstance(fields['path'],  list): fields['path']  = [fields['path']]
                        if 'group' in fields and not isinstance(fields['group'], list):
                            fields['group'] = [g.strip() for g in str(fields['group']).split('|') if g.strip()] or [ADDON_NAME]
                        for k in ('enabled', 'radio', 'favorite'):
                            if k in fields: fields[k] = bool(fields[k])
                        # imports.37: snapshot pre-mutation values so the
                        # classifier below discriminates by VALUE DIFF, not
                        # just key presence. The cf-modal dashboard caller
                        # (manager.html:stageCustomEdit) stages all 9 fields
                        # unconditionally, so `set(fields.keys())` includes
                        # non-META fields (path/radio/enabled) even when the
                        # operator only changed name+logo. Pre-imports.37,
                        # edited_keys.issubset(META_ONLY_FIELDS) always
                        # failed for cf-modal edits → every Custom-channel
                        # save triggered the slow ~9-min full rebuild
                        # instead of imports.30's sub-second fast-path.
                        # Snapshot must happen BEFORE the mutation loop +
                        # BEFORE the imports.36 logo auto-copy (which can
                        # rewrite fields['logo']). Use type-correct values
                        # — bool coercion above has already normalized
                        # enabled/radio/favorite from the JSON wire format.
                        was_enabled = bool(target.get('enabled', True)) # imports.75: the re-enable rule below (no key reads as on)
                        actually_changed = {k for k, v in fields.items() if target.get(k) != v}
                        for k, v in fields.items():
                            target[k] = v
                        # imports.36: parity with manager.py:switchLogo.__browse —
                        # when the operator sets a logo path via the dashboard's
                        # text input + 📁 Kodi-VFS browser, COPY the file into
                        # LOGO_LOC for resilience (independent of the source's
                        # lifecycle). Mirrors the in-Kodi UI's existing copy
                        # behavior so both UIs produce the same end state. URLs
                        # / resource:// / paths already inside LOGO_LOC are
                        # passed through unchanged by the helper. Wrapped in
                        # try/except so a copy failure doesn't 500 the edit —
                        # operator's chosen path stays in channels.json (might
                        # be a non-file URL they intend to reference).
                        if 'logo' in fields:
                            try:
                                from logo_helpers import copyToLogoLoc
                                copied = copyToLogoLoc(
                                    fields['logo'],
                                    target.get('name', ''),
                                    log_fn=lambda m: self.log(m, xbmc.LOGINFO),
                                )
                                if copied != fields['logo']:
                                    fields['logo'] = copied
                                    target['logo'] = copied
                            except Exception as _ce:
                                self.log('do_POST /channels/edit.json: logo auto-copy failed: %s' % (_ce), xbmc.LOGWARNING)
                        # imports.20: mark every operator-edited field in
                        # operator_overrides so Builder._verify / Manager.setLogo
                        # respect the operator's pick. Mirrors the inline pattern
                        # at server.py:847-851 (import-side /imports/channel/edit.json).
                        markOverrides(target, *fields.keys())
                        # Cascade-bump on number collision (mirrors imports/channel/edit.json).
                        if 'number' in fields:
                            target_num = fields['number']
                            allocations = {target_num: channel_id}
                            others = [c for c in ch_list if c.get('id') != channel_id]
                            for c in sorted(others, key=lambda x: x.get('number', 0) or 0):
                                cur = c.get('number')
                                if not isinstance(cur, int) or cur < 1: continue
                                n = cur
                                while n in allocations:
                                    n += 1
                                    if n > CHANNEL_LIMIT: n = None; break
                                if n is None: continue
                                allocations[n] = c.get('id')
                                if n != cur:
                                    c['number'] = n
                                    c['assigned_number'] = n
                                    cascaded += 1
                                    # madteevee (imports fork, imports.75): a bumped channel's new
                                    # number reaches the TV too. An enabled Custom channel gets
                                    # metadata_changed (the Builder re-renders it); an imported one
                                    # is re-rendered by the import sync, kicked below. Before, the
                                    # neighbour kept its old number on the TV until the next library
                                    # walk or Kodi restart, sharing a number with this channel.
                                    if c.get('import_source'):     bumped_imports += 1
                                    elif c.get('enabled', True):   c['metadata_changed'] = True
                            target['assigned_number'] = target_num
                        # imports.30: classify edits as metadata-only vs
                        # full-rebuild. Metadata-only edits (number / name /
                        # logo / group / catchup / favorite) go through the
                        # Builder fast-path (~sub-second per channel); any
                        # edit touching path / rules / enabled / radio /
                        # other fields outside META_ONLY_FIELDS triggers the
                        # full rebuild (~90s per channel — programme
                        # re-enumeration). Mixed payloads route to full
                        # rebuild via the `issubset` check. See
                        # filter_helpers.META_ONLY_FIELDS for the rationale
                        # behind each field's classification (radio is
                        # DELIBERATELY excluded because xmltv.getProgramItem
                        # reads it during programme generation).
                        # imports.37: use the `actually_changed` snapshot
                        # built above (value diff vs target's pre-mutation
                        # values), NOT `set(fields.keys())`. The cf-modal
                        # client stages all 9 fields unconditionally, so
                        # raw-keys classification falsely routed every
                        # cf-modal edit to the slow path. Empty
                        # actually_changed (no-op save: operator opened
                        # modal and clicked Save without changing anything)
                        # leaves both flags untouched — no Builder kick,
                        # no wasted rebuild.
                        # madteevee (imports fork, imports.75): `enabled` is no
                        # longer a reason to rebuild. A disable alone sets no
                        # flag (renderCleanedFiles below takes the channel off
                        # the TV); before, its changed=True stayed set while the
                        # channel was off, so switching it back on restarted it
                        # at episode 1. A re-enable whose other changes are
                        # metadata-only sets metadata_changed: the channel
                        # continues its episodes (the user's decision; Builder
                        # extends it from its stored playlist position when its
                        # guide is empty). Path, rules or radio edits still set
                        # changed=True (the classifier lines below).
                        edited_keys = actually_changed.difference({'enabled'})
                        reenabled   = bool(target.get('enabled', True)) and not was_enabled
                        if edited_keys and edited_keys.issubset(META_ONLY_FIELDS):
                            target['metadata_changed'] = True
                        elif edited_keys:
                            target['changed'] = True
                        elif reenabled:
                            target['metadata_changed'] = True
                        channels.setChannels(channels=ch_list)
                        del channels
                        # imports.75: imported channels the renumber bumped are
                        # re-rendered by the import sync (a merged kick; not
                        # gated by defer_kick, because a dashboard Save ends with
                        # /imports/refresh.json only when it holds import-row
                        # edits).
                        if bumped_imports: set_kick(PROPERTIES, 'all')
                        # imports.33: propagate a disable (enabled=False) to
                        # pseudotv.m3u + pseudotv.xml synchronously. Without
                        # this, Builder._verify (builder.py:215-217) skips
                        # disabled channels in the build loop so __setStation
                        # is never called for them — the stale M3U/XML entries
                        # persist indefinitely and pvr.iptvsimple keeps showing
                        # the channel. cleanSelf-on-load (m3u.py:_verify +
                        # xmltvs.py:cleanSelf, both with imports.33's
                        # enabled-filter) drops the entry in-memory at fresh
                        # M3U/XMLTVS instantiation; we just render + atomic-
                        # write the cleaned state. Mirrors the tasks.chkImports
                        # pattern (tasks.py:709-727). Only fires on actual
                        # disable transitions (not on enable/metadata/path
                        # edits) — Builder handles those via the existing
                        # changed=True / metadata_changed=True pipelines.
                        if 'enabled' in fields and not fields['enabled']:
                            try:
                                from cleanup_helpers import renderCleanedFiles
                                renderCleanedFiles()
                            except Exception as _ce:
                                self.log('do_POST channels/edit.json: post-disable render failed: %s' % (_ce), xbmc.LOGWARNING)
                        # defer_kick=true suppresses chkChanged; caller batches.
                        if not incoming.get('defer_kick'):
                            PROPERTIES.setPropTimer('chkChanged')
                        body = ('{"ok":true,"cascaded":%d}'%(cascaded)).encode('utf-8')
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST channels/edit.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to edit channel: %s"%(e))
                # imports.36: POST /channels/logo/upload.json — accept a
                # base64-encoded image from the dashboard's local-file picker,
                # write it into LOGO_LOC via logo_helpers.writeUploadedLogo,
                # return the new special:// path. Client then POSTs
                # /channels/edit.json with `fields: {logo: <returned_path>}`
                # to actually associate the logo with the channel. Two-step
                # flow keeps each endpoint simple. Body:
                #   {uuid, channel_id, filename, content_b64}    (cf-modal flow)
                # base64-in-JSON over multipart because Python 3.13 deprecates
                # cgi.FieldStorage; logos are small (<200 KB typical, 5 MB
                # hard cap) so the ~33% size overhead is fine.
                #
                # imports.40 extension: ALSO accepts a `pending_id` (str)
                # alternative to `channel_id` for the Add-modal flow, where
                # the channel doesn't exist yet at upload time. When
                # pending_id is provided, it's used directly as the basename
                # source (via writeUploadedLogo's name_hint). Two staged adds
                # with the same operator-typed name still get distinct files
                # because pending_id is client-generated unique per modal-open
                # (`add_<ts>_<rand>`). Discarded adds leave their bytes in
                # cache/logos/; imports.35's `_evictOrphanLogos` reaps them
                # on the next syncAll (not referenced in channels.json).
                elif self.path.split('?', 1)[0].lower() == '/channels/logo/upload.json':
                    try:
                        channel_id  = incoming.get('channel_id')
                        pending_id  = incoming.get('pending_id')
                        filename    = incoming.get('filename') or ''
                        content_b64 = incoming.get('content_b64') or ''
                        if not content_b64:
                            self.send_error(400, "content_b64 required"); return
                        if not (channel_id or pending_id):
                            self.send_error(400, "channel_id or pending_id required"); return
                        try:
                            file_bytes = base64.b64decode(content_b64, validate=True)
                        except Exception:
                            self.send_error(400, "content_b64 invalid"); return
                        if pending_id:
                            # imports.40 Add-modal flow: client-generated
                            # pending_id is the basename source. No channel
                            # lookup needed (the channel doesn't exist yet).
                            name_hint = str(pending_id).strip()
                            if not name_hint:
                                self.send_error(400, "pending_id empty"); return
                        else:
                            channels = Channels()
                            target = next((c for c in (channels.getChannels() or [])
                                           if c.get('id') == channel_id), None)
                            del channels
                            if target is None:
                                self.send_error(404, "channel_id not found"); return
                            name_hint = target.get('name', '')
                        from logo_helpers import writeUploadedLogo
                        new_path = writeUploadedLogo(
                            file_bytes,
                            name_hint,
                            filename,
                            log_fn=lambda m: self.log(m, xbmc.LOGINFO),
                        )
                        if not new_path:
                            self.send_error(500, "logo upload write failed (size/ext/permissions)"); return
                        body = ('{"ok":true,"logo":"%s"}' % new_path).encode('utf-8')
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST /channels/logo/upload.json failed: %s' % (e), xbmc.LOGERROR)
                        self.send_error(500, "logo upload failed: %s" % (e))
                # imports fork (madteevee) — Step 6 Phase 2:
                # POST /api/settings/save.json — batch-apply addon settings.
                # Body: {uuid, changes: {setting_id: new_value, ...}}.
                # Dispatches per-type (Bool/Int/String) using the parsed schema as
                # the source of truth for types + constraints. Unknown ids,
                # type-mismatches, and constraint violations are rejected, not
                # raised. Action settings are NOT saveable here (Phase 4 will
                # add /api/settings/action.json for those).
                elif self.path.split('?', 1)[0].lower() == '/api/settings/save.json':
                    try:
                        from settings_schema import get_schema
                        changes = incoming.get('changes') or {}
                        if not isinstance(changes, dict):
                            self.send_error(400, "changes must be {setting_id: value, ...}")
                            return
                        schema  = get_schema(SETTINGS_XML_PATH, STRINGS_PO_PATH)
                        by_id   = {}
                        for cat in schema.get('categories', []):
                            for grp in cat.get('groups', []):
                                for st in grp.get('settings', []):
                                    if st.get('id'): by_id[st['id']] = st
                        applied, rejected = [], []
                        for key, val in changes.items():
                            setting = by_id.get(key)
                            if setting is None:
                                rejected.append({'key': key, 'reason': 'unknown setting id'}); continue
                            stype = setting.get('type') or ''
                            constraints = setting.get('constraints') or {}
                            try:
                                if stype == 'action':
                                    rejected.append({'key': key, 'reason': 'action settings are not saveable; use /api/settings/action.json'}); continue
                                if stype == 'boolean':
                                    if not isinstance(val, bool):
                                        rejected.append({'key': key, 'reason': 'expected boolean'}); continue
                                    SETTINGS.setSettingBool(key, val)
                                elif stype == 'integer':
                                    try: ival = int(val)
                                    except (TypeError, ValueError):
                                        rejected.append({'key': key, 'reason': 'expected integer'}); continue
                                    if 'options' in constraints:
                                        allowed = {opt.get('value') for opt in constraints['options']}
                                        if str(ival) not in allowed:
                                            rejected.append({'key': key, 'reason': 'value not in options %s'%(sorted(allowed))}); continue
                                    if 'minimum' in constraints and ival < constraints['minimum']:
                                        rejected.append({'key': key, 'reason': 'below minimum %s'%(constraints['minimum'])}); continue
                                    if 'maximum' in constraints and ival > constraints['maximum']:
                                        rejected.append({'key': key, 'reason': 'above maximum %s'%(constraints['maximum'])}); continue
                                    SETTINGS.setSettingInt(key, ival)
                                elif stype and stype.startswith('list'):
                                    if not isinstance(val, list):
                                        rejected.append({'key': key, 'reason': 'expected list'}); continue
                                    joined = '|'.join(str(x) for x in val)
                                    SETTINGS.setSetting(key, joined)
                                else:
                                    # string, path, colorbutton — all string-stored
                                    sval = '' if val is None else str(val)
                                    if 'options' in constraints:
                                        allowed = {opt.get('value') for opt in constraints['options']}
                                        if sval not in allowed:
                                            rejected.append({'key': key, 'reason': 'value not in options %s'%(sorted(allowed))}); continue
                                    if constraints.get('allowempty') is False and sval == '':
                                        rejected.append({'key': key, 'reason': 'empty not allowed'}); continue
                                    SETTINGS.setSettingString(key, sval)
                                applied.append(key)
                            except Exception as e:
                                rejected.append({'key': key, 'reason': str(e)})
                        # Invalidate the schema response cache so the next GET
                        # re-reads fresh `current` values for all settings.
                        SCHEMA_RESPONSE_CACHE['t'] = 0
                        SCHEMA_RESPONSE_CACHE['v'] = None
                        body = FileAccess.dumpJSON({'ok': True, 'applied': applied, 'rejected': rejected}).encode('utf-8')
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST api/settings/save.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to save settings: %s"%(e))
                # imports fork (madteevee) — Step 6 Phase 4:
                # POST /api/settings/action.json — fire an action setting's
                # `<data>` builtin on Kodi. Body: {uuid, setting_id}.
                # Server looks up <data> from the parsed schema — client never
                # supplies the RunScript string. Limits the blast radius to
                # whatever settings.xml already declares.
                elif self.path.split('?', 1)[0].lower() == '/api/settings/action.json':
                    try:
                        from settings_schema import get_schema
                        sid = (incoming.get('setting_id') or '').strip()
                        if not sid:
                            self.send_error(400, "setting_id required"); return
                        schema = get_schema(SETTINGS_XML_PATH, STRINGS_PO_PATH)
                        setting = None
                        for cat in schema.get('categories', []):
                            for grp in cat.get('groups', []):
                                for st in grp.get('settings', []):
                                    if st.get('id') == sid:
                                        setting = st; break
                                if setting: break
                            if setting: break
                        if setting is None:
                            self.send_error(404, "unknown setting id: %s"%(sid)); return
                        data = setting.get('data')
                        if not data:
                            self.send_error(400, "setting %s has no <data> payload"%(sid)); return
                        # Trigger on Kodi's UI thread. Returns immediately;
                        # the dialog/script runs async on the TV.
                        xbmc.executebuiltin(data)
                        body = FileAccess.dumpJSON({'ok': True, 'setting_id': sid, 'fired': data}).encode('utf-8')
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST api/settings/action.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to fire action: %s"%(e))
                # imports fork (madteevee) — Step 6 Phase 11:
                # POST /api/channels/rules.json — write the rules dict for one
                # PseudoTV-built channel. Body: {uuid, channel_id, rules: {ruleId:{values:{idx:value}}}, defer_kick}.
                # Validates each rule_id exists in RulesList; preserves other
                # channel fields via field-level merge. Rejects type='import'.
                elif self.path.split('?', 1)[0].lower() == '/api/channels/rules.json':
                    try:
                        from rules_helpers import _normalizeRules
                        cid    = incoming.get('channel_id')
                        rules  = incoming.get('rules') or {}
                        if not cid or not isinstance(rules, dict):
                            self.send_error(400, "channel_id + rules required"); return
                        # imports.40: validation extracted to rules_helpers._normalizeRules
                        # so /channels/add.json can reuse it for new-channel rules
                        # at create-time. Behavior unchanged from inline version.
                        normalized, rejected = _normalizeRules(rules)
                        channels = Channels(writable=True)
                        ch_list = list(channels.getChannels() or [])
                        target = next((c for c in ch_list if c.get('id') == cid), None)
                        if target is None:
                            del channels
                            self.send_error(404, "channel_id not found"); return
                        if target.get('type') == 'import':
                            del channels
                            self.send_error(400, "rules editor is for PseudoTV-built (type=Custom) channels only"); return
                        target['rules']   = normalized
                        target['changed'] = True
                        channels.setChannels(channels=ch_list)
                        del channels
                        if not incoming.get('defer_kick'):
                            PROPERTIES.setPropTimer('chkChanged')
                        body = FileAccess.dumpJSON({'ok': True, 'channel_id': cid, 'applied': sorted(normalized.keys()), 'rejected': rejected}).encode('utf-8')
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST api/channels/rules.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to save rules: %s"%(e))
                # POST /imports/channel/edit.json — update arbitrary fields on
                # one channel (number, enabled, name) + mark them as
                # operator_overrides so syncAll preserves the manual edit.
                # Body: {uuid, channel_id, fields: {key: value, ...}}.
                # ALLOWED_FIELDS gates which keys can be set from the UI.
                elif self.path.split('?', 1)[0].lower() == '/imports/channel/edit.json':
                    try:
                        # 'logo' added so the Imports-tab logo editor (post-consolidation)
                        # can stage per-channel logo overrides. syncAll preserves the
                        # operator_overrides set, so the manual logo survives next sync.
                        # imports.66: 'show_pictures' = the channel's guide-pictures
                        # setting (Auto / Show / Hide), validated below.
                        ALLOWED_FIELDS = {'number', 'enabled', 'name', 'logo', 'show_pictures'}
                        channel_id = incoming.get('channel_id')
                        fields     = incoming.get('fields') or {}
                        if not channel_id or not isinstance(fields, dict):
                            self.send_error(400, "channel_id + fields required")
                        else:
                            # Validate fields
                            for k in fields:
                                if k not in ALLOWED_FIELDS:
                                    self.send_error(400, "field '%s' not editable"%(k))
                                    return
                            if 'number' in fields:
                                try: fields['number'] = int(fields['number'])
                                except (ValueError, TypeError):
                                    self.send_error(400, "number must be int")
                                    return
                                if fields['number'] < 1 or fields['number'] > CHANNEL_LIMIT:
                                    self.send_error(400, "number out of range 1..%d"%(CHANNEL_LIMIT))
                                    return
                            # imports.66: checked before any channel is loaded or
                            # written, so a bad value can't half-apply an edit.
                            # picture_helpers.normalize_mode is the one list of
                            # accepted values (syncAll reads the stored value through
                            # the same module); null and '' mean Auto.
                            if 'show_pictures' in fields:
                                try: fields['show_pictures'] = picture_helpers.normalize_mode(fields['show_pictures'])
                                except ValueError:
                                    self.send_error(400, "show_pictures must be auto, on or off")
                                    return
                            channels = Channels(writable=True)
                            ch_list = list(channels.getChannels() or [])
                            found = False
                            cascaded = 0
                            custom_flagged = 0 # madteevee (imports fork, imports.75): Custom channels flagged for the Builder (kick below)
                            target = None
                            before = {}
                            was_enabled = True
                            for c in ch_list:
                                if c.get('id') == channel_id:
                                    # imports.75: the record before the edit, for the
                                    # Custom-channel flags after the cascade below.
                                    before      = {k: c.get(k) for k in ('number', 'name', 'logo')}
                                    was_enabled = bool(c.get('enabled', True))
                                    overrides = set(c.get('operator_overrides') or [])
                                    for k, v in fields.items():
                                        # imports.66: Auto is "no setting": the field and
                                        # its override entry go, so the record reads as
                                        # Auto (picture_helpers.record_mode) and the
                                        # dashboard's edited marker clears. Show / Hide
                                        # are stored and marked like any manual edit.
                                        if k == 'show_pictures':
                                            if v == 'auto':
                                                c.pop('show_pictures', None)
                                                overrides.discard('show_pictures')
                                            else:
                                                c['show_pictures'] = v
                                                overrides.add('show_pictures')
                                            continue
                                        c[k] = bool(v) if k == 'enabled' else v
                                        overrides.add(k)
                                    c['operator_overrides'] = sorted(overrides)
                                    if 'number' in fields:
                                        c['assigned_number'] = fields['number']
                                    found = True
                                    target = c
                                    break

                            # Compact-on-disable: when enabled→false on an imported
                            # channel, immediately shift higher-numbered channels of
                            # the SAME import DOWN to fill the freed slot. Without
                            # this the gap stays empty until cascadeAllocate runs
                            # AND only new channels naturally fill — sticky preserves
                            # existing channels' numbers (which is correct in general
                            # but unwanted here, per operator request).
                            if found and target and 'enabled' in fields and not fields['enabled']:
                                old_num = target.get('number')
                                import_id = target.get('import_source')
                                if isinstance(old_num, int) and import_id:
                                    # Collect siblings: same import, enabled, not operator-number-pinned, number > old_num
                                    siblings = [c for c in ch_list
                                                if c.get('import_source') == import_id
                                                and c.get('id') != channel_id
                                                and c.get('enabled', True)
                                                and isinstance(c.get('number'), int)
                                                and c['number'] > old_num
                                                and c['number'] < 9000  # exclude bucket
                                                and 'number' not in (c.get('operator_overrides') or [])]
                                    siblings.sort(key=lambda c: c['number'])
                                    # Numbers held by everyone NOT being shifted (so we don't collide with them)
                                    held = {c.get('number') for c in ch_list
                                            if c.get('id') != channel_id
                                            and c.get('id') not in {s['id'] for s in siblings}
                                            and isinstance(c.get('number'), int)}
                                    n = old_num
                                    for sib in siblings:
                                        while n in held:
                                            n += 1
                                        if sib['number'] != n:
                                            sib['number'] = n
                                            sib['assigned_number'] = n
                                            cascaded += 1
                                        held.add(n)
                                        n += 1
                                    # Move the disabled channel into the 9000+ bucket
                                    # immediately (next free slot). Without this, the
                                    # channel keeps its old number AND the sibling we
                                    # just shifted to old_num shares the same number
                                    # until the next cascadeAllocate cycle. The UI
                                    # auto-reload at +600ms is too fast to see the
                                    # eventual bucket assignment, so we do it here.
                                    DISABLED_BUCKET_START = 9000
                                    used_bucket = {c.get('number') for c in ch_list
                                                   if isinstance(c.get('number'), int)
                                                   and c.get('number') >= DISABLED_BUCKET_START
                                                   and c.get('id') != channel_id}
                                    bn = DISABLED_BUCKET_START
                                    while bn in used_bucket:
                                        bn += 1
                                        if bn > CHANNEL_LIMIT:
                                            bn = None; break
                                    if bn is not None:
                                        target['number'] = bn
                                        target['assigned_number'] = bn
                                        cascaded += 1
                            # Re-enable: channel was in the 9000+ bucket while
                            # disabled. On enable, give it back a real number
                            # immediately so the UI doesn't show it stuck in the
                            # bucket until the next cascadeAllocate cycle.
                            elif found and target and 'enabled' in fields and fields['enabled']:
                                old_num   = target.get('number')
                                import_id = target.get('import_source')
                                if isinstance(old_num, int) and old_num >= 9000 and import_id:
                                    # Find the import's start_num; default 1.
                                    imports = list(channels.getImports() or [])
                                    imp_cfg = next((i for i in imports if i.get('id') == import_id), {})
                                    start_num = int(imp_cfg.get('start_num') or 1)
                                    # `held` excludes target so we can re-claim cleanly.
                                    held = {c.get('number') for c in ch_list
                                            if c.get('id') != channel_id
                                            and isinstance(c.get('number'), int)
                                            and c.get('number') < 9000}
                                    n = start_num
                                    while n in held and n < 9000:
                                        n += 1
                                    if n < 9000:
                                        target['number'] = n
                                        target['assigned_number'] = n
                                        cascaded += 1
                            # Cascade-bump on number collision: operator's pin wins.
                            # Iterate OTHER channels in current-number order; bump any
                            # whose number is now claimed to the next free slot. Chains
                            # naturally (B at #3 bumped to #4; C at #4 bumped to #5; etc).
                            if found and 'number' in fields:
                                target_num = fields['number']
                                allocations = {target_num: channel_id}
                                others = [c for c in ch_list if c.get('id') != channel_id]
                                for c in sorted(others, key=lambda x: x.get('number', 0) or 0):
                                    cur = c.get('number')
                                    if not isinstance(cur, int) or cur < 1:
                                        continue
                                    n = cur
                                    while n in allocations:
                                        n += 1
                                        if n > CHANNEL_LIMIT:
                                            n = None; break
                                    if n is None:
                                        continue
                                    allocations[n] = c.get('id')
                                    if n != cur:
                                        c['number'] = n
                                        c['assigned_number'] = n
                                        cascaded += 1
                                        # madteevee (imports fork, imports.75): a bumped enabled
                                        # Custom channel gets metadata_changed, so the Builder puts
                                        # its new number on the TV (bumped imported channels are
                                        # re-rendered by the sync this route kicks).
                                        if not c.get('import_source') and c.get('enabled', True):
                                            c['metadata_changed'] = True
                                            custom_flagged += 1
                            # madteevee (imports fork, imports.75): the dashboard's rows
                            # (number, name, the enabled tick box, drag-to-reorder) save
                            # Custom channels through this route too, but it set no flag and
                            # kicked only the import sync, which renders imported stations
                            # alone: the edit reached the TV only at the next library walk
                            # or Kodi restart (2026-12-02 review, B2). An enabled Custom
                            # record whose number, name or logo changed, or that was switched
                            # back on, gets metadata_changed: the Builder re-renders it, and
                            # a re-enabled channel continues its episodes (the user's
                            # decision). A disable sets no flag (the next playlist load drops
                            # a disabled channel), nor does a Custom record that stays off.
                            if found and not target.get('import_source') and target.get('enabled', True):
                                edited = {k for k in before if k in fields and target.get(k) != before[k]}
                                if edited.intersection(META_ONLY_FIELDS) or not was_enabled:
                                    target['metadata_changed'] = True
                                    custom_flagged += 1
                            if found:
                                channels.setChannels(channels=ch_list)
                            del channels
                            if not found:
                                self.send_error(404, "channel_id not found")
                            else:
                                # `defer_kick=true` (e.g. from imports.html's batch
                                # Save button) skips the chkImports kick so a burst
                                # of edits doesn't trigger overlapping syncAll
                                # cycles that race against subsequent edits in
                                # the same batch. Caller is responsible for
                                # firing ONE kick at end-of-batch via
                                # /imports/refresh.json.
                                # imports.75: the same gate holds the Builder kick for
                                # flagged Custom channels; a dashboard Save's batch end
                                # (/imports/refresh.json) kicks it too.
                                if not incoming.get('defer_kick'):
                                    PROPERTIES.setEXTProperty('chkImports.kick', 'all')
                                    if custom_flagged: PROPERTIES.setPropTimer('chkChanged')
                                body = ('{"ok":true,"cascaded":%d}'%(cascaded)).encode('utf-8')
                                self.send_response(200, "OK")
                                self.send_header("Content-Type", "application/json")
                                self.send_header("Content-Length", str(len(body)))
                                self.end_headers()
                                self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST imports/channel/edit.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to edit channel")
                # POST /imports/channel/toggle.json — flip the `enabled` flag on
                # one channel. Lighter-weight than a full /channels.json POST when
                # the operator just wants to disable a single channel from the
                # imports management page.
                elif self.path.split('?', 1)[0].lower() == '/imports/channel/toggle.json':
                    try:
                        channel_id = incoming.get('channel_id')
                        new_enabled = bool(incoming.get('enabled'))
                        if not channel_id:
                            self.send_error(400, "channel_id required")
                        else:
                            channels = Channels(writable=True)
                            ch_list = list(channels.getChannels() or [])
                            found = False
                            for c in ch_list:
                                if c.get('id') == channel_id:
                                    c['enabled'] = new_enabled
                                    # mark this as an operator override so syncAll preserves it
                                    overrides = set(c.get('operator_overrides') or [])
                                    overrides.add('enabled')
                                    c['operator_overrides'] = sorted(overrides)
                                    found = True
                                    break
                            if found:
                                channels.setChannels(channels=ch_list)
                            del channels
                            if not found:
                                self.send_error(404, "channel_id not found")
                            else:
                                # Trigger a refresh so the M3U is regenerated without/with this channel
                                PROPERTIES.setEXTProperty('chkImports.kick', 'all')
                                body = b'{"ok":true}'
                                self.send_response(200, "OK")
                                self.send_header("Content-Type", "application/json")
                                self.send_header("Content-Length", str(len(body)))
                                self.end_headers()
                                self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST imports/channel/toggle.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to toggle channel")
                # POST /imports/renumber.json — re-allocation for one import.
                #
                # Two modes via the `reset_pins` body field (default: false):
                #
                # - SOFT (default, reset_pins=false): COMPACT. Sorts enabled
                #   non-orphan channels of target_id by their CURRENT number
                #   (preserving operator's hand-pinned relative order), then
                #   re-assigns them sequentially from `start_num`, only skipping
                #   numbers claimed by OTHER imports' pins or PseudoTV-Custom
                #   channels. Fills every gap. Pins stay pinned at the new
                #   compact positions ('number' in operator_overrides preserved).
                #   Disabled channels keep their 9000+ bucket numbers.
                #
                # - HARD (reset_pins=true): wipes 'number' from operator_overrides
                #   on EVERY target channel, then runs Imports.cascadeAllocate
                #   from source_tvg_chno. Drops operator pins entirely.
                #
                # Both modes rewrite pseudotv.m3u inline so IPTV Simple picks up
                # new numbers within its 1-min poll. Safe during playback because
                # we never call xbmcvfs.Stat on the player addon's special://
                # M3U (Step 5 fix #5 wedge cause). XMLTV unchanged — programmes
                # are keyed by channel id, not number.
                elif self.path.split('?', 1)[0].lower() == '/imports/renumber.json':
                    try:
                        target_id  = incoming.get('id') or ''
                        reset_pins = bool(incoming.get('reset_pins'))
                        if not target_id:
                            self.send_error(400, "id required")
                        else:
                            from imports import Imports
                            from m3u     import M3U
                            channels = Channels(writable=True)
                            ch_list = list(channels.getChannels() or [])

                            cleared       = 0  # target channels whose number changed
                            pins_cleared  = 0  # only in hard mode
                            cascaded      = 0  # alias of cleared, kept for response compat

                            if reset_pins:
                                # HARD mode: wipe target's 'number' overrides + assigned_number,
                                # then re-cascade from source_tvg_chno. (Existing behavior.)
                                for c in ch_list:
                                    if c.get('import_source') == target_id and c.get('type') == 'import':
                                        c['assigned_number'] = None
                                        ov = list(c.get('operator_overrides') or [])
                                        if 'number' in ov:
                                            c['operator_overrides'] = [o for o in ov if o != 'number']
                                            pins_cleared += 1
                                try:
                                    imports_cfg = list(channels.getImports() or [])
                                    parsed_imports = []
                                    for imp in imports_cfg:
                                        iid = imp.get('id')
                                        if not iid:
                                            continue
                                        src_like = [c for c in ch_list
                                                    if c.get('import_source') == iid
                                                    and c.get('type') == 'import'
                                                    and not c.get('is_orphan')]
                                        parsed_imports.append((imp, src_like))
                                    allocator = Imports(channels=channels, m3u=None, xmltv=None,
                                                        service=self.service)
                                    allocations = allocator.cascadeAllocate(parsed_imports, ch_list)
                                    for c in ch_list:
                                        cid = c.get('id')
                                        if not cid or cid not in allocations:
                                            continue
                                        n = allocations.get(cid)
                                        if n is None:
                                            c['unallocated'] = True
                                            continue
                                        c['assigned_number'] = n
                                        if 'number' not in (c.get('operator_overrides') or []):
                                            if c.get('number') != n:
                                                c['number'] = n
                                                cleared += 1
                                except Exception as e:
                                    self.log('renumber HARD, cascade failed: %s'%(e), xbmc.LOGWARNING)
                                cascaded = cleared
                            else:
                                # SOFT mode: COMPACT.
                                # Collect target channels that should live in the live range
                                # (enabled, non-orphan). Sort by current number — that's
                                # operator's intended order, whether the numbers came from
                                # source tvg-chno or hand pins. Channels in the 9000+ bucket
                                # or orphans are left untouched.
                                DISABLED_BUCKET_START = 9000
                                target_live = []
                                for c in ch_list:
                                    if (c.get('import_source') == target_id
                                        and c.get('type') == 'import'
                                        and c.get('enabled', True)
                                        and not c.get('is_orphan')):
                                        n = c.get('number')
                                        if isinstance(n, int) and 1 <= n < DISABLED_BUCKET_START:
                                            target_live.append(c)
                                target_live.sort(key=lambda c: c.get('number') if isinstance(c.get('number'), int) else 999999)

                                # Slots claimed by anything that's NOT in this import — we
                                # respect those as hard skips:
                                #   - PseudoTV-Custom channels (always sacred).
                                #   - Other imports' channels with 'number' in operator_overrides
                                #     (cross-import operator pins).
                                #   - Other imports' channels at any live number that's NOT
                                #     in their import's cascade range — we just treat every
                                #     live-range number from OTHER imports as claimed, to
                                #     avoid clobbering them. (Conservative: better not to
                                #     bump a sibling import's channels around just because
                                #     we're compacting this one.)
                                blocked_nums = set()
                                for c in ch_list:
                                    if c.get('import_source') == target_id and c.get('type') == 'import':
                                        continue
                                    n = c.get('number')
                                    if isinstance(n, int) and 1 <= n < DISABLED_BUCKET_START:
                                        blocked_nums.add(n)

                                # Find target import's start_num. Default 1.
                                imp_cfg = next((i for i in (channels.getImports() or [])
                                                if i.get('id') == target_id), {})
                                start_num = int(imp_cfg.get('start_num') or 1)

                                # Walk target channels in current order, assign sequential.
                                next_n = max(1, start_num)
                                for c in target_live:
                                    while next_n in blocked_nums:
                                        next_n += 1
                                        if next_n >= DISABLED_BUCKET_START:
                                            break
                                    if next_n >= DISABLED_BUCKET_START:
                                        # Ran out of room; rest become unallocated.
                                        c['unallocated'] = True
                                        continue
                                    if c.get('number') != next_n:
                                        c['number'] = next_n
                                        cleared += 1
                                    c['assigned_number'] = next_n
                                    # Pin at new compact position — operator's edits
                                    # against this number stick across syncs.
                                    ov = set(c.get('operator_overrides') or [])
                                    ov.add('number')
                                    c['operator_overrides'] = sorted(ov)
                                    next_n += 1
                                cascaded = cleared

                            # Persist channels.json with the new allocation.
                            channels.setChannels(channels=ch_list)
                            del channels

                            # Rewrite pseudotv.m3u from CACHED data + the freshly-numbered
                            # channels. No source fetch — we just re-render with new
                            # tvg-chno values. XMLTV is unchanged (it's channel-id-keyed,
                            # not number-keyed) so programmes stay matched.
                            m3u_written = False
                            try:
                                m3u = M3U(writable=False)
                                # Build id→number map from the channels we just wrote.
                                # Re-read via Channels() to avoid stale-snapshot issues
                                # between threads.
                                from channels import Channels as _Channels
                                cnow = list((_Channels().getChannels() or []))
                                num_by_id = {c.get('id'): c.get('number')
                                             for c in cnow
                                             if isinstance(c.get('number'), int)}
                                stations = list(m3u.M3UDATA.get('stations') or [])
                                recordings = list(m3u.M3UDATA.get('recordings') or [])
                                touched = 0
                                for s in stations + recordings:
                                    sid = s.get('id')
                                    if sid in num_by_id and isinstance(num_by_id[sid], int):
                                        if s.get('number') != num_by_id[sid]:
                                            s['number'] = num_by_id[sid]
                                            touched += 1
                                if getattr(m3u, 'loadFailed', False):
                                    # madteevee (imports fork, imports.75): a playlist
                                    # that could not be read is kept as it is (its copy
                                    # holds no station); the next sync renders the new
                                    # numbers once it reads again.
                                    self.log('renumber, %s not rewritten: it could not be read; kept as it is'
                                             % (M3UFLEPATH,), xbmc.LOGERROR)
                                elif touched:
                                    # imports.13 / C#10 Follow-up A: renderers moved
                                    # to module-level resources/lib/renderers.py (was
                                    # self.service.tasks._renderM3U / _writeAtomic).
                                    # Add None-check on render_m3u to skip wiping disk
                                    # on the unlikely empty-M3UDATA path.
                                    from renderers import render_m3u, write_atomic
                                    rendered = render_m3u(m3u.M3UDATA)
                                    if rendered is not None:
                                        # imports.42: pass channel_count for
                                        # write_atomic's circuit-breaker + LOGINFO.
                                        # imports.75: the real result (the reply's
                                        # m3u_written and the pop-up tell the truth).
                                        station_count = (len(m3u.M3UDATA.get('stations')   or [])
                                                       + len(m3u.M3UDATA.get('recordings') or []))
                                        m3u_written = bool(write_atomic(M3UFLEPATH, rendered, channel_count=station_count))
                                        if m3u_written:
                                            self.log('renumber, rewrote pseudotv.m3u with %d updated numbers'%(touched))
                                    else:
                                        self.log('renumber, skipped M3U rewrite — empty M3UDATA', xbmc.LOGWARNING)
                                del m3u
                            except Exception as e:
                                self.log('renumber, M3U rewrite failed (will fall back to next chkImports cycle): %s'%(e), xbmc.LOGWARNING)

                            # Final kick: if cascade or M3U write was partial, the next
                            # chkImports cycle will pick up the channels.json state and
                            # finish the job. Otherwise this is a no-op until the natural
                            # 5-min cycle, but no harm done.
                            PROPERTIES.setEXTProperty('chkImports.kick', target_id)

                            DIALOG.notificationDialog(
                                'Renumber%s: cleared %d, cascaded %d%s in [%s]%s' % (
                                    ' (HARD)' if reset_pins else '',
                                    cleared, cascaded,
                                    (', %d pins wiped' % pins_cleared) if reset_pins else '',
                                    target_id,
                                    '' if m3u_written else ' (M3U regen pending)',
                                )
                            )
                            body = ('{"ok":true,"cleared":%d,"cascaded":%d,"pins_cleared":%d,"m3u_written":%s}' % (
                                cleared, cascaded, pins_cleared, 'true' if m3u_written else 'false',
                            )).encode('utf-8')
                            self.send_response(200, "OK")
                            self.send_header("Content-Type", "application/json")
                            self.send_header("Content-Length", str(len(body)))
                            self.end_headers()
                            self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST imports/renumber.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to renumber")
                # POST /imports/orphans/remove.json — drop orphan channels (channels
                # in channels.json that are no longer in the source M3U) for one
                # import. Adds their ids to the import's `tombstones` list so they
                # don't get re-created on the next sync, and removes the records
                # from channels.json. Kicks chkImports to regen M3U/XML.
                #
                # imports.69: one commit on the file as it is now
                # (Channels.removeOrphans), instead of setImports plus a raw _save
                # from copies read at request start (a sync committing in between
                # lost one or the other). The kick is a render kick, and only when
                # something was removed: the stations only need the playlist and
                # guide files rewritten (cleanSelf drops ids that left
                # channels.json), not a forced download.
                elif self.path.split('?', 1)[0].lower() == '/imports/orphans/remove.json':
                    try:
                        target_id = incoming.get('id') or ''
                        if not target_id:
                            self.send_error(400, "id required")
                        else:
                            result  = Channels(writable=True).removeOrphans(target_id)
                            status  = result.get('status')
                            removed = result.get('removed') or 0
                            # The commit's outcome first: 'found' is False also when
                            # the merge never ran (busy, unreadable).
                            if   status == COMMIT_BUSY:       self.send_error(503, "Busy saving channels; try again")
                            elif status == COMMIT_UNREADABLE: self.send_error(500, "channels.json can't be read; nothing was saved")
                            elif status not in (COMMIT_WRITTEN, COMMIT_NOTHING): self.send_error(500, "Failed to remove orphans")
                            elif not result.get('found'):    self.send_error(404, "import id not found")
                            else:
                                # Follow-ups in their own try: a written removal
                                # never turns into a 500.
                                if removed:
                                    try:
                                        set_kick(PROPERTIES, RENDER_ONLY_KICK)
                                    except Exception as e:
                                        self.log('do_POST imports/orphans/remove.json, removed but the follow-up failed: %s'%(e), xbmc.LOGERROR)
                                try:
                                    DIALOG.notificationDialog(
                                        'Orphans removed: %d in [%s]' % (removed, target_id)
                                    )
                                except Exception as e:
                                    self.log('do_POST imports/orphans/remove.json, removed but the follow-up failed: %s'%(e), xbmc.LOGERROR)
                                body = ('{"ok":true,"removed":%d}' % removed).encode('utf-8')
                                self.send_response(200, "OK")
                                self.send_header("Content-Type", "application/json")
                                self.send_header("Content-Length", str(len(body)))
                                self.end_headers()
                                self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST imports/orphans/remove.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to remove orphans")
                # POST /channels/rebuild.json — flip `changed:True` on
                # PseudoTV-Custom channels so Builder picks them up
                # immediately. Two modes via the body:
                #
                # - Single channel: `{uuid, channel_id: "<id>"}` → flips
                #   only that channel. Rejected if id is an import.
                # - All Custom: `{uuid, all: true}` → flips every Custom
                #   channel (type != 'import'). Useful when programmes
                #   were lost across the board (e.g. earlier cleanSelf-strip
                #   bug wiped all Custom EPG).
                #
                # Either mode kicks `chkChanged` after the write so Builder
                # picks them up within ~3s. Imports' EPG isn't touched —
                # it comes from Imports.syncAll, not Builder.
                elif self.path.split('?', 1)[0].lower() == '/channels/rebuild.json':
                    try:
                        target_id  = incoming.get('channel_id') or ''
                        rebuild_all = bool(incoming.get('all'))
                        if not target_id and not rebuild_all:
                            self.send_error(400, "channel_id or all=true required")
                        else:
                            channels = Channels(writable=True)
                            ch_list = list(channels.getChannels() or [])
                            flipped = 0
                            if rebuild_all:
                                for c in ch_list:
                                    if c.get('type') != 'import':
                                        c['changed'] = True
                                        flipped += 1
                                if flipped == 0:
                                    del channels
                                    self.send_error(404, "no Custom channels found to rebuild")
                                    return
                            else:
                                found = False
                                for c in ch_list:
                                    if c.get('id') == target_id:
                                        if c.get('type') == 'import':
                                            self.send_error(400, "rebuild is for Custom channels only; this id is an import")
                                            del channels
                                            return
                                        c['changed'] = True
                                        found = True
                                        flipped = 1
                                        break
                                if not found:
                                    self.send_error(404, "channel_id not found")
                                    del channels
                                    return
                            # Direct channelDATA mutation + _save (same pattern
                            # as cleanup_stranded) to bypass setChannels'
                            # defensive merge which would re-read disk-only
                            # state and could miss the `changed` flag if disk
                            # already wrote False during the read.
                            channels.channelDATA['channels'] = channels.sortChannels(ch_list)
                            saved = channels._save()
                            del channels
                            if not saved:
                                # imports.69: _save refuses (nothing written) when
                                # channels.json can't be read, when this copy never
                                # loaded it, or while the save lock stays busy, and
                                # a write can fail; the reply said "queued" anyway.
                                # No Builder kick, no TV notice for a rebuild that
                                # wasn't saved.
                                self.send_error(500, "Channels not saved; try again")
                                return
                            # Kick Builder via the same prop-timer mechanism
                            # /channels/add.json uses. chkChanged scans for
                            # `changed=True` and queues Builder per channel.
                            PROPERTIES.setPropTimer('chkChanged')
                            DIALOG.notificationDialog(
                                'Rebuild queued for %d channel%s — Builder running' % (
                                    flipped, '' if flipped == 1 else 's',
                                )
                            )
                            body = ('{"ok":true,"flipped":%d}' % flipped).encode('utf-8')
                            self.send_response(200, "OK")
                            self.send_header("Content-Type", "application/json")
                            self.send_header("Content-Length", str(len(body)))
                            self.end_headers()
                            self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST channels/rebuild.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to queue rebuild")
                # POST /imports/cleanup_stranded.json — purge channels whose
                # `import_source` no longer matches any registered import. Happens
                # when an import is deleted from the UI but its channel records
                # stay in channels.json (they keep claiming numbers, confuse
                # renumber's blocked-slot calc, and pollute pseudotv.m3u/xml).
                # Also removes their EPG cache file if present. PseudoTV-Custom
                # (type != 'import') channels are NEVER touched — they have no
                # import_source. type='import' with a NULL import_source is
                # treated as stranded.
                elif self.path.split('?', 1)[0].lower() == '/imports/cleanup_stranded.json':
                    try:
                        channels = Channels(writable=True)
                        ch_list  = list(channels.getChannels() or [])
                        imports  = list(channels.getImports() or [])
                        active_ids = {i.get('id') for i in imports if i.get('id')}
                        stranded_ids = set()
                        kept = []
                        for c in ch_list:
                            if c.get('type') == 'import':
                                src = c.get('import_source')
                                if not src or src not in active_ids:
                                    stranded_ids.add(src or '<none>')
                                    continue
                            kept.append(c)
                        removed = len(ch_list) - len(kept)
                        if removed:
                            # IMPORTANT: bypass setChannels' defensive merge.
                            # That merge (channels.py:169-187) was added to protect
                            # against the Channel Manager UI accidentally wiping
                            # imports — it re-adds any disk-only `type='import'`
                            # records that aren't in the passed list. For an
                            # explicit cleanup, that's exactly what we DON'T want:
                            # the merge would re-add the stranded records we're
                            # trying to delete. Mutate channelDATA directly and
                            # call _save() to skip the merge entirely (imports.69:
                            # _save takes the import list from the file; step 3
                            # turns this into explicit deletes).
                            channels.channelDATA['channels'] = channels.sortChannels(kept)
                            if not channels._save():
                                # imports.69: the save was refused or failed
                                # (_save returns False; nothing written). Report it
                                # instead of "removed": no kick, no TV notice, and
                                # the guide caches stay with the records they serve.
                                del channels
                                self.send_error(500, "Channels not saved; try again")
                                return
                            # Clean up per-stranded-import EPG cache files.
                            # imports.69: Channels._sweepGuideCaches removes them
                            # anyway at the next import-list commit (a Save or a
                            # sync's commit); this loop only makes it immediate.
                            for src in stranded_ids:
                                if src == '<none>': continue
                                cache_file = os.path.join(CACHE_LOC, 'epg_%s.xml' % src)
                                real = FileAccess.translatePath(cache_file)
                                try:
                                    if os.path.exists(real):
                                        os.unlink(real)
                                        self.log('cleanup_stranded: removed orphan EPG cache %s'%(real))
                                except Exception as e:
                                    self.log('cleanup_stranded: failed to unlink %s: %s'%(real, e), xbmc.LOGWARNING)
                        del channels
                        # Kick a sync so M3U/XML get rewritten without the stranded
                        # entries (M3U.cleanSelf already drops them in memory but
                        # only the next syncAll force-flushes the right state).
                        PROPERTIES.setEXTProperty('chkImports.kick', 'all')
                        DIALOG.notificationDialog(
                            'Cleanup: removed %d channels from %d stranded import source%s' % (
                                removed, len(stranded_ids), '' if len(stranded_ids) == 1 else 's',
                            )
                        )
                        # Manual JSON for stranded_sources list (avoid pulling
                        # stdlib json in this hot path; server.py uses FileAccess
                        # elsewhere for JSON I/O).
                        stranded_json = '[' + ','.join(
                            '"%s"' % s.replace('\\', '\\\\').replace('"', '\\"')
                            for s in sorted(stranded_ids)
                        ) + ']'
                        body = ('{"ok":true,"removed":%d,"stranded_sources":%s}' % (
                            removed, stranded_json,
                        )).encode('utf-8')
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST imports/cleanup_stranded.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to cleanup stranded channels")
                # POST /imports/refresh.json — trigger immediate sync (one or all)
                elif self.path.split('?', 1)[0].lower() == '/imports/refresh.json':
                    try:
                        target_id = incoming.get('id') or ''
                        # Set the property the chkImports daemon thread polls
                        # (tasks.py:_loop checks every KICK_POLL_SECS for this).
                        # imports.69: merged with the pending kick (set_kick, under
                        # the poll loop's KICK_LOCK) instead of overwriting it: a
                        # row's Refresh no longer cancels a pending 'all', and two
                        # rows refreshed while a kick waits both sync ('all').
                        set_kick(PROPERTIES, target_id or 'all')
                        # madteevee (imports fork, imports.81): the ↻ Refresh button sends export: true
                        # (a Save's request doesn't): Tasks._requestExportsNow then asks the import's
                        # playlist add-on (Movistar+) for a new guide file when theirs is an hour old.
                        if incoming.get('export') is True:
                            set_kick(PROPERTIES, target_id or 'all', key=EXPORT_REQUEST_PROP)
                        # madteevee (imports fork, imports.75): this is also the end of a
                        # dashboard Save (manager.html's globalSave sends every row edit
                        # with defer_kick and ends with this request), so it starts the
                        # Builder for the Custom channels those rows flagged. Kicking at
                        # each edit instead could start a build mid-batch whose save
                        # undoes a later edit of the same Save. With nothing flagged,
                        # chkChanged queues nothing.
                        PROPERTIES.setPropTimer('chkChanged')
                        DIALOG.notificationDialog('Refresh queued: %s'%(target_id or 'all imports'))
                        body = b'{"ok":true}'
                        self.send_response(200, "OK")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except Exception as e:
                        self.log('do_POST imports/refresh.json failed: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to queue refresh")
                #filelist w/resume - paused channel rule
                elif self.path.lower().startswith('/filelist') and incoming.get('payload'):
                    _fname = _safe_filename(self.path, '/filelist/')
                    if _fname is None:
                        self.log('do_POST /filelist/ rejected: bad filename in %s'%(self.path), xbmc.LOGWARNING)
                        self.send_error(400, "Bad filename")
                    else:
                        if FileAccess.setJSON(os.path.join(RESUME_LOC, _fname), incoming.get('payload')):
                            DIALOG.notificationDialog(LANGUAGE(30085)%(LANGUAGE(30060),incoming.get('name',ADDON_NAME)))
                        self.send_response(200, "OK")
                elif self.path.startswith(('/manager','/wizard')) and self.path.lower().endswith('form.html'):
                    try:
                        # Prefer a hypothetical SETTINGS.setPayload if it exists
                        if hasattr(SETTINGS, 'setPayload'):
                            SETTINGS.setPayload(incoming.get('payload'))
                        else:
                            # Fallback: write to resume location as remote_payload.json
                            FileAccess.setJSON(os.path.join(RESUME_LOC, 'remote_payload.json'), incoming.get('payload'))
                        DIALOG.notificationDialog(LANGUAGE(30085)%(LANGUAGE(30108),incoming.get('name',ADDON_NAME)))
                        self.send_response(200, "OK")
                    except Exception as e:
                        self.log('do_POST, failed to save remote payload: %s'%(e), xbmc.LOGERROR)
                        self.send_error(500, "Failed to save payload")
                else: self.send_error(404, "Path Not found")
            # _requireAuth already sent 401 + WWW-Authenticate on failure; no else needed
        else: return self.do_GET()
                    
    
    def do_GET(self):
        self.log('do_GET, incoming path = %s' % (self.path))
        def __sendChunk(path, chunk, compress=False):
            if compress:
                chunk = gzip.compress(chunk, compresslevel=5)
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", len(chunk))
            
            # Determine Content-Type - force content types to support IPTV-Simple, else guess.
            if   path.endswith('.json'): content_type = "application/json"
            elif path.endswith('.m3u'):  content_type = "application/vnd.apple.mpegurl"
            elif path.endswith('.xml'):  content_type = "text/plain"
            elif path.endswith('.html'): content_type = "text/html"
            else:                        content_type = mimetypes.guess_type(path[1:])[0]
            if content_type is None:     content_type = "application/octet-stream"
            self.send_header("Content-type", content_type)
            self.end_headers() # Finalize headers before sending body
            self.log('do_GET, __sendChunk [%s], path = %s, compress = %s'%(content_type, path, compress))
            self.wfile.write(chunk)

        def __sendFile(path, compress=False):
            with FileAccess.stream(path) as fle:
                __sendChunk(path, fle.readBytes(), compress)
            
        try:
            accept_encoding = self.headers.get("Accept-Encoding", "")
            use_compression = "gzip" in accept_encoding
            # madteevee (imports fork): auth gate. Public data-product paths
            # (M3U/XMLTV/genres/favicon) skip auth so pvr.iptvsimple on peer
            # Kodi boxes keeps reaching them. Everything else (dashboard HTML
            # + admin JSON APIs + /images/ + /logos/ + /api/ + /filelist/)
            # requires loopback or HTTP Basic Auth against Kodi's webserver
            # credentials. Must run BEFORE any send_response — 401 on a
            # response stream that already started 200 produces a malformed
            # reply (same constraint as the redirect-before-200 bug).
            _auth_path = self.path.split('?', 1)[0].lower()
            _PUBLIC_GET_PATHS = ('/favicon.ico', f'/{M3UFLE.lower()}',
                                 f'/{GENREFLE.lower()}', f'/{XMLTVFLE.lower()}')
            # imports.56: cached channel logos are public too. The playlist
            # links them as http://<lan-host>:<port>/images/<file>, and Kodi
            # fetches its channel icons via that LAN address (not loopback),
            # so behind the login every cached logo came back 401 — for the
            # local Kodi as much as for peers. Only a bare image file name
            # sitting directly inside LOGO_LOC qualifies (see
            # logo_links.public_logo_name); every other /images/ form
            # (nested or absolute paths, '..', special://, file://) still
            # needs the login. A missing logo is a 404, not a 200 + empty body.
            _logo_name = public_logo_name(self.path)
            if _logo_name is not None:
                _logo_root = os.path.realpath(FileAccess.translatePath(LOGO_LOC))
                _logo_file = os.path.realpath(os.path.join(_logo_root, _logo_name))
                if os.path.dirname(_logo_file) == _logo_root and os.path.isfile(_logo_file):
                    self.send_response(200)
                    return __sendFile(_logo_file, False)
                return self.send_error(404, "Not Found")
            if _auth_path not in _PUBLIC_GET_PATHS and not self._requireAuth():
                return
            if self.path.startswith('/logos/'): # 302 Temporary Redirect
                self.send_response(302)
                self.send_header('Location', f'http://{PROPERTIES.getRemoteHost()}/images/{Globals._quoteString(self.resources.getCache(Globals._unquoteString(self.path.split("/logos/")[1])))}')
                self.log(f'do_GET, redirecting to http://{PROPERTIES.getRemoteHost()}/images/{Globals._quoteString(image)}')
                self.end_headers()
            # Consolidation (madteevee): channels.html + imports.html folded into
            # manager.html. Old URLs 302 to the appropriate tab fragment. Must
            # happen here (before the implicit send_response(200) below) — sending
            # a 302 AFTER a 200 has been written produces a malformed response.
            elif self.path.split('?', 1)[0].lower() in ('/imports.html', '/channels.html'):
                bare = self.path.split('?', 1)[0].lower()
                tab  = 'tab-imports' if bare == '/imports.html' else 'tab-channels'
                self.send_response(302, "Found")
                self.send_header("Location", "/manager.html#" + tab)
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif self.path.startswith('/images/'):
                # madteevee (imports fork): /images/ moved out of the generic
                # else-200 block so the path validator can short-circuit with
                # 400/403 without conflicting with an already-sent 200.
                # Behavior: filesystem reads are confined to a small set of
                # known roots (LOGO_LOC = user logos, CACHE_LOC = cached
                # downloaded logos, MEDIA_LOC = addon's bundled banner / icons).
                # Both relative and absolute paths are validated — anything
                # outside the allowed roots is a 403. Kodi VFS schemes
                # (special://, image://, http(s)://) bypass filesystem
                # validation; Kodi resolves them via xbmcvfs.
                img_path = Globals._unquoteString(self.path.split('/images/')[1])
                if '\x00' in img_path:
                    return self.send_error(400, "Bad Request")
                if '://' in img_path:
                    self.send_response(200)
                    __sendFile(img_path, False)
                else:
                    # imports.45: translatePath each root before abspath.
                    # LOGO_LOC, CACHE_LOC, and MEDIA_LOC are stored as
                    # `special://...` URIs at module-load time (variables.py
                    # and constants.py join `getAddonInfo('profile')` /
                    # `ADDON_PATH` with subdir names — both Kodi-VFS URIs).
                    # os.path.abspath on a special:// string produces
                    # `<cwd>/special:/...` because Linux/macOS treat the
                    # colon as a regular char; that path doesn't exist on
                    # disk, the candidate join lands in a nowhere-tree,
                    # FileAccess.stream returns empty bytes silently, and
                    # the caller sees 200 OK + 0 content. Dormant before
                    # imports.44 because the only callers of /images/ used
                    # the `img_path.startswith('/')` absolute-path branch
                    # which sidesteps _allowed_roots[0]. imports.44's new
                    # cross-host logo URLs are basenames (e.g. /images/
                    # 13TV%40movistarplus.png) and route through the
                    # relative-path branch, which exposed this bug.
                    _allowed_roots = [os.path.abspath(FileAccess.translatePath(LOGO_LOC)),
                                      os.path.abspath(FileAccess.translatePath(CACHE_LOC)),
                                      os.path.abspath(FileAccess.translatePath(MEDIA_LOC))]
                    if img_path.startswith('/'):
                        candidate = os.path.abspath(img_path)
                    else:
                        candidate = os.path.abspath(os.path.join(_allowed_roots[0], img_path))
                    if not any(candidate == root or candidate.startswith(root + os.sep) for root in _allowed_roots):
                        self.log('do_GET, /images/ path escape rejected: %s -> %s'%(img_path, candidate), xbmc.LOGWARNING)
                        return self.send_error(403, "Forbidden")
                    self.send_response(200)
                    __sendFile(candidate, False)
            else: # 200 OK
                self.send_response(200)
                if   self.path.lower() == '/favicon.ico':           __sendFile(os.path.join(MEDIA_LOC,'logo.ico'), use_compression)
                elif self.path.lower() == f'/{M3UFLE.lower()}':     __sendFile(M3UFLEPATH, use_compression)
                elif self.path.lower() == f'/{GENREFLE.lower()}':   __sendFile(GENREFLEPATH, use_compression)
                elif self.path.lower() == f'/{XMLTVFLE.lower()}':   __sendFile(XMLTVFLEPATH, use_compression)
                else:
                    # imports fork (madteevee): strip query string before extension checks.
                    # Otherwise `/imports.json?_=12345` (browser cache-buster) fails the
                    # outer `.endswith('.json')` gate and 404s.
                    bare_path = self.path.split('?', 1)[0]
                    use_compression = False if bare_path.endswith('.html') else use_compression
                    if bare_path.lower().endswith('.json'):
                        if   self.path.lower() == f'/api/{BONJOURFLE.lower()}': __sendChunk(self.path, FileAccess.dumpJSON(SETTINGS.getBonjour(),idnt=4).encode(encoding=DEFAULT_ENCODING), use_compression)
                        elif self.path.lower() == f'/api/{DBLOGSFLE.lower()}':  __sendChunk(self.path, FileAccess.dumpJSON(SETTINGS.cache.get('log.%s'%(ADDON_ID),checksum=ADDON_VERSION),idnt=4).encode(encoding=DEFAULT_ENCODING), use_compression)
                        # imports fork (madteevee): GET /imports.json — current imports list as JSON.
                        # Includes a slim per-channel list (id, number, name, enabled, type,
                        # import_source, is_orphan) so the UI can render imported AND
                        # PseudoTV-built channels in the same view, each with a disable
                        # toggle + number editor.
                        elif bare_path.lower() == '/imports.json':
                            channels = Channels(writable=False)
                            ch_list = channels.getChannels() or []
                            # imports.66: the placeholder-picture check results
                            # (written only by syncAll), read once per request.
                            # loadPictureVerdicts hands back only well-formed entries,
                            # and {} for a missing or damaged file. The 200 has already
                            # been started here, so a failure is logged and every
                            # channel shows as not checked yet instead.
                            try:
                                from imports import loadPictureVerdicts
                                verdicts = loadPictureVerdicts()
                            except Exception as _e:
                                self.log('do_GET /imports.json: picture check results read failed: %s' % (_e), xbmc.LOGWARNING)  # noqa: F405 — xbmc comes from globals' star import, as everywhere in this file
                                verdicts = {}
                            slim_channels = []
                            for c in ch_list:
                                # logo + group + path + catchup + radio + favorite
                                # added so the consolidated dashboard's modals
                                # (Custom-edit + imports-logo) can pre-fill from disk.
                                slim_channels.append({
                                    'id'              : c.get('id'),
                                    'name'            : c.get('name'),
                                    'number'          : c.get('number'),
                                    'enabled'         : c.get('enabled', True),
                                    'is_orphan'       : c.get('is_orphan', False),
                                    'type'            : c.get('type', ''),
                                    'import_source'   : c.get('import_source'),
                                    'operator_overrides': c.get('operator_overrides') or [],
                                    'logo'            : c.get('logo'),
                                    'group'           : c.get('group'),
                                    'path'            : c.get('path'),
                                    'catchup'         : c.get('catchup'),
                                    'radio'           : c.get('radio'),
                                    'favorite'        : c.get('favorite'),
                                    # imports.66: the guide-pictures setting ('auto' /
                                    # 'on' / 'off') and the channel's last check result
                                    # (None = not checked yet).
                                    'show_pictures'   : picture_helpers.record_mode(c),
                                    'pictures_check'  : verdicts.get(c.get('id')),
                                })
                            # imports.28: enrich each import with derived
                            # retry-state fields so manager.html's statusBadge
                            # can render "failed Nx · next retry in Xm" or
                            # "abandoned" without re-deriving the curve on the
                            # client. Computation matches imports.py:syncAll
                            # exactly so the dashboard view and the daemon's
                            # gate decision stay in lock-step. Storage stays
                            # unchanged — these fields are server-derived per
                            # request from (last_status, fail_count,
                            # failed_since, last_sync_at, refresh_interval_min)
                            # + the two new Imports_Failure_* settings.
                            try:
                                from imports import computeRetryDelay, RETRY_CURVE_BY_CODE
                                try:    curve = RETRY_CURVE_BY_CODE.get(int(SETTINGS.getSettingInt('Imports_Failure_Retry_Curve')), 'aggressive')  # imports.56: no `or 1` (Disabled is 0)
                                except Exception: curve = 'aggressive'
                                try:    abandon_hours = int(SETTINGS.getSettingInt('Imports_Failure_Abandon_Hours') or 0)
                                except Exception: abandon_hours = 0
                                now_epoch = int(time.time())
                                imports_list = list(channels.getImports() or [])
                                for imp in imports_list:
                                    last_status = imp.get('last_status')
                                    try:    fail_count = int(imp.get('fail_count') or 0)
                                    except (TypeError, ValueError): fail_count = 0
                                    try:    failed_since = int(imp.get('failed_since') or 0) or None
                                    except (TypeError, ValueError): failed_since = None
                                    # Derived abandoned status (NOT stored).
                                    # imports.69: sent as display_status; last_status
                                    # keeps the stored 'failed', so nothing in the reply
                                    # looks like a stored status (an older page posted
                                    # the reply back and 'abandoned' was stored).
                                    if (abandon_hours > 0
                                        and failed_since
                                        and last_status == 'failed'
                                        and (now_epoch - failed_since) >= abandon_hours * 3600):
                                        imp['display_status'] = 'abandoned'
                                    # Derived next_retry_at (only when failing
                                    # and not abandoned — abandoned means no
                                    # auto-retry, dashboard shows "hit Refresh").
                                    # Reply-only: a Save never stores it (imports.69).
                                    if last_status == 'failed' and fail_count > 0 and imp.get('display_status') != 'abandoned':
                                        try:    rim_sec = int(imp.get('refresh_interval_min') or 0) * 60
                                        except (TypeError, ValueError): rim_sec = 0
                                        try:    last_sec = int(imp.get('last_sync_at') or 0)
                                        except (TypeError, ValueError): last_sec = 0
                                        if rim_sec > 0 and last_sec > 0:
                                            delay = computeRetryDelay(curve, fail_count, rim_sec)
                                            imp['next_retry_at'] = last_sec + delay
                            except Exception as _e:
                                self.log('do_GET /imports.json: retry-state enrichment failed: %s' % (_e), xbmc.LOGWARNING)
                                imports_list = channels.getImports() or []
                            # madteevee (imports fork, imports.69): an import added
                            # but not synced yet holds only the form's boxes. A tab
                            # opened before imports.69 posts its GET copies back on
                            # every Save, and its copy of such an import would look
                            # like the form it builds (only form keys), so a
                            # no-change Save could apply it as an Edit (undoing a
                            # change made elsewhere) or re-add it after a Delete
                            # elsewhere. display_status (reply-only, never stored)
                            # makes it a copy that is checked against the file
                            # (importcfg_helpers._apply_list). After the fallback
                            # above too; this copy is this request's own.
                            for imp in imports_list:
                                if importcfg_helpers.form_only(imp):
                                    imp['display_status'] = importcfg_helpers.DISPLAY_NEVER_SYNCED
                            payload = {
                                'uuid'     : SETTINGS.getMYUUID(),
                                'imports'  : imports_list,
                                'channels' : slim_channels,
                            }
                            del channels
                            __sendChunk(self.path, FileAccess.dumpJSON(payload, idnt=4).encode(encoding=DEFAULT_ENCODING), use_compression)
                        # imports fork (madteevee) — Step 6 Phase 1: GET /api/settings/schema.json
                        # settings.xml + strings.po parsed into a JSON tree, enriched with
                        # current values + pre-resolved InfoBool conditions. Consumed by the
                        # Settings tab on manager.html.
                        elif bare_path.lower() == '/api/settings/schema.json':
                            # 5s mem-cache keyed by (xml_mtime, po_mtime). Cold cost
                            # ~1.1s; warm cost ~30ms (just JSON serialize). Invalidated
                            # by /api/settings/save.json on writes.
                            try:    _smt = os.path.getmtime(SETTINGS_XML_PATH)
                            except OSError: _smt = 0
                            try:    _pmt = os.path.getmtime(STRINGS_PO_PATH)
                            except OSError: _pmt = 0
                            _key  = (_smt, _pmt)
                            _now  = time.time()
                            if (SCHEMA_RESPONSE_CACHE['v'] is not None
                                    and SCHEMA_RESPONSE_CACHE['key'] == _key
                                    and (_now - SCHEMA_RESPONSE_CACHE['t']) < 5):
                                schema = SCHEMA_RESPONSE_CACHE['v']
                            else:
                                try:
                                    from jsonrpc        import JSONRPC
                                    from settings_schema import get_schema
                                    # xbmcaddon.Addon() passed directly to avoid the SETTINGS
                                    # wrapper's per-call debug log (~1s of overhead on Pi5).
                                    schema = get_schema(SETTINGS_XML_PATH, STRINGS_PO_PATH,
                                                        settings_reader=xbmcaddon.Addon(ADDON_ID),
                                                        infobool_resolver=JSONRPC().getInfoBooleans)
                                    SCHEMA_RESPONSE_CACHE['key'] = _key
                                    SCHEMA_RESPONSE_CACHE['t']   = _now
                                    SCHEMA_RESPONSE_CACHE['v']   = schema
                                except Exception as e:
                                    self.log('settings/schema.json, failed! %s' % e, xbmc.LOGERROR)
                                    schema = {'section_id': '', 'categories': [], 'error': str(e)}
                            __sendChunk(self.path, FileAccess.dumpJSON(schema, idnt=2).encode(encoding=DEFAULT_ENCODING), use_compression)
                        # Step 6 Phase 5 (madteevee): GET /api/system/info.json
                        # Live system stats for the manager.html System Info tab.
                        # Single batched InfoBool call for the boolean-ish fields.
                        elif bare_path.lower() == '/api/system/info.json':
                            # 35s on-demand cache. Slightly longer than the dashboard's
                            # 30s polling interval, so an active viewer always hits a
                            # warm cache after the initial cold call. Zero background
                            # cost: no daemon thread.
                            _now = time.time()
                            if (SYSINFO_CACHE['v'] is not None
                                    and (_now - SYSINFO_CACHE['t']) < 35):
                                info = dict(SYSINFO_CACHE['v'])
                                info['uptime_seconds'] = int(_now - SERVER_STARTED_AT)
                            else:
                                try:
                                    info = _build_sysinfo_payload()
                                    SYSINFO_CACHE['v'] = info
                                    SYSINFO_CACHE['t'] = _now
                                except Exception as e:
                                    self.log('system/info.json, failed! %s' % e, xbmc.LOGERROR)
                                    info = {'error': str(e)}
                            __sendChunk(self.path, FileAccess.dumpJSON(info, idnt=2).encode(encoding=DEFAULT_ENCODING), use_compression)
                        # Step 6 Phase 7 (madteevee): GET /api/epg/grid.json?window=4h&start=<unix>
                        # Streams pseudotv.xml with iterparse and filters to a time window.
                        # Returns {channels: [...], programmes: [...], window: {start, end}}.
                        elif bare_path.lower() == '/api/epg/grid.json':
                            try:
                                import xml.etree.ElementTree as _ET
                                import re as _re
                                from urllib.parse import parse_qs, urlparse
                                qs = parse_qs(urlparse(self.path).query)
                                now    = int(time.time())
                                window_h = int((qs.get('window', ['4'])[0] or '4').replace('h','')) or 4
                                # Round start to a 60s bucket so consecutive requests share
                                # the cache (clients hit /api/epg/grid.json without `start=`,
                                # which would otherwise produce a fresh `now` per call →
                                # 100% cache miss). 60s bucket = grid drifts at most a minute.
                                if qs.get('start'):
                                    start_ts = int(qs.get('start', [str(now)])[0])
                                else:
                                    start_ts = (now // 60) * 60
                                end_ts   = start_ts + window_h * 3600
                                # Cache by (xmltv_mtime, start_ts, window_h). Re-parse only
                                # when the file changes or window moves.
                                _xml_real = FileAccess.translatePath(XMLTVFLEPATH)
                                try:    _xmtime = int(os.path.getmtime(_xml_real))
                                except OSError: _xmtime = 0
                                _ck = (_xmtime, start_ts, window_h)
                                _hit = EPG_CACHE.get(_ck)
                                if _hit and (now - _hit['t']) < 120:
                                    grid_cached = dict(_hit['v'])
                                    grid_cached['window'] = dict(grid_cached['window'])
                                    grid_cached['window']['now'] = now
                                    __sendChunk(self.path, FileAccess.dumpJSON(grid_cached).encode(encoding=DEFAULT_ENCODING), use_compression)
                                    return
                                # XMLTV time format: 'YYYYMMDDHHMMSS +0000' or 'YYYYMMDDHHMMSS'.
                                # imports.63: per the XMLTV DTD a time WITHOUT an offset is
                                # UTC (IPTV Simple reads it the same way). pseudotv.xml
                                # carries an offset on every time ('+0000' or '+0100'
                                # Movistar+, '+0100'/'+0200' own channels).
                                def _xmltv_to_ts(s):
                                    # imports.59: shared parser (replay_helpers.xmltv_to_epoch,
                                    # same rules; no offset = UTC); 0 when unparseable.
                                    return xmltv_to_epoch(s) or 0
                                # Step 6 Phase 7 polish (madteevee): EPG titles/descs from some
                                # providers embed Kodi BBcode markup ([COLOR tomato]T8[/COLOR],
                                # [B]bold[/B], [LIGHT]...[/LIGHT], etc). Some providers (movistar+)
                                # stuff the entire EPG item-id payload as [COLOR item="<base64>..."]
                                # which is useless for display. Strip both shapes: the bracket
                                # pairs preserve inner text where present, and unmatched openers
                                # like [COLOR item="..."] (no closing tag) collapse to nothing.
                                _KODI_MARKUP_RE = _re.compile(r'\[/?[A-Z][^\]]*\]')
                                def _strip_kodi_markup(s):
                                    if not s: return s
                                    return _KODI_MARKUP_RE.sub('', s).strip()
                                # Index channels.json for name/number/logo lookup.
                                ch = Channels(writable=False)
                                ch_by_id = {c.get('id'): c for c in (ch.getChannels() or [])}
                                del ch
                                programmes = []
                                channels_used = {}
                                try:
                                    # XMLTVFLEPATH is a Kodi VFS path (special://...).
                                    # iterparse needs a real filesystem path.
                                    xml_real = FileAccess.translatePath(XMLTVFLEPATH)
                                    # iterparse fires end-events bottom-up. Clearing inner
                                    # elements (<title>, <desc>) as they're encountered loses
                                    # the text before the parent <programme> end-event fires.
                                    # Skip non-programme tags WITHOUT clearing; clear only
                                    # at the programme level once we've extracted its data.
                                    for _, elem in _ET.iterparse(xml_real, events=('end',)):
                                        if elem.tag != 'programme':
                                            continue
                                        s = _xmltv_to_ts(elem.get('start'))
                                        e = _xmltv_to_ts(elem.get('stop'))
                                        if e < start_ts or s > end_ts:
                                            elem.clear(); continue
                                        cid = elem.get('channel')
                                        title_el = elem.find('title')
                                        desc_el  = elem.find('desc')
                                        programmes.append({
                                            'channel_id': cid,
                                            'start'     : s,
                                            'stop'      : e,
                                            'title'     : _strip_kodi_markup((title_el.text if title_el is not None else '') or ''),
                                            'desc'      : _strip_kodi_markup((desc_el.text  if desc_el  is not None else '') or ''),
                                        })
                                        if cid and cid not in channels_used:
                                            meta = ch_by_id.get(cid) or {}
                                            channels_used[cid] = {
                                                'id'    : cid,
                                                'name'  : meta.get('name')   or cid,
                                                'number': meta.get('number'),
                                                'logo'  : meta.get('logo'),
                                            }
                                        elem.clear()
                                except FileNotFoundError:
                                    pass
                                channels_out = sorted(channels_used.values(), key=lambda c: (c.get('number') or 9999, c.get('name','')))
                                programmes.sort(key=lambda p: (p['channel_id'], p['start']))
                                grid = {'window': {'start': start_ts, 'end': end_ts, 'now': now},
                                        'channels': channels_out,
                                        'programmes': programmes}
                                EPG_CACHE[_ck] = {'t': now, 'v': grid}
                                # Bound the cache: keep only the 12 most recently inserted entries.
                                if len(EPG_CACHE) > 12:
                                    for old_k in sorted(EPG_CACHE.keys(), key=lambda k: EPG_CACHE[k]['t'])[:-12]:
                                        del EPG_CACHE[old_k]
                            except Exception as e:
                                self.log('epg/grid.json, failed! %s' % e, xbmc.LOGERROR)
                                grid = {'error': str(e), 'channels': [], 'programmes': []}
                            __sendChunk(self.path, FileAccess.dumpJSON(grid).encode(encoding=DEFAULT_ENCODING), use_compression)
                        # Step 6 Phase 8 (madteevee): GET /api/browse.json?path=<vfs-path>
                        # Path-browser modal for `type=path` settings. Wraps
                        # JSONRPC.getDirectory so the front-end can walk
                        # special:// trees, smb://, etc. without per-call JSON-RPC.
                        elif bare_path.lower() == '/api/browse.json':
                            try:
                                from urllib.parse import parse_qs, urlparse
                                from kodi_six     import xbmcvfs
                                qs   = parse_qs(urlparse(self.path).query)
                                vpath = (qs.get('path', ['special://home/'])[0] or 'special://home/')
                                if not vpath.endswith('/'): vpath = vpath + '/'
                                # Kodi's Files.GetDirectory JSON-RPC only enumerates configured
                                # sources. xbmcvfs.listdir returns (dirs, files) for any path
                                # the addon process can read, including special://-prefixed
                                # paths. For resource:// resource packs the per-resource
                                # CONTENTS sometimes come back in the `dirs` slot — reclassify
                                # entries with file extensions to the `files` bucket.
                                _FILE_EXTS = ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.bmp',
                                              '.xml', '.xsp', '.m3u', '.m3u8', '.json',
                                              '.txt', '.log', '.db', '.gz', '.zip',
                                              '.mp4', '.mkv', '.avi', '.mp3')
                                try:
                                    dirs, files = xbmcvfs.listdir(vpath)
                                except Exception:
                                    dirs, files = [], []
                                slim = []
                                for d in (dirs or []):
                                    lower = d.lower()
                                    if any(lower.endswith(ext) for ext in _FILE_EXTS):
                                        slim.append({'label': d, 'file': vpath + d, 'filetype': 'file'})
                                    else:
                                        slim.append({'label': d, 'file': vpath + d + '/', 'filetype': 'directory'})
                                for f in (files or []):
                                    slim.append({'label': f, 'file': vpath + f, 'filetype': 'file'})
                                # Sort: directories first (alphabetical, case-insensitive),
                                # then files (alphabetical, case-insensitive).
                                slim.sort(key=lambda it: (0 if it['filetype'] == 'directory' else 1,
                                                          (it['label'] or '').lower()))
                                parent = ''
                                try:
                                    stripped = vpath.rstrip('/')
                                    if '://' in stripped:
                                        scheme, rest = stripped.split('://', 1)
                                        if '/' in rest:
                                            parent = '%s://%s/' % (scheme, rest.rsplit('/', 1)[0])
                                except Exception:
                                    pass
                                resp = {'path': vpath, 'parent': parent, 'items': slim}
                            except Exception as e:
                                self.log('browse.json, failed! %s' % e, xbmc.LOGERROR)
                                resp = {'error': str(e), 'items': []}
                            __sendChunk(self.path, FileAccess.dumpJSON(resp).encode(encoding=DEFAULT_ENCODING), use_compression)
                        # Step 6 Phase 11 (madteevee): GET /api/channels/rules/catalog.json
                        # Metadata for all 24 rule classes. Derived from
                        # RulesList().allRules() at request time so upstream rule
                        # additions auto-surface. Type inference walks defaults +
                        # selectBoxOptions presence.
                        elif bare_path.lower() == '/api/channels/rules/catalog.json':
                            try:
                                from rules import RulesList
                                def _infer_type(default, sbo):
                                    # Order matters: selectBoxOptions wins if present + non-empty.
                                    if isinstance(sbo, (list, tuple)) and sbo:
                                        return 'select'
                                    if isinstance(sbo, dict) and sbo:
                                        return 'select'  # madteevee: dict-form select (label->value)
                                    if isinstance(default, bool):
                                        return 'bool'
                                    if isinstance(default, int):
                                        return 'int'
                                    return 'string'
                                catalog = []
                                for r in RulesList().allRules():
                                    # Some upstream rule classes (e.g. MST3k) only set the
                                    # attributes they actually use and don't call super.__init__,
                                    # so selectBoxOptions / optionDescriptions / etc. may be
                                    # absent. Guard every attribute read with a safe default.
                                    labels = getattr(r, 'optionLabels',       []) or []
                                    values = getattr(r, 'optionValues',       []) or []
                                    descs  = getattr(r, 'optionDescriptions', []) or []
                                    sbox   = getattr(r, 'selectBoxOptions',   []) or []
                                    n = max(len(labels), len(values), len(descs))
                                    options = []
                                    for i in range(n):
                                        default = values[i] if i < len(values) else None
                                        sbo     = sbox[i]   if i < len(sbox)   else None
                                        # madteevee: serialize selectBoxOptions in both list and dict forms.
                                        # Dict form is {display_label: stored_value} — used by ForceSubtitles
                                        # for human-friendly dropdowns (English / English code "en", etc.).
                                        # Two upstream rules (channel-rotation family + one other) used
                                        # dict-form selectBoxOptions but the previous list-only serializer
                                        # dropped them, falling back to plain text input in the UI.
                                        if isinstance(sbo, dict) and sbo:
                                            select_box = {
                                                'kind' : 'dict',
                                                'items': [{'label': str(k), 'value': v} for k, v in sbo.items()],
                                            }
                                        elif isinstance(sbo, (list, tuple)) and sbo:
                                            select_box = list(sbo)
                                        else:
                                            select_box = None
                                        options.append({
                                            'idx'         : i,
                                            'label'       : labels[i] if i < len(labels) else '',
                                            'description' : descs[i]  if i < len(descs)  else '',
                                            'default'     : default,
                                            'type'        : _infer_type(default, sbo),
                                            'selectBox'   : select_box,
                                        })
                                    catalog.append({
                                        'id'          : getattr(r, 'myId', None),
                                        'name'        : getattr(r, 'name', '') or '',
                                        'description' : getattr(r, 'description', '') or '',
                                        'options'     : options,
                                    })
                                resp = {'rules': catalog}
                            except Exception as e:
                                self.log('channels/rules/catalog.json, failed! %s' % e, xbmc.LOGERROR)
                                resp = {'error': str(e), 'rules': []}
                            __sendChunk(self.path, FileAccess.dumpJSON(resp).encode(encoding=DEFAULT_ENCODING), use_compression)
                        # Step 6 Phase 11 (madteevee): GET /api/channels/rules.json?channel_id=<cid>
                        # Returns the persisted rules dict for ONE channel.
                        elif bare_path.lower() == '/api/channels/rules.json':
                            try:
                                from urllib.parse import parse_qs, urlparse
                                qs  = parse_qs(urlparse(self.path).query)
                                cid = (qs.get('channel_id', [''])[0] or '').strip()
                                if not cid:
                                    resp = {'error': 'channel_id query param required', 'rules': {}}
                                else:
                                    ch = Channels(writable=False)
                                    target = next((c for c in (ch.getChannels() or []) if c.get('id') == cid), None)
                                    del ch
                                    if target is None:
                                        resp = {'error': 'channel_id not found', 'rules': {}}
                                    else:
                                        # Normalize string keys (json-load returns them as str).
                                        raw = target.get('rules') or {}
                                        normalized = {}
                                        for k, v in raw.items():
                                            try: normalized[int(k)] = v
                                            except (TypeError, ValueError): normalized[k] = v
                                        resp = {'channel_id': cid, 'name': target.get('name'), 'number': target.get('number'), 'rules': normalized}
                            except Exception as e:
                                self.log('channels/rules.json, failed! %s' % e, xbmc.LOGERROR)
                                resp = {'error': str(e), 'rules': {}}
                            __sendChunk(self.path, FileAccess.dumpJSON(resp).encode(encoding=DEFAULT_ENCODING), use_compression)
                        elif self.path.lower().startswith('/api'):
                            # madteevee (imports fork): filename allowlist —
                            # `..`, slashes, or null bytes in the request path
                            # used to walk arbitrarily off USER_LOC. Reject
                            # silently with `{}` (no auth/path-shape leaked).
                            _fname = _safe_filename(self.path, '/api/')
                            if _fname is None:
                                self.log('do_GET /api/ rejected: bad filename in %s'%(self.path), xbmc.LOGWARNING)
                                _payload = {}
                            else:
                                _payload = FileAccess.getJSON(os.path.join(USER_LOC, _fname))
                            __sendChunk(self.path, FileAccess.dumpJSON(_payload).encode(encoding=DEFAULT_ENCODING), use_compression)
                        elif self.path.lower().startswith('/filelist'):
                            _fname = _safe_filename(self.path, '/filelist/')
                            if _fname is None:
                                self.log('do_GET /filelist/ rejected: bad filename in %s'%(self.path), xbmc.LOGWARNING)
                                _payload = {}
                            else:
                                _payload = FileAccess.getJSON(os.path.join(RESUME_LOC, _fname))
                            __sendChunk(self.path, FileAccess.dumpJSON(_payload).encode(encoding=DEFAULT_ENCODING), use_compression)
                    elif bare_path.lower().endswith('.html'):
                        if bare_path.lower() == f'/{MANAGERFLE.lower()}':       __sendChunk(self.path, Channels()._channelManager(), use_compression)
                        # /imports.html and /channels.html are handled by a 302 redirect
                        # at the top of the try-block (before send_response(200)), so they
                        # never reach this html-handler branch.
                    else: return self.send_error(404, "File Not Found [%s]" % self.path)
        except FileNotFoundError: self.send_error(404, "File Not Found [%s]" % self.path)
        except Exception as e: self.send_error(500, "Internal Server Error")


class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    
    
class HTTP(Thread):
    httpd = None
    
    def __init__(self, service=None):
        Thread.__init__(self)
        self.service = service
        self.monitor = service.monitor
        self.start()
        
                    
    def log(self, msg, level=xbmc.LOGDEBUG):
        return log('%s: %s'%(self.__class__.__name__,msg),level)


    def _chkPort(self, host, port=SETTINGS.getSettingInt('TCP_PORT')):
        def __isAvailable(host, tmpPort):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    s.bind((host, tmpPort))
                    s.close()
                    return True
                except socket.error as e:
                    if e.errno == errno.EADDRINUSE: return False
                    raise e

        # madteevee (imports fork): retry the operator-configured port a
        # few times before falling back to an incremented one. After a
        # Kodi restart, the previous addon process's HTTP socket on this
        # port often takes a few seconds to release (TIME_WAIT, async
        # teardown by Kodi's threading layer). The original loop
        # incremented on the first failed bind, so every restart shifted
        # the addon to port 50003+ and toasted "port 50002 is in use,
        # port 50003 is available" — confusing operators who never asked
        # for a port change and breaking links / bookmarks pointing at
        # the configured port. With SO_REUSEADDR set (line 1143) the
        # bind succeeds AS SOON AS the previous socket transitions out
        # of LISTEN. Polling the desired port for ~5 s catches almost
        # every restart cleanly. If it's STILL not free after that
        # (genuine port conflict with another process), fall through
        # to the original increment logic.
        DESIRED_PORT_RETRIES = 10   # × 0.5 s = 5 s of waiting for the desired port
        retries = 0
        tmpPort = port
        while not self.monitor.abortRequested() and not __isAvailable(host, tmpPort):
            if self.service._shutdown(0.5): break
            if tmpPort == port and retries < DESIRED_PORT_RETRIES:
                retries += 1
                self.log(f"_chkPort {tmpPort} in use, retry {retries}/{DESIRED_PORT_RETRIES} (waiting for previous socket release)")
                continue
            self.log(f"_chkPort {tmpPort} is in use. Trying next port.")
            tmpPort += 1
        if tmpPort != port: DIALOG.notificationDialog(LANGUAGE(30097)%(port,tmpPort))
        self.log("_chkPort, port available = %s (waited %d retries)"%(tmpPort, retries))
        return tmpPort
        

    def _pendingRestart(self):
        value = PROPERTIES.getEXTProperty('%s.HTTP.pendingRestart'%(ADDON_ID),False)
        PROPERTIES.clrEXTProperty('%s.HTTP.pendingRestart'%(ADDON_ID))
        return value


    # imports.56: the published address (Remote_Host + Remote_M3U/XMLTV/GENRE)
    # used to be decided once, when this server started, and never revisited.
    # After a network change every logo link and URL built from it kept
    # pointing at an address the box no longer had, for the rest of the Kodi
    # session. The server binds 0.0.0.0, so it already answers on the new
    # address — only the published values need refreshing. Polled from the
    # run loop's 15 s tick, acted on at most once a minute.
    ADDRESS_CHECK_SECS = 60

    def _chkAddress(self):
        now = time.time()
        if now - getattr(self, '_lastAddressCheck', 0) < self.ADDRESS_CHECK_SECS:
            return False
        self._lastAddressCheck = now
        try:
            published = PROPERTIES.getRemoteHost() or ''
            old_host, sep, port = published.rpartition(':')
            if not sep or not port:
                return False
            new_host = SETTINGS.getIP()
            # Network down → Kodi reports 0.0.0.0 / loopback. Keep the last
            # good address until a usable one comes back.
            if (not new_host or new_host == old_host
                or new_host == '0.0.0.0' or new_host.startswith('127.')):
                return False
            server = PROPERTIES.setRemoteHost('%s:%s'%(new_host,port))
            SETTINGS.setSetting('Remote_M3U'  ,'http://%s/%s'%(server,M3UFLE))
            SETTINGS.setSetting('Remote_XMLTV','http://%s/%s'%(server,XMLTVFLE))
            SETTINGS.setSetting('Remote_GENRE','http://%s/%s'%(server,GENREFLE))
            # Re-render pseudotv.m3u now (its logo links and x-tvg-url carry
            # the address) rather than at the next natural imports cycle. The
            # render-only kick runs a normal gated cycle — no forced downloads
            # — and never replaces a kick that is already pending.
            # imports.69: read, merge and write under KICK_LOCK (set_kick):
            # the unlocked check-then-set could overwrite a Refresh or Save
            # that set 'all' between its read and its write.
            set_kick(PROPERTIES, RENDER_ONLY_KICK)
            self.log('_chkAddress, address changed %s -> %s; republished %s'%(old_host, new_host, server), xbmc.LOGINFO)
            return True
        except Exception as e:
            self.log('_chkAddress, failed! %s'%(e), xbmc.LOGWARNING)
            return False


    def notice(self, msg):
        # madteevee (imports fork, imports.75): a line Kodi's log always gets (logger.notice, as
        # Builder.notice), for the web server's recovery line in run: log() drops INFO while
        # Debug_Enable is off, the box's setting.
        return notice('%s: %s'%(self.__class__.__name__,msg))


    def run(self):  
        def __update(silent=None):
            if silent is None: silent = BUILTIN.isPlaying()
            isRunning = PROPERTIES.isRunning('HTTP.run')
            if not silent: DIALOG.notificationDialog('%s: %s'%(SETTINGS.getSetting('Remote_NAME'),LANGUAGE(32211)%({True:'green',False:'red'}[isRunning],{True:LANGUAGE(32158),False:LANGUAGE(32253)}[isRunning])))
            SETTINGS.setSetting('Remote_Status',LANGUAGE(32211)%({True:'green',False:'red'}[isRunning],{True:LANGUAGE(32158),False:LANGUAGE(32253)}[isRunning]))

        def __cancel(wait=15):
            try:
                if self.httpd.is_alive():
                    if hasattr(self.httpd, 'cancel'): self.httpd.cancel()
                    try: self.httpd.join(wait)
                    except Exception: pass
                return self.httpd.is_alive()
            except Exception: pass

        # madteevee (imports fork, imports.75): a failed start's pause (HTTP_RETRY_STEPS_MAX).
        def __wait(steps):
            for _step in range(steps):
                if self.service._shutdown(15): return True
            return False

        # imports.75: a failing status update is not a failed start
        def __status(silent=None):
            try: __update(silent)
            except Exception as e: self.log("run, status update failed: %s"%(e), xbmc.LOGWARNING)
            
        """Starts the threaded HTTP server with GZIP support."""
        if not PROPERTIES.isRunning('HTTP.start'):
            PROPERTIES.setRunning('HTTP.start',True)
            failures = loopguard_helpers.Failures() # imports.75 (HTTP_RETRY_STEPS_MAX)
            failed   = 0
            while not self.monitor.abortRequested():
                pendingRestart = self._pendingRestart()
                if not PROPERTIES.isRunning('HTTP.run'):
                    PROPERTIES.setRunning('HTTP.run',True)
                    server = None
                    try:
                        host      = SETTINGS.getIP()
                        port      = self._chkPort(host, SETTINGS.getSettingInt('TCP_PORT'))
                        published = PROPERTIES.setRemoteHost('%s:%s'%(host,port))
                        SETTINGS.setSetting('Remote_NAME' ,PROPERTIES.getFriendlyName())
                        SETTINGS.setSetting('Remote_M3U'  ,'http://%s/%s'%(published,M3UFLE))
                        SETTINGS.setSetting('Remote_XMLTV','http://%s/%s'%(published,XMLTVFLE))
                        SETTINGS.setSetting('Remote_GENRE','http://%s/%s'%(published,GENREFLE))
                        self.log("run, http server @ %s (bind=0.0.0.0)"%(published),xbmc.LOGINFO)

                        # madteevee (imports fork): bind to 0.0.0.0 so both
                        # 127.0.0.1 (loopback bypass for browsers on the Kodi
                        # box) and the LAN IP (peer Kodi, LAN dashboard with
                        # Basic Auth) reach the server. Previously bound to
                        # SETTINGS.getIP() alone, which made 127.0.0.1
                        # unreachable. URL building (Remote_M3U, getRemoteHost)
                        # still uses the LAN IP so existing pvr.iptvsimple /
                        # multiroom URLs are unchanged.
                        ThreadedHTTPServer.allow_reuse_address = True
                        server = ThreadedHTTPServer(('0.0.0.0', port), partial(MyHandler,service=self.service))
                        self._server = server
                        try: server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        except Exception as e: self.log("run, http server failed to set SO_REUSEADDR: %s" % e, xbmc.LOGWARNING)

                        self.httpd = Thread(target=server.serve_forever)
                        self.httpd.daemon=True
                        self.httpd.start()
                    except Exception as e: # imports.75: retried (HTTP_RETRY_STEPS_MAX)
                        failed += 1
                        steps = min(HTTP_RETRY_STEPS_MAX, 2 ** failed)
                        self.log("run, http server failed! %s; trying again in %d s"%(e, steps * 15),
                                 xbmc.LOGERROR if failures.first(loopguard_helpers.error_key(e)) else xbmc.LOGDEBUG)
                        if server is not None:
                            try: server.server_close()
                            except Exception: pass
                        self._server = None
                        PROPERTIES.setRunning('HTTP.run',False)
                        if failed == 1: __status() # Offline
                        if __wait(steps): break
                        continue
                    if failed:
                        self.notice('run, http server started after %d failed attempts' % (failed,))
                        failed = 0
                    __status(pendingRestart)
                elif self.service._shutdown(15) or pendingRestart:
                    self.log("run, _shutdown/pendingRestart", xbmc.LOGERROR)
                    break
                else:
                    self._chkAddress()

            try: self._server.shutdown()
            except Exception: pass
            # imports.17: release the listening socket. shutdown() above only stops
            # serve_forever; the BaseServer.socket stays in LISTEN state until
            # server_close() is called, holding the port (typically 50002).
            # Without this, every chkPVRRefresh→pendingRestart cycle leaked the
            # old socket; the next _chkPort(50002) bind failed (SO_REUSEADDR
            # doesn't override LISTEN), retried 10x over 5s, fell back to 50003,
            # and DIALOG.notificationDialog fired the "port in use, next port
            # available" toast on every refresh. Closes the socket cleanly so
            # the next bind picks 50002 again.
            try: self._server.server_close()
            except Exception: pass
            self.log('run, http server shutdown, pendingRestart = %s, isAlive = %s'%(pendingRestart,__cancel()), xbmc.LOGINFO)
            if pendingRestart: timerit(self.service._que)(M3U_REFRESH,*(self.service.tasks.chkHTTP,1))
            # madteevee (imports fork, imports.75): the flag is cleared before the status is
            # written, so it says Offline at exit (it said Online); a status update that
            # fails no longer leaves HTTP.start set.
            PROPERTIES.setRunning('HTTP.run',False)
            __status(pendingRestart)
            PROPERTIES.setRunning('HTTP.start',False)