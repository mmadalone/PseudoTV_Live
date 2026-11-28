# -*- coding: utf-8 -*-
"""imports.74, fixes 6 and 9: the "busy" waits end, and the flags' context managers always yield.

Fix 6 (kodi.py Properties, upstream 19e3d358 / 6e5a36cf):
  - interruptActivity (every channels.json save, the service's stop, ...) and suspendActivity (the
    channel tunes) waited WITHOUT LIMIT while the lockActivity flag was set (their wait=-1). The flag
    is a Window(10000) property, so one left on stalled them for good. Now at most
    ACTIVITY_WAIT_MAX_SECS (30 s), then one always-written line (notice), and they go on. Kodi closing ends the wait at
    once; the reentrancy guards are unchanged.
  - lockActivity ended without a yield when the flag was already set ("generator didn't yield", which
    also skipped preemptActivity's restore of the pending flags) and yielded a second time when its
    body raised. It now yields exactly once (True: this call set the flag) and only the caller that
    set the flag clears it.
Fix 9 (kodi.py legacy, upstream 19e3d358; builder.py buildChannels):
  - legacy() had the same missing yield when 'PseudoTVRunning' was already set: the build raised.
  - a non-preview build skipped because another build holds 'Builder.buildChannels' now writes one
    always-written line (nothing else changes there).
Both lines go through a class notice wrapper -> logger.notice (the user's decision after the review: the
box runs with debug logging off, and logger.log would drop an INFO or WARNING line).

Kodi as the rig runs it: Window(10000)/(10131) properties as Kodi keeps them (FaithfulWindows), the
monitor with Kodi's waitForAbort rules (FaithfulMonitor: a wait of 0 or less is refused, as Kodi would
never end it) on a rig clock that moves only inside a wait, and kodi.py's time.monotonic() on that same
clock, so 30 seconds pass without a real 30-second sleep. A wait that runs past RIG_LIMIT_S of rig time
(the unbounded wait of 38f66b21) raises RigTimeUp, which no `except Exception` in the add-on swallows.
"""
import time
import types

import pytest
import xbmc
import xbmcgui

import kodi_faithful
from kodi_faithful import FaithfulMonitor, FaithfulWindows, install_windows, lib_constant
from test_imports74_cache_expiry import no_thread_left  # noqa: F401

CPU_CYCLE   = lib_constant('constants.py', 'CPU_CYCLE')
T0          = 1800000000.0     # the rig's epoch
RIG_LIMIT_S = 120.0            # rig seconds: a wait still going then would go on for ever
LIMIT_S     = 30               # ACTIVITY_WAIT_MAX_SECS, the approved value
NOTICE      = 'notice'         # the level the rigs record for a line handed to a notice wrapper


class RigTimeUp(BaseException):
    """A wait went on past RIG_LIMIT_S of rig time: on the box it would never end. BaseException on
    purpose (the add-on's `except Exception` must not swallow it)."""


