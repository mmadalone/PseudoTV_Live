# -*- coding: utf-8 -*-
"""imports.76, T3, T4 and T5 (the timing half): a channel keeps its place in its playlist, and a pause no longer
loses a build.

  T4  jsonrpc.py requestList: an empty answer from Kodi (no items, a total of 0, no error: a playlist Kodi briefly
      answered with nothing) had its limits reset to 0 and STORED, so the channel's next build started at episode 1.
      Now it returns at once and the stored position stays, as imports.75 made an error answer do. An empty page of a
      list that has items (total > 0) still asks again from the start, and a full page still wraps to 0 at the end.
  T5  builder.py buildList: after an interrupt (buildFiles stops with the marker [{'file': path}]) the position was
      to go back to where it stood before the unused page, but the check compared the path (a str) with that list of
      dicts and never matched: the position stayed moved on by the unused page (up to Page_Limit, 500 on the box,
      episodes skipped). Now the stored position is read before a walk's first page (an 'end' of -1), or the page's
      own starting limits taken for a later page, and put back on the marker. Never the first page's own limits:
      their 'end' of -1 would store a restart at episode 1.
  T3  A pause (Kodi's settings or a dialog open; Service._suspend) waits in place (Builder._waitWhileSuspended, up to
      BUILD_SUSPEND_WAIT_MAX_SECS): buildVideo then builds the same path (it SKIPPED it: a channel of one playlist
      built nothing and wrote "nothing built (nothing found)", the likely cause of 2026-12-06's empty top-up: a dialog
      opened on the TV right after the reboot), and buildFiles goes on with the same page (it dropped the page and
      asked again, using up a folder level: with Recursive_Depth 1 a second pause ended the walk with nothing). A
      wait that stopped (an interrupt, Kodi closing, the limit) stops like an interrupt and sets pInterrupted. The
      fix stage (2026-12-06 review): buildFiles' stop sets it too, and the channel's walk then ends at once
      (buildFileList, buildVideo), with the stopped page's position put back and the pages and paths read before it
      built; the walk went on, a pause still open waited there with no limit, then the same page was asked for
      again and dropped as a loopback: nothing built, a "nothing found" line, and the page skipped after all.

The tests run the REAL JSONRPC.requestList (getDirectory, cacheJSON, sendJSON, autoPagination) over a stand-in for
Kodi's answers (test_imports75_quiet_failures' `library` rig), and for T3/T5 the REAL Builder.buildChannels,
buildVideo, buildFileList, buildList, buildFiles and _waitWhileSuspended over test_imports75_dashboard_rows' stand-ins
for the guide files, with a kodi_faithful.FaithfulService's monitor (Kodi's waits on a rig clock). Each test named
"fails on imports.75" fails against 57c970c6's code for the reason given; the others pin behaviour that holds on
both.
"""
import contextlib
import copy
import types

import pytest
import xbmc

import loopguard_helpers
from kodi_faithful import FaithfulService
from test_imports75_dashboard_rows import Guide, Playlist, _Dialog, _Settings, channel, make_builder
from test_imports75_quiet_failures import CID, STORED, VFS, _positions_written, _request, library  # noqa: F401 -- the rig, used by name

START = 1800000000.0
VFS2  = 'videodb://tvshows/titles/2/'
VFS3  = 'videodb://tvshows/titles/3/'
NONE  = {"end": 0, "start": 0, "total": 0}      # JSONRPC.autoPagination's answer for a path with no stored position


def _page(start, end, total, count=None):
    """One answer of Kodi's Files.GetDirectory: `count` episodes (default end - start) and its limits."""
    count = end - start if count is None else count
    files = [{'file': 'show/s01e%02d.mkv' % (n + 1,), 'label': 'Episode %d' % (n + 1,), 'filetype': 'file',
              'type': 'episode', 'showtitle': 'Show', 'season': 1, 'episode': n + 1} for n in range(start, start + count)]
    return {'result': {'files': files, 'limits': {'start': start, 'end': end, 'total': total}}}


