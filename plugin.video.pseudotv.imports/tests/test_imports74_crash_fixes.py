# -*- coding: utf-8 -*-
"""imports.74, fixes 5 and 10-14: crashes taken out (all from the original project).

  5  kodi.py Settings.getFileCRC (upstream ce64bafa): the failure line had one '%s' for two values
     (TypeError inside the except), and when the open itself failed, `finally: fle.close()` raised
     NameError. The file is now read inside FileAccess.stream (closed whatever happens) and a failure
     is logged and answers False ("not changed"). A missing playlist is not a failure: Kodi's
     xbmcvfs.File opens without raising and reads as '' (pinned below, as before imports.74).
 10  builder.py Builder.buildFiles (upstream e4062b16, 5e7a69da / 55418bc9): an item without a title
     called the text "No %s found..." like a function, and an odd season or episode number ('', None,
     text) went through a bare int(): either ended the whole channel's build.
 11  jsonrpc.py JSONRPC.walkFileDirectory (upstream 8841dbc9): its helper was defined (path, f) but
     called (item): a TypeError at a filler folder's first file.
 12  overlay.py / rules.py, the channel-logo rule (upstream 4c58e817, ce64bafa): the overlay named the
     attribute forceBugDiffuse where the rule reads and sets channelBugDiffuse (AttributeError), and the
     rule's two log lines had 3 placeholders for 5 values.
 13  context_info.py / utilities.py (upstream fa466e3d): 'Gloabls' (NameError) in "Find similar" and the
     disk speed test.
 14  rules.py DurationOptions (rule 500, upstream 6e5a36cf): its third option (the shortest length, a
     number of seconds) was toggled like a true/false.
Each runs the REAL code under the stubs with Kodi's parts replaced where the rig needs them.
"""
import ast
import io
import types

import pytest
import xbmc

import kodi_faithful
from kodi_faithful import lib_strings
from test_imports74_cache_expiry import cache_rig, no_thread_left  # noqa: F401

STRINGS = lib_strings()


def LANGUAGE(number):
    return STRINGS[number]


# === fix 5: getFileCRC =====================================================================================

PLAYLIST = 'special://profile/playlists/video/X-Files.xsp'


class TrackedFile(io.StringIO):
    """A playlist opened through FileAccess.open: notes its close; read() can be made to fail."""

    def __init__(self, text, fail_read=False):
        io.StringIO.__init__(self, text)
        self.fail_read, self.closes = fail_read, 0

    def read(self, *args):
        if self.fail_read: raise OSError('read failed: device gone')
        return io.StringIO.read(self, *args)

    def close(self):
        self.closes += 1
        io.StringIO.close(self)


@pytest.fixture
def crc(monkeypatch, tmp_path):
    import kodi
    db = cache_rig(monkeypatch, tmp_path, mem=False)            # Settings.cacheDB
    settings = kodi.Settings.__new__(kodi.Settings)
    settings.cacheDB = db.cache
    logged, opened, plan = [], [], {}
    settings.log = lambda msg, level=xbmc.LOGDEBUG: logged.append((msg, level))
    real_open = kodi.FileAccess.open

    def fake_open(path, mode='r', *a, **k):
        if path != PLAYLIST: return real_open(path, mode, *a, **k)     # the cache's own lock file
        if plan.get('open_fails'): raise OSError('open failed')
        fle = TrackedFile('' if plan.get('missing') else plan.get('text', '<smartplaylist/>'),
                          fail_read=plan.get('read_fails', False))
        opened.append(fle)
        return fle
    monkeypatch.setattr(kodi.FileAccess, 'open', staticmethod(fake_open))
    return types.SimpleNamespace(settings=settings, logged=logged, opened=opened, plan=plan)


def errors(logged):
    return [msg for msg, level in logged if level == xbmc.LOGERROR]


def test_an_unopenable_playlist_answers_false_and_says_why(crc):
    """THE CRASH. On 38f66b21 this raised NameError (fle unbound in the finally) after a TypeError in
    the except's own log line. (Kodi's xbmcvfs.File itself does not raise when it can't open a file:
    see the missing-playlist pin; this is any other error from FileAccess.open.)"""
    crc.plan['open_fails'] = True
    assert crc.settings.getFileCRC(PLAYLIST) is False
    assert errors(crc.logged) == ['getFileCRC, failed! %s open failed' % PLAYLIST]


