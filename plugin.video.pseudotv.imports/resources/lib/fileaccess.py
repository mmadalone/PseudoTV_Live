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
import codecs, shutil, errno, threading
import io

from variables   import *
from logger      import log

#constants 
DEFAULT_ENCODING = "utf-8"


# madteevee (imports fork, imports.75): the hidden data in a guide description
# ([COLOR item="..."][/COLOR], Globals._encodePlot) is a compressed pickle, and
# a pickle can name any Python function for the unpickler to call. The add-on
# writes that marker only on its own Custom programmes, but it decodes it from
# whatever programme the TV shows (the restart and replay-end checks, the
# context menu), imported ones included, whose text comes from the internet: a
# crafted description could have run code inside Kodi (2026-12-02 review, F1).
# That path now unpacks plain data only: the "Restricting Globals" pattern of
# Python's pickle documentation with nothing allowed. find_class is called
# only for the opcodes that name an object (GLOBAL, STACK_GLOBAL, EXT*); the
# add-on's own payloads are protocol-4 dicts of plain values that name none
# (all 5,615 in the guide on 2026-12-02), so they decode exactly as before and
# at the same C speed. Every other pickle reader (cache.db, the memory cache,
# window properties, the player's info, 'vid') is unchanged.
class _RefusedGlobal(pickle.UnpicklingError):
    """The data named an object to build (its 'module.name', cut to 80 characters)."""


class _PlainUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        raise _RefusedGlobal(repr('%s.%s' % (module, name))[:80])


