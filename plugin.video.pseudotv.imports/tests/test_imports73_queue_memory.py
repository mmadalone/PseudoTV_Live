# -*- coding: utf-8 -*-
"""imports.73: the service's queue keeps nothing.

The add-on's background service runs its jobs through one priority queue (cqueue.CustomQueue, made in
Service.__init__): each job on the queue's pop thread, one at a time, in priority order. With Enable_Executor on
(its settings.xml default, and the box's value) CustomQueue._exe was
    self.futures.add(self.executor.submit(func(*args, **kwargs)))
It ran the job, then handed the job's RESULT to the queue's ThreadPoolExecutor. Executor.submit takes the callable
itself, so a pool thread called None() (or True(), or a dict): the TypeError stayed in a Future, and the Future
stayed in the class-level set CustomQueue.futures. Nothing empties that set: its only reader, _worker, is a
generator function, so the thread _run starts on it runs nothing. Measured 2026-11-24/25 on Python 3.13.5 (the
build Kodi links): about 2.1 KB per job, about 24,000 jobs a day, about 50 MB a day until Kodi restarts
(~/claude-work/measure-futures/).

The fix under test: _exe calls the job and keeps nothing, whatever Enable_Executor says.

The rigs are imports.71's: the add-on's settings as Kodi 21.3 keeps them (make_env: FaithfulAddons, Kodi 21's log
levels, a fresh class-level min_heap and futures); the REAL CustomQueue over a FaithfulService (the REAL
Service._shutdown and _aborted on a FaithfulMonitor, so each pass of the pop thread ends in Kodi's
waitForAbort(CPU_CYCLE), and a wait Kodi would never end fails the test through conftest), its pop thread run
inline (InlineThread) or, where order and threads are checked, as a real thread; and for the main loop's rhythm
LoopRig (the REAL Service._start, _tasks, _que, Tasks.chkQueTimer and _chkEpochTimer, one hour on the rig clock).
  A. the proof: jobs that return None, True or a dict go the real way (_push -> _run -> the pop thread's _start ->
     _exe), and one hour of the main loop: every job ran, once, in order, with its arguments, and the queue keeps
     no Future (on 86d32b16 every job left one with Enable_Executor on:
     ~/.claude/plans/queue-memory/proof-run.txt); nothing of a job is kept once it ran (its function and
     arguments are freed), and no Future outlives its job, whatever would hold it;
  B. order, thread and one at a time: jobs queued by a job at different priorities, as the timers queue theirs;
  C. a failing job: '_start, failed! ...' once at Kodi's LOGERROR, and the queue goes on;
  D. a job's result is not used: a returned function is never called, a returned object is freed;
  E. nothing is handed to the thread pool, and a pool shut down by _stop changes nothing;
  F. memory: Python's own count (tracemalloc) over 5,000 jobs, Enable_Executor on and off;
  G. the code guard.
"""
import ast
import concurrent.futures
import gc
import threading
import time
import tracemalloc
import weakref

import pytest

import kodi_faithful
import logger
from kodi_faithful import KODI_LOG, FaithfulService, FaithfulWindows, install_windows, lib_constant, lib_source
from test_imports71_discovery_saves import CHID, InlineThread, LoopRig
from test_imports71_settings_reads import USER, addon_errors, kodi_errors, make_env

CPU_CYCLE        = lib_constant('constants.py', 'CPU_CYCLE')
SERVICE_INTERVAL = lib_constant('constants.py', 'SERVICE_INTERVAL')
ERROR            = KODI_LOG['LOGERROR']
PREFIX           = '%s-%s-' % (logger.ADDON_ID, logger.ADDON_VERSION)    # what logger.log puts before each line
T0               = 1800000000.0       # the rig's epoch (as LoopRig's)
VALUES           = ['true', 'false']  # Enable_Executor in the user's settings file: the box's value, then off
CAP_S            = 10.0               # s: the longest a test waits for a real thread
POOL_S           = 2.0                # s: the longest a test waits for a queue's pool threads to end
MARKER           = 'madteevee (imports fork, imports.73)'


# === the rig =======================================================================================

