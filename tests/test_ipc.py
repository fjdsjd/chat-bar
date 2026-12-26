"""Exercise the actual Windows endpoint, with no game process or real key."""

import os
from queue import Empty, Queue
import subprocess
import sys
import time
import unittest

if os.name == "nt":
    from app.ipc import LIMIT, Pipe
    import ctypes
    import pywintypes
    import winerror
    import win32pipe


@unittest.skipUnless(os.name == "nt", "requires Windows named pipes")
class PipeTests(unittest.TestCase):
    def setUp(self):
        self.messages = Queue()
        self.pipe = Pipe(self.messages.put)
        self.addCleanup(self.pipe.close)

    def send(self, data):
        with open(self.pipe.name, "wb") as out:
            out.write(data)

    def assert_removed(self, name):
        with self.assertRaises(pywintypes.error) as missing:
            win32pipe.WaitNamedPipe(name, 100)
        self.assertEqual(missing.exception.winerror, winerror.ERROR_FILE_NOT_FOUND)

    def test_client_open_modes_and_chunked_multiline(self):
        self.assertTrue(self.pipe.name.startswith(r"\\.\pipe\ChatBar-"))
        text = "配置\n測試・カクテル\r\nline 3\n"
        self.send(text.encode())
        self.assertEqual(self.messages.get(timeout=2), text)
        with open(self.pipe.name, "r+b", buffering=0) as f:
            packet = text.encode()
            f.write(packet[:2])  # inside a multibyte character
            self.assertRaises(Empty, self.messages.get, timeout=.05)
            f.write(packet[2:])
        self.assertEqual(self.messages.get(timeout=2), text)

    def test_utf8_limit_and_recovery(self):
        data = ("你" * (LIMIT // 3)).encode() + b"x" * (LIMIT % 3)
        self.send(data)
        self.assertEqual(self.messages.get(timeout=2), data.decode())
        self.send(data + b"1")
        self.send(b"broken\xff")
        self.send(b"")
        self.assertRaises(Empty, self.messages.get, timeout=.1)
        self.send(b"ok")
        self.assertEqual(self.messages.get(timeout=2), "ok")

    def test_c_runtime_fopen_as_used_by_lua(self):
        crt = ctypes.CDLL("ucrtbase")
        crt.fopen.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        crt.fopen.restype = ctypes.c_void_p
        crt.fwrite.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p]
        crt.fwrite.restype = ctypes.c_size_t
        crt.fclose.argtypes = [ctypes.c_void_p]
        data = "chat\nこんにちは，第三杯？".encode()
        for mode in (b"wb", b"r+b"):
            file = crt.fopen(self.pipe.name.encode("ascii"), mode)
            self.assertTrue(file)
            try:
                self.assertEqual(crt.fwrite(data, 1, len(data), file), len(data))
            finally:
                self.assertEqual(crt.fclose(file), 0)
            self.assertEqual(self.messages.get(timeout=2), data.decode())

    def test_simultaneous_clients_do_not_mix(self):
        with open(self.pipe.name, "wb", buffering=0) as first:
            first.write(b"first-")
            self.send(b"second")
            self.assertEqual(self.messages.get(timeout=2), "second")
            first.write(b"end")
        self.assertEqual(self.messages.get(timeout=2), "first-end")
        for i in range(24):
            self.send(str(i).encode())
            self.assertEqual(self.messages.get(timeout=2), str(i))

    def test_close_interrupts_unfinished_write(self):
        with open(self.pipe.name, "wb", buffering=0) as client:
            client.write(b"unfinished")
            time.sleep(.03)
            start = time.monotonic()
            self.pipe.close()
            self.pipe.close()
            self.assertLess(time.monotonic()-start, 1.5)
        self.assertTrue(all(not thread.is_alive() for thread in self.pipe._threads))
        self.assertTrue(self.messages.empty())
        self.assert_removed(self.pipe.name)

    def test_process_exit_without_explicit_close(self):
        process = subprocess.run(
            [sys.executable, "-c", "from app.ipc import Pipe; p=Pipe(lambda msg: None); print(p.name)"],
            capture_output=True, text=True, timeout=5, check=True,
        )
        self.assertFalse(process.stderr)
        self.assertTrue(process.stdout.startswith(r"\\.\pipe\ChatBar-"))
        self.assert_removed(process.stdout.strip())


if __name__ == "__main__":
    unittest.main()