@pytest.fixture
def rpc(request):
    """test_imports75_quiet_failures' `library` rig (imported above so pytest finds it; reached by name here so no
    test argument shadows the import)."""
    return request.getfixturevalue('library')


# ================================================================ T4: an empty answer keeps the position

@pytest.mark.parametrize('answer', [{'result': {'files': [], 'limits': {'start': 0, 'end': 0, 'total': 0}}},
                                    {'result': {'files': []}}],
                         ids=['total-0', 'no-limits'])
def test_an_empty_answer_leaves_the_stored_position(rpc, answer):
    """THE BUG (T4). Kodi answers the playlist with nothing (no error): the request returns what Kodi said, asks no
    more, and the stored position stays. Fails on imports.75: the empty limits were reset to 0 and stored, so the
    channel's next build started at episode 1."""
    rpc.answers.append(answer)
    items, limits, errors = _request(rpc)
    assert items == [] and errors == {} and limits.get('total', 0) == 0
    assert len(rpc.sent) == 1 and rpc.sent[0]['params']['limits'] == {'start': 50, 'end': 75}
    assert rpc.rpc.autoPagination(CID, VFS, {}) == STORED and _positions_written(rpc) == []


def test_an_empty_page_of_a_list_with_items_still_starts_again(rpc):
    """Behaviour pin (imports.75 does the same): an empty page of a list that has items (total 100) asks again from
    the start, and that answer's position is stored."""
    rpc.answers.append({'result': {'files': [], 'limits': {'start': 50, 'end': 50, 'total': 100}}})
    rpc.answers.append(_page(0, 25, 100))
    items, limits, errors = _request(rpc)
    assert len(items) == 25 and limits == {'start': 0, 'end': 25, 'total': 100}
    assert [s['params']['limits'] for s in rpc.sent] == [{'start': 50, 'end': 75}, {'start': 0, 'end': 25}]
    assert rpc.rpc.autoPagination(CID, VFS, {}) == {'start': 0, 'end': 25, 'total': 100}


def test_the_last_page_still_wraps_to_the_start(rpc):
    """Behaviour pin: the page that reaches the end of the list (end 100 of 100) stores 0, so the next build starts
    the playlist again."""
    rpc.rpc.autoPagination(CID, VFS, {}, {"end": 75, "start": 50, "total": 100})
    rpc.answers.append(_page(75, 100, 100))
    items, _limits, _errors = _request(rpc)
    assert len(items) == 25 and rpc.rpc.autoPagination(CID, VFS, {}) == {"end": 0, "start": 0, "total": 100}


# ================================================================ the Builder rig

class _Props(object):
    """builder.PROPERTIES for one build: no other build runs; the two flags; the timers; the box's names."""

    def isRunning(self, key):
        return False

    @contextlib.contextmanager
    def legacy(self):
        yield True

    @contextlib.contextmanager
    def chkRunning(self, key):
        yield True

    def setPropTimer(self, key, state=True):
        return state

    def getFriendlyName(self):
        return 'box'

    def getRemoteHost(self):
        return 'host'