def stop_pool(queue):
    """The queue's thread pool shut down without cancelling anything (CustomQueue._stop cancels what waits): whatever
    the queue handed to its pool still runs, then the pool's threads end. They get POOL_S in all, never longer: one
    still running then fails the test, where Executor.shutdown(wait=True) would wait for it without a limit and a
    break that parks a pool thread would hang the run with no test named."""
    queue.executor.shutdown(wait=False)
    deadline = time.monotonic() + POOL_S
    threads = list(queue.executor._threads)
    for thread in threads: thread.join(max(0.0, deadline - time.monotonic()))
    assert [thread.name for thread in threads if thread.is_alive()] == [], 'pool threads still running'


@pytest.fixture
def made():
    """The queues a test made. Afterwards each one's thread pool is stopped (stop_pool): whatever a queue handed to its
    pool has run by then, and no pool thread outlives the test."""
    queues = []
    yield queues
    for queue in queues: stop_pool(queue)


def queue_env(monkeypatch, value, thread=InlineThread):
    """make_env with Enable_Executor `value` in the user's settings file; cqueue's Thread is `thread` (InlineThread:
    the pop thread works the queue through at once, as an idle one does; threading.Thread: real threads)."""
    env = make_env(monkeypatch, user=dict(USER, Enable_Executor=value))
    monkeypatch.setattr(env.cqueue, 'Thread', thread)
    return env


class QueueRig(object):
    """The REAL CustomQueue (a priority queue, as Service.__init__ makes it) over a FaithfulService whose _interrupt
    and _suspend answer False (nothing pauses the queue: on the box 'Run while playing' is on), on a rig clock that
    moves only inside Kodi's waits. tick(job, i): one pass of the main loop as the queue sees it, one job pushed as
    Service._que pushes it (priority -1, the end of the queue), then the loop's own wait (SERVICE_INTERVAL)."""

    def __init__(self, env, made):
        self.t, self.violations = T0, []
        svc = FaithfulService(self.advance, lambda: self.t, lambda: None, lambda: False, self.violations)
        svc._interrupt = lambda: False
        svc._suspend = lambda: False
        self.service = svc
        self.queue = env.cqueue.CustomQueue(priority=True, service=svc)
        made.append(self.queue)

    def advance(self, seconds):
        self.t += seconds

    def tick(self, job, i):
        self.queue._push((job, (i,), {}), -1)
        assert self.service.monitor.waitForAbort(SERVICE_INTERVAL) is False


def kept(queue):
    """The Futures the queue holds: in the class-level set (one for every queue) and in a set of the queue's own,
    should something make one. futures_alive() counts them wherever they are kept."""
    return len(type(queue).futures) + len(vars(queue).get('futures', ()))


def futures_alive():
    """How many Futures are alive in the whole process, whatever holds them: the garbage collector's count, after a
    collection (a Future is an object the collector tracks)."""
    gc.collect()
    return sum(1 for thing in gc.get_objects() if isinstance(thing, concurrent.futures.Future))


def returning(kind, ran):
    """A job that notes its number in `ran` and returns None, True or a fresh dict the size of a JSON-RPC answer,
    as the add-on's queued functions do (the design review's scan of every queued function's returns)."""
    def job(i):
        ran.append(i)
        if kind == 'None': return None
        if kind == 'True': return True
        return {'jsonrpc': '2.0', 'id': i, 'result': {'channels': [{'channelid': n, 'label': 'Channel %d' % n}
                                                                   for n in range(20)]}}
    job.__name__ = 'returns_%s' % kind
    return job


def loop_env(monkeypatch, value):
    """imports.71's denv (make_env plus Window(10000) as Kodi keeps it, for LoopRig) with Enable_Executor `value`."""
    import xbmcgui
    import kodi
    env = make_env(monkeypatch, user=dict(USER, Enable_Executor=value))
    env.windows = FaithfulWindows()
    install_windows(monkeypatch, env.windows, xbmcgui)
    env.properties = kodi.Properties()
    env.monkeypatch = monkeypatch
    return env


# === A. the proof ==================================================================================

