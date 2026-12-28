# -*- coding: utf-8 -*-
"""imports.84: Up next on live TV.

Your own channels had the card only: its check runs in Player._onIdle, which Monitor._chkIdle calls while one of them
plays. Now the other branch of that loop asks Player._chkLiveOnNext about once a second. It reads Kodi's own time left
(PVR.EpgEventRemainingTime: the guide's end by the clock, allowing for a pause; measured on three live channels on
2026-12-28) and shows the card once, 5 minutes before the guide's end (a quarter of a show
shorter than 20 minutes), silently, with the channel logo when the show has no picture (the user's choices).

  - onnext_helpers' live rules, run directly;
  - the real Player._chkLiveOnNext and _showLiveOnNext, compiled out of services.py, on a small fake player;
  - the real overlay.LiveOnNext in test_imports64's rig, its calls played back on Kodi's drawing rules
    (test_imports83's `play`);
  - your own channels: the card's code moved, the loop's other branch unchanged.
"""
import ast
import calendar
import threading
import types

import pytest

import kodi_faithful as kf
import onnext_helpers as oh
import restart_helpers as rh
import test_imports64_upnext as up
import test_imports83_empty_square as sq
from test_imports64_upnext import PROP, madrid  # noqa: F401  (madrid is a fixture)
from test_imports83_empty_square import FRAME, play

BACK, LOGO, PICTURE = '/media/colors/black.png', 'image://logo/', 'image://next/'
START = '2026-12-28 16:20:00'                                        # UTC: 17:20 in Madrid
NEXT  = calendar.timegm((2026, 12, 28, 16, 20, 0))
TEXT  = "[B]You're Watching:[/B] Tras la línea enemiga on AXN[CR][B]Next[/B] [B]@ 17:20: John Q[/B]"


def details(**changes):
    """PVR.GetChannelDetails of a live channel, as Kodi answered on 2026-12-28 (the fields the card reads)."""
    found = {'channelid': 25, 'label': 'AXN', 'icon': LOGO,
             'broadcastnow': {'broadcastid': 900, 'title': 'Tras la línea enemiga', 'endtime': START, 'plot': 'A film.'},
             'broadcastnext': {'broadcastid': 901, 'title': 'John Q', 'starttime': START, 'thumbnail': ''}}
    for key, value in changes.items():
        if isinstance(value, dict): found[key] = dict(found[key], **value)
        else: found[key] = value
    return found


# ================================================================ when

def test_the_users_choices():
    """2026-12-28: 5 minutes before the end, a quarter of a show shorter than 20 minutes; as on the own channels, not
    within about 6 s of a button and up for 30 s; in both card modes."""
    assert (oh.LIVE_LEAD_S, oh.LIVE_LEAD_PARTS, oh.LIVE_MIN_LEFT_S, oh.LIVE_SETTLE_S, oh.LIVE_QUIET_S) == (300, 4, 30, 10, 6)
    assert oh.CARD_MODES == (1, 2)


@pytest.mark.parametrize('label, value', [('561', 561), (' 0 ', 0), ('', None), (None, None), ('09:21', None), ('-3', -3)])
def test_seconds(label, value):
    assert oh.seconds(label) == value


@pytest.mark.parametrize('minutes, lead', [(5, 75), (10, 150), (19, 285), (20, 300), (60, 300), (260, 300)])
def test_the_lead_is_5_minutes_or_a_quarter(minutes, lead):
    assert oh.live_lead(minutes * 60) == lead


def shown_at(length, start=0, track=None, epoch=1, shift=lambda t: 0, until=None):
    """The seconds into the show at which the card is due, ticking once a second from `start` (the zap)."""
    due_at = []
    for t in range(start, until or length + 1):
        track, due = oh.live_step(track, epoch, 1000.0 + t, length - t + shift(t), length)
        if due:
            due_at.append(t)
            track = dict(track, done=True)
    return due_at


@pytest.mark.parametrize('minutes', [10, 25, 60, 260])
def test_once_per_show_at_the_lead(minutes):
    length = minutes * 60
    assert shown_at(length) == [length - oh.live_lead(length)]


