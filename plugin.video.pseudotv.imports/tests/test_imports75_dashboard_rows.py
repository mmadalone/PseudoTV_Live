# -*- coding: utf-8 -*-
"""imports.75, the dashboard rows and the recordings entries (2026-12-02 review, B2; the user's to-do):

  R   addon.xml: "Add to Recordings" (30115) and "Remove Recording" (30117) leave the PseudoTV Live menu (the
      user's choice; there are no PseudoTV recordings on the box). context_record.py and its strings stay,
      unused: the entries could come back.
  1   B2  Custom-channel edits made in the dashboard's rows (number, name, the enabled tick box,
      drag-to-reorder), and the neighbours a renumber bumps, never reached the TV: /imports/channel/edit.json
      set no flag and kicked only the import sync (which renders imported stations alone), and the renumber
      cascades of /channels/add.json, /channels/edit.json and the import route moved other channels' numbers
      without a flag. Now:
        - the import route flags an enabled Custom record metadata_changed when its number, name or logo
          changed or it was switched back on, and kicks chkChanged inside its defer_kick gate;
        - /imports/refresh.json, a dashboard Save's last request, kicks chkChanged (the batch end);
        - the three cascades flag bumped enabled Custom channels; add.json and the Edit window's route kick
          the import sync (merged: set_kick) for bumped imported channels;
        - the Edit window (/channels/edit.json, B2-d): a disable alone sets no flag; a re-enable whose other
          changes are metadata-only sets metadata_changed;
        - Builder: a metadata-only change on a channel without programmes is cleared, saved and built as a
          normal update from the channel's stored playlist position. It was escalated to changed=True, a
          rebuild from episode 1 (the user's decision of 2026-12-04: a channel switched back on continues).

The REAL routes run through MyHandler.do_POST without a socket on a REAL channels.json (imports.69's
dashboard_env); the Builder tests run the REAL Builder.buildChannels (and, for the build failures in
test_imports75_service_logs / _quiet_failures, the REAL buildVideo, buildFileList and buildList) over
stand-ins for the guide files. Each test named "fails on imports.74" fails against fc16f9e9's code for the
reason given; the others pin behaviour that holds on both. Those named "fails before the fix stage" fail against this release's code as
first built, before the fixes of the 2026-12-05 review of it (the confirmed Builder copy race: Builder's save is a compare-and-set, Channels._mergeRecords' as_read).
"""
import contextlib
import copy
import os
import time
import types
import xml.etree.ElementTree as ET

import pytest
import xbmc

import loopguard_helpers
from kick_helpers import KICK_PROP
from kodi_faithful import ADDON_LIB, lib_strings
from test_imports69_dashboard_save import _imp, _rec, dashboard_env  # noqa: F401 -- imports.69's shared fixture, used by name

ADDON    = os.path.dirname(os.path.dirname(ADDON_LIB))
CUSTOM_A = 'a' * 32 + '@PseudoTV_Live'
CUSTOM_B = 'b' * 32 + '@PseudoTV_Live'
CUSTOM_C = 'c' * 32 + '@PseudoTV_Live'
CHAN_IMP = 'TVE@one'
ROW      = '/imports/channel/edit.json'
EDIT     = '/channels/edit.json'
ADD      = '/channels/add.json'
REFRESH  = '/imports/refresh.json'


def _custom(cid, number, **over):
    return _rec(cid, number, type='Custom', **over)


def _by_id(env):
    return {c['id']: c for c in env.disk()['channels']}


def _flags(record):
    """The two Builder flags of a record as stored (a missing key reads as not set)."""
    return bool(record.get('changed')), bool(record.get('metadata_changed'))


def _row(env, cid, fields, defer=True):
    handler = env.post(ROW, {'uuid': 'x', 'channel_id': cid, 'fields': fields, 'defer_kick': defer})
    assert handler.errors == [] and handler.statuses == [200], (handler.errors, handler.logs)
    return handler


@pytest.fixture
def rows(request, monkeypatch):
    """dashboard_env (imported above, so pytest finds it; reached by name here so no argument shadows the
    import) plus a recorder in place of renderCleanedFiles (the Edit window's disable rewrites the playlist and
    the guide through it; those files are not this test's)."""
    import cleanup_helpers
    env = request.getfixturevalue('dashboard_env')
    env.cleaned = []
    monkeypatch.setattr(cleanup_helpers, 'renderCleanedFiles', lambda *a, **k: env.cleaned.append(True) or (True, True))
    return env


# ================================================================ R: the recordings entries

def _menu_items():
    root = ET.parse(os.path.join(ADDON, 'addon.xml')).getroot()  # noqa: S314 -- the add-on's own file
    main = root.find("./extension[@point='kodi.context.item']/menu[@id='kodi.core.main']")
    return [(i.get('library'), i.get('args'), i.findtext('label')) for i in main.findall('./menu/item')]


def test_the_recordings_entries_left_the_menu():
    """Fails on imports.74: 9 entries, "Add to Recordings" and "Remove Recording" among them."""
    assert _menu_items() == [
        ('resources/lib/default.py', '?mode=playlist', '30076'),
        ('resources/lib/context_info.py', 'info', '30075'),
        ('resources/lib/context_info.py', 'match', '30091'),
        ('resources/lib/context_info.py', 'browse', '30087'),
        ('resources/lib/context_create.py', 'add', '30114'),
        ('resources/lib/context_create.py', 'open_manager', '32261'),
        ('resources/lib/context_create.py', 'open_manager', '30107')]
    assert not [item for item in _menu_items() if item[0] == 'resources/lib/context_record.py']


def test_the_recordings_code_stays():
    """Behaviour pin (passes on imports.74 too): the code and the strings stay, unused, so the entries could
    come back."""
    import context_record
    assert callable(context_record.Record.add) and callable(context_record.Record.remove)
    strings = lib_strings()
    assert strings[30115] and strings[30117]


# ================================================================ B2: the dashboard rows (the import route)

