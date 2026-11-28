# -*- coding: utf-8 -*-
"""imports.74, fixes 15-17: small behaviour fixes, and the checks every changed library file passes.

 15  default.py (upstream 7704c63d): opening the add-on from Kodi's add-ons menu shows the TV guide when
     the add-on has channels (or Kodi's PVR has TV channels), else Settings. The 'has.Channels' flag is
     stored as str(True) = 'True' (Properties.setHasChannels) and was compared with "true", so the
     add-on always opened Settings. The user chose this behaviour (plan, 28 November).
 16  kodi.py Settings._setSetting: a value is written unless Kodi already holds exactly it; only
     true/false compare without case. A change of capitals only ('Living room' -> 'Living Room') was
     dropped while the dashboard said "applied".
 17  rules.py HandleMethodOrder (upstream ce64bafa): Kodi's sort methods and orders are looked up once
     per interpreter (only a non-empty answer is kept), not 2-6 cache.db reads on every channel tune.
"""
import ast
import io
import os
import tokenize
import types

import pytest
import xbmc
import xbmcgui

import kodi_faithful
from kodi_faithful import ADDON_ID, FaithfulAddons, FaithfulWindows, install_windows
from test_imports69_importcfg_helpers import bitor_lines
from test_imports74_cache_expiry import no_thread_left  # noqa: F401


# === fix 15: the add-on's own launch ===================================================================

def launch_branch():
    """default.py's branch for a launch without a mode (Kodi's add-ons menu), compiled from the source
    with its real file name and line numbers."""
    text, tree = kodi_faithful.lib_source('default.py')
    found = [n for n in ast.walk(tree) if isinstance(n, ast.If) and ast.unparse(n.test) == "sysInfo.get('mode') is None"]
    assert len(found) == 1
    module = ast.Module(body=found[0].body, type_ignores=[])
    return compile(module, os.path.join(kodi_faithful.ADDON_LIB, 'default.py'), 'exec')


@pytest.fixture
def launch(monkeypatch):
    """Runs the branch with the real Globals over Window(10000) as Kodi keeps it (FaithfulWindows); the
    guide, Settings and Kodi's PVR condition are the rig's."""
    import variables
    import kodi
    windows = FaithfulWindows()
    install_windows(monkeypatch, windows, xbmcgui)
    opened, pvr, resolved = [], {'Pvr.HasTVChannels': False}, []
    monkeypatch.setattr(variables.Globals, '_openGuide', staticmethod(lambda *a, **k: opened.append('guide')))
    monkeypatch.setattr(variables.Globals, '_openSettings', staticmethod(lambda *a, **k: opened.append('settings')))
    monkeypatch.setattr(variables.xbmc, 'getCondVisibility', lambda condition: pvr.get(condition, False))
    code = launch_branch()

    def run():
        namespace = dict(Globals=variables.Globals, xbmcgui=xbmcgui, sys=types.SimpleNamespace(argv=['plugin://%s/' % ADDON_ID, '7', '']),
                         xbmcplugin=types.SimpleNamespace(setResolvedUrl=lambda *a: resolved.append(a)))
        exec(code, namespace)  # noqa: S102
        return opened[-1]
    props = kodi.Properties()
    return types.SimpleNamespace(run=run, props=props, pvr=pvr, windows=windows, resolved=resolved)


def test_with_channels_the_guide_opens(launch):
    """THE BUG. The service marks channels with Properties.setHasChannels() ('True'). On 38f66b21 the
    launch compared that with "true" and opened Settings."""
    launch.props.setHasChannels(True)
    assert launch.windows.get('%s.has.Channels' % ADDON_ID) == 'True'
    assert launch.run() == 'guide'
    assert launch.resolved and launch.resolved[0][1] is False      # the plugin call is answered first, as before


def test_with_pvr_channels_the_guide_opens(launch):
    """Upstream 7704c63d's fallback: the flag not set (yet), but Kodi's PVR has TV channels."""
    launch.pvr['Pvr.HasTVChannels'] = True
    assert launch.run() == 'guide'