def test_a_zap_into_the_last_minutes():
    assert shown_at(3600, start=3400) == [3400 + oh.LIVE_SETTLE_S]     # after the settle time
    assert shown_at(3600, start=3565) == []                            # too late: less than 30 s would be left
    assert shown_at(3600, start=3560) == [3570]                        # exactly 30 s left


def test_a_very_short_show_gets_no_card():
    assert shown_at(100) == []


def test_a_pause_moves_the_card():
    """Kodi's time left follows the picture: paused for 2 minutes, the card comes 2 minutes later."""
    paused = lambda t: min(max(t - 1000, 0), 120)                     # noqa: E731
    assert shown_at(3600, shift=paused, until=3700) == [3600 - 300 + 120]


def test_a_guide_that_moves_the_end_re_arms_it():
    moved = lambda t: 900 if t >= 3400 else 0                         # noqa: E731  (at 3400 the end moves 15 min later)
    assert shown_at(3600, shift=moved, until=4500) == [3300, 4200]


def test_the_next_show_gets_its_own_card():
    track, due_at = None, []
    for t in range(0, 7200):
        track, due = oh.live_step(track, 1, float(t), 3600 - t % 3600, 3600)
        if due:
            due_at.append(t)
            track = dict(track, done=True)
    assert due_at == [3300, 6900]


@pytest.mark.parametrize('left, length', [(None, None), (None, 3600), (100, None), (0, 0), (100, 0), (100, -5)])
@pytest.mark.parametrize('done', [False, True])
def test_without_a_guide_nothing_is_due_or_re_armed(left, length, done):
    track = {'epoch': 1, 'since': 0.0, 'done': done}
    assert oh.live_step(track, 1, 100.0, left, length) == (track, False)


def test_a_new_playback_starts_over():
    old = {'epoch': 1, 'since': 0.0, 'done': True}
    assert oh.live_step(old, 2, 500.0, 100, 3600) == ({'epoch': 2, 'since': 500.0, 'done': False}, False)


def test_the_track_is_never_changed_in_place():
    track = {'epoch': 1, 'since': 0.0, 'done': True}
    new, _due = oh.live_step(track, 1, 50.0, 2000, 3600)
    assert track['done'] and not new['done']


# ================================================================ what

def test_live_card():
    assert oh.live_card(details(broadcastnext={'thumbnail': PICTURE}), rh.epg_utc_to_epoch, NEXT) == {
        'key': (25, 900, START), 'channel': 'AXN', 'title': 'Tras la línea enemiga', 'next': 'John Q', 'start': NEXT,
        'picture': PICTURE, 'logo': LOGO}


@pytest.mark.parametrize('bad', [None, {}, {'broadcastnow': {}}, details(broadcastnext=None), details(broadcastnow=None),
                                 details(broadcastnext={'title': ''}), details(broadcastnext={'title': '  '}),
                                 details(broadcastnext={'starttime': ''}), details(broadcastnext={'starttime': 'soon'})])
def test_no_next_show_no_card(bad):
    assert oh.live_card(bad, rh.epg_utc_to_epoch, NEXT) is None


@pytest.mark.parametrize('end, card', [(0, True), (-60, True), (1, False), (3600, False)])
def test_a_guide_that_has_just_moved_on_gets_no_card(end, card):
    """The tick measured the film's last minutes; by the time of the read the guide is at the next show already."""
    assert (oh.live_card(details(), rh.epg_utc_to_epoch, NEXT - end) is not None) is card


def test_an_end_kodi_cannot_say_no_card():
    assert oh.live_card(details(broadcastnow={'endtime': ''}), rh.epg_utc_to_epoch, NEXT) is None


def test_odd_values_are_harmless():
    card = oh.live_card(details(icon=None, broadcastnow={'title': None}, broadcastnext={'thumbnail': None}), rh.epg_utc_to_epoch, NEXT)
    assert (card['title'], card['picture'], card['logo']) == ('AXN', '', '')


def test_live_content():
    assert oh.live_content(1, 'T', PICTURE, LOGO) == (('shadow', 'text'), {'shadow': 'T', 'text': 'T'})
    names, content = oh.live_content(2, 'T', '', LOGO)
    assert names == ('frame', 'back', 'logo', 'shadow', 'text') and content == {'logo': LOGO, 'shadow': 'T', 'text': 'T'}
    names, content = oh.live_content(2, 'T', PICTURE, LOGO)
    assert names == oh.LIVE_NAMES and names.index('art') > names.index('logo') and content['art'] == PICTURE


