#   Copyright (C) 2026 madteevee (imports fork)
#
# This file is part of PseudoTV Live.
#
# PseudoTV Live is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""imports.80: a pop-up's auto-close timer ends when the pop-up closes (kodi.py Dialog._stopAutoclose).

On 2026-12-16 a clean quit of Kodi, a minute after the update to imports.79, did not finish. Kodi waited on
one thread of utilities.py, the "What's new" run that tasks.chkVersion starts with RunScript after an
update. Dialog.textviewer arms a 300 s threading.Timer that closes the pop-up if nobody does
(timerit(self._closeTextViewer)), then shows it; closing the pop-up never ended that timer. Kodi 21.3 waits
for every thread a script started, daemon or not (xbmc/interfaces/python/PythonInvoker.cpp:382-407), and a
script run by its path ('Script invoked without an addon') never hears Kodi's abort: stop() sends it only
when the script has an add-on (:466-473). So the quit waited out the timer. okDialog arms the same timer;
qrDialog's own timer (acThread) ended only in the window's onClose, which Kodi's default Back never calls
(Back runs close(): xbmc/interfaces/legacy/Window.cpp:430-436).

Each pop-up now ends its timer once the dialog returns, however it closed: Timer.cancel() and a short
join. A pop-up left open still closes itself when its timer runs out.