def test_an_unreadable_playlist_answers_false_and_is_closed(crc):
    """On 38f66b21 the log line raised TypeError (one '%s', two values)."""
    crc.plan['read_fails'] = True
    assert crc.settings.getFileCRC(PLAYLIST) is False
    assert [f.closes for f in crc.opened] == [1]
    assert errors(crc.logged) == ['getFileCRC, failed! %s read failed: device gone' % PLAYLIST]


def test_a_readable_playlist_is_closed_and_compared_as_before(crc):
    """Behaviour pin (passes on 38f66b21 too): first sight counts as changed, then unchanged, then an
    edit is seen; the file is closed every time."""
    assert crc.settings.getFileCRC(PLAYLIST) is True
    assert crc.settings.getFileCRC(PLAYLIST) is False
    crc.plan['text'] = '<smartplaylist>edited</smartplaylist>'
    assert crc.settings.getFileCRC(PLAYLIST) is True
    assert [f.closes for f in crc.opened] == [1, 1, 1] and errors(crc.logged) == []


def test_a_missing_playlist_still_counts_as_changed_on_every_pass(crc):
    """Behaviour pin (passes on 38f66b21 too): what the docs say about a missing playlist. Kodi's
    xbmcvfs.File does not raise for a file it can't open (legacy File.h: the open's answer is ignored)
    and reads it as '' (CFile::GetLength is 0), so its fingerprint is crc32(b'') = 0, which the stored
    check `not cache` treats as nothing stored: changed on every pass, no error line. imports.74 does not
    change this; only a read error answers False."""
    assert crc.settings.getFileCRC(PLAYLIST) is True
    crc.plan['missing'] = True
    assert [crc.settings.getFileCRC(PLAYLIST) for _ in range(3)] == [True, True, True]
    assert [f.closes for f in crc.opened] == [1, 1, 1, 1] and errors(crc.logged) == []


# === fix 10: buildFiles ======================================================================================

class Progress(object):
    def _updateProgress(self, dialog, *args, **kwargs):
        return dialog


class FilesSelf(object):
    """Just enough of a Builder for buildFiles: every file is 30 minutes long, no trailers."""

    def __init__(self, incExtras=False):
        self.service = types.SimpleNamespace(_interrupt=lambda: False, _suspend=lambda: False)
        self.pDialog, self.pCount, self.fCount, self.pName, self.pHeader, self.pErrors = None, 0, 0, 'Ch', '', []
        self.incStrms, self.inc3D, self.incStrmDetails, self.incExtras = True, True, False, incExtras
        self.minDuration, self.accurateDuration, self.saveDuration = 0, False, False
        self.jsonRPC = types.SimpleNamespace(getDuration=lambda file, item, accurate, save: 1800)
        self.lines = []

    def log(self, msg, level=xbmc.LOGDEBUG):
        self.lines.append((msg, level))

    def setTrailers(self, item):
        return None


CITEM = {'id': 'c1', 'name': 'Ch', 'logo': 'logo.png', 'rules': {}}


@pytest.fixture
def files(monkeypatch):
    import builder as builder_mod
    monkeypatch.setattr(builder_mod, 'DIALOG', Progress())
    monkeypatch.setattr(builder_mod, 'PROPERTIES', types.SimpleNamespace(getFriendlyName=lambda: 'Living room',
                                                                          getRemoteHost=lambda: 'host'))
    monkeypatch.setattr(builder_mod, 'LANGUAGE', LANGUAGE)

    def run(items, incExtras=False, sort=None):
        me = FilesSelf(incExtras)
        fileList, dirList = builder_mod.Builder.buildFiles(me, dict(CITEM), 'videodb://tvshows/titles/', items=items,
                                                           sort=sort or {}, page=50, query={'key': 'episodes'})
        return me, fileList
    return run


def movie(title, n, **extra):
    item = {'file': '/media/m%d.mkv' % n, 'filetype': 'file', 'type': 'movie', 'title': title, 'label': title}
    item.update(extra)
    return item


