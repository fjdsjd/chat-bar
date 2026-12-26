"""One continuous PortAudio output per line, independent of the producer thread."""
from collections import deque
import threading
import time
import numpy as np


def scale_pcm(signal, gain):
    """Apply combined gain with a soft knee and headroom for intersample peaks."""
    values = signal.astype(np.float32) * gain
    if not np.isscalar(gain) or gain > .75:
        # Continuous slope at the knee. Quiet syllables keep the original
        # level difference from emphatic ones, regardless of chunk size.
        peak = np.abs(values)
        hot = peak > 25000
        if np.any(hot):
            values[hot] = np.copysign(25000 + 3200 * np.tanh((peak[hot]-25000)/3200), values[hot])
    return values.astype('<i2')


def whisper_pcm(signal, ear):
    """Route only the current AI line. Never change the system or game mix."""
    if ear not in ("left", "right"):
        raise ValueError("Expected a whisper direction")
    stereo = np.zeros((len(signal), 2), dtype="<i2")
    stereo[:, int(ear == "right")] = signal.astype("f4") * .70
    return stereo


class Playback:
    def __init__(self, rate, stop, driver=None, ear=None):
        if driver is None:
            import sounddevice as driver
        self.driver = driver
        self.rate = rate
        self.stop = stop
        self.finished = threading.Event()
        self.queue = deque()
        self.remaining = memoryview(b'')
        self.final = self.started = False
        self.frames = self.gaps = self.underflows = self.chunks = 0
        self.signal_offset = None
        self.live_gain = None
        self._previous = None
        self.first_callback = None
        self.ear = ear if ear in ('left','right') else None
        self.channels = 2 if self.ear else 1
        self.output = driver.RawOutputStream(
            samplerate=rate, dtype='int16', channels=self.channels, latency='low',
            blocksize=0, callback=self._render, finished_callback=self.finished.set)

    def _render(self, data, frames, times, status):
        # No file I/O, synthesis or locks that could wait on the worker here.
        out = memoryview(data).cast('B')
        if self.stop.is_set():
            out[:] = bytes(len(out))
            raise self.driver.CallbackAbort
        if status.output_underflow:
            self.underflows += 1
        if self.first_callback is None:
            self.first_callback = time.monotonic()
        pos = 0
        done = False
        while pos < len(out):
            if not self.remaining:
                if not self.queue:
                    out[pos:] = bytes(len(out)-pos)
                    if self.final:
                        done = True
                        break
                    self.gaps += (len(out)-pos)//(2*self.channels)
                    break
                self.remaining = self.queue.popleft()
            n = min(len(out)-pos, len(self.remaining))
            out[pos:pos+n] = self.remaining[:n]
            self.remaining = self.remaining[n:]
            pos += n
        # Scale at the device, including already queued audio and the final
        # partial block. Read one scalar without taking the synthesis lock.
        if self.live_gain is not None and pos:
            gain = self.live_gain()
            previous = self._previous
            self._previous = gain
            if not gain:
                out[:pos] = bytes(pos)
            else:
                signal = np.frombuffer(out[:pos], '<i2').reshape(-1,self.channels)
                if previous not in (None, gain):
                    ramp = min(len(signal), max(1, self.rate//200))
                    signal[:ramp] = scale_pcm(signal[:ramp], np.linspace(previous, gain, ramp)[:,None])
                    signal = signal[ramp:]
                signal[:] = scale_pcm(signal, gain)
        if done:
            raise self.driver.CallbackStop

    def add(self, raw, volume):
        if self.stop.is_set():
            return
        signal = np.frombuffer(raw, '<i2')
        if volume != 1:
            signal = np.clip(signal*volume, -32768, 32767).astype('<i2')
        if self.signal_offset is None:
            loud = np.flatnonzero(np.abs(signal.astype('i4')) >= 164)
            if loud.size:
                self.signal_offset = (self.frames + int(loud[0])) / self.rate
        self.frames += len(signal)
        self.chunks += 1
        if self.ear:
            signal = whisper_pcm(signal, self.ear)
        self.queue.append(memoryview(signal).cast('B'))
        if not self.started:
            self.output.start()
            self.started = True

    def drain(self):
        self.final = True
        deadline = time.monotonic() + self.frames/self.rate + 3
        while not self.finished.wait(.035):
            if self.stop.is_set():
                return
            if time.monotonic() > deadline:
                raise TimeoutError('Audio device stalled')

    def close(self):
        if self.started and not self.finished.is_set():
            self.output.abort()
        self.output.close()