class World(object):
    """One channel's build over the REAL JSONRPC of the `library` rig: the REAL buildChannels, buildVideo,
    buildFileList, buildList, buildFiles and _waitWhileSuspended (where the code has it); the guide files are
    test_imports75_dashboard_rows' recorders. `pause`: (from, to) on the rig clock while Service._suspend reports a
    pause; `pause_at`: start a pause of `pause_length` seconds (3) when the build reaches 'path' (buildVideo's walk of
    the channel's paths) or 'answer' (the `pause_answer`-th answer to a page request, 1 by default; once);
    `interrupt_after_answer`: the service interrupts once Kodi answered; `interrupt_once`: one interrupt, the first
    check after Kodi answered; `paths`: the channel's paths; `stored`: every position written, in order; `walked`:
    each path the build walked (buildVideo's RULES_ACTION_CHANNEL_BUILD_PATH), in order."""

    def __init__(self, monkeypatch, builder_mod, answers):
        self.mod, self.library = builder_mod, answers
        self.t, self.closing, self.violations = START, None, []
        self.pause, self.pause_at, self.pause_length, self.interrupt_after_answer = None, None, 3, False
        self.pause_answer, self.answered, self.interrupt_once, self.paths, self.walked = 1, 0, False, [VFS], []
        self.lines, self.notices, self.stored = [], [], []
        self.kodi = FaithfulService(self._advance, lambda: self.t, lambda: self.closing, lambda: False, self.violations)
        monkeypatch.setattr(builder_mod, 'PROPERTIES', _Props())
        monkeypatch.setattr(builder_mod, 'SETTINGS', _Settings())
        monkeypatch.setattr(builder_mod, 'DIALOG', _Dialog())
        monkeypatch.setattr(builder_mod, 'Channels', lambda writable=False: types.SimpleNamespace(getImports=lambda: []))
        monkeypatch.setattr(builder_mod, 'log', lambda msg, level=xbmc.LOGDEBUG: self.lines.append((msg, level)))
        monkeypatch.setattr(builder_mod, 'notice', self.notices.append)
        monkeypatch.setattr(builder_mod, '_BUILD_FAILURES', loopguard_helpers.Failures(), raising=False)
        self.guide, self.playlist = Guide(), Playlist()
        monkeypatch.setattr(builder_mod, 'M3U', lambda writable=False: self.playlist)
        monkeypatch.setattr(builder_mod, 'XMLTVS', lambda writable=False, m3u=None, **load: self.guide)
        cache, world = answers.rpc.cache, self
        real_set = cache.set

        def recorded_set(name, value, *args, **kwargs):
            if name.startswith('autoPagination.'): world.stored.append(copy.deepcopy(value))
            return real_set(name, value, *args, **kwargs)
        monkeypatch.setattr(cache, 'set', recorded_set)
        monkeypatch.setattr(answers.rpc, 'getDuration', lambda path, item=None, accurate=None, save=None: 1500)
        real_directory = answers.rpc.getDirectory

        def answered(*args, **kwargs):
            found = real_directory(*args, **kwargs)
            world.answered += 1
            if world.pause_at == 'answer' and world.answered == world.pause_answer:
                world.pause = (world.t, world.t + world.pause_length)
            return found
        monkeypatch.setattr(answers.rpc, 'getDirectory', answered)
        me = make_builder(builder_mod, rpc=answers.rpc)
        me.buildFiles = types.MethodType(builder_mod.Builder.buildFiles, me)
        if hasattr(builder_mod.Builder, '_waitWhileSuspended'):
            me._waitWhileSuspended = types.MethodType(builder_mod.Builder._waitWhileSuspended, me)
        me.service = types.SimpleNamespace(_interrupt=self._interrupt, _suspend=self._suspend, _que=lambda *a, **k: None,
                                           tasks=types.SimpleNamespace(chkChannels=None))
        me.monitor = self.kodi.monitor
        me.incStrms = me.inc3D = me.incExtras = True
        me.incStrmDetails, me.minDuration, me.accurateDuration, me.saveDuration = False, 0, False, False
        real_actions = me.runActions

        def actions(action, citem, parameter=None, inherited=None):
            if action == builder_mod.RULES_ACTION_CHANNEL_BUILD_FILEARRAY_PRE and world.pause_at == 'path':
                world.pause = (world.t, world.t + world.pause_length)
            if action == builder_mod.RULES_ACTION_CHANNEL_BUILD_PATH: world.walked.append(parameter)
            return real_actions(action, citem, parameter, inherited)
        me.runActions = actions
        self.me = me

    def _advance(self, seconds):
        self.t += seconds

    def _suspend(self, wait=0):
        return self.pause is not None and self.pause[0] <= self.t < self.pause[1]

    def _interrupt(self):
        if self.interrupt_once and self.library.sent:
            self.interrupt_once = False
            return True
        return self.interrupt_after_answer and bool(self.library.sent)

    def citem(self):
        return channel(cid=CID, number=1, path=list(self.paths), logo='logo.png')

    def position(self, path=VFS):
        return self.library.rpc.autoPagination(CID, path, {})

    def build(self):
        return self.mod.Builder.buildChannels(self.me, [self.citem()], preview=False, silent=False)

    def programmes(self):
        return [c for c in self.guide.calls if c[0] == 'programme']