class RigClock(object):
    """The rig's time: moves only inside a monitor wait. `events`: (at, function) run once the clock
    reaches `at` (another interpreter clearing a flag, say)."""

    def __init__(self):
        self.t, self.closing_at, self.events = T0, None, []

    def now(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds
        for event in [e for e in self.events if self.t >= e[0]]:
            self.events.remove(event)
            event[1]()
        if self.t - T0 > RIG_LIMIT_S:
            raise RigTimeUp('still waiting after %.0f s of rig time: a wait without end' % (self.t - T0))


class RigTime(object):
    """kodi.py's `time` module with monotonic() on the rig clock; everything else is the real module."""

    def __init__(self, clock):
        self._clock = clock

    def monotonic(self):
        return self._clock.now()

    def __getattr__(self, name):
        return getattr(time, name)


def make_rig(monkeypatch):
    """A real kodi.Properties over FaithfulWindows, its monitor a FaithfulMonitor on the rig clock, its
    log lines recorded as (message, level) in rig.logged."""
    import kodi
    windows = FaithfulWindows()
    install_windows(monkeypatch, windows, xbmcgui)
    clock = RigClock()
    monkeypatch.setattr(kodi, 'time', RigTime(clock))
    violations = []
    props = kodi.Properties()
    props.monitor = FaithfulMonitor(clock.advance, clock.now, lambda: clock.closing_at, violations)
    logged = []
    props.log = lambda msg, level=xbmc.LOGDEBUG: logged.append((msg, level))
    props.notice = lambda msg: logged.append((msg, NOTICE))
    return types.SimpleNamespace(kodi=kodi, props=props, clock=clock, windows=windows, logged=logged,
                                 violations=violations, monitor=props.monitor)


@pytest.fixture
def rig(monkeypatch):
    return make_rig(monkeypatch)


def limit_lines(rig):
    return [msg for msg, level in rig.logged if level == NOTICE]


def lock_flag(rig):
    return rig.props.isLockActivity()


WAITS = [('interruptActivity', 'isPendingInterrupt'), ('suspendActivity', 'isPendingSuspend')]


# === fix 6: the waits end ===========================================================================

def test_the_limit_is_thirty_seconds(rig):
    """The approved value, and it is the default of both waits (their old default -1 meant "for ever")."""
    assert rig.kodi.ACTIVITY_WAIT_MAX_SECS == LIMIT_S
    for name, _pending in WAITS:
        func = getattr(rig.kodi.Properties, name).__wrapped__
        assert func.__defaults__ == (LIMIT_S,), name


@pytest.mark.parametrize('name, pending', WAITS)
def test_a_stuck_flag_ends_at_the_limit_with_one_warning(rig, name, pending):
    """THE BUG. The lockActivity flag is left on (an interpreter that died inside preemptActivity). The
    save or tune goes ahead after 30 s with exactly one always-written line; on 38f66b21 it never went ahead."""
    rig.props.setLockActivity(True)
    with getattr(rig.props, name)():
        entered = rig.clock.t
        assert getattr(rig.props, pending)() is True                  # it does its job once in
    assert LIMIT_S <= entered - T0 < LIMIT_S + 2 * CPU_CYCLE
    assert len(limit_lines(rig)) == 1
    assert name in limit_lines(rig)[0] and 'activity wait limit' in limit_lines(rig)[0]
    assert getattr(rig.props, pending)() is False                     # and clears its own flag
    assert lock_flag(rig) is True                                     # never someone else's
    assert set(rig.monitor.waits) == {CPU_CYCLE}                      # only positive waits (Kodi rule)
    assert rig.violations == []


@pytest.mark.parametrize('name, pending', WAITS)
def test_a_shorter_limit_can_be_asked_for(rig, name, pending):
    rig.props.setLockActivity(True)
    with getattr(rig.props, name)(wait=2):
        entered = rig.clock.t
    assert 2 <= entered - T0 < 2 + 2 * CPU_CYCLE
    assert len(limit_lines(rig)) == 1


@pytest.mark.parametrize('name, pending', WAITS)
def test_minus_one_no_longer_means_for_ever(rig, name, pending):
    """Flagged in the plan: wait=-1 ("for ever" on 38f66b21; no caller passes it) now means no wait."""
    rig.props.setLockActivity(True)
    with getattr(rig.props, name)(wait=-1):
        entered = rig.clock.t
    assert entered == T0 and rig.monitor.waits == []
    assert len(limit_lines(rig)) == 1


@pytest.mark.parametrize('name, pending', WAITS)
def test_kodi_closing_ends_the_wait_at_once(rig, name, pending):
    """Behaviour pin (passes on 38f66b21 too): Kodi starts to close 5 s into the wait; the wait ends
    right then, without that line."""
    rig.props.setLockActivity(True)
    rig.clock.closing_at = T0 + 5
    with getattr(rig.props, name)():
        entered = rig.clock.t
    assert entered == T0 + 5
    assert limit_lines(rig) == [] and rig.violations == []


@pytest.mark.parametrize('name, pending', WAITS)
def test_kodi_already_closing_does_not_wait(rig, name, pending):
    """Behaviour pin (passes on 38f66b21 too)."""
    rig.props.setLockActivity(True)
    rig.clock.closing_at = T0
    with getattr(rig.props, name)():
        pass
    assert rig.monitor.waits == [] and limit_lines(rig) == []


@pytest.mark.parametrize('name, pending', WAITS)
def test_the_flag_clearing_ends_the_wait(rig, name, pending):
    """Behaviour pin (passes on 38f66b21 too): the preview ends after 3 s; the wait ends with it, quietly."""
    rig.props.setLockActivity(True)
    rig.clock.events.append((T0 + 3, lambda: rig.props.setLockActivity(False)))
    with getattr(rig.props, name)():
        entered = rig.clock.t
    assert 3 <= entered - T0 < 3 + 2 * CPU_CYCLE
    assert limit_lines(rig) == []


@pytest.mark.parametrize('name, pending', WAITS)
def test_no_flag_no_wait(rig, name, pending):
    """Behaviour pin (passes on 38f66b21 too)."""
    with getattr(rig.props, name)():
        assert getattr(rig.props, pending)() is True
    assert rig.monitor.waits == [] and limit_lines(rig) == []


@pytest.mark.parametrize('name, pending', WAITS)
def test_the_reentrancy_guard_is_unchanged(rig, name, pending):
    """Behaviour pin (passes on 38f66b21 too): the same thread entering again (channels.json's save
    inside a backup restore, say) neither waits nor touches the flags; the outer call owns them."""
    with getattr(rig.props, name)():
        rig.props.setLockActivity(True)                               # a preview starts meanwhile
        with getattr(rig.props, name)():
            assert rig.monitor.waits == []
        assert getattr(rig.props, pending)() is True                  # the inner exit cleared nothing
    assert getattr(rig.props, pending)() is False
    assert limit_lines(rig) == []


def test_a_stuck_flag_on_both_waits_in_turn(rig):
    """A save, then a tune, with the flag stuck: each waits its 30 s once, one line each."""
    rig.props.setLockActivity(True)
    with rig.props.interruptActivity():
        pass
    with rig.props.suspendActivity():
        pass
    assert 2 * LIMIT_S <= rig.clock.t - T0 < 2 * LIMIT_S + 4 * CPU_CYCLE
    assert [w.split(',')[0] for w in limit_lines(rig)] == ['interruptActivity', 'suspendActivity']


# === fix 6: lockActivity yields exactly once ======================================================

class Body(object):
    """Counts how often a `with` body ran."""

    def __init__(self):
        self.runs = 0


def test_lock_free_yields_true_sets_and_clears_the_flag(rig):
    body = Body()
    with rig.props.lockActivity() as acquired:
        body.runs += 1
        assert lock_flag(rig) is True
    assert acquired is True and body.runs == 1
    assert lock_flag(rig) is False


def test_lock_held_still_runs_the_body_and_leaves_the_flag(rig):
    """THE CRASH. Someone else holds the flag: the body runs once (False: not ours) and the flag stays
    theirs. On 38f66b21 the `with` raised RuntimeError("generator didn't yield")."""
    rig.props.setLockActivity(True)
    body = Body()
    with rig.props.lockActivity() as acquired:
        body.runs += 1
    assert acquired is False and body.runs == 1
    assert lock_flag(rig) is True


def test_an_error_in_the_body_passes_through_once(rig):
    """The body's own error comes out as itself (on 38f66b21 it was swallowed into a second yield, which
    raised RuntimeError("generator didn't stop after throw()")), and the flag this call set is cleared."""
    with pytest.raises(ZeroDivisionError):
        with rig.props.lockActivity():
            raise ZeroDivisionError('the body failed')
    assert lock_flag(rig) is False


def test_an_error_in_the_body_leaves_someone_elses_flag(rig):
    rig.props.setLockActivity(True)
    with pytest.raises(ZeroDivisionError):
        with rig.props.lockActivity():
            raise ZeroDivisionError('the body failed')
    assert lock_flag(rig) is True


class NoDialog(object):
    """kodi.Dialog for preemptActivity: its notification shows nothing."""

    def notificationDialog(self, msg, *args, **kwargs):
        return None


def test_preempt_runs_the_job_and_restores_the_flags_while_the_lock_is_held(rig, monkeypatch):
    """preemptActivity (the Channel Manager's preview) with the lock already held: the job runs once,
    the pending flags it found are put back, the lock stays its owner's. On 38f66b21 the RuntimeError
    skipped all of that."""
    monkeypatch.setattr(rig.kodi, 'Dialog', NoDialog)
    rig.props.setLockActivity(True)
    rig.props.setPendingSuspend(False)
    rig.props.setPendingInterrupt(False)
    runs = []
    assert rig.props.preemptActivity('preview', lambda *a: runs.append(a) or 'built', 'citem') == 'built'
    assert runs == [('citem',)]
    assert rig.props.isPendingSuspend() is False and rig.props.isPendingInterrupt() is False
    assert lock_flag(rig) is True
    assert rig.violations == []


def test_preempt_with_the_lock_free_takes_and_gives_it_back(rig, monkeypatch):
    """Behaviour pin (passes on 38f66b21 too)."""
    monkeypatch.setattr(rig.kodi, 'Dialog', NoDialog)
    seen = []
    assert rig.props.preemptActivity('preview', lambda: seen.append(lock_flag(rig)) or 'built') == 'built'
    assert seen == [True] and lock_flag(rig) is False


# === fix 9: legacy() yields exactly once =====================================================

def running(rig):
    return rig.props.isPseudoTVRunning()


def test_legacy_free_yields_true_sets_and_clears(rig):
    body = Body()
    with rig.props.legacy() as acquired:
        body.runs += 1
        assert running(rig) is True
    assert acquired is True and body.runs == 1 and running(rig) is False


def test_legacy_held_still_runs_the_body_and_leaves_the_flag(rig):
    """THE CRASH. 'PseudoTVRunning' already set (a third-party add-on, an interpreter that died
    mid-build): the body runs and the flag stays. On 38f66b21: RuntimeError("generator didn't yield")."""
    rig.props.setEXTProperty('PseudoTVRunning', True)
    body = Body()
    with rig.props.legacy() as acquired:
        body.runs += 1
    assert acquired is False and body.runs == 1 and running(rig) is True


def test_legacy_error_in_the_body_passes_through(rig):
    """Behaviour pin (passes on 38f66b21 too): with the flag free, a build's error comes out as itself and
    the flag is cleared."""
    with pytest.raises(ZeroDivisionError):
        with rig.props.legacy():
            raise ZeroDivisionError('the build failed')
    assert running(rig) is False


# === fix 9: buildChannels on the real flags =============================================================

class _BuildMonitor(object):
    def abortRequested(self):
        return False


class _QueService(object):
    def __init__(self):
        self.queued = []
        self.tasks = types.SimpleNamespace(chkChannels=lambda *a, **k: None)

    def _que(self, func, priority=-1, *args, **kwargs):
        self.queued.append((func, priority, args))


class _BuildSelf(object):
    """Just enough of a Builder for buildChannels up to its import-sync wait (test_imports59's shape);
    the wait answers False, so the build stops right there (skipped, re-queued)."""

    def __init__(self):
        self.service, self.monitor, self.lines, self.waits = _QueService(), _BuildMonitor(), [], 0

    def log(self, msg, level=xbmc.LOGDEBUG):
        self.lines.append((msg, level))

    def notice(self, msg):
        self.lines.append((msg, NOTICE))

    def _waitForImportsSync(self):
        self.waits += 1
        return False


CHANS = [{'id': 'c1', 'name': 'Custom One', 'number': 1, 'path': ['x']}]
SKIPPED = 'buildChannels, build skipped: another build is running (flag held)'


@pytest.fixture
def build(rig, monkeypatch):
    import builder as builder_mod
    monkeypatch.setattr(builder_mod, 'PROPERTIES', rig.props)

    def run(preview=False, me=None):
        me = _BuildSelf() if me is None else me
        result = builder_mod.Builder.buildChannels(me, list(CHANS), preview=preview, silent=False)
        return result, me
    return run


def test_a_build_with_pseudotvrunning_held_goes_on(rig, build):
    """THE CRASH, end to end on the real flags: 'PseudoTVRunning' already set; the build gets in (here as
    far as its import-sync wait), lets go of its own flag and leaves PseudoTVRunning as it found it. On
    38f66b21 buildChannels raised RuntimeError("generator didn't yield")."""
    rig.props.setEXTProperty('PseudoTVRunning', True)
    result, me = build()
    assert result is None and me.waits == 1
    assert rig.props.isRunning('Builder.buildChannels') is False
    assert running(rig) is True


def test_a_build_skipped_for_the_flag_says_so_once(rig, build):
    """THE SILENCE. Another build holds 'Builder.buildChannels': one always-written line, and nothing else changes
    (no wait, no re-queue, None returned, the other build's flag left alone). 38f66b21 logged nothing."""
    rig.props.setRunning('Builder.buildChannels', True)
    result, me = build()
    assert result is None and me.waits == 0 and me.service.queued == []
    assert me.lines.count((SKIPPED, NOTICE)) == 1
    assert [m for m, _l in me.lines if 'skipped' in m] == [SKIPPED]
    assert rig.props.isRunning('Builder.buildChannels') is True


def test_a_preview_skipped_for_the_flag_stays_quiet(rig, build):
    """Behaviour pin (passes on 38f66b21 too): a Channel Manager preview that finds the flag held logs
    nothing new and returns None."""
    rig.props.setRunning('Builder.buildChannels', True)
    result, me = build(preview=True)
    assert result is None and me.waits == 0
    assert [m for m, _l in me.lines if 'skipped' in m] == []


class _WatchingBuild(_BuildSelf):
    """_BuildSelf that notes both flags when the build reaches its import-sync wait."""

    def __init__(self, rig):
        _BuildSelf.__init__(self)
        self.rig, self.seen = rig, []

    def _waitForImportsSync(self):
        self.seen.append((self.rig.props.isRunning('Builder.buildChannels'), running(self.rig)))
        return _BuildSelf._waitForImportsSync(self)


def test_a_free_build_takes_both_flags_and_gives_them_back(rig, build):
    """Behaviour pin (passes on 38f66b21 too)."""
    result, me = build(me=_WatchingBuild(rig))
    assert me.seen == [(True, True)]
    assert rig.props.isRunning('Builder.buildChannels') is False and running(rig) is False
    assert [m for m, _l in me.lines if 'flag held' in m] == []


# === nothing the old code relied on is left ==================================================

def test_no_unbounded_wait_is_left_in_the_activity_waits():
    """The loop's only waits are CPU_CYCLE and its end is a monotonic deadline (source check)."""
    import ast
    node = kodi_faithful.method_node('kodi.py', 'Properties', '_waitLockActivity')
    assert node is not None
    text = ast.unparse(node)
    assert 'time.monotonic()' in text and 'self.monitor.waitForAbort(CPU_CYCLE)' in text
    assert 'time.time()' not in text
    for name in ('interruptActivity', 'suspendActivity'):
        body = kodi_faithful.method_node('kodi.py', 'Properties', name)
        assert "self._waitLockActivity('%s', wait)" % name in ast.unparse(body)
        assert not [n for n in ast.walk(body) if isinstance(n, ast.While)], name   # the one loop is the helper's


# === the two lines reach Kodi's log with debug logging off (the user's decision after the review) ===

def test_the_limit_line_goes_to_the_always_written_log(monkeypatch):
    """The box runs with Debug_Enable off, so logger.log would drop a WARNING. The limit line goes through
    Properties.notice -> logger.notice (kodi.py imports it as _notice), which test_imports70_always_on_log
    proves is written whatever the debug settings; nothing of it goes through log()."""
    rig = make_rig(monkeypatch)
    del rig.props.notice                                    # the real Properties.notice
    sent = []
    monkeypatch.setattr(rig.kodi, '_notice', sent.append)
    rig.props.setLockActivity(True)
    with rig.props.suspendActivity():
        pass
    assert sent == ['Properties: suspendActivity, activity wait limit: lockActivity still set after %s s; going on' % LIMIT_S]
    assert [m for m, _l in rig.logged if 'activity wait limit' in m] == []


def test_the_skipped_build_line_goes_to_the_always_written_log(monkeypatch):
    """Builder.notice -> logger.notice with the class name, as Builder.log and Service.notice do."""
    import builder as builder_mod
    sent = []
    monkeypatch.setattr(builder_mod, 'notice', sent.append)

    class Builder(object):                                  # the name only; no real Builder (its __del__ saves)
        pass

    builder_mod.Builder.notice(Builder(), SKIPPED)
    assert sent == ['Builder: ' + SKIPPED]
