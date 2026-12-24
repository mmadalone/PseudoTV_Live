# -*- coding: utf-8 -*-
"""imports.82: a channel renamed while it plays carries on with its next show.

2026-12-24, on the TV: "Christmas TV" was renamed "X-Mas TV" while it played. IPTV Simple makes a
channel's address in Kodi from its name and its link (Channels.cpp GenerateChannelId), so the channel
got a new address and the old one was gone. When the show ended, Player._onChange asked Kodi to play
the address it had remembered from the tune; Kodi can't find it and tells Python nothing, and
_chkTransition (imports.47) repeated the same dead address every Playback_Timeout. The "Up next"
screen stayed, and giving up left it there too.

Now the address is checked against Kodi's channels before each use (address_helpers.current), a
channel that moved is found by its permanent id, and giving up closes the screen.

services.py can't be imported under the stubs, so its real methods are compiled out of the source
(kodi_faithful.compile_method) and run against FakeKodi: the channels Kodi has, PVR.GetChannels
answering only the properties asked for, and PlayMedia starting a show only when the address exists.
The guide entries' hidden payload is written and read by the real Globals._encodePlot/_decodePlot.
"""
import ast
import re
import types

import pytest

from kodi_faithful import compile_method, lib_constant, lib_source, method_node
from variables import Globals

try: import address_helpers as ah
except ImportError: ah = None                       # the code before imports.82: the behaviour tests must fail, not error

# This morning's channel: its permanent id, and its address in Kodi under each name.
CHID       = '3630302e4368726973746d6173205456@PseudoTV_Live'
OLD, NEW   = 117147083, 1251242171
OTHER_CHID = '3630332e4c617465204e696768742e3c@PseudoTV_Live'
OTHER      = 1291047203
TIMEOUT    = 90                                     # Playback_Timeout on the box
START      = 1798097741.0                           # 2026-12-24 08:35:41, when the show ended
SORRY      = 'text 32000'


def address(uid, media='tv', group='All%20channels@-1'):
    return 'pvr://channels/%s/%s/50002@pvr.iptvsimple_%d.pvr' % (media, group, uid)


def plot(chid):
    """A guide entry's description: a Custom channel's carries its id, an imported one is plain text."""
    return Globals._encodePlot('Plot', {'citem': {'id': chid, 'name': 'n'}, 'file': '/m/a.mkv'}) if chid else 'Plain text'


def channel(uid, label, now=None, next=None):
    return {'uid': uid, 'label': label, 'now': now, 'next': next}


REAL = object()                                     # FakeKodi.answer: from its channels, as Kodi


class Clock(object):
    def __init__(self, now): self.now = now
    def time(self): return self.now


class FakeKodi(object):
    """The channels Kodi has now, PVR.GetChannels, PlayMedia and the player's state."""

    def __init__(self, channels):
        self.channels, self.requests, self.commands = list(channels), [], []
        self.playing, self.busy, self.answer, self.on_read, self.rig = False, False, REAL, None, None
        self.refuse_start = False                   # a real stall: the address exists, nothing starts

    def sendJSON(self, param, delay=True):
        params = param['params']
        assert param['method'] == 'PVR.GetChannels' and params['channelgroupid'] == 'alltv'
        self.requests.append((tuple(params['properties']), delay))
        if self.on_read is not None: self.on_read()
        if self.answer is not REAL:
            if isinstance(self.answer, Exception): raise self.answer
            return self.answer
        rows = []
        for i, c in enumerate(self.channels):
            full = {'uniqueid': c['uid'], 'broadcastnow': {'plot': plot(c['now'])}, 'broadcastnext': {'plot': plot(c['next'])}}
            # as Kodi: a channel without a guide entry has no broadcastnow / broadcastnext
            row = {k: full[k] for k in params['properties'] if not (k.startswith('broadcast') and c[k[9:]] is False)}
            rows.append(dict(row, channelid=500 + i, label=c['label']))
        return {'result': {'channels': rows}}

    def executebuiltin(self, command):
        if command == 'Dialog.Close(all)': return   # the 'Up next' screen's own, before it shows
        self.commands.append(command)
        found = re.match(r'PlayMedia\(pvr://channels/tv/.+_(\d+)\.pvr\)$', command)
        uid   = int(found.group(1)) if found else None
        if uid in [c['uid'] for c in self.channels] and not self.refuse_start: self.start()

    def start(self):
        """Kodi starts a show: the player's real onPlayBackStarted, then what _onPlay does to the screen."""
        self.playing = True
        self.rig.player.onPlayBackStarted()
        self.rig.player.toggleBackground(False)

    def isBusyDialog(self): return self.busy


