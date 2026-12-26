"""One UTF-8 packet per local named-pipe connection. No file or console output."""

import atexit
import threading
import uuid

import pywintypes
import win32api
import win32event
import win32file
import win32pipe
import win32security
import winerror


LIMIT = 16 * 1024
_INSTANCES = 6


def _current_user():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    try:
        sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        token.Close()
    acl = win32security.ACL()
    acl.AddAccessAllowedAce(win32security.ACL_REVISION, win32file.FILE_ALL_ACCESS, sid)
    descriptor = win32security.SECURITY_DESCRIPTOR()
    descriptor.SetSecurityDescriptorDacl(True, acl, False)
    attrs = pywintypes.SECURITY_ATTRIBUTES()
    attrs.SECURITY_DESCRIPTOR = descriptor
    attrs.bInheritHandle = False
    return attrs


class Pipe:
    """Background receiver. The callback should enqueue work on its app thread."""

    def __init__(self, incoming_callable):
        self.name = r"\\.\pipe\ChatBar-" + uuid.uuid4().hex
        self._incoming = incoming_callable
        self._stop = win32event.CreateEvent(None, True, False, None)
        self._threads = []
        self._closed = False
        user = _current_user()
        try:
            for _ in range(_INSTANCES):
                # Duplex access allows MSVCRT r+b. The server only reads.
                handle = win32pipe.CreateNamedPipe(
                    self.name, win32pipe.PIPE_ACCESS_DUPLEX | win32file.FILE_FLAG_OVERLAPPED,
                    win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE |
                    win32pipe.PIPE_WAIT | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
                    _INSTANCES, 0, LIMIT + 1, 0, user,
                )
                worker = threading.Thread(target=self._serve, args=(handle,),
                                          name="ChatBar-Pipe", daemon=True)
                worker.start()
                self._threads.append(worker)
        except Exception:
            self.close()
            raise
        atexit.register(self.close)

    def _finish(self, handle, operation, timeout):
        result = win32event.WaitForMultipleObjects([self._stop, operation.hEvent], False, timeout)
        if result != win32event.WAIT_OBJECT_0 + 1:
            # CancelIo must run on the issuing thread. Keep the overlapped
            # record and its buffer alive until Windows confirms cancellation.
            win32file.CancelIo(handle)
            try:
                win32file.GetOverlappedResult(handle, operation, True)
            except pywintypes.error:
                pass
            return None
        return win32file.GetOverlappedResult(handle, operation, False)

    def _packet(self, handle, operation):
        data = bytearray()
        while not self._closed:
            win32event.ResetEvent(operation.hEvent)
            try:
                _, buffer = win32file.ReadFile(handle, LIMIT + 1, operation)
                size = self._finish(handle, operation, 5000)
            except pywintypes.error as exc:
                if exc.winerror == winerror.ERROR_BROKEN_PIPE:
                    break
                raise
            if size is None:
                return None
            if not size:
                break
            if len(data) + size > LIMIT:
                return None
            data.extend(buffer[:size])
        return data.decode("utf-8") if data and not self._closed else None

    def _serve(self, handle):
        operation = pywintypes.OVERLAPPED()
        operation.hEvent = win32event.CreateEvent(None, True, False, None)
        try:
            while not self._closed:
                packet = None
                try:
                    win32event.ResetEvent(operation.hEvent)
                    try:
                        status = win32pipe.ConnectNamedPipe(handle, operation)
                    except pywintypes.error as exc:
                        if exc.winerror != winerror.ERROR_PIPE_CONNECTED:
                            raise
                        status = winerror.ERROR_PIPE_CONNECTED
                    if status == winerror.ERROR_IO_PENDING:
                        if self._finish(handle, operation, win32event.INFINITE) is None:
                            break
                    packet = self._packet(handle, operation)
                except (pywintypes.error, UnicodeError):
                    pass
                finally:
                    try:
                        win32pipe.DisconnectNamedPipe(handle)
                    except pywintypes.error:
                        pass
                if packet is not None and not self._closed:
                    try:
                        self._incoming(packet)
                    except Exception:
                        # A failing consumer must not expose packet data or
                        # disable subsequent connections.
                        pass
                    finally:
                        packet = None
        finally:
            operation.hEvent.Close()
            handle.Close()

    def close(self):
        if self._closed:
            return
        self._closed = True
        atexit.unregister(self.close)
        win32event.SetEvent(self._stop)
        for worker in self._threads:
            if worker is not threading.current_thread():
                worker.join(timeout=1)
        if all(not thread.is_alive() for thread in self._threads):
            self._stop.Close()
