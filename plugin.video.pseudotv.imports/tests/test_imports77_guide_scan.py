# -*- coding: utf-8 -*-
"""imports.77: a cheaper hourly guide check.

The build filter (Tasks._filterChannelsNeedingBuild) runs at every guide check (each hour since imports.76), after a
library check, when a file is missing and when a build was interrupted. It loaded the whole guide (XMLTVS(): about
92 MB of Python data for the box's 44 MB pseudotv.xml) plus a second playlist, only to learn each channel's first
start and last stop (loadStopTimes). Now it loads the playlist once, makes an empty read-only guide copy
(XMLTVS(writable=False, m3u=..., load=False)) and asks it scanStopTimes: one streaming pass (xmltv.scan_guide) that
keeps no programme, takes only the programmes a load keeps (cleanSelf's id checks, xmltvs._guideIdRules, split out of
cleanSelf), checks each one with the load's own rules (XMLTVS._programmeKept, split out of cleanProgrammes; the
channel list read by XMLTVS._channelList, split out of cleanSelf) and keeps only each channel's first start and last
stop (replay_helpers.add_guide_bounds, split out of guide_bounds); the answer per channel is XMLTVS._stopTimesFrom,
split out of loadStopTimes.

Every test runs the REAL xmltv, XMLTVS and replay_helpers code, and the REAL filter and chkChannels compiled out of
tasks.py (the stubs can't import it), reading through kodi_faithful.FaithfulFile (Kodi 21.3's byte reads,
install_files). Stand-ins: the channel list (channels.Channels), the current holiday (xmltvs.Seasonal: the real one
depends on the date and a setting), the clock (clock_helpers.now, pinned) and the playlist. The generated guides are
seeded (the same guide every run). Each test named "Fails on imports.76" fails against 0f1698ed's code for the
reason given; each "Behaviour pin" holds on both.
"""
import calendar
import copy
import io
import random
import time
import tracemalloc
import types
from xml.sax.saxutils import escape, quoteattr

import pytest
import xbmc
import xbmcvfs

import channels as channels_mod
import clock_helpers
import constants
import filter_helpers
import globals as globals_mod
import loopguard_helpers
import replay_helpers
import xmltv as xmltv_mod
import xmltvs as xmltvs_mod
from fileaccess import FileAccess
from kodi_faithful import compile_method, install_files


SLUG     = '@PseudoTV_Live'
IMP      = 'imp77'
DAY      = 86400
HOUR     = 3600
MB       = 1024 * 1024
CHUNK    = 64 * 1024                                      # xmltv.GUIDE_READ_CHUNK
NOW      = calendar.timegm((2026, 12, 10, 17, 40, 12))   # the pinned clock
FALLBACK = NOW - NOW % HOUR                               # an explicit fallback (the filter passes its window's anchor)
HOLIDAY  = 'Test Winter Holiday'                          # the current holiday (the Seasonal stand-in)
OTHER    = 'Test Summer Holiday'
OFFSETS  = ('+0000', '+0100', '-0500', '+0530', '')       # '': no offset (read as UTC)
# Times no reader can parse: not 14 digits, an impossible month, a short offset, empty, the attribute left out.
BAD      = ('garbage', '2026121', '20261310250000 +0100', '20261210120000 +01', '', None)
LETTERS  = 'Café €5 \U0001f3ac'
SEEDS    = (3, 17, 29, 41, 53, 67, 79, 97)
FEW      = (3, 17, 29)                                    # the fail-open cases: three of SEEDS
MIN_DAYS = (1, 3)


class Log(object):
    """log(msg, level) recorded."""

    def __init__(self):
        self.lines = []

    def __call__(self, msg, level=xbmc.LOGDEBUG):
        self.lines.append((msg, level))

    def at(self, level, needle=''):
        return [m for m, lvl in self.lines if lvl == level and needle in m]


class Playlist(object):
    """A guide copy's playlist (XMLTVS.m3u): a load must remove no station or recording."""

    def __init__(self, *args, **kwargs):
        self.calls = []

    def delStation(self, item):
        self.calls.append(('delStation', item.get('id')))

    def delRecording(self, item):
        self.calls.append(('delRecording', item.get('id')))


class _Seasonal(object):
    """xmltvs.Seasonal: the current holiday is HOLIDAY."""

    def __init__(self, *args, **kwargs):
        pass

    def getHoliday(self, *args, **kwargs):
        return {'name': HOLIDAY}


@pytest.fixture(autouse=True)
def world(monkeypatch):
    """Every test: the once-per-session memories start empty (the guide's ERROR lines, the payload refusal line),
    the clock reads NOW, the current holiday is HOLIDAY, Min_Days is 1, and XMLTVS' and xmltv's lines are recorded
    (world.guide, world.xmltv)."""
    monkeypatch.setattr(xmltv_mod, '_READ_ERRORS', loopguard_helpers.Failures())
    monkeypatch.setattr(FileAccess, '_plainRefusalLogged', False)
    monkeypatch.setattr(clock_helpers, 'now', lambda: float(NOW))
    monkeypatch.setattr(xmltvs_mod, 'Seasonal', _Seasonal)
    monkeypatch.setattr(xmltvs_mod, 'MIN_GUIDEDAYS', 1)
    logs = types.SimpleNamespace(guide=Log(), xmltv=Log())
    monkeypatch.setattr(xmltvs_mod.XMLTVS, 'log', lambda self, msg, level=xbmc.LOGDEBUG: logs.guide(msg, level))
    monkeypatch.setattr(xmltv_mod, 'log', logs.xmltv)
    return logs


def _channel_list(monkeypatch, records=(), imports=(IMP,), lookup='ok'):
    """channels.Channels for the guide's channel list read (XMLTVS._channelList / cleanSelf): these records and
    imports; lookup 'raises' (the read fails) or 'empty' (channels.json read as {}: no channel, no import)."""
    class _Channels(object):
        def __init__(self, *args, **kwargs):
            if lookup == 'raises': raise RuntimeError('channels.json lookup failed')

        def getChannels(self):
            return [] if lookup == 'empty' else copy.deepcopy(list(records))

        def getImports(self):
            return [] if lookup == 'empty' else [{'id': iid} for iid in imports]
    monkeypatch.setattr(channels_mod, 'Channels', _Channels)


# ================================================================ generated guides

def _stamp(epoch, offset='+0000'):
    """An XMLTV time for `epoch`, written in `offset` ('' : no offset)."""
    shift = 0
    if offset:
        shift = (int(offset[1:3]) * HOUR + int(offset[3:5]) * 60) * (1 if offset[0] == '+' else -1)
    return time.strftime('%Y%m%d%H%M%S', time.gmtime(epoch + shift)) + (' ' + offset if offset else '')


def _holiday_desc(cid, name):
    """A description carrying a channel's rule-800 holiday, as the Builder writes it (Globals._encodePlot): `name`
    the holiday's name; None a holiday without a name; '' an empty holiday (no rule)."""
    holiday = {'name': name} if name else ({'start': '12-01'} if name is None else {})
    citem = {'id': cid, 'rules': {800: {'values': {0: [{'holiday': holiday}]}}}}
    return globals_mod.Globals._encodePlot('Plot %s' % LETTERS, {'citem': citem})


def _raising_desc(cid):
    """A description carrying a rule-800 payload whose holiday check raises (its values list is empty: IndexError in
    _programmeKept), as an odd leftover programme might."""
    citem = {'id': cid, 'rules': {800: {'values': {0: []}}}}
    return globals_mod.Globals._encodePlot('Plot', {'citem': citem})


def _programme(cid, start, stop, link='', desc=None, title='Show'):
    """One <programme>: a None start, stop or channel leaves that attribute out."""
    attrs = []
    for key, value in (('start', start), ('stop', stop), ('channel', cid)):
        if value is not None: attrs.append('%s=%s' % (key, quoteattr(value)))
    attrs.append('catchup-id=%s' % quoteattr(link))
    body = '  <title lang="es">%s %s</title>\n' % (escape(title), LETTERS)
    if desc is not None: body += '  <desc lang="es">%s</desc>\n' % escape(desc)
    return '<programme %s>\n%s</programme>\n' % (' '.join(attrs), body)


def _document(channel_ids, programmes):
    chans = ''.join('<channel id=%s>\n  <display-name lang="es">%s</display-name>\n  <icon src="logo.png" />\n'
                    '</channel>\n' % (quoteattr(cid), escape(cid)) for cid in channel_ids)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<tv date="20261210000000" generator-info-name="Gen %s">\n%s%s'
            '</tv>\n' % (escape(LETTERS), chans, ''.join(programmes))).encode('utf-8')


def _custom_id(rng):
    return '%032x' % rng.getrandbits(128) + SLUG