# ================================================================ the check and its worker (the real services.Player code)

class Xbmc(object):
    LOGDEBUG, LOGERROR = kf.KODI_LOG['LOGDEBUG'], kf.KODI_LOG['LOGERROR']

    def __init__(self):
        self.on = {'Pvr.IsPlayingTv': True, 'Pvr.IsPlayingEpgTag': False, rh.WINDOW_READY: True}
        self.labels = {'PVR.EpgEventRemainingTime(secs)': '250', 'PVR.EpgEventDuration(secs)': '3600'}
        self.asked, self.error = [], None

    def getCondVisibility(self, cond):
        self.asked.append(cond)
        if self.error: raise self.error
        return self.on[cond]

    def getInfoLabel(self, label):
        self.asked.append(label)
        return self.labels[label]


class Player(object):
    """The parts of services.Player the two methods use; the methods themselves are the real ones."""

    def __init__(self, **values):
        self.enableOverlay, self.OnNextMode, self._play_epoch = True, 2, 7
        self._liveNextTrack, self._liveNextShown, self._liveNextLock = None, (), threading.Lock()
        self.__dict__.update(values)
        self.xbmc, self.clock, self.idle, self.logs, self.runs, self.cards = Xbmc(), 100.0, 60, [], [], []
        self.item, self.answer, self.reads, self.shows, self.while_up = {'type': 'channel', 'id': 25}, details(), [], True, None
        self.jsonRPC = types.SimpleNamespace(getPlayerItemRef=lambda: self.item, getPVRChannelInfo=self._read)
        player = self

        class Card(object):
            def __init__(self, given): assert given is player
            def run(self, mode, card, epoch):
                player.cards.append((mode, card, epoch))
                if player.while_up: player.while_up()
                return player.shows

        shared = dict(xbmc=self.xbmc, onnext_helpers=oh, restart_helpers=rh, time=types.SimpleNamespace(monotonic=lambda: self.clock, time=lambda: NEXT - 250 + self.clock - 100),
                      BUILTIN=types.SimpleNamespace(getIdle=lambda: self.idle), LiveOnNext=Card,
                      Globals=types.SimpleNamespace(_decodePlot=lambda plot: plot if isinstance(plot, dict) else {}))
        self._chk  = kf.compile_method('services.py', 'Player', '_chkLiveOnNext', **shared)
        self._work = kf.compile_method('services.py', 'Player', '_showLiveOnNext', **shared)
        self.latest = []

    def _read(self, channelid, properties):
        self.reads.append((channelid, properties))
        if isinstance(self.answer, Exception): raise self.answer
        return self.answer

    def log(self, msg, level=0): self.logs.append((msg, level))
    def _showLiveOnNext(self, epoch, latest):
        self.runs.append(epoch)
        self.latest.append(latest)

    def _show(self, given, epoch, latest=NEXT): return self._work(given, epoch, latest)

    def tick(self, seconds=1):
        self.clock += seconds
        self._chk(self)

    def settle(self):
        self.tick()
        self.tick(oh.LIVE_SETTLE_S)
        return self


def test_the_card_is_asked_for_once():
    p = Player().settle()
    assert p.runs == [7]
    for _ in range(30): p.tick()
    assert p.runs == [7] and p.logs == []


@pytest.mark.parametrize('change', [
    lambda p: setattr(p, 'enableOverlay', False), lambda p: setattr(p, 'OnNextMode', 0), lambda p: setattr(p, 'OnNextMode', 3),
    lambda p: setattr(p, 'OnNextMode', 4), lambda p: p.xbmc.on.update({'Pvr.IsPlayingTv': False}),
    lambda p: p.xbmc.on.update({'Pvr.IsPlayingEpgTag': True}),
    lambda p: p.xbmc.labels.update({'PVR.EpgEventRemainingTime(secs)': '', 'PVR.EpgEventDuration(secs)': ''}),
    lambda p: p.xbmc.labels.update({'PVR.EpgEventRemainingTime(secs)': '0', 'PVR.EpgEventDuration(secs)': '0'}),
    lambda p: p.xbmc.labels.update({'PVR.EpgEventRemainingTime(secs)': '301'}),
], ids=['overlay off', 'Up next off', 'info screen', 'Up Next service', 'not live TV or radio', 'a replay', 'no guide', 'no picture yet', 'too early'])
def test_no_card_when(change):
    p = Player()
    change(p)
    p.settle()
    for _ in range(5): p.tick()
    assert p.runs == [] and p.logs == []