Rig: the dialogs run against stand-ins for Kodi's (a dialog closed by you returns at once; one left open
waits until the timer's Dialog.Close arrives). A thread the call leaves behind fails the test; the
fixture then cancels it, so the old code's 300 s timers can't hold the test run at its end."""

import ast
import contextlib
import os
import threading
import time

import pytest

import globals as globals_mod   # first: the add-on's modules in their own import order
import kodi
import utilities

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
KODI_PY = os.path.join(ADDON, 'resources', 'lib', 'kodi.py')
CHANGELOG = os.path.join(ADDON, 'changelog.txt')

OPEN_CAP_S = 10.0   # a stand-in left open gives up after this (a test failure, never a hang)


@pytest.fixture
def dlg():
    return globals_mod.DIALOG


@pytest.fixture
def leftovers():
    """new() lists the timers (threading.Timer: timerit's and the QR window's acThread) started since the test
    began and still alive; new(every=True) lists every such thread, whatever it is (the end-to-end run: Kodi waits
    for any thread). Only timers by default, so a thread another test left running in the suite can't fail a
    test here. Afterwards every new Timer is cancelled (the old code's 300 s timers) and joined briefly."""
    before = set(threading.enumerate())

    def new(every=False):
        return [t for t in threading.enumerate()
                if t not in before and t.is_alive() and (every or isinstance(t, threading.Timer))]
    yield new
    for t in new(every=True):
        if isinstance(t, threading.Timer): t.cancel()
        t.join(2.0)


def _patch(monkeypatch, obj, name, value):
    """`value` as `name` on one of the add-on's shared objects (DIALOG, BUILTIN, PROPERTIES), in the object's
    own attributes; undone exactly: the attribute is removed again, so nothing of the test stays on the object
    (a setattr's undo would leave the old bound method there, hiding a later class-level patch)."""
    monkeypatch.setitem(vars(obj), name, value)


def _names(threads):
    return ['%s (%s)' % (t.name, type(t).__name__) for t in threads]


class _ClosedByYou(object):
    """Kodi's xbmcgui.Dialog, where you close each dialog at once: the call returns right away."""

    def __init__(self):
        self.shown = []

    def textviewer(self, heading, text, usemono=False):
        self.shown.append(('textviewer', heading, text, usemono))

    def ok(self, heading, message):
        self.shown.append(('ok', heading, message))
        return True


class _LeftOpen(object):
    """Kodi's xbmcgui.Dialog and the two builtins the auto-close uses, where nobody closes the dialog:
    the call returns once Dialog.Close(<window>) arrives (or fails after OPEN_CAP_S)."""

    def __init__(self, window):
        self.window = window
        self.open = False
        self.closed = threading.Event()
        self.builtins = []

    def _show(self):
        self.open = True
        try:
            if not self.closed.wait(OPEN_CAP_S): raise AssertionError('the dialog was never closed by its timer')
        finally:
            self.open = False

    def textviewer(self, heading, text, usemono=False):
        self._show()

    def ok(self, heading, message):
        self._show()
        return True

    def getInfoBool(self, key, param='Library'):
        return key == 'IsActive(%s)' % (self.window) and self.open

    def executebuiltin(self, key, wait=False, delay=False, condition=None):
        self.builtins.append(key)
        if key == 'Dialog.Close(%s)' % (self.window): self.closed.set()
        return True


def _leave_open(monkeypatch, dlg, window):
    stand_in = _LeftOpen(window)
    _patch(monkeypatch, dlg, 'dialog', stand_in)
    _patch(monkeypatch, dlg.builtin, 'getInfoBool', stand_in.getInfoBool)
    _patch(monkeypatch, dlg.builtin, 'executebuiltin', stand_in.executebuiltin)
    return stand_in


# ---------------------------------------------------------------- the dialog closed by you

def test_textviewer_closed_by_you_leaves_no_thread(monkeypatch, dlg, leftovers):
    shown = _ClosedByYou()
    _patch(monkeypatch, dlg, 'dialog', shown)
    assert dlg.textviewer('the changes', heading='What is new', usemono=True) is True
    assert shown.shown == [('textviewer', 'What is new', 'the changes', True)]
    assert leftovers() == [], ('the text viewer is closed, but its auto-close timer is still waiting; Kodi '
                               'waits for it before a quit can end: %s' % _names(leftovers()))


def test_okdialog_closed_by_you_leaves_no_thread(monkeypatch, dlg, leftovers):
    shown = _ClosedByYou()
    _patch(monkeypatch, dlg, 'dialog', shown)
    assert dlg.okDialog('a message', heading='PseudoTV') is True   # the dialog's answer is passed on
    assert shown.shown == [('ok', 'PseudoTV', 'a message')]
    assert leftovers() == [], ('the OK box is closed, but its auto-close timer is still waiting: %s'
                               % _names(leftovers()))


class _StoppedByKodi(object):
    """Kodi's forced stop of a script (5 s after its quit began) raises SystemExit in the script's threads;
    here the dialog call raises it."""

    def textviewer(self, heading, text, usemono=False):
        raise SystemExit('Kodi stopped the script')

    def ok(self, heading, message):
        raise SystemExit('Kodi stopped the script')


@pytest.mark.parametrize('kind', ['textviewer', 'okDialog'])
def test_dialog_stopped_by_kodi_leaves_no_thread(monkeypatch, dlg, leftovers, kind):
    _patch(monkeypatch, dlg, 'dialog', _StoppedByKodi())
    with pytest.raises(SystemExit):   # passed on unchanged
        if kind == 'textviewer': dlg.textviewer('t')
        else:                    dlg.okDialog('m')
    assert leftovers() == [], ('Kodi stopped the dialog, but its auto-close timer is still waiting: %s'
                               % _names(leftovers()))


def test_no_autoclose_starts_no_thread(monkeypatch, dlg, leftovers):
    shown = _ClosedByYou()
    _patch(monkeypatch, dlg, 'dialog', shown)
    assert dlg.textviewer('t', autoclose=0) is True
    assert dlg.okDialog('m', autoclose=0) is True
    assert len(shown.shown) == 2
    assert leftovers() == []


# ---------------------------------------------------------------- the dialog left open: the auto-close still works

@pytest.mark.parametrize('kind, window', [('textviewer', 'textviewer'), ('okDialog', 'okdialog')])
def test_left_open_the_timer_still_closes_it(monkeypatch, dlg, leftovers, kind, window):
    stand_in = _leave_open(monkeypatch, dlg, window)
    started = time.monotonic()
    if kind == 'textviewer': assert dlg.textviewer('t', autoclose=0.2) is True
    else:                    assert dlg.okDialog('m', autoclose=0.2) is True
    assert stand_in.builtins == ['Dialog.Close(%s)' % (window)], 'the timer must close its own dialog, once'
    assert time.monotonic() - started < OPEN_CAP_S
    assert leftovers() == [], 'the timer that closed the dialog must be gone too: %s' % _names(leftovers())


# ---------------------------------------------------------------- the QR code window

class _Control(object):
    def setLabel(self, *args): pass
    def setImage(self, *args): pass
    def setText(self, *args): pass


def _qr_window(how):
    """xbmcgui.WindowXMLDialog's stand-in for QRCode. doModal runs onInit (which starts acThread), then:
    'back': Kodi's default Back, close() without the window's onClose; 'button': the window's own button
    (onClick 40003 -> onClose); 'open': nobody, until acThread's onClose closes it."""
    class _Window(object):
        def __init__(self, *args, **kwargs): pass
        def getControl(self, control_id): return _Control()
        def setFocus(self, control): pass

        def close(self):
            self._closed.set()

        def doModal(self):
            self._closed = threading.Event()
            self.onInit()
            if   how == 'back':   self.close()
            elif how == 'button': self.onClick(40003)
            if not self._closed.wait(OPEN_CAP_S): raise AssertionError('the QR window was never closed')
    return _Window


@pytest.mark.parametrize('how', ['back', 'button', 'open'])
def test_qrdialog_leaves_no_thread(monkeypatch, dlg, leftovers, how):
    monkeypatch.setattr(kodi.xbmcgui, 'WindowXMLDialog', _qr_window(how))
    _patch(monkeypatch, dlg.builtin, 'busy_dialog', lambda *args, **kwargs: contextlib.nullcontext())
    monkeypatch.setattr(kodi.FileAccess, 'exists', staticmethod(lambda path: True))   # no QR image written
    _patch(monkeypatch, dlg.properties, 'isRunning', lambda key: False)
    _patch(monkeypatch, dlg.properties, 'chkRunning', lambda key: contextlib.nullcontext(True))
    started = time.monotonic()
    autoclose = 0.2 if how == 'open' else kodi.AUTOCLOSE_DELAY
    assert dlg.qrDialog('a-page-to-open', 'a message', autoclose=autoclose) is True
    assert time.monotonic() - started < OPEN_CAP_S
    assert leftovers() == [], ('the QR window is closed (%s), but its auto-close timer is still waiting: %s'
                               % (how, _names(leftovers())))


# ---------------------------------------------------------------- the helper

def test_stop_autoclose_helper(leftovers):
    stop = kodi.Dialog._stopAutoclose
    stop(None)                                   # no timer: nothing to do
    unstarted = threading.Timer(300, lambda: None)
    stop(unstarted)                              # never started (its window never opened): no error
    ran = []
    waiting = threading.Timer(300, lambda: ran.append(1))
    waiting.start()
    stop(waiting)
    assert not waiting.is_alive() and ran == []  # cancelled before it ran, and gone

    errors = []
    def own():                                   # from the timer's own thread: no join of itself
        try: stop(threading.current_thread())
        except Exception as e: errors.append(e)
    fired = threading.Timer(0.01, own)
    fired.start()
    fired.join(OPEN_CAP_S)
    assert errors == [] and not fired.is_alive()
    assert leftovers() == []


# ---------------------------------------------------------------- the 2026-12-16 run, end to end

def test_whats_new_run_leaves_no_thread(monkeypatch, dlg, leftovers):
    """utilities.py Show_Changelog, as RunScript starts it after an update, with the real changelog:
    when the script's main part returns, no thread of it may be left (Kodi's 'waiting on thread')."""
    shown = _ClosedByYou()
    _patch(monkeypatch, dlg, 'dialog', shown)
    monkeypatch.setattr(utilities, 'CHANGELOG_FLE', CHANGELOG)
    utilities.Utilities()._run(['utilities.py', 'Show_Changelog'])
    assert [s[0] for s in shown.shown] == ['textviewer'], 'the "What\'s new" pop-up must still show, once'
    assert leftovers(every=True) == [], ('after the "What\'s new" run, Kodi would wait on: %s'
                                         % _names(leftovers(every=True)))


# ---------------------------------------------------------------- tripwire: every auto-close timer is ended

def _calls(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call): yield sub


def _arms_autoclose(call):
    """timerit(self._close...)(...) or Timer(...), the two ways a Dialog method arms an auto-close."""
    f = call.func
    if isinstance(f, ast.Name) and f.id == 'Timer': return True
    if isinstance(f, ast.Name) and f.id == 'timerit' and call.args:
        a = call.args[0]
        return isinstance(a, ast.Attribute) and a.attr.startswith('_close')
    return False


def test_every_dialog_autoclose_timer_is_stopped():
    with open(KODI_PY, encoding='utf-8') as fh: tree = ast.parse(fh.read())
    dialog = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Dialog']
    assert len(dialog) == 1
    arming, unstopped = [], []
    for method in dialog[0].body:
        if not isinstance(method, ast.FunctionDef): continue
        if not any(_arms_autoclose(c) for c in _calls(method)): continue
        arming.append(method.name)
        stops = any(isinstance(c.func, ast.Attribute) and c.func.attr == '_stopAutoclose' for c in _calls(method))
        if not stops: unstopped.append(method.name)
    assert sorted(arming) == ['okDialog', 'qrDialog', 'textviewer'], arming   # a new one: add it here, and stop it
    assert unstopped == [], ('these Dialog methods arm an auto-close timer and never end it: %s' % unstopped)