@pytest.mark.parametrize('kind', ['None', 'True', 'dict'])
@pytest.mark.parametrize('value', VALUES)
def test_the_queue_keeps_nothing(monkeypatch, made, value, kind):
    """A, THE PROOF. 500 passes of the main loop, each pushing one job the real way (_push -> _run -> the pop
    thread's _start -> _exe), the job returning None, True or a dict. Every job ran, once, in order; the queue keeps
    no Future; no add-on ERROR line. On 86d32b16 the 'true' cases keep 500 (one failed Future per job)."""
    env = queue_env(monkeypatch, value)
    rig = QueueRig(env, made)
    queue, ran = rig.queue, []
    assert queue.useExecutor is (value == 'true') and queue.executorRead is True
    job = returning(kind, ran)
    for i in range(500): rig.tick(job, i)
    assert ran == list(range(500))
    assert kept(queue) == 0
    assert queue.min_heap == []
    assert addon_errors(env) == [] and kodi_errors(env) == [] and rig.violations == []


@pytest.mark.parametrize('value', VALUES)
def test_an_hour_of_the_main_loop_keeps_nothing(monkeypatch, made, value):
    """A, THE PROOF on the main loop's rhythm. LoopRig runs the REAL Service._start for one hour on the rig clock:
    every 5 s a pass pushes chkQueTimer's timer job, every 15 s chkQueTimer runs, the scheduled checks come on their
    timers, all through the REAL queue. At least 900 jobs ran (on the box about 1,000 an hour: the main loop's 720,
    chkQueTimer's 240, the scheduled checks), and the queue keeps nothing."""
    env = loop_env(monkeypatch, value)
    rig = LoopRig(env, [{'id': CHID, 'name': 'Cartoons'}], hours=1.0)
    queue = rig.service.priorityQUE
    made.append(queue)
    assert queue.useExecutor is (value == 'true')
    ran, exe = [], queue._exe

    def executed(func, *args, **kwargs):
        ran.append(func.__name__)
        return exe(func, *args, **kwargs)
    queue._exe = executed
    assert rig.run() is False
    assert len(ran) >= 900 and ran.count('_chkEpochTimer') >= 600 and ran.count('chkQueTimer') >= 200, len(ran)
    assert kept(queue) == 0
    assert addon_errors(env) == [] and rig.violations == []


@pytest.mark.parametrize('value', VALUES)
def test_a_job_gets_the_arguments_it_was_queued_with(monkeypatch, made, value):
    """A. Service._que queues (func, args, kwargs), and the timers pass both (Tasks._chkEpochTimer and _chkPropTimer
    forward *args and **kwargs): the job is called with exactly those, once."""
    env = queue_env(monkeypatch, value)
    rig = QueueRig(env, made)
    calls = []

    def job(*args, **kwargs):
        calls.append((args, kwargs))
    rig.queue._push((job, (1, 'two'), {'three': 3, 'four': [4]}), -1)
    rig.queue._push((job, (), {}), -1)
    assert rig.service.monitor.waitForAbort(SERVICE_INTERVAL) is False
    assert calls == [((1, 'two'), {'three': 3, 'four': [4]}), ((), {})]
    assert kept(rig.queue) == 0 and addon_errors(env) == []


@pytest.mark.parametrize('value', VALUES)
def test_a_job_and_its_arguments_are_freed_once_it_ran(monkeypatch, made, value):
    """A. Once a job ran the queue keeps nothing of it: its function, the argument and the keyword argument it was
    queued with (its package) are freed. Builds are queued as Builder(service=...).buildChannels (tasks.py), so a
    kept package would keep a Builder for each build. F can't see this: it leaves out what this file allocates, and
    the jobs and their arguments are made here. The same on 86d32b16 (a guard for later changes)."""
    env = queue_env(monkeypatch, value)
    rig = QueueRig(env, made)
    ran = []

    class Argument(object):
        pass
    arg, kwarg = Argument(), Argument()

    def job(a, k=None):
        ran.append(isinstance(a, Argument) and isinstance(k, Argument))
    refs = [weakref.ref(thing) for thing in (job, arg, kwarg)]
    rig.queue._push((job, (arg,), {'k': kwarg}), -1)
    del job, arg, kwarg                   # from here on only the queue could hold them
    assert rig.service.monitor.waitForAbort(SERVICE_INTERVAL) is False
    gc.collect()
    assert ran == [True]
    assert [ref() is None for ref in refs] == [True, True, True]
    assert rig.queue.min_heap == [] and addon_errors(env) == []


