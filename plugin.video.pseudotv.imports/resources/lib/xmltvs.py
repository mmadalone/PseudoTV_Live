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

# -*- coding: utf-8 -*-
import xmltv
import io
import os
import replay_helpers
import clock_helpers # madteevee (imports fork, imports.63): the one clock + time conversions

from globals     import *
from m3u         import M3U
from seasonal    import Seasonal
from fileaccess  import FileAccess, FileLock
from writer_lock import held, WriterTimeout


def _programmeSortKey(program):
    """imports.59: sortProgrammes key -- channel, then start. None-safe: a
    missing or None value sorts as ''. imports.63: deliberately still the start
    TEXT. Inside one channel text order is time order except where offsets mix
    (the repeated autumn hour, a few Movistar+ entries), and nothing depends on
    that order: IPTV Simple keys programmes by start time and every time
    comparison in the add-on parses (clock_helpers.xmltv_to_epoch). A parsed key
    cost about 10x per sort, and getProgrammes sorts on every call."""
    return (program.get('channel') or '', program.get('start') or '')


def _guideIdRules(slug, channels_known, import_slugs, live_channel_ids):
    """madteevee (imports fork, imports.77): cleanSelf's checks of an id (its
    inner _owned, _id_ok_channel and _id_ok_recording, moved out unchanged)
    as (channel_ok, recording_ok): channel_ok(id) is True for a channel
    cleanSelf keeps (its programmes then go through cleanProgrammes' rules),
    recording_ok(id) for a recording (its programmes are kept as they are).
    The inputs are XMLTVS._channelList's. Module-level so that
    XMLTVS.scanStopTimes, the hourly guide check, takes exactly the
    programmes a load keeps: a load drops every other programme before any
    rule looks at it, so one odd leftover programme of a channel that was
    switched off or deleted can't fail the check where a load would not."""
    def _owned(s):
        # imports.59 (S2): with the channel list unknown the import ids
        # are unknown too, so any namespaced id ('<id>@<import id>') counts
        # as ours for this load (pseudotv.xml is only written by us).
        if not channels_known and isinstance(s, str) and 0 < s.rfind('@') < len(s) - 1:
            return True
        return isOwnedID(s, slug, import_slugs)
    def _id_ok_channel(s):
        if not _owned(s): return False
        if slug and s.endswith(slug):
            # PseudoTV-suffixed: must be 32-char hash AND in channels.json.
            if len(s.replace(slug, '')) != 32: return False
            if live_channel_ids is not None and s not in live_channel_ids:
                return False
            return True
        # Import-suffixed entries: ALSO cross-reference channels.json.
        # Deleting an import purges its records from channels.json
        # (imports.69: Channels.saveImportRequest, in the same write);
        # this check ensures the XML side honors the same purge.
        if live_channel_ids is not None and s not in live_channel_ids:
            return False
        return True  # import suffix already validated by isOwnedID
    def _id_ok_recording(s):
        # Recordings are PseudoTV-only (16-char hash + @PseudoTV_Live).
        # NOT cross-referenced against channels.json — recordings live
        # only in M3U/XML files (managed via context_record.py add/
        # remove), they're not tracked in channels.json.
        if not isOwnedID(s, slug, set()): return False
        return len(s.replace(slug, '')) == 16
    return _id_ok_channel, _id_ok_recording


#todo check for empty recordings/channel meta and trigger refresh/rebuild empty xmltv via Kodi json rpc?