class Screen(object):
    """The 'Up next' screen (overlay.Background)."""
    def __init__(self, *args, **kwargs): self.shown, self.closed = 0, 0
    def show(self): self.shown += 1
    def close(self): self.closed += 1


PLAYER = ('_onChange', '_chkTransition', '_currentAddress', '_endTransition', 'toggleBackground', 'onPlayBackStarted',
          'onPlayBackEnded', 'onPlayBackError', 'log', 'notice')
RPC    = ('getPVRChannelUIDs', 'getPVRChannelsGuide')


class Rig(object):
    def __init__(self, channels, uid=OLD, chid=CHID, **playing):
        self.clock, self.kodi, self.lines, self.debug, self.notes, self.screens = Clock(START), FakeKodi(channels), [], [], [], []
        self.kodi.rig, self.actions = self, []
        rig, settings = self, {'Playback_Timeout': TIMEOUT, 'Seek_Tolerance': 55}

        def screen(*args, **kwargs):
            self.screens.append(Screen())
            return self.screens[-1]

        rpc = types.SimpleNamespace(sendJSON=self.kodi.sendJSON, getCallback=lambda item: self.unresolved)
        self.unresolved = None
        for name in RPC:
            if method_node('jsonrpc.py', 'JSONRPC', name): setattr(rpc, name, types.MethodType(compile_method('jsonrpc.py', 'JSONRPC', name), rpc))
        g = dict(time=self.clock, BUILTIN=self.kodi, Globals=Globals, Background=screen, BACKGROUND_XML='x', ADDON_PATH='p',
                 SETTINGS=types.SimpleNamespace(getSettingInt=settings.__getitem__, getSettingBool={'Overlay_Enable': True}.__getitem__),
                 DIALOG=types.SimpleNamespace(notificationDialog=lambda text, show=None: self.notes.append((text, show))),
                 LANGUAGE=lambda i: 'text %s' % i, RULES_ACTION_PLAYER_CHANGE='change',
                 TRANSITION_LOOP_THRESHOLD=lib_constant('constants.py', 'TRANSITION_LOOP_THRESHOLD'),
                 TRANSITION_MAX_RETRIES=lib_constant('constants.py', 'TRANSITION_MAX_RETRIES'),
                 xbmc=types.SimpleNamespace(LOGDEBUG=0, LOGINFO=1, LOGWARNING=2, LOGERROR=3),
                 log=lambda text, level=0: self.debug.append((text, level)), notice=self.lines.append, address_helpers=ah)

        class Player(object):
            pendingItem, background, overlay, enableOverlay, _play_started, _short_plays, _play_epoch = None, None, None, True, START - 1600, 0, 0
            _play_errors = 0
            jsonRPC = rpc
            service = types.SimpleNamespace(monitor=types.SimpleNamespace(isIdle=True))
            def isPlaying(self): return rig.kodi.playing
            def toggleOverlay(self, state): pass
            def _syncPlaystate(self, *args): pass
            def _runActions(self, *args, **kwargs): rig.actions.append(args[0])
            def _onError(self, playingItem): pass

        for name in PLAYER:
            if method_node('services.py', 'Player', name): setattr(Player, name, compile_method('services.py', 'Player', name, **g))
        self.player = Player()
        self.player.pendingItem = {}
        self.player.playingItem = dict({'isPseudoTV': True, 'isPlaylist': False, 'isfiller': False, 'mode': 'live', 'chid': chid,
                                        'citem': {'id': chid}, 'callback': address(uid)}, **playing)

    def show_ends(self):
        """The show reaches its end: the 'Up next' screen is already up, then Kodi says it ended."""
        self.player.toggleBackground(True)
        self.kodi.playing = False
        self.player.onPlayBackEnded()

    def wait(self, seconds=TIMEOUT):
        """The idle loop's ticks (every second) for that long."""
        for _ in range(int(seconds)):
            self.clock.now += 1
            self.player._chkTransition()

    @property
    def screen_up(self): return self.player.background is not None

    def opened(self): return [int(c.rsplit('_', 1)[1][:-5]) for c in self.kodi.commands]