@pytest.mark.parametrize('field, value', [('number', 9), ('name', 'Renamed'), ('logo', 'special://logos/new.png')])
def test_a_row_edit_of_a_custom_channel_is_flagged(rows, field, value):
    """THE BUG (B2). Fails on imports.74: saved without a flag, so the TV kept the old number / name / logo
    until the next library walk or Kodi restart."""
    rows.write(channels=[_custom(CUSTOM_A, 5)])
    _row(rows, CUSTOM_A, {field: value})
    stored = _by_id(rows)[CUSTOM_A]
    assert stored[field] == value and field in stored['operator_overrides']
    assert _flags(stored) == (False, True)
    assert rows.props.timers == [] and rows.props.writes == []          # defer_kick: the Save's last request kicks


def test_a_row_reenable_continues_the_channel(rows):
    """THE DECISION (B2). Fails on imports.74: the tick box saved `enabled` and nothing else: the channel
    stayed off the TV. Now it is flagged for the Builder's fast path (metadata_changed), never for a rebuild,
    so it continues its episodes."""
    rows.write(channels=[_custom(CUSTOM_A, 5, enabled=False)])
    _row(rows, CUSTOM_A, {'enabled': True})
    stored = _by_id(rows)[CUSTOM_A]
    assert stored['enabled'] is True and _flags(stored) == (False, True)


def test_a_row_edit_not_deferred_kicks_both(rows):
    """Fails on imports.74: only the import sync was kicked (the raw write stays, as pinned by imports.69)."""
    rows.write(channels=[_custom(CUSTOM_A, 5)])
    _row(rows, CUSTOM_A, {'name': 'Renamed'}, defer=False)
    assert rows.props.writes == [(KICK_PROP, 'all')] and rows.props.timers == ['chkChanged']


@pytest.mark.parametrize('enabled, fields', [
    (True, {'enabled': False}),                                                  # a disable
    (False, {'name': 'Renamed'}),                                                # a channel that stays off
    (True, {'show_pictures': 'off'}),                                            # not a guide field of a Custom channel
    (True, {'number': 5}),                                                       # the same value
], ids=['disable', 'stays-off', 'pictures', 'same-number'])
def test_row_edits_that_need_no_build_set_no_flag(rows, enabled, fields):
    """Behaviour pin (passes on imports.74 too): no flag, and no Builder kick even without defer_kick."""
    rows.write(channels=[_custom(CUSTOM_A, 5, enabled=enabled)])
    _row(rows, CUSTOM_A, fields, defer=False)
    assert _flags(_by_id(rows)[CUSTOM_A]) == (False, False)
    assert rows.props.timers == [] and rows.props.writes == [(KICK_PROP, 'all')]


def test_an_imported_row_is_left_to_the_sync(rows):
    """Behaviour pin (as test_imports66's endpoint tests): an imported channel's row edit sets no Builder flag
    and kicks the import sync only."""
    rows.write(channels=[_imp('TVE', 'one', 10)], imports=[{'id': 'one', 'name': 'One', 'enabled': True}])
    _row(rows, CHAN_IMP, {'number': 12}, defer=False)
    stored = _by_id(rows)[CHAN_IMP]
    assert stored['number'] == 12 and _flags(stored) == (False, False)
    assert rows.props.writes == [(KICK_PROP, 'all')] and rows.props.timers == []


def test_the_row_cascade_flags_the_bumped_custom_channels(rows):
    """Fails on imports.74: a renumber pushed its neighbours up one number on the dashboard, but they kept the
    old numbers on the TV (two channels could show the same number). An enabled Custom neighbour is flagged;
    a disabled one and an imported one are not (the sync renders the imported one)."""
    rows.write(channels=[_custom(CUSTOM_A, 5), _custom(CUSTOM_B, 6), _custom(CUSTOM_C, 7, enabled=False),
                         _imp('TVE', 'one', 8)],
               imports=[{'id': 'one', 'name': 'One', 'enabled': True}])
    handler = _row(rows, CUSTOM_A, {'number': 6}, defer=False)
    stored = _by_id(rows)
    assert [stored[c]['number'] for c in (CUSTOM_A, CUSTOM_B, CUSTOM_C, CHAN_IMP)] == [6, 7, 8, 9]
    assert [_flags(stored[c]) for c in (CUSTOM_A, CUSTOM_B, CUSTOM_C, CHAN_IMP)] == [
        (False, True), (False, True), (False, False), (False, False)]
    assert rows.reply(handler) == {'ok': True, 'cascaded': 3}
    assert rows.props.timers == ['chkChanged'] and rows.props.writes == [(KICK_PROP, 'all')]


def test_an_imported_row_that_bumps_a_custom_channel_kicks_the_builder(rows):
    """An imported channel renumbered onto an enabled Custom channel's number (not deferred): the bumped Custom
    channel is flagged and the Builder kicked (the 2026-12-05 review of the tests: the import route's cascade
    count was untested). The dashboard defers and ends with /imports/refresh.json; other callers don't."""
    rows.write(channels=[_imp('TVE', 'one', 5), _custom(CUSTOM_A, 6)],
               imports=[{'id': 'one', 'name': 'One', 'enabled': True}])
    _row(rows, CHAN_IMP, {'number': 6}, defer=False)
    stored = _by_id(rows)
    assert stored[CUSTOM_A]['number'] == 7 and _flags(stored[CUSTOM_A]) == (False, True)
    assert rows.props.timers == ['chkChanged'] and rows.props.writes == [(KICK_PROP, 'all')]


def test_refresh_ends_the_batch_with_a_builder_kick(rows):
    """Fails on imports.74: the Save's last request kicked the import sync only, so the rows it had flagged
    waited for the next library walk."""
    handler = rows.post(REFRESH, {'uuid': 'x', 'target': 'all'})
    assert handler.statuses == [200] and rows.reply(handler) == {'ok': True}
    assert rows.props.timers == ['chkChanged'] and rows.props.writes == [(KICK_PROP, 'all')]