@pytest.mark.parametrize('block, clear', [
    (lambda p: p.xbmc.on.update({rh.WINDOW_READY: False}), lambda p: p.xbmc.on.update({rh.WINDOW_READY: True})),
    (lambda p: setattr(p, 'idle', oh.LIVE_QUIET_S - 1), lambda p: setattr(p, 'idle', oh.LIVE_QUIET_S)),
], ids=['a menu, the channel info, a pause or the RESTART pop-up', 'a button was just pressed'])
def test_the_card_waits_its_turn(block, clear):
    p = Player()
    block(p)
    p.settle()
    p.tick()
    assert p.runs == []
    clear(p)
    p.tick()
    assert p.runs == [7]


def test_window_ready_covers_the_cases_the_plan_names():
    for part in ('Window.IsActive(fullscreenvideo)', 'Player.Playing', '!Player.ShowInfo', '!Player.ChannelPreviewActive',
                 '!System.HasActiveModalDialog'):
        assert part in rh.WINDOW_READY


def test_the_worker_is_told_when_the_show_is_over_at_the_latest():
    p = Player().settle()                                            # 250 s left at the tick's clock
    assert p.latest == [NEXT - 250 + (p.clock - 100) + 250 + oh.LIVE_SLACK_S]


@pytest.mark.parametrize('mode', [1, 2])
def test_both_card_modes_from_the_tick_to_the_card(mode):
    p = Player(OnNextMode=mode).settle()
    p._work(p, p.runs[0], p.latest[0])
    assert [c[0] for c in p.cards] == [mode]


def test_a_zap_starts_over():
    p = Player().settle()
    p._play_epoch = 8
    p.tick()
    p.tick(oh.LIVE_SETTLE_S - 1)
    assert p.runs == [7]
    p.tick()
    assert p.runs == [7, 8]


def test_a_playback_that_starts_during_the_reads_ends_the_tick():
    p = Player().settle()
    track = p._liveNextTrack
    p.xbmc.getInfoLabel = lambda label: setattr(p, '_play_epoch', 9) or '250'
    p.tick()
    assert p._liveNextTrack is track and p.runs == [7]


def test_the_window_is_read_only_when_a_card_is_due():
    p = Player()
    p.xbmc.labels['PVR.EpgEventRemainingTime(secs)'] = '2000'
    p.settle()
    assert rh.WINDOW_READY not in p.xbmc.asked and len(p.xbmc.asked) == 8


@pytest.mark.parametrize('first', [0, 1], ids=['at its first tick', 'later'])
def test_a_failing_tick_is_logged_once_per_playback(first):
    p = Player()
    for _ in range(first): p.tick()
    p.xbmc.error = RuntimeError('Kodi went away')
    for _ in range(20): p.tick()
    assert p.logs == [('_chkLiveOnNext, failed: Kodi went away', Xbmc.LOGERROR)]
    p.xbmc.error = None
    p.settle()
    assert p.runs == []                                              # no card on this playback any more
    p._play_epoch = 8
    p.settle()
    assert p.runs == [8] and len(p.logs) == 1                        # the next one is fine again


def test_the_worker_shows_the_card():
    p = Player()
    p._show(p, 7)
    [(mode, card, epoch)] = p.cards
    assert (mode, epoch, card['next']) == (2, 7, 'John Q') and p.reads == [(25, ('broadcastnow', 'broadcastnext', 'icon'))]
    assert p._liveNextShown == ((25, 900, START),)
    p._play_epoch = 8                                                # the stream started again: the same show
    p._show(p, 8)
    assert len(p.cards) == 1
    p.answer = details(broadcastnow={'endtime': '2026-12-28 16:35:00'})   # its end moved
    p._show(p, 8, NEXT + 900)
    assert len(p.cards) == 2