class XMLTVS(object):
    XMLTVDATA  = {}
    loadFailed = False   # imports.75: True when _load could not read the guide (see _markLoadFailed)

    def __init__(self, file=XMLTVFLEPATH, writable=False, m3u=None, load=True):
        # madteevee (imports fork, imports.76): load=False gives an empty copy
        # that reads nothing (_emptyGuide): the Channel Manager's preview build
        # (its channel id is random, so an empty guide answers it the same) no
        # longer needs the whole guide. Such a copy holds none of the file, and
        # saving it would replace the guide with only what it added, so it can
        # never be writable: refused before anything is made.
        if not load and writable:
            raise ValueError('XMLTVS: a copy that does not load the guide (load=False) must not be writable')
        if m3u is None: m3u = M3U(writable=writable)
        self.m3u       = m3u
        self.writable  = writable
        self.XMLTVFile = file
        self.XMLTVDATA = self._load() if load else self._emptyGuide()


    def __del__(self):
        # madteevee (imports fork, imports.12 / writer_lock): GC-path
        # `_save` dropped. Mirrors m3u.py:__del__ — the safety-net save
        # was for the FileLock + @debounceit era; both are gone, and
        # every meaningful mutation now triggers an explicit upstream
        # _save (Builder.__setStation per channel; Imports.syncAll
        # force-flush at end of cycle). Holding GC for up to
        # WRITER_TIMEOUT to acquire the writer lock for a no-op save
        # would be strictly harmful. See resources.py:71-102 for the
        # symmetric lesson on GC + contended I/O.
        try:
            self.log('__del__, writable = %s'%(self.writable))
        except Exception: pass
            
            
    def log(self, msg, level=xbmc.LOGDEBUG):
        return log('%s: %s'%(self.__class__.__name__,msg),level)


    def _load(self) -> dict:
        self.log('_load')
        # madteevee (imports fork, imports.75): set by the loader below when
        # the guide could not be read (see _markLoadFailed).
        self.loadFailed = False
        # madteevee (imports fork, imports.76): ONE read of the file per load
        # (loadGuide; it was three, loadChannels, loadData and loadProgrammes,
        # one whole parse each). The result is assigned to XMLTVDATA only by
        # the caller, after this returns: cleanSelf's programmes step runs
        # cleanStations, which removes from the playlist every station of the
        # guide's channels that has no programme, and it finds no channel
        # only while XMLTVDATA is still empty.
        channels, programmes = self.loadGuide()
        channels, recordings = self.cleanSelf(channels,'id')
        return {'data'       : self.loadData(),
                'channels'   : channels,
                'recordings' : recordings,
                'programmes' : self.cleanSelf(programmes,'channel')}


    def _emptyGuide(self) -> dict:
        """madteevee (imports fork, imports.76): what an XMLTVS(load=False)
        holds: a fresh header and no channel, recording or programme. Nothing
        is read."""
        return {'data': self.resetData(), 'channels': [], 'recordings': [], 'programmes': []}


    # madteevee (imports fork, imports.12 / writer_lock): public `_save`
    # serializes via WRITER_LOCK so concurrent writers (Builder thread,
    # chkImports daemon) can't both os.replace pseudotv.xml at the same
    # time. Pre-refactor, the second writer's content silently overwrote
    # the first (the comment below documented this as "benign overwrite"
    # but the Custom-merge-from-disk workaround at imports.py:916-955
    # exists precisely to recover from it). RLock so re-entry from the
    # same thread is safe — buildGenres' FileLock on genre.xml stacks
    # under this lock without deadlock risk (different lock objects,
    # consistent acquisition order). WriterTimeout (lock holder wedged
    # >30s) is treated as benign skip; the skip is logged with ctx.
    def _save(self, reset: bool=True) -> bool:
        try:
            with held(ctx='XMLTVS._save'):
                return self._saveLocked(reset=reset)
        except WriterTimeout:
            return False


    # madteevee (imports fork): @debounceit REMOVED. Mirrors the m3u.py:_save
    # change — the trailing-Timer wrapper was the remaining hang vector in
    # builder.__setStation. Atomic writes already make serialization
    # unnecessary (no FileLock to coalesce against; concurrent writers all
    # rename their own .tmp and the last one wins, benign overwrite).
    #
    # imports.13 / C#10 Follow-up A: render+write delegated to the
    # module-level `render_xmltv` + `write_atomic` in renderers.py.
    # The sort + cleanChannels + orphan-prune pass stays here (class-
    # side) — kept conservative so chkImports / Imports.syncAll byte
    # output stays byte-identical to pre-consolidation. The render
    # itself is now identical to today's chkImports path. See the plan
    # at /home/madalone/.claude/plans/misty-shimmying-liskov.md.
    def _saveLocked(self, reset: bool=True) -> bool:
        if reset: data = self.resetData()
        else:     data = self.XMLTVDATA.get('data', {})
        # Stash data dict so render_xmltv picks it up via xmltvdata['data'].
        self.XMLTVDATA['data'] = data

        self.XMLTVDATA['programmes'] = self.sortProgrammes(self.XMLTVDATA['programmes'])
        self.XMLTVDATA['channels']   = self.cleanChannels(self.sortChannels(self.XMLTVDATA['channels'])  , self.XMLTVDATA['programmes'], opt='PROGRAMMES')
        self.XMLTVDATA['recordings'] = self.cleanChannels(self.sortChannels(self.XMLTVDATA['recordings']), self.XMLTVDATA['programmes'], opt='RECORDINGS')

        # madteevee (imports fork): orphan-programme prune. cleanChannels
        # filters channels by allowlist but leaves programmes whose `channel`
        # reference no longer exists in XMLTVDATA. Live-side fork measured
        # 22 MB / 26% bloat from this. Drop dangling programmes here so they
        # never reach the writer.
        _alive_ids = {c.get('id') for c in self.XMLTVDATA['channels']   if c.get('id')}
        _alive_ids |= {c.get('id') for c in self.XMLTVDATA['recordings'] if c.get('id')}
        _before = len(self.XMLTVDATA['programmes'])
        if _alive_ids:
            self.XMLTVDATA['programmes'] = [p for p in self.XMLTVDATA['programmes'] if p.get('channel') in _alive_ids]
        _after = len(self.XMLTVDATA['programmes'])
        if _before != _after:
            self.log('_save, pruned %d orphan programmes (no matching channel; was %d, now %d)' % (_before - _after, _before, _after), xbmc.LOGINFO)

        self.log('_save, writable = %s, file = %s, reset = %s\nchannels = %s, programmes = %s, recordings = %s'%(self.writable,self.XMLTVFile,reset,len(self.XMLTVDATA['channels']),len(self.XMLTVDATA['programmes']),len(self.XMLTVDATA['recordings'])))

        if not self.writable:
            return False
        # madteevee (imports fork, imports.75): a copy that could not read
        # pseudotv.xml holds none of its guide, and saving it would replace the
        # guide with only what this copy added: the other channels' guides and
        # the kept replay history (it exists only in that file) would be lost.
        # Refused; the file is kept as it is. This covers Builder's
        # __setStation, context_record and renderFromPersistedState.
        if self.loadFailed:
            self.log('_save, %s not written: it could not be read when this copy loaded it; kept as it is'
                     % (self.XMLTVFile,), xbmc.LOGERROR)
            return False
        # Function-local import: avoids module-load circular dependency
        # (renderers.py imports `from m3u import M3U_TEMP` inside its
        # body, so xmltvs.py must finish loading before renderers' first
        # use). By the time _saveLocked is called, both modules are loaded.
        from renderers import render_xmltv, write_atomic, GUIDE_SIZE_LIMIT
        rendered = render_xmltv(self.XMLTVDATA)
        if rendered is None:
            # Empty-data guard fired in render_xmltv; preserve disk content.
            return False
        # imports.42: pass channel_count for write_atomic's circuit-breaker
        # + LOGINFO size message. channels + recordings combined matches
        # the renderer's own iteration (render_xmltv line 271).
        # imports.75: the guide's own size limit (renderers.GUIDE_SIZE_LIMIT),
        # and the real result: a save that wrote nothing returns False.
        channel_count = (len(self.XMLTVDATA.get('channels')   or [])
                       + len(self.XMLTVDATA.get('recordings') or []))
        written = False
        try:
            written = write_atomic(self.XMLTVFile, rendered, channel_count=channel_count, size_limit=GUIDE_SIZE_LIMIT)
        except Exception as e:
            self.log("_save, failed: %s" % (e,), xbmc.LOGERROR)
            DIALOG.notificationDialog(LANGUAGE(32000))
        if not written:
            return False
        # buildGenres writes genre.xml as a side effect under its own
        # FileLock. Lock ordering: outer WRITER_LOCK (held by _save
        # wrapper, RLock so re-entrant) → inner FileLock(GENREFLEPATH).
        # Different lock instances, single-direction nesting; no deadlock
        # risk per the C#5 per-path-FileLock refactor.
        return self.buildGenres()
        
        
    def _reload(self) -> bool:
        self.log('_reload') 
        self.__init__()
    
    
    def _error(self, name, file, e):
        # Signature is (name, file, e) — the caller passes 3 positional args. Nightly upstream
        # stripped the 'file' parameter, turning every
        # xmltv parse failure into a misleading TypeError that masked the real error and crashed
        # the service. Restored from the master-era fork.
        # madteevee (imports fork, imports.76): one caller now, loadGuide (it replaced
        # loadData/loadChannels/loadProgrammes), for an exception that escaped the read; a
        # file that reads but doesn't parse is reported by xmltv.read_error instead.
        if not 'no element found: line 1, column 0' in str(e):
            try:
                match = re.compile(r'line\ (.*?),\ column\ (.*)', re.IGNORECASE).search(str(e))
                if match:
                    fle = None
                    try:
                        fle  = FileAccess.open(file,'r')
                        lines = fle.readlines()
                        self.log('%s, failed! parser error %s\nLine: %s\n Error: %s'%(name,e,lines[int(match.group(1))],lines[int(match.group(1))][int(match.group(2))-5:]), xbmc.LOGERROR)
                    except Exception:
                        self.log('%s, failed! parser error %s'%(name,e), xbmc.LOGERROR)
                    finally:
                        if fle is not None and hasattr(fle, 'close'):
                            fle.close()
                else: raise Exception('no parser match %s'%(str(e)))
            except Exception as en: self.log('%s, failed! %s\n%s'%(name,e,en), xbmc.LOGERROR)
    
                
    def resetData(self):
        self.log('resetData')
        return {'date'                : epochTime(float(time.time())).strftime(DTFORMAT),
                'generator-info-name' : self.cleanString('%s Guidedata'%(ADDON_NAME)),
                'generator-info-url'  : self.cleanString(ADDON_ID),
                'source-info-name'    : self.cleanString(ADDON_NAME),
                'source-info-url'     : self.cleanString(ADDON_ID)}


    def _markLoadFailed(self, name, failed):
        """madteevee (imports fork, imports.75): mark this copy "load failed"
        when the guide could not be read: xmltv's read_* returned None (the
        file doesn't read or parse; xmltv.read_error has written the cause at
        ERROR), or an exception escaped the read while the file exists. Before,
        such a copy simply held no channel and no programme, and the next save
        wrote that over pseudotv.xml: every guide this copy did not rebuild
        itself was gone, with the kept replay history. Now _saveLocked refuses
        a failed copy, and the callers that load the guide to rewrite it skip
        (chkImports, Builder, the build filter, the sync's flush,
        renderCleanedFiles). A missing or empty file is not a failure: read_*
        return the empty result for it.
        imports.76: one caller, loadGuide (`name` is 'loadGuide'), whose single
        read_guide decides for the whole copy; nothing of a failed read is kept.
        imports.77: and scanStopTimes (`name` 'scanStopTimes'; xmltv.scan_guide),
        the build filter's light read."""
        if failed:
            self.loadFailed = True
            self.log('%s, %s could not be read; this copy is marked "load failed" (nothing is written over it)'
                     % (name, self.XMLTVFile), xbmc.LOGDEBUG)


    def loadData(self) -> dict:
        """madteevee (imports fork, imports.76): the header (<tv> attributes)
        of a copy is always made fresh (resetData), and the file is not opened.
        It already was always fresh: xmltv.set_attrs never found an attribute,
        so read_data answered {} and `read or data` gave resetData(). Now that
        set_attrs reads them, returning the file's header would be a trap: the
        writers that render a copy's header as loaded (chkImports, the import
        sync's flush, cleanup_helpers' renderCleanedFiles; production never
        saves with reset=False) would write back the date the file already
        had, so the header's date would never move on again. This read was
        also one of the three whole parses of each load."""
        self.log('loadData, file = %s'%self.XMLTVFile)
        return self.resetData()


    def loadGuide(self) -> tuple:
        """madteevee (imports fork, imports.76): (channels, programmes) of the
        guide file, read ONCE (xmltv.read_guide: one streaming pass); it
        replaced loadChannels and loadProgrammes, one whole parse each (with
        loadData's, three per load). ([], []) on a failure, which marks the
        copy "load failed" (_markLoadFailed): read_guide answered None (the file
        doesn't read or parse), or an exception escaped the read while the file
        exists. A missing or empty file is not a failure."""
        self.log('loadGuide, file = %s'%self.XMLTVFile)
        fle = None
        try:
            fle  = FileAccess.open(self.XMLTVFile, 'r')
            read = xmltv.read_guide(fle)
            self._markLoadFailed('loadGuide', read is None)   # imports.75
            if read is None: return [], []
            return read[1], read[2]
        except Exception as e:
            self._error('loadGuide',self.XMLTVFile,e)
            self._markLoadFailed('loadGuide', FileAccess.exists(self.XMLTVFile))   # imports.75
            return [], []
        finally:
            if fle is not None and hasattr(fle, 'close'):
                fle.close()

            
    def loadStopTimes(self, channels: list=[], programmes: list=[], fallback_epoch=None):
        # madteevee (imports fork, imports.63): epochs in and out. `fallback_epoch` (the
        # local hour floor of the real clock unless given; see clock_helpers.build_window)
        # replaces the old DTFORMAT text `fallback`; the keyword is renamed so an old
        # text caller fails loudly. First start and last stop are parsed with their
        # offsets (replay_helpers.guide_bounds), no longer compared as text with the
        # offset stripped, which went wrong in the repeated autumn hour; a malformed
        # programme is skipped instead of forcing the fallback. A channel without a
        # parseable programme, or whose guide starts after the fallback, (re)starts
        # from the fallback. Yields (channel id, int epoch), never None or text.
        # madteevee (imports fork, imports.77): the answer per channel is _stopTimesFrom,
        # shared with scanStopTimes (the hourly guide check), so the two can't drift apart.
        if not channels:   channels   = self.getChannels()
        if not programmes: programmes = self.getProgrammes()
        bounds = replay_helpers.guide_bounds(programmes, [channel.get('id') for channel in channels])
        yield from self._stopTimesFrom(channels, bounds, fallback_epoch)


    def scanStopTimes(self, channels, fallback_epoch=None):
        """madteevee (imports fork, imports.77): what loadStopTimes yields after
        a full load of the guide ((channel id, int epoch) for each of
        `channels`, the same fallback rules), read from the file in one light
        streaming pass (xmltv.scan_guide) that keeps no programme: each one a
        load keeps is checked with its rules (_programmeKept: the Min_Days age
        cut, the holiday rule of our Custom programmes, the replay window of the
        link-replay channels, an unparseable stop kept; none while the channel
        list can't be read, as cleanSelf) and only its channel's first start and
        last stop are kept (replay_helpers.add_guide_bounds). The
        build filter (Tasks._filterChannelsNeedingBuild: the hourly guide check
        and every other chkChannels) loaded the whole guide, about 92 MB of
        Python data for the box's 44 MB guide, to learn just that.
        Meant for an XMLTVS(writable=False, m3u=..., load=False) copy (it holds
        none of the file). The scan runs when the first pair is asked for; on a
        failure (the file doesn't read or parse, or an exception escaped the
        read while the file exists) the copy is marked "load failed" and nothing
        is yielded: the caller checks loadFailed after reading the answer. A
        missing or empty file is not a failure: every channel gets the fallback.
        Only the programmes a load keeps are looked at, with cleanSelf's own id
        checks (_guideIdRules): those of a channel it keeps (ours, of the right
        form and, while channels.json can be read, switched on in it), then
        checked with the rules, and those of a recording, as they are. A load
        drops every other programme (a switched-off or deleted channel's) before
        any rule looks at it, so the scan never reads them: such a channel gets
        the fallback, as after a load, and an odd leftover programme of it can't
        fail the scan where a load would not."""
        self.log('scanStopTimes, file = %s'%self.XMLTVFile)
        self.loadFailed = False
        # The same inputs cleanSelf / cleanProgrammes would use for this load.
        channels_known, import_slugs, live_ids, keep_days = self._channelList('channel')
        channel_ok, recording_ok = _guideIdRules('@%s' % (PSEUDOTV_SLUG), channels_known, import_slugs, live_ids)
        asked     = set(cid for cid in (channel.get('id') for channel in channels) if isinstance(cid, str))
        checked   = set(cid for cid in asked if channel_ok(cid))           # cleanSelf's channels: the rules apply
        wanted    = checked.union(cid for cid in asked if recording_ok(cid))   # and its recordings: kept as they are
        now_epoch = clock_helpers.now()
        cutoff    = now_epoch - MIN_GUIDEDAYS * 86400
        holiday   = Seasonal().getHoliday()
        bounds    = {}

        def _add(program):
            if (channels_known and program.get('channel') in checked
                    and not self._programmeKept(program, now_epoch, cutoff, holiday, keep_days)): return
            replay_helpers.add_guide_bounds(bounds, program, wanted)

        fle = None
        try:
            fle  = FileAccess.open(self.XMLTVFile, 'r')
            read = xmltv.scan_guide(fle, wanted, _add)
            self._markLoadFailed('scanStopTimes', read is None)
        except Exception as e:
            self._error('scanStopTimes',self.XMLTVFile,e)
            self._markLoadFailed('scanStopTimes', FileAccess.exists(self.XMLTVFile))
        finally:
            if fle is not None and hasattr(fle, 'close'):
                fle.close()
        if self.loadFailed: return
        yield from self._stopTimesFrom(channels, bounds, fallback_epoch)


    def _stopTimesFrom(self, channels, bounds, fallback_epoch=None):
        """madteevee (imports fork, imports.77): loadStopTimes' answer per
        channel (moved out unchanged; scanStopTimes gives the same): from
        `bounds` ({channel id: (first start, last stop)}), (channel id, last
        stop), or the fallback (the local hour floor of the real clock unless
        given) for a channel without a parseable programme or whose guide
        starts after the fallback (with its WARNING line)."""
        if fallback_epoch is None: fallback_epoch = clock_helpers.local_floor(clock_helpers.now(), 60)
        for channel in channels:
            first, last = bounds.get(channel.get('id'), (None, None))
            self.log(' [%s] loadStopTimes first-start = %s, last-stop = %s, fallback = %s'%(channel.get('id'),first,last,fallback_epoch))
            if first is None:
                yield channel.get('id'), fallback_epoch
            elif first > fallback_epoch:
                self.log(' [%s] loadStopTimes, first start-time in the future, rebuilding channel from %s'%(channel.get('id'),epochTime(fallback_epoch).strftime(DTFORMAT)), xbmc.LOGWARNING)
                yield channel.get('id'), fallback_epoch
            else:
                yield channel.get('id'), last


    def hasProgrammes(self, channels: list=[], programmes: list=[], now_epoch=None):
        # madteevee (imports fork, imports.63): `now_epoch` is an epoch (default: the
        # local hour floor of the real clock, today's meaning on the real clock); a
        # channel has programmes while its last parseable stop is later than that.
        if not channels:   channels   = self.getChannels()
        if not programmes: programmes = self.getProgrammes()
        if now_epoch is None: now_epoch = clock_helpers.local_floor(clock_helpers.now(), 60)
        bounds = replay_helpers.guide_bounds(programmes, [channel.get('id') for channel in channels])
        for channel in channels:
            last  = bounds.get(channel.get('id'), (None, None))[1]
            valid = last is not None and last > now_epoch
            self.log('[%s] hasProgrammes, valid = %s'%(channel.get('id'),valid))
            yield channel.get('id'),valid


    def cleanString(self, text: str) -> str:
        if text == ', ' or not text: text = LANGUAGE(32020) #"Unavailable"
        return bytes(text,DEFAULT_ENCODING).decode(DEFAULT_ENCODING,'ignore')


    def cleanStations(self, programmes: list=[]):
        if not self.m3u is None:
            programs = dict(self.hasProgrammes(self.getChannels(),programmes))
            for id, hasProgram in programs.items():
                print('cleanStations',id, hasProgram)
                if id and not hasProgram:
                    self.m3u.delStation({'id':id})
                    self.delBroadcast({'id':id})
                    self.log('cleanStations, removing = %s; no programmes!'%(id))
        return programmes
        
        
    def cleanRecordings(self, programmes: list=[]):
        if not self.m3u is None:
            programs = dict(self.hasProgrammes(self.getRecordings(), programmes))
            for id, hasProgram in programs.items():
                print('cleanRecordings',id, hasProgram)
                if id and not hasProgram:
                    self.m3u.delRecording({'id':id})
                    self.delRecording({'id':id})
                    self.log('cleanRecordings, removing = %s; no programmes!'%(id))
        return programmes
        
        
    def cleanSelf(self, items: list=[], key: str='id', slug: str='@%s'%(PSEUDOTV_SLUG)) -> list: # remove (Non PseudoTV Live), key = {'id':channels,'channel':programmes}
        if not slug: return items
        # madteevee (imports fork): ownership ("is this one of ours?") goes
        # through globals.isOwnedID — same predicate used by m3u.cleanSelf so
        # the two writers cannot drift on what counts as ours. What stays here
        # is the FORMAT-LENGTH check: PseudoTV channels are 32-char hashes
        # (getChannelID), recordings are 16-char (getRecordID); the length
        # marker is how this writer tells them apart inside a single mixed
        # input list. Imports never produce recordings, so the recording
        # predicate intentionally rejects import suffixes.
        #
        # imports.59 (S2): `channels_known` is False when the channel list
        # can't be read (see _channelList). Every writer loads pseudotv.xml
        # through here, so rejecting every import entry on such a read
        # (unknown import ids) lost them -- kept replay history included -- at
        # the next save. Custom entries already failed open. Now that load
        # keeps every entry of ours as loaded: no cross-reference, no age trim.
        # `keep_days` ({channel id: days}) are the replay-history windows of
        # the live link-replay channels (replay_helpers.link_replay_days),
        # used by cleanProgrammes' age trim.
        # madteevee (imports fork, imports.77): the read of channels.json is
        # _channelList and the id checks are _guideIdRules (both moved out
        # unchanged, their lines included), so the guide scan (scanStopTimes)
        # takes the same programmes with the same rules.
        channels_known, import_slugs, live_channel_ids, keep_days = self._channelList(key)
        _id_ok_channel, _id_ok_recording = _guideIdRules(slug, channels_known, import_slugs, live_channel_ids)
        channels   = list([item for item in items if _id_ok_channel(item.get(key, ''))])
        recordings = list([item for item in items if _id_ok_recording(item.get(key, ''))])
        if key == 'id': #stations
            self.log('cleanSelf, slug = %s, import_slugs = %s, key = %s: returning channels = %s, recordings = %s'%(slug,sorted(import_slugs),key,len(channels),len(recordings)))
            return self.sortChannels(Globals._setDictLST(channels)), self.sortChannels(Globals._setDictLST(recordings))
        elif key == 'channel': #programmes
            # imports.59: no age trim while the channel list is unknown (S2);
            # otherwise the trim keeps linked history in its replay window (S10.4).
            if channels_known: kept = self.cleanProgrammes(channels, keep_days=keep_days)
            else:              kept = channels
            programmes = self.cleanStations(kept) +  self.cleanRecordings(recordings)
            self.log('cleanSelf, slug = %s, import_slugs = %s, key = %s: returning programmes = %s'%(slug,sorted(import_slugs),key,len(programmes)))
            return self.sortProgrammes(programmes)
        
        
    def _channelList(self, key: str):
        """madteevee (imports fork, imports.77): cleanSelf's read of the
        channel list, moved out unchanged (its lines still name cleanSelf) so
        that scanStopTimes applies the same rules: (channels_known,
        import_slugs, live_channel_ids, keep_days).
        - channels_known: False when the channel list can't be read -- the
          lookup raises, or channels.json comes back with no channels and no
          imports at all (FileAccess.getJSON returns {} on any read error);
          then live_channel_ids is None and keep_days {} (imports.59, S2: keep
          every entry of ours as loaded, no cross-reference, no age trim).
        - import_slugs: {'@<import id>'} of the imports in channels.json.
        - live_channel_ids: the ids of the switched-on channel records.
        - keep_days: {channel id: days} of the live link-replay channels
          (replay_helpers.link_replay_days), read for key 'channel' only."""
        channels_known = True
        keep_days = {}
        try:
            from channels import Channels as _C
            _chans = _C()
            _imports = _chans.getImports() or []
            _records = _chans.getChannels() or []
            import_slugs = {'@%s' % (i.get('id'),) for i in (_imports) if i.get('id')}
            # madteevee (imports fork, imports.15 / C#10 Follow-up E):
            # capture the live channel-id set from channels.json so cleanSelf
            # can drop XMLTV channels (and via the programmes branch, their
            # programmes) whose ids are no longer in channels.json.
            # Symmetric to M3U._verify (m3u.py:471-475) which already does
            # this for the M3U side. Without this cross-reference, Custom
            # channels deleted via the UI leave orphan channel + programme
            # entries in pseudotv.xml indefinitely (the operator-reported
            # bug for "Five Fingers of Death": M3U cleaned correctly, XML
            # carried the orphan + 181 programmes).
            # `None` on lookup failure → cross-reference disabled → falls
            # back to today's namespace+length filter (no regression).
            # imports.33: predicate tightened to `id-in-channels.json AND
            # enabled=True`. Without the enabled filter, disabled Custom
            # channels' <channel> elements and their programmes survive
            # cleanSelf-on-load — pvr.iptvsimple keeps showing stale EPG
            # for them. Symmetric with the parallel m3u.py:_verify change.
            live_channel_ids = {c.get('id') for c in (_records)
                                if c.get('id') and c.get('enabled', True)}
            if not _imports and not _records:
                channels_known = False
            elif key == 'channel':
                # One record at a time, so one odd record can't break the lookup.
                for _rec in _records:
                    try:
                        keep_days.update(replay_helpers.link_replay_days([_rec]))
                    except Exception as e:
                        self.log('cleanSelf, replay window skipped for one channel record: %s' % (e,), xbmc.LOGWARNING)
        except Exception as e:
            import_slugs = set()
            live_channel_ids = None
            channels_known = False
            self.log('cleanSelf, channel list lookup failed: %s' % (e,), xbmc.LOGERROR)
        if not channels_known:
            live_channel_ids = None
            keep_days = {}
            self.log('cleanSelf, key = %s: channel list unavailable -- keeping every entry as loaded '
                     '(no cross-reference, no age trim)' % (key,), xbmc.LOGERROR)
        return channels_known, import_slugs, live_channel_ids, keep_days


    def cleanChannels(self, channels: list=None, programmes: list=None, opt='PROGRAMMES') -> list: # remove stations with no guidedata
        # madteevee (imports fork, imports.78): the original project's version
        # (upstream 54f5a10b): keep the channels that have programmes, in the
        # order they come (_saveLocked passes them sorted), with one set lookup
        # each. The old list walked a set of the programmes' channel ids, so the
        # guide's channel order followed Python's string hashing, which differs
        # in every Kodi run: the same guide was written in another order after
        # each restart. A channel with no id is no longer kept (its programmes
        # can't be placed and are never written). No mutable defaults.
        if channels is None:   channels   = []
        if programmes is None: programmes = []
        station_ids = {program.get('channel') for program in programmes if program.get('channel')}
        tmpChannels = [channel for channel in channels if channel.get('id') in station_ids]
        self.log('cleanChannels [%s], before = %s, after = %s'%(opt,len(channels),len(tmpChannels)))
        return tmpChannels


    def cleanProgrammes(self, programmes: list=[], keep_days=None) -> list:
        # madteevee (imports fork, imports.63): every age test compares epochs from one
        # clock read: a programme is dropped when its parsed stop is more than Min_Days
        # before now. Before, the stop text was read without its offset and compared
        # with the slow clock (getUTCstamp), 1 h late for '+0100' shows.
        now_epoch = clock_helpers.now()
        cutoff    = now_epoch - MIN_GUIDEDAYS * 86400 #allow some old programmes to avoid empty cells
        holiday   = Seasonal().getHoliday()
        # imports.59 (S10.4): keep_days = {channel id: days} for the live
        # link-replay channels (cleanSelf, replay_helpers.link_replay_days).
        # A programme of such a channel that carries a replay link is kept
        # while its stop is within that many days; everything else follows
        # the Min_Days rule below. Movistar+'s guide export starts at its own
        # day's 00:00, so older linked shows exist only in this file.
        keep_days     = keep_days or {}
        # madteevee (imports fork, imports.77): the rule for one programme is
        # _programmeKept (it was the inner __filterProgrammes), shared with the
        # guide scan (scanStopTimes), so the two can't drift apart.
        tmpProgrammes = [program for program in programmes
                         if self._programmeKept(program, now_epoch, cutoff, holiday, keep_days)]
        self.log('cleanProgrammes, before = %s, after = %s'%(len(programmes),len(tmpProgrammes)))
        return tmpProgrammes


    def _programmeKept(self, program, now_epoch, cutoff, holiday, keep_days) -> bool:
        """madteevee (imports fork, imports.77): cleanProgrammes' rule for one
        programme (its inner __filterProgrammes, moved out unchanged; its lines
        keep their text): True when the load keeps `program`. `now_epoch` and
        `cutoff` (now less Min_Days) from one clock read, `holiday` the current
        holiday (Seasonal), `keep_days` {channel id: days} of the link-replay
        channels (never None). XMLTVS.scanStopTimes checks each scanned
        programme of a channel a load keeps with it."""
        # imports.59 (R2C-8): only our own Custom programmes carry the
        # citem payload (holiday rule) in their description; decoding it
        # unpickles data, so imported programmes are no longer decoded.
        channel = program.get('channel')
        if isinstance(channel, str) and channel.endswith('@%s' % (PSEUDOTV_SLUG)):
            citem    = Globals._decodePlot(program.get('desc',([{}],''))[0][0]).get('citem',{})
            seasonal = citem.get('rules',{}).get(800,{}).get('values',{}).get(0,[{}])[0].get('holiday',{})
        else:
            citem    = {}
            seasonal = {}
        stopTime = program.get('stop')
        if isinstance(stopTime, str): stopTime = stopTime.rstrip()
        if seasonal and seasonal.get('name',str(random.random())) != holiday.get('name'):
            self.log('[%s] cleanProgrammes, __filterProgrammes removing expired holiday (%s)'%(citem.get('id'),seasonal))
            return False
        # imports.59 (S1.4): a stop that isn't text (missing / None) is
        # unparseable -- kept, per the rule below, without calling the parser.
        if not isinstance(stopTime, str):
            return True
        stop_epoch = clock_helpers.xmltv_to_epoch(stopTime) # imports.63: parsed once, with its offset
        days = keep_days.get(channel) if isinstance(channel, str) else None
        if days:
            link = program.get('catchup-id')
            if isinstance(link, str) and link.strip():
                if stop_epoch is not None and stop_epoch >= now_epoch - days * 86400:
                    return True
        # madteevee (imports fork): treat an unparseable stop time as "keep
        # the programme" (safer than dropping it silently): imported guides
        # may use other formats. Before imports.63, strpTime's '' on failure
        # compared with a datetime crashed the add-on at startup once.
        if stop_epoch is None:
            return True
        if stop_epoch < cutoff:
            self.log('[%s] cleanProgrammes, __filterProgrammes removing expired programmes (%s)'%(citem.get('id'),stopTime))
            return False  # remove expired content, todo ignore "recordings" ie. media=True
        return True


    def sortChannels(self, channels: list=[]) -> list:
        try:    return sorted(channels, key=itemgetter('display-name'))
        except Exception: return channels
        

    def sortProgrammes(self, programmes: list=[]) -> list:
        # imports.59: one stable sort on (channel, start) -- the same order
        # as the previous sort-by-start-then-by-channel for valid data -- with
        # a None-safe key. It runs on every load and save: a programme
        # without a start used to make it return [] and empty the guide. The
        # result still goes into the same list object (as list.sort did); on
        # any other error that list is returned unchanged, since sorted()
        # builds a new list and the slice assignment never happens.
        try:
            programmes[:] = sorted(programmes, key=_programmeSortKey)
            self.log('sortProgrammes, programmes = %s'%(len(programmes)))
            return programmes
        except Exception as e:
            self.log("sortProgrammes, failed! %s"%(e), xbmc.LOGERROR)
            return programmes


    def getRecordings(self) -> list:
        self.log('getRecordings')
        return self.sortChannels(self.XMLTVDATA.get('recordings',[]))
                
                
    def getChannels(self) -> list:
        self.log('getChannels')
        return self.sortChannels(self.XMLTVDATA.get('channels',[]))
        
        
    def getProgrammes(self) -> list:
        self.log('getProgrammes')
        return self.sortProgrammes(self.XMLTVDATA.get('programmes',[]))


    def findChannel(self, citem: dict, channels: list=[]) -> tuple:
        if not channels: channels = self.getChannels()
        return tuple(next(((idx, eitem) for idx, eitem in enumerate(channels) if citem.get('id') == eitem.get('id',str(random.random()))),(None, {})))
        
        
    def findRecording(self, ritem: dict, recordings: list=[]) -> tuple:
        if not recordings: recordings = self.getRecordings()
        def __match(eitem):
            return ritem.get('id') == eitem.get('id',str(random.random())) or (ritem.get('name','').lower() == eitem.get('display-name')[0][0].lower())
        return tuple(next(((idx, eitem) for idx, eitem in enumerate(recordings) if __match(eitem)),(None, {})))


    def getProgramItem(self, citem: dict, fItem: dict) -> dict:
        ''' Convert fileItem to Programme (XMLTV) item '''
        item = {}
        item['channel']       = citem['id']
        item['radio']         = citem['radio']
        item['start']         = fItem['start']
        item['stop']          = fItem['stop']
        item['title']         = fItem['label']
        # madteevee: prepend smart-subs label to the visible description. Set by
        # the ForceSubtitles rule at BUILD_FILELIST_POST for smart-mode channels;
        # absent for legacy / always-on / always-off / non-smart channels.
        _ssl = fItem.get('smart_subs_label') or ''
        item['desc']          = ('[I]%s[/I]\n\n%s'%(_ssl, fItem['plot'])) if _ssl else fItem['plot']
        item['length']        = fItem['duration']
        item['sub-title']     = (fItem.get('episodetitle') or '')
        item['categories']    = (fItem.get('genre')        or ['Undefined'])[:5]#trim list to five
        item['type']          = fItem.get('type','video')
        item['new']           = int(fItem.get('playcount','1')) == 0
        
        item['thumb']                = Globals._getThumb(fItem,EPG_ARTWORK) #unify thumbnail by user preference
        fItem.get('art',{})['thumb'] = Globals._getThumb(fItem,{0:1,1:0}[EPG_ARTWORK]) #unify thumbnail artwork, opposite of EPG_Artwork
         
        if item['type'] == 'movie': item['date'] = (fItem.get('premiered')  or fItem.get('releasedate') or fItem.get('firstaired'))
        else:                       item['date'] = (fItem.get('firstaired') or fItem.get('releasedate') or fItem.get('premiered'))
        
        item['catchup-id']    = VOD_URL.format(addon=ADDON_ID,title=Globals._quoteString(item['title']),chid=Globals._quoteString(citem['id']),vid=(FileAccess._encodeString((fItem.get('originalfile') or fItem.get('file','')))),name=Globals._quoteString(citem['name']))
        fItem['catchup-id']   = item['catchup-id']
            
        if (item['type'] != 'movie' and ((fItem.get("season",0) > 0) and (fItem.get("episode",0) > 0))):
            item['episode-num'] = {'xmltv_ns':'%s.%s'%(fItem.get("season",1)-1,fItem.get("episode",1)-1), # todo support totaleps <episode-num system="xmltv_ns">..44/47</episode-num>https://github.com/kodi-pvr/pvr.iptvsimple/pull/884
                                   'onscreen':'S%sE%s'%(str(fItem.get("season",0)).zfill(2),str(fItem.get("episode",0)).zfill(2))}

        item['rating']      = cleanMPAA(fItem.get('mpaa') or 'NA')
        item['stars']       = (fItem.get('rating')        or '0')
        item['writer']      = fItem.get('writer',[])[:5]   #trim list to five
        item['director']    = fItem.get('director',[])[:5] #trim list to five
        item['actor']       = ['%s - %s'%(actor.get('name'),actor.get('role',LANGUAGE(32020))) for actor in fItem.get('cast',[])[:5] if actor.get('name')]
        
        fItem['citem']      = citem #channel item (stale data due to xmltv storage) use for reference
        item['fitem']       = fItem #raw kodi fileitem/listitem, contains citem both passed through 'plot' xmltv param.
        
        streamdetails = fItem.get('streamdetails',{})
        if streamdetails:
            item['subtitle'] = list(set([sub.get('language','')                    for sub in streamdetails.get('subtitle',[]) if sub.get('language')]))
            item['language'] = ', '.join(list(set([aud.get('language','')          for aud in streamdetails.get('audio',[])    if aud.get('language')])))
            item['audio']    = True if True in list(set([aud.get('codec','')       for aud in streamdetails.get('audio',[])    if aud.get('channels',0) >= 2])) else False
            item.setdefault('video',{})['aspect'] = list(set([vid.get('aspect','') for vid in streamdetails.get('video',[])    if vid.get('aspect','')]))
        return item


    def addRecording(self, ritem: dict, fitem: dict):
        self.log('addRecording = %s'%(ritem.get('id')))
        sitem = ({'id'           : ritem['id'],
                  'display-name' : [(self.cleanString(ritem['name']), LANG)],
                  'icon'         : [{'src':ritem['logo']}]})
                  
        self.log('addRecording, sitem = %s'%(sitem))
        try:              self.XMLTVDATA['recordings'][self.findRecording(ritem)[0]] = sitem # replace existing channel meta
        except Exception: self.XMLTVDATA['recordings'].append(sitem)

        fitem['start'] = clock_helpers.now() # imports.63: the real clock (getUTCstamp was 1-2 h in the past)
        fitem['stop']  = fitem['start'] + fitem['duration']
        if self.addProgram(ritem['id'],self.getProgramItem(ritem,fitem),encodeDESC=True):
            return True
        
    
    def addChannel(self, citem: dict) -> bool:
        mitem = ({'id'           : citem['id'],
                  'display-name' : [(self.cleanString(citem['name']), LANG)],
                  'icon'         : [{'src':citem['logo']}]})
                  
        self.log('addChannel, mitem = %s'%(mitem))
        # madteevee (imports fork, imports.61): look the channel up in the list being
        # updated. findChannel without a list searches getChannels(), a SORTED COPY;
        # after a save in the same build call the real list is in another order, so
        # the upsert replaced a different channel's element (whose guide was then
        # pruned as an orphan on the next save) and duplicated this one. imports.61
        # rebuilds keep the channel element, so every rebuild now takes this upsert.
        channels = self.XMLTVDATA.setdefault('channels', [])
        idx = self.findChannel(mitem, channels)[0]
        if idx is None: channels.append(mitem)
        else:           channels[idx] = mitem
        return True


    def addProgram(self, id: str, item: dict, encodeDESC: bool=True) -> bool:
        # madteevee: start/stop carry an explicit ' +HHMM' offset. Per the XMLTV
        # DTD a time WITHOUT an offset is UTC, and pvr.iptvsimple reads it that
        # way, so local digits alone showed every Custom channel's programmes
        # hours off ("broadcastnow" was a programme from offset-hours-ago, whose
        # plugin URL then played from frame 0). imports.63: each time carries the
        # offset in force at ITS OWN instant (clock_helpers.xmltv_time), not the
        # offset of the moment the guide is written: a programme written before
        # a change of summer time but airing after it was shown 1 h off.
        pitem = {'channel'     : id,
                 'category'    : [(self.cleanString(genre.replace(LANGUAGE(32105),'Undefined')),LANG) for genre in item['categories']],
                 'title'       : [(self.cleanString(item['title']), LANG)],
                 'desc'        : [(Globals._encodePlot(self.cleanString(item['desc']),item['fitem']), LANG) if encodeDESC else (self.cleanString(item['desc']), LANG)],
                 'stop'        : clock_helpers.xmltv_time(float(item['stop'])),
                 'start'       : clock_helpers.xmltv_time(float(item['start'])),
                 'icon'        : [{'src': Globals._toEpgIconURL(item['thumb'])}], # v.40: wrap image:// → Kodi /image/ proxy URL so iptvsimple accepts it
                 'length'      : {'units': 'seconds', 'length': str(item['length'])}}
                        
        if item.get('sub-title'):
            pitem['sub-title'] = [(self.cleanString(item['sub-title']), LANG)]

        if item.get('stars'):
            pitem['star-rating'] = [{'value': '%s/10'%(int(round(float(item['stars']))))}]
 
        if item.get('writer'):
            pitem.setdefault('credits',{})['writer'] = [self.cleanString(writer) for writer in item['writer']]
            
        if item.get('director'):
            pitem.setdefault('credits',{})['director'] = [self.cleanString(director) for director in item['director']]
            
        if item.get('actor'):
            pitem.setdefault('credits',{})['actor'] = [self.cleanString(actor) for actor in item['actor']]

        if item.get('catchup-id'):
            pitem['catchup-id'] = item['catchup-id']
            
        if item.get('date'):
            try: pitem['date'] = (strpTime(item['date'], '%Y-%m-%d')).strftime('%Y%m%d')
            except Exception: pass

        if item.get('new',False): 
            pitem['new'] = '' #write empty tag, tag == True
        
        rating = item.get('rating','NA')
        if rating != 'NA':
            if rating.lower().startswith('tv'): 
                pitem['rating'] = [{'system': 'VCHIP', 'value': rating}]
            else:  
                pitem['rating'] = [{'system': 'MPAA', 'value': rating}] #todo support international rating systems
            
        if item.get('episode-num'): 
            pitem['episode-num'] = [(item['episode-num'].get('xmltv_ns',''), 'xmltv_ns'),
                                    (item['episode-num'].get('onscreen',''), 'onscreen')]
            
        if item.get('audio',False):
            pitem['audio'] = [{'stereo': 'stereo'}]

        # if item.get('video',{}):
            # pitem['video'] = [{'aspect': item.get('video',{}).get('aspect')}]
        
        # if item.get('language',''):
            # pitem['language'] = [(item.get('language'), LANG)]
           
        # if item.get('subtitle',[]):
            # pitem['subtitles'] = [{'type': 'teletext', 'language': ('%s'%(sub), LANG)} for sub in item.get('subtitle',[])]
            
         ##### TODO #####
           # 'country'     : [('USA', LANG)],#todo
           # 'premiere': (u'Not really. Just testing', u'en'),
           
        self.log('addProgram = %s'%(pitem.get('channel')))
        self.XMLTVDATA['programmes'].append(pitem)
        return True


    def clrProgrammes(self, citem: dict) -> bool:
        self.XMLTVDATA['programmes'] = [program for program in self.XMLTVDATA['programmes'] if program.get('channel') != citem.get('id')]
        self.log('clrProgrammes, removing channel %s programmes' % citem.get('id'))
        return True


    def delBroadcast(self, citem: dict) -> bool:# remove single channel and all programmes from XMLTVDATA
        channels   = self.XMLTVDATA['channels']
        programmes = self.XMLTVDATA['programmes']
        self.XMLTVDATA['channels']   = list([channel for channel in channels if channel.get('id') != citem.get('id')])
        self.XMLTVDATA['programmes'] = list([program for program in programmes if program.get('channel') != citem.get('id')])
        self.log('delBroadcast, removing channel %s; channels: before = %s, after = %s; programmes: before = %s, after = %s'%(citem.get('id'),len(channels),len(self.XMLTVDATA['channels']),len(programmes),len(self.XMLTVDATA['programmes'])))
        return True


    def trimBroadcast(self, citem: dict, cut) -> bool:
        # madteevee (imports fork, imports.61): the rebuild of one channel keeps its
        # programmes that started before `cut` (epoch seconds), so they stay
        # replayable, and drops the rest (replay_helpers.split_for_rebuild).
        # delBroadcast (everything) stays for channel delete/disable. The channel
        # element is left in place; the Builder upserts it after a successful build.
        programmes, kept, removed = replay_helpers.split_for_rebuild(self.XMLTVDATA.get('programmes') or [], citem.get('id'), cut)
        self.XMLTVDATA['programmes'] = programmes
        self.log('[%s] trimBroadcast, cut %s: kept %s aired, removed %s'%(citem.get('id'), epochTime(cut).strftime(DTFORMAT), kept, removed), xbmc.LOGINFO)
        return True


    def resumeAfter(self, citem: dict, cut, floor=None):
        # madteevee (imports fork, imports.61 / imports.63): where a rebuilt channel's new
        # schedule starts: after the kept programme on air at `cut`; with nothing on air,
        # at the later of `floor` (default: `cut`) and its last kept stop
        # (replay_helpers.rebuild_resume). Builder._rebuildStart passes cut = the real now
        # and floor = the local hour floor.
        return replay_helpers.rebuild_resume(self.XMLTVDATA.get('programmes') or [], citem.get('id'), cut, floor)


    def delRecording(self, ritem: dict):
        self.log('[%s] delRecording'%((ritem.get('id') or ritem.get('label'))))
        recordings = self.XMLTVDATA['recordings']
        programmes = self.XMLTVDATA['programmes']
        idx, recording = self.findRecording(ritem)
        if idx is not None:
            self.XMLTVDATA['recordings'].pop(idx)
            if not ritem.get('id'): ritem['id'] = recording['id']
            self.XMLTVDATA['programmes'] = list([program for program in programmes if program.get('channel') != ritem.get('id')])
            return True
        
        
    def buildGenres(self, epggenres={}):
        def __parseGenres(plines):
            for line in plines:
                try:    
                    names = line.childNodes[0].data
                    items = names.split(' / ')
                    data  = {'genre':names,'name':names,'genreId':line.attributes['genreId'].value}
                    epggenres[names.lower()] = data
                    for item in items:
                        name = item.strip()
                        if name and not epggenres.get(name.lower()):
                            epgdata = data.copy()
                            epgdata['name'] = name
                            epggenres[name.lower()] = epgdata
                except Exception: continue
            self.log('buildGenres, __parseGenres: epggenres = %s'%(epggenres.keys())) #todo custom user color selector.
            return epggenres

        def __matchGenres(program):
            categories = [cat[0] for cat in program.get('category',[])]
            catcombo   = ' / '.join(categories)
            for category in categories:
                match = genres.get(category.lower())
                if match and not genres.get(catcombo.lower()):
                    genres[catcombo.lower()] = match
                    break
            
        def __getGenres(file=GENREFLE_DEFAULT):
            if FileAccess.exists(file):
                # madteevee (imports fork, imports.75): the whole file in one
                # read, then parsed. minidom's parse(file) reads 16 KB pieces,
                # and Kodi's File.read refuses a piece that ends inside an
                # accented letter (it decodes each piece strictly). The stream
                # closes the file on a parse error too.
                with FileAccess.stream(file, "r") as fle:
                    dom = parseString(fle.read())
                return __parseGenres(dom.getElementsByTagName('genre'))
            return {}
            
        try:
            doc  = Document()
            root = doc.createElement('genres')
            doc.appendChild(root)
            name = doc.createElement('name')
            name.appendChild(doc.createTextNode('%s'%(ADDON_NAME)))
            root.appendChild(name)
            
            genres = __getGenres()
            [__matchGenres(program) for program in self.XMLTVDATA.get('programmes',[])]
            epggenres = __getGenres(GENREFLEPATH)
            epggenres.update(dict(sorted(sorted(list(genres.items()), key=lambda v:v[1]['name']), key=lambda v:v[1]['genreId'])))
            for key in list(set(epggenres)):
                gen = doc.createElement('genre')
                gen.setAttribute('genreId',epggenres[key].get('genreId'))
                gen.appendChild(doc.createTextNode(key.title()))
                root.appendChild(gen)
            try:
                with FileLock(GENREFLEPATH):
                    xmlData = FileAccess.open(GENREFLEPATH, "w")
                    xmlData.write(doc.toprettyxml(indent='  ',encoding=DEFAULT_ENCODING))
                    xmlData.close()
                    return True
            except Exception as e: self.log("buildGenres failed! %s"%(e), xbmc.LOGERROR)
        except Exception as e: self.log("buildGenres failed! %s"%(e), xbmc.LOGERROR)