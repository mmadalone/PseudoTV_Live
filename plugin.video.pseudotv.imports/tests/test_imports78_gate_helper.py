# -*- coding: utf-8 -*-
"""imports.78: one shared gate for the imports sync, and the guide self-heal without loading the guide.

The hourly imports cycle (tasks.py chkImports) is to skip its work when nothing can have changed, which needs to
know, BEFORE loading the guide, whether syncAll would sync any import. Two parts make that possible, and these tests
pin both:

  - Q2, the shared gate. syncAll's per-import gate (the imports.25 / .27 / .28 / .43 / .56 / .59 / .69 / .70
    checks) moved, unchanged, into Imports._gateDecision(import_cfg, existing_channels, force_scope, self_heal,
    log) -> (decision, cfg_changed). syncAll calls it for each import; Imports.importsDue(cover) asks it as a dry
    run (no kick, every log line dropped) and returns the ids it would sync.
  - Q3, the self-heal from a record. _guideNeedsSelfHeal is now _selfHealDue (its checks, writing nothing) plus
    _guideUnended (its guide scan, replay_helpers.slice_unended); only _guideNeedsSelfHeal takes the self-heal slot
    (_GUIDE_SELFHEAL_LAST). The dry run asks _selfHealDue against a per-import "latest stop" record
    (replay_helpers.guide_cover, taken from the guide just written; cover_unended), so it reads no guide.

Each test named "Behaviour pin" holds on 288d1b4c too (the live code before this release, with the gate in-line in
syncAll; the proof run executes them there): the shared gate gives the same statuses, log lines (text, level and
order), settings reads and checks as before. Each "Fails on 288d1b4c" needs what imports.78 adds.

Stand-ins: the channel store (fake_commit_sync, as the other syncAll tests), syncOne (records its call, never
fetches), the disk-presence check, the two replay-links checks, imports.py's clock, the retry jitter and the three
gate settings. The self-heal is the REAL one, over generated guides and real cache files. Log levels are Kodi
21.3's (kodi_faithful.KODI_LOG). The reload test reads the written guide back through kodi_faithful.FaithfulFile
with the real XMLTVS. Generated data is seeded (the same every run). No address, URL or credential is used.
"""
import calendar
import copy
import inspect
import random
import time
import types

import pytest
import xbmc
import xbmcvfs

import fake_commit_sync
import clock_helpers
import importcfg_helpers
import imports as imports_mod
import loopguard_helpers
import renderers
import replay_helpers
import xmltv as xmltv_mod
import xmltvs as xmltvs_mod
from fileaccess import FileAccess
from imports import Imports, RENDER_ONLY_KICK, computeRetryDelay
from kodi_faithful import KODI_LOG, install_files


NOW     = calendar.timegm((2026, 12, 11, 14, 5, 7))   # the pinned clock (imports.py's time.time)
HOUR    = 3600
DAY     = 86400
INFO    = KODI_LOG['LOGINFO']
DEBUG   = KODI_LOG['LOGDEBUG']
WARNING = KODI_LOG['LOGWARNING']
IDS     = ('mp', 'eb', 'au', 'epgbest_46477')          # import ids: a-z, 0-9, _ and - (importcfg_helpers.ID_RE)
SCOPE   = 'Imports_Disk_Presence_Scope'
CURVE   = 'Imports_Failure_Retry_Curve'
ABANDON = 'Imports_Failure_Abandon_Hours'
GATE_SETTINGS = (SCOPE, CURVE, ABANDON)
SEEDS   = tuple(range(1, 13))
CASES   = 80                                          # syncAll calls per seed (1-4 imports each)


class Raises(object):
    """A setting read that raises, as a typed getter does while Kodi reloads the add-on's settings (imports.71)."""

    def __repr__(self):
        return 'Raises()'


RAISES = Raises()
ABSENT = object()


class _Clock(object):
    """imports.py's `time` module with time() pinned (everything else the real module)."""

    def __init__(self, now):
        self.now = now

    def time(self):
        return float(self.now)

    def __getattr__(self, name):
        return getattr(time, name)


class _Store(object):
    """The channel store syncAll reads and commits to (lists in memory)."""

    def __init__(self, imports_list, channels_list):
        self._i, self._c = list(imports_list), list(channels_list)

    def getImports(self):
        return list(self._i)

    def getChannels(self):
        return list(self._c)

    def setChannels(self, channels=None, modified_ids=None, deleted_ids=None):
        if channels is not None:
            self._c = list(channels)
        return True

    def setImports(self, data):
        self._i = list(data)
        return True

    commitSync = fake_commit_sync.commit_sync


class _Playlist(object):
    def addStation(self, station):
        pass

    def delStation(self, station):
        pass


class _Guide(object):
    def __init__(self, programmes):
        self.XMLTVDATA = {'channels': [], 'programmes': list(programmes), 'recordings': []}


class Case(object):
    """One syncAll call: the import entries (in order), the channel records, the guide's programmes with their
    stop as the model reads it (epoch, or None where the text can't be read), the stand-ins' answers per import,
    the cache file per import, the self-heal slots, the gate settings and the kick."""

    def __init__(self):
        self.cfgs, self.records, self.progs, self.stops = [], [], [], []
        self.disk, self.links_changed, self.links_stale, self.cache = {}, {}, {}, {}
        self.slots, self.settings, self.force_scope = {}, {}, None


# ================================================================ the rig