def episode(title, n, season, ep):
    return {'file': '/media/e%d.mkv' % n, 'filetype': 'file', 'type': 'episode', 'title': title, 'label': title,
            'showtitle': 'Show', 'season': season, 'episode': ep}


def test_an_item_without_a_title_is_skipped_and_named(files):
    """THE CRASH. The item is left out with "No Label found..." and the build goes on with the next item.
    On 38f66b21 the whole channel's build ended with TypeError ('str' object is not callable)."""
    me, out = files([movie('', 1), movie('Film', 2)])
    assert [i['file'] for i in out] == ['/media/m2.mkv']
    assert me.pErrors == [LANGUAGE(32018) % (LANGUAGE(30188))] == ['No Label found...']


@pytest.mark.parametrize('season', ['', None, 'abc'])
def test_an_odd_season_number_counts_as_0(files, season):
    """THE CRASH. Without Extras an odd number makes the episode an extra (left out); with Extras it is
    kept as season 0. On 38f66b21 int('') / int(None) / int('abc') ended the channel's build."""
    me, out = files([episode('Pilot', 1, season, 1), episode('Two', 2, 1, 2)])
    assert [i['file'] for i in out] == ['/media/e2.mkv']
    me, out = files([episode('Pilot', 1, season, 1)], incExtras=True)
    assert [i['episodelabel'] for i in out] == ['Pilot (0x01)']


@pytest.mark.parametrize('ep', ['', None, 'x'])
def test_an_odd_episode_number_counts_as_0(files, ep):
    me, out = files([episode('Pilot', 1, 1, ep)], incExtras=True)
    assert [i['episodelabel'] for i in out] == ['Pilot (1x00)']


def test_episode_order_survives_odd_numbers(files):
    """The episode sort reads the numbers again (builder.py's second place): odd ones count as 0 there
    too, and such an item goes to the plain list (0 + 0 is not > 0)."""
    items = [episode('B', 2, '1', '2'), episode('Odd', 3, '', None), episode('A', 1, '1', '1'), movie('Film', 4, season='')]
    me, out = files(items, incExtras=True, sort={'method': 'episode'})
    assert [i['file'] for i in out] == ['/media/e3.mkv', '/media/m4.mkv', '/media/e1.mkv', '/media/e2.mkv']


def test_ordinary_numbers_read_as_before(files):
    """Behaviour pin (passes on 38f66b21 too): numbers given as text or as ints."""
    me, out = files([episode('Pilot', 1, '2', '5'), episode('Next', 2, 3, 12)])
    assert [i['episodelabel'] for i in out] == ['Pilot (2x05)', 'Next (3x12)']


def test_the_number_helper():
    import builder as builder_mod
    assert [builder_mod._seasonEpisode(v) for v in ('3', 3, '', None, 'abc', '-1', 0)] == [3, 3, 0, 0, 0, -1, 0]


# === fix 11: walkFileDirectory ================================================================================

class WalkSettings(object):
    def getSettingInt(self, key):
        return {'Duration_Type': 1}[key]


@pytest.fixture
def walk(monkeypatch):
    import jsonrpc
    monkeypatch.setattr(jsonrpc, 'SETTINGS', WalkSettings())
    rpc = jsonrpc.JSONRPC(service=types.SimpleNamespace(jsonQue=set()))
    tree = {'resource://bumpers/': [{'file': 'resource://bumpers/a.mp4', 'filetype': 'file'},
                                    {'file': 'resource://bumpers/empty.mp4', 'filetype': 'file'},
                                    {'file': 'resource://bumpers/more/', 'filetype': 'directory'}],
            'resource://bumpers/more/': [{'file': 'resource://bumpers/more/b.mp4', 'filetype': 'file'}]}
    lengths = {'resource://bumpers/a.mp4': 12, 'resource://bumpers/empty.mp4': 0, 'resource://bumpers/more/b.mp4': 9}
    measured = []
    monkeypatch.setattr(rpc, 'getDirectory', lambda param, cache, checksum, expiration: ([dict(i) for i in tree[param['directory']]], {}, {}))

    def get_duration(path, item=None, accurate=None, save=None):
        measured.append((path, accurate))
        return lengths[path]
    monkeypatch.setattr(rpc, 'getDuration', get_duration)
    return types.SimpleNamespace(rpc=rpc, measured=measured)


