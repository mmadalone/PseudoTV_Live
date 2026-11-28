# -*- coding: utf-8 -*-
"""imports.74, fixes 2, 3 and 4: the in-Kodi Channel Manager's list, the recordings menu and "Add to
PseudoTV" on a library folder.

Fix 2 (manager.py Manager.createChannelList): the Manager's channel list was kept in the add-on's cache
for "5 s" under the Kodi session's InstanceID, and the memory copy of that cache ignored its expiry (fix
1), so the Manager could open with an older list, and saving it wrote that list back over dashboard
changes made since. It is filled fresh on every open now; nothing else read the cached copy.

Fix 3 (context_record.py Record.add / remove, upstream 19e3d358): `any(a, b)` raised TypeError (any()
takes one iterable) every time: "Add to recordings" and "Remove from recordings" never worked. Now
`any((a, b))`: both calls run (the playlist and the guide), then both saves, then the guide refresh.

Fix 4 (context_create.py _add, upstream e4062b16): it handed Manager._addChannels one channel (a dict)
where a list is expected, and _addChannels' items.pop(0) raised KeyError(0). Now [citem]. Checking the
windowless Manager this path uses (start=False) found a second crash: after the save, saveChanges
refilled the window's channel list, but a Manager without a window never ran onInit, so its chanList is
still the ControlList class, and the refill raised TypeError before closeManager could close (the
channel was saved, the "Added!" notice never came). Only a Manager with a window refills now (as
upstream's saveChanges).

manager.py and context_create.py don't import under the stubs (xbmcgui.ControlList), so their REAL
methods are compiled out of the source (kodi_faithful.compile_method / compile_function, decorators
dropped) and run on a rig Manager; context_record.py imports, and runs as it is with M3U/XMLTVS
stand-ins.
"""
import contextlib
import datetime
import json
import os
import types

import pytest
import xbmc
import xbmcgui

import globals as lib_globals
import kodi_faithful
from kodi_faithful import compile_function, compile_method, lib_strings
from test_imports74_cache_expiry import cache_rig, no_thread_left  # noqa: F401

HERE     = os.path.dirname(os.path.abspath(__file__))
ADDON    = os.path.dirname(HERE)
STRINGS  = lib_strings()
INSTANCE = '0f3c2a9e7b6d4c1e8a5f3b2d9c7e6a41'     # the Kodi session's InstanceID (any fixed id)


def LANGUAGE(number):
    return STRINGS[number]


def template():
    """The channel template as Channels.getTemplate gives it (the add-on's own remotes/channels.json)."""
    with open(os.path.join(ADDON, 'remotes', 'channels.json'), encoding='utf-8') as fh:
        first = json.load(fh)['channels'][0]
    first['rules'] = {}
    return first


@pytest.fixture(autouse=True)
def rig_uuid(monkeypatch):
    """globals.SETTINGS for getChannelID: _addChannels calls it without a uuid, and the real getMYUUID
    reads the box's friendly name, which (unset under the stubs) opens a real Kodi dialog with a close
    timer. The rig's uuid instead."""
    monkeypatch.setattr(lib_globals, 'SETTINGS', types.SimpleNamespace(getMYUUID=lambda: 'rig-uuid'))


def inline_poolit(method):
    """pool.poolit without its thread pool: the same map over the items, in order, on this thread."""
    def wrapper(items=None, *args, **kwargs):
        return [method(item, *args, **kwargs) for item in (items or [])]
    return wrapper


# === fix 2: the Manager's list is fresh on every open ==================================================

class ManagerProps(object):
    """PROPERTIES for the Manager rig: the Kodi session's InstanceID (the old cache key) and the flags."""

    def __init__(self):
        self.flags, self.timers = {}, []

    def getInstanceID(self):
        return INSTANCE

    def isRunning(self, key):
        return self.flags.get(key, False)

    def setRunning(self, key, state=True):
        self.flags[key] = state

    @contextlib.contextmanager
    def chkRunning(self, key):
        if not self.isRunning(key):
            self.setRunning(key, True)
            try: yield True
            finally: self.setRunning(key, False)
        else: yield

    def setPropTimer(self, key, state=True):
        self.timers.append(key)