def test_a_dashboard_save_reaches_the_builder(rows):
    """The Save as manager.html's globalSave sends it (every row edit deferred, then /imports/refresh.json):
    the flagged channels are on disk before the one Builder kick. Fails on imports.74 (no flag, no kick)."""
    rows.write(channels=[_custom(CUSTOM_A, 5, enabled=False), _custom(CUSTOM_B, 6), _imp('TVE', 'one', 7)],
               imports=[{'id': 'one', 'name': 'One', 'enabled': True}])
    _row(rows, CUSTOM_A, {'enabled': True})                                      # PENDING_TOGGLES
    _row(rows, CUSTOM_B, {'number': 8})                                          # PENDING_NUMBERS
    _row(rows, CHAN_IMP, {'name': 'TVE 1'})                                      # PENDING_IMP_EDITS
    assert rows.props.timers == [] and rows.props.writes == []
    rows.post(REFRESH, {'uuid': 'x', 'target': 'all'})
    stored = _by_id(rows)
    assert [_flags(stored[c]) for c in (CUSTOM_A, CUSTOM_B, CHAN_IMP)] == [(False, True), (False, True), (False, False)]
    assert rows.props.timers == ['chkChanged'] and rows.props.writes == [(KICK_PROP, 'all')]


# ================================================================ B2-d: the Edit window (/channels/edit.json)

def _edit(env, cid, fields, defer=True):
    handler = env.post(EDIT, {'uuid': 'x', 'channel_id': cid, 'fields': fields, 'defer_kick': defer})
    assert handler.errors == [] and handler.statuses == [200], (handler.errors, handler.logs)
    return handler


def test_an_edit_window_disable_sets_no_flag(rows):
    """Fails on imports.74: the disable set changed=True, which stayed set while the channel was off, so
    switching it back on restarted it at episode 1. The channel still leaves the TV at once."""
    rows.write(channels=[_custom(CUSTOM_A, 5)])
    _edit(rows, CUSTOM_A, {'enabled': False})
    stored = _by_id(rows)[CUSTOM_A]
    assert stored['enabled'] is False and _flags(stored) == (False, False)
    assert rows.cleaned == [True]


@pytest.mark.parametrize('fields', [
    {'enabled': True},
    {'enabled': True, 'name': 'Renamed', 'number': 9},
    {'name': 'Chan 5', 'number': 5, 'enabled': True, 'group': [], 'logo': '', 'path': ['/x'],   # the cf-modal's
     'catchup': '', 'radio': False, 'favorite': False},                                          # nine fields
], ids=['alone', 'with-metadata', 'cf-modal'])
def test_an_edit_window_reenable_continues_the_channel(rows, fields):
    """THE DECISION (B2-d). Fails on imports.74: `enabled` was outside the metadata-only fields, so a
    re-enable set changed=True: a rebuild from episode 1."""
    rows.write(channels=[_custom(CUSTOM_A, 5, enabled=False, logo='', catchup='', radio=False, favorite=False)])
    _edit(rows, CUSTOM_A, fields)
    stored = _by_id(rows)[CUSTOM_A]
    assert stored['enabled'] is True and _flags(stored) == (False, True)
    assert rows.cleaned == []


def test_an_edit_window_reenable_with_a_new_path_still_rebuilds(rows):
    """Behaviour pin (passes on imports.74 too): a path edit restarts the channel's playlist, re-enabled or not."""
    rows.write(channels=[_custom(CUSTOM_A, 5, enabled=False)])
    _edit(rows, CUSTOM_A, {'enabled': True, 'path': ['/y']})
    assert _flags(_by_id(rows)[CUSTOM_A]) == (True, False)


def test_a_record_without_the_enabled_key_is_not_a_reenable(rows):
    """A record without `enabled` reads as on everywhere; ticking it on changes nothing, so no flag. Fails on
    imports.74 (None != True counted as a change: changed=True)."""
    record = _custom(CUSTOM_A, 5)
    del record['enabled']
    rows.write(channels=[record])
    _edit(rows, CUSTOM_A, {'enabled': True})
    assert _flags(_by_id(rows)[CUSTOM_A]) == (False, False)


def test_the_edit_window_cascade_flags_and_kicks(rows):
    """Fails on imports.74: the bumped neighbours got no flag and the import sync no kick. The imported
    channel's kick is merged and not held by defer_kick (a Save without import-row edits sends no
    /imports/refresh.json)."""
    rows.write(channels=[_custom(CUSTOM_A, 5), _custom(CUSTOM_B, 6), _custom(CUSTOM_C, 7, enabled=False),
                         _imp('TVE', 'one', 8)],
               imports=[{'id': 'one', 'name': 'One', 'enabled': True}])
    handler = _edit(rows, CUSTOM_A, {'number': 6})
    stored = _by_id(rows)
    assert [stored[c]['number'] for c in (CUSTOM_A, CUSTOM_B, CUSTOM_C, CHAN_IMP)] == [6, 7, 8, 9]
    assert [_flags(stored[c]) for c in (CUSTOM_A, CUSTOM_B, CUSTOM_C, CHAN_IMP)] == [
        (False, True), (False, True), (False, False), (False, False)]
    assert rows.reply(handler) == {'ok': True, 'cascaded': 3}
    assert rows.props.writes == [(KICK_PROP, 'all')] and rows.props.timers == []


def test_an_edit_window_renumber_without_an_imported_neighbour_kicks_no_sync(rows):
    """Behaviour pin (passes on imports.74 too): no imported channel moved, no import sync."""
    rows.write(channels=[_custom(CUSTOM_A, 5), _custom(CUSTOM_B, 6)])
    _edit(rows, CUSTOM_A, {'number': 7}, defer=False)
    assert rows.props.writes == [] and rows.props.timers == ['chkChanged']


# ================================================================ B2: /channels/add.json's bump

def _add(env, number, defer=True):
    handler = env.post(ADD, {'uuid': 'x', 'name': 'New', 'number': number, 'path': '/new', 'defer_kick': defer})
    assert handler.errors == [] and handler.statuses == [200], (handler.errors, handler.logs)
    return handler


def test_an_add_flags_the_custom_channel_it_bumps(rows):
    """Fails on imports.74: the channel pushed up one number kept its old number on the TV, beside the new
    channel."""
    rows.write(channels=[_custom(CUSTOM_A, 5), _custom(CUSTOM_B, 6, enabled=False)])
    _add(rows, 5)
    stored = _by_id(rows)
    new = [c for c in stored.values() if c['name'] == 'New'][0]
    assert new['number'] == 5 and _flags(new) == (True, False)
    assert stored[CUSTOM_A]['number'] == 7 and _flags(stored[CUSTOM_A]) == (False, True)
    assert rows.props.writes == [] and rows.props.timers == []