def test_zapping_back_and_forth_shows_each_card_once():
    p = Player()
    other = details(channelid=26, broadcastnow={'broadcastid': 950})
    for _ in range(3):
        for p.answer in (details(), other): p._show(p, 7)
    assert [c[1]['key'][0] for c in p.cards] == [25, 26]
    for n in range(oh.LIVE_REMEMBER + 5):                            # the memory stays small
        p.answer = details(channelid=100 + n)
        p._show(p, 7)
    assert len(p._liveNextShown) == oh.LIVE_REMEMBER and p._liveNextShown[-1][0] == 100 + n


def test_one_live_card_at_a_time():
    p = Player()
    def second():
        p.while_up, p.answer = None, details(broadcastnow={'broadcastid': 999})
        p._show(p, 7)
    p.while_up = second
    p._show(p, 7)
    assert len(p.cards) == 1 and p._liveNextShown == ((25, 900, START),)
    p._show(p, 7)                                                    # the lock is free again
    assert len(p.cards) == 2


@pytest.mark.parametrize('answer', [RuntimeError('no JSON-RPC'), {}], ids=['an error', 'no answer'])
def test_the_lock_is_always_given_back(answer):
    p = Player()
    p.answer = answer
    p._show(p, 7)
    assert not p._liveNextLock.locked()


def test_a_card_that_did_not_show_is_not_remembered():
    p = Player()
    p.shows = False
    p._show(p, 7)
    assert len(p.cards) == 1 and p._liveNextShown == ()


@pytest.mark.parametrize('change', [
    lambda p: setattr(p, 'item', {'type': 'unknown', 'id': 900}), lambda p: setattr(p, 'item', {}),
    lambda p: setattr(p, 'answer', {}), lambda p: setattr(p, 'answer', details(broadcastnext={'title': ''})),
    lambda p: setattr(p, 'answer', details(broadcastnow={'plot': {'citem': {'id': 'abc@PseudoTV_Live'}}})),
    lambda p: setattr(p, '_play_epoch', 8),
], ids=['a replay', 'nothing', 'no answer', 'no next show', 'one of your own channels', 'another playback by now'])
def test_the_worker_shows_nothing_for(change):
    p = Player()
    change(p)
    p._show(p, 7)
    assert p.cards == [] and p.logs == []


def test_a_failed_guide_read_is_logged():
    p = Player()
    p.answer = RuntimeError('no JSON-RPC')
    p._show(p, 7)
    assert p.cards == [] and p.logs == [('_showLiveOnNext, failed: no JSON-RPC', Xbmc.LOGERROR)]


# ================================================================ the card on screen (the real overlay.LiveOnNext)

class LiveRig(sq.ListRig):
    def __init__(self, card=None, **kwargs):
        self.playing_tv = True
        sq.ListRig.__init__(self, **kwargs)
        self.card = card or oh.live_card(details(), rh.epg_utc_to_epoch, NEXT)
        self.live = self.ns['LiveOnNext'](self.player)
        self.live.window = self.windows[12005]

    def namespace(self):
        ns = sq.ListRig.namespace(self)
        ns['xbmc'].getCondVisibility = lambda cond: {'Pvr.IsPlayingTv': self.playing_tv}[cond]
        ns['LOGO_COLOR'] = '/media/logo.png'
        return ns

    def run(self, mode=2, epoch=7): return self.live.run(mode, self.card, epoch)


def _card(picture='', **changes): return oh.live_card(details(broadcastnext={'thumbnail': picture}, **changes), rh.epg_utc_to_epoch, NEXT)


def _parts(shown): return [content for _i, (content, _drawn) in sorted(shown.items())]


@pytest.mark.parametrize('mode, picture, parts', [
    (2, '', [FRAME, BACK, LOGO, TEXT, TEXT]), (2, PICTURE, [FRAME, BACK, LOGO, PICTURE, TEXT, TEXT]), (1, PICTURE, [TEXT, TEXT])],
    ids=['the logo', 'the picture over the logo', 'text mode'])