class _Channel(object):
    """One generated channel: its record (channels.json), its programmes' texts and, for each programme of it, (start,
    stop, dropped by the load's rules) in epochs (None where the text can't be parsed). `in_json`: its record is in
    channels.json; `load`: what a load does with its programmes by their channel's id (cleanSelf's id checks, before
    any rule): 'checked' (kept, then the rules), 'as-is' (a recording: kept, no rule) or 'dropped'."""
    in_json = True
    load    = 'checked'

    def __init__(self, cid, kind, record):
        self.cid, self.kind, self.record, self.texts, self.entries = cid, kind, record, [], []

    def add(self, rng, start, stop, dropped=False, link='', desc=None, bad_start=False, bad_stop=False):
        start_text = rng.choice(BAD) if bad_start else _stamp(start, rng.choice(OFFSETS))
        stop_text  = rng.choice(BAD) if bad_stop else _stamp(stop, rng.choice(OFFSETS))
        self.texts.append(_programme(self.cid, start_text, stop_text, link=link, desc=desc))
        self.entries.append((None if bad_start else start, None if bad_stop else stop, dropped))
        return stop

    def forward(self, rng, start, until, gaps=0.0, **kw):
        """Programmes back to back (some gaps) from `start` until one ends after `until`; the last stop."""
        at = start
        while True:
            stop = self.add(rng, at, at + rng.choice((15, 30, 45, 60, 90, 120, 180)) * 60, **kw)
            if stop > until: return stop
            at = stop + (rng.choice((5, 30, 120)) * 60 if rng.random() < gaps else 0)

    def backward(self, rng, end, count, **kw):
        """`count` programmes back to back ending at `end`; the first start."""
        stop = end
        for _n in range(count):
            start = stop - rng.choice((15, 30, 45, 60, 90, 120, 180)) * 60
            self.add(rng, start, stop, **kw)
            stop = start
        return stop

    def expect(self, fallback, rules=True):
        """The stop time a load gives this channel, worked out from how it was built: the programmes whose start and
        stop both parse and that the rules keep (all of them with rules=False: the channel list can't be read); the
        fallback when there is none or the first starts after it."""
        kept = [(s, e) for s, e, dropped in self.entries if s is not None and e is not None and not (rules and dropped)]
        if not kept: return fallback
        first, last = min(s for s, _e in kept), max(e for _s, e in kept)
        return fallback if first > fallback else last


def _custom_record(cid, n):
    return {'id': cid, 'type': 'TV Genres', 'number': n, 'name': 'Canal %d' % n, 'enabled': True,
            'path': ['canal%d.xsp' % n]}


def _import_record(rng, cid, n, days=None):
    """An import channel's record; `days`: its replay needs per-show links, kept `days` days (catch-up 'vod' with
    no source, or a source holding {catchup-id}; '' days means the most, 7)."""
    rec = {'id': cid, 'type': 'import', 'number': n, 'name': 'Canal %d' % n, 'enabled': True}
    if days is not None:
        if rng.random() < 0.5: rec.update({'catchup': 'vod'})
        else:                  rec.update({'catchup': 'default', 'catchup-source': 'replay/{catchup-id}'})
        rec['catchup-days'] = '' if days == replay_helpers.REPLAY_HISTORY_MAX_DAYS and rng.random() < 0.5 else str(days)
    elif rng.random() < 0.5:
        rec.update({'catchup': 'default', 'catchup-source': 'replay/{start}'})   # replay, but not by links
    return rec


# Each kind of channel the guides hold. RULED: the kinds whose answer depends on a rule of the load (without the
# rules it differs), so a rule left out changes it.
KINDS = ('fresh', 'gaps', 'offsets', 'future', 'empty', 'aired', 'aired+future', 'holiday-other', 'holiday-nameless',
         'holiday-current', 'holiday-last', 'linked', 'linked-outside', 'linked-unlisted', 'unparseable',
         'payload-on-import', 'edge', 'edge-aired')
RULED = ('aired', 'aired+future', 'holiday-other', 'holiday-nameless', 'holiday-last', 'linked', 'linked-outside',
         'linked-unlisted', 'edge-aired')


def _fresh_desc(rng, cid):
    """A kept programme's description: none, plain, or a payload the holiday rule keeps."""
    return rng.choice((None, 'Plain plot', _holiday_desc(cid, HOLIDAY), _holiday_desc(cid, '')))


def _build(rng, kind, n, min_days):
    """One channel of `kind`, number n."""
    cutoff = NOW - min_days * DAY
    custom = kind.startswith('holiday') or (kind in ('fresh', 'gaps', 'offsets', 'future', 'aired', 'aired+future',
                                                     'unparseable', 'empty', 'edge', 'edge-aired')
                                            and rng.random() < 0.5)
    days = None
    if kind in ('linked', 'linked-outside'):
        days = rng.randint(min_days + 1, replay_helpers.REPLAY_HISTORY_MAX_DAYS)
    cid = _custom_id(rng) if custom else 'ch%d-%d@%s' % (n, rng.getrandbits(16), IMP)
    ch = _Channel(cid, kind, _custom_record(cid, n) if custom else _import_record(rng, cid, n, days))
    later = FALLBACK + rng.randint(2, 30) * HOUR

    def desc(r):
        return _fresh_desc(r, cid) if custom else r.choice((None, 'Plain plot'))
    if kind in ('fresh', 'gaps', 'offsets'):
        ch.forward(rng, FALLBACK - rng.randint(1, 20) * HOUR, later, gaps=0.5 if kind == 'gaps' else 0.0,
                   desc=desc(rng))
        if kind == 'offsets':   # programmes whose text order is not their time order
            ch.add(rng, FALLBACK - 3 * HOUR, FALLBACK + 31 * HOUR)
    elif kind == 'future':
        start = FALLBACK + rng.randint(1, 600) * 60
        ch.forward(rng, start, start + rng.randint(1, 48) * HOUR, desc=desc(rng))
    elif kind in ('aired', 'aired+future'):
        ch.backward(rng, cutoff - rng.randint(1, 30) * HOUR, rng.randint(1, 8), dropped=True,
                    link=rng.choice(('', 'show-1')), desc=desc(rng))
        if kind == 'aired+future':
            start = FALLBACK + rng.randint(1, 600) * 60
            ch.forward(rng, start, start + rng.randint(1, 48) * HOUR, desc=desc(rng))
    elif kind in ('holiday-other', 'holiday-nameless', 'holiday-current'):
        name = {'holiday-other': OTHER, 'holiday-nameless': None, 'holiday-current': HOLIDAY}[kind]
        last = ch.forward(rng, FALLBACK - rng.randint(1, 12) * HOUR, FALLBACK - 1, dropped=kind != 'holiday-current',
                          desc=_holiday_desc(cid, name))
        ch.forward(rng, max(last, FALLBACK + rng.randint(1, 30) * 60), later, desc='Plain plot')
    elif kind == 'holiday-last':
        last = ch.forward(rng, FALLBACK - rng.randint(1, 20) * HOUR, later, desc=desc(rng))
        ch.add(rng, last, last + rng.randint(1, 6) * HOUR, dropped=True, desc=_holiday_desc(cid, OTHER))
    elif kind == 'linked':
        end = cutoff - rng.randint(4, 6) * HOUR
        start = ch.backward(rng, end, rng.randint(2, 5), link='show-%d' % n, desc=desc(rng))
        ch.add(rng, end, end + rng.randint(1, 3) * HOUR, dropped=True, link=rng.choice(('', '   ')))   # blank link
        older = NOW - days * DAY - rng.randint(1, 30) * HOUR                                             # past its window
        ch.add(rng, older - HOUR, older, dropped=True, link='show-old')
        assert start >= NOW - days * DAY
    elif kind == 'linked-outside':
        ch.backward(rng, NOW - days * DAY - rng.randint(1, 30) * HOUR, rng.randint(1, 5), dropped=True,
                    link='show-%d' % n)
    elif kind == 'linked-unlisted':   # linked, but the channel's replay is not by links: the Min_Days rule
        ch.backward(rng, cutoff - rng.randint(1, 30) * HOUR, rng.randint(1, 5), dropped=True, link='show-%d' % n)
    elif kind == 'unparseable':
        last = ch.forward(rng, FALLBACK - rng.randint(1, 20) * HOUR, later, desc=desc(rng))
        ch.add(rng, last + HOUR, last + 40 * HOUR, bad_start=True)                 # would end later: not counted
        ch.add(rng, FALLBACK - 30 * HOUR, last + 50 * HOUR, bad_stop=True)         # would start earlier / end later
        ch.add(rng, cutoff - 50 * HOUR, cutoff - 49 * HOUR, bad_start=True, bad_stop=True)
    elif kind == 'payload-on-import':  # a holiday payload on an imported channel: never decoded, kept
        ch.forward(rng, FALLBACK - rng.randint(1, 20) * HOUR, later, desc=_holiday_desc(cid, OTHER))
    elif kind == 'edge':               # its only programme ends exactly at the age cut: kept
        ch.add(rng, cutoff - rng.randint(1, 3) * HOUR, cutoff, desc=desc(rng))
    elif kind == 'edge-aired':         # its only programme ends one second before the age cut: dropped
        ch.add(rng, cutoff - rng.randint(1, 3) * HOUR, cutoff - 1, dropped=True, desc=desc(rng))
    elif kind != 'empty':
        raise AssertionError(kind)
    return ch