def test_an_add_that_bumps_an_imported_channel_kicks_the_sync(rows):
    """Fails on imports.74: the imported channel's new number waited for the next sync."""
    rows.write(channels=[_imp('TVE', 'one', 5)], imports=[{'id': 'one', 'name': 'One', 'enabled': True}])
    _add(rows, 5)
    assert _by_id(rows)[CHAN_IMP]['number'] == 6 and _flags(_by_id(rows)[CHAN_IMP]) == (False, False)
    assert rows.props.writes == [(KICK_PROP, 'all')] and rows.props.timers == []


# ================================================================ B2: the Builder fall-through (builder.py)

class _Props(object):
    """builder.PROPERTIES for one build: no other build runs; the two flags' context managers; the timers."""

    def __init__(self):
        self.timers = []

    def isRunning(self, key):
        return False

    @contextlib.contextmanager
    def legacy(self):
        yield True

    @contextlib.contextmanager
    def chkRunning(self, key):
        yield True

    def setPropTimer(self, key):
        self.timers.append(key)


class _Dialog(object):
    @contextlib.contextmanager
    def _progressDialog(self, *args, **kwargs):
        yield None

    def _updateProgress(self, *args, **kwargs):
        return None


class _Settings(object):
    """builder.SETTINGS: Enable_Changed on (the box); every playlist file reads as unchanged."""

    def __init__(self):
        self.crc = []

    def getSettingBool(self, key):
        return key == 'Enable_Changed'

    def getSettingInt(self, key):
        return 25

    def getFileCRC(self, path):
        self.crc.append(path)
        return False


class Guide(object):
    """The guide copy a build loads (XMLTVS): the channel has programmes or none; upserts, programmes and
    saves recorded. loadStopTimes answers the fallback for a channel without programmes, as the real one."""
    loadFailed = False

    def __init__(self, programmes=False):
        self.programmes, self.calls, self.fallbacks = programmes, [], []

    def hasProgrammes(self, citems):
        return [(c['id'], self.programmes) for c in citems]

    def loadStopTimes(self, citems, fallback_epoch=None):
        self.fallbacks.append(fallback_epoch)
        return [(c['id'], fallback_epoch) for c in citems]

    def addChannel(self, sitem):
        self.calls.append(('channel', sitem['id'], sitem['number'], sitem['name']))
        return True

    def getProgramItem(self, citem, item):
        return dict(item, channel=citem['id'])

    def addProgram(self, cid, pitem):
        self.calls.append(('programme', cid, pitem['start']))
        return True

    def _save(self):
        self.calls.append(('save',))
        return True


class Playlist(object):
    """The playlist copy a build loads (M3U): station upserts and saves recorded."""
    loadFailed = False

    def __init__(self):
        self.calls = []

    def getStationItem(self, citem):
        return {'id': citem['id'], 'number': citem['number'], 'name': citem['name']}

    def addStation(self, sitem):
        self.calls.append(('station', sitem['id'], sitem['number'], sitem['name']))
        return True

    def _save(self):
        self.calls.append(('save',))
        return True


class _ChannelStore(object):
    """Builder.channels: each record handed to addChannel (a copy) and each save's modified_ids."""

    def __init__(self):
        self.added, self.saved, self.as_read = [], [], []

    def addChannel(self, citem):
        self.added.append(copy.deepcopy(citem))
        return True

    def setChannels(self, channels=None, modified_ids=None, as_read=None):
        self.saved.append(set(modified_ids or ()))
        self.as_read.append(copy.deepcopy(as_read))
        return True


class BuildSelf(object):
    """Just enough of a Builder for one REAL buildChannels pass (test_imports74_activity_waits' shape, carried on
    through the per-channel loop). make_builder binds the real log, notice, buildList, buildFileList,
    noticeFailure and _failureReason (and buildVideo when no `video` stand-in is given); the rest record.
    `rpc`: Builder.jsonRPC (a real JSONRPC); else `requests`, the answers of jsonRPC.requestList in turn.

    imports.76 (a deliberate edit): the stand-in JSONRPC (no `rpc`) also has autoPagination, as the real one: a
    read answers no stored position, as JSONRPC.autoPagination does for a channel without one, and a write is
    recorded in `positions`. Builder.buildList now reads the channel's stored playlist position before a walk's
    first page, to put it back when the page goes unused (an interrupt); it read it only after an interrupt, on
    a path that never ran."""
    pRequestFailed = False

    def __init__(self, video=None, requests=None, rpc=None):
        self.service = types.SimpleNamespace(_interrupt=lambda: False, _suspend=lambda wait=1.0: False,
                                             _que=lambda *a, **k: None, tasks=types.SimpleNamespace(chkChannels=None))
        self.monitor = types.SimpleNamespace(abortRequested=lambda: False)
        self.channels, self.requests, self.asked, self.positions = _ChannelStore(), list(requests or []), [], []
        self.jsonRPC = rpc if rpc is not None else types.SimpleNamespace(requestList=self._request,
                                                                          autoPagination=self._position)
        self.resets, self.snapshots, self.restored, self.rebuilt, self.scheduled = [], [], [], [], []
        self.pDialog, self.pCount, self.pMSG, self.pName, self.pHeader, self.pErrors = None, 0, '', '', '', []
        self.loopback, self.filter, self.sort, self.query = None, {}, {}, {}
        self.limits = {"end": -1, "start": 0, "total": 0}
        self.limit, self.recursiveLimit, self.padFilelist, self.incExtras = 25, 1, False, False
        self.enableEven, self.enableBCTs, self.interleaveSet, self.interleaveRepeat = False, False, 0, False

    def _request(self, citem, path, media, page, sort, filter, limits, query):
        self.asked.append(path)
        return self.requests.pop(0)

    def _position(self, id, path, query=None, limits=None):
        """JSONRPC.autoPagination: a read (no limits) answers no stored position; a write is recorded."""
        if not limits: return {"end": 0, "start": 0, "total": 0}
        self.positions.append((id, path, dict(limits)))
        return limits

    def _waitForImportsSync(self):
        return True

    def getVerifiedChannels(self, channels):
        return list(channels)

    def runActions(self, action, citem, parameter=None, inherited=None):
        return parameter

    def resetPagination(self, citem):
        self.resets.append(citem['id'])
        return True

    def _snapshotChannel(self, citem):
        self.snapshots.append(citem['id'])

    def _restoreChannel(self, citem):
        self.restored.append(citem['id'])

    def _discardSnapshot(self, citem):
        pass

    def _rebuildStart(self, citem):
        self.rebuilt.append(citem['id'])
        return int(time.time())

    def addScheduling(self, citem, fileList, now, start):
        self.scheduled.append(start)
        return [dict(item, start=start + 1800 * n, stop=start + 1800 * (n + 1)) for n, item in enumerate(fileList)]

    def buildMusic(self, citem):
        return False