@pytest.mark.parametrize('value', VALUES)
def test_no_future_outlives_its_job(monkeypatch, made, value):
    """A, the proof whatever would hold them: kept() looks in the sets called futures; this counts every Future alive
    in the process (the garbage collector's count) before and after 500 passes, and there is none more. On 86d32b16,
    with Enable_Executor on, there are 500 more."""
    env = queue_env(monkeypatch, value)
    rig = QueueRig(env, made)
    ran = []
    job = returning('None', ran)
    before = futures_alive()
    for i in range(500): rig.tick(job, i)
    after = futures_alive()
    assert ran == list(range(500))
    assert after <= before, (before, after)


# === B. order, thread, one at a time ===============================================================

@pytest.mark.parametrize('value', VALUES)
def test_jobs_run_in_order_on_the_pop_thread_one_at_a_time(monkeypatch, made, value):
    """B. Real threads. Job 0 runs on the pop thread and queues jobs 4, 2, 5, 1, 3 and 6 at priorities 2, 3, 1, 2, 1
    and -1 (the end of the queue), as chkQueTimer's timers queue theirs. They run by priority, then in the order
    queued: 0, 5, 3, 4, 1, 2, 6 (two jobs of one priority are queued against their numbers' order, so an order by
    their arguments, or the last queued first, would show). Every job runs on the queue's pop thread (not the test's
    thread, not a pool thread) and never two at once: builder.py's serial builds rely on that. The same on 86d32b16:
    the fix changes nothing here."""
    env = queue_env(monkeypatch, value, thread=threading.Thread)
    rig = QueueRig(env, made)
    queue = rig.queue
    ran, threads, lock, done, pause = [], [], threading.Lock(), threading.Event(), threading.Event()
    running = [0, 0]                      # jobs running now, the most at once

    def job(i):
        with lock:
            running[0] += 1
            running[1] = max(running)
        threads.append(threading.current_thread())
        if i == 0:
            for n, priority in ((4, 2), (2, 3), (5, 1), (1, 2), (3, 1), (6, -1)): queue._push((job, (n,), {}), priority)
        pause.wait(0.005)                 # a job takes a moment: another one started meanwhile would overlap it
        with lock: running[0] -= 1
        ran.append(i)
        if len(ran) == 7: done.set()
    queue._push((job, (0,), {}), -1)      # from the test's thread, as the main loop pushes
    finished = done.wait(CAP_S)
    queue.popThread.join(CAP_S)
    if queue.wrkThread.ident is not None: queue.wrkThread.join(CAP_S)    # _run starts it with Enable_Executor on
    stop_pool(queue)
    assert finished and not queue.popThread.is_alive() and not queue.wrkThread.is_alive()
    assert ran == [0, 5, 3, 4, 1, 2, 6]
    assert queue.popThread is not threading.current_thread()
    assert len(threads) == 7 and all(thread is queue.popThread for thread in threads), threads
    assert running == [0, 1]
    assert rig.violations == [] and addon_errors(env) == []


# === C. a failing job ==============================================================================

@pytest.mark.parametrize('value', VALUES)
def test_a_failing_job_is_logged_once_and_the_queue_goes_on(monkeypatch, made, value):
    """C. Job 0 queues one job that raises and one after it. The exception leaves _exe as before the fix (the job
    raised before anything went to the pool), and the pop thread's _start writes it once, with its traceback, at
    Kodi 21's LOGERROR (logger.log writes ERROR lines with debug logging off, as on the box), then runs the next job.
    Nothing keeps the failing job either: its argument is freed once the error is logged (the error's traceback holds
    the job's frames, so a handler that kept the error would keep the job's arguments alive, e.g. a failed build's
    Builder). The same on 86d32b16."""
    env = queue_env(monkeypatch, value)
    rig = QueueRig(env, made)
    queue, ran, refs = rig.queue, [], []

    class Payload(object):
        pass

    def boom(i):
        raise RuntimeError('boom')

    def ok(i):
        ran.append(i)

    def first(i):
        ran.append(i)
        payload = Payload()                   # only the queued job and, while it fails, its error refer to it
        refs.append(weakref.ref(payload))
        queue._push((boom, (payload,), {}), -1)
        queue._push((ok, (2,), {}), -1)
    rig.tick(first, 0)
    assert ran == [0, 2]
    gc.collect()
    assert len(refs) == 1 and refs[0]() is None, 'the failing job is still kept'
    written = [(line, level) for line, level in env.lines if line.startswith(PREFIX)]
    assert len(written) == 1, written
    line, level = written[0]
    head, _, trace = line.partition('\n')
    assert level == ERROR
    assert head == PREFIX + 'CustomQueue [PRIORITY]: _start, failed! boom'
    assert trace.startswith('Traceback (most recent call last):\n') and trace.rstrip().endswith('RuntimeError: boom')
    assert ', in boom\n' in trace and ', in _exe\n' in trace
    assert queue.min_heap == [] and rig.violations == []