def before(): return [channel(1, 'La Sexta'), channel(OTHER, 'Late Night', OTHER_CHID, OTHER_CHID), channel(OLD, 'Christmas TV', CHID, CHID)]
def after():  return [channel(1, 'La Sexta'), channel(OTHER, 'Late Night', OTHER_CHID, OTHER_CHID), channel(NEW, 'X-Mas TV', CHID, CHID)]
def without(): return before()[:2]


# ================================================================ a show ends
def test_a_channel_renamed_while_it_played_goes_on_with_its_next_show():
    """2026-12-24 08:35:41 with the real numbers. Before: the old address, and the screen stayed."""
    rig = Rig(after())
    rig.show_ends()
    assert rig.opened() == [NEW]                                 # at once: no wait
    assert rig.kodi.playing and not rig.screen_up
    assert rig.kodi.commands == ['PlayMedia(%s)' % address(NEW)]


def test_the_new_address_is_kept_for_the_next_show():
    rig = Rig(after())
    rig.show_ends()
    assert rig.player.playingItem['callback'] == address(NEW)


def test_an_ordinary_show_change_is_the_same_command_after_one_cheap_read():
    rig = Rig(before())
    rig.show_ends()
    assert rig.kodi.commands == ['PlayMedia(%s)' % address(OLD)] and rig.kodi.playing
    assert rig.kodi.requests == [(('uniqueid',), False)]         # numbers only, without the RPC_Delay pause
    assert rig.lines == []                                       # nothing in the log for an ordinary change


def test_the_channel_is_found_by_its_id_never_by_its_name():
    """The box has an imported channel and a Custom one with one name; the renamed channel's old name
    may also be taken by another channel meanwhile."""
    rig = Rig([channel(7, 'Christmas TV'), channel(8, 'Christmas TV', OTHER_CHID, OTHER_CHID)] + after())
    rig.show_ends()
    assert rig.opened() == [NEW]


def test_the_id_is_also_read_from_the_next_guide_entry():
    """Between two shows Kodi may have no entry on now for the channel, only the next one."""
    rig = Rig(without() + [channel(NEW, 'X-Mas TV', False, CHID)])
    rig.show_ends()
    assert rig.opened() == [NEW]


@pytest.mark.parametrize('answer', [None, {}, {'result': None}, {'result': {'channels': []}}, {'result': {'error': {'code': -32100}}},
                                    RuntimeError('no answer')], ids=['none', 'empty', 'no-result', 'no-channels', 'error', 'raises'])
def test_without_an_answer_from_kodi_the_remembered_address_is_used_as_before(answer):
    rig = Rig(before())
    rig.kodi.answer = answer
    rig.show_ends()
    assert rig.opened() == [OLD]


@pytest.mark.parametrize('callback', [address(OLD, 'radio'), 'plugin://plugin.video.pseudotv.imports/?mode=live&name=a', '/mnt/m/a.mkv',
                                      'pvr://guide/12/2026-12-24 13:55:00.epg', address(OLD)[:-4]])
def test_any_other_kind_of_address_is_left_alone_and_not_looked_up(callback):
    rig = Rig(after(), callback=callback)
    rig.show_ends()
    assert rig.kodi.commands == ['PlayMedia(%s)' % callback] and rig.kodi.requests == []


def test_what_is_not_pseudotv_is_left_alone():
    rig = Rig(after(), isPseudoTV=False)
    rig.show_ends()
    assert rig.opened() == [OLD] and rig.kodi.requests == []


def test_a_run_of_very_short_plays_still_waits_before_the_next_tune():
    """imports.47's loop-breaker keeps its cooldown; the tune it does afterwards uses the new address."""
    rig = Rig(after())
    rig.player._play_started, rig.player._short_plays = START - 5, 2
    rig.show_ends()
    assert rig.opened() == []
    rig.wait(TIMEOUT - 1)
    assert rig.opened() == []
    rig.wait(1)
    assert rig.opened() == [NEW]