REAL_BUILDER_METHODS = ('log', 'notice', 'buildList', 'buildFileList', 'noticeFailure', '_failureReason')


def make_builder(builder_mod, video=None, requests=None, rpc=None):
    """A BuildSelf named Builder (its log and notice lines carry the real prefix) with the real methods the
    library has (imports.74's code has no noticeFailure: the rig runs it as it is)."""
    real = {name: getattr(builder_mod.Builder, name) for name in REAL_BUILDER_METHODS if hasattr(builder_mod.Builder, name)}
    if video is None: real['buildVideo'] = builder_mod.Builder.buildVideo
    me = type('Builder', (BuildSelf,), real)(video=video, requests=requests, rpc=rpc)
    if video is not None: me.buildVideo = video
    me.xsp = builder_mod.Builder.xsp
    return me


@pytest.fixture
def build(monkeypatch):
    """run(channels, guide=, playlist=, video=, requests=, rpc=, preview=, store=, interrupt=, abort=): one real
    Builder.buildChannels pass with the fakes above; returns its rig (me, guide, playlist, props, settings, lines,
    notices, result). `store`: Builder.channels (a real Channels copy) in place of the recorder; `interrupt`: the
    service's _interrupt; `abort`: the monitor's abortRequested. The build's own log lines go to `lines`
    ((message, level)) and its always-written ones to `notices`; the once-per-session memory of the failure lines
    starts empty for each test.

    imports.76 (a deliberate edit): the M3U and XMLTVS stand-ins accept the guide copy's new `load` keyword and
    record each copy made (`loads`: ('M3U', writable) and ('XMLTVS', writable, load)), and a preview no longer gets
    the guide copies put on the Builder by the rig: Builder.buildChannels makes a preview's own copies (a read-only
    playlist and an empty read-only guide, load=False), since the class-level copies it used are gone."""
    import builder as builder_mod
    props, settings, lines, notices = _Props(), _Settings(), [], []
    monkeypatch.setattr(builder_mod, 'PROPERTIES', props)
    monkeypatch.setattr(builder_mod, 'SETTINGS', settings)
    monkeypatch.setattr(builder_mod, 'DIALOG', _Dialog())
    monkeypatch.setattr(builder_mod, 'Channels', lambda writable=False: types.SimpleNamespace(getImports=lambda: []))
    monkeypatch.setattr(builder_mod, 'log', lambda msg, level=xbmc.LOGDEBUG: lines.append((msg, level)))
    monkeypatch.setattr(builder_mod, 'notice', notices.append)
    monkeypatch.setattr(builder_mod, '_BUILD_FAILURES', loopguard_helpers.Failures(), raising=False)

    def run(channels, guide=None, playlist=None, video=None, requests=None, rpc=None, preview=False, store=None,
            interrupt=None, abort=None):
        guide = Guide() if guide is None else guide
        playlist = Playlist() if playlist is None else playlist
        loads = []
        monkeypatch.setattr(builder_mod, 'M3U', lambda writable=False: loads.append(('M3U', writable)) or playlist)
        monkeypatch.setattr(builder_mod, 'XMLTVS',
                            lambda writable=False, m3u=None, load=True: loads.append(('XMLTVS', writable, load)) or guide)
        me = make_builder(builder_mod, video=video, requests=requests, rpc=rpc)
        if store is not None: me.channels = store                  # a real Channels copy (Builder.channels)
        if interrupt is not None: me.service._interrupt = interrupt
        if abort is not None: me.monitor = types.SimpleNamespace(abortRequested=abort)
        result = builder_mod.Builder.buildChannels(me, channels, preview=preview, silent=False)
        return types.SimpleNamespace(result=result, me=me, guide=guide, playlist=playlist, props=props,
                                     settings=settings, lines=lines, notices=notices, module=builder_mod, loads=loads)
    return run


def channel(cid=CUSTOM_A, number=5, name='Uno', path=('special://profile/playlists/video/uno.xsp',), **over):
    record = {'id': cid, 'number': number, 'name': name, 'path': list(path), 'group': [], 'enabled': True,
              'type': 'Custom'}
    record.update(over)
    return record


def _shows(citem):
    return [{'file': 'show-%d.mkv' % n, 'label': 'Show %d' % n} for n in range(2)]


def test_a_metadata_change_without_programmes_continues_the_playlist(build):
    """THE DECISION (B2-a). A channel switched back on (or renamed while its guide was empty) has no
    programmes, so the fast path can't re-render it. Fails on imports.74: it was escalated to changed=True,
    its playlist position reset (resetPagination) and the channel rebuilt from episode 1. Now the flag is
    cleared and saved, and the channel is extended from its stored position from the hour's start (the
    loadStopTimes fallback), with its new number and name upserted."""
    run = build([channel(number=7, name='Renamed', metadata_changed=True)], video=_shows)
    assert run.me.resets == [] and run.me.snapshots == [] and run.me.rebuilt == []
    assert len(run.guide.fallbacks) == 1 and run.me.scheduled == run.guide.fallbacks
    start = run.guide.fallbacks[0]
    assert [c for c in run.guide.calls if c[0] == 'programme'] == [('programme', CUSTOM_A, start),
                                                                  ('programme', CUSTOM_A, start + 1800)]
    assert ('station', CUSTOM_A, 7, 'Renamed') in run.playlist.calls
    assert ('channel', CUSTOM_A, 7, 'Renamed') in run.guide.calls
    saved = [c for c in run.me.channels.added if c['id'] == CUSTOM_A]
    assert saved and saved[0]['metadata_changed'] is False and not saved[0].get('changed')
    assert run.me.channels.saved == [{CUSTOM_A}]
    assert run.props.timers == ['chkPVRRefresh'] and run.notices == []


