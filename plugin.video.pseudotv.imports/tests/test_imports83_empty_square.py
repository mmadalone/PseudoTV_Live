# -*- coding: utf-8 -*-
"""imports.83: no empty Up next square when you tune to one of your own channels.

Overlay.open() makes Up next's four controls long before the card shows, so that Kodi has drawn them hidden and
plays the card's zoom and fade later (imports.64). They were added to the video window as shown and hidden
afterwards, by their visible condition. Kodi counts a new control as shown (GUIControl.cpp:66-68): the first redraw
that finds the condition false plays the 'Hidden' animation, and the control stays drawn until it ends (:811-819).
So the frame, with no picture and no text in it yet, faded out over 240 ms at every channel change and at every new
show. Measured on the box on 2026-12-28 at 14:12:29 (a new show on an own channel, read-only JSON-RPC): the frame
visible for 250 ms while Up next was off. It wasn't always seen: Kodi loads the frame's image in the background
(an absolute path, GUITexture.cpp:318-348), and it can come too late.

Now the controls are hidden before they are added, as Kodi documents it since version 19 ("You can now define the
visible state of a control before it being added to a window", Control.h:248-250).

The tests run the real Overlay in test_imports64's rig, write down every call it makes to Kodi in order, and play
that list back on kodi_faithful.KodiVisibility with redraws at every possible point between the calls.
"""
import threading

import pytest

import kodi_faithful as kf
import onnext_helpers as oh
import test_imports64_upnext as up
from test_imports64_upnext import PROP, TEXT, madrid  # noqa: F401  (madrid is a fixture)

FRAME_MS = 16                       # a redraw about every 16 ms
FADE_MS  = 240                      # the card's 'Hidden' animation (onnext_helpers.animations)
FRAME    = '/media/onnext_frame.png'

NEW = 'self._addControl(control, visible=False)'
OLD = 'self._addControl(control)'   # _onNextCreate's call in 5c30e77e: added as shown


def _old_source():
    """overlay.py with _onNextCreate's one call as it was in 5c30e77e."""
    assert up.OVERLAY.count(NEW) == 1
    return up.OVERLAY.replace(NEW, OLD)


# ================================================================ the add-on's calls, written down and played back

class Control(up.FakeControl):
    """The rig's strict fake control; every call that changes what Kodi draws goes on the rig's list."""
    calls_list = None

    def setVisible(self, state):
        self.calls_list.append(('visible', self, state))
        up.FakeControl.setVisible(self, state)

    def setVisibleCondition(self, cond, allowHiddenFocus=False):
        self.calls_list.append(('condition', self, cond))
        up.FakeControl.setVisibleCondition(self, cond, allowHiddenFocus)

    def setAnimations(self, anims):
        self.calls_list.append(('animations', self, anims))
        up.FakeControl.setAnimations(self, anims)

    def setImage(self, image, useCache=True):
        self.calls_list.append(('content', self, image))
        up.FakeControl.setImage(self, image, useCache)

    def setLabel(self, label='', *args, **kwargs):
        self.calls_list.append(('content', self, label))
        up.FakeControl.setLabel(self, label, *args, **kwargs)


class Window(up.FakeWindow):
    def __init__(self, rig, *args):
        up.FakeWindow.__init__(self, *args)
        self.rig = rig

    def addControl(self, c):
        self.rig.listed.append(('add', c))
        up.FakeWindow.addControl(self, c)

    def removeControl(self, c):
        self.rig.listed.append(('remove', c))
        up.FakeWindow.removeControl(self, c)

    def setProperty(self, k, v):
        self.rig.listed.append(('property', k, v))
        up.FakeWindow.setProperty(self, k, v)
        if (k, v) == (PROP, 'true'): self.rig.up.set()


