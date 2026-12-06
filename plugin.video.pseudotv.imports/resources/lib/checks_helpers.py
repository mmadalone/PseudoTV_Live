#   Copyright (C) 2025 Lunatixz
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

# madteevee (imports fork, imports.76): the guide check and the library check.
#
# The guide check: Tasks.chkQueTimer runs Tasks.chkChannels every
# Guide_Check_Interval hours (its timer 'chkGuides', host only) and when Kodi
# starts. Before, the guides were topped up only at the end of the library walk
# (every Library_Walk_Interval hours, 12 on the box), so a top-up that built
# nothing was not tried again for 12 hours: on 2026-12-06 one channel's guide
# ran out. A channel is due when its guide ends less than GUIDE_FILL_BUFFER_S
# (12 h) ahead, so a check at most every 6 hours tries a failed top-up again
# before the guide runs out: GUIDE_CHECK_MAX_H.
#
# The library check (Library_Check_Mode): 'when the library changes' (the
# default) walks the library about a minute after Kodi finishes a library scan
# or clean (services.Monitor.onScanFinished / onCleanFinished), when the user
# chooses Rebuild Library (utilities._runLibrary), and at service start only
# when library.json holds nothing, a scan is running or Kodi updates its library
# at start (Tasks.chkLibraryStart). 'On a timer' is the walk as before imports.76
# (at start, then every Library_Walk_Interval hours). The pending check is one
# Window(10000) property, LIBRARY_DUE_KEY, holding the epoch it is due at:
# Kodi's library callbacks run on the service's main thread inside its
# waitForAbort, so they only write it, and Tasks._chkLibraryCheck takes it on
# the queue's next pass of chkQueTimer.
#
# Import-light pure module (the kick_helpers / clock_helpers pattern): standard
# library and clock_helpers only, no Kodi modules, no I/O, Python 3.8 syntax.
# Every caller passes its own PROPERTIES object (kodi.Properties: setPropTimer /
# getPropTimer / clrPropTimer put the add-on id in front of the key), and the
# tests pass a fake.
import clock_helpers

# hours: the longest guide check interval (the settings slider's maximum);
# half of the guide's fill buffer, so a failed top-up gets one more try
GUIDE_CHECK_MAX_H = clock_helpers.GUIDE_FILL_BUFFER_S // 3600 // 2

# Library_Check_Mode's two values (settings.xml)
LIBRARY_ON_CHANGE = 0
LIBRARY_ON_TIMER  = 1

# seconds after the last library scan or clean before the walk: each event
# pushes it on, so a run of scans gives one walk after the last
LIBRARY_SETTLE_S = 60

# the pending library check: <ADDON_ID>.libraryCheck.due (through
# set/get/clrPropTimer) holds the epoch it is due at
LIBRARY_DUE_KEY = 'libraryCheck.due'

# the names of the queued jobs that build channels: Tasks.buildChannels (the
# batched top-up, args (channels, silent)) and Builder.buildChannels (a
# dashboard edit's job, args (channels, preview, silent)); both take the
# channel list first
BUILD_JOB_NAMES = ('buildChannels',)

# the autotune types of the music library, which Skip_Music_Library leaves out
# of the walk (Tasks.chkLibrary keeps its own copy of these two names)
LIBRARY_MUSIC_TYPES = ('Music Genres', 'Mixed Music')


def guide_check_seconds(value):
    """The guide check's interval in seconds for the setting's `value` (hours):
    1 to GUIDE_CHECK_MAX_H hours. A failed read (None), 0 or anything that is
    not a whole number gives 1 hour, the default; more than the maximum gives
    the maximum."""
    try: hours = int(value or 0)
    except (TypeError, ValueError): hours = 0
    if hours < 1: hours = 1
    return min(hours, GUIDE_CHECK_MAX_H) * 3600


def library_on_timer(mode):
    """True in 'On a timer' mode. Anything else, a failed read (None) too,
    counts as 'When the library changes', the default."""
    return not isinstance(mode, bool) and mode == LIBRARY_ON_TIMER


def library_event_counts(library, skip_music):
    """Whether a finished scan or clean of Kodi's `library` ('video' or 'music',
    as Kodi passes it to Monitor.onScanFinished / onCleanFinished) makes the
    library check due: the video library always, the music library only while
    Skip_Music_Library is off (a failed read, None, counts as off, as in
    Tasks.chkLibrary)."""
    kind = str(library or '').strip().lower()
    if kind == 'video': return True
    if kind == 'music': return not skip_music
    return False


def library_walk_types(types, skip_music):
    """The autotune types a library walk covers: `types` without the music ones
    while Skip_Music_Library is on (Tasks.chkLibrary's rule)."""
    if not skip_music: return list(types)
    return [kind for kind in types if kind not in LIBRARY_MUSIC_TYPES]


def mark_library_due(props, at):
    """The library check is due at epoch `at` (a later mark replaces an earlier
    one, so each scan or clean pushes the walk on). Returns `at` as stored."""
    at = int(at)
    props.setPropTimer(LIBRARY_DUE_KEY, at)
    return at


def library_due_at(props):
    """The epoch the library check is due at, or None when none is pending.
    Only a number counts: an empty property reads as False, which Python would
    otherwise compare as 0, the distant past."""
    value = props.getPropTimer(LIBRARY_DUE_KEY)
    if isinstance(value, bool) or not isinstance(value, (int, float)): return None
    return value


def take_library_due(props, now, scanning):
    """True once when the library check is due: a mark is set, `now` has
    reached it, and no library scan is running (`scanning()`, asked only then).
    The mark is cleared when taken. While a scan runs the mark stays, and the
    scan's end sets a later one."""
    due = library_due_at(props)
    if due is None or now < due: return False
    if scanning(): return False
    props.clrPropTimer(LIBRARY_DUE_KEY)
    return True


def queued_build_ids(packages):
    """The channel ids that already have a build waiting in the queue:
    `packages` are the waiting jobs, (func, args, kwargs) each
    (CustomQueue.waiting); a job counts when its function's name is in
    BUILD_JOB_NAMES, and its first argument is the channel list."""
    ids = set()
    for package in packages or ():
        try: func, args = package[0], package[1]
        except (TypeError, IndexError, KeyError): continue
        if getattr(func, '__name__', '') not in BUILD_JOB_NAMES or not args: continue
        channels = args[0]
        if not isinstance(channels, (list, tuple)): continue
        for citem in channels:
            if isinstance(citem, dict) and citem.get('id'): ids.add(citem['id'])
    return ids