def test_a_metadata_change_with_programmes_takes_the_fast_path(build):
    """Behaviour pin (imports.30; passes on imports.74 too): with programmes, the station and the channel
    element are upserted, nothing is built and the flag is cleared and saved."""
    asked = []
    run = build([channel(number=7, metadata_changed=True)], guide=Guide(programmes=True), video=asked.append)
    assert asked == [] and run.me.resets == [] and run.me.scheduled == []
    assert ('station', CUSTOM_A, 7, 'Uno') in run.playlist.calls and ('channel', CUSTOM_A, 7, 'Uno') in run.guide.calls
    assert [c['metadata_changed'] for c in run.me.channels.added] == [False] and run.me.channels.saved == [{CUSTOM_A}]


def test_a_path_edit_still_restarts_the_playlist(build):
    """Behaviour pin (passes on imports.74 too): changed=True (a path or rules edit) resets the playlist
    position and rebuilds."""
    run = build([channel(changed=True)], video=_shows)
    assert run.me.resets == [CUSTOM_A] and run.me.snapshots == [CUSTOM_A] and run.me.rebuilt == [CUSTOM_A]
    assert [c['changed'] for c in run.me.channels.added] == [False]


# ================================================================ B2: an edit made while the builds wait (the race)
# The 2026-12-05 review of imports.75 (confirmed): a dashboard Save made while the builds an earlier Save queued
# still waited was undone by them. chkChanged reads channels.json once and queues one build per flagged channel,
# each holding its record as read then; the service queue runs one job at a time, and every re-read waits behind
# the builds. Each build saved its record whole (the background merge let it win), so the newer edit went back
# to the older one, its flag was cleared (it never reached the TV), a disable came back on and a delete was
# undone, with no line. The Builder's save is now a compare-and-set (Channels._mergeRecords, as_read).

def _queued(env, cid):
    """The record of channel `cid` as chkChanged reads and queues it (a copy, read from the file now)."""
    return copy.deepcopy(_by_id(env)[cid])


def test_a_build_keeps_a_rename_made_while_it_waited(rows, build):
    """THE RACE. Fails before the fix stage: the waiting build saved its older record whole: the second Save's name went
    back to the first one and its flag was cleared, so the TV kept the older name. Now channels.json keeps the
    newer edit and its flag; the next chkChanged pass builds it."""
    rows.write(channels=[_custom(CUSTOM_A, 5, name='Uno')])
    _row(rows, CUSTOM_A, {'name': 'Uno 1'})                                     # Save 1
    queued = _queued(rows, CUSTOM_A)                                            # chkChanged queues its build
    _row(rows, CUSTOM_A, {'name': 'Uno 2'})                                     # Save 2, while the build waits
    run = build([queued], guide=Guide(programmes=True), store=rows.open())
    assert ('station', CUSTOM_A, 5, 'Uno 1') in run.playlist.calls             # it built what it held
    stored = _by_id(rows)[CUSTOM_A]
    assert stored['name'] == 'Uno 2' and _flags(stored) == (False, True)       # the newer edit stays, flagged
    run = build([_queued(rows, CUSTOM_A)], guide=Guide(programmes=True), store=rows.open())  # the next pass
    assert ('station', CUSTOM_A, 5, 'Uno 2') in run.playlist.calls
    stored = _by_id(rows)[CUSTOM_A]
    assert stored['name'] == 'Uno 2' and _flags(stored) == (False, False)


def test_a_build_keeps_a_disable_made_while_it_waited(rows, build):
    """Fails before the fix stage: the waiting build saved its record, switched on, over the disable: the channel came back
    on. Now it stays off (the disable sets no flag; the build's own flag is left as it was)."""
    rows.write(channels=[_custom(CUSTOM_A, 5, name='Uno')])
    _row(rows, CUSTOM_A, {'name': 'Uno 1'})
    queued = _queued(rows, CUSTOM_A)
    _row(rows, CUSTOM_A, {'enabled': False})
    build([queued], guide=Guide(programmes=True), store=rows.open())
    stored = _by_id(rows)[CUSTOM_A]
    assert stored['enabled'] is False and stored['name'] == 'Uno 1'


def test_a_build_does_not_bring_back_a_channel_deleted_while_it_waited(rows, build):
    """Fails before the fix stage: the background merge re-created a record its writer touched, so the waiting build brought
    the deleted channel back. Now it stays deleted, and the other channels are kept as they are on disk."""
    rows.write(channels=[_custom(CUSTOM_A, 5, name='Uno'), _custom(CUSTOM_B, 6)])
    _row(rows, CUSTOM_A, {'name': 'Uno 1'})
    queued = _queued(rows, CUSTOM_A)
    handler = rows.post('/channels/delete.json', {'uuid': 'x', 'channel_id': CUSTOM_A})
    assert handler.statuses == [200], (handler.errors, handler.logs)
    build([queued], guide=Guide(programmes=True), store=rows.open())
    assert sorted(_by_id(rows)) == [CUSTOM_B]


def test_a_rebuild_asked_while_a_build_ran_stays(rows, build):
    """The dashboard's Rebuild (changed=True, nothing else) asked while a channel's re-render waits. Fails before
    the fix stage: the build's record, without the flag, won whole and the rebuild was lost. Now the build clears only
    the flag it handled (metadata_changed) and the rebuild stays for the next pass."""
    rows.write(channels=[_custom(CUSTOM_A, 5, name='Uno')])
    _row(rows, CUSTOM_A, {'name': 'Uno 1'})
    queued = _queued(rows, CUSTOM_A)
    handler = rows.post('/channels/rebuild.json', {'uuid': 'x', 'channel_id': CUSTOM_A})
    assert handler.statuses == [200], (handler.errors, handler.logs)
    build([queued], guide=Guide(programmes=True), store=rows.open())
    stored = _by_id(rows)[CUSTOM_A]
    assert stored['name'] == 'Uno 1' and _flags(stored) == (True, False)