def _noise(rng, n):
    """A channel of random programmes (any time from 10 days ago to 3 days ahead, any payload, link or bad time);
    its answer is only compared between the scan and a full load."""
    custom = rng.random() < 0.5
    cid = _custom_id(rng) if custom else 'nz%d-%d@%s' % (n, rng.getrandbits(16), IMP)
    days = rng.choice((None, 1, 2, 3, 5, 7)) if not custom else None
    ch = _Channel(cid, 'noise', _custom_record(cid, n) if custom else _import_record(rng, cid, n, days))
    for _n in range(rng.randint(0, 40)):
        start = NOW + rng.randint(-10 * DAY, 3 * DAY)
        name = rng.choice((HOLIDAY, OTHER, None, ''))
        desc = rng.choice((None, 'Plain plot', _holiday_desc(cid, name)))
        ch.add(rng, start, start + rng.randint(1, 240) * 60, link=rng.choice(('', ' ', 'show-x')), desc=desc,
               bad_start=rng.random() < 0.05, bad_stop=rng.random() < 0.05)
    return ch


def _strays(rng, n, min_days):
    """imports.77 (review): the channels a load treats by their id alone (cleanSelf's id checks, xmltvs._guideIdRules,
    before any rule), each asked about too. A load drops the programmes of: an own and an imported channel switched
    off in channels.json (the own one's leftover programmes include one whose holiday check raises), an imported one
    no longer in channels.json, one of an import that is not in channels.json, an own one with a hand-made id (not the
    32-character form) and a foreign one; so each gets the fallback. It keeps a recording's programmes (16 characters,
    not in channels.json) as they are: aired ones and holiday payloads included."""
    cutoff, later = NOW - min_days * DAY, FALLBACK + rng.randint(2, 30) * HOUR
    out = []

    def stray(cid, kind, record, in_json, load, desc):
        ch = _Channel(cid, kind, record)
        ch.in_json, ch.load = in_json, load
        if load == 'dropped': ch.forward(rng, FALLBACK - rng.randint(1, 20) * HOUR, later, desc=desc)
        out.append(ch)
        return ch
    cid = _custom_id(rng)
    off = stray(cid, 'stray-off', dict(_custom_record(cid, n), enabled=False), True, 'dropped', _fresh_desc(rng, cid))
    off.add(rng, FALLBACK - 3 * HOUR, FALLBACK + 40 * HOUR, desc=_raising_desc(cid))
    cid = 'off%d@%s' % (n, IMP)
    stray(cid, 'stray-off-import', dict(_import_record(rng, cid, n + 1), enabled=False), True, 'dropped', 'Plain plot')
    stray('gone%d@%s' % (n, IMP), 'stray-gone', {'id': 'gone%d@%s' % (n, IMP), 'type': 'import', 'enabled': True},
          False, 'dropped', None)
    cid = 'ch%d@otherimp' % (n,)
    stray(cid, 'stray-unknown-import', _import_record(rng, cid, n + 3), True, 'dropped', 'Plain plot')
    cid = 'canal-casero-%d%s' % (n, SLUG)
    stray(cid, 'stray-handmade', _custom_record(cid, n + 4), True, 'dropped', _fresh_desc(rng, cid))
    stray('foreign%d.tv' % (n,), 'stray-foreign', {'id': 'foreign%d.tv' % (n,), 'type': 'import', 'enabled': True},
          False, 'dropped', None)
    cid = '%016x' % rng.getrandbits(64) + SLUG
    rec = stray(cid, 'stray-recording', {'id': cid, 'type': 'Recordings', 'enabled': True}, False, 'as-is', None)
    rec.backward(rng, cutoff - rng.randint(1, 30) * HOUR, rng.randint(1, 4), dropped=True)
    start = FALLBACK + rng.randint(1, 5) * HOUR
    rec.add(rng, start, start + rng.randint(1, 4) * HOUR, dropped=True, desc=_holiday_desc(cid, OTHER))
    return out


def _world(seed, min_days):
    """A seeded guide: one channel of each kind, a few of random noise, the strays (_strays), and programmes of a
    channel nobody asks about and without a channel attribute, all shuffled. Returns (the file's bytes, the generated
    channels in the filter's order)."""
    rng = random.Random(seed)
    chans = [_build(rng, kind, n, min_days) for n, kind in enumerate(KINDS)]
    chans += [_noise(rng, len(KINDS) + n) for n in range(rng.randint(3, 6))]
    chans += _strays(rng, len(chans), min_days)
    texts = [t for ch in chans for t in ch.texts]
    for cid in ('unasked@%s' % IMP, None):
        for _n in range(rng.randint(1, 6)):
            start = NOW + rng.randint(-2 * DAY, 2 * DAY)
            texts.append(_programme(cid, _stamp(start), _stamp(start + 30 * DAY), link='x'))
    rng.shuffle(texts)
    rng.shuffle(chans)
    listed = [ch.cid for ch in chans if rng.random() < 0.7] + ['unasked@%s' % IMP]
    return _document(listed, texts), chans


def _json(chans):
    """The records of channels.json: the generated channels' but the strays' that are not in it."""
    return [ch.record for ch in chans if ch.in_json]


def _write(tmp_path, content, name='pseudotv.xml'):
    path = tmp_path / name
    path.write_bytes(content)
    return path


def _full(path, channels, fallback):
    """A full load's answer (today's filter): XMLTVS() then loadStopTimes."""
    guide = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=Playlist())
    return guide, dict(guide.loadStopTimes(channels, fallback_epoch=fallback))


def _scan(path, channels, fallback):
    """The scan's answer: XMLTVS(load=False) then scanStopTimes."""
    guide = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=Playlist(), load=False)
    return guide, dict(guide.scanStopTimes(channels, fallback_epoch=fallback))


def _guide_handles(opened, path):
    return [f for f in opened if f.path == str(path)]


# ================================================================ the scan gives what a full load gives

@pytest.mark.parametrize('min_days', MIN_DAYS)
@pytest.mark.parametrize('seed', SEEDS)
def test_the_scan_gives_what_a_full_load_gives(monkeypatch, tmp_path, world, seed, min_days):
    """THE EQUIVALENCE. On seeded generated guides (one channel of each kind: fresh, gaps, offsets, a guide that
    starts later, empty, aired, holiday payloads current / other / without a name / on the last show, linked replay
    inside and outside the window and on a channel whose replay is not by links, unparseable times, a payload on an
    imported channel, a programme ending exactly at the age cut and one a second before it; random noise; the strays
    a load treats by their id alone (switched off, deleted, of an unknown import, a hand-made id, a foreign one, a
    recording); channels not asked about), scanStopTimes gives exactly what loadStopTimes gives after a full load, with
    the fallback given or the default one. It reads the file once, in pieces, keeps no programme and marks nothing.
    Fails on imports.76: there is no scanStopTimes."""
    monkeypatch.setattr(xmltvs_mod, 'MIN_GUIDEDAYS', min_days)
    content, chans = _world(seed, min_days)
    path = _write(tmp_path, content)
    _channel_list(monkeypatch, _json(chans))
    channels = [ch.record for ch in chans]
    opened = install_files(monkeypatch, xbmcvfs)
    for fallback in (FALLBACK, None):
        full, want = _full(path, channels, fallback)
        before = len(opened)
        scan, got = _scan(path, channels, fallback)
        assert got == want, sorted((cid, got.get(cid), want.get(cid)) for cid in set(got) | set(want)
                                   if got.get(cid) != want.get(cid))
        assert sorted(got) == sorted(ch.cid for ch in chans)
        assert full.loadFailed is False and scan.loadFailed is False
        assert scan.XMLTVDATA['programmes'] == [] and scan.XMLTVDATA['channels'] == []
        handles = _guide_handles(opened[before:], path)
        assert len(handles) == 1 and handles[0].closed
        assert [asked for asked, _given in handles[0].reads] == [CHUNK] * len(handles[0].reads)
        assert sum(given for _asked, given in handles[0].reads) == len(content)
    assert world.xmltv.at(xbmc.LOGERROR) == [] and world.guide.at(xbmc.LOGERROR) == []