def test_no_address_at_all_closes_the_screen():
    """The address was never known and can't be worked out: nothing will start, so the screen goes."""
    rig = Rig(before(), callback=None)
    rig.show_ends()
    assert rig.kodi.commands == [] and not rig.screen_up
    assert rig.lines == ['Player: next show: given up (no address to play); the screen is closed']
    assert rig.notes == []                                       # a one-off play that simply ended is no error


@pytest.mark.parametrize('known', [True, False], ids=['address-known', 'no-address'])
def test_what_the_viewer_starts_while_the_next_show_is_looked_up_wins(known):
    """The reads take a moment (the fallback lookup a second or more). Before, the worker then tuned the old
    channel over the viewer's choice; without an address it would now say that something went wrong."""
    rig = Rig(before())
    def zap():
        rig.kodi.playing = True
        rig.player.onPlayBackStarted()
    if known: rig.kodi.on_read = zap
    else:
        rig.player.playingItem['callback'] = None
        rig.player.jsonRPC.getCallback = lambda item: zap()
    rig.show_ends()
    assert rig.kodi.commands == [] and rig.notes == [] and not rig.screen_up
    assert rig.player.pendingItem['invoked'] == -1               # the net is not armed over it
    assert rig.actions == ['change']                             # the show that ended still runs its rules
    rig.kodi.playing = False
    rig.wait(2 * TIMEOUT)
    assert rig.kodi.commands == []


def test_a_player_that_still_says_playing_right_after_the_end_does_not_stop_the_next_show():
    """isPlaying() may lag behind the end; without a newer player event nothing else has started."""
    rig = Rig(before())
    rig.kodi.playing = True
    rig.player.onPlayBackEnded()
    assert rig.opened() == [OLD]


def test_another_player_event_with_nothing_playing_does_not_stop_the_next_show():
    """An error event right after the end moves the playback number too, but nothing else plays."""
    rig = Rig(before())
    rig.kodi.on_read = rig.player.onPlayBackError
    rig.show_ends()
    assert rig.opened() == [OLD]


# ================================================================ the safety net
def test_a_rename_that_reaches_kodi_during_the_wait_is_picked_up():
    rig = Rig(before())
    rig.kodi.refuse_start = True
    rig.show_ends()
    assert rig.opened() == [OLD]
    rig.kodi.channels, rig.kodi.refuse_start = after(), False
    rig.wait()
    assert rig.opened() == [OLD, NEW] and rig.kodi.playing and not rig.screen_up


def test_a_stalled_channel_is_retried_five_times_then_the_screen_closes():
    rig = Rig(before())
    rig.kodi.refuse_start = True
    rig.show_ends()
    rig.wait(5 * TIMEOUT)
    assert rig.opened() == [OLD] * 6 and rig.screen_up and rig.notes == []
    rig.wait()
    assert rig.opened() == [OLD] * 6 and not rig.screen_up       # before: the screen stayed
    assert rig.notes == [(SORRY, True)]                          # shown whatever 'Notify while playing' says
    rig.wait(3 * TIMEOUT)
    assert rig.opened() == [OLD] * 6 and len(rig.notes) == 1     # and that is the end of it


def test_a_channel_that_is_gone_is_given_up_after_one_wait():
    rig = Rig(without())
    rig.show_ends()
    rig.wait(TIMEOUT - 1)
    assert rig.screen_up and rig.notes == []                     # the guide may still be loading: one full wait
    rig.wait(1)
    assert not rig.screen_up and rig.notes == [(SORRY, True)]
    rig.wait(3 * TIMEOUT)
    assert rig.opened() == [OLD]                                 # never tuned again


def test_a_channel_back_within_the_wait_is_not_given_up():
    """A rename whose guide entries reach Kodi a little later than its channel."""
    rig = Rig(without() + [channel(NEW, 'X-Mas TV', False, False)])
    rig.show_ends()
    rig.kodi.channels = after()
    rig.wait()
    assert rig.opened() == [OLD, NEW] and rig.kodi.playing