class ListRig(up.Rig):
    """test_imports64's rig of the real Overlay class, with every call to Kodi in `listed`, in order."""

    def __init__(self, **kwargs):
        self.listed, self.up, self.main = [], threading.Event(), threading.current_thread()
        up.Rig.__init__(self, **kwargs)
        self.windows[12005], self.windows[10000] = Window(self), Window(self)
        self.overlay.window = self.windows[12005]
        del self.listed[:]

    def namespace(self):
        ns, made = up.Rig.namespace(self), type('Made', (Control,), {'calls_list': self.listed})
        ns['xbmcgui'].ControlImage, ns['xbmcgui'].ControlLabel = made.made('image'), made.made('label')
        return ns

    def _shutdown(self, wait):
        # The wait thread starts just before the card's property goes 'true': let that happen first, as on the box.
        if threading.current_thread() is not self.main: assert self.up.wait(5.0)
        self.listed.append(('wait', wait))
        return up.Rig._shutdown(self, wait)

    def show(self):
        """One whole showing: the card appears, its 30 s pass, it goes."""
        self.up.clear()
        self.overlay.toggleOnNext(True)
        self.join()


def play(listed, redraw_after=None, tail_ms=600):
    """Play the list back on Kodi's rules. The calls take no time; `redraw_after` puts one redraw right after that
    call ('all': after every call); redraws every FRAME_MS during the add-on's waits and for `tail_ms` at the end.
    Returns [(ms, property, {kind number: (content, how it is drawn)})] with what each redraw really shows: a
    control without a picture or text draws nothing."""
    before, screen, prop, now, due, frames = {}, [], {'value': None}, 0, FRAME_MS, []

    def redraw():
        shown = {}
        for i, (_control, state, content) in enumerate(screen):
            drawn = state.redraw(now)
            if drawn and content['is'].strip(): shown[i] = (content['is'], drawn)
        frames.append((now, prop['value'], shown))

    def pass_time(ms):
        nonlocal now, due
        end = now + ms
        while due <= end:
            now, due = due, due + FRAME_MS
            redraw()
        now = end

    def entry(control): return next(e for e in screen if e[0] is control)

    for i, call in enumerate(listed):
        what, on_screen = call[0], any(e[0] is call[1] for e in screen)
        if what == 'add':
            first = call[1].call['filename'] if call[1].kind == 'image' else call[1].call['label']
            screen.append((call[1], kf.KodiVisibility(shown=before.get(id(call[1]), True)), {'is': first or ''}))
        elif what == 'remove': screen.remove(entry(call[1]))
        elif what == 'property':
            if call[1] == PROP: prop['value'] = call[2]
        elif what == 'wait': pass_time(int(call[1] * 1000))
        elif what == 'visible' and not on_screen: before[id(call[1])] = call[2]
        elif what == 'visible': entry(call[1])[1].set_visible(call[2])
        elif what == 'condition':
            assert call[2] == oh.condition(PROP)           # full-screen video plays here, so the property decides
            if on_screen: entry(call[1])[1].set_condition(lambda: prop['value'] == 'true')
        elif what == 'animations':
            if on_screen: entry(call[1])[1].set_animations(call[2])
        elif what == 'content': entry(call[1])[2]['is'] = call[2]
        if what != 'wait' and redraw_after in (i, 'all'):
            pass_time(FRAME_MS)
    pass_time(tail_ms)
    return frames


def _opened(mode, source=None):
    rig = ListRig(mode=mode, source=source)
    rig.overlay.open()
    return list(rig.listed)


def _drawn_ms(frames): return sum(FRAME_MS for _ms, _prop, shown in frames if shown)


def _points(listed): return list(range(len(listed))) + ['all', None]


# ================================================================ the stand-in: Kodi's rules one by one

def _control(shown=True, animations=True, on=False):
    c, switch = kf.KodiVisibility(shown=shown), {'on': on}
    c.set_condition(lambda: switch['on'])
    if animations: c.set_animations(oh.animations(213, 657))
    return c, switch


def _run(c, start, ms): return [(t, c.redraw(t)) for t in range(start, start + ms, 10)]


def test_kodi_draws_a_new_control_that_should_be_hidden_until_its_fade_ends():
    c, _switch = _control()
    frames = _run(c, 0, 400)
    assert [t for t, d in frames if d] == list(range(0, FADE_MS, 10))
    shades = [d['alpha'] for _t, d in frames if d]
    assert shades[0] == 1.0 and shades == sorted(shades, reverse=True) and shades[-1] < 0.05


def test_kodi_hides_it_at_once_without_a_fade():
    c, _switch = _control(animations=False)
    assert not any(d for _t, d in _run(c, 0, 400))