# === D. a job's result is not used =================================================================

def test_a_jobs_result_is_not_used(monkeypatch, made):
    """D. With Enable_Executor on (the box's value): a job that returns a function doesn't get that function run (on
    86d32b16 a pool thread called it), and an object a job returns is freed once the job is done: nothing keeps it.
    No queued job of the add-on returns a callable (the design review's scan of every queued function's returns)."""
    env = queue_env(monkeypatch, 'true')
    rig = QueueRig(env, made)
    called, answers = [], []

    def later():
        called.append(threading.current_thread().name)

    class Answer(object):
        pass

    def gives_function(i):
        return later

    def gives_object(i):
        answer = Answer()
        answers.append(weakref.ref(answer))
        return answer
    rig.tick(gives_function, 0)
    rig.tick(gives_object, 1)
    stop_pool(rig.queue)                        # whatever went to the pool has run
    gc.collect()
    assert called == []
    assert len(answers) == 1 and answers[0]() is None
    assert kept(rig.queue) == 0


# === E. nothing is handed to the thread pool =======================================================

def test_nothing_is_handed_to_the_thread_pool(monkeypatch, made):
    """E. A pass-through spy on ThreadPoolExecutor.submit (the class of the queue's pool, and of pool.py's): 50 passes
    with Enable_Executor on hand it nothing, and every job ran."""
    env = queue_env(monkeypatch, 'true')
    handed, submit = [], concurrent.futures.ThreadPoolExecutor.submit

    def spy(self, fn, *args, **kwargs):
        handed.append(fn)
        return submit(self, fn, *args, **kwargs)
    monkeypatch.setattr(concurrent.futures.ThreadPoolExecutor, 'submit', spy)
    rig = QueueRig(env, made)
    assert type(rig.queue.executor).submit is spy
    ran = []
    job = returning('None', ran)
    for i in range(50): rig.tick(job, i)
    assert ran == list(range(50))
    assert handed == []


def test_a_stopped_pool_changes_nothing(monkeypatch, made):
    """E. CustomQueue._stop shuts the queue's pool down. On the box that happens only as Kodi closes (the pop thread's
    pass ends in Service._shutdown, true once Kodi aborts, and _start then runs no job); here it is called on its own,
    twice, between passes. The job runner doesn't use the pool, so the jobs pushed afterwards run as before, with no
    ERROR line, and the pool never starts a thread. On 86d32b16 (Enable_Executor on) each of those jobs ran, then its
    result's hand-off raised 'cannot schedule new futures after shutdown', written at ERROR."""
    env = queue_env(monkeypatch, 'true')
    rig = QueueRig(env, made)
    queue, ran = rig.queue, []
    job = returning('None', ran)
    rig.tick(job, 0)
    queue._stop()
    queue._stop()
    for i in range(1, 4): rig.tick(job, i)
    assert ran == [0, 1, 2, 3]
    assert addon_errors(env) == [] and rig.violations == []
    assert queue.executor._threads == set() and kept(queue) == 0


# === F. memory =====================================================================================