@pytest.mark.parametrize('flag', [None, False])
def test_without_channels_settings_open(launch, flag):
    """Behaviour pin (passes on 38f66b21 too): no channels anywhere -> Settings."""
    if flag is not None: launch.props.setHasChannels(flag)
    assert launch.run() == 'settings'


def test_lower_case_true_still_opens_the_guide(launch):
    """Behaviour pin (passes on 38f66b21 too): a flag written as 'true' (by hand, another tool)."""
    launch.windows.Window(10000).setProperty('%s.has.Channels' % ADDON_ID, 'true')
    assert launch.run() == 'guide'


# === fix 16: settings saves keep a change of capitals ================================================

@pytest.fixture
def saves(monkeypatch):
    """The real Settings write helpers over one add-on handle as Kodi 21.3 keeps it (FaithfulAddon):
    `reg.saves` lists every save Kodi makes (each setter saves, changed or not)."""
    import kodi
    reg = FaithfulAddons(user={'Remote_NAME': 'Living room', 'ChannelBug_Color': 'FFFFFFFF',
                               'Enable_Autotuned_Channels': 'true', 'Autotune_Limit': '5'})
    handle = reg.Addon(ADDON_ID)
    settings = kodi.Settings.__new__(kodi.Settings)
    settings.getRealSettings = lambda id=ADDON_ID: handle
    settings.log = lambda msg, level=xbmc.LOGDEBUG: None
    return types.SimpleNamespace(settings=settings, reg=reg, handle=handle)


def test_a_change_of_capitals_is_saved(saves):
    """THE BUG (the dashboard's settings save goes through setSettingString). On 38f66b21 nothing was
    written: 'living room' == 'living room'."""
    saves.settings.setSettingString('Remote_NAME', 'Living Room')
    assert saves.handle.getSetting('Remote_NAME') == 'Living Room'
    assert len(saves.reg.saves) == 1


def test_a_change_of_capitals_through_setsetting_is_saved(saves):
    saves.settings.setSetting('ChannelBug_Color', 'ffffffff')
    assert saves.handle.getSetting('ChannelBug_Color') == 'ffffffff' and len(saves.reg.saves) == 1


@pytest.mark.parametrize('setter, value', [('setSettingString', 'Living room '), ('setSetting', ' Living room')])
def test_a_change_of_spaces_alone_is_saved(saves, setter, value):
    """Behaviour pin (passes on 38f66b21 too): values compare exactly, spaces included. Added after the
    review of the tests: a compare that ignored surrounding spaces (strip()) passed every other test, and
    would drop 'Living room ' -> 'Living room' while the dashboard said "applied", the kind of loss
    fix 16 ends for capitals."""
    getattr(saves.settings, setter)('Remote_NAME', value)
    assert saves.handle.getSetting('Remote_NAME') == value and len(saves.reg.saves) == 1


@pytest.mark.parametrize('value', [True, 'True', 'TRUE', 'true'])
def test_true_false_is_not_rewritten_for_its_capitals(saves, value):
    """Behaviour pin (passes on 38f66b21 too): Kodi holds 'true'; setSettingBool(True) (and any spelling
    through setSetting) is the same value, so nothing is written (each write rewrites settings.xml)."""
    if value is True: saves.settings.setSettingBool('Enable_Autotuned_Channels', value)
    else:             saves.settings.setSetting('Enable_Autotuned_Channels', value)
    assert saves.reg.saves == []


def test_an_unchanged_value_is_not_rewritten(saves):
    """Behaviour pin (passes on 38f66b21 too)."""
    saves.settings.setSettingString('Remote_NAME', 'Living room')
    saves.settings.setSettingInt('Autotune_Limit', 5)
    assert saves.reg.saves == []


def test_a_real_change_is_written(saves):
    """Behaviour pin (passes on 38f66b21 too)."""
    saves.settings.setSettingBool('Enable_Autotuned_Channels', False)
    saves.settings.setSettingInt('Autotune_Limit', 7)
    assert saves.handle.getSetting('Enable_Autotuned_Channels') == 'false'
    assert saves.handle.getSetting('Autotune_Limit') == '7' and len(saves.reg.saves) == 2