@pytest.mark.parametrize('min_days', MIN_DAYS)
@pytest.mark.parametrize('seed', SEEDS)
def test_a_full_load_gives_the_stop_times_the_rules_give(monkeypatch, tmp_path, world, seed, min_days):
    """Behaviour pin: what the filter has always answered. After a full load, loadStopTimes gives each generated
    channel the stop worked out from how it was built (the Min_Days age cut, the holiday rule of our Custom
    programmes, the replay window of link-replay channels, unparseable times not counted, the fallback for a
    channel with none left or whose guide starts after it). Each rule decides some answers: without the rules
    every RULED kind's answer would differ. The strays: a load drops the programmes of a channel by its id alone
    (switched off, deleted, an unknown import, a hand-made id, a foreign one: the fallback, though their guides reach
    further), and keeps a recording's as they are (no rule: its aired and holiday programmes count)."""
    monkeypatch.setattr(xmltvs_mod, 'MIN_GUIDEDAYS', min_days)
    content, chans = _world(seed, min_days)
    path = _write(tmp_path, content)
    _channel_list(monkeypatch, _json(chans))
    install_files(monkeypatch, xbmcvfs)
    _guide, want = _full(path, [ch.record for ch in chans], FALLBACK)
    assert len([ch for ch in chans if ch.load == 'dropped']) == 6 and [ch.load for ch in chans].count('as-is') == 1
    for ch in chans:
        if ch.load == 'dropped':
            assert want[ch.cid] == FALLBACK != ch.expect(FALLBACK, rules=False), (ch.kind, ch.cid)
            continue
        if ch.load == 'as-is':
            assert want[ch.cid] == ch.expect(FALLBACK, rules=False) != ch.expect(FALLBACK), (ch.kind, ch.cid)
            continue
        if ch.kind == 'noise': continue
        assert want[ch.cid] == ch.expect(FALLBACK), (ch.kind, ch.cid)
        if ch.kind in RULED: assert ch.expect(FALLBACK) != ch.expect(FALLBACK, rules=False), ch.kind
    assert 'future' in [ch.kind for ch in chans] and world.guide.at(xbmc.LOGWARNING, 'first start-time in the future')
    assert world.guide.at(xbmc.LOGDEBUG, 'removing expired holiday')
    assert world.guide.at(xbmc.LOGDEBUG, 'removing expired programmes')


@pytest.mark.parametrize('lookup', ['raises', 'empty'])
@pytest.mark.parametrize('seed', FEW)
def test_with_the_channel_list_unreadable_the_scan_keeps_everything_as_a_load_does(monkeypatch, tmp_path, world,
                                                                                    seed, lookup):
    """cleanSelf's fail-open rule: while channels.json can't be read (the lookup raises, or it reads as no channel
    and no import) a load keeps every programme of ours as it is: no age cut, no holiday rule. The scan follows it,
    and its answers are those of the rules switched off (the RULED kinds' answers change). Fails on imports.76:
    there is no scanStopTimes."""
    content, chans = _world(seed, 1)
    path = _write(tmp_path, content)
    _channel_list(monkeypatch, _json(chans), lookup=lookup)
    channels = [ch.record for ch in chans]
    install_files(monkeypatch, xbmcvfs)
    _full_guide, want = _full(path, channels, FALLBACK)
    scan, got = _scan(path, channels, FALLBACK)
    assert got == want and scan.loadFailed is False
    for ch in chans:
        if ch.kind != 'noise' and ch.load == 'checked':
            assert got[ch.cid] == ch.expect(FALLBACK, rules=False), (ch.kind, ch.cid)
    unavailable = world.guide.at(xbmc.LOGERROR, 'channel list unavailable -- keeping every entry as loaded')
    assert unavailable[-1] == ('cleanSelf, key = channel: channel list unavailable -- keeping every entry as loaded '
                               '(no cross-reference, no age trim)')


def test_the_scan_converts_only_the_programmes_of_the_channels_asked_for(monkeypatch, tmp_path):
    """A programme of a channel the filter does not ask about is let go unconverted (wanted), and every converted
    programme is handed on, never kept. Fails on imports.76: there is no scanStopTimes."""
    content, chans = _world(SEEDS[0], 1)
    path = _write(tmp_path, content)
    asked = [ch for ch in chans if ch.kind in ('fresh', 'holiday-last')]
    _channel_list(monkeypatch, _json(chans))
    install_files(monkeypatch, xbmcvfs)
    converted = []
    real = xmltv_mod.elem_to_programme

    def spy(elem):
        converted.append(elem.get('channel'))
        return real(elem)
    monkeypatch.setattr(xmltv_mod, 'elem_to_programme', spy)
    _guide, got = _scan(path, [ch.record for ch in asked], FALLBACK)
    assert sorted(converted) == sorted(ch.cid for ch in asked for _t in ch.texts)
    assert got == {ch.cid: ch.expect(FALLBACK) for ch in asked}


def test_a_switched_off_channel_gets_what_a_load_gives_it(monkeypatch, tmp_path, world):
    """imports.77 (review): cleanSelf's cross-reference applies to the scan too (xmltvs._guideIdRules). A load drops
    the programmes of a channel that is switched off (or no longer in channels.json) before any rule looks at them,
    so loadStopTimes gives it the fallback; so does the scan, and it never checks them either: a leftover programme
    of it whose holiday check raises fails neither (it failed the scan, every hour, where a load did not). Fails on
    imports.76: there is no scanStopTimes."""
    rng = random.Random(5)
    on, off = _build(rng, 'fresh', 1, 1), _build(rng, 'fresh', 2, 1)
    off.record['enabled'] = False
    off.add(rng, FALLBACK - HOUR, FALLBACK + 50 * HOUR, desc=_raising_desc(off.cid))
    path = _write(tmp_path, _document([on.cid, off.cid], on.texts + off.texts))
    _channel_list(monkeypatch, [on.record, off.record])
    install_files(monkeypatch, xbmcvfs)
    full, want = _full(path, [on.record, off.record], FALLBACK)
    scan, got = _scan(path, [on.record, off.record], FALLBACK)
    assert got == want == {on.cid: on.expect(FALLBACK), off.cid: FALLBACK} and off.expect(FALLBACK) > FALLBACK
    assert full.loadFailed is False and scan.loadFailed is False
    assert world.xmltv.at(xbmc.LOGERROR) == [] and world.guide.at(xbmc.LOGERROR) == []


# ================================================================ the memory of one scan

def _big_guide(target, ids):
    """A generated guide of at least `target` bytes: the channels `ids`, programmes every 30 minutes from 2 days ago
    with a long description (about 6 KB each; the box's are about 1.6 KB: fewer, longer programmes keep the full
    load's part of this test short), a holiday payload on one Custom programme in four, credits, categories and a
    rating; letters of two to four bytes. Returns (its bytes, the number of programmes)."""
    words = ('una historia de verano con amigos que viajan al norte y encuentran %s en cada pueblo ' % (LETTERS,)) * 64
    parts, size, n = [], 0, 0
    base = NOW - 2 * DAY
    while size < target:
        cid = ids[n % len(ids)]
        start = base + (n // len(ids)) * 1800
        desc = _holiday_desc(cid, HOLIDAY) + ' ' + words if cid.endswith(SLUG) and n % 4 == 0 else words
        text = ('<programme start="%s" stop="%s" channel="%s" catchup-id="show-%d">\n'
                '  <title lang="es">Programa %d</title>\n  <sub-title lang="es">Episodio %d</sub-title>\n'
                '  <desc lang="es">%s</desc>\n  <credits>\n    <director>Directora %d</director>\n'
                '    <actor>Actor %d</actor>\n  </credits>\n  <category lang="es">Serie</category>\n'
                '  <category lang="es">Drama</category>\n  <icon src="art-%d.jpg" />\n'
                '  <rating system="ACB"><value>12</value></rating>\n</programme>\n'
                % (_stamp(start, '+0100'), _stamp(start + 1800, '+0100'), cid, n, n, n, escape(desc), n, n, n))
        parts.append(text)
        size += len(text.encode('utf-8'))
        n += 1
    return _document(ids, parts), n


def test_a_scan_holds_almost_nothing_while_a_full_load_holds_the_guide(monkeypatch, tmp_path):
    """THE MEMORY. On a generated guide of more than 32 MB (the box's is 44 MB), the scan (open, read, check,
    bounds) peaks at less than a twentieth of the file's size above what is left when it is done: the reader's one
    piece at a time (about 0.9 MB in all with GUIDE_READ_CHUNK's 64 KB, whatever the file's size) and one programme,
    none kept. What is left when it is done is the file's own bytes (the FaithfulFile's) and less than a twentieth
    more: nothing of the guide outlives the scan (imports.77, review: a scan that kept what it read somewhere lasting
    would have Kodi grow at every hourly check, and the peak alone can't see it). The same holds when one channel is
    asked about (as an interrupted build's re-queue does): the other channels' programmes, most of the guide, are let
    go as they are read too. A full load of the same file peaks at more than half the file's size above the file's
    own bytes (it keeps every programme: about twice the file on the box). All answer the same. Each FaithfulFile
    holds the file's bytes from inside its trace (kept, so in both counts of that trace). Fails on imports.76: there
    is no scanStopTimes."""
    ids = ['%032x' % n + SLUG for n in range(2)] + ['ch%d@%s' % (n, IMP) for n in range(8)]
    content, count = _big_guide(32 * MB + 64 * 1024, ids)
    path = _write(tmp_path, content)
    del content
    size = path.stat().st_size
    assert size >= 32 * MB
    records = [_custom_record(cid, n) if cid.endswith(SLUG) else {'id': cid, 'type': 'import', 'enabled': True,
                                                                  'catchup': 'vod', 'catchup-days': '3'}
               for n, cid in enumerate(ids)]
    _channel_list(monkeypatch, records)
    monkeypatch.setattr(xmltvs_mod.XMLTVS, 'log', lambda self, msg, level=xbmc.LOGDEBUG: None)
    opened = install_files(monkeypatch, xbmcvfs)   # kept: each FaithfulFile holds the file's bytes, in both counts
    answers = []
    for asked in (records, records[:1]):        # every channel, then one: each scan in a trace of its own
        tracemalloc.start()
        try:
            scan = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=Playlist(), load=False)
            answers.append(dict(scan.scanStopTimes(asked, fallback_epoch=FALLBACK)))
            current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert scan.loadFailed is False and len(_guide_handles(opened, path)) == len(answers)
        assert peak - current < size / 20, (len(asked), peak - current, size)
        assert current - size < size / 20, (len(asked), current - size, size)   # imports.77 (review): none kept
    got, one = answers
    assert one == {records[0]['id']: got[records[0]['id']]}
    tracemalloc.start()
    try:
        full = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=Playlist())
        want = dict(full.loadStopTimes(records, fallback_epoch=FALLBACK))
        _current, peak_full = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert full.loadFailed is False and len(full.XMLTVDATA['programmes']) > count * 9 // 10   # Custom's aired: cut
    assert peak_full - size >= size / 2, (peak_full - size, size)
    assert got == want and all(stop > FALLBACK for stop in got.values())