@pytest.mark.parametrize('redraw', ['all', None])
def test_the_live_card_from_start_to_clean_up(madrid, mode, picture, parts, redraw):  # noqa: F811
    rig = LiveRig(_card(picture))
    assert rig.run(mode) is True
    frames = play(rig.listed, redraw)
    assert all(_parts(shown) == parts for _t, _p, shown in frames if shown)      # always whole, bottom to top
    on = [t for t, prop, _s in frames if prop == 'true']
    drawn = [t for t, _p, shown in frames if shown]
    assert 160 <= drawn[0] - on[0] <= 200 and 29500 <= on[-1] - on[0] <= 30500
    assert 200 <= drawn[-1] - on[-1] <= 280                          # the fade-out, whole
    assert rig.video.controls == [] and rig.prop == 'false' and rig.live._onNextControls == {}
    assert rig.calls['sfx'] == []                                    # silent on live TV
    assert rig.threads == []                                         # its caller's thread does it all


def test_no_logo_either_falls_back_to_the_add_ons(madrid):  # noqa: F811
    rig = LiveRig(_card(icon=''))
    rig.run()
    assert '/media/logo.png' in [c[2] for c in rig.listed if c[0] == 'content']


def test_the_logo_keeps_its_shape_and_lies_where_the_picture_lies(madrid):  # noqa: F811
    rig = LiveRig(_card(PICTURE))
    rig.run()
    frame, back, logo, art, _shadow, _text = rig.video.added
    assert back.args[:4] == logo.args[:4] == art.args[:4] == (218, 662, 230, 125) and frame.args[:4] == (213, 657, 240, 135)
    assert (back.kwargs, logo.kwargs, art.kwargs) == ({'aspectRatio': 0}, {'aspectRatio': 2}, {'aspectRatio': 1})
    assert back.diffuse == '0xB3FFFFFF'


@pytest.mark.parametrize('change, reason', [
    (lambda rig: setattr(rig, 'idle', 0), 'button'), (lambda rig: setattr(rig.player, '_play_epoch', 8), 'playback changed'),
    (lambda rig: setattr(rig, 'playing_tv', False), 'not playing')])
def test_it_goes_at_once_when(madrid, change, reason):  # noqa: F811
    rig = LiveRig()
    rig.on_wait = lambda: change(rig) if rig.prop == 'true' and rig.clock > 3 else None
    assert rig.run() is True
    assert 'LiveOnNext: toggleOnNext, hidden, %s' % reason in rig.logs and rig.clock < 4
    assert rig.video.controls == []


def test_a_zap_while_it_is_being_made_shows_nothing(madrid):  # noqa: F811
    rig = LiveRig()
    rig.on_wait = lambda: setattr(rig.player, '_play_epoch', 8)
    assert rig.run() is False
    assert ('property', PROP, 'true') not in rig.listed and rig.video.controls == []


def test_live_to_your_own_channel_and_back(madrid):  # noqa: F811
    """A zap to an own channel while the live card is up, its overlay opening at once: the live card goes, nothing
    of it stays, the overlay's own (hidden) card is untouched."""
    rig = LiveRig(mode=2)
    def zap():
        if rig.prop == 'true' and rig.player._play_epoch == 7:
            rig.player._play_epoch = 8
            rig.overlay.open()
    rig.on_wait = zap
    assert rig.run() is True
    assert [c in rig.video.controls for c in rig.overlay._onNextControls.values()] == [True] * 4 and len(rig.video.controls) == 4
    assert rig.prop == 'false'
    rig.on_wait = None
    rig.show()                                                       # the own channel's card still works
    assert rig.calls['sfx'] == ['/media/sfx/bing.wav']


def test_at_a_quit_or_an_update_it_goes_at_once_and_leaves_nothing(madrid):  # noqa: F811
    """Kodi keeps a script's controls on its own windows after the script ends (Window.cpp:163-172): left there, the
    next card would draw them again."""
    rig = LiveRig()
    rig.on_wait = lambda: setattr(rig, 'stop', True) if rig.prop == 'true' else None
    assert rig.run() is True
    assert rig.video.controls == [] and rig.prop == 'false' and rig.clock < 1


@pytest.mark.parametrize('position, at', [('', (213, 657)), ('(100,200)', (100, 200))])
def test_it_uses_the_cards_position_setting(madrid, position, at):  # noqa: F811
    rig = LiveRig(position=position)
    rig.run()
    assert rig.video.added[0].args[:2] == at


