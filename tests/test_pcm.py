"""Check the PCM protocol without a voice model, sound card or background thread."""

import base64
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
import numpy as np
from unittest.mock import Mock, patch
import wave

from app import pcm

if os.name == "nt":
    from app import services


RATE = 32000
DONE = dict(ok=True, checkpoint="gpt-sovits-v2pro-709", sample_rate=RATE)


def samples(*values):
    return struct.pack(f"<{len(values)}h", *values)


def chunk(*values):
    return dict(DONE, chunk=base64.b64encode(samples(*values)).decode("ascii"))


class Driver:
    """PortAudio stub. Tests decide exactly when the device asks for samples."""

    class CallbackAbort(Exception):
        pass

    class CallbackStop(Exception):
        pass

    def __init__(self):
        self.device = Mock(latency=.0126)
        self.RawOutputStream = Mock(return_value=self.device)
        self.rendered = bytearray()

    def open(self, rate, stop, ear=None):
        self.playback = pcm.Playback(rate, stop, driver=self, ear=ear)
        # Simulate callbacks as drain() waits, without scheduling a real thread.
        self.playback.finished.wait = Mock(side_effect=lambda timeout: self.render(3))
        return self.playback

    def render(self, frames, underflow=False):
        options = self.RawOutputStream.call_args.kwargs
        data = bytearray(b"\xff\xff" * frames * options["channels"])
        try:
            options["callback"](data, frames, None, Mock(output_underflow=underflow))
        except self.CallbackStop:
            options["finished_callback"]()
        finally:
            self.rendered.extend(data)
        return self.playback.finished.is_set()


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.driver = Driver()
        self.output = self.driver.open(RATE, self.stop)
        self.device = self.driver.device

    def test_order_volume_signal_offset_and_final_padding(self):
        config = self.driver.RawOutputStream.call_args.kwargs
        self.assertEqual((config["samplerate"], config["channels"], config["dtype"]),
                         (RATE, 1, "int16"))
        self.device.start.assert_not_called()
        self.output.add(samples(0, 326), .5)
        self.output.add(samples(-32768, 20, -30, 1000), 1)
        self.output.add(samples(-2000), .25)
        self.device.start.assert_called_once_with()
        self.assertEqual((self.output.frames, self.output.chunks), (7, 3))
        self.assertEqual(self.output.signal_offset, 2 / RATE)
        self.driver.render(2)
        self.driver.render(1)
        self.output.drain()
        self.assertEqual(self.driver.rendered, samples(0, 163, -32768, 20, -30, 1000, -500, 0, 0))
        self.assertEqual(self.output.gaps, 0)
        self.assertTrue(self.output.finished.is_set())
        self.output.close()
        self.device.abort.assert_not_called()
        self.device.close.assert_called_once_with()

    def test_starvation_zero_fills_without_losing_later_chunks(self):
        self.output.add(samples(1000), 1)
        self.assertFalse(self.driver.render(4, underflow=True))
        first = self.output.first_callback
        self.output.add(samples(200, 300), 1)
        self.output.drain()
        self.assertEqual(self.driver.rendered, samples(1000, 0, 0, 0, 200, 300, 0))
        self.assertEqual((self.output.gaps, self.output.underflows), (3, 1))
        self.assertEqual(self.output.first_callback, first)

    def test_device_volume_changes_apply_to_already_queued_frames(self):
        self.output.live_gain = lambda: current
        self.output.add(samples(*([1000]*640)), 1)
        current = .8
        self.driver.render(160)
        current = .4
        self.driver.render(320)
        current = 0
        self.driver.render(160)
        actual = np.frombuffer(self.driver.rendered, "<i2")
        self.assertTrue(np.all(actual[:160] == 800))
        self.assertTrue(np.all(np.diff(actual[160:320]) <= 0))
        self.assertTrue(np.all(actual[320:480] == 400))
        self.assertTrue(np.all(actual[480:] == 0))

    def test_peak_ceiling_is_monotone_and_invariant_to_chunk_boundaries(self):
        source = np.arange(-32768, 32768, dtype=np.int16)
        signal = pcm.scale_pcm(source, 1.42)
        self.assertTrue((np.diff(signal.astype(int)) >= 0).all())
        self.assertLessEqual(np.abs(signal).max(),28200)
        self.assertEqual(signal[33768], 1420)
        self.assertTrue(np.array_equal(signal, np.concatenate(
            [pcm.scale_pcm(part,1.42) for part in np.array_split(source,17)])))

    def test_cancel_silences_remaining_data_and_rejects_new_chunks(self):
        self.output.add(samples(10, 20, 30), 1)
        self.driver.render(1)
        self.stop.set()
        self.output.add(samples(40), 1)
        with self.assertRaises(Driver.CallbackAbort):
            self.driver.render(3)
        self.assertEqual(self.driver.rendered, samples(10, 0, 0, 0))
        self.assertEqual(self.output.frames, 3)
        self.output.close()
        self.device.abort.assert_called_once_with()
        self.device.close.assert_called_once_with()

    def test_drain_exits_on_cancellation_or_device_timeout(self):
        self.output.add(samples(100), 1)
        self.output.finished.wait = Mock(return_value=False)
        with patch.object(pcm.time, "monotonic", side_effect=[0, 4]):
            with self.assertRaises(TimeoutError):
                self.output.drain()
        self.stop.set()
        self.output.drain()
        self.assertEqual(self.output.finished.wait.call_count, 2)
        self.output.close()
        self.device.abort.assert_called_once_with()