# ================================================================ a guide that can't be read

def _good():
    rng = random.Random(11)
    chans = [_build(rng, kind, n, 1) for n, kind in enumerate(('fresh', 'holiday-other', 'linked'))]
    return _document([ch.cid for ch in chans], [t for ch in chans for t in ch.texts]), chans


def _broken(case):
    good, _chans = _good()
    if case == 'not-utf8':               # one Latin-1 byte inside a programme
        return good.replace(b'Show ', b'Show \xe9 ', 1)
    if case == 'letter-cut-at-the-end':  # the first byte of a two-byte letter after </tv>
        return good + 'é'.encode('utf-8')[:1]
    if case == 'no-closing-tv':
        return good[:good.rindex(b'</tv>')]
    if case == 'error-after-the-last-programme':
        return good.replace(b'</tv>', b'<extra></tv>')
    raise AssertionError(case)


BROKEN_CASES = ['not-utf8', 'letter-cut-at-the-end', 'no-closing-tv', 'error-after-the-last-programme']


@pytest.mark.parametrize('case', BROKEN_CASES)
def test_a_broken_guide_marks_the_scan_failed_and_answers_nothing(monkeypatch, tmp_path, world, case):
    """The copy is "load failed" and the scan yields nothing (no stop read before the error is used); one ERROR
    line, naming scan_guide; the file was closed. Fails on imports.76: there is no scanStopTimes."""
    _good_bytes, chans = _good()
    path = _write(tmp_path, _broken(case))
    _channel_list(monkeypatch, [ch.record for ch in chans])
    opened = install_files(monkeypatch, xbmcvfs)
    scan = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=Playlist(), load=False)
    assert list(scan.scanStopTimes([ch.record for ch in chans], fallback_epoch=FALLBACK)) == []
    assert scan.loadFailed is True
    errors = world.xmltv.at(xbmc.LOGERROR)
    assert len(errors) == 1 and errors[0].startswith('scan_guide, the guide could not be read: '), errors
    assert [h.closed for h in _guide_handles(opened, path)] == [True]


@pytest.mark.parametrize('content', [None, b''], ids=['missing', 'empty'])
def test_a_missing_or_empty_guide_is_not_a_failure(monkeypatch, tmp_path, world, content):
    """Kodi reads a missing file as empty: not a failure (no ERROR), every channel gets the fallback, as after a
    full load (and the filter then tops every channel up, as before). Fails on imports.76: there is no
    scanStopTimes."""
    _good_bytes, chans = _good()
    path = tmp_path / 'pseudotv.xml'
    if content is not None: path.write_bytes(content)
    _channel_list(monkeypatch, [ch.record for ch in chans])
    install_files(monkeypatch, xbmcvfs)
    _full_guide, want = _full(path, [ch.record for ch in chans], FALLBACK)
    scan, got = _scan(path, [ch.record for ch in chans], FALLBACK)
    assert got == want == {ch.cid: FALLBACK for ch in chans} and scan.loadFailed is False
    assert world.xmltv.lines == [] and world.guide.at(xbmc.LOGERROR) == []


@pytest.mark.parametrize('exists', [True, False], ids=['file-there', 'no-file'])
def test_an_exception_around_the_read_marks_the_scan_only_when_the_file_exists(monkeypatch, tmp_path, world, exists):
    """As loadGuide: an exception that escapes the read (here the open) marks the copy "load failed" while the file
    exists, and the scan yields nothing; without the file it is an empty guide (every channel the fallback). Fails
    on imports.76: there is no scanStopTimes."""
    good, chans = _good()
    path = tmp_path / 'pseudotv.xml'
    if exists: path.write_bytes(good)
    _channel_list(monkeypatch, [ch.record for ch in chans])

    def boom(*args, **kwargs):
        raise OSError('the open failed')
    monkeypatch.setattr(FileAccess, 'open', staticmethod(boom))
    scan = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=Playlist(), load=False)
    got = dict(scan.scanStopTimes([ch.record for ch in chans], fallback_epoch=FALLBACK))
    assert scan.loadFailed is exists
    assert got == ({} if exists else {ch.cid: FALLBACK for ch in chans})
    assert world.guide.at(xbmc.LOGERROR, 'scanStopTimes, failed!')


def test_a_programme_check_that_raises_fails_the_scan(monkeypatch, tmp_path, world):
    """An exception while a programme is checked (the sink) is a failure like a broken file: None from scan_guide,
    the copy marked, nothing yielded, one ERROR naming scan_guide. (A full load would raise out of the copy.) Fails
    on imports.76: there is no scanStopTimes."""
    good, chans = _good()
    path = _write(tmp_path, good)
    _channel_list(monkeypatch, [ch.record for ch in chans])
    install_files(monkeypatch, xbmcvfs)

    def boom(self, program, now_epoch, cutoff, holiday, keep_days):
        raise RuntimeError('check failed')
    monkeypatch.setattr(xmltvs_mod.XMLTVS, '_programmeKept', boom, raising=False)
    scan = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=Playlist(), load=False)
    assert list(scan.scanStopTimes([ch.record for ch in chans], fallback_epoch=FALLBACK)) == []
    assert scan.loadFailed is True
    errors = world.xmltv.at(xbmc.LOGERROR)
    assert len(errors) == 1 and errors[0].startswith('scan_guide, the guide could not be read: RuntimeError')


def test_scan_guide_hands_on_the_programmes_asked_for_and_answers_true(monkeypatch):
    """xmltv.scan_guide: True for a guide read (an empty one too), each programme of a wanted channel handed to the
    sink in file order (as read_guide gives it), the others not; None for a broken one, with read_error's line under
    scan_guide. Fails on imports.76: there is no scan_guide."""
    log = Log()
    monkeypatch.setattr(xmltv_mod, 'log', log)
    good, chans = _good()
    wanted = {chans[0].cid, chans[2].cid}
    handed = []
    assert xmltv_mod.scan_guide(io.BytesIO(good), wanted, handed.append) is True
    _data, _channels, programmes = xmltv_mod.read_guide(io.BytesIO(good))
    assert handed == [p for p in programmes if p['channel'] in wanted] and len(handed) < len(programmes)
    empty = []
    assert xmltv_mod.scan_guide(io.BytesIO(b''), wanted, empty.append) is True and empty == []
    assert xmltv_mod.scan_guide(io.BytesIO(_broken('no-closing-tv')), wanted, empty.append) is None
    errors = log.at(xbmc.LOGERROR)
    assert len(errors) == 1 and errors[0].startswith('scan_guide, the guide could not be read: ')


# ================================================================ the build filter

class _Copies(object):
    """XMLTVS for the filter: the REAL class over `path`; each copy made recorded with its keywords."""

    def __init__(self, path):
        self.path, self.made = str(path), []

    def __call__(self, file=None, writable=False, m3u=None, load=True):
        self.made.append({'writable': writable, 'm3u': m3u, 'load': load})
        return xmltvs_mod.XMLTVS(file=self.path, writable=writable, m3u=m3u, load=load)