def test_an_error_with_the_card_up_takes_it_away(madrid):  # noqa: F811
    rig = LiveRig()
    def boom(): raise RuntimeError('boom')
    rig.ns['BUILTIN'].getIdle = lambda calls=[]: calls.append(1) or (10 if len(calls) == 1 else boom())   # noqa: B006
    assert rig.run() is True
    assert rig.video.controls == [] and rig.prop == 'false'
    assert any('_waitOnNext, failed! boom' in m and level == 4 for m, level in rig.levels)


def test_no_time_for_the_next_show_no_card():
    rig = LiveRig(dict(_card(), start=0))
    assert rig.run() is False and rig.listed == []


# ================================================================ where it is called from; your own channels

def _chk_idle():
    chk = up._method(up.S_TREE, 'Monitor', '_chkIdle')
    [branch] = [n for n in ast.walk(chk) if isinstance(n, ast.If) and ast.unparse(n.test) == 'self.player.isPlayingPseudoTV()']
    return [ast.unparse(s) for s in branch.body], [ast.unparse(s) for s in branch.orelse]


def test_the_tick_runs_only_while_no_own_channel_plays():
    own, other = _chk_idle()
    assert other.index('self.player._chkLiveOnNext()') == other.index('self.player._chkReplayEnd()') + 1
    assert not [line for line in own if 'LiveOnNext' in line]
    calls = [n for n in ast.walk(up.S_TREE) if isinstance(n, ast.Call) and ast.unparse(n.func).endswith(('._chkLiveOnNext', '._showLiveOnNext'))]
    assert len(calls) == 2


def test_the_worker_is_a_worker_and_each_state_has_one_writer():
    assert [ast.unparse(d) for d in up._method(up.S_TREE, 'Player', '_showLiveOnNext').decorator_list] == ['threadit']
    writers = {}
    for f in [n for n in ast.walk(up.S_TREE) if isinstance(n, ast.FunctionDef)]:
        for n in [n for n in ast.walk(f) if isinstance(n, ast.Assign)]:
            for t in n.targets:
                if ast.unparse(t) in ('self._liveNextTrack', 'self._liveNextShown'): writers.setdefault(ast.unparse(t), set()).add(f.name)
    assert writers == {'self._liveNextTrack': {'__init__', '_chkLiveOnNext'}, 'self._liveNextShown': {'__init__', '_showLiveOnNext'}}


def test_every_overlay_class_the_service_uses_is_imported():
    [names] = [{a.name for a in n.names} for n in up.S_TREE.body if isinstance(n, ast.ImportFrom) and n.module == 'overlay']
    classes = {n.name for n in up.O_TREE.body if isinstance(n, ast.ClassDef)}
    used = {n.id for n in ast.walk(up.S_TREE) if isinstance(n, ast.Name) and n.id in classes}
    assert used <= names and 'LiveOnNext' in used


def test_the_check_reads_kodi_directly():
    """Not through BUILTIN.getInfoBool / getInfoLabel, which log every call at debug level (once a second here)."""
    code = ast.unparse(up._method(up.S_TREE, 'Player', '_chkLiveOnNext'))
    assert 'BUILTIN.getInfo' not in code and 'jsonRPC' not in code
    assert code.count('xbmc.getCondVisibility(') == 3 and code.count('xbmc.getInfoLabel(') == 2


def test_your_own_channels_keep_their_card():
    """Overlay's card has no backing or logo part, still chimes, and still watches from its own thread."""
    assert oh.NAMES == ('frame', 'art', 'shadow', 'text')
    show = ast.unparse(up._method(up.O_TREE, 'Overlay', '_showOnNext'))
    assert 'xbmc.playSFX(BING_WAV)' in show and 'live_content' not in show
    assert 'playSFX' not in ast.unparse(up._class(up.O_TREE, 'LiveOnNext')) + ast.unparse(up._class(up.O_TREE, 'OnNextCard'))
    assert 'Thread(target=self._waitOnNext' in ast.unparse(up._method(up.O_TREE, 'Overlay', '_watchOnNext'))