def manager_globals(props, **extra):
    """The module globals the compiled Manager methods use: the real helpers and constants from
    globals.py, with PROPERTIES, poolit and LANGUAGE given."""
    g = dict(PROPERTIES=props, poolit=inline_poolit, LANGUAGE=LANGUAGE, datetime=datetime, xbmc=xbmc,
             log=lambda *a, **k: None, getChannelID=lib_globals.getChannelID,
             getChannelSuffix=lib_globals.getChannelSuffix, isRadio=lib_globals.isRadio,
             contextmanager=contextlib.contextmanager, CHANNELFLE_CHANGED=lib_globals.CHANNELFLE_CHANGED,
             CHANNELFLE_LATEST=lib_globals.CHANNELFLE_LATEST, Globals=lib_globals.Globals)
    g.update(extra)
    return g


def blank_array(count, tmpl=None):
    """Manager.buildArray: one copy of the template per channel number."""
    tmpl = template() if tmpl is None else tmpl
    out = []
    for idx in range(count):
        item = dict(tmpl)
        item['number'] = idx + 1
        out.append(item)
    return out


def channel(number, name, cid=None):
    return {'id': cid or 'id-%s' % name.lower().replace(' ', '-'), 'number': number, 'name': name,
            'type': 'Custom', 'path': ['special://profile/playlists/video/%s.xsp' % name], 'group': ['Custom'],
            'logo': '', 'catchup': 'vod', 'radio': False, 'favorite': False, 'changed': False, 'enabled': True,
            'rules': {}}


class ListOwner(object):
    """The Manager as createChannelList sees it: its cache is the real one Manager.__init__ takes
    (SETTINGS.cache: memory copy and database, test_imports74_cache_expiry.cache_rig)."""

    def __init__(self, cache):
        self.cache = cache

    def log(self, msg, level=xbmc.LOGDEBUG):
        return None


@pytest.fixture
def lists(monkeypatch, tmp_path):
    db = cache_rig(monkeypatch, tmp_path, mem=True)
    props = ManagerProps()
    create = compile_method('manager.py', 'Manager', 'createChannelList', **manager_globals(props))
    owner = ListOwner(db.cache)

    def open_manager(channels):
        """One open of the Manager: a fresh blank array filled from `channels` (channels.json)."""
        return create(owner, blank_array(4), [dict(c) for c in channels])
    return types.SimpleNamespace(db=db, open=open_manager)


def _names(channel_list):
    return [(c['number'], c['name']) for c in channel_list if c.get('id')]


def test_the_list_follows_channels_json_from_one_open_to_the_next(lists):
    """THE BUG. Open, close, change a channel in the dashboard, open again within the same few seconds:
    the second open shows the change. On 38f66b21 it showed the first open's list (from the cache)."""
    assert _names(lists.open([channel(1, 'Cartoons')])) == [(1, 'Cartoons')]
    assert _names(lists.open([channel(1, 'Cartoons HD', 'id-cartoons'), channel(2, 'Films')])) == \
        [(1, 'Cartoons HD'), (2, 'Films')]


def test_the_list_is_fresh_long_after_the_five_seconds(lists):
    """On 38f66b21 the memory copy kept answering after its 5 seconds too (fix 1's bug)."""
    lists.open([channel(1, 'Cartoons')])
    lists.db.clock.forward(minutes=10)
    assert _names(lists.open([channel(1, 'News')])) == [(1, 'News')]


def test_the_list_is_not_kept_in_the_cache(lists):
    """Nothing is written under 'createChannelList.*' any more (neither copy)."""
    lists.open([channel(1, 'Cartoons')])
    key = 'createChannelList.%s' % INSTANCE
    assert lists.db.row(key) is None and lists.db.mem_copy(key) == ''


def test_each_channel_lands_at_its_number(lists):
    """Behaviour pin (passes on 38f66b21 too): the blank array is filled by number; free numbers stay
    blank templates."""
    out = lists.open([channel(3, 'Films'), channel(1, 'Cartoons')])
    assert [c['number'] for c in out] == [1, 2, 3, 4]
    assert _names(out) == [(1, 'Cartoons'), (3, 'Films')]
    assert out[1]['id'] == '' and out[3]['id'] == ''


# === fix 3: the recordings menu =============================================================================

class Recorder(object):
    """M3U / XMLTVS for context_record: each call noted in the shared `calls`, answers from `answers`."""

    def __init__(self, name, calls, answers):
        self.name, self.calls, self.answers = name, calls, answers

    def __call__(self, writable=False):
        self.calls.append((self.name, 'open', writable))
        return self

    def _note(self, what, *args):
        self.calls.append((self.name, what) + args)
        return self.answers.get((self.name, what), True)

    def getRecordItem(self, fitem, seek=0):
        self.calls.append((self.name, 'getRecordItem', seek))
        return {'label': fitem['label'], 'name': fitem['label'], 'path': 'recording-path', 'seek': seek}

    def addRecording(self, ritem, fitem=None):
        return self._note('addRecording', ritem['label'])

    def delRecording(self, ritem):
        return self._note('delRecording', ritem['name'])

    def _save(self):
        return self._note('_save')