def test_a_control_without_a_condition_is_drawn():
    c = kf.KodiVisibility()
    assert c.redraw(0) == {'alpha': 1.0, 'zooming': False}
    c.set_visible(False)
    assert c.redraw(10) is None
    c.set_visible(True)
    assert c.redraw(20) == {'alpha': 1.0, 'zooming': False}


def test_a_control_hidden_before_it_is_added_is_never_drawn():
    c, switch = _control(shown=False)
    assert not any(d for _t, d in _run(c, 0, 400))
    c.set_visible(True)                                              # what _showOnNext does before the card shows
    assert not any(d for _t, d in _run(c, 400, 400))
    switch['on'] = True
    frames = _run(c, 800, 600)                                       # 160 ms delay, a 240 ms zoom, then it stays
    assert [t for t, d in frames if d] == list(range(960, 1400, 10))
    assert [t for t, d in frames if d and d['zooming']] == list(range(960, 1200, 10))
    assert all(d['alpha'] == 1.0 for _t, d in frames if d)
    switch['on'] = False
    assert [t for t, d in _run(c, 1400, 600) if d] == list(range(1400, 1400 + FADE_MS, 10))


def test_what_the_stand_in_does_not_model_is_refused():
    for bad in ([('Conditional', 'effect=fade time=1 condition=True')], [('WindowOpen', 'effect=fade time=1')],
                [('Visible', 'effect=slide time=1')]):
        with pytest.raises(NotImplementedError): kf.KodiVisibility().set_animations(bad)
    c, switch = _control(on=True)
    c.set_animations([('Visible', 'effect=fade time=100'), ('Hidden', 'effect=fade time=100')])   # reversible
    c.redraw(0)
    switch['on'] = False
    c.redraw(10)
    switch['on'] = True
    with pytest.raises(NotImplementedError): c.redraw(20)


# ================================================================ the proof: 5c30e77e shows the empty square

@pytest.mark.parametrize('mode', [1, 2])
def test_before_the_fix_the_empty_frame_shows_for_a_quarter_of_a_second(mode):
    listed = _opened(mode, _old_source())
    seen = [(_drawn_ms(play(listed, point)), play(listed, point)) for point in _points(listed)]
    assert max(ms for ms, _frames in seen) >= FADE_MS - FRAME_MS
    for _ms, frames in seen:                                         # the frame alone: no picture, no text, Up next off
        for _t, prop, shown in frames:
            assert prop != 'true' and {content for content, _drawn in shown.values()} <= {FRAME}


# ================================================================ the fix

@pytest.mark.parametrize('mode', [1, 2])
def test_opening_the_overlay_draws_nothing_whenever_kodi_redraws(mode):
    listed = _opened(mode)
    assert [c[0] for c in listed].count('add') == 4
    for point in _points(listed): assert _drawn_ms(play(listed, point)) == 0, point


@pytest.mark.parametrize('mode', [1, 2])
def test_each_control_is_hidden_before_it_is_added(mode):
    listed = _opened(mode)
    for i, call in enumerate(listed):
        if call[0] != 'add': continue
        assert listed[i - 1] == ('visible', call[1], False)
        assert ('visible', call[1], True) not in listed


def _parts(shown): return {content for content, _drawn in shown.values()}