def test_a_filler_folder_is_walked_with_lengths(walk):
    """THE CRASH. Fillers' call (fillers.py: chkDuration=True, retItem=True): each file measured once, the
    0-length one left out, the sub-folder walked. On 38f66b21: TypeError at the first file."""
    out = walk.rpc.walkFileDirectory('resource://bumpers/', depth=5, chkDuration=True, retItem=True)
    assert {k: [(i['file'], i['duration']) for i in v] for k, v in out.items()} == {
        'resource://bumpers/': [('resource://bumpers/a.mp4', 12)],
        'resource://bumpers/more/': [('resource://bumpers/more/b.mp4', 9)]}
    assert walk.measured == [('resource://bumpers/a.mp4', True), ('resource://bumpers/empty.mp4', True),
                             ('resource://bumpers/more/b.mp4', True)]


def test_without_the_length_check_every_file_is_kept(walk):
    """chkDuration=False: nothing measured, no file left out (there was no 'duration' to look at)."""
    out = walk.rpc.walkFileDirectory('resource://bumpers/', depth=5)
    assert out == {'resource://bumpers/': ['resource://bumpers/a.mp4', 'resource://bumpers/empty.mp4'],
                   'resource://bumpers/more/': ['resource://bumpers/more/b.mp4']}
    assert walk.measured == []


# === fix 12: the channel-logo rule ================================================================================

def overlay_attributes():
    """Every attribute Overlay.__init__ gives itself (self.X = ..., also in tuple targets). imports.84 (a deliberate
    edit): and what its base's __init__ (OnNextCard, run first) gives it."""
    nodes = [kodi_faithful.method_node('overlay.py', cls, '__init__') for cls in ('OnNextCard', 'Overlay')]
    names = set()
    for assign in [n for node in nodes for n in ast.walk(node) if isinstance(n, ast.Assign)]:
        for target in assign.targets:
            for t in ([target] + list(getattr(target, 'elts', []))):
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == 'self':
                    names.add(t.attr)
    return names


class RuleSettings(object):
    def getSettingBool(self, key): return False
    def getSetting(self, key): return ''
    def getSettingInt(self, key): return 30


@pytest.fixture
def bug_rule(monkeypatch):
    import rules
    monkeypatch.setattr(rules, 'SETTINGS', RuleSettings())
    monkeypatch.setattr(rules, 'LANGUAGE', LANGUAGE)
    rule = rules.ShowChannelBug()
    rule.optionValues = [True, '(100, 200)', 'FF00FF00', True, 40]
    rule.logged = []
    rule.log = lambda msg, level=xbmc.LOGDEBUG: rule.logged.append(msg)
    names = overlay_attributes()
    values = {'enableChannelBug': False, 'channelBugX': 1, 'channelBugY': 2, 'channelBugColor': '0xFFFFFFFF',
              'channelBugFade': 30, 'channelBugDiffuse': False, 'forceBugDiffuse': False}
    overlay = types.SimpleNamespace(**{n: values[n] for n in names if n in values})
    return types.SimpleNamespace(rules=rules, rule=rule, overlay=overlay)


def test_the_overlay_has_the_attribute_the_rule_uses():
    assert 'channelBugDiffuse' in overlay_attributes() and 'forceBugDiffuse' not in overlay_attributes()
    src = kodi_faithful.lib_source('overlay.py')[0]
    assert 'self.forceBugDiffuse' not in src and 'if   self.channelBugDiffuse:' in src