class RecordDialog(object):
    def __init__(self):
        self.notices, self.questions = [], []

    def yesnoDialog(self, message, *args, **kwargs):
        self.questions.append(message)
        return True

    def notificationDialog(self, message, *args, **kwargs):
        self.notices.append(message)


class RecordBuiltin(object):
    """BUILTIN for Record.add: a programme 20:00-21:00 watched at 20:30."""
    LABELS = {('Time(hh:mm:ss)', 'System'): '20:30:00', ('StartTime', 'ListItem'): '20:00 ',
              ('EndTime', 'ListItem'): '21:00 '}

    def getInfoLabel(self, key, param='ListItem', default=''):
        return self.LABELS.get((key, param), default)

    @contextlib.contextmanager
    def busy_dialog(self, *args, **kwargs):
        yield


@pytest.fixture
def record(monkeypatch):
    import context_record
    calls, answers = [], {}
    props, dialog = ManagerProps(), RecordDialog()
    monkeypatch.setattr(context_record, 'M3U', Recorder('m3u', calls, answers))
    monkeypatch.setattr(context_record, 'XMLTVS', Recorder('xmltv', calls, answers))
    monkeypatch.setattr(context_record, 'PROPERTIES', props)
    monkeypatch.setattr(context_record, 'DIALOG', dialog)
    monkeypatch.setattr(context_record, 'BUILTIN', RecordBuiltin())
    monkeypatch.setattr(context_record, 'LANGUAGE', LANGUAGE)
    rec = context_record.Record.__new__(context_record.Record)
    rec.sysARG, rec.fitem = [], {'label': 'The Show'}
    rec.listitem = types.SimpleNamespace(getPath=lambda: 'listitem-path', getLabel=lambda: 'The Show')
    return types.SimpleNamespace(rec=rec, calls=calls, answers=answers, props=props, dialog=dialog)


def _steps(record):
    return [c[:2] for c in record.calls if c[1] != 'open']


@pytest.mark.parametrize('action, change', [('add', 'addRecording'), ('remove', 'delRecording')])
def test_recordings_change_both_files_save_both_and_refresh_the_guide(record, action, change):
    """THE BUG. On 38f66b21 the first any(...) raised TypeError: nothing was recorded or removed."""
    getattr(record.rec, action)()
    assert _steps(record)[-4:] == [('m3u', change), ('xmltv', change), ('m3u', '_save'), ('xmltv', '_save')]
    assert record.props.timers == ['chkPVRRefresh']
    assert len(record.dialog.notices) == 1
    assert LANGUAGE({'add': 30116, 'remove': 30118}[action]) in record.dialog.notices[0]


@pytest.mark.parametrize('action, change', [('add', 'addRecording'), ('remove', 'delRecording')])
def test_a_change_to_one_file_still_saves_both(record, action, change):
    """any() of the two answers: the guide changed but the playlist didn't -> both saves still run."""
    record.answers[('m3u', change)] = False
    getattr(record.rec, action)()
    assert ('m3u', '_save') in _steps(record) and ('xmltv', '_save') in _steps(record)
    assert record.props.timers == ['chkPVRRefresh']


@pytest.mark.parametrize('action, change', [('add', 'addRecording'), ('remove', 'delRecording')])
def test_nothing_changed_nothing_saved(record, action, change):
    record.answers[('m3u', change)] = False
    record.answers[('xmltv', change)] = False
    getattr(record.rec, action)()
    assert [s for s in _steps(record) if s[1] == '_save'] == []
    assert record.props.timers == [] and record.dialog.notices == []


@pytest.mark.parametrize('action', ['add', 'remove'])
def test_one_save_is_enough_for_the_refresh(record, action):
    record.answers[('xmltv', '_save')] = False
    getattr(record.rec, action)()
    assert ('m3u', '_save') in _steps(record) and ('xmltv', '_save') in _steps(record)
    assert record.props.timers == ['chkPVRRefresh']


@pytest.mark.parametrize('action', ['add', 'remove'])
def test_no_save_no_refresh(record, action):
    record.answers[('m3u', '_save')] = False
    record.answers[('xmltv', '_save')] = False
    getattr(record.rec, action)()
    assert record.props.timers == [] and record.dialog.notices == []