def test_the_true_false_rule_is_the_only_exception(saves):
    """Behaviour pin (passes on 38f66b21 too): the approved rule's one exception. When both texts are
    true/false (any capitals) they compare without case, whatever the setting's type; every other text
    compares exactly ('True!' is not true)."""
    saves.settings.setSettingString('Remote_NAME', 'true')          # 'Living room' -> 'true': written
    saves.settings.setSettingString('Remote_NAME', 'TRUE')          # true/false both: not rewritten
    saves.settings.setSettingString('Remote_NAME', 'True!')         # not true/false: exact, written
    assert saves.handle.getSetting('Remote_NAME') == 'True!' and len(saves.reg.saves) == 2


# === fix 17: the sort lists are looked up once =============================================================

class Enums(object):
    """rules.JSONRPC for HandleMethodOrder: getEnums answers from `answers` (a list per type, each call a
    NEW list as the cache's unpickling gives), noting every lookup."""

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def __call__(self, *args, **kwargs):
        return self

    def getEnums(self, id, type='', key='enums'):
        self.asked.append(type)
        queue = self.answers[type]
        return list(queue.pop(0) if len(queue) > 1 else queue[0])


METHODS = ['none', 'label', 'random', 'episode']
ORDERS  = ['ascending', 'descending']


@pytest.fixture
def sort_rule(monkeypatch):
    import rules
    monkeypatch.setattr(rules.HandleMethodOrder, '_sortMethods', None, raising=False)
    monkeypatch.setattr(rules.HandleMethodOrder, '_sortOrders', None, raising=False)

    def with_kodi(answers):
        enums = Enums(answers)
        monkeypatch.setattr(rules, 'JSONRPC', enums)
        return enums
    return types.SimpleNamespace(rules=rules, kodi=with_kodi)


def test_the_sort_lists_are_looked_up_once(sort_rule):
    """THE WASTE. Rules are built for every tune (RulesList) and copied for every dispatch: only the first
    one asks. On 38f66b21 each of these four asked twice."""
    enums = sort_rule.kodi({'method': [METHODS], 'order': [ORDERS]})
    first = sort_rule.rules.HandleMethodOrder()
    others = [sort_rule.rules.HandleMethodOrder(), first.copy(), first.copy().copy()]
    assert sorted(enums.asked) == ['method', 'order']
    for rule in [first] + others:
        assert rule.selectBoxOptions == [METHODS, ORDERS]


def test_a_failed_first_lookup_is_tried_again(sort_rule):
    """An empty answer (Kodi's error, see fix 7) is not kept: the next rule asks again, then it is kept."""
    enums = sort_rule.kodi({'method': [[], METHODS], 'order': [ORDERS]})
    assert sort_rule.rules.HandleMethodOrder().selectBoxOptions == [[], ORDERS]
    assert sort_rule.rules.HandleMethodOrder().selectBoxOptions == [METHODS, ORDERS]
    assert sort_rule.rules.HandleMethodOrder().selectBoxOptions == [METHODS, ORDERS]
    assert enums.asked == ['method', 'order', 'method']


def test_no_rule_can_change_the_shared_lists(sort_rule):
    """Behaviour pin (passes on 38f66b21 too): each rule gets its own list."""
    sort_rule.kodi({'method': [METHODS], 'order': [ORDERS]})
    first = sort_rule.rules.HandleMethodOrder()
    first.selectBoxOptions[0].append('changed')
    assert sort_rule.rules.HandleMethodOrder().selectBoxOptions[0] == METHODS


# === every changed library file ==========================================================================

CHANGED = ['builder.py', 'cache.py', 'context_create.py', 'context_info.py', 'context_record.py', 'default.py',
           'jsonrpc.py', 'kodi.py', 'manager.py', 'overlay.py', 'rules.py', 'utilities.py']