def _playlists(monkeypatch, channels, failed=False, raises=False):
    """M3U for the filter AND for xmltvs (a guide copy made without one makes its own): stations as rendered from
    `channels` (no drift); each playlist made recorded."""
    made = []
    stations = [dict({k: c.get(k) for k in filter_helpers.RENDER_KEYS}, id=c['id']) for c in channels]

    class _M3U(Playlist):
        def __init__(self, writable=False, *args, **kwargs):
            if raises: raise RuntimeError('playlist load blew up')
            Playlist.__init__(self)
            made.append(self)
            self.writable, self.loadFailed = writable, failed
            self.M3UDATA = {'data': '', 'stations': copy.deepcopy(stations), 'recordings': []}
    monkeypatch.setattr(xmltvs_mod, 'M3U', _M3U)
    return _M3U, made


def _filter(guide, playlist, crc=None, drift=None):
    """The REAL Tasks._filterChannelsNeedingBuild, compiled with these stand-ins; Enable_Changed on when `crc` (the
    playlist fingerprint check) is given."""
    return compile_method('tasks.py', 'Tasks', '_filterChannelsNeedingBuild',
                          clock_helpers=clock_helpers, MAX_GUIDEDAYS=3, xbmc=xbmc,
                          SETTINGS=types.SimpleNamespace(getSettingBool=lambda key: crc is not None,
                                                         getFileCRC=crc or (lambda path: False)),
                          XMLTVS=guide, M3U=playlist, Channels=None,
                          M3UFLEPATH='pseudotv.m3u', XMLTVFLEPATH='pseudotv.xml',
                          KODI_PLAYLISTS=constants.KODI_PLAYLISTS, BASIC_PLAYLISTS=constants.BASIC_PLAYLISTS,
                          _renderStateDrift=drift or filter_helpers._renderStateDrift)


def _filter_world(rng):
    """Channels around the filter's own window (MAX_GUIDEDAYS 3): a Custom channel whose guide runs out (due),
    one that reaches far enough (fresh), a switched-off one that is fresh, a switched-off one with no guide, an
    imported one due, an imported one switched off with a fresh guide."""
    anchor, threshold = clock_helpers.build_window(float(NOW), 3)
    out = {}
    for name, custom, enabled, until in (('due', True, True, threshold - 2 * HOUR),
                                         ('fresh', True, True, threshold + 5 * HOUR),
                                         ('off-fresh', True, False, threshold + 5 * HOUR),
                                         ('off-empty', True, False, None),
                                         ('import-due', False, True, threshold - 2 * HOUR),
                                         ('import-off', False, False, threshold + 5 * HOUR)):
        cid = _custom_id(rng) if custom else '%s@%s' % (name, IMP)
        ch = _Channel(cid, name, _custom_record(cid, len(out) + 1) if custom else _import_record(rng, cid, len(out) + 1))
        ch.record['enabled'] = enabled
        if until is not None:
            ch.add(rng, anchor - HOUR, until - HOUR, desc='Plain plot')
            ch.add(rng, until - HOUR, until, desc='Plain plot')
        out[name] = ch
    return out, anchor, threshold


def test_the_filter_reads_the_guide_lightly_and_the_playlist_once(monkeypatch, tmp_path, world):
    """THE FILTER. One playlist is made; the guide copy is XMLTVS(writable=False, <that playlist>, load=False), so the
    whole guide is never loaded (_load refused here); its scan opens the file once and reads it in pieces; the due
    channel is queued. Fails on imports.76: XMLTVS() loaded the whole guide (and a playlist of its own: two in all)."""
    world_chans, _anchor, _threshold = _filter_world(random.Random(1))
    chans = list(world_chans.values())
    path = _write(tmp_path, _document([ch.cid for ch in chans], [t for ch in chans for t in ch.texts]))
    _channel_list(monkeypatch, [ch.record for ch in chans])
    opened = install_files(monkeypatch, xbmcvfs)
    playlist, playlists = _playlists(monkeypatch, [ch.record for ch in chans])

    def refuse(self):
        raise AssertionError('the filter loaded the whole guide')
    monkeypatch.setattr(xmltvs_mod.XMLTVS, '_load', refuse)
    copies = _Copies(path)
    needed = _filter(copies, playlist)(types.SimpleNamespace(log=Log()), [ch.record for ch in chans])
    assert [c['id'] for c in needed] == [world_chans['due'].cid]
    assert len(playlists) == 1
    assert copies.made == [{'writable': False, 'm3u': playlists[0], 'load': False}]
    handles = _guide_handles(opened, path)
    assert len(handles) == 1 and handles[0].closed and len(handles[0].reads) >= 2
    assert playlists[0].calls == []


def _decisions(monkeypatch, tmp_path, crc=None, drift=None):
    world_chans, anchor, threshold = _filter_world(random.Random(2))
    chans = list(world_chans.values())
    path = _write(tmp_path, _document([ch.cid for ch in chans], [t for ch in chans for t in ch.texts]))
    _channel_list(monkeypatch, [ch.record for ch in chans])
    install_files(monkeypatch, xbmcvfs)
    playlist, _made = _playlists(monkeypatch, [ch.record for ch in chans])
    log = Log()
    channels = [ch.record for ch in chans]
    needed = _filter(_Copies(path), playlist, crc=crc, drift=drift)(types.SimpleNamespace(log=log), channels)
    return world_chans, channels, needed, log


def test_the_filters_decisions_are_as_before(monkeypatch, tmp_path):
    """Behaviour pin (the filter's answer with the guide read for real, today's full load or the scan): the Custom
    channel whose guide runs out is queued, the fresh one is not, a switched-off one is skipped whatever its guide,
    and imported channels are never queued (they get their guide from the import sync); nothing is flagged and no
    ERROR line is written."""
    world_chans, channels, needed, log = _decisions(monkeypatch, tmp_path)
    assert [c['id'] for c in needed] == [world_chans['due'].cid]
    assert not [c for c in channels if c.get('changed') or c.get('metadata_changed')]
    assert log.at(xbmc.LOGERROR) == []
    assert log.at(xbmc.LOGDEBUG, '_filterChannelsNeedingBuild, total = 6, needed = 1, drift = 0, metadata = 0, '
                                 'crc_detected = 0, detect = False')


def test_an_odd_leftover_programme_of_a_switched_off_channel_does_not_stop_the_check(monkeypatch, tmp_path, world):
    """Behaviour pin (imports.77, review): a switched-off own channel still has a programme in the guide whose holiday
    check raises (an odd leftover, until a save drops it). A load drops it before any rule looks at it, and so does
    the scan: the due channel is still queued, with no ERROR line. (A scan that checked every programme of the asked
    channels failed on it, so every hourly check queued nothing, with two ERROR lines, while a load read the same file
    fine.)"""
    world_chans, _anchor, _threshold = _filter_world(random.Random(9))
    off = world_chans['off-fresh']
    off.add(random.Random(10), FALLBACK - HOUR, FALLBACK + 50 * HOUR, desc=_raising_desc(off.cid))
    chans = list(world_chans.values())
    path = _write(tmp_path, _document([ch.cid for ch in chans], [t for ch in chans for t in ch.texts]))
    _channel_list(monkeypatch, [ch.record for ch in chans])
    install_files(monkeypatch, xbmcvfs)
    playlist, _made = _playlists(monkeypatch, [ch.record for ch in chans])
    log = Log()
    needed = _filter(_Copies(path), playlist)(types.SimpleNamespace(log=log), [ch.record for ch in chans])
    assert [c['id'] for c in needed] == [world_chans['due'].cid]
    assert log.at(xbmc.LOGERROR) == [] and world.xmltv.at(xbmc.LOGERROR) == [] and world.guide.at(xbmc.LOGERROR) == []


def test_the_drift_and_playlist_checks_are_as_before(monkeypatch, tmp_path):
    """Behaviour pin: a renamed channel (its station differs: drift) is queued as a metadata change, and a channel
    whose smart playlist was edited (its fingerprint changed) as changed, while their guides are fresh; a
    switched-off channel is not looked at."""
    fingerprinted, compared = [], []

    def crc(path):
        fingerprinted.append(path)
        return path == 'canal2.xsp'                              # the fresh channel's playlist was edited

    def drift(citem, sitem):
        compared.append(citem['id'])
        return False
    world_chans, _channels, needed, _log = _decisions(monkeypatch, tmp_path, crc=crc, drift=drift)
    assert [c['id'] for c in needed] == [world_chans['due'].cid, world_chans['fresh'].cid]
    assert needed[1].get('changed') is True and fingerprinted == ['canal2.xsp']
    assert compared == [world_chans['due'].cid, world_chans['fresh'].cid]

    def drift_one(citem, sitem):
        return citem['id'] == world_chans['fresh'].cid
    world_chans, _channels, needed, _log = _decisions(monkeypatch, tmp_path, drift=drift_one)
    assert [c['id'] for c in needed] == [world_chans['due'].cid, world_chans['fresh'].cid]
    assert needed[1].get('metadata_changed') is True and not needed[1].get('changed')