def test_the_recordings_menu_uses_one_iterable_per_any():
    """Source check: every any() in context_record.py gets exactly one argument."""
    import ast
    tree = kodi_faithful.lib_source('context_record.py')[1]
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'any']
    assert len(calls) == 4 and all(len(c.args) == 1 and not c.keywords for c in calls)


# === fix 4: "Add to PseudoTV" on a library folder, through the windowless Manager ===================

class RigControlList(object):
    """xbmcgui.ControlList as a Manager without a window holds it: the CLASS (manager.py's class
    attribute; onInit, which puts the window's real control there, never ran). Calling one of its
    methods on the class raises TypeError, as Kodi's binding does for a descriptor without an object."""

    def reset(self):
        raise AssertionError('never called on an object here')

    def setVisible(self, visible):
        raise AssertionError('never called on an object here')

    def addItems(self, items):
        raise AssertionError('never called on an object here')


class PassCache(object):
    """A cache that keeps nothing (get: nothing stored; set: hands the value back, as Cache.set does)."""

    def get(self, name, checksum=None, versioned=True):
        return None

    def set(self, name, value, checksum=None, expiration=None, versioned=True):
        return value


class SavedChannels(object):
    """Manager.channels (Channels(writable=True)) over a channels.json the test gives."""

    def __init__(self, channels):
        self.disk, self.saves = [dict(c) for c in channels], []

    def getChannels(self):
        return sorted([dict(c) for c in self.disk], key=lambda c: c['number'])

    def getTemplate(self):
        return template()

    def sortChannels(self, channels):
        return sorted(channels, key=lambda c: c['number'])

    def setChannels(self, channels=None, **kwargs):
        self.saves.append([dict(c) for c in channels])
        self.disk = [dict(c) for c in channels]
        return True


MANAGER_METHODS = ('createChannelList', '_findAvailChannel', '_addChannels', 'closeManager', 'saveChanges',
                   'setID', 'fillChanList', 'togglechanList', 'setVisibility')


def hidden_manager_class(props, builtin, settings, dialog, disk):
    """A Manager made as manager.py's __init__ makes one with start=False, channel=-1 (no window): the
    REAL methods listed in MANAGER_METHODS, plus toggleSpinner (real, its @contextmanager put back)."""
    g = manager_globals(props, BUILTIN=builtin, SETTINGS=settings, DIALOG=dialog)

    class HiddenManager(object):
        chanList = RigControlList          # manager.py: chanList = xbmcgui.ControlList (the class)
        itemList = RigControlList
        spinner  = None                    # manager.py's class attribute (onInit sets the control)

        def __init__(self, *args, **kwargs):
            self.args, self.kwargs, self.closed, self.lines = args, kwargs, 0, []
            self.server, self.cntrlStates = {}, {}
            self.cache = PassCache()           # SETTINGS.cache; only 38f66b21's createChannelList used it
            self.madeChanges, self.madeItemchange = False, False
            self.channels = SavedChannels(disk)
            self.backup = types.SimpleNamespace(backupChannels=lambda *a, **k: True)
            self.friendly = 'Living room'
            self.newChannel = self.channels.getTemplate()
            self.channelList = self.channels.sortChannels(self.createChannelList(blank_array(6), self.channels.getChannels()))
            self.newChannels = self.channelList.copy()
            self.openChannel = kwargs.get('open')
            self.launchManager = kwargs.get('start', True)
            self.startChannel = self._findAvailChannel(kwargs.get('channel', -1))

        def log(self, msg, level=xbmc.LOGDEBUG):
            self.lines.append((msg, level))

        def close(self):
            self.closed += 1

        def getControlID(self, cntrl):
            return getattr(cntrl, '__name__', cntrl)

        def selItem(self, cntrl, focus=0):
            return None

        def setFocus(self, cntrl):
            raise TypeError('setFocus needs a control object')

        def setLocked(self, state=True):
            return None

        def isLocked(self):
            return False

        # the Manager's own dialogs for a folder ("Add to PseudoTV" passes them a path and a label)
        def validatePaths(self, path, citem):
            return path, citem

        def validateInputs(self, key, value, citem):
            return value, citem

    for name in MANAGER_METHODS:
        setattr(HiddenManager, name, compile_method('manager.py', 'Manager', name, **g))
    HiddenManager.toggleSpinner = contextlib.contextmanager(compile_method('manager.py', 'Manager', 'toggleSpinner', **g))
    return HiddenManager


class CreateBuiltin(object):
    def __init__(self):
        self.busy = 0

    @contextlib.contextmanager
    def busy_dialog(self, *args, **kwargs):
        self.busy += 1
        yield


