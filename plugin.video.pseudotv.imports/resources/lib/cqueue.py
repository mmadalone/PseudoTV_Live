#   Copyright (C) 2025 Lunatixz
#
#
# This file is part of PseudoTV Live.
#
# PseudoTV Live is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# PseudoTV Live is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with PseudoTV Live.  If not, see <http://www.gnu.org/licenses/>.
#
# -*- coding: utf-8 -*-
from globals             import *
from fileaccess          import FileAccess
from concurrent.futures  import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeoutError

class LlNode(object):
    def __init__(self, package: tuple, priority: int=0, timer: int=0):
        self.prev      = None
        self.next      = None
        self.package   = package
        self.priority  = priority 
        self.time      = timer

class CustomQueue(object):
    futures  = set()
    min_heap = []
    # madteevee (imports fork, imports.71): Enable_Executor as last read by _chkExecutor; until a
    # read has succeeded (executorRead), its settings.xml default.
    useExecutor  = True
    executorRead = False

    def __init__(self, fifo: bool=False, lifo: bool=False, priority: bool=False, delay: bool=False, timer: bool=False, service=None):
        self.service     = service
        self.fifo        = fifo
        self.lifo        = lifo
        self.priority    = priority
        self.delay       = delay
        self.timer       = timer
        self.head        = None
        self.tail        = None
        self.nodes       = set()
        self.type        = self._getType()
        self.itemCount   = defaultdict(int)
        self._chkExecutor() # madteevee (imports fork, imports.71): useExecutor, read once here
        self.executor    = ThreadPoolExecutor(max_workers=THREAD_COUNT)
        self.popThread   = Thread(target=self._start)
        self.wrkThread   = Thread(target=self._worker)
        self.log("__init__, type = %s, delay = %s, timer = %s, min_heap = %s"%(self.type, delay, timer, len(self.min_heap)))
        self.log(f"__init_,: ENABLE_EXECUTORS = {self.useExecutor}, CORES = {CPU_COUNT}, THREADS = {THREAD_COUNT}, QUEUE_CHUNK = {QUEUE_CHUNK}, CPU_CYCLE = {CPU_CYCLE}")


    def log(self, msg, level=xbmc.LOGDEBUG):
        return log('%s [%s]: %s'%(self.__class__.__name__,self.type,msg),level)


    def _getType(self):
        if   self.fifo:     return 'FIFO'
        elif self.lifo:     return 'LIFO'
        elif self.priority: return 'PRIORITY'
        else:               return 'UNKNOWN'
        

    def _clear(self):
        self.nodes     = set()
        self.head      = None
        self.tail      = None
        self.min_heap  = []
        self.itemCount = defaultdict(int)

        
    def _chkExecutor(self, retry: bool=False):
        # madteevee (imports fork, imports.71): Enable_Executor is read here: when the queue is made,
        # after each settings save (Monitor._updateServiceSettings) and, with retry=True, by a periodic
        # refresh until a read has succeeded (executorRead); no longer on every _run.
        # _run read it about every 5 s with a typed getter on REAL_SETTINGS, the add-on's oldest
        # live xbmcaddon.Addon: the one Kodi reloads in place after every save of the add-on's
        # settings, on the saver's thread with Python's lock released
        # (xbmc/addons/AddonManager.cpp:214-225). While it re-parses settings.xml its typed getters
        # raise TypeError('Invalid setting type') (Addon.cpp:286-315); raised on the main loop's
        # thread, that ended the service on 2026-06-05, 2026-10-04 and 2026-11-07. SETTINGS reads
        # through a new handle, which Kodi never reloads in place; a failed read is None
        # (Settings._getSetting writes it at ERROR) and keeps the last good value.
        if retry and self.executorRead: return self.useExecutor
        state = SETTINGS.getSettingBool('Enable_Executor')
        if state is None: return self.useExecutor
        self.executorRead = True
        if state != self.useExecutor:
            self.useExecutor = state
            self.log('_chkExecutor, useExecutor = %s'%(state))
        return self.useExecutor


    def _run(self):
        self.log("_run")
        # madteevee (imports fork, imports.71): no settings read here; useExecutor is kept by _chkExecutor.
        if self.useExecutor:
            if self.wrkThread.is_alive():
                try:
                    self.wrkThread.join(0.1)  
                    self.log('_run, joining existing wrkThread')                          
                except Exception: pass
            elif not self.service._interrupt() and not self.service._suspend():
                self.wrkThread = Thread(target=self._worker)
                self.wrkThread.daemon = True
                self.wrkThread.start()
          
        if self.popThread.is_alive():
            try:
                self.popThread.join(0.1)  
                self.log('_run, joining existing popThread')                          
            except Exception: pass
        elif not self.service._interrupt() and not self.service._suspend():
            self.popThread = Thread(target=self._start)
            self.popThread.daemon = True
            self.popThread.start()
          
          
    def _worker(self, timeout=TIMEOUT_EXECUTOR):
        while not self.service.monitor.abortRequested():
            if self.service._interrupt() or self.service._suspend() or self.useExecutor:
                self.log("_worker, _interrupt/_suspend")
                break
            else:
                for i in range(QUEUE_CHUNK):
                    self.log(f"_worker [{i/QUEUE_CHUNK}]")
                    if self.service._interrupt() or self.service._suspend():
                        self.log("_worker, _interrupt/_suspend")
                        break
                    elif len(self.futures) > THREAD_COUNT:
                        self.log(f"_worker, waiting for jobs to complete. Max thread count reached!")
                        done, self.futures = wait(self.futures, return_when=FIRST_COMPLETED) 
                        for future in done:
                            yield future.result(timeout)
                for future in as_completed(self.futures):
                    yield future.result(timeout)
                    

    def _exe(self, func, *args, **kwargs):
        self.log(f"_exe, func = {func.__name__}")
        # madteevee (imports fork, imports.73): the job runs here, on the pop thread, and nothing is
        # kept, whatever Enable_Executor says. With it on, the job ran here all the same, then its
        # RESULT went to the thread pool (the executor's submit) and the Future that came back went
        # into the class-level set `futures`. Executor.submit takes the callable itself and calls it
        # on a pool thread, so the pool called None() (or True(), or a dict) and kept the TypeError in
        # that Future, and the set kept the Future until Kodi restarted: about 2.1 KB a job, some
        # 24,000 jobs a day (measured 2026-11-24/25). Nothing empties that set: its only reader,
        # _worker, is a generator function, so the thread _run starts on it runs nothing. Jobs still
        # run one at a time, in priority order, on this thread, and builder.py's serial builds rely
        # on that: handing the job itself to the pool (upstream's later change) would run jobs side
        # by side. A job's result is not used. Enable_Executor still switches pool.py's executor.
        func(*args, **kwargs)
            
            
    def _exists(self, package: tuple, priority: int = 0, timer: int = 0):
        if priority:
            for idx, item in enumerate(self.min_heap):
                epriority,_,epackage = item
                if package == epackage:
                    if priority < epriority:
                        try:
                            self.min_heap.pop(idx)
                            heapq.heapify(self.min_heap)  # Ensure heap property is maintained
                            self.log("_exists, replacing queue: func = %s, priority %s => %s"%(epackage[0].__name__,epriority,priority))
                        except Exception: self.log("_exists, replacing queue: func = %s, idx = %s failed!"%(epackage[0].__name__,idx))
                    else: return True
        elif timer:
            for idx, func in enumerate(self.nodes):
                if func == package[0].__name__: return True
            self.nodes.add(package[0].__name__)
        return False


    def waiting(self) -> list:
        """madteevee (imports fork, imports.76): the packages (func, args, kwargs) of the jobs
        waiting in the priority queue, in no particular order; read-only, a snapshot. Tasks.chkChannels
        reads it so the guide check queues no second build of a channel whose build already waits
        (checks_helpers.queued_build_ids). The heap's entries are (priority, count, package) tuples
        (_push). The queue has no lock: other threads push while this runs (the main loop's _que),
        so it copies the heap in one list() call, which CPython makes without letting another thread
        in, and reads only the copy. A job that is already running is no longer in the heap."""
        return [entry[2] for entry in list(self.min_heap)]


    def _push(self, package: tuple, priority: int = 0, delay: int = 0, timer: int = 0):
        if   priority == -1: priority = len(self.min_heap) + 1 #lazy FIFO
        elif delay: #lazy timer
            if not timer: timer = time.time()
            timer += delay
        
        if self.priority:
            if not self._exists(package, priority, timer):
                try:
                    self.itemCount[priority] += 1
                    self.log(f"_push, func = {package[0].__name__}, priority = {priority}")
                    heapq.heappush(self.min_heap, (priority, self.itemCount[priority], package))
                except Exception as e:
                    self.log(f"_push, func = {package[0].__name__} failed! {e}", xbmc.LOGFATAL)
                    return
        else:
            if timer and self._exists(package, priority, timer): self.log(f"{package[0].__name__} exists")
            else:
                node = LlNode(package, priority, timer)
                if self.head:
                    self.tail.next = node
                    node.prev = self.tail
                    self.tail = node
                else:
                    self.head = node
                    self.tail = node
                self.log(f"_push, func = {package[0].__name__}, timer = {timer}")
        if not self.popThread.is_alive(): self._run()
                

    def _process(self, node, fifo=True):
        package = node.package
        next_node = node.next if fifo else node.prev
        if next_node: next_node.prev = None if fifo else next_node.prev
        if node.prev: node.prev.next = None if fifo else node.prev
        if fifo: self.head = next_node
        else:    self.tail = next_node
        return package
        
        
    def _start(self):
        while not self.service.monitor.abortRequested():
            if self.service._interrupt() or self.service._suspend():
                self.log("_start, _interrupt/_suspend")
                break
            elif not self.head and not self.priority:
                self.log("_start, The queue is empty!")
                break
            elif self.priority:
                if not self.min_heap:
                    self.log("_start, The priority queue is empty!")
                    break
                else:
                    try:
                        priority, _, package = heapq.heappop(self.min_heap)
                        self._exe(package[0],*package[1],**package[2])
                    except Exception as e: self.log("_start, failed! %s"%(e), xbmc.LOGERROR)
            elif self.fifo or self.lifo:
                curr_node = self.head if self.fifo else self.tail
                if curr_node is None: break
                else:
                    try:
                        package = self._process(curr_node, fifo=self.fifo)
                        if self.timer or curr_node.time:
                            if time.time() < curr_node.time: self._push(package, timer=curr_node.time)
                            else:
                                self.nodes.remove((package[0].__name__))
                                self._exe(package[0],*package[1],**package[2])
                        else: self._exe(package[0],*package[1],**package[2])
                    except Exception as e: self.log("_start, failed! %s"%(e), xbmc.LOGERROR)
            else:
                self.log("_start, queue undefined!")
                break
        
        if self.service._shutdown(CPU_CYCLE):
            self.log("_start, _shutdown")
            return self._stop()
                
                
    def _stop(self):
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.log("_stop, finished: shutting down...")
                
                
# def quePriority(package: tuple, priority: int=0):
    # q_priority = CustomQueue(priority=True)
    # q_priority.log("quePriority")
    # q_priority._push(package, priority)
    
# def queFIFO(package: tuple, delay: int=0):
    # q_fifo = CustomQueue(fifo=True, delay=bool(delay))
    # q_fifo.log("queFIFO")
    # q_fifo._push(package, delay)
    
# def queLIFO(package: tuple, delay: int=0):
    # q_lifo = CustomQueue(lifo=True, delay=bool(delay))
    # q_lifo.log("queLIFO")
    # q_lifo._push(package, delay)
    
# def queThread(packages, delay=0):
    # q_fifo = CustomQueue(fifo=True)
    # q_fifo.log("queThread")

    # def thread_function(*package):
        # q_fifo._push(package)

    # for package in packages:
        # t = Thread(target=thread_function, args=(package))
        # t.daemon = True
        # t.start()