def test_the_channel_logo_rule_sets_and_restores_the_overlay(bug_rule):
    """THE CRASH. On 38f66b21 the rule's first read raised AttributeError (the overlay had
    forceBugDiffuse), so the rule never applied; its log lines would have raised TypeError next."""
    r, overlay = bug_rule, bug_rule.overlay
    r.rule.runAction(r.rules.RULES_ACTION_OVERLAY_OPEN, {}, 'p', overlay)
    assert (overlay.enableChannelBug, overlay.channelBugX, overlay.channelBugY, overlay.channelBugColor,
            overlay.channelBugDiffuse, overlay.channelBugFade) == (True, 100, 200, '0xFF00FF00', True, 40)
    r.rule.runAction(r.rules.RULES_ACTION_OVERLAY_CLOSE, {}, 'p', overlay)
    assert (overlay.enableChannelBug, overlay.channelBugX, overlay.channelBugY, overlay.channelBugColor,
            overlay.channelBugDiffuse, overlay.channelBugFade) == (False, 1, 2, '0xFFFFFFFF', False, 30)
    assert r.rule.logged == [
        'runAction, setting enableChannelBug = True, channelBugPosition = (100, 200), channelBugColor = 0xFF00FF00, '
        'channelBugDiffuse = True, channelBugFade = 40',
        'runAction, restoring enableChannelBug = False, channelBugPosition = (1, 2), channelBugColor = 0xFFFFFFFF, '
        'channelBugDiffuse = False, channelBugFade = 30']


def draw_overlay(rules, rule):
    """Overlay.open, the REAL method, on a rig overlay that has only the attributes Overlay.__init__ gives
    itself (overlay_attributes), its player running `rule` as the channel's rules. Returns the logo
    controls it drew (xbmcgui.ControlImage, noting what each is given)."""
    drawn = []

    class Logo(object):
        def __init__(self, x, y, width, height, filename, aspectRatio=0):
            self.at, self.diffuse, self.image = (x, y), None, None
            drawn.append(self)

        def setColorDiffuse(self, color):
            self.diffuse = color

        def setImage(self, image):
            self.image = image

        def setAnimations(self, animations):
            return None

        def getId(self):
            return 3001

    flags = {}
    props = types.SimpleNamespace(isRunning=lambda key: flags.get(key, False),
                                  setRunning=lambda key, state=True: flags.__setitem__(key, state))
    values = {'citem': {'id': 'c1', 'logo': 'channel-logo.png'}, 'enableVignette': False, 'enableChannelBug': False,
              'channelBugX': 1, 'channelBugY': 2, 'channelBugColor': '0xFFFFFFFF', 'channelBugFade': 30,
              'channelBugDiffuse': False, 'forceBugDiffuse': False, 'window_h': 1080, 'window_w': 1920,
              'resources': types.SimpleNamespace(isMono=lambda logo: False)}
    overlay = types.SimpleNamespace(**{n: values[n] for n in overlay_attributes() if n in values})
    overlay.runActions = lambda action, citem, inherited=None: rule.runAction(action, citem, 'p', inherited)
    overlay.log = lambda msg, level=xbmc.LOGDEBUG: None
    overlay._addControl = lambda control: None
    overlay._prepareOnNext = lambda: None
    overlay.close = lambda: None
    open_overlay = kodi_faithful.compile_method(
        'overlay.py', 'Overlay', 'open', PROPERTIES=props, RULES_ACTION_OVERLAY_OPEN=rules.RULES_ACTION_OVERLAY_OPEN,
        xbmcgui=types.SimpleNamespace(ControlImage=Logo), BUILTIN=types.SimpleNamespace(getInfoLabel=lambda *a, **k: ''),
        LOGO='default-logo.png', timerit=lambda func: func)
    open_overlay(overlay)
    return drawn


@pytest.mark.parametrize('diffuse, colour', [(True, '0xFF00FF00'), (False, None)])
def test_the_rules_colour_choice_reaches_the_drawn_logo(bug_rule, diffuse, colour):
    """The rule's effect on screen: Overlay.open runs the rule, then draws the logo where the rule puts it,
    coloured only when the rule says so (this logo is not monochrome). On 38f66b21 the rule raised
    AttributeError first. Added by the deliberate breaks: a half rename (the draw still reading
    forceBugDiffuse) was caught only by the source check above; here it raises AttributeError."""
    bug_rule.rule.optionValues[3] = diffuse
    [logo] = draw_overlay(bug_rule.rules, bug_rule.rule)
    assert logo.at == (100, 200) and logo.image == 'channel-logo.png' and logo.diffuse == colour