def test_a_build_with_nothing_changed_meanwhile_saves_as_before(rows, build):
    """No edit while the build waited, so its save is the one it always was: the flag it handled is cleared (holds before
    the fix stage too; on imports.74 the row route set no flag to clear)."""
    rows.write(channels=[_custom(CUSTOM_A, 5, name='Uno')])
    _row(rows, CUSTOM_A, {'name': 'Uno 1'})
    run = build([_queued(rows, CUSTOM_A)], guide=Guide(programmes=True), store=rows.open())
    assert ('station', CUSTOM_A, 5, 'Uno 1') in run.playlist.calls
    stored = _by_id(rows)[CUSTOM_A]
    assert _flags(stored) == (False, False) and stored['name'] == 'Uno 1'


def test_the_compare_and_set_rules():
    """Channels._mergeRecords with as_read, record by record: unchanged on disk since it was read -> the writer's
    record (its cleared flag, a logo it derived), except a flag it left as read, which takes the disk's value;
    edited on disk (flags aside) -> the disk's record, flags included; deleted on disk -> not written back; an
    untouched record -> the disk's, as before."""
    from channels import Channels
    read = _custom(CUSTOM_A, 5, name='Uno', metadata_changed=True)
    mine = dict(read, metadata_changed=False, logo='special://logos/derived.png')    # as the build leaves it
    other = _custom(CUSTOM_B, 6)
    merge = lambda disk: Channels._mergeRecords(disk, [mine, other], {CUSTOM_A}, as_read={CUSTOM_A: read})  # noqa: E731
    assert merge([read, other]) == [mine, other]
    assert merge([dict(read, changed=True), other]) == [dict(mine, changed=True), other]        # a rebuild asked
    assert merge([dict(read, name='Uno 2'), other]) == [dict(read, name='Uno 2'), other]          # edited meanwhile
    assert merge([dict(read, enabled=False, metadata_changed=False), other]) == [
        dict(read, enabled=False, metadata_changed=False), other]                                # switched off
    assert merge([other]) == [other]                                                              # deleted meanwhile
    newer_other = dict(other, name='Six')
    assert merge([read, newer_other]) == [mine, newer_other]                                      # untouched


def test_the_compare_and_set_leaves_other_writers_alone():
    """A touched record without an as_read entry (the import sync's save, the stale-flag clears) is written as
    before; the user role (no modified_ids) ignores as_read; with no channels.json the writer's whole list is
    kept."""
    from channels import Channels
    read = _custom(CUSTOM_A, 5, name='Uno', metadata_changed=True)
    mine = dict(read, metadata_changed=False)
    newer = dict(read, name='Uno 2')
    assert Channels._mergeRecords([newer], [mine], {CUSTOM_A}) == [mine]
    assert Channels._mergeRecords([newer], [mine], None, as_read={CUSTOM_A: read}) == [mine]
    assert Channels._mergeRecords(None, [mine], {CUSTOM_A}, as_read={CUSTOM_A: read}) == [mine]


def test_the_build_save_passes_each_record_as_it_was_queued(build):
    """The Builder hands its save the records as the queue gave them, before the build changed them (its cleared
    flag, a logo _verify derives): the compare-and-set's "as read"."""
    queued = channel(number=7, name='Renamed', metadata_changed=True)
    run = build([copy.deepcopy(queued)], guide=Guide(programmes=True))
    assert run.me.channels.saved == [{CUSTOM_A}] and run.me.channels.as_read == [{CUSTOM_A: queued}]
    assert [c['metadata_changed'] for c in run.me.channels.added] == [False]


# The end to end run: both Saves through the real routes, the real re-read chain of tasks.py (chkQueTimer,
# _chkEpochTimer, _chkPropTimer, chkChanged, getChannels, compiled from the file), the real queue (CustomQueue._push,
# and the body of _start's priority branch: heappop, then the real _exe) and the main loop's pass (Service._que,
# Service._tasks, compiled from services.py); each job the real Builder.buildChannels writing through a real
# Channels copy (Builder's session copy). Stand-ins only for the guide files (Guide, Playlist above) and for the
# timers' window properties (chkQueTimer is always due: the most chances the re-read chain can get). The
# 2026-12-05 skeptic's probe, which reproduced the race before the fix stage.
CUSTOM_D = 'd' * 32 + '@PseudoTV_Live'


class _TaskProps(object):
    """tasks.PROPERTIES: the prop timers are the ones the dashboard routes set (env.props.timers); every epoch timer
    but chkQueTimer is far off and chkQueTimer always due; no build runs outside the queue."""

    def __init__(self, server_props):
        self.server_props, self.ext = server_props, {}

    def getPropTimer(self, key):
        return key in self.server_props.timers

    def clrPropTimer(self, key):
        self.server_props.timers[:] = [k for k in self.server_props.timers if k != key]

    def isRunning(self, key):
        return False

    def getEXTProperty(self, key, default=None):
        return '0' if key == 'chkQueTimer' else str(10 ** 12)

    def setEXTProperty(self, key, value):
        self.ext[key] = value
        return value