@pytest.fixture
def world(monkeypatch, request):
    import builder as builder_mod      # first: builder's first import makes JSON-RPC calls of its own
    return World(monkeypatch, builder_mod, request.getfixturevalue('library'))


# ================================================================ T5: an interrupt puts the position back

def test_an_interrupted_first_page_puts_the_position_back(world):
    """THE BUG (T5), a whole channel build. The walk's first page is answered (episodes 51-75, the position moves on
    to 75), then an interrupt stops the build before any of them is used: the position goes back to 50, where it
    stood, and -1 is never stored; no "nothing built" line. Fails on imports.75: the position stayed at 75 (the
    rollback compared the path with a list of dicts), so 25 episodes were skipped."""
    world.library.answers.append(_page(50, 75, 100))
    world.interrupt_after_answer = True
    world.build()
    assert world.library.rpc.autoPagination(CID, VFS, {}) == STORED
    assert world.stored == [{'start': 50, 'end': 75, 'total': 100}, STORED]
    assert all(s.get('end') != -1 for s in world.stored)
    assert world.notices == [] and world.me.pInterrupted is True and world.programmes() == []


def test_an_interrupted_later_page_goes_back_to_its_own_start(world):
    """A later page of the walk (its limits the previous page's: start 50, end 75): answered (75-100), then the
    interrupt: the position goes back to the previous page's (50-75), which buildList returns too. Fails on
    imports.75: the position stayed at the unused page's end."""
    before = {'start': 50, 'end': 75, 'total': 100}
    world.library.rpc.autoPagination(CID, VFS, {}, dict(before))
    del world.stored[:]
    world.library.answers.append(_page(75, 100, 100, count=25))
    world.interrupt_after_answer = True
    files, dirs, limits, errors = world.me.buildList(world.citem(), VFS, 'video', 25, {}, dict(before), {'file': VFS}, {})
    assert files == [] and dirs == [{'file': VFS}] and errors == {}
    assert limits == before and world.library.rpc.autoPagination(CID, VFS, {}) == before
    assert world.stored[-1] == before and all(s.get('end') != -1 for s in world.stored)


def test_a_page_that_is_used_moves_the_position_on(world):
    """Behaviour pin: no interrupt: the page is used and the position stays moved on (75)."""
    world.library.answers.append(_page(50, 75, 100))
    world.build()
    assert world.library.rpc.autoPagination(CID, VFS, {}) == {'start': 50, 'end': 75, 'total': 100}
    assert len(world.programmes()) == 25 and world.stored == [{'start': 50, 'end': 75, 'total': 100}]


# ================================================================ T3: a pause waits in place

def test_a_pause_at_the_playlist_waits_then_builds_it(world):
    """THE 2026-12-06 SCENARIO. A dialog opens on the TV as the build reaches the channel's only playlist and closes
    3 s later: the build waits (three 1-second waits on Kodi's monitor), then builds that playlist; no "nothing built"
    line. Fails on imports.75: buildVideo skipped the playlist while paused, so the channel built nothing and wrote
    'nothing built (nothing found)'."""
    world.library.answers.append(_page(50, 75, 100))
    world.pause_at = 'path'
    world.build()
    assert world.kodi.monitor.waits == [1.0, 1.0, 1.0] and world.t == START + 3
    assert len(world.programmes()) == 25 and world.notices == [] and world.violations == []
    assert world.library.rpc.autoPagination(CID, VFS, {}) == {'start': 50, 'end': 75, 'total': 100}