class FolderItem(object):
    """The library folder's list item ("Add to PseudoTV" on it)."""

    def getPath(self):
        return 'videodb://movies/genres/5/'

    def getLabel(self):
        return 'Comedy'


@pytest.fixture
def add():
    props, builtin, dialog = ManagerProps(), CreateBuiltin(), RecordDialog()
    settings = types.SimpleNamespace(getMYUUID=lambda: 'rig-uuid')
    disk = [channel(1, 'Cartoons'), channel(2, 'Films')]
    made = []

    def Manager(*args, **kwargs):
        made.append(hidden_manager_class(props, builtin, settings, dialog, disk)(*args, **kwargs))
        return made[-1]

    _add = compile_function('context_create.py', '_add', log=lambda *a, **k: None, xbmcgui=xbmcgui, DIALOG=dialog,
                            LANGUAGE=LANGUAGE, ADDON_NAME='PseudoTV Imports', PROPERTIES=props, Manager=Manager,
                            MANAGER_XML='manager.xml', ADDON_PATH='addon-path', Globals=lib_globals.Globals,
                            cleanLabel=lib_globals.cleanLabel, getChannelID=lib_globals.getChannelID,
                            SETTINGS=settings)
    return types.SimpleNamespace(run=lambda: _add([], FolderItem()), made=made, props=props, dialog=dialog)


def test_add_to_pseudotv_adds_exactly_one_channel(add):
    """THE BUG. One channel at the first free number, saved once through the normal save, the windowless
    Manager closed, "Added!" shown, the change check nudged. On 38f66b21 _addChannels raised KeyError(0)."""
    add.run()
    [manager] = add.made
    assert manager.kwargs == {'start': False, 'channel': -1} and manager.launchManager is False
    [saved] = manager.channels.saves
    assert [(c['number'], c['name']) for c in saved] == [(1, 'Cartoons'), (2, 'Films'), (3, 'Comedy')]
    new = saved[2]
    assert new['path'] == ['videodb://movies/genres/5'] and new['changed'] is True and new['enabled'] is True
    assert new['id'] and new['type'] == 'Custom'
    assert manager.closed >= 1 and manager.madeChanges is False   # (closeManager closes; so does the
                                                                    # saveChanges(close=True) inside it)
    assert add.props.timers.count('chkChanged') == 2      # saveChanges' own nudge, then _add's
    assert len(add.dialog.notices) == 1 and 'Added!' in add.dialog.notices[0] and 'Comedy' in add.dialog.notices[0]
    assert add.props.flags.get('Create.add') is False


def test_the_windowless_save_does_not_touch_the_window(add):
    """After its save the windowless Manager leaves the (absent) window alone: no refill, no TypeError,
    no failed control call logged."""
    add.run()
    [manager] = add.made
    assert [m for m, level in manager.lines if level >= xbmc.LOGERROR] == []


def test_a_manager_with_a_window_still_refills_after_saving(add):
    """Behaviour pin of the guard's other side (passes on 38f66b21 too): with a window (launchManager),
    saveChanges refills the list after a successful save."""
    props, builtin, dialog = ManagerProps(), CreateBuiltin(), RecordDialog()
    dialog.yesnoDialog = lambda *a, **k: True
    cls = hidden_manager_class(props, builtin, types.SimpleNamespace(getMYUUID=lambda: 'rig-uuid'), dialog,
                               [channel(1, 'Cartoons')])
    refills = []
    cls.fillChanList = lambda self, *a, **k: refills.append(a)
    manager = cls(start=True)
    manager.madeChanges = True
    manager.saveChanges(close=False)
    assert len(manager.channels.saves) == 1 and len(refills) == 1


def test_add_channels_takes_a_list_and_pops_it(add):
    """Behaviour pin of the callee (passes on 38f66b21 too): _addChannels fills free numbers from the
    start number, one item each, from a LIST."""
    props = ManagerProps()
    cls = hidden_manager_class(props, CreateBuiltin(), types.SimpleNamespace(getMYUUID=lambda: 'rig-uuid'),
                               RecordDialog(), [channel(1, 'Cartoons')])
    manager = cls(start=False, channel=-1)
    items = [dict(channel(0, 'Comedy'), id=''), dict(channel(0, 'Drama'), id='')]
    assert manager._addChannels(2, items) is True and items == []
    assert [(c['number'], c['name']) for c in manager.newChannels if c.get('id')] == \
        [(1, 'Cartoons'), (2, 'Comedy'), (3, 'Drama')]