def _queue_rig(env, monkeypatch):
    """The service's queue with the REAL chkQueTimer, _chkEpochTimer, _chkPropTimer and chkChanged (compiled from
    tasks.py) over the dashboard's prop timers; every other timed task is idle (never due here).

    imports.76 (a deliberate edit): chkQueTimer now calls Tasks._chkLibraryCheck (the library check by
    Library_Check_Mode; compiled too, with _libraryScanning, which it hands on, and checks_helpers in the globals:
    nothing is due here, so no scan is asked about) and registers the guide check, whose job is chkChannels (idle
    here like the other timed tasks: its timer is never due)."""
    import heapq
    import builder as builder_mod
    import checks_helpers
    import cqueue
    from kodi_faithful import compile_method
    session_copy = env.open()                                     # Builder.channels: loaded once per Kodi session
    monkeypatch.setattr(builder_mod, 'PROPERTIES', _Props())
    monkeypatch.setattr(builder_mod, 'SETTINGS', _Settings())
    monkeypatch.setattr(builder_mod, 'DIALOG', _Dialog())
    monkeypatch.setattr(builder_mod, 'Channels', lambda writable=False: types.SimpleNamespace(getImports=lambda: []))
    monkeypatch.setattr(builder_mod, 'log', lambda msg, level=xbmc.LOGDEBUG: None)
    monkeypatch.setattr(builder_mod, 'notice', lambda msg: None)
    monkeypatch.setattr(builder_mod, '_BUILD_FAILURES', loopguard_helpers.Failures(), raising=False)
    guide, playlist = Guide(programmes=True), Playlist()          # channels with programmes: the fast path
    monkeypatch.setattr(builder_mod, 'M3U', lambda writable=False: playlist)
    monkeypatch.setattr(builder_mod, 'XMLTVS', lambda writable=False, m3u=None: guide)

    def builder_factory(service=None):
        me = make_builder(builder_mod)
        me.channels = session_copy
        me.buildChannels = types.MethodType(builder_mod.Builder.buildChannels, me)
        return me
    # tasks.py can't be imported under the stubs (manager.py needs GUI classes they lack): its real methods are
    # compiled from the file with these globals (the suite's pattern, test_imports71_discovery_saves).
    task_globals = dict(PROPERTIES=_TaskProps(env.props), Builder=builder_factory, Channels=type(session_copy),
                        BUILTIN=types.SimpleNamespace(isPlaying=lambda: False), xbmc=xbmc, time=time,
                        SETTINGS=types.SimpleNamespace(getSettingInt=lambda key: 12, getSettingBool=lambda key: False),
                        checks_helpers=checks_helpers)
    monkeypatch.setattr(cqueue.CustomQueue, 'min_heap', [])
    # _interrupt answers True only so that _push never starts the queue's own thread: the rig pops on this one
    svc = types.SimpleNamespace(isClient=False, _interrupt=lambda: True, _suspend=lambda wait=0: False,
                                monitor=types.SimpleNamespace(abortRequested=lambda: False))
    queue = cqueue.CustomQueue(priority=True, service=svc)
    svc.priorityQUE = queue
    svc._que = types.MethodType(compile_method('services.py', 'Service', '_que'), svc)
    svc._tasks = types.MethodType(compile_method('services.py', 'Service', '_tasks'), svc)
    tasks = types.SimpleNamespace(service=svc, log=lambda msg, level=xbmc.LOGDEBUG: None)

    def idle(name):
        def task(*args, **kwargs):
            raise AssertionError('%s ran: its timer is never due here' % (name,))
        task.__name__ = name
        return task
    for name in ('chkVersion', 'chkKodiSettings', 'chkCacheClean', 'chkDiscovery', 'chkQUES', 'chkFiles',
                 'chkLibrary', 'chkPVRRefresh', 'chkServiceChannels', 'chkChannels'):
        setattr(tasks, name, idle(name))
    for name in ('chkQueTimer', '_chkEpochTimer', '_chkPropTimer', 'chkChanged', 'getChannels', '_chkLibraryCheck',
                 '_libraryScanning'):
        setattr(tasks, name, types.MethodType(compile_method('tasks.py', 'Tasks', name, **task_globals), tasks))
    svc.tasks = tasks
    ran = []

    def pop():
        """CustomQueue._start's priority branch, one job."""
        priority, count, package = heapq.heappop(queue.min_heap)
        func, args = package[0], package[1]
        label = func.__name__
        if label == 'buildChannels': label = 'build %s' % (args[0][0]['name'],)
        ran.append(label)
        queue._exe(func, *args, **package[2])

    def tick():
        """The main loop's passes (every 5 s) while the queue's thread runs one job, then that job."""
        for _ in range(3): svc._tasks()
        pop()

    def pending():
        """The builds and chkChanged passes still in the queue (its timer jobs are always there)."""
        return [pk[0].__name__ for _p, _c, pk in queue.min_heap if pk[0].__name__ in ('buildChannels', 'chkChanged')]
    return types.SimpleNamespace(queue=queue, svc=svc, pop=pop, tick=tick, pending=pending, ran=ran,
                                 playlist=playlist, stop=lambda: queue.executor.shutdown(wait=False))


def _save_rows(env, edits):
    """manager.html's globalSave: every row edit with defer_kick, then /imports/refresh.json (the batch end)."""
    for cid, fields in edits:
        _row(env, cid, fields)
    assert env.post(REFRESH, {'uuid': 'x', 'target': 'all'}).statuses == [200]


def test_a_second_save_while_the_first_saves_builds_wait_is_kept(rows, monkeypatch):
    """THE RACE, end to end. Save 1 renames four channels; chkChanged queues their four builds. After the first
    build, Save 2 renames B again. Fails before the fix stage: B's waiting build saved 'B1' over 'B2' and cleared the flag,
    and the re-read that followed the batch found nothing to build: 'B2' never reached the TV, with no line. Now
    'B2' stays flagged and the next chkChanged pass builds it."""
    rows.write(channels=[_custom(CUSTOM_A, 5, name='A0'), _custom(CUSTOM_B, 6, name='B0'),
                         _custom(CUSTOM_C, 7, name='C0'), _custom(CUSTOM_D, 8, name='D0')])
    rig = _queue_rig(rows, monkeypatch)
    try:
        _save_rows(rows, [(CUSTOM_A, {'name': 'A1'}), (CUSTOM_B, {'name': 'B1'}), (CUSTOM_C, {'name': 'C1'}),
                          (CUSTOM_D, {'name': 'D1'})])
        for _ in range(20):
            if 'build A1' in rig.ran: break
            rig.tick()
        assert [r for r in rig.ran if r.startswith('build')] == ['build A1']
        _save_rows(rows, [(CUSTOM_B, {'name': 'B2'})])                          # while B's build waits
        for _ in range(60):                                                     # until nothing is left to do
            rig.tick()
            if not rows.props.timers and not rig.pending(): break
        assert not rows.props.timers and not rig.pending()
        builds = [r for r in rig.ran if r.startswith('build')]
        assert builds == ['build A1', 'build B1', 'build C1', 'build D1', 'build B2']
        assert [c[3] for c in rig.playlist.calls if c[0] == 'station' and c[1] == CUSTOM_B] == ['B1', 'B2']
        stored = _by_id(rows)
        assert [stored[c]['name'] for c in (CUSTOM_A, CUSTOM_B, CUSTOM_C, CUSTOM_D)] == ['A1', 'B2', 'C1', 'D1']
        assert [_flags(stored[c]) for c in (CUSTOM_A, CUSTOM_B, CUSTOM_C, CUSTOM_D)] == [(False, False)] * 4
    finally:
        rig.stop()