# What tracemalloc leaves out: its own allocations, the stand-ins of kodi_faithful.py (the settings note every read,
# and logger.log reads Debug_Enable for each line: about 256 B a job; the monitor notes every wait) and this file's:
# the jobs' list of what ran, the numbers, and each job's package (its function and arguments) and result, all made
# here. So F can't see the queue keep a package or a result: test_a_job_and_its_arguments_are_freed_once_it_ran and
# test_a_jobs_result_is_not_used check those by weak reference.
LEFT_OUT = (tracemalloc.__file__, kodi_faithful.__file__, __file__)
JOBS, WARM_UP, MOST = 5000, 200, 64        # B a job at most (measured with the fix: 0-4; on 86d32b16 about 2,100)


def held():
    """A tracemalloc snapshot, without LEFT_OUT."""
    return tracemalloc.take_snapshot().filter_traces([tracemalloc.Filter(False, name) for name in LEFT_OUT])


@pytest.mark.parametrize('value', VALUES)
def test_the_queue_keeps_no_memory(monkeypatch, made, value):
    """F. Python's own count of the memory still held (tracemalloc), Enable_Executor on and off: 200 passes to warm
    up, then 5,000 passes of the real path between two snapshots, each after a full garbage collection. Under 64 B a
    job is left. On 86d32b16, with Enable_Executor on, about 2,100 B a job: the Future, its Condition and locks, the
    TypeError and its traceback, and the set's own table (with it off, nothing: the control)."""
    env = queue_env(monkeypatch, value)
    rig = QueueRig(env, made)
    ran = []
    job = returning('None', ran)
    for i in range(WARM_UP): rig.tick(job, i)
    started = not tracemalloc.is_tracing()
    if started: tracemalloc.start()
    try:
        gc.collect()
        before = held()
        for i in range(WARM_UP, WARM_UP + JOBS): rig.tick(job, i)
        gc.collect()
        after = held()
    finally:
        if started: tracemalloc.stop()
    assert ran == list(range(WARM_UP + JOBS))
    grown = after.compare_to(before, 'filename')
    total = sum(stat.size_diff for stat in grown)
    assert total < MOST * JOBS, ('%.0f B a job' % (float(total) / JOBS),
                                 ['%s: %+d B' % (stat.traceback, stat.size_diff) for stat in grown[:8]])


# === G. the code guard =============================================================================

def test_the_job_runner_hands_nothing_on():
    """G. CustomQueue._exe is the log line, then the job: one call, func(*args, **kwargs), as a statement of its own
    (its result unused); no submit, no futures, no executor, no condition, no try, no loop, no return; its comment
    names the release. Nowhere in cqueue.py is anything submitted."""
    text, tree = lib_source('cqueue.py')
    node = kodi_faithful.method_node('cqueue.py', 'CustomQueue', '_exe')
    assert node is not None
    assert [ast.unparse(statement) for statement in node.body] == ["self.log(f'_exe, func = {func.__name__}')",
                                                                   'func(*args, **kwargs)']
    names = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(node)
                                                                                 if isinstance(n, ast.Name)}
    assert names & {'submit', 'futures', 'executor', 'useExecutor'} == set()
    assert [type(n).__name__ for n in ast.walk(node) if isinstance(n, (ast.If, ast.IfExp, ast.Try, ast.Return, ast.For,
                                                                       ast.While, ast.With, ast.BoolOp))] == []
    jobs = [n for n in ast.walk(node) if isinstance(n, ast.Call) and ast.unparse(n) == 'func(*args, **kwargs)']
    assert len(jobs) == 1 and isinstance(node.body[-1], ast.Expr) and node.body[-1].value is jobs[0]
    assert MARKER in ast.get_source_segment(text, node)
    assert [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == 'submit'] == []
    assert '.submit(' not in text


def test_the_changed_code_is_python38_and_free_of_bitor():
    """G. cqueue.py parses as Python 3.8 (Kodi 19/20 users run it), uses no 3.9+ API and has no '|' operator."""
    from test_imports63_clock import py39_api_leaks
    from test_imports69_importcfg_helpers import BITOR_REVIEWED, bitor_lines
    text = lib_source('cqueue.py')[0]
    ast.parse(text, feature_version=(3, 8))
    assert py39_api_leaks(text) == [] and BITOR_REVIEWED['cqueue.py'] == [] and bitor_lines(text) == []