@unittest.skipUnless(os.name == "nt", "app.services requires Windows")
class StreamTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.run_dir = Path(folder.name)
        self.driver = Driver()
        self.notify = Mock()
        self.proc = Mock(stdin=io.StringIO())
        self.proc.poll.return_value = None
        with patch.object(threading.Thread, "start"):
            self.voice = services.Voice(Mock(), self.run_dir, self.notify, Mock(voice_ok=True))
        self.voice.configure(dict(voice=True, volume=50, size="V2 Pro"))
        self.assertEqual(self.voice.volume, 0)
        self.voice.set_volume(.5)
        self.voice._balance = lambda: 1.
        self.voice.start = Mock(return_value=self.proc)
        self.stop = threading.Event()
        self.req = dict(language="ja", text="こんばんは。", delivery={})
        self.sound = self.replace(services.winsound, "PlaySound")
        self.replace(services, "Playback", side_effect=self.driver.open)

    def replace(self, obj, name, **kwargs):
        p = patch.object(obj, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def response(self, *packets):
        self.proc.stdout = io.StringIO("".join(json.dumps(p) + "\n" for p in packets))

    def events(self, key):
        return [data for (name, data), _ in self.notify.call_args_list if name == key]

    def stream(self):
        return self.voice._stream(self.proc, self.req, 7, self.stop, time.monotonic())

    def run_one(self):
        item = self.voice.counter, self.req, time.monotonic()
        self.voice.tasks.get = Mock(side_effect=[item, StopIteration()])
        with patch.object(threading, "Timer") as timer, self.assertRaises(StopIteration):
            self.voice.loop()
        timer.return_value.cancel.assert_called_once_with()
        self.assertIsNone(self.voice.active)
        sent = json.loads(self.proc.stdin.getvalue())
        self.assertTrue(sent["stream"])
        self.assertEqual(sent["text"], self.req["text"])
        self.assertFalse(Path(sent["cancel_path"]).exists())

    def write_wav(self, rate=RATE):
        temp = self.run_dir / "temp.wav"
        with wave.open(str(temp), "wb") as out:
            out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            out.writeframes(samples(-100, 0, 600))
        temp.replace(self.run_dir / "line.wav")

    def test_real_render_callback_preserves_stereo_across_native_rates(self):
        self.req["delivery"] = {"ear": "left"}
        for size, (checkpoint, rate) in services.VOICE_FORMATS.items():
            with self.subTest(size=size):
                self.voice.configure(dict(voice=True, size=size))
                self.driver.rendered.clear()
                packet = dict(ok=True, checkpoint=checkpoint, sample_rate=rate)
                self.response(dict(chunk(200), **packet), dict(chunk(-400, 600), **packet), packet)
                self.stream()
                self.assertEqual(self.driver.playback.rate, rate)
                self.assertEqual(self.driver.playback.channels, 2)
                self.assertEqual(self.driver.rendered[:12], samples(70, 0, -140, 0, 210, 0))

    def test_v2_short_prefix_covers_half_second_gap_to_next_packet(self):
        # A synthetic 368 ms prefix reproduces a 131.78 ms gap when the
        # second packet arrives 500 ms later. Advance a virtual 10 ms clock.
        for more, prefill, gap in ((False, 0., 131.78), (True, .25, 0.)):
            with self.subTest(more=more):
                self.driver.rendered.clear()
                self.notify.reset_mock()
                def packets():
                    yield json.dumps(dict(chunk(*([400]*11783)), more=more))
                    self.driver.playback.finished.wait.side_effect = lambda _: self.driver.render(320)
                    for _ in range(50-round(100*waited[0])):
                        self.driver.render(320)
                    yield json.dumps(dict(chunk(*([-600]*26769)), more=False))
                    yield json.dumps(dict(DONE, duration=1.205))
                self.proc.stdout = Mock()
                self.proc.stdout.readline.side_effect = packets()
                waited = [0.]
                def wait(seconds):
                    waited[0] += seconds
                    return False
                with patch.object(self.stop, "wait", side_effect=wait):
                    self.stream()
                first, = self.events("playing")
                self.assertEqual((first["first_audio_s"], first["prefill_s"]), (.368, prefill))
                self.assertEqual(self.events("stream_end")[0]["starved_ms"], gap)
                rendered = np.frombuffer(self.driver.rendered, "<i2").copy()
                np.testing.assert_array_equal(rendered[rendered != 0], [200]*11783 + [-300]*26769)

    def test_fallback_requires_matching_wav_header_and_complete_speech(self):
        self.voice.configure(dict(voice=True, size="V5 Turbo"))
        packet = dict(ok=True, checkpoint="gpt-sovits-v5turbo-709", sample_rate=48000)
        self.write_wav(rate=32000)
        wav = self.run_dir / "line.wav"
        with self.assertRaises(ValueError):
            self.voice._whole(wav, self.voice.counter, self.stop, self.req, packet)
        self.write_wav(rate=48000)
        with self.assertRaises(ValueError):
            self.voice._whole(wav, self.voice.counter, self.stop, self.req, dict(packet, duration=10))
        self.driver.device.start.assert_not_called()
        self.voice._whole(wav, self.voice.counter, self.stop, self.req, packet)
        self.assertEqual(self.driver.playback.rate, 48000)
        self.assertEqual(self.driver.rendered[:6], samples(-50, 0, 300))

    def test_late_startup_packet_invalidates_worker_before_next_order(self):
        self.voice.proc = self.proc
        self.response({"progress": 100, "stage": "ready"}, chunk(100), DONE)
        with self.assertRaises(ValueError):
            self.stream()
        self.assertIsNone(self.voice.proc)
        self.proc.terminate.assert_called_once_with()
        self.assertFalse(self.events("playing"))

    def test_chunk_order_live_volume_and_single_playing_notification(self):
        def change_volume(name, data):
            if name == "playing":
                self.voice.volume = .25

        self.notify.side_effect = change_volume
        self.response(chunk(0, -400), chunk(400, 800), DONE, {"next": True})
        self.assertIsNone(self.stream())
        self.assertEqual(json.loads(self.proc.stdout.readline()), {"next": True})
        self.assertEqual(self.driver.rendered, samples(0, -100, 100, 200, 0, 0))
        self.assertEqual([c.args[0] for c in self.notify.call_args_list],
                         ["playing", "stream_complete", "stream_end"])
        playing, = self.events("playing")
        self.assertTrue(playing["streaming"])
        self.assertEqual((playing["speech"], playing["order"], playing["device_s"]), ("ja", 7, .013))
        complete, = self.events("stream_complete")
        self.assertEqual((complete["chunks"], complete["signal_offset_s"]), (2, 1 / RATE))
        end, = self.events("stream_end")
        self.assertEqual((end["underflows"], end["starved_ms"]), (0, 0))
        self.assertGreaterEqual(end["callback_s"], 0)
        self.driver.device.close.assert_called_once_with()
        self.proc.terminate.assert_not_called()

    def test_complete_pcm_uses_duration_not_generation_time_and_never_replays_wav(self):
        self.write_wav()
        # 33 samples at 32kHz round to .001s. The producer's "seconds" is wall time.
        self.response(chunk(*range(33)), dict(DONE, duration=.001, seconds=.27))
        self.run_one()
        self.assertEqual(self.driver.rendered[:66], samples(*(x // 2 for x in range(33))))
        self.assertEqual(self.events("stream_complete")[0]["seconds"], .001)
        self.assertEqual(len(self.events("stream_end")), 1)
        self.assertEqual(self.events("synth")[-1], "")
        self.sound.assert_not_called()
        self.driver.device.abort.assert_not_called()
        self.driver.device.close.assert_called_once_with()

    def test_missing_pcm_detected_at_final_packet_without_whole_wav_replay(self):
        self.write_wav()
        self.response(chunk(200, 400), dict(DONE, duration=.72), {"next": True})
        self.run_one()
        self.assertEqual(len(self.events("playing")), 1)
        self.assertFalse(self.events("stream_complete"))
        self.assertFalse(self.events("stream_end"))
        self.assertIn("ValueError", self.events("synth")[-1])
        self.assertEqual(json.loads(self.proc.stdout.readline()), {"next": True})
        self.proc.terminate.assert_not_called()
        self.driver.device.abort.assert_called_once_with()
        self.driver.device.close.assert_called_once_with()
        self.sound.assert_not_called()

    def test_mute_and_empty_text_do_not_queue_a_request(self):
        self.voice.tasks.get_nowait()  # configure's worker warm-up
        self.voice.say("", "ja", {})
        self.voice.volume = 0
        self.voice.say("聞こえる？", "ja", {})
        self.assertTrue(self.voice.tasks.empty())
        self.sound.assert_not_called()

    def test_native_volume_survives_ai_settings_and_zero_cancels_playback(self):
        self.voice.set_volume(.37)
        self.voice.configure(dict(voice=True, volume=90,size="V2 Pro"))
        self.assertEqual(self.voice.volume,.37)
        for invalid in (-.1, 1.01, float("nan"), float("inf"), True, "0", None):
            self.assertFalse(self.voice.set_volume(invalid))
        self.assertEqual(self.voice.volume,.37)
        self.voice.active = (self.stop,None)
        self.assertTrue(self.voice.set_volume(0))
        self.assertTrue(self.stop.is_set())
        self.sound.assert_called_once_with(None,0)

    def test_whole_wav_uses_the_same_live_gain_as_streaming(self):
        self.write_wav()
        self.voice.set_volume(.3)
        self.voice._whole(self.run_dir/"line.wav",self.voice.counter,self.stop,self.req,DONE)
        self.assertEqual(self.driver.rendered[:6], samples(-30,0,180))
        self.sound.assert_not_called()

    def test_whole_whisper_fallback_remains_one_sided(self):
        self.write_wav()
        self.req["delivery"] = {"ear":"right"}
        with patch.object(services,"Playback",side_effect=OSError):
            self.voice._whole(self.run_dir/"line.wav",self.voice.counter,self.stop,self.req,DONE)
        with wave.open(io.BytesIO(self.sound.call_args.args[0])) as out:
            self.assertEqual((out.getnchannels(),out.getframerate(),out.getnframes()), (2,RATE,3))
            data = np.frombuffer(out.readframes(3),"<i2").reshape(-1,2)
            self.assertTrue((data[:,0]==0).all())
            self.assertGreater(data[-1,1],0)

    def test_cancellation_drains_only_this_reply_and_removes_marker(self):
        marker = self.run_dir / ".cancel-0"
        touched = []

        def cancel(name, data):
            if name == "playing":
                self.voice.cancel()
                touched.append(marker.exists())

        self.notify.side_effect = cancel
        self.response(chunk(900), chunk(500), {"ok": False, "cancelled": True}, {"next": True})
        self.run_one()
        self.assertEqual(touched, [True])
        self.assertEqual(self.driver.playback.chunks, 1)
        self.assertEqual(json.loads(self.proc.stdout.readline()), {"next": True})
        self.assertFalse(self.events("stream_complete"))
        self.assertFalse(self.events("stream_end"))
        self.assertEqual(self.events("synth")[-1], "")
        self.sound.assert_called_once_with(None, 0)
        self.driver.device.abort.assert_called_once_with()
        self.driver.device.close.assert_called_once_with()
        self.proc.terminate.assert_not_called()

    def test_device_unavailable_or_no_pcm_plays_completed_wav_once(self):
        for failure in ("open", "start", "no chunks"):
            with self.subTest(failure=failure):
                self.driver.RawOutputStream.side_effect = OSError if failure == "open" else None
                self.driver.device.start.side_effect = OSError if failure == "start" else None
                self.proc.stdin = io.StringIO()
                self.proc.stdin.flush = self.write_wav
                self.notify.reset_mock()
                self.sound.reset_mock()
                packets = [] if failure == "no chunks" else [chunk(-100), chunk(0, 600)]
                self.response(*packets, DONE, {"next": True})
                self.run_one()
                self.assertEqual(json.loads(self.proc.stdout.readline()), {"next": True})
                self.assertEqual(len(self.events("stream_fallback")), int(bool(packets)))
                self.assertEqual(len(self.events("playing")), 1)
                self.assertFalse(self.events("stream_complete"))
                if failure=="no chunks":
                    self.sound.assert_not_called()
                    self.assertEqual(self.driver.rendered[:6],samples(-50,0,300))
                    continue
                self.sound.assert_called_once()
                with wave.open(io.BytesIO(self.sound.call_args.args[0])) as out:
                    self.assertEqual(out.getframerate(), RATE)
                    self.assertEqual(out.readframes(3), samples(-50, 0, 300))
        self.proc.terminate.assert_not_called()

    def test_no_pcm_and_unchanged_previous_wav_never_replays_audio(self):
        self.write_wav()
        self.response(DONE)
        self.run_one()
        self.assertFalse(self.events("playing"))
        self.assertIn("ValueError", self.events("synth")[-1])
        self.sound.assert_not_called()

    def test_wrong_final_rate_is_never_played_even_when_the_device_fails(self):
        with patch.object(services, "Playback", side_effect=OSError):
            self.response(chunk(100), dict(DONE, sample_rate=48000))
            with self.assertRaises(RuntimeError):
                self.stream()
        self.assertFalse(self.events("playing"))
        self.sound.assert_not_called()

    def test_invalid_chunk_terminates_desynchronized_worker(self):
        valid = chunk(123)
        for field, value in (("ok", False), ("checkpoint", "other"), ("sample_rate", 24000),
                             ("chunk", "!"), ("chunk", ""), ("chunk", "YQ==")):
            with self.subTest(field=field, value=value):
                self.proc.terminate.reset_mock()
                self.response({**valid, field: value}, DONE)
                with self.assertRaises(ValueError):
                    self.stream()
                self.proc.terminate.assert_called_once_with()
        self.driver.device.start.assert_not_called()
        self.assertFalse(self.events("playing"))

    def test_cumulative_one_minute_limit(self):
        # At the limit one further sample must fail before it reaches the driver.
        def simulate_full_minute(name, data):
            if name == "playing":
                self.driver.playback.frames = RATE * 60

        self.notify.side_effect = simulate_full_minute
        self.response(chunk(100), chunk(200), DONE)
        with self.assertRaises(ValueError):
            self.stream()
        self.assertEqual(self.driver.playback.chunks, 1)
        self.proc.terminate.assert_called_once_with()
        self.driver.device.abort.assert_called_once_with()

    def test_invalid_final_packet_cannot_play_stale_wav(self):
        self.write_wav()
        for packet in (dict(DONE, checkpoint="other"), {"ok": False, "error": "failure"}):
            with self.subTest(packet=packet):
                self.response(packet)
                with self.assertRaises(RuntimeError):
                    self.stream()
        self.sound.assert_not_called()
        self.proc.terminate.assert_not_called()

    def test_interrupted_pcm_never_replays_whole_wav(self):
        self.write_wav()
        for failure, tail in (("eof", []), ("failed", [{"ok": False}]),
                              ("broken chunk", [chunk(), DONE])):
            with self.subTest(failure=failure):
                self.proc.stdin = io.StringIO()
                self.notify.reset_mock()
                self.proc.terminate.reset_mock()
                self.driver.device.reset_mock()
                self.response(chunk(100, 200), *tail)
                self.run_one()
                self.assertEqual(len(self.events("playing")), 1)
                self.assertFalse(self.events("stream_end"))
                self.assertIn("语音不可用", self.events("synth")[-1])
                self.assertEqual(self.proc.terminate.called, failure != "failed")
                self.driver.device.abort.assert_called_once_with()
                self.driver.device.close.assert_called_once_with()
                self.sound.assert_not_called()


if __name__ == "__main__":
    unittest.main()