def test_a_pause_inside_a_page_waits_and_uses_the_page(world):
    """A dialog opens right after Kodi answered the page (buildFiles' first item) and closes 3 s later: the page is
    used as it is, Kodi is asked once, and the position moves on once. Fails on imports.75: buildFiles dropped the
    page and buildList's walk asked again, using up its one folder level (Recursive_Depth 1): nothing was built."""
    world.library.answers.append(_page(50, 75, 100))
    world.pause_at = 'answer'
    world.build()
    assert world.kodi.monitor.waits == [1.0, 1.0, 1.0] and len(world.library.sent) == 1
    assert len(world.programmes()) == 25 and world.notices == []
    assert world.stored == [{'start': 50, 'end': 75, 'total': 100}]


@pytest.mark.parametrize('paths', [[VFS], [VFS, VFS2]], ids=['one-playlist', 'two-playlists'])
def test_a_pause_past_the_limit_stops_the_walk_like_an_interrupt(world, paths):
    """A pause at the playlist that outlasts BUILD_SUSPEND_WAIT_MAX_SECS (300 s): buildVideo stops the channel's walk
    as for an interrupt (pInterrupted is set; no "nothing built" line); nothing is asked of Kodi and the position
    stays; a channel of two playlists waits once, not once per playlist (fix stage: that case was untested). The
    channel has programmes, and its walk ends as an interrupt's does: buildVideo answers [] (nothing read), so the
    channel's snapshot is put back; an answer of False would count its old programmes as built (the fix stage: a
    `continue` there, the review's R21, gave False). The pause lasts 400 s, past the limit but not for ever, so a
    build that went on after the limit (each spot waiting its own 300 s) ends inside the test's time and fails it,
    rather than running on. Fails on imports.75: the playlist was skipped at once (one 0.016 s wait) and 'nothing
    built' written."""
    world.pause_at, world.pause_length, world.paths = 'path', 400, paths
    world.guide.programmes = True
    world.build()
    assert world.kodi.monitor.waits == [1.0] * 300 and world.library.sent == [] and world.walked == []
    assert world.me.restored == [CID]
    assert world.me.pInterrupted is True and world.notices == [] and world.programmes() == []
    assert world.library.rpc.autoPagination(CID, VFS, {}) == STORED and world.violations == []


# ================================================================ fix stage: a walk stopped inside a page ends there

def test_a_pause_past_the_limit_inside_a_page_ends_the_walk_with_the_position_kept(world):
    """THE 2026-12-06 REVIEW'S FINDING. A dialog opens right after Kodi answered the channel's page (episodes 51-75)
    and stays open 20 minutes: buildFiles waits its 300 s, stops, and the position goes back to 50; the channel's walk
    then ends at once (pInterrupted): no second request, no more waiting, no "nothing built" line; the channel keeps
    its guide and the next guide check builds that page. Fails on imports.76 as first built: the walk went on,
    waited the remaining 15 minutes in 0.016 s steps, asked for the page again, dropped it as a loopback, wrote
    'nothing built (nothing found)' and stored the page's end again (the page skipped). Fails on imports.75: the
    page was dropped at once, the walk waited out the pause and skipped the page."""
    world.library.answers.append(_page(50, 75, 100))
    world.pause_at, world.pause_length = 'answer', 1200
    world.build()
    assert world.kodi.monitor.waits == [1.0] * 300 and len(world.library.sent) == 1
    assert world.position() == STORED and world.stored == [{'start': 50, 'end': 75, 'total': 100}, STORED]
    assert world.me.pInterrupted is True and world.notices == [] and world.programmes() == []
    assert world.violations == []


def test_a_short_interrupt_inside_a_page_ends_the_walk_with_the_position_kept(world):
    """An interrupt seen once, at the page's first episode, then gone: the walk ends there, the position goes back
    to 50 and Kodi is asked once; no "nothing built" line. Fails on imports.76 as first built: the walk asked for the
    same page again, dropped it as a loopback ('nothing built (nothing found)') and stored its end again. Fails on
    imports.75: the position stayed moved on (the rollback never ran)."""
    world.library.answers.append(_page(50, 75, 100))
    world.interrupt_once = True
    world.build()
    assert len(world.library.sent) == 1 and world.position() == STORED
    assert world.stored == [{'start': 50, 'end': 75, 'total': 100}, STORED] and all(s.get('end') != -1 for s in world.stored)
    assert world.me.pInterrupted is True and world.notices == [] and world.programmes() == []