def test_the_guide_read_failing_is_not_a_channel_that_is_gone():
    """The numbers were read, the guide entries were not: unknown, so the retries go on as before."""
    rig = Rig(without())
    rig.kodi.on_read = lambda: setattr(rig.kodi, 'answer', {} if len(rig.kodi.requests) % 2 == 0 else REAL)
    rig.show_ends()
    rig.wait()
    assert rig.opened() == [OLD, OLD] and rig.screen_up


@pytest.mark.parametrize('what', ['plays', 'disarmed'])
def test_a_show_that_starts_while_the_address_is_checked_is_left_alone(what):
    """The viewer zaps, or Kodi starts the show late, during the retry's own read."""
    rig = Rig(before())
    rig.kodi.refuse_start = True
    rig.show_ends()

    def start():
        if what == 'plays': rig.kodi.playing = True
        else: rig.player.onPlayBackStarted()
    rig.kodi.on_read = start
    rig.wait()
    assert rig.opened() == [OLD] and rig.notes == []


def test_the_viewers_own_tune_ends_the_retries():
    rig = Rig(without())
    rig.show_ends()
    rig.wait(30)
    rig.kodi.start()
    rig.wait(3 * TIMEOUT)
    assert rig.opened() == [OLD] and rig.notes == [] and not rig.screen_up


def test_nothing_is_read_while_the_safety_net_waits():
    rig = Rig(before())
    rig.kodi.refuse_start = True
    rig.show_ends()
    reads = len(rig.kodi.requests)
    rig.wait(TIMEOUT - 1)
    assert len(rig.kodi.requests) == reads


def test_a_disarmed_net_with_no_address_closes_the_screen():
    rig = Rig(before())
    rig.player.toggleBackground(True)
    rig.player.playingItem, rig.player.pendingItem = {}, {'invoked': START - TIMEOUT}
    rig.player._chkTransition()
    assert not rig.screen_up and rig.player.pendingItem['invoked'] == -1 and rig.notes == []


# ================================================================ the screen
def test_two_closes_at_the_same_moment_are_one_close():
    """The idle loop can give up while a show starts on another thread. Before, the second close met
    None ('NoneType' object has no attribute 'close')."""
    rig = Rig(before())
    rig.player.toggleBackground(True)
    screen = rig.screens[0]

    def close():
        screen.closed += 1
        if screen.closed == 1: rig.player.toggleBackground(False)
    screen.close = close
    rig.player.toggleBackground(False)
    assert screen.closed == 1 and rig.player.background is None


def test_a_close_that_overtakes_another_does_no_harm():
    """One thread has read the screen when another closes it completely. In _onPlay the error would end the
    worker before it knows the new show."""
    rig = Rig(before())
    rig.player.toggleBackground(True)
    screen, armed = rig.player.background, [True]

    def read(player):
        value = player.__dict__['screen']
        if armed:
            armed.clear()
            player.toggleBackground(False)                       # the other thread's whole close, after our read
        return value
    type(rig.player).background = property(read, lambda player, value: player.__dict__.__setitem__('screen', value))
    rig.player.__dict__['screen'] = rig.player.__dict__.pop('background')
    rig.player.toggleBackground(False)
    assert rig.player.background is None and screen.closed >= 1


# ================================================================ the log (debug logging is off on the box)
def test_the_log_says_that_the_address_changed():
    rig = Rig(after())
    rig.show_ends()
    assert rig.lines == ["Player: next show: the channel's address in Kodi changed (it was renamed): %d -> %d" % (OLD, NEW)]


def test_the_log_says_each_retry_and_the_end():
    rig = Rig(before())
    rig.kodi.refuse_start = True
    rig.show_ends()
    rig.wait(6 * TIMEOUT)
    assert rig.lines == ['Player: next show: nothing plays after %d s, tuning the channel (try %d of 5)' % (TIMEOUT, n) for n in range(1, 6)] \
                      + ['Player: next show: given up (nothing started after 5 more tries); the screen is closed']


def test_the_log_says_that_the_channel_is_gone():
    rig = Rig(without())
    rig.show_ends()
    rig.wait()
    assert rig.lines == ['Player: next show: given up (the channel is no longer in Kodi); the screen is closed']