class FileAccess(object):
    # imports.75: whether loadPlainPICKLE has written its refusal at ERROR this
    # session (once; later refusals go to DEBUG), and the lock around that.
    _plainRefusalLogged = False
    _plainRefusalLock   = threading.Lock()

    @staticmethod
    def _getMD5(text):
        if not isinstance(text, (str, bytes, bytearray)): text = FileAccess.dumpPICKLE(text)
        if isinstance(text, str): text = text.encode(DEFAULT_ENCODING)
        return hashlib.md5(text).hexdigest().upper()


    @staticmethod
    def _encodeString(text, encoding=DEFAULT_ENCODING):
        try:
            if not text: return ""
            if isinstance(text, str): data = text.encode(encoding)
            else:                     data = FileAccess.dumpPICKLE(text)
            return urllib.parse.quote(base64.b64encode(zlib.compress(data, level=1)).decode('ascii'))
        except Exception as e:
            log(f"_encodeString failed! {e}", xbmc.LOGERROR)
            return ""


    @staticmethod
    def _decodeString(text='', encoding=DEFAULT_ENCODING, plain=False):
        # imports.75: plain=True (the guide-description path, Globals._decodePlot)
        # unpacks plain data only (loadPlainPICKLE); every other caller unchanged.
        try:
            if not text: return ""
            if isinstance(text, str) and '%' in text: text = urllib.parse.unquote(text)
            if isinstance(text, str):                 text = text.encode('ascii')
            missing_padding = len(text) % 4
            if missing_padding: text += b'=' * (4 - missing_padding)
            decompressed = zlib.decompress(base64.b64decode(text))
            if decompressed.startswith(b'\x80'):
                if plain: return FileAccess.loadPlainPICKLE(decompressed)
                return FileAccess.loadPICKLE(decompressed)
            return decompressed.decode(encoding)
        except (UnicodeDecodeError, zlib.error, base64.binascii.Error) as e:
            log(f"_decodeString failed to decompress/decode! {e}", xbmc.LOGERROR)
            return "" # Return empty so the addon can overwrite the bad data
        except Exception as e:
            log(f"_decodeString failed! {e}", xbmc.LOGERROR)
            return ""
            
            
    @staticmethod
    def dumpPICKLE(item={}, fle=None):
        try:
            if fle and hasattr(item,'write'):        
                pickle.dump(item, fle)
                return True
            if isinstance(item, (bytes, bytearray)): return item
            return pickle.dumps(item)
        except Exception as e:
            log('FileAccess: dumpPICKLE failed! %s'%(e), xbmc.LOGERROR)
            return None
        
        
    @staticmethod
    def loadPICKLE(item="", encoding=DEFAULT_ENCODING):
        try:        
            if not item:              return None
            if hasattr(item,'read'):  return pickle.load(item)
            if isinstance(item, str): item = item.encode('latin-1')
            return pickle.loads(item)
        except pickle.UnpicklingError: pass
        except Exception as e:
            log('FileAccess: loadPICKLE failed! %s'%(e), xbmc.LOGERROR)
            return None


    @staticmethod
    def loadPlainPICKLE(item=b""):
        """madteevee (imports fork, imports.75): loadPICKLE for data from a
        guide description: plain values only (see _PlainUnpickler). Data that
        names an object to build is not unpacked: None, and an ERROR line the
        first time this session (later ones at DEBUG), naming what it asked
        for. Other undecodable data gives None as loadPICKLE does (a damaged
        pickle silently, anything else at ERROR)."""
        try:
            if not item: return None
            return _PlainUnpickler(io.BytesIO(item)).load()
        except _RefusedGlobal as e:
            with FileAccess._plainRefusalLock:
                first = not FileAccess._plainRefusalLogged
                FileAccess._plainRefusalLogged = True
            log('FileAccess: loadPlainPICKLE, a guide description held hidden data naming %s; not unpacked%s'
                % (e, ' (written once per session)' if first else ''), xbmc.LOGERROR if first else xbmc.LOGDEBUG)
            return None
        except pickle.UnpicklingError:
            return None
        except Exception as e:
            log('FileAccess: loadPlainPICKLE failed! %s'%(e), xbmc.LOGERROR)
            return None

        
    @staticmethod
    def dumpJSON(item={}, fle=None, idnt=None, sortkey=False, separators=(',', ':')):
        try:
            if fle and hasattr(item,'write'):    
                json.dump(item, fle, indent=idnt, sort_keys=sortkey, separators=separators)
                return True
            if isinstance(item, (str, bytes)): return item
            return json.dumps(item, indent=idnt, sort_keys=sortkey, separators=separators)
        except Exception as e:
            log('FileAccess: dumpJSON failed! %s'%(e), xbmc.LOGERROR)
            return ''
            
        
    @staticmethod
    def loadJSON(item=""):
        try:
            if not item: return {}
            if isinstance(item, (dict, list)): return item
            if hasattr(item, 'read'):          return json.load(item)
            if isinstance(item, (str, bytes)): return json.loads(item)
        except Exception as e:
            log('FileAccess: loadJSON failed! %s'%(e), xbmc.LOGERROR)
            return {}
        
        
    @staticmethod
    def getJSON(file):
        data = {}
        fle = None
        try:
            fle  = FileAccess.open(file,'r')
            data = FileAccess.loadJSON(fle.read())
        except Exception as e: log('FileAccess: getJSON failed! %s\nfile = %s'%(e,file), xbmc.LOGERROR)
        finally:
            if fle is not None and hasattr(fle, 'close'): fle.close()
        return data


    @staticmethod
    def setJSON(file, data):
        # imports.59 (S3): atomic and honest. getJSON reads without the lock
        # while the old in-place write truncated the file first, so a reader
        # (every Channels() construction) could catch a half-written
        # channels.json, and a dumpJSON error ('' result) was written over
        # the file while still returning True.
        #   1. Serialise first -- same indent and separators as dumpJSON, but
        #      errors raise. Unserialisable or empty data returns False
        #      before the file is touched.
        #   2. Local files: write a temp file in the same folder, flush +
        #      fsync, os.replace onto the real path (renderers.write_atomic
        #      pattern), all inside the existing FileLock (it locks a
        #      separate <name>.lock file). True only after the replace.
        #      The temp name is per writer, <file>.<pid>.<thread id>.tmp:
        #      FileLock only serialises threads of one Python interpreter,
        #      and the service and a Kodi script (Channel Manager, context
        #      menu) saving at the same instant must never share a temp file.
        #   3. Paths that don't translate to a local file keep the in-place
        #      VFS write.
        try:
            if isinstance(data, (str, bytes)): content = data   # dumpJSON passes text through as-is
            else: content = json.dumps(data, indent=4, sort_keys=False, separators=(',', ':'))
        except Exception as e:
            log('FileAccess: setJSON, not written (data not serialisable): %s\nfile = %s'%(e,file), xbmc.LOGERROR)
            return False
        if not content:
            log('FileAccess: setJSON, not written (empty data)\nfile = %s'%(file), xbmc.LOGERROR)
            return False
        if isinstance(content, str): content = content.encode(DEFAULT_ENCODING, 'backslashreplace')  # as VFSFile.write
        with FileLock(file):
            real_path = FileAccess._localPath(file)
            if real_path is None:
                fle = None
                try:
                    fle = FileAccess.open(file, 'w')
                    return fle.write(content) is not False   # xbmcvfs.File.write returns False on failure
                except Exception as e:
                    log('FileAccess: setJSON failed! %s\nfile = %s'%(e,file), xbmc.LOGERROR)
                    return False
                finally:
                    if fle is not None and hasattr(fle, 'close'): fle.close()
            tmp = '%s.%d.%d.tmp' % (real_path, os.getpid(), threading.get_ident())
            try:
                folder = os.path.dirname(real_path)
                if folder and not os.path.isdir(folder): os.makedirs(folder, exist_ok=True)
                with open(tmp, 'wb') as fle:
                    fle.write(content)
                    fle.flush()
                    # Same tolerance as renderers.write_atomic: a filesystem
                    # without fsync still gets the atomic replace.
                    try: os.fsync(fle.fileno())
                    except OSError as fe: log('FileAccess: setJSON, fsync unavailable for %s: %s'%(tmp,fe), xbmc.LOGDEBUG)
                os.replace(tmp, real_path)
                return True
            except Exception as e:
                log('FileAccess: setJSON failed! %s\nfile = %s'%(e,file), xbmc.LOGERROR)
                try:
                    if os.path.exists(tmp): os.unlink(tmp)
                except OSError as ce:
                    log('FileAccess: setJSON, could not remove %s: %s'%(tmp,ce), xbmc.LOGWARNING)
                return False


    @staticmethod
    def _localPath(file):
        """imports.59: the real filesystem path of `file` when it translates
        to a local file (special:// or a plain path), else None (smb://,
        nfs://... stay on Kodi's VFS)."""
        try: real_path = FileAccess.translatePath(file)
        except Exception as e:
            log('FileAccess: _localPath, translatePath failed for %s: %s'%(file,e), xbmc.LOGWARNING)
            return None
        if not isinstance(real_path, str) or not real_path or '://' in real_path or not os.path.isabs(real_path):
            return None
        return real_path


    @staticmethod
    def open(filename, mode, encoding=DEFAULT_ENCODING):
        # monitor    = MONITOR()
        # start_time = time.time()
        # lock_path  = '%s.lock' % (os.path.splitext(filename.strip('\\'))[0])
        # while not monitor.abortRequested() and FileAccess.exists(lock_path):
            # if not FileAccess.exists(lock_path): break
            # elif (time.time() - start_time) >= LOCK_MAX_FILE_TIMEOUT:
                # log(f"FileAccess: Timeout waiting for lock to clear on {filename}", xbmc.LOGWARNING)
                # break
            # elif monitor.waitForAbort(LOCK_MAX_FILE_DELAY): break
        # del monitor
        
        try:
            return VFSFile(filename, mode)
        except UnicodeDecodeError:
            return FileAccess.open(filename, mode, encoding)

                
    @staticmethod
    @contextmanager
    def stream(filename, mode='r', encoding=DEFAULT_ENCODING):
        """
        A context manager/decorator that opens a file stream, 
        yields the file object, and ensures it's closed.
        
        with FileAccess.stream("special://profile/settings.xml") as f:
            content = f.read()
        """
        f = FileAccess.open(filename, mode, encoding)
        try: yield f
        finally: f.close()


    @staticmethod
    def _getFolderPath(path):
        head, tail  = os.path.split(path)
        last_folder = os.path.basename(head)
        return os.path.join(last_folder, tail)
        
        
    @staticmethod
    def _getShortPath(path, max_parts=3):
        parts = path.split(os.sep)
        if len(parts) > max_parts:
            return f"...{os.sep}{os.path.join(*parts[-max_parts:])}"
        return path
        
        
    @staticmethod
    def listdir(path):
        if FileAccess.exists(path):
            return xbmcvfs.listdir(path)
        return [],[]


    @staticmethod
    def mkdirs(path):
        if not path.endswith(("/","\\")): path = "%s/"%(path)
        return xbmcvfs.mkdirs(path)


    @staticmethod
    def translatePath(path):
        if '@' in path: path = path.split('@')[1]
        return xbmcvfs.translatePath(path)


    @staticmethod
    def copyFolder(src, dir, dia=None, move=False):
        log('FileAccess: copyFolder %s to %s'%(src,dir))
        if not FileAccess.exists(dir): FileAccess.makedirs(dir)
        if not dia is None: dia = dia._updateProgress(dia, 0, message='%s\n%s'%(LANGUAGE(32051),src))

        subs, files = FileAccess.listdir(src)
        for fidx, file in enumerate(files):
            if not dia is None: dia = dia._updateProgress(dia, int(fidx*100)//len(files), message=f'copying {file} {int(fidx*100)//len(files)}%\n{fidx}/{len(files)}')
            if move: FileAccess.move(os.path.join(src, file), os.path.join(dir, file))
            else:    FileAccess.copy(os.path.join(src, file), os.path.join(dir, file))
        
        for sidx, sub in enumerate(subs):
            if not dia is None: dia = dia._updateProgress(dia, int(sidx*100)//len(subs), message=f'copying {sub} {int(sidx*100)//len(subs)}%\n{sidx}/{len(subs)}')
            dia = FileAccess.copyFolder(os.path.join(src, sub), os.path.join(dir, sub), dia, move)
        return dia
        

    @staticmethod
    def copy(orgfilename, newfilename):
        log('FileAccess: copying %s to %s'%(orgfilename,newfilename))
        dir, file = os.path.split(newfilename)
        if not FileAccess.exists(dir): FileAccess.makedirs(dir)
        return xbmcvfs.copy(orgfilename, newfilename)


    @staticmethod
    def move(orgfilename, newfilename):
        log('FileAccess: moving %s to %s'%(orgfilename,newfilename))
        if FileAccess.copy(orgfilename, newfilename):
            return FileAccess.delete(orgfilename)
        

    @staticmethod
    def delete(filename):
        try: return xbmcvfs.delete(filename)
        except Exception as e: log('FileAccess: delete failed! %s'%(e), xbmc.LOGERROR)
        
        
    @staticmethod
    def exists(path):
        if path.startswith('stack://'):
            try: path = (path.split('stack://')[1].split(' , '))[0]
            except Exception as e: log('FileAccess: exists failed! %s'%(e), xbmc.LOGERROR)
        try:
            root, ext = os.path.splitext(path)
            if not ext and not path.endswith(("/","\\")): 
                path = os.path.join(path,'')
            exists = xbmcvfs.exists(path)
        except UnicodeDecodeError:
            exists = os.path.exists(xbmcvfs.translatePath(path))
        log('FileAccess: path = %s, exists = %s'%(path,exists))
        return exists


    @staticmethod
    def openSMB(filename, mode, encoding=DEFAULT_ENCODING):
        fle = 0
        if os.name.lower() == 'nt':
            newname = '\\\\' + filename[6:]
            try:    fle = codecs.open(newname, mode, encoding)
            except Exception: fle = 0
        return fle


    @staticmethod
    def existsSMB(filename):
        if os.name.lower() == 'nt':
            filename = '\\\\' + filename[6:]
            return FileAccess.exists(filename)
        return False


    @staticmethod
    def rename(path, newpath):       
        log("FileAccess: rename %s to %s"%(path,newpath))
        if not FileAccess.exists(path):
            return False
        
        try:
            if xbmcvfs.rename(path, newpath):
                return True
        except Exception as e: 
            log("FileAccess: rename, failed! %s"%(e), xbmc.LOGERROR)

        try:
            if FileAccess.move(path, newpath):
                return True
        except Exception as e: 
            log("FileAccess: move, failed! %s"%(e), xbmc.LOGERROR)
           
        if path[0:6].lower() == 'smb://' or newpath[0:6].lower() == 'smb://':
            if os.name.lower() == 'nt':
                log("FileAccess: Modifying name")
                if path[0:6].lower() == 'smb://':
                    path = '\\\\' + path[6:]

                if newpath[0:6].lower() == 'smb://':
                    newpath = '\\\\' + newpath[6:]        
        
        if not os.path.exist(xbmcvfs.translatePath(path)):
            return False
        
        try:
            log("FileAccess: os.rename")
            os.rename(xbmcvfs.translatePath(path), xbmcvfs.translatePath(newpath))
            return True
        except Exception as e: 
            log("FileAccess: os.rename, failed! %s"%(e), xbmc.LOGERROR)
 
        try:
            log("FileAccess: shutil.move")
            shutil.move(xbmcvfs.translatePath(path), xbmcvfs.translatePath(newpath))
            return True
        except Exception as e: 
            log("FileAccess: shutil.move, failed! %s"%(e), xbmc.LOGERROR)

        log("FileAccess: OSError")
        raise OSError()


    @staticmethod
    def removedirs(path, force=True):
        if len(path) == 0: return False
        elif(xbmcvfs.exists(path)):
            return True
        try: 
            success = xbmcvfs.rmdir(dir, force=force)
            if success: return True
            else: raise
        except Exception: 
            try: 
                os.rmdir(xbmcvfs.translatePath(path))
                if os.path.exists(xbmcvfs.translatePath(path)):
                    return True
            except Exception: log("FileAccess: removedirs failed!", xbmc.LOGERROR)
            return False
            
            
    @staticmethod
    def makedirs(directory):
        try:  
            os.makedirs(xbmcvfs.translatePath(directory))
            return os.path.exists(xbmcvfs.translatePath(directory))
        except Exception:
            return FileAccess._makedirs(directory)
            
            
    @staticmethod
    def _makedirs(path):
        if len(path) == 0:
            return False

        if(xbmcvfs.exists(path)):
            return True

        success = xbmcvfs.mkdir(path)
        if success == False:
            if path == os.path.dirname(xbmcvfs.translatePath(path)): return False
            if FileAccess._makedirs(os.path.dirname(xbmcvfs.translatePath(path))):
                return xbmcvfs.mkdir(path)
        return xbmcvfs.exists(path)


class VFSFile(object):
    # madteevee (imports fork, imports.75): reads pass Kodi's own answers on.
    # Kodi's xbmcvfs.File.read(n) reads n BYTES and decodes them strictly as
    # UTF-8 (xbmc/interfaces/legacy/File.h read -> File.cpp readBytes; 0, or
    # more than the file holds, reads the rest of the file). A piece that ends
    # inside an accented letter ("é" is two bytes) is refused. readlines read
    # 1,024-byte pieces and, on that refusal, fell back to raw bytes it could
    # not join: the whole playlist read as empty, every own channel vanished
    # from the TV and was rebuilt from episode 1 (2026-12-02 review, E2). Now
    # read() is the whole file decoded in one piece and readlines splits it;
    # a file that is not UTF-8 raises, and each caller reports it (M3U marks
    # its copy "load failed"). The bytes fallback (it returned the NEXT piece
    # as a bytearray, the failed one being used up), the chunked readline /
    # read_in_chunks (unused elsewhere; they also stopped silently while Kodi
    # was closing) and their monitor are gone. A count still reads exactly
    # that many bytes, decoded strictly, for the media parsers' 4-letter
    # tags; 'rb' stays a text read, as before (those parsers compare text).

    def __init__(self, filename, mode):
        if mode == 'w':
            if not FileAccess.exists(filename): 
                FileAccess.makedirs(os.path.split(filename)[0])
            self.currentFile = xbmcvfs.File(filename, 'wb')
        else:
            self.currentFile = xbmcvfs.File(filename, 'r')
        log("VFSFile: __init__, Opening %s"%filename, xbmc.LOGDEBUG)

        if self.currentFile == None:
            log("VFSFile: __init__, Couldnt open %s"%filename, xbmc.LOGERROR)


    def read(self, bytes=0):
        """0 (the default): the rest of the file, decoded in one piece; a count:
        exactly that many bytes, decoded strictly (Kodi's File.read). A decode
        error raises UnicodeDecodeError (imports.75: no bytes fallback)."""
        return self.currentFile.read(bytes)


    def readBytes(self, bytes=0):
        return self.currentFile.readBytes(bytes)
        
        
    def write(self, buffer):
        if not isinstance(buffer, (bytes, bytearray)):
            buffer = buffer.encode(DEFAULT_ENCODING, 'backslashreplace')
        return self.currentFile.write(buffer)
        
        
    def close(self):
        return self.currentFile.close()


    def seek(self, bytes, offset=1):
        return self.currentFile.seek(bytes, offset)


    def size(self):
        return self.currentFile.size()


    def tell(self):
        try:    return self.currentFile.tell()
        except Exception: return self.currentFile.seek(0, 1)
        

    def readlines(self):
        """The rest of the file split at each '\\n' (the same list as before:
        no line keeps its '\\n'; a '\\r' stays). Raises when it can't be read
        or decoded (imports.75: read in one piece, see the class comment)."""
        return self.read().split('\n')


class FileLock(object):
    monitor = MONITOR()
    # madteevee (imports fork): per-canonical-path locking. The previous
    # `thread_lock = Lock()` was a SINGLE class-level mutex shared across
    # every FileLock instance, so a wait on file A blocked acquires on
    # files B, C, D process-wide. The class-level lock was historically
    # a workaround for an @debounceit × FileLock deadlock that no longer
    # exists (M3U._save / XMLTVS._save now use atomic _writeAtomic and do
    # not take a FileLock). Two layers replace it:
    #   _registry_lock — guards the dict only, held for microseconds.
    #   _path_locks    — canonical absolute path → per-path mutex.
    # The dict is bounded in practice (~50 entries for this addon) and
    # is intentionally never cleaned up: removing an entry while another
    # thread is mid-acquire would split the mutex (two threads end up
    # with different Lock objects for the same path → no mutual exclusion).
    _registry_lock = Lock()
    _path_locks    = {}

    # https://github.com/dmfrey/FileLock
    """ A file locking mechanism that has context-manager support so
        you can use it in a with statement. This should be relatively cross
        compatible as it doesn't rely on msvcrt or fcntl for the locking.
    """

    def __init__(self, filename, timeout=LOCK_MAX_FILE_TIMEOUT, delay: float=LOCK_MAX_FILE_DELAY):
        # Canonicalize once. translatePath handles Kodi VFS schemes
        # (special://, etc.); normpath collapses `..` and separator quirks
        # so two callers targeting the same file under different spellings
        # converge on the same dict key + lockfile name.
        self.canonical = os.path.normpath(FileAccess.translatePath(filename))
        self.lockfile  = '%s.lock' % (os.path.splitext(self.canonical)[0])
        self.timeout   = timeout
        self.delay     = delay
        self.fd        = None
        self.is_locked = False
        with FileLock._registry_lock:
            self._path_lock = FileLock._path_locks.setdefault(self.canonical, Lock())


    def __del__(self):
        try: self.release()
        except Exception: pass


    def acquire(self):
        start_time = time.time()
        while not self.monitor.abortRequested():
            # Bounded wait on the per-path mutex so a Kodi shutdown signal
            # still wakes us up promptly.
            if self._path_lock.acquire(timeout=self.delay):
                try:
                    self.fd = FileAccess.open(self.lockfile, 'w')
                    self.is_locked = True
                    return
                except Exception as e:
                    # File-open failed AFTER we got the mutex — never leave
                    # the per-path mutex held on failure.
                    self._path_lock.release()
                    log("FileLock, Failed! %s"%(e), xbmc.LOGERROR)
                    if self.timeout is None:
                        raise Exception("FileLock: Could not acquire lock.\n%s"%(e))
                    if (time.time() - start_time) >= self.timeout:
                        raise Exception("FileLock: Timeout occurred.\n%s"%(e))
                    if self.monitor.waitForAbort(self.delay):
                        return
            elif self.timeout is not None and (time.time() - start_time) >= self.timeout:
                raise Exception("FileLock: Timeout acquiring per-path mutex")


    def release(self):
        if not self.is_locked:
            return
        try:
            if hasattr(self.fd, 'close'):
                self.fd.close()
            # Delete the on-disk lockfile INSIDE the held per-path mutex.
            # Previously delete ran after is_locked=False with no lock at
            # all, so another thread could re-acquire the lockfile before
            # this one deleted it. With the per-path mutex held until the
            # finally block, a waiter never sees that gap.
            FileAccess.delete(self.lockfile)
        finally:
            self.is_locked = False
            self.fd        = None
            self._path_lock.release()


    def __enter__(self):
        if not self.is_locked:
            self.acquire()
        return self


    def __exit__(self, type, value, traceback):
        self.release()