# The '|' operators already there before imports.74 (reviewed: bool | bool flag reads in each file's
# Service helper); imports.74 adds none (test_imports69's scanner, the imports.69-.73 practice).
BITOR_BEFORE = {
    'cache.py': [
        'if (self.monitor.waitForAbort(CPU_CYCLE) | self._interrupt()): return True',
        "return (Globals._getProperty('%s.pendingShutdown'%(ADDON_ID),False) | Globals._getProperty('%s.pendingRestart'%(ADDON_ID),False) | Globals._getProperty('%s.pendingInterrupt'%(ADDON_ID),False))",
        "return (Globals._getProperty('%s.pendingShutdown'%(ADDON_ID),False) | Globals._getProperty('%s.pendingRestart'%(ADDON_ID),False) | Globals._getProperty('%s.pendingInterrupt'%(ADDON_ID),False))",
        "return (self.monitor.abortRequested() | (Globals._getProperty('%s.pendingShutdown'%(ADDON_ID),False)))",
        "return (self.monitor.waitForAbort(wait) | (Globals._getProperty('%s.pendingShutdown'%(ADDON_ID),False)))"],
    'jsonrpc.py': [
        'if (self.monitor.waitForAbort(CPU_CYCLE) | self._interrupt()): return True',
        'return (PROPERTIES.isPendingShutdown() | PROPERTIES.isPendingRestart() | PROPERTIES.isPendingInterrupt())',
        'return (PROPERTIES.isPendingShutdown() | PROPERTIES.isPendingRestart() | PROPERTIES.isPendingInterrupt())',
        'return (self.monitor.waitForAbort(wait) | PROPERTIES.isPendingShutdown())'],
}


@pytest.mark.parametrize('name', CHANGED)
def test_the_changed_files_parse_as_python_38(name):
    ast.parse(kodi_faithful.lib_source(name)[0], feature_version=(3, 8))


@pytest.mark.parametrize('name', CHANGED)
def test_no_new_bitor_in_the_changed_files(name):
    assert bitor_lines(kodi_faithful.lib_source(name)[0]) == sorted(BITOR_BEFORE.get(name, []))


def parenthesised_with_lines(text):
    """The lines of `with (<item> as <name>, ...):` groups: Python 3.9+ syntax (Python 3.8 reads the `(` as
    the start of one expression, and an `as` inside it is a SyntaxError). ast.parse with
    feature_version=(3, 8) lets such a group through (best effort, see test_imports60_playstate_glue), and
    so does ruff 0.15 with the repo's py38 target: a deliberate break in imports.74 showed both."""
    skip = (tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT)
    tokens = [t for t in tokenize.generate_tokens(io.StringIO(text).readline) if t.type not in skip]
    found = []
    for idx, tok in enumerate(tokens[:-1]):
        if not (tok.type == tokenize.NAME and tok.string == 'with' and tokens[idx + 1].string == '('): continue
        depth = 0
        for inner in tokens[idx + 1:]:
            if inner.type == tokenize.OP and inner.string in ('(', '[', '{'): depth += 1
            elif inner.type == tokenize.OP and inner.string in (')', ']', '}'):
                depth -= 1
                if depth == 0: break
            elif depth == 1 and inner.type == tokenize.NAME and inner.string == 'as':
                found.append(tok.start[0])
                break
    return found


def test_the_with_scanner_finds_only_the_new_form():
    """The scanner itself: the 3.9+ group is found (on one line or several); the 3.8 forms (a parenthesised
    expression before `as`, several items without parentheses) are not."""
    assert parenthesised_with_lines("with (open('a') as fa, open('b') as fb):\n    pass\n") == [1]
    assert parenthesised_with_lines("x = 1\nwith (\n    open('a') as fa):\n    pass\n") == [2]
    assert parenthesised_with_lines("with (open('a')) as fa, open('b') as fb:\n    pass\n") == []
    assert parenthesised_with_lines("with open('a') as fa:\n    y = (fa, 'as')\n") == []


@pytest.mark.parametrize('name', CHANGED)
def test_no_parenthesised_with_in_the_changed_files(name):
    """Python 3.8 syntax beyond ast's best effort (added by the deliberate breaks, see the scanner)."""
    assert parenthesised_with_lines(kodi_faithful.lib_source(name)[0]) == []


@pytest.mark.parametrize('name', CHANGED)
def test_every_imports74_change_is_marked(name):
    """Each changed file carries the release's comment marker (the imports.70-.73 practice)."""
    assert 'imports.74' in kodi_faithful.lib_source(name)[0]