# === fix 13: the 'Gloabls' typos ===============================================================================

def test_no_gloabls_left_in_the_library():
    """No code names 'Gloabls' (a comment may quote the typo)."""
    import os
    found = []
    for name in sorted(os.listdir(kodi_faithful.ADDON_LIB)):
        if not name.endswith('.py'): continue
        tree = kodi_faithful.lib_source(name)[1]
        found.extend((name, n.lineno) for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == 'Gloabls')
    assert found == []


class Builtin13(object):
    def __init__(self):
        self.run = []

    @staticmethod
    def busy_dialog(*args, **kwargs):
        import contextlib
        return contextlib.nullcontext()

    def getInfoLabel(self, key, param='ListItem', default=''):
        return {'Title': 'Some Film', 'EpisodeName': ''}.get(key, default)

    def executebuiltin(self, command):
        self.run.append(command)

    def executewindow(self, command):
        self.run.append(command)


def test_find_similar_with_global_search_runs(monkeypatch):
    """"Find similar" with script.globalsearch (no Embuary): its search runs. On 38f66b21: NameError."""
    import context_info
    builtin = Builtin13()
    monkeypatch.setattr(context_info, 'BUILTIN', builtin)
    monkeypatch.setattr(context_info, 'SETTINGS', types.SimpleNamespace(hasAddon=lambda addon, *a, **k: addon == 'script.globalsearch'))
    context_info.Match([], None, {'type': 'movies', 'movieid': None})
    assert len(builtin.run) == 1 and builtin.run[0].startswith('RunScript(script.globalsearch,searchstring=Some%20Film')


def test_the_disk_speed_test_runs(monkeypatch):
    """Utilities' disk speed test (script.io.benchmark): on 38f66b21 NameError."""
    import utilities
    builtin = Builtin13()
    monkeypatch.setattr(utilities, 'BUILTIN', builtin)
    monkeypatch.setattr(utilities, 'SETTINGS', types.SimpleNamespace(hasAddon=lambda addon, *a, **k: True))
    utilities.Utilities._runIOBench()
    assert len(builtin.run) == 1 and builtin.run[0].startswith('RunScript(script.io.benchmark,path=')


# === fix 14: rule 500's third option ==============================================================================

class PickDialog(object):
    """BaseRule.dialog: selectDialog answers `pick` (an index) and notes the header."""

    def __init__(self, pick):
        self.pick, self.headers = pick, []

    def selectDialog(self, items, header=None, preselect=None, useDetails=False, autoclose=0, multi=False, **kwargs):
        self.headers.append(header)
        self.items = items
        return self.pick

    def notificationDialog(self, *args, **kwargs):
        return None


@pytest.fixture
def rule500(monkeypatch):
    import rules
    monkeypatch.setattr(rules, 'SETTINGS', types.SimpleNamespace(getSettingInt=lambda k: {'Duration_Type': 1, 'Seek_Tolerance': 55}[k],
                                                                 getSettingBool=lambda k: True))
    monkeypatch.setattr(rules, 'LANGUAGE', LANGUAGE)
    return rules.DurationOptions()


def test_the_shortest_length_is_picked_from_its_list(rule500):
    """THE BUG. Picking 60 s stores 60. On 38f66b21 the option was toggled: 55 became False."""
    rule500.dialog = PickDialog(list(range(0, 900, 5)).index(60))
    assert rule500.onAction(2) == 60 and rule500.optionValues[2] == 60
    assert rule500.dialog.headers == [LANGUAGE(32233)]
    assert rule500.dialog.items[:3] == ['0', '5', '10']


def test_cancelling_keeps_the_shortest_length(rule500):
    rule500.dialog = PickDialog(None)
    assert rule500.onAction(2) == 55


def test_the_other_two_options_behave_as_before(rule500):
    """Behaviour pin (passes on 38f66b21 too): option 1 toggles its true/false, option 0 picks from its
    two lengths' kinds."""
    assert rule500.onAction(1) is False and rule500.onAction(1) is True
    rule500.dialog = PickDialog(0)
    assert rule500.onAction(0) == 0