@pytest.mark.parametrize('case', BROKEN_CASES)
def test_a_guide_that_cant_be_read_queues_nothing_with_one_error(monkeypatch, tmp_path, case):
    """Behaviour pin: an unreadable guide stops the pass: nothing queued, nothing flagged, the filter's one ERROR
    line naming the guide."""
    world_chans, _anchor, _threshold = _filter_world(random.Random(3))
    chans = list(world_chans.values())
    good = _document([ch.cid for ch in chans], [t for ch in chans for t in ch.texts])
    path = _write(tmp_path, {'not-utf8': good.replace(b'Plain plot', b'Plain \xe9 plot', 1),
                             'letter-cut-at-the-end': good + b'\xc3',
                             'no-closing-tv': good[:good.rindex(b'</tv>')],
                             'error-after-the-last-programme': good.replace(b'</tv>', b'<extra></tv>')}[case])
    _channel_list(monkeypatch, [ch.record for ch in chans])
    install_files(monkeypatch, xbmcvfs)
    playlist, _made = _playlists(monkeypatch, [ch.record for ch in chans])
    log = Log()
    channels = [ch.record for ch in chans]
    assert _filter(_Copies(path), playlist)(types.SimpleNamespace(log=log), channels) == []
    assert not [c for c in channels if c.get('changed') or c.get('metadata_changed')]
    assert log.at(xbmc.LOGERROR) == ['_filterChannelsNeedingBuild, no channel is queued this pass: pseudotv.xml could '
                                     'not be read']


def test_the_filters_error_line_for_the_guide_names_the_scan(monkeypatch, tmp_path, world):
    """The guide reader's own ERROR line (once) names scan_guide, the light read, not read_guide. Fails on
    imports.76: it named read_guide (the full load)."""
    world_chans, _anchor, _threshold = _filter_world(random.Random(3))
    chans = list(world_chans.values())
    good = _document([ch.cid for ch in chans], [t for ch in chans for t in ch.texts])
    path = _write(tmp_path, good[:good.rindex(b'</tv>')])
    _channel_list(monkeypatch, [ch.record for ch in chans])
    install_files(monkeypatch, xbmcvfs)
    playlist, _made = _playlists(monkeypatch, [ch.record for ch in chans])
    assert _filter(_Copies(path), playlist)(types.SimpleNamespace(log=Log()), [ch.record for ch in chans]) == []
    errors = world.xmltv.at(xbmc.LOGERROR)
    assert len(errors) == 1 and errors[0].startswith('scan_guide, the guide could not be read: '), errors


def test_both_files_unreadable_are_named_in_one_line(monkeypatch, tmp_path):
    """Behaviour pin: a playlist that reads as "load failed" and a guide that can't be read: one ERROR line naming
    both, the guide first, as before."""
    world_chans, _anchor, _threshold = _filter_world(random.Random(4))
    chans = list(world_chans.values())
    good = _document([ch.cid for ch in chans], [t for ch in chans for t in ch.texts])
    path = _write(tmp_path, good + b'\xc3')
    _channel_list(monkeypatch, [ch.record for ch in chans])
    install_files(monkeypatch, xbmcvfs)
    playlist, _made = _playlists(monkeypatch, [ch.record for ch in chans], failed=True)
    log = Log()
    assert _filter(_Copies(path), playlist)(types.SimpleNamespace(log=log), [ch.record for ch in chans]) == []
    assert log.at(xbmc.LOGERROR) == ['_filterChannelsNeedingBuild, no channel is queued this pass: pseudotv.xml, '
                                     'pseudotv.m3u could not be read']


def test_a_playlist_that_cant_be_made_skips_the_guide_read(monkeypatch, tmp_path):
    """The playlist comes first now: when it can't be made at all, the guide is not read (a copy without a playlist
    would load one of its own) and the pass queues nothing, with one ERROR line naming the playlist and why. Fails on
    imports.76: XMLTVS() made its own playlist first, and its exception escaped the filter."""
    world_chans, _anchor, _threshold = _filter_world(random.Random(6))
    chans = list(world_chans.values())
    path = _write(tmp_path, _document([ch.cid for ch in chans], [t for ch in chans for t in ch.texts]))
    _channel_list(monkeypatch, [ch.record for ch in chans])
    opened = install_files(monkeypatch, xbmcvfs)
    playlist, _made = _playlists(monkeypatch, [ch.record for ch in chans], raises=True)
    copies, log = _Copies(path), Log()
    assert _filter(copies, playlist)(types.SimpleNamespace(log=log), [ch.record for ch in chans]) == []
    assert copies.made == [] and _guide_handles(opened, path) == []
    assert log.at(xbmc.LOGERROR) == ['_filterChannelsNeedingBuild, no channel is queued this pass: pseudotv.m3u '
                                     '(playlist load blew up) could not be read']


def test_a_missing_guide_tops_every_channel_up_as_before(monkeypatch, tmp_path):
    """Behaviour pin: no guide file (Kodi reads it as empty): every switched-on Custom channel gets the fallback, so
    it is queued; no ERROR line."""
    world_chans, _anchor, _threshold = _filter_world(random.Random(7))
    chans = list(world_chans.values())
    path = tmp_path / 'pseudotv.xml'
    _channel_list(monkeypatch, [ch.record for ch in chans])
    install_files(monkeypatch, xbmcvfs)
    playlist, _made = _playlists(monkeypatch, [ch.record for ch in chans])
    log = Log()
    needed = _filter(_Copies(path), playlist)(types.SimpleNamespace(log=log), [ch.record for ch in chans])
    assert [c['id'] for c in needed] == [world_chans['due'].cid, world_chans['fresh'].cid]
    assert log.at(xbmc.LOGERROR) == []


def test_the_due_channels_still_go_into_one_job(monkeypatch, tmp_path):
    """Behaviour pin (the batch, imports.76): the REAL chkChannels with the REAL filter over a real guide queues ONE
    build job (Tasks.buildChannels, priority 3) holding every due channel, and nothing else."""
    rng = random.Random(8)
    world_chans, _anchor, threshold = _filter_world(rng)
    cid = _custom_id(rng)                                    # a second due Custom channel: its guide ends early
    second = _Channel(cid, 'due', _custom_record(cid, 9))
    second.add(rng, FALLBACK - HOUR, int(threshold) - 3 * HOUR, desc='Plain plot')
    chans = list(world_chans.values()) + [second]
    path = _write(tmp_path, _document([ch.cid for ch in chans], [t for ch in chans for t in ch.texts]))
    _channel_list(monkeypatch, [ch.record for ch in chans])
    install_files(monkeypatch, xbmcvfs)
    playlist, _made = _playlists(monkeypatch, [ch.record for ch in chans])
    queued = []
    service = types.SimpleNamespace(_que=lambda func, priority, *args: queued.append((func, priority, args)),
                                    priorityQUE=types.SimpleNamespace(waiting=lambda: []))
    import checks_helpers
    tasks = types.SimpleNamespace(service=service, log=Log(), getChannels=lambda: [ch.record for ch in chans],
                                  buildChannels='buildChannels', chkFillers='chkFillers')
    settings = types.SimpleNamespace(getSettingBool=lambda key: False, getFileCRC=lambda path: False)
    tasks._filterChannelsNeedingBuild = types.MethodType(_filter(_Copies(path), playlist), tasks)
    tasks.chkChannels = types.MethodType(compile_method(
        'tasks.py', 'Tasks', 'chkChannels', BUILTIN=types.SimpleNamespace(isPlaying=lambda: False),
        PROPERTIES=types.SimpleNamespace(isRunning=lambda key: False), SETTINGS=settings, xbmc=xbmc,
        checks_helpers=checks_helpers), tasks)
    tasks.chkChannels()
    assert len(queued) == 1
    func, priority, args = queued[0]
    assert (func, priority) == ('buildChannels', 3)
    assert [c['id'] for c in args[0]] == [world_chans['due'].cid, second.cid] and args[1] is False


# ================================================================ the shared rules, split out