def test_a_page_read_before_the_stopped_one_is_built(world):
    """Two pages in one walk (the first answer holds 25 of the 50 asked for, so buildFileList asks on): the first is
    used, the dialog opens as Kodi answers the second and stays 20 minutes. The second page's position goes back
    (to the first page's end, 75) and the first page's 25 episodes are built: its position has moved on, so dropping
    it would skip it. One 300 s wait, no "nothing built" line. Fails on imports.76 as first built: the walk waited out
    the whole pause (0.016 s steps after the 300 s). Fails on imports.75: the second page was dropped at once and the
    walk waited out the pause."""
    world.me.limit = 50
    world.library.answers.extend([_page(50, 75, 100), _page(75, 100, 100)])
    world.pause_at, world.pause_length, world.pause_answer = 'answer', 1200, 2
    world.build()
    assert world.kodi.monitor.waits == [1.0] * 300 and len(world.library.sent) == 2
    assert world.position() == {'start': 50, 'end': 75, 'total': 100} == world.stored[-1]
    assert len(world.programmes()) == 25 and world.notices == [] and world.me.pInterrupted is True


def test_a_stopped_playlist_keeps_the_playlists_read_before_it(world):
    """A channel of three playlists: the first is read (its position moves on to 75), the dialog opens as Kodi
    answers the second and stays 20 minutes. The second's position goes back, the third is never walked, and the
    first's 25 episodes are built (dropping them, as an interrupt between playlists did, skipped a page of the first
    playlist). One 300 s wait. Fails on imports.76 as first built: after the 300 s the walk waited out the pause,
    asked again, skipped the second playlist's page and walked the third. Fails on imports.75: the second's page was
    dropped at once and the pause waited out."""
    world.paths = [VFS, VFS2, VFS3]
    world.library.answers.extend([_page(50, 75, 100), _page(0, 25, 100)])
    world.pause_at, world.pause_length, world.pause_answer = 'answer', 1200, 2
    world.build()
    assert world.walked == [VFS, VFS2] and len(world.library.sent) == 2
    assert world.kodi.monitor.waits == [1.0] * 300
    assert world.position(VFS) == {'start': 50, 'end': 75, 'total': 100} and world.position(VFS2) == NONE
    assert len(world.programmes()) == 25 and world.notices == [] and world.me.pInterrupted is True


def test_a_stopped_show_of_a_smart_playlist_ends_the_walk_of_its_shows(world):
    """A smart playlist of shows (XSP.parseXSP gives one path per show): the first show is read, the dialog opens as
    Kodi answers the second show and stays 20 minutes. The second show's position goes back, the third show is never
    walked (it would only stop again), and the first show's 25 episodes are built. One 300 s wait. Fails on imports.76
    as first built: after the 300 s the walk waited out the pause, skipped the second show's page and walked the
    third. Fails on imports.75: the second show's page was dropped at once and the pause waited out."""
    world.paths = ['shows.xsp']
    world.me.xsp = types.SimpleNamespace(isXSP=lambda path: path == 'shows.xsp', isDXSP=lambda path: False,
                                         parseXSP=lambda cid, path: [VFS, VFS2, VFS3])
    world.library.answers.extend([_page(50, 75, 100), _page(0, 25, 100)])
    world.pause_at, world.pause_length, world.pause_answer = 'answer', 1200, 2
    world.build()
    assert world.walked == [VFS, VFS2] and len(world.library.sent) == 2
    assert world.kodi.monitor.waits == [1.0] * 300
    assert world.position(VFS) == {'start': 50, 'end': 75, 'total': 100} and world.position(VFS2) == NONE
    assert len(world.programmes()) == 25 and world.notices == [] and world.me.pInterrupted is True