# ================================================================ address_helpers on its own
def test_an_address_and_its_number():
    assert ah.channel_uid(address(OLD)) == OLD
    assert ah.with_uid(address(OLD), NEW) == address(NEW)
    assert ah.with_uid(address(OLD, group='PseudoTV%20Live%20%28imports%29@-1'), NEW) == address(NEW, group='PseudoTV%20Live%20%28imports%29@-1')


@pytest.mark.parametrize('value', [None, '', 5, {}, 'pvr://channels/tv/', 'pvr://channels/tv/All%20channels@-1/', address(OLD, 'radio')])
def test_what_is_not_a_tv_channels_address_has_no_number(value):
    assert ah.channel_uid(value) is None


@pytest.mark.parametrize('rows', [None, [], [None], [{}], [{'uniqueid': 5}], [{'uniqueid': None, 'broadcastnow': {'plot': plot(CHID)}}],
                                  [{'uniqueid': 5, 'broadcastnow': None, 'broadcastnext': {'plot': None}}], [{'uniqueid': 5, 'broadcastnow': {'plot': plot(OTHER_CHID)}}]])
def test_odd_channel_rows_name_no_channel(rows):
    assert ah.find_uid(rows, CHID, Globals._decodePlot) is None


def test_a_row_without_a_number_does_not_hide_the_channel():
    rows = [{'uniqueid': None, 'broadcastnow': {'plot': plot(CHID)}}, {'uniqueid': NEW, 'broadcastnow': {'plot': plot(CHID)}}]
    assert ah.find_uid(rows, CHID, Globals._decodePlot) == NEW


def test_a_first_read_without_channels_ends_the_check():
    """Kodi's TV part is restarting: nothing is known, so nothing more is asked and the address stays."""
    reads = []
    assert ah.current(address(OLD), CHID, lambda: [], lambda: reads.append(1) or [{'uniqueid': 5}], Globals._decodePlot) == (address(OLD), ah.SAME)
    assert reads == []


@pytest.mark.parametrize('chid', [None, '', 5])
def test_without_an_id_nothing_is_looked_up(chid):
    reads = []
    assert ah.current(address(OLD), chid, lambda: reads.append(1) or [], lambda: [], Globals._decodePlot) == (address(OLD), ah.SAME)
    assert reads == []


def test_address_helpers_is_a_plain_module():
    """Import-light, as the other *_helpers.py: the standard library and restart_helpers only."""
    tree = lib_source('address_helpers.py')[1]
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names <= {'re', 'restart_helpers'}


# ================================================================ wiring
def test_every_tune_of_the_next_show_checks_the_address_first():
    """Each PlayMedia in services.py comes after a _currentAddress in the same method."""
    tree, found = lib_source('services.py')[1], []
    for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
        for m in [n for n in cls.body if isinstance(n, ast.FunctionDef)]:
            calls  = [n for n in ast.walk(m) if isinstance(n, ast.Call)]
            tunes  = [c.lineno for c in calls if ast.unparse(c.func) == 'BUILTIN.executebuiltin' and 'PlayMedia' in ast.unparse(c)]
            checks = [c.lineno for c in calls if ast.unparse(c.func) == 'self._currentAddress']
            for line in tunes:
                found.append(m.name)
                assert checks and min(checks) < line, m.name
    assert found == ['_onChange', '_chkTransition']


def test_iptv_simples_rule_gives_the_real_numbers():
    """The cause, pinned: abs(hash(name + link)) as in IPTV Simple 21.10.2, 32-bit and signed."""
    def uid(name):
        quoted = name.replace(' ', '%20')
        link = ('plugin://plugin.video.pseudotv.imports/?mode=live&name=%s&chid=%s&vid={catchup-id}&now={lutc}&start={utc}&duration={duration}'
                '&stop={utcend}.pvr&_pseudotv_chid=%s') % (quoted, CHID.replace('@', '%40'), CHID.replace('@', '%40'))
        value = 0
        for byte in (name + link).encode('utf-8'): value = (value * 33 + byte) & 0xFFFFFFFF
        return abs(value - (1 << 32) if value >= 1 << 31 else value)
    assert (uid('Christmas TV'), uid('X-Mas TV')) == (OLD, NEW)