def _rule_programmes(rng):
    """Programme dicts (as a load reads them) with the load's verdict on each, worked out from how each was made:
    [(programme, kept)]. keep_days {LINKED: 4}; Min_Days 1 (cutoff NOW - 1 day); the current holiday HOLIDAY."""
    cutoff = NOW - DAY
    custom, linked, plain = _custom_id(rng), 'tve@%s' % IMP, 'la2@%s' % IMP

    def prog(cid, stop, desc=None, link=''):
        p = {'start': _stamp(NOW - 30 * DAY), 'stop': stop, 'channel': cid, 'catchup-id': link, 'title': [('t', 'es')]}
        if desc is not None: p['desc'] = [(desc, 'es')]
        return p
    fresh = _stamp(NOW + 5 * HOUR, '+0100')
    aired = _stamp(cutoff - 2 * HOUR, '-0500')
    made = [
        (prog(custom, fresh, _holiday_desc(custom, HOLIDAY)), True),
        (prog(custom, fresh, _holiday_desc(custom, OTHER)), False),
        (prog(custom, fresh, _holiday_desc(custom, None)), False),
        (prog(custom, fresh, _holiday_desc(custom, '')), True),
        (prog(custom, fresh, 'Plain plot'), True),
        (prog(custom, fresh), True),
        (prog(custom, aired, 'Plain plot'), False),
        (prog(custom, _stamp(cutoff)), True),                       # at the cutoff: kept
        (prog(custom, _stamp(cutoff - 1)), False),
        (prog(plain, fresh, _holiday_desc(plain, OTHER)), True),     # imported: never decoded
        (prog(plain, aired, link='show-1'), False),                  # linked, but not a link-replay channel
        (prog(linked, aired, link='show-2'), True),                  # inside its 4-day window
        (prog(linked, aired, link='   '), False),
        (prog(linked, aired), False),
        (prog(linked, _stamp(NOW - 4 * DAY), link='show-3'), True),  # the window's first second
        (prog(linked, _stamp(NOW - 4 * DAY - 1), link='show-4'), False),
        (prog(linked, 'garbage'), True),                             # unparseable stop: kept
        (prog(linked, None), True),
        (prog(custom, aired + '   ', 'Plain plot'), False),          # trailing spaces: still read
    ]
    rng.shuffle(made)
    return made, {linked: 4}


def test_clean_programmes_keeps_what_it_always_kept(world):
    """Behaviour pin: cleanProgrammes keeps exactly the programmes the load's rules keep (the holiday rule on our
    Custom programmes only, the Min_Days cut, the link-replay window, unparseable stops kept), in their order, with
    its lines as before."""
    made, keep_days = _rule_programmes(random.Random(21))
    guide = xmltvs_mod.XMLTVS.__new__(xmltvs_mod.XMLTVS)
    out = guide.cleanProgrammes([p for p, _kept in made], keep_days=keep_days)
    assert out == [p for p, kept in made if kept]
    assert len(world.guide.at(xbmc.LOGDEBUG, 'cleanProgrammes, __filterProgrammes removing expired holiday')) == 2
    assert world.guide.at(xbmc.LOGDEBUG, 'cleanProgrammes, before = %d, after = %d' % (len(made), len(out)))


def test_programme_kept_is_clean_programmes_rule_for_one_programme():
    """XMLTVS._programmeKept (split out of cleanProgrammes) answers each programme as cleanProgrammes does, with the
    same inputs. Fails on imports.76: there is no _programmeKept."""
    made, keep_days = _rule_programmes(random.Random(22))
    guide = xmltvs_mod.XMLTVS.__new__(xmltvs_mod.XMLTVS)
    for programme, kept in made:
        assert guide._programmeKept(programme, float(NOW), float(NOW) - DAY, {'name': HOLIDAY}, keep_days) is kept
        assert guide.cleanProgrammes([programme], keep_days=keep_days) == ([programme] if kept else [])


def _bounds_programmes(rng):
    """A list as guide_bounds may meet it: programme dicts of a few channels with times in any offset, and things
    to skip (not a dict, a channel that is not text, unparseable times)."""
    ids = ['a@%s' % IMP, 'b@%s' % IMP, 'c@%s' % IMP]
    out = []
    for _n in range(300):
        start = NOW + rng.randint(-3 * DAY, 3 * DAY)
        p = {'channel': rng.choice(ids + [None, 7]), 'start': _stamp(start, rng.choice(OFFSETS)),
             'stop': _stamp(start + rng.randint(60, 4 * HOUR), rng.choice(OFFSETS))}
        if rng.random() < 0.1: p['start'] = rng.choice(BAD)
        if rng.random() < 0.1: p['stop'] = rng.choice(BAD)
        out.append(p)
    out += [None, 'x', ['y'], {'channel': ids[0]}]
    rng.shuffle(out)
    return out, ids


def _bounds_oracle(programmes, ids):
    found = {}
    for p in programmes:
        if not isinstance(p, dict) or p.get('channel') not in ids: continue
        start, stop = clock_helpers.xmltv_to_epoch(p.get('start')), clock_helpers.xmltv_to_epoch(p.get('stop'))
        if start is None or stop is None: continue
        found.setdefault(p['channel'], []).append((start, stop))
    return {cid: (min(s for s, _e in pairs), max(e for _s, e in pairs)) for cid, pairs in found.items()}


def test_guide_bounds_is_unchanged():
    """Behaviour pin: guide_bounds gives each asked channel's first start and last stop over its parseable
    programmes, skipping everything else."""
    programmes, ids = _bounds_programmes(random.Random(31))
    asked = ids[:2] + [None, 7]
    assert replay_helpers.guide_bounds(programmes, asked) == _bounds_oracle(programmes, ids[:2])
    assert replay_helpers.guide_bounds(programmes, ids[:2]) != replay_helpers.guide_bounds(programmes, ids)


def test_add_guide_bounds_is_guide_bounds_one_programme_at_a_time():
    """replay_helpers.add_guide_bounds (split out of guide_bounds) handed the programmes one at a time gives what
    guide_bounds gives over the list. Fails on imports.76: there is no add_guide_bounds."""
    programmes, ids = _bounds_programmes(random.Random(32))
    bounds = {}
    for programme in programmes:
        replay_helpers.add_guide_bounds(bounds, programme, set(ids[1:]))
    assert bounds == replay_helpers.guide_bounds(programmes, ids[1:]) == _bounds_oracle(programmes, ids[1:])


def test_stop_times_from_is_load_stop_times_answer(world):
    """XMLTVS._stopTimesFrom (split out of loadStopTimes): (id, last stop), or the fallback for a channel without a
    parseable programme or whose guide starts after it (with its WARNING line); the default fallback is the local
    hour floor of the clock. Fails on imports.76: there is no _stopTimesFrom."""
    guide = xmltvs_mod.XMLTVS.__new__(xmltvs_mod.XMLTVS)
    channels = [{'id': 'a'}, {'id': 'b'}, {'id': 'c'}]
    bounds = {'a': (FALLBACK - HOUR, FALLBACK + 9 * HOUR), 'b': (FALLBACK + 60, FALLBACK + HOUR)}
    assert list(guide._stopTimesFrom(channels, bounds, FALLBACK)) == [('a', FALLBACK + 9 * HOUR), ('b', FALLBACK),
                                                                      ('c', FALLBACK)]
    assert len(world.guide.at(xbmc.LOGWARNING, ' [b] loadStopTimes, first start-time in the future')) == 1
    floor = clock_helpers.local_floor(float(NOW), 60)
    assert dict(guide._stopTimesFrom(channels, bounds))['c'] == floor
    programmes = [{'channel': 'a', 'start': _stamp(FALLBACK - HOUR), 'stop': _stamp(FALLBACK + 9 * HOUR)},
                  {'channel': 'b', 'start': _stamp(FALLBACK + 60), 'stop': _stamp(FALLBACK + HOUR)}]
    assert list(guide.loadStopTimes(channels, programmes, fallback_epoch=FALLBACK)) == list(
        guide._stopTimesFrom(channels, bounds, FALLBACK))


def test_channel_list_is_cleanselfs_read(monkeypatch, world):
    """XMLTVS._channelList (split out of cleanSelf): (channel list known, the imports' suffixes, the switched-on
    channel ids, the link-replay windows for the programmes' key); a failed or empty read is "unknown" (no ids, no
    windows) with cleanSelf's ERROR lines. Fails on imports.76: there is no _channelList."""
    rng = random.Random(41)
    guide = xmltvs_mod.XMLTVS.__new__(xmltvs_mod.XMLTVS)
    custom = _custom_id(rng)
    records = [_custom_record(custom, 1), _import_record(rng, 'tve@%s' % IMP, 2, days=4),
               dict(_import_record(rng, 'off@%s' % IMP, 3, days=2), enabled=False)]
    _channel_list(monkeypatch, records)
    assert guide._channelList('channel') == (True, {'@' + IMP}, {custom, 'tve@%s' % IMP}, {'tve@%s' % IMP: 4})
    assert guide._channelList('id') == (True, {'@' + IMP}, {custom, 'tve@%s' % IMP}, {})
    for lookup in ('raises', 'empty'):
        _channel_list(monkeypatch, records, lookup=lookup)
        known, _slugs, ids, keep_days = guide._channelList('channel')
        assert (known, ids, keep_days) == (False, None, {})
    assert world.guide.at(xbmc.LOGERROR, 'cleanSelf, channel list lookup failed: channels.json lookup failed')
    assert len(world.guide.at(xbmc.LOGERROR, 'cleanSelf, key = channel: channel list unavailable')) == 2