@pytest.fixture
def rig(monkeypatch, tmp_path):
    """syncAll with recording stand-ins. rig.trace gets, in order: ('setting', key) for each read of the three gate
    settings, ('disk', id, scope), ('links_changed', id), ('links_stale', id), ('log', level, text) for each
    Imports.log line, ('syncOne', id, full_read), and ('END',) when the loop is over (cascadeAllocate)."""
    rig = types.SimpleNamespace(trace=[], case=None, tmp=tmp_path)
    monkeypatch.setattr(imports_mod, 'CACHE_LOC', str(tmp_path))
    (tmp_path / 'show_pictures.json').write_text('{}')     # read after the loop (imports.66), not by the gate
    monkeypatch.setattr(imports_mod, 'time', _Clock(NOW))
    monkeypatch.setattr(imports_mod.random, 'randint', lambda a, b: b // 3)   # a fixed, non-zero jitter
    for name, level in KODI_LOG.items():
        monkeypatch.setattr(xbmc, name, level, raising=False)
    imports_mod._GUIDE_SELFHEAL_LAST.clear()

    def _key(cfg):
        return cfg.get('id') or ''

    def disk(iid, scope):
        rig.trace.append(('disk', iid, scope))
        return rig.case.disk.get(iid, False)

    def links_changed(self, cfg, existing):
        rig.trace.append(('links_changed', _key(cfg)))
        return rig.case.links_changed.get(_key(cfg), False)

    def links_stale(self, cfg, existing, now=None):
        rig.trace.append(('links_stale', _key(cfg)))
        return rig.case.links_stale.get(_key(cfg), False)

    def log(self, msg, level=None):
        rig.trace.append(('log', level, msg))

    def sync_one(self, cfg, existing, full_read=False):
        rig.trace.append(('syncOne', _key(cfg), full_read))
        status = 'disabled' if not cfg.get('enabled', True) else ('unchanged' if cfg.get('id') else 'failed')
        return {'import_id': cfg.get('id', ''), 'status': status, 'updated_cfg': dict(cfg), 'parsed': [],
                'new': [], 'refreshed': [], 'orphans': [], 'epg_pairs': [], 'epg_id_map': {}, 'error': None}

    real_cascade = Imports.cascadeAllocate

    def cascade(self, parsed, existing):
        rig.trace.append(('END',))
        return real_cascade(self, parsed, existing)

    real_get_int = imports_mod.SETTINGS.getSettingInt

    def get_int(key, *args, **kwargs):
        if key in GATE_SETTINGS:
            rig.trace.append(('setting', key))
            value = rig.case.settings.get(key, 0)
            if value is RAISES:
                raise TypeError('Invalid setting type')
            return value
        return real_get_int(key, *args, **kwargs)

    monkeypatch.setattr(imports_mod, '_isDiskMissing', disk)
    monkeypatch.setattr(Imports, '_linksChanged', links_changed)
    monkeypatch.setattr(Imports, '_linksWentStale', links_stale)
    monkeypatch.setattr(Imports, 'log', log)
    monkeypatch.setattr(Imports, 'syncOne', sync_one)
    monkeypatch.setattr(Imports, 'cascadeAllocate', cascade)
    monkeypatch.setattr(imports_mod.SETTINGS, 'getSettingInt', get_int)
    yield rig
    imports_mod._GUIDE_SELFHEAL_LAST.clear()


def _install(rig, case):
    """Put the case's world in place: cache files, self-heal slots."""
    rig.case = case
    rig.trace[:] = []
    imports_mod._GUIDE_SELFHEAL_LAST.clear()
    imports_mod._GUIDE_SELFHEAL_LAST.update(case.slots)
    for path in rig.tmp.glob('epg_*.xml'):
        path.unlink()
    for iid, kind in case.cache.items():
        if kind == 'good':
            (rig.tmp / ('epg_%s.xml' % iid)).write_bytes(b'<?xml version="1.0"?><tv>' + b' ' * 200 + b'</tv>')
        elif kind == 'stub':
            (rig.tmp / ('epg_%s.xml' % iid)).write_bytes(b'<tv/>')


def _sync(rig, case):
    """syncAll for the case: (the trace up to the loop's end, the statuses, the slots after, the results)."""
    _install(rig, case)
    store = _Store(copy.deepcopy(case.cfgs), copy.deepcopy(case.records))
    results = Imports(channels=store, m3u=_Playlist(), xmltv=_Guide(copy.deepcopy(case.progs))).syncAll(
        force_scope=case.force_scope)
    assert ('END',) in rig.trace
    loop = rig.trace[:rig.trace.index(('END',))]
    return loop, {k: v['status'] for k, v in results.items()}, dict(imports_mod._GUIDE_SELFHEAL_LAST), results


# ================================================================ the model: 288d1b4c's in-line gate, as a spec

def _model_heal(case, cfg, slots):
    """The imports.56 / .59 self-heal for one entry, from the case's own data (not replay_helpers)."""
    iid = cfg.get('id')
    if not iid or not cfg.get('enabled', True):
        return False
    if not (cfg.get('epg_url') or cfg.get('epg_path')):
        return False
    if not any(r.get('import_source') == iid and r.get('enabled', True) and not r.get('is_orphan')
               and not r.get('unallocated') for r in case.records):
        return False
    suffix = '@%s' % iid
    for prog, stop in zip(case.progs, case.stops):
        if prog['channel'].endswith(suffix) and (stop is None or stop > NOW):
            return False
    if case.cache.get(iid) != 'good':
        return False
    last = slots.get(iid)
    if last and 0 <= NOW - last < imports_mod.GUIDE_SELFHEAL_MIN_INTERVAL_SEC:
        return False
    slots[iid] = float(NOW)
    return True


def _setting(trace, case, key):
    trace.append(('setting', key))
    value = case.settings.get(key, 0)
    if value is RAISES:
        raise TypeError('Invalid setting type')
    return value


def _int(value, default):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return default


def _model(case):
    """(trace up to the loop's end, statuses, slots after, {key: decision}) as 288d1b4c's syncAll gives them."""
    trace, statuses, decisions = [], {}, {}
    slots = dict(case.slots)
    fs = case.force_scope
    known = {c.get('id') for c in case.cfgs if c.get('id')}
    if fs is not None and fs not in ('all', RENDER_ONLY_KICK) and fs not in known:
        trace.append(('log', DEBUG, "syncAll, force_scope=%r doesn't match any known import id (typo? known: %s)"
                      % (fs, sorted(known))))
    for cfg in case.cfgs:
        iid = cfg.get('id') or ''
        enabled = cfg.get('enabled', True)
        force = fs == 'all' or (fs is not None and fs == cfg.get('id'))
        changed = bool(enabled) and importcfg_helpers.config_changed(cfg)
        if changed and not force:
            force = True
            trace.append(('log', INFO, '[%s] syncAll, settings changed since its last sync -- syncing it now' % iid))
        if not force and enabled and cfg.get('id'):
            try:
                scope = imports_mod.DISK_PRESENCE_SCOPE_BY_CODE.get(int(_setting(trace, case, SCOPE) or 0), 'main_m3u')
            except Exception:
                scope = 'main_m3u'
            trace.append(('disk', cfg.get('id'), scope))
            if case.disk.get(cfg.get('id'), False):
                force = True
                trace.append(('log', INFO, '[%s] syncAll, disk-presence: forcing sync (scope=%s, file missing/stub)'
                              % (cfg.get('id'), scope)))
        if not force and _model_heal(case, cfg, slots):
            force = True
            trace.append(('log', WARNING, '[%s] syncAll, guide missing from %s — forcing a sync (self-heal)'
                          % (iid, imports_mod.XMLTVFLE)))
        if not force and enabled and cfg.get('last_status') != 'failed':
            trace.append(('links_changed', iid))
            if case.links_changed.get(iid, False):
                force = True
                trace.append(('log', INFO, '[%s] syncAll, new replay links file — forcing a sync' % iid))
        if not force and enabled and cfg.get('last_status') != 'failed':
            trace.append(('links_stale', iid))
            if case.links_stale.get(iid, False):
                force = True
                trace.append(('log', INFO, '[%s] syncAll, replay links file is stale — forcing a sync' % iid))
        decision = 'sync' if enabled else 'disabled'
        if enabled and cfg.get('id'):
            rim = _int(cfg.get('refresh_interval_min'), 0)
            last = _int(cfg.get('last_sync_at'), 0)
            try:
                curve = imports_mod.RETRY_CURVE_BY_CODE.get(int(_setting(trace, case, CURVE)), 'aggressive')
            except Exception:
                curve = 'aggressive'
            try:
                abandon_hours = int(_setting(trace, case, ABANDON) or 0)
            except Exception:
                abandon_hours = 0
            fail_count = _int(cfg.get('fail_count'), 0)
            try:
                failed_since = int(cfg.get('failed_since') or 0) or None
            except (TypeError, ValueError):
                failed_since = None
            status = cfg.get('last_status')
            epg_fail_count = _int(cfg.get('epg_fail_count'), 0)
            if (abandon_hours > 0 and failed_since and status == 'failed'
                    and NOW - failed_since >= abandon_hours * 3600 and not force):
                trace.append(('log', INFO, '[%s] syncAll, abandoned: failing %ds >= %dh (force Refresh to retry)'
                              % (iid, NOW - failed_since, abandon_hours)))
                decision = 'abandoned'
            elif not force and rim > 0 and last > 0:
                gate = rim * 60
                if status == 'failed' and fail_count > 0:
                    gate = computeRetryDelay(curve, fail_count, rim * 60)
                elif epg_fail_count > 0:
                    gate = computeRetryDelay(curve, epg_fail_count, rim * 60)
                elapsed = NOW - last
                if 0 <= elapsed < gate:
                    if status == 'failed' and fail_count > 0:
                        text = ('[%s] syncAll, retry gate: skipped (elapsed %ds < %ds backoff, fail_count=%d, curve=%s)'
                                % (iid, elapsed, gate, fail_count, curve))
                    elif epg_fail_count > 0:
                        text = ('[%s] syncAll, guide retry gate: skipped (elapsed %ds < %ds backoff, epg_fail_count=%d,'
                                ' curve=%s)' % (iid, elapsed, gate, epg_fail_count, curve))
                    else:
                        text = '[%s] syncAll, refresh-interval gate: skipped (elapsed %ds < %dm)' % (iid, elapsed, rim)
                    trace.append(('log', INFO, text))
                    decision = 'skipped'
        decisions[iid] = decision
        if decision in ('skipped', 'abandoned'):
            statuses[iid] = decision
        else:
            trace.append(('syncOne', iid, changed))
            statuses[iid] = 'disabled' if not enabled else ('unchanged' if cfg.get('id') else 'failed')
    return trace, statuses, slots, decisions


# ================================================================ generated cases

def _ts(epoch, offset='+0000'):
    shift = 0
    if offset:
        shift = (int(offset[1:3]) * HOUR + int(offset[3:5]) * 60) * (1 if offset[0] == '+' else -1)
    return time.strftime('%Y%m%d%H%M%S', time.gmtime(epoch + shift)) + (' ' + offset if offset else '')


UNREADABLE = (None, '', 'garbage', '2026121', '20261310250000 +0100', '20261211140507 +01', 12345)


def _add_programmes(rng, case, channel, kind):
    """Programmes of `channel`: kind 'ended', 'unended', 'unreadable', 'edge' (stops exactly now: ended) or
    'mixed' (ended ones and one that hasn't ended)."""
    def add(stop, text=None):
        offset = rng.choice(('+0000', '+0100', '-0500', '+0530', ''))
        prog = {'channel': channel, 'start': _ts((stop or NOW) - HOUR, offset), 'title': [('Show', 'es')]}
        prog['stop'] = text if text is not None or stop is None else _ts(stop, offset)
        if prog['stop'] is ABSENT:
            del prog['stop']
        case.progs.append(prog)
        case.stops.append(stop)
    if kind in ('ended', 'mixed'):
        for _n in range(rng.randint(1, 3)):
            add(NOW - rng.randint(1, 5 * DAY))
    if kind in ('unended', 'mixed'):
        add(NOW + rng.randint(1, 2 * DAY))
    if kind == 'edge':
        add(NOW)
        add(NOW - 1)
    if kind == 'unreadable':
        add(None, rng.choice(UNREADABLE + (ABSENT,)))


def _maybe(rng, cfg, key, choices):
    value = rng.choice(choices + (ABSENT,))
    if value is not ABSENT:
        cfg[key] = value


def _gen(rng, force=True):
    case = Case()
    ids = rng.sample(IDS, rng.randint(1, 4))
    if rng.random() < 0.15:
        ids[rng.randrange(len(ids))] = rng.choice((None, '', ABSENT))
    for iid in ids:
        cfg = {'name': 'Import'}
        if iid is not ABSENT:
            cfg['id'] = iid
        key = cfg.get('id') or ''
        _maybe(rng, cfg, 'enabled', (True,) * 12 + (False, 0, None))
        if rng.random() < 0.85:
            cfg['epg_path'] = 'guide-%s.xml' % rng.randint(1, 9)
        _maybe(rng, cfg, 'refresh_interval_min', (600,) * 6 + (60, 1, '600', 'junk', None, 0, -5))
        _maybe(rng, cfg, 'last_sync_at', (NOW - 60,) * 4 + (NOW - 3000, NOW - 3000, NOW - 11 * HOUR, NOW + 300, 0,
                                                           None, 'junk', str(NOW - 120)))
        _maybe(rng, cfg, 'last_status', ('ok', 'unchanged', 'failed', 'failed', 'warning', None))
        _maybe(rng, cfg, 'fail_count', (0, 1, 2, 5, 25, 'junk', None))
        _maybe(rng, cfg, 'failed_since', (None, 0, NOW - 120, NOW - 50 * HOUR, NOW - 50 * HOUR, NOW + 600, 'junk',
                                          NOW - 48 * HOUR, NOW - HOUR))     # the last two: the abandon boundary
        _maybe(rng, cfg, 'epg_fail_count', (0, 1, 3, 'junk'))
        # config_key last: the fingerprint covers the settings above
        ck = rng.choice(('absent',) * 5 + ('same', 'same', 'pending', 'other'))
        if ck == 'pending':
            cfg['config_key'] = importcfg_helpers.CONFIG_KEY_PENDING
        elif ck == 'same':
            cfg['config_key'] = importcfg_helpers.config_fingerprint(cfg)
        elif ck == 'other':
            cfg['config_key'] = '0123456789abcdef'
        if not key and cfg.get('failed_since') == 'junk':
            # syncAll's failure tracking after syncOne (unchanged here) reads a failed sync's failed_since with
            # int() and no guard; an import without an id always fails, so leave the junk value to the others.
            del cfg['failed_since']
            if 'config_key' in cfg and cfg['config_key'] not in ('pending', '0123456789abcdef'):
                cfg['config_key'] = importcfg_helpers.config_fingerprint(cfg)
        case.cfgs.append(cfg)
        case.disk[key] = rng.random() < 0.1
        case.links_changed[key] = rng.random() < 0.1
        case.links_stale[key] = rng.random() < 0.1
        if key:
            for n in range(rng.randint(0, 2)):
                rec = {'id': 'c%d@%s' % (n, key), 'import_source': key, 'type': 'import'}
                _maybe(rng, rec, 'enabled', (True, True, False))
                rec['is_orphan'] = rng.random() < 0.15
                rec['unallocated'] = rng.random() < 0.15
                case.records.append(rec)
            kind = rng.choice(('none', 'ended', 'ended', 'unended', 'unreadable', 'edge', 'mixed'))
            if kind != 'none':
                _add_programmes(rng, case, 'c%d@%s' % (rng.randint(0, 1), key), kind)
            case.cache[key] = rng.choice(('good', 'good', 'stub', 'absent'))
            slot = rng.choice((None, None, NOW - 600, NOW - 4 * HOUR, NOW + 600))
            if slot is not None:
                case.slots[key] = slot
    # a programme of somebody else's channel, and one that is nobody's
    case.progs.append({'channel': 'c9@elsewhere', 'start': _ts(NOW), 'stop': _ts(NOW + HOUR), 'title': []})
    case.stops.append(NOW + HOUR)
    case.settings = {SCOPE: rng.choice((0, 0, 1, 2, 9, None, 'x', RAISES)),
                     CURVE: rng.choice((1, 1, 0, 2, 3, 7, None, RAISES)),
                     ABANDON: rng.choice((0, 1, 1, 48, 48, None, 'junk', RAISES))}
    if force:
        named = [c.get('id') for c in case.cfgs if c.get('id')]
        case.force_scope = rng.choice((None, None, None, 'all', 'typo', RENDER_ONLY_KICK) + tuple(named))
    return case


def _cases(seed, force=True):
    rng = random.Random(seed)
    return [_gen(rng, force) for _n in range(CASES)]


# ================================================================ Behaviour pins: the same gate as before

@pytest.mark.parametrize('seed', SEEDS)
def test_gate_matrix_same_statuses_lines_and_checks_as_before(rig, seed):
    """THE EQUIVALENCE (Behaviour pin: holds on 288d1b4c too). Over a seeded matrix -- kicks ('all', an import's
    id, an unknown id, the render-only kick, none), settings 'pending' / changed / unchanged / missing, disk
    missing, replay links changed or stale, the retry curves and their backoff, abandoned imports, refresh interval
    0 or junk, last sync 0, in the future or junk, switched-off imports (False, 0, None) and imports without an id,
    the guide self-heal (a guide that ended, did not, can't be read or ends exactly now; live channels or not; the
    cache file good, a stub or missing; the slot used or not) and gate settings that read 0, junk, an unknown code
    or raise -- syncAll records the same status for each import, writes the same log lines (text, level, order),
    reads the same gate settings and makes the same checks in the same order, calls syncOne with the same
    full_read, and leaves the same self-heal slots as 288d1b4c's in-line gate (the model above, which is its
    code read as a spec)."""
    for n, case in enumerate(_cases(seed)):
        loop, statuses, slots, _results = _sync(rig, case)
        want_loop, want_statuses, want_slots, _decisions = _model(case)
        assert loop == want_loop, 'seed %d case %d' % (seed, n)
        assert statuses == want_statuses, 'seed %d case %d' % (seed, n)
        assert slots == want_slots, 'seed %d case %d' % (seed, n)


def _abandon_boundary(case, cfg):
    """The entry fails for exactly Imports_Failure_Abandon_Hours (the abandon check's `>=` decides it)."""
    try:
        hours = int(case.settings.get(ABANDON) or 0)
    except (TypeError, ValueError):
        hours = 0
    since = cfg.get('failed_since')
    return (hours > 0 and isinstance(since, int) and since > 0 and cfg.get('last_status') == 'failed'
            and NOW - since == hours * 3600)


def test_the_matrix_reaches_every_branch_of_the_gate(monkeypatch):
    """Behaviour pin: holds on 288d1b4c too (it reads only the generated cases and the model). The seeded matrix
    is wide enough: each line the gate can write, each decision, the gate checks and each kind of kick and setting
    value occur many times, so a branch changed anywhere in the gate shows in the equivalence above; so do the
    abandon check's exact boundary (failing for exactly the abandon hours) and imports inside their retry backoff's
    jitter band (the rig's draw holds them back, the band's lowest draw would sync them: the dry run's case)."""
    seen = {}

    def count(key):
        seen[key] = seen.get(key, 0) + 1
    for seed in SEEDS:
        for case in _cases(seed):
            monkeypatch.setattr(imports_mod.random, 'randint', lambda a, b: a)      # the band's lowest draw
            lowest = _model(case)[3]
            monkeypatch.setattr(imports_mod.random, 'randint', lambda a, b: b // 3)   # the rig's draw
            trace, _statuses, _slots, decisions = _model(case)
            count(('band', sum(1 for key in decisions if decisions[key] != lowest[key])))
            for cfg in case.cfgs:
                if _abandon_boundary(case, cfg):
                    count('abandon boundary')
            for item in trace:
                count(item if item[0] == 'log' else item[0])
            for decision in decisions.values():
                count(('decision', decision))
            count(('kick', 'none' if case.force_scope is None else case.force_scope
                   if case.force_scope in ('all', 'typo', RENDER_ONLY_KICK) else 'an id'))
            for key, value in case.settings.items():
                count(('setting value', key, repr(value)))
            if any(not c.get('id') for c in case.cfgs):
                count('no id')
    for needle in ('settings changed since its last sync', 'syncAll, disk-presence', 'syncAll, guide missing from',
                   'syncAll, new replay links file', 'syncAll, replay links file is stale', 'syncAll, abandoned',
                   'syncAll, retry gate', 'syncAll, guide retry gate', 'syncAll, refresh-interval gate',
                   "syncAll, force_scope="):
        hits = sum(n for key, n in seen.items() if key[0] == 'log' and needle in key[2])
        assert hits >= 5, (needle, hits)
    for key in [('decision', d) for d in ('sync', 'disabled', 'skipped', 'abandoned')] + [
            'disk', 'links_changed', 'links_stale', 'syncOne', 'setting', 'no id'] + [
            ('kick', k) for k in ('none', 'all', 'typo', RENDER_ONLY_KICK, 'an id')]:
        assert seen.get(key, 0) >= 5, (key, seen.get(key, 0))
    for key in GATE_SETTINGS:
        assert seen.get(('setting value', key, 'Raises()'), 0) >= 5, key
    assert seen.get('abandon boundary', 0) >= 5, seen.get('abandon boundary', 0)
    assert sum(n for key, n in seen.items() if key[0] == 'band' and key[1] > 0) >= 5


def _one(**over):
    cfg = {'id': 'mp', 'name': 'MP', 'enabled': True, 'epg_path': 'guide.xml', 'refresh_interval_min': 600,
           'last_sync_at': NOW - 60, 'last_status': 'unchanged'}
    cfg.update(over)
    case = Case()
    case.cfgs = [cfg]
    case.cache = {'mp': 'good'}
    case.records = [{'id': 'c1@mp', 'import_source': 'mp', 'type': 'import', 'enabled': True}]
    case.progs = [{'channel': 'c1@mp', 'start': _ts(NOW - HOUR), 'stop': _ts(NOW + HOUR), 'title': [('S', '')]}]
    case.stops = [NOW + HOUR]
    case.settings = {SCOPE: 0, CURVE: 1, ABANDON: 0}
    return case


CHECKS = [('setting', SCOPE), ('disk', 'mp', 'main_m3u'), ('links_changed', 'mp'), ('links_stale', 'mp'),
          ('setting', CURVE), ('setting', ABANDON)]


def test_refresh_interval_gate_line_and_result(rig):
    """Behaviour pin: holds on 288d1b4c too. The everyday hour: the import synced a minute ago with a 10-hour
    interval is skipped with exactly this line, and its result is the entry's copy with nothing parsed."""
    loop, statuses, _slots, results = _sync(rig, _one())
    assert loop == CHECKS + [('log', INFO, '[mp] syncAll, refresh-interval gate: skipped (elapsed 60s < 600m)')]
    assert statuses == {'mp': 'skipped'}
    assert results['mp'] == {'import_id': 'mp', 'status': 'skipped', 'updated_cfg': _one().cfgs[0], 'parsed': [],
                             'new': [], 'refreshed': [], 'orphans': [], 'epg_pairs': [], 'epg_id_map': {},
                             'error': None}


def test_abandoned_line_and_result(rig):
    """Behaviour pin: holds on 288d1b4c too."""
    case = _one(last_status='failed', fail_count=4, failed_since=NOW - 50 * HOUR)
    case.settings[ABANDON] = 48
    loop, statuses, _slots, results = _sync(rig, case)
    assert loop == [('setting', SCOPE), ('disk', 'mp', 'main_m3u'), ('setting', CURVE), ('setting', ABANDON),
                    ('log', INFO, '[mp] syncAll, abandoned: failing 180000s >= 48h (force Refresh to retry)')]
    assert statuses == {'mp': 'abandoned'}
    assert results['mp']['updated_cfg'] == case.cfgs[0] and results['mp']['parsed'] == []


def test_retry_gate_line(rig):
    """Behaviour pin: holds on 288d1b4c too. The 'fixed' curve retries after 5 minutes."""
    case = _one(last_status='failed', fail_count=2)
    case.settings[CURVE] = 3
    loop, statuses, _slots, _results = _sync(rig, case)
    assert loop[-1] == ('log', INFO, '[mp] syncAll, retry gate: skipped (elapsed 60s < 300s backoff, fail_count=2, '
                                     'curve=fixed)')
    assert statuses == {'mp': 'skipped'}


def test_settings_change_syncs_with_a_full_read(rig):
    """Behaviour pin: holds on 288d1b4c too. A dashboard Save ('pending') syncs now, reading the playlist in
    full; no other check runs for it."""
    loop, statuses, _slots, _results = _sync(rig, _one(config_key='pending'))
    assert loop == [('log', INFO, '[mp] syncAll, settings changed since its last sync -- syncing it now'),
                    ('setting', CURVE), ('setting', ABANDON), ('syncOne', 'mp', True)]
    assert statuses == {'mp': 'unchanged'}


def test_a_kick_for_one_import_forces_only_that_one(rig):
    """Behaviour pin: holds on 288d1b4c too."""
    case = _one()
    other = dict(case.cfgs[0], id='eb')
    case.cfgs.append(other)
    case.cache['eb'] = 'good'
    case.force_scope = 'eb'
    loop, statuses, _slots, _results = _sync(rig, case)
    assert statuses == {'mp': 'skipped', 'eb': 'unchanged'}
    assert loop[-3:] == [('setting', CURVE), ('setting', ABANDON), ('syncOne', 'eb', False)]


def test_a_switched_off_import_goes_to_syncOne_quietly(rig):
    """Behaviour pin: holds on 288d1b4c too. No check, no setting read, no line; syncOne answers 'disabled'."""
    for value in (False, 0, None):
        loop, statuses, _slots, _results = _sync(rig, _one(enabled=value, config_key='pending'))
        assert loop == [('syncOne', 'mp', False)]
        assert statuses == {'mp': 'disabled'}


def test_self_heal_line_and_slot(rig):
    """Behaviour pin: holds on 288d1b4c too. The import's guide has only ended shows and its cache holds a guide:
    forced, with this WARNING line; the slot is taken; a second cycle within 3 h does not self-heal again."""
    case = _one()
    case.progs[0]['stop'] = _ts(NOW - 60)
    case.stops = [NOW - 60]
    loop, statuses, slots, _results = _sync(rig, case)
    assert ('log', WARNING, '[mp] syncAll, guide missing from %s — forcing a sync (self-heal)'
            % imports_mod.XMLTVFLE) in loop
    assert statuses == {'mp': 'unchanged'} and slots == {'mp': float(NOW)}
    case.slots = slots
    loop, statuses, slots, _results = _sync(rig, case)
    assert statuses == {'mp': 'skipped'} and slots == {'mp': float(NOW)}


# ================================================================ the shared gate and the dry run

def test_gate_constants_and_signatures():
    """Fails on 288d1b4c: there is no shared gate. The decisions are text; the held-back ones are the statuses
    the commit knows (importcfg_helpers.SKIPPED_STATUSES); _guideNeedsSelfHeal keeps its signature (tests patch it)."""
    assert (imports_mod.GATE_SYNC, imports_mod.GATE_DISABLED) == ('sync', 'disabled')
    assert (imports_mod.GATE_SKIPPED, imports_mod.GATE_ABANDONED) == importcfg_helpers.SKIPPED_STATUSES
    assert list(inspect.signature(Imports._gateDecision).parameters) == [
        'self', 'import_cfg', 'existing_channels', 'force_scope', 'self_heal', 'log', 'retry_delay']
    assert inspect.signature(Imports._gateDecision).parameters['retry_delay'].default is None
    assert list(inspect.signature(Imports._guideNeedsSelfHeal).parameters) == ['self', 'import_cfg', 'existing_channels']
    assert list(inspect.signature(Imports._selfHealDue).parameters) == [
        'self', 'import_cfg', 'existing_channels', 'now', 'unended']
    assert list(inspect.signature(Imports.importsDue).parameters) == ['self', 'cover']


@pytest.mark.parametrize('seed', SEEDS)
def test_dry_run_agrees_with_syncAll_writes_nothing_and_logs_nothing(rig, monkeypatch, seed):
    """Fails on 288d1b4c: there is no importsDue. On the matrix without a kick, importsDue (the coverage taken
    from the same guide) names exactly the switched-on imports syncAll's gate syncs with the retry backoff's lowest
    draw (earliestRetryDelay), in order ('' for one without an id) -- so every import syncAll then sends to syncOne,
    whatever its own draw; it logs nothing, takes no self-heal slot and never calls syncOne; and the syncAll that
    follows still matches 288d1b4c in full -- a self-heal the dry run found due still fires."""
    for n, case in enumerate(_cases(seed, force=False)):
        _install(rig, case)
        store = _Store(copy.deepcopy(case.cfgs), copy.deepcopy(case.records))
        ids = [c.get('id') for c in case.cfgs if c.get('id')]
        cover = replay_helpers.guide_cover(case.progs, ids)
        due = Imports(channels=store).importsDue(cover)
        want_loop, want_statuses, want_slots, decisions = _model(case)
        with monkeypatch.context() as patch:
            patch.setattr(imports_mod.random, 'randint', lambda a, b: a)      # the band's lowest draw
            lowest = _model(case)[3]
        keys = [c.get('id') or '' for c in case.cfgs]
        assert due == [key for key in keys if lowest[key] == 'sync'], 'seed %d case %d' % (seed, n)
        assert set(key for key in keys if decisions[key] == 'sync') <= set(due), 'seed %d case %d' % (seed, n)
        assert not [t for t in rig.trace if t[0] in ('log', 'syncOne', 'END')], 'seed %d case %d' % (seed, n)
        assert imports_mod._GUIDE_SELFHEAL_LAST == case.slots, 'seed %d case %d' % (seed, n)
        loop, statuses, slots, _results = _sync(rig, case)
        assert (loop, statuses, slots) == (want_loop, want_statuses, want_slots), 'seed %d case %d' % (seed, n)


def test_dry_run_finds_a_self_heal_and_the_full_cycle_still_makes_it(rig):
    """Fails on 288d1b4c. The guide ran out (only ended shows; the cache holds a guide; slot free): the dry run says
    'mp' is due, takes no slot and logs nothing, also when asked again; the full cycle then self-heals (its WARNING
    line, the slot taken), and a dry run after that no longer finds it due (the slot is used for 3 h)."""
    case = _one()
    case.progs[0]['stop'] = _ts(NOW - 60)
    case.stops = [NOW - 60]
    _install(rig, case)
    cover = replay_helpers.guide_cover(case.progs, ['mp'], keep=renderers._placeable)
    assert cover == {'mp': NOW - 60}
    for _n in range(3):
        assert Imports(channels=_Store(case.cfgs, case.records)).importsDue(cover) == ['mp']
    assert imports_mod._GUIDE_SELFHEAL_LAST == {} and rig.trace == [
        ('setting', SCOPE), ('disk', 'mp', 'main_m3u'), ('setting', CURVE), ('setting', ABANDON)] * 3
    loop, statuses, slots, _results = _sync(rig, case)
    assert ('log', WARNING, '[mp] syncAll, guide missing from %s — forcing a sync (self-heal)'
            % imports_mod.XMLTVFLE) in loop
    assert statuses == {'mp': 'unchanged'} and slots == {'mp': float(NOW)}
    rig.trace[:] = []
    assert Imports(channels=_Store(case.cfgs, case.records)).importsDue(cover) == []
    assert not [t for t in rig.trace if t[0] == 'log']


def test_dry_run_a_kick_never_counts_and_a_switched_off_import_is_never_due(rig):
    """Fails on 288d1b4c. importsDue asks without a kick; a switched-off import, even one whose settings
    changed, is not due; an enabled one without an id is ('')."""
    case = _one()
    case.cfgs.append({'name': 'off', 'id': 'eb', 'enabled': False, 'config_key': 'pending'})
    case.cfgs.append({'name': 'no id', 'enabled': True})
    _install(rig, case)
    assert Imports(channels=_Store(case.cfgs, case.records)).importsDue({'mp': NOW + HOUR}) == ['']
    rig.trace[:] = []
    assert Imports(channels=_Store([dict(case.cfgs[0], config_key='pending')], case.records)).importsDue({}) == ['mp']
    assert rig.trace == [('setting', CURVE), ('setting', ABANDON)], 'no line, no check but the gate settings'
    with pytest.raises(RuntimeError):
        Imports().importsDue({})


# A failing import inside its retry backoff's jitter band (computeRetryDelay: the curve's delay +-12.5 %, a random
# draw): (the Imports_Failure_Retry_Curve code, the failure count, the guide alone failed, the curve's delay).
BAND = [(1, 4, False, 3600), (1, 5, False, 7200), (1, 6, True, 14400), (2, 2, False, 1800)]


def _failing(count, guide_only, elapsed):
    """One import failing `count` times (or only its guide), its last try `elapsed` seconds ago, its guide with shows
    to come (no self-heal), a 10-hour refresh interval."""
    if guide_only:
        return _one(last_status='ok', epg_fail_count=count, last_sync_at=NOW - elapsed)
    return _one(last_status='failed', fail_count=count, failed_since=NOW - elapsed, last_sync_at=NOW - elapsed)


def test_earliest_retry_delay_is_the_low_end_of_the_band(monkeypatch):
    """earliestRetryDelay gives what computeRetryDelay gives with its jitter's lowest draw, and never more than any
    other draw, for every curve (an unknown one read as aggressive), failure count and refresh interval; it makes no
    random draw. Fails on 288d1b4c: no earliestRetryDelay."""
    draws = []

    def lowest(a, b):
        draws.append((a, b))
        return a
    for curve in sorted(imports_mod.RETRY_CURVES) + ['disabled', 'unknown']:
        for count in range(-1, imports_mod.FAIL_COUNT_CAP + 3):
            for cap in (1, 60, 600, 3600, 36000, 10 ** 9):
                monkeypatch.setattr(imports_mod.random, 'randint', lowest)
                low = computeRetryDelay(curve, count, cap)
                del draws[:]
                assert imports_mod.earliestRetryDelay(curve, count, cap) == low, (curve, count, cap)
                assert draws == []
                for pick in (lambda a, b: 0, lambda a, b: b):
                    monkeypatch.setattr(imports_mod.random, 'randint', pick)
                    assert computeRetryDelay(curve, count, cap) >= low, (curve, count, cap)


@pytest.mark.parametrize('curve, count, guide_only, delay', BAND)
def test_the_dry_run_calls_a_failing_import_due_whenever_syncAll_could_sync_it(rig, monkeypatch, curve, count,
                                                                               guide_only, delay):
    """An import inside its backoff's jitter band: the dry run calls it due from the band's low end on, the first
    moment any draw of syncAll's gate could sync it, without a draw of its own; syncAll's gate then decides with its
    one draw, as when every hour was full (288d1b4c). Before the band it is not due, and no draw would sync it.
    Fails on 288d1b4c (no dry run), and with the dry run drawing for itself (two draws: a retry in the band's hour
    about half as likely)."""
    bound = delay // 8
    low, high = delay - bound, delay + bound
    draws = []

    def top(a, b):
        draws.append('draw')
        return b
    for elapsed in (low - 1, low, low + 1, delay, high - 1, high, high + 1):
        case = _failing(count, guide_only, elapsed)
        case.settings[CURVE] = curve
        _install(rig, case)
        store = _Store(case.cfgs, case.records)
        monkeypatch.setattr(imports_mod.random, 'randint', top)
        del draws[:]
        due = Imports(channels=store).importsDue({'mp': NOW + HOUR})
        assert draws == [], elapsed
        assert due == (['mp'] if elapsed >= low else []), (elapsed, low, high)
        for pick, first in ((lambda a, b: a, low), (top, high)):
            monkeypatch.setattr(imports_mod.random, 'randint', pick)
            _loop, statuses, _slots, _results = _sync(rig, case)
            assert statuses == {'mp': 'unchanged' if elapsed >= first else 'skipped'}, (elapsed, first)


def test_a_failing_import_is_retried_in_its_band_hour_as_often_as_before(rig, monkeypatch):
    """Real (seeded) random draws, an import failing 4 times on the aggressive curve (a 1-hour backoff, +-450 s),
    its last try 3,605 s ago: over 4,000 such hours, the share in which the dry run calls it due AND syncAll's gate
    then syncs it is the share in which syncAll's gate alone syncs it (288d1b4c: every hour was full and one draw
    decided), about half, within 0.03. Fails on 288d1b4c (no dry run), and with the dry run drawing for itself
    (about a quarter)."""
    trials = 4000
    case = _failing(4, False, 3605)
    _install(rig, case)
    store = _Store(case.cfgs, case.records)

    def synced():
        imp = Imports(channels=store)
        decision, _changed = imp._gateDecision(case.cfgs[0], case.records, None, imp._guideNeedsSelfHeal, imp.log)
        return decision == imports_mod.GATE_SYNC
    monkeypatch.setattr(imports_mod, 'random', random.Random(77))
    before = sum(1 for _n in range(trials) if synced()) / float(trials)
    monkeypatch.setattr(imports_mod, 'random', random.Random(78))
    after = sum(1 for _n in range(trials)
                if Imports(channels=store).importsDue({'mp': NOW + HOUR}) == ['mp'] and synced()) / float(trials)
    assert 0.45 < before < 0.56, before
    assert abs(after - before) < 0.03, (before, after)


def test_selfHealDue_writes_nothing_and_guideUnended(rig):
    """Fails on 288d1b4c. _selfHealDue answers without taking the slot, however often it is asked; the slot rule
    is the same (3 h, a slot in the future doesn't block); _guideUnended is True without guide data (no self-heal
    then, as before) and otherwise the slice rule."""
    case = _one()
    _install(rig, case)
    imp = Imports(xmltv=_Guide([]))
    cfg, recs = case.cfgs[0], case.records

    def never(iid, now):
        return False
    for _n in range(3):
        assert imp._selfHealDue(cfg, recs, NOW, never) is True
    assert imports_mod._GUIDE_SELFHEAL_LAST == {}
    assert imp._selfHealDue(cfg, recs, NOW, lambda iid, now: True) is False
    imports_mod._GUIDE_SELFHEAL_LAST['mp'] = NOW - 600
    assert imp._selfHealDue(cfg, recs, NOW, never) is False
    imports_mod._GUIDE_SELFHEAL_LAST['mp'] = NOW + 600
    assert imp._selfHealDue(cfg, recs, NOW, never) is True
    assert Imports()._guideUnended('mp', NOW) is True
    assert Imports()._guideNeedsSelfHeal(cfg, recs) is False
    assert Imports(xmltv=_Guide(case.progs))._guideUnended('mp', NOW) is True
    assert Imports(xmltv=_Guide(case.progs))._guideUnended('mp', NOW + 2 * HOUR) is False


# ================================================================ replay_helpers: one rule, two readers

LOOKALIKES = ('mp', 'au', 'x@au', 'p', 'MP')


def _seeded_guide(seed):
    """Programmes for the LOOKALIKES (and others): offsets, unreadable or missing stops, unplaceable programmes
    (no start, an empty stop, a channel that isn't text), non-dict items, bare ids."""
    rng = random.Random(seed)
    progs = []
    channels = ['c1@mp', 'c2@mp', 'c1@au', 'c1@x@au', 'c1@p', 'c1@MP', 'mp', 'c1@mpx', 'c1@elsewhere', '@mp']
    for _n in range(rng.randint(0, 60)):
        stop = NOW + rng.randint(-3 * DAY, 3 * DAY)
        offset = rng.choice(('+0000', '+0100', '-0500', '+0530', ''))
        prog = {'channel': rng.choice(channels), 'start': _ts(stop - HOUR, offset), 'stop': _ts(stop, offset),
                'title': [('S', '')]}
        roll = rng.random()
        if roll < 0.08:
            prog['stop'] = rng.choice(UNREADABLE)
        elif roll < 0.12:
            del prog['stop']
        elif roll < 0.16:
            del prog['start']
        elif roll < 0.18:
            prog['channel'] = rng.choice((None, 7, ''))
        progs.append(prog)
        if rng.random() < 0.03:
            progs.append(rng.choice((None, 'text', 5, ['c1@mp'])))
    return progs


def _times(progs):
    out = {NOW, NOW - 1, NOW + 1, NOW + 7 * DAY}
    for p in progs:
        stop = clock_helpers.xmltv_to_epoch(p.get('stop')) if isinstance(p, dict) else None
        if stop is not None:
            out.update((stop - 1, stop, stop + 1))
    return sorted(out)


@pytest.mark.parametrize('seed', range(1, 41))
def test_slice_unended_and_cover_unended_are_one_rule(seed):
    """Fails on 288d1b4c. On seeded guides, for every import id (look-alikes included: 'x@au' and 'au' both own
    'c1@x@au'; 'MP', 'p' and a bare 'mp' own nothing of 'mp') and every time around each stop, the recorded
    coverage answers what the scan of the guide answers -- without `keep`, and with renderers._placeable against
    the scan of the programmes a render writes. The scan is also the imports.59 rule itself (any show of the import
    whose stop can't be read or is after the time)."""
    progs = _seeded_guide(seed)
    cover = replay_helpers.guide_cover(progs, LOOKALIKES)
    placeable = [p for p in progs if renderers._placeable(p)]
    cover_kept = replay_helpers.guide_cover(progs, LOOKALIKES, keep=renderers._placeable)
    for iid in LOOKALIKES:
        for t in _times(progs):
            scan = replay_helpers.slice_unended(progs, iid, t)
            assert scan == replay_helpers.cover_unended(cover, iid, t), (iid, t)
            assert replay_helpers.slice_unended(placeable, iid, t) == replay_helpers.cover_unended(cover_kept, iid, t)
            rule = any(isinstance(p, dict) and isinstance(p.get('channel'), str) and p['channel'].endswith('@' + iid)
                       and (clock_helpers.xmltv_to_epoch(p.get('stop')) is None
                            or clock_helpers.xmltv_to_epoch(p.get('stop')) > t) for p in progs)
            assert scan == rule, (iid, t)


def test_cover_values():
    """Fails on 288d1b4c. None for an import without a show, COVER_OPEN for one with an unreadable stop (it never
    ends), else the latest stop; an id missing from the record, or no record, counts as no show."""
    progs = [{'channel': 'c1@mp', 'stop': _ts(NOW + 60)}, {'channel': 'c2@mp', 'stop': _ts(NOW - 60)},
             {'channel': 'c1@au', 'stop': 'garbage'}, {'channel': 'c1@au', 'stop': _ts(NOW)}]
    cover = replay_helpers.guide_cover(progs, ['mp', 'au', 'eb'])
    assert cover == {'mp': NOW + 60, 'au': replay_helpers.COVER_OPEN, 'eb': None}
    assert replay_helpers.COVER_OPEN == float('inf')
    assert replay_helpers.cover_unended(cover, 'au', NOW + 365 * DAY) is True
    assert replay_helpers.cover_unended(cover, 'mp', NOW + 60) is False
    assert replay_helpers.cover_unended(cover, 'eb', NOW) is False
    assert replay_helpers.cover_unended(cover, 'zz', NOW) is False
    assert replay_helpers.cover_unended(None, 'mp', NOW) is False
    assert replay_helpers.guide_cover(None, ['mp']) == {'mp': None}
    assert replay_helpers.import_stop({'channel': 'c1@mp'}, '@mp') == replay_helpers.COVER_OPEN
    assert replay_helpers.import_stop({'channel': 'c1@mpx'}, '@mp') is None
    assert replay_helpers.import_stop('c1@mp', '@mp') is None


# ================================================================ the record matches the guide read back

class _Seasonal(object):
    def __init__(self, *args, **kwargs):
        pass

    def getHoliday(self, *args, **kwargs):
        return {'name': 'Test Holiday'}


@pytest.mark.parametrize('seed', range(1, 9))
def test_the_cover_answers_what_a_scan_of_the_reloaded_file_answers(monkeypatch, tmp_path, seed):
    """Fails on 288d1b4c. The guide data a full cycle holds after its writes is rendered (renderers.render_xmltv),
    written, and read back by the REAL XMLTVS through FaithfulFile (Kodi 21.3's byte reads) with the same channel
    list: for every import and every time from the write on, the coverage recorded from the data in memory as
    tasks.py's _importsCycleDone records it (guide_cover keeping what render_xmltv wrote: renderers._placeable,
    minus the programmes the guide writer refused, which render_xmltv's `refused` collects) answers what the
    self-heal's scan of the reloaded guide answers. The data holds what such a cycle can hold: shows that ended long
    ago (the load drops them), offsets, unreadable stops (the load keeps them), programmes render_xmltv can't place
    and ones the guide writer refuses (no title, a rating without a value: never written), a playlist id holding
    another import's '@<id>'. Fails on 288d1b4c: no guide_cover (and no `refused`)."""
    monkeypatch.setattr(xmltv_mod, '_READ_ERRORS', loopguard_helpers.Failures())
    monkeypatch.setattr(FileAccess, '_plainRefusalLogged', False)
    monkeypatch.setattr(clock_helpers, 'now', lambda: float(NOW))
    monkeypatch.setattr(xmltvs_mod, 'Seasonal', _Seasonal)
    monkeypatch.setattr(xmltvs_mod, 'MIN_GUIDEDAYS', 3)
    monkeypatch.setattr(xmltvs_mod.XMLTVS, 'log', lambda self, msg, level=None: None)
    monkeypatch.setattr(xmltv_mod, 'log', lambda msg, level=None: None)
    rng = random.Random(seed)
    ids = ('mp', 'au', 'eb')
    chans = ['c1@mp', 'c2@mp', 'c1@au', 'foo@au@mp', 'c1@eb']   # 'foo@au@mp': a playlist id holding '@au', of 'mp'
    progs = []
    for cid in chans:
        if cid == 'c1@eb' and seed % 2:
            continue                                  # an import without a show
        for _n in range(rng.randint(0, 12)):
            stop = NOW + rng.randint(-5 * DAY, 2 * DAY)
            offset = rng.choice(('+0000', '+0100', '-0500', '+0530', ''))
            prog = {'channel': cid, 'start': _ts(stop - HOUR, offset), 'stop': _ts(stop, offset),
                    'title': [('Show %d' % _n, 'es')], 'desc': [('Plot', 'es')]}
            roll = rng.random()
            if roll < 0.08:
                prog['stop'] = rng.choice(('garbage', '2026121', '20261310250000 +0100'))
            elif roll < 0.14:
                prog['stop'] = rng.choice(('', '   ', None))       # not placeable: never written
            elif roll < 0.18:
                prog['start'] = ''                                 # not placeable: never written
            elif roll < 0.24:
                del prog['title']                                  # the guide writer refuses it: never written
            elif roll < 0.28:
                prog['rating'] = [{'system': 'VCHIP'}]              # no value: refused too
            progs.append(prog)
    data = {'data': {'date': '20261211000000'}, 'recordings': [], 'programmes': progs,
            'channels': [{'id': cid, 'display-name': [(cid, 'es')], 'icon': []} for cid in chans]}
    refused = []
    content = renderers.render_xmltv(data, refused=refused)
    assert content is not None
    assert refused == [p for p in progs if renderers._placeable(p) and ('title' not in p or 'rating' in p)]
    assert renderers.render_xmltv(data) == content                 # the content is the same without `refused`
    path = tmp_path / 'pseudotv.xml'
    path.write_bytes(content)

    import channels as channels_mod

    class _Channels(object):
        def __init__(self, *args, **kwargs):
            pass

        def getChannels(self):
            return [{'id': cid, 'type': 'import', 'enabled': True, 'import_source': cid.rsplit('@', 1)[1]}
                    for cid in chans]

        def getImports(self):
            return [{'id': iid} for iid in ids]
    monkeypatch.setattr(channels_mod, 'Channels', _Channels)
    opened = install_files(monkeypatch, xbmcvfs)
    guide = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=_Playlist())
    assert guide.loadFailed is False and str(path) in [f.path for f in opened]
    loaded = guide.XMLTVDATA['programmes']
    refused_ids = frozenset(id(p) for p in refused)
    cover = replay_helpers.guide_cover(progs, ids, keep=lambda p: renderers._placeable(p) and id(p) not in refused_ids)
    times = [t for t in _times(progs) if t >= NOW] + [NOW + 3 * DAY]
    for iid in ids:
        for t in times:
            assert replay_helpers.cover_unended(cover, iid, t) == replay_helpers.slice_unended(loaded, iid, t), \
                (seed, iid, t)