@pytest.mark.parametrize('opened', [True, False], ids=['opened first (the TV)', 'made when it shows'])
@pytest.mark.parametrize('mode', [1, 2])
@pytest.mark.parametrize('redraw', ['all', None])
def test_the_card_still_zooms_in_stays_and_fades_out_twice(madrid, mode, opened, redraw):  # noqa: F811
    rig = ListRig(mode=mode)
    if opened: rig.overlay.open()
    rig.listed.append(('wait', 1.0))
    whole = {TEXT} if mode == 1 else {TEXT, FRAME, '/art/bravo.jpg'}
    for _ in range(2):
        rig.show()
        rig.listed.append(('wait', 1.0))
        rig.overlay.rearmOnNext()                                    # the next show: before its window
    frames = play(rig.listed, redraw)
    turns, last = [], 'no redraw yet'
    for t, prop, shown in frames:
        if prop != last: turns.append((prop, []))
        turns[-1][1].append((t, shown))
        last = prop
    ups = [fr for prop, fr in turns if prop == 'true']
    assert len(ups) == 2
    for prop, fr in turns:
        for t, shown in fr:
            if prop == 'true': continue
            fading = any(p == 'true' and f and f[-1][0] < t <= f[-1][0] + FADE_MS + 2 * FRAME_MS for p, f in turns)
            assert not shown or fading, (prop, t)                    # nothing before it shows; after it only the fade
            assert not shown or _parts(shown) == whole
    for fr in ups:
        begin = fr[0][0]
        drawn = [(t, shown) for t, shown in fr if shown]
        assert all(_parts(shown) == whole for _t, shown in drawn)    # never an empty frame
        assert 160 <= drawn[0][0] - begin <= 160 + 2 * FRAME_MS      # the zoom's delay
        zoom = [t for t, shown in drawn if all(d['zooming'] for _c, d in shown.values())]
        assert 240 - 2 * FRAME_MS <= zoom[-1] - zoom[0] <= 240
        assert 29000 <= drawn[-1][0] - begin <= 30500                # its 30 s
    for i, (prop, _fr) in enumerate(turns):
        if prop == 'true':
            after = turns[i + 1][1]
            fade = [min(d['alpha'] for _c, d in shown.values()) for _t, shown in after if shown]
            assert FADE_MS - 2 * FRAME_MS <= len(fade) * FRAME_MS <= FADE_MS + FRAME_MS and fade == sorted(fade, reverse=True)


def test_the_artwork_of_text_mode_is_never_drawn(madrid):  # noqa: F811
    rig = ListRig(mode=2)
    rig.overlay.open()
    rig.player.OnNextMode = 1                                        # the setting changed after the overlay opened
    rig.show()
    frames = play(rig.listed, 'all')
    assert {part for _t, _p, shown in frames for part in _parts(shown)} == {TEXT}


def test_the_artwork_is_back_after_text_mode(madrid):  # noqa: F811
    """Artwork, Text, Artwork on one overlay: each showing draws exactly its own parts."""
    rig = ListRig(mode=2)
    rig.overlay.open()
    wanted = []
    for mode in (2, 1, 2):
        rig.player.OnNextMode = mode
        rig.show()
        rig.listed.append(('wait', 1.0))
        rig.overlay.rearmOnNext()
        wanted.append({TEXT} if mode == 1 else {TEXT, FRAME, '/art/bravo.jpg'})
    drawn, last = [], None
    for _t, prop, shown in play(rig.listed, 'all'):
        if prop == 'true' and last != 'true': drawn.append(set())
        if prop == 'true': drawn[-1] |= _parts(shown)
        last = prop
    assert drawn == wanted


# ================================================================ the channel logo and the vignette: as before

def test_other_controls_are_added_as_shown():
    rig = ListRig(mode=0)
    logo = rig.ns['xbmcgui'].ControlImage(1, 2, 128, 128, ' ')
    rig.overlay._addControl(logo)
    assert rig.listed == [('add', logo), ('visible', logo, True)] and rig.overlay.cntrlManager[logo] is True
    card = rig.ns['xbmcgui'].ControlImage(1, 2, 128, 128, ' ')
    del rig.listed[:]
    rig.overlay._addControl(card, visible=False)
    assert rig.listed == [('visible', card, False), ('add', card)] and rig.overlay.cntrlManager[card] is False
    rig.overlay._delControl(card)
    assert card not in rig.overlay.cntrlManager and rig.video.controls == [logo]


def test_only_up_next_asks_for_hidden_controls():
    assert up.OVERLAY.count('visible=False)') == 1 and up.OVERLAY.count('self._addControl(') == 3


def test_a_control_kodi_refuses_is_logged_and_left_out():
    rig = ListRig(mode=2)
    def refuse(_c): raise RuntimeError('no')
    rig.video.addControl = refuse
    rig.overlay.open()
    assert rig.overlay._onNextControls == {} and rig.overlay.cntrlManager == {}
    assert sum('_addControl failed!' in m and level == 4 for m, level in rig.levels) == 4
